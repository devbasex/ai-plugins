# #5181 の詳細設計: 単位のレビューで人の判断を待つ指摘に人が回答したら、打ち直しで回答どおりに先へ進む

[設計文書](./issue-5181-design.md) の構成要素を、ファイルと関数の粒度へ下ろした文書である。次のものはここに写さず、元の文書を指す。

| 指す先 | 中身 |
| --- | --- |
| 設計文書 | 決定の理由・不変条件（I1〜I5）・状態ファイルに足す 4 つの並びの欄・始めの区分の決め方の表・回答の当て方と出し直しの表・用語（単位・区分・相手役・修正担当・判定役・予備延長枠など） |
| [要求仕様](./issue-5181-requirements.md) | 受け入れ条件 |

この文書の変更は、[#5185 の詳細設計](./issue-5185-design-detail.md) の次の変更の上に足す。

- `redline_case`・`noted_redlines`・`skipped_head`
- `journal.enter` の `head` の引数
- `skipped_entries`
- `reviewing._skipped_line`

番号・書き分け・待つ番号・品質の番号は、#5185 の詳細設計の語の表と同じ意味で使う。保護の種類は、指摘が触れる領域の種類（秘密・利用者のデータなど）を相手役が書く欄 `protect` の値である。書き分けは、相手役が番号と一緒に書く `redline_case` の値（`run`・`fix`・`code`。無い・知らない値は `unknown`）である。

| 語 | 意味 |
| --- | --- |
| 根拠の記述の確かめ | PR の文書にある MVV の根拠の行（「根拠: Value 3 …」の行）の誤りを、PR に届いた最後の head で確かめること（`drive_mvv._check_final_head`）。結果は `final_check` に持ち、`checked` は確かめ終えたか、`unsent` は PR に届いていない手元のコミットで見つけた誤りの件数である |
| 回答 | 状態ファイルの `answers` の 1 件（回答の受領） |
| 指摘の有効な停止 | `findings` にその指摘を含む停止のうち、最後のもの。指摘ごとに決まる（後の停止がほかの指摘だけを示しても変わらない） |
| 効く回答 | 指摘ごとに、指摘の有効な停止に対する回答のうち `revision` が最も大きいもの |
| まだ当てていない回答 | 効く回答のうち、`answer_applications` に無く、今の行の保留の根拠と本文の指紋が回答の対象と一致するもの |
| 停止 | 状態ファイルの `held_stops` の 1 件（保留の停止） |
| 開いた停止 | `--round-pool` の値ごとの最後の停止のうち、`pool_switches` の `closes` に無いもの |
| 回答の対象 | 設計文書の「回答の対象」の 3 つの値の組（`basis`）。`{"grounds", "text_sha256", "head"}` の形で持つ |
| 保留の根拠（`grounds`） | 待つ番号の並びと、番号ごとに観測した書き分けの集合（`{"redlines": [...], "cases": {番号: [書き分け, ...]}}`）、または見送りの種別と既知の品質の番号（`{"defer": ..., "cases": {番号: ["code"]}}`）。`cases` の鍵が、回答の時点で既知だった番号である |

## 地図

パッケージ・モジュール構成（触るファイルだけ。`*` は新設）:

```text
plugins/ndf/
├── contracts/data/review-criteria.json      same_as_answered の形・相手役への指示・修正担当への添え書き
├── src/ndf/domains/crossreview/
│   ├── answers.py *          回答・停止・区分の切り替えの記録と判断（外部へ接続しない）
│   ├── cli.py                サブコマンド answer・停止の記録・保留の結果の返却
│   ├── cli_args.py           answer の引数
│   ├── settings.py           RunConfig に --stop-on-hold を持たせる
│   ├── drive.py              始めの区分の決定・回答の適用・停止に要る値
│   ├── changes.py            レビューの入力の指紋・回答の対象の head からの差分
│   ├── journal.py            回答の適用・出し直しでの照合・行の欄
│   ├── finish_decide.py      保留の欠けの出し方（I3）・回答した指摘
│   ├── verify_decide.py      fix の回答を持つ行を判定役で下げない
│   ├── leftover_decide.py    fix の回答を持つ行を範囲外の後回しにしない
│   ├── scope_decide.py       停止の再利用の値の作り方と照合
│   ├── rounds_decide.py      変更要求の回数が増えたかの判定を切り出す
│   ├── criteria_decide.py    修正担当への添え書きの文
│   ├── fixer.py              修正担当への指示に添え書きを足す
│   ├── reviewing.py          見送り済みの一覧に answered_head を載せる
│   ├── report_decide.py      回答した行を記録のコメントへ載せる
│   └── prior_decide.py       記録のコメントから終わり方と回答を戻す
├── src/ndf/domains/records/mvv_decide.py   行の欄の名前 answered
├── skills/cross-review/ SKILL.md, docs/02-fix-and-rotation.md, docs/03-rounds-and-tests.md
└── tests/domains/crossreview/ test_crossreview_answer.py *, ほか
docs/specifications/ ndf-implement-stage-review-units.md, cross-review-round-pools.md
```

依存の向き（輪は無い）:

- `cli` が `answers`・`drive`・`changes`・`journal`・`finish_decide` を読む（`cmd_answer` が行から `Finding` を作り、人の判断を待つかを決めて `answers.record` へ渡す）
- `drive` が `answers`・`journal`・`scope_decide`・`rounds_decide`・`changes` を読む
- `journal` が `answers`・`finish_decide` を読む。`answers` は `journal` を読まない
- `answers` は `leftover_decide`・`criteria_decide`・`records.mvv_decide` だけを読む。`journal` と `finish_decide` は読まない（人の判断を待つかは呼び手が真偽値で渡す）。git・GitHub・状態ファイルのパスを読まず、状態ファイルの中身の辞書を受け取って返す
- `verify_decide`・`leftover_decide` は、行の欄の名前 `answered` を `records.mvv_decide` から読む（今の欄の名前と同じ向き）

| パス | 種類 | 役割 1 文 | 依存する先 | クラスまたはモジュール | メソッドと最上位の関数 |
| --- | --- | --- | --- | --- | --- |
| `plugins/ndf/src/ndf/domains/crossreview/answers.py` | 新設 | 回答・停止・区分の切り替えを状態ファイルの中身へ追記し、効く回答・開いた停止・今の区分・保留の結果を返せるかを決める | `leftover_decide`・`criteria_decide`・`records.mvv_decide` | `Request`・`AnswerInvalid` | 新設: `parse_request`・`text_digest`・`basis_of`・`same_grounds`・`record`・`effective`・`unapplied`・`open_stop`・`current_pool`・`switch`・`stop_entry`・`add_stop`・`returnable`・`carries_over`・`command_hint` |
| `plugins/ndf/src/ndf/domains/crossreview/cli.py` | 変更 | `answer` を足し、`--stop-on-hold` で保留の欠けを出した結果に停止を記録してコマンドの形を添え、保留の結果を返す起動を出す | `answers`・`changes`・`drive`・`journal`・`finish_decide` | モジュール | 新設: `cmd_answer`・`_record_stop`。変更: `_run_locked`・`_run_config`・`_round_pool`・`HANDLERS`・冒頭の使い方の表 |
| `plugins/ndf/src/ndf/domains/crossreview/cli_args.py` | 変更 | `answer` の引数と、`--round-pool` の説明に予約した末尾を足す | 無し | モジュール | 変更: `_state_parsers`（`answer` を足す）・`run` の `--round-pool` の説明 |
| `plugins/ndf/src/ndf/domains/crossreview/settings.py` | 変更 | 起動の設定に `--stop-on-hold` を持たせる（設計文書の触るファイルの一覧に無く、詳細設計で足した。始めの区分の決定が要る） | 無し | `RunConfig` | 変更: `RunConfig`（欄 `stop_on_hold`） |
| `plugins/ndf/src/ndf/domains/crossreview/drive.py` | 変更 | 始めの区分を決め、保留の結果を返すかを決め、ラウンドの始めに回答を当て、停止に要る値を結果へ載せる | `answers`・`journal`・`scope_decide`・`rounds_decide`・`changes` | `Outcome`・`_Run` | 新設: `_held_start`・`_input_changed`・`_digest`・`_apply_answers`・`_mark_checked`・`_plan_of`・`_conditions`。変更: `_prepare_round`・`Outcome`（欄 `held_stop`・`hold_basis`）・`_Run`（欄 `applied`・`digests`・`reread`）・`_run_pool`・`_reusable`・`_drive_rounds`・`_round`・`_round_record`・`_round_ranges`・`_summary` |
| `plugins/ndf/src/ndf/domains/crossreview/changes.py` | 変更 | 比較基点から head までの変わったファイルの一覧（`git diff-tree --raw`）の指紋と、回答の対象の head から今の head までの 2 つのツリーの差分を返す（設計文書の触るファイルの一覧に無く、詳細設計で足した。差分を作る処理をここに集めているため） | `adapters.git` | モジュール | 新設: `input_digest`・`tree_diff` |
| `plugins/ndf/src/ndf/domains/crossreview/journal.py` | 変更 | 回答を行へ当て、出し直しで回答を引き継ぐか外し、回答した行の値を要約へ渡し、見送り済みの一覧へ `answered_head` を足す | `answers`・`finish_decide` | `FindingJournal` | 新設: `FindingJournal.apply_answers`・`FindingJournal.mark_checked`・`FindingJournal.drop_unreadable`・`_drop_answer`。変更: `FindingJournal._raised_again`・`FindingJournal.enter`・`FindingJournal.carry`・`FindingJournal.findings`・`FindingJournal.skipped_entries`・`FindingJournal.apply_fix`・`_classify`・`_unclassify` |
| `plugins/ndf/src/ndf/domains/crossreview/finish_decide.py` | 変更 | 保留の欠けをどの停止の理由でも出し、回答した指摘を人の判断待ちに数えない | `records.mvv_decide` | `Finding` | 変更: `Finding`（欄 `answered`）・`_finish`・`_held_gaps`。名前を変える: `_held` → `held` |
| `plugins/ndf/src/ndf/domains/crossreview/verify_decide.py` | 変更 | 有効な `fix` の回答を持つ行を、判定役の確認で下げない（設計文書の触るファイルの一覧に無く、詳細設計で足した） | `records.mvv_decide` | モジュール | 変更: `_never_lowered` |
| `plugins/ndf/src/ndf/domains/crossreview/leftover_decide.py` | 変更 | 有効な `fix` の回答を持つ指摘の行（ジャーナルの 1 件）を、指摘の位置が PR の差分で変えたコードの行の内か外かによらず、範囲外の後回しにせず修正へ進める（設計文書の触るファイルの一覧に無く、詳細設計で足した） | `records.mvv_decide` | モジュール | 変更: `proceeds` |
| `plugins/ndf/src/ndf/domains/records/mvv_decide.py` | 変更 | 行の欄の名前 `answered` を持つ（設計文書の触るファイルの一覧に無く、詳細設計で足した） | 無し | モジュール | 新設: 定数 `REVIEW_ANSWERED` |
| `plugins/ndf/src/ndf/domains/crossreview/scope_decide.py` | 変更 | 停止に残す再利用の値とレビューの条件の設定値を作り、今の起動の値と照らす | 無し | モジュール | 新設: `reuse_basis`・`held_reusable`・`review_conditions`・`same_conditions` |
| `plugins/ndf/src/ndf/domains/crossreview/criteria_decide.py` | 変更 | 修正担当へ渡す `fix` の回答の行に添える文と、相手役へ渡す `same_as_answered` の形と指示の文を返す（設計文書の触るファイルの一覧に無く、詳細設計で足した） | `review-criteria.json` | モジュール | 新設: `fixer_answered`・`answer_shape` |
| `plugins/ndf/src/ndf/domains/crossreview/fixer.py` | 変更 | 修正担当への指摘の行に、`fix` の回答の添え書きを足す（設計文書の触るファイルの一覧に無く、詳細設計で足した） | `criteria_decide` | モジュール | 変更: `_fix_prompt` |
| `plugins/ndf/src/ndf/domains/crossreview/reviewing.py` | 変更 | 見送り済みの 1 件に `answered_head` があれば載せ、`answered_head` の付いた指摘があれば承認済みの MVV の有無によらず `same_as_answered` の形と指示を載せる（設計文書の触るファイルの一覧に無く、詳細設計で足した） | `journal`・`criteria_decide` | モジュール | 新設: `_answered_diffs`。変更: `_skipped_line`・`review_prompt`・`Prepared`・`_full_request` |
| `plugins/ndf/src/ndf/domains/crossreview/report_decide.py` | 変更 | 回答した行を終わり方によらず隠しの欄へ載せ、終わり方と `answered` を残す。人の回答で扱いが変わった行は、記録のコメントの表で根拠に人の回答と日付を示す | `answers` | モジュール | 変更: `_listed_findings`・`_open_item`・`_finding_rows` |
| `plugins/ndf/src/ndf/domains/crossreview/prior_decide.py` | 変更 | 隠しの欄から終わり方と `answered` を戻す（スレッドの無い指摘とスレッド付きの指摘の両方） | `answers` | `Carried` | 変更: `Carried`（欄 `outcome`・`answered`）・`_recorded_one`・`_marks_of`・`carried` |
| `plugins/ndf/contracts/data/review-criteria.json` | 変更 | `same_as_answered` の形・相手役への指示・修正担当への添え書きの文 | 無し | — | 新設: キー `answer.fixer`・`answer.reviewer`・`answer.shape`。`mvv.shape`・`mvv.reviewer` は変えない（承認済みの MVV が無いと相手役へ渡らないため） |

`rounds_decide.py` で変えるのは、`plan` の中の「変更要求の回数が記録より増えたか」の判定を `rejections_grew` に切り出すことだけである。`drive._held_start` が `_plan` より前に同じ判定を使うためで、条件を 2 か所に書かない。最初に回すラウンドを今の区分で始められるかは、新設する `drive._held_start` が既存の `first_extend` と `next_slot` を呼んで決める。前の結果の再利用を止めるには、`drive._reusable` を変えて、`plan` へ渡す `reusable` を偽にすれば足りる。

## 回答の記録（`ndf cross-review answer`）

満たす決定: 決定 1、不変条件 I1・I2、受け入れ条件 2・3・5、設計文書の「入出力のコントラクト」

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `cmd_answer` | `cli.py` | 新設 | `(args: argparse.Namespace) -> int` | 標準入力の JSON を読み、状態のロックの中で対象を照らし、`FindingJournal(rows).findings()` から対象の指摘の `Finding` を取り出して `fin.held` で人の判断を待つかを決め、その真偽値を `answers.record` に渡して回答を記録し、結果 JSON を出す |
| `parse_request` | `answers.py` | 新設 | `(raw: object) -> Request` | 標準入力の JSON の値を `Request` にする |
| `text_digest` | `answers.py` | 新設 | `(text: str) -> str` | 指摘の本文を正規化した全文（`leftover_decide.normalized`）の SHA-256 |
| `basis_of` | `answers.py` | 新設 | `(row: Mapping[str, Any], head: str) -> dict[str, Any]` | 行の今の値から回答の対象を作る |
| `same_grounds` | `answers.py` | 新設 | `(basis: Mapping[str, Any], row: Mapping[str, Any]) -> bool` | 回答の対象の保留の根拠と本文の指紋が、今の行と一致するか |
| `record` | `answers.py` | 新設 | `(data: dict[str, Any], req: Request, now: str, *, held: bool) -> tuple[dict[str, Any], bool]` | I1・I2 を確かめて `answers` に 1 件足し、足した（または記録済みの）回答と、足したかを返す |
| `held` | `finish_decide.py` | 変更（`_held` から名前だけ変える） | `(f: Finding) -> bool` | 人の判断を待つ指摘か（`cli.cmd_answer` が I1 の判定の材料に使うので公開する） |
| `_state_parsers` | `cli_args.py` | 変更 | シグネチャは今のまま | `_with_state(add("answer"))` を足す |

- `parse_request`
  - 事後条件:
    - `stop`・`finding`・`answer`・`actor`・`received_at` は空でない文字列
    - `answer` は `fix` か `keep`、`actor` は改行を含まない
    - `received_at` は ISO 8601（`datetime.fromisoformat` で読める）
    - `revision` は 1 以上の整数（省けば 1）
- `basis_of`
  - 事後条件: `text_sha256` は `text_digest(row["text"])`、`head` は引数の値。`grounds` は次のとおり
    - 行が `redline` を持てば `{"redlines": redline_items, "cases": {番号: [書き分け, ...]}}`。書き分けの集合は #5185 の行の欄 `redline_cases` から番号ごとに写す（無い番号は `["unknown"]`。#5185 は記録のコメントからもこの欄を戻すので、状態ファイルを別の保存先で作り直した行でも、元の書き分けが写る）。集合は報告の到着順によらない値なので、同じ報告に同じ回答をすれば、回答の対象も同じになる
    - 持たなければ `{"defer": 行の defer か None, "cases": {品質の番号: ["code"]}}`。品質の番号は行の `noted_redlines`（無ければ `cases` は空）。修正担当が `needs_user` で見送った `code` の行は、ここで既知の番号を残す
- `record`
  - 事前条件: 呼び手が PR の状態のロックを持ち、対象のリポジトリと PR の番号を照らし終えている。`held` は、呼び手が今の行から作った `Finding` に `fin.held` を当てた値（行が無ければ偽）
  - 事後条件: 足したときは `answers` の末尾に設計文書の欄をそろえた 1 件がある。前の記録は書き換えない。`data` を変えるだけで、状態ファイルへ書くのは呼び手である
    - `basis` は、`stop` が停止の id なら停止の `findings` の写し
    - `stop` が `legacy` なら `basis_of(今の行, 最後のラウンドの head)`。`legacy` は、保留の停止の記録（`held_stops`）が 1 件も無い状態ファイル、つまりこの変更の前に止まった PR の指摘に回答するときに、作業を進める AI が `answer` の入力の `stop` に渡す値である（設計文書の「入出力のコントラクト」の入力の行）。停止の写しが無いので、回答の対象を今の行から作る
- `cmd_answer`
  - 副作用: 状態ファイルを書く（`store.write_locked`）。ロックファイルを取って外す

### 処理の手順

`record` の判定（上の行を先に当て、当たったところで返す）:

| 条件 | 結果 |
| --- | --- |
| 同じ `answer_id`（`<stop>#<finding>#<revision>`）の記録があり、`answer`・`actor`・`received_at` が同じ | 記録済みとして返す（足さない。後に別の停止が記録されていても、行が変わっていても返す） |
| 同じ `answer_id` の記録があり、中身が違う | `AnswerInvalid` |
| `finding` の行が無い | `AnswerInvalid`（指摘の id が無い） |
| 停止が 0 件で、`stop` が `legacy` でない | `AnswerInvalid` |
| 停止が 1 件以上あり、`stop` が `finding` の有効な停止の id でない（`legacy` を含む） | `AnswerInvalid`（その指摘を示した最新の保留の停止でない） |
| 行の `answered` の回答が `fix` | `AnswerInvalid`（I1。`fix` を当てた後） |
| `held` が偽で、行の `answered` の回答が `keep` でもない | `AnswerInvalid`（I1） |
| `same_grounds(写し, 今の行)` が偽 | `AnswerInvalid`（質問の後に指摘が変わった） |
| ほか | `answers` に足す |

再送は、停止や行の照合より先に扱う。同じ回答を打ち直す利用者は、その間にほかの指摘でレビューが止まって停止が増えても、記録済みとして結果を受け取れる。

新しい回答は、指摘ごとの有効な停止に照らす。たとえば指摘 A に `keep` を答えて見送った後、指摘 B だけで新しい停止が記録されても、A の有効な停止は A を示した前の停止のままである。そのため、A の回答を `keep` から `fix` へ改めるときは、前の停止の id と `revision` 2 で打てる（I1）。

人の判断を待つか（`held`）は、`answers.record` の中では決めない。呼び手の `cmd_answer` が `FindingJournal(rows).findings()` から対象の指摘の `Finding` を取り出し、`fin.held` の結果を `held` に渡す。行から `Finding` を作る処理は `journal` の 1 か所のままで、`answers` は `journal` を読まない（依存の向きの節）。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `cmd_answer` | 標準入力が JSON でない・形が違う | 打ち方の誤り | `parse_request` | 止める | `stopped`（`invalid`）。何の欄が違うかを `summary` に書き、`actor` の値は書かない。終了コードは結果 JSON の規約どおり | 何も書かない。直して打ち直せる |
| `cmd_answer` | 状態ファイルが無い | PR の番号か保存先の誤り | `session.opened.ref.path.is_file()` | 止める | `stopped`（`precondition`） | 何も書かない |
| `cmd_answer` | `target_repo` が無いか要求先と違う・今の PR の番号が `--pr` と違う | 別のリポジトリの保存先を指した | `store.repo_of` と `repo.resolve_target_repo(args.repo, None, cwd)` の照合、`ref.current_pr` の照合 | 止める | `stopped`（`precondition`） | 何も書かない |
| `record` | I1・I2 と上の判定表の `AnswerInvalid` | 回答の対象の誤り・質問の後の変化 | `record` | 呼び出し元へ返す（`cmd_answer` が `stopped`（`invalid`）にする） | `stopped`（`invalid`）。理由を `summary` に書く | 何も書かない。問い直して打ち直せる |
| `cmd_answer` | 状態のロックが取れない | 同じ PR のレビューが動いている | `store.state_lock`（`StateUnavailable`） | 止める（`main` ブランチの今の実装と同じ扱い） | `stopped`（`precondition`） | 何も書かない。後で打ち直せる |

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| `answer` と同じ PR の `run`・`report`・別の `answer` | PR の状態ファイル | `store.state_lock`（`_state_session(args, "answer")`）。ロックの中で読んで書く | 同じ `answer_id` の再送は記録を増やさない。書く前に止まれば何も残らない |

### ログと記録の出力

| 関数 | 出すもの | レベルまたは書き先 | 出さないもの |
| --- | --- | --- | --- |
| `cmd_answer` | `items` に `{"answer_id", "finding", "answer", "received_at"}`、`summary` に指摘の id・回答・次の打ち直しで起きること | 結果 JSON | `actor`・回答の原文 |
| `record` | `actor` を含む 1 件 | 状態ファイルの `answers` だけ | — |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `cmd_answer` | `cli._state_session`・`store.write_locked`・`cli._ok`・`cli._stop` | `grep -n "_state_session\|write_locked" cli.py` | 使う |
| `parse_request` | `ndf.contracts.result` の入力の読み取り | `grep -rn "def .*stdin" plugins/ndf/src/ndf/contracts` | 使えない。標準入力の JSON 1 つを読む共通の関数は無い。`json.loads(sys.stdin.read())` で読む |
| `text_digest` | `leftover_decide.normalized`・`journal.citation_key` | `grep -n "def normalized\|sha256" leftover_decide.py journal.py` | `normalized` を使う。`citation_key` は別の値の組を読む |
| `basis_of`・`same_grounds` | `raised_decide.body_key` | `grep -n "def body_key" raised_decide.py` | 使えない。キーは本文の先頭だけで作る（決定 5 の採らなかった案） |
| `record` | `mvv_decide.one_per_key`・`review_recorded` | `grep -n "def one_per_key\|def review_recorded" mvv_decide.py` | 使えない。MVV 判定の記録の行の形を読む |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `parse_request` | 6 つの欄を読む | `revision` を省くと 1 | `answer` が `skip`・`actor` に改行・`received_at` が日時でない |
| `record` | 開いた停止の指摘に `fix` を足す。同じ停止で 2 つの指摘に答えて 2 件 | 同じ打ち方の再送で増えない（別の指摘の停止が後に記録された後の再送も含む）。`keep` で見送った行への `fix` を足す（別の指摘の停止が後に記録された後も、前の停止の id で足せる）。停止が 0 件で `legacy` を足す | 無い id・その指摘を示した最新の停止でない停止・`fix` の後・普通の未解決・中身の違う再送・写しと今の行の不一致 |
| `cmd_answer` | 記録して `ok`、`items` に 1 件 | `_record_stop` が出したコマンドの形を引数の並びに分けて `cli_args` で読み、同じ関数をプロセスの中で呼ぶと、明示の `--state-dir`・`--repo` の状態に記録される（子のプロセスは起動しない） | 状態ファイルが無い・`target_repo` の不一致で `precondition`。`actor` が結果に出ない |

## 保留の停止の記録と保留の欠け

満たす決定: 決定 4、不変条件 I3、受け入れ条件 4・5

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `Finding` | `finish_decide.py` | 変更 | 欄 `answered: Optional[str] = None` を足す | 当てた回答（`fix`・`keep`）を持つ |
| `held` | `finish_decide.py` | 変更 | `(f: Finding) -> bool` | 回答を当てた指摘は偽。ほかは今と同じ |
| `_held_gaps` | `finish_decide.py` | 変更 | `(findings: Sequence[Finding], gaps: Sequence[Mapping[str, str]]) -> list[dict[str, str]]` | 重ねる単位を欠けの種類と `name` の組にする |
| `_finish` | `finish_decide.py` | 変更 | シグネチャは今のまま | `stop_on_hold` のとき、`_finding_gaps` の直後に保留の欠けを足し、後のすべての停止の理由の結果に含める |
| `FindingJournal.findings` | `journal.py` | 変更 | シグネチャは今のまま | 行の `answered` の回答を `Finding.answered` に渡す |
| `stop_entry` | `answers.py` | 新設 | `(*, stop_id: str, stopped: bool, round_pool: str, pool: str, head: str, base: str, input_sha: str, reuse_basis: Mapping[str, Any], rounds_after: int, final: str, run_rounds: int, run_stop: Optional[Sequence[str]], final_check: Mapping[str, Any], reviewed: Optional[Mapping[str, Any]], conditions: Mapping[str, Any], findings: Sequence[tuple[str, Mapping[str, Any]]], at: str) -> dict[str, Any]` | 停止の 1 件を設計文書の欄で作る。返した結果 JSON は持たず、結果を作り直すのに要る値（終わり方・その起動のラウンドの件数・その起動の停止の理由・最後の head の確かめの結果・読んだ PR の確認の結果）を持つ（下の「区分の切り替えと保留の結果の再利用」） |
| `add_stop` | `answers.py` | 新設 | `(data: dict[str, Any], entry: Mapping[str, Any]) -> None` | `held_stops` の末尾に足す |
| `command_hint` | `answers.py` | 新設 | `(pr: int, stop_id: str, finding_ids: Sequence[str], *, repo: str, state_dir: Optional[str]) -> str` | 結果の `summary` に添える `answer` の打ち方の 1 文。`--repo` には状態ファイルの対象（`target_repo`）を必ず書き、`--state-dir` は `run` が明示の値で起動されたときだけその値を書く。値は `shlex.quote` で囲む |
| `input_digest` | `changes.py` | 新設 | `(g: git.Git, base: str, head: str) -> str` | 比較基点 `base` から `head` までの変わったファイルの一覧の指紋（下の「入力の指紋の作り方」）。git を 1 回起動する |
| `_digest` | `drive.py` | 新設 | `(run: _Run, base: str, head: str) -> str` | 組ごとに 1 回だけ `input_digest` を呼び、`run.digests` に残して返す |
| `_record_stop` | `cli.py` | 新設 | `(args: argparse.Namespace, session: Session, cfg: RunConfig, got: drive.Outcome, verdict: fin.Verdict) -> fin.Verdict` | 保留の欠けがあれば（`--stop-on-hold` でない起動では、人の判断を待つ指摘が残れば `stopped` を偽にして）停止を状態ファイルへ追記し、`summary` に停止の id とコマンドの形を足した結果を返す。`got.held_stop` があれば停止を足さず、その停止の id とコマンドの形と「前の保留の結果を返した」を足す |
| `_run_locked` | `cli.py` | 変更 | シグネチャは今のまま | どの `run` の結果にも `_record_stop` を当てる（`--stop-on-hold` によらない）。保留の結果を返す起動も、今の `reused` と同じ経路（`fin.finish`・`_write_reviewed`・`_report`・`_with_leftovers`・`_emit_verdict`）を通す |
| `Outcome` | `drive.py` | 変更 | 欄 `held_stop: Optional[str] = None`・`hold_basis: Optional[dict[str, Any]] = None` を足す | 保留の結果を返した起動ならその停止の id と、停止に要る値（PR に届いた head・比較基点・入力の指紋・再利用の値・ラウンドの件数・終わり方・その起動のラウンドの件数・その起動の停止の理由（`run.stop`）・最後の head の根拠の記述の確かめの結果・読んだ PR の確認の結果・区分） |
| `_summary` | `drive.py` | 変更 | `(run: _Run, final: str, rounds: int, reused: bool = False, held: Optional[Mapping[str, Any]] = None) -> Outcome` | `hold_basis` を作って `Outcome` に載せる。`held`（返す停止）を渡されたら、最後の head の確かめの結果と読んだ PR の確認の結果を停止の値から戻す |
| `reuse_basis` | `scope_decide.py` | 新設 | `(record: Mapping[str, Any], digest: str) -> dict[str, Any]` | ラウンドの記録から `_matches` が読む欄（`BASE`・`REVIEWERS`・`FILLED`・`FOCUS`・`UNIT`・`PR`・`PR_NUMBER`・`MVV`・`MVV_CHECKED`）を写し、テストの設定のハッシュを足す。`PR_NUMBER` は `_same_pr` が巻き直した PR を番号で見分けるのに使うので落とさない |

- `_record_stop`
  - 事前条件: `verdict` は `fin.finish` の結果。PR の状態のロックを持つ
  - 事後条件: `cfg.stop_on_hold` なら欠けの種類 `held_finding` が 1 件以上あるとき、そうでなければ `got.hold_basis` があるとき（人の判断を待つ指摘が残ったとき）に、次の 3 つを行う。どちらでもなければ `verdict` をそのまま返す。`stopped` は `cfg.stop_on_hold` の値で、偽のときは欠けを変えない
    - `held_stops` に 1 件足して書く
    - 書けたときだけ、各 `held_finding` の欠けの `reason` と `summary` に停止の id を足し、`summary` に `command_hint` を足す（`repo` は状態ファイルの `target_repo`、`state_dir` は `args.state_dir`）
    - 書けなかったときは下の異常系の表のとおり
  - 副作用: 状態ファイルを書く（`store.write_locked`）。入力の指紋は `got.hold_basis` の値を使い、git は起動しない
- `_summary`
  - 事後条件: `hold_basis` の値は次のとおり
    - head は PR に届いた最後のコミット（`run.sent`）
    - 比較基点は、その head と `--base` の merge-base（`_merge_base`）
    - 入力の指紋は `_digest(run, 比較基点, head)`
    - 最後の head の根拠の記述の確かめの結果（`final_check`）は、この起動の `drive_mvv._check_final_head` の結果（`checked`・`unsent`）
    - 読んだ PR の確認の結果（`reviewed`）は、この起動の `reviewed_head`・`reviewed_base`・`reviewed_pr`（`reviewed_pr.confirmed` の結果）と、対象のリポジトリ（`target_repo`）と PR の番号（`run.ref.current_pr`）
    - 終わり方は `final`、その起動のラウンドの件数は引数の `rounds`、その起動の停止の理由は `run.stop`（`no_extension_round` などで止まった理由。止まっていなければ None）
    - 再利用の値は、最後のラウンドの記録から `scope_decide.reuse_basis` で作る
    - レビューの条件の設定値（`conditions`）は `_conditions(run)`。ラウンドの記録ではなく、この起動の設定から作る
    - 区分は `_run_pool(run)`
  - 副作用: 次の 2 つがそろうときだけ `hold_basis` を作る。そろわなければ `hold_basis` は None で、git を起動しない。指紋は `cfg.stop_on_hold` の起動だけが作り（その組の指紋がまだ無ければ git を 1 回起動する）、ほかの起動では空文字列にして git を起動しない（`stopped` が偽の停止は入力を比べないため）
    - 人の判断を待つ指摘が 1 件以上ある
    - 前の保留の結果を返す起動（`reused=True`）でない。返す起動は停止を足さず、停止に保存済みの値を使う
  - 同じ組の指紋をこの起動で作り終えていれば（`_input_changed` が作った）、git を起動しない。`_input_changed` が照らした後に修正担当が別の指摘を直して push し、head が変わってから保留で止まったときは、新しい組の指紋がまだ無いので、ここで git をもう 1 回起動する

停止の id は `stop-<held_stops の件数 + 1>` にする。状態ファイルの中で一意で、`answer_id` の先頭になる。

入力の指紋の作り方: 同じコミットの組からは、利用者の Git の設定と属性の設定によらず同じ指紋を得る。そのため指紋は、ファイルの中身を描いた差分（パッチ）からではなく、変わったファイルごとの blob の名前の一覧から作る。

- `git.Git.run_bytes` で `git diff-tree -r --raw -z --no-abbrev --no-renames --ignore-submodules=none <base> <head>` を起動し、出力のバイト列の SHA-256 を指紋にする。`base` は比較基点（merge-base）なので、`<base>...<head>` の差分と同じファイルの組を比べる
- 出力は、変わったファイルごとの変更前後のモード・blob（サブモジュールはコミット）の完全な名前・状態・パスだけで、中身を描かない。そのため次の設定の影響を受けない

| 影響を受けない設定 | 理由 |
| --- | --- |
| `core.attributesFile`・`.git/info/attributes` の `diff`・`binary`・`textconv` などの属性 | 中身を描かないので、属性で決まる描き方を使わない |
| `core.abbrev` | `--no-abbrev` で名前を省略しない |
| `diff.algorithm`・`diff.indentHeuristic`・`diff.orderFile`・`diff.noprefix`・`core.quotePath` | hunk・接頭辞・パスの引用を出さない（`-z` はパスを引用しない）。並びは diff-tree が決まった順で出す |
| `diff.renames` | `--no-renames` で改名を検出しない |
| `diff.ignoreSubmodules` | `--ignore-submodules=none` で、サブモジュールの参照先の変更を必ず出す |

- 中身の違いは blob の名前の違いになる。空白だけの変更（インデントの修正）も、中身だけ違うバイナリの変更も、別の指紋になる。空のコミットでは一覧が変わらないので同じ指紋になる
- 出力は変わったファイル 1 つにつき 100 バイト前後で、バイナリのパッチを作らない。そのため、大きなバイナリを含む PR でも出力の量は増えない
- 指紋は、比較基点が同じ組どうしでだけ比べる。比較基点が変わった rebase では、`_input_changed` が指紋を作らずに「変わった」と返す。指紋は PR が変えたファイルの前後しか表さず、マージ先で直った別のファイル（PR が呼び出す処理や設定）を表さないためである（設計文書の「入力の比べ方」）
- ラウンドが書いた全差分のファイル（`run.last_target.full_diff`）は使わない。このファイルはパッチで、`reviewing.write_diff` が UTF-8 として読んで置き換えた文字列を書き戻したものなので、この一覧の形と違う
- 1 回の起動の中では、指紋を比較基点と head の組ごとに 1 回だけ作り、`_Run` の欄 `digests`（組 → 指紋）に残して使い回す（`_merge_base` の `merge_bases` と同じ作り）。`_input_changed` が作った組の指紋を、同じ組で停止を記録する `_summary` がそのまま使う。前の保留の結果を返す起動は、停止に保存済みの指紋を使い、指紋を作らない
- 指紋を作る git の起動は、比較基点と head の組ごとに 1 回である。1 回の起動の中で組が変わらなければ多くて 1 回で、組が変われば組の数だけ増える。たとえば、入力が変わった打ち直しで `_input_changed` が組 A（打ち直し時の head）の指紋を作り、その後に修正担当が push して head が変わり、組 B で保留の停止を記録すると、1 回の `run` で git を 2 回起動する。組 B の指紋は停止に残す値で、次の打ち直しが入力の変化を照らすのに要るので、省けない

### 処理の手順

`_finish` の欠けの組み立て（`stop_on_hold` が真のとき。上から順に当てる）:

| 段 | すること |
| --- | --- |
| 1 | `_early` が結果を返せば、それを返す（入力の誤り・テストを実行できない停止・1 ラウンドも終えない誤り。保留の欠けを足さない） |
| 2 | `_handed` と `_finding_gaps` で欠けを作る |
| 3 | `_held_gaps(findings, gaps)` を足す。同じ指摘に `unresolved_finding` などの欠けがあっても、種類が違えば足す |
| 4 | 今の順で `no_extension_round`・相手役の失敗・テストの失敗・`mvv_unresolved`・欠けありを当てる。どれも段 3 の欠けを含む結果を返す |

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `input_digest` | git が差分を作れない | 比較基点か head のオブジェクトが無い | `git.GitError` | 呼び出し元へ返す | `_summary` が受けて `hold_basis` を None にし、`_record_stop` は停止を記録せずに結果へ注意を足す（指紋の無い停止は後で照らせないため）。回答のコマンドの形は出さない | 結果はそのまま返る。次の打ち直しは新しい停止が無いものとして今の区分で数え、ラウンドを回して停止を記録し直す |
| `_record_stop` | 状態ファイルを書けない | 保存先の不調 | `store.write_locked` の `OSError` | 既定値で続ける | 結果に注意「保留の停止を記録できなかった。保存先を直して同じ `run` を打ち直すと、ラウンドを 1 回回して停止を記録し直す」を足す。停止の id と回答のコマンドの形は出さない（前の停止が残っている PR では `legacy` も受け付けないため、打てるコマンドを示せない） | 打ち直すと、残っている前の停止はラウンドの件数が合わないので返されず（`returnable` が偽）、ラウンドを回して新しい停止を記録する。その結果に出たコマンドで回答できる |

### ログと記録の出力

| 関数 | 出すもの | レベルまたは書き先 | 出さないもの |
| --- | --- | --- | --- |
| `_record_stop` | 停止の id・`answer` の打ち方・指摘の id | 結果 JSON の `summary` と欠けの `reason` | 回答の値と `actor`（まだ無い） |
| `add_stop` | 停止の 1 件 | 状態ファイルの `held_stops` | — |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `input_digest` | `changes.review_diff`・`changes._DIFF`・`git.Git.diff_between`・全差分のファイル（`reviewing.write_diff`） | `grep -n "def review_diff\|_DIFF = \|def diff_between\|def run_bytes\|def write_diff" changes.py adapters/git.py reviewing.py` | 使えない。どれもパッチを描くので、属性の設定（`core.attributesFile` の `diff` など）と `diff.ignoreSubmodules` で出力が変わる。`git.Git.run_bytes` で `diff-tree --raw` を起動する |
| `_digest` | `drive._merge_base` の `run.merge_bases` | `grep -n "merge_bases" drive.py` | 同じ作り（組ごとに 1 回だけ求めて残す）にならう |
| `stop_entry`・`add_stop` | `store.list_of` | `grep -n "def list_of" store.py` | `list_of` を使って並びを読む |
| `command_hint` | 無し | `grep -rn "ndf cross-review" src/ndf/domains/crossreview/*.py` | 打ち方の文を作る関数は無い。引数の囲みは標準ライブラリの `shlex.quote` を使う |
| `reuse_basis` | `scope_decide.reusable_record` | `grep -n "def reusable_record\|def _matches" scope_decide.py` | 照らす側は `_matches` を使う。写す側は新設する（`reusable_record` は収束のラウンドの head を求め、保留の停止には当たらない） |
| `_record_stop` | `cli._with_leftovers`・`cli._report` | `grep -n "def _with_leftovers\|def _report" cli.py` | 使えない。`_with_leftovers` は起票の結果を足し、`_report` は PR へ書く。同じく結果を受けて足した結果を返す形にならう |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `_finish` | 保留の指摘だけが残ると `incomplete` で `held_finding` | `mvv_unresolved`・`no_extension_round` の結果にも `held_finding` が入る。同じ指摘に `unresolved_finding` があっても別に入る | `_early` の結果には入らない |
| `held` | `keep` を当てた行は偽 | `fix` を当てて修正担当が保留にならない種別（`not_applicable`。番号の無い行では `filed` も）の見送りで閉じた行も偽。待つ番号の行に `fix` を当てた後の `filed` の見送りは、#5185 の `defer_holds`（`noted` が真）で保留になる種別なので、`apply_fix` が回答を外して真。`fix` を当てた後に修正担当が `needs_user` で見送った行は、`apply_fix` が回答を外すので真 | — |
| `_summary` | 保留の指摘が残る `--stop-on-hold` の起動で `hold_basis` に終わり方・その起動のラウンドの件数・`run.stop`・`final_check`・`reviewed` が載る | `reused=True` では `hold_basis` が None で、git を起動しない。`_input_changed` が同じ組の指紋を作った起動では、停止を記録しても git を起動しない。`_input_changed` が組 A の指紋を作った後に修正担当が push して head が変わり、組 B で保留の停止を記録した起動では、指紋の git の起動が組ごとに 1 回ずつの計 2 回で、停止の `input` は組 B の指紋 | — |
| `_record_stop` | 停止を足し、`summary` に id と打ち方。明示の `--state-dir`・`--repo` がコマンドの形に載る。`--stop-on-hold` でない起動で人の判断を待つ指摘が残ると、`stopped` が偽の停止を足し、欠けは変えずに `summary` に id と打ち方を載せる | 保留の欠けが無ければ何も書かない。`held_stop` のある結果は停止を足さない | 差分を作れない・書けないときに注意を足し、コマンドの形を出さない。前の停止が残る PR で書けなかった後の打ち直しが、ラウンドを回して新しい停止を記録する |
| `input_digest` | 空のコミットを足しても同じ値 | インデントだけの変更で違う値。中身だけ違うバイナリの変更（PNG）で違う値。`core.attributesFile` に `*.png diff` を置いても、`core.abbrev=7` と `12`・`diff.algorithm=histogram`・`diff.orderFile`・`diff.noprefix=true` を置いても同じ値。`diff.ignoreSubmodules=all` を置いても、サブモジュールの参照先を変えたコミットで違う値。出力にバイナリのパッチが入らない | 無いコミットで `GitError` |
| `_digest` | 同じ組の 2 回目の呼び出しで git を起動しない | 別の組では起動する | — |
| `review_conditions` | 同じ設定から同じ値。相手役の並びの順によらない。返す値にタプルが無い | 前のラウンドで読めなかった相手役がいても、代役が読んでも（`run.seats` が書き換わっても）、起動に指定した相手役が同じなら同じ値 | 重点・単位の指示・MVV の識別子・テストの設定のどれかが違えば違う値 |
| `_round_ranges` | `run.reread` が真の起動の最初のラウンドは、head が前のラウンドと同じでも全差分（`_Ranges(None)`） | 2 つ目のラウンドは前の head からの差分 | `run.reread` が偽なら今と同じ起点 |
| `same_conditions` | `conditions` を状態ファイルに書いて読み戻した値（リスト）と、同じ設定の次の起動の値が同じ | 重点の並びの順が違えば違う | 形の違う値・鍵の欠けた値は偽 |
| `reuse_basis` | `PR_NUMBER` を写す | `state-file --current` で巻き直した PR の同じ入力の打ち直しで `held_reusable` が真 | — |

## 区分の切り替えと保留の結果の再利用

満たす決定: 決定 4、不変条件 I5、受け入れ条件 1・6・7

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `RunConfig` | `settings.py` | 変更 | 欄 `stop_on_hold: bool = False` を足す | 起動が `--stop-on-hold` かを駆動へ渡す |
| `_run_config` | `cli.py` | 変更 | シグネチャは今のまま | `stop_on_hold=args.stop_on_hold` を渡す |
| `_round_pool` | `cli.py` | 変更 | シグネチャは今のまま | 今の字の検査に加え、`.` で区切った最後の部分（`.` が無ければ全体）が `h<数字>` の値を `ValueError` で拒む。この末尾は cross-review が切り替え先の区分に使うために予約する |
| `effective` | `answers.py` | 新設 | `(data: Mapping[str, Any]) -> dict[str, dict[str, Any]]` | 指摘の id から効く回答（指摘の有効な停止に対する回答だけを数える。有効な停止は、その指摘を `findings` に持つ最新の停止で、`stopped` の真偽によらない） |
| `unapplied` | `answers.py` | 新設 | `(data: Mapping[str, Any], rows: Mapping[str, Mapping[str, Any]]) -> list[dict[str, Any]]` | まだ当てていない回答（効く回答のうち、適用の記録が無く、`same_grounds` が真のもの） |
| `open_stop` | `answers.py` | 新設 | `(data: Mapping[str, Any], round_pool: str) -> Optional[dict[str, Any]]` | `round_pool` の開いた停止。`stopped` が真の停止だけを見る（`stopped` が偽の記録は回答の対象を示すだけで、閉じる対象にも返す対象にもならない） |
| `current_pool` | `answers.py` | 新設 | `(data: Mapping[str, Any], round_pool: str) -> str` | `round_pool` の最後の切り替え先の区分（無ければ `round_pool`） |
| `switch` | `answers.py` | 新設 | `(data: dict[str, Any], round_pool: str, reason: str, closes: str, at: str, *, reread: bool = False) -> str` | `pool_switches` に 1 件足し、新しい区分の名前を返す |
| `returnable` | `answers.py` | 新設 | `(stop: Mapping[str, Any], *, rounds: int, same_conditions: bool, reuse_ok: bool, rejections_grew: bool, still_held: Callable[[str], bool]) -> bool` | 設計文書の「保留の結果を返す条件」をすべて満たすか（MVV の記録の書き直しは、返す経路の `_summary` が行うので条件に含めない） |
| `_plan_of` | `drive.py` | 新設（`_plan` から状態へ書く処理を除いたもの） | `(run: _Run) -> rd.RoundPlan` | 今の区分の計画を作る。状態ファイル（`gate_rejections`）を書かない。`_plan` は `_plan_of` の結果を受けて、今と同じく増えた変更要求の回数を状態へ書く |
| `rejections_grew` | `rounds_decide.py` | 新設（`plan` の中の判定を切り出す） | `(named: bool, counts: Counts) -> bool` | 変更要求の回数が記録より増え、予備延長枠が広がるか（`not named and counts.rejections > counts.recorded_rejections`）。`plan` と `_held_start` の両方がこの関数を使い、条件を 2 か所に書かない |
| `held_reusable` | `scope_decide.py` | 新設 | `(stored: Mapping[str, Any], basis: Basis, digest: str) -> bool` | 停止の `reuse_basis` が今の起動の値に `_matches` で合い、テストの設定のハッシュが同じか。比較基点（`BASE`）は照らさない（`basis` の `base` を None にして `_matches` を呼ぶ） |
| `_held_start` | `drive.py` | 新設 | `(run: _Run) -> Optional[Outcome]` | 始めの区分を決め（必要なら切り替え）、保留の結果を返すなら `Outcome` を返す |
| `_input_changed` | `drive.py` | 新設 | `(run: _Run, stop: Mapping[str, Any]) -> bool` | 今の比較基点が停止のものと違うか、比較基点が同じで head が違い入力の指紋も違うか（指紋は `_digest(run, 基点, head)`） |
| `_run_pool` | `drive.py` | 変更 | シグネチャは今のまま | 判定待ちのラウンドが無ければ `answers.current_pool(data, cfg.round_pool)` を返す |
| `_reusable` | `drive.py` | 変更 | シグネチャは今のまま | まだ当てていない回答があれば偽 |
| `_drive_rounds` | `drive.py` | 変更 | シグネチャは今のまま | `carry.restate` の後、`_plan` の前に `_held_start` を呼び、`Outcome` が返れば返す |
| `review_conditions` | `scope_decide.py` | 新設 | `(reviewers: Sequence[str], focus: Sequence[str], unit: Optional[str], mvv: Optional[str], digest: str) -> dict[str, Any]` | 起動の設定から `{"focus", "unit", "mvv", "reviewers", "tests"}` を作る。値は JSON に書いて読み戻しても変わらない形だけにする。`focus` は `list(focus)`（並びの順を保つ）、`reviewers` は `sorted(reviewers)` のリスト、`unit` は文字列（無ければ空文字列）、`mvv` は文字列か None、`tests` は `digest`。タプルを返さない。ラウンドの結果（読めた相手役・`MVV_CHECKED`・`BASE`・`PR`）は入れない |
| `same_conditions` | `scope_decide.py` | 新設 | `(stored: object, now: Mapping[str, Any]) -> bool` | 停止の `conditions`（状態ファイルから読み戻した値）と今の値が同じか。`stored` が辞書でないか、5 つの鍵がそろわないときは偽。比べる前に、`focus`・`reviewers` がリストかタプルなら両方をリストにそろえる |
| `_conditions` | `drive.py` | 新設 | `(run: _Run) -> dict[str, Any]` | `scope_decide.review_conditions(run.cfg.reviewers, run.cfg.settings.focus, scope_decide.unit_id(run.cfg.unit), run.mvv, drive_tests.test_settings(run))`。相手役は、起動の時に決まった `cfg.reviewers`（起動の前に埋めた席を含む）を使い、`run.seats` は使わない。`run.seats` は、ラウンドの中で相手役が断られたときに `seats.fill_seat` が代役の名前へ書き換えるので、使うと同じ引数の打ち直しでも違う値になる |
| `_round_ranges` | `drive.py` | 変更 | シグネチャは今のまま | `run.reread` が真で、この起動の最初のラウンドなら、`round_scope.read_since` を呼ばずに `_Ranges(None)`（PR の全差分。線引きもしない）を返す。2 つ目のラウンドからは今のまま |

- `switch`
  - 事後条件: 新しい区分の名前は `<round_pool>.h<その round_pool の切り替えの件数 + 1>`（`round_pool` が空なら `h<番号>`）。`reason` は `answers`・`input`・`conditions`・`exhausted` のどれか。同じ起動の `run.pool` を新しい区分に置き直すのは呼び手（`_held_start`）
  - 利用者が渡す区分の名前と重ならない: `_round_pool` が末尾 `.h<数字>`（と `h<数字>` だけの値）を拒むので、`--round-pool unit.h1` のような値は渡せない。そのため、`unit` の切り替え先 `unit.h1` のラウンドは、切り替えで作った区分のラウンドだけである。工程の進行が渡す `<工程の id>.g<世代>.r<戻し回数>` はこの末尾に当たらない
- `_held_start`
  - 事後条件: 切り替えたときは状態ファイルを書いてから戻る（後で止まっても切り替えが残り、同じ `--round-pool` の次の起動が引き継ぐ）。`run.pool` と `run.plan` を今の区分のものにする
  - 副作用: 入力の比べ方で、比較基点が停止と同じで head だけが違うときだけ、指紋を作る git を 1 回起動する。比較基点が違うときは起動しない
  - `run.reread`: 次のどちらかのとき真にする（設計文書の「条件が変わったときに読む差分」）。どちらでもなければ偽で、差分の起点は今のまま
    - `cfg.stop_on_hold` で `open_stop(P)` があり、`same_conditions` が偽（表のどの行に当たっても。切り替えるかによらない）
    - `P` の最後の切り替えの `reread` が真で、その切り替えの後のラウンドの記録に、`full_reread` が真で相手役の全員が読み終えたもの（`scope_decide.read_by_all_record` と同じ見分け方）が無い。切り替えを保存した後、ラウンドを始める前に中断した起動を打ち直したときに当たる
  - 切り替えるときは、`switch` に `reread=same_conditions が偽` を渡し、切り替えの記録に残す
- 保留の結果を返す経路
  - 事後条件: 返す結果は、今の `reused`（収束したラウンドの結果を返す打ち直し）と同じ経路で、状態ファイルから作り直す。`_held_start` は `run.stop` に停止の `run_stop` を戻し、`_summary(run, 停止の final, 停止の run_rounds, reused=True, held=停止)` に `held_stop`（停止の id）を足した `Outcome` を返し、`cli._run_locked` は `fin.finish(..., stop_on_hold=True)`・`_write_reviewed`・`_report`・`_with_leftovers`・`_record_stop`・`_emit_verdict` を通常どおり通す
  - 終わり方・ラウンドの件数・停止の理由を停止に保存した値から取る理由: 最後のラウンドの `verdict` とラウンドの総数から作り直すと、ラウンドを足さずに止まった理由（予備延長枠が無いときの `no_extension_round` は `run.stop` にだけ載る）が消える。また `_summary` は渡された件数で「今回の起動で読んだ head」を求めるので、総数を渡すと、停止した起動が読んでいない前の起動の head が `--reviewed-out` に載る。`returnable` はラウンドの記録の件数が停止の時と同じことを求めるので、末尾の `run_rounds` 件は停止した起動のラウンドそのものである
  - 最後の head の根拠の記述の確かめの結果は、停止の `final_check` から戻す。今の `reused`（収束の結果を返す）は確かめ終えた head の結果だけを返すので `_FinalCheck(True)` を使うが、保留の停止は確かめ終えていない head でも記録する。停止の `reuse_basis` の `MVV_CHECKED` は最後のラウンドが読んだ head の値で、その後に修正を push した最後の head の結果ではない。`final_check` の `checked` が偽なら、根拠の記述を確かめていないことを示す欠けは、返す結果にもそのまま残る。確かめ直しは、入力が変わって区分を切り替えたラウンドで行う
  - 読んだ PR の確認の結果は、停止の `reviewed` から戻す。元の起動は、ラウンドの途中で送った修正のコミットを `run.pushed` で確かめられるが、打ち直しの起動はそのコミットを送っていないので `reviewed_pr.confirmed` では確かめられない。戻すのは、停止の `reviewed` の `target_repo` と PR の番号が今の起動の対象と同じで、`reviewed_head` が `run_rounds` 件から求めた head と同じときだけである。違えば `reviewed_pr` と `reviewed_base` を None にする（別の PR の確認を出さない）
  - そのため、`outputs.mvv`・`outputs.tests`・`outputs.reviewed`・`outputs.signed_off`・`outputs.gaps`・`items`・`metrics`・`--reviewed-out` と `--reviewed-pr-out` のファイルと、根拠の記述を確かめていない欠けは、停止を記録した起動と同じ値になる。違うのは `summary` に足す「前の保留の結果を返した」と停止の id・コマンドの形だけである
  - `_summary` の中の `drive_mvv._mvv_results` は、今も MVV の記録の行を書き直している。この設計では保留の結果を返す経路もこの `_summary` を通すので、ここで行を書き直す。停止を記録した起動が `mvv_record_failed` で終わっていても、利用者が記録先を直して同じコマンドを打ち直せば、書けなかった行をここで書き直し、`mvv_record_failed` の無い結果を返す。まだ書けなければ、今と同じく `mvv_record_failed` を返す
  - 記録のコメントは、今の `reused` と同じく `_reusable_record` が判断する（書き直さずに済めば書き直さない）
  - 停止に返した結果 JSON を保存しない理由: 保存した値を返すと、MVV の記録を書き直す回復の経路と、出力のファイルを書く経路が通らないため

### 処理の手順

`_held_start` の判定（`P` は `cfg.round_pool`。上の行を先に当てる。表は設計文書の「始めの区分の決め方」を関数の値で書き直したもの）。表の「今の区分」は、この起動で `_held_start` が切り替えを決める前の区分で、`answers.current_pool(data, P)` の値（`P` の最後の切り替え先。切り替えが無ければ `P`）である。変える前の実装の区分を指す語ではない:

| 条件 | 結果 |
| --- | --- |
| 判定待ちのラウンドがある（`_pending_record` が値を返す） | 何もしない（`_run_pool` が記録の区分を返す） |
| `cfg.stop_on_hold`、`open_stop(P)` があり、`unapplied` が空でない | `switch(P, "answers", 停止の id)` |
| `cfg.stop_on_hold`、`open_stop(P)` があり、`_input_changed` が真 | `switch(P, "input", 停止の id)` |
| `cfg.stop_on_hold`、`open_stop(P)` があり、`returnable` が真 | 上の「保留の結果を返す経路」の `Outcome`（`held_stop` に停止の id）を返す。相手役も修正担当も起動しない |
| `cfg.stop_on_hold`、`open_stop(P)` があり、`same_conditions` が偽で、今の区分で作った計画で `drive._next_slot(run, plan, rd.first_extend(plan, last))` が None（下の `unapplied` の行と同じ呼び方） | `switch(P, "conditions", 停止の id)`。レビューの条件の設定値が変わったが、尽きた区分ではそのレビューを始められないため。`reuse_ok` では決めない（`reuse_ok` は、設定が同じでも前のラウンドで根拠の記述を確かめ終えていない・読めなかった相手役がいる、といったラウンドの結果で偽になる。それで切り替えると、設定もコミットも変えない打ち直しで、使い切った枠が出し直される） |
| `cfg.stop_on_hold`、`open_stop(P)` があり、ほか | 何もしない（切り替えず、今の区分のままラウンドを数える） |
| `unapplied` が空でなく、今の区分で作った計画 `plan`（`drive._plan_of(run)`。状態へ書かない）で `drive._next_slot(run, plan, rd.first_extend(plan, last))` が None（`last` は今の区分の最後のラウンドの記録で、無ければ空。`_next_slot` は中で `rd.next_slot(plan, 今の区分のラウンドの記録, ラウンドの記録の総数 + 1, 延長の理由)` を呼ぶ。下の「既存の部品の再利用」の `_held_start` の行と同じ呼び方） | `switch(P, "exhausted", 開いた停止の id か "")` |
| ほか | 何もしない |

`returnable` に渡す値:

- `rounds`: 今のラウンドの記録の件数
- `same_conditions`: `scope_decide.same_conditions(stop["conditions"], _conditions(run))`。偽なら返さない。`reuse_ok` は、今の相手役が前のラウンドで読んだ相手役の部分集合なら真になる（`_seated_read`）ので、相手役を減らした打ち直しはこの値で見分ける
- `reuse_ok`: `scope_decide.held_reusable(stop["reuse_basis"], _basis(run, head, run.cfg.may_fill), drive_tests.test_settings(run))`。比較基点の SHA は照らさない。比較基点が変わった起動は、先に `_input_changed` が真を返して区分を切り替えるので、`returnable` まで来ないためである（設計文書の「保留の結果を返す条件」）
- `still_held`: 指摘の id を受けて、`fin.held` で今の行を見る関数
- `rejections_grew`: `rounds_decide.rejections_grew(answers.current_pool(data, P) != "", counts)`。`counts` は `_plan` と同じ値（`--gate-rejections` と状態の `gate_rejections`）から作る。`_held_start` は `_plan` より前に動くので、`_plan` の結果を待たずに同じ関数で求める。真なら返さない（予備延長枠が広がったので、今の区分でラウンドを回す）

`_input_changed` の比べ方: `run.sent` と `_merge_base(run, run.sent)` の組を、停止の `head`・`base` と比べる。

- 組が同じなら偽（指紋を作らない）
- 比較基点が違えば真（指紋を作らない。設計文書の「入力の比べ方」）
- 比較基点が同じで head だけ違えば、`_digest` の値を停止の `input` と比べる

- 繰り返しの終わる条件: 1 回の起動で切り替えるのは多くて 1 回。切り替えた後は判定をやり直さない
- 計算量の注意: 停止と切り替えの並びは打ち直しの回数だけ伸びる。どの関数も並びを 1 回なめるだけ

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_input_changed` | 差分を作れない | 停止の比較基点か head のオブジェクトが無い（rebase の後の gc など） | `git.GitError` | 既定値で続ける（変わったとみなす） | 注意「保留の停止の入力を照らせないので、レビューし直す」を足す | 区分を切り替えてレビューし直す。打ち直しは同じに働く |
| `_held_start` | 停止の `reuse_basis`・`rounds_after` の形が違う | 手で書き換えた状態ファイル | `returnable` の前の型の確かめ | 既定値で続ける（返さずに今の区分で数える） | 出力なし | ラウンドを回す |
| `_held_start` | 切り替えの後に状態ファイルを書けない | 保存先の不調 | `_save` の `OSError` | 止める（今の `_save` の扱いのまま） | 今の扱いと同じ | 書く前の状態のままなので、打ち直せば同じ判定をやり直す |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `effective`・`unapplied` | `journal.FindingJournal.pending` | `grep -n "def pending\|def handable" journal.py` | 使えない。修正担当へ渡す行を返す。回答の並びを読む関数は無い |
| `open_stop`・`current_pool`・`switch` | `rounds_decide.pool_of`・`rounds_decide.in_pool` | `grep -n "def pool_of\|def in_pool" rounds_decide.py` | 使えない。ラウンドの記録の区分を読む。切り替えの並びは別の並びなので並べて置く |
| `returnable` | `rounds_decide.plan` の `reusable` の扱い | `grep -n "reusable" rounds_decide.py drive.py` | 使えない。収束で終わったラウンドを返す判定で、保留の停止の結果には当たらない |
| `held_reusable` | `scope_decide.reusable_record` | `grep -n "def reusable_record" scope_decide.py` | 使えない（head と収束を求める）。中で `_matches` を使う |
| `_held_start` | `drive._plan`・`drive._next_slot` | `grep -n "def _plan\|def _next_slot" drive.py` | `_plan` はそのまま使えない。増えた変更要求の回数を状態へ書くので、確認のために呼ぶと、本番の計画を作る時に `rejections_grew` が偽になり、変更要求の後の延長ラウンド（`Start.REJECTED`）として始まらない。そこで状態へ書かない `_plan_of` を切り出して使い、`rd.first_extend` で最初のラウンドの種類を決め、`drive._next_slot`（中で `rd.next_slot` を呼ぶ。「地図」の後の `rounds_decide.py` の段落の `first_extend`・`next_slot` はこの呼び方を指す）で最初のラウンドを始められるかを見る |
| `_input_changed` | `drive._merge_base`・`changes.input_digest` | `grep -n "def _merge_base" drive.py` | 使う |
| 保留の結果を返す経路 | `drive._summary` の `reused`・`cli._run_locked` | `grep -n "reused" cli.py drive.py` | 使う。収束したラウンドの結果を返す今の経路と同じく、状態ファイルから結果を作り直す。専用の出力の関数は作らない |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `effective` | 同じ停止の同じ指摘の `revision` 2 が効く | 前の停止への回答は効かない | — |
| `unapplied` | 適用の記録の無い効く回答を返す | 今の行と根拠が違う回答は返さない | — |
| `open_stop`・`current_pool` | 切り替えで閉じた停止は開いていない。`stopped` が偽の停止は開いた停止として返さない。2 回目の切り替えで `.h2` | `round_pool` が空のとき `h1`。別の `round_pool` の記録は見ない | — |
| `returnable` | 条件がすべてそろえば真 | ラウンドの件数が違う・指摘が閉じた・再利用の値が違う・`same_conditions` が偽・`rejections_grew` が真だと偽 | — |
| `rejections_grew` | 既定の区分で `--gate-rejections` が記録より大きいと真 | 記録と同じなら偽。切り替えた区分（`named` が真）では偽 | — |
| `held_reusable` | 同じ比較基点の同じ入力で真 | `reuse_basis` の `BASE` が今と違っても、ほかが同じなら真（比較基点は `_input_changed` が照らす） | 相手役・MVV・単位の指示が違えば偽 |
| `_input_changed` | 比較基点が同じで、空のコミットを足した head では偽 | 比較基点と head が停止と同じなら偽で、git を起動しない | PR が変えていないファイルだけを直したマージ先へ rebase し、PR の変えたファイルの前後が同じでも真で、git を起動しない |
| 保留の結果を返す経路 | 返した結果の `outputs.mvv`・`outputs.tests`・`outputs.reviewed`・`items` と `--reviewed-out`・`--reviewed-pr-out` のファイルが、停止を記録した起動と同じ。元の起動がラウンドの途中で送った修正のコミットを読んでから止まったときも、`--reviewed-pr-out` が同じ。最後の head の根拠の記述を確かめられずに止まった起動の保留を返すと、確かめていない欠けが残る。違うのは `summary` の再利用を知らせる文だけ。予備延長枠が無く `no_extension_round` で止まった起動の保留を返すと、その欠けも同じく載る。前の起動で読んだ head は `--reviewed-out` に載らない。比較基点と head が停止と同じなら、返す起動は git を起動しない | `mvv_record_failed` で止まった後に記録先を直して打ち直すと、行を書き直して `mvv_record_failed` の無い結果 | 記録先がまだ書けなければ `mvv_record_failed` |
| `_round_pool` | `unit`・`implement.g0.r0` を受け付ける | `unit.h` と `unit.hx` は受け付ける | `unit.h1`・`h2` を拒む |
| `_held_start` | 設計文書のテスト設計の I5 の行（回答あり・入力の変化・空のコミット・インデント・返さない条件・判定待ち・延長ラウンドだけが尽きた掛け直し・`--stop-on-hold` でない起動）。尽きた区分で承認済みの MVV かレビューの重点だけが変わった打ち直しは `conditions` で切り替わり、`no_extension_round` で止まらない。条件が変わっても今の区分で始められれば切り替えない。条件が変わった起動では、切り替えるかによらず `run.reread` が真。`reread` の切り替えの後、ラウンドを始める前に中断した起動を打ち直すと `run.reread` が真で、`full_reread` のラウンドを全員が読み終えた後の打ち直しでは偽。相手役を 2 者から 1 者に減らした同じ head の打ち直しは、`reuse_ok` が真でも保留の結果を返さない | 設定が同じで、停止の `reuse_basis` の `MVV_CHECKED` が偽（`reuse_ok` が偽）の尽きた区分の打ち直しは切り替えず、`run.reread` も偽 | `round_pool` が変わった起動は前の切り替えを引き継がない | 差分を作れないときに切り替えて注意 |

## 回答の適用と出し直し

満たす決定: 決定 2、決定 3、決定 5、不変条件 I2・I4、受け入れ条件 2・3・5

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `FindingJournal.apply_answers` | `journal.py` | 新設 | `(self, answers: Sequence[Mapping[str, Any]], round_no: int) -> list[str]` | 回答を行へ当て、当てた回答の id を返す |
| `_drop_answer` | `journal.py` | 新設 | `(row: dict[str, Any], added: Sequence[str]) -> None` | 行の `answered` を履歴へ移し、行を人の判断を待つ側へ戻す |
| `_unclassify` | `journal.py` | 変更 | シグネチャは今のまま | 履歴へ写す欄に `answered` を足す（外す欄には足さない。MVV が変わっても回答は外さない） |
| `FindingJournal._raised_again` | `journal.py` | 変更 | シグネチャは #5185 の形のまま | 行が `answered` を持てば、`answers.carries_over` で引き継ぐかを決め、引き継がなければ `_drop_answer` を呼ぶ |
| `FindingJournal.enter` | `journal.py` | 変更 | シグネチャは #5185 の形のまま | 同じラウンドで同じ行に重なったすべての報告を `carries_over` に渡す（1 件でも偽なら外す）。`keep` を引き継ぎ、出し直した報告のすべてが `same_as_answered` に `true` を書いた指摘の id を、`mark_checked` へ渡す `confirmed` として欄 `self.confirmed` に集める。引き継いだ `fix` の行は、`_classify` に「回答が覆う報告」として渡す |
| `_classify` | `journal.py` | 変更 | #5185 の形に `*, answered_fix: bool = False` を足す | `answered_fix` が真なら、今回の報告の番号を書き分けによらず品質の番号（`noted_redlines`）へ足し、行を `redline` に戻さない |
| `FindingJournal.skipped_entries` | `journal.py` | 変更 | シグネチャは #5185 の形のまま | `keep` を当てた行を `skipped_mvv` によらず載せ、`answered_head`（`answered.checked_head`、無ければ `answered.basis.head`）を足す |
| `FindingJournal.mark_checked` | `journal.py` | 新設 | `(self, head: str, confirmed: Collection[str]) -> list[str]` | 相手役の全員が結果を返したラウンドの後に、`keep` を引き継いだ行のうち `confirmed` に入る行の `answered.checked_head` を `head` へ進め、進めた指摘の id を返す。`confirmed` は、そのラウンドで出し直され、出し直した報告のすべてが `same_as_answered` に `true`（`is True`）を書いた指摘の id で、`enter` が報告を入れるときに集める。出し直されなかった行は進めない（設計文書の「確かめ終えた head」） |
| `_mark_checked` | `drive.py` | 新設 | `(run: _Run, round_no: int, head: str, confirmed: Collection[str]) -> None` | ラウンドの相手役の報告を `enter` で入れた後、`scope_decide.read_by_all_record` と同じ見分け方でそのラウンドの相手役の全員が結果を返していれば、`enter` が集めた `confirmed` で `mark_checked` を呼ぶ。全員が結果を返したことは進める前提にすぎず、進めるかは指摘ごとの `same_as_answered` で決める。状態ファイルはラウンドの記録と一緒に `_save` が書く |
| `FindingJournal.apply_fix` | `journal.py` | 変更 | シグネチャは #5185 の形のまま | `keep` を当てた行への修正担当の結果は、終わり方を変えずに理由だけを残す（`redline` の行と同じ扱い）。`fix` を当てた行を修正担当が保留になる見送りの種別（`needs_user`・無い・知らない値。行が `noted_redlines` を持てば `filed` も。`mvv_decide.defer_holds(defer, noted=...)` が真）で見送ったときは、`answered` を履歴（`history` の `{"answered": 前の値}`）へ移して外す |
| `carries_over` | `answers.py` | 新設 | `(basis: Mapping[str, Any], answer: str, reported: Mapping[str, frozenset[str]], head: Optional[str], same: Sequence[object], checked: Optional[str] = None) -> bool` | 出し直しで前の回答を引き継ぐか（下の表）。`reported` は今回の報告の番号から、その番号の書き分けの集合（`criteria_decide.redline_case_of` の値。None は `unknown`）への対応 |
| `_apply_answers` | `drive.py` | 新設 | `(run: _Run, round_no: int) -> None` | ラウンドの始めに当てる回答を決めて `apply_answers` を呼び、`run.applied` と `answer_applications` に残す |
| `_round` | `drive.py` | 変更 | シグネチャは今のまま | `_prepare_round` の前に `_apply_answers` を呼ぶ |
| `_round_record` | `drive.py` | 変更 | シグネチャは今のまま | `run.applied` が空でなければ、ラウンドの記録に `answers`（当てた回答の id の並び）を書く。`run.reread` で全差分を読んだラウンドには `full_reread: true` を書く |
| `_Run` | `drive.py` | 変更 | 欄 `applied: list[str]`・`digests: dict[tuple[str, str], str]`・`reread: bool = False` を足す | この起動のラウンドで当てた回答の id と、比較基点と head の組ごとに作った入力の指紋と、最初のラウンドで全差分を読むか（`_held_start` が決める） |
| `fixer_answered` | `criteria_decide.py` | 新設 | `(row: Mapping[str, Any]) -> str` | 行に `fix` の回答があれば、修正担当への行の末尾に添える文（`answer.fixer`）。無ければ空文字列 |
| `_fix_prompt` | `fixer.py` | 変更 | シグネチャは今のまま | 指摘の行の末尾に `fixer_answered(f)` を足す |
| `_skipped_line` | `reviewing.py` | 変更 | シグネチャは #5185 の形のまま | `answered_head` があれば、その head と、差分のファイルのパス（`review_prompt` が `_answered_diffs` の結果を、行ごとに欄 `answered_diff` として足してから `_skipped_file` へ渡す）を載せる。行は #5185 の `_skipped_file` が見送り済みの一覧のファイルへ書く（本文を相手役のプロセスの引数に載せない。`keep` で見送った待つ番号の行の本文も同じファイルに入る） |
| `_answered_diffs` | `reviewing.py` | 新設 | `(run: ReviewingRun, round_no: int, prep: Prepared, entries: Sequence[Mapping[str, Any]]) -> tuple[dict[str, Path], frozenset[str]]` | 一覧の `answered_head` ごとの差分のファイルと、差分を作れなかった `answered_head` の集合。`answered_head` が `prep.head` と同じなら載せない（差分が空）。ほかは `changes.tree_diff(run.g, answered_head, prep.head)` を `run.input_path(round_no, ".answered-<head の先頭 12 文字>.diff")` へ書く。ラウンドの差分のファイル `prep.diff` は、起点が同じでも使わない（マージ先の変更を差し引いているため）。同じラウンドの同じ head は 1 回だけ作る。`tree_diff` が `git.GitError` を出した head は集合に入れ、ほかの head の差分は作り続ける。`answered_head` の付いた行が無ければ両方とも空 |
| `FindingJournal.drop_unreadable` | `journal.py` | 新設 | `(self, heads: Collection[str]) -> list[str]` | `answered_head` が `heads` に入る `keep` の行の回答を `_drop_answer` で外し、人の判断を待つ側へ戻す。履歴の前の回答に「前の head を取得できなかった」を添える。外した指摘の id を返す |
| `tree_diff` | `changes.py` | 新設 | `(g: git.Git, start: str, head: str) -> str` | `start` と `head` の 2 つのツリーの差分（`g.run_bytes(*_DIFF, start, head)`。git を 1 回起動する）。`merged_since` と違い、マージ先から取り込んだ変更を差し引かない。`review_diff`（`start...head`）と違い、merge-base を介さないので、rebase で `start` が `head` の祖先でなくなっても 2 つの時点の違いだけを出す |
| `answer_shape` | `criteria_decide.py` | 新設 | `(entries: Sequence[Mapping[str, Any]]) -> tuple[str, list[str]]` | 見送り済みの一覧に `answered_head` の付いた 1 件があれば、指摘の JSON の形に足す欄（`answer.shape`。`, "same_as_answered": <true か false か 無し>`）と、出し直しと書き方の指示の行（`answer.reviewer`。下の表）を返す。無ければ空文字列と空の並び。承認済みの MVV を引数に取らず、MVV の有無によらない |
| `_prepare_round` | `drive.py` | 変更 | シグネチャは今のまま | ラウンドの差分を書いた後、相手役を起動する前に、`reviewing._answered_diffs` をラウンドで 1 回だけ呼ぶ。差分を作れなかった head があれば `drop_unreadable` でその行の回答を外し、`_save` で状態ファイルへ書いてから相手役を起動する。差分のファイルは `Prepared.answered` に載せる。判定役の起動で中断して判定待ちから再開すると、`_round_results` が保存済みの結果を使って `review_prompt` を通らないことがある。回答を外す処理を `review_prompt` に置くと、その再開で外した回答が戻るので、相手役の起動より前に保存する |
| `Prepared` | `reviewing.py` | 変更 | 欄 `answered: Mapping[str, Path] = {}` を足す | `answered_head` から差分のファイルへの対応。通常の相手役（`review_prompt`）と代役（`_full_request` が作る `fresh`。`prep.answered` を引き継ぐ）が同じ値を使い、代役の起動で差分を作り直さない |
| `review_prompt` | `reviewing.py` | 変更 | シグネチャは今のまま | `prep.answered` の差分のファイルを、各行に `answered_diff` として足す。git は起動しない。回答を外した行は `_prepare_round` の後の `skipped_entries` に載らない。`answer_shape(skipped_entries)` の指示の行を見送り済みの一覧の案内の後に足し、`FINDINGS_SHAPE` に差し込む欄の文を `mvv_shape(run.snapshot)` と `answer_shape` の形の連結にする |
| `_never_lowered` | `verify_decide.py` | 変更 | シグネチャは今のまま | 行が有効な `fix` の回答（`answered.answer` が `fix`）を持てば真 |
| `proceeds` | `leftover_decide.py` | 変更 | シグネチャは今のまま | 行が有効な `fix` の回答を持てば、ほかの条件によらず真 |

`answer.reviewer` が相手役に求めること（見送り済みの一覧の「出し直さない」の例外。`answered_head` の付いた指摘だけに当てる）:

| 指摘 | 出し直すとき | `same_as_answered` |
| --- | --- | --- |
| 基準 5 の文が毎回の再掲を求める指摘（書き分けが `run`・`fix` の番号） | 今の差分で当たる限り毎回 | `answered_head` から今の head までの差分を読み、操作と対象（呼び出す処理と設定を含む）が変わっていないと確かめたときだけ `true`。ほかは書かないか `false` |
| ほかの指摘（番号の無い指摘、`code` の番号の指摘） | `answered_head` が今の head と違えば必ず出し直す。同じなら、一覧の `redlines` に無い番号が今の差分で当たると分かったときだけ出し直し、その番号を書く（#5185 の再掲の表と同じ） | 上の行と同じ。変わっていないと確かめたときだけ `true`、変わった・確かめられないときは書かないか `false` |

上の表の「`redlines` に無い番号が当たると分かったら出し直す」は、操作と対象が変わっていないときも当てる。#5185 の再掲の表（基準 5 の文）が、`redlines` に無い番号が新たに当たる指摘に再掲を求めるのと同じで、この表はそれを狭めない。出し直された報告に既知でない番号があれば、`carries_over` が回答を外す（下の判定表の 1 行目）。

相手役が読む差分: 一覧の各行に、`answered_head` から今の head までの差分のファイルのパスを添える（設計文書の「回答の対象の head からの差分」）。差分は `_answered_diffs` が、今の head と違う `answered_head` ごとに、ラウンドの中で 1 回だけ作る。相手役が自分で git を起動して差分を作る必要は無い。`answered_head` が今の head と同じ行には差分のパスを添えず、指示の行（`answer.reviewer`）で「`answered_head` が今の head と同じ指摘は読み直さない（変わっていない）」と伝える。

この規則で、承認済みの MVV が無いリポジトリでも、`keep` と回答した対象が後のコミットで変わると、相手役が `same_as_answered` を `true` にせずに出し直し、`carries_over` が回答を外して、人の判断を待つ側へ戻る。変わらなければ `true` で出し直され、回答は残り、`checked_head` が進む。

- `FindingJournal.apply_answers`
  - 事前条件: `answers` は `answers.unapplied` の結果か、判定待ちのラウンドの記録の `answers` の id で引いた回答
  - 事後条件: 当てた行は下の表のとおりで、`answered` に `{"answer_id", "answer", "received_at", "round", "basis"}` を持つ。`same_grounds` が偽の回答は当てず、id を返さない
- `_drop_answer`
  - 事後条件: 行の `history` の末尾に `{"answered": 前の値}` があり、行は `answered` を持たない。ほかの欄は根拠で決まる
    - 根拠が待つ番号: 行は `redline: true`。`redline_items` は根拠の番号と `added`（今回の番号）。`redline_cases` は根拠の `cases` と今回の報告の書き分けの和集合。終わり方は未解決で、`noted_redlines` を持たない
    - 根拠が見送りの種別: 終わり方は見送った。`defer` は根拠の値。`noted_redlines` は根拠の `cases` の鍵（空なら持たない）
- `_apply_answers`
  - 事後条件: 判定待ちのラウンドの再開では、その記録の `answers` の id の回答だけを当てる。ほかでは `answers.unapplied` を当てる。当てた回答ごとに `answer_applications` を 1 件足す（`round`・`pool` は今のラウンドと区分）
  - 状態ファイルは、ラウンドの記録と一緒に `_save` が書く。ラウンドを始める前に止まれば何も残らず、次の起動で当て直す

### 処理の手順

`apply_answers` が行に起こすこと（設計文書の「回答の当て方」を行の欄で書いたもの）:

| 回答 | 根拠 | 行の変化 |
| --- | --- | --- |
| `fix` | 待つ番号 | 終わり方を未解決にし、見送りの理由（`reason`）・`skipped_mvv`・`skipped_head` を外す。`redline`・`redline_items`・`redline_cases`・`mvv` を外し、`noted_redlines` に根拠の番号を置き、`major` 以上に固定する（#5185 の `code` の行と同じ形。修正担当へ渡る）。`redline_case` は書かない（`code` と判定された行と区別するため）。終わり方と見送りの欄を戻すのは、前に `keep` を当てて見送った行へ `fix` を当て直すとき（I1 の (b)）に、行が見送りのまま残って修正担当へ渡らないのを防ぐためである |
| `fix` | 見送りの種別 | 終わり方を未解決にし、見送りの理由（`reason`）・`defer`・`skipped_mvv`・`skipped_head` を外し、`major` 以上に固定する |
| `keep` | 待つ番号 | 終わり方を見送ったにし、`skipped_mvv` に今の MVV を、`skipped_head` に回答の対象の head を書く。理由を「人の回答（<received_at の日付>）を根拠に見送った」にする（修正担当の理由があれば後ろに添える）。`redline`・`redline_items`・`redline_cases` は残す（決定 3。MVV 判定の記録は今と同じく `redline` の行になる） |
| `keep` | 見送りの種別 | 終わり方は見送ったのまま、理由を上と同じにする。`defer` は残す（決定 3）。`skipped_mvv` が無ければ今の MVV を書く |

`fix` を当てた後に修正担当が新しく人の判断を求めたときは、前の回答を外して保留を作り直す。人が「直す」と答えても、修正担当が直す途中で別の判断事項（直し方が承認の要る操作になる、など）を見つけ、`needs_user` で見送ることがある。この判断事項には、まだ人の回答が無い。`answered` を残したままだと `held` が偽のままで、`held_finding` の欠けにならず、単位がマージへ進む。そこで `apply_fix` が `answered` を履歴へ移す。行は見送りの種別の保留（`defer` は修正担当の値、`noted_redlines` は `fix` を当てた時の番号）になり、`held` が真になる。そのラウンドで止まれば新しい停止の `findings` に載り（回答の対象は `basis_of` が今の行から作る）、I1 の (a) で `answer` が回答を受け付ける。停止の要約には、履歴の前の回答と日付を添える（`_drop_answer` で外したときと同じ）。保留になるかは `mvv_decide.defer_holds(defer, noted=行が noted_redlines を持つか)` の 1 か所で決める。待つ番号に `fix` を当てた行は `noted_redlines` を持つので、修正担当が `filed`（範囲外として起票した）で見送っても保留になる種別に数え、同じく回答を外す。保留にならない種別（`not_applicable`、番号の無い行の `filed`）の見送りは、今と同じく見送ったで閉じ、回答は外さない。

`fix` を当てた行は、番号の有無と保護の種類によらず、判定役の確認で重要度を下げられず（`verify_decide._never_lowered`）、変えた行の外にあっても範囲外の後回しにならない（`leftover_decide.proceeds`）。どちらも行の `answered.answer` が `fix` であることを見る。`noted_redlines` を持つ行は #5185 の変更でも同じ扱いになるが、見送りの種別だけを根拠に持つ普通の指摘（番号も保護の種類も無い `needs_user` の見送り）は、この判定が無いと下げられるか後回しにされる。

`keep` を当てた行は、見送り済みの一覧（`skipped_entries`）に `skipped_mvv` によらず載る。回答は MVV が変わっても外さないので（`_unclassify`）、MVV の改訂の後も相手役は `answered_head` を受け取り、`same_as_answered` を書ける。

`carries_over` の判定（行が `answered` を持つときだけ呼ぶ。`reported` は今回の報告の番号から書き分けの集合への対応で、同じラウンドの報告を合わせたもの。`same` は同じラウンドの報告の `same_as_answered` の値の並び。「既知の番号」は根拠の `cases` の鍵）:

| 回答 | 条件 | 結果 |
| --- | --- | --- |
| どれでも | `reported` に既知の番号に無い番号がある | 偽（外す） |
| どれでも | `reported` に、書き分けが `code` 以外（`run`・`fix`・`unknown`）で、根拠の `cases` の同じ番号の集合に無い番号がある | 偽（外す。たとえば `run` だけを観測した C4 に `fix` の報告が来た。人の承認が要る操作が新しく分かったため） |
| `keep` | `same` に `False`（`is False`）が 1 つでもある | 偽（外す。相手役が対象の変化を明示した報告を、確かめ終えた結果より優先する） |
| `keep` | `head` が根拠の `head` か `checked`（行の `answered.checked_head`）と同じ | 真 |
| `keep` | `head` が違い、`same` のすべてが `True`（真偽値） | 真 |
| `keep` | ほか（`same` に無い・`False`・真偽値でない値が 1 つでもある、`head` が None） | 偽（外す） |
| `fix` | ほか | 真 |

既知の番号を `code` で出し直した報告は、承認が要る操作が増えていないので外さない。修正担当が `needs_user` で見送った `code` の行（品質の番号 C1 を持つ）に人が答えた後、相手役が C1 を `code` で出し直しても、回答は残る。C1 を `run` で出し直したときは、根拠の集合（`code` だけ）に無いので外す。

照合は集合への所属で決めるので、報告の到着順によらない。`run` と `code` の両方が報告された C4（根拠の集合は `run` と `code`）に答えた後、後のラウンドで C4 が `run` で再掲されても、どちらの順で報告されていても回答は残る。

`fix` の回答は、新しい番号が付いたときと、既知の番号の書き分けが変わったときだけ外す。理由は次のとおりである。

- 設計文書の「回答を当てた指摘の出し直し」の表では、`fix` の行も「回答の対象と違う」ときに戻すとしている
- しかし `fix` の行は見送り済みの一覧に載らない。相手役は `answered_head` を受け取らないので、`same_as_answered` を書けない
- head の違いでも外すと、修正担当がほかの指摘を直すたびに、`fix` の行が人の判断待ちへ戻る

そのため、`fix` の行で照らすのは保留の根拠（写しに無い番号と、番号ごとの書き分け）だけにする。決定 5 の `keep` の head の扱いは変えない。

引き継いだ `fix` の行への再掲は、修正担当へ渡す。`enter` は `_raised_again` で引き継ぐと決めた後に `_classify_by_mvv` を呼ぶので、`_classify` に `answered_fix=True` を渡す。`_classify` は今回の報告の番号を（`run`・`fix` でも）品質の番号の側に足し、行を `redline` に戻さない。引き継ぐと決まった報告は、既知の番号を同じ書き分けか `code` で出し直したものだけなので、ここで品質の側に置いても、人が答えていない操作を承認なしで進めることにはならない。

`same_as_answered` の読み取り: 相手役の報告の `same_as_answered` の値を、そのまま `same` に入れる。`carries_over` は、`True` と等しいもの（`is True`）だけを数える。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `apply_answers` | 回答の対象が今の行と違う | 回答の記録の後、当てる前に同じ行へ別の番号が重なった | `answers.same_grounds` | 既定値で続ける（当てない） | 回答の無い保留として `held_finding` の欠けになり、停止の要約に前の回答と日付を添える | 問い直して新しい停止に回答する |
| `apply_answers` | 回答の指摘の行が無い | 状態ファイルを作り直した | `self.rows.get` | 既定値で続ける（当てない） | 出力なし。まだ当てていない回答として残らない（`unapplied` が行の無い回答を返さない） | 記録のコメントから引き継いだ行に当て直すには問い直す |
| `_drop_answer` | — | 出し直しが回答の対象と違う | `carries_over` | 回答を外す | 停止の要約に前の回答と日付を添える（`_record_stop` が行の `history` の最後の `answered` から作る） | 問い直して回答する |

### ログと記録の出力

| 関数 | 出すもの | レベルまたは書き先 | 出さないもの |
| --- | --- | --- | --- |
| `_apply_answers` | `answer_applications` の 1 件・ラウンドの記録の `answers` | 状態ファイル | `actor` |
| `apply_answers` | 行の `answered`（`actor` を写さない） | 状態ファイル | `actor` |
| `fixer_answered` | 「人が直すと回答した。今のコードで直っていれば直したとして閉じる」の文 | 修正担当への指示 | 回答した人・日時 |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `apply_answers` | `FindingJournal.apply_fix`・`_classify` | `grep -n "def apply_fix\|def _classify" journal.py` | `apply_fix` は修正担当の結果の形を読むので使えない。`fix` の行を `code` の形にするのは #5185 の `_classify` の品質の番号の枝と同じ欄を書く |
| `_drop_answer` | `_unclassify`・`FindingJournal._revive` | 同上 | 履歴へ移す形は `_unclassify` にならう。`_revive` は位置と発生の値も置き換えるので、出し直しの処理の中で今と同じに呼ばれる分だけ使う |
| `carries_over` | `journal._skip_is_void` | 同上 | 使えない。見送りの MVV と書き分けを照らす別の規則 |
| `_apply_answers` | `drive._ingest_pending` | `grep -n "def _ingest_pending" drive.py` | 使えない。修正担当の結果ファイルを読む |
| `fixer_answered` | `criteria_decide.fixer_impact` | `grep -n "def fixer_" criteria_decide.py` | 並べて置く。`fixer_impact` の責務を変えない |
| `answer_shape` | `criteria_decide.mvv_shape` | `grep -n "def mvv_shape" criteria_decide.py` | 使えない。承認済みの MVV が無いと空を返す（`approved(mvv)` が None）。番号の無い `needs_user` の見送りへの `keep` は MVV が無くても記録できるので、MVV に依らない関数を並べて置く |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `apply_answers` | `fix` で `redline` の行が修正担当へ渡る形になり、`redline_case` を持たない。`keep` で見送った・理由に日付・`skipped_mvv` と `skipped_head` が書かれる | `major` 未満の行は `major` へ上がる。待つ番号の行に `keep`（`revision` 1）を当てて見送った後、`fix`（`revision` 2）を当てると、終わり方が未解決に戻り、`reason`・`skipped_mvv`・`skipped_head` を持たず、修正担当へ渡る（見送りの種別の行も同じ） | 根拠の違う回答は当てない |
| `carries_over` | 同じ head の `keep` は、報告に新しい番号が無ければ真。違う head で `same_as_answered` が `true` は真。`needs_user` で見送った `code` の行（C1）への回答は、C1 の `code` の再掲で真 | 同じラウンドの 2 つの報告の一方だけが `true` なら偽。`run` と `code` の C4 に答えた後の `run` の再掲は、最初の報告の順によらず真 | 写しに無い番号で偽。`run` だけの C4 への回答に C4 の `fix` の再掲で偽。C1 の `code` への回答に C1 の `run` の再掲で偽。`"true"`（文字列）で偽 |
| `enter`・`_classify` | `fix` を当てた `redline` の行に、同じ番号を `run`・`fix` で再掲すると、行は `redline` に戻らず修正担当へ渡る | — | 新しい番号の再掲では回答を外し、`redline` の行に戻る |
| `_never_lowered`・`proceeds` | 番号も保護の種類も無い `needs_user` の見送りに `fix` を当てた `major` の行で、どちらも真 | 回答を外した後は今の判定に戻る | — |
| `apply_fix` | `fix` を当てた行を修正担当が `needs_user` で見送ると、`answered` が `history` へ移り、行は見送りの種別の保留になる。その起動の停止の `findings` に載り、`answer` がその停止への回答を記録できる | 種別の無い・知らない値の見送りも同じ。待つ番号（C4）に `fix` を当てた行を `filed` で見送ったときも同じく `answered` が履歴へ移り、`held_finding` の欠けで止まる | 番号の無い行の `filed` と、`not_applicable` の見送りでは `answered` が残る |
| `_drop_answer` | `keep` を外すと `redline` の行が未解決へ戻り、`history` に前の回答 | 見送りの種別の行は見送った・`defer` が戻る | — |
| `_apply_answers` | ラウンドの記録に `answers` が載り、`answer_applications` が 1 件増える | 判定待ちの再開では記録済みの id だけを当てる | ラウンドを始める前に止まると適用の記録が無い |
| `_answered_diffs` | `answered_head` が 2 種類なら差分のファイルが 2 つで、git の起動は 2 回。マージ先を取り込んだ PR でも 2 回で、マージ先で変わったファイルが差分に入る | `answered_head` がラウンドの差分の起点と同じで、そのラウンドがマージ先を取り込み、承認の要る削除の処理がマージ先で変わったとき、`prep.diff` を使わず、その変更を含む差分を作る。同じ `answered_head` の行が 2 つでも 1 回。`answered_head` が今の head と同じなら差分を載せない | `answered_head` の付いた行が無ければ何も作らない。片方の `answered_head` のコミットが無いと、その head だけが失敗の集合に入り、もう片方の差分は作られる |
| `drop_unreadable` | 失敗の集合の head を持つ `keep` の行だけ回答が外れ、履歴に前の回答と「前の head を取得できなかった」 | 集合が空なら何もしない | — |
| `_prepare_round`（判定待ちからの再開） | 前の head が無くて回答を外したラウンドで、判定役の起動の前に中断し、判定待ちから再開すると、外した回答は外れたままで、その指摘は人の判断を待つ | — | — |
| `_full_request`（代役） | `answered_head` が 2 種類のラウンドで代役を起動しても、回答用の差分の git の起動は 2 回のまま（代役は `prep.answered` を使う） | — | — |
| `tree_diff` | 2 つのコミットの間の差分を 1 回の git で返す | `start` が `head` の祖先でない（rebase の後）ときも 2 つのツリーの違いを返す | 無いコミットで `GitError` |
| `mark_checked` | 違う head で `same_as_answered` が `true` の出し直しの後に `checked_head` がその head になる | `code` の行を誰も出し直さなかったときは進めない。相手役が結果を返しても `same_as_answered` を書かなかったときは進めない。回答を外した行は対象にしない | — |
| `carries_over`（明示の変化の報告） | — | `checked_head` と同じ head で、一方の報告が `same_as_answered: false` なら偽 | — |
| `_plan_of` | `_plan` と同じ計画を返す | 増えた `--gate-rejections` で呼んでも状態の `gate_rejections` を書かない。その後の `_plan` は `Start.REJECTED` を返す | — |
| `skipped_entries`・`_skipped_line` | `keep` の行に `answered_head`。未解決の待つ番号の行に初めて `keep` を当てた行も載る | `keep` でない見送りには無い。MVV が変わった後も `keep` の行は載る | `keep` で見送った行の本文が、相手役への指示の文字列に入らず、見送り済みの一覧のファイルにだけ入る |
| `carries_over`（新しい番号） | 番号の無い行に `keep` を当てた後、同じ head で C1 の `code` の報告が来たら偽（既知でない番号） | — | — |
| `answer_shape`・`review_prompt` | `answered_head` の付いた 1 件があれば、承認済みの MVV が無くても、指摘の JSON の形に `same_as_answered` が入り、出し直しの規則（変わった・確かめられないときは出し直す）の行が載る | 承認済みの MVV があるときは `mvv` の欄の後ろに続く | `answered_head` の付いた 1 件が無ければ、形にも指示にも載らない |

## 引き継ぎ（記録のコメント）

満たす決定: 決定 1 の代償、受け入れ条件 3、設計文書の「データ構造」の記録のコメントの段落

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `_listed_findings` | `report_decide.py` | 変更 | シグネチャは今のまま | `answered` を持つ行を、終わり方によらず載せる |
| `_open_item` | `report_decide.py` | 変更 | シグネチャは今のまま | `answered` を持つ行に、`outcome` と `answered`（`basis` と `checked_head` を含み `actor` を含まない）を足す |
| `Carried` | `prior_decide.py` | 変更 | 欄 `outcome: Optional[str] = None`・`answered: Optional[Mapping[str, Any]] = None` を足す | 戻す終わり方と回答 |
| `_recorded_one` | `prior_decide.py` | 変更 | シグネチャは今のまま | スレッドの無い指摘の隠しの欄から、`outcome`（`fin.OUTCOMES` の値だけ）と `answered`（`answers.valid_answered` が真のものだけ）を戻す |
| `_marks_of` | `prior_decide.py` | 変更 | シグネチャは今のまま | 返す値に `outcome` と `answered` を足す（読み方は `_recorded_one` と同じ）。スレッド付きの指摘では、`recorded` がこの値をスレッドの最初のコメントの id ごとに `marks` へ入れる |
| `carried` | `prior_decide.py` | 変更 | シグネチャは今のまま | 解決済みのスレッドは今と同じく飛ばす。ただし `marks` のそのスレッドの値が `answered` の `keep` を持てば、飛ばさずに 1 件戻す |
| `_finding_rows` | `report_decide.py` | 変更 | シグネチャは今のまま | `answered` を持つ行は、#5185 の `code` の理由の文の代わりに「人の回答（<received_at の日付>）で直す・残すと決めた」を根拠として添える |
| `valid_answered` | `answers.py` | 新設 | `(value: object) -> bool` | 隠しの欄の `answered` が、欄のそろった形（`basis` の 3 つの値を含み、`basis` の head が完全なコミット ID（`git.FULL_SHA` に合う）である）か。`checked_head` は無くてよく、あれば完全なコミット ID であること（形が違えば `checked_head` だけを捨て、回答の対象の head から読み直させる） |
| `FindingJournal.carry` | `journal.py` | 変更 | シグネチャは今のまま | 戻した行に `answered` と終わり方を戻す。`answered` を持たない見送った行は今と同じく戻さない |

- `_recorded_one`・`_marks_of`
  - 事後条件: `answered` の形が違えば、`answered` を None にし、`outcome` も戻さない。行は人の判断を待つ側に戻る（決定 5 の「今の指摘の値から作り直さない」）

回答を 1 件だけ戻す経路は、指摘にスレッドがあるかと、スレッドが解決済みかで決まる。どの経路でも、同じ指摘を 2 回戻さない。

| 指摘 | 戻す経路 | 戻すもの |
| --- | --- | --- |
| スレッドの無い指摘 | `recorded` の一覧（`_recorded_one`） | 本文・終わり方・`answered` |
| スレッド付きで、スレッドが未解決 | `carried`（`recorded` はこの指摘を一覧から除き、`_marks_of` の値を `marks` に入れる。`carried` が `**judged` で `Carried` へ重ねる） | スレッドの本文と、`marks` の終わり方・`answered` |
| スレッド付きで、スレッドが解決済み、`marks` に `keep` の `answered` がある | `carried`（今は飛ばす解決済みのスレッドのうち、この場合だけ戻す） | 上と同じ |
| スレッド付きで、スレッドが解決済み、ほか | 戻さない（今と同じ。`fix` を当てて直した指摘は戻す必要が無い） | — |
- `FindingJournal.carry`
  - 事後条件: `answered` の `answer` が `keep` なら終わり方は見送った・理由は回答の日付の文。`fix` なら #5185 の `code` の行の形

### ログと記録の出力

| 関数 | 出すもの | レベルまたは書き先 | 出さないもの |
| --- | --- | --- | --- |
| `_open_item` | `outcome`・`answered`（`answer_id`・`answer`・`received_at`・`round`・`basis`） | 記録のコメントの隠しの欄 | `actor`・回答の原文 |
| `_finding_rows` | `answered` を持つ行の根拠（人の回答と日付の文）。`fix` を当てて `noted_redlines` を持つ行にも、#5185 の「相手役が人の承認は要らないと判断した」理由の文を出さない | 記録のコメントの表 | `actor` |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `valid_answered` | `prior_decide._marks_of`・`criteria_decide.protect_of` | `grep -n "def _marks_of\|def protect_of" prior_decide.py criteria_decide.py` | 使えない。別の欄の形を確かめる。`answers` が欄の形を持つので並べる |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `_listed_findings`・`_open_item` | `keep` で見送った行が隠しの欄に `outcome` と `answered` つきで載る | `actor` が載らない | — |
| `_recorded_one`・`carry` | 別の `--state-dir` で同じ PR を打つと、`keep` の行が見送ったのまま戻る | — | `basis` の無い `answered` は戻さず、行は人の判断を待つ側 |
| `_marks_of`・`carried` | スレッド付きの指摘で、未解決のスレッドと解決済みのスレッドのどちらでも、`keep` の回答が 1 件だけ戻る | 解決済みで `answered` の無いスレッドは今と同じく戻さない | — |
| `_finding_rows` | `fix` を当てた行の根拠が人の回答と日付で、相手役の判断の文が出ない | `code` と判定された行は今と同じ理由の文 | — |
