# 開発ループ（`--loop`）: 棚卸しの順位から次のスプリントを機械で選び、レッドラインと止まる条件のときだけ止まってループの 1 回を続ける

## 目的

- **スプリントの境で人の手が止まらない。** `/goal /ndf:development-workflow --loop <名>` を 1 回起動すれば、NDF が
  「選ぶ → 設計 → 実装 → 検査 → デプロイ → 振り返り → 棚卸し → 次を選ぶ」を繰り返す。ループの 1 回のスプリントは `pace: auto` で組み、
  設計承認ゲート・リリース承認ゲートは `mvv-gate.py check` の判定だけで通る
- **人が手を止めるのはレッドラインと止まる条件のときだけである。** 設計承認ゲートで「従う」以外になった課題は人の判断待ちへ
  外して残りで続け、リリース承認ゲートで人へ戻したときだけ問う。予算・同じ失敗・着手できる課題が無い・MVV の外しか残らない・
  利用者の止める指示では、問わずに理由と再開のコマンドを残して止まる。止める指示は、人が送った停止からだけ置かれる
- **どのループの 1 回も後から追える。** 何を選び（外した課題と理由を含む）、承認ゲートでどう判定され、何の版を出し、いくら使い、
  なぜ止まったかが、ループの記録 1 か所に残る
- **`--loop` を付けない起動は今と同じに動く。** ループの記録を作らず、棚卸しの後に次のスプリントを始めない

例: マイルストーン「01 近い」の順位が上から #11・#12・#13 で、切り出しの境界が #12 のとき、今の実装は次のように動く。

| 順 | 起きること |
| --- | --- |
| 1 | `sprint-state.py loop start l20261025` が使ってよい条件を確かめ、`.ndf/loop/l20261025/loop.json` を作る（`status: new`） |
| 2 | `loop select` が `upkeep.py rank` を打ち、#11・#12 を「順位」で選び、#13 を「順位（切り出しの境界の外）」で外してループの 1 回目 を足す |
| 3 | conductor が `mode-materials.py` で材料を集めて課題ごとに判定表の行を選び、判定の根拠のファイルを渡した `loop sprint --judgments` が根拠からモード（`standard`）を決めて `sprint-state.py init`・`new sprint --pace auto`・`new close --pace auto` を打ち、`pipeline` を返す |
| 4 | #12 の設計が設計承認ゲートで「判定できない」。`loop lap --done` が #12 を人の判断待ちへ移し、課題の本文に `## 人の判断待ち（開発ループ l20261025）` を書き、残った #11 の判定の根拠でモードを決め直して、#11 だけの続きの `pipeline` を返す |
| 5 | 本番とまとめの後、`loop lap` がループの 1 回目 を `完了` で締め、止まる条件に当たらないので `ndf_next` を返す。ラッパーが次のセッションを起動する |
| 6 | 宣言の `loop.budget.laps` が 3 なら、3 周を終えた境で `budget_laps` に当たり、終了コード 3 と `[ndf-loop] stopped l20261025 budget_laps` の 1 行で止まる |

**手順は Skill が持つ。** ここに書き写さない。

| 何を | 正本 |
| --- | --- |
| `--loop` を受けたら手順を移す入口 | `development-workflow` の [SKILL.md](../../plugins/ndf/skills/development-workflow/SKILL.md) の「開発ループ（`--loop`）」 |
| conductor がループの 1 回ごとに打つ順・止まったときの出し方・人の判断待ちの答え方 | [references/loop.md](../../plugins/ndf/skills/development-workflow/references/loop.md) |
| `.ndf/pace.json` の `loop` 節の項目の表 | [references/pace.md](../../plugins/ndf/skills/development-workflow/references/pace.md) の「設定（`.ndf/pace.json`）」 |
| 引継ぎ文書の名 `loop-<ループ名>` | [references/handoff.md](../../plugins/ndf/skills/development-workflow/references/handoff.md) |
| 棚卸しの `quality` 節（品質の枠）の書き方 | `backlog-refinement` の [references/ranking.md](../../plugins/ndf/skills/backlog-refinement/references/ranking.md) |

この文書が扱うのは、`sprint-state.py loop` の副命令の契約、選定・止まる条件・再開の規則、ループの記録の形、
常に成り立つ条件、決定の理由、テスト観点である。

## 用語

定義は [用語集](../glossary.md) が正である（`.ndf/glossary.json` の `document`）。この文書で使う語は
「開発ループ」「ループの 1 回」「ループの予算」「止まる条件」「ループの記録」「品質の枠」「承認ゲート」「人の判断待ち」である。

## 対象範囲

| 扱う | 扱わない |
| --- | --- |
| `sprint-state.py loop` の副命令（`start` / `select` / `exclude` / `sprint` / `gate` / `answer` / `approve-mvv` / `lap` / `stop` / `status` / `get` / `list`） | 今の 1 スプリントの進め方（`normal` / `auto` / `fast`）の振る舞い |
| `.ndf/pace.json` の `loop` 節と `read_loop` | `mvv-gate.py` の判定の規則・レッドラインの定義・`boundary_paths` の既定（ループのために緩めない） |
| `supervise.py new close` の `--pace auto`・`--carry`・`--record-pr`、`new sprint` の `--designed` | 持ち越しをマシンをまたいで残す置き場（#1640） |
| `upkeep.py rank` の品質の枠（`.ndf/backlog.json` の `quality` 節） | Codex・Kiro・agy でのラッパーと同じ自動の切り替え（ラッパーは Claude Code だけ） |
| 引継ぎ文書の名 `loop-<ループ名>`（`handoff.py`） | このリポジトリの `.ndf/pace.json` でループを有効にすること（共通原則の C7。利用者が別に決める） |

ループは NDF の安定版の経路にあり、利用先のリポジトリでも働く。自動の切り替えは Claude Code のラッパー（`relay.py`）の
下だけで働く。ほかのランタイムとラッパーの外では、ループの 1 回の境とカットポイントで `ndf-next` を出して止まり、利用者が貼り直せば
同じループの 1 回から続く。`loop` 節の無いリポジトリでは何も変わらない。

## 背景

`/goal /ndf:development-workflow` は 1 スプリントの振り返り・棚卸しで終わっていた。次のスプリントを始めるには、人が順位を
読んで課題を決め、`/goal` の文面を書き直していた。止まる条件と選んだ理由は、会話ごとに手で書く `relay.md` のテンプレートの
文面にしか無かった。利用者の依頼（2026-10-25）は「振り返りと Issue の見直しの後、見直しの結果から次のスプリントを設定して
自動で始める」「`pace: auto` を基本とし、MVV のレッドライン以外で承認を一切求めない」「今の goal を決めた進め方も引数で
切り替えて残す」であり、#2089 で入れた（ndf 10.21.0）。

位置付けは Shapiro の 5 段階の Level 4（人は仕様と MVV の水準で関わり、後から確かめる）で、Level 5（dark factory）ではない。
MVV のレッドラインで人へ戻すという要求がそれを決める。

## 仕様

### 構成要素と責務

| 要素 | 責務 |
| --- | --- |
| [`sprint-state.py`](https://github.com/devbasex/ai-plugins/blob/30f9608fda36c712afac43fc3893ac6c038a0145/plugins/ndf/scripts/sprint-state.py) の副命令 `loop` | 入口。引数の解析と振り分けは [`lib/sprint_loop_cli.py`](https://github.com/devbasex/ai-plugins/blob/30f9608fda36c712afac43fc3893ac6c038a0145/plugins/ndf/scripts/lib/sprint_loop_cli.py)。`loop sprint` の `--` から後は解析せず `new sprint` へそのまま渡す。既存の副命令は変えない |
| [`lib/sprint_loop.py`](https://github.com/devbasex/ai-plugins/blob/30f9608fda36c712afac43fc3893ac6c038a0145/plugins/ndf/scripts/lib/sprint_loop.py) | `start`（使ってよい条件・再開）・`sprint`・`answer`・`approve-mvv`・`stop`・`lap`・`status`・`list` |
| [`lib/sprint_loop_select.py`](https://github.com/devbasex/ai-plugins/blob/30f9608fda36c712afac43fc3893ac6c038a0145/plugins/ndf/scripts/lib/sprint_loop_select.py) | 選定（`select` / `exclude`）。入力は `rank` の出力・記録・マイルストーンの説明と、環境変数 `NDF_LOOP_EXCLUDE` だけ |
| [`lib/sprint_loop_gate.py`](https://github.com/devbasex/ai-plugins/blob/30f9608fda36c712afac43fc3893ac6c038a0145/plugins/ndf/scripts/lib/sprint_loop_gate.py) | 承認ゲートで止まった done の扱い（`gate`。`lap --done` も同じに扱う）・続きの queue（残った課題でのモードの決め直しと、下がったときのステージの作り直しを含む）・まとめのステージ（`new close --pace auto`）の組み立て・ループの 1 回の締め |
| [`lib/mode_judgment.py`](https://github.com/devbasex/ai-plugins/blob/30f9608fda36c712afac43fc3893ac6c038a0145/plugins/ndf/scripts/lib/mode_judgment.py) | 判定表の順とモードの対応・判定の根拠のファイルの検査・スプリントのモードの算出・モードの決め直し。ファイルとプロセスに触れない |
| [`mode-materials.py`](https://github.com/devbasex/ai-plugins/blob/30f9608fda36c712afac43fc3893ac6c038a0145/plugins/ndf/scripts/mode-materials.py) | 課題の本文と設計文書から判定の材料（種類・公開インタフェースの変化・触るファイルの候補とそのテスト）を集め、`--out` で判定の根拠のファイルの下書きを書く。候補は code span とリンクの宛先からだけ取り、取れなければ 0 件と出す |
| [`lib/lap_close.py`](https://github.com/devbasex/ai-plugins/blob/30f9608fda36c712afac43fc3893ac6c038a0145/plugins/ndf/scripts/lib/lap_close.py) | ループの 1 回を締めるときに、スプリント状態と版の記録からループの 1 回へコピーする値（承認ゲート・版）を組む |
| [`lib/sprint_loop_record.py`](https://github.com/devbasex/ai-plugins/blob/30f9608fda36c712afac43fc3893ac6c038a0145/plugins/ndf/scripts/lib/sprint_loop_record.py) | 記録の読み書き（排他・原子的な書き込み・終わったループの 1 回の書き換えの拒否）・消費・止まる条件の判定・再開のコマンド・引継ぎ文書・`laps.md` の描画。外の世界（gh・`upkeep.py rank`・`supervise.py`）は `Env` の関数を通して呼び、テストで差し替える |
| [`lib/lap_cost.py`](https://github.com/devbasex/ai-plugins/blob/30f9608fda36c712afac43fc3893ac6c038a0145/plugins/ndf/scripts/lib/lap_cost.py) | ループの 1 回の費用と内訳を帳簿と報告から導く。帳簿を読めなければ報告の和を使い、ループの 1 回の締めを止めない |
| [`lib/run_environment.py`](https://github.com/devbasex/ai-plugins/blob/30f9608fda36c712afac43fc3893ac6c038a0145/plugins/ndf/scripts/lib/run_environment.py) | 実行環境の調査。読むだけで、読めない項目は `unreadable` に載せる |
| [`lib/pace.py`](https://github.com/devbasex/ai-plugins/blob/30f9608fda36c712afac43fc3893ac6c038a0145/plugins/ndf/scripts/lib/pace.py) の `read_loop` | `loop` 節を読み、既定（`LOOP_DEFAULTS`）を埋めて形を確かめる。`read_pace` は `loop` 節を検証しない |
| [`supervise_lib/sprint.py`](https://github.com/devbasex/ai-plugins/blob/30f9608fda36c712afac43fc3893ac6c038a0145/plugins/ndf/scripts/supervise_lib/sprint.py)・[`new_args.py`](https://github.com/devbasex/ai-plugins/blob/30f9608fda36c712afac43fc3893ac6c038a0145/plugins/ndf/scripts/supervise_lib/new_args.py) | `new close --pace auto` でまとめのステージだけを組む。`--carry`・`--record-pr`・`--loop`・`--lap`、`new sprint --designed` |
| [`handoff.py`](https://github.com/devbasex/ai-plugins/blob/30f9608fda36c712afac43fc3893ac6c038a0145/plugins/ndf/scripts/handoff.py) | 名の形（`NAME_RE`）に `loop-<名>` を持つ |
| `backlog-refinement` の [`upkeep_rank.py`](https://github.com/devbasex/ai-plugins/blob/30f9608fda36c712afac43fc3893ac6c038a0145/plugins/ndf/skills/backlog-refinement/scripts/upkeep_rank.py) の `quality_slot`・[`upkeep_rank_config.py`](https://github.com/devbasex/ai-plugins/blob/30f9608fda36c712afac43fc3893ac6c038a0145/plugins/ndf/skills/backlog-refinement/scripts/upkeep_rank_config.py) の `_parse_quality` | 品質の枠を取り、切り出しの境界から枠の分を除く |
| 既存のまま使うもの | `relay.py`（セッションの切り替え）・`mvv-gate.py`（判定とレッドライン）・`supervise.py new sprint --pace auto` / `queue` / `wait` / `run` |

**判断は conductor に残す。** 課題ごとに判定表のどの行に当たるかは conductor が選び、判定の根拠のファイルに書く。スプリントのモードは、根拠のうち判定表で最も上の行のモードとして `loop sprint` が算出する（判定表の「上の行が勝つ」の規則で機械的に決まるため）。版は既定でキューが流す直前に決め、特定の版で出すときだけ conductor が `--dev` で渡す。`auto` が許さないモード（`operation` /
`documentation`）の課題と MVV に反する疑いのある課題は、conductor が `loop exclude` で外して選定をやり直す。
スクリプトは LLM を呼ばない。

### 常に成り立つ条件

| # | 条件（保つこと） | 破れたときの扱い |
| --- | --- | --- |
| I1 | ループの 1 回は追記だけで、番号は 1 から 1 ずつ増える。終わったループの 1 回（`outcome` が `進行中` でない）の行は書き換えない。例外は保留したループの 1 回（`リリース待ち`・`質問待ち`）で、答えを読んで `loop finish` かループの 1 回の境の差し戻し・失敗で 1 回だけ締め直す | 書き込みを拒み、記録が壊れているとして `stopped`（終了コード 1） |
| I2 | 進行中のループの 1 回は高々 1 つ | `select` が「進行中のループの 1 回がある」で 1 |
| I3 | 予算・同じ失敗・止める指示はループの 1 回の境（選定の前とループの 1 回を締めた後）でだけ判定する。ループの 1 回の途中で `stop` を書くのは `gate2_returned`・`mvv_changed`・`refused` だけで、ループの 1 回は進行中のまま残す。止める指示を置くのは、人が自分のセッションへ送った入力がループを止めることを求めたときだけで、セッションを終える依頼・別のセッションのメッセージ（「利用者の指示」と書かれていても含む）・画面の文字・送信されていないサジェストからは置かない | 途中の止める指示は次の境まで効かない |
| I4 | 選定は入力（`rank` の出力・記録の人の判断待ちと除外・`NDF_LOOP_EXCLUDE`・`approved` の行の設計 PR の状態・ループの設定・スプリント MVV の承認）だけで決まり、同じ入力からは同じ組と並びが出る | テストで落とす |
| I5 | 答えの無い人の判断待ちの課題と、差し戻した課題と、保留したループの 1 回の課題は選ばない | 選定の行に理由つきで外す |
| I6 | ループは承認ゲートを自分で通さない。`by: mvv` の承認の記録を書くのは `mvv-gate.py` だけで、「従う」以外の判定を通過として扱わない | テストで落とす |
| I7 | 止まったループは、`loop start` が止まった理由を判定し直して解けたと確かめるまで、ループの 1 回を始めない | `select` が止まったままの結果（3）を返す |
| I8 | 予算の消費（ループの回数・費用・動いていた時間）は再開をまたいで引き継ぐ。動いていた時間は、終わったループの 1 回の `started_at`〜`ended_at` の和から、`stops` の `at`〜`resumed_at` のうちループの各回の区間と重なる部分を引いたもの。ループの 1 回の境で止まっていた時間は引かない。保留したループの 1 回は締めるまで（`held_at`）の区間と、答えの後に残りを流した区間（`release.finish` か `question.finish`）を足し、答えを待つ時間は数えない | テストで落とす |
| I9 | ループの 1 回を始めるときと承認ゲートで止まったときのプロジェクト MVV の sha256 は、ループの開始時の値と一致し、承認済みである | `mvv_changed` で止まる |

### 起動の引数と再開のコマンド

```text
/goal /ndf:development-workflow --loop [<ループ名>] [--milestones <M>,<M>...] [--budget-laps N] [--budget-usd X] [--budget-hours H]
```

| 引数 | 意味 | 無いとき |
| --- | --- | --- |
| `<ループ名>` | 記録の名前（英数字・`-`・`_`。先頭は英数字）。同じ名前の記録があれば再開する | `l<UTC の YYYYMMDD>` |
| `--milestones` | 選定の対象を絞る | 開いているマイルストーンすべて（`rank` の `order`） |
| `--budget-*` | 予算を上書きする。値は数か `default`（既定へ戻す指示。その単位を反映の時点の `loop.budget` の値、宣言が無ければ無制限へ戻す）。数でも `default` でもなければ引数の誤り（終了コード 2）で記録を変えない。変わったときだけ `budget_history` に `{at, from, to}` を 1 行足す。`to` の単位の値は数か `null`（無制限）である | `loop.budget` |

再開のコマンド（`ndf-next` の中身。`resume_command`）は
`/goal /ndf:development-workflow --loop <名> -- 終わり: [ndf-loop] stopped <名> の行を出したとき` である。
名前を必ず含め、`loop start --no-goal` で始めた記録（`goal: false`）では先頭の `/goal ` を付けない。`--` から後ろは
`/goal` の終わりの条件で、Skill は引数として読まない。

### 設定（`.ndf/pace.json` の `loop` 節）

```json
{"loop": {"enabled": false, "budget": {"laps": null, "usd": null, "hours": null}, "same_failure": 2, "max_issues": 3, "reorder_width": 0}}
```

| 項目 | 形 | 無いとき | 誤っているとき |
| --- | --- | --- | --- |
| `loop.enabled` | `true` だけが真 | 偽（ループを断る） | — |
| `loop.budget` | オブジェクト。`laps`・`usd`・`hours` の正の数か `null`（bool は不可）。書かない単位と `null` は無制限で、数を書いた単位だけが効く。ほかのキーは不可 | すべて無制限 | `PaceError` |
| `loop.same_failure` / `loop.max_issues` | 1 以上の整数（bool は不可） | 2 / 3 | `PaceError` |
| `loop.reorder_width` | 逆転の幅。残りの枠の数を超えて並べ替えの対象にする候補の件数。0 以上の整数（bool は不可） | 0（並べ替えをしない） | `PaceError` |

`loop.release_pending_max` は読まない。書いてあっても断らない。`PaceError` は `loop start` だけを断る。`read_pace` を使う `fast` / `auto` / `check-trigger` / `mvv-gate` は節の誤りの
影響を受けない。

### 副命令の契約（`sprint-state.py loop`）

結果は既存と同じ 1 行の JSON（`tool: sprint-state`）。終了コードは 0 = 進める / 1 = 断った・呼び出しの順の誤り /
3 = 止まる条件に当たった（`step_result` の「正常な否定の結果」。失敗ではない）。1 と 3 は `metrics.status` の
`refused` / `stopped` でも見分ける。4 は `merge-when-green` が使っているため使わない。

| 副命令 | 主な入力 | 0 のときの `metrics` | 1 / 3 |
| --- | --- | --- | --- |
| `start [<名>] [--milestones] [--budget-*] [--no-goal]` | `loop` 節・`auto` 節・プロジェクト MVV・記録 | `status`（`new` / `resumed` / `in_lap`）・`next`（`in_lap` は引継ぎ文書の「次にやること」を指す。`resumed` は `loop select` か、止まった理由ごとの続き） | 1 = 使ってよい条件に当たらない（`items` に理由、`next` に `/ndf:development-workflow #<課題>`。記録を作らない）/ 3 = 止まった理由が解けていない |
| `select <名>` | `upkeep.py rank`（その場で打つ）・マイルストーンの説明・記録・並列開発計画の依頼の答え（待たずに読む） | `status: selected`・`selected`・`excluded`・`milestone`・`rank_digest`（候補 0 件で見直しを挟むときは `status: review_first`・`next`。答えの届いた保留したループの 1 回があれば `status: finish`・`lap`・`pipeline`） | 1 = 進行中のループの 1 回がある・`rank` が 0 と 20 以外を返した / 3 = 止まったまま・境の判定で止まった・`no_issue` / `outside_mvv` / `waiting_only` |
| `exclude <名> <課題> --reason <文>` | 選定の後・`sprint` の前の進行中のループの 1 回 | `select` と同じ形（選定をやり直す） | 1 = スプリントを組むループの前の 1 回が無い / 3 = すべて外れた（そのループの 1 回を取り下げ、除外の行は残す） |
| `sprint <名> --judgments F [--mode M] [--dev V [--prod V]] [-- <new sprint に足す引数>]` | 進行中のループの 1 回の選定・判定の根拠のファイル・ループの前の 1 回の `refine.deferred` | `status: sprint`・`mode`（算出したモード）・`judgments`（課題の番号 → 判定表の順）・`state_path`・`out`・`manifest`・`close_command`・`queue`・`pipeline`（出し直しの指摘を持つ課題は、すべてのループの記録から回を集めて `<ループの 1 回のディレクトリ>/revise-<課題>.json` へ書き、`new sprint --revise-note` で渡す。読めなかったループは `items` に `skipped_loop` で出る） | 1 = 進行中のループの 1 回が無い・設計承認ゲートの後のループの 1 回・`--dev` なしで `--prod` を渡した・判定の根拠のファイルが無い・読めない・根拠が契約に合わない・`--mode` が算出したモードと違う（何も変えずに断る。根拠の理由は `items` に 1 件ずつ） / 2 = `--judgments` を渡さない（引数の誤り） / 3 = `init`・`new sprint`・`new close` のどれかが断った（`refused`） |
| `gate <名> --done <D>` | 承認ゲートで止まった done・`mvv-gate.jsonl`・スプリント状態 | `status: continue`・`gate: 1`・`waiting`・`pipeline`（残りで続く）、またはループの 1 回を締めて `ndf_next` | 1 = 組んだループの 1 回が無い・done に承認ゲートが無い / 3 = `gate2_returned`・`mvv_changed`・続きを組めない（`refused`）・締めた後の境の判定 |
| `answer <名> <課題> --approved\|--rejected\|--revise --note <F> [--pr N]` | 答えの無い人の判断待ちの行 | `status: answered`（`--revise` は行に `note` と `revise_count` を書き、課題の本文の節 `## 出し直しの指摘の履歴` へ 1 回分を追記する） | 1 = 待っていない課題・指摘ファイルを読めない |
| `finish <名> <ループの 1 回> --done <D>` | 保留したループの 1 回・残りの工程の done | `lap` と同じ（ループの 1 回を `完了` か `失敗` で締め直す。質問待ちの続きがリリースの依頼で止まれば `リリース待ち` へ移す） | 1 = 保留したループの 1 回でない（締め直しは 1 回だけ） / 3 = 境の判定で止まった |
| `pending <名>` | 記録・依頼の答え | `status: finish`・`lap`・`pipeline`（答えの届いた最も古い保留したループの 1 回の残り）か `status: none` | — |
| `hold-question <名> --ref <依頼> --plan <P> --step <S> [--parallel <計画名>]` | 進行中のループの 1 回 | `lap` と同じ（ループの 1 回を `質問待ち` で締めてループの次の 1 回へ） | 1 = 進行中のループの 1 回が無い / 3 = 境の判定で止まった |
| `approve-mvv <名> --milestone M` | マイルストーンの説明 | `status: approved`（`sprint_mvv_approvals` に `{milestone, sha256, at, by: user}`） | 3 = 説明に `## Mission` / `## Vision` / `## Value` がそろわない |
| `lap <名> [--failed] [--done D] [--deferred-issues N...]` | スプリント状態（`update` を内で打つ）・done・upkeep の記録 | `status: continue`・`ndf_next`（`ndf-next` のブロック） | done に承認ゲートがあれば `gate` と同じ / 1 = 進行中のループの 1 回が無い / 3 = 境の判定で止まった |
| `stop <名>` | — | `path`（`.ndf/loop/<名>/stop` に時刻を書く） | — |
| `environment [--root] [--json]` | 動く場所・CPU・メモリ・計画の状態 | 実行環境の報告（`place`・`cpus`・`memory_gib`・`lanes`・`plans`・`candidates`・`current`・`reason`・`unreadable`）。宣言を書かない | 読めない項目は `unreadable` に載せ、終了コードは 0 |
| `status <名> [--json]` / `list <名> [--json]` | 記録 | `status`・`consumed`・`budget`・`waiting`・止まっていれば `stop` と `stop_line` / ループの 1 回の一覧（何周目・選んだ課題・版・費用・秒・結果・止まった理由・後へ回した Issue） | 1 = 記録が無い。`--json` が無ければ文で出す |
| `get <名> [--field <JSON Pointer>]...` | 記録 | 読むだけで、続けてよいかを判断しない。`status` と同じ `metrics` と、次の操作（止まっていれば止まった理由と再開のコマンド、人の判断待ちがあれば待っている課題と `answer`、答えの無い保留したループの 1 回があればその回）を `next` に返す。`--field` を渡すと、ループの記録を根にした値だけを `metrics` に返す | 0 = 読めた（`ok`）。2 = 読めない・指し先の書き方の誤り。3 = 記録が無い |

**1 つのループ名を進めるのは、1 つのランタイムのセッション（Claude Code・Codex）だけである。** 利用者が答える副命令（`answer`・`approve-mvv`）と
読むだけの副命令（`status`・`get`・`list`・`environment`）を除く副命令は、副命令の本体の前に持ち主の鍵 `supervise.loop:name=<名>` を単位 `session` で取る。
同じセッションの副命令は持ち主を継いで通る。別のセッションに生きた持ち主がいれば `stopped`・終了コード 3 で止まり、`lease` に持ち主の実行の識別子・pid・
最後に動いた時刻を出す。ランタイムのセッションの外では、鍵を取る副命令は `stopped`・終了コード 1 で止まる。`stop` と `finish` は鍵を返し、
セッションの外でも本体を走らせる（`lease.outcome` は `no_session`）。持ち主の記録の形は
[ndf-run-state-owner-and-sweep.md](ndf-run-state-owner-and-sweep.md) の「持ち主の記録」にある。

**止まった結果は形が決まっている。** `items` は `[{condition, values, resume}]`、`metrics` は `status: stopped`・`stop`・
`stop_line`（`[ndf-loop] stopped <名> <condition>`）・`consumed`。止まるたびに引継ぎ文書の「次に実行するコマンド」を
再開のコマンドへ置き換える。

**`ndf_next` はループの 1 回を締めて続くときだけ返る。** 止まったときは返らない。conductor は `ndf-next` のブロックを出さず、
`stop_line` を最後の行に写す（手順は `loop.md` の「止まったとき」）。

### 選定（`select` / `exclude`）

マイルストーンを `rank` の `order` の順（`--milestones` で絞ったときはその中だけ）に見て、1 件でも選べた最初の
マイルストーンで決める。1 つのスプリントは 1 つのマイルストーンから組む。選定の前に、環境変数 `NDF_LOOP_EXCLUDE`（`,` か空白で区切った
課題の番号。番号でない語は読まない）の課題を、そのループの 1 回の `excluded` へ理由「別の実行が持つ課題」で足す（同じ番号とループの 1 回の行が
あれば足さない）。Factory の実行の制御が、同じリポジトリの別の実行が持つ課題を渡す口である。

1. 候補は、切り出しの境界（`boundary.number`）までの行（境界が無ければ先頭から `max_issues` 件。人の判断待ち・保留したループの 1 回・前提の課題の実装待ちの
   行は件数に数えない。`boundary.empty` なら 0 件）、大きい課題の枠が当てたとき（`large_slot.status` が `当てた`）の `large_slot.slice`、品質の枠の課題（`quality_slot.issues`）である
2. 説明にスプリント MVV（`## Mission` / `## Vision` / `## Value`）があり、その sha256 が `sprint_mvv_approvals` に無い
   マイルストーンは、候補をすべて「スプリント MVV が未承認」で外す
3. 候補ごとに外す理由を順に見る: 「人の判断待ち（開発ループ <名>）」（並列開発計画のレーンで、前のループの答えのまだの行が問いの一覧へ出る課題）→「人の判断待ち（棚卸し）」（`waiting_decision`）→「人の判断待ち」（答えの無い行）→
   「差し戻し」（`rejected`）→「設計 PR がマージ待ち（<マージの結果の理由>）」（`approved` で `merged_at` が無く、`gh pr view` が `MERGED` でない。
   `MERGED` なら `merged_at` を足して以後打たない。宛先が本番の設計 PR は「設計 PR の宛先が本番（リリース承認ゲートで人がマージする）」）→ このループの 1 回の `excluded` の理由 →
   「前提の課題の実装待ち（#<番号> …）」（`rank` の行の `prerequisites`。見積もりの記録と並列の組が宣言した、閉じていない
   前提の課題の番号を昇順で載せる。サブイシューの関係だけでは前提にならない。前提の課題が同じループの 1 回に選ばれていても外す）→
   「ループの 1 回の中で起票された」（ループの 1 回の `created`）→「容量（尺度を超える）」→（答え待ちの停止の範囲だけ）
   「答え待ちの停止の範囲（新しい承認を生む作業）」（設計を要る課題。分類は `loop sprint` が設計のステップを置く規則と同じ `design_issues`）。
   この範囲で始めたループの 1 回は `hold_only: true` を持ち、`loop sprint` は設計を要る課題があれば終了コード 2 で断る
4. 外れなかった候補に `max_issues` 件の枠を、先頭に選ぶ課題（直して出し直す課題・デプロイの直し・承認とマージが済み、その後のループの 1 回でまだ
   選ばれていない設計の課題）、品質の枠の課題、順位の順に割り当てる。業務時間（進め方の宣言の `business_hours`）の外は、承認した設計 →
   設計を要る課題 → 設計の要らない課題の順に割り当てる。選んだ行の理由は「承認した設計」「直しの先頭」「品質の枠」「順位」の
   どれか、枠からあふれた行は「容量」で外す。ループの 1 回は判定の結果を `hours` に残す。
   逆転の幅（記録の `reorder_width`）が 1 以上なら、先頭に選ぶ課題と品質の枠の課題（業務時間外は先頭に選ぶ課題だけ）を重なりを見ずに取った後、
   残りの枠を「残りの枠の数＋逆転の幅」件の窓の中で、触る場所の見込みが既に取った課題と重ならない課題から埋め、枠が残れば取らなかった候補を
   枠の順に戻して埋める。境界が無いときの候補は `max_issues` に逆転の幅を足した件数まで取る。見込みの出し方は `lib/touch_estimate.py` にあり、
   設計の結果の表 → マイルストーンの説明の `### 並列の組（見込み）` の表 → 課題の本文の順に、見込みが出た最初の出所だけを使う
5. 選べたら、そのマイルストーンの候補でない行を「順位（切り出しの境界の外）」で外した行として足す。外した行も
   `selection` に載せ、`rank` の `metrics.digest` を `rank_digest` に書く。スプリント MVV があればループの 1 回のディレクトリの
   `mvv.md` に写し、`loop sprint` が `sprint-state.py init --mvv` へ渡して承認ゲート `MVV` の記録を状態へ写す
6. どのマイルストーンでも選べず、候補が 0 件なら `no_issue`、候補があってすべて外れたなら `outside_mvv` で止まる
   （`values` は対象のマイルストーンか理由ごとの件数）。候補が 0 件のときは、ループの前の 1 回を締めてから見直しを挟んでいなければ止まらずに `status: review_first` を返し、
   `next` に見直しの起動の判定（`upkeep.py depth due review --no-issue`）・見直し・選定のやり直しを置く。見直しの後も 0 件なら `no_issue` で止まる
   （`lib/sprint_loop_select.py` の `review_first`。#2315）。答えを待つ作業（保留したループの 1 回か、オーガナイザーへ送った答えの無い設計の承認）が
   残るときは、見直しを挟まず `waiting_only` で止まる（下の「保留したループの 1 回（並列開発計画のレーン）があるときの境の順」）

`rank` の 20（段階の欠けた課題がある）は、欠けた課題が `rows` に載らないだけなので続ける。

### ループの 1 回のスプリントとまとめのステージ（`sprint`）

`loop sprint` は、どの書き込みよりも前に判定の根拠のファイルを検査する。根拠は課題ごとに `{number, row, mode, condition, files}` を持つ。
選んだ課題のすべてに根拠が 1 件ずつあり、選んでいない課題の根拠が無く、順（`row`）が判定表の 1〜5 で `mode` がその行のモードと一致し、
当たった条件の文（`condition`）と触るファイル（`files`）が空でないことを確かめる。`documentation` の根拠と他のモードの根拠が混ざるときは、
混ざった課題の番号をモードごとに並べて断る（conductor は `loop exclude` で一方を外す）。どれかに反すれば終了コード 1 で断り、記録を変えない。

通れば、ループの 1 回のディレクトリ（`.ndf/loop/<名>/lap-<n>/`）に状態ファイル `state.json` を置き、算出したモードで次の 3 つを順に打つ。

| 打つもの | 契約 |
| --- | --- |
| `sprint-state.py init <state> --name <名>-<n> --pace auto --issue ... [--dev V --prod V] --goal <再開のコマンド> [--mvv mvv.md --milestone M]` | `loop sprint` の `--dev` を省くと `--dev`・`--prod` を渡さない。`--dev` だけを渡せば、本番の版は開発版の接尾辞を外した版 |
| `supervise.py new sprint --pace auto --issue <選んだ課題> --design <承認済みでない課題> [--designed <approved の課題>] ... [<-- の後の引数>]` | `loop answer --approved` で答えた課題は設計のプランを作らず、設計の結果のステージが設計 PR の設計の結果を読む。`loop sprint` の `--dev` を省くと `--version` を渡さず、キューが流す直前に次に空いている開発版を決める（[ndf-release-version-at-run-time.md](ndf-release-version-at-run-time.md) ） |
| `supervise.py new close --pace auto --issue <選んだ課題> --state <state> --loop <名> --lap <n> [--carry <差分の棚卸しを最後に走らせたループの 1 回の refine.deferred>] [--milestone M]` | まとめのステージ（確定仕様化 → Pull Request →（起動する回だけ）振り返り → 棚卸し → マージ → 課題を閉じる。#2228）だけを組む。最終の検査・開発版・本番は置かず、`fast` 節を読まない |

`pipeline` は、最初のステージの queue の最後に `--then <まとめのプラン>` をつなぎ、`supervise.py wait <D>` →
`loop lap <名> --done <D>` を続けた 1 行である。手で行うステージか別の queue のステージが残るときは、それを終えてから
まとめを流す文になる。

`new close` に足した引数の契約:

| 引数 | 意味 | 無いとき |
| --- | --- | --- |
| `--pace auto` | まとめのステージだけを組む（上の表） | 今の形（`fast` のスプリントの終わり）。出力は変わらない |
| `--carry N...` | 棚卸しのステップの指示へ、差分の棚卸しを最後に走らせたループの 1 回の持ち越しを `--add` で渡す（走らせなかった回は棚卸しの要約を空にして `skipped` の印を付けるため、その値を写さない） | 指示は今のまま |
| `--loop <名>`・`--lap <n>` | 棚卸しの深さの記録のステップ（`depth record --depth diff`）へ開発ループの名前とループの回の番号を渡す。開発ループのまとめの組み立て（`build_close`）は常に渡す | 深さの記録の行の `loop`・`lap` は空 |
| `--record-pr N` | 課題を閉じるステップ（`sprint-close.py --record-pr`）へ本番の記録の Pull Request を渡す | 経路がすべて届けない経路なら `0`、それ以外は経路にかかわらず `{queue_record}` を残し、queue がまとめを流し始める時点に GitHub の参照からリリース記録の PR を探して埋める（#2230） |

ループは `--record-pr` を渡さない。リリース承認ゲートの承認の後にまとめを組み直すときも渡さない（`stop.values.pr` が指すのは検査のスプリント PR で、記録の PR は別にある）。

組んだ後、ループの 1 回に判定の根拠（`judgments`）・モードの決定の 1 件目（`mode_decisions`。`trigger: loop sprint`）・`--` の後の引数（`sprint_extra`）を書く。
続けて選んだ課題ごとに `projects-sync.sh <課題> mode <モード>` を打ち、課題の本文の「進行」の `モード:` の行に書く。書けなくても止めず、`items` に `note` で載せる。

### 承認ゲートで止まったとき（`gate`、`lap --done`）

| 止まった所 | 扱い |
| --- | --- |
| どこでも、プロジェクト MVV が開始時と違う・未承認 | `mvv_changed` で止まる |
| 設計のプラン（設計承認ゲート）。判定が「従う」以外・`boundary` が空でない・機械のチェック・判定を読めない | 計画の課題を `waiting` へ移し（`{number, reason, verdict, basis, boundary, gate: 1, pr, lap, at, report, state, stamp}`。`pr` は報告の設計 PR、判定は `mvv-gate.jsonl` のその PR の最後の行、`stamp` は問いの時点の設計 PR の先頭のコミット（承認した先端））、課題の本文の節 `## 人の判断待ち（開発ループ <名>）` を書き直す。出し直しの指摘を持つ課題は、移す前に設計文書の節 `## 出し直しの指摘への対応` を設計 PR の本文へ写して項目と突き合わせる。欠けがあれば、行を自動の出し直し（`answer: revise`・`by: auto`・`missing`）にして人へ問わず、依頼も送らない。直前の出し直しが自動のとき（人の出し直し 1 回につき 1 回まで）と表を読めないときは、理由を添えて人へ問う。設計が完了も承認ゲートもしなかった課題は続きから外す。残った課題（`issues_kept`）で、設計承認ゲートの後のステージから外した課題だけの計画を除き、共通の計画の `課題` と `closes` からも外し、まとめを組み直して最後の `--then` につなぐ |
| 同上で残った課題がある（モードの決め直し） | 判定の根拠を持つループの 1 回は、残った課題の根拠だけからスプリントのモードを決め直す。モードが同じなら上の続きを組む。下がったら `supervise.py new sprint --pace auto --issue <残り> --mode <新しいモード> --designed <残り> --out <ループの 1 回のディレクトリ>/sprint-<k>`（記録の版・`outside_plan`・`sprint_extra` を渡し直す）で設計の結果から本番までのステージを作り直し、まとめも新しいモードで組む。組めてから `mode`・`manifest`・`dev_plan`・`prod_plan`・`sprint_command` を書き換え、`mode_decisions` に `trigger: 設計承認ゲート` の 1 件を足し、残った課題の本文の `モード:` の行を書く。残った課題の根拠が記録に無い・モードが上がる結果になるときは続きを組めない扱いにする。根拠を持たないループの 1 回（判定の根拠を導入する前に組んだもの）は決め直さず、決定も足さない |
| 同上で残りが無い | ループの 1 回を `人へ戻した`（設計が完了しなかった課題があれば `失敗`）で締め、境の判定へ進む |
| 同上で続きを組めない | `refused`（`step: 続きの queue`）で止まる |
| 設計承認ゲート以外（リリース承認ゲート） | 判定の写しをループの 1 回へ足し、止まった計画を `gate2_plan` に控え、`gate2_returned`（`values: {pr, verdict, reasons}`）で止まる。本番は出さない |
| リリースの依頼のプラン（フェーズ `リリースの依頼`。並列開発計画のレーン） | リリース承認ゲートとして止まらず、ループの 1 回を `リリース待ち` で締める。`release` に依頼のプラン・依頼の記録（`work/request.txt`）・依頼の id・計画名・同じ queue の残りのステージ・まとめのプラン（`close_plans`）を残し、まとめは流さない。境の判定へ進む |

リリース承認ゲートの答えは、止まった時刻より後の、ループの 1 回の状態の `リリース承認ゲート` の利用者の記録（`by` が `mvv` でない）と
`gate-rejections.jsonl` の差し戻しのうち最新のもので決める。

`loop answer --approved` は、まず行の承認した先端（`stamp`）と設計 PR の今の先端を比べる。違いが取り込みのコミットだけ（`gate1_requests.merge_only`）なら、`stamp` を今の先端へ書き換えて当てる。それ以外の違い・行に承認した先端が無いときは、答えを当てずに
`stamp` を今の先端へ書き換え、`status: regated` で返す（新しい先端を見てから答え直す）。同じなら
`sprint-state.py gate <そのループの 1 回の状態> 設計承認ゲート --by user --outcome approved [--pr N]` を内で打ち、続けて承認した設計のマージ
（`design_pr_merge.merge_approved`。承認した先端のままで必須の検査が緑の設計 PR を、検査の完了を待たずに `--no-cleanup` で宛先へマージする。
宛先が本番チャネルに当たるか決められない設計 PR はマージしない）を 1 回試み、結果を行の `merge` に、マージできたら `merged_at` を書く。
終了コードは、マージできたときもできなかったときも 0 で、`summary` に結果を添える。`--rejected` は `--outcome rejected` で差し戻しの記録を残し、マージを呼ばない。
どちらも課題の本文の節を書き直す。

### 止まる条件と再開

ループの 1 回の境の判定（`boundary_stop`）は次の順で、最初に当たったものを止まった理由にする。判定に使った値は `values` に残す。

| 順 | `condition` | 判定 | `values` |
| --- | --- | --- | --- |
| 1 | `user_stop` | `.ndf/loop/<名>/stop` がある | `{at}` |
| 2 | `mvv_changed` | プロジェクト MVV が未承認か、sha256 が開始時と違う | `{started, now}` |
| 2 の次 | `answer_hold` | 並列開発計画のレーンで、止める指示のファイルが自分を範囲に含み、承認の要らない候補（設計を要らない課題。承認した設計など）が選べない。範囲に入っているかは保留したループの 1 回の残りを流した後に読み、範囲なら選定が設計を要る課題を理由「答え待ちの停止の範囲（新しい承認を生む作業）」で外す。読めないファイルは止める指示なしと読む | `{plan, scope, count, limit}` |
| 3 | `same_failure` | 終わったループの 1 回を新しい順に見て、`失敗` のループの 1 回が同じ `failure` の鍵で `same_failure` 回以上続く。`完了` のループの 1 回で数え直す。`same_failure` で止まった後の最後の再開（`resumed_at`）より前に始まったループの 1 回は数えない。ほかの理由の再開は区切りにしない | `{key, count}` |
| 4 | `budget_laps` / `budget_usd` / `budget_hours` | 終わったループの回数・`cost` の和・動いていた時間（I8）が、数を書いた予算以上。`null` の単位では立たない（境の判定と再開の判定は同じ `over_budget` を読む） | `{consumed, budget}` |

**保留したループの 1 回（並列開発計画のレーン）があるときの境の順。** `user_stop`・`mvv_changed` はすぐ止まる（`answer_hold` は待たずに止まる条件に入れず、答えの届いた残りを流した後の選定で決める）。次に依頼の答えを古い順に読む:
オーガナイザーへ送った設計の承認の答え（承認ならラベル `design-approved` と `loop answer --approved` と同じ記録、直して出し直すなら指摘、
やらないなら差し戻し。先頭が取り込みのコミットだけで動いていれば当て、ほかの動きなら新しい先端で問い直し、読んだ答えは区分 `unmatched` の知らせで 1 回だけオーガナイザーへ戻す）→ `リリース待ち` の `rejected`（`人へ戻した` で締め、`fixes` に課題と理由を足し、ループの次の 1 回で先頭に選ぶ）・`failed`
（`失敗` で締め、鍵は `{issues, kind: リリース, step: リリースの失敗}`）→ 最も古い `released` の `リリース待ち` か答えの届いた `質問待ち`
（`status: finish` と残りの `pipeline` を返し、新しいループの 1 回を始めない）。次のデプロイへ回した知らせ（`defer-<依頼>`）だけなら `リリース待ち` のまま。
続けて、承認済みで未マージの設計 PR ごとに、前のマージの結果に応じた手を 1 回だけ打つ（未試行・検査が緑でない・取り残し・基盤待ちは承認した設計のマージを呼び直す。
先端が動いた・承認した先端が無いは新しい先端で問い直す（取り込みのコミットだけの動きは承認を引き継いでマージし直す）。衝突は設計の worktree で `merged-steps.py base-sync --pr <PR> --push` を打ち、
先端が取り込み以外で進めば問い直す。権限の不足など時間で解けない結果・同じ分類の未緑が 3 ループの 1 回続いた・基盤待ちの再実行が同じ承認した先端で 3 回に達した
ときは、承認した先端のまま理由を添えて利用者へ問い直す。宛先が本番の設計 PR はマージせず、`gh pr view` の状態だけを読む）。
マージ済みになった設計 PR には `merged-steps.py cleanup <PR>` を打つ。この手は保留したループの 1 回が無いときも選定の前に打つ（`settle_approved_designs`）。
並列開発計画のレーンは続けて、依頼の id を持たない自分の行の依頼を送り直し、前のループの答えのまだの行をオーガナイザーへ送る（読めなかったループは選定の結果の `items` に `skipped_loop` で出る）。
その後、3・4 に当たって答えの無い保留したループの 1 回があれば
先に `waiting_only` で止まる。保留したループの回数では止まらず、待ちを抱えたままループの次の 1 回を選ぶ。選べる課題が無く、保留したループの 1 回かオーガナイザーへ送った答えの無い設計の承認があれば、`no_issue` /
`outside_mvv` と見直しの代わりに `waiting_only` で止まる（`values: {why, pending, waiting}`）。

選定の時点では `no_issue` / `outside_mvv` / `waiting_only`、ループの 1 回の途中では `gate2_returned` / `mvv_changed` / `refused`
（`{step, exit, summary}`）が加わる。`stop` は `{condition, values, lap, at}` の形で、解けたら `resumed_at` を足して
`stops` へ移す。

失敗の鍵は、スプリント状態の計画の行のうち結果が `まだ`・`流さなかった`・`完了`・`関門` でない最初の行の
`{issues, kind, step}` である。理由の文は含めない。`loop lap --failed` で締めて該当の行が無ければ
`{issues: 選んだ課題, kind: ループの 1 回, step: conductor}` にする。ループの 1 回は、`--failed`・done に完了でも承認ゲートでも流さなかったでもない
結果がある・done に差し込みを埋められずに流さなかった計画（`unfilled`。記録の PR が見つからないまとめなど。#2230）がある・失敗の鍵がある、のどれかで `失敗`、ほかは `完了` で締まる。ただし、そのループの 1 回でバージョンをリリースした事実があれば、手順の失敗があっても `完了` で締め、失敗は理由に添えるだけにする（`ndf.domains.loop.lap_decide`）。リリースまで届いた回を後の手順の 1 つの失敗で `失敗` と記録すると、ループの記録と実際のリリースが食い違うためである（#2963「supervise のステップの遷移の判断を耐久の起動から切り離す」の組み直しで決めた）。

`loop start` の再開は止まった理由ごとに次のとおりである。

| 止まった理由 | 解けたかの見方と、その後 |
| --- | --- |
| `user_stop` | ファイルを消して解ける |
| 予算 | 再開の引数で上書きした予算で判定し直す。まだ予算以上なら 3 |
| `same_failure` | 再開の起動そのものを解けた印とし、失敗の数を数え直す |
| `gate2_returned` | 答えが無ければ 3。差し戻しならループの 1 回を `人へ戻した` で締める。承認なら `next` に、止まった計画を経路に合うステップ（雛形の本番は `--from bump`、経路 merge は `--from promote-approved`、マージで止まった計画は `--from merge-approved`）から `supervise.py run` で続け → 同じ queue の残りのステージ → `--record-pr` なしで組み直したまとめ（`{queue_record}` を持つ）→ `wait` → `loop lap` の 1 行を載せる。続けるステップが無い計画は、手で行う本番を先に示す |
| `refused`（続きの queue） | 人の判断待ちへ移した課題を戻さず、残した課題で続きを組み直す。組めなければ 3 |
| `refused`（ほか） | `next` に同じループの 1 回での `loop sprint --judgments <判定の根拠のファイル>` のやり直しを載せる（conductor が判定の根拠を確かめて渡し直す。載せる 1 行は `--dev` を求めない） |
| `mvv_changed` | 解けない。新しい名前でループを始め直すよう示す（開始時の値を今の値へ置き換えない） |
| `waiting_only` | 再開そのもの（答えを送ったオーガナイザーが `relay.py restart` で起こす）で解け、次の `select` が答えを読み直す |
| `answer_hold` | 範囲の外へ戻ると耐久ワークフローが、範囲の中でもこのレーンの依頼に答えると答えを受けた耐久ワークフローが、`relay.py restart` で起こす。再開で解け、次の境の選定が承認の要らない候補を探し、無ければ同じ条件で止まり直す |

### ループの記録（データ）

**置き場はメインディレクトリで、コミットしない。** worktree の後片付けで消えず、`git status` に `?? .ndf/loop/` と出る。
`.ndf/` の設定（C7）ではなく、スクリプトが作る記録である。読み書きは `locks.exclusive`（60 秒）で囲み、
`jsonio.write_atomic` で書く。

| 置き場 | 中身 |
| --- | --- |
| `.ndf/loop/<名>/loop.json` | 正本（下の表） |
| `.ndf/loop/<名>/laps.md` | 人が読む描画（ループの 1 回の一覧・ループの 1 回ごとの詳細・人の判断待ち・止まった理由）。記録を書くたびに作り直す |
| `.ndf/loop/<名>/lap-<n>/` | ループの 1 回のスプリント状態・プランの出力・done・`mvv.md` |
| `.ndf/loop/<名>/stop` | 止める指示（人が送った停止を受けて `loop stop` が置き、`user_stop` の再開で消す） |
| `.ndf/handoff/loop-<名>.md` | 引継ぎ文書。「現在地」「次にやること」「次に実行するコマンド」だけを置き換える |

`loop.json`（`version: 1`）:

| 項目 | 意味 |
| --- | --- |
| `name` / `repo` / `started_at` / `goal` | 名前・`OWNER/REPO`・開始の時刻（再開で変えない）・`/goal` で始めたか |
| `project_mvv` | 開始時の承認済みプロジェクト MVV（`{version, sha256}`） |
| `budget` / `budget_history` | 効いている予算と上書きの履歴 |
| `same_failure` / `max_issues` / `reorder_width` / `milestones` | 開始時に設定と引数から写した値。`reorder_width` の無い記録は進め方の宣言の値（読めなければ既定の 0）で読む |
| `environments[]` | 実行環境の報告（`loop start` のたびに通し、候補と今の値が違うか読めない項目があるときだけ足す。追記だけ） |
| `status` / `stop` / `stops` | `running` / `stopped`・今の止まった理由・過去の止まった理由（追記だけ） |
| `laps[]` | ループの 1 回（追記だけ。I1） |
| `waiting[]` | 人の判断待ち。答えは行を消さずに `answer`（`approved` / `rejected` / `revise`）・`answered_at` を足す。`approved` の行はマージを確かめた時刻 `merged_at`、だれが承認したか `by`（`user` / `mvv`）、最後の承認した設計のマージの結果 `merge`
（`{result, class, reason, pr, head, at, branch, infra_rerun, lap, streak, infra_reruns, stamp}`）、後片付けの時刻 `cleaned` を足す。
利用者へ問い直した行は理由 `returned` を持つ（問い直すときは `answer`・`answered_at`・`by`・`merge`・`merged_at` を外す。`infra_rerun` は 1 回のマージで実際に打った再実行の回数、`infra_reruns` はその累計）。マージできずに利用者へ戻した回数 `givebacks` は消さず、レーンの依頼の id の接尾辞 `-m<ループの 1 回>-<回数>` に使う。並列開発計画のレーンは、オーガナイザーへ送った設計の承認の依頼の `request` と計画名 `plan` を持つ。送り直した前の依頼は `requests_before`（`{id, stamp, settled}`）に残る。`revise` の行は指摘 `note` と回数 `revise_count` を持つ。自動の出し直しの行は `by: auto` と届いていない項目 `missing` を持ち、`note` は空である |
| `fixes[]` | デプロイを差し戻されたループの 1 回の直し `{lap, issues, reason, at}`。直しのループの 1 回で課題を選ぶと `fixed_by` にループの回の番号を書く |
| `excluded[]` | `{number, reason, lap}`（`loop exclude`） |
| `sprint_mvv_approvals[]` | `{milestone, sha256, at, by}` |
| `outside_plan` | 動いている並列開発計画の外で例外として始めた理由（`loop start --outside-plan <理由>`。#2733）。再開の `loop start` が理由を省いても記録の理由で判定し、ループが組む `supervise.py new sprint` へ `--outside-plan` で渡す。無ければ項目ごと無い |

ループの 1 回（`laps[]` の 1 行）の主な項目:

| 項目 | 意味 |
| --- | --- |
| `n` / `sprint` / `dir` / `state_path` / `out` / `manifest` | 番号・スプリントの名前（`<ループ名>-<n>`）・ループの 1 回のディレクトリ・状態ファイル・プランの出力・マニフェスト |
| `milestone` / `rank_digest` / `selection[]` | 選んだマイルストーン・選定に使った `rank` の digest・`{number, milestone, rank, decision: 選んだ\|外した, reason, touch}`。`touch` は触る場所の見込み `{paths, source, note}`（`source` は `設計の結果` / `課題グループの表` / `課題の本文` / `見込みなし`）。選んだ行は、先に選んだ課題との重なり `overlap`（`あり` / `なし` / `不明`）と相手の番号 `overlap_with` も持つ |
| `reorders[]` | 逆転の組 `{later, earlier, with}`（`later` は後ろへ回した課題、`earlier` は先に選んだ課題、`with` は `later` と重なった選んだ課題）。逆転が起きたループの 1 回だけが持つ |
| `mode` / `versions` | 判定の根拠から決めたスプリントのモード（設計承認ゲートで決め直して下がったら新しいモード）と `{dev, prod}`。`--dev` を省いたループの 1 回は、組むときは空で、締めるときに版の記録からコピーする |
| `judgments[]` | 課題ごとの判定の根拠 `{number, row, mode, condition, files}`（`loop sprint` が書く。判定の根拠を導入する前に組んだループの 1 回には無い） |
| `mode_decisions[]` | モードの決定 `{at, trigger, issues, from_mode, mode}`。`trigger` は `loop sprint` か `設計承認ゲート`、`from_mode` は `loop sprint` の行で `null`。決め直しのたびに足す |
| `sprint_extra[]` | `loop sprint` の `--` の後の引数（作り直しの `new sprint` へ渡し直す） |
| `sprint_command` / `close_command` / `dones[]` / `dev_plan` / `prod_plan` / `gate2_plan` / `issues_kept` | 打ったコマンド・done のパス・開発版のプラン・本番のプラン・リリース承認ゲートで止まった計画・設計承認ゲートの後に残した課題 |
| `gates[]` | 承認ゲートの判定の写し（`{name, by, verdict, basis, pr, at}`） |
| `retro` / `refine` | 振り返りの置き場（まとめのプランの報告）・棚卸しの結果 `{report, rank_changes, deferred[]}`（upkeep の記録の `candidates.json`・`rank.json` から） |
| `created[]` / `deferred_issues[]` | ループの 1 回の中で起票された課題（そのループの 1 回の選定に入れない）・上限で後へ回した Issue（`lap --deferred-issues`） |
| `cost` | ループの 1 回の費用。使用量の帳簿の和（Claude の行のうちループの 1 回のディレクトリの下のプランを指す行）とスプリント状態の計画の行の和の大きい方。conductor の会話は入らない。USD は定価で計算した見積もりであり、請求額と一致するとは限らない |
| `cost_parts` | ループの 1 回の費用の内訳 `{source, plans, others, unpriced}`。`source` は `ledger` か `reports`（報告の和が大きい、または帳簿を読めない）。`plans` は `supervise` の起動、`others` は cross-review・MVV 判定ほかの Claude の起動の和。`unpriced` は USD を持たない起動（Codex・Kiro など）の呼び出しの数とトークンで、和に足さない。帳簿の読み取りが例外で失敗したときは、理由の文を `unreadable` に残す |
| `seconds` | スプリント状態の計画の行の和 |
| `outcome` / `failure` | `進行中` / `完了` / `失敗` / `人へ戻した` / `リリース待ち` / `質問待ち`・失敗の鍵 |
| `close_plans` | `loop sprint` が組んだまとめのプラン（保留したループの 1 回は答えの後に流す） |
| `release` | リリース待ちのループの 1 回: `plan`・`out`・`request`・`plan_name`・`stages`（同じ queue の残り）・`close_plans`・`answer`（届いた答え）・`finish`（`started_at`・`ended_at`・`done`・`pipeline`） |
| `question` | 質問待ちのループの 1 回: `request`・`plan`・`step`・`plan_name`・`finish` |
| `held_at` | 保留したループの 1 回を最初に締めた時刻（動いていた時間の区切り。I8） |
| `relay_dir` / `started_at` / `ended_at` | 締めたセッションの `NDF_RELAY_DIR`・ループの 1 回の開始と終わり |

**ループの 1 回はスプリント状態を `state_path` で参照し、締めるときに費用・秒・承認ゲート・版を写して固定する。** 以後スプリント状態が
変わっても、ループの 1 回の行は書き換えない。

`--dev` を省いたループの 1 回かは、締め直しでも変わらないスプリント状態の `versions.dev` が空かで判定する。省いたループの 1 回の開発版は開発版のプランの
版の記録からコピーする。本番の版は、本番のプランの `report.md` の結果が `完了` のループの 1 回でだけ、そのプランの版の記録からコピーする
（リリース承認ゲートの前にも版の記録はある）。読めない側はループの 1 回が持つ値のまま締める。開発ループは版の記録を書かない。

### 品質の枠（`upkeep.py rank`）

`.ndf/backlog.json` の `quality` 節（`{"label": "quality", "ratio": 0.2, "min": 1}`。キーの既定はこの値）を宣言すると、
`rank` はラベル `label` の品質向上の Issue から、容量の `ratio`（切り捨て。最低 `min` 件。容量が無ければ `min` 件）を
先に取り、切り出しの境界は残りの容量で決める。枠の中の並びは、実害の観測（`observed_harm`）→ 起票の古い順 → 今の順位。
大きい課題の枠の 1 切れ・尺度を超える課題・未完了の依存先が枠に入っていない課題は取らない。枠で容量を使い切ったら
境界は `empty`（通常の候補は 0 件）になる。結果は `quality_slot` と順位の表の「品質の枠」に出る。宣言が無ければ
順位と境界は今と同じである。

ループの中で品質を上げる工程（クロスレビュー・クロスリファクタリング・検査）は今の上限（ラウンド・時間の予算・`timeout`）で
打ち切る。残った指摘は conductor が `out-of-scope` で、`quality.label` のラベルを付けた Issue に起こし、番号を
`loop lap --deferred-issues` でループの 1 回へ書く。人を害する・秘密・利用者のデータ・戻せない操作に当たる指摘だけは、上限に達しても
そのループの 1 回で直すか、レッドラインとして人へ戻す。

## 既知の限界

| 項目 | 内容 |
| --- | --- |
| ループの 1 回の `created[]` の書き手 | 選定は `created` を外す理由に読むが、10.21.0 の副命令には `created` を書く経路が無い。ループの 1 回の中で起票された課題がそのループの 1 回で選ばれないのは、`rank` が段階の付いた課題だけを並べ、段階は棚卸しが付けるためである |
| 品質の枠の並び | 決定で挙げた「同じ手当てや失敗の繰り返しの回数」は `rank` の入力に無いため数えない（実害の観測 → 起票の古い順 → 今の順位） |
| ループの 1 回の費用の上限 | 費用の予算を書いたプロジェクトでも、予算はループの 1 回の境でだけ判定するため、超過は高々 ループの 1 回分になる。ループの 1 回が予算を大きく超えるなら、ループの 1 回の中の上限を別の課題で考える |
| 持ち越しの読み先 | upkeep の記録の置き場（`$NDF_UPKEEP_STATE_DIR`、既定は一時ディレクトリ）が同じマシンでループの 1 回をまたいで残る前提である。マシンをまたぐ置き場は #1640 が持つ |
| `/goal` の評価役 | 止まったときの 1 行を評価役が「条件を満たした」と読んでゴールを終えるかは、評価役の解釈に任される。終わりの条件を再開のコマンドの末尾に書いて読みやすくしている（決定 12） |
| 失敗で締めたループの 1 回の後始末 | 失敗で締めたループの 1 回のスプリントブランチと開いた Pull Request は、今の conductor の手当てのまま残る |
| 止める指示の発生元 | 人が送った停止に限る決まりは conductor の手順（`references/loop.md` の「止める指示を置く」）で守り、機械では検査しない。止める指示のファイルは置いた時刻だけを持つため、経緯が分からない止める指示を後から読んだ conductor は見分けられない。そのときは境で `user_stop` で止まり、人が `loop start` で解く |
| ループの 1 回の途中でセッションを終えた区間 | セッションを終えてから再開するまでの区間は、動いていた時間（I8）に入る。セッションが止まった時刻を記録する仕組みが無い |

## 決定の理由

| # | 決定 | 理由 |
| --- | --- | --- |
| 1 | ループの記録を新しい集約（`loop.json`）にし、入口を `sprint-state.py loop` に足す | スプリント状態ファイルに足すとループの 1 回ごとに別のファイルができ、一覧に全ループの 1 回のファイルを探すことになる。新しいスクリプトにすると引数の読み方と結果の出し方が 2 つに分かれる。新しいキューや常駐の処理は作らない |
| 2 | 選定を `rank` の出力と記録だけで決め、1 つのマイルストーンから組む | AI が範囲を広げないため。複数のマイルストーンから混ぜるとスプリント MVV が 2 つ以上になり、着手の順序を飛び越える |
| 3 | 課題ごとの判定表の行は conductor が選び、スプリントのモードは判定の根拠から `loop sprint` が算出する。`--mode` は照合だけに使う。対象外は `loop exclude` で選定へ戻す。版は既定でキューが流す直前に決める | 当たる行の判断はスクリプトへ移さない。行が決まればモードは「上の行が勝つ」の規則で決まり、conductor に計算させると根拠と食い違う値を渡せる。根拠は JSON のファイルで渡し、渡した形を記録の形と 1 対 1 にする。外した理由が記録に残るため、同じ入力から同じ組になる |
| 4 | 設計承認ゲート で人へ戻した課題は人の判断待ちとして外して続け、リリース承認ゲート で人へ戻したら止まる（設計承認ゲート で利用者が選択） | 「レッドライン以外で承認を一切求めない」と「決められないときは人へ戻す」の両方を満たす。ループを止めて待つ案は「判定できない」1 件で全体が止まり、「判定できない」を「従う」と見なす案は共通原則に反する。リリース承認ゲート で止まるのは、本番を出さずに進むと次の本番に判定を通っていない変更が混ざるため |
| 5 | 予算をループの回数・費用（USD）・経過時間の 3 つにし、どれも書いたときだけ効く形にする（#2505 の設計承認ゲート で利用者が決めた） | レーンを増やすと固定のループの回数と時間が先に尽きる。無制限を大きな数で代用すると値から意図が読めないので `null` で表す。費用の既定も同じ規則にそろえ、歯止めは同じ失敗の回数と利用プランの上限である。`/goal` の計数は `--continue` / `--resume` でリセットされ、ループの 1 回ごとにセッションが替わるため使えない |
| 6 | 記録を `.ndf/loop/<名>/` に置き、`laps.md` を描画し、引継ぎ文書は現在地だけを持つ（同上） | 引継ぎ文書と同じく後片付けで消えず、コミットが要らず、引継ぎ文書の 300 行の上限にループの 1 回を載せずに済む。課題のコメントは一覧に GitHub の検索が要り（検索の結果に漏れが出ることを実測で確かめている）、`docs/` はループの 1 回ごとに Pull Request が要る |
| 7 | `--loop` と `loop` 節で切り替え、`loop` 節を `read_pace` から分けて読む（同上） | 今の進め方を壊さないため。`pace: loop` を足す案は、ループの 1 回の中が `auto` そのものなので承認の扱いを 2 つの節で二重に持つ |
| 8 | 失敗の鍵を「課題の組・計画の種類・止まったところ」にし、既定 2 回で止める（同上） | 理由の文を鍵に含めると文面の揺れで別の鍵になる。2 回は「1 回は立て直してやり直す」を許す回数。Claude Code の安全弁（Tool を使わない応答の連続・Stop hook の block 8 回）はターン単位で、ループの 1 回をまたぐ失敗を捕まえない |
| 9 | 止まったときは `ndf-next` のブロックを出さず、止まる条件はループの 1 回の境でだけ判定する | ブロックを出すとラッパーが次のセッションを起動し、同じ理由で止まり直す。途中で止めるとブランチと Pull Request が半端に残り、再開の起点が境とずれる |
| 10 | `new close --pace auto` でまとめのステージだけを組む | 本番からループの次の 1 回までを 1 本のパイプラインで流すため。conductor が `retrospective` と `backlog-refinement` を順に起動する案は、ループの 1 回の終わりの手順が文面に残る |
| 11 | スプリント MVV を持つマイルストーンは、利用者が承認した sha256 があるときだけ選ぶ（同上） | ループの 1 回ごとに承認を求めず、かつスプリントのレッドライン（R）を効かせるため。スプリント MVV を持つマイルストーンを対象から外す案は採らなかった |
| 12 | 止まったときは決まった語の 1 行を出し、再開のコマンドの末尾に終わりの条件を書く（同上で案 B） | `/goal` の評価役はコマンドもファイルも見ず、会話の出力だけで判定する。公式の「条件は出力で示せる形に書く」に合わせた |
| 13 | 品質を上げる工程は今の上限で打ち切り、残った指摘は Issue にしてループの次の 1 回へ回す（利用者の指定。コスト > スピード > 品質） | ループの 1 回の中で上限を延ばすと品質を費用とスピードより先に置く。記録に書くだけでは選定に乗らず埋もれる |
| 14 | 棚卸しの順位付けで品質向上の Issue に容量の枠を取る（設計承認ゲートで利用者が選択） | 決定 13 だけでは遅延コストの低い品質向上が後ろに積み残る。枠は毎スプリント品質を進めつつ割合で量を抑え、順位の式は変えない。滞留の加点は上がるまで 0 件のループの 1 回があり段階の意味を変え、件数の閾値は波が大きい |
| 15 | 止める指示の発生元は conductor の手順で人が送った停止に限り、`loop start`・境の判定・経過時間の計算は変えない | 人が送った入力かを見分ける値が、hook の入力にも公開の仕様にも無く、Codex にも無い。人が送った停止は次の境で効くのが正しく、自動の再起動もループの 1 回の途中で `loop start` を打つため、再開で消すと境の前に消える。セッションを終える依頼はループの 1 回を次の起動で続けるためのもので、止める指示に読み替えると目的と逆になる。誤って置いた止める指示を消してよいのは、置いた経緯を知る conductor だけである |
| 16 | `--dev` を省いたループの 1 回の版は、ループの 1 回を締めるときにだけ版の記録からコピーする。本番の版は本番のプランが `完了` のループの 1 回でだけ読み、開発版から導かない | 描画と境の判定がループの 1 回の記録だけを読み、進行中のループの 1 回の版が読む時点で変わらない。開発版から導くと、本番へ進まなかったループの 1 回に出していない版が載る。版の記録の読み取りは置き場を持つキューの層（`queue_fill.recorded_version`・`plan_finished`）に置き、置き場の知識を 1 か所に保つ |
| 17 | `--dev` を渡したループの 1 回かは、締め直しでも変わらないスプリント状態の `versions.dev` で判定する | ループの 1 回の `versions.dev` は 1 回目の締めで版の記録から埋まるため、リリース待ち・質問待ちの締め直しで渡したループの 1 回に見え、空の版で上書きする |
| 18 | 設計承認ゲートで課題を外したら、記録の判定の根拠から残った課題のモードを決め直し、下がったら設計の結果から本番までを `new sprint --designed` で作り直す。根拠を持たないループの 1 回は決め直さない | 決め直しで conductor の入力を待たない。モードはプランの組み立て（リファクタリングのステップ・設計との突き合わせ・リリース承認ゲートの判定）に効くため、`mode` の値だけを書き換えても工程は変わらない。組み立ての規則を `new sprint` の 1 か所に保つ。根拠を持たない記録で断ると、版を上げた時点で進行中のループが止まる |

### 外部の動向から取り入れたもの

一次情報は 2026-10-24 に本文を開いて確かめた。起票時に挙げた解説記事は根拠に使っていない。

| 考え方 | 出典 | 受けた所 |
| --- | --- | --- |
| 反復には上限を含む止まる条件を必ず置き、人へ戻すのはチェックポイントと行き詰まりに限る。骨格は決まった順の workflow にし、最小から始める | Building effective agents | 止まる条件・リリース承認ゲート・同じ失敗。選定・判定・記録は LLM を呼ばないスクリプトで、ループの 1 回は直列（I2） |
| 1 回に 1 つの塊だけを進め、回の始めに前回の記録を読み、終わりに書いてから次へ進む | Effective harnesses・Huntley | ループの 1 回 1 スプリント・1 マイルストーン。`loop start` が読み、`loop lap` が書いてから `ndf_next` を返す |
| 完了の判定を書き換えにくい構造化データに置き、作る役と判定する役を分ける。1 回の長い実行は 3〜6 時間・124〜200 USD に達した | Effective harnesses・Harness design・StrongDM | `loop.json` が正本、`laps.md` は描画。承認ゲートの判定は `mvv-gate.py` だけが書く（I6）。予算の上限を必須にする |
| 完了の宣言は主張にとどまり、証明にならない。人が後から追える記録を残す | Osmani・Huntley | ループの 1 回に判定の写し・版・振り返りの置き場を固定する（I1）。`laps.md` と `loop list` |
| 人が持つのは優先順位・受け入れ条件・成果の確認 | OpenAI | 優先順位は MVV と棚卸しの順位、確認はリリース承認ゲートとループの 1 回の記録 |
| `/goal` の計数は再開でリセットされ、評価役は出力だけで判定する | Claude Code の `/goal` | 予算の累計は記録が持つ（I8）。止まったときの 1 行（決定 12） |

取り入れなかったもの: 人がコードを書かず・レビューもしない規則と消費の目安（StrongDM。デプロイするプラグインの検査を外せない）、
止まる条件を持たず収束するまで回す形（StrongDM）、Level 5 を目標にすること（Shapiro）、マージ前の検査を最小にする運用
（OpenAI。記事自身が低スループットの環境では無責任と条件を付けている）、新しい進捗ファイル（Effective harnesses。進捗は
既に Issue・Pull Request・状態ファイルにある）、Stop hook を自作して外側のループを強制すること（`/goal` と二重になり block の
上限に干渉する）、選定にエントロピーの返済の枠を常に入れること（OpenAI。入力が `rank` の出力だけで決まる形が崩れる）、
worker の `claude -p` に `--max-budget-usd` を渡すこと（ステップの途中で止まり半端に残る）。

## テスト観点

止まる条件・選定・記録は、`rank` の出力・記録・設定を入力にして関数を直接呼ぶ単体テストで縛る。`gh`・`claude`・
`upkeep.py rank`・`supervise.py` は `Env` で差し替える（[`tests/test_sprint_loop.py`](https://github.com/devbasex/ai-plugins/blob/30f9608fda36c712afac43fc3893ac6c038a0145/plugins/ndf/scripts/tests/test_sprint_loop.py)、
`new close --pace auto` は [`tests/test_supervise_close_auto.py`](https://github.com/devbasex/ai-plugins/blob/30f9608fda36c712afac43fc3893ac6c038a0145/plugins/ndf/scripts/tests/test_supervise_close_auto.py)）。

| 観点 | 壊したら落ちるべきこと |
| --- | --- |
| `--loop` を付けない起動・`--pace` を付けない `new close`・`loop` 以外の副命令・`read_pace` の出力が今のまま | `new close` の既定を `auto` のまとめにする・`read_pace` が `loop` 節を検証する |
| `loop start` が `loop.enabled` 偽・`auto` 節の欠け・プロジェクト MVV の未承認・`loop` 節の形の誤りのそれぞれで 1 を返し、1 スプリントの起動の形を出し、記録を作らない | 確かめを 1 つ外す・断るときに記録を作る |
| 承認ゲートのどの判定でも、ループが承認の記録を書かず、「判定できない」の課題を人の判断待ちへ移す。設計承認ゲートで全課題が外れたらループの 1 回を締めて境の判定へ進み、リリース承認ゲートではどの判定でも 3 で止まる | `unknown` を通過として扱う・ループが `gate --by mvv` を打つ・リリース承認ゲートの後にループの次の 1 回を始める |
| 同じ `rank` の出力と記録から同じ組と並びが出る。境界まで・`max_issues` まで・1 つのマイルストーンから。品質の枠と大きい課題の枠の 1 切れが候補に入り、品質の枠が `max_issues` の中で先に取られる | 並びを集合で扱う・境界を無視する・2 つのマイルストーンから選ぶ |
| 選定の行が、選んだ行と外した行の両方を理由つきで持つ。ループの 1 回の中で起票された課題がそのループの 1 回に入らない | 外した行を書かない・`created` を候補に足す |
| ループの回数・費用・動いていた時間のそれぞれが予算以上で `lap` が 3 を返し、進行中のループの 1 回では予算で `stop` を書かない | `>` と `>=` を取り違える・`gate` で予算を判定する |
| 同じ鍵の失敗が `same_failure` 回続くと止まり、完了のループの 1 回で数え直す。`same_failure` で止まって再開した後の 1 回目では止まらず、ほかの理由の再開は区切りにしない | 鍵を理由の文で作る・累計で数える・再開よりループの前の 1 回を数える |
| 候補 0 件で `no_issue`、すべて外れて `outside_mvv` | 2 つを取り違える・0 件でループの 1 回を足す |
| `loop stop` のファイルで次の境に止まり、再開でファイルが消える | ループの 1 回の途中で止める・再開でファイルを残す |
| 止まった出力の `items` に条件・値・再開のコマンドがあり、`stop_line` の条件が `stop.condition` と一致し、引継ぎ文書の「次に実行するコマンド」が再開のコマンドになる | 再開のコマンドを書かない・条件の語を食い違わせる |
| 再開でループの回数・費用・動いていた時間を引き継ぎ、番号が続く。止まっていた時間は経過時間に入らず、境で止まった時間は引かない | 再開で消費を 0 に戻す・壁時計で数える・境の時間を引いて負にする |
| ループの 1 回を締めた後、ループの 1 回の行が選定・判定の写し・版・振り返りの置き場・棚卸しの結果・費用と秒・後へ回した Issue を持ち、`list` が一覧を出す | どれかを写さない・後へ回した Issue を同じループの 1 回の候補に足す |
| ループの前の 1 回の持ち越しが `--carry` で棚卸しの指示に載り、まとめのステージが最後の `--then` につながり、`gate2_returned` からの再開の `pipeline` が止まった計画の続き → 残りのステージ → `--record-pr` 付きのまとめ → `wait` → `lap` になる | 持ち越しを読まない・まとめをつながない・`--record-pr` を固定の値で渡す |
| 人の判断待ちの課題が答えの前は選ばれず、`--approved` の後は設計 PR がマージされた後のループの 1 回で `--designed` として選ばれ、`--rejected` の後は選ばれない | 答えを待たずに選ぶ・差し戻しを選び直す・マージ前に選ぶ |
| `quality` 節を宣言した `rank` が同じ入力から同じ境界を返し、枠の分を先に取って印を付ける。宣言が無いと出力が今と同じ | 割合の丸めを違える・宣言が無いのに枠を取る |
| 終わったループの 1 回の行を書き換える書き込みが拒まれ、進行中のループの 1 回があると `select` が 1、止まったループで `select` が 3 | 締めたループの 1 回を上書きする・2 つ目のループの 1 回を足す・`start` を経ずにループの 1 回を始める |
| ループの 1 回の途中の `gate2_returned`・`mvv_changed`・`refused` はループの 1 回を進行中のまま残し、`mvv_changed` の再開は解けずに新しい名前での始め直しを示す | 途中の停止でループの 1 回を締める・`mvv_changed` の再開で旧ループの 1 回を続ける |
| 判定の根拠が欠ける・選んでいない課題を含む・順とモードが合わない・`documentation` と他のモードが混ざる・`--mode` が違うとき `loop sprint` が 1 で断り、記録が変わらず `new sprint` を打たない。通ればモードは根拠のうち最も上の行のモードになる | 検査を `new sprint` の後へ動かす・最も下の行を採る・照合を外す |
| 設計承認ゲートで課題を外すと、残りの根拠でモードを決め直し、下がれば `new sprint --designed` で作り直してまとめも新しいモードになる。同じなら作り直さず決定だけ足す。作り直しが断ると記録を変えずに `refused` で止まる。根拠の無いループの 1 回は今の続きのまま | 決め直しを外す・`mode` だけを書き換える・記録を先に書き換える・根拠の無い記録で断る |
| `--dev` を省いた `loop sprint` が 0 で返り、プラン・`sprint.json`・`sprint_command` に版数が無い。`--dev` を渡すと組み立て・ループの 1 回の版・既出のときの `taken` が今と同じ。`--prod` だけでは 1 で断り、何も変えない | `--dev` の既定に版を入れる・空の値で `--version` を渡す・断る判定を `init` の後へ動かす |
| `--dev` を省いたループの 1 回を締めると、開発版は版の記録の版（決め直したループの 1 回は後の版）になる。本番の版は本番のプランの `report.md` が `完了` のループの 1 回だけに載り、版の記録が無い・壊れているときは版の欄を空のまま締める。締め直しでも版を失わず、版の記録のファイルは変わらない | 開発版から本番の版を導く・結果を見ずに本番の版の記録を読む・ループの 1 回の `versions.dev` で渡したかを判定する・読み取りの例外を通す |

## 関連リンク

- 課題: #2089（要求と受け入れ条件）、#2474（止める指示の発生元）、#1640（持ち越しの置き場）、#996（`/goal` に頼らない自走）
- 手順: [`development-workflow` の references/loop.md](../../plugins/ndf/skills/development-workflow/references/loop.md)・[references/pace.md](../../plugins/ndf/skills/development-workflow/references/pace.md)・[references/relay.md](../../plugins/ndf/skills/development-workflow/references/relay.md)
- 関係する確定仕様: [ndf-relay-segment-restart.md](ndf-relay-segment-restart.md)（ラッパー）・[ndf-backlog-refinement-stage.md](ndf-backlog-refinement-stage.md)（スプリントの終わりの棚卸し）・[ndf-workflow-unit-and-gates.md](ndf-workflow-unit-and-gates.md)（承認ゲート）
- 外部の一次情報:
  - Anthropic「Building effective agents」 https://www.anthropic.com/engineering/building-effective-agents
  - Anthropic「Effective harnesses for long-running agents」 https://www.anthropic.com/engineering/effective-harnesses-for-long-running-agents
  - Anthropic「Harness design for long-running application development」 https://www.anthropic.com/engineering/harness-design-long-running-apps
  - OpenAI「Harness engineering: leveraging Codex in an agent-first world」 https://openai.com/index/harness-engineering/ （日付は検索結果の値で、本文からは確かめていない）
  - Claude Code の `/goal` https://code.claude.com/docs/en/goal 、hook https://code.claude.com/docs/en/hooks-guide
  - 語の原典: Addy Osmani「Loop Engineering」 https://addyosmani.com/blog/loop-engineering/ 、StrongDM「Software Factories And The Agentic Moment」 https://factory.strongdm.ai/ （Story のページだけを確かめた）、Dan Shapiro「The Five Levels」 https://www.danshapiro.com/blog/2026/01/the-five-levels-from-spicy-autocomplete-to-the-software-factory/ 、Geoffrey Huntley「everything is a ralph loop」 https://ghuntley.com/loop/
