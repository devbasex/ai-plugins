# #5181 の詳細設計: 単位のレビューで人の判断を待つ指摘に人が回答したら、打ち直しで回答どおりに先へ進む

[設計文書](./issue-5181-design.md) の構成要素を、ファイルと関数の粒度へ下ろした文書である。次のものはここに写さず、元の文書を指す。

| 指す先 | 中身 |
| --- | --- |
| 設計文書 | 決定の理由・不変条件（I1〜I5）・状態ファイルに足す 4 つの並びの欄・始めの区分の決め方の表・回答の当て方と出し直しの表 |
| [要求仕様](./issue-5181-requirements.md) | 受け入れ条件 |

この文書の変更は、[#5185 の詳細設計](./issue-5185-design-detail.md) の次の変更の上に足す。

- `redline_case`・`noted_redlines`・`skipped_head`
- `journal.enter` の `head` の引数
- `skipped_entries`
- `reviewing._skipped_line`

| 語 | 意味 |
| --- | --- |
| 回答 | 状態ファイルの `answers` の 1 件（回答の受領） |
| 効く回答 | 指摘ごとに、最新の保留の停止に対する回答のうち `revision` が最も大きいもの |
| まだ当てていない回答 | 効く回答のうち、`answer_applications` に無く、今の行の保留の根拠と本文の指紋が回答の対象と一致するもの |
| 停止 | 状態ファイルの `held_stops` の 1 件（保留の停止） |
| 開いた停止 | `--round-pool` の値ごとの最後の停止のうち、`pool_switches` の `closes` に無いもの |
| 回答の対象 | 設計文書の「回答の対象」の 3 つの値の組（`basis`）。`{"grounds", "text_sha256", "head"}` の形で持つ |
| 保留の根拠（`grounds`） | 待つ番号の並びと書き分け（`{"redlines": [...], "case": ...}`）、または見送りの種別（`{"defer": ...}`） |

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
│   ├── changes.py            レビューの入力の指紋
│   ├── journal.py            回答の適用・出し直しでの照合・行の欄
│   ├── finish_decide.py      保留の欠けの出し方（I3）・回答した指摘
│   ├── scope_decide.py       停止の再利用の値の作り方と照合
│   ├── rounds_decide.py      （変えない。下の注）
│   ├── criteria_decide.py    修正担当への添え書きの文
│   ├── fixer.py              修正担当への指示に添え書きを足す
│   ├── reviewing.py          見送り済みの一覧に answered_head を載せる
│   ├── report_decide.py      回答した行を記録のコメントへ載せる
│   └── prior_decide.py       記録のコメントから終わり方と回答を戻す
├── skills/cross-review/ SKILL.md, docs/02-fix-and-rotation.md, docs/03-rounds-and-tests.md
└── tests/domains/crossreview/ test_crossreview_answer.py *, ほか
docs/specifications/ ndf-implement-stage-review-units.md, cross-review-round-pools.md
```

依存の向き（輪は無い）:

- `cli` が `answers`・`drive`・`changes` を読む
- `drive` が `answers`・`journal`・`scope_decide`・`rounds_decide`・`changes` を読む
- `journal` が `answers`・`finish_decide` を読む。`answers` は `journal` を読まない
- `answers` は `finish_decide`・`leftover_decide`・`criteria_decide`・`records.mvv_decide` だけを読む。git・GitHub・状態ファイルのパスを読まず、状態ファイルの中身の辞書を受け取って返す

| パス | 種類 | 役割 1 文 | 依存する先 | クラスまたはモジュール | メソッドと最上位の関数 |
| --- | --- | --- | --- | --- | --- |
| `plugins/ndf/src/ndf/domains/crossreview/answers.py` | 新設 | 回答・停止・区分の切り替えを状態ファイルの中身へ追記し、効く回答・開いた停止・今の区分・保留の結果を返せるかを決める | `finish_decide`・`leftover_decide`・`criteria_decide`・`records.mvv_decide` | `Request`・`AnswerInvalid` | 新設: `parse_request`・`text_digest`・`basis_of`・`same_grounds`・`record`・`effective`・`unapplied`・`open_stop`・`current_pool`・`switch`・`stop_entry`・`add_stop`・`returnable`・`carries_over`・`command_hint` |
| `plugins/ndf/src/ndf/domains/crossreview/cli.py` | 変更 | `answer` を足し、`--stop-on-hold` で保留の欠けを出した結果に停止を記録してコマンドの形を添え、保留の結果を返す起動を出す | `answers`・`changes`・`drive` | モジュール | 新設: `cmd_answer`・`_record_stop`・`_emit_held`。変更: `_run_locked`・`_run_config`・`HANDLERS`・冒頭の使い方の表 |
| `plugins/ndf/src/ndf/domains/crossreview/cli_args.py` | 変更 | `answer` の引数 | 無し | モジュール | 変更: `_state_parsers`（`answer` を足す） |
| `plugins/ndf/src/ndf/domains/crossreview/settings.py` | 変更 | 起動の設定に `--stop-on-hold` を持たせる（設計文書の触るファイルの一覧に無く、詳細設計で足した。始めの区分の決定が要る） | 無し | `RunConfig` | 変更: `RunConfig`（欄 `stop_on_hold`） |
| `plugins/ndf/src/ndf/domains/crossreview/drive.py` | 変更 | 始めの区分を決め、保留の結果を返すかを決め、ラウンドの始めに回答を当て、停止に要る値を結果へ載せる | `answers`・`journal`・`scope_decide`・`rounds_decide`・`changes` | `Outcome`・`_Run` | 新設: `_held_start`・`_input_changed`・`_apply_answers`。変更: `Outcome`（欄 `held`・`hold_basis`）・`_Run`（欄 `applied`）・`_run_pool`・`_reusable`・`_drive_rounds`・`_round`・`_round_record`・`_summary` |
| `plugins/ndf/src/ndf/domains/crossreview/changes.py` | 変更 | 比較基点から head までの差分のバイト列の指紋を返す（設計文書の触るファイルの一覧に無く、詳細設計で足した。差分を作る処理をここに集めているため） | `adapters.git` | モジュール | 新設: `input_digest` |
| `plugins/ndf/src/ndf/domains/crossreview/journal.py` | 変更 | 回答を行へ当て、出し直しで回答を引き継ぐか外し、回答した行の値を要約へ渡し、見送り済みの一覧へ `answered_head` を足す | `answers`・`finish_decide` | `FindingJournal` | 新設: `FindingJournal.apply_answers`・`_drop_answer`。変更: `FindingJournal._raised_again`・`FindingJournal.enter`・`FindingJournal.carry`・`FindingJournal.findings`・`FindingJournal.skipped_entries`・`FindingJournal.apply_fix`・`_unclassify` |
| `plugins/ndf/src/ndf/domains/crossreview/finish_decide.py` | 変更 | 保留の欠けをどの停止の理由でも出し、回答した指摘を人の判断待ちに数えない | `records.mvv_decide` | `Finding` | 変更: `Finding`（欄 `answered`）・`_finish`・`_held_gaps`。名前を変える: `_held` → `held` |
| `plugins/ndf/src/ndf/domains/crossreview/scope_decide.py` | 変更 | 停止に残す再利用の値を作り、今の起動の値と照らす | 無し | モジュール | 新設: `reuse_basis`・`held_reusable` |
| `plugins/ndf/src/ndf/domains/crossreview/criteria_decide.py` | 変更 | 修正担当へ渡す `fix` の回答の行に添える文を返す（設計文書の触るファイルの一覧に無く、詳細設計で足した） | `review-criteria.json` | モジュール | 新設: `fixer_answered` |
| `plugins/ndf/src/ndf/domains/crossreview/fixer.py` | 変更 | 修正担当への指摘の行に、`fix` の回答の添え書きを足す（設計文書の触るファイルの一覧に無く、詳細設計で足した） | `criteria_decide` | モジュール | 変更: `_fix_prompt` |
| `plugins/ndf/src/ndf/domains/crossreview/reviewing.py` | 変更 | 見送り済みの 1 件に `answered_head` があれば載せる（設計文書の触るファイルの一覧に無く、詳細設計で足した） | `journal` | モジュール | 変更: `_skipped_line` |
| `plugins/ndf/src/ndf/domains/crossreview/report_decide.py` | 変更 | 回答した行を終わり方によらず隠しの欄へ載せ、終わり方と `answered` を残す | `answers` | モジュール | 変更: `_listed_findings`・`_open_item` |
| `plugins/ndf/src/ndf/domains/crossreview/prior_decide.py` | 変更 | 隠しの欄から終わり方と `answered` を戻す | `answers` | `Carried` | 変更: `Carried`（欄 `outcome`・`answered`）・`_recorded_one` |
| `plugins/ndf/contracts/data/review-criteria.json` | 変更 | `same_as_answered` の形・相手役への指示・修正担当への添え書きの文 | 無し | — | 変更: キー `mvv.shape`・`mvv.reviewer`。新設: キー `answer.fixer`・`answer.reviewer` |

`rounds_decide.py` は設計文書の触るファイルの一覧にあるが、詳細設計でコードを読んだ結果、変える関数は無かった。この設計では、最初に回すラウンドを今の区分で始められるかを、新設する `drive._held_start` が既存の `first_extend` と `next_slot` を呼んで決める。前の結果の再利用を止めるには、`drive._reusable` を変えて、`plan` へ渡す `reusable` を偽にすれば足りる。

## 回答の記録（`ndf cross-review answer`）

満たす決定: 決定 1、不変条件 I1・I2、受け入れ条件 2・3・5、設計文書の「入出力のコントラクト」

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `cmd_answer` | `cli.py` | 新設 | `(args: argparse.Namespace) -> int` | 標準入力の JSON を読み、状態のロックの中で対象を照らして回答を記録し、結果 JSON を出す |
| `parse_request` | `answers.py` | 新設 | `(raw: object) -> Request` | 標準入力の JSON の値を `Request` にする |
| `text_digest` | `answers.py` | 新設 | `(text: str) -> str` | 指摘の本文を正規化した全文（`leftover_decide.normalized`）の SHA-256 |
| `basis_of` | `answers.py` | 新設 | `(row: Mapping[str, Any], head: str) -> dict[str, Any]` | 行の今の値から回答の対象を作る |
| `same_grounds` | `answers.py` | 新設 | `(basis: Mapping[str, Any], row: Mapping[str, Any]) -> bool` | 回答の対象の保留の根拠と本文の指紋が、今の行と一致するか |
| `record` | `answers.py` | 新設 | `(data: dict[str, Any], req: Request, now: str) -> tuple[dict[str, Any], bool]` | I1・I2 を確かめて `answers` に 1 件足し、足した（または記録済みの）回答と、足したかを返す |
| `held` | `finish_decide.py` | 変更（`_held` から名前だけ変える） | `(f: Finding) -> bool` | 人の判断を待つ指摘か（`answers.record` が I1 に使うので公開する） |
| `_state_parsers` | `cli_args.py` | 変更 | シグネチャは今のまま | `_with_state(add("answer"))` を足す |

- `parse_request`
  - 事後条件:
    - `stop`・`finding`・`answer`・`actor`・`received_at` は空でない文字列
    - `answer` は `fix` か `keep`、`actor` は改行を含まない
    - `received_at` は ISO 8601（`datetime.fromisoformat` で読める）
    - `revision` は 1 以上の整数（省けば 1）
- `basis_of`
  - 事後条件: 行が `redline` を持てば、`grounds` は `{"redlines": redline_items, "case": redline_case か None}`。持たなければ `{"defer": 行の defer か None}`。`text_sha256` は `text_digest(row["text"])`、`head` は引数の値
- `record`
  - 事前条件: 呼び手が PR の状態のロックを持ち、対象のリポジトリと PR の番号を照らし終えている
  - 事後条件: 足したときは `answers` の末尾に設計文書の欄をそろえた 1 件がある。前の記録は書き換えない。`data` を変えるだけで、状態ファイルへ書くのは呼び手である
    - `basis` は、`stop` が停止の id なら停止の `findings` の写し
    - `stop` が `legacy` なら `basis_of(今の行, 最後のラウンドの head)`
- `cmd_answer`
  - 副作用: 状態ファイルを書く（`store.write_locked`）。ロックファイルを取って外す

### 処理の手順

`record` の判定（上の行を先に当て、当たったところで返す）:

| 条件 | 結果 |
| --- | --- |
| `finding` の行が無い | `AnswerInvalid`（指摘の id が無い） |
| 停止が 1 件以上あり、`stop` が最後の停止の id でない | `AnswerInvalid`（最新の保留の停止でない） |
| 停止が 0 件で、`stop` が `legacy` でない | `AnswerInvalid` |
| 停止の `findings` に `finding` が無い（`legacy` を除く） | `AnswerInvalid`（その停止で示していない） |
| 同じ `answer_id`（`<stop>#<finding>#<revision>`）の記録があり、`answer`・`actor`・`received_at` が同じ | 記録済みとして返す（足さない） |
| 同じ `answer_id` の記録があり、中身が違う | `AnswerInvalid` |
| 行の `answered` の回答が `fix` | `AnswerInvalid`（I1。`fix` を当てた後） |
| 行が `held` でなく、行の `answered` の回答が `keep` でもない | `AnswerInvalid`（I1） |
| `same_grounds(写し, 今の行)` が偽 | `AnswerInvalid`（質問の後に指摘が変わった） |
| ほか | `answers` に足す |

`held` の判定には、`FindingJournal(rows).findings()` のその行の `Finding` を使う（行から `Finding` を作る処理を 2 か所に持たない）。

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
| `record` | 開いた停止の指摘に `fix` を足す。同じ停止で 2 つの指摘に答えて 2 件 | 同じ打ち方の再送で増えない。`keep` で見送った行への `fix` を足す。停止が 0 件で `legacy` を足す | 無い id・最新でない停止・`fix` の後・普通の未解決・中身の違う再送・写しと今の行の不一致 |
| `cmd_answer` | 記録して `ok`、`items` に 1 件 | — | 状態ファイルが無い・`target_repo` の不一致で `precondition`。`actor` が結果に出ない |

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
| `stop_entry` | `answers.py` | 新設 | `(*, stop_id: str, round_pool: str, pool: str, head: str, base: str, input_sha: str, reuse_basis: Mapping[str, Any], rounds_after: int, findings: Sequence[tuple[str, Mapping[str, Any]]], result: Mapping[str, Any], at: str) -> dict[str, Any]` | 停止の 1 件を設計文書の欄で作る |
| `add_stop` | `answers.py` | 新設 | `(data: dict[str, Any], entry: Mapping[str, Any]) -> None` | `held_stops` の末尾に足す |
| `command_hint` | `answers.py` | 新設 | `(pr: int, stop_id: str, finding_ids: Sequence[str]) -> str` | 結果の `summary` に添える `answer` の打ち方の 1 文 |
| `input_digest` | `changes.py` | 新設 | `(g: git.Git, base: str, head: str) -> str` | `git diff --no-ext-diff --binary <base> <head>` の出力のバイト列の SHA-256 |
| `_record_stop` | `cli.py` | 新設 | `(session: Session, cfg: RunConfig, got: drive.Outcome, verdict: fin.Verdict) -> fin.Verdict` | 保留の欠けがあれば停止を状態ファイルへ追記し、`summary` に停止の id とコマンドの形を足した結果を返す |
| `_run_locked` | `cli.py` | 変更 | シグネチャは今のまま | `--stop-on-hold` の結果に `_record_stop` を当て、`got.held` があれば `_emit_held` で返す |
| `Outcome` | `drive.py` | 変更 | 欄 `held: Optional[dict[str, Any]] = None`・`hold_basis: Optional[dict[str, Any]] = None` を足す | 返した保留の結果と、停止に要る値（PR に届いた head・比較基点・再利用の値・ラウンドの件数・区分） |
| `_summary` | `drive.py` | 変更 | シグネチャは今のまま | `hold_basis` を作って `Outcome` に載せる |
| `reuse_basis` | `scope_decide.py` | 新設 | `(record: Mapping[str, Any], digest: str) -> dict[str, Any]` | ラウンドの記録から `_matches` が読む欄（`BASE`・`REVIEWERS`・`FILLED`・`FOCUS`・`UNIT`・`PR`・`MVV`・`MVV_CHECKED`）を写し、テストの設定のハッシュを足す |

- `_record_stop`
  - 事前条件: `verdict` は `fin.finish(..., stop_on_hold=True)` の結果。PR の状態のロックを持つ
  - 事後条件: 欠けの種類 `held_finding` が 1 件以上あれば、次の 3 つを行う。無ければ `verdict` をそのまま返す
    - `held_stops` に 1 件足して書く
    - 各 `held_finding` の欠けの `reason` と `summary` に停止の id を足す
    - `summary` に `command_hint` を足す
  - 副作用: 状態ファイルを書く（`store.write_locked`）。比較基点と head の差分を作る git を 1 回起動する
- `_summary`
  - 事後条件: `hold_basis` の値は次のとおり
    - head は PR に届いた最後のコミット（`run.sent`）
    - 比較基点は、その head と `--base` の merge-base（`_merge_base`）
    - 再利用の値は、最後のラウンドの記録から `scope_decide.reuse_basis` で作る
    - 区分は `_run_pool(run)`

停止の id は `stop-<held_stops の件数 + 1>` にする。状態ファイルの中で一意で、`answer_id` の先頭になる。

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
| `input_digest` | git が差分を作れない | 比較基点か head のオブジェクトが無い | `git.GitError` | 呼び出し元へ返す | `_record_stop` が受けて、停止を記録せずに結果へ注意を足す（指紋の無い停止は後で照らせないため） | 結果はそのまま返る。次の打ち直しは停止が無いものとして今の区分で数える |
| `_record_stop` | 状態ファイルを書けない | 保存先の不調 | `store.write_locked` の `OSError` | 既定値で続ける | 結果に注意「保留の停止を記録できなかった」を足し、`summary` の停止の id とコマンドの形を `legacy` の打ち方にする | 回答は `legacy` で記録できる |

### ログと記録の出力

| 関数 | 出すもの | レベルまたは書き先 | 出さないもの |
| --- | --- | --- | --- |
| `_record_stop` | 停止の id・`answer` の打ち方・指摘の id | 結果 JSON の `summary` と欠けの `reason` | 回答の値と `actor`（まだ無い） |
| `add_stop` | 停止の 1 件（返した結果 JSON を含む） | 状態ファイルの `held_stops` | — |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `input_digest` | `changes.review_diff`・`git.Git.diff_between` | `grep -n "def review_diff\|def diff_between\|def run_bytes" changes.py adapters/git.py` | 使えない。どちらも文字列で返し、テキストに直すと空白以外の差（改行の種類）を区別できない。`git.Git.run_bytes` を使う |
| `stop_entry`・`add_stop` | `store.list_of` | `grep -n "def list_of" store.py` | `list_of` を使って並びを読む |
| `command_hint` | 無し | `grep -rn "ndf cross-review" src/ndf/domains/crossreview/*.py` | 打ち方の文を作る関数は無い |
| `reuse_basis` | `scope_decide.reusable_record` | `grep -n "def reusable_record\|def _matches" scope_decide.py` | 照らす側は `_matches` を使う。写す側は新設する（`reusable_record` は収束のラウンドの head を求め、保留の停止には当たらない） |
| `_record_stop` | `cli._with_leftovers`・`cli._report` | `grep -n "def _with_leftovers\|def _report" cli.py` | 使えない。`_with_leftovers` は起票の結果を足し、`_report` は PR へ書く。同じく結果を受けて足した結果を返す形にならう |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `_finish` | 保留の指摘だけが残ると `incomplete` で `held_finding` | `mvv_unresolved`・`no_extension_round` の結果にも `held_finding` が入る。同じ指摘に `unresolved_finding` があっても別に入る | `_early` の結果には入らない |
| `held` | `keep` を当てた行は偽 | `fix` を当てて修正担当が見送った行も偽 | — |
| `_record_stop` | 停止を足し、`summary` に id と打ち方 | 保留の欠けが無ければ何も書かない | 差分を作れない・書けないときに注意 |
| `input_digest` | 空のコミットを足しても同じ値 | インデントだけの変更で違う値 | 無いコミットで `GitError` |

## 区分の切り替えと保留の結果の再利用

満たす決定: 決定 4、不変条件 I5、受け入れ条件 1・6・7

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `RunConfig` | `settings.py` | 変更 | 欄 `stop_on_hold: bool = False` を足す | 起動が `--stop-on-hold` かを駆動へ渡す |
| `_run_config` | `cli.py` | 変更 | シグネチャは今のまま | `stop_on_hold=args.stop_on_hold` を渡す |
| `effective` | `answers.py` | 新設 | `(data: Mapping[str, Any]) -> dict[str, dict[str, Any]]` | 指摘の id から効く回答 |
| `unapplied` | `answers.py` | 新設 | `(data: Mapping[str, Any], rows: Mapping[str, Mapping[str, Any]]) -> list[dict[str, Any]]` | まだ当てていない回答（効く回答のうち、適用の記録が無く、`same_grounds` が真のもの） |
| `open_stop` | `answers.py` | 新設 | `(data: Mapping[str, Any], round_pool: str) -> Optional[dict[str, Any]]` | `round_pool` の開いた停止 |
| `current_pool` | `answers.py` | 新設 | `(data: Mapping[str, Any], round_pool: str) -> str` | `round_pool` の最後の切り替え先の区分（無ければ `round_pool`） |
| `switch` | `answers.py` | 新設 | `(data: dict[str, Any], round_pool: str, reason: str, closes: str, at: str) -> str` | `pool_switches` に 1 件足し、新しい区分の名前を返す |
| `returnable` | `answers.py` | 新設 | `(stop: Mapping[str, Any], *, rounds: int, reuse_ok: bool, still_held: Callable[[str], bool]) -> bool` | 設計文書の「保留の結果を返す条件」をすべて満たすか |
| `held_reusable` | `scope_decide.py` | 新設 | `(stored: Mapping[str, Any], basis: Basis, digest: str) -> bool` | 停止の `reuse_basis` が今の起動の値に `_matches` で合い、テストの設定のハッシュが同じか |
| `_held_start` | `drive.py` | 新設 | `(run: _Run) -> Optional[Outcome]` | 始めの区分を決め（必要なら切り替え）、保留の結果を返すなら `Outcome` を返す |
| `_input_changed` | `drive.py` | 新設 | `(run: _Run, stop: Mapping[str, Any]) -> bool` | 今の比較基点と head が停止のものと違い、差分の指紋も違うか |
| `_run_pool` | `drive.py` | 変更 | シグネチャは今のまま | 判定待ちのラウンドが無ければ `answers.current_pool(data, cfg.round_pool)` を返す |
| `_reusable` | `drive.py` | 変更 | シグネチャは今のまま | まだ当てていない回答があれば偽 |
| `_drive_rounds` | `drive.py` | 変更 | シグネチャは今のまま | `carry.restate` の後、`_plan` の前に `_held_start` を呼び、`Outcome` が返れば返す |
| `_emit_held` | `cli.py` | 新設 | `(got: drive.Outcome) -> int` | 停止の `result` をそのまま結果 JSON にして出す（`summary` に「前の保留の結果を返した」を足す） |

- `switch`
  - 事後条件: 新しい区分の名前は `<round_pool>.h<その round_pool の切り替えの件数 + 1>`（`round_pool` が空なら `h<番号>`）。`reason` は `answers`・`input`・`exhausted` のどれか。同じ起動の `run.pool` を新しい区分に置き直すのは呼び手（`_held_start`）
- `_held_start`
  - 事後条件: 切り替えたときは状態ファイルを書いてから戻る（後で止まっても切り替えが残り、同じ `--round-pool` の次の起動が引き継ぐ）。`run.pool` と `run.plan` を今の区分のものにする
  - 副作用: 入力の比べ方で比較基点と head の組が違うときだけ、差分を作る git を 1 回起動する
- `_emit_held`
  - 事後条件: 記録のコメントも PR のスレッドも書き直さない（前の結果を返す今の `reused` と同じ扱い）

### 処理の手順

`_held_start` の判定（`P` は `cfg.round_pool`。上の行を先に当てる。表は設計文書の「始めの区分の決め方」を関数の値で書き直したもの）:

| 条件 | 結果 |
| --- | --- |
| 判定待ちのラウンドがある（`_pending_record` が値を返す） | 何もしない（`_run_pool` が記録の区分を返す） |
| `cfg.stop_on_hold`、`open_stop(P)` があり、`unapplied` が空でない | `switch(P, "answers", 停止の id)` |
| `cfg.stop_on_hold`、`open_stop(P)` があり、`_input_changed` が真 | `switch(P, "input", 停止の id)` |
| `cfg.stop_on_hold`、`open_stop(P)` があり、`returnable` が真 | 停止の `result` を載せた `Outcome`（`held`）を返す。相手役も修正担当も起動しない |
| `cfg.stop_on_hold`、`open_stop(P)` があり、ほか | 何もしない（今の区分で数える） |
| `unapplied` が空でなく、今の区分で作った計画で `rd.next_slot(plan, in_pool, n, rd.first_extend(plan, last))` が None | `switch(P, "exhausted", 開いた停止の id か "")` |
| ほか | 何もしない |

`returnable` に渡す値:

- `rounds`: 今のラウンドの記録の件数
- `reuse_ok`: `scope_decide.held_reusable(stop["reuse_basis"], _basis(run, head, run.cfg.may_fill), drive_tests.test_settings(run))`
- `still_held`: 指摘の id を受けて、`fin.held` で今の行を見る関数

`_input_changed` の比べ方: `run.sent` と `_merge_base(run, run.sent)` の組を、停止の `head`・`base` と比べる。同じなら偽（差分を作らない）。違えば `changes.input_digest` を停止の `input` と比べる。

- 繰り返しの終わる条件: 1 回の起動で切り替えるのは多くて 1 回。切り替えた後は判定をやり直さない
- 計算量の注意: 停止と切り替えの並びは打ち直しの回数だけ伸びる。どの関数も並びを 1 回なめるだけ

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_input_changed` | 差分を作れない | 停止の比較基点か head のオブジェクトが無い（rebase の後の gc など） | `git.GitError` | 既定値で続ける（変わったとみなす） | 注意「保留の停止の入力を照らせないので、レビューし直す」を足す | 区分を切り替えてレビューし直す。打ち直しは同じに働く |
| `_held_start` | 停止の `result` が辞書でない | 手で書き換えた状態ファイル | `returnable` の前の型の確かめ | 既定値で続ける（返さずに今の区分で数える） | 出力なし | ラウンドを回す |
| `_held_start` | 切り替えの後に状態ファイルを書けない | 保存先の不調 | `_save` の `OSError` | 止める（今の `_save` の扱いのまま） | 今の扱いと同じ | 書く前の状態のままなので、打ち直せば同じ判定をやり直す |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `effective`・`unapplied` | `journal.FindingJournal.pending` | `grep -n "def pending\|def handable" journal.py` | 使えない。修正担当へ渡す行を返す。回答の並びを読む関数は無い |
| `open_stop`・`current_pool`・`switch` | `rounds_decide.pool_of`・`rounds_decide.in_pool` | `grep -n "def pool_of\|def in_pool" rounds_decide.py` | 使えない。ラウンドの記録の区分を読む。切り替えの並びは別の並びなので並べて置く |
| `returnable` | `rounds_decide.plan` の `reusable` の扱い | `grep -n "reusable" rounds_decide.py drive.py` | 使えない。収束で終わったラウンドを返す判定で、保留の停止の結果には当たらない |
| `held_reusable` | `scope_decide.reusable_record` | `grep -n "def reusable_record" scope_decide.py` | 使えない（head と収束を求める）。中で `_matches` を使う |
| `_held_start` | `drive._plan`・`drive._next_slot` | `grep -n "def _plan\|def _next_slot" drive.py` | 使う。今の区分で計画を作って最初のラウンドを始められるかを見るのに、この 2 つを呼ぶ |
| `_input_changed` | `drive._merge_base`・`changes.input_digest` | `grep -n "def _merge_base" drive.py` | 使う |
| `_emit_held` | `cli._emit_verdict` | `grep -n "def _emit_verdict" cli.py` | 使う。停止の `result` を `fin.Verdict` に戻して渡す |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `effective` | 同じ停止の同じ指摘の `revision` 2 が効く | 前の停止への回答は効かない | — |
| `unapplied` | 適用の記録の無い効く回答を返す | 今の行と根拠が違う回答は返さない | — |
| `open_stop`・`current_pool` | 切り替えで閉じた停止は開いていない。2 回目の切り替えで `.h2` | `round_pool` が空のとき `h1`。別の `round_pool` の記録は見ない | — |
| `returnable` | 3 つの条件がそろえば真 | ラウンドの件数が違う・指摘が閉じた・再利用の値が違うと偽 | — |
| `_held_start` | 設計文書のテスト設計の I5 の行（回答あり・入力の変化・空のコミット・インデント・返さない条件・判定待ち・延長ラウンドだけが尽きた掛け直し・`--stop-on-hold` でない起動） | `round_pool` が変わった起動は前の切り替えを引き継がない | 差分を作れないときに切り替えて注意 |

## 回答の適用と出し直し

満たす決定: 決定 2、決定 3、決定 5、不変条件 I2・I4、受け入れ条件 2・3・5

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `FindingJournal.apply_answers` | `journal.py` | 新設 | `(self, answers: Sequence[Mapping[str, Any]], round_no: int) -> list[str]` | 回答を行へ当て、当てた回答の id を返す |
| `_drop_answer` | `journal.py` | 新設 | `(row: dict[str, Any], added: Sequence[str]) -> None` | 行の `answered` を履歴へ移し、行を人の判断を待つ側へ戻す |
| `_unclassify` | `journal.py` | 変更 | シグネチャは今のまま | 履歴へ写す欄に `answered` を足す（外す欄には足さない。MVV が変わっても回答は外さない） |
| `FindingJournal._raised_again` | `journal.py` | 変更 | シグネチャは #5185 の形のまま | 行が `answered` を持てば、`answers.carries_over` で引き継ぐかを決め、引き継がなければ `_drop_answer` を呼ぶ |
| `FindingJournal.enter` | `journal.py` | 変更 | シグネチャは #5185 の形のまま | 同じラウンドで同じ行に重なったすべての報告を `carries_over` に渡す（1 件でも偽なら外す） |
| `FindingJournal.skipped_entries` | `journal.py` | 変更 | シグネチャは #5185 の形のまま | `keep` を当てた行に `answered_head`（`answered.basis.head`）を足す |
| `FindingJournal.apply_fix` | `journal.py` | 変更 | シグネチャは #5185 の形のまま | `keep` を当てた行への修正担当の結果は、終わり方を変えずに理由だけを残す（`redline` の行と同じ扱い） |
| `carries_over` | `answers.py` | 新設 | `(basis: Mapping[str, Any], answer: str, reported: Sequence[str], head: Optional[str], same: Sequence[object]) -> bool` | 出し直しで前の回答を引き継ぐか（下の表） |
| `_apply_answers` | `drive.py` | 新設 | `(run: _Run, round_no: int) -> None` | ラウンドの始めに当てる回答を決めて `apply_answers` を呼び、`run.applied` と `answer_applications` に残す |
| `_round` | `drive.py` | 変更 | シグネチャは今のまま | `_prepare_round` の前に `_apply_answers` を呼ぶ |
| `_round_record` | `drive.py` | 変更 | シグネチャは今のまま | `run.applied` が空でなければ、ラウンドの記録に `answers`（当てた回答の id の並び）を書く |
| `_Run` | `drive.py` | 変更 | 欄 `applied: list[str]` を足す | この起動のラウンドで当てた回答の id |
| `fixer_answered` | `criteria_decide.py` | 新設 | `(row: Mapping[str, Any]) -> str` | 行に `fix` の回答があれば、修正担当への行の末尾に添える文（`answer.fixer`）。無ければ空文字列 |
| `_fix_prompt` | `fixer.py` | 変更 | シグネチャは今のまま | 指摘の行の末尾に `fixer_answered(f)` を足す |
| `_skipped_line` | `reviewing.py` | 変更 | シグネチャは #5185 の形のまま | `answered_head` があれば、`answer.reviewer` の文とその head を載せる |

- `FindingJournal.apply_answers`
  - 事前条件: `answers` は `answers.unapplied` の結果か、判定待ちのラウンドの記録の `answers` の id で引いた回答
  - 事後条件: 当てた行は下の表のとおりで、`answered` に `{"answer_id", "answer", "received_at", "round", "basis"}` を持つ。`same_grounds` が偽の回答は当てず、id を返さない
- `_drop_answer`
  - 事後条件: 行の `history` の末尾に `{"answered": 前の値}` があり、行は `answered` を持たない。ほかの欄は根拠で決まる
    - 根拠が待つ番号: 行は `redline: true`。`redline_items` は根拠の番号と `added`（今回の番号）。終わり方は未解決で、`noted_redlines` を持たない
    - 根拠が見送りの種別: 終わり方は見送った。`defer` は根拠の値
- `_apply_answers`
  - 事後条件: 判定待ちのラウンドの再開では、その記録の `answers` の id の回答だけを当てる。ほかでは `answers.unapplied` を当てる。当てた回答ごとに `answer_applications` を 1 件足す（`round`・`pool` は今のラウンドと区分）
  - 状態ファイルは、ラウンドの記録と一緒に `_save` が書く。ラウンドを始める前に止まれば何も残らず、次の起動で当て直す

### 処理の手順

`apply_answers` が行に起こすこと（設計文書の「回答の当て方」を行の欄で書いたもの）:

| 回答 | 根拠 | 行の変化 |
| --- | --- | --- |
| `fix` | 待つ番号 | `redline`・`redline_items`・`mvv` を外し、`noted_redlines` に根拠の番号を置き、`major` 以上に固定する（#5185 の `code` の行と同じ形。修正担当へ渡り、判定役で下げられず、範囲外の後回しにならない） |
| `fix` | 見送りの種別 | 終わり方を未解決にし、`defer`・`skipped_mvv`・`skipped_head` を外し、`major` 以上に固定する |
| `keep` | 待つ番号 | 終わり方を見送ったにし、理由を「人の回答（<received_at の日付>）を根拠に見送った」にする（修正担当の理由があれば後ろに添える）。`redline`・`redline_items` は残す（決定 3。MVV 判定の記録は今と同じく `redline` の行になる） |
| `keep` | 見送りの種別 | 終わり方は見送ったのまま、理由を上と同じにする。`defer` は残す（決定 3） |

`carries_over` の判定（行が `answered` を持つときだけ呼ぶ。`reported` は今回の報告の待つ番号と品質の番号、`same` は同じラウンドの報告の `same_as_answered` の値の並び）:

| 回答 | 条件 | 結果 |
| --- | --- | --- |
| どれでも | `reported` に根拠の `redlines` に無い番号がある | 偽（外す） |
| `keep` | `head` が根拠の `head` と同じ | 真 |
| `keep` | `head` が違い、`same` のすべてが `True`（真偽値） | 真 |
| `keep` | ほか（`same` に無い・`False`・真偽値でない値が 1 つでもある、`head` が None） | 偽（外す） |
| `fix` | ほか | 真 |

`fix` の回答は、新しい番号が付いたときだけ外す。理由は次のとおりである。

- 設計文書の「回答を当てた指摘の出し直し」の表では、`fix` の行も「回答の対象と違う」ときに戻すとしている
- しかし `fix` の行は見送り済みの一覧に載らない。相手役は `answered_head` を受け取らないので、`same_as_answered` を書けない
- head の違いでも外すと、修正担当がほかの指摘を直すたびに、`fix` の行が人の判断待ちへ戻る

そのため、`fix` の行で照らすのは保留の根拠（写しに無い番号）だけにする。決定 5 の `keep` の head の扱いは変えない。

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

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `apply_answers` | `fix` で `redline` の行が修正担当へ渡る形になる。`keep` で見送った・理由に日付 | `major` 未満の行は `major` へ上がる | 根拠の違う回答は当てない |
| `carries_over` | 同じ head の `keep` は真。違う head で `same_as_answered` が `true` は真 | 同じラウンドの 2 つの報告の一方だけが `true` なら偽 | 写しに無い番号で偽。`"true"`（文字列）で偽 |
| `_drop_answer` | `keep` を外すと `redline` の行が未解決へ戻り、`history` に前の回答 | 見送りの種別の行は見送った・`defer` が戻る | — |
| `_apply_answers` | ラウンドの記録に `answers` が載り、`answer_applications` が 1 件増える | 判定待ちの再開では記録済みの id だけを当てる | ラウンドを始める前に止まると適用の記録が無い |
| `skipped_entries` | `keep` の行に `answered_head` | `keep` でない見送りには無い | — |

## 引き継ぎ（記録のコメント）

満たす決定: 決定 1 の代償、受け入れ条件 3、設計文書の「データ構造」の記録のコメントの段落

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `_listed_findings` | `report_decide.py` | 変更 | シグネチャは今のまま | `answered` を持つ行を、終わり方によらず載せる |
| `_open_item` | `report_decide.py` | 変更 | シグネチャは今のまま | `answered` を持つ行に、`outcome` と `answered`（`basis` を含み `actor` を含まない）を足す |
| `Carried` | `prior_decide.py` | 変更 | 欄 `outcome: Optional[str] = None`・`answered: Optional[Mapping[str, Any]] = None` を足す | 戻す終わり方と回答 |
| `_recorded_one` | `prior_decide.py` | 変更 | シグネチャは今のまま | 隠しの欄の `outcome`（`fin.OUTCOMES` の値だけ）と `answered`（`answers.valid_answered` が真のものだけ）を戻す |
| `valid_answered` | `answers.py` | 新設 | `(value: object) -> bool` | 隠しの欄の `answered` が、欄のそろった形（`basis` の 3 つの値を含む）か |
| `FindingJournal.carry` | `journal.py` | 変更 | シグネチャは今のまま | 戻した行に `answered` と終わり方を戻す。`answered` を持たない見送った行は今と同じく戻さない |

- `_recorded_one`
  - 事後条件: `answered` の形が違えば、`answered` を None にし、`outcome` も戻さない。行は人の判断を待つ側に戻る（決定 5 の「今の指摘の値から作り直さない」）
- `FindingJournal.carry`
  - 事後条件: `answered` の `answer` が `keep` なら終わり方は見送った・理由は回答の日付の文。`fix` なら #5185 の `code` の行の形

### ログと記録の出力

| 関数 | 出すもの | レベルまたは書き先 | 出さないもの |
| --- | --- | --- | --- |
| `_open_item` | `outcome`・`answered`（`answer_id`・`answer`・`received_at`・`round`・`basis`） | 記録のコメントの隠しの欄 | `actor`・回答の原文 |
| `_finding_rows` | `keep` の行の理由（回答の日付の文） | 記録のコメントの表 | `actor` |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `valid_answered` | `prior_decide._marks_of`・`criteria_decide.protect_of` | `grep -n "def _marks_of\|def protect_of" prior_decide.py criteria_decide.py` | 使えない。別の欄の形を確かめる。`answers` が欄の形を持つので並べる |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `_listed_findings`・`_open_item` | `keep` で見送った行が隠しの欄に `outcome` と `answered` つきで載る | `actor` が載らない | — |
| `_recorded_one`・`carry` | 別の `--state-dir` で同じ PR を打つと、`keep` の行が見送ったのまま戻る | — | `basis` の無い `answered` は戻さず、行は人の判断を待つ側 |
