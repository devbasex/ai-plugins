# #5120 の詳細設計: cross-review のラウンドの上限を設定で変え、延長枠切れの停止で次の操作を示す

設計書（[issue-5120-design.md](./issue-5120-design.md)）の構成要素と構造を、ファイルと関数の粒度へ下ろした文書である。ここで書くのは、新設する関数と、シグネチャ・責務・失敗の扱いのいずれかを変える関数だけである。呼ぶ引数を足すだけの関数は、地図の表に名前だけを置く。区分・予備延長枠・変更要求の加算などの語の意味は、設計書の「ラウンドを数える区分」「続けるのに要る値」「用語」にある。

## 地図

パッケージ・モジュール構成（触るファイルだけ。`*` は新設）:

```text
plugins/ndf/
├── contracts/
│   ├── data/ndf-settings-renames.json                # 行を足す
│   ├── limits/cross-review.max-rounds.json           # 数を 4 から 10 にし、説明を直す
│   ├── limits/cross-review.max-rounds.design.json    # 数を 3 から 5 にし、説明を直す
│   ├── limits/cross-review.extension-rounds.json     # 数を 2 から 15 にし、説明と read_by を直す
│   ├── schemas/ndf-settings/review.schema.json       # limits のキーを置き換える
│   ├── schemas/result.schema.json                    # 欠けに severity を足す
│   ├── workflow/progress.json                        # recovery_* の 3 つの事象の行を足す
│   └── schemas/io/progress.result.schema.json        # metrics.recovery の形を足す（引数のスキーマは生成し直す）
├── src/ndf/domains/crossreview/
│   ├── criteria_decide.py                            # ProjectLimits・project_limits_of
│   ├── settings.py                                   # RunConfig・_with_defaults
│   ├── cli.py                                        # _run_config・_ready
│   ├── drive.py                                      # _plan・_rounds_from
│   ├── finish_decide.py                              # 延長枠切れの欠けの名前・未レビューの修正の欠け
│   └── rounds_decide.py                              # reserve_short*・no_reserve_detail
├── src/ndf/contracts/result.py                       # carry_cwd
└── src/ndf/progress/
    ├── run_failed.py                                 # recovery_target*・recovery_of*・Restart*・recovery_reason*
    ├── run.py                                        # _failed_report
    ├── recover.py*                                   # recover*・write_extension_rounds*・settings_state*
    ├── command.py                                    # recover のサブコマンドを足す
    └── folding.py                                    # recovery_answered・recovery_applying・recovery_applied の読み方
experimental/ndf/
└── cross_review_rounds.py*                           # 集計スクリプト
```

依存の向き: `cli` が `settings` と `drive` を呼び、`drive` が `rounds_decide` を呼ぶ向きは、これまでと同じである。この設計では、`drive` は設定も契約の既定も読まず、`RunConfig` の値だけを使う。これまでは `_plan` が予備延長枠の大きさを契約の既定から読んでいた（設計書の決定 4）。集計スクリプトは `ndf.domains.crossreview.store` と `rounds_decide` を読むだけで、本体のどのファイルからも読まれない。型の関係は設計書の「構造」のクラス図にある。

| パス | 種類 | 役割 1 文 | 依存する先 | クラスまたはモジュール | メソッドと最上位の関数 |
| --- | --- | --- | --- | --- | --- |
| `plugins/ndf/src/ndf/domains/crossreview/criteria_decide.py` | 変更 | `.ndf/review.json` の `limits` の形と検証 | なし | `ProjectLimits`・モジュール | `project_limits_of`（変更）、`ROUND_KEYS`（新設の定数） |
| `plugins/ndf/src/ndf/domains/crossreview/settings.py` | 変更 | 設定の読み込みと、書かれない値への既定の補い | `criteria_decide`・`contracts.limits` | `RunConfig`・モジュール | `_with_defaults`（変更）、`RunConfig.extension_rounds`（新設の項目）、`EXTENSION_ROUNDS`（`drive` から移す定数）、`legacy_max_rounds`・`LEGACY_MAX_ROUNDS`・`LEGACY_DESIGN_MAX_ROUNDS`（新設） |
| `plugins/ndf/src/ndf/domains/crossreview/cli.py` | 変更 | 起動の引数と設定から `RunConfig` を作る | `settings` | モジュール | `_run_config`（変更）、`_ready`・`_state_session`（移行へ渡す上限の取り方だけ変更） |
| `plugins/ndf/src/ndf/domains/crossreview/drive.py` | 変更 | ラウンドの計画と駆動 | `settings`・`rounds_decide` | モジュール | `_plan`（変更）、`_rounds_from`（変更）、`EXTENSION_ROUNDS`（削除） |
| `plugins/ndf/src/ndf/domains/crossreview/rounds_decide.py` | 変更 | ラウンドの計画と停止の判定（純粋な処理） | なし | モジュール | `reserve_short`（新設）、`no_reserve_detail`（変更） |
| `plugins/ndf/src/ndf/progress/run_failed.py`・`plugins/ndf/src/ndf/progress/run.py` | 変更 | 失敗した工程の結果に、続け方の選択肢を載せる | `invoke`・`route`・`plan_runs`・`recover` | モジュール | `recovery_target`・`recovery_of`・`Restart`・`recovery_reason`（新設）、`_failed_report`（変更） |
| `plugins/ndf/src/ndf/progress/recover.py`・`plugins/ndf/src/ndf/progress/command.py`・`plugins/ndf/src/ndf/progress/folding.py` | 新設・変更 | 回答を受けて、記録・設定の書き換え・工程の操作を行う `ndf progress recover` | `run_failed`・`store`・`core.durable_locks` | モジュール | `recover`・`write_extension_rounds`・`settings_state`（新設） |
| `plugins/ndf/src/ndf/contracts/result.py` | 変更 | 後続のコマンドへ `--cwd` を足す | なし | モジュール | `carry_cwd`（変更） |
| `plugins/ndf/src/ndf/domains/crossreview/finish_decide.py` | 変更 | 延長枠切れの欠け（結果 JSON の `gaps` に載る、レビューが終わらなかった理由の 1 件）の名前に、続けるのに要る値を入れる。未レビューの修正を示す欠けを 1 件足す | `rounds_decide` | モジュール | 欠けを組む箇所（実装計画の Task 4「延長枠切れで止まるとき、続けるための設定の値を示す」） |
| `experimental/ndf/cross_review_rounds.py` | 新設 | 過去の状態ファイルから総ラウンド数の分布を数える（手で呼ぶ） | `store`・`rounds_decide` | モジュール | `collect`・`percentile`・`main`（新設） |
| `plugins/ndf/contracts/schemas/ndf-settings/review.schema.json`・`plugins/ndf/contracts/data/ndf-settings-renames.json`・`plugins/ndf/contracts/limits/cross-review.*.json` | 変更 | 設定の形・改名表・既定の値（設計 PR の通常 5・ほかの通常 10・延長 15。設計書の決定 1） | — | — | 関数なし |

## 設定の読み込みと既定の補い（構成要素: `criteria_decide`・`settings`・`cli`）

満たす決定: 決定 2・3・4、受け入れ条件 3・4・5・7・8・9・11

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `ProjectLimits` | `criteria_decide.py` | 変更 | `NamedTuple(design_rounds, code_rounds, extension_rounds: Optional[int]; seconds, usd: Optional[float])` | `rounds` をやめ、3 つのラウンドの値に置き換える。書かれないキーは `None` |
| `project_limits_of` | `criteria_decide.py` | 変更 | `(raw: Mapping[str, Any], where: str) -> ProjectLimits`（シグネチャは同じ） | 3 つのキーを 1 以上の整数値として検証し、`int` にして返す。知らないキー（改名前の `rounds` を含む）は止める。`rounds` だけは移行の手順を案内する |
| `_with_defaults` | `settings.py` | 変更 | `(declared: ProjectLimits) -> ProjectLimits`（同じ） | `None` のキーすべてに `contracts/limits/` の既定を入れる。これまでは秒と費用だけだった |
| `RunConfig` | `settings.py` | 変更 | 項目 `extension_rounds: int` を足す（既定は `contracts/limits/` の値） | 予備延長枠の基本の大きさを、設定から `drive` へ運ぶ |
| `_run_config` | `cli.py` | 変更 | `(args: argparse.Namespace) -> RunConfig`（同じ） | `max_rounds` と `extension_rounds` を設定から決める。`--max-rounds` があれば通常ラウンドだけ引数を使う |
| `legacy_max_rounds` | `settings.py` | 新設 | `(every_section: bool) -> int` | 11.0.54 までの状態の移行で使う上限を、移行用の契約のファイル（`cross-review.legacy-max-rounds.design.json` が 3、`cross-review.legacy-max-rounds.json` が 4）から読む。新規のレビューの既定（`default_max_rounds`）は読まない |

- `project_limits_of`
  - 事前条件: `raw` は `focus_of` が version を確かめた後の中身である
  - 事後条件: 返す `ProjectLimits` の 3 つのラウンドのキーは、`None` か 1 以上の `int` である。`4.0` は `4` で返る（これまでの `rounds` と同じ扱い）
- `_with_defaults`
  - 事後条件: 返す `ProjectLimits` の 5 つの値がすべて埋まっている
  - 既定は、モジュール `ndf.contracts.limits` の関数 `value` で読む（設定の `limits` のキーとは別物）。`value` は同じモジュールの関数 `policy` を使い、既定のファイルをファイルごとにプロセスで 1 回だけ読む
- `_run_config`
  - 事後条件: 通常ラウンドは `--max-rounds` があればその値、無ければ `every_section` が真のとき `design_rounds`、偽のとき `code_rounds`。`extension_rounds` は引数の有無によらず設定の値
  - 副作用: なし
  - `_ready` は、11.0.54 までの状態ファイルを新しい保存先へ移す処理（移行。`_open_session`）に上限を渡す。移行に上限が要るのは、移す判定待ちのラウンドが通常か延長か、最後のラウンドか（`last`）を、先に終えたラウンドの数と上限を比べて決めるからである（`rounds_decide.normalize_legacy`）
  - 変える前のコードは、この上限に `cfg.max_rounds` を渡している。変える前は設定の値が上限に使われないので、`cfg.max_rounds` は `--max-rounds` か契約の既定と同じ値である。この設計の後は設定の値が `cfg.max_rounds` に入るので、そのまま渡すと移行の上限が設定で変わる
  - この設計では、渡す上限を変える。`--max-rounds` があればその値、無ければ移行用の上限（`legacy_max_rounds(cfg.every_section)`）を渡す。移行の上限を決めるとき、設定の `design_rounds`・`code_rounds` も、新規のレビューの既定（`default_max_rounds`）も使わない。`report`・`merge-fix`・`fix-gate`・`state-file` が状態を開く `_state_session` も、これまでの `default_max_rounds(False)` に代えて `legacy_max_rounds(False)` を渡す。既定は Task 5 で上がるので、`default_max_rounds` のままでは、旧版が旧い上限で回した判定待ちが移行で別の種類になる。理由は、設計書の「設定を変えて再開するとき」の 3 行目にある

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `project_limits_of` | 3 つのキーの値が 1 以上の整数値でない（0・負・`4.5`・文字列・真偽値） | `.ndf/review.json` の記述誤り | `project_limits_of` の検証 | 呼び出し元へ返す（`ReviewDeclInvalid`） | `_or_stop` が `stopped`・`invalid` にする（終了コードは `_stop` が返す今までの値）。文はキーの名前と、期待する形だけを載せ、書かれた値は載せない | 相手役を起動する前なので後始末は無い。設定を直して打ち直せる |
| `project_limits_of` | 旧版のキー `rounds` | 更新前に書いた設定 | 同じ | 同じ | 同じ。文には、`limits.rounds` を 3 つのキーに置き換えて廃止したことと、移行の手順を載せる。手順は、元の clone で `ndf settings migrate --root <元の clone>` を打ち、示された差分を確かめてから、示された `--apply <差分のハッシュ>` を付けて打ち直すことである。キーの名前は改名表（`ndf-settings-renames.json`）の行から取り、文字列リテラルで持たない。書かれた値は載せない | 移行してから打ち直せる |
| `project_limits_of` | それ以外の知らないキー | 記述誤り・誤って貼った値 | 同じ | 同じ | 同じ。文には許すキーの一覧を載せる。書かれた知らないキーの名前は載せない（これまでの文の方針と同じ） | 同じ |
| `_with_defaults` | 既定のファイルが読めない | 契約ファイルの破損 | `limits.value`（`LimitsError`） | 止める | 設計外の誤りなので捕まえない | — |
| `read_settings`（これまでどおりで、変えない） | `.ndf` か `review.json` がシンボリックリンク | レビューされる PR がリンク先を差し替えて、上限を変える危険 | `read_settings` の `linked` | `limits` だけを読まず、既定の値で続ける。リンク切れ・JSON として読めない・`version`・`focus`・`fixer_sessions` の検査エラーは、リンクでも `ReviewDeclInvalid` で止まる（`participants.setting_present`・`focus_of`・`fixer_sessions_of` は `linked` の判定より前に走る） | `limits_ignored` の警告（`drive` が `LIMITS_IGNORED` を載せる） | `limits` を省いた場合は止まらない |

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `ROUND_KEYS` | 定数（3 つのキー名の並び） | `criteria_decide.py` | `("design_rounds", "code_rounds", "extension_rounds")`。`project_limits_of` の検証と、スキーマの説明が使う |
| `MAX_ROUNDS`・`DESIGN_MAX_ROUNDS`・`EXTENSION_ROUNDS`（方針名） | 定数 | `settings.py` | `EXTENSION_ROUNDS` は `drive.py` から移す。数そのものは `contracts/limits/` だけが持つ |
| `LEGACY_MAX_ROUNDS`・`LEGACY_DESIGN_MAX_ROUNDS`（方針名） | 定数 | `settings.py` | `cross-review.legacy-max-rounds`・`cross-review.legacy-max-rounds.design`。数（4・3）は契約のファイルだけが持ち、`read_by` は `settings` |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `legacy_max_rounds` | `settings.default_max_rounds` | `grep -n "def default_max_rounds" -A3 plugins/ndf/src/ndf/domains/crossreview/settings.py` で読んだ | 使えない。新規のレビューの既定を読む関数で、Task 5 で値が上がる。読み方（`limits.value(<方針名>, "count")`）だけを同じにする |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `project_limits_of` | 3 つのキーを書くと `int` で返る。何も書かなければ 3 つとも `None` | `1`・`4.0` を受ける | 0・`-1`・`4.5`・`"3"`・`true` で `invalid`。文にそのキーの名前が入り、書かれた値が入らない。`rounds` でも `invalid` で、文に廃止の理由と `ndf settings migrate` の手順が入り、書かれた値は入らない。ほかの知らないキーでは文に許すキーの一覧が入り、そのキーの名前は入らない |
| `_with_defaults` | 秒と費用だけの設定で、3 つが既定で埋まる。契約の値と比べ、数をテストにリテラルで書かない | 3 つを書いた設定は書いた値のまま | — |
| `_run_config` | 設計 PR で `design_rounds`、ほかで `code_rounds` が `max_rounds` に入る。`extension_rounds` が設定の値になる | `--max-rounds` ありで通常ラウンドは引数、延長ラウンドは設定 | `.ndf` がリンクのとき既定になり、警告が付く |
| `_ready`（移行の上限） | `limits.code_rounds` に 2 を書いても、`_open_session` に渡る上限は設定の無いときと同じ | — | — |
| `_ready`・`_state_session`（移行の結果） | 旧い設計 PR の第 3 ラウンドの判定待ちを持つ 11.0.54 までの状態を、`run`（設計 PR）と `report` の両方から移す。`default_max_rounds` を差し替えて上げても、移した判定待ちの種類と `last` は `legacy_max_rounds` で決めたもののままになる。`run`（設計 PR、上限 3）から移すと最後のラウンド、`report`（上限 4）から移すと旧版と同じく上限 4 で決めたものになる | `--max-rounds` を渡した `run` は、これまでどおり引数の値で移す | — |

## ラウンドの計画と延長枠切れの停止（構成要素: `drive`・`rounds_decide`）

満たす決定: 決定 4・設計書「入出力のコントラクト」の失敗の表と「設定を変えて再開するとき」、受け入れ条件 5・10

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `unreviewed_fix` | `rounds_decide.py` | 新設 | `(row: Mapping[str, Any]) -> bool` | ラウンドの記録に、相手役がまだ読んでいない修正が実際に残っているか。重要度は見ない。判定式はこの行だけに置き、ほかの文書はここを参照する。指摘の修正（`fix`）とテストの修正（`test_fixes` の各要素）の記録ごとに、比べるコミットを選ぶ。`advanced` が偽の記録（修正担当の起動の前後で HEAD が進まなかった）は送ったコミット（`pushed`）だけ、ほかの記録は報告したコミット（`commit`）と `pushed` の両方である。選んだ値のうち、空でない文字列で、そのラウンドが読んだ `head` と違うものが 1 つでもあれば真。空・`None`・文字列でない値は数えない。`advanced` は、指摘の修正では `fixer.check_advanced` が、テストの修正では `drive_tests._fix_tests` が、修正担当の起動の後に書く。修正担当が全件を見送ってコミットが進まず、何も送らなかったラウンドは偽。延長枠切れの `unreviewed_fix` の欠けは、最後のラウンドが責了で終わっておらず、これが真なら付ける。`reserve_short`・`first_extend`・`next_slot` の誤りの検知は、これに critical の条件を加えた `fixed_critical` を使う |
| `reserve_short` | `rounds_decide.py` | 新設 | `(plan_: RoundPlan, done: Sequence[Mapping[str, Any]]) -> bool` | 区分（`--round-pool` で分けたラウンドの数え方の単位）のラウンドの記録を受け取り、最後のラウンドの修正をレビューする AI（相手役）が読む延長ラウンドを回せないまま進むと誤るときに真を返す。真になる条件は、下の `reserve_short` の事後条件の 3 つだけに置く。判定待ちのラウンドの再開では偽、critical と同じに扱う指摘（critical・重要度が無いか尺度に無い指摘・直すか見送るかが決まっていない `--findings` の項目。設計書の失敗の表）をすべて見送ってテストの修正だけを送った記録では真になりうる、修正の無いラウンドでテストだけが止まった記録では偽になる。延長ラウンドの残りを数えるために、最後の 1 件でなく区分の記録の全体を受け取る |
| `no_reserve_detail` | `rounds_decide.py` | 変更 | `(plan_: RoundPlan, pool: str, ignored: bool) -> str`（引数 `ignored` を足す） | 延長枠切れの停止の文に、続ける操作を載せる。操作は、worktree を作った元の clone（メインディレクトリ）の `.ndf/review.json` で `limits.extension_rounds` を示した値以上にし、同じ区分を指定して再実行することである |
| `_plan` | `drive.py` | 変更 | `(run: _Run) -> rd.RoundPlan`（同じ） | 予備延長枠の基本の大きさを、契約の既定でなく `run.cfg.extension_rounds` から取る |
| `_rounds_from` | `drive.py` | 変更 | `(run: _Run, launch: Launcher) -> Outcome`（同じ） | 始めに `reserve_short` を判定し、真なら、テストを再開せず、ラウンドも回さずに停止する。偽なら、止まったテストの再開を含め、これまでどおりに進む |

- `reserve_short`
  - 事前条件: `done` は `plan_` の区分のラウンドの記録（古い順。無ければ空）
  - 事後条件: 次の 3 つがすべて成り立つときだけ真。純粋な処理で、状態も入出力も触らない
    - `plan_.start` が判定待ちのラウンドの再開（`Start.PENDING`）でない。途中で止まった再開（`RESUME`）だけでなく、掛け直し（`RERUN`。最後のラウンドが `test_failed` で終わった区分など）でも真になりうる
    - 区分の最後のラウンドについて `fixed_critical` が真。`fixed_critical` は、`unreviewed_fix`（上の表）が真で、かつ記録が critical の印（`critical_like`）を持つときに真になる。印は、最後のラウンドで修正担当を起動する前に、`drive._judged` が critical と同じに扱う項目（`critical_like` の 3 つ）を見つけると付ける。指摘を直したか見送ったかは見ないので、critical と同じに扱う指摘をすべて見送り、テストの修正だけを送った記録でも真である。`unreviewed_fix` だけでは判定しない。major の修正だけを送ってテストが中断した記録まで、延長枠が残らないからとテストの再開を止めてしまうからである
    - `plan_.reserve` から区分の延長ラウンドの数を引いた残りが 0 以下
  - `first_extend` が `critical` を返す条件と、`next_slot` の `ValueError` の条件も、印だけを見る判定から `fixed_critical` に変える。印だけでは、全件を見送ってコミットが進まなかったラウンドも critical を直したものと扱い、見送りだけのラウンドで `reserve_short` が偽になった後に、テストの再開から続く判定が `precondition` で止まるからである
  - `first_extend(plan_, last)` だけでは判定しない。`first_extend` は、最後のラウンドが前のラウンドの修正を読むために始まった延長ラウンド（`plan_.stopped_extended` が `critical`）のときも `critical` を返すからである。そのラウンドが自分では何も直さず、テストだけが `not_run` で止まっていれば、レビュー待ちの修正は無い。テストを再開して通れば収束するので、止める理由が無い
- `no_reserve_detail`
  - 事後条件: これまでの文（使い切った数と、変更要求の説明）に続けて、次の操作を載せる。要る値は `max(1, plan_.extension_used + 1 − plan_.rejections)` である。既定の区分の予備延長枠は、設定の値に承認ゲートの変更要求の回数（`plan_.rejections`）を足した大きさなので、設定に要る値はその回数を引いた数になる。名前付きの区分は変更要求の回数を足さない（`plan_.rejections` が 0）ので、要る値は使った数 + 1 になる
  - 操作の文は、設定を直す場所を「worktree を作った元の clone の `.ndf/review.json`」と書く。`run` はレビュー対象の worktree からも起動できるが、`read_settings` が上限を読むのはメインディレクトリ（元の clone）の設定だからである。worktree の `.ndf/review.json` を直しても上限は変わらず、同じ停止を繰り返す
  - 操作の文は、設定を直した後の続け方を 2 つ書く。1 つ目は、`ndf progress` の工程（設計・ドキュメントレビューなどの工程を順に進める仕組み）から始めたレビューの続け方で、次の 2 つを順に打つ
    1. 止まった工程の結果にある `routes.retry` のコマンド（`ndf progress retry <machine_id> <工程> --reason <理由>`）を実行する。`<machine_id>` は、工程の進み具合を記録するステートマシンの ID である
    2. そのコマンドに含まれる同じステートマシン ID を指定して、`ndf progress next <machine_id>` を打つ。工程は、前と同じ区分の名前でレビューを起動し直す
  - この続け方は、工程の打ち直しがレビューのステップ（`review` か `review-fixed`）を通る場合に限ると、文に添える。打ち直しがレビューより後ろのステップから始まる工程は、この 2 つを打っても再び `incomplete` になる（設計書の「延長枠切れで止まったときの工程の経路」の最後）
  - 工程から始めたレビューでこの 2 つを打つのは、`ndf cross-review run` だけを手で打ち直すと、レビューが終わっても `ndf progress` の上の工程は失敗のままだからである
  - 2 つ目は、単独で始めたレビューの続け方である。同じ区分（既定の区分なら `--round-pool` を省く、名前付きなら同じ `--round-pool <名前>`）を指定して再実行する。別の区分で起動すると、使用済みの数を引き継がず、止まったレビューの続きにならないからである
  - `ignored` は、同じ起動に `limits_ignored` の警告が出たか（`.ndf` か `review.json` がシンボリックリンクで、`limits` を読まなかったか）を表す。真なら、元の clone の `.ndf` と `review.json` をシンボリックリンクでない実体にしてから再実行する操作を足す（リンクのままでは上げた値が読まれない）
  - 例（設計書と同じ）: 既定の区分で加算 2・延長 3 回なら 2、名前付きの区分で延長 3 回なら 4
- `_rounds_from`
  - 事後条件: 真のとき、`run.stop` に `incomplete` と `no_reserve_detail` の文を入れ、`run.note` に記録を足す。`rounds` の記録を書き換えない。指摘を直す AI（修正担当）・レビューする AI（相手役）・ラウンドごとのテスト（ラウンドテスト）のどれも起動しない。`_plan` が書く変更要求の回数（`gate_rejections`）は、これまでどおり書く
  - 止まったラウンドテストの再開は 2 つの関数で行う。`drive._tests_resume` が続けるべき記録を探し、`drive_tests.resume_tests` がその記録からテストを再開する。真のときは、どちらにも進まない
  - 偽のときは、テストの再開へ自動で進む。利用者に設定の変更を求めるのは、追加のレビュー（延長ラウンド）が要る場合だけである。テストを再開した後に延長ラウンドが要り、予備延長枠が残らなければ、これまでの延長枠切れの停止（下の異常系の表の 2 行目）で止まり、同じ操作を案内する

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_rounds_from` | 進行中に `extension_rounds` を下げて再開したため、最後のラウンドが直した修正を相手役が読む延長ラウンドが残らない（直したのが critical と同じに扱う項目のとき。範囲は設計書の失敗の表） | 利用者が設定を下げた | `_rounds_from` の始め（`_tests_resume` の前） | 呼び出し元へ返す（`run.stop` に `incomplete`・欠けの種類 `no_extension_round`） | これまでは `drive._next_slot` の `precondition`（実装の誤りとして）だった。この設計では `incomplete` で、停止の文に使用済みの延長の数と要る値が入る | 状態は変わらない。設定を戻すか要る値以上にして打ち直せば、同じ区分の延長ラウンドから続く |
| `_rounds_from` | 延長ラウンドが要るのに予備延長枠が残らない（通常の停止） | 区分を使い切った | ラウンドの繰り返しで 1 つもラウンドを回せなかった後（コードの `not ran`） | 同じ | 同じ形の `incomplete`。文に操作が足される | これまでどおり |
| `rd.next_slot` | `reserve_short` が先に止めるため通らないはずの、critical を直した修正を読む延長ラウンドの無い状態 | 実装の誤り | `next_slot` の `ValueError` | 呼び出し元へ返す（`_next_slot` が `precondition`） | 残す。誤りの検知として働き続ける | — |

### 処理の手順

`_rounds_from` の始めの判定は、次の順に当てる。

| 条件 | 結果 |
| --- | --- |
| `reserve_short(plan, 区分のラウンドの記録)` が真（判定待ちのラウンドの再開でなく、区分の最後のラウンドに critical の印と未レビューの修正がそろい、それを読む延長ラウンドが残らない。条件は `reserve_short` の事後条件） | `incomplete` で止める。テストの再開に進まない |
| 偽で、`_tests_resume` が記録を返す | これまでどおり、テストを再開する。前の修正を読むための延長ラウンドで、修正が無くテストだけが止まった記録もここに来る |
| 偽で、判定待ちのラウンドがある（`Start.PENDING`） | これまでどおり、`resumed_slot` が返す保存した種類と `last` のまま、そのラウンドを判定する。再開の前に通常ラウンドの値を変えても、種類と `last` を書き換えない |
| ほか | これまでどおり、`first_extend` の理由で `next_slot` へ進む |

### ログと記録の出力

| 関数 | 出すもの | レベルまたは書き先 | 出さないもの |
| --- | --- | --- | --- |
| `no_reserve_detail`・`_rounds_from` | 停止の文（使った数・要る値・操作）と、`run.note` の記録（`plan`・「延長ラウンドが残らない」） | 結果 JSON の `incomplete` の文と、cross-review の処理の記録 | 設定に書かれた値そのもの（要る値は計算した数で、書かれた値ではない） |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `reserve_short` | `rounds_decide.first_extend`・`_fixed_critical`・`next_slot` の `ValueError` の条件 | `rg "ValueError\|first_extend\|_fixed_critical" plugins/ndf/src/ndf/domains/crossreview` で読んだ | 未レビューの修正の判定 `unreviewed_fix` を新設し、印だけを見ていた `_fixed_critical` を、`unreviewed_fix` に critical の印の条件を加えた `fixed_critical` に置き換えて使う（critical を直したかの判定を二重に書かず、見送りだけのラウンドを除く）。`first_extend` は使わない。止まった延長ラウンドの理由（`stopped_extended`）からも `critical` を返し、レビュー待ちの修正が無い記録まで止めてしまうからである。`next_slot` の `ValueError` は条件に `verdict == changes_required` を含むが、止める判定は最後のラウンドの判定を問わない（critical を直した後にテストが `not_run` で止まった記録も止めるため）。そのため `next_slot` の条件とは共有せず、判定待ちの再開でないこと・`fixed_critical`・予備延長枠の残りで決める |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `reserve_short` | critical を直した最後の延長ラウンドの後で延長を使い切ると真。critical を直した後にテストが `not_run` で止まった記録でも、`test_failed` で終わった記録の掛け直しでも真。critical の印を持ち、指摘を見送ってテストの修正だけを送った記録でも真 | 延長がちょうど 1 つ残るとき偽。区分が空のとき偽 | 最後のラウンドが critical の印を持たなければ偽（major の修正だけを送った記録も偽）。判定待ちのラウンドの再開では偽。修正担当が全件を見送り `fix.commit` が `head` と同じで、テストが `not_run`・延長の残りが 0 の記録も偽。前の修正を読むために始まった延長ラウンド（`stopped_extended` が `critical`）で、自分では直さずテストだけが `not_run` で止まった記録は、延長を使い切っていても偽 |
| `no_reserve_detail` | 既定の区分で加算 2・使用 3 → 2、名前付きで使用 3 → 4。文が元の clone の `.ndf/review.json` と、工程からの続け方（`routes.retry` と、同じステートマシン ID を指定した `ndf progress next <machine_id>`）と、単独の起動での同じ区分の再実行を挙げる。`ignored` が真ならリンクを実体にする操作が入る | 要る値が 1 より小さくなるとき 1。加算が使用より大きいときも 1 | `ignored` が偽ならリンクの案内を載せない |
| `_plan` | `cfg.extension_rounds` が予備延長枠の基本の大きさになる | 変更要求の加算が足される | `_plan` が契約の既定を直接読む形に戻ると、設定の値が効かず、このテストが落ちる |
| `_rounds_from` | 既定の区分と名前付きの区分の両方で `incomplete`・`no_extension_round` で止まり、`rounds` が変わらない。critical を直した後にテストが `not_run` で止まった記録でも、`resume_tests`（差し替えた偽物）が呼ばれない。下げた `extension_rounds` を元の値に戻して計画すると、同じ区分の延長ラウンドが選ばれる。前の修正を読む延長ラウンドで修正が無くテストだけが `not_run` で止まった記録は、延長を使い切っていても止まらず、`resume_tests` が呼ばれる。critical を見送っただけで `fix.commit` が `head` と同じ記録も、延長を使い切っていても止まらず、`resume_tests` が呼ばれ、`precondition` にならない | 延長がちょうど 1 つ残る設定では止まらない | `precondition` で止まる・レビュー待ちの修正があるのにテストを先に再開する・修正の無い記録でテストを再開せずに止まる・状態を書き換えると落ちる |

## 止まった工程の続け方（構成要素: `progress/run_failed`・`progress/run`・`progress/recover`）

満たす決定: 設計書「止まった後に利用者へ問う手順」、受け入れ条件 12（設計書で実装する範囲）

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `recovery_target` | `progress/run_failed.py` | 新設 | `(template: str, gaps: Sequence[Mapping[str, str]]) -> bool` | 設計書の「対象にする停止」の表で、テンプレートと欠けだけから対象かを決める。`_failed_report` と `recover` が共有し、対象の判定を 2 か所に書かない。純粋な処理 |
| `recovery_of` | `progress/run_failed.py` | 新設 | `(machine_id: str, stage: str, stop: int, template: str, gaps: Sequence[Mapping[str, str]], restart: Restart, settings_writable: bool, launch_by_default: bool, earlier: Sequence[str]) -> dict[str, Any]` | `recovery_target` が真の停止について、`metrics.recovery` を組む。純粋な処理 |
| `Restart` | `progress/run_failed.py` | 新設（型） | `known: bool`・`step: Optional[str]` | 打ち直しの再開点。`known` が偽なら、前の回の記録が無いか読めない |
| `recovery_reason` | `progress/run_failed.py` | 新設 | `(stop: int, choice: str, value: Optional[int], by: str, via: str) -> str` | `retry`・`cancel` の理由に付ける文を組む。形を組むのはこの関数だけで、手順書は組まない |
| `_failed_report` | `progress/run.py` | 変更 | `(v: View, m: Move, root: Path) -> dict[str, Any]`（保存先の根を足す） | 先に、テンプレートと欠けで `recovery_target` を判定する。失敗の事象はテンプレートの名前を持たないので、事象の `step` のステップを止まった工程の定義から引き、その `with.plan` をテンプレートにする。偽なら、プランの記録・元の clone の設定・レビューの起動形式を読まずに、これまでどおりの失敗の結果を返す。真のときだけ、`next` と `wait` が使う `Store.root` から工程のプランの保存先を求め、`plan_runs.previous` で `Restart` を作る。元の clone の設定の状態と、工程のレビューの起動が既定かを求め、`recovery_of` に渡す。`pr` は、ステートマシンの記録の `repo` と、`approval_decide.gate_pr` と同じ規則で取った `design_pr` から組む。同じ停止に `recovery_answered` があり、操作が済んでいなければ、記録した引数から `pending` を組んで載せる |
| `carry_cwd` | `contracts/result.py` | 変更 | 同じ | 直下の `routes`・`next` に加えて、`metrics.recovery` の `choices` と `pending` のコマンドにも `--cwd` を足す |
| `recover` | `progress/recover.py` | 新設 | `(st: store.Store, a: argparse.Namespace) -> dict[str, Any]` | `ndf progress recover` の本体。確かめる → 回答を記録する → 設定を書き換える → 工程を動かす → 返す、の順に進み、済んだ段は事象から読んで飛ばす |
| `write_extension_rounds` | `progress/recover.py` | 新設 | `(main: Path, value: int, lock: Path) -> tuple[Optional[int], int]` | 元の clone の `.ndf/review.json` の `limits.extension_rounds` を、今の値より大きいときだけ書き、前と後の値を返す。無ければ作る。他のキーを保つ。読み取りから置き換えまでを `lock` の排他のロックで守り、置き換えの直前に読み直して、読んだ時から変わっていれば最新の内容で判定し直す |
| `settings_state` | `progress/recover.py` | 新設 | `(main: Path) -> str` | `absent`・`writable`・`linked`・`legacy`・`invalid` のどれかを返す。`legacy` は、JSON として読めて `limits` に旧版の `rounds` がある設定である。`invalid` は、読めない・JSON でない・それ以外の検査エラーの設定である。2 つを分けるのは、`ndf settings migrate` が効くのは `legacy` だけで、JSON の読み取りに失敗した設定では移行のコマンド（`settings.cli.plan`）も止まるからである。`recovery_of` の `settings_writable` と `recover` の確かめが共有する |

- `recovery_target`
  - `design-pr-review` で種類 `no_extension_round` の欠けがあるときだけ真を返す。`impl` の `resolved` の欠けは、延長枠切れと、レビュー済みの HEAD に未解決の指摘が残った場合を区別できないので偽にする。`cross-review` など他のテンプレートは、同じ欠けがあっても偽
  - 対象外の停止では、`metrics.recovery` を載せず、これまでどおりの失敗の結果（理由と `routes`）になる
- `recovery_of`
  - `required` は、`no_extension_round` の欠けの名前 `extension_rounds>=<整数>` から取る。名前がこの形でなければ A を載せない
  - `explanation` は共通の文に、`unreviewed_fix` の欠けがあるときだけ未レビューの修正の文を足す。さらに、1 回分の値で何ができるかを書く。`required` で再開すると延長ラウンドを 1 回だけ回せ、そのラウンドで critical と同じに扱う項目が 1 件でも残ると、`rounds_decide.pre_fix` が修正の前に `max_rounds` で止める。止める条件の文は、修正の前の判定（`drive._judged`）が使う `rounds_decide.critical_like` と同じ 3 つ（critical の指摘・重要度が無いか尺度に無い指摘・まだ直すか見送るかが決まっていない変更要求）から組み、critical だけに絞らない。それらを直して相手役に読み直させるには `required + 1` が要る（設計書の「続けるのに要る値」）
  - `recommended` は、失敗の事象の欠けに `unhandled_finding` が 1 件以上あれば `required + 1`、無ければ `required` にする。同じ変更要求で再開すると `journal.pending` が修正の前にその要求を返し、1 回分では修正の前に止まることが、再開する前に分かるからである。要る値は、推奨と違っても選べる値として質問に示す
  - `passes_review` は、`restart.known` が真で、かつ `restart.step` が次のどれかのときに真である
    - `None`（初めから）
    - テンプレートのステップの並び（`route.templates()` の展開から取る）で `review` 以前
    - `review-fixed`
  - 選択肢の A・C・D は、設計書の「選択肢」の表の A（上限を上げて再開する。`--choice extend`）・C（前の工程に戻す。`--choice reopen`）・D（このスプリント全体を中止する。`--choice cancel`）である。B（そのまま通過とする）は、設計書の「B を載せない理由」のとおり載せない
  - A は、`passes_review`・`settings_writable`・`launch_by_default` がすべて真のときだけ載せる。`launch_by_default` を条件にするのは、`workflow.launch.review` で差し替えた起動が、元の clone の `.ndf/review.json` を読む `ndf cross-review run` を呼ぶとは限らないからである。差し替えた起動が同じ欠けを返しても、書き換えた設定が次のレビューで読まれるとは確かめられない。`ask_source` は、conductor が質問に付ける問い合わせの区分（AskUserQuestion の `metadata.source` の値）で、A を載せるときは `ndf-ask:redline:C7`（`.ndf/` の設定を書き換えるので、承認の要る操作として問う区分）にする。A を載せないときは `choices` を空にし、`ask_source` を空にする（問わずに報告する）
  - C は、A を載せるときに `earlier` の工程ごとに 1 つのコマンドを持つ。止まった工程は位置引数、戻す工程は `recover` の `--to` に入れる。A を載せるのは `launch_by_default` が真のときだけなので、C の文は既定の起動の場合だけを書く。開き直すと区分の名前が変わり、通常ラウンドから数え直す
  - D の表示の文は「このスプリント全体を中止する」とする。`progress cancel` は、止まった工程だけでなく、ステートマシンの未完了の工程すべてとステートマシン自体を中止し、中止した後は `retry --later reopen` でも開き直せないからである。質問の文にも、中止の範囲と開き直せないことを書く
  - どの選択肢のコマンドも、回答で埋める値（`--value`・`--answer`・`--by`・`--via`・`--answer-id`）を結果の形の `ask` で求める。位置引数は結果を組む時点ですべて埋める
- `recover`
  - 確かめる段は、同じ `--stop` の `recovery_answered` が記録済みかで分ける
    - 記録済みのとき: 記録した選択肢・値・戻す工程（`--to`）と、今回の引数を比べる。`extend` で `--value` を省いた引数は、その停止に記録した値で埋めてから比べる（省いた初回のコマンドの再送を断らない）。1 つでも違えば、何も書かずに `precondition` で断り、文に記録済みの回答を載せる（古い停止へ別の操作を求める打ち直しを、同じ回答の再送として受けない）。同じなら、今の失敗の事象との照合・選択肢の組み直し・`settings_state` の確認を飛ばし、記録した値で残りの段へ進む。動かす段まで済んでいれば、何も書かずに、1 回目と同じ形の成功の結果を返す
    - 記録が無いとき: `--stop` が今の失敗の事象の番号と違えば `precondition`。`recovery_target` が偽なら `invalid`。`recovery_of` を、`settings_writable` を真とみなして組み直し、`--choice` が選択肢に無ければ `invalid`。真とみなすのは、提示した C と D を、質問の後に変わった設定の状態で断らないためである。`extend` に限り、続けて `settings_state` を確かめ、`linked`・`legacy`・`invalid` なら `invalid` で断る。案内は書き換えの段と同じ文にする。記録した後は選択を変えられないので、書けないと分かっている A の回答を記録しないためである。`reopen` では、`--to` がその選択肢に載せた戻し先のどれかでなければ `invalid`。`extend` の `--value` は、省けば推奨の値 `recommended` にする。整数でないか `required` より小さければ `invalid`（文に `required` を載せる）。どの断りも何も書かない
  - 記録の段: 事象 `recovery_answered` に、操作の全引数を保存する。中身は、停止の番号・選択肢・値（省いた `--value` は `recommended` に決めた後の値）・戻す工程（`--to`）・回答の文・`--by`・`--via`・`--answer-id` である。`pending` のコマンドと打ち直しの照合は、この保存値から組む
  - 書き換えの段（`extend` だけ）: 段 1 の後に設定が変わることがあるので、もう一度 `settings_state` を確かめ、`linked`・`legacy`・`invalid` なら `invalid` で断る。案内は状態ごとに次のとおりで、段 1 の初回の確かめと、この段の再開の両方で同じ文を返す。`linked` は、元の clone の `.ndf` と `review.json` を実体にしてから打ち直す。`legacy` は、`ndf settings migrate --root <元の clone>` で示された差分を確かめ、`--apply` で適用してから打ち直す。`invalid` は、`.ndf/review.json` を JSON として読める形に直してから打ち直す（移行のコマンドは案内しない）。記録済みの回答は残るので、設定を直して打ち直せば、この段から続く。`write_extension_rounds` は、ロックを取って今の値を読み、書く前に事象 `recovery_applying`（パス・前の値・後の値）を書いてから置き換え、続けて事象 `recovery_applied`（パス・前の値・後の値と、`confirmed` の真）を書く。`confirmed` が真になるのは、同じ実行の中で置き換えを終えた場合だけである。設定が既に値以上なら、ファイルは書き換えずに、読んだ値を前と後の両方に入れた `recovery_applied` だけを書く
  - 書き換えの段の再開: `recovery_applied` があれば飛ばす。`recovery_applying` だけがあれば、中断した置き換えが行われたかは確定できない。値も中身も、別のレーンが同じ内容を書けば同じになるからである。そこで、ロックを取って実ファイルを読み、今の値で分ける
    - 今の値が保存した後の値以上: 設定は目的の状態にある。書き直さずに、`confirmed` が偽の `recovery_applied`（前の値と後の値は `recovery_applying` に保存した当時の値、`observed` は再開時に読んだ値）を書く。この操作が書いたとは記録しない。回答者と操作の対応は `recovery_answered` で保つ
    - 今の値が保存した後の値より小さい: 新たに置き換える。前の値はロックの中で読み直した今の値、後の値は回答の値で、置き換えを終えたら `confirmed` が真の `recovery_applied` を書く。当初の予定の前の値は使わない（例: 当初 2 から 4 の予定で、中断の間に別のレーンが 3 を書いたなら、3 から 4 と記録する）
  - 3 つの事象 `recovery_answered`・`recovery_applying`・`recovery_applied` は、`contracts/workflow/progress.json` の `events` の表に、書き手 `conductor`・対象 `row`・書ける状態 `failed` の行として足す。どれも工程の状態を変えない。`store.append_events` は表に無い事象を書く前に断るからである
  - 動かす段: `extend` は失敗した工程の打ち直し、`reopen` は `--to` の工程の開き直し（`--later reopen`）、`cancel` は中止。理由は、記録した値から `recovery_reason` が組む文である。工程の事象に同じ理由の文を持つ事象があれば、済んだものとして飛ばす。工程の状態（失敗かどうか）では判定しない。動かした後は工程が失敗でなくなり、状態からは同じ回答の再送と区別できないからである
  - 返す段: `next` に `ndf progress next <machine_id>` を載せる
- `write_extension_rounds`
  - 複数のレーンの `recover` は、同じ元の clone の `.ndf/review.json` を書き換える。2 つが同じ旧い値を読み、大きい値を書いた後に小さい値で上書きすることと、その間に利用者が変えた別のキーを消すことを防ぐ
  - ロックは、元の clone の追跡しない進行の記録の置き場（`progress/command.py` の `store_root_of` が返す根）に置く 1 つのファイルで、`core/durable_locks.exclusive_lock` で取る。`recover` どうしは、読み取りから置き換えまでを、このロックで 1 つずつにする
  - 利用者の手での編集はロックを取らない。そのため、一時ファイルを書いた後、置き換えの直前に実ファイルを読み直す。読んだ時から内容が変わっていれば、一時ファイルを捨て、最新の内容で今の値と比べ直してから書き直す
  - 値は、今の値より大きいときだけ書く。先に別のレーンが大きい値を書いていれば、書き換えずに、読んだ値を前と後に入れて返す

### 異常系の処理

| 関数 | 失敗 | 扱い |
| --- | --- | --- |
| `_failed_report` | 工程のプランの保存先が無い・読めない | `Restart(known=False)` で渡し、A を載せない。結果は止めない |
| `recovery_of` | 延長枠切れの欠けの名前が `extension_rounds>=<整数>` の形でない | A を載せない（`required` を決められない） |
| `recover` | 書き換えの段で書けない（権限・ディスク） | `recovery_applied` を書かずに `failed` で返す。打ち直すと書き換えの段から続く |
| `recover` | 書き換えの段で、設定がリンクか壊れている（回答の記録の後に設定が変わった） | `invalid` で返す。記録済みの回答は残る。設定を直して打ち直すと書き換えの段から続く。`reopen`・`cancel` はこの確かめを通らない |
| `recover` | 書き換えの段で、ロックが上限まで取れない | `StoreInUse` を `failed` で返す。打ち直すと書き換えの段から続く |
| `recover` | 同じ停止に、違う選択肢・値・戻し先の回答が記録済み | 何も書かずに `precondition` で返し、記録済みの回答を文に載せる |
| `recover` | 動かす段で断られる（工程が動いている） | 何も足さずに返す。打ち直すと動かす段から続く |

### 単体テストの観点

`plugins/ndf/tests/progress/test_incomplete_report.py` と、新しい `plugins/ndf/tests/progress/test_recover.py` に置く。失敗の事象・プランの保存先の記録・元の clone の設定を、メモリ上か一時ディレクトリに組む。子のプロセスも本物の時間の待ちも使わない。

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `_failed_report`・`recovery_of` | `design-pr-review` で push まで終わり `next` の無い結果 → A・C・D、A が推奨、`ask_source` が `ndf-ask:redline:C7`、`required` が欠けの名前の値、説明に 1 回分の値でできることと `required + 1` が入る。`review-fixed` で止まった結果 → A。`unreviewed_fix` の欠けがあれば説明に未レビューの修正が入り、無ければ入らない。`wait` と `next` の結果が同じ。D の文が「このスプリント全体を中止する」で、開き直せないことを書く。`step` しか持たない保存済みの失敗の事象から、工程の定義の `with.plan` でテンプレートが決まる。`pr` が、プランの結果の `items` に番号しか無く `outputs.reviewed` の無い停止でも、`repo` と `design_pr` から組んだ URL になる。`findings` に `unhandled_finding` の件数が入る。指摘が 0 件で `citation_check`・`unsent_citations` の欠けだけがある停止では、重要度別の件数は 0 で、2 つは `checks` に載る。説明の止める条件が、critical・重要度の無い指摘・決まっていない変更要求の 3 つを挙げる。`unhandled_finding` の欠けがある停止では `recommended` が `required + 1` で、無ければ `required` | `fix-push` で止まった結果・前の回の記録が無い停止・`review.json` がリンク・差し替えた起動（`launch_by_default` が偽）→ `choices` が空で `ask_source` が空 | `impl` の `resolved`・`cross-review` テンプレートの `no_extension_round`・実装単位の補った欠け・`fix_limit`・`max_rounds` → `recovery_target` が偽で `metrics.recovery` が載らない。このとき、プランの記録・元の clone の設定・レビューの起動形式を読まない（読む関数を差し替えた偽物が呼ばれない） |
| 選択肢のコマンド | 各コマンドに回答の値を足すと、`ndf progress` の実物の引数解析器（`command` のパーサー）で解析が通る。C のコマンドは、止まった工程（位置引数）と戻す工程（`--to`）が違う例で、解析した位置引数が止まった工程、`--to` が戻す工程になる | C の戻す工程が 2 つ以上あれば、コマンドも同じ数 | — |
| `carry_cwd` | `--cwd` 付きの `next`・`wait` の結果で、`choices` と `pending` のコマンドに `--cwd` が付く | `metrics.recovery` が無い結果は変わらない | — |
| `recover` | `extend` で、事象 `recovery_answered`・`recovery_applying`・`recovery_applied`・打ち直しが 1 回ずつ書かれ、設定が値になる。`reopen`・`cancel` も同じ停止の番号で記録され、`recovery_answered` に `--to` を含む全引数が残る。`pending` のコマンドが保存値から組まれる | 記録の段・`recovery_applying` の後・置き換えの後で `recovery_applied` の前・書き換えの段・動かす段のそれぞれの後で中断させた状態から打ち直すと、残りの段だけが進み、同じ事象が 2 回書かれない。`recovery_applying` の後で中断した打ち直しは、どの場合も前の置き換えを `confirmed` が真とは記録しない。今の値が後の値以上なら、ファイルを書き直さずに、当時の前の値と後の値・再開時の値 `observed` を持つ `confirmed` が偽の `recovery_applied` を書く（別のレーンが同じ内容を書いた例でも同じ）。今の値が後の値より小さければ新たに置き換え、前の値にロックの中で読み直した値を記録する（当初 2 から 4 の予定で、中断の間に 3 が書かれた例では 3 から 4）。動かす段の後で同じコマンドを打ち直すと、何も書かずに 1 回目と同じ成功の結果を返す。回答を記録した後に `review.json` をリンクにしても、`reopen`・`cancel` は進み、`extend` は書き換えの段で `invalid` になる。質問の後、回答の前にリンクにした場合は、`reopen`・`cancel` の初回の回答を受け、`extend` の初回の回答は記録の前に断る。`--value` を省いた `extend` を同じ形で再送しても断らない。3 つの事象を、規約の表を読む実物の `store.append_events` で追記でき、失敗でない工程への追記は断られる | `--stop` が違う（記録が無いとき）・`--value` が `required` より小さいか整数でない・`--to` が選択肢に無い戻し先・記録済みの停止へ違う選択肢か値か戻し先を送る → 何も書かずに断る |
| `write_extension_rounds` | 他のキーと他の設定項目を保つ | ファイルが無ければ `version: 1` で作る。`limits` の無い有効なファイルでは `limits` を作る。空の `limits` も扱う。既に大きい値なら書き換えない | 一時ファイルを書いた後に実ファイルを別の内容へ差し替える（偽物の読み取りで再現する）と、最新の内容で判定し直し、差し替えで足されたキーが残る |
| `recovery_reason` | 停止の番号・選択肢・値・回答者・経路が文に入る | `reopen`・`cancel` では値が入らない | — |

## 集計スクリプト（構成要素: `experimental/ndf/cross_review_rounds.py`）

満たす決定: 決定 1・5、受け入れ条件 1・2

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `collect` | `cross_review_rounds.py` | 新設 | `(root: Path) -> Collected`（`Collected` はこのファイルの `NamedTuple`: `groups: list[Group]`・`skipped: int`。`Group` も同じファイルの `NamedTuple`: `repo`・`pr`・`pool`・`has_sections`・`normal`・`extension`・`verdict`） | 1 つの置き場の PR ごとの状態ファイルを読み、PR と区分の組ごとの通常ラウンド数・延長ラウンド数・最後の判定と、読めずに数えなかった PR の件数を返す |
| `percentile` | 同上 | 新設 | `(values: Sequence[int], q: float) -> int` | 最近順位法（小さい順に並べ、順位 `ceil(q × 件数)` の値）でパーセンタイルを返す |
| `main` | 同上 | 新設 | `(argv: Sequence[str]) -> int` | 引数で対象リポジトリの置き場を 1 つ以上受け取り、置き場ごとの `collect` の結果を結合してから、設計書の決定 1 の規則に当てて、表を標準出力へ書く。表には、読めずに数えなかった PR の件数の合計も載せる |

- `collect`
  - 事前条件: `root` は 1 つの clone の `.ndf/cross-review` の置き場である。ai-plugins と nd-factory の状態ファイルは、それぞれの clone の別の置き場にあるので、1 回の呼び出しでは片方しか読まない
  - 事後条件: 引き継ぎで複製した記録（名前に `.carried-` を含むディレクトリ）を除く。ラウンドの記録を持たない PR を数えない。状態ファイルが読めない PR は組に入れず、その件数を `skipped` に入れる。読めない PR には、JSON として読めない記録（`store.read_object` の `StateBroken`）に加え、JSON として読めても進みを復元できない記録（`store.progress_broken` が理由を返すもの。`rounds` が並びでない、ラウンドの並びに `null` が入りラウンドの番号が 1 から続かない、など）も入れる。`progress_broken` は副作用の無い検査なので、`collect` が読み取りの後に呼び、理由を返した PR を数えずに次のファイルへ進む。`kind` が無いか `normal` のラウンドは通常に数える（`rounds_decide.kind_of`）。区分は `rounds_decide.pool_of`
  - 副作用: 状態ファイルを読むだけで、ロックを取らず書かない
- `main`
  - 引数: 置き場のパスを 1 つ以上受け取る（例: ai-plugins の clone の `.ndf/cross-review` と nd-factory の clone の `.ndf/cross-review`）
  - 処理: 置き場ごとに `collect` を呼び、すべての結果を 1 つの標本に結合する。パーセンタイルと件数の下限（`MIN_SAMPLES`）は、結合した標本に当てる。置き場ごとに規則を当ててから結果を合わせることはしない。決定 1 の延長ラウンドの規則は、2 つのリポジトリを合わせた件数で下限を判定するからである
  - 事後条件: 規則の結果を表で出す。表には、設計側・実装側の件数と、延長を使った組の数を載せる。件数が下限（`MIN_SAMPLES`）に届かなくても、次の 3 つの 90 パーセンタイルを必ず載せる。設計側の総ラウンド数、実装側の総ラウンド数、両側を合わせて延長を 1 回以上使った組の延長ラウンド数である。下限は値を動かすかの判定にだけ使い、パーセンタイルを出すかの判定には使わない。実装計画の Task 5 で、固定表から計算し直した値と照合するためである。組が 0 件の値だけは、パーセンタイルの代わりに「該当なし」を出す（「異常系の処理」の `percentile` の行）。置き場ごとの `skipped` を合算し、「記録が読めず数えなかった PR」の件数として同じ表に載せる（要求仕様書の E1）。`design_rounds`・`code_rounds`・`extension_rounds` に当たる 3 つの値について、据え置くか動かすかも載せる
  - `reviewed_sections` が空でない組を設計側、空の組を実装側として数える。状態ファイルは起動の目的を記録しないので、これは代わりの目安である。そのことを出力の脚注に書く

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `collect` | 状態ファイルが壊れている・辞書でない、または JSON として読めてもラウンドの記録が壊れている（`rounds` が辞書、ラウンドの並びに `null` が入るなど） | 書き込み中の記録・手での編集 | `store.read_object`（`StateBroken`）と、その後の `store.progress_broken`（理由を返す） | その PR を数えずに次のファイルへ進み、件数を `Collected.skipped` に足して返す | `main` が合算した件数を標準出力の表に載せる。どの PR を数えなかったかは、パスを標準エラーへ出す。終了コード 0 | 読むだけなので後始末は無い。何度でも打てる |
| `main` | 渡した置き場のどれかが無い・置き場が 1 つも渡されない | 引数の誤り | `main` | 止める（ほかの置き場も読まない） | 標準エラーへ無かったパスの文。終了コード 2 | 再実行できる |
| `percentile` | `values` が空 | 組が 0 件 | `percentile` の入口 | 呼び出し元へ返す（`ValueError`）。`main` が件数 0 を先に判定し、呼ばずに「該当なし」を出す | — | — |

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `MIN_SAMPLES` | 定数（規則の下限） | `cross_review_rounds.py` | 30。設計書の決定 1 の規則の下限で、`main` はこの値と件数を比べて、3 つの値ごとに据え置くか動かすかを判定する。この値は契約（`contracts/limits/`）には置かない。契約は NDF が実行時に読む既定の値の置き場で、この下限を読むのは手で呼ぶ集計スクリプトだけだからである |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `collect` | `store.read_object`・`store.progress_broken`・`rounds_decide.kind_of`・`rounds_decide.pool_of` | `rg "def read_object\|def progress_broken\|def kind_of\|def pool_of" plugins/ndf/src/ndf/domains/crossreview` で読んだ | 使う。状態ファイルの読み方・壊れた記録の見分け方・種類と区分の見分け方を二重に持たない |
| `percentile` | `statistics.quantiles` | 2026-12-02 に `python3 -c "import statistics; print(statistics.quantiles([1,2,3,4,5,6,9], n=10, method='inclusive'))"` を打った。結果は `[1.6, 2.2, 2.8, 3.4, 4.0, 4.6, 5.2, 5.8, 7.2]` | 使えない。小数で返り、記録にない値になる。契約の整数にそのまま書けない |
| `main` | 実験版 `mvv_replay.py` の引数の読み方 | `rg "argparse" experimental/ndf/mvv_replay.py` で読んだ | 同じ `argparse` の形にそろえる。共通の部品としては切り出さない（単体の補助のため） |

### 単体テストの観点

単体テストは持たない（設計書の決定 5）。作り物の状態ファイルを置いた置き場を用意し、スクリプトを手元で実行して確かめる。見る観点は次のとおりである。

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `collect` | 設計側・実装側・区分付きの組を、設計書の「数えたもの」の表のとおり数える | `.carried-` の複製を除く。`kind` 無しを通常に数える | 壊れた状態ファイルを数えず、`skipped` にその件数が入り、パスが標準エラーへ出る。JSON として読めても `rounds` が辞書の記録と、ラウンドの並びに `null` が入った記録も、止まらずに `skipped` に入る |
| `percentile` | 設計書の累積の表と同じ値（設計側 90 パーセンタイルが 6） | 件数 1・`q` がちょうど順位の境にある | 空で `ValueError` |
| `main` | 規則の結果の表が出る。2 つの置き場（作り物の ai-plugins と nd-factory）を渡すと、件数と延長ラウンドの 90 パーセンタイルが、2 つを結合した標本の値になる | 件数が 30 未満の側は据え置きと出て、その側の総ラウンド数の 90 パーセンタイルも出る。片方の置き場だけでは 30 未満で、2 つを合わせると 30 以上になる標本で、延長ラウンドの規則が合わせた件数で判定される | 渡した置き場のどれかが無いと終了コード 2。2 つの置き場に壊れた状態ファイルを 1 件ずつ置くと、表の「記録が読めず数えなかった PR」が 2 になる |
