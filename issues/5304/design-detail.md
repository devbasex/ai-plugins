# cross-review の修正担当: 承認済みの設計の範囲で直し、静的解析を通した HEAD で終えるための詳細設計（#5304）

元の設計書: [issue-5304-design.md](design.md)。この文書は、設計書の構成要素と構造を、ファイルと関数の粒度へ下ろす。決定の中身と理由は設計書にあり、ここでは番号で指す。詳細設計で新しく決めたことには理由を添える。パスの起点は `plugins/ndf/src/ndf/`。

この設計で新設する関数は 20 個を超え、シグネチャを変える既存の関数もあるので、設計書に畳まず別ファイルに書く。

この文書は、次の語を設計書と同じ意味で使う（定義は設計書の「今の姿」の語の表・「用語」・決定 6・決定 10 にある）。

| 語 | 意味 |
| --- | --- |
| conductor・worker | conductor はスプリントの進行を取りまとめる AI で、cross-review を起動し、結果を読んで次を決める。worker は conductor から 1 つの作業を頼まれる AI |
| 相手役・席 | 相手役は、cross-review で指摘を挙げるレビュー担当の AI。同時に起動する 1 つ分を 1 席と呼ぶ |
| 責了 | ラウンドの上限に達したとき、直した側の責任でレビュー済みとして終える終わり方 |
| 欠け | 結果 JSON の `outputs.gaps` の 1 件。未解決の指摘や理由の無い見送り（`skip_without_reason`）など、残っている間は収束・責了にしないもの |
| MVV 判定・承認ゲートを MVV 判定で省く | MVV はプロジェクトの判断基準（使命・価値観と原則の表）。承認ゲートで AI の MVV 判定が「従う」で、ほかの確かめにも当たらないとき、人に問わずに通すこと。`pace` が `fast`・`auto` の進め方だけが省く |
| 保留 | 承認ゲートを MVV 判定で省かせず、人に問わせる見送り（`mvv_decide.defer_holds` が真になるもの） |
| MVV の記録 | 見送った指摘と保留を残す記録（`mvv-review`）。承認ゲートの判定が読む |
| C・P の番号・`protect` | C・P の番号は、NDF の共通原則の表（C<番号>）かプロジェクト MVV の表（P<番号>）の「必ず人の承認が要る操作」に当たると相手役が付けた番号（C7 は設定 `.ndf/` や指示書の書き換え）。`protect` は、秘密・認証認可・利用者のデータ・戻せない操作（指摘の基準 2）か人の安全に当たると付けた印で、種類は `review-criteria.json` の `kinds.protect`（`secret`・`authz`・`user_data`・`irreversible`・`safety`）である。どちらかを持つ指摘は、設計の不足として見送らせず人に問う |
| 人に問う区分と #5204 | 人に問う見送りの区分は、今は `needs_user` である。別の課題 #5204（見送りの区分を作り直す。承認済み・未実装）が入ると `gate` に替わる |
| ラウンドの区分（`round_pool`） | 修正担当の会話を続けてよい範囲を表す名前。工程の進行が工程を入り直すたびに変わり、同じ工程の打ち直しでは変わらない。見送りの区分とは別物である |
| ユニット・単位 | スプリントの作業を分けた 1 つの単位。単位の PR では、単位の範囲を `NDF_UNIT_FILE` で渡す |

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
  drive.py / drive_resume.py * / drive_tests.py / round_tests.py   ラウンドの流れ・再開と再利用・テストと静的解析の共有ループ
  rounds_decide.py / scope_decide.py / finish_decide.py   終わり方・再開・前回の結果
  journal.py / report_decide.py                     設計の不足の取り込みと報告
  store.py / resume_decide.py                       会話の記録の読み書き
domains/records/mvv_decide.py     見送りの区分
domains/records/mvv_gate.py       リリース承認ゲートへ保留と一覧の読み取りの失敗を渡す
core/route/lint.py                suite の実行と中断時の回収を 1 つの関数にまとめて公開する
progress/gate/checks.py・asking.py・adapters/github.py   承認ゲート
core/route/__init__.py・launch_scripts.py・progress/units_invoke.py・progress/invoke.py   工程のプランの起動と、レビューのステップの時間の上限
core/worker.py ・ contracts/worker/kinds.json   worker の作業 review-fix
```

依存の向き: `fix_brief` と `round_lint` は、`criteria_decide`・`round_tests`・`core/route/lint.py`・`core/issue_docs.py` へ向かう。この 2 つは、`crossreview` の上位（`drive`・`cli`）から呼ばれる。逆向きの依存は作らない。`round_tests` は `round_lint` を知らず、静的解析は呼び出しの関数（`LintStep`）として受け取る。循環は無い。

分け方の理由: 修正の入力は修正担当と worker の両方から呼ぶので、`fixer.py` に置かず新しいファイルにする（決定 1）。静的解析は `round_tests.py`（404 行）に足すと、テストの選び方と静的解析の実行が 1 つのファイルに混ざるので、別ファイルにする（決定 9）。`hold` の本体は新しいファイルを作らず、指摘の行を持つ `FindingJournal` の 1 メソッドにする（指摘の行を書き換える責務が 1 か所に残る）。

| パス | 種類 | 役割 1 文 | 依存する先 | クラスまたはモジュール | メソッドと最上位の関数 |
| --- | --- | --- | --- | --- | --- |
| `domains/crossreview/fix_brief.py` | 新設 | 修正の入力の行を組み、設計文書を探す | `criteria_decide`・`core/issue_docs`・`adapters/git` | `fix_brief` | `Docs`・`BriefArgs`・`BriefInput`・`BriefInvalid`・`find_docs`・`scope_lines`・`threat_lines`・`fixer_lines`・`reviewer_lines`・`inputs_hash` |
| `domains/crossreview/round_lint.py` | 新設 | 設定の静的解析を実行し、結果を判定して記録する | `round_tests`・`core/route/lint`・`testing/scoped` | `round_lint` | `Approved`・`Budget`・`LintNotRun`・`approved_suites`・`settings_digest`・`check`・`run_once`・`judge`・`as_executed`・`lint_record`・`write_pass` |
| `core/route/lint.py` | 変更 | suite の実行・中断時の回収・実行ディレクトリの割り当ての排他を、`_lint` と `round_lint` の両方から呼べる関数にする | — | `lint` | `run_tracked`（新設。`_lint` の 879 行目と 898〜904 行目を移す）・`_lint` |
| `domains/crossreview/fixer.py` | 変更 | 指示に修正の入力を入れ、上限を修正の工程の値にし、会話の記録を書く | `fix_brief`・`resume_decide` | `fixer` | `_fix_prompt`・`_fixer_launch`・`_launch_fixer`・`_defer_shape`（新設）・`_remember`（新設）・`run_fixer` |
| `domains/crossreview/reviewing.py` | 変更 | 相手役の指示へ PR の範囲と脅威の範囲を入れる | `fix_brief` | `reviewing` | `review_prompt` |
| `domains/crossreview/criteria_decide.py` | 変更 | 文の本文を表から返し、`threat_scope` を検証する。設計の PR では見送りの区分の説明から `design_gap` を除く | — | `criteria_decide` | `fixer_scope`・`reviewer_scope`・`design_gap_howto`・`threat_scope_of`（すべて新設）・`fixer_block`（引数 `design_pr` を足す） |
| `domains/crossreview/settings.py` | 変更 | `threat_scope` を信頼できる置き方のときだけ読む | `criteria_decide` | `settings` | `read_settings`・`ReviewSettings`・`RunConfig` の欄 |
| `domains/crossreview/cli_args.py` | 変更 | `run` へ引数を足し、`brief`・`hold` の引数を定義する | — | `cli_args` | `_run_parser`・`_brief_parser`（新設）・`_hold_parser`（新設） |
| `domains/crossreview/cli.py` | 変更 | `brief`・`hold` を実行し、`run` の設定へ修正の入力を詰める | `fix_brief`・`journal` | `cli` | `_brief_input`・`cmd_brief`・`cmd_hold`（すべて新設）・`_run_config` |
| `domains/crossreview/round_tests.py` | 変更 | テストの共有ループに静的解析の呼び出しを足し、選んだテストの 1 回の実行に共有の期限を設ける | — | `round_tests` | `run_round_tests`・`execute`・`Executed`・`Approved`（新設） |
| `domains/crossreview/drive_tests.py` | 変更 | 静的解析をテストと同じラウンドで実行して直させる | `round_lint` | `drive_tests` | `lint_settings`・`ensure_lint`・`lint_recorded`（すべて新設）・`_round_tests`・`_fix_tests`・`after_tests` |
| `domains/crossreview/drive.py` | 変更 | 起動時に会話の記録を読み、同期の後に設計文書を探し、前回の結果と静的解析の再開を判定する | `drive_tests`・`drive_resume` | `drive` | `_start`・`_reusable`・`_round_ranges`・`_prepare_round`・`_drive_rounds` |
| `domains/crossreview/drive_resume.py` | 新設 | 再開と前回の結果の再利用の経路を `drive.py` から移し、静的解析の再開を足す | `drive_tests`・`rounds_decide`・`scope_decide` | `drive_resume` | `tests_resume`（`drive._tests_resume` を移す）・`lint_resume`・`reuse`（再利用が選ばれた後の静的解析の確かめ） |
| `domains/crossreview/rounds_decide.py` | 変更 | 静的解析の結果を終わり方と再開の判定へ入れる | — | `rounds_decide` | `ending`・`lint_resume`（新設） |
| `domains/crossreview/scope_decide.py` | 変更 | 前回の結果を返す条件へ入力の照合を足す | — | `scope_decide` | `reusable_record` |
| `domains/crossreview/finish_decide.py` | 変更 | 終わり方 `lint_failed` を足す | — | `finish_decide` | `FINALS`・`_finish` |
| `domains/crossreview/journal.py` | 変更 | `design_gap` を取り込み、例外を人に問う区分へ置き換え、`hold` を行う | `mvv_decide` | `FindingJournal` | `apply_fix`・`hold`（新設）・`_design_exception`（新設） |
| `domains/crossreview/report_decide.py` | 変更 | `outputs.design_gaps`・`outputs.exception_holds`・`outputs.lint` を作り、公開する行を作る入口で `design_gap` の欄を絞る | — | `report_decide` | `design_gap_key`・`design_gaps_of`・`exception_holds_of`・`_gap_cells`・`public_decision`・`pending_holds_of`（すべて新設）・`result_outputs`・`_finding_rows` |
| `domains/crossreview/drive_mvv.py` | 変更 | MVV の記録を書くときに、`hold` が途中で止まった指摘の出所付きの行も書き、保存を確かめて終える | `mvv` | `drive_mvv` | `_record_mvv` |
| `domains/crossreview/store.py` | 変更 | 状態ファイルの `fixer_session` を読み書きできる形にする | — | `store` | 欄の定数 `FIXER_SESSION` |
| `domains/crossreview/resume_decide.py` | 変更 | 会話の記録の読み込みと、新しい会話の理由を足す | — | `resume_decide` | `choose`・`previous_of`・`record_of`（新設） |
| `domains/records/mvv_decide.py` | 変更 | 見送りの区分 `design_gap` を決めた区分に入れ、記録の行をまとめるキーと書き込みの重複の判定に、出所と `hold_uid` を足す | — | `mvv_decide` | `DEFER_DESIGN_GAP`・`DEFER_HUMAN`・`DEFERS`・`_SETTLED_DEFERS`・`review_entry`（`origin`・`hold_uid`・`protect` を記録の行へ写す）・`one_per_key` が使うキー・`review_recorded` |
| `progress/gate/answering.py`・`entry.py`・提示の記録 | 変更 | 承認資料に提示した保留の `hold_uid` を資料の識別子と一緒に保存する。回答の共通処理（`answering.answer`）で、確定の前に保留を照らし直し、人の承認の事象へ照合済みの `hold_uid` を保存する | `mvv_gate` | `answering`・`entry` | `answer`・`answered_holds`（新設） |
| `domains/release/record.py` | 変更 | 承認前の版上げの PR に収録する PR を、確定した空の範囲と確定できない場合を分けて返す | — | `record` | `gate_included`（新設） |
| `contracts/schemas/internal/mvv-validation.schema.json` | 変更 | MVV の記録の行に `origin`・`hold_uid`・`protect` を足す（`additionalProperties: false` なので、足さないと `record_review` の検証で書けない） | — | — | — |
| `progress/gate/checks.py` | 変更 | 出所 `design_gap` の保留が 1 件でもあれば、リリース承認ゲートを MVV 判定で省かない | — | `checks` | `check_design_gap_holds`（新設）・`MvvFacts` の欄 |
| `domains/records/mvv_gate.py` | 変更 | リリース承認ゲートで、今回の版に収録する PR の回答の無い出所 `design_gap` の保留と、保留の記録かラベル `design-gap` の一覧を確かめられなかったことを、`MvvFacts` とゲートの出力へ渡す。設計承認ゲートでは、引き継いだ保留を `review_holds` へ足す | `checks`・`adapters/github`・`domains/release/record` | `mvv_gate` | `release_gap_holds`（新設）・`_judge_pull` |
| `progress/gate/asking.py`・`adapters/github.py` | 変更 | 承認資料に「開いている設計の不足」の欄を足す | — | `asking`・`GitHub` | `design_gap_lines`・`GitHub.titled_issues`（どちらも新設） |
| `core/route/__init__.py`・`launch_scripts.py`・`progress/units_invoke.py`・`progress/invoke.py` | 変更 | 既定のレビューの起動へ `--issue` と `--lint-log-dir` を足し、レビューのステップの時間の上限を決める | — | `route`・`launch_scripts`・`units_invoke`・`invoke` | `review_launch`・`review_command`・`review_step_seconds`（新設）・`_review_value`・`_fill_review`・`_review_command` |
| `core/worker.py`・`contracts/worker/kinds.json` | 変更 | 作業 `review-fix` を足す | — | `worker` | `KIND_RULES`・`kinds.json` の行 |
| `progress/gate/entry.py` | 変更 | `ndf answer work` の起動口で、報告を初期化する前に `brief` のファイルを開いて確かめ、本文を起動指示の記述子にだけ入れる | — | `entry` | `_work_handoff`・`_brief_gap`（新設）・`_inputs_of` |
| 契約・設定・手順書・用語集 | 変更 | 値と文の本文を 1 か所に置く | — | — | 下の「契約・設定・手順書」の節 |

## 修正の入力（`fix_brief.py`）

満たす決定: 決定 1・2・3・5・11、受け入れ条件 1〜3・5・6・19・22、不変条件 I1

分け方の理由: 設計書は `fix_brief` を「純粋な関数」とする（決定 1）。探索（作業場所の `issues/` を読む）と行の組み立ては、同じファイルに置く。ただし不変条件 I1 が指すのは、行を組む `fixer_lines` と `reviewer_lines` である。この 2 つは、入力の値だけで決まる純粋な関数にする。探索の `find_docs` だけがファイルと git を読む。探索を `cli.py` に置くと `run` と `brief` で同じ処理が 2 か所に分かれ、`cli.py`（949 行）も大きくなる。設計書の「純粋な関数」の語は、行の組み立てに限る。

入力は 2 段で組む。引数と信頼する設定から決まる値（`BriefArgs`）は、PR を同期する前に `cli._run_config` が読む。作業場所を読む設計文書の探索は、同期で対象の HEAD を確定した後に `drive._start` が `find_docs` で行い、`BriefInput` を作って `_Run.brief` に置く。同期の前に探すと、リモートの PR に足された設計書が手元にまだ無く、修正担当へパスが渡らないためである。`brief` は同期をしないので、`cmd_brief` が呼んだ時点の作業場所を探す。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `Docs` | `fix_brief.py` | 新設 | `class Docs(NamedTuple): requirements: tuple[str, ...]; designs: tuple[str, ...]; blobs: Mapping[str, str] = {}; skipped: tuple[str, ...] = ()` | 見つかった要求仕様書と設計書の、作業場所からの相対パス（`/` 区切り）。`skipped` は、実装の PR が変えたので承認済みとして渡さなかったパス |
| `BriefArgs` | `fix_brief.py` | 新設 | `@dataclass(frozen=True) class BriefArgs: issues: tuple[int, ...] = (); design_docs: tuple[str, ...] = (); scope: str = ""; threat: str = ""; design_pr: bool = False` | 同期の前に決まる引数と設定の値 |
| `BriefInput` | `fix_brief.py` | 新設 | `@dataclass(frozen=True) class BriefInput: docs: Docs = Docs((), ()); scope: str = ""; threat: str = ""; design_pr: bool = False` | 修正の入力の値。読み取り専用の dataclass にし、`fixer.py` が使う `dataclasses.replace` で値を差し替えられる形にそろえる |
| `find_docs` | `fix_brief.py` | 新設 | `find_docs(g: git.Git, worktree: Path, base: str, args: BriefArgs) -> Docs` | `--issue` の番号の文書と `--design-doc` のパスを集め、範囲と承認済みかを確かめる |
| `scope_lines` | `fix_brief.py` | 新設 | `scope_lines(scope: str) -> list[str]` | 見出し「この PR の範囲」と本文。空なら空の並び |
| `threat_lines` | `fix_brief.py` | 新設 | `threat_lines(threat: str) -> list[str]` | 見出し「脅威の範囲」と本文。空なら空の並び |
| `fixer_lines` | `fix_brief.py` | 新設 | `fixer_lines(inp: BriefInput) -> list[str]` | 修正担当と worker へ渡す行の全体を、決まった順で返す |
| `reviewer_lines` | `fix_brief.py` | 新設 | `reviewer_lines(scope: str, threat: str, designs: Sequence[tuple[str, str]]) -> list[str]` | 相手役へ渡す範囲・脅威の行と、範囲を重くしない 1 文（`reviewer_scope(bool(designs))` の文）。`designs` は承認済みの設計の文書のパスと blob の組で、空でなければ見出し「承認済みの設計」の下にパスと blob を並べ、設計の外かはこの文書だけで判定させる |
| `inputs_hash` | `fix_brief.py` | 新設 | `inputs_hash(inp: BriefInput) -> dict[str, str]` | `scope`・`threat`・`design_docs`・`purpose`（`design_pr` から `design` か `code`）の sha256（前回の結果を返す条件と差分の起点の条件。決定 12） |
| `BriefInvalid` | `fix_brief.py` | 新設 | `class BriefInvalid(ValueError)` | 渡されたパスが使えない |

- `find_docs`
  - 事前条件: `worktree` は作業場所の根で、`run` では同期の後に呼ぶ。`args.issues` の要素は正の整数。`base` はマージ先（`--base`）。
  - 事後条件: 候補は、`issues/issue-<番号>-requirements.md`（`args.issues` の順）、`issues/` の直下の `*.md` のうち `core/issue_docs.design_issues` が返す番号の集合が `args.issues` と交わるもの（名前の昇順）、`args.design_docs`（渡された順）である。重複は先のものを残す。候補ごとに次の 2 つを確かめ、通ったものだけを `requirements` か `designs` に並べる。
    - 範囲の確かめ（自動の探索と明示の両方）: 作業場所から候補までのどの要素（`issues/` 自体を含む）もシンボリックリンクでなく、候補が通常ファイルで、`os.path.realpath` の結果が `os.path.realpath(worktree)` の下にあること。加えて、HEAD の木でその相対パスが通常ファイルの blob（モード `100644` か `100755`）として追跡されていること
    - 承認済みかの確かめ（実装の PR だけ。`args.design_pr` が偽）: `git merge-base <base> HEAD` のコミット（基点）と HEAD で、同じパスの blob の id が同じであること。Git の blob どうしで比べ、作業場所のファイルの中身は判定に使わない。一致しない（実装の PR が足したか変えた）候補は承認済みとして渡さず、`skipped` に入れる。設計の PR では、設計書そのものがレビューの対象なので確かめない
    - 渡す内容: 承認済みとした候補は、パスと一緒にその blob の id を `Docs` に持つ（`blobs`）。修正担当と worker への指示では、文書の内容を `git show <blob の id>` で読むよう書き、作業場所のファイルを読ませない。作業場所のファイルは、Git のインデックスや属性・フィルターの状態によっては、承認した blob と違うバイト列になりうるためである。PR の記録のコメントへ載せる見出しの照合（`report_decide._finding_rows`）も、作業場所のファイルではなくこの `blobs` の blob から読む
  - 副作用: `worktree/issues/` のディレクトリ一覧、候補の `lstat`、git の読み取り。git の起動回数は、候補が 1 つ以上あるときだけ、候補の数によらず計 3 回にする。基点は探索の前に `git merge-base` を 1 回だけ呼んで決め、HEAD と基点の blob の id は、候補のパスをまとめて渡した `git ls-tree -r <コミット> -- <パス>…` をコミットごとに 1 回ずつ呼んで得る。候補が空なら、基点の取得も木の読み取りもせず、空の `Docs` を返す。パスを 1 つも渡さない `git ls-tree -r HEAD --` は空を返さず木の全体を列挙する（このリポジトリでは 3827 件）ので、設計文書を指定しない起動で git を 3 回起動し、木を 2 回全件読むことになるためである
- `fixer_lines`: 並びは、設計文書の見出し（`docs` の `requirements`・`designs` が空でなければ。1 行に 1 つのパスと、その内容を読む `git show <blob の id>`。「承認済みの設計として扱い、内容はこのコマンドで読む」旨の 1 文。設計の PR では「レビューの対象の設計文書」の見出しにする）、`scope_lines`、`threat_lines`、`criteria_decide.fixer_scope(design_pr)`、`design_pr` が偽のときだけ `criteria_decide.design_gap_howto()` とする。`skipped` のパスは行に出さない。副作用は無い。

詳細設計で決めたこと:

- 設計文書の見出しは `docs` が空なら出さない（受け入れ条件 2。空の見出しを出さない）。パスは作業場所の相対にする。絶対パスにすると、修正担当と worker の作業場所が違うときに指すものが変わる。
- 承認済みの印は、マージ先との merge-base の blob と HEAD の blob が同じ文書にだけ付け、修正担当と worker に読ませるのもその blob である。作業場所のファイルを判定にも内容にも使わないのは、`.gitattributes` の改行の変換やフィルター、インデックスの状態によって、承認した blob と作業場所のバイト列の対応が保証されないためである。スプリントの実装の PR では、設計承認ゲートを通った設計書がスプリントのブランチ（マージ先）に既にあるので、一致する。実装の PR が足した設計書や変えた設計書は、人の承認を受けていないので、修正の許可の範囲に使わせない。`skipped` に入れたパスは `run` の `warnings` に `DOC_CHANGED_BY_PR` として載せ、conductor が気づけるようにする。
- 範囲の確かめで、作業場所の外を指すリンクや追跡されていないファイルを渡さない。PR の作成者がリンクを置くと、作業場所の外にある利用者の手元のファイルを修正担当や worker が読むことになるためである。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `find_docs` | `--design-doc` のパスが作業場所に無い・通常ファイルでない・途中にリンクがある・実体が作業場所の外にある・HEAD で通常ファイルとして追跡されていない | 渡し間違い・PR が置いたリンク | `find_docs` の中 | `BriefInvalid` を送る | `run` は同期の後に `invalid` で止める。`brief` も `invalid`（どちらも終了コード 2。`NDF_UNIT_FILE` の不正と同じ形） | 何も書かない。パスを直して再実行できる |
| `find_docs` | 自動で拾った候補が範囲の確かめに通らない（`issues/` 自体がリンクの場合を含む） | PR が置いたリンク | `find_docs` の中 | その候補を渡さず、`warnings` に `DOC_OUTSIDE` を載せる。止めない | 結果の `warnings` | — |
| `find_docs` | 実装の PR が設計文書を足したか変えた | 承認を受けていない設計 | `find_docs` の中 | 承認済みとして渡さず `skipped` に入れる。`--design-doc` で渡したパスも同じ扱い | 結果の `warnings` の `DOC_CHANGED_BY_PR` | — |
| `find_docs` | `issues/` が無い・番号の文書が無い | 設計文書を作らない課題 | `find_docs` の中 | 止めずに、見つかったものだけ返す（受け入れ条件 2） | 出力なし | — |
| `fixer_lines` | 文の本文の取得で表のキーが無い | 契約ファイルの壊れ | `criteria_decide` の取得関数 | `KeyError` をそのまま送る（契約が壊れたまま進めない） | 実行時の例外。テストで落ちる | 契約を直して再実行 |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `find_docs` | 要求仕様書・設計書・詳細設計書・分けた設計書が拾われ、`--design-doc` のパスが後ろに並ぶ。承認済みの文書は blob の id と一緒に返る。候補が 1 件以上なら、何件でも git の起動回数が同じ。候補が 0 件なら git を起動せず空の `Docs` を返す | 番号の一部（`78` と `178`）を拾わない。同じパスが 2 回渡されても 1 回。実装の PR が変えた設計書は `skipped` に入り、設計の PR では入らない。`.gitattributes` で改行を変換する設計書も、変えていなければ承認済みになる。作業場所のファイルだけを書き換えても、渡る内容は承認した blob のまま | 作業場所の外のパス・存在しないパス・外を指すリンク（明示）が `BriefInvalid`。`issues/` 自体が外を指すリンクなら自動の候補を 1 つも返さない |
| `fixer_lines` | 実装の PR と設計の PR で直してよい範囲の文が違う。同じ入力で `brief` の出力と一致する（I1） | `docs` が空なら見出しが出ない。`scope`・`threat` が空白だけなら出ない | — |
| `reviewer_lines` | 範囲・脅威の行と、範囲を重くしない 1 文が入る。`designs` が空なら 1 文に「承認済みの設計の外」が入らず、文書の一覧も出ない。空でなければ、修正担当と同じパスと blob が並び、1 文はその文書だけを基準にする。どちらでも、PR が起こす既存の動作の退行を通常の重要度で挙げる文が入る。例外の文に `protect` の 5 つの種類（人の安全 `safety` を含む）と C・P の番号が入り、人の安全だけに当たる範囲の外の指摘も重要度を下げない例外に含まれる | 両方が空でも 1 文は入る | — |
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
| `reviewer_scope` | `criteria_decide.py` | 新設 | `reviewer_scope(with_design: bool) -> str` | 範囲の外の指摘を critical・major にしない 1 文（`with_design` が真＝承認済みの設計の文書を渡せた実装の PR のときだけ「下に挙げた承認済みの設計の外」を範囲の基準に含める。設計の PR と設計が見つからない PR では PR の範囲だけ）と、PR の変更が起こす既存の動作の退行は通常の重要度で挙げる 1 文と、範囲によらず重要度を下げない 2 つの例外（`protect` の指摘と C・P の番号の指摘）。`protect` の例外の文は、人の安全（`safety`）を含む 5 つの種類を名前で挙げる |
| `design_gap_howto` | `criteria_decide.py` | 新設 | `design_gap_howto() -> str` | 設計の不足の返し方と、例外を人に問う区分で返す書き方 |
| `threat_scope_of` | `criteria_decide.py` | 新設 | `threat_scope_of(raw: Mapping[str, Any], where: str) -> str` | `threat_scope` を検証して返す。無ければ空文字 |
| `read_settings` | `settings.py` | 変更 | `read_settings(main: Path, worktree: Path, defaults: bool = True) -> ReviewSettings`（シグネチャは同じ） | `threat_scope` を、信頼できる置き方のときだけ読む |
| `ReviewSettings` | `settings.py` | 変更 | 欄 `threat_scope: str = ""`・`threat_ignored: bool = False` を足す | 読んだ値と、読まなかったことの印 |
| `RunConfig` | `settings.py` | 変更 | 欄 `brief_args: fix_brief.BriefArgs = BriefArgs()`・`lint_log_dir: str = ""` を足す | 起動の入力（設計文書の探索の結果は持たない） |
| `outside_checkout` | `settings.py` | 変更 | シグネチャは同じ | 状態の保存先と同じ規則で、`lint_log_dir` も同期の前に実体のパスへ置き換え、作業場所の中なら止める |
| `_brief_input` | `cli.py` | 新設 | `_brief_input(args: argparse.Namespace, threat: str, design_pr: bool) -> fix_brief.BriefArgs` | `--scope-file` を読み、`--issue`・`--design-doc` と合わせて同期の前の入力を作る（作業場所は読まない） |
| `cmd_brief` | `cli.py` | 新設 | `cmd_brief(args: argparse.Namespace) -> int` | `find_docs` で探して修正の入力をファイルへ書き、パスを `outputs.brief` で返す。マージ先は `--base`、無ければ `--pr` の PR のマージ先から決める |
| `cmd_hold` | `cli.py` | 新設 | `cmd_hold(args: argparse.Namespace) -> int` | 設計の不足の指摘を人に問う区分へ渡す。途中で止まった引き渡しは続きから終える |
| `_run_config` | `cli.py` | 変更 | シグネチャは同じ | `brief_args`・`lint_log_dir` を詰め、`threat_ignored` を警告の元にする。信頼する設定（`threat_scope`）は今のとおり同期の前に読む |

- `threat_scope_of`
  - 事前条件: `raw` は `review.json` を読んだ辞書。
  - 事後条件: キーが無ければ空文字。文字列なら前後の空白を除いた値。文字列でない値は `ReviewDeclInvalid`。
- `read_settings`（変える前は `threat_scope` を読まない）
  - 事後条件: `.ndf` か `review.json` がシンボリックリンクのとき、またはたどった先の実体が `worktree` の中にあるときは、`threat_scope` の値も形も検証しない。このとき `threat_ignored` を真にして空文字を返す。そうでなければ `threat_scope_of` の値を返す。
- `cmd_brief`
  - 事前条件: `--out` の親ディレクトリが書ける場所。
  - `--out` に既にある項目の扱い: 上書きも削除もしない。扱いは次の 2 つに分かれる。
    - 中身がこれから書く内容と 1 バイトも違わない通常のファイルで、ほかの利用者が書き換えも差し替えもできなければ、何も書かずに成功とし、`outputs.brief` にそのパスを返す。ファイルを書いた後に結果 JSON を受け取れなかったときも、同じ引数で再実行すれば続きへ進める。中身が同じなので、誰が置いたファイルかは確かめなくてよい
    - それ以外（中身の違うファイル・リンク・ディレクトリなど）は `invalid` で止める。`cmd_brief` が前に書いたファイルでも、設計文書や範囲が変わって中身が違えば止まるので、別のパスを渡す。`--scope-file` や設計文書と同じパスを渡したときも、ここで止まる
  - `--out` の場所の確かめ: ほかの利用者が `--out` のファイルを差し替えられる場所なら、何も作らずに `invalid` で止める。
  - 事後条件: `--out` のファイルは、先頭の行 `<!-- ndf-cross-review-brief -->` と見出し行（`PR #<番号> の修正の入力`）の次に、`fix_brief.fixer_lines` の出力と同じ行を持つ。新しく書くときは、実行した利用者だけが読み書きできる一時ディレクトリで書き終えてから、`--out` の名前で公開する。公開する直前に `--out` の名前が使われていれば、公開せずに上の「既にある項目の扱い」に従う。
  - 副作用: `--out` のファイルを書く（同じ中身のファイルが既にあれば書かない）。
  - マージ先の決め方: `find_docs` に渡す `base` は、`--base` があればその値（`run` と同じ意味）。無ければ `--pr` の PR のマージ先のブランチ（`gh pr view --json baseRefName` と同じ読み方）を、`run` と同じリモートで `<リモート>/<ブランチ>` にする。どちらも決まらなければ `invalid` で止める。既定のブランチは使わない。スプリントのブランチ宛ての実装の PR では、既定のブランチを基点にすると、設計承認ゲートを通った設計書が「PR が足した文書」に見えて落ちるためである
  - マージ先のコミットの取得: リモートの先頭の SHA を照会し、そのコミットが手元に無いときだけ取得する。`brief` は、マージ先を取得する `run` と同じ作業場所で実行するので、ふつうは手元にある。手元にあれば git の起動は照会と確認の 2 回で済み、無ければ取得が加わる。確かめずにいつも取得する案は、手元にあるときに `git fetch` が子の `git rev-list` も起動して 3 回になるので採らない
- `cmd_hold`
  - 状態の保存先: `--state-dir` を `run` と同じ意味で受け取り、`cli._state_session` へ渡す。省くと `_state_session` は既定の保存先を開く。元のレビューを `--state-dir` 付きで実行した工程では、conductor が同じ値を渡す（最初の実行でも中断からの再開でも同じ保存先）。違う保存先を開くと元の指摘が見つからず、`invalid` になる
  - 対象リポジトリの照合: 開いた状態ファイルの対象リポジトリと今回の対象（`--repo`。省けば `run` と同じく作業場所のリモートから決めた値）を、指摘を読む前に `run` の `_run_locked` と同じ規則（大文字と小文字を区別しない比較）で照らす。違えば、状態ファイルにも MVV の記録にも書かずに `invalid`（「`--repo` と状態ファイルの対象が違う。別のリポジトリのレビューは別の `--state-dir` を指定する」）で止まる。初回の `hold` も `pending` からの再開も、手順 (0) の打ち直しの判定も、この照合の後に行う。PR の番号と指摘の id は別のリポジトリでも重なるので、照らさないと別のリポジトリのレビューの指摘を保留へ書き換えるためである
  - 事前条件: 指摘が状態ファイルにあり、`defer` が `design_gap` か、前回の `hold` が途中で止まった印（`hold_state` が `pending`）を持つ。
  - 手順:
    - (0) 指摘の `hold_state` が `done` で、保存した対象（`hold_target`）と `--reason`・`--by` が今回の引数と一致し、MVV の記録に出所付きの行（同じ `hold_uid`）が保存済みなら、状態を変えずに完了したときと同じ結果を返す。完了の直後に応答だけを受け取れなかった `hold` を、同じ引数で打ち直して成功を確かめられるようにするためである。一致しなければ `invalid`
    - (1) 指摘の `hold_state` が `pending` なら、この手順を飛ばして (2) から始める（`FindingJournal.hold` を呼ばない）。そうでなければ、`FindingJournal.hold` で指摘を書き換え、`hold_uid` を振り、対象リポジトリ・PR・その時点の HEAD を `hold_target` に保存し、`hold_state` を `pending` にして保存する。`hold` が `None` を返せば `invalid` で止まる
    - (2) MVV の記録に、出所 `design_gap` の保留の行があるかを `mvv.review_rows` で探す。照らすのは、`hold_target` の対象リポジトリ・PR・HEAD と、`hold_uid`・出所である。無ければ、先に保留の理由を保留の理由の保存先（「承認ゲート」の「保留の理由の保存先」）へ書き、続けて `mvv.record_review` で、`hold_target` の値を対象として行を書く（今の PR の HEAD ではない）
    - (3) 書いた後に (2) と同じ 5 つで MVV の記録を読み直し、出所 `design_gap` の行が保存されているのを確かめる。続けて、保留の PR の状態を読み、マージ済みなら承認済みの版上げの PR の承認を取り消す（「承認ゲート」の「マージ済みの PR の保留と、承認済みの版上げの PR」）。ここまで終えたときだけ、`hold_state` を `done` にして保存する。`record_review` が返す `ReviewWrite` の `missing` が空で `cause` が `None` であることは前提として確かめるが、それだけでは完了としない
  - 事後条件: 状態ファイルの指摘の `defer` が人に問う区分（`mvv_decide.DEFER_HUMAN`）になり、`held_by` と `hold_state: done` が書かれ、MVV の記録に出所 `design_gap` の保留の行がちょうど 1 行ある。結果を出し直すので、`outputs.design_gaps` にその指摘は載らない。
  - 出力: 完了した結果の `outputs.hold` に、`hold_uid` と元の対象（`hold_target` の `repo`・`pr`・`head`）を返す。手順 (0) の完了済みの打ち直しでも、保存した同じ値を返す。conductor は、保留を同じバージョンの設計の PR へ引き継ぐとき、この `hold_uid` を設計書の印（「承認ゲート」の `design_gate_holds`）に書く。状態ファイルを読ませずに、通常のコマンドの出力だけで印に書く値が得られるようにするためである。
  - 副作用: 状態ファイル（ロックを取って書く）・MVV の記録・結果 JSON。

詳細設計で決めたこと:

- 人に問う区分の名前は `mvv_decide.DEFER_HUMAN` の 1 か所に置き、今の値は `needs_user` とする。#5204 の実装は、この 1 行を `gate` に替える。`journal.py` の置き換えと `hold` が同じ定数を読むので、#5204 の前後で直す所が 1 つで済む（決定 6 の表）。
- `--lint-log-dir` の境界は状態の保存先と同じにする。合格の記録の置き場を PR が変えられる場所に置くと、PR 側が合格の記録を置き、後の `lint-reviewed` に静的解析を省かせられるためである。
- `cmd_brief` の `--pr` は、出力の見出しと、`--base` を省いたときのマージ先の取得に使う。`fixer_lines` の本文には PR の番号を入れないので、修正担当への指示と一致する（I1）。
- `cmd_hold` の MVV の記録は、`drive_mvv._record_mvv` が呼ぶ `mvv.record_review` を、`hold` した指摘 1 件の行で呼ぶ。MVV のスナップショットは `run` と同じ読み方で作る。
- 出所付きの行は、`hold_uid` ごとに別の行として残す。これまでの `mvv._review_rows_of` は、本文から作るキーで `md.one_per_key` に 1 行へまとめ、書き込みの重複の判定（`mvv_decide.review_recorded`）は同じキーの最新の行と比べていた。この仕組みのままでは、同じ文面で対象や根拠が違う 2 つの保留の一方が省かれ、リリース承認者の資料から抜ける。そこで次のようにする。
  - まとめるキー: `hold_uid` を持つ行は、本文から作るキーに `hold_uid` を足したキーでまとめる。`hold_uid` の無い通常の指摘の行は、今のキーのままにする（通常の指摘をまとめる規則は変えない）
  - 重複の判定: `review_recorded` が探す「同じキーの最新の行」も、上のキーで引く。比べる欄（`_REVIEW_STATE`）にも出所 `origin` と `hold_uid` を足す。出所だけを足すと、同じ HEAD の通常の保留が先に記録されている場合の省きは防げるが、別の `hold_uid` を持つ同じ文面の行は同じキーにまとまって省かれる
  - 確かめ: 別の `hold_uid` を持つ同じ文面の 2 行が、1 回の書き込みで渡された場合と、別々の書き込みで渡された場合の両方で残る。同じ `hold_uid` の行を 2 回書くと 1 行だけ残る。`hold_uid` の無い同じ文面の通常の指摘は、今のとおり 1 行にまとまる
- `hold_state` が `pending` の指摘は、`done` になるまで、結果の `outputs.pending_holds`（`key`・`id`・`pr`・`head`・`hold_uid`）に載る。`outputs.design_gaps` からは消えるので、交代した conductor もこの欄から打ち直す指摘を特定できる。次の `run` も、MVV の記録を書く処理（`drive_mvv._record_mvv`）で `pending` の指摘の出所付きの行を書き、(3) と同じ確かめが通れば `done` にする。このとき、ほかの行に使う `run.ref.current_pr` と `run.sent`（今回の HEAD）ではなく、指摘の `hold_target` を対象に使う。`hold` が止まった後に PR へコミットが積まれても、元の対象の保留として確定する。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_brief_input` | `--scope-file` を読めない | パス違い・権限 | `_brief_input` | `invalid` で止める。範囲なしでレビューを始めない | `invalid`（終了コード 2） | 何も書かない。再実行できる |
| `find_docs` | `fix_brief.BriefInvalid` | `--design-doc` の不正 | `drive._start`（同期の後）・`cmd_brief` | `invalid` で止める | `invalid`（終了コード 2） | 同上 |
| `outside_checkout` | `--lint-log-dir` の実体が作業場所の中にある | PR が書き換えられる場所の指定・リンク | `outside_checkout`（同期の前） | `precondition` で止める（状態の保存先と同じ）。以降は確かめた実体のパスだけで実行ディレクトリを作り、合格の記録を書き、照らし合わせる | `precondition` | 作業場所の外のパスを渡して再実行 |
| `threat_scope_of` | 値が文字列でない | 設定の書き間違い | `read_settings` | `ReviewDeclInvalid`（今の設定の不正と同じ） | 今の設定の不正と同じ | 設定を直して再実行 |
| `read_settings` | リンクか作業場所の中の実体 | PR が書き換えられる置き方 | `read_settings` | 値を読まず `threat_ignored`。`drive._start` が `warnings` に `THREAT_IGNORED` を載せる | 結果の `warnings` | 再実行しても同じ（置き方を直す） |
| `cmd_brief` | `.ndf/review.json` が壊れている | 設定の不正 | `cmd_brief` | `invalid` | `invalid`（終了コード 2） | 設定を直して再実行 |
| `cmd_brief` | マージ先を決められない（`--base` が無く、PR のマージ先も読めない） | 引数の不足・GitHub の失敗 | `cmd_brief` | `invalid`。既定のブランチで代えない | `invalid`（終了コード 2） | `--base` を渡して再実行 |
| `cmd_brief` | `--out` を書けない | 権限・空き容量 | `cmd_brief` | `stopped`（`io`） | 終了コード 1 | 再実行できる |
| `cmd_brief` | `--out` に中身の違うファイル・リンク・ディレクトリが既にあるか、ほかの利用者が差し替えられる場所 | 渡し間違い・入力が変わった後の同じパスでの再実行 | `cmd_brief` がファイルを公開するとき | `invalid`。書かない | 終了コード 2 | 別のパスを渡して再実行できる |
| `cmd_hold` | 指摘が無い・`design_gap` でも `pending` でもない・`done` だが対象か理由が違う | id の違い・別の引数での打ち直し | 手順 (0)・(1)（`pending` の指摘には `hold` を呼ばない） | `invalid` | 終了コード 2 | 何も書かない |
| `cmd_hold` | 開いた状態ファイルの対象リポジトリが今回の対象と違う | 別のリポジトリの `--state-dir` を指定した | 指摘を読む前（初回・再開・打ち直しのどれでも） | `invalid` | 終了コード 2 | 何も書かない。正しい `--state-dir` で再実行する |
| `cmd_hold` | 行を書いた後に PR を読めない・版上げの PR を確定できない・承認の取り消しを書けない | GitHub の失敗 | 手順 (3) | `stopped`（`io`）。`hold_state` は `pending` のまま。保留の行は書いてあるので、手元の提示と回答はこの保留を読む | 終了コード 1 | 同じ引数で再実行すると、PR の状態の確かめと取り消しだけをやり直す。取り消しは重ねて書かない |
| `cmd_hold` | 保留の PR を収録した版上げの PR が既にマージされている | リリースの後に見つかった指摘 | 手順 (3) | 保留を残し `stopped`（`precondition`） | 終了コード 1 | conductor が人に問う |
| `cmd_hold` | 状態ファイルを書けない | 権限・空き容量 | 手順 (1) | `stopped`（`io`） | 終了コード 1。conductor は先へ進めず人に問う（決定 6） | 何も変わらないので、同じ引数で再実行できる |
| `cmd_hold` | MVV の記録を書けない（例外か、`ReviewWrite` の `missing` が空でないか `cause` がある）・書いた後に出所付きの行が読めない | 権限・空き容量・記録の壊れ・重複の判定で省かれた | 手順 (2)・(3) | `stopped`（`io`）。`hold_state` は `pending` のまま残し、結果の `outputs.pending_holds` に載せる | 終了コード 1。conductor は先へ進めず人に問う | 同じ引数で再実行すると、手順 (2) から続ける |
| `cmd_hold` | 手順 (1) と (3) の間でプロセスが止まった | 中断・強制終了 | 次の `cmd_hold` か次の `run` が `pending` を見つける | 手順 (2) から続ける。MVV の記録に出所付きの行が既にあれば書き足さない | `outputs.pending_holds` と次の実行の結果 | 同じ引数で再実行できる。次の `run` でも終わる |

詳細設計で決めたこと: `cmd_hold` は、状態ファイルに途中の印（`hold_state: pending`）を先に残し、MVV の記録を確かめてから `done` にする。元に戻す方式では、間でプロセスが止まると戻す処理が走らず、区分だけが変わった指摘が残る。その指摘は `design_gap` でないので `hold` を打ち直せず、`outputs.design_gaps` からも消える。途中の印を残せば、打ち直しで続きから終えられる。`record_review` は書けなかった行を例外でなく `ReviewWrite.missing` と `cause` で返すので、例外の有無だけでは完了と判定しない。`pending` の指摘も `DEFER_HUMAN` なので、MVV の記録が書けるまでの間も、状態ファイルの上では保留に数える。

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
| `cmd_brief` | `run` の指示と同じ行が出る（設計の PR と実装の PR）。スプリントのブランチ宛ての実装の PR で、`--base` 無しでも PR のマージ先から設計書を承認済みとして渡す | `--issue` なし。同じ入力で同じ `--out` へ再実行すると、ファイルを変えずに成功する | `--scope-file` が読めない・`--out` が書けない・`--out` に中身の違うファイルかリンクかディレクトリがある・ほかの利用者が `--out` を差し替えられる場所で `invalid` か `stopped`、元のファイルが変わらない |
| `cmd_hold` | `--state-dir` を付けて実行した `run` の指摘を、同じ `--state-dir` を渡した `hold` が見つけ、最初の実行と再開の両方で同じ保存先を使う。区分が変わり MVV の記録に出所付きの行が書かれ、`design_gaps` から外れる。`outputs.hold` に `hold_uid` と元の対象が返る | 終えた指摘へ同じ引数の 2 回目の `hold` は、状態を変えずに同じ結果（同じ `hold_uid` と対象）を返す。同じ文面で別の `hold_uid` の保留を 2 回 `hold` すると、MVV の記録に 2 行残る。違う理由か対象では `invalid`。PR にコミットが積まれた後に `run` が `pending` を終えると、`hold_target` の元の PR・HEAD で行が書かれて `done` になる。同じ HEAD の通常の保留が先に記録されていても、出所付きの行が書かれる | MVV の記録が書けない（`ReviewWrite.missing` が空でない）と `pending` が残って `outputs.pending_holds` に載り、`cmd_hold` の打ち直しか次の `run` で MVV の行が 1 行だけ書かれて `done` になる。手順 (1) の後に止めた場合も同じ。PR の番号と指摘の id が同じ別のリポジトリの状態を `--state-dir` で開くと、初回でも再開でも書き込みの前に `invalid` で止まり、どちらの状態ファイルも MVV の記録も変わらない |

## 相手役への指示（`reviewing.py`）

満たす決定: 決定 2・4・5、受け入れ条件 3・4・6

分け方の理由: 相手役への文は `reviewing.review_prompt` が組む責務のままにし、行の中身は `fix_brief.reviewer_lines` に任せる（見出しと脅威の文を修正担当とそろえる。決定 1）。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `review_prompt` | `reviewing.py` | 変更 | `review_prompt(run, round_no, prep, remarks=None) -> str`（シグネチャは同じ） | 単位の範囲の次に、PR の範囲・脅威の範囲・範囲を重くしない 1 文を入れる |

- `review_prompt`: 変える前は、指摘の基準・単位の範囲・文書の基準だけを並べる。変えた後は `fix_brief.reviewer_lines(run.brief.scope, run.brief.threat, designs)` の行を、単位の範囲（`unit_block`）の直後に足す。`designs` は、修正担当と同じ `Docs`（`run.brief.docs`）の設計文書のパスと、その blob（`run.brief.docs.blobs`）の組である。設計の PR（`--purpose design`）では空にする。`--design-doc` で渡した文書や複数の設計書も、修正担当に渡したものと同じ組で並ぶ。相手役は、並んだ文書に基づいて設計の外かを判定できる場合にだけ重要度を下げる（設計書の決定 5）。副作用は無い。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `review_prompt` | 文の本文を取得できない | 契約ファイルの壊れ | `criteria_decide` の取得関数 | 例外をそのまま送る（相手役を起動しない） | 実行時の例外 | 再実行できる |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `review_prompt` | 承認済みの設計を渡せた実装の PR では、PR の範囲と設計の外の指摘を critical・major にしない 1 文が入る。PR が起こす既存の動作の退行は通常の重要度で挙げる文、`protect` の指摘（指摘の基準 2）と必ず人の承認が要る操作の指摘は重要度を下げない文も入る | 設計の PR と、設計文書が見つからない PR では、1 文が PR の範囲だけを基準にし、「設計の外」を含まない。ユニットの PR では単位の範囲と並んで入る。`scope`・`threat` が空でも 1 文は入る | — |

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

- `_fix_prompt`: 変える前は、指示に設計文書・PR の範囲・脅威の範囲が無く、結果の形の `defer` は 3 つだけである。変えた後は、`criteria_decide.fixer_block(design_pr)` の次、`unit_block` の前に `fix_brief.fixer_lines(run.brief)` の行を入れる。`run.brief` は `drive._start` が同期の後に作った `BriefInput` で、`design_pr` には `run.cfg.every_section` が入っている。結果の形へは、 `_defer_shape(design_pr)` の文字列と、設計の PR でないときだけ `design_decision`・`design_missing` を足す。2 つの欄は、`design_gap` では必須、人に問う区分では設計の不足を例外として返すときに書く、と結果の形に書く（`journal.apply_fix` の取り込みと同じ条件）。`fixer_block`・`_defer_shape`・`apply_fix` は、同じ値 `run.cfg.every_section` で設計の PR かを決める。
- `criteria_decide.fixer_block(design_pr)`: 変える前は、`review-criteria.json` の共通の `defer` の本文をそのまま読む。変えた後は、`design_pr` が真なら、`defer` の本文から `design_gap` の説明の文を除いて返す（`defer` の説明の中で `design_gap` の文を独立した項目に分けて置き、項目ごとに除けるようにする）。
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
| `_fix_prompt` | 修正の入力の行と `design_gap` の選択肢が入る | 設計の PR は、結果の形と `fixer_block` の見送りの説明のどちらにも `design_gap` が無い | — |

## ラウンドの静的解析（`round_lint.py`・`round_tests.py`・`drive_tests.py`）

満たす決定: 決定 9、受け入れ条件 13〜15・20、不変条件 I3

分け方の理由: テストの共有ループ（試す回数 `cross-review.test-fix-attempts` の数え）は、`round_tests.run_round_tests` が持つ。そこで、静的解析をそのループに差し込む（回数を 2 か所で数えない。決定 9 の「共有」）。実行・判定・記録は `round_lint.py` に分け、`round_tests` は呼び出しの関数 `LintStep` だけを受け取る。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `Approved` | `round_lint.py` | 新設 | `class Approved(NamedTuple): suites: tuple[scoped.LintSuite, ...]; bounds: lint.LintBounds` | マージ先から読んだ静的解析の設定 |
| `Budget` | `round_lint.py` | 新設 | `class Budget: used: float = 0.0` と `left() -> float`・`spend(seconds: float) -> None` | 1 ラウンドの静的解析（`check` の全体。合格の鍵の準備と結果の保存を含む）に使った時間の合計。残りは `lint.step_budget()` から合計を引いた値。修正担当と関連テストの時間は数えない |
| `LintNotRun` | `round_lint.py` | 新設 | `class LintNotRun(Exception)`（`cause`・`detail`・`ran` を持つ） | 止める suite を最後まで実行できなかった |
| `approved_suites` | `round_lint.py` | 新設 | `approved_suites(test: Mapping[str, Any]) -> Approved` | `round_tests.approved_tests` が読んだマージ先の `test` のセクションから、静的解析の設定を取り出す（純粋。Git を起動しない） |
| `settings_digest` | `round_lint.py` | 新設 | `settings_digest(a: Approved, secret: Optional[bytes], env_allow: Sequence[str]) -> Optional[str]` | suite の名前とコマンドの組と上限、止めない suite の集合（`test.lint_advisory_suites`）、子へ足す環境変数の名前（`lint.env_policy`）の HMAC。`secret` は合格の記録と同じキー（`lint.stamp_secret`）。コマンドは認証情報を含みうるので、記録を読める人が候補と照らし合わせられるキーの無いハッシュにしない。キーが無ければ None で、前の記録と同じ設定とは見なさない |
| `check` | `round_lint.py` | 新設 | `check(run: LintRun, a: Approved, budget: Budget, local_ok: bool) -> Checked` | 静的解析の唯一の入口。`local_ok` が偽なら suite を起動せず `untrusted` を返す。真なら、実行の前に作業場所の木（`lint.tree_state`）を読んで合格の鍵を決め、`run_once` を呼んで `judge` する |
| `run_once` | `round_lint.py` | 新設 | `run_once(run: LintRun, a: Approved, deadline: float) -> lint.Tracked` | `lint.run_tracked` を 1 回呼ぶ（`check` からだけ呼ぶ） |
| `judge` | `round_lint.py` | 新設 | `judge(ran: Sequence[lint.Ran], a: Approved) -> Judged` | 結果を `passed`・`failed`・`not_run` に分ける（純粋） |
| `as_executed` | `round_lint.py` | 新設 | `as_executed(ran: Sequence[lint.Ran], head: str) -> list[round_tests.Executed]` | 落ちた suite を、出力の末尾つきでテストの失敗と同じ形にする |
| `lint_record` | `round_lint.py` | 新設 | `lint_record(status: str, head: str, digest: Optional[str], ran: Sequence[lint.Ran], attempts: int) -> dict[str, Any]` | `rounds[].lint` の記録（純粋）。`digest` は `settings_digest` の値で、None なら `settings` に null を書く |
| `write_pass` | `round_lint.py` | 新設 | `write_pass(run: LintRun, key: lint.Key, ran: Sequence[lint.Ran], run_dir: Path, deadline: float) -> None` | すべて通った回に、push の前の静的解析と同じ形の suite の結果（`lint.json`）と合格の記録を書く |
| `run_tracked` | `core/route/lint.py` | 新設 | `run_tracked(log_dir: Path, cwd: Path, suites, declared, runner, clock, env, timeout: float, deadline: float, advisory) -> Tracked` | 同じ作業場所の前の回から残った suite を止め、実行ディレクトリを短い排他の中で割り当て、その回の追跡つきの runner の中で `run_lint_suites` を呼ぶ。`_lint` も同じ関数を呼ぶ |
| `run_round_tests` | `round_tests.py` | 変更 | `run_round_tests(run, start, carried, fix, previous=(), lint: Optional[LintStep] = None, resume: Optional[LintResume] = None) -> dict[str, Any]` | テストが通った後に `lint` を呼び、落ちていれば共有の数えで `fix` へ渡す。`LintNotRun` を捕まえ、通ったテストの記録と一緒に返す。`resume` があれば、テストを飛ばして静的解析から始める |
| `LintResume` | `round_tests.py` | 新設 | `class LintResume(NamedTuple): attempts: int; tests: Mapping[str, Any]; head: str` | 再開するラウンドの共有の数えと、記録済みの通ったテストの記録と、呼び手が読んだ今の HEAD（最初の回は読み直さない） |
| `Executed` | `round_tests.py` | 変更 | 欄 `lint: bool = False` を足す | 静的解析の違反を見分ける |
| `Approved.test` | `round_tests.py` | 新設 | 欄 `test: Mapping[str, Any]` | `approved_tests` が 1 回の Git の起動で読んだ、マージ先の `test` のセクション。静的解析の設定も同じ読み込みから取り出す |
| `lint_settings` | `drive_tests.py` | 新設 | `lint_settings(run: Any) -> Optional[str]` | 静的解析の設定を 1 回の起動で 1 回だけ読み、指紋（`settings_digest` の値。None もある）を返す（`test_settings` と同じ形）。suite と上限は、マージ先のコミットの設定から読む。suite へ足してよい環境変数の名前（`test.env_allow`）は、マージ先ではなくリモートの既定ブランチの設定から `lint.default_branch_env_allow` で読む。この名前を読むのは、suite が 1 つ以上あり、`local_ok` が真のときだけである。それ以外のときは suite を起動しないので、名前は空として指紋を作る |
| `lint_step` | `drive_tests.py` | 新設 | `lint_step(run) -> LintStep` | `round_lint.check` を、`round_tests.may_run_locally` の今の値と 1 ラウンドの `Budget` で包んだ呼び出しを作る。下の 3 つの経路はすべてこれを使う |
| `ensure_lint` | `drive_tests.py` | 新設 | `ensure_lint(run, round_no, record, start, launch) -> Optional[str]` | 記録の無い HEAD で収束・責了する前に静的解析を 1 回実行する |
| `lint_recorded` | `drive_tests.py` | 新設 | `lint_recorded(rounds: Sequence[Mapping[str, Any]], head: str, digest: Optional[str], local_ok: bool) -> bool` | 今の HEAD と設定の記録が、合格として前のラウンドに残っているか（純粋）。`digest` が None なら、記録の `settings` も null であっても偽を返す。`untrusted` は `local_ok` が偽のときだけ合格に数える |
| `_round_tests` | `drive_tests.py` | 変更 | シグネチャは同じ | `lint` の呼び出しを渡し、`record["lint"]` を置き、`not_run` を `errored` にする |
| `_fix_tests` | `drive_tests.py` | 変更 | シグネチャは同じ | 失敗にテストと違反が混ざるとき、`FixInput` へ分けて渡す |
| `after_tests` | `drive_tests.py` | 変更 | シグネチャは同じ | 静的解析が `failed` なら `lint_failed` で終える |

型 `LintStep = Callable[[str], Sequence[Executed]]`（`round_tests.py`）は、HEAD を受け取り、落ちた違反の並び（通れば空）を返す。実行できなければ `round_lint.LintNotRun` を送る。

`run_round_tests` と `LintNotRun` の契約: `run_round_tests` は `LintNotRun` を捕まえ、その時点の通ったテストの記録（`tests` の `status`・`head`・`settings`）と、共有の数えの使った回数を、`lint_not_run`（`cause`・`detail`・`attempts`・`ran`）と一緒に返す。`drive_tests._round_tests` は、`record["tests"]` に通ったテストの記録を、`record["lint"]` に `NOT_RUN` の記録（`attempts` を含む）を置き、ラウンドを `errored` にする。これで、再開の前提の `tests.status ∈ TESTS_SETTLED` と、戻す回数の両方が記録に残る。再開では、`drive_resume.lint_resume` が `LintResume(attempts=記録の attempts, tests=記録の tests, head=今の HEAD)` を作って `run_round_tests` に渡し、`run_round_tests` は最初の回だけテストを実行せず静的解析から始め、数えを `attempts` から続ける。

どの経路でも、静的解析は `drive_tests.lint_step` が作る呼び出しを通り、その中の `round_lint.check` が最初に `local_ok`（`round_tests.may_run_locally` の今の値）を見る。偽なら suite を起動せず `untrusted` を返す。経路は、共有のテストのループ（修正の後）、修正の無いラウンドで終わる前（`ensure_lint`）、前回の結果を返す前（`drive_resume.reuse`）、`not_run` からの再開（`drive_resume.lint_resume`）の 4 つで、どれも `round_lint.run_once` を直に呼ばない。

- `judge`: 止める suite の結果で次のように決める。止めない suite の落ちは数えない。
  - 事後条件: `failed` は `skipped` でも時間切れでもなく落ちた止める suite。`not_run` は、止める suite の時間切れ・`unretried`・`skipped_by` が `not_found`・結果が返らなかったもののどれか。`failed` と `not_run` の両方があれば `not_run`。
- `run_once`
  - 副作用: `lint.run_tracked` を通して suite のコマンドを作業場所で起動する。出力は `run_dir` の下のログに書かれ、`Ran.log` が指す。環境変数は `slots.allowed_env` で絞り、足してよい変数の名前は `ndf route lint` と同じ `lint.default_branch_env_allow`（リモートの既定ブランチの `test.env_allow`）から読む。この値は `lint_settings` が 1 回の起動で 1 回だけ読み、`LintRun` の欄 `lint_env_allow` に入れる。関連テストが使う `env_allow` はマージ先の設定で、読む場所が違うので欄を分ける。出力は、`ndf route lint` と同じ共通の `redact_output` で伏せてからログに書く。`redact_output` は、名前が秘密の形に当たる環境変数（`TOKEN` を含むものなど）と、環境変数の表で秘密とした変数の値を出力と照合する。この既存の照合はそのまま適用する。一方、`test.env_allow` で足した変数の値を、伏せる対象に加える処理は作らない。NDF はマシンの秘密に原則として関与しないという利用者の決定（ https://github.com/devbasex/ai-plugins/issues/5591 ）に従うためである。そのため、足した変数の値は、名前・値の形・出力の書き方のどれからも秘密と分からなければ、ログに残りうる。親の環境をすべて渡す形にはしない。実行者の認証情報が、人の承認を経ずに PR のコードへ渡るためである。NDF が起動する子へ親の環境をそのまま渡す方針を静的解析に当てるかは、`ndf route lint` と合わせて別の Issue（ https://github.com/devbasex/ai-plugins/issues/5591 ）で決める。期限 `deadline` は `check` が始めた時刻 ＋ `budget.left()` で、`check` は終わるときに、合格の鍵の準備と結果の保存を含む経過した秒を `budget.spend` で足す。Git の照会（`tree_state`）と排他ロックの取得にも期限までの残り時間を渡す。木を読めないか合格の記録を時間内に保存できなければ、記録を残さずに判定だけを返す（後段の `lint-reviewed` が実行し直す）。起動の前のロックを時間内に取れなければ `LintNotRun` を送る。残りが 0 なら、`check` は鍵の準備より前に `LintNotRun` を送る（止めない suite だけの設定でも合格にしない）。
- `run_tracked`（`core/route/lint.py`）: `_lint` の 879 行目（`stop_leftover`）と 898〜904 行目（`next_run_dir`・`stop_on_sigterm`・`_with_tracking`・`Session`・`run_lint_suites`）を移した関数である。排他と追跡は次のように分ける。
  - 排他: `log_dir` の下のロックファイルに排他ロック（`fcntl.flock`）を取るのは、次の 3 つの間だけである。(1) 同じ作業場所の回の確かめ（`find_leftover`）から `next_run_dir` の割り当てと登録まで、(2) 間引き、(3) 合格の記録の更新（`promote_stamp`・`drop_stamp`）。残った suite を止めて終わりを待つ間（`stop_groups`）と、suite の実行中は持たない。止めるのは登録の後なので、同じ作業場所の 2 つ目の回は登録を見つけて始まらず、別の作業場所の回は待たされない。確かめと登録を 1 つの排他の中で行うのは、並んで起動した 2 つの回が互いを見つけられずに両方始まるのを防ぐためである。登録（`.ndf-lint-active`）は、スロットの待ちと suite の間も含めて、suite がすべて終わるまで残す
  - 追跡と回収: 子プロセスの追跡の記録は、その回の実行ディレクトリの下に、持ち主（作業場所のパスと、`run_tracked` を呼んだ親のプロセスの pid と起動時刻）と一緒に書く。`stop_leftover` は、持ち主の作業場所が今と同じで、かつ親のプロセスが既に終わっている（pid が無いか、同じ pid でも起動時刻が違う）回の子だけを止める。子のプロセスの同一性の確かめは、今の `stop_leftover` のものをそのまま使う。親がまだ動いている回は、同じ作業場所でも止めない。その場合は起動せずに `LintNotRun`（「同じ作業場所で静的解析が動いている」）にする。別の作業場所の検査は止めず、並べて動かす。読むのは NDF が作った回のディレクトリ（印のある、リンクでないもの）の記録だけで、作業場所・親のプロセスの終わりを確かめられない記録と、旧版が `log_dir` の直下に残した `running.json` は、止めずに残して理由を返す（旧版の記録は、組がもう無いと確かめられれば消す）。追跡の記録の組が残りうる回は間引かない
  - 残った suite を止めるのは、作業場所を登録できた 1 つの起動だけにする。suite を打たずに回収だけをする経路（`_lint` の始めの `stop_leftover`）も、止める組があれば同じ登録をしてから止める。停止の待ちには期限までの残り時間を渡し、猶予をその時間までに縮める
  - 前の回から残った suite が止まったと確かめられなければ、起動せずにその理由を返し、`round_lint` は `LintNotRun` にする。当たるのは、`find_leftover` が理由を返したとき、止める直前の確かめで前の回の組と確かめられなくなったとき、残り時間が無いとき、シグナルを送った後も組が残るときである。このとき追跡の記録は残し、次の起動がもう一度確かめる
- 合格の記録の置き方: これまでの `write_stamp` は `log_dir` に 1 つの合格の記録（`passed.json`）を置き換えで書き、`drop_stamp` はそれを消していた。別の PR が同じ `log_dir` を使うと、後から書いた PR の記録が先の PR の合格を消し、先の PR の後段の `lint-reviewed` が suite 一式をもう 1 回実行する。この設計では、合格の記録を鍵（木の id と設定）ごとのファイル（`passed/<鍵の sha256>.json`）にする。`write_stamp`・`promote_stamp` は自分の鍵のファイルだけを書き、`drop_stamp` は自分の鍵のファイルだけを消し、`passed_before` は今の鍵のファイルだけを読む。古いファイルは、今の実行ディレクトリの間引き（`prune_runs` と同じ保持数）で消す。消すのは、ファイル名が中身の鍵から作る名前と一致するものだけである。`passed` がリンクなら、読みも書きも間引きもしない。鍵には子へ渡してよい追加の変数の名前（`lint.env_policy`）も入れる。ラウンドと `ndf route lint` は同じ既定ブランチの設定から名前を読むので、その間に設定が変わらなければ合格を共有する
- `write_pass`: `key` は、`check` が実行の前に `lint.tree_state` で読んだ木から `lint.current_key`・`lint.stamp_secret` で作った鍵である。次の順に書く。(1) 実行の後にもう一度 `lint.tree_state` を読み、実行の前と同じ木で未コミットの変更が無いことを確かめる。違えば合格の記録を書かずに終える（検査の途中でチェックアウトが変わった）。(2) `ran` から `lint.verdict` と `as_lint` で結果を組み、`run_dir/lint.json`（`lint.RESULT_COPY`）に、`_lint` と同じ形（`items[].position` と `passed` を含む）で書く。(3) 実行の前の鍵で、`lint.write_stamp` と `lint.promote_stamp` で合格の記録を確定する。(2) を先に書くのは、`lint.passed_before` が合格の記録の指す `lint.json` の `items` を照らし合わせ、無ければ合格と認めないためである。鍵を実行の前に決めるのは、`_lint` と同じく、検査した木だけに合格を記録するためである。`--lint-log-dir` が空なら何もしない。

詳細設計で決めたこと:

- 静的解析の出力の保存先は、`--lint-log-dir` があればそこ（`settings.outside_checkout` が確かめた実体のパス）、無ければ状態ファイルの隣の `lint/` とする。修正担当へ渡す出力の末尾は `Ran.log` のファイルから読むので、保存先が要る。
- 出力の末尾の長さは、テストの失敗を渡す `round_tests._output_tail` と同じ上限にする（修正担当への入力が、テストと違反で同じ大きさになる）。
- 1 ラウンドの静的解析の時間は、静的解析に使った時間だけを `lint.step_budget()` から差し引く（`Budget.used`）。間の修正担当と関連テストの時間は数えない。絶対時刻の期限にすると、修正担当が 3600 秒まで使った後に `step_budget`（既定 3570 秒）が残らず、違反を直しても次の静的解析を 1 本も起動できないためである。外側の時間（レビューのステップの上限）は、このラウンドの最大を含めて決める（「工程のプランの起動」の `review_step_seconds`）。
- `log_dir` の排他ロックの中で行うのは、上の `run_tracked` の「排他」に書いた 3 つ（同じ作業場所の回の確かめから登録まで・間引き・合格の記録の更新）だけである。確かめをロックの外に出すと、同時に起動した 2 つの静的解析が同じ作業場所に登録できる。`next_run_dir` も最大の番号を読んでから `mkdir` するので、ロックが無いと、同じ `log_dir` を使う 2 つの起動が同じ番号を選び、片方が作成のエラーで止まる。suite の実行中までロックを持つと、別の作業場所の独立した検査が直列になり、後から来た PR に先の検査の残り時間（既定の上限で最大 3,570 秒）が加わるので、持たない。
- 中断の後の回収は `_lint` と同じ部品を使い、追跡を回ごと・作業場所ごとに分ける。`run_tracked` が起動の前に `stop_leftover` で、同じ作業場所で親が終わった前の回の子を止め、`stop_on_sigterm` と追跡つきの runner で今の回の子を記録する。レビューを中断して打ち直したとき、前回の suite が作業場所で動き続けて新しい検査と重ならない。別の作業場所の検査は止めない。
- `LintNotRun` は `round_tests.NotRun` を継ぐ形にしない。`run_round_tests` は `NotRun` を「テストの `not_run` の記録」にするので、継ぐと静的解析の失敗がテストの記録に入る。
- `lint_recorded` の照合は、`settings_digest`（止めない suite の集合を含む）と HEAD で行う。同じ HEAD のまま止めない suite を止める側に移すと指紋が変わり、前の `passed` を使わずに実行し直す。`untrusted` は、今回も `local_ok` が偽のときだけ引き継ぐ。`settings_digest` が None（HMAC のキーを用意できない）なら、記録の `settings` も null でも一致とせず、静的解析を実行し直す。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `run_once` | 起動できない・時間切れで打ち直せない・期限が残らない | コマンド無し・遅い suite | `judge` の `not_run` | `LintNotRun` を送り、ラウンドは `errored`（`stop` は `check_failed`）で止まる | `stopped`（`cause.kind` は `check_failed`）。違反の有無が分からないので `lint_failed` とは分ける | 同じ HEAD で打ち直すと同じラウンドの静的解析から続ける（`lint_resume`） |
| `judge` | 違反が残り、直させる回数を使い切った | 修正担当が直せない | `run_round_tests` の回数の判定 | `record["lint"].status` を `failed` にし、`after_tests` が `lint_failed` で終える | `stopped`（`check_failed`）・`outputs.lint` に落ちた suite | 利用者が違反を直すか、suite を `test.lint_ci_only_suites` へ入れて打ち直す |
| `write_pass` | 合格の記録を書けない | 権限・NDF 以外のファイル | `lint.write_stamp` が `None` | 書かずに続ける（次の `lint-reviewed` が suite を打ち直すだけで結果は変わらない） | 出力なし | 再実行できる |
| `approved_tests` | マージ先の設定を読めない | git の失敗 | `round_tests.approved_tests` | 今のテストと同じく `DriveStopped("precondition")` | `precondition` | 再実行できる |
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
| `run_round_tests` | テストが通る、`lint` が `LintNotRun` を送る | 通ったテストの記録と `lint_not_run`（使った回数を含む）を返す |
| `run_round_tests` | `resume` がある | 最初の回はテストを実行せず `resume.tests` を通ったテストとして扱い、数えを `resume.attempts` から始めて静的解析を呼ぶ |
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
| 別の PR の cross-review の静的解析、同じ工程の `lint-reviewed` | 作業場所（PR ごとに別）・合格の記録の場所 `--lint-log-dir` | 作業場所は PR ごとに別。記録の場所は、`lint.run_tracked` が実行ディレクトリの割り当て（同じ作業場所の回の確かめと登録を含む）の間と、間引きと合格の記録の更新の間だけ `log_dir` の排他ロックを取る（`_lint` も同じ関数を通る）。suite の実行は並べて動く | 後から来た起動は短いロックを待ってから次の番号を選び、先の検査の終わりを待たない。合格の記録は鍵ごとのファイルなので、別の PR の記録の更新で自分の合格が消えない。同じ HEAD と設定で打ち直すと、合格の記録があれば `lint-reviewed` は省く。`not_run` で止まったラウンドは `lint_resume` で静的解析から続く |
| 中断した前の回の suite | 作業場所・回ごとの追跡の記録 | `run_tracked` が起動の前に、持ち主が同じ作業場所の追跡の記録だけを `stop_leftover` で止める | 止められなければ起動せず `not_run` で止まる。別の作業場所の検査は止めない |
| 同じ PR の cross-review の 2 重起動 | PR の状態ファイル | 既存の状態ファイルのロック | 後から起動した側が待つか止まる（既存の挙動） |

### ログと記録の出力

| 関数 | 出すもの | レベルまたは書き先 | 出さないもの |
| --- | --- | --- | --- |
| `lint_record` | `rounds[].lint`（`status`・`head`・`settings`・`suites`・`attempts`） | 状態ファイルと結果 JSON の `outputs.lint` | suite の出力（`Ran.log` のファイルに残り、記録には入れない） |
| `as_executed` | 落ちた suite の名前と出力の末尾 | 修正担当への入力だけ | 認証情報（`lint.shown`・`redact_output` を通した出力だけを使う） |
| `_round_tests` | 過程の行（`lint` の結果） | 過程（`run.note`） | — |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `approved_suites` | `round_tests._base_test`・`approved_suites`・`scoped.lint_suites`・`lint.LintBounds.of` | `grep -n "def _base_test\|def approved_\|def lint_suites\|def of" domains/crossreview/round_tests.py testing/scoped.py core/route/lint.py` | 使う。`approved_tests` が読んだ `test` のセクションを渡して Git の起動を増やさず、`LintBounds.of` に `{"test": …}` を渡す |
| `run_once`・`run_tracked` | `lint.run_lint_suites`・`lint.Session`・`lint.next_run_dir`・`lint.stop_leftover`・`lint.stop_on_sigterm`・`lint._with_tracking`・`slots.allowed_env` | `sed -n 443,470p core/route/lint.py`・`sed -n 715,760p core/route/lint.py`・`sed -n 874,915p core/route/lint.py` | 使う。`_lint`（ステップの本体）は引数の解釈と結果 JSON の出力まで持つので、回収と実行の部分（879 行目と 898〜904 行目）を `run_tracked` へ移し、`_lint` と `run_once` の両方から呼ぶ。同じ手順を 2 か所に書かない |
| `judge` | `lint.verdict` | `sed -n 511,555p core/route/lint.py` | 使えない。`verdict` は結果 JSON（`stopped`・`deps_missing`）を組む。ここは 3 つの区分の判定だけでよい。分け方の規則（止める suite だけを見る・`unretried` は未実行）は同じ |
| `write_pass` | `lint.write_stamp`・`promote_stamp`・`current_key`・`stamp_secret`・`tree_state` | `grep -n "^def write_stamp\|^def promote_stamp\|^def current_key\|^def stamp_secret\|^def tree_state" core/route/lint.py` | 使う（決定 9。鍵を別に作らない） |
| `settings_digest` | `round_tests.settings_hash`・`means.suites_digest` | `sed -n 171,180p domains/crossreview/round_tests.py` | 使えない。入力が違う（テストの suite の記述と、静的解析の名前とコマンドの組と上限）。ハッシュの作り方も違う。コマンドは認証情報を含みうるので、`lint.stamp_digest` の HMAC を使う |
| `as_executed` | `round_tests._output_tail` | `sed -n 252,256p domains/crossreview/round_tests.py` | 上限の値を共有する（定数を読む）。入力が `CompletedProcess` でなくログのファイルなので、関数は別 |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `judge` | 止める suite がすべて通れば `passed`。止めない suite の落ちは数えない | 止めない suite だけが落ちても `passed`。落ちと時間切れが混ざれば `not_run` | コマンドが無い（`not_found`）は `not_run` |
| `run_round_tests` | 違反が落ちると直させた後にテストから選び直す。回数はテストと共有 | 回数を使い切ると `lint.status` が `failed`。`resume` があればテストを飛ばし、数えが `attempts` から続く | `LintNotRun` で、通ったテストの記録と使った回数が返る |
| `check`・`lint_step` | `local_ok` が真なら suite を起動する | — | フォークか権限を確かめられない PR で、共有のループ・`ensure_lint`・`reuse`・`lint_resume` のどの経路でも suite を起動せず `untrusted` |
| `ensure_lint` | 前のラウンドに同じ HEAD と設定の記録があれば実行しない | 記録が無い HEAD で 1 回実行し `lint` が残る。止めない suite の集合だけを変えると実行し直す。前の `untrusted` は今回 `local_ok` が真なら引き継がない | 落ちたら直させてテストから実行し直す |
| `Budget` | 静的解析の時間だけが差し引かれる | 修正担当が長く動いても、次の呼び出しの残りは減らない | 合計が `step_budget` に達すると `not_run` |
| `write_pass` | 通った回に `lint.json` と実行の前の木の鍵で記録を書き、同じ鍵の `ndf route lint` が suite を起動せずに省く | 設定が違えば省かない。`--lint-log-dir` が空なら書かない。実行の途中で木が変わると書かない | 書けなくても続く |
| `run_tracked` | `_lint` と `run_once` が同じ関数を通る | 同じ `log_dir` で別の作業場所から 2 つ同時に呼ぶと、別々の番号のディレクトリで並べて動く（後の呼び出しが先の suite の終わりを待たない） | 同じ作業場所の前の回の追跡の記録が残っていれば先に止め、別の作業場所の記録には触れない |
| `after_tests` | 静的解析が `failed` なら `lint_failed` | テストが `failure` なら先に `test_failed` | `not_run` は `errored` |

## 終わり方・再開・前回の結果（`rounds_decide.py`・`scope_decide.py`・`finish_decide.py`・`drive.py`）

満たす決定: 決定 9・12、受け入れ条件 13・15・20、不変条件 I3

分け方の理由: 終わり方と再開の判定は、今のテストの再開（`tests_resume`）と同じ純粋な関数として `rounds_decide.py` に並べる。前回の結果を返す条件は `scope_decide.reusable_record` に足す。静的解析の記録の有無は前のラウンドをまたぐので、再利用が選ばれた後の経路（`drive_resume.reuse`）が見る（決定 12。`reusable_record` は 1 つの記録だけを受ける）。

再開と再利用の経路は、新しいファイル `drive_resume.py` に移す。`drive.py` は今 988 行で、構造検査の行数の上限（`checks/structure.py` の `max_lines`、1000 行）まで 12 行しかない。そこへ静的解析の再開・同期の後の探索・会話の記録の読み込み・再利用の後の静的解析を足すと上限を越えるので、責務のまとまり（`_tests_resume` と、この設計で足す再開と再利用の経路）を、最初に `drive.py` を触るタスクで移す（実装計画の Task 5）。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `ending` | `rounds_decide.py` | 変更 | `ending(slot, pre, critical, change, tests, self_review, lint: str = "") -> Optional[str]` | `lint` が `failed` なら `lint_failed` で終える |
| `lint_resume` | `rounds_decide.py` | 新設 | `lint_resume(last: Mapping[str, Any], now: ResumeKeys) -> bool` | 静的解析の `not_run` で止まったラウンドから続けるか |
| `ResumeKeys` | `rounds_decide.py` | 新設 | `class ResumeKeys(NamedTuple): head: str; same_review: bool; inputs: Mapping[str, str]; lint_settings: Optional[str]; test_settings: str` | 再開の条件に照らす今の値 |
| `reusable_record` | `scope_decide.py` | 変更 | `reusable_record(record, basis, head, digest, inputs: Optional[Mapping[str, str]] = None) -> bool` | 記録の `inputs` が今の入力と同じときだけ真にする |
| `same_inputs` | `scope_decide.py` | 新設 | `same_inputs(record: Mapping[str, Any], inputs: Mapping[str, str]) -> bool` | 記録の `inputs` があり、今の値と等しいか（純粋）。`reusable_record`・`_round_ranges`・`_prepare_round`・`reviewing.kept`・`tests_resume`・`lint_resume` が使う |
| `_reusable` | `drive.py` | 変更 | シグネチャは同じ（真偽値を返す純粋な判定のまま） | 入力の照合を加える。静的解析は実行しない |
| `_round_ranges` | `drive.py` | 変更 | シグネチャは同じ | 前のラウンドの入力が今と違うか、記録が無いときは全差分を選ぶ |
| `kept` | `reviewing.py` | 変更 | シグネチャは同じ | 判定待ちで保存した相手役の結果（`store.PENDING_REVIEW`）に `inputs` を書き、今の入力と `scope_decide.same_inputs` で一致しなければ使わない（`None`）。`inputs` の無い保存は使わない |
| `_prepare_round` | `drive.py` | 変更 | シグネチャは同じ | 前のラウンドの入力が今と違えば、確認済みのセクション（`round_scope.reviewed`）を空にして相手役への指示（`review_scope`）に渡す |
| `tests_resume`・`lint_resume` | `drive_resume.py` | 移す・新設 | `tests_resume(run, plan) -> Optional[dict[str, Any]]`（Task 5 で `drive._tests_resume` を振る舞いを変えずに移し、Task 10 で入力の照合を足す）・`lint_resume(run, plan) -> Optional[dict[str, Any]]` | 関連テストか静的解析から続けるラウンドの記録を返す |
| `reuse` | `drive_resume.py` | 新設 | `reuse(run, launch) -> Reuse` | 計画が前回の結果の再利用を選んだ後に、今の HEAD と設定の静的解析の記録を確かめ、無ければ最後のラウンドで静的解析を 1 回実行して記録する。前回の結果を返すか、終わり方を変えるか、再利用を取り消すかを返す |
| `Reuse` | `drive_resume.py` | 新設 | `class Reuse(NamedTuple): kind: str; final: Optional[str] = None`（`kind` は `RETURN`・`FINISH`・`REPLAN`） | `reuse` の結果 |
| `_start` | `drive.py` | 変更 | シグネチャは同じ | 同期の後に `fix_brief.find_docs` で `run.brief` を作り、`fixer_session` を読み、`threat_ignored`・`DOC_CHANGED_BY_PR`・`DOC_OUTSIDE` の警告を載せる |
| `_drive_rounds` | `drive.py` | 変更 | シグネチャは同じ | 再開の分岐に `drive_resume.lint_resume` を、再利用の分岐に `drive_resume.reuse` を足す |
| `FINALS`・`_finish` | `finish_decide.py` | 変更 | `FINALS` へ `LINT_FAILED` を足す | `lint_failed` を `stopped`（`cause.kind` は `check_failed`）で返す |

- `lint_resume`（`rounds_decide`）: 次のすべてが成り立つときだけ真。
  - 最後のラウンドの `lint.status` が `not_run` で、`lint.head` が `now.head`、`lint.settings` が `now.lint_settings`（None なら一致としない）
  - 最後のラウンドの `tests.status` が `TESTS_SETTLED` で、`tests.head` が `now.head`、`tests.settings` が `now.test_settings`
  - `now.same_review` が真（今の `tests_resume` が使う `same_review` と同じ、相手役・基点・重点・単位の指示・MVV の照合）
  - `scope_decide.same_inputs(最後のラウンド, now.inputs)` が真
  - `verdict` は `errored`（修正の後の共有のループで止まった）か、`fin.REVIEWED`（`reuse` か `ensure_lint` の静的解析で止まった）
- `reusable_record`: 変える前は HEAD・基点・相手役・重点・MVV・テストの記録だけを見る。変えた後は、`same_inputs` が偽なら偽（`inputs` の無い旧版の記録も偽）。`inputs` が `None` で渡された呼び出し（既存のテスト）は今のとおり判定する。
- `_round_ranges`: 変える前は、前のラウンドの HEAD を差分の起点にし、設計の PR では確認済みのセクションを引き継ぐ。変えた後は、前のラウンドが `same_inputs` で今の入力（範囲・脅威・設計文書・`--purpose`）と一致しないとき、その記録を差分の起点にも確認済みのセクションにも使わず、全差分を選ぶ（`_Ranges(None)`）。HEAD が同じでも、範囲を変えれば相手役は新しい範囲で全差分を読む。
- `_prepare_round`: 確認済みのセクションは、`_round_ranges` と別に `round_scope.reviewed` で読み、`review_scope` に渡している。`_round_ranges` が全差分を選んでも、この集合が残ると、相手役は以前の範囲でしか読んでいないセクションを確認済みとして扱う。そこで、前のラウンドが `same_inputs` で今の入力と一致しないときは、この集合を空にして渡す。
- `tests_resume`（`drive_resume`）: 変える前は、関連テストの `not_run` から続ける条件に `same_review` までしか見ない。変えた後は、`scope_decide.same_inputs(最後のラウンド, 今の入力)` も条件に足す。入力が変わっていれば続けず、新しいラウンドで全差分のレビューに戻る。古い範囲のレビューと実行し直したテストだけで収束させないためである。
- `_reusable`: `reusable_record` に `inputs_hash(run.brief)` を渡すだけにする。真偽値を返す純粋な判定のままにし、静的解析を実行しない。`_plan` はこれまでどおり、変更要求・判定待ちを先に見たうえで起動の方法を選ぶ。
- `reuse`（`drive_resume`）: `_drive_rounds` が、計画が前回の結果の再利用を選んだ後にだけ呼ぶ。`drive_tests.lint_recorded` で今の HEAD と設定の合格の記録を探し、あれば `RETURN`（前回の結果を返す）。無ければ、最後のラウンドの記録を使って `ensure_lint` を 1 回実行し、結果を最後のラウンドの `lint` に書いて保存する。結果ごとの扱いは次のとおり。
  - HEAD が変わらず `passed`・`none`・`untrusted`: `RETURN`
  - 修正担当が違反を直して HEAD が進んだ: `REPLAN`。前回のレビューは新しい HEAD を読んでいないので、前回の結果を返さない。`_drive_rounds` は再利用を外して計画をやり直し（`_plan` に再利用の候補なしを渡す）、前回の HEAD を起点に新しい差分を読むラウンドへ進む。ラウンドの枠が残っていなければ、今の責了の判定（枠を使い切ったときの既存の終わり方）へ進む
  - 違反が残った: `FINISH`（`lint_failed`）
  - `not_run`: `FINISH`（停止。`errored`）。この記録は `lint_resume` が次の打ち直しで拾う

詳細設計で決めたこと:

- `lint_resume` が返したラウンドは、新しいラウンドの枠を使わず、`rd.resumed_slot` の番号で続ける。相手役と修正担当は起動しない。共有の数えは記録の `attempts` から戻す（決定 9）。
- `lint_resume` は、テストの HEAD と設定、静的解析の設定、新しい入力をすべて照らす。静的解析で止まった後に範囲や必須の検査を変えて打ち直すと、古い範囲のレビューや古い設定のテストを済んだものとして続けてしまうためである。
- 再利用の後の静的解析を `_plan` の中で呼ばないのは、`_plan` が変更要求と判定待ちを優先して起動の方法を決める関数だからである。判定の中で静的解析を実行すると、変更要求が来た PR でも古い結果のための静的解析が先に走り、そこで止まると変更要求を処理できない。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `lint_resume` | `lint` の欄が無い・形が違う | 旧版の記録 | 関数の中 | 偽（続けず、新しいラウンドで始める） | 出力なし | — |
| `reusable_record` | `inputs` が無い | 旧版の記録 | 関数の中 | 偽（回し直す） | 出力なし | 打ち直しで新しい入力のラウンドが回る |
| `reuse` | `ensure_lint` で止まる | 静的解析が `failed`・`not_run` | `drive_resume.reuse` | 前回の結果を返さず、終わり方を `lint_failed`・`errored` にする | 設計書のデータ構造の表のとおり | 同じ HEAD で打ち直すと、`not_run` は `lint_resume` で静的解析から続く |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `lint_resume` | `not_run`・同じ HEAD・同じ条件で真 | HEAD が違う・テストが `failure` なら偽。入力・静的解析の指紋・テストの HEAD か指紋のどれか 1 つが違えば偽。ラウンドの枠を使い切った PR でも続く | `lint` が無い旧版の記録は偽 |
| `reusable_record` | `inputs` が同じなら真 | `scope`・`threat`・`design_docs`・`purpose` のどれか 1 つが違えば偽 | `inputs` が無い記録は偽 |
| `_round_ranges`（`run` の入口から） | 入力が同じなら前のラウンドの HEAD を起点にする | HEAD を変えずに `--scope-file` の中身だけを変えて打ち直すと、相手役へ全差分が渡る。`--purpose` を切り替えても全差分 | `inputs` の無い記録の次のラウンドは全差分 |
| `_plan` と `reuse` | 再利用が選ばれ、記録が無ければ静的解析を 1 回実行して前回の結果を返す | 変更要求か判定待ちがある PR では、静的解析を実行せずにそれを処理する。静的解析の直しで HEAD が進むと前回の結果を返さず、新しい差分を読むラウンドへ進む | 静的解析が `not_run` なら停止し、次の打ち直しで静的解析から続く |
| `_prepare_round`（`run` の入口から） | 入力が同じなら確認済みのセクションを渡す | 設計の PR で HEAD を変えずに範囲だけを変えて打ち直すと、相手役への指示に以前の確認済みのセクションが出ない | — |
| `kept`（`run` の入口から） | 判定待ちで残った相手役の結果を、同じ入力なら使う | 中断の前後で HEAD と全差分の範囲が同じで、`--scope-file` の中身だけが変わると、保存した結果を使わず相手役を起動し直す | `inputs` の無い保存は使わない |
| `tests_resume` | 関連テストの `not_run` から、同じ入力なら続く | 範囲を変えて打ち直すと続けず、新しいラウンドで全差分を読む | `inputs` の無い記録からは続けない |
| `ending` | `lint` が `failed` で `lint_failed`、テストの落ちが先 | `lint` が空文字なら今のとおり | — |

## 設計の不足の取り込みと報告（`journal.py`・`mvv_decide.py`・`report_decide.py`）

満たす決定: 決定 6・7、受け入れ条件 7〜9・11、不変条件 I2

分け方の理由: 指摘の行を書き換える処理は `FindingJournal` に集める。例外の判定（保護の種類か、C・P の番号か）は行の値だけで決まる純粋な関数にし、取り込み（`apply_fix`）と `hold` の両方から呼ぶ。区分の集合への追加は、`mvv_decide.py` の定数 2 か所（`DEFERS`・`_SETTLED_DEFERS`）だけで済む。`finish_decide` の欠けと保留の判定は変えない（`_left_open` は `unresolved` だけを欠けに数え、`_held` は `defer_holds` を使うため）。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `apply_fix` | `journal.py` | 変更 | `apply_fix(items, handed, round_no, *, mvv=None, design_pr: bool = False) -> list[dict[str, Any]]` | `design_gap` と 2 つの根拠の欄を取り込み、例外は人に問う区分へ置き換え、設計の不足から来た例外に出所を付ける。設計の PR では `design_gap` を認めない |
| `_design_exception` | `journal.py` | 新設 | `_design_exception(row: Mapping[str, Any]) -> Optional[str]` | 行が決定 6 の例外に当たるなら、当たる理由（`protect` か番号）を返す |
| `hold` | `journal.py` | 新設 | `FindingJournal.hold(fid: str, reason: str, by: str) -> Optional[dict[str, Any]]` | `design_gap` の指摘を人に問う区分へ書き換える |
| `FindingJournal.replaced` | `journal.py` | 新設 | 欄 `replaced: list[str]` | 置き換えた指摘の id（呼び手が過程と `warnings` に出す） |
| `design_gap_key` | `report_decide.py` | 新設 | `design_gap_key(repo: str, origin_pr: int, fid: str) -> str` | 打ち直しで変わらない `<repo>#<元の PR>:<id>` |
| `design_gaps_of` | `report_decide.py` | 新設 | `design_gaps_of(findings, repo: str, origin_pr: int, current_pr: int, head: str) -> list[dict[str, Any]]` | `outputs.design_gaps` の配列を作る |
| `exception_holds_of` | `report_decide.py` | 新設 | `exception_holds_of(findings, repo: str, origin_pr: int, current_pr: int, head: str) -> list[dict[str, Any]]` | `outputs.exception_holds` の配列を作る。`apply_fix` が作った保留（例外の置き換えと指示どおりの例外）を、引き継ぎの印に書く `hold_uid` と一緒に並べる |
| `result_outputs` | `report_decide.py` | 変更 | `result_outputs(signed_off, tests, lint=None, design_gaps=(), exception_holds=()) -> dict[str, Any]` | `design_gaps`・`exception_holds`（無ければ空の配列）と `lint`（無ければ `None`）を必ず載せる |
| `_finding_rows` | `report_decide.py` | 変更 | `_finding_rows(findings, repo=None, docs: Sequence[str] = ()) -> list[str]` | PR の記録のコメントへ出す指摘の表を作る入口。`defer` が `design_gap` の行と、`origin` が `design_gap` の行（例外として人に問う区分へ置き換えた行・`hold` で移した行）は、`指摘`・`見送った理由` の欄を `_gap_cells` の値に置き換える |
| `_gap_cells` | `report_decide.py` | 新設 | `_gap_cells(f: Mapping[str, Any], docs: Sequence[str]) -> tuple[str, str]` | `design_gap` の行の公開する 2 つの欄。`指摘` は固定の文、`見送った理由` は `public_decision` の値と固定の文だけ |
| `public_decision` | `report_decide.py` | 新設 | `public_decision(decision: str, docs: Sequence[str], headings: Mapping[str, Sequence[str]]) -> Optional[str]` | `design_decision` が「`docs` に含まれるパス ＋ そのファイルにある見出し」の形に合うときだけ、その値を返す。合わなければ `None`（載せない） |
| `DEFER_DESIGN_GAP`・`DEFER_HUMAN`・`DEFERS`・`_SETTLED_DEFERS` | `mvv_decide.py` | 変更 | 定数 | `design_gap` を決めた区分（保留にしない）に入れる |
| `review_entry` | `mvv_decide.py` | 変更 | シグネチャは同じ | 指摘の行に出所 `origin` があれば、MVV の記録の行へ写す |

- `apply_fix`（変える前は `design_gap` を知らない区分として、区分の無い見送りにする）
  - `design_pr` が真で `defer` が `design_gap` なら、見送りと認めず未解決（`unresolved`）として扱い、id を `replaced` に足して `warnings` に残す。設計の PR では修正担当が設計書を直せるので、直さずに収束させない。真偽値は `_fix_prompt` と同じ `run.cfg.every_section` を渡す。
  - `defer` が `design_gap` で、`_design_exception(row)` が真なら、行の `defer` を `DEFER_HUMAN` にし、`origin` を `design_gap` にし、`hold_uid` を振り、id を `replaced` へ足す。`outputs.design_gaps` には載せない。
  - 結果の形は、`design_decision` と `design_missing` を 2 つの区分で受ける。`design_gap` では両方が必須（どちらかが空なら上の欠け）。人に問う区分（`DEFER_HUMAN`）では省けるが、設計の不足を例外として返すときは書く（`_fix_prompt` の結果の形と `design_gap_howto` の文に、この条件を書く）。ほかの区分では読まない。
  - `defer` が `DEFER_HUMAN` で、`_design_exception(row)` が真で、`design_decision` か `design_missing` のどちらかが空でなければ、指示どおりに例外を人に問う区分で返した設計の不足として、`origin` を `design_gap` にする。置き換えた場合と同じく、MVV の記録の行に出所が写り、リリース承認ゲートの検査（`check_design_gap_holds`）に届く。`design_gap_howto` の文は、例外を人に問う区分で返すときも 2 つの根拠の欄を書くよう求める。
  - 例外でなく、`design_decision` と `design_missing` が両方とも空でなければ、`defer` を `design_gap` にして 2 つの欄を行へ残す。
  - 例外でなく、どちらかが空なら、見送りの理由（`reason`）を空にして区分を残さない（理由の無い見送りの欠け `skip_without_reason` になる。決定 6）。
- `_design_exception`: 行の `protect` が空でなければ `protect`。行の `mvv` が `[CP][1-9][0-9]*` に一致すれば、その番号。どちらでもなければ `None`。
- `hold`
  - 事前条件: `fid` の行があり、`defer` が `design_gap`。`hold_state` が `pending` の行には呼ばない（`cmd_hold` の手順 (1) が飛ばす）。
  - 事後条件: 行の `defer` が `DEFER_HUMAN`、`held_by` が `by`、`origin` が `design_gap`、`hold_reason` が `reason`、`hold_uid` が新しい値。条件に合わなければ `None` を返し、何も変えない。
- `exception_holds_of`: `origin` が `design_gap` で `hold_uid` を持ち、`held_by` の無い行（`apply_fix` が作った保留。`hold` で移した保留は `cmd_hold` の `outputs.hold` が返すので除く）を、`key`（`design_gap_key` と同じ作り方）・`id`・`pr`（現在の PR）・`origin_pr`・`head`・`hold_uid` で並べる。指摘の本文・`design_missing`・例外の根拠は載せない。結果 JSON は手元だけに置かれ、PR の記録のコメントには載らない。この欄は `cli._emit_verdict` が `result_outputs` へ `design_gaps` と一緒に渡して結果 JSON に載せる（これまで `_emit_verdict` は責了とテストの記録だけを渡していた）。ユニットの `--stop-on-hold` で欠け `held_finding` の `incomplete` を返すときも、同じ経路で載せる。conductor は、実装の PR の cross-review が返したこの欄から `hold_uid` を得て、設計をやり直す PR の設計書に引き継ぎの印を書く（「承認ゲート」の `design_gate_holds`）。承認ゲートに入る前の実装の PR のレビューの結果で得られるので、設計承認ゲートの PR コメントを待たない
- `design_gaps_of`: `defer` が `design_gap` の行だけを、`key`・`id`・`text`・`design_decision`・`design_missing`・`pr`（現在の PR）・`head` で並べる。`key` は元の PR の番号で作る（打ち直しで同じ指摘が同じ値になる）。
- `_finding_rows`（変える前は、`deferred` の行で `_left_label` を呼ばず、`text` と `reason` をそのまま表へ出す）: `defer` が `design_gap` の行と、`origin` が `design_gap` の行（区分を人に問う区分へ変えた後の行）は、`指摘` の欄に「設計の不足として見送った（本文は手元の結果だけにある）」の固定の文を、`見送った理由` の欄に `public_decision` が返した値（`None` なら出さない）と固定の文を出す。修正担当の `reason` と `text` と `design_missing` は出さない。`docs` は `run.brief` の `requirements` と `designs` のパスである。`headings` は、作業場所のファイルではなく、`run.brief.docs.blobs` がそのパスに持つ blob（同期で確定した PR の HEAD の木にあり、実装の PR では基点にも同じ blob がある）を `git cat-file --batch` の 1 回の起動でまとめて読み、`#` で始まる見出しの行から作る。`blobs` に無いパスの見出しは使わない。作業場所のファイルから読むと、HEAD に無いローカルの見出し（公開されていない設計書の社内情報を含みうる）が照合を通って公開コメントに載るためである。PR の記録のコメントを作る経路はすべてこの入口を通る。
- `threads.opening`・`threads.closing`（変える前は、`opening` が指摘の本文を、`closing` が見送りの理由を、差分の行のスレッドへそのまま書く。`cli_report._publish` は記録の表を作る前に `threads.sync` を呼ぶ）: `defer` が `design_gap` の行と、`origin` が `design_gap` の行には、`_gap_cells` と同じ公開用の内容を使う。新しく開くスレッドの本文は `指摘` の欄と同じ固定の文、既存のスレッドへの返信は `見送った理由` の欄と同じ値（`public_decision` の値と固定の文）にする。指摘の本文・`design_missing`・修正担当の `reason`・`hold_reason` は、スレッドにも書かない。記録の表だけを絞ると、同じ内容がスレッドの投稿から公開 PR の読者に届くためである
- 修正担当がまだ分類していない指摘（`threads.opening`・`_finding_rows`）: これまで、修正担当の分類を受け取る前に記録を公開すると、相手役が挙げた指摘の本文がそのまま差分の行のスレッドと記録の表に載った。分類を受け取らずに公開する経路は、修正担当を起動する前に所要時間の上限（`step_time`）で止まった場合と、起動した修正担当が時間切れになるか結果を返さなかった場合（`drive._fix_required` で `fixer.run_fixer` が `None` を返し、ラウンドを `errored` で残す経路）がある。再開して修正担当が `design_gap` に分類しても、`closing` は既にあるスレッドの本文を変えないので、本文は公開されたまま残る。この設計では、修正担当の起動の有無ではなく、指摘ごとに公開の区分が確定したかで公開を決める。修正担当を使う `run` で、修正担当へ渡す指摘（`FindingJournal.handable` が返す指摘）のうち、指摘の行が修正担当の分類（`apply_fix` が取り込んだ応答の `outcome`）をまだ持たない指摘は、どの経路で公開に来たかによらず、次のように扱う。`handable` が渡さない指摘（minor・nit と、直さずに残す指摘）は修正担当が分類せず `design_gap` にもならないので、今のとおり本文を公開する
  - `threads.opening` はスレッドを開かない。分類を受け取った後の公開で、通常の指摘は今のとおり本文で開き、`design_gap` と出所 `design_gap` の指摘は上の公開用の内容で開く
  - `_finding_rows` は、`指摘` の欄に固定の文「修正担当の分類を受け取っていない（本文は分類の後に載る）」を出し、本文を出さない。記録の表は公開のたびに作り直すので、分類の後の公開で通常の指摘は本文に置き換わる
  - 本文を伏せた指摘は、手元の結果 JSON の欄 `outputs.withheld`（`id`・`severity`・`text`）に載せる。レビューが分類を受け取らないまま終わった（上限で止まった）ときも、conductor と利用者はこの欄から本文を読む
  - 設計の不足は修正担当の分類で初めて分かるので、分類の前は、どの指摘が非公開の事情（プロジェクト MVV の P4）を含むかを決められない。そのため、分類の前の指摘はすべて本文を公開しない
  - 修正担当を使わない `run`（相手役のレビューだけの実行）は `design_gap` を作らないので、今のとおりにする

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
| `apply_fix` | critical の `design_gap` が欠けにも保留にもならない | `protect` を持つ指摘・番号 `C2` の `mvv` を持つ指摘は人に問う区分になる。`Value 5` は例外にならない。指示どおり `needs_user` で返した例外（根拠の欄あり）にも出所 `design_gap` が付き、置き換えた応答と同じくリリース承認ゲートの検査が省かない理由を返す | 根拠の欄が空なら欠け。設計の PR で `design_gap` が返ると未解決になる |
| `hold` | 区分・`held_by`・`origin` が書かれる | `design_gap` でない行（`pending`・`done` の行を含む）は `None` で何も変えない。`pending` の行の打ち直しは `cmd_hold` の観点で確かめる | 無い id は `None` |
| `design_gaps_of` | `key` が打ち直しで変わらない | 指摘が無ければ空の配列 | — |
| `result_outputs` | `design_gaps`・`exception_holds`・`lint` が必ず載る | 前の回の値が残らない | — |
| `exception_holds_of` | 例外の置き換えと指示どおりの例外で作った保留が、`hold_uid` と元の PR・HEAD つきで載る。設計承認ゲートに入る前の実装の PR の結果だけから `hold_uid` を得て印を書くと、別の番号の設計の PR の設計承認ゲートがその保留を選ぶ（`design_gate_holds` の観点と組にする） | `hold` で移した保留と、出所の無い通常の `needs_user` の見送りは載らない。`run` の結果 JSON（`cli._emit_verdict` の出力）に載り、ユニットの `--stop-on-hold` で `incomplete` を返すときも `outputs.exception_holds` から `hold_uid` を取れる | 指摘の本文・`design_missing` が載らない |
| `threads.sync`（`cli_report._publish` の入口から） | `design_gap` の重い指摘で新しく開くスレッドと、出所 `design_gap` へ移した指摘の既存スレッドへの返信に、固定の文と公開してよい参照だけが書かれる | 通常の指摘のスレッドは今のとおり本文と理由を書く | `design_missing`・指摘の本文・`reason`・`hold_reason` がスレッドに出ない。修正担当を起動する前に `step_time` で止まった `run` の公開と、起動した修正担当が結果を返さずラウンドが `errored` になった `run` の公開の両方で、分類の前の指摘のスレッドが開かれず、記録の表にも本文が出ない。再開して修正担当が `design_gap` に分類した後の公開では、公開用の内容でスレッドが開き、本文は一度も公開されない。通常の指摘に分類された指摘は、再開後の公開で本文のスレッドが開く |
| `_finding_rows` | `design_gap` の行と、例外の置き換えか `hold` で区分を変えた後の出所 `design_gap` の行に、`design_missing`・指摘の本文・修正担当の `reason`・`hold_reason` が出ない | `design_decision` が渡した文書のパスと、その blob の見出しに合えば出る | 合わない `design_decision`（作業場所の外のパス・無い見出し・自由な文）は出ない。作業場所のファイルにだけ足した（HEAD の blob に無い）見出しは出ない |

## 承認ゲート（`checks.py`・`asking.py`・`github.py`）

満たす決定: 決定 6・7、受け入れ条件 8・11

分け方の理由: 検査は既存の検査の並び（`CHECKS_BY_GATE`）に 1 つ足す形にし、承認資料の欄は既存の欄の組み立てと同じ場所（`asking.py`）に置く。Issue の一覧は `GitHub` のページ送りの読み方（`issue_numbers`）に題を足した関数にする。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `MvvFacts` | `checks.py` | 変更 | 欄 `design_gap_holds: tuple[str, ...] = ()`・`design_gap_unread: bool = False` を足す | 出所 `design_gap` の保留と、保留の記録かラベル付きの Issue の一覧を確かめられなかったことの印 |
| `check_design_gap_holds` | `checks.py` | 新設 | `check_design_gap_holds(f: MvvFacts) -> Optional[str]` | 出所 `design_gap` の保留が 1 件でもあるか、確かめられなかったとき、省かない理由の固定の文を返す |
| `CHECKS_BY_GATE` | `checks.py` | 変更 | リリース承認ゲートの並びの末尾へ足す | 設計承認ゲートは `check_review_holds` が読む `review_holds` に、引き継いだ保留も入れる（下の `_judge_pull`） |
| `design_gap_lines` | `asking.py` | 新設 | `design_gap_lines(rows: Optional[Sequence[tuple[int, str]]]) -> list[str]` | 欄「開いている設計の不足」の行。読めなければ読めなかったことを書く |
| `titled_issues` | `github.py` | 新設 | `GitHub.titled_issues(labels: Sequence[str] = (), state: str = "OPEN") -> list[tuple[int, str]]` | ラベルと状態の Issue の（番号, 題）を、ページ送りですべて読む |
| `release_gap_holds` | `domains/records/mvv_gate.py` | 新設 | `release_gap_holds(rows: Sequence[Mapping[str, Any]], repo: str, included: Optional[Sequence[int]], answered: AbstractSet[str]) -> tuple[Mapping[str, Any], ...]` | MVV の記録の行から、出所 `design_gap` の保留のうち、今回の版に収録する PR のもので、まだ人が承認していないものを選ぶ（純粋） |
| `design_gate_holds` | `domains/records/mvv_gate.py` | 新設 | `design_gate_holds(rows, repo: str, number: int, carried: AbstractSet[str], answered: AbstractSet[str]) -> tuple[Mapping[str, Any], ...]` | 設計承認ゲートで、判定する PR 自身の保留に加え、その PR が引き継ぐと印を書いた実装の PR の保留を選ぶ（純粋） |
| `gate_included` | `domains/release/record.py` | 新設 | `gate_included(hub: GitHub, number: int, production: str, formats) -> Optional[list[int]]` | 開いている版上げの PR に収録する PR の番号。`pinned_included` と同じ読み方（組み立てのコミットの「含む PR」の行）で、行が確定していれば空の並びも返し、確定できなければ `None`。件名からの推定はしない |
| `hold_uid` | 指摘の行と MVV の記録の行の欄 | 新設 | 文字列（`uuid4` の 16 進） | 保留を作った時点（`apply_fix` の例外の置き換え・指示どおりの例外・`hold`）に 1 回だけ振る、保留の一意な識別子。回答の照合と打ち直しの確かめに使う |
| `presented_holds` | `progress/gate`（提示の記録） | 変更 | 提示の記録（`read_presented` が読むもの）に欄 `holds: list[str]`・`reasons_shown: bool`・`reasons_sha256: str` を足す | 承認資料に提示した保留の `hold_uid` の集合と、資料を閲覧範囲を限れる保存先に作り保留の理由を載せたか。資料の識別子（`presentation`・`material_sha256`・`material_file_sha256`）と一緒に保存する。確定の時点の照合と資料の再利用の判定にだけ使い、回答済みの判定には使わない。正式版の提示（`release-steps present`）も同じ記録を書く |
| `answered_holds` | `progress/gate`（回答の事象） | 新設 | `answered_holds(st: store.Store, repo: str) -> frozenset[str]` | 人の承認の事象（`answering.answer` が記録した `approved` の回答）に保存した照合済みの `hold_uid`（事象の欄 `holds`）を集める。提示の記録は読まない |
| `hold_reasons` | NDF の状態の保存先 `holds/<hold_uid>.json` | 新設 | 指摘の本文・`design_missing`・`hold_reason` を持つ 0600 のファイル | 保留の理由の保存先。回答済みか人が閉じたときに消す。cross-review の掃除は触れない |
| `cmd_hold_close` | `domains/crossreview/cli.py` | 新設 | `ndf cross-review hold-close --hold <hold_uid> --answer <回答の記録の ID> (--restate <ファイル> \| --withdraw --issue <番号>)` | 理由を示せない保留を、人の回答の事象に結び付けて書き直すか取り下げて閉じる。`protect` か C・P の番号を持つ保留は取り下げられない |
| `included_of` | `domains/release/included_decide.py` | 新設 | `included_of(pull, commits) -> Optional[list[int]]` | 既に読んだ版上げの PR とコミットの並びから収録する PR を求める純粋な関数。`gate_included` もこれを使う |
| `store_id` | `domains/records/mvv.py` | 新設 | `store_id() -> Optional[str]` | MVV の記録の保存先の識別子。最初の書き込みで作る。無ければ `None` |
| `_judge_pull` | `domains/records/mvv_gate.py` | 変更 | シグネチャは同じ | 判定の前に保留を選ぶ。リリースは `release_gap_holds` の結果を `design_gap_holds` に入れ、設計は `design_gate_holds` の結果を `review_holds` に足す。`titled_issues` を呼び、`design_gap_unread` を埋める。PR コメントへ渡す値と承認資料へ渡す値を分ける |

- `check_design_gap_holds`: 件数と、一覧を読めなかったことだけを固定の文で返す（指摘の本文は `check_review_holds` と同じく保留の欄にだけ置く）。
- 承認済みの MVV が無いプロジェクト: これまで `drive_mvv._mvv_results` は、承認済みの MVV が無いと MVV の記録に保留を書かず、`mvv_gate._judge_pull` も `_read_records` の前で戻っていた。この設計では、出所 `design_gap` の保留の行（`hold_uid`・出所・例外の根拠を持つ行）だけは、MVV 判定の有無によらず `_record_mvv` が MVV の記録に書く（判定の欄は空のまま）。`_judge_pull` は、承認資料の入力を作る処理（新設の `_material_inputs`）を、承認済みの MVV の有無の分岐（今の `mvv_unapproved` の早期終了）より前に呼ぶ。この処理は、保留の選択（`release_gap_holds`・`design_gate_holds`）と、リリース承認ゲートでのラベル `design-gap` の開いた Issue の一覧（`titled_issues`）の取得をまとめて行い、承認資料の `material_holds`・欄「開いている設計の不足」と提示の記録の `holds` に渡す。保留の選択だけを早期終了に足すと、承認済みの MVV が無いプロジェクトのリリース承認者に、開いている設計の不足の Issue が載らないためである（受け入れ条件 11）。承認済みの MVV が無いプロジェクトはもともとゲートを省かないので、判定は変わらない。変わるのは、保留と開いた Issue が承認資料に載り、保留が人の承認で回答済みになることだけである。承認済みの MVV の有無で保留が承認者に届くかが変わると、設定や引数によって同じ工程が働かないことになるためである（Value 4）
- `release_gap_holds`: 変える前は、`review_prs` がリリース承認ゲートで空を返し、`_judge_pull` は `review_holds` にしか値を渡さない。ゲートの出力（`gate_outcome`・`stopped`）へ渡す保留の `rec.holds` も、リリースでは `None` である。変えた後は、`_judge_pull` がリリース承認ゲートのときだけ、`_read_records` で読んだ MVV の記録の行をこの関数に渡す。選ぶ規則は次のとおり。
  - 出所が `design_gap` で、対象リポジトリが `repo` の保留の行
  - 行の PR が `included` に入る。`included` は `release.record.gate_included` の値で、開いている版上げの PR の組み立てのコミットに書いた「含む PR」の行から読む（承認前の資料と同じ範囲を `pinned_included` と同じ読み方で取る）。PR の番号で選ぶので、スカッシュでマージした変更も、スプリントのブランチの中の PR も対象になる
  - `included` が確定した空の並びなら、選ぶ保留は無い。確定できない（`None`）ときは、PR で絞らず、承認されていないすべての出所 `design_gap` の保留を選ぶ（承認を省かない側）。`included_pulls` のように件名から推定した値は使わない。推定の空配列を確定した範囲として扱うと、今回の版の保留が資料から抜けるためである
  - 行の `hold_uid` が `answered` に無い。`answered` は `progress/gate` の `answered_holds` が返す集合である
- リリースで保留の記録を確かめられないとき: これまでの `_read_records` は、`review_prs` が空のリリース承認ゲートでは、記録を読めなくても理由を保留（`holds`）に渡さず、壊れた行（`broken`）も警告にするだけだった。この設計では、リリース承認ゲートで次のどれかに当たれば、保留の集合を空とみなさず「確かめられなかった」として扱う。(1) `mvv.validation_rows` が例外を送った。(2) 壊れた行が 1 件以上ある。(3) ラベル `design-gap` の一覧の取得が `GitHubError` になった。どれでも `design_gap_unread` を真にし、`check_design_gap_holds` が MVV 判定での省略を止める。承認資料には、読めなかった記録の場所と理由（`records_unreadable` と同じ文）を書く。確定の前の照らし直し（下の「回答の照合」）では (1) と (2) だけを確かめ、当たれば承認を確定しない。(3) のラベル付きの Issue の一覧は承認資料の欄「開いている設計の不足」を作るための入力で、承認の対象の保留は MVV の記録と収録する PR の集合で選ぶので、確定の時点では取り直さない（取り直しても提示した保留との照合に使われず、確定のたびに GitHub の一覧の取得がページ数だけ増えるため）。(3) の失敗は、資料を作った時点で `design_gap_unread` を真にし、MVV 判定で省かない理由として残る。(1)・(2) で承認を確定しないのは、壊れた行に出所付きの保留が含まれていたかを判別できず、空の集合と同じ扱いにすると、読み取りに失敗した保留が資料から抜けたまま承認が確定するためである
- `design_gate_holds`: 変える前は、設計承認ゲートの `review_prs` が判定する設計の PR の番号だけを返すので、実装の PR で `hold` した保留は、別の番号の設計の PR では読まれない。変えた後は、判定する PR 自身の出所付きの保留に加え、`carried` に入る保留を選ぶ。`_judge_pull` は、選んだ保留のうち `review_prs` の外（引き継いだ実装の PR）のものを、既存の `review_holds` の結果へ `hold_uid` で重複を除いて足す。`check_review_holds` がこの欄を読むので、別の番号の実装の PR から引き継いだ保留でも、設計承認ゲートの省略の判定（fast・auto）が止まる。`design_gap_holds` の欄はリリース承認ゲートだけが使い、設計承認ゲートでは埋めない。`carried` は、設計の PR の差分の設計書にある印 `<!-- ndf-design-gap-hold: <hold_uid> -->` から読んだ `hold_uid` の集合である。conductor は、承認ゲートへ渡した保留を同じバージョンの設計のやり直しへ引き継ぐとき、決定 7 の記録と一緒にこの印を書く（手順書に書く）。印に書く `hold_uid` は、`hold` で移した保留なら `hold` の結果の `outputs.hold` から得る。`apply_fix` が作った保留なら、その保留を作った実装の PR の cross-review の結果 JSON の `outputs.exception_holds`（「設計の不足の取り込みと報告」の `exception_holds_of`）から得る。どちらも承認ゲートに入る前に手元で得られる出力である。承認ゲートの PR コメントからは得ない。別の番号の設計の PR の設計承認ゲートは印が無いとその保留を選べず、ユニットの実装の PR には設計承認ゲートが無いので、PR コメントを待つ手順では印を書く時点で `hold_uid` が手に入らないためである。設計をやり直す PR が別の番号でも、印で元の実装の PR の保留と結び付く。印の無い保留は、リリース承認ゲートが拾う
- 保留の識別子: 照合には指摘の表示用の id を使わない。`FindingJournal._next_id` はラウンドと順番から id を振るので、別の状態の保存先や状態の作り直しで、別の指摘に同じ id が振られる。保留を作った時点に `hold_uid` を振り、指摘の行と MVV の記録の行の両方に保存する。同じ指摘が打ち直しで再び返り、新しい保留が作られた場合は、新しい `hold_uid` として扱い、改めて承認を求める（前の承認を流用しない）
- 回答の照合: 保留を回答済みにするのは、人による承認を確定する事象だけである。人と AI が同じ入口を使う（Value 15）ので、照合は `ndf answer give`（`entry._cmd_give`）ではなく、回答を記録する共通処理 `answering.answer` の中で行う。リリースの `release.take_reply` と設計の `carrying.take_carry` も `answer` を直接呼ぶので、直接コマンドで回答した承認者と、リリース依頼や会話で回答した承認者が、同じ照らし直しを受ける。`ndf records mvv answer`（`mvv.record_answer`。改訂の兆候を書く処理で、AI も打てる）は使わない。手順は次のとおり。
  - 提示: 承認ゲートが承認資料を出すとき、資料に載せた保留の `hold_uid` の集合（`holds`）と、理由を載せたか（`reasons_shown`）を、資料の識別子（`presentation`・`material_sha256`）と一緒に提示の記録に保存する。保留が 1 件以上あり、その理由を承認者が閲覧できる場所に示せないときは、質問を出さない（下の「理由を示せない保留があるときは提示しない」）
  - 資料の出し直し: これまで `asking._write_pair` は、対象の HEAD・マージ先などが前の提示と同じなら、前の資料を再利用した。`hold` は別の PR の記録を更新するので、これらの値は変わらず、保留が増えても前の資料が使われ続ける。この設計では、再利用の条件に、保留の集合と、理由を載せたか（`reasons_shown`）と、理由の資料の sha256（`reasons_sha256`）の 3 つを足す。理由の資料の sha256 を入れるのは、`hold-close --restate` で同じ `hold_uid` のまま理由を書き直したときに、書き直す前の資料への回答で保留が回答済みにならないようにするためである。資料を作るたびに MVV の記録の最新の行から承認されていない保留を選び直し、今回の保存先で理由を載せられるかを確かめる。前の提示と `holds`・`reasons_shown`・`reasons_sha256` のどれかが違えば再利用せず、最新の行から資料を作り直す。閲覧範囲を限った資料（理由の本文を含む）を、限れない保存先で出し直すときに、理由の本文を含む旧資料を広い範囲へ出さないためである。理由を示せずに止まった資料（下の「理由を示せない保留があるときは提示しない」）は提示の記録を書かないので、保存先を直して作り直すときに再利用されることはない。提示の識別子（`presentation`・`material_sha256`）と保留の欄（`holds`・`reasons_shown`・`reasons_sha256`）は、同じ提示の記録の書き込みで一緒に差し替える。識別子だけが新しく保留の集合が古い（またはその逆の）提示の記録を作らないためである。提示の識別子が変わるので、リリース依頼のリクエストの ID も変わり、出し直す前のリクエストへの回答は使われない
  - 確定: `answer` が承認（`approved`）を記録するとき、渡された資料の識別子が提示の記録と一致することを、今の照らし合わせ（`_missing_presented`・`merge_approval.seen_pairs`）で確かめる。一致すれば、その提示の `holds`（提示した `hold_uid` の集合の全体）を、回答の事象の欄 `holds` に写して保存する。理由を示せない保留を含む資料は提示しないので、提示した保留はすべて理由とともに承認者に示されている。`answered_holds` は事象のこの欄だけを読む。提示の記録は質問ごとに 1 つで、資料を出し直すと置き換わるので、後から読むと以前に承認した保留を回答済みと確かめられないためである。変更要求・却下では `holds` を書かない
  - 人の承認に数える回答: 事象の `holds` を書くのは、人の回答を受け取った次の 3 つの経路の回答だけである。人とリリース依頼の経路を同じに扱う（Value 15「人も AI も同じ入口から使える」）ため、`Answer.by` の値だけでは決めない
    - `ndf answer give` と会話の回答の引き継ぎ `carrying.take_carry`: 回答者（`Answer.by`）が人の回答
    - リリース依頼の回答 `release.take_reply`: 既存の中継元の検証を通った回答。`take_reply` は、今の提示へのリクエスト（`request_id`）への回答を、外のオーガナイザーの回答ファイルか計画のステートマシンのまとめたリリースの記録（`_organizer_reply`）から読み、選択肢と見た対象（`seen`）を確かめてから `answer` を呼ぶ。回答と保留の集合の結び付きは、リクエストの ID で検証する。リクエストの ID（`asking.request_id`）は提示の識別子（`presented_id`）から作られ、資料を出し直すと別の ID になる。提示の記録は、その提示で資料に載せた保留の集合（下の「提示」）を持つ。そこで `take_reply` は、回答が今の提示の記録から作り直した ID のリクエストに結び付くときだけ、人の回答を中継した印（`Answer` の新しい欄 `relayed_human: bool`。既定は偽）を立てて `answer` へ渡す。印の立った回答は、`Answer.by` が `organizer` でも人の回答として数え、事象の `holds` にはその提示の保留の集合だけを写す。選択肢と見た対象（`seen`）の確かめは、回答の形と HEAD の確かめで、人が資料を見たことの証拠には使わない。オーガナイザーは、人がその提示のリクエストに回答した結果だけを、そのリクエストの ID で記録する。中継する AI が人の回答を偽ることは、このプロジェクトのレビューの脅威の範囲（うっかりと権限の無い人だけ。 https://github.com/devbasex/ai-plugins/issues/2773 ）の外で、この設計では防がない。結び付きの確かめ方は、回答の読み元で次のように分ける
      - 計画のまとめたリリースの記録: 今の `release_assemble._recorded_result` が作る `release_recorded` の値はリクエストの ID を持たない。回答側の値に ID を足すことはせず、`_organizer_reply` が `release_request_of` で今の提示の ID（`request_id(q)`）のリクエストを引けたことを結び付きとする。`_organizer_reply` は回答と一緒に、引くのに使った ID を返す（戻り値を `(回答, ID)` の組にする）。`take_reply` は返った ID が今の提示の ID と一致するときに印を立てる。計画の記録は ID で引いた元のリクエストに付くので、別の提示のリクエストの記録が返ることはない
      - 外のオーガナイザーの回答ファイル: 今の `external.read_answer(root, request_id(q))` も今の提示の ID でファイルを引く。同じく、引くのに使った ID を返して照らす
      - どちらの読み元でも、今の提示の ID で引けなかった回答には印を立てない
      - 確かめ: まとめたリリースの通常の経路（耐久ワークフローが `release_recorded` を書き、`take_reply` が読む）で、承認の回答に印が立ち、提示した保留が回答済みになる。資料を出し直した後に、出し直す前のリクエストの記録しか無ければ印は立たない
    - 数えないもの: 印の無い `organizer` の回答（`take_reply` を通らずに `answer` へ渡された回答）、MVV 判定などの自動判定でゲートを省いた回答、AI が回答者の回答。これらでは `holds` を書かない
  - 確定の前の照らし直し: `answer` は、承認を記録する前に、承認の対象のゲートの承認されていない保留を選び直し（リリースは `release_gap_holds`、設計は `design_gate_holds`）、提示した集合と比べる。提示の後に増えた保留があるか、記録を確かめられない（上の「リリースで保留の記録を確かめられないとき」の (1)・(2)。ラベル付きの Issue の一覧は取り直さない）ときは、承認を記録せず `stopped`（`precondition`。「承認資料を出した後に保留が増えたか、保留の記録を確かめられないので、資料を出し直す」）を返す。承認者が見ていない保留のまま承認が成立しないようにするためである
  - 保留の追加との一貫: `answer` の排他（`store.approval_lock`）は承認のステートマシンごとで、`hold` は別の PR の状態ファイルと MVV の記録を更新するので、照らし直しの後に保存された保留は、この排他では止められない。そこで、排他を広げず、保留の世代を照合する。指紋 `holds_digest` は、今回の承認を適用した後に残ると期待する、承認されていない保留の集合から作る（`hold_uid` を昇順に並べた sha256）。集合は、照らし直しで選び直した承認されていない保留から、今回の承認で事象の `holds` に写す `hold_uid` を除いたものである。事象の `holds` に写すのは提示の `holds` の全体なので、除く集合は提示の `holds` と同じになる（理由を示せない保留を含む資料は提示しないので、提示の中に除かずに残す保留は無い）。提示の後に増えた保留があれば照らし直しで止まるので、確定する時点のこの集合は、ふつう空になる。`holds_digest` を GitHub へ書く承認の証跡と回答の事象の両方に書く。証跡を有効と認める側（`core/merge_approval.merge_judgment`。リリースや設計のマージの前に、PR の証跡の行から有効な承認を選ぶ処理）は、その時点の承認されていない保留を選び直して指紋を作り、証跡の `holds_digest` と違えば証跡を無効として扱う。選び直す時点では今回の承認が `answered_holds` に入っているので、承認した保留は集合から外れ、同じ承認だけでは指紋は変わらない。回答前の集合から指紋を作ると、承認した保留が回答後の集合から消えるので、提示した保留をすべて承認しても指紋が合わず、マージもリリースも止まる。照らし直しの後に保留が足されたときだけ、その保留が選び直した集合に残って指紋が合わなくなり、その保留を確認していない承認の証跡ではリリースもマージも進まない
    - この版より前に書いた証跡: これまでの証跡（`MergeRow` とリリースの承認の証跡）は `holds_digest` の欄を持たない。欄の無い証跡は、選び直した承認されていない保留が空のときだけ有効とし、1 件でもあれば無効にする。空の集合の sha256 と比べて無効にすると、保留の無い承認済みの PR まで承認を取り直すことになり、版上げをまたいで人の回答を保つ約束（Value 3）に反するためである。確かめ: 欄の無い承認の証跡がある PR で、保留が無ければ記録済みの承認からマージを再開でき、保留が 1 件あれば止まる
  - 正式版の提示と回答: これまで、正式版の承認は `release-steps present`（`trail.present`）で資料を版上げの PR に提示し、`release-steps answer`（`trail.answer`）で承認の証跡（`ndf:release-approval`）を書いていた。この経路は `asking._write_pair` と `answering.answer` を通らない。耐久ワークフローのまとめたリリースの回答（`ndf lanes answer`）も `trail.answer` で証跡を書く。この設計では、保留の選択・提示の記録・確定の前の照らし直し・事象への `holds` の保存を、共通の部品（`progress/gate` に新設する `hold_confirm`。`answering.answer` もこの部品を呼ぶ）にまとめ、正式版の提示と回答にも同じ規則を当てる
    - 資料: 承認資料を読み手役に確かめさせる `document-rebuild gate --gate release` が、設計承認とリリース承認のゲートと同じ `_material_inputs` を呼ぶ。版上げの PR の収録範囲で承認されていない保留を選び、保留の欄（公開してよい参照だけ）と、欄「開いている設計の不足」（ラベル `design-gap` の開いた Issue。読めなければ「読めなかった」）を資料へ入れる。保留の理由は資料に入れず、下の「理由の資料」に分ける。正式版の資料は `trail.present` が全文を版上げの PR のコメントに載せるので、資料に入れたものは PR の読者に届くためである。保留の欄は、NDF が書く範囲の印 `<!-- ndf-release-holds-begin -->` と `<!-- ndf-release-holds-end -->` で囲み、中に入れた保留の集合の印 `<!-- ndf-release-holds: <hold_uid>,... -->` と、理由の資料の sha256 の印 `<!-- ndf-hold-reasons: <sha256> -->` を置く。読み手役にはこの範囲を直させない（読み手役の指示に書き、直した結果は下の提示で照らす）。以後の手順は、この資料（`outputs.material`）と理由の資料（`outputs.reasons`。パスと sha256）を使う。版上げの PR を作る前からある保留も、収録する PR のものなら選ばれる
    - 提示（`release-steps present`）: 提示のコメントを書く前に保留を選び直し、今の記録から保留の欄（範囲の印の内側の全文。PR へのリンク・`hold_uid`・例外の根拠の表示を含む）を作り直して、資料の同じ範囲と文字どおり比べる。隠し印だけでなく表示の欄も比べるので、読み手役が印を残したまま参照や根拠の表示を削ると止まる。さらに、保留の理由の保存先（下の「保留の理由の保存先」）から理由の資料を作り直し、その sha256 が資料の印と、渡された理由の資料のファイルの両方と一致することを確かめる。理由の資料は `--reasons <ファイル>` で受け取る。どれかが違うか、MVV の記録を確かめられない（上の (1)・(2) と、下の「記録の保存先が違う環境」）か、理由を示せない保留がある（下の「理由を示せない保留があるときは提示しない」）ときは、提示せず `stopped`（`precondition`。「資料の保留が今の記録と合わない。`gate` から資料を作り直す」）を返す。合えば、提示の記録に `holds` と、資料の sha256（`trail.material_digest` と同じ値）と理由の資料の sha256 の組を書き、`reasons_shown` を真にする。読み手役が資料を直して保留の欄を変えても、作り直した理由の資料と照らすので、理由を示していない資料で `reasons_shown` は立たない
    - 回答（`release-steps answer` と `ndf lanes answer`）: 人の承認（`--by user`）では、証跡を書く前に、渡された資料の sha256 と理由の資料の sha256 の組から提示の記録を引く。承認者に示した 2 つの資料を同じ承認に結び付けるためである。続けて、上の「確定の前の照らし直し」と同じく保留を選び直して比べる。提示の記録が無いか合わなければ、証跡を書かず `stopped`（`precondition`）を返す。理由の資料は、保留の理由の保存先から作り直した sha256 が提示の `reasons_sha256` と一致することも確かめる（提示の後に `--restate` で理由が書き直されていれば止まる）。合えば、証跡に `holds_digest` を書き、事象に `holds` を写す（`answered_holds` が読む）
    - MVV 判定の回答（`--by mvv`）: これまでの `_answer_mvv` は提示を必要とせず、`_judge_pull` が省けると判定した後に足された保留を確かめなかった。この設計では、証跡を書く直前にも収録範囲の承認されていない保留を選び直し、1 件でもあるか記録を確かめられなければ、証跡を書かず `stopped`（`precondition`。「MVV 判定の後に保留が足された。承認資料を作って人に問う」）を返す。MVV 判定の回答は保留を回答済みにしない
    - 証跡を書いた後の確かめ: 回答（`--by user` と `--by mvv` の両方）は、証跡を書いた後に、もう一度収録範囲の承認されていない保留を選び直す。証跡に書いた `holds_digest` の期待値と違えば（照らし直しと証跡の書き込みの間に `hold` が行を書いた）、下の「PR が取り込み済みのとき」と同じ却下の経路で、書いたばかりの承認を取り消す。`hold` は行を書いてから証跡を読み、回答は証跡を書いてから行を読む。どちらも書いてから相手の側を読むので、重なっても少なくとも一方が他方の書き込みを見つけて承認を取り消す。保留を読み直してから証跡を書くまでの間の追加も、CD がマージする前に却下の証跡として CD に届く
    - 耐久ワークフローのまとめたリリースでの受け渡し: 理由の資料を、提示から回答まで次のように渡す
      - 耐久ワークフロー（`lanes-release`）は、`gate` の結果の `outputs.reasons`（パスと sha256）を受け取り、`release-steps present` に `--reasons` で渡す
      - `_plan_ended` が作る知らせ `release_ready` の中身に、`material_file`・`material_sha256` と並べて `reasons_file`・`reasons_sha256` を足す。保留が無い版では両方とも空にする
      - オーガナイザーは、`material_sha256` と同じく `sha256sum <reasons_file>` が `reasons_sha256` と同じかを確かめ、承認資料と一緒に理由の資料を利用者に示す（手順書 `parallel.md` の手順 1 に書く）
      - `ndf lanes answer` の `_evidence_argv` は、リクエストに保存した `reasons_sha256` を `release-steps answer` の `--reasons-sha256` へ渡す。`release-steps answer` はこの値と資料の sha256 の組で提示の記録を引く
      - 確かめ: 保留がある版のまとめたリリースを、耐久ワークフローの入口から `release_ready`・`ndf lanes answer` まで通し、承認で保留が回答済みになる。保留が無い版は今のとおり通る
    - 収録範囲の読み直しを増やさない: `trail.present` と `trail.answer` は、変更点の照合（`notes_gap`・`recorded_notes`）のために、版上げの PR と組み立てのコミットの範囲を既に読んでいる。収録範囲は、その段階で読んだ PR とコミットの並びから、純粋な関数 `included_of(pull, commits)`（`pinned_included` と同じ「含む PR」の行の読み方）で求める。`gate_included` を別に呼んで同じ範囲を取り直さない。各段階は今の状態を読み直すが、同じ段階の中で 2 回読まない
  - 記録の保存先が違う環境: 正式版の `gate`・`present`・`answer` は、保留を作った環境と同じ MVV の記録（環境変数 `NDF_MVV_STATE_DIR` の保存先）を読めるとは限らない。`mvv.validation_rows` は記録のファイルが無いと空を返すので、別の環境では空の集合どうしで照合が通る。そこで、次のようにする
    - MVV の記録の保存先の識別子 `store_id`（`uuid4` の 16 進）は、cross-review の `run` と `hold` が最初に動いたときに、記録の行の有無によらず同じ保存先のファイルへ書く（`mvv.ensure_store`）。承認済みの MVV が無く保留も無いプロジェクトでも、PR をレビューした環境には `store_id` があり、空の記録を「確かめられた空」として扱える。`run` と `hold` は、結果の `outputs.mvv_store` にこの値を返す。確かめ: 承認済みの MVV も保留も無いプロジェクトで、cross-review の後の初回の正式版を `gate`・`present`・`answer` で提示して承認できる
    - レーンがリリースを頼むリクエストの本文に、そのレーンのレビューで得た `mvv_store` を載せる。正式版の `gate`・`present`・`answer` は、まとめた各リクエストの `mvv_store` が手元の `store_id` と一致することを確かめる。1 つでも違えば「確かめられなかった」として扱い、上の (1)・(2) と同じく止まる
    - 手元に記録のファイルが無い（`store_id` も無い）ときも、空の集合とみなさず「確かめられなかった」として扱う
    - レーンを通らない手作業のリリースでは、引き継ぐリクエストが無い。そこで、`gate`・`present`・`answer` は引数 `--mvv-store <id>`（複数可）を受け取り、手元の `store_id` と照らす。値は、収録する PR をレビューした cross-review の結果の `outputs.mvv_store` から写す（手順書に書く）。手作業のリリースで `--mvv-store` が無いか手元と違えば「確かめられなかった」として止まる。記録のファイルがあるだけでは通さない
  - マージ済みの PR の保留と、承認済みの版上げの PR: 正式版の CD（`release-cd.yml` の `release-steps merge`）は PR のコメントの証跡だけで判定し、手元の MVV の記録を読めない。そこで、保留を足す処理が、収録範囲に入った PR の保留を、CD が読む証跡の側へ反映する
    - 順序: 保留を足す処理（`cmd_hold` と、`run` が出所付きの保留を書く `drive_mvv._record_mvv`）は、まず保留の理由と MVV の記録の行を書き（`cmd_hold` の手順 (2)）、その後に保留の PR の状態を `GitHub.pull` で読む。行を書いた後に読むので、そのとき PR が取り込まれていなければ、後から組み立てる版上げの PR の提示と回答は必ずこの行を読む。取り込まれていなければ、ここで完了する。取り込み済みかは、マージ済み（`merged`）か、閉じた PR を `strict` の squash で本番へ入れた（`release.record.closed_squash` が PR を返す）かで決め、版上げの PR の取り込み済みの判定にも同じ規則を使う。`closed_squash` が GitHub を読むのは閉じていてマージされていない PR だけなので、開いた PR では呼び出しは増えない。呼び出しの回数は、`hold` 1 回につき `GitHub.pull` が 1 回である。`run` が同じ PR の保留を複数書くときは、すべての行を書いた後に 1 回だけ読む（PR ごとに 1 回）。記録を書く前の状態は使えない（書く前に読んだ状態は、書いた後のマージを見落とす）ので、この 1 回は省けない
    - PR が取り込み済みのとき: 保留の PR を収録する開いた版上げの PR を `gate_included` で探す。無ければ完了する（次に組み立てる版上げの PR の資料に載る）。あり、その PR に有効な承認の証跡があれば、`trail.answer` の却下の経路で「承認の後に保留が足された」理由の却下を書き、承認を取り消す。却下は既存の経路と同じく、マージキューに入っていれば外す。証跡の印を含むコメントなので、CD の `approval-check` も起動し直して承認なしと判定する。承認者は資料を作り直した提示で、改めて回答する
    - 打ち直し: 却下の投稿とマージキューから外す操作を分けて扱う。既存の `trail.answer` は却下のコメントを先に書き、キューから外せなければ `CopyFailed` を返す。そこで打ち直しでは、版上げの PR の最新の判定を読み、(1) 有効な承認が残っていれば却下を書く。(2) この保留の理由で書いた却下（却下の行に `hold_uid` を書く）が既にあり、PR がまだマージキューにあれば、却下は書かずに、既存の却下のコメントを元に `trail.resume` でキューから外す操作だけをやり直す。(3) 却下があり、キューにも無ければ何もしない。同じ `hold` を打ち直しても、却下のコメントは増えず、キューから外れるまで続きをやり直せる
    - 失敗: 版上げの PR を確定できないか、却下を書けないときは、`hold_state` を `pending` のまま `stopped`（`io`）で止まる。保留の行は既に書いてあるので、手元の提示と回答はこの保留を読む。打ち直しは、PR の状態の確かめと却下だけをやり直す
    - 保留の PR を収録した版上げの PR が既にマージされていれば、その版はリリース済みである。保留は残し、`stopped`（`precondition`。「保留の PR を収録した版はリリース済み」）で conductor に返す。リリースの後に見つかった不具合と同じく、人に問う
    - マージ済みの PR への `hold` は拒まない。マージ後に見つかった保護の対象や C・P の操作も、起票の成否によらず保留として承認ゲートへ渡すためである
    - 採らなかった案: (1) マージ済みの PR への `hold` を拒み、起票だけにする（Issue があるだけでは MVV 判定での省略を止めず、承認を経ずに配布されうる）。(2) すべての `hold` で版上げの PR に「保留の追加」のコメントを書く（マージ前の PR では不要な照会と投稿が `hold` のたびに増える）
- PR コメントと承認資料の分け方: これまで `_judge_pull` はゲートの出力の `holds` を、PR コメント（`_recorded` が書く判定の記録。公開されうる）と承認資料の両方に使っていた。`review_holds(hidden=publish.WITHHELD)` が伏せるのは伏せて書いた記録だけで、投稿先の閲覧範囲は判定しない。そこで、出所 `design_gap` の保留は 2 つに分けて渡す
  - PR コメント（`outcome["holds"]`）: 件数と、公開してよい参照（保留の PR へのリンクと `hold_uid`）だけ。指摘の本文・`design_missing`・`hold` の理由・例外の根拠の文は渡さない
  - 承認資料（`outcome["material_holds"]`。`asking.py` が資料へ直接書く）: 保留ごとの PR へのリンク・`hold_uid`・例外の根拠。承認資料には公開してよいものだけを載せ、自由記述（指摘の本文・`design_missing`・`hold_reason`）は下の「理由の資料」に分ける。自由記述には秘密や利用者のデータが書かれうるうえ、正式版の承認資料は PR のコメントに載るためである
    - 承認資料に載せるもの: 固定の文と公開してよい参照だけである。保留ごとの PR へのリンク・`hold_uid`・例外の根拠を載せる。例外の根拠は、MVV の記録の行の `protect` の種類か C・P の番号である。どちらも無い保留（機械が見分けられず、conductor が `hold` で承認へ移した保留）では、根拠として固定の文「conductor が承認へ移した」だけを載せ、理由の `hold_reason` は載せない
    - 理由の資料: 指摘の本文・`design_missing`・`hold_reason` は、承認資料とは別のファイル（理由の資料）に書く。承認資料は PR のコメントに載りうるので、理由を入れない。理由の資料は、下の「保留の理由の保存先」から NDF が作り、AI も読み手役も書き換えない。閲覧範囲を限れる保存先（確かめ方は #5204 の設計 [issue-5204-design.md](../5204/design.md) が承認資料に使うものと同じ）に置き、承認者には承認資料と一緒に示す。PR にもコメントにも載せない。承認資料には、理由の資料の sha256 の印だけを置く
    - 保留の理由の保存先: 保留を作る処理（`cmd_hold` の手順 (2) と `drive_mvv._record_mvv`）は、MVV の記録の行を書く前に、指摘の本文・`design_missing`・`hold_reason` を、MVV の記録と同じ NDF の状態の保存先の `holds/<hold_uid>.json` に書く（ディレクトリは 0700、ファイルは 0600）。cross-review の状態ファイルは読まない。状態ファイルは任意の `--state-dir` にあり、既定の保存先は閉じた PR から 30 日で掃除（`store.sweep`）されるので、承認までに期間をまたぐと理由が消えるためである。このファイルは、その `hold_uid` が回答済みになったとき（`answered_holds` に入ったとき）か、人が閉じたとき（下の「理由を示せない保留を人が閉じる」）に消す。役目を終えた保留の理由だけを片付けるためである（Value 6）。cross-review の掃除はこのファイルに触れない
    - 読めないか限れないとき: 承認資料には共有してよい参照（保留の PR の番号と `hold_uid`）だけを載せる。理由の資料の保存先の閲覧範囲を限れなければ、理由の資料を作らない
    - 理由を示せない保留があるときは提示しない: 保留が 1 件以上あり、どれかの理由を示せない（保留の理由の保存先にファイルが無いか、理由の資料の保存先の閲覧範囲を限れない）ときは、その資料で質問を出さない。`_write_pair` と正式版の提示は `stopped`（`precondition`）を返し、示せなかった `hold_uid` と原因を出す。承認者は理由を読めない保留について判断できない（Value 1）。さらに、その保留を除いて承認を確定しても、指紋の期待値に残るので指紋は一致し、次の版が元の PR を収録しなければ `release_gap_holds` も拾わない。そのため、理由を示せない保留を承認者に渡さない
    - 理由を示せない保留を人が閉じる: 保存先を直しても理由のファイルが戻らない（別のマシンで作った・消えた）保留のために、人が保留を閉じる操作 `ndf cross-review hold-close` を設ける。閉じる判断は、ほかの承認と同じく人の回答の事象に結び付ける
      - 問い方: 理由を示せない保留があると、承認ゲートは承認の質問の代わりに、その保留の扱いを問う質問（区分 `ndf-gate`）を `asking` の通常の提示で出す。資料には保留の参照（PR へのリンクと `hold_uid`）、例外の根拠（`protect` の種類か C・P の番号）、理由を読めない原因を載せ、提示の記録に `holds` として保存する。回答は `answering.answer` で記録する（`ndf answer give` か会話の回答の引き継ぎ）
      - `hold-close --hold <hold_uid> --answer <回答の記録の ID> (--restate <ファイル> | --withdraw --issue <番号>)` は、指定の回答の事象が人の回答で、その提示の `holds` に `hold_uid` を含み、選んだ選択肢が引数と同じときだけ動く。合わなければ `invalid` で止まる。`--by` の自己申告では受けない
      - 理由を書き直す（`--restate`）: 利用者が書いた理由を、保留の理由の保存先へ書く。保留は閉じず、次の資料で理由とともに承認を求める（理由の資料の sha256 が変わるので、前の資料は使われない）
      - 取り下げて Issue へ移す（`--withdraw`）: ラベル `design-gap` の Issue の番号を受け、保留を閉じる。閉じたことを回答の事象と同じ記録に `disposition: withdrawn` として書き、`answered_holds` はこの `hold_uid` も返す。Issue は資料の欄「開いている設計の不足」に載り続ける
      - 人の承認が必須の保留は取り下げられない: 例外の根拠に `protect` の種類か C・P の番号を持つ保留には、質問に取り下げの選択肢を出さず、`hold-close --withdraw` も `invalid` で止まる。このような保留は、理由を書き直して通常の承認を受けるまで承認されていない保留に残る。Issue へ移すだけでは、その変更を人が判断しないまま配布されうるためである（共通原則の「必ず人の承認が要る操作」）
- `_judge_pull` の順序: リリース承認ゲートでは、承認済みの MVV の有無の分岐と判定（`judge_with`）の前に、`_material_inputs` の中で `GitHub.titled_issues(["design-gap"])` を 1 回呼ぶ。`GitHubError` なら `design_gap_unread` を真にし、承認資料の欄には `None` を渡す（`design_gap_lines` が「読めなかった」と書く）。読めれば同じ並びを承認資料の欄に渡し、2 回読まない。
- `titled_issues`: `issue_numbers` と同じ件数の確かめ（`totalCount` と合わなければ `GitHubError`）と、ページ数の上限（`github.list-pages`）を使う。ページのクエリ（`github_pulls.ISSUE_PAGE`）へ `title` を足す。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `titled_issues` | 読んだ件数が合わない・ページの上限 | 読み込みの途中の変更・件数が多い | `titled_issues` | `GitHubError` を送る | 呼び手が読めなかったことにする | 承認資料を作り直すと再び読む |
| `design_gap_lines` | `rows` が `None`（読めなかった） | GitHub の失敗 | 呼び手（承認資料を作る側） | 欄に「読めなかった」と書き、`design_gap_unread` を真にして承認ゲートを MVV 判定で省かせない | 承認資料の欄 | 作り直して再試行できる |
| `check_design_gap_holds` | MVV の記録を読めない・壊れた行がある | 記録の壊れ・権限 | リリース承認ゲートの `_read_records` | `design_gap_unread` を真にして省かない。設計承認ゲートは既存の `review_holds` と同じ扱い | 承認資料に読めなかった記録と理由 | 記録を直して資料を作り直す |
| `answering.answer` | 確定の前の照らし直しで、保留が増えたか記録を確かめられない | 提示の後の `hold`・記録の壊れ | `answer` の排他の中 | 承認を記録せず、証跡も書かない | `stopped`（`precondition`） | 資料を出し直して回答し直す |
| 証跡を有効と認める処理 | 証跡の `holds_digest` が今の保留の指紋と違う | 照らし直しの後の `hold` | `core/merge_approval.merge_judgment` | 証跡を無効として扱う | 承認が無いときと同じ | 資料を出し直して承認を取り直す |
| `_write_pair`・`release-steps present` | 保留の理由を示せない | 保留の理由の保存先にファイルが無い・理由の資料の保存先の閲覧範囲を限れない | 資料を作る処理 | 質問を出さず、提示の記録を書かない | `stopped`（`precondition`）と、示せなかった `hold_uid` と原因 | 保存先を直して作り直すか、人に問い `hold-close` で理由を書き直すか取り下げる |
| `release-steps present`・`release-steps answer` | 資料の保留の印か理由の資料の sha256 が今の記録と違う・提示の記録が無い・記録を確かめられない（記録のファイルが無い・リクエストの `mvv_store` と違う） | 資料を作った後の `hold`・`gate` を通らない資料・読み手役が保留の欄を変えた・記録の壊れ・別の環境 | 提示と回答の照らし直し | 提示も証跡も書かない | `stopped`（`precondition`） | `gate` から資料を作り直して提示し直す |
| `hold-close` | 回答の事象が無い・人の回答でない・提示に `hold_uid` が無い・選択肢が引数と違う・`--withdraw` に Issue の番号が無い・`protect` か C・P の番号を持つ保留を取り下げようとした | 人の答えなしの実行・引数の誤り | 引数と回答の事象の確かめ | `invalid` | 終了コード 2 | 何も書かない |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `titled_issues` | `GitHub.issue_numbers`・`github_pulls.ISSUE_PAGE`・`issue_filter` | `sed -n 656,680p adapters/github.py` | 使う。同じページ送りの形で、クエリに `title` を足した関数にする。`issue_numbers` を変えず、別の関数にして既存の呼び手に影響しない |
| `check_design_gap_holds` | `check_review_holds` | `sed -n 149,155p progress/gate/checks.py` | 同じ形（件数の固定の文）で書く。入力の欄が違う |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `check_design_gap_holds` | 保留が 1 件で理由を返す | 保留 0 件で `None`。一覧を読めなければ理由を返す | — |
| `release_gap_holds` | 収録する PR の、承認されていない出所付きの保留を選ぶ | スカッシュでマージした PR・スプリントの中の PR も、収録する PR の番号に入れば選ぶ。承認済みの `hold_uid` は選ばない。表示用の id が同じ別の指摘の承認では外れない。確定した空の範囲なら選ばない | `included` が `None` なら PR で絞らない |
| `gate_included` | 組み立ての行から収録する PR を返す | 行が確定した空の並びを返す | 行が無い・組み立ての後に行の外の PR が積まれた: `None`（件名から推定しない） |
| `design_gate_holds`（設計承認ゲートの入口から） | 別の番号の設計の PR が印で引き継いだ実装の PR の保留を選び、その保留だけで MVV 判定の省略（fast・auto）が止まる | 印の無い保留は選ばない | — |
| `answered_holds` と `answering.answer` | 人の承認で、提示した `hold_uid` が回答済みになる。`ndf answer give`・リリース依頼の回答（`take_reply`。中継元の検証を通り `Answer.by` が `organizer` の回答）・会話の回答（`take_carry`）のどれで回答しても同じ。保留 1 件を提示して承認し、その後に保留が増えなければ、書いた証跡の `holds_digest` が `merge_judgment` の選び直した指紋と一致し、追加の承認なしでマージとリリースへ進める | 変更要求・却下・自動判定の回答では回答済みにならない。`take_reply` を通らない印の無い `organizer` の回答と、リクエストの ID が今の提示と違う（出し直す前の）リクエストへの回答では回答済みにならない。まとめたリリースの通常の経路（耐久ワークフローが書いた `release_recorded` を `take_reply` が読む）では、記録が ID を持たなくても、今の提示の ID で引けた回答に印が立ち、提示した保留が回答済みになる。HEAD とマージ先が同じまま `hold` で保留が増えた後に資料を作ると、前の資料を再利用せず作り直し、提示の識別子と保留の集合が一緒に替わる。確定の前の照らし直しはラベル付きの Issue の一覧を取り直さない（GitHub の一覧を読む呼び出しが増えない）。`ndf records mvv answer` を打っても回答済みにならない。承認の後に資料を出し直して提示の記録が置き換わっても、前の承認の `hold_uid` は回答済みのまま | 提示の後に `hold` で保留が増えるか、MVV の記録に壊れた行があると、どの経路でも承認を記録せず `precondition` で止まる。保留 1 件を承認して確定した後に `hold` で保留が 1 件増えると、書いた証跡は有効と認められず、マージが止まる |
| 正式版の提示と回答（`release-steps present`・`release-steps answer`。`gate` が返した資料を渡す） | 版上げの PR を作る前からある、収録する PR の保留が `gate` の資料に参照だけで載り、理由は理由の資料にだけ載る。提示のコメントに理由の本文が出ない。資料に欄「開いている設計の不足」が載る。`--by user` の承認で回答済みになり、証跡に `holds_digest` が書かれる | 承認済みの MVV が無くても同じ。`--by mvv` の回答は保留を回答済みにしない。Issue の一覧を読めなければ資料に「読めなかった」が出る。提示と回答で、収録範囲のために PR とコミットの範囲を読み直さない（変更点の照合で読んだ値を使う） | 資料の印の集合が今の記録と違う・`gate` を通らない資料（提示の記録が無い）・読み手役が保留の欄を変えた（理由の資料の sha256 が合わない）・提示の後に保留が増えた・手元に記録のファイルが無い・リクエストの `mvv_store` が手元と違う: 提示も証跡も書かず `precondition` |
| `cmd_hold`（マージ済みの PR） | 開いた PR では、行を書いた後に PR の状態を 1 回読んで完了する | マージ済みで、収録する開いた版上げの PR が無ければ完了する。承認済みの版上げの PR があれば却下で承認を取り消し、キューから外れる。打ち直しで却下は増えない | 取り消しを書けなければ `pending` のまま `io` で、手元の提示と回答はこの保留を読む。収録した版上げの PR がマージ済みなら `precondition` |
| 保留の理由の保存先と `hold-close` | `hold` の後、cross-review の既定の保存先が掃除されても、理由の資料を作れる。回答済みになると理由のファイルが消える | `--withdraw --issue` で閉じた保留は承認されていない保留から外れ、Issue は資料の欄に残る。`--restate` で書いた理由が次の資料に載り、書き直す前の資料への回答では回答済みにならない | 人の回答の事象に結び付かない実行と、`protect` か C・P の番号を持つ保留の取り下げは `invalid` |
| 欄の無い証跡（この版より前の承認） | 承認されていない保留が無ければ、記録済みの承認からマージを再開できる | — | 保留が 1 件あれば無効になり止まる |
| `_read_records`（リリース承認ゲートの入口から） | — | — | 記録が読めない・壊れた行があると `design_gap_unread` が真になり、承認資料に読めなかったことが出る |
| 保存した行の読み直し（`mvv.record_review` → `_judge_pull`） | 出所・`hold_uid`・例外の根拠を持つ行がスキーマの検証を通って保存され、リリース承認ゲートがその行を読んで「省かない」になる | — | — |
| `_judge_pull`（リリース承認ゲートの入口から、PR コメントと承認資料の両方の出力を通す） | `hold` で書いた保留と、`apply_fix` が出所を付けた保留（置き換えた応答と、指示どおりの応答）が、収録する PR のものなら、判定の結果が「省かない」になる。PR コメントには件数と参照だけが、承認資料には保留ごとの参照と例外の根拠が載る。`protect` も C・P の番号も無い `hold` の保留では、承認資料に固定の文「conductor が承認へ移した」が載り、`hold_reason` は理由の資料にだけ載る | 収録しない PR の保留は選ばない。PR コメントには、閲覧範囲によらず指摘の本文と `design_missing` が出ない。承認資料には、閲覧範囲によらず本文・`hold_reason` が出ず、理由は理由の資料にだけ出る。理由の資料の保存先の閲覧範囲を限れなければ、質問を出さず `precondition` で止まる。同じ HEAD のまま閲覧範囲を限れる保存先へ直して作り直すと、前の資料を再利用せず、理由の資料を付けて提示する。閲覧範囲を限った後に限れない保存先へ切り替えても、前の資料を再利用しない。既定以外の `--state-dir` で `hold` した保留も、保留の理由の保存先から理由を読んで載せる。承認済みの MVV が無いプロジェクトでも、保留が承認資料に載り、人の承認で回答済みになる（`_record_mvv` が MVV 判定なしで出所付きの行を書き、`_judge_pull` が MVV の有無の分岐の前に `_material_inputs` を呼ぶ）。承認済みの MVV が無く、ラベル `design-gap` の開いた Issue があるリリースでも、承認資料の欄「開いている設計の不足」に Issue が並ぶ。設計書に `hold_uid` の印を書いた保留も、MVV の有無によらず設計承認ゲートの資料に載る | `titled_issues` が `GitHubError` なら「省かない」になり、承認資料に「読めなかった」が出る |
| `design_gap_lines` | 開いた Issue が番号と題で並ぶ | 0 件なら欄を出さない。閉じた Issue は並ばない | `None` なら読めなかったことが出る |
| `titled_issues` | 番号と題を返す | 次のページがある | 件数が合わなければ `GitHubError` |

## worker の作業 `review-fix` と工程のプランの起動（`worker.py`・`kinds.json`・`launch_scripts.py`・`units_invoke.py`・`invoke.py`）

満たす決定: 決定 3・9・10・11、受け入れ条件 1・10・12・19

分け方の理由: worker の規則文は 1 行だけにし、範囲の決まりの本文を写さない（決定 11）。起動の引数は、既定の起動を組む 3 つの場所（設計のプランと単位のプラン）で同じ値を足す。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `KIND_RULES["review-fix"]` | `core/worker.py` | 変更 | 定数 | 「起動指示の「修正の入力」の節に従い、その範囲の外は直さない。`brief` のファイルは開かない」の 1 行 |
| `review-fix` の行 | `contracts/worker/kinds.json` | 変更 | 作業の表の行 | 作業種別「修正」・必須の入力 `branch`・`brief`・省ける入力 `unit_file` |
| `_brief_gap` | `progress/gate/entry.py` | 新設 | `_brief_gap(kind: str, values: Mapping[str, Any], cwd: Path) -> str \| BriefGap` | 作業が `review-fix` のとき、`brief` の値のパス（相対なら作業場所 `cwd` から）をリンクをたどらずに通常ファイルとして開き、開いた記述子が起動を頼んだ利用者の信頼する `brief` であることを確かめてから、本文を 1 回だけ読む。読めれば本文、読めないか信頼できなければ理由（`BriefGap`）を返す |
| `_work_handoff` | `progress/gate/entry.py` | 変更 | シグネチャは同じ | 差し込みの値（`values.json`）と作業場所を決めた後、報告の初期化と起動指示の書き込みの前に `_brief_gap` を呼ぶ。理由が返れば、前の報告一式を残して止まる（モデルの値の誤りと同じ扱い）。確かめに開いた記述子から読んだ本文は、起動指示の記述子（`_held_prompt` が私有の記述子で worker へ渡すもの）にだけ埋め込み、`_write_prompt` が保存先に書く `<作業名>.prompt.md` には入れない。worker には `brief` のパスを渡さず、開き直させない |
| `review_launch` | `core/route/launch_scripts.py` | 変更 | `review_launch(template_name: str, branch: str, base: str, issues: Sequence[str] = (), lint_log_dir: str = "") -> list[str]` | 受けた 2 つの値を `review_command` へそのまま渡す |
| `review_command` | `core/route/launch_scripts.py` | 変更 | `review_command(template_name: str, base: str, issues: Sequence[str] = (), lint_log_dir: str = "") -> list[str]` | 既定のレビューの起動へ `--issue` と `--lint-log-dir` を足す |
| `lint_log_dir` | `core/route/launch_scripts.py` | 新設 | `lint_log_dir() -> str` | 後段の `lint` のステップ（`contracts/templates/parts/steps.json`）の `run` から `--log-dir` の次の値（今は `{state_dir}/lint-logs`）を読んで返す。値を 2 か所に書かない |
| `review_step_seconds` | `core/route/launch_scripts.py` | 新設 | `review_step_seconds() -> float` | レビューのステップの外側の上限。下の「外側の時間」 |
| `issues`（ルートの値） | `progress/issue_values.py`・`progress/invoke.py` | 新設 | 値の名前 `issues`（文字列の並び。既存の `route.Value` の `list[str]`） | 工程の入力 `run.inputs["issues"]` のすべての課題の番号を、既存の `issue_values.issue_numbers` が返す文字列の一覧のまま入れる。代表 1 件の `issue` とは別の値にし、プランの初回の組み立てと組み直しの両方がこの値を読む。`review_launch` も文字列の一覧を受け、`--issue` の引数へそのまま並べるので、整数への変換はしない |
| `_review_value` | `core/route/__init__.py` | 変更 | シグネチャは同じ | テンプレートの値の `issues`（スプリントのすべての課題の番号。代表 1 件の `issue` ではない）を読み、`review_launch` へ `issues` と、`lint_log_dir()` の値（`{state_dir}/lint-logs`。差し込みを残したまま）を渡す。レビューのステップに `timeout` が無ければ `review_step_seconds()` を入れる |
| `_fill_review` | `progress/invoke.py` | 変更 | シグネチャは同じ | 既定の起動を組み直すときも、同じ値 `issues` と同じ `lint_log_dir` を `review_launch` へ渡す |
| `_review_command` | `progress/units_invoke.py` | 変更 | シグネチャは同じ | 既定の起動だけに、スプリントの課題の番号を足す |
| `_inputs_of` | `progress/gate/entry.py` | 変更 | シグネチャは同じ | 作業が `review-fix` のとき、入力の一覧から `brief` を除く。`brief` は起動準備（`_brief_gap`）だけが読む入力で、worker へはパスを見せない |

- `brief` の入力の契約: これまで `_inputs_of` は、`kinds.json` で宣言した入力をそのまま 1 行 1 件で起動指示に並べていた。この設計では、`review-fix` の `brief` だけを例外にし、起動指示の入力の一覧に出さない。代わりに、起動指示の末尾に見出し「修正の入力」を置き、`_brief_gap` が読んだ本文をその下に入れる。`KIND_RULES["review-fix"]` の 1 行はこの節を指し、ファイルを読む指示は書かない。パスを残すと worker が開き直し、確かめた後に差し替えられた内容を読みうる。パスを消してファイルを読む指示だけを残すと、worker が満たせない指示になるためである
- 起動指示の 2 つの本文: `work_prompt` は、記述子へ渡す本文（「修正の入力」の節に `brief` の本文を入れたもの）と、保存先へ書く本文（同じ節に「本文は起動指示の記述子にだけ入れ、保存しない」の 1 文だけを入れたもの）の 2 つを返す。`_held_prompt` には前者を、`_write_prompt` には後者を渡す。`_write_prompt` の `private=True` は他者の書き込み権限を外すだけで、保存先の既存の読み取り権限は残す。そのため、`brief` の本文を保存すると、共有の起動指示を読める別の利用者に、閲覧を制限した `brief` の作業情報が漏れる
- `_brief_gap` の信頼の確かめ: 開いた記述子を `os.fstat` で確かめ、次のすべてを満たすときだけ本文を読む。(1) 所有者が起動を頼んだ利用者（`os.geteuid()`）である。(2) グループとほかの利用者の書き込み権限が無い（`st_mode & 0o022 == 0`）。(3) 親のディレクトリが、起動を頼んだ利用者か root の持ち物で、グループとほかの利用者の書き込み権限が無いか、スティッキービット付きである。満たさなければ `BriefGap`（「`brief` を書き換えられる利用者がほかにいる」）を返す。リンクが無い通常ファイルでも、共有のディレクトリにある第三者が書けるファイルを開くと、その第三者の内容が私有の記述子に固定され、worker の修正の範囲を正規の依頼者以外が決められるためである。`cmd_brief` も `--out` を所有者だけが書ける権限（`0o600`）で書き、親のディレクトリが (3) を満たさなければ `invalid` で止める

- `review_command`: 変える前は `--base`・`--purpose` だけを足す。変えた後は、`issues` の各番号を `--issue <番号>`、`lint_log_dir` が空でなければ `--lint-log-dir <値>` として足す。`workflow.launch.review` で差し替えた起動には何も足さない（設定の説明に書く）。
- 既定の起動を作る入口は `review_launch` で、`core/route/__init__._review_value`（プランを組むとき）と `progress/invoke._fill_review`（範囲がつなぎ目のステップで組み直すとき）の 2 か所から呼ばれる。どちらも同じ `issues` と `lint_log_dir` を渡すので、組み直しで新しい引数が落ちない。
- `--lint-log-dir` の値の `{state_dir}` は、ルートを組む時点では展開しない。`{state_dir}` はプランを流す時点で決まる値で、プランの組み立て（`core/plan/assemble_decide`）が絶対パスで埋める。後段の `lint` のステップの `--log-dir` と同じ差し込みを残しておけば、同じ組み立てが両方を同じ絶対パスに埋める。ルートを組む時点で展開しようとすると、保存先がまだ決まらないので起動が止まるか、後段と違う場所になって合格の記録を引き継げない。

外側の時間: 既定の `cross-review run` を呼ぶレビューのステップ（`impl.json` の `review`、`design.json` の `review`・`review-fixed`、`design-pr-review.json` の `review`・`review-fixed`。以下「レビューのステップ」）は今 `timeout` を持たず、`core/plan/steps.py` がステップ全体を `supervise.run-step`（3600 秒）で打ち切る。修正担当 1 回の上限を 3600 秒にすると、相手役の後に修正担当が長く動いただけで、修正結果の取り込みや静的解析の前にステップが打ち切られる。さらに、既定の `cross-review run` は 1 つのプロセスで複数のラウンドを回す（通常の枠は設計 5 回、実装 10 回）。ステップの上限を全ラウンドの和にすると数十時間になり、1 ラウンドの和にすると後のラウンドの途中で打ち切られる。そこで、ステップの境界とラウンドの境界をそろえる。

- ステップの上限は、1 ラウンドの各工程の上限の和に、終わりの処理（判定・同期・状態と結果の保存）の時間を足した値にする（下の表）
- `core/plan/steps.py` は、ステップの子のプロセスに、打ち切る時刻を環境変数 `NDF_STEP_DEADLINE`（エポック秒）で渡す
- `cross-review run` は、ラウンドを始める前と、相手役の各起動（初回・未回答の席の再試行・補充の席）・修正担当・関連テスト・静的解析を起動する前に、残り時間がその工程の上限と終わりの処理の時間の和に足りるかを確かめる。足りなければ、それまでの結果を状態ファイルに保存して、`stopped`（`cause.kind` は新しい `step_time`。停止理由の表に `contracts/causes/step_time.json` を足す）で終える
- ラウンドの途中で止めるときは、進行中のラウンドに、次に行う工程、照合する HEAD と入力（`inputs_hash`）、その工程までの結果（相手役の指摘と回答の得られた席、修正担当の結果、テストと静的解析の記録）と消費済みの回数（共有の数え）を保存する。打ち直しはラウンド数を増やさず、記録した工程から再開する。既存の `_round` は、修正担当を起動する前に止まると、指摘を取り込んでラウンドの行を足し、判定待ちの記録を捨てる。既存の `tests_resume`・`lint_resume` はテストか静的解析で止まった場合だけを扱う。この 2 つだけでは、修正担当の起動の前に止まったレビューが、修正を残したまま次のラウンドへ進むためである
- 相手役の工程は、`reviewing.review_round` が順に行う 3 つの起動（初回・未回答の席の再試行・補充の席）のそれぞれの前に残り時間を確かめる。足りなければ、得られた回答を判定待ちの相手役の結果（`store.PENDING_REVIEW`。既存の `held` の形）に保存して `step_time` で止める。打ち直しは既存の `held` の経路で、回答の無い席だけを起動して続ける
- この起動で 1 つの工程も起動できずに止まる場合（ステップを始めた時点の残り時間が、次の工程の上限と終わりの処理の時間の和に足りない場合）は、`step_time` を返さず、`stopped`（`cause.kind` は `precondition`。理由は「ステップの上限 <秒> が、次の工程に必要な <秒> に足りない」）で 1 度だけ止める。テンプレートで `timeout` を明示したプロジェクトの上限を尊重し、同じステップへ戻っても進まない起動をプランのステップ数の上限まで繰り返さないためである
- 既定のテンプレートのレビューのステップ（上の 5 つ）に、`on_cause` の `step_time` をそのステップ自身へ向けて足し、新しい上限で同じステップを起動し直す（例: `review-fixed` は `"step_time": "review-fixed"`）。各ステップの今の `on_cause`（`incomplete` など）は残し、キーを足すだけにする。状態ファイルと会話の記録（決定 10）から続くので、ラウンドの枠を使い切るまでに要るステップの回数だけ起動される

1 ラウンドの各工程の上限の和は次のとおりである。

| 内訳 | 値の出所 |
| --- | --- |
| 相手役（初回・未回答の席の再試行・補充の席の 3 回） | `monitor.phase.review` × 3 |
| 修正担当（修正 1 回 ＋ テストと静的解析の直し） | `monitor.phase.fix` ×（1 ＋ `cross-review.test-fix-attempts`） |
| 関連するテスト（直しの後ごと） | 選んだテストの 1 回の実行（`round_tests.execute` の 1 回の呼び出し）の期限 `limits.seconds(round_tests.RUN_POLICY)` ×（1 ＋ `cross-review.test-fix-attempts`） |
| 静的解析（1 ラウンドの合計） | `lint.step_budget()`（静的解析に使った時間だけを数える。`Budget`） |
| 終わりの処理（判定・同期・状態と結果の保存） | 新しい上限 `cross-review.finish`（`contracts/limits/` に置く） |

関連するテストは、これまで選んだコマンドを直列に実行し、コマンドごとに `RUN_POLICY` の上限を渡していた。コマンドが複数あると 1 回の実行の合計に上限が無く、外側の式に収まらない。この設計では、`round_tests.execute` の 1 回の呼び出しに共有の期限（`RUN_POLICY` 秒）を設ける。共有の期限は、その呼び出しで最初に起動するコマンドが走り始めた時刻から数える。最初のコマンドは、共有の期限に削られず、固有の上限（`RUN_POLICY`）まで実行できる。2 つ目以降のコマンドは、スロットの空き待ちと実行の両方を共有の期限に当てる。最初のコマンドのスロットの空き待ちは、共有の期限ではなく、ステップの打ち切りの時刻（`NDF_STEP_DEADLINE`）から、終わりの処理の時間（`cross-review.finish`）と最初のコマンドの固有の上限（`RUN_POLICY`）を引いた時刻までで区切る。最初のコマンドは固有の上限まで走らせるので、その時間も待ちの期限から引いておく。その時刻を過ぎたら待ちをやめ、それまでの結果を状態ファイルに保存して `step_time` で止める。スロットを得た後にも、残り時間が `RUN_POLICY` と `cross-review.finish` の和に足りるかを確かめ直し、足りなければスロットを返して同じく `step_time` で止める（`NDF_STEP_DEADLINE` が無い起動では、これまでどおり待つ）。`NDF_STEP_DEADLINE` そのものまで待つと、親がステップを打ち切る時刻と `step_time` を返す時刻が重なり、並行する作業が実行枠を使い続けたときに、再開用の状態を保存する前に打ち切られるためである。ほかの工程の起動の前の確かめ（上の「残り時間がその工程の上限と終わりの処理の時間の和に足りるか」）と同じく、終わりの処理の時間を常に残す。打ち直しでは、前に時間切れで止まったコマンドが最初のコマンドになるので、固有の上限まで走らせられる。結果は次のように分ける。

| 止まり方 | 扱い |
| --- | --- |
| 2 つ目以降のコマンドのスロットの空き待ちの間に共有の期限が尽きた | `NotRun`（時間切れ）。コマンドは起動しない。ただし `done` に落ちたコマンドがあれば、落ちたテストとして修正担当へ渡す |
| 2 つ目以降のコマンドを、共有の残り時間で打ち切った（残り時間がコマンドの上限より短かった） | `NotRun`（時間切れ）。打ち切ったコマンドはテストの失敗として修正担当へ渡さない。`done` に落ちたコマンドがあれば、そちらを落ちたテストとして渡す |
| コマンドの上限（`RUN_POLICY`）を使い切った | これまでどおりテストの失敗（落ちたテスト）として扱う |

`NotRun` は、止まるまでに終えたコマンドの結果を `done` に持ち、既存の `tests_resume` で同じラウンドから続く。前の実行で通ったコマンドは今のとおり再利用し、期限を使わない。

共有の期限で止まった時点で、`done` に既に落ちたコマンドが 1 件でもあれば、`NotRun` にせず、落ちたテストとして修正担当へ渡す（`Executed` の失敗として返す）。まだ実行していないコマンドは、直しの後の選び直しで実行する。既存の `_not_run` は失敗も記録するが、打ち直しで再利用するのは成功だけなので、`NotRun` のままにすると、同じ HEAD の再開のたびに落ちると分かっているコマンドを再び起動し、後続が共有の期限を使い切って、失敗が修正へ渡らないまま同じ組を繰り返すためである。

`review_step_seconds()` は、この表の値を設定から読んで足す。新しい上限の値は足さない（値は各設定の 1 か所にある）。`NDF_STEP_DEADLINE` が無い起動（手で打った `run`）では、残り時間を確かめない。テンプレートでステップに `timeout` を明示したプロジェクトでは、その値を使う。その値では次の工程を 1 つも起動できない場合は、上に書いたとおり `precondition` で 1 度だけ止める。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `review-fix` の入力 | `brief` のキーが無い・空 | `brief` を打たずに頼んだ | `contracts/worker_kinds.kind_gaps`（既存。値の有無だけを見る） | 今の必須の入力の欠けと同じ（`invalid`） | `invalid` | `brief` を打ってから頼み直す |
| `review-fix` の入力 | `brief` の値のパスが無い・通常ファイルでない・読めない | パスの渡し間違い・消えたファイル | `progress/gate/entry._work_handoff` が呼ぶ `_brief_gap`（報告の初期化の前） | `invalid`。報告を初期化せず、worker を起動しない | `invalid`（理由に読めなかったパス） | 正しいパスで頼み直す |
| `review-fix` の入力 | `brief` の所有者が起動を頼んだ利用者でない・他者が書ける・親のディレクトリを他者が書ける | 共有のディレクトリへの保存・第三者の差し替え | `_brief_gap`（開いた記述子の `fstat`） | `invalid`。報告を初期化せず、worker を起動しない | `invalid`（理由に「`brief` を書き換えられる利用者がほかにいる」） | 自分だけが書ける場所で `brief` を打ち直して頼み直す |
| `round_tests.execute` | 選んだテスト全体の期限が尽きた | コマンドが多い・遅い | `execute` の期限 | 先に落ちたコマンドが無ければ `NotRun`（時間切れ）。終えたコマンドの結果を `done` に持つ。落ちたコマンドがあれば、落ちたテストとして修正担当へ渡す | 今のテストの `not_run` か、テストの失敗 | 打ち直しで `tests_resume` が同じラウンドから続け、通ったコマンドは再利用し、止まったコマンドを最初に固有の上限で実行する |
| `cross-review run` | ステップの上限では次の工程を 1 つも起動できない | テンプレートの `timeout` が小さい | ステップを始めた時点の残り時間の確かめ | `step_time` を返さず止める（同じステップへ戻さない） | `stopped`（`precondition`）。理由に上限と必要な秒数 | `timeout` を直して打ち直す |
| `review_command` | `issues` が空 | 課題を持たない起動 | — | `--issue` を足さない | — | — |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `review_command` | 番号の数だけ `--issue` が並び、`--lint-log-dir` が足される | `issues` が空・`lint_log_dir` が空ならどちらも足さない | — |
| 工程の組み立て（`route` で設計と実装のプランを組む） | 既定の `review` のステップに `--issue` と、後段の `lint` のステップの `--log-dir` と同じ `<state_dir>/lint-logs` の `--lint-log-dir` が入る。`_fill_review` で組み直しても残る | — | — |
| `_review_value` | レビューのステップの `timeout` が、修正担当 1 回の上限より大きい値になる | テンプレートが `timeout` を持てばその値 | — |
| 残り時間の確かめ（`run` の入口から。時計は偽物） | 残りが足りる間はラウンドを続ける | 修正担当の起動の前に残りが足りなければ、状態を保存して `step_time` で終え、次の起動がラウンド数を増やさずに修正担当の起動から始まる（指摘は失われず、次のラウンドへ進まない）。相手役の再試行か補充の前に残りが足りなければ、得られた回答を保存して止まり、次の起動が回答の無い席だけを起動する | `NDF_STEP_DEADLINE` が無ければ確かめない。ステップを始めた時点で次の工程を 1 つも起動できなければ、`step_time` でなく `precondition` で 1 度だけ止まる |
| 工程の組み立て（`ndf route` で組んだ実装と設計のプラン） | レビューのステップ（`impl.json` の `review`、`design.json` と `design-pr-review.json` の `review`・`review-fixed`）が、それぞれ `step_time` で自分を起動し直し、今の `on_cause` のキーも残る | 複数の課題のスプリントで、初回の組み立てと `_fill_review` の組み直しの両方で、同じ `--issue` の並びになる | — |
| 既定の実装プランの組み立て（`ndf route` で組んでプランの保存先を決めた後） | レビューの `--lint-log-dir` と後段の `lint` の `--log-dir` が、同じ絶対パスに埋まる | — | — |
| `round_tests.execute` | 各コマンドに、上限と共有の期限の残りの小さいほうが渡る（時計とスロットは偽物を渡す） | 通ったコマンドの再利用は期限を使わない。スロットの待ちも共有の期限を使う | 2 つ目以降のスロットの待ちで期限が尽きると `NotRun` で起動しない。共有の残り時間で打ち切ると `NotRun`。コマンドの上限を使い切ると今のとおり失敗。最初のコマンドは、スロットの待ちが長くても固有の上限まで実行できる。最初のコマンドのスロットの待ちは、`NDF_STEP_DEADLINE` から `cross-review.finish` と `RUN_POLICY` を引いた時刻で切り上げ、状態を保存してから `step_time` を返す。スロットを得た時点で残りが `RUN_POLICY` と `cross-review.finish` の和に足りなければ、コマンドを起動せずスロットを返して `step_time` を返す（どちらも親が打ち切る時刻より前に状態を保存し終える）。先に落ちたコマンドがあれば、後続が共有の期限で止まっても `NotRun` にせず失敗を返す |
| `_review_command` | 既定の起動にだけ足される | 設定の起動には触れない | — |
| `review-fix`（`ndf answer work` の入口から） | `brief` の入力が必須になる。確かめた本文が記述子の起動指示の「修正の入力」の節に入り、確かめた後にファイルを書き換えても worker が読む内容は変わらない。起動指示の入力の一覧に `brief` のパスが出ず、保存先の `<作業名>.prompt.md` に `brief` の本文が入らない | `unit_file` は省ける | `brief` のキーなしで `invalid`（`kind_gaps`）。存在しないパスの `brief`、他者が書けるか他者の持ち物の `brief` で `invalid`（`_work_handoff` の `_brief_gap`）、報告が初期化されず worker が起動しない |

## 契約・設定・手順書

満たす決定: 決定 1〜12

触るもの（関数を持たない値と文書）と、この設計で決める中身だけを置く。

| ファイル | 変える中身 |
| --- | --- |
| `contracts/data/review-criteria.json` | `fixer_scope`（`code`・`design`）・`reviewer_scope`・`design_gap_howto` を足し、`defer` の説明に `design_gap` を足す |
| `contracts/limits/monitor.phase.fix.json`・`cross-review.test-fix-attempts.json` | `summary` を、cross-refactoring と cross-review の両方の修正の上限、テストと静的解析の両方の直しの回数と書き直す |
| `contracts/schemas/ndf-settings/review.schema.json` | `threat_scope`（省ける文字列）を足す |
| `contracts/schemas/io/cross-review.args.schema.json`・`cross-review.result.schema.json` | `run` の 4 つの引数、`brief`・`hold` の引数、`outputs.design_gaps`・`outputs.exception_holds`・`outputs.pending_holds`・`outputs.lint`、終わり方 `lint_failed` を足す。`brief` には省ける `--base` を足す |
| `docs/contracts/commands.md`・`ndf-settings.md` | 上のコマンドの入出力と、`workflow.launch.review` を差し替えたプロジェクトが `--issue`・`--round-pool` を自分で書く旨 |
| `.ndf/review.json` | このリポジトリの `threat_scope`（#2773 で決めた範囲）を足す。設定の書き換え（C7）は、この PR が通る既存の承認ゲートで人が見る |
| `skills/cross-review/SKILL.md`・`docs/02-fix-and-rotation.md`・`docs/03-rounds-and-tests.md`・`skills/development-workflow/references/parallel.md`・`agent-layers.md` | 設計の不足が返ったときの流れ・入れるバージョンの基準・`--issue`・`--design-doc`・`--scope-file` の渡し方・worker へ頼む前に `brief` を打つこと。例外に当たらないかを起票の前に読むこと |
| `docs/specifications/cross-review-fixer-sessions.md` | 会話の記録を状態ファイルへ残すことと区分の扱いへ書き直す |
| `docs/glossary/glossary.json`・`docs/glossary.md`・`docs/glossary/ndf-cross-review.md` | 設計書の「用語」の 5 語（設計の不足・脅威の範囲・PR の範囲・修正の入力・ラウンドの静的解析）を追加し、`ndf records glossary render` で作り直す |
