# #5204 の詳細設計: 止まったレビューを、レーンの conductor とオーガナイザーが決めた内容で先へ進める

設計文書 [issue-5204-design.md](./issue-5204-design.md) の構成要素と構造を、ファイルと関数の粒度へ下ろした文書である。新設する関数が 2 つ以上あり、既存の関数のシグネチャも変えるので、別ファイルにした。この文書の「番号の付いた指摘」は、設計文書と同じく、必ず人の承認が要る操作（C1 などの番号を持つ）に当たる指摘を指す。地図の表と最後の「手順書と確定仕様」の表のパスはリポジトリのルートから書き、関数の仕様の表の保存先は `plugins/ndf/src/ndf/` を起点に書く。

これまで、cross-review は番号の付いた指摘や延長ラウンドの使い切りで止まると、停止の文で判断を人へ戻していた。この設計では、その判断を AI が `ndf cross-review decide` で記録して先へ進める。この文書で使う呼び名は次のとおりである（意味の正は設計文書の「用語」の表）。

| 呼び名 | 意味 |
| --- | --- |
| レーンの conductor・オーガナイザー | どちらも人ではなく AI である。レーンの conductor は並列開発計画の 1 本のスプリントを進める AI、オーガナイザーは計画全体をまとめる AI。この設計では、止まったレビューの判断をこの 2 者が決め、人へは戻さない |
| 相手役・修正担当 | 相手役は差分を読んで指摘を返す AI（codex・kiro など）、修正担当は指摘を直す AI |
| 欠け | 結果の `gaps` の 1 件。終わり方を `ok` にできない理由を種類ごとに示す |
| ラウンドの区分（pool） | cross-review がラウンドの数を数える単位。`--round-pool` に渡す名前で分かれ、工程から打つときは `<工程の id>.g<世代>.r<戻し回数>` |
| 延長ラウンドの 3 種類 | 通常ラウンドの後に足すラウンドを、延長の理由で 3 種類に分けて別々に数える。予備延長枠（理由 `rerun`・`rejected`・`resume`・`critical`、上限は `cross-review.extension-rounds` に承認ゲートの変更要求の回数を足した数。相手役の読み直しのため）、判断で足すラウンド（理由 `decided`、上限 `cross-review.decided-rounds` の 2。呼び出した AI の `fix`・`round` の判断を回すため）、実害を直すラウンド（理由 `harm`、上限 `cross-review.harm-rounds` の 4。実害の記録を直して読み直すため）。どれもラウンドの区分ごとに数える |
| 実害の記録 | 呼び出した AI が、秘密の漏えい・利用者のデータの誤った削除など守る対象に実害が出ると確かめて `--harm` を付けた指摘を、元の指摘とは別の行（名前 `harm-<番号>`）として持つもの。相手役の全員が名指して「直った」（今の head で実害が無いと確かめた場合を含む）と答えたときだけ閉じる。直してから読み直すまでを、実害を直すラウンドの専用の枠で回す（設計文書の「実害を確かめた指摘」） |
| MVV に関わる欠け | 承認済みのプロジェクト MVV に反する指摘か、MVV の根拠の行の誤りが残ったことを示す欠け（`mvv_unresolved`） |

この詳細設計では、設計文書が名前だけを決めた 3 つの点を、今のコードに合わせて次のように具体化する。どれも設計文書の不変条件と振る舞いを変えない。

| 設計文書の記述 | 今のコードの事情 | この詳細設計での形 |
| --- | --- | --- |
| 欠けの `occurrence`（発生回。その欠けを開いたラウンドの番号） | 指摘の行は、スレッドを結び付けるための発生の値を、同じ名前の欄 `occurrence`（uuid の 12 字）にすでに持つ（`journal.OCCURRENCE`）。行の `round` は、根拠の記述の誤りを同じラウンドの区分で検出し直すたびに書き換わる（`FindingJournal._cite`） | 指摘の行に新しい欄 `opened_round`（整数）を足し、行を作るときと未解決へ戻すときだけ書く。結果の欠けの `occurrence` はこの値から出す。行の欄 `occurrence` は今のまま残す |
| I8 の「判定待ちのラウンドの行」（`PENDING` で再開する） | 状態の `pending_review` は、相手役の出力を集め終えて判定を待つ記録で、`reviewing.py` が相手役の出力を持つ形として読む | 状態に新しいキー `decided_slot`（回すと決めた判断で足すラウンドの番号・延長の理由・ラウンドの区分）を置き、当てた判断と同じ 1 回の書き込みで書く。`rounds_decide.plan` はこのキーを判定待ちのラウンドと同じに扱い、`Start.PENDING` で同じ番号のラウンドを再開する。相手役はそのラウンドで新しく起動する |
| 処理の流れの `DECIDED` の 5（ラウンドを回さずに終えたときのレビュー済み PR の証跡） | `reviewed_pr.read_by_all_this_run` は、今回の起動のラウンドが 0 件だと head を返さない。`reviewed_pr.py` は「設計の結果」の触るファイルに無い | 前回のラウンドから証跡を引き継ぐ読み方を `drive.py` の内部の関数として足し、`reviewed_pr.py` は変えない |

## 地図

パッケージ・モジュール構成（触るファイルだけ。`*` は新設）:

```text
plugins/ndf/
├── src/ndf/
│   ├── domains/crossreview/
│   │   ├── decisions_decide.py *   判断の検査（純粋な関数）
│   │   ├── decisions.py *          判断の記録の読み書きと `decide` の本体
│   │   ├── journal.py              振り分け
│   │   ├── finish_decide.py        終わり方の判定
│   │   ├── rounds_decide.py        ラウンドの計画
│   │   ├── drive.py                収束ループの駆動
│   │   ├── fixer.py                修正担当への指示（見送りの区分）
│   │   ├── report_decide.py        記録のコメントと結果の outputs
│   │   ├── outputs.py              出力ファイル（変えない理由は「記録のコメントと結果の出力」）
│   │   ├── cli.py                  `decide` の入口・`run` の引数の受け渡し
│   │   └── cli_args.py             `decide` の引数・`--stop-on-hold` の削除
│   ├── domains/records/mvv_decide.py   見送りの区分
│   ├── core/route/launch_scripts.py    単位のレビューの起動
│   └── progress/
│       ├── plan_runs.py                変更要求の指示の文
│       ├── units_invoke.py             単位の結果の gate_findings を集める
│       ├── plan/__init__.py            `review_decision` のリクエスト
│       ├── plan/cli.py                 `ndf lanes consult`
│       ├── run_failed.py               `metrics.recovery` の選択肢（#5198 のマージ後）
│       ├── recover.py                  `ndf progress recover`（#5198 のマージ後）
│       └── gate/
│           ├── asking.py               承認資料の欄「承認ゲートで見る指摘」
│           └── checks.py               リリース承認ゲートの検査
├── contracts/
│   ├── limits/cross-review.decided-rounds.json *
│   ├── limits/cross-review.harm-rounds.json *
│   ├── data/review-criteria.json
│   └── schemas/{io,internal}/...       引数・結果・MVV の記録の形（#5198 のマージ後は progress.args・progress.result も）
└── docs/contracts/commands.md
```

依存の向きは次のとおりである。型の関係は設計文書の「ドメインモデル」の集約の表を指し、ここでは描き直さない。

- `decisions.py` は `decisions_decide.py`・`finish_decide.py`・`store.py` を呼ぶ
- `drive.py` は `decisions.py`（読むだけ）と `decisions_decide.py` を呼ぶ
- `decisions_decide.py` は `finish_decide.py` と `rounds_decide.py` から定数と型だけを読む。2 つのファイルから `decisions_decide.py` を読む向きは作らず、循環する依存を作らない
- `progress/plan/` は `domains/crossreview/` を読まない（計画の回答を判断へ翻訳するのはレーンの conductor の手順である）
- `progress/gate/` と `progress/units_invoke.py` は、cross-review の結果 JSON の `outputs.gate_findings` を辞書として読むだけで、`domains/crossreview/` を import しない

| パス | 種類 | 役割 1 文 | 依存する先 | クラスまたはモジュール | メソッドと最上位の関数 |
| --- | --- | --- | --- | --- | --- |
| `plugins/ndf/src/ndf/domains/crossreview/decisions_decide.py` | 新設 | 判断 1 件が選べるか、当てる判断と回すラウンドを決める | `finish_decide`・`rounds_decide`（定数と型） | `Decision`・`Gap`・`Budget`・`Checked`・`Picked`（型） | 新設: `choices`・`check`・`same`・`pick`・`defer_of`・`rotation` |
| `plugins/ndf/src/ndf/domains/crossreview/decisions.py` | 新設 | 判断の記録ファイルの追記と読み出し、`decide` の本体 | `decisions_decide`・`finish_decide`・`rounds_decide`・`store`・`contracts.limits`・`records.jsonl` | モジュール | 新設: `path_of`・`read`・`current_gaps`・`budget_of`・`decide` |
| `plugins/ndf/src/ndf/domains/crossreview/journal.py` | 変更 | 番号の付いた指摘も修正担当へ渡し、判断を行へ当てる | `finish_decide`・`decisions_decide` | `FindingJournal` | 変更: `_blocking`・`_journal_row`・`_revive`・`apply_fix`・`restore_fixed`・`_sorts`・`findings`。新設: `apply_decision`・`add_harm`・`record_tests_skip`・`record_settled`・`stamp_heads` |
| `plugins/ndf/src/ndf/domains/crossreview/finish_decide.py` | 変更 | 判断で閉じられる欠けを、名前と発生回つきで返す | `records.mvv_decide` | `Finding`・`Review`・`Verdict` | 変更: `finish`・`_finish`・`_finding_gaps`・`_gap`・`_counts`・`as_findings`・`as_review`・`summary_of`。削除: `_held`・`_held_gaps` |
| `plugins/ndf/src/ndf/domains/crossreview/rounds_decide.py` | 変更 | 延長ラウンドを 3 種類に分けて数え、`DECIDED` の起動を決める | `finish_decide`・`criteria_decide` | `Start`・`Counts`・`RoundPlan` | 変更: `plan`・`next_slot`・`reserve_left`・`critical_like`・`no_reserve_detail`。新設: `used_by` |
| `plugins/ndf/src/ndf/domains/crossreview/drive.py` | 変更 | 起動の始めに判断を当て、判断で足すラウンドを回す | `decisions`・`decisions_decide`・`rounds_decide` | `_Run`・`Outcome` | 変更: `_drive_rounds`・`_plan`・`_pending_record`・`_rounds_from`・`_round`・`_judged`・`_summary`。新設: `_decided`・`_carried_head` |
| `plugins/ndf/src/ndf/domains/crossreview/fixer.py` | 変更 | 修正担当への指示の見送りの区分を新しい 5 つにする | `records.mvv_decide` | モジュール | 変更: 指示の文の組み立て（区分の並び） |
| `plugins/ndf/src/ndf/domains/crossreview/report_decide.py` | 変更 | 番号・閉じた理由・決めた者を載せ、`outputs.gate_findings` を組む | `finish_decide`・`records.mvv_decide` | モジュール | 変更: `_finding_rows`・`_left_label`・`_count_summary`・`result_outputs`。新設: `gate_findings` |
| `plugins/ndf/src/ndf/domains/crossreview/cli.py` | 変更 | `decide` の入口と、`run` の結果へ `gate_findings` を渡す | `decisions`・`report_decide` | モジュール | 新設: `cmd_decide`。変更: `_run_locked`・`HANDLERS` |
| `plugins/ndf/src/ndf/domains/crossreview/cli_args.py` | 変更 | `decide` の引数を足し、`--stop-on-hold` を消す | — | モジュール | 変更: `review_parser`・`_run_parser`。新設: `_decide_parser` |
| `plugins/ndf/src/ndf/domains/records/mvv_decide.py` | 変更 | 見送りの区分を 5 つにし、保留に数える区分を決め直す | — | モジュール | 変更: 定数 `DEFERS`・`_SETTLED_DEFERS`、`defer_holds` |
| `plugins/ndf/src/ndf/core/route/launch_scripts.py` | 変更 | 単位のレビューの起動から `--stop-on-hold` を外す | — | モジュール | 変更: 定数 `UNIT_REVIEW` |
| `plugins/ndf/src/ndf/progress/plan_runs.py` | 変更 | 変更要求を反映できないときの見送りの区分を `gate` にする | — | モジュール | 変更: 定数 `CHANGE_REQUEST` |
| `plugins/ndf/src/ndf/progress/units_invoke.py` | 変更 | 単位ごとの `gate_findings` を保存済みのプランの結果から読み、取り込んだ head つきで工程の結果へ集める | `units_flow` | モジュール | 変更: `run_stage`・`_after_units`・`land`（未解決の実害の記録があればマージしない）。新設: `_unit_gate_findings`・`_unit_record`・`_stage_gate_findings` |
| `plugins/ndf/src/ndf/progress/plan/__init__.py` | 変更 | `review_decision` のリクエストを開き、その回答に選択肢を許し、待ちと適用を決める | `progress.lane` | `Consult`・`Waited`（型） | 新設: `consult_request`・`consult_requests`・`consult_waited`・`consult_continue`・`consult_argv`・`settle_request`。変更: `answerable_request`・`answer_request` |
| `plugins/ndf/src/ndf/progress/plan/cli.py` | 変更 | `ndf lanes consult` の入口 | `progress.plan` | モジュール | 新設: `_consult_parser`。`_review_answer_args`・`_cmd_consult_open`・`_cmd_consult_wait`・`_cmd_consult_apply`・`_cmd_consult_list`・`_cmd_consult_close`。変更: `parser`・`COMMANDS`・`_record_request_answer`・`_evidence_argv`・`_cmd_request_close` |
| `plugins/ndf/src/ndf/progress/plan/deliver.py` | 変更 | 今の返送の対象から `review_decision` を除く | `progress.lane` | モジュール | 変更: `pending` |
| `plugins/ndf/src/ndf/progress/lane/types.py`・`lane/fold.py` | 変更 | リクエストに開いた時刻と閉じたときの結果を持たせる | `progress.model` | `Request`（型） | 変更: `Request`（欄 `opened_at`・`outcome`）・`_fold_plan_event`・`_fold_closed` |
| `plugins/ndf/src/ndf/progress/run_failed.py` | 変更（#5198 のマージ後） | `metrics.recovery` を呼び出した AI の判断の材料にし、選択肢を `round`・`reopen`・`cancel` にする | `contracts.review_gaps`・`core.route` | `Stop`（型） | 変更: 定数 `CHOICES`・`VIAS`、`_choices`・`recovery_of`・`pending_command`。新設: 定数 `ROUND`・`RECOVER_CHOICES`・`BY`・`DECIDERS`。削除: 定数 `SETTINGS`、`Stop.settings_writable` |
| `plugins/ndf/src/ndf/contracts/review_gaps.py` | 変更（#5198 のマージ後） | 判断を決める者の並びを、cross-review と工程の層の両方が読める場所に 1 つ置く | — | モジュール | 新設: 定数 `DECIDERS`・`GAP_UNREVIEWED_FIX` の読み手に `decisions_decide` を足す（定数は #5198 のまま） |
| `plugins/ndf/src/ndf/progress/recover.py` | 変更（#5198 のマージ後） | `ndf progress recover` が、呼び出した AI の `reopen`・`cancel` の判断を受ける | `run_failed`・`folding`・`store` | モジュール | 変更: `recovery_metrics`・`_checked_answer`（`_checked_decision` へ改名）・`_recover_locked`・`_again`・`_answer_text`・`add_parser`。削除: `extend` だけが使う設定の読み書き（`settings_state`・`write_extension_rounds`・`_apply`・`_require_settable` と、その下の関数と定数） |
| `plugins/ndf/src/ndf/progress/gate/checks.py` | 変更 | リリース承認ゲートを、有効な `tests`・未解決の `harm`・`unreadable` の項目で省かない | — | `MvvFacts` | 変更: `MvvFacts`（欄を足す）・`CHECKS_BY_GATE`。新設: `check_gate_findings` |
| `plugins/ndf/src/ndf/progress/gate/answering.py` | 変更 | 承認対象の PR に、今の head で直ったと確かめていない実害の記録が残るリリース承認ゲートで、承認の回答を断る | `asking` | モジュール | 変更: `_check_answer` |
| `plugins/ndf/src/ndf/progress/gate/asking.py` | 変更 | 承認資料に欄「承認ゲートで見る指摘」を足す | `progress.run` | モジュール | 変更: `material`・`mvv_lines`。新設: `sprint_gate_findings`・`valid_findings`・`gate_findings_lines`・`blocking_findings` |

## 振り分け（`journal.py`）

満たす決定: 決定 1・決定 2・決定 5・決定 10、受け入れ条件 1・2・5・13

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `_blocking` | `domains/crossreview/journal.py` | 変更 | `(row: dict[str, Any]) -> bool` | 番号の付いた指摘も、重さだけで修正担当へ渡すかを決める（番号の除外を外す） |
| `_journal_row` | 同上 | 変更 | `(fid: str, round_no: int, text: str, by: Any, key: Optional[str] = None, section: Optional[str] = None) -> dict[str, Any]` | 新しい行に `opened_round = round_no` を書く |
| `FindingJournal._revive` | 同上 | 変更 | `(self, known, new, section, round_no) -> None` | 未解決へ戻すときに `opened_round = round_no` に書き換え、判断の欄（`decision`・`decided_fix`）を外す |
| `FindingJournal.apply_fix` | 同上 | 変更 | `(self, items, handed, round_no, *, mvv=None) -> list[dict[str, Any]]` | 番号の付いた指摘への修正担当の結果を、ほかの指摘と同じく終わり方に反映する。番号の付いた指摘の見送りは見送りの区分 `gate` に書き換える。実害の記録への結果は終わり方を変えない |
| `FindingJournal.restore_fixed` | 同上 | 変更 | `(self, fids: Sequence[str]) -> None` | 番号の付いた指摘も、送り直せたら直したへ戻す |
| `FindingJournal._sorts` | 同上 | 変更 | `(self, fid: str) -> bool` | `decided_fix` を持つ行と実害の記録を、線引き（`parked`）の対象から外す |
| `FindingJournal.findings` | 同上 | 変更 | `(self) -> tuple[fin.Finding, ...]` | 行の `opened_round` と実害の印を `Finding` へ渡す |
| `FindingJournal.apply_decision` | 同上 | 新設 | `(self, decision: decisions_decide.Decision) -> None` | 判断 1 件を行へ当てる（選択肢ごとの書き換えは下の判定表） |
| `FindingJournal.add_harm` | 同上 | 新設 | `(self, source: Mapping[str, Any], reason: str, round_no: int) -> str` | 実害の記録の行 `harm-<番号>` を足し、名前を返す |
| `FindingJournal.record_tests_skip` | 同上 | 新設 | `(self, decision: decisions_decide.Decision, commands: Sequence[str], head: Optional[str]) -> None` | テストを見送った行 `tests`（見送りの区分 `gate`）を足すか書き換える。`judged_head` には、テストを実行した head（`head`。ラウンドの記録の `record["tests"]["head"]`）を書く。ラウンドの記録の直下の `record["head"]` は相手役が読んだ修正の前の head で、テストは修正担当のコミットの後に走るので使わない |
| `FindingJournal.record_settled` | 同上 | 新設 | `(self, gaps: Sequence[Mapping[str, Any]], round_no: int) -> None` | 停止理由 `review_settled` で終えたときに残った欠けを、行 `settled`（見送りの区分 `gate`）として足すか書き換える。承認資料と MVV の記録は指摘の行から組むので、欠けを行にしないとどちらにも載らない |
| `FindingJournal.stamp_heads` | 同上 | 新設 | `(self, fids: Collection[str], head: str) -> None` | 相手役の全員が `head` を読んだラウンドで、新しく出した行・出し直した行・名指しで判定し直した行に、`judged_head = head` を書く |

- `FindingJournal.apply_decision`
  - 事前条件: `decision` は `decisions_decide.pick` が選んだもので、行の `opened_round` が `decision.occurrence` と同じ
  - 事後条件: 行の `decision` 欄に `{seq, choice, reason, by, at}` がある。`skip`・`gate` なら `outcome` が `deferred` で、`reason` が判断の理由、`defer` が `decisions_decide.defer_of` の値である
  - 副作用: 無し（行を書き換えるだけ。状態ファイルへの書き込みは `drive._decided` が 1 回で行う）
- `FindingJournal.add_harm`
  - 事後条件: 行は `id`・`text`（元の指摘の本文）・`harm_of`（元の指摘の id）・`harm_reason`・`harm: True`・`key: None`・`by: "harm"`・`severity`（元の指摘の重さ。収束を妨げない重さなら `criteria_decide.at_least_blocking` の値）を持ち、未解決で始まる。`key` が None なので、相手役の出し直し（`_raised_again`）は指摘のキーでこの行に当たらない。`by` が NDF でないので、相手役の確かめ直しの対象（`recheck_rows`）に入り、相手役の全員がこの行を名指して「直った」と答えたときだけ `apply_resolved` が閉じる
- `FindingJournal.stamp_heads`
  - 事前条件: `drive._judged` が、相手役の全員が読んだラウンドの後にだけ呼ぶ。`fids` は次の 3 つだけである。そのラウンドで新しく作った行。相手役が出し直した行（`_raised_again`・`_revive`）。確かめ直しで相手役の全員が名指しで「直った」と答え、`apply_resolved` が閉じた行（`apply_resolved` の戻り値）
  - 確かめ直しを頼んだだけの行（`recheck_rows` に入ったが、全員の「直った」がそろわず閉じなかった行）は入れない。相手役の回答があっても、その行を個別に判定した証拠にならないためである。その行の `judged_head` は前の値のまま残り、承認資料では「今の head では確かめていない判定」になる
  - 事後条件: `fids` の行だけ `judged_head` が `head` になる。ほかの行の `judged_head` は変わらない。判断を当てるだけの処理（`apply_decision`）と修正担当の結果（`apply_fix`）は `judged_head` を変えない。相手役が読んでいない head を、判定の根拠にしないためである
- `FindingJournal.record_tests_skip`
  - 事後条件: 行 `tests` は `by: "tests"`・`outcome: deferred`・`defer: gate`・`text`（落ちたコマンドの並び）・`opened_round` を持つ。`by` が NDF でなく項目も無いので、MVV の記録では通常の指摘の保留（`mvv_decide._plain_hold`）として書かれる。後のラウンドでテストが通ったら、`drive._judged` がこの行を `fixed` にする
- `FindingJournal.record_settled`
  - 事前条件: `drive._summary` が、停止理由を `review_settled` に決めたときだけ呼ぶ。`gaps` は、その終わり方の欠けの並び（`Verdict.gaps`）である
  - 事後条件: 行 `settled` は `by: "settled"`・`outcome: deferred`・`defer: gate`・`text`（残った欠けごとの `name` と `reason` を並べた文）・`settled_gaps`（残った欠けの `name` の並び）・`opened_round`（`round_no`）を持ち、`judged_head` を持たない。相手役が読み終えて閉じた欠けではないので、承認資料では「今の head では確かめていない判定」として載る。`by` が NDF でなく項目も無いので、行 `tests` と同じく MVV の記録では通常の指摘の保留（`mvv_decide._plain_hold`）として書かれ、設計承認ゲートを MVV 判定で省かない。行が既にあれば、`text`・`settled_gaps`・`opened_round` を今の欠けで書き換え、`outcome` を `deferred` に戻す
  - 後の起動の終わり方が `review_settled` でないとき、`drive._summary` は、その終わり方の欠けの並び（`Verdict.gaps`）の `name` に `settled_gaps` のどれも無い場合に限り、この行を `fixed` にする。1 つでも残っていれば、行は `deferred` のまま変えない。終わり方が `review_settled` でなくなっただけでは欠けが解けたとは限らない（判断の選択肢が新しく出た `incomplete` では、前の欠けがそのまま残る）。確かめていない欠けを済んだと記録しないためである

### 処理の手順

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `apply_decision` | `fix`（行が未解決） | `decided_fix: True` を書く。`parked` を外す。終わり方は未解決のまま |
| `apply_decision` | `fix`（行が見送り。欠け `undecided_finding` の元の行で、見送りの区分 `needs_decision`） | 終わり方を未解決（`unresolved`）へ戻し、修正担当の見送りの欄（`reason`・`defer`）を外して `decided_fix: True` を書く。`parked` を外す。`opened_round` は変えない。`FindingJournal.handable()` は未解決の行だけを修正担当へ渡すので、戻さないと判断で足すラウンドでこの指摘が修正担当へ渡らない |
| `apply_decision` | `fix` かつ `harm` | 元の行を `fixed` 扱いにせず、`add_harm` で実害の記録を作る（同じ元の指摘の記録が既にあれば作らない）。元の行は `deferred`・見送りの区分 `decided`・理由「実害の記録 `harm-<番号>` で直す」で閉じる |
| `apply_decision` | `skip`（番号の付いた指摘） | `deferred`・見送りの区分 `gate` |
| `apply_decision` | `skip`（ほか） | `deferred`・見送りの区分 `decided` |
| `apply_decision` | `gate` | `deferred`・見送りの区分 `gate` |
| `apply_decision` | `round` | 終わり方を変えず、`decision` 欄だけを書く |
| `apply_fix` | 行が NDF の作った指摘・実害の記録 | 終わり方を変えず、修正担当の理由（`fixer_reason`）だけを残す（実害の記録は、相手役の確かめ直しだけが閉じる） |
| `apply_fix` | 行が番号の付いた指摘で見送り | `deferred`・見送りの区分 `gate`（修正担当の付けた見送りの区分によらない） |

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `apply_decision` | 行が無い | 判断の後に状態ファイルが置き換わった | `rows.get` | 呼び出し元へ返す（`KeyError`） | `drive._decided` が `precondition`（3）で止まる | 何も書かない。`decide` を打ち直してから再実行できる |
| `add_harm` | 番号の重なり | — | `_free_id` | 次の空いた番号を使う | 無し | 無し |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `_blocking` | C1・C4 の番号の付いた major の指摘が真 | 番号の付いた minor は偽（重さだけで決まる） | — |
| `apply_fix` | 番号の付いた指摘の `fixed` が反映され、見送りは見送りの区分 `gate` | 実害の記録への `fixed` は未解決のまま | — |
| `apply_decision` | 選択肢ごとに上の判定表のとおり。見送りの区分 `needs_decision` の行へ `fix` を当てると未解決に戻り、`handable()` に入る | `fix` に `harm` を足した 2 回目で、記録が 1 件のまま | 行が無いと `KeyError` |
| `stamp_heads` | 新しく出した行・出し直した行・`apply_resolved` が閉じた行の `judged_head` がラウンドの head になる | 確かめ直しを頼んだが閉じなかった行の `judged_head` は前の値のまま | — |
| `record_tests_skip` | `judged_head` がテストを実行した head（`record["tests"]["head"]`）になる | ラウンドの記録の `head`（修正の前）とテストの `head`（修正の後）が違うとき、テストの `head` が使われる | — |
| `_revive` | 未解決へ戻すと `opened_round` が新しいラウンドになり、`decision` が消える | 根拠の記述の誤りを未解決のまま検出し直しても `opened_round` は変わらない（`_cite` の書き換えの経路） | — |
| `_sorts` | `decided_fix` の行は線引きで残らない | — | — |

## 終わり方の判定（`finish_decide.py`）

満たす決定: 決定 1・決定 2・決定 10、受け入れ条件 1・6・8・12・16・18

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `finish` | `domains/crossreview/finish_decide.py` | 変更 | `(review: Review, handed: Sequence[Handed] = (), record_failed: Optional[Mapping[str, Any]] = None) -> Verdict` | `stop_on_hold` を除く。ほかは今のまま |
| `_finish` | 同上 | 変更 | `(review: Review, handed: Sequence[Handed]) -> Verdict` | 判断で閉じた疑似の欠けを除き、`harm_unfixed` を先に判定し、停止の文から「人へ戻す」を消す |
| `_finding_gaps` | 同上 | 変更 | `(findings, *, mvv_checked=True, unsent_citations=0, closed: Mapping[str, Mapping[str, Any]] = {}, occurrence: int = 0) -> list[dict[str, Any]]` | 番号の付いた指摘を除かず、見送りの区分 `needs_decision` の見送りを欠け `undecided_finding` にする。閉じた `citation_check`・`unsent_citations` は欠けにしない |
| `_gap` | 同上 | 変更 | `(kind: str, name: str, reason: str, occurrence: int) -> dict[str, Any]` | 欠けに `occurrence` を足す |
| `_counts` | 同上 | 変更 | `(findings: Sequence[Finding]) -> str` | 「人の承認を待つ」の数を消し、番号の付いた指摘もほかと同じ終わり方で数える |
| `as_findings`・`as_review`・`summary_of` | 同上 | 変更 | 今のまま | `Finding` と `Review` に足した欄を読み書きする |

`Finding` に `occurrence: int = 0`（行の `opened_round`。無い行は `round`）と `harm: bool = False` を足す。`Review` に `closed: Mapping[str, Mapping[str, Any]] = {}`（判断で閉じた疑似の欠けの名前 → 当てた判断の `choice`・`reason`・`by`）・`occurrence: int = 0`（疑似の欠けの発生回。最後のラウンドの番号）・`harm_exhausted: bool = False` を足す。`Verdict.gaps` の型は `tuple[dict[str, Any], ...]` に変える。定数 `GAP_HELD` を消し、`GAP_UNDECIDED = "undecided_finding"`・`GAP_HARM = "harm_unfixed"` を足す。

### 処理の手順

`_finish` は次の順に上から当てる（今の順に 1・4・5 を足し、`stop_on_hold` の分岐を消す）。

| 順 | 条件 | 結果 |
| --- | --- | --- |
| 1 | `review.harm_exhausted` で、未解決の実害の記録がある | `incomplete`。欠けは、実害の記録ごとの `harm_unfixed` に続けて、実害の記録を除いた行から `_finding_gaps` が組む欠け（`unresolved_finding`・`undecided_finding` など）を並べる。`decide` は `harm_unfixed` を受けないが、続けて並べた欠けは今までどおり受ける。`harm_unfixed` だけを返すと、選べる判断の残る通常の指摘が `Verdict.gaps` から消え、`drive._summary` が停止理由を `review_settled` にして、その判断を受けずに工程が承認ゲートへ進むためである |
| 2 | 予備延長枠の使い切り（`stop` が `incomplete`） | `incomplete`。欠け `no_extension_round`（名前 `rounds`・`occurrence` は最後のラウンドの番号）。文は「`ndf cross-review decide` で欠けごとに判断して打ち直す」 |
| 3 | `INCOMPLETE_REVIEWERS` | 今のまま |
| 4 | `TEST_FAILED` で、`closed` に `tests` が無い | `test_failed`。欠け `test_failed`（名前 `tests`） |
| 5 | `TEST_FAILED` で、`closed` に `tests` がある | 4 を飛ばして 6 以降へ進む。`ok` に着けば、`decisions` にテストのコマンドと理由を載せ、`warnings` には見送ったテストの件数と承認資料の欄を指す固定の文だけを載せる。テストを通ったとは書かない |
| 6 | MVV に関わる欠けが残る | `mvv_unresolved`。文から「人へ戻す」を消す |
| 7 | ほかの欠けが残る | `incomplete` |
| 8 | 欠けが無い | 今のまま（`ok`） |

- 根拠の記述の誤り（NDF の作った指摘）を `gate` で閉じた行は欠けにしないが、`warnings` に「根拠の行の確かめを通っていない: <指摘の id>」を載せる
- `max_rounds` と `drive.CRITICAL_LEFT` の文も、`decide` で判断することと名指す名前を書く文に変える

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `finish` | 番号の付いた未解決の指摘が `unresolved_finding`（`occurrence` 付き）になり、`held_finding` を返さない | 判断の無い 2 件のうち 1 件だけ `closed` でも、残る 1 件が欠けに残る | 知らない終わり方は今のまま `invalid` |
| `_finish` | `tests` を閉じ、ほかの欠けが無ければ `ok` で、`decisions` にコマンドと理由、`warnings` に件数と固定の文（コマンドと理由を含まない） | `tests` を閉じても未解決の指摘が残れば `incomplete`。`harm_exhausted` で未解決の実害の記録と判断の無い通常の未解決の指摘が両方残ると、欠けは `harm_unfixed` と、その指摘の `unresolved_finding`（`occurrence` 付き）の両方 | 停止のどの文にも「人へ戻す」が無い |
| `_finding_gaps` | 見送りの区分 `needs_decision` の見送りが `undecided_finding` | 見送りの区分 `gate`・`decided` の見送りは欠けにならない | — |

## 判断の検査（`decisions_decide.py`。新設）

満たす決定: 決定 1・決定 4・決定 5・決定 10、受け入れ条件 11・13・15・16、不変条件 I3・I4・I5

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `choices` | `domains/crossreview/decisions_decide.py` | 新設 | `(gap: Gap, budget: Budget) -> tuple[str, ...]` | 欠け 1 件で今選べる選択肢を、設計文書の組の表・critical の注・実害の規則で返す |
| `check` | 同上 | 新設 | `(sent: Decision, gap: Optional[Gap], applied: Optional[Decision], latest: Optional[Decision], budget: Budget) -> Checked` | 送られた判断を、追記する・追記せずに成功で返す・断るのどれにするかを決める |
| `same` | 同上 | 新設 | `(a: Decision, b: Decision) -> bool` | 選択肢・理由・決めた者・実害の確認がすべて同じか |
| `pick` | 同上 | 新設 | `(rows: Sequence[Decision], gaps: Sequence[Gap], applied: Mapping[tuple[str, int], Decision]) -> Picked` | 欠けごとに、今の発生回への当てていない最新の判断を 1 件へ絞る。加えて、当てた判断へ実害の確認だけを足した判断を、今の欠けに無い指摘の分も拾う |
| `defer_of` | 同上 | 新設 | `(choice: str, redline: bool) -> str` | 判断で閉じた見送りの区分（`gate` か `decided`）を返す |
| `rotation` | 同上 | 新設 | `(picked: Picked, open_after: Sequence[Gap]) -> Optional[str]` | 判断で足すラウンドを回すか、回すなら延長の理由（`harm` か `decided`）を返す |

型は次のとおりで、どれも `NamedTuple` にする。

| 型 | 欄 |
| --- | --- |
| `Decision` | `finding: str`・`occurrence: int`・`choice: str`・`reason: str`・`by: str`・`harm: bool`・`at: str`・`pool: str`・`seq: int`（記録ファイルの行の番号。1 から） |
| `Gap` | `kind: str`（欠けの種類）・`name: str`・`occurrence: int`・`critical: bool`・`redline: bool`・`citation: bool`（根拠の行の誤り）・`harm_record: bool` |
| `Budget` | `decided_left: int`（判断で足すラウンドの残り）・`harm_left: int`（実害を直すラウンドの残り） |
| `Checked` | `action: str`（`append`・`same`・`invalid`・`precondition`）・`detail: str`・`choices: tuple[str, ...]`・`shown: Optional[Decision]`（`outputs.decision` か `outputs.applied` に返す判断） |
| `Picked` | `decisions: tuple[Decision, ...]`（当てる判断）・`harm: tuple[Decision, ...]`（実害の記録を作る判断） |

- `check`
  - 事前条件: `gap` は `decisions.current_gaps` が返した今の欠け（名前の合うものが無ければ None）。`applied` はその指摘の名前と `sent.occurrence` の組に当てた判断（無ければ None）
  - 事後条件: 設計文書の「判断の打ち直しと当てた後の判断」の表の 1 行と同じ結果になる。`action` が `invalid` のとき `choices` は空、`append` のとき今選べる選択肢を持つ
- `pick`
  - 事前条件: `applied` は状態の `applied_decisions`（指摘の名前・発生回 → 当てた判断。判断の `seq` を含む）から組む
  - 事後条件: `decisions` は、今の欠けごとに、その発生回への当てていない最新の判断を持つ。`harm` は次の 2 つを持つ。(1) `decisions` のうち `harm` が真の判断。(2) `applied` にある組で、当てた判断より `seq` の大きい行のうち、当てた判断との違いが `harm` を足しただけの最新の行。(2) は今の欠けを見ない。当てた後に閉じた指摘は今の欠けに無いため、欠けで絞ると拾えないからである。当てた判断と新しい行は `seq` で区別する
  - (2) の行は `drive._decided` が `journal.add_harm` に渡して実害の記録を作り、`applied_decisions` のその組の `seq` を新しい行の `seq` に進める。同じ行を 2 回拾わない

### 処理の手順

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `choices` | `gap.kind` が `no_extension_round`（予備延長枠の使い切り。`gap.name` は `rounds`。#5198 のマージ後は `extension_rounds>=<値>`）か `unreviewed_fix`（#5198 のマージ後。`gap.name` は `last_round`） | `decided_left > 0` なら `("round",)`、0 なら `()` |
| `choices` | `gap.harm_record`（実害の記録） | `harm_left >= 2` なら `("fix",)`、2 未満なら `()`（`harm_unfixed` になる） |
| `choices` | `gap.kind` が `test_failed`（`gap.name` は `tests`） | 上限の内（`decided_left > 0`）なら `("fix", "skip", "round")`、上限に達したら `("skip",)` |
| `choices` | `gap.citation`（根拠の行の誤り。`gap.kind` は `mvv_unresolved`） | 上限の内なら `("fix", "round")`、上限に達したら `("gate",)` |
| `choices` | ほかの指摘で critical | `decided_left >= 2` なら `("fix", "skip", "round")`、2 未満なら `("skip", "gate")` |
| `choices` | ほかの指摘 | 上限の内なら `("fix", "skip", "round")`、上限に達したら `("skip", "gate")` |
| `check` | `gap` が None で `applied` も None | `precondition` |
| `check` | `applied` があり `same(sent, applied)` | `same`（`shown` は `applied`） |
| `check` | `applied` があり、違いが `harm` を足しただけで、`sent.choice` が `fix` で、`harm_left >= 2` | `append`（`choices` は `("fix",)`） |
| `check` | `applied` があり、ほかに違う（`harm` だけを足したが、`choice` が `fix` でないか `harm_left < 2` の場合を含む） | `invalid`（`shown` は `applied`） |
| `check` | `gap` があり `sent.occurrence != gap.occurrence` | `invalid`（`detail` に今の発生回） |
| `check` | `latest` があり `same(sent, latest)` | `same`（`shown` は `latest`） |
| `check` | `sent.harm` | `choice` が `fix` で `harm_left >= 2` なら `append`、ほかは `invalid` |
| `check` | `sent.choice` が `choices(gap, budget)` に無い | `invalid` |
| `check` | どれでもない | `append` |
| `rotation` | `picked.harm` があるか、未解決の実害の記録が `open_after` にある | `"harm"` |
| `rotation` | `fix` があるか、`no_extension_round` 以外の閉じていない欠けへの `round` がある（#5198 のマージ後の `unreviewed_fix` への `round` を含む。最後の修正を相手役に読ませる） | `"decided"` |
| `rotation` | `no_extension_round`（名前 `rounds`）への `round` しか無い | None（当てた記録だけを残す） |

- `choices` は欠けの種類を `Gap.kind` で比べる。`Gap.name` は指摘の名前か疑似の欠けの名前（`rounds`・`tests`・`citation_check`・`unsent_citations`）で、判断の記録の `finding` と、当てた疑似の欠けを置く `closed_gaps` のキーにだけ使う。表の `rounds`・`tests` は、名前ではなく種類 `no_extension_round`・`test_failed` の欠けを指す。比べる値は `finish_decide` の定数 `GAP_NO_EXTENSION`・`TEST_FAILED` を読み、`decisions_decide.py` に文字列を持たない
- `choices` は、上限に達したラウンドの区分でも `no_extension_round` を除くどの欠けの種類にも選択肢を 1 つ以上返す（I4）。critical の判定は `Gap.critical` だけで行い、予備延長枠の残りを見ない
- `check` の表は上から当てる。適用済みの判断へ `harm` だけを足した判断にも、実害の記録の選択肢（`fix` だけ）と残りの枠（`harm_left >= 2`）の検査を当てる。適用済みの `skip` へ `--harm` を足した判断や、実害を直して読み直す枠が残っていない判断は `invalid` になる

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `CHOICES` | 定数 | `decisions_decide.py` | `("fix", "skip", "round", "gate")` |
| `BY` | 定数 | 同上 | `("conductor", "organizer")`。#5198 のマージ後は `contracts/review_gaps.DECIDERS` を読む（工程の続け方の `recover` と同じ並びを 1 か所に置く。「工程の続け方」の節） |
| `ROUNDS_GAP`・`TESTS_GAP` | 定数 | 同上 | `"rounds"`・`"tests"`（`finish_decide` の欠けの名前を読む）。#5198 のマージ後は `ROUNDS_GAP` を置かない。延長枠切れの欠けの名前は `contracts/review_gaps.required_name` が組み、`decisions_decide` は種類 `GAP_NO_EXTENSION`・`GAP_UNREVIEWED_FIX`（`review_gaps` の定数）で比べる |
| `cross-review.decided-rounds` の `count` | 設定値 | `plugins/ndf/contracts/limits/cross-review.decided-rounds.json` | 2 |
| `cross-review.harm-rounds` の `count` | 設定値 | `plugins/ndf/contracts/limits/cross-review.harm-rounds.json` | 4 |

上限の 2 つの値は上限の設定だけが持ち、`decisions_decide.py` は値を持たない（`Budget` で受ける）。上限の設定ファイルは今の `cross-review.extension-rounds.json` と同じ形（`summary`・`count`・`read_by`）で、`read_by` に `ndf.domains.crossreview.decisions` と `ndf.domains.crossreview.drive` を書く。

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `choices`・`check` | `finish_decide`・`rounds_decide`・`fixgate_decide` の判定 | 各ファイルの最上位の関数を `grep -nE "^def "` で一覧した | 使えない。選択肢を選ぶ判定は無い |
| `pick` | `FindingJournal.pending`・`prior_decide` | 同上 | 使えない。判断の記録を指摘へ絞る関数は無い |
| `rotation` | `rounds_decide.first_extend` | 本文を読んだ | 使えない。前回のラウンドの記録から理由を決めるもので、判断の並びを受けない |
| `same`・`defer_of` | — | `grep -rn "def same\b\|defer" domains/crossreview/` | 同じ役割の関数は無い |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `choices` | 上限の内の通常の指摘に 3 つ、`tests` に 3 つ | critical で残り 2 は `fix` を含み、残り 1 は `("skip", "gate")`。上限に達した `tests` は `("skip",)`、`no_extension_round` は空。欠けは手で組まず、`finish_decide.finish` が予備延長枠の使い切りとテストの失敗で返した欠けをそのまま `Gap` にして渡す | — |
| `check` | 当てる前の判断は `append` | 当てた判断と同じ打ち直しは `same`。当てた `fix` へ `harm` を足しただけは、`harm_left >= 2` なら `append` | 古い発生回・違う判断は `invalid`。当てた `skip` へ `harm` を足した判断と、`harm_left < 2` で `harm` を足した判断も `invalid`。名前が無ければ `precondition` |
| `pick` | 同じ組の判断が 2 件なら後の 1 件 | 古い発生回への判断は選ばない。`fix` を当てて閉じた指摘（今の欠けに無い）へ `--harm` だけを足した行を `harm` に入れ、当てた判断の行自身は入れない | — |
| `rotation` | `fix` があれば `decided` | `rounds` への `round` だけなら None | — |

## 判断の記録（`decisions.py`。新設）と `ndf cross-review decide` の入口

満たす決定: 決定 3・決定 5、受け入れ条件 8・11・16、不変条件 I2・I3・I4

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `path_of` | `domains/crossreview/decisions.py` | 新設 | `(ref: store.StateRef) -> Path` | 判断の記録ファイルのパス（状態ファイルと同じディレクトリの `cross-review-pr<元の番号>-decisions.jsonl`。番号は状態ファイルの名前 `cross-review-pr<番号>-state.json` と同じ）を返す |
| `read` | 同上 | 新設 | `(ref: store.StateRef, warnings: list[str]) -> list[decisions_decide.Decision]` | 判断の記録を読み、壊れた行を注意へ足して除く。各判断の `seq` は、壊れた行も数えた物理行の番号（1 から）にする |
| `current_gaps` | 同上 | 新設 | `(data: Mapping[str, Any], pool: str) -> list[decisions_decide.Gap]` | PR ごとの状態に残した、ラウンドの区分 `pool` の最後の終わり方の欠けから、今の判断を受ける欠けを返す |
| `budget_of` | 同上 | 新設 | `(data: Mapping[str, Any], pool: str) -> decisions_decide.Budget` | 状態のラウンドと上限の設定から、ラウンドの区分 `pool` の残りを数える |
| `decide` | 同上 | 新設 | `(held: store.Held, ref: store.StateRef, sent: decisions_decide.Decision) -> decisions_decide.Checked` | 状態を読んで判断を検査し、`append` なら 1 行足す |
| `cmd_decide` | `domains/crossreview/cli.py` | 新設 | `(args: argparse.Namespace) -> int` | 引数を `Decision` にし、状態のロックの中で `decisions.decide` を呼んで結果 JSON を出す |
| `_decide_parser` | `domains/crossreview/cli_args.py` | 新設 | `(add: Callable[..., argparse.ArgumentParser]) -> None` | `decide` の引数（設計文書の入力の表）を定義する |
| `_run_parser` | 同上 | 変更 | `(add, tool) -> None` | `--stop-on-hold` を消す |

- `decide`
  - 事前条件: 呼び手が `store.state_lock` を持つ（`run` と同じロック。`run` が動いている間は待ち、上限を過ぎれば `LockTimeout`）
  - 事後条件: `append` のときだけ記録ファイルの末尾に 1 行あり、その `seq` は追記の前の物理行の数（壊れた行を含む）+ 1 である
  - 副作用: 記録ファイルへの追記。ロックの中で、ファイルが空でなく末尾が改行で終わらないとき（前の書き込みが途中で止まったとき）は、先に改行を 1 つ書いてから `json.dumps` の 1 行と改行を書く。補わずに追記すると、壊れた行に次の JSON がつながり、成功を返した判断まで壊れた行として捨てられるためである。補った改行で壊れた行は 1 つの物理行として残り、`read` が注意へ足して除く
- `current_gaps` は、状態の `last_finish` だけを読む。`summary.json` は読まない。`summary.json` は保存先のディレクトリに固定の名前で 1 つしかなく、同じ保存先で別の PR か別のラウンドの区分の `run` を打つと上書きされるからである。`last_finish` は `drive._summary` が PR ごとの状態ファイルへ書く値で、ラウンドの区分（`pool`）・最後のラウンドの番号・終わり方の欠けの並び（`Verdict.gaps`）を持つ
  - `last_finish` が無いか、`last_finish.pool` が引数の `pool`（`decide` の `--round-pool`）と違うときは、`precondition` で止める。別の区分の欠けを見て判断を断ったり、同じ名前の欠けへ判断を当てたりしないためである
  - この止め方は `decide` だけのものである。`run` は、`_plan` が区分の一致を確かめてから `_decided` を選ぶので、区分の違う `current_gaps` を呼ばない。承認ゲートの変更要求でラウンドの区分を切り替えた `run` は、前の区分の欠けと判断を当てず、新しい区分の今までの始め方（`FIRST`・`REJECTED` など）へ進む。前の区分の判断の記録は消さずに残す
  - 欠けのうち、組み直しが残した足すべき内容から出る欠け（`unhandled_finding`）は判断を受けないので除く
  - 指摘の欠けの `critical`・`redline`・`citation`・`harm_record` は、状態ファイルの指摘の行から読む

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `cmd_decide` | 状態の保存先が無い | `run` を打っていない・保存先の誤り | `store.open_state` | 止める | `precondition`（3）。`outputs.choices` は空 | 何も書かない。保存先を直して再実行できる |
| `cmd_decide` | ロックが取れない | `run` が動いている | `store.state_lock` の `LockTimeout` | 止める | `precondition`（3） | 何も書かない。`run` の後に再実行できる |
| `decide` | 指摘の名前が状態に無い | 名前の誤り・別の PR | `check` の `precondition` | 止める | `precondition`（3） | 何も書かない |
| `decide` | 選べない選択肢・古い発生回・当てた後の違う判断 | I3・I4 | `check` の `invalid` | 止める | `invalid`（2）。`outputs.choices`、当てた後なら `outputs.applied`、古い発生回なら `outputs.occurrence` | 追記しない。選び直して再実行できる |
| `read` | 壊れた行 | 書き込みの途中で止まった | `jsonl.parse_lines` の数 | 既定値で続ける（その行を除く。`seq` は物理行で数えるので後の行の番号はずれない） | `warnings` に件数 | 次の `decide` は末尾の改行を補ってから正しい行を足せる |
| `current_gaps` | 最後の終わり方が無い | 1 ラウンドも終えていない | 状態の `last_finish` | 止める | `precondition`（3） | 何も書かない |
| `current_gaps` | 最後の終わり方が別のラウンドの区分のもの | `--round-pool` の誤り・後に別の区分の `run` を打った | `last_finish.pool` の比較 | 止める | `precondition`（3）。`detail` に最後の終わり方の区分 | 何も書かない。区分を直すか、その区分の `run` を打ち直してから再実行できる |

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| `decide` と `run`（同じ PR） | 状態ファイル・判断の記録ファイル | どちらも `store.state_lock`（PR ごと）を取る | 同じ判断の打ち直しは `same` で追記しない |
| `decide` どうし（同じ PR の別の指摘） | 判断の記録ファイル | 同上 | `seq` は錠の中で数えるので重ならない |

### ログと記録の出力

| 関数 | 出すもの | レベルまたは書き先 | 出さないもの |
| --- | --- | --- | --- |
| `cmd_decide` | `outputs.decision`・`outputs.choices`（失敗では `outputs.applied`・`outputs.occurrence`） | 結果 JSON | 理由の文は `run_log.redact` で秘密を伏せてから記録ファイルと結果へ書く |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `decide`（追記） | `records.jsonl.append_locked` | 本文を読んだ | 使えない。核の記録の種類（`internal.write_record`）の登録が要り、その形の定義は触るファイルに無い。錠は `store.state_lock` で足りる |
| `read` | `records.jsonl.parse_lines` | 同上 | 使う |
| `current_gaps` | `finish_decide.as_review`・`finish` | 同上 | 使う（欠けの組み方を 2 か所に持たない） |
| `budget_of` | `rounds_decide.in_pool`・`contracts.limits.value` | 同上 | 使う（数え方は `rounds_decide.used_by`） |
| `cmd_decide` | `cli._state_session`・`cli._ok`・`cli._stop` | 同上 | 使う |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `decide` | `append` で 1 行足し、`seq` が続く | 同じ判断の打ち直しで行数が変わらない。末尾の改行が欠けた壊れた行の後に追記すると、新しい行は独立した行として読め、`seq` は壊れた行を数えた番号になる | `invalid`・`precondition` で追記しない |
| `current_gaps` | 止まった結果の欠けがどれも名前と発生回を持つ | `rounds` の欠けの発生回が最後のラウンドの番号。同じ保存先で別の PR の `run` を打った後も、この PR の欠けを返す | `last_finish` が無いか区分が違えば `precondition` |
| `cmd_decide` | 結果 JSON が `outputs.decision`・`outputs.choices` を持つ | — | ロックが取れなければ 3 |

## ラウンドの計画（`rounds_decide.py`）

満たす決定: 決定 4・決定 5、受け入れ条件 11・15・17、不変条件 I5・I8

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `plan` | `domains/crossreview/rounds_decide.py` | 変更 | `(rounds, pending, counts: Counts, reusable: bool, pool: str = "", decided: bool = False) -> RoundPlan` | `PENDING` の次・`FIRST` の前で、`decided` が真なら `Start.DECIDED` を返す |
| `used_by` | 同上 | 新設 | `(rounds: Sequence[Mapping[str, Any]], reasons: Collection[str]) -> int` | 延長の理由が `reasons` の延長ラウンドの数 |
| `next_slot` | 同上 | 変更 | `(plan_, done, number, extend) -> Optional[Slot]` | 延長の理由が `decided`・`harm` なら、その種類の上限だけで回せるかを決める。ほかは予備延長枠で数え、`decided`・`harm` の延長ラウンドを数えない |
| `reserve_left` | 同上 | 変更 | `(plan_, done, slot) -> int` | 今のラウンドの種類（`decided`・`harm`・ほか）の枠の残りを返す |
| `critical_like` | 同上 | 変更 | `(open_, handed) -> bool` | 実害の記録の行（`harm` が真）も critical と同じに扱う。呼び手は `open_` に、そのラウンドで修正担当へ渡す行だけを渡す（「収束ループの駆動」のラウンドの種類ごとに渡す行の表） |
| `no_reserve_detail` | 同上 | 変更 | `(plan_, pool) -> str` | 文から「人へ戻す」を消し、`decide` で欠けごとに判断することを書く |

`Start` に `DECIDED = "decided"` を、延長の理由に `DECIDED_ROUND, HARM_ROUND = "decided", "harm"` を足す。`Counts` に `decided: int`・`harm: int`（上限の設定の値）を、`RoundPlan` に `decided: int`・`harm: int`・`decided_used: int`・`harm_used: int` を足す。この変更の後、`extension_used` は予備延長枠で数える延長ラウンドだけを数える（`decided`・`harm` の延長ラウンドは数えない）。今はすべての延長ラウンドを数えている。

- `plan`
  - 事前条件: `pending` は判定待ちのラウンドの記録か、状態の `decided_slot`（どちらも `kind` を持つ）
  - 事後条件: `decided_slot` があれば `Start.PENDING` で、`decided` の値によらない（I8 の再開）

### 処理の手順

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `next_slot` | `extend` が `decided` で `decided - decided_used(done) > 0` | 延長ラウンド・理由 `decided`・最後のラウンド |
| `next_slot` | `extend` が `harm` で `harm - harm_used(done) > 0` | 延長ラウンド・理由 `harm`・最後のラウンド |
| `next_slot` | `extend` が `decided`・`harm` で枠が残らない | `ValueError` を送出する。呼び手は `decide` で先に断られているので、ここに来るのは実装の誤りである |
| `next_slot` | ほか | 今のまま（予備延長枠の数え方だけが変わる） |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `plan` | 当てていない判断があれば `DECIDED` | `decided_slot` があれば `PENDING`。判断の記録が空なら今と同じ扱い（受け入れ条件 18） | — |
| `next_slot` | 予備延長枠が 0 でも `decided` は回る（受け入れ条件 15） | `decided` を 2 回使うと 3 回目は回らない | 枠の無い `decided` は `ValueError` |
| `reserve_left` | `decided` のラウンドは判断で足すラウンドの残りを返す | — | — |
| `critical_like` | 実害の記録があれば真 | — | — |

承認ゲートの変更要求の後のラウンドの区分の名前（受け入れ条件 17）は `progress/folding.py` が決め、この変更では触らない。今のテストを残す。

## 収束ループの駆動（`drive.py`）

満たす決定: 決定 3・決定 4・決定 5・決定 10、受け入れ条件 11・13・15・16、不変条件 I5・I8

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `_drive_rounds` | `domains/crossreview/drive.py` | 変更 | `(run, launch, reader_for) -> Outcome` | `_plan` の後、`DECIDED` なら `_decided` へ進む |
| `_plan` | 同上 | 変更 | `(run: _Run) -> rd.RoundPlan` | 上限の設定 2 つを `Counts` に渡す。状態の `last_finish.pool` が今の起動のラウンドの区分と同じで、その区分に当てていない判断があるか `decided_finish` が残るときだけ、`decided` を真にする |
| `_pending_record` | 同上 | 変更 | `(run: _Run) -> Optional[dict[str, Any]]` | 判定待ちのラウンドが無ければ `decided_slot` を返す |
| `_decided` | 同上 | 新設 | `(run: _Run, launch: Launcher) -> Outcome` | 判断を当て、回すなら `decided_slot` と一緒に保存してから回し、回さないなら終わり方を決め直す |
| `_carried_head` | 同上 | 新設 | `(run: _Run) -> Optional[str]` | ラウンドを回さずに終えるとき、前回の相手役の全員が読んだラウンドの head を、4 つの条件がそろうときだけ返す |
| `_rounds_from` | 同上 | 変更 | `(run, launch) -> Outcome` | `decided_slot` から再開し、`decided`・`harm` のラウンドで critical か実害の記録を直した後は同じ理由で読み直すラウンドを続ける |
| `_round` | 同上 | 変更 | `(run, slot, launch) -> Optional[str]` | ラウンドの記録を足す 1 回の `_save` で、今の `decided_slot` を消し、下の「続ける規則」で次の `extend` が `harm` か `decided` に決まったときはその `decided_slot` を書く |
| `_judged` | 同上 | 変更 | `(run, slot, record, prep, launch) -> Optional[str]` | テストが通ったら行 `tests` を直したにする。`pre_fix` の残りは `rd.reserve_left` の種類別の値を使う。相手役の全員がラウンドの head を読んだときだけ、`journal.stamp_heads` でそのラウンドで判定した行に head を書く |
| `_summary` | 同上 | 変更 | `(run, final, rounds, reused=False, carried: Optional[str] = None) -> Outcome` | `carried` があれば、それをレビュー済みの head として返す。`Review` に `closed`・`occurrence`・`harm_exhausted` を渡す。終わり方を決めたら、状態の `last_finish`（ラウンドの区分・最後のラウンドの番号・欠けの並び）を書き、`decided_finish` を消して、1 回の `_save` で保存する。終わり方が `incomplete` で、残った欠けのどれにも `decisions_decide.choices` が選択肢を返さなければ、停止理由を `review_settled` にし、`journal.record_settled` で行 `settled` を書いてから同じ `_save` で保存する。MVV の記録（`drive_mvv._mvv_results`）はその後に書くので、行 `settled` が記録に入る |

- `_decided`
  - 事前条件: `run.plan.start` が `DECIDED`。状態のロックを持つ
  - 事後条件: 当てた判断の組（指摘の名前・発生回・`seq`）が状態の `applied_decisions` にある。回すなら `decided_slot` が、回さないなら `decided_finish`（ラウンドを回さずに終わり方を決め直す途中だという印）がある。どちらも当てた判断と 1 回の `_save` で書く（I8）
  - 副作用: 状態ファイルの書き込み。回すときは相手役と修正担当の起動
- `_carried_head` が見る条件は、設計文書の「処理の流れ」の `DECIDED` の 5 の表（リポジトリと PR・head・比較元・ラウンドの区分）と同じである

### 処理の手順

`_decided` は次の順に進む。

1. `decisions.read` で判断を読み、`decisions.current_gaps` で今の欠けを組み、`decisions_decide.pick` で当てる判断を選ぶ。状態に `decided_finish` だけが残り、当てる判断が無いとき（前の起動が 5 の途中で止まったとき）は、2 から 4 を飛ばして 5 の判定から進む
2. 指摘の判断を `journal.apply_decision` で、`tests` の `skip` を `journal.record_tests_skip` で（head は最後のラウンドの記録の `record["tests"]["head"]`）、疑似の欠け（`citation_check`・`unsent_citations`・`tests`・`rounds`）の判断を `run.data["closed_gaps"]` へ当てる。`Picked.harm` の判断は、今の欠けへの判断も、当てた判断へ実害の確認だけを足した判断も、`journal.add_harm` で実害の記録を作る。後者は `applied_decisions` のその組の `seq` を新しい行の `seq` に進める
3. `decisions_decide.rotation` で回すかを決める
4. 回すとき: `decided_slot`（次の番号・延長の理由・ラウンドの区分・`last: True`）を `run.data` に置き、`_save` を 1 回打ってから `_rounds_from` を呼ぶ
5. 回さないとき: 先に `_carried_head` を呼び、その結果で次の 3 つに分ける。どれも、当てた判断と次の印を 1 回の `_save` で書いてから進む
   - head を返した: `decided_finish` を置いて保存し、`_summary(run, 前回の終わり方, 0, carried=head)` を返す。予備延長枠の使い切りは、未解決の指摘か critical が残るときだけ `run.stop` に置く
   - None を返し、判断で足すラウンドが残る: 延長の理由 `decided` の `decided_slot` を置いて保存し、`_rounds_from` で読み直すラウンドを 1 つ回す。予備延長枠からは使わない。この経路に入るのは予備延長枠を使い切った後が多く、予備延長枠で数えると同じ `no_extension_round` に戻って止まり続けるためである。`rounds` への `round` は判断で足すラウンドが残るときだけ受けるので（`choices`）、`rounds` への `round` を当てたときはこの経路になる
   - None を返し、判断で足すラウンドが残らない: 当てた判断が `skip`・`gate` だけのときに限る。`decided_finish` を置いて保存し、`_summary(run, 前回の終わり方, 0)` を返す。結果は欠け `no_extension_round` の `incomplete` で、`choices` は空を返す。ほかに選べる判断の残る欠けが無ければ停止理由を `review_settled` にする（「工程の続け方」の節）。工程は `harm_unfixed` と同じく `incomplete` と同じ行き先で承認ゲートへ進み、判断を待って止まり続けない
   - `_summary` は `last_finish` を書き、`decided_finish` を消して保存する。`_summary` の前に止まっても、次の起動の `_plan` が `decided_finish` を見て `DECIDED` に入り、同じ状態から同じ終わり方を出す

実害の記録と通常の `fix` の判断が同時にあるときは、実害の記録を先に `harm` のラウンドで直す。`harm` のラウンドで修正担当へ渡すのは実害の記録だけである（`handable` の結果を実害の記録に絞る）。`decided_fix` を持つ通常の行は、実害の記録がすべて閉じるか `harm` の枠を使い切るまで修正担当へ渡さずに持ち越し、その後の `decided` のラウンドで渡す。通常の修正を `harm` の枠に数えないためである。

ラウンドの種類ごとに、修正担当へ渡す行と、修正の前の判定（`pre_fix`）に使う行は次のとおりである。`pre_fix` の critical の判定（`critical_like`）には、そのラウンドで渡す行だけを渡す。渡さない行を含めると、`harm` の枠を使い切って未解決のまま残った実害の記録が critical として数えられ、残り 1 枠の `decided` のラウンドで通常の major の修正を始める前に止まるためである。渡さない行は、終わり方の判定（`_finish`）では今までどおり数え、未解決の実害の記録は `harm_unfixed` の欠けになる。

| ラウンドの延長の理由 | 修正担当へ渡す行と、`pre_fix` に使う行 | 残りの枠 |
| --- | --- | --- |
| `harm` | 未解決の実害の記録だけ | `harm` の残り |
| `decided` | 未解決の行のうち、実害の記録を除いたもの（`decided_fix` を持つ行を含む） | 判断で足すラウンドの残り |
| ほか | 今のまま（`handable` の全部） | 予備延長枠の残り |

次の `extend` を決める「続ける規則」は、ラウンドを判定し終えた時点で下の表から決め、そのラウンドの記録と同じ 1 回の `_save` で `decided_slot` として書く（`_round`）。ラウンドの記録だけを保存した直後に止まると、当てた判断は次の起動で選び直されず、通常の修正を続ける手がかりが状態に残らないためである。次の起動は `decided_slot` から `PENDING` で続ける。

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `_rounds_from` の続き | `harm` のラウンドの後に未解決の実害の記録が残り、`harm` の残りが 1 以上 | 次の `extend` を `harm` にする。前のラウンドで直せていなければ、このラウンドで修正担当へ再び渡す。渡すかどうかは `pre_fix` が `harm` の残りで決める（直した後に読み直すラウンドが残らなければ渡さない） |
| `_rounds_from` の続き | `harm` のラウンドの後に、実害の記録がすべて閉じたか、未解決の実害の記録が残って `harm` の残りが 0 になった | `harm` のラウンドを終える。未解決の実害の記録が残っていれば、`run.data` に `harm_exhausted` を記録する。その後に `decided_fix` を持つ未解決の行が残り、判断で足すラウンドが残れば（critical の行があれば残り 2 以上）、次の `extend` を `decided` にする。どちらかが無ければ `_summary` へ進み、残った `decided_fix` の行は未解決の欠けになる |
| `_rounds_from` の続き | `decided` のラウンドで critical を直した | 次の `extend` を `decided` にする |
| `_rounds_from` の続き | `decided` のラウンドで critical でない修正 | 今のまま責了（`ending` が `signed_off`） |
| `_summary` | `run.data` に `harm_exhausted` があり、未解決の実害の記録が残る | `Review.harm_exhausted` を真にする |
| `_summary` | 終わり方が `incomplete` で、残った欠け（`Verdict.gaps` の全部。`_finish` の順 1 では、`harm_unfixed` に続けて並べた通常の指摘の欠けを含む）のどれにも `decide` が選択肢を返さない | 停止理由を `review_settled` にし、`journal.record_settled` で行 `settled` を書く。行 `settled` は `gate_findings` で種類 `settled` の項目になり、MVV の記録では保留になる |
| `_summary` | 行 `settled` があり、終わり方が `review_settled` でなく、終わり方の欠けの `name` に行の `settled_gaps` のどれも無い | 行 `settled` を `fixed` にする |
| `_summary` | 行 `settled` があり、終わり方が `review_settled` でなく、終わり方の欠けの `name` に行の `settled_gaps` のどれかが残る | 行 `settled` を変えない（`deferred` のまま） |

実害の枠を使い切ったことは、通常の修正を止める条件にしない。実害の記録が直らなくても、呼び出した AI が受け入れた通常の `fix` は、判断で足すラウンドの枠の内で修正担当へ渡す。結果は `harm_unfixed` で `incomplete` のままで、`_finish` の順 1 が先に当たる。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_decided` | 当てる行が無い | 判断の後に状態が変わった | `apply_decision` の `KeyError` | 止める（`DriveStopped("precondition")`） | `precondition`（3） | 何も書かない。`decide` を打ち直してから再実行できる |
| `_decided` | 書いた直後に止まった（回すとき） | プロセスの終了 | 次の起動の `_plan` | 再開（`decided_slot` で `PENDING`） | 無し | 同じ番号のラウンドを回し、判断で足すラウンドの数は 1 のまま |
| `_decided` | 書いた直後に止まった（回さないとき） | プロセスの終了 | 次の起動の `_plan`（`decided_finish`） | 再開（`DECIDED` に入り、5 の判定から進む） | 無し | 同じ状態から同じ終わり方を出す |
| `_carried_head` | 条件がそろわない | 判断の後のコミット・ベースの移動 | 4 つの条件の比較 | 判断で足すラウンドの枠から延長ラウンドを 1 つ回す | 無し | 判断で足すラウンドが残らなければ、`no_extension_round` の `incomplete` で承認ゲートへ進む |

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| `run` と `decide` | 状態ファイル・判断の記録ファイル | `store.state_lock` | 当てた組は `applied_decisions` にあるので、打ち直しで二重に当てない。`decided_slot` は I8 のとおり再開する |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `_decided` | `_rounds_from`・`_save`・`_summary` | 本文を読んだ | 使う（回す部分は今のループに任せる） |
| `_decided`（判定待ちの記録） | `store.PENDING_REVIEW` と `reviewing.pending` | 同上 | 使えない。相手役の出力を持つ記録で、回す前には書けない。`decided_slot` を足す |
| `_carried_head` | `reviewed_pr.read_by_all_this_run` | 同上 | 使えない。今回の起動のラウンドが 0 件だと None を返す。状態の最後のラウンドの記録（`scope_decide.reusable_record` が読む欄）を読む |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `_decided` | `fix` を記録して打ち直すと、`decided` のラウンドで修正担当へ渡り `fixed` で閉じる（受け入れ条件 13）。修正担当が見送りの区分 `needs_decision` で見送った指摘に `fix` を記録して打ち直しても、同じく修正担当へ渡る。`fix` を当てて閉じた指摘へ `--harm` だけを足して打ち直すと、実害の記録ができ、`harm` のラウンドが回る | 2 件のうち 1 件だけ `skip` なら相手役を起動せず、1 件が欠けに残る（受け入れ条件 16）。`rounds` への `round` だけで head が変わっていなければ回さない。予備延長枠を使い切った後に `rounds` へ `round` を記録し、head が動いてから打ち直すと、`decided` のラウンドで読み直し、`no_extension_round` に戻らない | 書いた直後に止めて打ち直すと `PENDING` で同じ番号を再開し、数は 1 のまま（I8）。回さない経路で保存の直後に止めて打ち直すと、止めずに走らせたときと同じ終わり方と `last_finish` になる |
| `_carried_head` | 4 つがそろえば前回の head を返す | head が変われば None | — |
| `_plan` | 最後の終わり方と同じ区分に当てていない判断があれば `decided` が真 | 前の区分に当てていない判断と `last_finish` が残ったまま、変更要求で別の区分の `run` を打つと、`decided` は偽で、新しい区分の今までの始め方になる（`precondition` で止まらない） | — |
| `_round` | 最後の `harm` のラウンドの記録を保存した直後に止めて打ち直すと、同じ書き込みで保存した `decided` の `decided_slot` から再開し、持ち越した通常の `fix` が修正担当へ渡る | `harm` の枠を使い切り、未解決の実害の記録が残る状態で、判断で足すラウンドが残り 1 のとき、通常の major の `fix` だけを渡すラウンドは `pre_fix` で止まらず修正担当を起動する。終わり方は `harm_unfixed` の `incomplete` | — |
| `_rounds_from` | 実害の記録を直した major のラウンドの後に `harm` の読み直すラウンドが回る。実害の記録が未解決のまま `harm` の枠を使い切り、通常の `fix` が残り、判断で足すラウンドも残るときは、`decided` のラウンドが回って通常の `fix` が修正担当へ渡り、最後の結果は `harm_unfixed` の `incomplete` になる。実害の記録と通常の `fix` が同時にあると、`harm` のラウンドでは実害の記録だけを修正担当へ渡し、通常の `fix` は後の `decided` のラウンドで渡す（`decided` の数は `harm` のラウンドで減らない） | 読み直しで実害の記録が直っていないと分かり、`harm` の残りが 2 以上なら、次の `harm` のラウンドで修正担当へ再び渡す | — |
| `_summary` | 選択肢の残らない欠けだけで終えると `review_settled` で、行 `settled` の `settled_gaps` に欠けの名前が載る。後の起動で行の欠けがどれも残らずに終えると、行 `settled` が `fixed` になる | `harm` の枠を使い切り、判断を受けていない通常の未解決の指摘が残ると、`harm_unfixed` と並んでその指摘の欠けが `Verdict.gaps` と `last_finish` に載り、停止理由は `review_settled` にならず、その指摘へ `decide` を打てる。後の起動が、行 `settled` の欠けを残したまま新しい選択肢の出た `incomplete` で終えると、行 `settled` は `deferred` のまま | — |

## 記録のコメントと結果の出力（`report_decide.py`・`outputs.py`）

満たす決定: 決定 1・決定 9・決定 10、受け入れ条件 3・4・14、不変条件 I7

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `gate_findings` | `domains/crossreview/report_decide.py` | 新設 | `(rows: Sequence[Mapping[str, Any]], repo: Optional[str], pr: int) -> list[dict[str, Any]]` | 承認ゲートで見る指摘（番号の付いた指摘・見送りの区分 `gate` の見送り・行 `tests`・行 `settled`・実害の記録）を、設計文書の `outputs.gate_findings` の形で返す |
| `result_outputs` | 同上 | 変更 | `(signed_off, tests, gate: Sequence[Mapping[str, Any]] = ()) -> dict[str, Any]` | `outputs.gate_findings` を載せる（空でも空の並びを置く） |
| `_finding_rows` | 同上 | 変更 | `(findings, repo=None) -> list[str]` | 番号の列を全行に載せ、判断で閉じた行に決めた者・理由・日時を載せる。行 `tests` だけは、「指摘」と「見送った理由」の欄に定数 `TESTS_SKIPPED_LABEL`（関連するテストの失敗を見送った。内容は承認資料の欄「承認ゲートで見る指摘」）を載せ、行の `text`・`reason`（テストの名前・コマンド・理由）を写さない。判定役が下げた指摘の理由を定型の文にする今の扱い（#4363）と同じ形である |
| `_left_label` | 同上 | 変更 | `(f, repo) -> str` | 定数 `REDLINE_LABEL`（「人の承認を待つ」）を消し、番号の付いた指摘もほかと同じ終わり方で書く |
| `_count_summary` | 同上 | 変更 | `(findings) -> str` | 承認ゲートで見る指摘の件数を足す |
| `_run_locked` | `domains/crossreview/cli.py` | 変更 | `(args, cfg, state_repo, session) -> int` | `fin.finish` から `stop_on_hold` を外し、`report_decide.gate_findings` の結果を `result_outputs` へ渡す。head は渡さない（項目の head は行ごとの `judged_head`） |

`gate_findings` は見送りの区分 `needs_decision` の見送りを載せない。1 つの行は 1 つの `kind` だけで載せ、`kind` は次の表を上から当てて決める。行 `tests`・行 `settled`・実害の記録は、汎用の `gate` より先に分類する。行 `settled` は、停止理由 `review_settled` で終えたときに残った欠けを `journal.record_settled` が書いた行である。停止の欠けは行ではないので、行にしてから渡すことで、`gate_findings` は今の引数（指摘の行）のまま `settled` を組める。行 `tests` は `record_tests_skip` が見送りの区分 `gate` で書くので、`gate` を先に判定すると `kind: tests` にならず、リリース承認ゲートの検査（`check_gate_findings`）から漏れるためである。`text` は `run_log.redact` で伏せた後の値にする。

| 順 | 行の条件 | `kind` |
| --- | --- | --- |
| 1 | 番号の付いた指摘（終わり方によらない） | `redline` |
| 2 | 行の名前が `tests`（`by: "tests"`） | `tests` |
| 3 | 行の名前が `settled`（`by: "settled"`） | `settled` |
| 4 | 実害の記録（`harm: True`） | `harm` |
| 5 | 見送りの区分 `gate` の見送り | `gate` |

実害の記録の項目（`kind: harm`）と行 `settled` の項目（`kind: settled`）には、終わり方を表す `resolved`（行が閉じていれば真、未解決なら偽）を載せる。行 `settled` は、後の起動で欠けが解けると `fixed` になる（`record_settled`）。閉じた項目も載せるのは、後の工程の結果で前の工程の未解決の項目を置き換え、リリース承認ゲートの断る理由と省かない理由から外すためである（「実害が残るときの承認の断り」「承認ゲートを省くかの検査」）。ほかの種類の項目には載せない。

各項目の `head` には、行の `judged_head`（その行を判定したラウンドで、相手役の全員が読んだ head）を入れる。起動全体のレビュー済みの head（`got.reviewed_head`）は使わない。起動全体の head を全行に付けると、前の head でしか確かめていない行まで、今の head で確かめたように見えるためである。`judged_head` は、後のラウンドで相手役がその行を出し直すか確かめ直したときだけ新しい head に変わる（`stamp_heads`）。`judged_head` の無い行は、`head` を空（None）にする。

ラウンドを回さずに終える起動（`_decided` の 5）では、行の `judged_head` は前の起動のラウンドの head のまま残る。その後に PR の head が動いていれば、項目は今の head と合わない。承認資料はこれらの項目を外さず、「今の head では確かめていない判定」として本文と理由を載せる（「承認資料」の節）。

`outputs.py` は出力ファイル（`--reviewed-out`・`--reviewed-pr-out`）の書き込みだけを持つので、`gate_findings` の追加では変えない。結果 JSON の `outputs` を組むのは `report_decide.result_outputs` なので、設計文書の「設計の結果」の触るファイルからも外した。

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `gate_findings` | 番号の付いた指摘の `skip` が `kind: redline` で番号と本文つき（決定 1）。`record_tests_skip` が書いた行 `tests`（見送りの区分 `gate`）が `kind: tests` になる。`record_settled` が書いた行 `settled` が `kind: settled` になり、残った欠けの名前と理由が `text` に載り、`head` が None で、`resolved` が偽 | 後の起動で `fixed` になった行 `settled` は `kind: settled` で `resolved` が真。`needs_decision` の見送りは載らない。番号の付いた直した指摘も載る。ラウンド 1 で判定し、ラウンド 2 で確かめ直さなかった行の `head` はラウンド 1 の head のまま（ラウンド 2 の head にならない）。`judged_head` の無い行は `head` が None | — |
| `record_tests_skip` から承認ゲートの検査まで | `tests` の `skip` を `record_tests_skip` で当てた行から `gate_findings` を組み、`asking.valid_findings`・`stage_inputs` を経て `check_gate_findings` が省かない理由（種類別の件数。テストの名前と見送った理由は承認資料の欄にだけ載る）を返す | — | — |
| `_finding_rows` | 判断で閉じた行に決めた者・理由・日時（I7） | 行 `tests` の `text`・`reason` に書いたテストの名前・コマンド・理由が、記録のコメントの表と「注意」のどちらにも出ず、固定の文だけが載る | 番号の列を落とすと落ちる |

## 見送りの区分（`mvv_decide.py`・`review-criteria.json`・`fixer.py`・`plan_runs.py`）

満たす決定: 決定 2、受け入れ条件 5・6

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `defer_holds` | `domains/records/mvv_decide.py` | 変更 | `(defer: Any) -> bool` | 保留にしない見送りの区分を `filed`・`not_applicable`・`decided` にする（`needs_decision`・`gate`・無い・知らない値は保留） |
| 修正担当の指示の組み立て | `domains/crossreview/fixer.py` | 変更 | 今のまま | 結果の形の `defer` の並びを `needs_decision|gate|filed|not_applicable` にする（`decided` は判断だけが書く） |

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `DEFER_NEEDS_DECISION`・`DEFER_GATE`・`DEFER_DECIDED` | 定数 | `domains/records/mvv_decide.py` | `"needs_decision"`・`"gate"`・`"decided"`（`DEFER_NEEDS_USER` を消す） |
| `DEFERS` | 定数 | 同上 | 5 つの見送りの区分 |
| `_SETTLED_DEFERS` | 定数 | 同上 | `filed`・`not_applicable`・`decided` |
| `defer` の文 | データ | `plugins/ndf/contracts/data/review-criteria.json` | 5 つの見送りの区分の意味。`needs_decision` は「呼び出した AI の判断が要る」、`gate` は「承認ゲートで人が見るものに当たる（実環境や利用者のデータを操作しないと確かめられない指摘を含む）」。修正担当への指示に、移行・データの修正・検証のコマンドを実環境や利用者のデータへ向けて打たないことを足す（設計文書の「文脈と制約」） |
| `CHANGE_REQUEST` | 定数 | `progress/plan_runs.py` | 反映できないときは見送りの区分 `gate` の見送りにする文 |
| `defer` の値の並び | スキーマ | `plugins/ndf/contracts/schemas/internal/mvv-validation.schema.json` | 5 つの見送りの区分 |

`needs_user` の古い記録は知らない値として保留のまま残る（`defer_holds` が真を返す）。

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `defer_holds` | `gate`・`needs_decision` は真、`decided` は偽 | `needs_user`・None は真 | — |

## 単位のレビューの起動と単位の結果（`launch_scripts.py`・`units_invoke.py`）

満たす決定: 決定 9・決定 10、受け入れ条件 3

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `UNIT_REVIEW` | `core/route/launch_scripts.py` | 変更 | 定数 | `--stop-on-hold` を消す。`--repo`・`--pr`・`--reviewed-pr-out` は今のまま |
| `_unit_gate_findings` | `progress/units_invoke.py` | 新設 | `(report: Optional[Mapping[str, Any]], landed_head: Optional[str], landed: bool) -> list[dict[str, Any]]` | 単位の実装のプランの結果の `outputs.gate_findings` に、単位の HEAD（`landed_head`）と取り込んだか（`landed`）を足して返す |
| `_unit_record` | 同上 | 新設 | `(unit_dir: Path, landed: bool) -> UnitRecord` | 承認資料のためだけに、単位の最新の回の記録を、回を選ぶ親・結果の置き場・ファイルの所有者を確かめて読む。マージ済み（`landed` が真）なのに期待する記録が無ければ、読めなかったとする。`units_flow.round_state` は呼ばない。`UnitRecord` は `report`（保存したプランの結果）・`head`（単位の HEAD）・`unreadable`（読めなかった理由。読めたら None）を持つ `NamedTuple` |
| `_stage_gate_findings` | 同上 | 新設 | `(ctx: Context, units: Sequence[Unit], branches: Mapping[str, str], landed: Collection[str]) -> list[dict[str, Any]]` | 単位ごとに `_unit_record`（マージ済みかを `landed` で渡す）を呼び、`_unit_gate_findings` を組んでつなぐ。マージ済みの単位（`landed` にキーがある）は `landed: True`、ほかは `landed: False`。読めなかった単位は、種類 `unreadable` の項目 1 件（単位の名前と理由）にする |
| `run_stage` の終わり（`_after_units` と、`units_flow.stopped_stage` で止まった結果を組む所） | 同上 | 変更 | 今のまま | 止まった結果（`units_flow.stopped_stage`）と、全単位がマージされた後の結果（`_after_units`）のどちらでも、`_stage_gate_findings` の並びを工程の結果の `outputs.gate_findings` に載せる |

`land` は、単位の作業の結果が OK のとき、マージの前に `outputs.gate_findings` を見る。未解決の実害の記録（`kind: harm` で `resolved` が偽）があれば、マージせずに `UnitsStopped`（種類 `harm_unfixed`、理由に `<repo>#<pr>:<id>` の並び）を送出する。今の単位の停止と同じ経路で止まり、止まった回の結果は `landed: False` で集まる（設計文書の「実害が残るときの配布の止め方」）。マージだけを打ち直す経路（`got is None`）では、同じ判定を `_unit_record(unit_dir, landed=False)` の `report` で行う。`unreadable` が返ったときも、実害の有無を確かめられないので、マージせずに同じ種類で止める。プランの結果の `outputs` は、ステップの結果の `outputs` を後のステップの値が勝つ形で重ねたものである（`core/plan/runner.py` の `recorded_outputs`）。cross-review は判断を当てた行を含むジャーナルの全体から `gate_findings` を組むので、最後のレビューの値で足りる。

単位の判定は、新しい記録ファイルを書かずに、プランの実行がその回の保存先にすでに残した結果から読む。新しいファイルを `land` で書くと、プランの結果を保存した後、そのファイルを書く前に中断したときに判定が失われるためである。この中断の後は、`units_flow.resume_of` がレビューした head の一致を見てマージだけを打ち直し、`land` は `got is None` で呼ばれるので、プランの結果を受け取らない。保存済みのプランの結果を読めば、この経路でも同じ判定を集められる。

この設計では、承認資料と、承認ゲートを省くかの判定に使う値を、どれも所有者を確かめてから読むようにする。今の `plan_runs.previous` は `run.json` と結果のバックアップを普通の JSON の読み込みで読み、所有者もほかの利用者の書き込み権限も確かめない。HEAD のファイルだけを確かめても、共有の保存先でほかの利用者が結果の本文を書き換えれば、承認する人に見せる指摘や見送りの理由を足したり消したりできる。そこで `_unit_record` は次のように読む。

1. 単位の保存先と結果のバックアップの置き場（`plan_runner.RESULTS_DIR`）を、作らずに `worker_paths.open_workdir` で開き、どちらにも `worker_paths.check_unshared(wd)` を当てる。ほかの利用者がこの 2 つのディレクトリの中の名前を作る・変える・消すことができれば、`EntryUnsafe`（`shared`）になる。ファイルの中身を確かめるだけでは、ほかの利用者が新しい回やバックアップの名前を退避させて、古い回か「記録が無い」を選ばせることを防げないためである
2. 開いた単位の保存先から、`run.json` を持つ番号の最も大きい回を選ぶ（`units_flow.round_state` と同じ選び方）。選んだ回のディレクトリにも `worker_paths.check_owned` を当てる。その回の保存先を開き、`run.json`、結果のバックアップ（`run.json` の `key` から `durable.run_name` で求めた名前）、`stopped-head`、`reviewed-head` を、どれも `worker_paths.read_file(..., owned=True)` で読む。呼んだ利用者が持ち、グループとほかの利用者が書き込めないファイルだけを読む
3. 単位の HEAD は `stopped-head` を使い、無ければ `reviewed-head` を使う。マージだけを打ち直した経路では `stopped-head` が無いことがあるが、`reviewed-head` は打ち直しの条件で今の HEAD と一致している

4. マージ済みの単位（`landed` が真）で、`run.json` を持つ回か結果のバックアップが無ければ、空の結果にせず `unreadable`（理由「マージ済みの単位の記録が無い」）を返す。マージ済みの単位は、プランの結果を保存してからマージするので、記録があるはずである。記録が無いことを空の判定として扱うと、記録を消すだけで承認対象の操作を承認資料から外せる。マージされていない単位で記録が無いときは、今のまま空の結果にする（プランを呼ぶ前に止まった単位がある）

`worker_paths.EntryError`（`EntryUnsafe`・`EntryUnreadable` など）と JSON の形の誤りは、`_unit_record` の中で受け、`unreadable` に理由を入れて返す。外へは送出しない。承認資料を作る処理を止めず、読めなかったことを承認する人に見せるためである。今の `units_flow.round_state` は `_own_records` で同じファイルを `owned=True` で読み、確かめを通らなければ `EntryUnsafe` を送出する。承認資料の読み出しはこの関数を通らないので、この例外で止まらない。

単位の項目が承認資料のどこに出るかは、次のとおりである（`asking.valid_findings` の表と同じ）。

| 単位の状態 | 承認資料での扱い |
| --- | --- |
| マージ済みで、項目の `head` が単位の HEAD と一致する | 有効な項目 |
| マージ済みで、単位の HEAD が取れないか、項目の `head` と違う | 今の head では確かめていない判定（本文と理由を載せる） |
| マージされずに止まった | 古い判定（件数だけ） |
| 記録を読めなかった（種類 `unreadable`） | マージ済みかによらず、今の head では確かめていない判定に、単位の名前と読めなかった理由を載せる。リリース承認ゲートを省かない理由にも数える |

| 経路 | 今のコードの振る舞い | この詳細設計での集め方 |
| --- | --- | --- |
| 単位が止まった | `land` は `_unit_stop_of` の例外を送出し、単位の項目を返さない。工程の結果は `units_flow.stopped_stage` が組む | 止まった回に保存したプランの結果から、`landed: False` で集める |
| プランの結果を保存した後、マージの結果を残す前に中断し、マージだけを打ち直した | `land` は `got is None` で呼ばれ、プランの結果を受け取らない。`stopped-head` が無いことがある | 保存済みのプランの結果から集め、HEAD は `reviewed-head` を使う |
| マージ待ちから再開した | 同上 | 同じく保存済みのプランの結果と `stopped-head` から集める |
| 前の起動でマージ済み（`already_merged`） | 今回の起動では `land` を呼ばない | 最新の回の保存済みのプランの結果から、`landed: True` で集める |
| 全単位がマージされた | `_after_units` がスプリントの PR を開く | `_stage_gate_findings` の並びを、PR を開けたときも開けずに止まったときも載せる |

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_unit_gate_findings` | 保存したプランの結果に `outputs.gate_findings` が無いか並びでない | 前の版のプランの結果・レビューの前に止まった | 形の確かめ | 既定値で続ける（空の並び） | 無し | 無し |
| `_unit_record` | マージされていない単位で、回が無い・保存したプランの結果が無い | プランを呼ぶ前に止まった・結果を保存する前に止まった | `run.json` と結果のバックアップの有無 | 既定値で続ける（`report` は None で、項目は空） | 無し | 無し |
| `_unit_record` | マージ済みの単位で、回が無い・保存したプランの結果が無い | 記録を消された・名前を変えられた | `run.json` と結果のバックアップの有無と `landed` | 受けて `unreadable` に理由「マージ済みの単位の記録が無い」を入れる（送出しない） | 承認資料の「今の head では確かめていない判定」に単位の名前と理由。リリース承認ゲートを省かない | 無し |
| `_unit_record` | 単位の保存先か結果のバックアップの置き場で、ほかの利用者が名前を作る・変える・消すことができる | 共有の保存先の権限 | `worker_paths.check_unshared` の `EntryUnsafe`（`shared`） | 受けて `unreadable` に理由を入れる（送出しない） | 同上 | 無し |
| `_unit_record` | 選んだ回のディレクトリ・`run.json`・結果のバックアップ・HEAD のファイルが所有者かほかの利用者の書き込み権限の確かめを通らない、または読めない | 共有の保存先でほかの利用者が書いた・壊れた | `worker_paths.read_file` の `EntryError`、JSON の読み込み | 受けて `unreadable` に理由を入れる（送出しない） | 承認資料の「今の head では確かめていない判定」に単位の名前と理由。リリース承認ゲートを省かない | 無し |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `_unit_gate_findings` | `core/plan/runner.recorded_outputs`・`units_flow.unit_item` | 本文を読んだ | 使う（読むのはプランの結果の `outputs` だけ） |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `UNIT_REVIEW` | 起動が `--pr` と `--reviewed-pr-out` を持ち、`--stop-on-hold` を持たない（`tests/route/test_templates.py` の今のテストを直す） | — | — |
| `_unit_gate_findings` | 項目に `landed_head` と `landed` が付く | 空の並び | 形の違う値は空 |
| `land` | 未解決の実害の記録が無ければ今のままマージする | 直った実害の記録だけならマージする。マージだけを打ち直す経路でも、保存済みの結果に未解決の実害の記録があれば止まる | 未解決の実害の記録があれば `harm_unfixed` で止まり、マージしない。打ち直しの経路で記録を読めなければ止まる |
| `_stage_gate_findings` | マージした単位の項目が `landed: True` で工程の結果に載る | 単位が止まった結果にも、その単位の項目が `landed: False` で載る。プランの結果を保存した後、マージの結果を残す前に中断してマージだけを打ち直した単位の項目も、`reviewed-head` を HEAD にして載る | マージされていない単位で、保存したプランの結果が無ければ空。マージ済みの単位で記録が無いか、単位の保存先か結果の置き場でほかの利用者が名前を変えられると、種類 `unreadable` の項目 1 件になる。マージ済みで HEAD が取れない単位の項目は「今の head では確かめていない判定」になる。ほかの利用者が書き込める `run.json`・結果のバックアップ・`stopped-head` のどれかがあると、例外を送出せず、種類 `unreadable` の項目 1 件になる |

## 計画の質問と回答（`progress/plan/__init__.py`・`progress/plan/cli.py`）

満たす決定: 決定 6・決定 7・決定 8、受け入れ条件 9・10・19、不変条件 I6

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `consult_request` | `progress/plan/__init__.py` | 新設 | `(conn: sa.Connection, sprint_id: str, consult: Consult) -> tuple[str, bool]` | 断る条件を確かめ、種類 `review_decision` のリクエストを開くか、同じ組の同じ対象のリクエスト（開いていても閉じていても）のキーを返す |
| `answerable_request` | 同上 | 変更 | `(view: lane.PlanView, key: str, answer: RequestAnswer) -> lane.Request` | 種類 `review_decision` への `--by organizer` は、本文の `choices` のどれかか `undecided` を受ける。本文に `source` を持つ `review_decision` は断る。ほかの種類は今のまま |
| `_review_answer_args` | `progress/plan/cli.py`（実装計画のプレリファクタリングの後は `cli_requests.py`） | 新設 | `(a: argparse.Namespace, request: lane.Request) -> None` | 種類 `review_decision` のリクエストへの回答が、承認の記録へ渡る引数（`--gate`・`--notes`・`--drop`・`merge_approval.seen_argv` の値）を 1 つでも持てば `Refused`。ほかの種類では何もしない |
| `_record_request_answer` | 同上 | 変更 | 今のまま | `answerable_request` の直後、回答が記録済みかを見る前に `_review_answer_args` を呼ぶ。記録済みの回答と同じ結果をもう一度送ったときも検査を通る |
| `_evidence_argv` | 同上 | 変更 | 今のまま | 本文の種類が `review_decision` なら、`gate_question` を調べる前に None を返す（承認の記録のコマンドを組まない） |
| `parser`・`COMMANDS` | 同上 | 変更 | 今のまま | `consult` を登録する |

`Consult` は `dataclass(frozen=True)` で、`group: str`（同じ停止の相談の組。下の形）・`repo: str`（`owner/name`）・`pr: int`・`round_pool: str`・`finding: str`・`occurrence: int`・`question: str`・`choices: tuple[str, ...]` を持つ。組の名前は `_cmd_consult_open` が停止の識別子から組み、呼び出し側の文字列を受けない。単位のレビューの停止は `unit:<ブランチ>@<止まりの時刻>`（`--unit` と、`ndf progress wait` の単位の項目の `next.argv` にある `--stopped-at` の値）、工程の停止は `stage:<工程>@<停止の番号>`（`--stage`・`--stop`）である。再開のコマンドはリクエストに保存しない。`_cmd_consult_apply` と `_cmd_consult_list` が、組の名前と今のスプリントの記録から `consult_continue` で組む（下の節）。#5198 のマージ後は、工程の続け方の形のために `target: str`（`finding`・`recovery`）・`stage: Optional[str]`・`stop: Optional[int]` を足し、`target` が `recovery` のときは `pr`・`finding`・`occurrence` を持たない（`pr` と `occurrence` は 0、`finding` は空）。組の名前は `recovery:<工程>@<停止の番号>` である。工程の続け方の形は `round` のための材料（`metrics.recovery.review`）を本文に持たず、`_cmd_consult_apply` が適用するときに同じ停止の記録から読む。`_cmd_consult_open` は `--stage`・`--stop` と `--pr`・`--finding`・`--occurrence` のどちらか一方の組だけを受け、両方か片方の欠けた組は `invalid`（終了コード 2）で断る。質問は `--question-file`（`-` なら標準入力）から読み、プロセスの引数に載せない。リクエストの本文は `kind: "review_decision"`・`lane`・`sprint_state`（スプリントの ID。`answered_row` が回答を載せる作業を引く）と `Consult` の欄である。`kind` は `consult_request` が書き、`source`（質問の分類）は持たせない。`choices` は、`target` が `finding` なら `fix`・`skip`・`round`・`gate`、`recovery` なら `round`・`reopen:<戻し先>`・`cancel` の語だけを受け、外の値・重複・空の並びは `_cmd_consult_open` が `invalid`（終了コード 2）で断る（設計文書の「レビューの判断を承認の記録から切り離す」）。

`lane.Request` に、開いた時刻 `opened_at: Optional[datetime]` と閉じたときの結果 `outcome: Optional[str]` を足す。`lane/fold.py` の `_fold_plan_event` は、`request_opened` を畳むときに事象の `at` を `opened_at` に入れる。`_fold_closed` は、`request_closed` の本文の `outcome` を `outcome` に入れる（`release`・`level` と同じく本文から写す）。`consult_waited` の `expired` の判定と、`apply`・`list` が閉じた相談の結果を返すのに使う。今の種類のリクエストは本文に `outcome` を持たないので、`outcome` は None のままで、今の読み手は変わらない。

- `consult_request`
  - 事後条件: 開いたときは計画に `request_opened` が 1 件ある。使い直したときは何も書かない
  - 副作用: 計画のステートマシンへの書き込み（`open_request`）

### 処理の手順

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `consult_request` | `lane.sprint_row` が None | `Refused`（レーンの作業が無い） |
| `consult_request` | スプリントの作業（`lane.sprint_row` が返したもの）の状態が `running` でない | `Refused`（スプリントの作業が動いていない。状態の名前を添える） |
| `consult_request` | 計画の状態が `running` でない | `Refused`（計画が止まっている） |
| `consult_request` | 同じスプリント（本文の `sprint_state`）・組・リポジトリ（大文字と小文字を区別せずに比べる）・PR・ラウンドの区分・指摘・発生回のリクエストがある（開いていても閉じていても） | そのキーを返す（新しく開かない） |
| `consult_request` | スプリント・組・リポジトリ・PR・ラウンドの区分・指摘・発生回のどれかが違う | 新しく開く |
| `answerable_request` | 種類 `review_decision`・`--by organizer`・`result` が `choices` にあるか `undecided` | 受ける |
| `answerable_request` | 種類 `review_decision`・`--by organizer`・`result` が `choices` に無く `undecided` でもない | `Refused` |
| `answerable_request` | 種類 `review_decision` で、本文に `source` がある | `Refused`（選択肢によらない） |
| `answerable_request` | ほかの種類・`--by organizer` | 今のまま（`returned` だけ） |
| `_evidence_argv` | 種類 `review_decision` で、`--gate` も承認の材料の引数も無い | None（`ndf answer`・`ndf release-steps answer` を打たない） |
| `_evidence_argv` | 種類 `review_decision` で、`--gate` か承認の材料の引数がある | `Refused`（何も記録しない） |

`review_decision` は、レーンを持ち越すリクエストの並び（`progress/plan/run.py` の `ASKING_KINDS`）にも、利用者へ問う質問の種類にも入れない。この変更で、オーガナイザーの手順書に、この種類を利用者へ中継せずに回答すると書く（「手順書と確定仕様」の表）。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `consult_request` | 断る条件に当たる | 並列開発計画の外・スプリントの作業か計画が止まっている | 上の判定表 | 止める（`model.Refused`） | `Refused`（4）。レーンの conductor は決められないときの選択を記録する（決定 8） | 計画へ書かない |
| `answerable_request` | 選択肢の外の回答 | オーガナイザーの打ち間違い | 上の判定表 | 止める | `Refused`（4） | 記録しない。選び直して再実行できる |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `consult_request` | `ask_request`・`open_request`・`lane.sprint_row`・`record_decided` | 本文を読んだ | `open_request` と `lane.sprint_row` を使う。`ask_request` はラッパーの名前でレーンを引く形で、スプリントの ID を受けないので使えない |
| `_cmd_consult_open` | `_cmd_decided` | 同上 | 同じ形（スプリントの ID を位置引数で受ける）に揃える |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `consult_request` | スプリントの作業と計画が `running` なら開く | 同じ組なら、閉じたリクエストでも使い直す。発生回・リポジトリ・スプリントのどれかが違えば別に開く（別のリポジトリの同じ番号の PR の `tests` は別のリクエスト） | 断る条件の表のそれぞれで `Refused`、計画へ書かない（決定 8） |
| `answerable_request` | `review_decision` へ選択肢と理由を記録でき、回答がレーンの作業へ返る（受け入れ条件 10） | — | 承認ゲートの質問（`lane_question`）への `--by organizer` は `returned` 以外を断る（受け入れ条件 19）。本文に `source` を持つ `review_decision` への回答を断る |
| `_evidence_argv` | `review_decision` への `gate` の回答で None を返し、`_sub_result` が呼ばれない（承認の記録が書かれない） | — | — |
| `_record_request_answer` | — | — | `review_decision` への回答に `--gate`・`--notes`・`--drop`・承認の材料の引数のどれかを添えると、初めての回答でも、記録済みの回答と同じ結果をもう一度送ったときでも `Refused` で、何も書かない |
| `_cmd_consult_open` | 指摘の形・工程の続け方の形の語だけの `--choices` を保存する。組の名前が停止の識別子から組まれ、本文に再開のコマンドが無い。質問を標準入力から受け、秘密鍵のブロックと資格情報の代入の形が伏せてある | — | 語の外・重複・空の `--choices` を `invalid` で断り、計画へ書かない |
| `_fold_plan_event`・`_fold_closed` | `review_decision` の `opened_at` に開いた事象の時刻、`outcome` に閉じた事象の本文の値が入る | 今の種類のリクエストの `outcome` は None | — |

## 相談の回答の待ちと適用（`progress/plan/__init__.py`・`progress/plan/cli.py`・`progress/plan/deliver.py`）

満たす決定: 決定 6・決定 7・決定 8、受け入れ条件 10、設計文書の「`ndf lanes consult`（新設）と `ndf lanes answer` の変更」

サブコマンドの引数と出力は、設計文書の `consult` の表のとおりである。`_consult_parser` は `consult` の下に `open`・`wait`・`apply`・`list`・`close` の 5 つの子を置き、`consult` 自身には引数を持たせない。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `answer_request` | `progress/plan/__init__.py` | 変更 | 今のまま | 種類 `review_decision` の回答は、理由を `run_log.redact_output` で伏せてから `request_answered` だけを書き、`lane.record_answer`（`row_answered`）を呼ばない。返りの「レーンの作業を特定できたか」は真にする |
| `answerable_request` | 同上 | 変更 | 今のまま | `review_decision` の回答に `undecided` も受ける |
| `pending` | `progress/plan/deliver.py` | 変更 | 今のまま | 種類 `review_decision` のリクエストを返送の対象から除く |
| `consult_waited` | `progress/plan/__init__.py` | 新設 | `(view: lane.PlanView, sprint_id: str, now: datetime, total: float) -> dict[str, Waited]` | スプリントの開いた相談を持つ組ごとに、待ちを終えるかを決める純粋な関数。`Waited` は `state`（`answered`・`closed`・`plan_ended`・`expired`・`waiting`）・`answered`・`unanswered`（キーの並び）を持つ。判定の順は下の表 |
| `consult_requests` | 同上 | 新設 | `(view: lane.PlanView, sprint_id: str, key: Optional[str] = None) -> list[lane.Request]` | 種類が `review_decision` で本文の `sprint_state` が `sprint_id` のリクエストだけを返す。`key` を渡せばその 1 件で、無ければ `PlanInputError`。`wait`・`apply`・`list`・`close` と `ndf lanes request close` は、排他の外と中の両方でこれを通して読む |
| `consult_continue` | 同上 | 新設 | `(group: str, conn: sa.Connection, sprint_id: str) -> Optional[list[list[str]]]` | 組の名前から再開のコマンドを組む。単位の停止は `units_wait.resume_command` と同じ形、工程の停止は `retry`（理由は固定の文）→ `next`。組の停止がスプリントの今の記録（単位の止まりの時刻か工程の停止の番号）に無ければ None |
| `settle_request` | 同上 | 新設 | `(conn: sa.Connection, pid: str, key: str, outcome: str, by: str, reason: str) -> None` | `request_closed` を書き手 `workflow`（`model.WORKFLOW_ACTOR`。今の `ndf lanes question` の開く書き手と同じ）で書き、本文に `outcome` と閉じた者 `by` を入れる。事象の書き手の契約（`contracts/workflow/progress.json`）は変えない |
| `consult_argv` | 同上 | 新設 | `(request: lane.Request) -> list[list[str]]` | 回答済みのリクエストから、上から順に打つ子のコマンドの引数の並びの並びを組む純粋な関数。理由は計画に記録した伏せた後の値を使う。値は `--<名前>=<値>` の 1 要素にする。指摘の形は `decide` 1 つ。工程の続け方の形は、#5198 のマージ後の作業で足すまで `PlanInputError` |
| `_consult_parser` | `progress/plan/cli.py`（実装計画のプレリファクタリングの後は `cli_requests.py`） | 新設 | `(sub: Any) -> None` | `consult` と 5 つの子の引数を定義する |
| `_cmd_consult_open` | 同上 | 新設 | `(a: argparse.Namespace, conn: sa.Connection, repo: str) -> dict[str, Any]` | 停止の識別子から組の名前を組み、`--question-file` か標準入力の質問を `run_log.redact_output` で伏せ、引数を `Consult` にして `consult_request` を呼ぶ |
| `_cmd_consult_wait` | 同上 | 新設 | `(a: argparse.Namespace, where: run.Where) -> dict[str, Any]` | `parallel-wait.poll` の `interval` ごとに計画を読み、`consult_waited` がどれかの組に `waiting` 以外を返すか、`seconds` に達したら、組ごとの状態を返す。書かない。`total` も `parallel-wait.poll` の `seconds` |
| `_cmd_consult_apply` | 同上 | 新設 | `(a: argparse.Namespace, where: run.Where) -> dict[str, Any]` | リクエストごとの排他の中で `consult_requests` で読み直し、設計文書の「適用の結果」の表のとおりに子を打って閉じる。`decide` は子のプロセス、`recover`・`row end` は同じプロセスの関数として呼ぶ。組が済めば `consult_continue` を返す |
| `_cmd_consult_list` | 同上 | 新設 | `(a: argparse.Namespace, conn: sa.Connection, repo: str) -> dict[str, Any]` | `consult_requests` が返すスプリントの相談を、開いたものも閉じたものも、組ごとに状態・`outcome`・組が済んだか・`consult_continue` つきで返す |
| `_cmd_consult_close` | 同上 | 新設 | 同上 | リクエストごとの排他の中で `consult_requests` で読み直し、未回答なら理由を `run_log.redact_output` で伏せて `outcome: unanswered` で閉じ、回答済みなら閉じずに `answered` を返す |
| `_cmd_request_close` | 同上 | 変更 | 今のまま | 種類 `review_decision` では、リクエストごとの排他の中で未回答のときだけ `outcome: withdrawn` で閉じ、回答済みは `Refused` |

`Consult` の欄は「計画の質問と回答」の節のとおりである。待ちの上限は `parallel-wait.poll`（読み手に `ndf.progress.plan.cli` を持つ）だけを使い、上限の設定のファイルを足さない。

### 処理の手順

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `consult_waited` | 計画が `cancelled`・`completed` | すべての組が `plan_ended`（ほかの条件より先に見る） |
| `consult_waited` | 組のどれかが `outcome: withdrawn` で閉じた | その組は `closed` |
| `consult_waited` | 組の開いた相談がすべて回答済み | その組は `answered` |
| `consult_waited` | 組の開いた相談のうち最も古い `opened_at` から `total` 秒以上 | その組は `expired` |
| `consult_waited` | ほか（計画が `running`・`paused`） | `waiting` |
| `_cmd_consult_apply` | 設計文書の「適用の結果」の表の各行 | 同じ表の扱い。1 つ目の子の終了コードが 2・3 なら `stale`。2 つ目以降の子の失敗とほかの失敗は閉じない |
| `_cmd_consult_apply`・`_cmd_consult_close` | キーのリクエストの種類が `review_decision` でないか、`sprint_state` が位置引数のスプリントと違う（排他の外でも中でも） | `PlanInputError`（2）。何も書かない |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `answer_request` | `review_decision` の回答で `request_answered` だけが書かれ、レーンの作業の `answered_seq` が変わらない。秘密に見える値を含む理由が、事象の理由・本文・`ndf lanes status` のどれでも伏せてある | `undecided` を受ける | 選択肢にも `undecided` にも無い回答は `Refused` |
| `pending` | `review_decision` の回答済みのリクエストは返送の対象に入らず、ほかの種類は今のまま入る | — | — |
| `consult_waited` | 組の 2 件ともに回答があればその組だけ `answered` で、ほかの組は `waiting` | 1 件だけ回答した間は `waiting`。ほかのスプリントの相談は組に入らない。計画が `paused` でも `waiting`。`total` 秒ちょうどで `expired` | 計画が `cancelled` なら、回答の有無によらず `plan_ended` |
| `settle_request` | 計画のステートマシンへ実際に追記でき（`model.check_writer` を通る）、本文に `outcome` と `by` が載る | — | — |
| `consult_argv` | 戻りが並びの並びで、指摘の形は 1 つ。理由・指摘の名前・区分が `--<名前>=<値>` の 1 要素で、`-修正` で始まる理由と引用符・改行・`$(...)`・`;` を含む理由が、`ndf cross-review decide` の本物の解析器（`cli_args`）で同じ値に戻る | — | 工程の続け方の形は `PlanInputError` |
| `_cmd_consult_apply` | 子が `ok` なら `applied` で閉じ、組が済んで停止が残っていれば `outputs.continue` が `consult_continue` の値 | 閉じたリクエストへの 2 回目は子を打たず、`applied` なら `ok`、`stale`・`withdrawn` なら `ok` でない。停止がもう無ければ `continue` を返さない | 1 つ目の子が終了コード 2 なら `stale` で閉じる。2 つ目以降の子の失敗やほかの失敗なら閉じない。未回答なら `Refused`。ほかのスプリントのキーは `PlanInputError` |
| `consult_continue` | 単位の停止は `ndf progress resume <ID> --unit <ブランチ> --stopped-at <時刻>`、工程の停止は `retry` → `next` | — | 組の停止が今の記録に無ければ None |
| `_cmd_consult_close`・`_cmd_request_close` | 未回答のリクエストを閉じる | 回答と閉じる操作を同じキーで並べて打っても、閉じたリクエストに回答が残らないか、回答済みのリクエストが閉じないかのどちらか。`consult close` が回答済みを見たら `answered` を返す | `ndf lanes request close` は回答済みのリクエストを `Refused`。ほかのスプリントのキーは `PlanInputError` |
| 再開の手順（手動確認） | 開き終える前・最後の `apply` の後・工程を進める前・`recover` の後で `close` の前のそれぞれで止め、手順書の再開の手順を流すと、組の相談に無い欠けだけが開き（閉じた相談の欠けは開き直さない）、済んだ適用と代わりの判断は重ねて記録されず、停止が残っていれば `continue` が打たれる。単位の停止は `ndf progress wait` の単位の項目からも戻る | — | — |

## 承認ゲートを省くかの検査（`progress/gate/checks.py`）

満たす決定: 決定 9・決定 10、受け入れ条件 3

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `MvvFacts` | `progress/gate/checks.py` | 変更 | 欄 `gate_findings: tuple[str, ...] = ()` を足す | 承認対象に入る種類 `redline`・`tests`・`harm`（`resolved` が偽のもの）・`unreadable`・`settled`（`resolved` が偽のもの）の項目（有効な項目と、今の head では確かめていない項目）の種類を、1 件に 1 つずつ持つ。テストの名前・見送りの理由・読めなかった理由などの本文は持たない。直った実害の記録と、欠けが解けて閉じた行 `settled` は数えない |
| `check_gate_findings` | 同上 | 新設 | `(f: MvvFacts) -> Optional[str]` | 項目が 1 件でもあれば、種類別の件数と、内容は承認資料の欄「承認ゲートで見る指摘」にあることだけを述べる固定の文を返す（今の `check_review_holds` と同じ形）。テストの名前・見送りの理由・読めなかった理由は文に入れない |
| `CHECKS_BY_GATE` | 同上 | 変更 | 定数 | `release` にだけ `check_gate_findings` を足す |

今のコードでは、`may_skip` を呼ぶのは MVV 判定のステップ（`domains/records/mvv_gate.py` の `_skip_decision`）で、`MvvFacts` もそこで組む。判定のステップは工程の入力（`inputs`）だけを受け、工程の記録を読まない。そこでこの詳細設計では、有効な項目を工程の側で数えて入力に載せる。

1. 工程の入力を組む `progress/stage_inputs.py` が、リリース承認ゲートの判定のステップの入力に `gate_findings` を足す。`gate_findings` は、`asking.sprint_gate_findings` と `asking.valid_findings` で分けた項目のうち、有効な項目と今の head では確かめていない項目の種類を並べたもので、次の 5 種類を入れる。
   - `redline`: 番号の付いた指摘。終わり方によらず入れる。承認対象の PR の指摘も、取り込まれた単位の PR の指摘も入れる。設計承認の後の実装で単位の PR に足された認証・認可の変更（共通原則の C2）を、リリース承認ゲートで必ず人に見せるためである（決定 10）
   - `tests`: 見送ったテストの失敗
   - `harm`: `resolved` が偽のもの。直った記録は承認資料と履歴に残すが数えない
   - `unreadable`: 単位の記録を読めなかったもの
   - `settled`: 判断の残らないまま `review_settled` で終えた欠けで、`resolved` が偽のもの。後の起動で欠けが解けて閉じた記録は承認資料と履歴に残すが数えない

   本文と理由は並びに入れない。`mvv_gate` は省かない理由 `why` をそのまま PR のコメントに載せるが、PR のコメントは承認資料と違って閲覧範囲を限れない（`private` の判定を通らない）ためである。本文と理由は、閲覧範囲で載せ方を変える承認資料の欄だけで読める。今の head で確かめていない見送りと、記録を読めなかった単位は、確かめた見送りよりも人が見る必要が高いので、数から外さない。今の `NO_SKIP` と同じ経路である
2. `mvv_gate.py` が入力の `gate_findings` を `MvvFacts.gate_findings` に入れてから `may_skip` を呼ぶ

今のリリース承認ゲートは、MVV 判定では省かれない（`progress/model.py` の `MVV_SKIP_GATES` は `design` だけで、`mvv_gate._skip_decision` が理由 `RELEASE_KEPT` を足す）。この変更の後も省かない判定は変わらない。`check_gate_findings` の文は省かない理由の並びに載る。この文が省く判定を止めるのは、リリース承認ゲートを省けるようにする別の課題（#4105。この変更の範囲の外）が入った後である。そのときも、有効な `redline` の項目が 1 件でもあれば `may_skip` が偽になるので、番号の付いた指摘のある変更は人のリリース承認を経ずに配布されない。

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `stage_inputs` から `may_skip` まで | 取り込まれた単位の PR の結果に、C2 の番号の付いた指摘（`kind: redline`）だけがある。工程の入力の `gate_findings` に `redline` が入り、`mvv_gate` が組んだ `MvvFacts` で、`release` を省ける設定（`MVV_SKIP_GATES` に `release` を足した状態）でも `may_skip` が偽になる | 同じ `redline` の項目の `head` が今の head と違う（今の head では確かめていない）場合も、入力に入り、`may_skip` が偽になる | 取り込まれずに止まった単位の PR の `redline` だけなら入力に入らない |
| `check_gate_findings` | 直った実害の記録（`resolved` が真）と閉じた行 `settled`（`resolved` が真）だけなら None。前の工程の結果に `resolved` が偽の `settled` があっても、後の工程の結果に同じ PR・id の `resolved` が真の項目があれば None。有効な `tests` が 1 件あれば、MVV 判定の結果が「従う」でも `may_skip(facts, verdict, "release")` が偽で、理由に種類別の件数が載る。取り込まれた単位の PR の有効な `redline`（C2 など）が 1 件あれば、`release` を省ける設定（`MVV_SKIP_GATES` に `release` を足した状態）でも `may_skip` が偽になる | 項目が空なら None（取り込まれずに止まった単位の古い判定は工程の側で除いてある）。今の head では確かめていない `tests` の項目は省かない理由に入る | 返す文に、テストの名前・見送りの理由・読めなかった理由の文字列が入らない（項目の本文に秘密に見える値を入れても、理由の文に出ない） |

## 実害が残るときの承認の断り（`progress/gate/answering.py`）

満たす決定: 決定 5、設計文書の「実害が残るときの配布の止め方」

この節では、承認対象の PR（スプリントの PR）に、今の head で直ったと確かめていない実害の記録が残るリリース承認ゲートで、承認の回答を断る。取り込んだ単位の PR の記録は読まない。実害の残る単位は、マージの前に `units_invoke.land` が止めるからである（「単位のレビューの起動と単位の結果」）。承認を通す引数は足さないので、`ndf answer` の引数（`gate/entry.py`）と `Answer` は変えない。

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `blocking_findings` | `progress/gate/asking.py` | 新設 | `(v: run.View, q: Question) -> list[str]` | リリース承認ゲートで承認を断る実害の記録を、`<repo>#<pr>:<id>` の並びで返す。設計承認ゲートでは空 |
| `_check_answer` | `progress/gate/answering.py` | 変更 | 今のまま | 承認の回答で `blocking_findings` が空でなければ、回答を書かずに断る（行は待ちのまま残る）。断る理由に並びを載せ、差し戻しなら受けると添える。差し戻しは今のまま受ける |
| `gate_findings_lines` | `progress/gate/asking.py` | 変更 | 今のまま | 実害の記録の項目を `<repo>#<pr>:<id>` と終わり方（未解決・直った）で示し、`blocking_findings` の並びがあれば「承認できない理由」として欄の先頭に置く |

`blocking_findings` は、承認資料と同じ `sprint_gate_findings` を使う。承認資料で見せた項目と、断る判定に使う項目を同じにするためである。

| 順 | 条件 | 結果 |
| --- | --- | --- |
| 1 | 設計承認ゲート | 空（断らない） |
| 2 | 項目の PR が承認対象の PR でない（取り込んだ単位の PR） | 入れない |
| 3 | 同じ `(repo, pr, id)` の実害の記録の項目が複数の工程の結果にある | 後の工程の項目だけを使う |
| 4 | `kind: harm` で `resolved` が偽 | 並びに入れる |
| 5 | `kind: harm` で `resolved` が真、かつ `head` が `q.target.head` と違う（空を含む） | 並びに入れる |
| 6 | `kind: harm` で `resolved` が真、かつ `head` が `q.target.head` と同じ | 入れない |
| 7 | ほか（`unreadable`・`tests`・`redline`・`gate`） | 入れない（省かない理由と資料の表示は今の設計のまま） |

順 5 で入れた記録を外すのは、差し戻しの後の cross-review である。`drive` は、閉じた実害の記録の `judged_head` が今のラウンドの head と違えば、その記録を相手役への確かめ直し（`recheck_rows`）に名前で載せる。全員が「直った」と答えれば `stamp_heads` が `judged_head` を今の head に進め、1 人でも「直っていない」と答えれば行を未解決に戻す。

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `blocking_findings` | 承認対象の PR に未解決の実害の記録があれば `<repo>#<pr>:<id>` が入る。今の head で直った記録になれば空になる | 直った記録でも `head` が今の head と違えば入る。取り込んだ単位の PR の記録と `unreadable` は入らない | 設計承認ゲートでは空 |
| `_check_answer` | 並びが空なら今のまま承認を受ける | 差し戻しは並びがあっても受ける | 並びがあれば承認を断り、行は待ちのまま残り、理由に並びが載る |

## 承認資料（`progress/gate/asking.py`）

満たす決定: 決定 9、受け入れ条件 3

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `sprint_gate_findings` | `progress/gate/asking.py` | 新設 | `(v: run.View) -> list[dict[str, Any]]` | スプリントのすべての工程の済んだステップの結果から `outputs.gate_findings` を集める |
| `valid_findings` | 同上 | 新設 | `(items: Sequence[Mapping[str, Any]], q: Question) -> Sorted` | 項目を、有効な項目・今の head では確かめていない項目・古い判定の件数の 3 つに分ける（`Sorted` は `valid`・`unverified`・`stale` を持つ `NamedTuple`） |
| `gate_findings_lines` | 同上 | 新設 | `(v: run.View, q: Question, *, private: bool = True) -> list[str]` | 欄「承認ゲートで見る指摘」の行を組む |
| `material` | 同上 | 変更 | `(v, q, *, private=True) -> str` | 「MVV 判定」の欄の後に新しい欄を置く（設計承認ゲートとリリース承認ゲートの両方） |
| `mvv_lines` | 同上 | 変更 | `(out, gate, pr, head, *, private=True, shown: Collection[tuple[int, str]] = ()) -> list[str]` | 新しい欄に本文を載せた指摘（PR と id の組）は、保留の欄で件数と参照だけにする |

### 処理の手順

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `valid_findings` | 項目の PR が質問の PR で、`head` が `q.target.head` と同じ | 有効 |
| `valid_findings` | 項目が単位の PR で、`landed` が真で、`head` が `landed_head` と同じ | 有効 |
| `valid_findings` | 項目の種類が `unreadable`（単位の記録を読めなかった） | 今の head では確かめていない項目（単位の名前と読めなかった理由を載せる） |
| `valid_findings` | 項目が単位の PR で、`landed` が偽（取り込まれずに止まった単位） | 古い判定に数える（承認対象に入らないので件数だけ） |
| `valid_findings` | ほか（質問の PR か取り込まれた単位の PR で、`head` が空か、照らす head と違う） | 今の head では確かめていない項目 |
| `gate_findings_lines` | 今の head では確かめていない項目がある | 有効な項目の後に小見出し「今の head では確かめていない判定」を置き、有効な項目と同じく番号・本文・閉じ方・理由・決めた者を並べる。判定した head と、照らした head も添える |
| `gate_findings_lines` | `private` が偽 | 件数と全文の参照先だけを載せ、本文と理由を載せない |
| `gate_findings_lines` | 有効な項目が無い | 「- （無し）」 |

同じ PR の中で同じ id の項目が複数の工程の結果にあれば、後の工程の項目だけを残す。

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `gate_findings_lines` | 取り込まれた単位の PR の項目が、リリース承認ゲートの資料に番号・操作・理由つきで並ぶ | 判断を当てた後に head が動き、ラウンドを回さずに `incomplete` で終えた PR の `redline`・`tests` の項目は、「今の head では確かめていない判定」に本文と理由つきで並ぶ。取り込まれずに止まった単位の項目は「古い判定」の件数に入る | `private` が偽なら理由の文が載らない |
| `mvv_lines` | 新しい欄と同じ指摘は、保留の欄で件数と参照だけになる（本文は 1 回だけ出る） | — | — |

## 工程の続け方（`progress/run_failed.py`・`progress/recover.py`。#5198 のマージ後）

満たす決定: 決定 11・決定 12、受け入れ条件 20〜24

この節のコードは、#5198 が `main` へマージされ、スプリントのブランチへ取り込んだ後の形を起点にする（決定 12）。関数の名前と行は PR #5198 の head（2026-12-04 に読んだもの）で確かめた。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `_choices` | `progress/run_failed.py` | 変更 | `(s: Stop, *, review: bool) -> list[dict[str, Any]]` | `review` が真なら `round`（推奨。1 番目）・`reopen`（`s.earlier` の戻し先ごと）・`cancel` の順に組む。偽なら `reopen`・`cancel` を組み、最も後ろの戻し先（`s.earlier` の最後）の `reopen` を推奨にする。各項目に `deciders` を付ける。引数の `required`・`recommended` を外す |
| `recovery_of` | 同上 | 変更 | `(s: Stop) -> dict[str, Any]` | `ask_source`・`recommended`・`settings_writable` を出さない。`choices` は、`required` が None でも組む（空にしない）。`passes_review` と `launch_by_default` が真で、`s.round_pool`・`s.repo`・`s.pr` がどれも読めたなら `_choices(s, review=True)`、どれかが欠けたら `_choices(s, review=False)` とする。`round` を載せるときだけ `review`（`round_pool`・`repo`・`pr` は `s` の同じ名前の欄、`gaps` は `s.gaps` の `kind`・`name`・`occurrence`）を足す。`sign_off`・`required`・`explanation`・`checks` は今のまま |
| `Stop` | 同上 | 変更 | 欄 `round_pool: str`・`repo: str`・`pr: int` を足し、`settings_writable` を外す | 止まったレビューの起動に渡した `--round-pool`・`--repo`・`--pr` の値。読めなければ空（`pr` は 0）で、どれか 1 つでも空なら `round` を載せない |
| `_well_formed_gaps` | 同上 | 変更 | 今のまま | 今の `kind`・`name`・`reason`・`severity` に加えて、`occurrence` が `bool` でない 1 以上の整数なら写す。停止の事象に書く欠けも、`failed_gaps`（`ndf progress show` と `metrics.recovery` が読む）も、この関数を通る |
| `count_findings` | 同上 | 変更 | 今のまま | 今の数え方に加えて、`undecided_finding`（判断の要る見送り）を `findings.undecided` に、`harm_unfixed`（実害の残る指摘）を `findings.harm` に数える。欠けの種類の語は `contracts/review_gaps.py` に置く |
| `can_sign_off` | 同上 | 変更 | 今のまま | `findings.undecided` か `findings.harm` が 1 以上なら偽 |
| `pending_command` | 同上 | 変更 | 今のまま | 記録した判断から続きのコマンドを組む。キー `answer` を `reason` にする。旧い形の記録（`legacy_of` が真）には使わない |
| `legacy_of` | 同上 | 新設 | `(answered: Mapping[str, Any]) -> bool` | 記録した回答が #5198 の形か。`choice` が `extend`・`via` が `chat`・キー `value` か `answer` がある・`by` が `BY` に無い、のどれかなら真 |
| `legacy_pending` | `progress/recover.py` | 新設 | `(v: View, s: stages.StageDef, rec: Recovery, stop: Stop) -> Optional[dict[str, Any]]` | 旧い形の記録の続きのコマンドを、設計書の「旧い形の記録」の表のとおりに組む。工程が動いた後なら None。`reopen`・`cancel` は `run_failed.failed_routes` と同じ形の `retry --later reopen`・`cancel` のコマンドを、`extend` で `recovery_applied` があれば止まった工程の `retry` を、設定を書き換える前の `extend` なら `round` の `command` を返す |
| `recovery_reason` | 同上 | 変えない | 今のまま | 工程を動かす事象の理由の文。`by=`・`via=` に新しい値の並びが入るだけ |
| `recovery_metrics` | `progress/recover.py` | 変更 | `(v: View, s: stages.StageDef, ev: model.Event, gaps: list[dict[str, str]], st: store.Store) -> Optional[dict[str, Any]]` | 引数 `writable` と、元の clone の設定を読む処理を外す。`Stop.round_pool`・`Stop.repo`・`Stop.pr` を、工程の作業場所の `values.json` のレビューの起動の並びから読む（`launched_by_default` と同じ値。並びの最後の 2 つが `plan_runs.POOL_FLAG` と区分の名前で、`--repo`・`--pr` は同じ並びのオプションの値）。記録した回答が旧い形なら `pending` を `legacy_pending` で組む |
| `recovery_answer` | `progress/plan/__init__.py` | 新設 | `(conn: sa.Connection, sprint_id: str, key: str) -> Optional[RecoveryAnswer]` | 回答の ID のリクエストを、スプリント `sprint_id` の作業を持つ計画（`lane.sprint_row` が返す計画）の中だけで読む。リクエストのキーは計画ごとに `r1` から振るので、計画をまたいで探さない。無いか回答が無ければ None。`RecoveryAnswer` は `kind`・`target`・`sprint_state`・`stage`・`stop`・`by`・`result` を持つ `dataclass(frozen=True)` |
| `_checked_decision`（`_checked_answer` から改名） | `progress/recover.py` | 変更 | `(v: View, s: stages.StageDef, a: argparse.Namespace, st: store.Store) -> dict[str, Any]` | 判断を確かめ、記録する中身を返す。`--via lane` なら `recovery_answer` で回答を読み、下の判定表の照合をすべて通ったときだけ受ける。判定表のどれかに当たれば何も書かずに `_Stop` |
| `_recover_locked` | 同上 | 変更 | 今のまま | `extend` の分岐（`_apply`）を消す。確かめる → 判断を記録する → 工程を動かす → 返す、の順にする。記録した回答が旧い形で、工程がまだ動いていなければ、何も書かずに `precondition`（3）で断り、`detail` に `pending` のコマンドを打つよう書く。利用者の回答を、後の AI の判断で置き換えないためである |
| `consult_argv` | `progress/plan/__init__.py` | 変更 | 今のまま（`list[list[str]]` を返す） | 工程の続け方の形（`target` が `recovery`）の並びを、設計文書の「適用の結果」の後の回答ごとの表のとおりに組む。値は `--<名前>=<値>` の 1 要素にする。`reopen:<戻し先>` は `--choice=reopen --to=<戻し先>` に変換した `recover` 1 つ、`cancel` は `--choice=cancel` の `recover` と `ndf lanes row end <ID> --outcome cancelled` の 2 つ、`round` は、`_cmd_consult_apply` が適用するときに同じ停止の `metrics.recovery.review` を読んで渡す欠けごとの `decide`（リクエストの本文には持たない）。停止に `review` が無ければ `PlanInputError` |
| `_cmd_consult_apply`（工程の続け方の形） | `progress/plan/cli.py` | 変更 | 今のまま | 工程の続け方の形を受ける。`round` の欠けごとの成功の条件は設計文書の回答ごとの表のとおりで、`decide` の `invalid` は、`outputs.choices` が空でなく `round` を含まないときだけ `gate`、無ければ `skip` でもう一度打つ。`outputs.choices` が空か、`outputs.occurrence` が返ったか、`precondition` なら記録せずに次の欠けへ進む。ほかの失敗は閉じない。`cancel` は `recover` の後の `row end` が失敗したら閉じない。`outputs.continue` は、`round` なら `ndf progress retry <ID> <工程> --reason=<固定の文>` → `ndf progress next <ID>`、`reopen` なら `recover` の結果が返す続き、`cancel` なら空 |
| `CauseRow` | `contracts/causes.py` | 変更 | 欄 `same_as: Optional[str] = None` を足す | 停止理由の表の行が、行き先を借りる停止理由の種類。今の `CauseRow` には無い欄なので、足さないと `_rows_of` が `same_as` を持つ行を読めない |
| `_rows_of` | 同上 | 変更 | 今のまま | 今は JSON の項目をそのまま `CauseRow(**...)` に渡している。`same_as` を `CauseRow` の欄として渡し、`same_as` が表に無い種類か自分自身を指せば、ほかの表の誤りと同じく `CausesError` で断る。参照先があるかは、渡された辞書 `raw` のキーではなく、停止理由の表全体の種類（`contracts.split_keys(TABLE)`。`has` と同じく項目のファイルは読まない）で確かめる。`row(kind)` は `_rows_of({kind: body})` と 1 件だけを渡すので、`raw` で確かめると、`review_settled` の正しい参照先の `incomplete` まで無いと判定して断るためである |
| `_destination` | `contracts/routing.py` | 変更 | 今のまま | `on_cause` に停止理由の行き先が無く、停止理由の表の行（`causes.row(kind)`）が `same_as` を持てば、`same_as` の種類の `on_cause` の行き先を使う |
| `_answer_text`・`_again` | 同上 | 変更 | 今のまま | 記録と続きのコマンドのキーから `value` を外し、`answer` を `reason` にする |
| `add_parser` | 同上 | 変更 | 今のまま | `--choice` を `reopen`・`cancel`、`--by` を `conductor`・`organizer` の選択にし、`--via` を `self`・`lane` にする。`--value` を消し、`--answer` を `--reason` に改名する |

定数は次のとおりにする。

| 名前 | 保存先 | 値 |
| --- | --- | --- |
| `ROUND` | `run_failed.py` | `"round"`（`metrics.recovery.choices` だけに出る。`recover` の `--choice` には無い） |
| `RECOVER_CHOICES`（今の `CHOICES` を改名） | 同上 | `(REOPEN, CANCEL)`。`EXTEND` を消す |
| `BY` | 同上 | `("conductor", "organizer")`。`domains/crossreview/decisions_decide.BY` と同じ値だが、工程の層は cross-review を読まないので（設計文書の「文脈と制約」）、両方が読める `contracts/review_gaps.py` に `DECIDERS = ("conductor", "organizer")` を 1 つだけ置き、2 つの定数はそれを読む |
| `VIAS` | 同上 | `("self", "lane")`。承認の経路の `CHAT` を読まなくなる |
| `DECIDERS` | 同上 | 選択肢ごとの選べる者: `round`・`reopen` は `BY` のすべて、`cancel` は `("organizer",)` |
| `review_settled` の停止理由 | `contracts/causes/review_settled.json`（新設） | `meaning`（判断で閉じられる欠けが残らないまま、レビューを終え切れずに終わった。結果は `gaps` を持つ）・`std_type: runtime`・`exit: incomplete`・`route: conductor`・`retry: null`・`same_as: incomplete`。`std_type` と `retry` はスキーマの必須の項目で、`incomplete.json` と同じ値にする。`same_as` は `contracts/schemas/causes.schema.json` に足す任意の項目（`kind` と同じ形の文字列）で、値は停止理由の種類。読み込みは `causes._rows_of` が `CauseRow.same_as` へ入れる |
| `design-pr-review` の `review-fixed` | `contracts/templates/design-pr-review.json` | `on_cause` に `{"review_settled": "design-check"}` を足す。`incomplete` の行き先は足さない（選べる判断の残る停止は、今のまま工程の続け方の停止にする） |

`metrics.recovery.choices` の 1 件は `choice`・`label`・`text`・`recommended`・`deciders`・`command`（`reopen` は `to` も）を持つ。`round` の `command` は `ndf progress retry <ID> <工程> --reason <理由>`（`ask` に `reason`）である。止まったレビューの欠けへ打つ `ndf cross-review decide` のコマンドは、工程の層が cross-review の欠けの選択肢を知らないので組まない。手順書が、`metrics.recovery.review` から `--round-pool`（`round_pool`）と、欠けごとの `--finding`（`name`）・`--occurrence`（`occurrence`）を読み、`decide` が返す `outputs.choices` に従って打たせる。`occurrence` の無い欠け（判断を受けない欠け）には打たない。`--repo` と `--pr` は `metrics.recovery.review` の `repo`・`pr` を使う。

### 処理の手順

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `recovery_of` | `required` が None（延長枠切れの欠けの名前の形が違う） | `required` を出さず、`explanation` は延長ラウンドが残らないことだけを書く。`choices` は下の 2 行のとおり組み、空にしない（設計書の決定 11） |
| `recovery_of` | `passes_review` と `launch_by_default` が真で、`round_pool`・`repo`・`pr` をどれも読めた | `choices` は `round`・`reopen`（戻し先ごと）・`cancel`。`review` を足す。決められないときの既定は `round` |
| `recovery_of` | `passes_review` と `launch_by_default` は真だが、`round_pool`・`repo`・`pr` のどれかを読めない | 下の行と同じ（`round` と `review` を載せない） |
| `recovery_of` | どちらかが偽（打ち直しがレビューのステップを通らない・レビューの起動が既定でない） | `choices` は `reopen`（戻し先ごと）・`cancel`。判断で足すラウンドを打ち直しで回せないため、`round` を載せない。決められないときの既定は、`reopen` のうち最も後ろの戻し先（`s.earlier` の最後）とする |
| `_checked_decision` | `--choice` が停止の `choices` に無い・`--to` が戻し先に無い | `invalid`（今のまま） |
| `_checked_decision` | `--choice cancel` で、`--by organizer`・`--via lane`・`--answer-id` のどれかが欠ける | `invalid`（`detail` に「cancel はオーガナイザーの回答をレーンで受けたときだけ受ける」） |
| `_checked_decision` | `--via lane` で `--answer-id` が無い、`--by organizer` と `--via self` の組、または `--by conductor` と `--via lane` の組 | `invalid` |
| `_checked_decision` | `--via lane` で、`recovery_answer` が None（計画に無い ID・回答の無いリクエスト） | `invalid`（`detail` に「回答 <ID> が計画の記録に無い」） |
| `_checked_decision` | `--via lane` で、回答の `kind` が `review_decision` でない・`target` が `recovery` でない | `invalid` |
| `_checked_decision` | `--via lane` で、回答の `sprint_state`・`stage`・`stop` が、`a.machine_id`・`s.name`・`a.stop` と 1 つでも違う | `invalid`（`detail` に回答の停止と今の停止を並べる） |
| `_checked_decision` | `--via lane` で、回答の `by` が `organizer` でない | `invalid` |
| `_checked_decision` | `--via lane` で、回答の `result` が `--choice` と違う。`reopen` なら `result` が `reopen:<戻し先>` で、戻し先が `--to` と違う | `invalid`（`detail` に回答の選択肢を書く） |
| `_checked_decision` | `--reason` が無い（記録済みの判断を続けるときを除く） | `invalid` |
| `_checked_decision` | どれでもない | 記録する中身（`stop`・`choice`・`to`・`reason`・`by`・`via`・`answer_id`）を返す。閲覧範囲を利用者に限れない保存先では `reason` を残さない今の扱いを変えない |
| `_recover_locked` | 記録済みの判断があり、引数が同じ | 今のまま、済んだ処理を飛ばして続ける |
| `_recover_locked` | 記録した回答が旧い形で、工程がまだ動いていない | `precondition`（3）。何も書かない。続きは `metrics.recovery.pending`（`legacy_pending`）で打つ |
| `legacy_pending` | 旧い形の記録で、工程が動いた後（`_moved` が真） | None。済んだ操作を打ち直さない |
| `legacy_pending` | 旧い形の `reopen`・`cancel` で、工程を動かす前 | 記録した戻し先の `retry --later reopen` か `cancel` のコマンド。理由の文は `recovery_reason` で、記録した `by`・`via` から組む |
| `legacy_pending` | 旧い形の `extend` で、`recovery_applied` がある | 止まった工程の `retry` のコマンド。設定を書き換え直さない |
| `legacy_pending` | 旧い形の `extend` で、`recovery_applied` が無い | `round` の `command`。設定を書き換えない。手順書は `round` と同じく `decide` を打ってから打つ |

`recovery_target` の対象（設計 PR のドキュメントレビューのテンプレート）では、`s.earlier` に設計の工程が必ず入る。`reopen` が 1 件も組めない停止は、工程表の形から起きない。単体テストで、対象のテンプレートのどれでも `earlier` が空でないことを縛る。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `add_parser` | `--choice extend`・`--value`・`--via chat`・`--answer` | #5198 の形のコマンドを打った | 引数の解析 | 止める | 引数の誤り（終了コード 2） | 何も書かない。`metrics.recovery` の `command` を打ち直す |
| `_checked_decision` | 上の判定表の `invalid` | レーンの conductor の `cancel`・組の誤り・計画の回答と照らせない | 上の判定表 | 止める（`_Stop`） | `invalid`（2） | 事象を書かない。正しい組か、オーガナイザーが記録した回答の ID で再実行できる |
| `recovery_answer` | 計画の記録を読めない | 進捗の保存先の障害 | 読み出し | 止める | 今の保存先の障害と同じ終了コード | 何も書かない。再実行できる |
| `_recover_locked` | 記録した後に工程を動かす前で止まった | 中断 | 事象 `recovery_answered` の有無 | 今のまま、同じ引数の打ち直しで続ける | 成功と `next` | 再実行できる |

### 既存の部品の再利用

| 変える関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `_choices` の `round` | `run_failed.failed_routes` の `retry` | #5198 の head の本文を読んだ | 使う。`round` の `command` は `failed_routes` の `retry` と同じコマンドを `cmd` で組む |
| `_checked_decision` の `--by` | `domains/crossreview/decisions_decide.BY` | 同上 | 工程の層から読めないので、`contracts/review_gaps.DECIDERS` へ移して両方から読む |
| 消す設定の読み書き | `domains/settings/launch_config_cli.py` が読む `review_gaps.REDLINE_C7` | `git grep -n REDLINE_C7 origin/pr-5198` | `REDLINE_C7` は `launch_config_cli.py` も使うので残す。`recover.py` の設定の読み書きの関数は、取り込んだ後に `git grep` で呼び出し元が `recover.py` だけであることを確かめてから消す |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `recovery_of` | 未解決の指摘が残る停止で、`ask_source` が無く、`choices` が `round`・`reopen`・`cancel` の順で、`cancel` の `deciders` が `organizer` だけ（受け入れ条件 20） | `passes_review` が偽なら `round` と `review` が無く、最も後ろの戻し先の `reopen` が推奨（受け入れ条件 21・22）。`required` が None でも `choices` が空でない。`sign_off` が真の停止は今と同じ（受け入れ条件 24） | `undecided_finding` か `harm_unfixed` だけが残る停止で `sign_off` が偽 |
| 停止の記録から組む `decide` | 延長枠切れで止まった工程の結果（`ndf progress show` の `gaps` と `metrics.recovery.review`）だけから `decide` の `--pr`・`--round-pool`・`--finding`・`--occurrence` を組んで打つと `ok` で、`retry` → `next` で止まったレビューが判断で足すラウンドを回す（受け入れ条件 20・22） | 停止の事象に書いた欠けの `occurrence` が `show` でも同じ整数 | `occurrence` が真偽値・0・文字列の欠けは写さない |
| `_checked_decision` | `reopen --by conductor --via self --reason` を受ける。計画に記録したオーガナイザーの `cancel` の回答の ID で `cancel --by organizer --via lane --answer-id` を受ける（受け入れ条件 21） | 記録済みの判断と同じ引数の打ち直しは続きを進める | `cancel --by conductor`・`--via self` の `cancel`・`--by organizer --via self`・`--by conductor --via lane`・`--answer-id` の無い `lane` は `invalid`。計画に無い回答 ID・回答の無いリクエスト・`target` が `finding` のリクエスト・別の停止（`stop` か工程かスプリントが違う）への回答・`returned` などオーガナイザーの選んだ選択肢でない回答・`reopen:<別の戻し先>` の回答で `reopen --to <戻し先>`・`reopen` の回答で `cancel` は、どれも `invalid` で事象を書かない（受け入れ条件 23） |
| `legacy_pending`・`_recover_locked` | #5198 の形で `reopen` を記録して工程を動かす前に止まった停止で、`pending` が今のパーサーで受かる `retry --later reopen` になる | 旧い形の `extend` で `recovery_applied` がある停止は `retry` だけで、元の clone の `.ndf/review.json` のバイト列が変わらない。工程が動いた後の旧い形の記録では `pending` が無い | 旧い形の記録が残る停止への新しい `recover` は `precondition` で事象を書かない |
| `causes._rows_of` | `review_settled.json` を読み、`CauseRow.same_as` が `incomplete` になる。`same_as` の無い行は None。種類 1 件だけを読む `causes.row("review_settled")` も `CausesError` を出さず、`same_as` が `incomplete` になる | — | `same_as` が表に無い種類を指すと `CausesError`（全件を読む `rows()` でも、1 件だけを読む `row(kind)` でも） |
| `_destination`・テンプレート | `design-pr-review` の `review-fixed` が `review_settled` を `design-check` へ送る。この行き先は、全件の表を読まずに `causes.row("review_settled")` だけを通る経路で求めても同じになる。`on_cause` に `incomplete` の行き先を持つほかのステップは、`review_settled` も同じ行き先へ送る | `on_cause` を持たないステップでは、`review_settled` は `incomplete` と同じく表の `route` に従う | — |
| `add_parser` | — | — | `--choice extend`・`--value`・`--via chat`・`--answer` が引数の誤り（受け入れ条件 23） |
| `consult_argv`（工程の続け方の形） | `reopen:<戻し先>` の回答から `--choice=reopen --to=<戻し先> --reason=<理由> --answer-id=<キー>` の `recover`、`cancel` から `recover` と `ndf lanes row end --outcome cancelled` の 2 つ、`round` から欠けごとの `decide` の並びを組む。どれも `list[list[str]]` | `round` で 1 つの欠けの `decide` が `invalid` なら、`outputs.choices` の `gate`（無ければ `skip`）でもう一度打つ。`reopen` の `outputs.continue` は `recover` の続きで、止まった工程への `retry` を含まない | `cancel` の 2 つ目が失敗したら `apply` はリクエストを閉じない |
| `recovery_answer` | 2 つの計画に同じキーのリクエストがあっても、スプリントの作業を持つ計画のものを返す | — | 別の計画のリクエストは読まない |
| 打ち直しの経路（`round`） | 延長枠切れで止まった工程の欠けへ `decide --choice round` を記録して `retry` → `next` を打つと、判断で足すラウンドが回り、元の clone の `.ndf/review.json` のバイト列が変わらない（受け入れ条件 22） | 判断で足すラウンドの上限に達したラウンドの区分では、既定の選択（`gate`）を記録した打ち直しが `no_extension_round` で止まらない | — |

## 手順書と確定仕様

満たす決定: 決定 6・決定 8・決定 11、受け入れ条件 7

関数を持たない。変えるファイルと書くことは次のとおりで、どれも人へ戻す手順を消す。

| ファイル | 書くこと |
| --- | --- |
| `plugins/ndf/skills/cross-review/SKILL.md`・`plugins/ndf/skills/cross-review/docs/01-state-and-review.md`・`plugins/ndf/skills/cross-review/docs/02-fix-and-rotation.md`・`plugins/ndf/skills/cross-review/docs/03-rounds-and-tests.md` | 止まったときに欠けの名前と発生回で `ndf cross-review decide` を打つ手順、決められないときの選択の規則、延長ラウンドの 3 種類 |
| `plugins/ndf/skills/development-workflow/references/parallel.md`・`asking.md` | レーンの conductor の `ndf lanes consult open`、断られたときの記録、停止ごとに同じ停止の識別子（単位のブランチと `--stopped-at`、または工程と停止の番号）で相談をすべて開いてから、スプリントに 1 本の `ndf lanes consult wait` を背景で起動すること、組ごとの待ちの終わり方の扱い、回答済みのリクエストを `ndf lanes consult apply` で 1 件ずつ適用し、結果（`applied`・`stale`・`undecided` など）ごとに続けること、対象ごとの代わりの判断（指摘は決定 8、工程の続け方は決定 11 の既定）、組が済んだら `outputs.continue` を打つこと、再開の手順で `ndf lanes consult list` を先に読み、組の相談に無い欠けだけを開くこと、オーガナイザーが `review_decision` を利用者へ中継せずに `ndf lanes answer --by organizer` で答えること |
| `plugins/ndf/skills/development-workflow/references/project-mvv.md`・`approval-request.md` | 見送りの区分 5 つ、承認資料の欄「承認ゲートで見る指摘」 |
| `plugins/ndf/skills/progress-tracking/SKILL.md` の節「延長ラウンドを使い切って止まった工程の続け方」（#5198 のマージ後） | 節を、問う手順から判断の順へ書き換える。表の行 `pending`・`sign_off` は残す。行 `ask_source` が空（報告して待つ）を消す。「問う手順」の 1〜6（質問の本文・`metadata.source`・読み手役の確かめ・`ask-forward`・回答の値・`.ndf` の置き換えの C7 の承認の質問）と「取り直した結果の扱い」の質問し直しの行と、「回答が無い間」の段落を消す。代わりに、設計文書の決定 11 の判断の順 1〜4 を書く。1 は、`sign_off` が真でも CI の成功と読まれていない差分を確かめ、問題があれば 2 へ進むこと、3 の `consult` の `--choices` と 4 の既定の選択は停止の `metrics.recovery.choices` から作ること（`round` が無ければ最も後ろの戻し先への `reopen`）を含める。ほかに、`round` で `metrics.recovery.review` から止まったレビューの欠けへ `decide` を記録してから `retry` → `next` を打つこと、旧い形の記録が残る停止では `pending` を打つこと、`reopen`・`cancel` の `recover` の打ち方（`--by`・`--via`・`--answer-id`・`--reason`）、`cancel` はオーガナイザーの回答だけで打つことを書く。手順の表の `recover` の行の `--choice` を `<reopen\|cancel>` にする |
| `plugins/ndf/skills/development-workflow/references/approval-answer.md` の `stopped` の行（#5198 のマージ後） | 括弧の中の「`ask_source` が空なら問わずに報告して待つ」を消し、「`pending` があればそのコマンドを打ち、`sign_off` が真ならまず責了にできるかを確かめ、ほかは progress-tracking の判断の順で決める。利用者へ問わない」にする |
| `plugins/ndf/skills/cross-review/SKILL.md` の結果の表の `no_extension_round` の行の後半（#5198 のマージ後の文） | 「上限を上げて続けるには、元の clone の `.ndf/review.json` の `limits.extension_rounds` を…以上にする」を、利用者が自分の設定として上げる場合の説明に限る。AI は設定を書き換えず、`ndf cross-review decide` で判断する（`extension_rounds>=<値>` と `last_round` の欠けの名前を名指す）と書く。この行の前半の「未解決か `critical` が残れば人へ戻す」の書き換えは、上の 1 行目のとおり |
| `plugins/ndf/docs/contracts/commands.md` と `plugins/ndf/contracts/schemas/io/` の 4 つ | `decide` と `consult` の引数・結果、`run` の `--stop-on-hold` の削除、欠けの `occurrence`、`outputs.gate_findings` |
| `docs/specifications/` の 11 本と用語集の 4 つ | 設計文書の「用語」の表と、各確定仕様の人へ戻す記述の書き換え |
| `plugins/ndf/contracts/schemas/io/progress.args.schema.json`・`progress.result.schema.json`（#5198 のマージ後） | 詳細は「工程の続け方」の節。`recover` の `--choice`・`--by`・`--via`・`--reason` と、`metrics.recovery` の項目の削除と `deciders` |
