# #4857 #5039 #5042 の詳細設計: 工程「ドキュメントレビュー」が設計承認ゲートへ着き、止まっても理由が読め、手で終えても承認資料が出る

設計文書 [issue-4857-5039-5042-design.md](./issue-4857-5039-5042-design.md) の構成要素と構造を、ファイルと関数の粒度へ下ろした文書である。別ファイルにしたのは、新設する関数が 2 つ以上あり、既存の関数のシグネチャも変えるためである（新設 6 つ。既存の関数の変更は 6 つで、うち引数が増えてシグネチャが変わるのは `plan`・`_failed_with`・`from_steps` の 3 つ。数えた場所は下の「関数の仕様」の表の「種類」の列）。パスは `plugins/ndf/src/ndf/` からの相対で書く。

## 地図

パッケージ・モジュール構成（触るファイルだけ。`*` は新設する関数を持つファイル）:

```text
domains/crossreview/
  rounds_decide.py *   枠の区分でラウンドを数える純粋な関数
  drive.py             計画と次のラウンドの取り出しに区分を通す
  cli.py *             --round-pool の検査
  cli_args.py          引数 --round-pool
  settings.py          RunConfig.round_pool
progress/
  plan_runs.py *       レビューの起動へ --round-pool を足す
  run.py *             失敗の事象へ欠けを載せる
  design_record.py *   承認の記録を回答待ちから読む
  folding.py           手で終えた回答待ちを外す
  gate/finishing.py    承認の記録を回答待ちへ載せる・組めなければ断る
  gate/design.py       承認の記録の取り方を 1 つにそろえる
  gate/asking.py       同上
```

依存の向き: `progress/` は `domains/crossreview/` を `ndf cross-review run` の引数でしか呼ばず、その逆の依存は無い。`progress/` の中は `gate/*` → `design_record` → `stages` の一方向で、循環は無い。型の関係は設計文書の「構造」のセクションにあり、ここでは描き直さない。

| パス | 種類 | 役割 | 依存する先 | クラスまたはモジュール | メソッドと最上位の関数 |
| --- | --- | --- | --- | --- | --- |
| `domains/crossreview/rounds_decide.py` | 変更 | 枠の区分で数える純粋な判定 | `criteria_decide`・`finish_decide` | `rounds_decide` | `in_pool`（新設）、`pool_of`（新設）、`plan`（変更） |
| `domains/crossreview/drive.py` | 変更 | 区分を計画・次のラウンド・記録へ通す | `rounds_decide`・`store` | `drive` | `_plan`・`_next_slot`・`_round_record` の中の呼び出し（引数の追加のみ。関数の仕様には書かない） |
| `domains/crossreview/cli.py` | 変更 | `--round-pool` の名前の形を検査する | `settings` | `cli` | `_round_pool`（新設） |
| `domains/crossreview/cli_args.py` | 変更 | 引数 `--round-pool` を足す | — | `cli_args` | 引数の追加のみ |
| `domains/crossreview/settings.py` | 変更 | `RunConfig.round_pool`（既定 `""`）を足す | — | `RunConfig` | 欄の追加のみ |
| `progress/plan_runs.py` | 変更 | レビューの起動へ区分の名前を足す | `launch_scripts` | `plan_runs` | `pool_values`（新設。`rejection_values` を置き換えて消す） |
| `progress/invoke.py` | 変更 | 区分の名前に要る値を `StageRun` へ渡す | `plan_runs` | `invoke` | 呼び出しの置き換えのみ |
| `progress/run.py` | 変更 | 失敗の事象へ欠けを載せ、結果へ写す | `causes`・`result` | `run` | `_failed_with`（変更）、`_failed_gaps`（新設）、`_step_draft`・`_failed_report`（中身のみ。シグネチャ不変） |
| `progress/design_record.py` | 変更 | 承認の記録を回答待ちから読む | `stages`・`model` | `design_record` | `from_steps`（変更）、`held_record`（新設） |
| `progress/folding.py` | 変更 | 承認ゲートのステップが未了へ戻ったら手で終えた回答待ちを外す | `model` | `StepProgress` | `_void_gate`（中身のみ） |
| `progress/gate/finishing.py` | 変更 | 回答待ちへ承認の記録を載せる・組めなければ断る | `design_record` | `finishing` | `_finish_drafts`（変更） |
| `progress/gate/design.py`・`progress/gate/asking.py` | 変更 | 記録を取る呼び出しを `from_steps` の新しい引数へそろえる | `design_record` | `design`・`asking` | 呼び出しの置き換えのみ |

## 枠の区分でラウンドを数える

満たす決定（設計文書の決定の記録）: 決定 1 枠の区分で数える・決定 2 入り直しごとに枠を保証する・決定 3 同じ HEAD を回し直さない・決定 4 `--round-pool` だけを渡す。受け入れ条件 #5042 の 1〜6

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `pool_of` | `domains/crossreview/rounds_decide.py` | 新設 | `(row: Mapping[str, Any]) -> str` | ラウンドの記録の枠の区分を返す。`pool` を持たない記録は既定の区分 `""` |
| `in_pool` | `domains/crossreview/rounds_decide.py` | 新設 | `(rounds: Sequence[Mapping[str, Any]], pool: str) -> list[Mapping[str, Any]]` | 同じ区分のラウンドだけを、並びを保って返す |
| `plan` | `domains/crossreview/rounds_decide.py` | 変更 | `(rounds, pending, counts, reusable, pool: str = "") -> RoundPlan` | 通常・延長の使用数を `pool` のラウンドだけで数え、起動の扱いを決める。`reusable`（HEAD が変わっておらず、前回の結果をそのまま返してよいかの真偽値）の判定だけは `rounds` 全体の最後で決める |
| `next_slot` | `domains/crossreview/rounds_decide.py` | 変更 | `(plan_, done, number, extend) -> Optional[Slot]`（型は不変。`done` を区分のラウンドだけにする約束を足す） | 次のラウンドを返す。`number` は PR 全体の通し番号、`done` は区分のラウンド |
| `_round_pool` | `domains/crossreview/cli.py` | 新設 | `(value: Optional[str]) -> str` | `--round-pool` の名前の形（半角英数字・`.`・`-`・`_` の 1〜64 文字）を確かめ、省略は `""` |
| `pool_values` | `progress/plan_runs.py` | 新設 | `(run: StageRun, values: Mapping[str, route.Value]) -> dict[str, route.Value]` | レビューの起動 `{{review}}` の後ろに `--round-pool <工程の id>.g<世代>.r<戻し回数>` を足す。世代は、変更要求と開き直し（`retry`）で 1 ずつ増える工程の数で、戻し回数は、読み手役が文書を直してレビューへ戻した回数である。`rejection_values` を置き換える |

`plan` は、追加した引数 `pool` が既定値付きなので、`pool` を渡さない既存の呼び出しは変わらない。それでも「シグネチャを変える既存の関数」に数える（冒頭の数え方）。

起動の扱い `Start` の値は、`PENDING`（判定待ちのラウンドのやり直し）・`FIRST`（最初の起動）・`REUSE`（相手役を起動せずに前回の結果を返す）・`REJECTED`（変更要求の後の掛け直し）・`RERUN`（終わった後の掛け直し）・`RESUME`（途中で止まった後の再開）である。

- `plan`
  - 事前条件: `rounds` は PR 全体のラウンド（並び順は記録の順）。`pending` は判定待ちのラウンドの記録
  - 事後条件: `pool` が空なら、結果は今までと同じ。`pool` が空でなく、そのラウンドが 1 つも無ければ、`reusable` が真で最後が収束か責了のときだけ `Start.REUSE`、それ以外は `Start.FIRST`（`RERUN`・`REJECTED`・`RESUME` にしない。新しい区分は通常ラウンドから始めるため。設計文書の決定 2「入り直しごとに枠を保証する」）。判定待ちのラウンドがあれば区分に関わらず `Start.PENDING`（設計文書の決定 3「同じ HEAD を回し直さない」）
  - 副作用: 無い
- `_round_pool`
  - 事後条件: 返す値は `""` か検査を通った名前
  - 副作用: 無い
- `pool_values`
  - 事前条件: `pool_values` を呼ぶ時点で、`run.stage_id`・`run.generation`・戻し回数が最新の値になっている。この時点は、`plan_runs.write_findings` が打ち直しのたびに書き直す時点と同じである（設計文書の「未確認のまま残ること」の 3 つ目への答え）
  - 事後条件: `ndf cross-review run` を持たない起動（`workflow.launch.review` で差し替えたもの）と、レビューの起動を持たないプランには足さない。`--gate-rejections` は足さない（決定 4）
  - 副作用: 無い

`drive` の中の使い方（引数の追加のみ。仕様の表には載せない）:

- `drive._plan` は `rd.plan(..., pool=run.cfg.round_pool)` を呼ぶ。`--gate-rejections` を渡す起動は今のまま `Counts` に入れる
- `drive._next_slot` は `rd.in_pool(rounds, run.cfg.round_pool)` を `done` に渡し、`number` は PR 全体の `len(rounds) + 1` のままにする
- `drive._round` の `reserve_left(run.plan, rounds[:-1], slot)` と `first_extend` の `last` は、区分のラウンドだけで読む。ラウンドの記録を作る `_round_record` は、区分が空でなければ `pool` を書く
- 判定待ちの再開（`resumed_slot`）は、記録されたラウンドの区分で再開する。起動に渡された区分が違っても、その記録の区分の枠で数える

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_round_pool` | 名前の形が違う | 工程の外で手で打った誤り | `cli` の引数の検査 | 止める（`ValueError`） | レビューを始めずに終了コード 3・`precondition`・渡された値を挙げた文 | 何も書かない。直して打ち直せる |
| `plan` | 判定待ちの記録に `kind` が無い | `kind` の欄を持たない古い形の記録（11.0.54 までの状態） | `plan` の先頭 | 呼び出し元へ返す（`ValueError`。今のまま） | 今のまま `precondition` | 今のまま |
| `drive._next_slot` | 予備延長枠の残らない critical の修正 | 実装の誤り | `rd.next_slot` | 止める（今のまま `DriveStopped`） | 今のまま | 今のまま |
| `pool_values` | 区分に使えない文字が工程の id に入る | 工程の定義の誤り | `ndf cross-review run` が `_round_pool` で断る | 呼び出し元へ返す（レビューが `precondition` で止まる） | 工程が `precondition` の失敗で止まる | 工程の定義を直して打ち直す |

### 処理の手順

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `plan` | 判定待ちが残る | `Start.PENDING`（区分に関わらず） |
| `plan` | `pool` が空 | 今までと同じ（全ラウンドで数え、最後のラウンドで決める） |
| `plan` | `pool` あり・区分のラウンドが無い・`reusable` が真 | `Start.REUSE`（前回の結果を返す。相手役を起動しない） |
| `plan` | `pool` あり・区分のラウンドが無い・`reusable` が偽 | `Start.FIRST`（通常ラウンドから） |
| `plan` | `pool` あり・区分のラウンドが有る | 区分の最後のラウンドで今までどおり決める（`reusable` は PR の最後のラウンドの判定をそのまま使う） |

- 繰り返しの終わる条件: ラウンドを回す繰り返しは今までと同じ（枠が尽きるか収束）
- 計算量の注意: ラウンドの数はたかだか数十で、`in_pool` は全件を 1 度なめるだけ

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `pool_of`・`in_pool` | `rounds_decide.kind_of`・`_count` | `grep -n "def kind_of\|def _count" domains/crossreview/rounds_decide.py` | `kind_of` と同じ形（記録のキーを読み、無ければ既定）で並べる。区分を数える部分は新しく要る |
| `_round_pool` | `cli._gate_rejections` | `grep -n "_gate_rejections" domains/crossreview/cli.py` | 同じ位置・同じ形（`ValueError` で断る）。検査の中身は別なので使えない |
| `pool_values` | `plan_runs.rejection_values` | `grep -n "rejection_values" -r progress` | 呼び出しの位置（`invoke.py` の 1 か所）と `launch_scripts.runs_cross_review` の判定を引き継ぐ。足す引数が違うので置き換える |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `in_pool` | 区分の記録だけが並びを保って返る | `pool` を持たない記録が `""` に入る | — |
| `plan` | 既定の区分に通常 3 ＋延長 2 があっても、別の区分は `FIRST` で通常ラウンドの 1 回目が出る | 区分を渡さない起動は今と同じ結果。区分のラウンドが無く `reusable` が真なら `REUSE` | 判定待ちに `kind` が無ければ `ValueError` |
| `_round_pool` | 形の合う名前を返す | 長さ 64 と 65・`""` | 空白・`/`・日本語は `ValueError` |
| `pool_values` | 世代と戻し回数が名前に入る。`--gate-rejections` が足されない | 世代 0・戻し回数 0 でも名前を足す | 差し替えたレビューの起動には足さない |

## 失敗の事象へ欠けを載せる

満たす決定（設計文書の決定の記録）: 決定 5 止まったステップの欠けを失敗の事象へ載せる。受け入れ条件 #4857 の 1〜5

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `_failed_gaps` | `progress/run.py` | 新設 | `(cause: Mapping[str, Any], step: Optional[str], gaps: Any) -> list[dict[str, str]]` | `incomplete` の失敗の欠けの一覧を返す。`gaps` が 1 件以上の欠けを持てばその形を整えて返し、無ければ止まったステップと理由の欠けを 1 件補う。`incomplete` 以外の理由は空の一覧 |
| `_failed_with` | `progress/run.py` | 変更 | `(s, step, rev, cause, gaps: Sequence[Mapping[str, Any]] = ()) -> model.EventDraft` | 失敗の事象の下書き。`gaps` を payload のキー `gaps` へ載せる（空なら載せない） |

`_step_draft` は止まったステップの結果（`res.report` の `gaps`）を `_failed_with` へ渡し、`_failed_report` は事象の `gaps` を `_failed_gaps` で整えて `result.stopped` へ渡す（シグネチャは不変）。

- `_failed_gaps`
  - 事前条件: 無し
  - 事後条件: 理由が `incomplete` なら 1 件以上の欠けを返す。各欠けは `kind`・`name`・`reason` が空でない文字列
  - 副作用: 無い
- `_failed_with`
  - 副作用: 無い（事象の下書きを返すだけ。書くのは呼び出し元）

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_failed_gaps` | 欠けの形が不正（文字列でない・空） | 止まったステップの結果の誤り | `_failed_gaps` の整形 | 既定値で続ける（その欠けを捨て、残らなければ補う） | `wait`・`next` が `stopped`・`incomplete` と `gaps` を返す（終了コード 2 にならない） | 事象は書き換えない。打ち直せる |
| `_failed_report` | 古い事象が `gaps` を持たない | `gaps` の欄を持たない古い形の失敗（11.0.63 までに書かれたもの） | `_failed_gaps` | 既定値で続ける（補う） | 同上 | 同上 |

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| 事象 `failed` の payload キー `gaps` | 型 | 事象の payload（形は結果の形の `$defs/gap`） | キー無し（古い事象） |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `_failed_gaps` | プランの停止結果の `_stop_gaps` | `grep -rn "_stop_gaps" progress` | 補う欠けの形（`kind: "step"`・`name`・`reason`）は同じにして揃える。呼び出し先が違う（プランの内部と事象）ので関数は別にする |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `_failed_gaps` | `gaps` を持てばその内容を返す | `gaps` が空の一覧なら補う。`incomplete` 以外は空 | 形の不正な欠けを捨てて補う |
| `_failed_with` | `gaps` が payload に載る | 空なら載せない | — |

## 手で終えた回答待ちの承認の記録

用語: 「手で終える」は、工程の自動の流れを待たずに `ndf progress finish` で工程を終える操作である。「回答待ち」は、手で終えた工程が承認ゲートの人の回答を待つ状態で、記録する事象が `finish_held`、履歴を畳んだ状態が `held_finish` である。「承認の記録」は、承認資料に載せる「レビュー済みの文書の一覧（`reviewed`）」と「設計の単位の一覧（`design_units`）」をまとめた値である。

満たす決定（設計文書の決定の記録）: 決定 6 承認の記録を `finish` の時点で組む・決定 7 未了へ戻したら回答待ちも外す。受け入れ条件 #5039 の 1〜5

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `held_record` | `progress/design_record.py` | 新設 | `(held: Optional[Mapping[str, Any]]) -> Optional[dict[str, Any]]` | 手で終えた回答待ちの payload から、組んで載せた承認の記録を取り出す。無ければ None |
| `from_steps` | `progress/design_record.py` | 変更 | `(stage, done, held: Optional[Mapping[str, Any]] = None) -> dict[str, Any]` | 回答待ち `held` が記録を持てばそれを返し、無ければ今までどおり済んだステップの出力から組む |
| `_finish_drafts` | `progress/gate/finishing.py` | 変更 | `(a, v, read, held, judged=None, facts=None) -> tuple[list[EventDraft], list[str]]`（型は不変。回答待ちを書くとき、承認の記録を持つ工程では `design_record.build` の結果を payload の `design_record` へ載せる） | 手で終える事象の下書きを作る。承認の記録を組めなければ `model.Refused` |
| `StepProgress._void_gate` | `progress/folding.py` | 変更 | `(self, gate: str) -> None`（型は不変。承認ゲートのステップが未了へ戻るとき、同じゲートの `held_finish` も外す約束を足す） | 済んだ承認ゲートと後ろのステップを無効にする。手で終えた回答待ちがそのゲートのものなら外す |

`gate/design.py` の `outdated`・`answer_extra` と `gate/asking.py` の質問・承認資料の単位の欄は、`from_steps` に `run.step_progress(...).held_finish` を渡す呼び出しへ置き換える（引数の追加のみ）。

- `from_steps`
  - 事前条件: `done` は工程の済んだステップの出力
  - 事後条件: `held` が記録を持てば、組み直さずその記録（回答時・古さの確かめ・承認資料で同じ値になる）
  - 副作用: 無い
- `_finish_drafts`
  - 事前条件: 承認の記録を持つ工程（`design_record.applies`）で回答待ちを書くときだけ載せる
  - 事後条件: 載せた記録は、`--output` の `outputs.reviewed`・`outputs.design_units` から `finish` の時点で 1 度だけ組んだものである
  - 副作用: 無い（事象の下書きを返す。書くのは `_append_hand_finish`）

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_finish_drafts` | `reviewed`・`design_units` の欠け、`design_units.head` が `reviewed.head` と違う | 手で書いた出力の不足 | `design_record.build` | 止める（`model.Refused`。回答待ちを書く前） | `precondition`・足りない値の名前を挙げた文（`build` の文をそのまま使う） | 何も書かない。出力を直して打ち直せる |
| `from_steps` | 回答待ちも済んだステップの出力も記録を組めない | 出力の不足 | `design_record.build` | 呼び出し元へ返す（今までと同じ `model.Refused`） | 承認の質問は待ちのままか、理由つきで古い扱い（今のまま） | 今のまま |
| `_void_gate` | 外すべき回答待ちが無い | 流した工程 | `held_finish` が None | 既定値で続ける（何もしない） | 無し | 無し |

### 処理の手順

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `from_steps` | `held` が記録を持つ | その記録を返す |
| `from_steps` | `held` が無いか記録を持たない | `done` から `build` で組む（今まで） |
| `_void_gate` | 戻すゲートが `held_finish["step"]` と同じ | `held_finish` を外し、次の `next` が工程を初めから流す |
| `_void_gate` | 戻すゲートが違う | `held_finish` は残す（承認を待っている正しい回答待ちを外さない） |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `held_record` | `StepProgress.held_finish`・`design_record.TARGET_KEY` | `grep -n "held_finish\|TARGET_KEY" progress/*.py progress/gate/*.py` | `held_finish` はすでに事象の payload をそのまま持つので、新しい欄は要らず、キー `design_record` を読む 1 関数でよい。`TARGET_KEY` は回答の payload のキーで別物なので使えない |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `held_record` | 記録を持つ payload から取り出す | キーが無い・None | 辞書でない値は None |
| `from_steps` | 回答待ちがあればその記録を返し、無ければ済んだステップの出力から組む | 両方あれば回答待ちを優先する | 両方とも組めなければ `model.Refused` |
| `_finish_drafts` | `standard`・`legacy-refactor` で回答待ちの事象が `design_record` を持つ | 承認の記録を持たない工程では載せない | `reviewed` か `design_units` が欠ければ回答待ちを書かずに断る |
| `_void_gate` | 承認ゲートを未了へ戻すと `held_finish` が外れ、`next` を 2 回打っても `reset` の事象が増えない | 別のゲートを戻しても残る | — |
