# cross-review の修正担当: 承認済みの設計の範囲で直し、静的解析を通した HEAD で終えるための詳細設計（#5304）

元の設計書: [issue-5304-design.md](./issue-5304-design.md)。この文書は、設計書の構成要素と構造を、ファイルと関数の粒度へ下ろす。決定の中身と理由は設計書にあり、ここでは番号で指す。詳細設計で新しく決めたことには理由を添える。パスの起点は `plugins/ndf/src/ndf/`。

この設計で新設する関数は 20 個を超え、シグネチャを変える既存の関数もあるので、設計書に畳まず別ファイルに書く。

## モジュールマップ

```text
domains/crossreview/
  fix_brief.py *        修正の入力を組む（探索と、純粋な行の組み立て）
  round_lint.py *       ラウンドの静的解析（実行・判定・記録・合格の記録）
  fixer.py              修正担当の指示・上限・会話の記録の書き込み
  reviewing.py          相手役への指示
  cli.py / cli_args.py  引数・brief・hold
  settings.py           threat_scope の読み込み
  criteria_decide.py    文の本文の取得・threat_scope の検証
  drive.py / drive_tests.py / round_tests.py   ラウンドの流れと、テスト・静的解析の共有ループ
  rounds_decide.py / scope_decide.py / finish_decide.py   終わり方・再開・前回の結果
  journal.py / report_decide.py                     設計の不足の取り込みと報告
  store.py / resume_decide.py                       会話の記録の読み書き
domains/records/mvv_decide.py     見送りの区分
core/route/lint.py（既存。呼ばれるだけ）
progress/gate/checks.py・asking.py・adapters/github.py   承認ゲート
core/route/launch_scripts.py・progress/units_invoke.py・progress/invoke.py   工程のプランの起動
core/worker.py ・ contracts/worker/kinds.json   worker の作業 review-fix
```

依存の向き: `fix_brief` と `round_lint` は、`criteria_decide`・`round_tests`・`core/route/lint.py`・`core/issue_docs.py` へ向かう。この 2 つは、`crossreview` の上位（`drive`・`cli`）から呼ばれる。逆向きの依存は作らない。`round_tests` は `round_lint` を知らず、静的解析は呼び出しの関数（`LintStep`）として受け取る。循環は無い。

分け方の理由: 修正の入力は修正担当と worker の両方から呼ぶので、`fixer.py` に置かず新しいファイルにする（決定 1）。静的解析は `round_tests.py`（404 行）に足すと、テストの選び方と静的解析の実行が 1 つのファイルに混ざるので、別ファイルにする（決定 9）。`hold` の本体は新しいファイルを作らず、指摘の行を持つ `FindingJournal` の 1 メソッドにする（指摘の行を書き換える責務が 1 か所に残る）。

| パス | 種類 | 役割 1 文 | 依存する先 | クラスまたはモジュール | メソッドと最上位の関数 |
| --- | --- | --- | --- | --- | --- |
| `domains/crossreview/fix_brief.py` | 新設 | 修正の入力の行を組み、設計文書を探す | `criteria_decide`・`core/issue_docs` | `fix_brief` | `Docs`・`BriefInput`・`BriefInvalid`・`find_docs`・`scope_lines`・`threat_lines`・`fixer_lines`・`reviewer_lines`・`inputs_hash` |
| `domains/crossreview/round_lint.py` | 新設 | 設定の静的解析を実行し、結果を判定して記録する | `round_tests`・`core/route/lint`・`testing/scoped` | `round_lint` | `Approved`・`Budget`・`LintNotRun`・`approved`・`settings_digest`・`run_once`・`judge`・`as_executed`・`record_of`・`write_pass` |
| `domains/crossreview/fixer.py` | 変更 | 指示に修正の入力を入れ、上限を修正の工程の値にし、会話の記録を書く | `fix_brief`・`resume_decide` | `fixer` | `_fix_prompt`・`_fixer_launch`・`_launch_fixer`・`_defer_shape`（新設）・`_remember`（新設）・`run_fixer` |
| `domains/crossreview/reviewing.py` | 変更 | 相手役の指示へ PR の範囲と脅威の範囲を入れる | `fix_brief` | `reviewing` | `review_prompt` |
| `domains/crossreview/criteria_decide.py` | 変更 | 文の本文を表から返し、`threat_scope` を検証する | — | `criteria_decide` | `fixer_scope`・`reviewer_scope`・`design_gap_howto`・`threat_scope_of`（すべて新設） |
| `domains/crossreview/settings.py` | 変更 | `threat_scope` を信頼できる置き方のときだけ読む | `criteria_decide` | `settings` | `read_settings`・`ReviewSettings`・`RunConfig` の欄 |
| `domains/crossreview/cli_args.py` | 変更 | `run` へ引数を足し、`brief`・`hold` の引数を定義する | — | `cli_args` | `_run_parser`・`_brief_parser`（新設）・`_hold_parser`（新設） |
| `domains/crossreview/cli.py` | 変更 | `brief`・`hold` を実行し、`run` の設定へ修正の入力を詰める | `fix_brief`・`journal` | `cli` | `_brief_input`・`cmd_brief`・`cmd_hold`（すべて新設）・`_run_config` |
| `domains/crossreview/round_tests.py` | 変更 | テストの共有ループに静的解析の呼び出しを足す | — | `round_tests` | `run_round_tests`・`Executed`・`approved_test`（新設） |
| `domains/crossreview/drive_tests.py` | 変更 | 静的解析をテストと同じラウンドで実行して直させる | `round_lint` | `drive_tests` | `lint_settings`・`ensure_lint`・`lint_recorded`（すべて新設）・`_round_tests`・`_fix_tests`・`after_tests` |
| `domains/crossreview/drive.py` | 変更 | 起動時に会話の記録を読み、前回の結果と静的解析の再開を判定する | `drive_tests` | `drive` | `_start`・`_reusable`・`_lint_resume`（新設）・`_drive_rounds` |
| `domains/crossreview/rounds_decide.py` | 変更 | 静的解析の結果を終わり方と再開の判定へ入れる | — | `rounds_decide` | `ending`・`lint_resume`（新設） |
| `domains/crossreview/scope_decide.py` | 変更 | 前回の結果を返す条件へ入力の照合を足す | — | `scope_decide` | `reusable_record` |
| `domains/crossreview/finish_decide.py` | 変更 | 終わり方 `lint_failed` を足す | — | `finish_decide` | `FINALS`・`_finish` |
| `domains/crossreview/journal.py` | 変更 | `design_gap` を取り込み、例外を人に問う区分へ置き換え、`hold` を行う | `mvv_decide` | `FindingJournal` | `apply_fix`・`hold`（新設）・`_design_exception`（新設） |
| `domains/crossreview/report_decide.py` | 変更 | `outputs.design_gaps`・`outputs.lint` を作り、公開する欄を絞る | — | `report_decide` | `design_gap_key`・`design_gaps_of`（新設）・`result_outputs`・`_left_label` |
| `domains/crossreview/store.py` | 変更 | 状態ファイルの `fixer_session` を読み書きできる形にする | — | `store` | 欄の定数 `FIXER_SESSION` |
| `domains/crossreview/resume_decide.py` | 変更 | 会話の記録の読み込みと、新しい会話の理由を足す | — | `resume_decide` | `choose`・`previous_of`・`record_of`（新設） |
| `domains/records/mvv_decide.py` | 変更 | 見送りの区分 `design_gap` を決めた区分に入れる | — | `mvv_decide` | `DEFER_DESIGN_GAP`・`DEFER_HUMAN`・`DEFERS`・`_SETTLED_DEFERS`・`review_entry` |
| `progress/gate/checks.py` | 変更 | 出所 `design_gap` の保留が 1 件でもあれば、リリース承認ゲートを MVV 判定で省かない | — | `checks` | `check_design_gap_holds`（新設）・`MvvFacts` の欄 |
| `progress/gate/asking.py`・`adapters/github.py` | 変更 | 承認資料に「開いている設計の不足」の欄を足す | — | `asking`・`GitHub` | `design_gap_lines`・`GitHub.titled_issues`（どちらも新設） |
| `core/route/launch_scripts.py`・`progress/units_invoke.py`・`progress/invoke.py` | 変更 | 既定のレビューの起動へ `--issue` と `--lint-log-dir` を足す | — | `launch_scripts`・`units_invoke`・`invoke` | `review_command`・`_review_command` |
| `core/worker.py`・`contracts/worker/kinds.json` | 変更 | 作業 `review-fix` を足す | — | `worker` | `KIND_RULES`・`kinds.json` の行 |
| 契約・設定・手順書・用語集 | 変更 | 値と文の本文を 1 か所に置く | — | — | 下の「契約・設定・手順書」の節 |

## 修正の入力（`fix_brief.py`）

満たす決定: 決定 1・2・3・5・11、受け入れ条件 1〜3・5・6・19・22、不変条件 I1

分け方の理由: 設計書は `fix_brief` を「純粋な関数」とする（決定 1）。探索（作業場所の `issues/` を読む）と行の組み立ては、同じファイルに置く。ただし不変条件 I1 が指すのは、行を組む `fixer_lines` と `reviewer_lines` である。この 2 つは、入力の値だけで決まる純粋な関数にする。探索の `find_docs` だけがファイルを読む。探索を `cli.py` に置くと `run` と `brief` で同じ処理が 2 か所に分かれ、`cli.py`（949 行）も大きくなる。設計書の「純粋な関数」の語は、行の組み立てに限る。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `Docs` | `fix_brief.py` | 新設 | `class Docs(NamedTuple): requirements: tuple[str, ...]; designs: tuple[str, ...]` | 見つかった要求仕様書と設計書の、作業場所からの相対パス（`/` 区切り） |
| `BriefInput` | `fix_brief.py` | 新設 | `class BriefInput(NamedTuple): docs: Docs = Docs((), ()); scope: str = ""; threat: str = ""; design_pr: bool = False` | 修正の入力の値 |
| `find_docs` | `fix_brief.py` | 新設 | `find_docs(worktree: Path, issues: Sequence[int], design_docs: Sequence[str]) -> Docs` | `--issue` の番号の文書と `--design-doc` のパスを集める |
| `scope_lines` | `fix_brief.py` | 新設 | `scope_lines(scope: str) -> list[str]` | 見出し「この PR の範囲」と本文。空なら空の並び |
| `threat_lines` | `fix_brief.py` | 新設 | `threat_lines(threat: str) -> list[str]` | 見出し「脅威の範囲」と本文。空なら空の並び |
| `fixer_lines` | `fix_brief.py` | 新設 | `fixer_lines(inp: BriefInput) -> list[str]` | 修正担当と worker へ渡す行の全体を、決まった順で返す |
| `reviewer_lines` | `fix_brief.py` | 新設 | `reviewer_lines(scope: str, threat: str) -> list[str]` | 相手役へ渡す範囲・脅威の行と、範囲を重くしない 1 文 |
| `inputs_hash` | `fix_brief.py` | 新設 | `inputs_hash(inp: BriefInput) -> dict[str, str]` | `scope`・`threat`・`design_docs` の sha256（前回の結果を返す条件。決定 12） |
| `BriefInvalid` | `fix_brief.py` | 新設 | `class BriefInvalid(ValueError)` | 渡されたパスが使えない |

- `find_docs`
  - 事前条件: `worktree` は作業場所の根。`issues` の要素は正の整数。
  - 事後条件: `requirements` は `issues/issue-<番号>-requirements.md` が通常ファイルで存在するものを `issues` の順に並べる。`designs` は `issues/` の直下の `*.md` を名前の昇順に走査し、`core/issue_docs.design_issues` が返す番号の集合が `issues` と交わるものを並べ、その後ろに `design_docs` を渡された順で足し、重複は先のものを残す。
  - 副作用: `worktree/issues/` のディレクトリ一覧と、`design_docs` の存在確認（読むだけ）。
- `fixer_lines`: 並びは、設計文書の見出し（`docs` が空でなければ。1 行 1 パスと「承認済みの設計として扱う」旨の 1 文）、`scope_lines`、`threat_lines`、`criteria_decide.fixer_scope(design_pr)`、`design_pr` が偽のときだけ `criteria_decide.design_gap_howto()` とする。副作用は無い。

詳細設計で決めたこと: 設計文書の見出しは `docs` が空なら出さない（受け入れ条件 2。空の見出しを出さない）。パスは作業場所の相対にする。絶対パスにすると、修正担当と worker の作業場所が違うときに指すものが変わる。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `find_docs` | `--design-doc` のパスが作業場所に無い・通常ファイルでない・`..` か絶対パスで作業場所の外を指す | 渡し間違い | `find_docs` の中 | `BriefInvalid` を送る | `cli` が `invalid` で止める（終了コード 2。`NDF_UNIT_FILE` の不正と同じ形） | 何も書かない。パスを直して再実行できる |
| `find_docs` | `issues/` が無い・番号の文書が無い | 設計文書を作らない課題 | `find_docs` の中 | 止めずに、見つかったものだけ返す（受け入れ条件 2） | 出力なし | — |
| `fixer_lines` | 文の本文の取得で表のキーが無い | 契約ファイルの壊れ | `criteria_decide` の取得関数 | `KeyError` をそのまま送る（契約が壊れたまま進めない） | 実行時の例外。テストで落ちる | 契約を直して再実行 |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `find_docs` | 要求仕様書・設計書・詳細設計書・分けた設計書が拾われ、`--design-doc` のパスが後ろに並ぶ | 番号の一部（`78` と `178`）を拾わない。同じパスが 2 回渡されても 1 回 | 作業場所の外のパス・存在しないパスが `BriefInvalid` |
| `fixer_lines` | 実装の PR と設計の PR で直してよい範囲の文が違う。同じ入力で `brief` の出力と一致する（I1） | `docs` が空なら見出しが出ない。`scope`・`threat` が空白だけなら出ない | — |
| `reviewer_lines` | 範囲・脅威の行と、範囲を重くしない 1 文が入る | 両方が空でも 1 文は入る | — |
| `inputs_hash` | 同じ入力で同じ値 | 空の入力でも値が決まる | — |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `find_docs` | `core/issue_docs.py` の `design_issues`・`REQUIREMENTS_FILE`・`requirements_path` | `grep -n "def \|^[A-Z_]* =" core/issue_docs.py`（2026-12-06） | 使う。設計書のファイル名から番号の集合を取り出す関数が既にある |
| `inputs_hash` | `journal.py` の `hashlib.sha256` の使い方 | `grep -rn hashlib domains/crossreview/*.py` | 同じ書き方（`hashlib.sha256(text.encode("utf-8")).hexdigest()`）で書く。共通の関数は無く、2 行なので新しい部品にしない |
| `scope_lines`・`threat_lines`・`fixer_lines`・`reviewer_lines` | `criteria_decide.unit_block`・`document_block` | `grep -n "def .*_block" domains/crossreview/criteria_decide.py` | 使えない。ユニットの範囲と文書の基準は別の行の並びで、この 4 つは別の見出しの行を作る。見出しの付け方（先頭に `## `）だけをそろえる |

## 設定と引数（`criteria_decide.py`・`settings.py`・`cli_args.py`・`cli.py`）

満たす決定: 決定 2・3・4・6・11、受け入れ条件 1〜4・19

分け方の理由: 文の本文は `review-criteria.json` に置き、取得は既存の `fixer_tests_by_run()` と同じ形の小さな関数にする（決定 1）。`threat_scope` の検証は、`focus_of`・`fixer_sessions_of` と同じく `criteria_decide` に置く。信頼できる置き方の判定は、`limits` と同じ `settings.read_settings` に置く。引数と実行を分ける既存の分け方（`cli_args.py` と `cli.py`）に従う。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `fixer_scope` | `criteria_decide.py` | 新設 | `fixer_scope(design_pr: bool) -> str` | 直してよい範囲と直してはいけない範囲の文。設計の PR は設計書を直してよい文 |
| `reviewer_scope` | `criteria_decide.py` | 新設 | `reviewer_scope() -> str` | 範囲と設計の外の指摘を重くしない 1 文と、軽くしない 2 つの例外 |
| `design_gap_howto` | `criteria_decide.py` | 新設 | `design_gap_howto() -> str` | 設計の不足の返し方と、例外を人に問う区分で返す書き方 |
| `threat_scope_of` | `criteria_decide.py` | 新設 | `threat_scope_of(raw: Mapping[str, Any], where: str) -> str` | `threat_scope` を検証して返す。無ければ空文字 |
| `read_settings` | `settings.py` | 変更 | `read_settings(main: Path, worktree: Path, defaults: bool = True) -> ReviewSettings`（シグネチャは同じ） | `threat_scope` を、信頼できる置き方のときだけ読む |
| `ReviewSettings` | `settings.py` | 変更 | 欄 `threat_scope: str = ""`・`threat_ignored: bool = False` を足す | 読んだ値と、読まなかったことの印 |
| `RunConfig` | `settings.py` | 変更 | 欄 `brief: fix_brief.BriefInput = BriefInput()`・`lint_log_dir: str = ""` を足す | 起動の入力 |
| `_brief_input` | `cli.py` | 新設 | `_brief_input(args: argparse.Namespace, wt: Path, threat: str, design_pr: bool) -> fix_brief.BriefInput` | `--scope-file`・`--issue`・`--design-doc` から修正の入力を作る |
| `cmd_brief` | `cli.py` | 新設 | `cmd_brief(args: argparse.Namespace) -> int` | 修正の入力をファイルへ書き、パスを `outputs.brief` で返す |
| `cmd_hold` | `cli.py` | 新設 | `cmd_hold(args: argparse.Namespace) -> int` | 設計の不足の指摘を人に問う区分へ渡す |
| `_run_config` | `cli.py` | 変更 | シグネチャは同じ | `brief`・`lint_log_dir` を詰め、`threat_ignored` を警告の元にする |

- `threat_scope_of`
  - 事前条件: `raw` は `review.json` を読んだ辞書。
  - 事後条件: キーが無ければ空文字。文字列なら前後の空白を除いた値。文字列でない値は `ReviewDeclInvalid`。
- `read_settings`（変える前は `threat_scope` を読まない）
  - 事後条件: `.ndf` か `review.json` がシンボリックリンクのとき、またはたどった先の実体が `worktree` の中にあるときは、`threat_scope` の値も形も検証しない。このとき `threat_ignored` を真にして空文字を返す。そうでなければ `threat_scope_of` の値を返す。
- `cmd_brief`
  - 事前条件: `--out` が書ける場所。
  - 事後条件: `--out` のファイルは、先頭の見出し行（`PR #<番号> の修正の入力`）の次に、`fix_brief.fixer_lines` の出力と同じ行を持つ。
  - 副作用: `--out` のファイルを書く。
- `cmd_hold`
  - 事前条件: 指摘が `design_gap` で状態ファイルにある。
  - 事後条件: 状態ファイルの指摘の `defer` が人に問う区分（`mvv_decide.DEFER_HUMAN`）になり、`held_by` が書かれ、MVV の記録に出所 `design_gap` の保留の行がある。結果を出し直すので、`outputs.design_gaps` にその指摘は載らない。
  - 副作用: 状態ファイル（ロックを取って書く）・MVV の記録・結果 JSON。

詳細設計で決めたこと:

- 人に問う区分の名前は `mvv_decide.DEFER_HUMAN` の 1 か所に置き、今の値は `needs_user` とする。#5204 の実装は、この 1 行を `gate` に替える。`journal.py` の置き換えと `hold` が同じ定数を読むので、#5204 の前後で直す所が 1 つで済む（決定 6 の表）。
- `cmd_brief` の `--pr` は、出力ファイルの先頭の見出し行にだけ使う。`fix_brief` の行は PR の番号を含まないので、修正担当への指示と一致する（I1）。
- `cmd_hold` の MVV の記録は、`drive_mvv._record_mvv` が呼ぶ `mvv.record_review` を、`hold` した指摘 1 件の行で呼ぶ。MVV のスナップショットは `run` と同じ読み方で作る。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_brief_input` | `--scope-file` を読めない | パス違い・権限 | `_brief_input` | `invalid` で止める。範囲なしでレビューを始めない | `invalid`（終了コード 2） | 何も書かない。再実行できる |
| `_brief_input` | `fix_brief.BriefInvalid` | `--design-doc` の不正 | `_run_config`・`cmd_brief` | `invalid` で止める | `invalid`（終了コード 2） | 同上 |
| `threat_scope_of` | 値が文字列でない | 設定の書き間違い | `read_settings` | `ReviewDeclInvalid`（今の設定の不正と同じ） | 今の設定の不正と同じ | 設定を直して再実行 |
| `read_settings` | リンクか作業場所の中の実体 | PR が書き換えられる置き方 | `read_settings` | 値を読まず `threat_ignored`。`drive._start` が `warnings` に `THREAT_IGNORED` を載せる | 結果の `warnings` | 再実行しても同じ（置き方を直す） |
| `cmd_brief` | `.ndf/review.json` が壊れている | 設定の不正 | `cmd_brief` | `invalid` | `invalid`（終了コード 2） | 設定を直して再実行 |
| `cmd_brief` | `--out` を書けない | 権限・空き容量 | `cmd_brief` | `stopped`（`io`） | 終了コード 1 | 再実行できる |
| `cmd_hold` | 指摘が無い・`design_gap` でない | id の違い・既に `hold` 済み | `FindingJournal.hold` が `None` | `invalid` | 終了コード 2 | 何も書かない |
| `cmd_hold` | 状態ファイルか MVV の記録を書けない | 権限・空き容量 | `cmd_hold` | `stopped`（`io`）。状態ファイルを書いた後に MVV の記録を書けなければ、状態ファイルを元に戻して止める | 終了コード 1。conductor は先へ進めず人に問う（決定 6） | 元に戻すので、同じ引数で再実行できる |

詳細設計で決めたこと: `cmd_hold` は、MVV の記録を書けなかったときに状態ファイルを元に戻す。区分だけ書き換わって MVV の記録が無いと、設計承認ゲートが保留を読めず、承認が省かれる（決定 6 の失敗しても承認を省かない）。

### 分岐の条件と結果

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `read_settings` | リンクでなく、実体が作業場所の外 | `threat_scope_of` の値 |
| `read_settings` | `.ndf` か `review.json` がリンク | 空文字・`threat_ignored` |
| `read_settings` | 実体が作業場所の中 | 空文字・`threat_ignored` |
| `read_settings` | ファイルが無い | 空文字・`threat_ignored` は偽 |

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `fixer_scope`・`reviewer_scope`・`design_gap_howto` の本文 | 文 | `plugins/ndf/contracts/data/review-criteria.json` のキー `fixer_scope`（`code` と `design` の 2 つ）・`reviewer_scope`・`design_gap_howto` | 設計書の決定 5・6 の文 |
| `THREAT_IGNORED` | 定数 | `settings.py` | 「メインディレクトリの .ndf か review.json がリンクか、実体が作業場所の中にあるので、threat_scope は読まず指示に足さない」 |
| `DEFER_DESIGN_GAP`・`DEFER_HUMAN` | 定数 | `domains/records/mvv_decide.py` | `design_gap`・`needs_user` |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `threat_scope_of` | `focus_of`・`fixer_sessions_of`（同じファイル） | `grep -n "def .*_of" domains/crossreview/criteria_decide.py` | 書き方を写す。値の形が違う（文字列 1 つ）ので共通化しない |
| `fixer_scope`・`reviewer_scope`・`design_gap_howto` | `fixer_tests_by_run`・`fixer_self_review` | 同上 | 同じ形（表のキーを引く 1 行）で書く |
| `_brief_input` | `cli._unit_text`（`NDF_UNIT_FILE` を読む） | `sed -n 538,548p domains/crossreview/cli.py` | 読む対象（環境変数と引数）が違うので使えない。失敗の形（`invalid`）だけそろえる |
| `cmd_brief`・`cmd_hold` | `cli._or_stop`・`_ok`・`_stop`・`_state_session` | `grep -n "^def _or_stop\|^def _ok\|^def _stop\|^def _state_session" domains/crossreview/cli.py` | 使う。結果の形と状態ファイルのロックは既存のものに合わせる |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `threat_scope_of` | 文字列を返す | キー無し・空白だけは空文字 | 数値・配列は `ReviewDeclInvalid` |
| `read_settings` | 通常ファイルで値を採る | `.ndf` がリンク・`review.json` がリンク・実体が作業場所の中で値を採らず `threat_ignored` | 形の違う値（リンクのときは検証しない） |
| `cmd_brief` | `run` の指示と同じ行が出る（設計の PR と実装の PR） | `--issue` なし | `--scope-file` が読めない・`--out` が書けない |
| `cmd_hold` | 区分が変わり MVV の記録が書かれ、`design_gaps` から外れる | 同じ指摘へ 2 回目の `hold` は `invalid` | MVV の記録が書けないと状態ファイルが元に戻る |

## 相手役への指示（`reviewing.py`）

満たす決定: 決定 2・4・5、受け入れ条件 3・4・6

分け方の理由: 相手役への文は `reviewing.review_prompt` が組む責務のままにし、行の中身は `fix_brief.reviewer_lines` に任せる（見出しと脅威の文を修正担当とそろえる。決定 1）。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `review_prompt` | `reviewing.py` | 変更 | `review_prompt(run, round_no, prep, remarks=None) -> str`（シグネチャは同じ） | 単位の範囲の次に、PR の範囲・脅威の範囲・範囲を重くしない 1 文を入れる |

- `review_prompt`: 変える前は、指摘の基準・単位の範囲・文書の基準だけを並べる。変えた後は `fix_brief.reviewer_lines(run.cfg.brief.scope, run.cfg.brief.threat)` の行を、単位の範囲（`unit_block`）の直後に足す。副作用は無い。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `review_prompt` | 文の本文を取得できない | 契約ファイルの壊れ | `criteria_decide` の取得関数 | 例外をそのまま送る（相手役を起動しない） | 実行時の例外 | 再実行できる |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `review_prompt` | 範囲・脅威・重くしない 1 文が入り、基準 2 と承認が要る操作は軽くしない文が入る | ユニットの PR では単位の範囲と並んで入る。`scope`・`threat` が空でも 1 文は入る | — |

## 修正担当の起動と会話の記録（`fixer.py`・`resume_decide.py`・`drive.py` の `_start`）

満たす決定: 決定 5・6・8・10、受け入れ条件 5・7・12・16〜18、不変条件 I4

分け方の理由: 会話の記録の読み取りと作成は、純粋な関数として `resume_decide.py` に置く（同じファイルが `choose` と `Previous` を持つ。決定 10）。状態ファイルへ書く場所は `run.data` の 1 欄で、保存は既存の `run.save()` に任せる。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `_fix_prompt` | `fixer.py` | 変更 | `_fix_prompt(run, open_, handed, result_path, extra=FixInput()) -> str`（シグネチャは同じ） | 修正の入力の行を入れ、結果の形へ `design_gap` と 2 つの根拠の欄を足す |
| `_defer_shape` | `fixer.py` | 新設 | `_defer_shape(design_pr: bool) -> str` | 結果の形の `defer` の選択肢の文字列。設計の PR は `design_gap` を含めない |
| `_fixer_launch` | `fixer.py` | 変更 | シグネチャは同じ | 上限を `monitor.phase.fix` にする |
| `_launch_fixer` | `fixer.py` | 変更 | シグネチャは同じ | 続けるかの判断へ「最初の起動の理由」を渡す |
| `_remember` | `fixer.py` | 新設 | `_remember(run: FixRun) -> None` | `run.fixer_last`・`run.fixer_growth` を `run.data["fixer_session"]` へ写す |
| `choose` | `resume_decide.py` | 変更 | `choose(previous: Optional[Previous], growth: int, margin: int, first: str = FIRST) -> Choice` | 前の記録が無いとき、理由に `first` を使う |
| `previous_of` | `resume_decide.py` | 新設 | `previous_of(raw: object, pool: str) -> Resumed` | 状態ファイルの記録を、今のラウンドの区分で読む |
| `record_of` | `resume_decide.py` | 新設 | `record_of(previous: Previous, pool: str, growth: int) -> dict[str, Any]` | 状態ファイルへ書く形にする |
| `Resumed` | `resume_decide.py` | 新設 | `class Resumed(NamedTuple): previous: Optional[Previous]; growth: int; first: str` | 読んだ結果。`first` は最初の起動の理由（`FIRST` か `OTHER`） |

- `_fix_prompt`: 変える前は、指示に設計文書・PR の範囲・脅威の範囲が無く、結果の形の `defer` は 3 つだけである。変えた後は、`fixer_block` の次、`unit_block` の前に `fix_brief.fixer_lines(replace(run.cfg.brief, design_pr=run.cfg.every_section))` の行を入れる。結果の形へは、 `_defer_shape` の文字列と、設計の PR でないときだけ `design_decision`・`design_missing` を足す。
- `_remember`
  - 事前条件: `run.fixer_last` が `None` でない。
  - 事後条件: `run.cfg.settings.fixer_sessions` が真で `run.cfg.round_pool` が空でないときだけ、`run.data["fixer_session"]` が `record_of` の値になる。そうでなければ何も書かない。
  - 副作用: `run.data` の書き換えだけ（保存は呼び手の `run.save()`）。
- `previous_of`
  - 事後条件: `raw` が辞書でなく、`pool` が空、または欄の型が違うときは `Resumed(None, 0, FIRST)`。記録の `pool` が今の `pool` と違えば `Resumed(None, 0, OTHER)`。同じなら `Previous` を作り、`growth` を整数で返す（整数でなければ 0）。

詳細設計で決めたこと: 記録の `choice`（最初に選んだモデルと effort）には、`ChoiceRun.meta` が返す辞書を、使用量ログの行のためにだけ保存する。続けるときに `ChoiceRun` を作り直さない。続ける会話の `carry` は `None` にし、`_fixer_launch` の既存の分岐（`held.chosen.choice is None` ならモデルを指定しない）を使う。この形にするのは、`ChoiceRun` を JSON から復元する手段が既存に無く、新しく作ると選び方の規則が 2 か所に分かれるためである。代償は、続けた会話で最初のモデルを明示しない点である。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `previous_of` | 記録の形が違う | 手で書き換え・旧版 | `previous_of` | 記録を無いものとして新しい会話にする（理由はその工程で初めて） | 過程の行に「新しい会話: その工程で初めて」 | 次の起動で新しい記録が上書きする |
| `_launch_fixer` | 続けた会話が見つからない | claude の保存先が消えた | 既存の `claude.conversation_missing` | 今のとおり新しい会話で 1 度だけ起動し直す（理由は「会話が無い」。今の `MISSING`） | 過程の行 | 今のとおり |
| `_fixer_launch` | 上限に達する | 修正が 3600 秒で終わらない | 既存の起動の監視 | 今のとおり。結果ファイルがあればマージする | 結果の `warnings` | 打ち直しで会話を続ける |
| `_remember` | `fixer_sessions` が偽・区分が空 | 設定 | `_remember` の最初 | 書かない（I4） | — | — |

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `FIX_LIMIT` | 定数（設定の名前） | `fixer.py` | `monitor.phase.fix`（値 3600 秒は `contracts/limits/monitor.phase.fix.json`） |
| `FIRST`・`OTHER` | 定数 | `resume_decide.py` | 「その工程で初めて」・「別の工程」 |
| `FIXER_SESSION` | 定数（状態ファイルの欄の名前） | `store.py` | `fixer_session` |
| `Resumed` の `first` | 値 | `drive._Run.fixer_first` | `FIRST` |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `_defer_shape` | `mvv_decide.DEFERS` | `grep -n DEFERS domains/records/mvv_decide.py` | 使う。区分の一覧を持つ定数が既にあり、設計の PR は `DEFER_DESIGN_GAP` を除く |
| `_remember`・`record_of`・`previous_of` | `resume_decide.Previous`・`grown` | `sed -n 15,66p domains/crossreview/resume_decide.py` | `Previous` の欄をそのまま写す。`growth` は `run.fixer_growth` を写す |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `previous_of` | 同じ区分の記録から `Previous` を作る | 区分が違えば `OTHER`、記録が無ければ `FIRST` | 型が違う記録は `FIRST` |
| `choose` | `first` を渡すと、記録が無いときの理由が `first` | 記録があれば `first` を見ない | — |
| `_remember` | ラウンドの区分があるときだけ書く | `fixer_sessions` 偽・ラウンドの区分が空は書かない（空の区分どうしを同じと見ない） | — |
| `_fix_prompt` | 修正の入力の行と `design_gap` の選択肢が入る | 設計の PR は `design_gap` の選択肢が無い | — |

## ラウンドの静的解析（`round_lint.py`・`round_tests.py`・`drive_tests.py`）

満たす決定: 決定 9、受け入れ条件 13〜15・20、不変条件 I3

分け方の理由: テストの共有ループ（試す回数 `cross-review.test-fix-attempts` の数え）は、`round_tests.run_round_tests` が持つ。そこで、静的解析をそのループに差し込む（回数を 2 か所で数えない。決定 9 の「共有」）。実行・判定・記録は `round_lint.py` に分け、`round_tests` は呼び出しの関数 `LintStep` だけを受け取る。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `Approved` | `round_lint.py` | 新設 | `class Approved(NamedTuple): suites: tuple[scoped.LintSuite, ...]; bounds: lint.LintBounds` | マージ先から読んだ静的解析の設定 |
| `Budget` | `round_lint.py` | 新設 | `class Budget: deadline: Optional[float]` と `left(clock) -> float` | 1 ラウンドの全体の期限。最初の呼び出しで決める |
| `LintNotRun` | `round_lint.py` | 新設 | `class LintNotRun(Exception)`（`cause`・`detail` を持つ） | 止める suite を最後まで実行できなかった |
| `approved` | `round_lint.py` | 新設 | `approved(g: git.Git, base: str) -> Approved` | マージ先のコミットの設定を読む |
| `settings_digest` | `round_lint.py` | 新設 | `settings_digest(a: Approved) -> str` | suite の名前とコマンドの組と上限の sha256 |
| `run_once` | `round_lint.py` | 新設 | `run_once(run: LintRun, a: Approved, budget: Budget) -> list[lint.Ran]` | `lint.run_lint_suites` を 1 回呼ぶ |
| `judge` | `round_lint.py` | 新設 | `judge(ran: Sequence[lint.Ran], a: Approved) -> Judged` | 結果を `passed`・`failed`・`not_run` に分ける（純粋） |
| `as_executed` | `round_lint.py` | 新設 | `as_executed(ran: Sequence[lint.Ran], head: str) -> list[round_tests.Executed]` | 落ちた suite を、出力の末尾つきでテストの失敗と同じ形にする |
| `record_of` | `round_lint.py` | 新設 | `record_of(status: str, head: str, digest: str, ran: Sequence[lint.Ran], attempts: int) -> dict[str, Any]` | `rounds[].lint` の記録（純粋） |
| `write_pass` | `round_lint.py` | 新設 | `write_pass(run: LintRun, a: Approved, run_dir: Path) -> None` | すべて通った回に、push の前の静的解析と同じ形の合格の記録を書く |
| `run_round_tests` | `round_tests.py` | 変更 | `run_round_tests(run, start, carried, fix, previous=(), lint: Optional[LintStep] = None) -> dict[str, Any]` | テストが通った後に `lint` を呼び、落ちていれば共有の数えで `fix` へ渡す |
| `Executed` | `round_tests.py` | 変更 | 欄 `lint: bool = False` を足す | 静的解析の違反を見分ける |
| `approved_test` | `round_tests.py` | 新設 | `approved_test(g: git.Git, base: str) -> Mapping[str, Any]` | マージ先の `test` セクション（`_base_test(g, base)[0]` を返す薄い関数） |
| `lint_settings` | `drive_tests.py` | 新設 | `lint_settings(run: Any) -> str` | 静的解析の設定をマージ先から 1 回だけ読み、指紋を返す（`test_settings` と同じ形） |
| `ensure_lint` | `drive_tests.py` | 新設 | `ensure_lint(run, round_no, record, start, launch) -> Optional[str]` | 記録の無い HEAD で収束・責了する前に静的解析を 1 回実行する |
| `lint_recorded` | `drive_tests.py` | 新設 | `lint_recorded(rounds: Sequence[Mapping[str, Any]], head: str, digest: str) -> bool` | 今の HEAD と設定の記録が、合格として前のラウンドに残っているか（純粋） |
| `_round_tests` | `drive_tests.py` | 変更 | シグネチャは同じ | `lint` の呼び出しを渡し、`record["lint"]` を置き、`not_run` を `errored` にする |
| `_fix_tests` | `drive_tests.py` | 変更 | シグネチャは同じ | 失敗にテストと違反が混ざるとき、`FixInput` へ分けて渡す |
| `after_tests` | `drive_tests.py` | 変更 | シグネチャは同じ | 静的解析が `failed` なら `lint_failed` で終える |

型 `LintStep = Callable[[str], Sequence[Executed]]`（`round_tests.py`）は、HEAD を受け取り、落ちた違反の並び（通れば空）を返す。実行できなければ `round_lint.LintNotRun` を送り、`run_round_tests` は捕まえずに素通しさせる。

- `judge`: 止める suite の結果で次のように決める。止めない suite の落ちは数えない。
  - 事後条件: `failed` は `skipped` でも時間切れでもなく落ちた止める suite。`not_run` は、止める suite の時間切れ・`unretried`・`skipped_by` が `not_found`・結果が返らなかったもののどれか。`failed` と `not_run` の両方があれば `not_run`。
- `run_once`
  - 副作用: suite のコマンドを作業場所で起動する。出力は `run_dir` の下のログに書かれ、`Ran.log` が指す。環境変数は `slots.allowed_env` で絞る。
- `write_pass`: 鍵の作り方と書き込みは `lint.current_key`・`lint.stamp_secret`・`lint.write_stamp`・`lint.promote_stamp` をそのまま呼ぶ。`--lint-log-dir` が空なら何もしない。

詳細設計で決めたこと:

- 静的解析の出力の保存先は、`--lint-log-dir` があればそこ、無ければ状態ファイルの隣の `lint/` とする。修正担当へ渡す出力の末尾は `Ran.log` のファイルから読むので、保存先が要る。
- 出力の末尾の長さは、テストの失敗を渡す `round_tests._output_tail` と同じ上限にする（修正担当への入力が、テストと違反で同じ大きさになる）。
- `Budget` の期限は `lint.step_budget()` を 1 ラウンドの最初の呼び出しで 1 度だけ時刻に直し、2 回目と 3 回目は残りで呼ぶ（決定 9）。
- `LintNotRun` は `round_tests.NotRun` を継ぐ形にしない。`run_round_tests` は `NotRun` を「テストの `not_run` の記録」にするので、継ぐと静的解析の失敗がテストの記録に入る。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `run_once` | 起動できない・時間切れで打ち直せない・期限が残らない | コマンド無し・遅い suite | `judge` の `not_run` | `LintNotRun` を送り、ラウンドは `errored`（`stop` は `check_failed`）で止まる | `stopped`（`cause.kind` は `check_failed`）。違反の有無が分からないので `lint_failed` とは分ける | 同じ HEAD で打ち直すと同じラウンドの静的解析から続ける（`lint_resume`） |
| `judge` | 違反が残り、直させる回数を使い切った | 修正担当が直せない | `run_round_tests` の回数の判定 | `record["lint"].status` を `failed` にし、`after_tests` が `lint_failed` で終える | `stopped`（`check_failed`）・`outputs.lint` に落ちた suite | 利用者が違反を直すか、suite を `test.lint_ci_only_suites` へ入れて打ち直す |
| `write_pass` | 合格の記録を書けない | 権限・NDF 以外のファイル | `lint.write_stamp` が `None` | 書かずに続ける（次の `lint-reviewed` が suite を打ち直すだけで結果は変わらない） | 出力なし | 再実行できる |
| `approved` | マージ先の設定を読めない | git の失敗 | `round_tests._base_test` | 今のテストと同じく `DriveStopped("precondition")` | `precondition` | 再実行できる |
| `run_round_tests` | `fix` が偽を返す | 修正担当が結果を書かない・HEAD が進まない | 既存の分岐 | 今のとおり。違反の直しでも同じ扱いで、その回を数えて終える | 今と同じ | 今と同じ |

詳細設計で決めたこと: 時間切れで打ち直せない suite は `not_run` にする（`failed` にしない）。修正担当に「時間切れの suite の違反」を直させても、直ったか分からないためである。決定 9 の `not_run` の値の表と同じ扱いである。

### 分岐の条件と結果

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `run_round_tests` | テストが `failed`、回数が残る | 今のとおり直させて選び直す（数えを 1 使う） |
| `run_round_tests` | テストが通る（`passed`・`none`・`unrunnable`）、`local_ok` が偽 | 静的解析を呼ばず `untrusted` |
| `run_round_tests` | テストが通る、`lint` が空を返す | 記録を返す（`passed`・`none`） |
| `run_round_tests` | テストが通る、`lint` が違反を返す、回数が残る | 数えを 1 使って `fix` へ渡し、ループの先頭（テストの選び直し）へ戻る |
| `run_round_tests` | テストが通る、`lint` が違反を返す、回数を使い切った | 記録を返す。`record["lint"].status` が `failed` |
| `ending` | `tests` が `failure` | `test_failed`（先に判定する） |
| `ending` | `lint` が `failed` | `lint_failed` |
| `ending` | どちらでもなく `change` が `NONE` | 収束 |

分け方の理由: テストの落ちを静的解析より先に判定するのは、収束・責了の HEAD でテストが通っていること（受け入れ条件 20）を静的解析の結果より優先するためである。繰り返しの終わる条件は、回数（`cross-review.test-fix-attempts`）を使い切るか、修正担当が直さない・HEAD を進めないときである。1 ラウンドの `run_lint_suites` の呼び出しは最大 3 回で、計算量はこの回数に比例する。

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| 試す回数 | 設定値 | `plugins/ndf/contracts/limits/cross-review.test-fix-attempts.json`（既存。説明文をテストと静的解析の両方に直す） | 2 |
| 静的解析の `status` | 定数 | `round_lint.py`（`PASSED`・`NONE`・`UNTRUSTED`・`FAILED`・`NOT_RUN`） | 設計書のデータ構造の表の値 |
| `LINT_FAILED` | 定数 | `domains/crossreview/finish_decide.py`（`fin.LINT_FAILED`） | `lint_failed` |

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| 別の PR の cross-review の静的解析 | 作業場所（PR ごとに別）・合格の記録の場所 `--lint-log-dir` | 作業場所は PR ごとに別。記録の場所は、`lint.write_stamp` の仮の記録と `promote_stamp` の置き換えに任せる（push の前の静的解析と同じ） | 同じ HEAD と設定で打ち直すと、合格の記録があれば `lint-reviewed` は省く。`not_run` で止まったラウンドは `lint_resume` で静的解析から続く |
| 同じ PR の cross-review の 2 重起動 | PR の状態ファイル | 既存の状態ファイルのロック | 後から起動した側が待つか止まる（既存の挙動） |

### ログと記録の出力

| 関数 | 出すもの | レベルまたは書き先 | 出さないもの |
| --- | --- | --- | --- |
| `record_of` | `rounds[].lint`（`status`・`head`・`settings`・`suites`・`attempts`） | 状態ファイルと結果 JSON の `outputs.lint` | suite の出力（`Ran.log` のファイルに残り、記録には入れない） |
| `as_executed` | 落ちた suite の名前と出力の末尾 | 修正担当への入力だけ | 認証情報（`lint.shown`・`redact_output` を通した出力だけを使う） |
| `_round_tests` | 過程の行（`lint` の結果） | 過程（`run.note`） | — |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `approved`・`approved_test` | `round_tests._base_test`・`approved_suites`・`scoped.lint_suites`・`lint.LintBounds.of` | `grep -n "def _base_test\|def approved_\|def lint_suites\|def of" domains/crossreview/round_tests.py testing/scoped.py core/route/lint.py` | 使う。`_base_test` をそのまま呼ぶ薄い公開関数を足し、`LintBounds.of` に `{"test": …}` を渡す |
| `run_once` | `lint.run_lint_suites`・`lint.Session`・`lint.next_run_dir`・`slots.allowed_env` | `sed -n 443,470p core/route/lint.py`・`sed -n 874,915p core/route/lint.py` | 使う。`_lint`（ステップの本体）は引数の解釈と結果 JSON の出力まで持つので、`Session` の組み立て（`_lint` の 899〜904 行目）を同じ手順で書く |
| `judge` | `lint.verdict` | `sed -n 511,555p core/route/lint.py` | 使えない。`verdict` は結果 JSON（`stopped`・`deps_missing`）を組む。ここは 3 つの区分の判定だけでよい。分け方の規則（止める suite だけを見る・`unretried` は未実行）は同じ |
| `write_pass` | `lint.write_stamp`・`promote_stamp`・`current_key`・`stamp_secret`・`tree_state` | `grep -n "^def write_stamp\|^def promote_stamp\|^def current_key\|^def stamp_secret\|^def tree_state" core/route/lint.py` | 使う（決定 9。鍵を別に作らない） |
| `settings_digest` | `round_tests.settings_hash`・`means.suites_digest` | `sed -n 171,180p domains/crossreview/round_tests.py` | 使えない。入力が違う（テストの suite の記述と、静的解析の名前とコマンドの組と上限）。sha256 の書き方だけ合わせる |
| `as_executed` | `round_tests._output_tail` | `sed -n 252,256p domains/crossreview/round_tests.py` | 上限の値を共有する（定数を読む）。入力が `CompletedProcess` でなくログのファイルなので、関数は別 |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `judge` | 止める suite がすべて通れば `passed`。止めない suite の落ちは数えない | 止めない suite だけが落ちても `passed`。落ちと時間切れが混ざれば `not_run` | コマンドが無い（`not_found`）は `not_run` |
| `run_round_tests` | 違反が落ちると直させた後にテストから選び直す。回数はテストと共有 | 回数を使い切ると `lint.status` が `failed`。`local_ok` が偽なら呼ばない | `LintNotRun` が素通しされる |
| `ensure_lint` | 前のラウンドに同じ HEAD と設定の記録があれば実行しない | 記録が無い HEAD で 1 回実行し `lint` が残る | 落ちたら直させてテストから実行し直す |
| `write_pass` | 通った回に記録を書き、同じ鍵の `ndf route lint` が省く | 設定が違えば省かない。`--lint-log-dir` が空なら書かない | 書けなくても続く |
| `after_tests` | 静的解析が `failed` なら `lint_failed` | テストが `failure` なら先に `test_failed` | `not_run` は `errored` |

## 終わり方・再開・前回の結果（`rounds_decide.py`・`scope_decide.py`・`finish_decide.py`・`drive.py`）

満たす決定: 決定 9・12、受け入れ条件 13・15・20、不変条件 I3

分け方の理由: 終わり方と再開の判定は、今のテストの再開（`tests_resume`）と同じ純粋な関数として `rounds_decide.py` に並べる。前回の結果を返す条件は `scope_decide.reusable_record` に足し、静的解析の記録の有無は前のラウンドをまたぐので、呼び手の `drive._reusable` が見る（決定 12。`reusable_record` は 1 つの記録だけを受ける）。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `ending` | `rounds_decide.py` | 変更 | `ending(slot, pre, critical, change, tests, self_review, lint: str = "") -> Optional[str]` | `lint` が `failed` なら `lint_failed` で終える |
| `lint_resume` | `rounds_decide.py` | 新設 | `lint_resume(last: Mapping[str, Any], head: str, same_conditions: bool) -> bool` | 静的解析の `not_run` で止まったラウンドから続けるか |
| `reusable_record` | `scope_decide.py` | 変更 | `reusable_record(record, basis, head, digest, inputs: Optional[Mapping[str, str]] = None) -> bool` | 記録の `inputs` が今の入力と同じときだけ真にする |
| `_reusable` | `drive.py` | 変更 | シグネチャは同じ | 入力の照合と静的解析の記録を加える |
| `_lint_resume` | `drive.py` | 新設 | `_lint_resume(run: _Run, plan: rd.RoundPlan) -> Optional[dict[str, Any]]` | `_tests_resume` と同じ形で、静的解析から続けるラウンドの記録を返す |
| `_start` | `drive.py` | 変更 | シグネチャは同じ | `fixer_session` を読み、`threat_ignored` の警告を載せる |
| `_drive_rounds` | `drive.py` | 変更 | シグネチャは同じ | 再開の分岐に `_lint_resume` を足す |
| `FINALS`・`_finish` | `finish_decide.py` | 変更 | `FINALS` へ `LINT_FAILED` を足す | `lint_failed` を `stopped`（`cause.kind` は `check_failed`）で返す |

- `lint_resume`: 最後のラウンドの `verdict` が `errored`、`tests.status` が `TESTS_SETTLED`、`lint.status` が `not_run`、`lint.head` が今の HEAD で、レビューの条件が同じときだけ真。
- `reusable_record`: 変える前は HEAD・基点・相手役・重点・MVV・テストの記録だけを見る。変えた後は、記録に `inputs` が無ければ偽（旧版の記録）、あれば `inputs` が今の値と等しいときだけ次の判定へ進む。`inputs` が `None` で渡された呼び出し（既存のテスト）は今のとおり判定する。
- `_reusable`: `reusable_record` の後に、`drive_tests.lint_recorded` で今の HEAD と設定の合格の記録を探す。無ければ、ラウンドは回し直さず、返す前に `ensure_lint` で静的解析を 1 回実行する（決定 12）。通れば真のまま返す。落ちれば `lint_failed` か `errored` で終える。

詳細設計で決めたこと: `_lint_resume` が返したラウンドは、新しいラウンドの枠を使わず、`rd.resumed_slot` の番号で続ける。相手役と修正担当は起動しない。共有の数えは記録の `attempts` から戻す（決定 9）。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `lint_resume` | `lint` の欄が無い・形が違う | 旧版の記録 | 関数の中 | 偽（続けず、新しいラウンドで始める） | 出力なし | — |
| `reusable_record` | `inputs` が無い | 旧版の記録 | 関数の中 | 偽（回し直す） | 出力なし | 打ち直しで新しい入力のラウンドが回る |
| `_reusable` | `ensure_lint` で止まる | 静的解析が `failed`・`not_run` | `drive` の再利用の経路 | 前回の結果を返さず、終わり方を `lint_failed`・`errored` にする | 設計書のデータ構造の表のとおり | 同じ HEAD で打ち直す |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `lint_resume` | `not_run`・同じ HEAD・同じ条件で真 | HEAD が違う・テストが `failure` なら偽。ラウンドの枠を使い切った PR でも続く | `lint` が無い旧版の記録は偽 |
| `reusable_record` | `inputs` が同じなら真 | `scope`・`threat`・`design_docs` のどれか 1 つが違えば偽 | `inputs` が無い記録は偽 |
| `ending` | `lint` が `failed` で `lint_failed`、テストの落ちが先 | `lint` が空文字なら今のとおり | — |

## 設計の不足の取り込みと報告（`journal.py`・`mvv_decide.py`・`report_decide.py`）

満たす決定: 決定 6・7、受け入れ条件 7〜9・11、不変条件 I2

分け方の理由: 指摘の行を書き換える処理は `FindingJournal` に集める。例外の判定（保護の種類か、C・P の番号か）は行の値だけで決まる純粋な関数にし、取り込み（`apply_fix`）と `hold` の両方から呼ぶ。区分の集合への追加は、`mvv_decide.py` の定数 2 か所（`DEFERS`・`_SETTLED_DEFERS`）だけで済む。`finish_decide` の欠けと保留の判定は変えない（`_left_open` は `unresolved` だけを欠けに数え、`_held` は `defer_holds` を使うため）。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `apply_fix` | `journal.py` | 変更 | `apply_fix(items, handed, round_no, *, mvv=None) -> list[dict[str, Any]]`（シグネチャは同じ） | `design_gap` と 2 つの根拠の欄を取り込み、例外は人に問う区分へ置き換える |
| `_design_exception` | `journal.py` | 新設 | `_design_exception(row: Mapping[str, Any]) -> Optional[str]` | 行が決定 6 の例外に当たるなら、当たる理由（`protect` か番号）を返す |
| `hold` | `journal.py` | 新設 | `FindingJournal.hold(fid: str, reason: str, by: str) -> Optional[dict[str, Any]]` | `design_gap` の指摘を人に問う区分へ書き換える |
| `FindingJournal.replaced` | `journal.py` | 新設 | 欄 `replaced: list[str]` | 置き換えた指摘の id（呼び手が過程と `warnings` に出す） |
| `design_gap_key` | `report_decide.py` | 新設 | `design_gap_key(repo: str, origin_pr: int, fid: str) -> str` | 打ち直しで変わらない `<repo>#<元の PR>:<id>` |
| `design_gaps_of` | `report_decide.py` | 新設 | `design_gaps_of(findings, repo: str, origin_pr: int, current_pr: int, head: str) -> list[dict[str, Any]]` | `outputs.design_gaps` の配列を作る |
| `result_outputs` | `report_decide.py` | 変更 | `result_outputs(signed_off, tests, lint=None, design_gaps=()) -> dict[str, Any]` | `design_gaps`（無ければ空の配列）と `lint`（無ければ `None`）を必ず載せる |
| `_left_label` | `report_decide.py` | 変更 | シグネチャは同じ | `design_gap` の行は、指摘の id・当たる決定・固定の文だけを出す |
| `DEFER_DESIGN_GAP`・`DEFER_HUMAN`・`DEFERS`・`_SETTLED_DEFERS` | `mvv_decide.py` | 変更 | 定数 | `design_gap` を決めた区分（保留にしない）に入れる |
| `review_entry` | `mvv_decide.py` | 変更 | シグネチャは同じ | 指摘の行に出所 `origin` があれば、MVV の記録の行へ写す |

- `apply_fix`（変える前は `design_gap` を知らない区分として、区分の無い見送りにする）
  - `defer` が `design_gap` で、`_design_exception(row)` が真なら、行の `defer` を `DEFER_HUMAN` にし、`origin` を `design_gap` にし、id を `replaced` へ足す。`outputs.design_gaps` には載せない。
  - 例外でなく、`design_decision` と `design_missing` が両方とも空でなければ、`defer` を `design_gap` にして 2 つの欄を行へ残す。
  - 例外でなく、どちらかが空なら、見送りの理由（`reason`）を空にして区分を残さない（理由の無い見送りの欠け `skip_without_reason` になる。決定 6）。
- `_design_exception`: 行の `protect` が空でなければ `protect`。行の `mvv` が `[CP][1-9][0-9]*` に一致すれば、その番号。どちらでもなければ `None`。
- `hold`
  - 事前条件: `fid` の行があり、`defer` が `design_gap`。
  - 事後条件: 行の `defer` が `DEFER_HUMAN`、`held_by` が `by`、`origin` が `design_gap`、`hold_reason` が `reason`。条件に合わなければ `None` を返し、何も変えない。
- `design_gaps_of`: `defer` が `design_gap` の行だけを、`key`・`id`・`text`・`design_decision`・`design_missing`・`pr`（現在の PR）・`head` で並べる。`key` は元の PR の番号で作る（打ち直しで同じ指摘が同じ値になる）。

詳細設計で決めたこと:

- 例外の番号は、番号の形（`C` か `P` の後に正の整数）だけで見分ける。表の中の番号かどうかは、取り込みでは確かめない。`Value 5` のような MVV の項目は形が違うので例外に入らない。番号が表に無い値を誤って付けた指摘は、人に問う側に倒れる（承認を省かない側）ので、確かめを足さない。`mvv_material_decide.redlines` は文書を読む関数で、取り込みの純粋な関数から呼べない。
- `hold` の `reason` は修正担当の理由（`reason`）と別の欄 `hold_reason` に書く。`reason` を書き換えると、修正担当の見送りの記録が失われる。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `apply_fix` | `design_gap` の根拠の欄が空 | 修正担当の書き漏れ | `apply_fix` | 理由の無い見送りの欠け | 結果の `gaps` | 打ち直しで修正担当が書き直す |
| `apply_fix` | 例外に当たる指摘が `design_gap` で返る | 指示を守らなかった | `_design_exception` | 人に問う区分へ置き換え、過程の行と `warnings` に残す | `warnings` | 承認ゲートで人が見る |
| `hold` | 指摘が無い・`design_gap` でない | id の違い | `hold` | `None` | `invalid` | — |
| `design_gaps_of` | 行に根拠の欄が無い | 旧版の行 | 関数の中 | 空文字で載せる | — | — |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `apply_fix` | critical の `design_gap` が欠けにも保留にもならない | `protect` を持つ指摘・番号 `C2` の `mvv` を持つ指摘は人に問う区分になる。`Value 5` は例外にならない | 根拠の欄が空なら欠け |
| `hold` | 区分・`held_by`・`origin` が書かれる | 2 回目は `None` | 無い id は `None` |
| `design_gaps_of` | `key` が打ち直しで変わらない | 指摘が無ければ空の配列 | — |
| `result_outputs` | `design_gaps`・`lint` が必ず載る | 前の回の値が残らない | — |
| `_left_label` | 公開する欄に `design_missing`・指摘の本文が出ない | — | — |

## 承認ゲート（`checks.py`・`asking.py`・`github.py`）

満たす決定: 決定 6・7、受け入れ条件 8・11

分け方の理由: 検査は既存の検査の並び（`CHECKS_BY_GATE`）に 1 つ足す形にし、承認資料の欄は既存の欄の組み立てと同じ場所（`asking.py`）に置く。Issue の一覧は `GitHub` のページ送りの読み方（`issue_numbers`）に題を足した関数にする。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `MvvFacts` | `checks.py` | 変更 | 欄 `design_gap_holds: tuple[str, ...] = ()`・`design_gap_unread: bool = False` を足す | 出所 `design_gap` の保留と、一覧を読めなかったことの印 |
| `check_design_gap_holds` | `checks.py` | 新設 | `check_design_gap_holds(f: MvvFacts) -> Optional[str]` | 出所 `design_gap` の保留が 1 件でもあるか、一覧を読めなかったとき、省かない理由の固定の文を返す |
| `CHECKS_BY_GATE` | `checks.py` | 変更 | リリース承認ゲートの並びの末尾へ足す | 設計承認ゲートは `check_review_holds` が同じ保留を読む |
| `design_gap_lines` | `asking.py` | 新設 | `design_gap_lines(rows: Optional[Sequence[tuple[int, str]]]) -> list[str]` | 欄「開いている設計の不足」の行。読めなければ読めなかったことを書く |
| `titled_issues` | `github.py` | 新設 | `GitHub.titled_issues(labels: Sequence[str] = (), state: str = "OPEN") -> list[tuple[int, str]]` | ラベルと状態の Issue の（番号, 題）を、ページ送りですべて読む |

- `check_design_gap_holds`: 件数と、一覧を読めなかったことだけを固定の文で返す（指摘の本文は `check_review_holds` と同じく保留の欄にだけ置く）。
- `titled_issues`: `issue_numbers` と同じ件数の確かめ（`totalCount` と合わなければ `GitHubError`）と、ページ数の上限（`github.list-pages`）を使う。ページのクエリ（`github_pulls.ISSUE_PAGE`）へ `title` を足す。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `titled_issues` | 読んだ件数が合わない・ページの上限 | 読み込みの途中の変更・件数が多い | `titled_issues` | `GitHubError` を送る | 呼び手が読めなかったことにする | 承認資料を作り直すと再び読む |
| `design_gap_lines` | `rows` が `None`（読めなかった） | GitHub の失敗 | 呼び手（承認資料を作る側） | 欄に「読めなかった」と書き、`design_gap_unread` を真にして承認ゲートを MVV 判定で省かせない | 承認資料の欄 | 作り直して再試行できる |
| `check_design_gap_holds` | MVV の記録を読めない | 記録の壊れ | 既存の `review_holds` と同じ | 既存の保留と同じ扱い（省かない） | 既存と同じ | 既存と同じ |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `titled_issues` | `GitHub.issue_numbers`・`github_pulls.ISSUE_PAGE`・`issue_filter` | `sed -n 656,680p adapters/github.py` | 使う。同じページ送りの形で、クエリに `title` を足した関数にする。`issue_numbers` を変えず、別の関数にして既存の呼び手に影響しない |
| `check_design_gap_holds` | `check_review_holds` | `sed -n 149,155p progress/gate/checks.py` | 同じ形（件数の固定の文）で書く。入力の欄が違う |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `check_design_gap_holds` | 保留が 1 件で理由を返す | 保留 0 件で `None`。一覧を読めなければ理由を返す | — |
| `design_gap_lines` | 開いた Issue が番号と題で並ぶ | 0 件なら欄を出さない。閉じた Issue は並ばない | `None` なら読めなかったことが出る |
| `titled_issues` | 番号と題を返す | 次のページがある | 件数が合わなければ `GitHubError` |

## worker の作業 `review-fix` と工程のプランの起動（`worker.py`・`kinds.json`・`launch_scripts.py`・`units_invoke.py`・`invoke.py`）

満たす決定: 決定 3・9・10・11、受け入れ条件 1・10・12・19

分け方の理由: worker の規則文は 1 行だけにし、範囲の決まりの本文を写さない（決定 11）。起動の引数は、既定の起動を組む 3 つの場所（設計のプランと単位のプラン）で同じ値を足す。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `KIND_RULES["review-fix"]` | `core/worker.py` | 変更 | 定数 | 「入力 `brief` のファイルを読み、その範囲の決まりに従う」の 1 行 |
| `review-fix` の行 | `contracts/worker/kinds.json` | 変更 | 作業の表の行 | 作業種別「修正」・必須の入力 `branch`・`brief`・省ける入力 `unit_file` |
| `review_command` | `core/route/launch_scripts.py` | 変更 | `review_command(template_name: str, base: str, issues: Sequence[int] = (), lint_log_dir: str = "") -> list[str]` | 既定のレビューの起動へ `--issue` と `--lint-log-dir` を足す |
| `_review_command` | `progress/units_invoke.py` | 変更 | シグネチャは同じ | 既定の起動だけに、スプリントの課題の番号を足す |
| 設計・実装のプランの起動 | `progress/invoke.py` | 変更 | 呼び出しへ引数を足す | 同じ引数を既定の起動へ渡す |

- `review_command`: 変える前は `--base`・`--purpose` だけを足す。変えた後は、`issues` の各番号を `--issue <番号>`、`lint_log_dir` が空でなければ `--lint-log-dir <値>` として足す。`workflow.launch.review` で差し替えた起動には何も足さない（設定の説明に書く）。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `review-fix` の入力 | `brief` のファイルが無い | `brief` を打たずに頼んだ | `core/worker.py` の入力の検査（既存） | 今の必須の入力の欠けと同じ（`invalid`） | `invalid` | `brief` を打ってから頼み直す |
| `review_command` | `issues` が空 | 課題を持たない起動 | — | `--issue` を足さない | — | — |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `review_command` | 番号の数だけ `--issue` が並び、`--lint-log-dir` が足される | `issues` が空・`lint_log_dir` が空ならどちらも足さない | — |
| `_review_command` | 既定の起動にだけ足される | 設定の起動には触れない | — |
| `review-fix` | `brief` の入力が必須になる | `unit_file` は省ける | `brief` なしで `invalid` |

## 契約・設定・手順書

満たす決定: 決定 1〜12

触るもの（関数を持たない値と文書）と、この設計で決める中身だけを置く。

| ファイル | 変える中身 |
| --- | --- |
| `contracts/data/review-criteria.json` | `fixer_scope`（`code`・`design`）・`reviewer_scope`・`design_gap_howto` を足し、`defer` の説明に `design_gap` を足す |
| `contracts/limits/monitor.phase.fix.json`・`cross-review.test-fix-attempts.json` | `summary` を、cross-refactoring と cross-review の両方の修正の上限、テストと静的解析の両方の直しの回数と書き直す |
| `contracts/schemas/ndf-settings/review.schema.json` | `threat_scope`（省ける文字列）を足す |
| `contracts/schemas/io/cross-review.args.schema.json`・`cross-review.result.schema.json` | `run` の 4 つの引数、`brief`・`hold` の引数、`outputs.design_gaps`・`outputs.lint`、終わり方 `lint_failed` を足す |
| `docs/contracts/commands.md`・`ndf-settings.md` | 上のコマンドの入出力と、`workflow.launch.review` を差し替えたプロジェクトが `--issue`・`--round-pool` を自分で書く旨 |
| `.ndf/review.json` | このリポジトリの `threat_scope`（#2773 で決めた範囲）を足す。設定の書き換え（C7）は、この PR が通る既存の承認ゲートで人が見る |
| `skills/cross-review/SKILL.md`・`docs/02-fix-and-rotation.md`・`docs/03-rounds-and-tests.md`・`skills/development-workflow/references/parallel.md`・`agent-layers.md` | 設計の不足が返ったときの流れ・入れるバージョンの基準・`--issue`・`--design-doc`・`--scope-file` の渡し方・worker へ頼む前に `brief` を打つこと。例外に当たらないかを起票の前に読むこと |
| `docs/specifications/cross-review-fixer-sessions.md` | 会話の記録を状態ファイルへ残すことと区分の扱いへ書き直す |
| `docs/glossary/glossary.json`・`docs/glossary.md`・`docs/glossary/ndf-cross-review.md` | 設計書の「用語」の 5 語（設計の不足・脅威の範囲・PR の範囲・修正の入力・ラウンドの静的解析）を追加し、`ndf records glossary render` で作り直す |
