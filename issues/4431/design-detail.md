# 設計承認ゲートの変更要求: 指摘を直す担当へ届け、直さないまま承認ゲートへ戻らないようにする詳細設計（#4431）

元の設計書は [issue-4431-design.md](design.md) である。新設する関数が 2 つ以上あり、`gate/entry.py` の `work_argv`・`_outputs_of` のシグネチャを変えるので、別ファイルにした。

## モジュールマップ

名前の後ろの `*` は新設を表す。

```text
plugins/ndf/
├── contracts/worker/kinds.json             … design・design-check-fix に change_request
└── src/ndf/
    ├── core/
    │   ├── change_request.py*              … 処理の記録の形の確かめ・秘匿・項目の組み立て
    │   ├── worker_outcome.py               … guard_change_request*
    │   └── worker.py                       … 伏せる関数を組んで渡す
    ├── contracts/worker_kinds.py           … when_input の読み取り
    ├── domains/crossreview/
    │   ├── fixer.py                        … 変更要求の指摘の結果の形と秘匿
    │   ├── journal.py                      … fixed_part・deferred_part を残す
    │   └── cli.py                          … outputs.change_request を出す
    └── progress/
        ├── plan_runs.py                    … 指摘ファイルと入力 change_request、環境変数の削除
        ├── invoke.py                       … 入力を values.json へ、指摘ファイルを保存先へ
        ├── gate/entry.py                   … 起動指示と結果の契約に when_input を足す
        ├── gate/asking.py                  … 質問の文と承認資料に処理の記録を載せる
        ├── folding.py                      … 変更要求の head と、止めた後の流し直し
        ├── run.py                          … 失敗のイベントに流し直しの起点を載せる
        └── run_approval.py                 … 承認ゲートの待ちで判定して止める
```

依存の向き: `core/change_request.py` は `adapters`（`run_log`・`publish`）だけに依存し、`progress` と `domains` を import しない。`core/worker_outcome.py`・`core/worker.py`・`domains/crossreview/*`・`progress/*` がそれを使う一方向である。`progress/gate/entry.py` → `contracts/worker_kinds.py` の向きは今のままである。

分け方の理由: 次の 2 つは、3 か所が同じ規則で扱う。3 か所は、文書を直す worker の経路・cross-review の経路・承認ゲートの待ちである。

- 処理の記録（変更要求の指摘を受けた担当が、指摘ごとに直した `fixed` か、理由を付けて見送った `deferred` かを書く JSON）の形。形は設計書の決定 3 にある
- 秘匿の順序（形の確かめ → `Publisher.guarded_each`。照会に失敗した参照を持つ項目は `withheld`）

1 か所に置かないと、片方だけが古い規則のまま残る。3 か所すべてが依存できる層は `core` だけなので、`core/change_request.py` を新設する。`Publisher` は GitHub クライアントを受け取って作る。`core/change_request.py` が GitHub に依存しないよう、伏せる処理は関数（型 `Guard`。本文の並びを受けて伏せた並びを返す）として引数で受け取る。`Publisher` と `Guard` を組むのは呼び出し元（`core/worker.py` と cross-review）にする。

| パス | 種類 | 役割 1 文 | 依存する先 | クラスまたはモジュール | メソッドと最上位の関数 |
| --- | --- | --- | --- | --- | --- |
| `plugins/ndf/src/ndf/core/change_request.py` | 新設 | 変更要求の処理の記録の形・秘匿・項目の組み立て | `adapters/git`・`adapters/github`・`adapters/publish` | モジュール `change_request` | `check_items`・`guard_items`・`publisher_guard`・`from_fixer`・`request_id`・`is_request_id`（新設）、型 `Guard`・定数 `OUTPUT_KEY` |
| `plugins/ndf/src/ndf/core/worker_outcome.py` | 変更 | worker の結果ファイルの確かめ | `change_request` | モジュール `worker_outcome` | `guard_change_request`・`seal_result`・`settle_report`・`drop_outputs_file`（新設） |
| `plugins/ndf/src/ndf/core/worker.py` | 変更 | `ndf worker run` | `worker_outcome`・`adapters/publish` | モジュール `worker` | 結果を返す箇所（`require_outputs` の直後。変更） |
| `plugins/ndf/src/ndf/contracts/worker_kinds.py` | 変更 | 作業の定義の読み取り | 無し | モジュール `worker_kinds` | `input_notes`（新設） |
| `plugins/ndf/contracts/worker/kinds.json` | 変更 | 作業の定義 | 無し | 作業 `design`・`design-check-fix` | `optional_inputs`・`when_input`（変更・新設） |
| `plugins/ndf/src/ndf/progress/gate/entry.py` | 変更 | worker の起動指示と `ndf worker run` の引数 | `worker_kinds` | モジュール `entry` | `_inputs_of`・`_outputs_of`・`work_prompt`・`work_argv`・`_work_handoff`・`_cmd_work`、`WorkHandoff`（変更） |
| `plugins/ndf/src/ndf/progress/plan_runs.py` | 変更 | 工程のプランを実行するための補助 | `worker_paths` | `StageRun`・モジュール `plan_runs` | `change_request_inputs`・`write_change_request`（新設）、`StageRun.env`・`write_findings`（変更）、`NOTES_ENV`（削除） |
| `plugins/ndf/src/ndf/progress/invoke.py` | 変更 | プランを組む | `plan_runs` | モジュール `invoke` | `prepare_plan`・`_written_plan`（変更） |
| `plugins/ndf/src/ndf/domains/crossreview/fixer.py` | 変更 | 修正担当の起動と結果の取り込み | `change_request` | モジュール `fixer`・`FixRun` | `_fix_prompt`・`_fix_record`（変更）、`FixRun.guard`（新設の属性） |
| `plugins/ndf/src/ndf/domains/crossreview/journal.py` | 変更 | 指摘の記録 | 無し | `FindingJournal` | `apply_fix`（変更） |
| `plugins/ndf/src/ndf/domains/crossreview/cli.py` | 変更 | `ndf cross-review` のエントリポイント | `change_request` | モジュール `cli` | `cmd_run`（変更） |
| `plugins/ndf/src/ndf/progress/folding.py` | 変更 | 工程の記録の畳み込み | `invoke` | `StepProgress` | `_answered`・`_failed`・`_started`（変更）、`_handler_steps`（新設） |
| `plugins/ndf/src/ndf/progress/run.py` | 変更 | 工程の 1 手 | `folding` | モジュール `run`・`Driver` | `_failed_with`（変更）、`Driver.hold_change_request`（新設） |
| `plugins/ndf/src/ndf/progress/run_approval.py` | 変更 | 承認ゲートの待ち | `change_request`・`stages` | モジュール `run_approval`・`Hands` | `prior_approval`（変更）、`change_request_verdict`（新設）、`Hands.hold_change_request`（新設） |
| `plugins/ndf/src/ndf/progress/gate/asking.py` | 変更 | 承認ゲートの質問と承認資料 | `change_request` | モジュール `asking` | `question`・`material`（変更）、`change_request_lines`（新設） |

## 指摘ファイルと入力 `change_request`

満たす決定: 決定 1・2・5、受け入れ条件 1・2・4・5

分け方の理由: 入力の値（パス）を組む処理と、ファイルを書く処理を分ける。

| 処理 | だれが | いつ |
| --- | --- | --- |
| 入力を組む | `values.json` を書く `prepare_plan` | 1 回だけ |
| ファイルを書く | プランを書く `_written_plan` | 試行のたびに書き直す（`findings.json` の `write_findings` と同じ扱い） |

今の仕組みでは、変更要求を受けるたびに工程の「世代」（承認ゲートを持つ工程を流し直すたびに 1 つ増える番号）が 1 つ上がる。保存先のパス（`<作業の保存先>/<工程の id>/<ステップの id>-g<世代>`）は世代の番号を含むので、世代が変わればパスも変わる。同じ世代の打ち直しでは、同じパスの `values.json` が読み直される。そのため、入力 `change_request` のパスは世代ごとに組めば足りる。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `change_request_inputs` | `progress/plan_runs.py` | 新設 | `change_request_inputs(run: StageRun, work_dir: Path) -> dict[str, str]` | 指摘があれば `{"change_request": "<work_dir>/change-request.md"}`、無ければ空を返す |
| `write_change_request` | `progress/plan_runs.py` | 新設 | `write_change_request(run: StageRun, wd: worker_paths.WorkDir) -> None` | 指摘があれば本文を `change-request.md` へ所有者だけが読める形で書く。無ければ前の試行のファイルを消す |
| `prepare_plan` | `progress/invoke.py` | 変更 | 変えない | `write_values` と `kind_gaps` へ渡す入力を `{**run.inputs, **change_request_inputs(run, work_dir)}` にする |
| `_written_plan` | `progress/invoke.py` | 変更 | 変えない | `write_findings` の隣で `write_change_request` を呼ぶ |
| `StageRun.env` | `progress/plan_runs.py` | 変更 | 変えない | 指摘を環境変数に足さず、`{**os.environ, **extra}` だけを返す |
| `NOTES_ENV` | `progress/plan_runs.py` | 削除 | — | 読む処理の無い環境変数の名前（決定 2） |

- `write_change_request`
  - 副作用: 保存先の `change-request.md` の書き込みか削除（`worker_paths.write_file(owner_only=True)`。リンクをたどらず、既存のファイルのアクセス権を引き継がない）
  - 事後条件: 指摘のある試行では、ファイルの中身が `StageRun.notes` と同じ。指摘の無い試行では、ファイルが無い

指摘の無い試行でファイルを消すのは、`ndf progress retry` が世代を変えずに同じ保存先で打ち直したとき、前の試行のファイルが残って読まれないようにするためである。入力にパスが載らないので worker は読まないが、保存先に指摘と見える文書を残さない。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `write_change_request` | 書けない | 保存先の権限・リンクの差し替え | `OSError`・`worker_paths.EntryError` | 呼び手へ上げる（今の `plan_failure` が `precondition` にする。`write_findings` と同じ） | 工程の `precondition` | 打ち直せば書き直す |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `change_request_inputs`・`write_change_request` | `plan_runs.write_findings`・`findings_values`・`worker_paths.write_file` | `grep -n "def write_findings\|def findings_values" progress/plan_runs.py` | 書き方（`write_file(owner_only=True)`。指摘の本文を持つ 2 つのファイルとも 0600 にする）と置き場所（`write_findings` の隣）を同じにする。`write_findings` は設計 PR のレビューのテンプレートでしか書かないので、条件の違う別の関数にする |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `change_request_inputs` | 指摘があればパスを返し、パスの親が `values.json` と同じ | 指摘が無ければ空で、`values.json` の `inputs` に `change_request` が無い | — |
| `write_change_request` | 中身が指摘の本文と同じ | 指摘の無い打ち直しでファイルが消える | 保存先がリンクなら書かずに上げる |
| `StageRun.env` | 指摘があっても `NDF_STAGE_NOTES` が無い | — | — |

## 作業の定義の `when_input`

満たす決定: 決定 1、受け入れ条件 1・4

分け方の理由: `when_input` の読み取りは作業の定義を持つ `worker_kinds` に置き、起動指示と引数を組む `gate/entry` はその戻り値を使うだけにする。起動指示の本文（`work_prompt`）と `ndf worker run` の引数（`work_argv`）は、別のプロセスの時点で組まれる。そのため、足す出力の名前は `_work_handoff` で 1 回だけ求めて `WorkHandoff` に載せ、両方へ同じ値を渡す。2 か所で別々に求めると、本文と引数の契約が食い違いうる。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `input_notes` | `contracts/worker_kinds.py` | 新設 | `input_notes(kind: str, values: Mapping[str, Any], inputs: Mapping[str, Any]) -> list[InputNote]` | 作業の定義の `when_input` のうち、`kind_values` で値のある入力の項目だけを、定義の順に返す |
| `InputNote` | `contracts/worker_kinds.py` | 新設（型） | `NamedTuple(name: str, note: str, outputs: Mapping[str, Any])` | `when_input` の 1 項目 |
| `_inputs_of` | `progress/gate/entry.py` | 変更 | `_inputs_of(kind: str, saved: Mapping[str, Any], notes: Sequence[InputNote] = ()) -> str` | 入力の行の直後に、その入力の `note` の文を 1 行足す |
| `_outputs_of` | `progress/gate/entry.py` | 変更 | `_outputs_of(kind: str, result_file: Path, version_number: bool = False, extra: Mapping[str, Any] = NO_EXTRA) -> str` | 作業の定義の `outputs` に `extra`（出力の名前 → 値の見本）を足し、必ず入れる outputs の行と、`extra` の値の形を示す見本を組む。`extra` があるときの見本は、値をコマンドに書かず、ファイルから標準入力で渡す形にする（下の「秘密を含みうる outputs の受け渡し」） |
| `_write_prompt` | `progress/gate/entry.py` | 変更 | 引数 `private_outputs: bool = False` を足す | 真なら、worker が outputs の値を書く空のファイルを 0600 で用意する。偽なら、前の試行が残したファイルを消す |
| `outputs_file` | `contracts/worker_paths.py` | 新設 | `outputs_file(result_file: Path) -> Path` | 結果ファイルの隣の `<作業名>.outputs.json` のパスを返す |
| `_cmd_emit` | `contracts/cli.py` | 変更 | 引数は変えない | `--outputs -` のとき、標準入力の値を `--out` のファイルだけに 0600 で書き、標準出力には `outputs` を除いた結果を出す。`--out` が無ければ断る |
| `work_prompt` | `progress/gate/entry.py` | 変更 | 引数 `notes: Sequence[InputNote] = ()` を足す | `_inputs_of` と `_outputs_of` へ `notes` と、その `outputs` の和を渡す |
| `work_argv` | `progress/gate/entry.py` | 変更 | 引数 `extra_outputs: Sequence[str] = ()` を足す | `--require-output` を作業の定義の `outputs` と `extra_outputs` の両方で組む |
| `WorkHandoff` | `progress/gate/entry.py` | 変更 | 欄 `extra_outputs: tuple[str, ...] = ()` を足す | `_work_handoff` が求めた足す出力を `_cmd_work` へ運ぶ |
| `_work_handoff` | `progress/gate/entry.py` | 変更 | 変えない | `input_notes` を 1 回呼び、`work_prompt` と `WorkHandoff.extra_outputs` へ渡す |
| `_cmd_work` | `progress/gate/entry.py` | 変更 | 変えない | `work_argv` へ `handoff.extra_outputs` を渡す |
| 作業 `design`・`design-check-fix` | `contracts/worker/kinds.json` | 変更 | `optional_inputs` に `change_request`、`when_input` に `{"change_request": {"note": "<決定 1 の文>", "outputs": {"change_request": <決定 3 の記録の形の見本>}}}` | 指摘があるときだけ読む指示と記録の契約を足す |

`note` の文は、決定 1 の引用の文をそのまま使う。`_inputs_of` は `note` を値の行の直後に別の行として置く。入力の値は、これまでどおり `_shown` で JSON の文字列リテラルにする。この設計では、`note` をこの変換に通さず、別の行に置く。`note` は作業の定義に書いた指示の文で、文字列リテラルにすると指示として読まれないためである。

秘密を含みうる outputs の受け渡し: 変更要求の引用と理由は、秘匿の前の値のまま `ndf worker run` へ渡る。この設計では、途中でほかの人の目に触れないように、次の順で渡す。

1. `ndf answer work` が、worker を起動する前に空の `<作業名>.outputs.json` を 0600 で用意する
2. worker が、`Write` の Tool でこのファイルに値を書く。`Write` は既存のファイルの権限を保つ
3. worker が `ndf contracts emit --outputs - --out <結果ファイル> < <作業名>.outputs.json` を打つ。値は 0600 の結果ファイルだけに入る。標準出力は実行の記録に残るので、`outputs` を除いた結果だけを出す
4. worker の起動（結果ファイルが無いときの再起動を含む）がすべて終わった時点で、`ndf worker run` が `<作業名>.outputs.json` を消す（`drop_outputs_file`）。起動が失敗したときも消す
5. `ndf worker run` が結果ファイルを読み、秘匿してから自分の結果に載せる。作業の後も残る結果ファイルの `change_request` も、伏せた値に書き換える（`seal_result`）。形の誤りなどで伏せた値が無ければ、欄ごと外す

残る限界: worker の会話の記録には、秘匿の前の文が残る。worker は変更要求の指摘ファイルを開いて読み、`Write` の Tool で記録を書くので、どちらも Claude Code が会話の記録に保存するためである。会話の記録は止まった worker の再開に使うので、NDF からは消さない。この設計では、認証情報・個人情報・非公開の名前を Tool の入力に書き写さないよう起動指示に書き、同じ値が増えるのを抑える。指示なので、書き写しを機械で防ぐものではない。Claude Code は会話の記録を、所有者だけが読める権限（0600）で作る。

採らなかった案: 値をヒアドキュメントで渡す。Bash の Tool はコマンドの全体を `bash -c` の引数で渡すので、本文がプロセスの引数に残り、同じホストのほかの利用者から見える。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `input_notes` | `when_input` の形が違う（`note` が文字列でない・`outputs` が名前から値の見本への表でない・`optional_inputs` に無い名前） | 作業の定義の誤り | `input_notes` の確かめ | `contracts.ContractError` を上げ、worker を起動しない（今の `_text_of` と同じ扱い） | `ndf answer work` の `invalid` | 定義を直して打ち直す |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `input_notes` | `worker_kinds.kind_values`・`_filled` | `grep -n "def kind_values\|def _filled" contracts/worker_kinds.py` | 値があるかの判定に `kind_values` の結果を使う（同じ「空でない」の規則） |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `input_notes` | `change_request` に値があれば 1 項目を返す | 値が空か無ければ空の並び | 形の違う定義で `ContractError` |
| `work_prompt`・`work_argv` | 指摘のある起動で、入力の欄の `change_request` の行の直後に `note` があり、outputs の行と `--require-output change_request` がある | 指摘の無い初回と `retry` の起動で、本文と引数が変更の前と同じ文字列（受け入れ条件 4） | — |

## 処理の記録の形の確かめと秘匿

満たす決定: 決定 3、受け入れ条件 3

分け方の理由: 形の確かめ（`check_items`）と秘匿（`guard_items`）を分け、秘匿は形の確かめを通った項目だけに当てる（決定 3 の順序）。伏せる関数（`Guard`）は、本文の並びを受けて伏せた並びを返す関数にする。照会に失敗した参照を持つ本文は None にする。この関数は `publisher_guard` が組み、`Publisher.guarded_each` に原文のまま渡す。この設計では、`ndf worker run` が作業場所のリモートから GitHub クライアントを新しく作る。cross-review は、今も持っている PR の `Publisher` を使う。伏せる関数を引数にするので、テストでは照会の失敗を差し替えて確かめられる。

秘匿の契約:

- **秘密と参照の範囲は、どちらも伏せる前の原文の上で求め、1 回で置き換える。** 先に `run_log.redact` を通してから `Publisher` に渡してはならない。秘密を先に置き換えると、秘密を含む URL が伏せ字で分断されて参照の形に一致しなくなり、組織名や Issue のパスが残るためである。秘密と重なる参照は照会せず、全体を伏せる（秘密の規則は `run_log.redact` と同じものを `Publisher` が当てる）
- **パス・URL・リポジトリの完全名は、公開と確かめたリポジトリを指すものだけを残し、ほかはすべて伏せる。** cross-review はこの処理を通した文を公開の PR のコメントにも書くので、判別できない語は伏せる
  - **対象の語:** `/`・`\`・`%2F` のどれかを 1 つでも含み、文字か数字も含む語を対象にする。区切りの数は問わない。`./internal-plan.md`・`~/internal-plan.md`・`/internal-plan.md`・`docs/` のように、名前が 1 つだけのパスも全体を伏せる
  - **語の範囲:** 空白で切る。日本語・`、`・`,`・括弧はファイル名や URL にも使えるので、そこでは切らず、語の前後に付いた括弧と句読点だけを外す。バッククォートか二重引用符で囲んだ 1 行の中の空白では切らない。引用符もファイル名に使えるので、囲みの前後に空白なしで続く文字も同じ語に含める（`docs/案"顧客 名".md` は全体を伏せる）
  - **空白なしで文が続くとき:** 続く文も語に含めて伏せる（`docs/顧客、名簿.md`、`src/a.pyを直す`。囲みの直後に文が続くときも同じ）。どこまでがファイル名や URL かを判別できないためである。下の表の GitHub の URL と完全名も同じで、語の全体が表の形に一致するときだけ残す。囲みの中の `https://github.com/<所有者>/<リポジトリ>/issues/12非公開案件` のように前後に文字が続けば、照会せずに全体を伏せる

  語の種類ごとの扱いは次のとおりである。

  | 語 | 照会 | 扱い |
  | --- | --- | --- |
  | リポジトリの先頭・Issue・PR・Discussion・コミットを指す GitHub の URL（`https://github.com/<所有者>/<リポジトリ>/issues/12` など） | する | 公開と確認できたら残す。それ以外は伏せる |
  | 作業先の完全名（`<所有者>/<リポジトリ>` と、`#<番号>` を付けたもの） | URL が無くてもする | 公開と確認できたら残す。それ以外は伏せる |
  | ほかのリポジトリの完全名 | 同じ記録に、そのリポジトリの上の形の URL があるときだけする | 公開と確認できたら残す。URL が無いか、公開と確認できなければ伏せる |
  | ほかの語（ファイルのパス、`docs/roadmap.md#2026`、ポート・クエリ・エンコードした文字・ファイルのパスを持つ URL、GitHub 以外の URL、`and/or` のような語の組） | しない | 伏せる |

  - 照会しない理由: ほかの語は公開していないファイルのパスかもしれず、照会するとその文字列を GitHub へ送ることになる
  - パスも伏せる理由: `src/core/worker.py` と `lib/<所有者>/<リポジトリ>` は形では区別できない。伏せた所は「（伏せたパスか参照）」になり、直した箇所のディレクトリは記録から読めなくなる。ディレクトリを付けないファイル名（`worker.py`）と関数名は残るので、手掛かりはそれで読み取る。
  - 残る限界: 囲まずに書いたパスが空白を含むときは、空白の後ろの、区切りの無い部分が残る（`docs/顧客 名簿.md` の `名簿.md`）。空白は文とパスの境目にも使うので、ここで切らないと記録のほとんどが伏せられる
  - 採らなかった案: git が追跡するパスを残す。追跡していることは公開の根拠にならず、記録ごとに `git ls-files` の起動も 1 回増える
  - 採らなかった案: `vendor` など、別のリポジトリを置くディレクトリの名前を並べ、その下だけを伏せる。一覧に無いディレクトリに置いたリポジトリの名前が残る
- **照会は記録の全体で 1 回にまとめる。** 失敗したら、その照会に依存する項目だけを `withheld` にする

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `Guard` | `core/change_request.py` | 新設（型） | `Callable[[Sequence[str]], Optional[list[Optional[str]]]]` | 本文の並びを伏せた並びにする関数。照会に失敗した参照を持つ本文は None。照会の用意ができなければ全体が None |
| `check_items` | `core/change_request.py` | 新設 | `check_items(raw: Any, *, guarded: bool = False) -> tuple[list[dict[str, Any]], list[str]]` | 記録を項目の並びと、形の誤りの文の並びに分ける。`guarded` は、NDF が秘匿した後の記録を確かめるときに真にする（下の表） |
| `guard_items` | `core/change_request.py` | 新設 | `guard_items(items: Sequence[Mapping[str, Any]], guard: Guard) -> list[dict[str, Any]]` | 形を通った項目の `finding`・`reason` を、全体を 1 回で `guard` に渡して伏せる。None の本文を持つ項目だけを `withheld` にする |
| `Publisher.guarded_each` | `adapters/publish.py` | 新設 | `guarded_each(texts: Sequence[str]) -> list[Optional[str]]` | 上の秘匿の契約で本文ごとに伏せる。照会に失敗した参照を持つ本文は None |
| `publisher_guard` | `core/change_request.py` | 新設 | `publisher_guard(publisher: Publisher) -> Guard` | 原文のまま `publisher.guarded_each` に渡す関数を組む |
| `guard_change_request` | `core/worker_outcome.py` | 新設 | `guard_change_request(checked: Checked, guard: Guard) -> Checked` | 確かめた outputs に `change_request` があれば、形の確かめと秘匿を通した値に置き換える。形の誤りは欠け（`gaps`）にする |
| `seal_result` | `core/worker_outcome.py` | 新設 | `seal_result(wd: WorkDir, name: str, report: Any, checked: Checked) -> None` | 結果ファイルの `change_request` を伏せた値に書き換える。伏せた値が無ければ欄ごと外す。書けなければ警告のログを残し、作業の結果はそのまま返す |
| `settle_report` | `core/worker_outcome.py` | 新設 | `settle_report(wd: WorkDir, name: str, report: Any, required: Sequence[str], guard: Guard, *, version_number: bool = False) -> Checked` | `require_outputs`・`guard_change_request`・`seal_result` を、この順に呼ぶ |
| `drop_outputs_file` | `core/worker_outcome.py` | 新設 | `drop_outputs_file(wd: WorkDir, result_file: Path) -> None` | `<作業名>.outputs.json` を消す。消せなければ警告のログを残し、作業の結果はそのまま返す |
| 結果を返す箇所 | `core/worker.py` | 変更 | 変えない | 結果ファイルを読んだ直後に、作業場所のリモートの GitHub クライアントで組んだ `publisher_guard` を渡して `settle_report` を呼ぶ。`drop_outputs_file` は、`ndf answer work` から委譲された起動の `delegate` が終わった直後に呼ぶ |

- `check_items`
  - 担当が返す未加工の入力（`guarded=False`）と、NDF が秘匿した後の出力（`guarded=True`）で、確かめる条件を分ける。承認ゲートの待ち（`change_request_verdict`）は保存済みの記録を `guarded=True` で確かめ直す

    | 条件 | 未加工の入力（`guarded=False`） | 秘匿した後の出力（`guarded=True`） |
    | --- | --- | --- |
    | `items` が無い・空、`outcome` が `fixed`・`deferred` 以外 | 誤り | 誤り |
    | `withheld` を持つ項目 | 誤り（担当は本文を伏せられないので、`withheld` を見送りの理由の代わりに受け付けない） | `withheld: true` で、`finding`・`reason` が null なら有効 |
    | 理由（`reason`）が無い・空の `deferred` | 誤り | `withheld: true` の項目なら有効。ほかは誤り |
    | `finding` が無い・空 | 誤り | `withheld: true` の項目なら有効。ほかは誤り |

- `guard_items`
  - 事後条件: 返す項目の `finding`・`reason` は、上の秘匿の契約で伏せた値か、`withheld` の項目である。`withheld` の項目は、`finding` と `reason` を null にし、`withheld: true` を付ける。`outcome` は元の値（`fixed` か `deferred`）のまま残す（決定 3）。例: 見送りの項目なら `{"finding": null, "outcome": "deferred", "reason": null, "withheld": true}`
- `guard_change_request`
  - 副作用: GitHub の公開範囲の照会（`Publisher` による。1 回の起動で同じリポジトリは 1 回）

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `check_items` | `items` が無い・空・`outcome` の無い項目・理由の無い `deferred` | worker の書き忘れ | 項目ごとの確かめ | 誤りの文を返す（伏せる前の値を外へ出さない） | — | — |
| `guard_change_request` | 形の誤り | 同上 | `check_items` | 値を outputs から外し、欠け（`change_request`）を `gaps` に足す（今の `require_outputs` の欠けと同じ形。`outcome_of` が `incomplete` にする） | worker の結果の `incomplete` | 承認ゲートの待ちが「記録が無い」として止める |
| `publisher_guard` | 公開範囲を照会できない | GitHub の失敗 | `Publisher.guarded_each` の `GitHubError` | 照会に失敗した参照を持つ本文を None にし、`guard_items` がその項目だけを `withheld` にする（決定 3） | 承認資料に「伏せた」と載る | — |
| `core/worker.py` | 作業場所のリモートから GitHub クライアントを作れない | リモートが無い | `git.GitError` | 照会の失敗と同じく None を返す関数を使う | 同上 | — |

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `OUTPUT_KEY` | 定数 | `core/change_request.py` | `"change_request"`（結果の `outputs` のキー、作業の入力の名前、`when_input` のキーで同じ名前を使う。`kinds.json` は JSON なので字面で持ち、コードは、`contracts/worker_kinds.py` の定数 `CHANGE_REQUEST_KEY` を使う。`OUTPUT_KEY` もその値である。モジュールの依存の表（`checks/children.json`）が `progress/plan_runs.py` から `core/change_request.py` を読むことを認めていないので、両方が読める `contracts` に置く） |
| `FIXED`・`DEFERRED` | 定数 | `core/change_request.py` | `"fixed"`・`"deferred"` |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `guard_items`・`publisher_guard` | `run_log.redact`・`Publisher.guarded(assume_public=True)`・cross-review の `_redacted` | `grep -n "def redact" adapters/run_log.py`・`grep -n "def guarded" adapters/publish.py`・`grep -n "def _redacted" domains/crossreview/cli.py` | 秘密・公開範囲の照会・ホームやメールの規則は `Publisher` の既存のものを使う。`guarded` は参照の形に当たる所だけを伏せ、パスの中のリポジトリ名を残すので、公開と確かめたものだけを残す `guarded_each` を新設する。`_redacted` は秘密だけを伏せ、非公開のリポジトリへの参照を伏せないので使わない |
| `check_items` | `worker_outcome._output_gap` | `grep -n "def _output_gap" core/worker_outcome.py` | 値の有無と形の欠けの形（`gaps` の項目）に合わせる。項目ごとの確かめは持たないので新設する |
| `guard_change_request` | `worker_outcome.require_outputs` | `grep -n "def require_outputs" core/worker_outcome.py` | 戻り値の `Checked` をそのまま受けて置き換える（工程へ渡す値は `Checked` から取り、結果ファイルから読み直さない約束を保つ。`seal_result` の書き換えは、秘匿の前の値を残さないためだけに行う） |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `check_items` | `fixed` と理由つきの `deferred` が通る。`guarded=True` で `withheld` の `deferred`（`reason` が null）が通る | 項目が 1 つ | `items` が空・`outcome` が無い・理由が空の `deferred` が誤りになる。`guarded=False` で `withheld` を持つ項目が誤りになる |
| `guard_items` | トークンの形の値と非公開のリポジトリへの参照が伏せられる | `fixed` の項目に照会の失敗が当たると `fixed` のまま `withheld` | 伏せる関数が None を返すと本文を残さない |
| `guard_change_request` | ok の結果の `outputs.change_request` が伏せた値になる | `change_request` の無い起動は何も変えない | 形の誤りが `gaps` に載り、値が工程へ渡らない |

## cross-review の処理の記録

満たす決定: 決定 3、受け入れ条件 2・3、設計書の「未確認のまま残ること」の「cross-review の処理結果の出所」

分け方の理由: 今は、直す担当の結果を `fixer._fix_record` が結果ファイルから読み、`journal.apply_fix` が状態ファイルの指摘の行へ写している。ここが NDF の記録に初めて保存される箇所である。そのため、この設計では、変更要求の指摘（id は下の `request_id`）の `reason`・`fixed_part`・`deferred_part` を `_fix_record` で形を確かめてから秘匿し、伏せた値だけを `apply_fix` へ渡す。PR のコメントと結果の `outputs` は今も状態ファイルの行から組まれるので、これで伏せた値だけを読むようになる。結果の `outputs.change_request` は、ジャーナルの行から `change_request.from_fixer` が決定 3 の表のとおりに項目を組む。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `request_id` | `core/change_request.py` | 新設 | `request_id(stage_id: str, generation: int) -> str` | 変更要求のイベントを識別する指摘 id `change-request-<工程の id>-g<世代>` を返す |
| `is_request_id` | `core/change_request.py` | 新設 | `is_request_id(fid: str) -> bool` | 指摘 id が `request_id` の形かを返す |
| `write_findings` | `progress/plan_runs.py` | 変更 | 変えない | 指摘の id を固定の `change-request` から `request_id(工程の id, 世代)` に変える |
| `from_fixer` | `core/change_request.py` | 新設 | `from_fixer(row: Optional[Mapping[str, Any]]) -> Optional[dict[str, Any]]` | 今回の変更要求の id のジャーナルの行から、決定 3 の表の 1 項目か 2 項目の記録を組み、`request` に行の id を載せる。行が無いか決めていなければ None |
| `_fix_prompt` | `domains/crossreview/fixer.py` | 変更 | 変えない | 修正担当へ渡す足すべき内容（`--findings` で渡す項目）に `is_request_id` に当たる id があるときだけ、結果の形の見本に `fixed_part`・`deferred_part` を足し、一部だけ直したときに書くよう 1 行足す |
| `_fix_record` | `domains/crossreview/fixer.py` | 変更 | 変えない | 今回の `--findings` で渡した変更要求の id の項目の形（`fixed_part` があれば `deferred_part` も必須）を確かめ、`run.guard` で伏せてから `apply_fix` へ渡す |
| `FixRun.guard` | `domains/crossreview/fixer.py` | 新設（属性） | `guard: change_request.Guard` | PR の `Publisher` から組んだ `publisher_guard` |
| `apply_fix` | `domains/crossreview/journal.py` | 変更 | 変えない | 項目の `split`・`withheld` を行に残し、`fixed_part`・`deferred_part` があれば行に残す（今の `reason` と同じ扱い） |
| `cmd_run` | `domains/crossreview/cli.py` | 変更 | 変えない | `--findings` に `is_request_id` に当たる id があるときだけ、その id の行を `from_fixer` へ渡し、値を `outputs.change_request` に載せる。ほかの変更要求の id の行は読まない |

指摘の id を変更要求のイベントごとに変えるのは、cross-review の状態が PR の番号で引き継がれるためである。固定の id `change-request` のままだと、同じ PR への 2 回目の変更要求で次のことが起きる。

- `FindingJournal.pending` は、同じ id の行が決定済みなら修正担当に渡さない。2 回目の指摘は修正担当に届かない
- `from_fixer` は 1 回目の見送りの行を読み、2 回目の指摘を処理しないまま承認ゲートの待ちへ戻る

今の仕組みでも、変更要求を受けると工程の世代が 1 つ上がる（[folding.py](../../plugins/ndf/src/ndf/progress/folding.py) の `_answered`）。そのため、工程の id と世代の組は変更要求のイベントごとに 1 つに決まる。起動（`write_findings` が書く id）と出力（`cmd_run` が読む行）の両方を同じ id にそろえ、今回の要求に対応する行だけを使う。

- `_fix_record`
  - 一部を直したかどうかは、本文を伏せる前に決める。担当の結果に `fixed_part` があれば `split: true`、無ければ `split: false` を項目に付け、そのあとで `reason`・`fixed_part`・`deferred_part` を伏せる。公開範囲を照会できずに 3 つの本文がすべて null になっても、`split` と `outcome` は真偽値と固定の値なので伏せずに残す。こうすると、本文を失っても `from_fixer` が直した部分と見送った部分の 2 つの outcome を復元できる
  - 事後条件: 状態ファイルの行に残る `reason`・`fixed_part`・`deferred_part` は、伏せた値か null（`withheld`）だけである。行には `outcome`・`split`・`withheld`（照会に失敗したときだけ真）が必ずある

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_fix_record` | `fixed_part` があり `deferred_part` が無い | 直す担当の誤り | 形の確かめ | 項目を「決めていない」として取り込まない（今の、知らない `outcome` と同じ扱い） | 結果の `gaps` の「足すべき内容を扱っていない」 | 承認ゲートの待ちが記録の無いものとして止める |
| `_fix_record` | 照会に失敗した | GitHub の失敗 | `guard` が None | 伏せる前に決めた `split` と `outcome` を残し、本文を null にして `withheld` で残す | 承認資料に「伏せた」と載る | — |

### 分岐の条件と結果

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `from_fixer` | `outcome` が `fixed`、`withheld` が偽 | `fixed` の 1 項目（`finding` は「変更要求の指摘の全体」） |
| `from_fixer` | `outcome` が `fixed`、`withheld` が真 | `{"finding": null, "outcome": "fixed", "reason": null, "withheld": true}` の 1 項目 |
| `from_fixer` | `outcome` が `deferred`、`split` が偽、`withheld` が偽 | `deferred` の 1 項目（`reason` は担当の理由） |
| `from_fixer` | `outcome` が `deferred`、`split` が偽、`withheld` が真 | `{"finding": null, "outcome": "deferred", "reason": null, "withheld": true}` の 1 項目 |
| `from_fixer` | `outcome` が `deferred`、`split` が真、`withheld` が偽 | `fixed`（`finding` は `fixed_part`）と `deferred`（`finding` は `deferred_part`、`reason` は担当の理由）の 2 項目 |
| `from_fixer` | `outcome` が `deferred`、`split` が真、`withheld` が真 | `{"finding": null, "outcome": "fixed", "reason": null, "withheld": true}` と `{"finding": null, "outcome": "deferred", "reason": null, "withheld": true}` の 2 項目。`fixed` を含むので、承認ゲートの待ちは head が `requested_head` と同じなら止める |
| `from_fixer` | 行が無い・決めていない | None（`outputs.change_request` を載せない） |

どの行でも、`withheld` が真なら `outcome` を保ち、`finding` と `reason` をどちらも null にした `withheld` の項目を返す。理由が null の通常の項目として返すと、承認ゲートの `check_items(guarded=True)` が形の誤りとして止めるためである。

`from_fixer` は、一部を直したかを本文の欄（`fixed_part`・`deferred_part`）の有無で判定しない。照会に失敗すると 2 つの欄がどちらも null になり、全件の見送りと区別できなくなるためである。全件の見送りとして扱うと、直しが push されず head が同じでも質問へ進んでしまう。

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `from_fixer` | `finish_decide._handed_decision`（足すべき内容の決定の文） | `grep -n "def _handed_decision" domains/crossreview/finish_decide.py` | 文を組むだけで項目の形を作らないので使わない。同じ行（ジャーナルの `outcome`・`reason`）を読む |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `from_fixer` | 分岐の表の 7 つの行のうち、記録を返す 6 つの行（残る 1 行は異常の欄で確かめる） | `split` が真で `fixed_part`・`deferred_part` が null の `withheld` の行から、`fixed` と `deferred` の 2 項目 | 行が無ければ None |
| `cmd_run` | 同じ PR への 2 回目の変更要求（世代が違う id）が修正担当に渡り、2 回目の行から `outputs.change_request` を組む | 1 回目の行が決定済みでも 2 回目の id は `pending` に入る | 前の世代の id の行しか無ければ `outputs.change_request` を載せない |
| `_fix_record` | `fixed_part` に入れた秘密の形の値が状態ファイル・PR のコメント・結果の `outputs` のどれにも生で残らない | 変更要求の指摘の無いラウンドは今と同じ | `fixed_part` だけの結果を取り込まない |
| `_fix_prompt` | 変更要求の指摘があれば見本に 2 つの欄がある | 無ければ変更の前と同じ本文 | — |

## 承認ゲートの待ちの判定と停止

満たす決定: 決定 3・5、受け入れ条件 3

分け方の理由: 判定（決定 3 の表）は、イベントを読まない純粋な関数 `change_request_verdict` にし、下の分岐の表の 6 行を単体テストで確かめられるようにする。判定に使う値は次の 4 つで、どれも呼び手が今の工程の記録から求めて引数で渡す。

| # | 値 | 読む場所 |
| --- | --- | --- |
| 1 | 今の世代の済んだステップの outputs の `change_request` | `stages.step_outputs`。今の仕組みでも、変更要求を受けると済んだステップの記録（`done`）が空になる（[folding.py](../../plugins/ndf/src/ndf/progress/folding.py) の `_answered`）。そのため、前の世代の outputs は入らない |
| 2 | 変更要求のイベントの `seen.head` | `StepProgress` に `requested_head` として持たせる |
| 3 | PR の今の head | 今の承認ゲートの待ちが承認の対象を照合するときと同じ経路で読む（`run_approval._standing` が呼ぶ `d.env.standing`。対象の PR は `approval_decide.target_pr` で決める） |
| 4 | 今回の変更要求の id（`expected_request`） | 今の工程の id と世代から `request_id` で求める |

この設計では、止めたときに、流し直しの起点を失敗のイベントに載せる。次の開始で、`folding` がその起点から承認ゲートまでの済んだステップを未了に戻すようにする。これまでの打ち直しは、失敗したステップ（承認ゲート）だけを流し直し、済んだステップを残していた。この処理は [folding.py](../../plugins/ndf/src/ndf/progress/folding.py) の `_started` にある。起点を載せないと、指摘を受ける担当（文書を直す worker と cross-review の直す担当）のステップが流れず、承認ゲートは同じ判定で止まり続ける。これは、設計書の「未確認のまま残ること」の「止まった後の打ち直し」を、コードで確かめた結果である。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `change_request_verdict` | `progress/run_approval.py` | 新設 | `change_request_verdict(record: Any, expected_request: str, requested_head: Optional[str], head: Optional[str]) -> Verdict` | 決定 3 の表で、質問するか止めるかと、止める理由の文を決める。`expected_request` は、呼び手の `prior_approval` が今の工程の id と世代から `request_id` で求めて渡す |
| `Verdict` | `progress/run_approval.py` | 新設（型） | `NamedTuple(ask: bool, detail: str)` | 判定の結果 |
| `prior_approval` | `progress/run_approval.py` | 変更 | 変えない | 今の世代が変更要求で始まった（`m.progress.notes` がある）ときだけ、先の承認を探す前に、`request_id(今の工程の id, 今の世代)` を求めて判定へ渡す。止めるなら `d.hold_change_request` を呼んで None を返す |
| `Hands.hold_change_request` | `progress/run_approval.py`（Protocol）・`progress/run.py`（`Driver`） | 新設 | `hold_change_request(self, v: View, m: Move, detail: str) -> None` | 工程を `incomplete` で失敗にし、イベントに流し直しの起点を載せる |
| `_failed_with` | `progress/run.py` | 変更 | 引数 `reopen_from: Optional[str] = None` を足す | 起点があれば payload の `reopen_from` に載せる |
| `StepProgress._answered` | `progress/folding.py` | 変更 | 変えない | 変更要求のときに `seen.head` を `requested_head` に残す |
| `StepProgress._failed`・`_started` | `progress/folding.py` | 変更 | 変えない | 失敗のイベントの `reopen_from` を覚え、次の開始で起点から承認ゲートまでの済んだステップを未了に戻す |
| `_handler_steps` | `progress/folding.py` | 新設 | `_handler_steps(stage: stages.StageDef) -> tuple[str, ...]` | 工程のステップのうち、指摘を受ける担当を流すプランのステップを定義の順に返す |
| `change_request_lines` | `progress/gate/asking.py` | 新設 | `change_request_lines(record: Any) -> list[str]` | 伏せた記録から、直した指摘の一覧と見送った指摘ごとの理由（`withheld` は「伏せた」の文）の行を組む |
| `question`・`material` | `progress/gate/asking.py` | 変更 | 変えない | 今の世代の outputs に `change_request` があれば、`change_request_lines` を質問の文と承認資料に載せる |

`_handler_steps` は、プランのテンプレートから次のどちらかに当たるステップを選ぶ。(1) 起動する作業の定義が `when_input` に `change_request` を持つ。(2) ステップの引数がテンプレートの差し込み `{{findings}}` を持つ。`hold_change_request` が載せる起点は、この並びの最初のステップである。起点を工程の定義に書かず、テンプレートから求めるのは、指摘を受ける担当の範囲が作業の定義（決定 4）とテンプレートだけで決まり、工程の定義に同じ事実を 2 か所目として持たないためである。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `prior_approval` | 記録が無い・形が違う・直したのに head が同じ | 担当の書き忘れ・push が届かない | `change_request_verdict` | 質問を出さずに工程を `incomplete` で失敗にする（決定 3） | `ndf progress next` の結果の `cause.detail` に決定 3 の文と head の SHA | `ndf progress retry` で起点のステップから同じ世代で流し直す |
| `prior_approval` | PR の今の head を読めない | GitHub の失敗 | 対象を読む既存の関数 | 今の承認ゲートの待ちと同じく `transient` で返す | 今のまま | 打ち直してよい |
| `_handler_steps` | 起点が見つからない | 工程の定義が担当のプランを持たない | 戻り値が空 | 起点を載せずに、工程を `incomplete` で失敗にする（打ち直しは、これまでと同じく承認ゲートだけを流し直す） | 1 行目と同じく、`ndf progress next` の結果の `cause.detail` に決定 3 の文が載る | `ndf progress retry` では承認ゲートだけが流れ、同じ判定で再び止まる。指摘を受ける担当は手で流し直す必要があり、そのコマンドはこの設計では決めていない |

### 分岐の条件と結果

判定は、記録の形と要求の id の検証を、`outcome` による分岐より先に行う。表の上の行から順に当て、最初に当たった行で決める。形と id を後に回すと、前の変更要求をすべて見送った記録が「すべて `deferred`」の行に当たり、今回の変更要求を処理する前に質問が出るためである。

| 順 | 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- | --- |
| 1 | `change_request_verdict` | 記録が無い・`check_items` が誤りを返す | 止める |
| 2 | `change_request_verdict` | 記録に `request` があり、引数の `expected_request` と違う | 止める（前の変更要求の記録を今回の処理として使わない） |
| 3 | `change_request_verdict` | すべての項目の `outcome` が `deferred`（`withheld` の付いた項目も `outcome` の値で数える） | head によらず質問する |
| 4 | `change_request_verdict` | `fixed` を 1 つ以上含み、`requested_head` が None | 止める（比べる元が無く、直しが push されたかを確かめられない） |
| 5 | `change_request_verdict` | `fixed` を 1 つ以上含み、head が `requested_head` と同じ | 止める（head の SHA を文に載せる） |
| 6 | `change_request_verdict` | `fixed` を 1 つ以上含み、head が `requested_head` と違う（すべて `fixed` か、`fixed` と `deferred` が混ざる） | 質問する |

判定は `check_items(record, guarded=True)` を使い、形の規則を `core/change_request.py` と 2 か所に持たない。判定が読むのは秘匿した後の記録なので、`withheld` の見送り（`reason` が null）を形の誤りとして止めない。

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| 承認ゲートの待ちと回答の書き込み | 工程のイベント | 今の `prior_approval` と同じく、回答と共有する排他（`store.approval_lock`）の中で失敗を書く | 失敗を書く前に止まれば、次の `next` が同じ判定をやり直す。判定は記録と head だけで決まるので同じ結果になる |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `change_request_verdict` | `approval_decide` の対象の照合 | `grep -n "def stage_revocations\|class Standing" progress/approval_decide.py` | `approval_decide` の照合は承認と対象を比べるもので、変更要求の記録を見ないので使わない。PR の今の head は、上の表の 3 の経路（`d.env.standing`）で読む |
| `_handler_steps` | `folding._reopened_steps`（`approval_stale` の後に戻すステップ） | `grep -n "def _reopened_steps" progress/folding.py` | 戻す仕組み（`resets` を数えて `done` から外す）を同じにし、選ぶステップだけを変える |
| `change_request_lines` | `asking.mvv_lines` | `grep -n "def mvv_lines" progress/gate/asking.py` | 承認資料の欄の行を組む形（行の並びを返す）を同じにする |
| `Hands.hold_change_request` | `Hands.refuse`・`run._failed` | `grep -n "def refuse\|def _failed" progress/run.py` | `refuse` は種類が `refused` に決まっているので、`_failed_with` を使う別のメソッドにする |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `change_request_verdict` | 分岐の表の 6 行 | `withheld` の `deferred` だけで質問する | `requested_head` が None のとき、`fixed` を含めば止める。前の世代の `request` を持つ、すべて `deferred` の記録で止まる（質問しない） |
| `prior_approval` | 変更要求の世代で記録がそろえば質問へ進む | 変更要求の無い世代は今のまま | 前の世代の結果にだけ記録があるときに止まる |
| `StepProgress` | 止めた後の開始で、起点から承認ゲートまでが未了に戻り、世代が変わらない | 起点の無い失敗は今と同じ | — |
| `question`・`material` | 直した指摘の一覧と見送りの理由が載る | `withheld` の項目に「伏せた」の文が載る | 伏せる前の値が載らない |
