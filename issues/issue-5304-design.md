# cross-review の修正担当: 承認済みの設計の範囲で直し、静的解析を通した HEAD で終える（#5304）

これまで、cross-review の修正担当は設計文書・PR の範囲・脅威の範囲を受け取らず、設計に無い仕組みを足し、相手役と同じ 1200 秒で打ち切られ、静的解析を通さずにラウンドを終えていた。この設計では、修正担当へ渡す入力（設計文書のパス・PR の範囲・脅威の範囲・直してよい範囲）を 1 つの部品で組み、修正担当と、conductor が指摘の直しを頼む worker の両方へ同じものを渡す。設計どおりでは直せない指摘は、見送りの区分「設計の不足」で返させてレビューを止めずに結果へ載せ、修正担当は修正の工程の上限で動かし、cross-review がラウンドの修正の後に静的解析を実行し、修正担当の会話を同じ工程の中の打ち直しでも続ける。採らなかった案は「決定の記録」に、外部の調査は末尾にある。

## 今の姿

何が起きたか・目的・受け入れ条件は要求仕様書（[issue-5304-requirements.md](./issue-5304-requirements.md)。要求の内容はこちらを正とする）にある。この文書は「どう解くか」と「なぜその解き方か」だけを書く。

cross-review の 1 ラウンドは、次の図の順に進む。太字の 4 か所が、この設計で変える位置である。

```mermaid
graph TD
  R["相手役（codex・kiro）が読む<br>指示: 差分・指摘の基準・単位の範囲"]
  F["修正担当（claude）が直す<br>指示: 指摘・基準・文書の基準・テストの扱い<br>**設計文書・PR の範囲・脅威の範囲が無い**<br>**上限は相手役と同じ 1200 秒**"]
  T["cross-review が関連するテストを実行する<br>**静的解析は実行しない**"]
  E{"終わり方の判定"}
  N(["次のラウンドか終わり<br>**会話は同じ run の中だけ続く**"])
  R --> F --> T --> E --> N
```

設計に必要な今の構造は次のとおりである（パスの起点は `plugins/ndf/src/ndf/`。2026-12-06 の `main`、76ecf1863 で読んだ）。

| 場所 | 今の振る舞い |
| --- | --- |
| `domains/crossreview/fixer.py` の `_fix_prompt` | 指摘・指摘の基準（`criteria_decide.fixer_block`）・単位の範囲（`unit_block`。`NDF_UNIT_FILE` があるときだけ）・文書の基準（`document_block`）・テストの扱いを並べる |
| 同じファイルの `_fixer_launch` | 上限に `limits.seconds(participants.REVIEW_TIMEOUT)`（`monitor.phase.review` = 1200 秒）を渡す |
| 同じファイルの `_launch_fixer` | 前の修正担当の記録（`run.fixer_last`）は `run` のメモリにだけあり、状態ファイルに書かない。別の起動の最初のラウンドは、理由「その起動で初めて」で新しい会話になる |
| `domains/crossreview/reviewing.py` の `review_prompt` | 相手役への指示。指摘の基準・単位の範囲・文書の基準を並べる。PR の範囲（ユニットでない PR）と脅威の範囲は無い |
| `domains/crossreview/cli.py` の `_every_section` | `--purpose` は、設計のプランの purpose（`design`）かを判定する切り替えにだけ使い、文は相手役にも修正担当にも渡らない |
| `contracts/data/review-criteria.json` の `defer` | 見送りの区分は `needs_user`・`filed`・`not_applicable` の 3 つ。`domains/records/mvv_decide.py` の `_SETTLED_DEFERS`（`filed`・`not_applicable`）以外の見送りは、保留（下の語の表）になる |
| `domains/crossreview/round_tests.py` | 修正の後、差分に関連するテストだけを選んで実行し、落ちたら修正担当にテストの修正だけを頼む（試す回数は `cross-review.test-fix-attempts`）。静的解析の suite（`kind: lint`）は選ばない |
| `core/route/lint.py` の `run_lint_suites` | push の前に、設定の静的解析の suite（`testing/scoped.py` の `lint_suites`）を打つ部品（#5007）。cross-review からは呼ばれていない |
| `contracts/worker/kinds.json` | worker の作業の名前の表。レビューの指摘を直す作業の名前は無く、conductor は依頼の文を自分で書く |

この文書では、見送りの扱いについて次の語を使う。

| 語 | 意味 |
| --- | --- |
| 欠け | cross-review の結果 JSON の `outputs.gaps` の 1 件。未解決の指摘や、理由の無い見送り（`skip_without_reason`）など、残っている間は収束・責了にしないもの |
| 承認ゲートを MVV 判定で省く | 承認ゲートで、AI の MVV 判定が「従う」で、ほかの確かめにも当たらないときに、人に問わずに通すこと（`progress/gate/checks.py`） |
| 保留 | `mvv_decide.defer_holds` が真になる見送り（区分が `needs_user`・無い・知らない値）。承認ゲートの確かめ `check_review_holds` に当たり、承認ゲートを MVV 判定で省かせず、人に問う |
| 保留にしない見送りの区分 | `_SETTLED_DEFERS` に入る区分（今は `filed`・`not_applicable`）。#5204 の設計では「決めた区分」と呼ぶ |
| C・P の番号の付いた指摘 | NDF の共通原則の表（C<番号>）か、プロジェクト MVV の表（P<番号>）の項目に反するとした指摘。修正担当が見送ると、MVV の記録（`mvv-review`）に 1 行が書かれ、MVV の改訂の兆候に数えられる |

## 文脈と制約

- 修正担当（claude）と相手役（codex・kiro）は別のプロセスで、指示の文とファイルだけを受け取る。修正担当は人に問えない
- 触るファイルの見込み（`touches`）は予測であって制限ではない。PR の範囲の外のファイルの変更を機械で止めない（要求仕様の「含まない」）
- 設計の PR では、修正担当がレビューの対象の設計書と要求仕様書を直してよい（受け入れ条件 22）
- テストを CI だけで実行する設定でも、ラウンドの中で関連するテストを実行する振る舞い（#4850）と、文書を変える PR で文書の書き方の基準を修正担当へ渡す振る舞い（#4285）を壊さない
- #5204 の設計（[issue-5204-design.md](./issue-5204-design.md)。承認済み・未実装）は、見送りの区分を `needs_decision`・`gate`・`decided`・`filed`・`not_applicable` へ作り直す。この設計が足す区分は、#5204 の前と後のどちらの集合にも同じ扱いで入る
- PR の作者に書き込みの権限が無いか、フォークの PR では、手元でコマンドを起動しない（`round_tests.may_run_locally`）。この設計で足すラウンドの静的解析も、同じ条件に従う
- この設計で足すラウンドの静的解析も、設定（`.ndf/project.json` の `test.suites`）を PR の HEAD でなくマージ先のコミットから読む（`round_tests` と同じ）

## 解き方の全体像

```mermaid
graph TD
  B["修正の入力を組む部品<br>（fix_brief）"]
  S["入力の出所<br>--issue の設計文書のパス・--scope-file の PR の範囲<br>.ndf/review.json の threat_scope"]
  F["修正担当（上限 3600 秒）<br>会話は状態ファイルに残し、同じ工程で続ける"]
  W["conductor が頼む worker<br>（作業 review-fix）"]
  L["ラウンドの静的解析<br>落ちたら同じラウンドで直させる"]
  O(["結果 JSON<br>outputs.design_gaps・rounds[].lint"])
  S --> B
  B --> F
  B --> W
  F --> L --> O
```

- この設計では、修正担当へ渡す入力を新しい部品 `fix_brief` の 1 か所で組む。修正担当への指示と、`ndf cross-review brief` が書く worker への依頼のファイルの両方がそこから作られる。設計文書は中身を写さずパスで渡すので、指示の長さは設計文書の大きさに比例しない
- この設計では、設計どおりでは直せない指摘を、修正担当がコードを変えずに見送りの区分 `design_gap` で返す。cross-review は、この見送りが残っていても収束・責了の判定を止めず、人にも問わずに結果の `outputs.design_gaps` へ載せる。conductor が起票し、設計をやり直して設計承認ゲートを通す。秘密・認証認可・利用者のデータ・戻せない操作に当たる指摘は `design_gap` で返させず、今のとおり人に問う（決定 6）
- この設計では、修正担当を修正の工程の上限（`monitor.phase.fix`）で起動する。cross-review はラウンドの修正の後に、関連するテストと設定の静的解析の suite を実行し、落ちたものを同じラウンドの中で直させる。直した後はテストから実行し直す。直させる回数は、テストと静的解析で 1 つの数え（`cross-review.test-fix-attempts`）を共有する。違反が残れば、収束でも責了でもない終わり方で返す
- この設計では、修正担当の最後の会話を PR ごとの状態ファイルに残し、同じラウンドの区分（同じ工程）の打ち直し・再開で続ける。ラウンドの区分は、工程の進行が工程を入り直すたびに変わり、打ち直しでは変わらない名前である（決定 10）。区分の無い起動では、起動をまたいで会話を続けない。PR ごとに持つので、並列に動く別の PR が同じ会話を使わない

## ドメインモデル

### コンテキスト

| コンテキスト | 何の語が 1 つの意味に決まるか |
| --- | --- |
| `ndf-cross-review` | 修正担当・相手役・見送りの区分・ラウンドの区分・PR の範囲・設計の不足・ラウンドの静的解析 |
| `ndf-workflow` | conductor・オーガナイザー・設計承認ゲート・リリース承認ゲート・承認資料 |

`ndf-cross-review` が供給者、`ndf-workflow` が顧客の関係（顧客 / 供給者）。`ndf-workflow` は、cross-review の結果 JSON の `outputs.design_gaps` だけを受けて起票と設計のやり直しを決める。

### 集約

| 集約 | オーナー（書き換えてよいもの） | 根 | エンティティ | 値オブジェクト |
| --- | --- | --- | --- | --- |
| PR のレビューの状態 | `ndf cross-review run`（`domains/crossreview/store.py` を通して書く） | PR の状態ファイル | ラウンド・指摘の行 | 修正担当の会話の記録・ラウンドの静的解析の記録・設計の不足の根拠（当たる決定と足りない点） |
| 修正の入力 | `domains/crossreview/fix_brief.py`（新設。純粋な関数） | 修正の入力 | — | 設計文書のパス・PR の範囲の文・脅威の範囲・直してよい範囲の決まり |

### 不変条件

| # | 集約 | 条件 | 破れたときの扱い |
| --- | --- | --- | --- |
| I1 | 修正の入力 | 修正担当への指示と worker への依頼のファイルは、同じ `fix_brief` の関数の出力を含む。設計文書は中身を写さずパスで渡す | 組み立ての関数を 1 つにし、ほかの場所で範囲の決まりの文を組まない |
| I2 | PR のレビューの状態 | 見送りの区分 `design_gap` の指摘は、重要度によらず欠けにも保留にも数えない | 終わり方の判定と MVV の記録の判定が、この区分を保留にしない見送りの区分として扱う |
| I3 | PR のレビューの状態 | 収束か責了で終わるとき、終わる HEAD を調べた最後の静的解析の記録は、`passed`・`none`（suite が無い）・`untrusted`（手元で実行しない PR）のどれかである。`failed` と `not_run` では収束・責了にしない | `failed` が残れば終わり方を `lint_failed` にする。`not_run` なら停止（`stopped`。データ構造の `lint` の行）にする |
| I4 | PR のレビューの状態 | 修正担当の会話の記録は 1 つの PR の状態ファイルだけが持ち、記録したラウンドの区分と違う区分の起動は続けない。区分が空の起動は、状態ファイルの会話を続けず、状態ファイルに書かない | 区分が違えば理由「別の工程」で、区分が空なら理由「その工程で初めて」で新しい会話にする |

### ドメインイベント

要求仕様の番号を引き継ぐ。

| # | イベント | 発生元 | 受け手 |
| --- | --- | --- | --- |
| E1 | conductor が PR の範囲を渡して cross-review を起動した | conductor・工程のプラン | `ndf cross-review run` |
| E2 | cross-review が PR に対応する設計文書を見つけた | `ndf cross-review run`（`--issue` から） | `fix_brief` |
| E3 | 相手役が指摘を返した | 相手役 | `ndf cross-review run` |
| E4 | 修正担当が指摘を直した、または範囲の外・設計の不足として見送った | 修正担当 | `ndf cross-review run`（ジャーナル） |
| E5 | cross-review が関連するテストと静的解析を実行した | `ndf cross-review run` | 修正担当（落ちたとき）・ラウンドの記録 |
| E6 | cross-review が終わり方と設計の不足の一覧を返した | `ndf cross-review run` | conductor・オーガナイザー |
| E7 | conductor が設計の不足を起票した | conductor | 承認資料（ラベル `design-gap` の開いた Issue） |
| E8 | conductor が設計をやり直し、設計承認ゲートを通した | conductor | 工程のプラン |
| E9 | conductor が直すユニットを足した、または次のスプリントへ回した | conductor・オーガナイザー | 並列開発計画 |
| E10 | 打ち直し・再開した cross-review で、修正担当が前の会話を続けた | `ndf cross-review run` | 修正担当 |

## 構成要素

| 要素 | 責務 |
| --- | --- |
| `domains/crossreview/fix_brief.py`（新設） | 修正の入力の行を組む（設計文書のパス・PR の範囲・脅威の範囲・直してよい範囲・設計の不足の書き方）。設計の PR かで直してよい範囲の文を変える。純粋な関数（決定 1・5） |
| `domains/crossreview/fixer.py` | `_fix_prompt` が `fix_brief` の行を入れる。`_fixer_launch` が `monitor.phase.fix` を渡す。会話の記録を状態ファイルから読み、書く（決定 8・10） |
| `domains/crossreview/reviewing.py` | 相手役への指示に、PR の範囲・脅威の範囲と、範囲と設計の外の指摘を重くしない 1 文を入れる（決定 2・4・5） |
| `domains/crossreview/cli.py`・`cli_args.py`・`settings.py` | `run` に `--issue`（繰り返し可）と `--scope-file` を足す。サブコマンド `brief` を足す。`.ndf/review.json` の `threat_scope` を読む（決定 2・3・4・11） |
| `domains/crossreview/round_lint.py`（新設） | ラウンドの修正の後に、マージ先のコミットの設定の静的解析の suite を `core/route/lint.py` の `run_lint_suites` で実行し、記録と修正担当へ渡す出力の末尾を作る（決定 9） |
| `domains/crossreview/drive.py`・`drive_tests.py`・`round_tests.py` | ラウンドのテストが通った後に静的解析を実行する。テストか静的解析が落ちたら同じラウンドの修正担当へ渡し、直した後はテストから実行し直す。直させる回数は、テストと静的解析で `cross-review.test-fix-attempts` を共有する（決定 9） |
| `domains/crossreview/journal.py`・`finish_decide.py`・`report_decide.py`・`domains/records/mvv_decide.py` | 見送りの区分 `design_gap` を受け、根拠の欄を指摘の行に残す。欠けにも保留にもしない。`protect` か「必ず人の承認が要る操作」の番号を持つ指摘の `design_gap` は `needs_user` へ置き換える。`outputs.design_gaps` と記録のコメントに載せる。終わり方 `lint_failed` を足す（決定 6・9） |
| `domains/crossreview/store.py`・`resume_decide.py` | 修正担当の会話の記録を PR の状態ファイルに読み書きする。新しい会話の理由に「その工程で初めて」「別の工程」を足す（決定 10） |
| `core/route/launch_scripts.py`・`progress/units_invoke.py`・`progress/invoke.py` | 工程のプランが打つ既定のレビューの起動に、スプリントの課題の `--issue` を足す（決定 3） |
| `contracts/worker/kinds.json`・`core/worker.py` | 作業の名前 `review-fix` を足し、入力 `brief`（`ndf cross-review brief` が書いたファイル）を読ませる（決定 11） |
| `progress/gate/asking.py`・`adapters/github.py` | リリース承認ゲートの承認資料に、ラベル `design-gap` の開いた Issue の欄を足す（決定 7） |
| 手順書（`cross-review` の SKILL.md・`docs/02-fix-and-rotation.md`・`docs/03-rounds-and-tests.md`、`development-workflow` の `references/parallel.md`・`references/agent-layers.md`） | 設計の不足が返ったときの流れ・入れるバージョンの基準・`--issue` と `--scope-file` の渡し方・worker への依頼の作り方を書く（決定 7・11） |

## データ構造

PR の状態ファイル（`store.py` が書く JSON）と結果 JSON に、次の欄を足す。今ある欄は変えない。

| 保存先 | 欄 | 型 | 中身 |
| --- | --- | --- | --- |
| 状態ファイルの最上位 | `fixer_session` | オブジェクトか無し | 最後に起動した修正担当の記録。`pool`（ラウンドの区分の名前）・`session_id`・`finished`・`taken`・`compacted`・`context`・`window`（`resume_decide.Previous` の判断に使う欄）・`growth`（1 ラウンドの増分の最大）・`choice`（会話の最初に選んだモデルと effort）。`fixer_sessions` が偽のリポジトリでは書かない |
| `rounds[]` | `lint` | オブジェクトか無し | ラウンドの静的解析の記録。`status`（下の表）・`head`・`suites`（suite ごとの `name`・`exit`・`passed`）・`attempts`（直させた回数。テストと共有する数え）。出力は記録に残さず、修正担当への入力にだけ渡す（`rounds[].tests` と同じ）。修正が無いラウンドと、テストが `failed`・`not_run` で終わり静的解析まで進まなかったラウンドでは、欄を書かない |
| 指摘の行（`findings[]`） | `defer` | 文字列 | 値 `design_gap` を足す |
| 指摘の行 | `design_decision`・`design_missing` | 文字列 | `design_gap` の見送りの根拠。当たる設計の決定（文書のパスと決定の見出し）と、その決定のどこが足りないか |
| 結果 JSON の `outputs` | `design_gaps` | 配列 | `design_gap` で見送った指摘ごとに `id`・`text`・`design_decision`・`design_missing`・`pr`・`head`。無ければ空の配列（前の回の値を残さないよう、`run` のすべての結果に載せる） |
| 結果 JSON の `outputs` | `lint` | オブジェクトか null | `lint` の欄を持つ最後のラウンドの `rounds[].lint`。どのラウンドも持たなければ null |
| `.ndf/review.json`（version 1） | `threat_scope` | 文字列（省ける） | プロジェクトが守ると決めた脅威の範囲の 1 段落。書かれなければ指示に足さない |

`rounds[].lint.status` の値と、付く条件・終わり方への効き方は次のとおりである（I3）。

| 値 | 付く条件 | 終わり方 |
| --- | --- | --- |
| `passed` | 止める suite（`test.lint_advisory_suites` に無い suite）がすべて通った | 収束・責了を妨げない |
| `none` | 選ばれる静的解析の suite が無い | 収束・責了を妨げない |
| `untrusted` | 手元でコマンドを起動しない PR（`round_tests.may_run_locally` が偽） | 収束・責了を妨げない。CI に任せる |
| `failed` | 直させる回数を使い切っても、止める suite が落ちている | `lint_failed` |
| `not_run` | 止める suite を最後まで実行できなかった（起動できない・時間切れで打ち直せない・期限が残っていない。`run_lint_suites` の `unretried` か、返らなかった suite） | 収束・責了にせず、停止（`stopped`。`cause.kind` は `check_failed`）。違反の有無が分からないので、`lint_failed` とは分ける |

## 入出力のコントラクト

コマンドの入出力の約束は次のファイルに書く。

- `plugins/ndf/docs/contracts/commands.md`
- `contracts/schemas/io/cross-review.args.schema.json`・`cross-review.result.schema.json`

| 名前 | 入力 | 出力 | 失敗の形 | 互換性 |
| --- | --- | --- | --- | --- |
| `ndf cross-review run`（変更） | 足す引数: `--issue <番号>`（繰り返し可。設計文書を探す課題）・`--scope-file <ファイル>`（PR の範囲の文） | 足す欄: `outputs.design_gaps`・`outputs.lint`。終わり方 `lint_failed` は `stopped`（`cause.kind` は既存の `check_failed`） | `--scope-file` を読めない: `invalid`（範囲なしでレビューしない。`NDF_UNIT_FILE` と同じ）。`--issue` の設計文書が無い: 止めずに渡さない（受け入れ条件 2）。静的解析が `not_run`: `stopped`（`check_failed`） | `--issue` を省くと設計文書のパスの見出しが、`--scope-file` を省くと PR の範囲の見出しが、指示に出ない。直してよい範囲の文（決定 5）、相手役への範囲の 1 文（決定 5）、設計の不足の書き方（決定 6）は、引数によらず入るので、指示は今の形と同じにはならない。今ある欄と値は残る |
| `ndf cross-review brief`（新設） | `--pr <番号>`・`--worktree <作業場所>`・`--issue <番号>`（繰り返し可）・`--scope-file <ファイル>`・`--out <ファイル>` | `--out` へ修正の入力（Markdown）を書き、結果 JSON の `outputs.brief` にそのパスを返す | `--scope-file` を読めない・`.ndf/review.json` が壊れている: `invalid`。`--out` を書けない: `stopped`（`io`） | 新設 |
| 修正担当の結果ファイル（変更） | `findings[].defer` に `design_gap`、そのときだけ `design_decision`・`design_missing` | — | `design_gap` で 2 つの欄のどちらかが空: 理由の無い見送りと同じ欠け（`skip_without_reason`）にする。決定 6 の例外に当たる指摘の `design_gap`: `needs_user` へ置き換え、`warnings` に残す | 今ある区分はそのまま読む |
| worker の作業 `review-fix`（新設） | 必須の入力 `branch`・`brief`。省ける入力 `unit_file` | 作業場所でのコミットと結果ファイル | 既存の worker と同じ | 新設 |

## 処理の流れ

修正が必要なラウンドの流れ（静的解析の部分と、静的解析の直しの後にテストへ戻る部分が新しい）。

```mermaid
sequenceDiagram
  participant D as cross-review（run）
  participant F as 修正担当
  participant L as 静的解析の suite
  D->>F: 指摘＋修正の入力（会話を続けるか状態ファイルで決める）
  F-->>D: 直した・見送った（design_gap を含む）
  loop 直させる回数（テストと静的解析で共有。cross-review.test-fix-attempts = 2）まで
    D->>D: 関連するテストを選んで実行（今のまま）
    alt テストが通った
      D->>L: マージ先の設定の lint の suite を実行
      L-->>D: 結果（落ちたら suite と出力の末尾）
    end
    alt テストか静的解析が落ちた
      D->>F: 落ちたテストか違反だけを直させる（数えを 1 使う）
      F-->>D: 直した（ループの先頭のテストから実行し直す）
    end
  end
  D->>D: rounds[].tests・rounds[].lint と会話の記録を状態ファイルへ書く
```

静的解析の直しは、未使用の import の削除や整形のようにコードを変えるので、直した後はテストを選び直して実行する。これで、収束・責了の HEAD でテストが通っていること（受け入れ条件 20）を、静的解析の直しの後も保つ。回数を使い切ってもテストが落ちていれば今のとおり `test_failed`、テストは通って違反が残れば `lint_failed` を返す（I3）。

この図は 1 ラウンドの中の流れだけを描く。図に含めない要素と、図の「cross-review（run）」が含む要素は次のとおりである。

| 扱い | 要素 |
| --- | --- |
| 図に含めない（起動の前に働く） | 修正の入力を組む `fix_brief`・設定を読む `cli.py` と `settings.py`・起動に `--issue` を足す工程のプラン（`launch_scripts.py`・`units_invoke.py`・`invoke.py`） |
| 図に含めない（起動の後か外で働く） | 結果を載せる `report_decide.py`・承認資料（`asking.py`・`github.py`）・worker の作業 `review-fix`・手順書 |
| 図の「cross-review（run）」に含む | `drive.py`・`drive_tests.py`・`round_tests.py`・`round_lint.py`・`fixer.py`（修正担当の起動）・`reviewing.py`（ラウンドの始めの相手役への指示）・`criteria_decide.py`・`journal.py`・`finish_decide.py`・`store.py`・`resume_decide.py`・`mvv_decide.py` |

## 非機能の実現方式

| 大項目 | 条件 | 実現方式 |
| --- | --- | --- |
| 性能・拡張性 | 指示に設計文書の中身を写さずパスを渡す。指示の長さは設計文書の大きさに比例しない | `fix_brief` はパスと PR の範囲の文と脅威の範囲だけを並べる。中身は修正担当が必要なときに読む（I1） |
| 運用・保守性 | 修正担当へ渡す入力の一覧は 1 か所で定まり、修正担当と worker への依頼の両方がそこから作られる | `fix_brief` を唯一の組み立てにし、`_fix_prompt` と `ndf cross-review brief` が呼ぶ。文の本文は `review-criteria.json` に置く（I1・決定 1） |

## 決定の記録

### 決定 1: 入力の食い違いを無くすため、修正の入力を新しい部品 `fix_brief` の 1 か所で組み、修正担当と worker の両方へ使う

- 質問: 修正担当への指示と、conductor が worker へ頼む依頼に入れる入力を、どこで組むか
- 選んだ案: 純粋な関数の部品 `domains/crossreview/fix_brief.py` を新設し、設計文書のパス・PR の範囲・脅威の範囲・直してよい範囲・設計の不足の書き方の行を返す。`_fix_prompt` はその行を入れ、`ndf cross-review brief` は同じ行をファイルへ書く。文の本文は `review-criteria.json` に置く
- 理由: 要求仕様の非機能の条件が、入力の一覧を 1 か所で定めることを求める。修正担当は `run` の中から、worker は conductor の依頼から起動されるので、両方から呼べる部品とコマンドの組が必要である
- 採らなかった案: worker の作業の規則（`core/worker.py` の `KIND_RULES`）に範囲の決まりを書く（修正担当への指示と別の場所に同じ決まりが 2 つでき、片方だけ直ると食い違う）
- 採らなかった案: `_fix_prompt` の中に行を足すだけにする（worker への依頼から呼べず、受け入れ条件 19 を満たせない）
- 代償: サブコマンドが 1 つ増え、conductor は worker へ頼む前にそれを打つ手順が増える
- 根拠: Value 11「重複と冗長が無い」・Value 9（MVV バージョン 11）

### 決定 2: ユニットでない PR にも範囲を渡すため、`run` に `--scope-file` を足し、`--purpose` は切り替えのまま残す

- 質問: conductor が書く PR の範囲の文を、どの引数で受けるか
- 選んだ案: `ndf cross-review run` と `brief` に `--scope-file <ファイル>` を足す。中身は見出し「この PR の範囲」の下に、相手役と修正担当の両方の指示へ入る。ユニットの PR では、今の `NDF_UNIT_FILE` の単位の範囲と並べて入れる。`--purpose` は設計の PR かを決める値のまま変えない
- 理由: `--purpose` の値は、設計のプランの purpose と一致するかで設計の PR の扱いを切り替える。自由な文を入れると、その判定と意味が混ざる。複数行の文を引数に載せず、ファイルで受ける形は `NDF_UNIT_FILE` と同じである
- 採らなかった案: `--purpose` の文を指示へ入れる（切り替えの値と範囲の文が 1 つの引数で混ざる）
- 採らなかった案: ユニットでない PR でも `NDF_UNIT_FILE` を使う（その見出しと扱いの文は「レビューの単位の 1 つ」を前提にしており、ユニットでない PR に当てはまらない）
- 代償: 範囲の文を渡す手段が、ユニットの範囲（環境変数 `NDF_UNIT_FILE`）と PR の範囲（引数 `--scope-file`）の 2 つになる
- 根拠: Value 14「判断の理由が残り、語がそろっている」（MVV バージョン 11）

### 決定 3: 設計文書を見つけるため、課題の番号を `--issue` で受け、作業場所の `issues/` からパスだけを拾う

- 質問: PR に対応する要求仕様書・設計書・詳細設計書を、どう見つけるか
- 選んだ案: `run` と `brief` に `--issue <番号>`（繰り返し可）を足す。作業場所の `issues/` から次の 2 つを拾い、パスだけを渡す。見つからなければ何も足さない
  - `issue-<番号>-requirements.md`
  - ファイル名に含む課題番号の並びに、その番号がある設計書（`core/issue_docs.py` の `DESIGN_FILE` に当たるもの）。詳細設計書と、分けた設計書の両方を含む

  工程のプランが打つ既定のレビューの起動（`launch_scripts.review_command` と `units_invoke._review_command`）は、スプリントの課題の番号を `--issue` で足す
- 理由: 実装の PR のレビューは、確定仕様へ移す前の工程で動くので、設計文書は PR のブランチの `issues/` にある（要求仕様の前提 1）。番号は工程のプランが既に持っているので、渡すだけで足りる
- 採らなかった案: PR の本文の closing keywords から番号を読む（ユニットの PR と設計の PR の本文は closing keywords を持たない）
- 採らなかった案: 確定仕様（`docs/specifications/`）も探す。要求仕様の前提 1 は、設計文書がマージ先の確定仕様にある場合も挙げている。しかし、確定仕様には課題の番号から引ける索引が無く、名前の規則で探せない。また、確定仕様へ移すのはスプリントのリリースの後なので、そのスプリントの実装の PR が動く間、設計文書は `issues/` にある
- 代償: 設定で起動を差し替えたプロジェクト（`workflow.launch.review`）は、`--issue` を自分で足さないと設計文書が渡らない。設定の説明（`docs/contracts/ndf-settings.md`）に書く
- 代償: 設計文書が確定仕様にしか無い PR（確定仕様へ移した後に、新しい設計文書を作らずに直す PR）では、設計文書のパスが指示に入らない。受け入れ条件 2 の「見つからない PR」と同じ扱いで、PR の範囲・脅威の範囲・直してよい範囲の文だけが入る。conductor は、確定仕様のパスを PR の範囲の文（`--scope-file`）に書けば修正担当へ渡せる
- 根拠: Value 4「どのプロジェクトでもそのまま使える」（MVV バージョン 11）

### 決定 4: 脅威の範囲をプロジェクトごとに渡すため、`.ndf/review.json` に `threat_scope` を足す

- 質問: 脅威の範囲をどこに置き、修正担当と相手役へどう渡すか（要求仕様の「未決」の 1）
- 選んだ案: レビューの設定 `.ndf/review.json`（version 1）に省ける文字列のキー `threat_scope` を足す。`run` と `brief` は、ほかのレビューの設定と同じく実行者のメインディレクトリから読み、相手役と修正担当の両方の指示に見出し「脅威の範囲」で入れる。このリポジトリは、#2773 で決めた範囲（うっかりの利用者と権限の無い人だけ。承認の権限を持つ人のアカウントを AI が使うことは範囲の外）を書く
- 理由: 脅威の範囲はプロジェクトごとに違い、cross-review が読むプロジェクトの設定はこのファイルである。重点（`focus`）と同じく、PR の HEAD でなく実行者の設定から読むので、PR が自分の範囲を書き換えて指摘を逃れられない
- 採らなかった案: `.ndf/mvv.md` に書く（MVV は使命と価値の宣言で、書き換えに MVV の承認が必要になる。レビューの範囲を調整するたびに MVV のバージョンが上がる）
- 採らなかった案: `review-criteria.json` に書く（NDF 全体の表で、プロジェクトごとの値を持てない）
- 代償: 書かないプロジェクトの指示には脅威の範囲が入らない（受け入れ条件 4 は「決めているとき」だけを求める）
- 根拠: Value 4「どのプロジェクトでもそのまま使える」（MVV バージョン 11）

### 決定 5: 設計の外へ広げないため、直してよい範囲を指示の文で伝え、設計の PR では文を変える

- 質問: 直してよい範囲と直してはいけない範囲を、どう効かせるか
- 選んだ案: `review-criteria.json` に `fixer_scope` を足す。渡す文は、指示を受ける者と PR の種類で次のように分ける
  - 実装の PR の修正担当: 直してよい範囲は、承認済みの設計の決定の中で指摘された振る舞いを直す・テストを足すか直す・文書の文を直すこと。直してはいけない範囲は、設計に無い仕組み・CLI の引数・状態ファイル・案内の経路を足す・要求仕様書と設計書を書き換える・PR の範囲の外のファイルを変えること。設計どおりでは直せない指摘は `design_gap` で返し、決定 6 の例外に当たる指摘は `needs_user` で返すこと
  - 設計の PR（`--purpose design`）の修正担当: レビューの対象の設計書と要求仕様書を直してよいとし、`design_gap` を選ばせない
  - 相手役: PR の範囲と設計の外の指摘を critical・major にしない 1 文を渡す。秘密・認証認可・利用者のデータ・戻せない操作の指摘（指摘の基準 2）は、範囲によらず挙げさせる
- 理由: 触るファイルの見込みは予測であって制限ではないため、機械で止めずに指示で伝える（要求仕様の「含まない」）。設計の PR では設計書そのものがレビューの対象で、直すことが修正である
- 採らなかった案: PR の範囲の外のファイルの変更を、修正の後に機械で戻す（触るファイルの見込みを制限として使うことになり、方針と食い違う）
- 代償: 修正担当が指示に従わなければ、設計の外の変更は次のラウンドの相手役が見つけるまで残る
- 根拠: Value 1「人の判断を、読み切れる量の大事な所だけにする」・Value 7（MVV バージョン 11）

### 決定 6: 設計の不足でレビューを止めないため、見送りの区分 `design_gap` を足し、欠けにも保留にもしない

- 質問: 設計どおりでは直せない指摘を、修正担当がどう返し、cross-review がどう扱うか
- 選んだ案: 見送りの区分に `design_gap` を足す。修正担当はコードを変えず、根拠の欄 `design_decision`（当たる設計の決定）と `design_missing`（その決定のどこが足りないか）を書く。cross-review は、重要度が critical でも欠けにせず、人へ問う質問も出さず、`outputs.design_gaps` と PR の記録のコメントに載せる。`mvv_decide._SETTLED_DEFERS` に入れ、保留にも数えない。#5204 の実装の後も、`decided`・`filed`・`not_applicable` と並ぶ保留にしない見送りの区分（#5204 の「決めた区分」）として扱う。C・P の番号の付いた指摘を `design_gap` で見送ったときも、今の見送りと同じく MVV の記録（`mvv-review`）に 1 行を書き、MVV の改訂の兆候に数える
- 例外: 次の 2 つに当たる指摘は、設計の不足であっても `design_gap` で返させず、`needs_user`（#5204 の後は `needs_decision`）で返させる
  - 指摘の基準 2（秘密・認証認可・利用者のデータ・戻せない操作）に当たる指摘。指摘の行の `protect`（相手役か判定役が示した保護の種類。#4363）が空でないもの
  - C・P の表の「必ず人の承認が要る操作」に当たる指摘。指摘の行の `mvv` の項目が、その表の番号（`mvv_material_decide.redlines` が返す C<番号>・P<番号>）であるもの。`Value 5` のような MVV の項目は例外に入れない

  例外の指摘の扱いは、今の `needs_user` の見送りと同じである。通常の経路では欠けにならず、収束・責了を妨げない。保留に数えるので、MVV 判定は承認ゲートを省かず、その指摘をゲートで人に問う。単位の経路（`--stop-on-hold`）では、今の `needs_user` と同じく欠け `held_finding` になり、`incomplete` で止まる。

  例外は 2 か所で守る。修正担当への指示（決定 5 の `fixer_scope`）に例外を書く。加えて、結果ファイルを取り込む `journal.py` が、指摘の行の値で例外に当たるかを確かめる。当たる指摘の `defer` が `design_gap` なら、`design_gap` と認めずに `needs_user` へ置き換える。置き換えたことは過程の行と結果の `warnings` に残し、`outputs.design_gaps` には載せない
- 理由: 設計の不足は、修正担当ではなく conductor が起票と設計のやり直しで扱う（受け入れ条件 8〜10）。保留に数えると、設計をやり直す前の承認ゲートが止まり、人へ戻すことになる。例外の 2 つは、決定 7 の入れるバージョンの基準（利用者が普通に通る経路か）では稀な経路として次のバージョンへ回りうる。人の判断を経ずに、権限の外の操作を許す経路のまま出荷させないため、人に問う側に残す
- 採らなかった案: `filed` で返させる（修正担当が起票すると、入れるバージョンの判断を conductor が通らず、設計のやり直しへつながらない）
- 採らなかった案: 設計の不足のすべてを `needs_user`（#5204 の後は `needs_decision`）で返させる（すべて保留になり、承認ゲートで毎回人に問う。単位の経路では欠け `held_finding` でレビューが止まる。設計の不足を人に問わない受け入れ条件 8 と食い違う。例外の 2 つだけを `needs_user` にするのは、人の判断が要る指摘に限るためである）
- 代償: 機械で確かめられるのは、相手役か判定役が `protect` か C・P の番号を付けた指摘だけである。どちらも付かずに基準 2 に当たる指摘を修正担当が `design_gap` で返すと、人に問われずに conductor の起票へ回る。conductor は、起票のときに例外に当たらないかを読み、当たれば起票した Issue の本文にそのことを書く。ラベル `design-gap` の開いた Issue はリリース承認ゲートの承認資料に並ぶので（決定 7）、人はリリースの前にそこで判断できる
- 代償: 見送りの区分の集合に値を足すので、区分ごとに分岐する既存の規則を同じ変更で直す。どれも「設計の結果」の表に載せた。直すのは次のものである
  - `review-criteria.json` の `defer`
  - `fixer.py` の結果の形
  - `journal.py` の取り込み
  - `mvv_decide.py` の `DEFERS` と `_SETTLED_DEFERS`
  - `finish_decide.py` の欠けの判定
  - `report_decide.py` の記録
- 根拠: Value 1「人の判断を、読み切れる量の大事な所だけにする」・Value 14（MVV バージョン 11）

### 決定 7: 設計の不足を承認する人に見せるため、conductor が起票した Issue にラベル `design-gap` を付け、リリース承認ゲートの承認資料に開いたものを並べる

- 質問: 起票した設計の不足が開いたままのとき、どうやってリリース承認ゲートの承認資料に載せるか
- 選んだ案: conductor とオーガナイザーの手順書に、結果に `outputs.design_gaps` があったときの次の 2 つを書く
  - 流れ: 起票する → 設計をやり直して設計承認ゲートを通す → 直すユニットを足すか次のスプリントへ回す
  - 入れるバージョンの基準: 新しいバージョンで利用者が普通に通る経路が正しく動かないなら同じバージョン。稀な事象か主な流れでない場所なら次のバージョン

  起票ではラベル `design-gap` を付け、入れるバージョン（同じバージョンか次のバージョンか）と、その理由を本文に書く。リリース承認ゲートの承認資料に欄「開いている設計の不足」を足す。資料を作るときに、ラベル `design-gap` の開いた Issue を 1 回読んで並べる。読めなければ、欄に読めなかったことを書く
- 理由: 起票は工程の後に conductor が行うので、工程の結果だけでは Issue の番号と開いているかが分からない。ラベルで引けば、どのスプリントで起票したものでも、開いている限り次のリリースで見える
- 採らなかった案: スプリントの文脈に起票した番号を記録するコマンドを足す（記録の書き込みの経路が増え、記録し忘れると載らない）
- 代償: 承認資料を作るたびに GitHub の Issue の一覧を 1 回読む。ほかのスプリントで起票した設計の不足も、開いている限り載る
- 根拠: Value 1・Value 13「確かめたことだけが済んだとされる」（MVV バージョン 11）

### 決定 8: 打ち切りで直しを捨てないため、修正担当の上限に修正の工程の上限 `monitor.phase.fix` を使う

- 質問: 修正担当の時間の上限を、既存の値を使うか、修正担当用の値を足すか（要求仕様の起票者の推定 S11）
- 選んだ案: `_fixer_launch` に `limits.seconds("monitor.phase.fix")`（3600 秒）を渡す。上限の設定の説明（`contracts/limits/monitor.phase.fix.json` の `summary`）は、cross-refactoring と cross-review の両方の修正の上限だと書き直す
- 理由: どちらも AI がコードを直す工程で、違う値にする実測が無い。値を 1 か所に置けば、見直すときに直す所が 1 つで済む
- 採らなかった案: 修正担当用のキーを足す（同じ性質の値が 2 つになり、片方だけを直すと食い違う）
- 代償: cross-refactoring の修正の上限を変えると、cross-review の修正担当の上限も変わる
- 根拠: Value 2「安く使える」・Value 11（MVV バージョン 11）

### 決定 9: 違反を残したまま終えないため、ラウンドの修正の後に設定の静的解析の suite を cross-review が実行し、テストと同じ回数まで直させる

- 質問: 静的解析をだれがいつ実行し、コマンドをどこから読むか（要求仕様の「未決」の 2）
- 選んだ案: ラウンドのテストが通った後に、新しい部品 `round_lint` が静的解析の suite を実行する。対象はマージ先のコミットの `.ndf/project.json` の suite で、`scoped.lint_suites` が返すもの（`test.lint_ci_only_suites` の suite を除く）である。実行には `core/route/lint.py` の `run_lint_suites` を使う。結果ごとの扱いは次のとおり（値の一覧はデータ構造の `rounds[].lint.status` の表）
  - 落ちた: suite の名前と出力の末尾を修正担当へ渡し、同じラウンドで直させる。直した後は、関連するテストを選び直して実行し、通れば静的解析をもう一度実行する（処理の流れの図）
  - suite が無いリポジトリ: `none` で、止めない
  - 手元で実行しない PR（フォーク・書き込みの権限の無い作者）: `untrusted` で、CI に任せる
  - 回数を使い切っても落ちている: 終わり方を `lint_failed`（`cause.kind` は `check_failed`）にする
  - 止める suite を最後まで実行できなかった: `not_run` で、収束・責了にせず停止する

  直させる回数は、テストの直しと静的解析の直しで 1 つの数え（`cross-review.test-fix-attempts`、値は 2）を共有し、専用の値を足さない。上限の設定の説明（`contracts/limits/cross-review.test-fix-attempts.json` の `summary`）は、テストと静的解析の両方の直しの回数だと書き直す
- 理由: 修正担当へ「打ってよい」と伝えても打たずに終わった（#4183 の再発の 3 本の PR で違反 18〜36 件）。push の前の静的解析（#5007）が既に設定の suite と実行の部品を持っているので、同じものを使えば、プロジェクトごとのコマンドを新しく設定させずに済む
- 採らなかった案: 修正担当に `ndf check` を必ず打たせる（指示に従ったかを cross-review が確かめられない）
- 採らなかった案: ラウンドの終わりに CI の結果を待つ（CI の 1 回が数分かかり、ラウンドごとに待ちが入る）
- 採らなかった案: 静的解析の直しの回数をテストと別に数える（修正が入った 1 ラウンドの修正担当の起動が、最大 3 回から 5 回に増える。値も 2 つになり、片方だけを見直すと食い違う）
- 採らなかった案: 静的解析の直しの後にテストを実行し直さない（直しでテストが落ちた HEAD が収束・責了で返り、#4294 と同じく後で CI が落ちる）
- 代償: 修正が入ったラウンドごとに、静的解析の suite の全体を最大 3 回実行する時間がかかる（回数の内訳は「影響と危険」）。テストが落ちて回数を使ったラウンドでは、静的解析の違反を直す回数が残らないことがある。マージ先で既に落ちている suite があると、修正担当にその違反も直させることになる
- 作り方: 自前で作る
- 比べた候補: LIB1 / PRD1
- 根拠: Value 13「確かめたことだけが済んだとされる」・Value 5「速く届く」（MVV バージョン 11）。PRD1

### 決定 10: 読み直しの費用を減らすため、修正担当の会話を PR の状態ファイルに残し、同じラウンドの区分の打ち直しで続ける

- 質問: 修正担当の会話を、PR（ユニット）ごとに持つか、工程で 1 つにするか（要求仕様の「未決」の 3）と、「同じ工程」をどう見分けるか
- 選んだ案: 最後の修正担当の記録を、PR の状態ファイルの `fixer_session` に、そのラウンドの区分の名前と一緒に書く。記録は、会話の ID・終わり方・結果を取り込めたか（`taken`。修正担当の結果ファイルを cross-review が読み込めたか）・自動の要約の有無・文脈と窓・増分の最大・最初に選んだ値である。会話は PR ごとに持つ。次の起動の扱いは次のとおり
  - 同じ区分: 今の判断（`resume_decide.choose`）に記録を渡して、続けるかを決める
  - 区分が違う: 理由「別の工程」で新しい会話にする
  - 記録が無い: 理由は「その工程で初めて」になる
  - 区分が空: 状態ファイルの会話を続けず、`fixer_session` も書かない。理由は「その工程で初めて」になる。1 つの起動の中のラウンドの間は、今のとおり会話を続ける

  ラウンドの区分の値の出所と、変わる条件は次のとおりである（#5042 で入った仕組みで、この設計は変えない）
  - 書く者: 工程の進行（`progress/plan_runs.py` の `pool_values` と、単位の経路の `progress/units_invoke.py`）が、既定のレビューの起動の後ろに `--round-pool <工程の id>.g<世代>.r<戻し回数>` を足す。名前は `plan_runs.pool_name` が作る。cross-review は `settings.round_pool` で受ける
  - 変わる操作: 工程が入り直すとき（変更要求・開き直し・読み手役の戻し）。世代か戻し回数が増える。打ち直し（`ndf progress retry`）と中断からの再開では変わらない
  - 空になる起動: 工程から組まない起動（手で打った `ndf cross-review run`）と、設定（`workflow.launch.review`）で差し替えた起動のうち `--round-pool` を書かないもの。空の区分どうしを「同じ区分」とすると、別の工程の会話を持ち込み I4 が成り立たないので、上のとおり続けない
- 理由: ラウンドの区分の名前は、工程の進行が工程を入り直すたびに変わり、打ち直し（`ndf progress retry`）では変わらないので、「同じ工程」をそのまま表す。状態ファイルは PR ごとにあり、同じ PR の起動は状態ファイルのロックで重ならないので、並列に動く別の PR が同じ会話を使わない
- 採らなかった案: 工程で 1 つの会話にする（並列に動くユニットの PR が同時に同じ会話を続けることになり、受け入れ条件 18 と食い違う）
- 採らなかった案: 今のまま同じ `run` の中だけで続ける（打ち直しと再開のたびに設計文書とコードを読み直す費用が残る）
- 代償: 会話の ID を状態ファイルに書く。会話の中身は今と同じく claude の設定の保存先にあり、状態ファイルには ID だけが残る
- 代償: 区分を渡さない起動（設定で起動を差し替えたプロジェクトなど）は、打ち直しでも会話を続けない。続けたいプロジェクトは、設定の起動に `--round-pool` を書く。設定の説明（`docs/contracts/ndf-settings.md`）に書く
- 根拠: Value 2「安く使える」・Value 3（MVV バージョン 11）。PRD2

### 決定 11: worker へも同じ範囲を効かせるため、作業の名前 `review-fix` を足し、`ndf cross-review brief` の出力を入力にする

- 質問: conductor がレビューの指摘の直しを worker に頼むとき、修正担当と同じ入力と範囲の決まりをどう渡すか
- 選んだ案: worker の作業の表（`contracts/worker/kinds.json`）に `review-fix`（作業種別「修正」）を足す。入力 `brief` には、`ndf cross-review brief` が書いたファイルのパスを受ける。作業の規則（`core/worker.py` の `KIND_RULES`）は「入力 `brief` のファイルを読み、その範囲の決まりに従う」の 1 行だけを持つ。手順書（`agent-layers.md` と `cross-review` の SKILL.md）に、指摘の直しを頼む前に `brief` を打つことを書く
- 理由: 範囲の決まりの文を worker の規則に写さず、決定 1 の部品の出力をそのまま渡せる
- 採らなかった案: conductor が依頼の文に範囲を手で書く（書き忘れると PR #5247 と同じく範囲が渡らない）
- 代償: conductor の手順に、`brief` を打つ 1 手が増える
- 根拠: Value 3「同じ手順は毎回同じ結果になる」（MVV バージョン 11）

## 影響と危険

- **働く範囲**: 利用先のリポジトリでも働く。cross-review を使うすべての工程（設計・ドキュメントレビュー・実装の単位・コードレビュー）と、conductor が頼む worker
- **プロジェクトごとに違うもの**: 脅威の範囲は設定（`.ndf/review.json` の `threat_scope`）で受ける。静的解析のコマンドは既存の設定（`.ndf/project.json` の `test.suites` の `kind: lint`）を読む。PR の範囲と課題の番号は引数（`--scope-file`・`--issue`）で受ける
- **当たるモード**: `standard`・`legacy-refactor`・`light`・`documentation` で cross-review を通すもの。`operation` は cross-review を通さない
- **壊れうる箇所（時間と回数）**: 修正が入った 1 ラウンドの最大の回数と時間は、次の表のとおり変わる。テストと静的解析の直しも同じ修正担当の起動なので、1 回の上限は 3600 秒になる。そのため、cross-review の全体の時間が延びることがある

| 修正が入った 1 ラウンドの最大 | これまで | この設計の後 |
| --- | --- | --- |
| 修正担当（claude）の起動 | 3 回（修正 1 ＋ テストの直し 2） | 3 回（修正 1 ＋ テストと静的解析の直しを合わせて 2） |
| 修正担当の 1 回の上限 | 1200 秒 | 3600 秒 |
| 修正担当の時間の合計の上限 | 3600 秒 | 10800 秒 |
| 関連するテストの実行 | 3 回 | 3 回 |
| 静的解析の suite の実行 | 0 回 | 3 回 |
- **壊れうる箇所（マージ先の違反）**: マージ先で既に落ちている静的解析の suite があると、修正担当がその違反を直そうとし、直しきれなければ `lint_failed` で止まる。conductor は結果の `outputs.lint` で落ちた suite を見て、マージ先を直すか、その suite を `test.lint_ci_only_suites` に入れる
- **同じファイルを触る別の変更（#5204）**: #5204（承認済み・未実装）が次のファイルを触る。`fixer.py`・`journal.py`・`finish_decide.py`・`report_decide.py`・`mvv_decide.py`・`review-criteria.json`・`progress/gate/asking.py`・cross-review の手順書。どちらも `main` から実装する。後でマージする側が先にマージされた側を取り込み、`design_gap` を #5204 の「決めた区分」に並べる。見送りの区分の値どうしは重ならない
- **同じファイルを触る別の変更（#5271）**: 並列開発計画では、この課題の後に重要度の決め方の見直し（#5271）が来る。#5271 は `review-criteria.json`・`journal.py`・`criteria_decide.py` を触る。順序は計画が決めている

### 代表のリポジトリでの振る舞い

| 代表のリポジトリ | 設定の要点 | 直した後に起きること | この種類で扱えなくなること |
| --- | --- | --- | --- |
| Web サービス | テストと静的解析の suite と CI を持ち、実装の単位のレビューを流す | 修正担当が設計文書と範囲を受け取り、ラウンドごとに静的解析の suite が実行される。設計の不足は結果に載り、conductor が起票する | 無し |
| モバイルアプリ | 手元で実行できない検査を CI に任せる | 手元で実行できない suite を `test.lint_ci_only_suites` に入れれば、ラウンドの静的解析から外れる。ほかは Web サービスと同じ | 無し |
| 業務文書だけ | 設計・文書のレビューだけを流し、静的解析の suite を持たない | 静的解析の記録は `none` で止まらない。設計の PR では今のとおり設計書と要求仕様書を直す | 無し |

### このリポジトリだけの事情

| 値 | 置く所 | 持つ Issue |
| --- | --- | --- |
| 脅威の範囲（うっかりの利用者と権限の無い人だけ） | `.ndf/review.json` の `threat_scope` | https://github.com/devbasex/ai-plugins/issues/2773 |

## 用語

| 用語 | 意味 | 用語集への反映 |
| --- | --- | --- |
| 設計の不足 | cross-review の修正担当が、承認済みの設計どおりでは直せない指摘をコードを変えずに返すときの見送りの区分（`design_gap`）。当たる設計の決定と足りない点を添える。レビューを止めず、conductor が起票して設計をやり直す | 追加 |
| 脅威の範囲 | プロジェクトがレビューで防ぐと決めた相手の範囲。`.ndf/review.json` の `threat_scope` に書き、相手役と修正担当へ渡す | 追加 |
| PR の範囲 | cross-review を起動する者が `--scope-file` で渡す、その PR が担当する変更の範囲の文。相手役と修正担当へ渡す | 追加 |
| 修正の入力 | 修正担当と、指摘の直しを頼まれた worker へ渡す、設計文書のパス・PR の範囲・脅威の範囲・直してよい範囲の一式。`ndf cross-review brief` が書く | 追加 |
| ラウンドの静的解析 | cross-review がラウンドの修正の後に、設定の静的解析の suite を実行し、違反を同じラウンドで修正担当に直させること | 追加 |

## テスト設計

| 受け入れ条件・不変条件 | どの振る舞いで縛るか | どう壊したら落ちるべきか |
| --- | --- | --- |
| 1 | `--issue` の番号の要求仕様書・設計書・詳細設計書が作業場所にあるとき、修正担当への指示にそれぞれのパスが入る | 詳細設計書を拾わないように壊すと落ちる |
| 2 | 設計文書が無いときの指示が、`--issue` を渡さない指示と同じになる（設計文書のパスの見出しだけが無く、直してよい範囲の文は入る） | 見つからないときに空の見出しを出すように壊すと落ちる |
| 3 | `--scope-file` の中身が、相手役と修正担当の両方の指示に入る。ユニットの PR では単位の範囲と並んで入る | 片方の指示にだけ入れるように壊すと落ちる |
| 4 | `threat_scope` を書いた設定で、相手役と修正担当の両方の指示に入り、書かない設定では入らない | PR の HEAD の設定から読むように壊すと落ちる |
| 5・22 | 実装の PR の指示に直してよい範囲と直してはいけない範囲、基準 2 と「必ず人の承認が要る操作」の指摘を `design_gap` にしない例外が入る。設計の PR の指示には設計書を直してよい文が入って `design_gap` の選択肢が無い | 設計の PR にも実装の PR の文を渡すように壊すと落ちる。例外の文を落とすと落ちる |
| 6 | 相手役の指示に、範囲と設計の外の指摘を重くしない文と、基準 2 は範囲によらず挙げる文が入る | 基準 2 の例外を落とすと落ちる |
| 7 | 結果ファイルの `design_gap` と 2 つの根拠の欄がジャーナルの行に残る。欄が空なら理由の無い見送りの欠けになる | 欄が空でも決めた見送りにするように壊すと落ちる |
| 8・I2 | critical の指摘を `design_gap` で見送ったラウンドが、欠け 0 件で収束・責了になり、MVV の記録の保留にも数えない。`protect` を持つ指摘と、「必ず人の承認が要る操作」の番号を `mvv` に持つ指摘を `design_gap` で返すと、`needs_user` の保留になり `outputs.design_gaps` に載らない | `_SETTLED_DEFERS` から外すと落ちる。例外の置き換えを外すと落ちる |
| 9 | 結果 JSON の `outputs.design_gaps` に指摘・決定・足りない点・PR・head が載り、無ければ空の配列が載る | 前の回の値を残すように壊すと落ちる |
| 10・19 | 手順書と worker の作業 `review-fix` の定義を読んで確かめる（手動確認・マージ前） | — |
| 11 | リリース承認ゲートの承認資料に、ラベル `design-gap` の開いた Issue の欄が出る。読めないときは読めなかったことが出る | 閉じた Issue も並べるように壊すと落ちる |
| 12 | 修正担当の起動の上限が `monitor.phase.fix` の値になる | `monitor.phase.review` に戻すと落ちる |
| 13 | 修正の後のラウンドの記録に `lint` が残り、suite が無ければ `none`、手元で実行しない PR では `untrusted` になる。修正が無いラウンドとテストが落ちたまま終わったラウンドには `lint` が無い | 修正が無いラウンドでも実行するように壊すと落ちる |
| 14 | 静的解析が落ちると、落ちた suite と出力の末尾が修正担当へ渡り、同じラウンドで直させた後、関連するテストから実行し直す。テストと静的解析の直しの回数は合わせて `cross-review.test-fix-attempts` まで | 出力を渡さないように壊すと落ちる。静的解析の直しの後にテストを飛ばすと落ちる。回数を別に数えると落ちる |
| 15・I3 | 試す回数を使い切って違反が残ると、終わり方が `lint_failed` になり、収束・責了にならない。止める suite を最後まで実行できないと `not_run` で停止する | 違反が残っても責了にするように壊すと落ちる。`not_run` で収束するように壊すと落ちる |
| 16 | 同じラウンドの区分で打ち直すと、修正担当の起動が前の会話の ID で `--resume` になり、過程の行が「会話を続けた」になる | 状態ファイルへ書かないように壊すと落ちる |
| 17 | 前の修正担当が DONE で終わらない・結果をマージできない・自動の要約が起きた・窓に収まらないとき、打ち直しでも新しい会話になる | 打ち直しのときだけ条件を飛ばすように壊すと落ちる |
| 18・I4 | 別の PR の状態ファイルの会話を続けない。区分が違えば「別の工程」で新しい会話になる。区分が空の起動は状態ファイルの会話を続けない | 区分を比べないように壊すと落ちる。空の区分どうしを同じとみなすと落ちる |
| 20 | `test.ci.only: true` の設定でも、ラウンドの中で関連するテストを実行する（今のテストを残す） | 静的解析の追加でテストの実行を飛ばすと落ちる |
| 21 | 文書を変える PR で、文書の書き方の基準が修正担当への指示に入る（今のテストを残す） | `fix_brief` の行で文書の基準を置き換えると落ちる |
| I1 | `ndf cross-review brief` の出力と、同じ入力の修正担当への指示の修正の入力の部分が一致し、設計文書の本文を含まない | 片方の組み立てに行を足すと落ちる |

## 設計の結果

| 課題 | 扱い | 統合先 | 触るファイル |
| --- | --- | --- | --- |
| #5304 | 実装する | — | `plugins/ndf/src/ndf/domains/crossreview/fix_brief.py`（新設）、`plugins/ndf/src/ndf/domains/crossreview/round_lint.py`（新設）、`plugins/ndf/src/ndf/domains/crossreview/fixer.py`、`plugins/ndf/src/ndf/domains/crossreview/reviewing.py`、`plugins/ndf/src/ndf/domains/crossreview/criteria_decide.py`、`plugins/ndf/src/ndf/domains/crossreview/cli.py`、`plugins/ndf/src/ndf/domains/crossreview/cli_args.py`、`plugins/ndf/src/ndf/domains/crossreview/settings.py`、`plugins/ndf/src/ndf/domains/crossreview/drive.py`、`plugins/ndf/src/ndf/domains/crossreview/drive_tests.py`、`plugins/ndf/src/ndf/domains/crossreview/round_tests.py`、`plugins/ndf/src/ndf/domains/crossreview/journal.py`、`plugins/ndf/src/ndf/domains/crossreview/finish_decide.py`、`plugins/ndf/src/ndf/domains/crossreview/report_decide.py`、`plugins/ndf/src/ndf/domains/crossreview/store.py`、`plugins/ndf/src/ndf/domains/crossreview/resume_decide.py`、`plugins/ndf/src/ndf/domains/records/mvv_decide.py`、`plugins/ndf/src/ndf/core/route/launch_scripts.py`、`plugins/ndf/src/ndf/progress/units_invoke.py`、`plugins/ndf/src/ndf/progress/invoke.py`、`plugins/ndf/src/ndf/progress/gate/asking.py`、`plugins/ndf/src/ndf/adapters/github.py`、`plugins/ndf/src/ndf/core/worker.py`、`plugins/ndf/contracts/data/review-criteria.json`、`plugins/ndf/contracts/limits/monitor.phase.fix.json`、`plugins/ndf/contracts/limits/cross-review.test-fix-attempts.json`、`plugins/ndf/contracts/worker/kinds.json`、`plugins/ndf/contracts/schemas/ndf-settings/review.schema.json`、`plugins/ndf/contracts/schemas/io/cross-review.args.schema.json`、`plugins/ndf/contracts/schemas/io/cross-review.result.schema.json`、`plugins/ndf/docs/contracts/commands.md`、`plugins/ndf/docs/contracts/ndf-settings.md`、`plugins/ndf/skills/cross-review/SKILL.md`、`plugins/ndf/skills/cross-review/docs/02-fix-and-rotation.md`、`plugins/ndf/skills/cross-review/docs/03-rounds-and-tests.md`、`plugins/ndf/skills/development-workflow/references/parallel.md`、`plugins/ndf/skills/development-workflow/references/agent-layers.md`、`docs/specifications/cross-review-fixer-sessions.md`、`.ndf/review.json`、`docs/glossary/glossary.json`、`docs/glossary.md`、`docs/glossary/ndf-cross-review.md`、`plugins/ndf/tests/domains/crossreview/test_crossreview_fix_brief.py`（新設）、`plugins/ndf/tests/domains/crossreview/test_crossreview_round_lint.py`（新設）、`plugins/ndf/tests/domains/crossreview/test_crossreview_fixer_sessions.py`、`plugins/ndf/tests/domains/crossreview/test_crossreview_finish.py`、`plugins/ndf/tests/domains/crossreview/test_crossreview_journal.py`、`plugins/ndf/tests/domains/crossreview/test_crossreview_criteria.py`、`plugins/ndf/tests/domains/crossreview/test_crossreview_outputs.py`、`plugins/ndf/tests/domains/crossreview/test_crossreview_round_tests.py`、`plugins/ndf/tests/progress/gate/test_gate_sections.py`、`plugins/ndf/tests/core/test_worker_launch.py` |

## 未確認のまま残ること

| 項目 | 内容 |
| --- | --- |
| ラウンドの静的解析の時間 | このリポジトリの静的解析の suite を 1 回実行する時間は測っていない。リリースの後、`rounds[].lint` の記録のある cross-review のラウンドの所要時間を、記録の無い前のラウンドと比べて見る |
| 上限 3600 秒で打ち切りが無くなるか | 1200 秒で打ち切られた修正（#4183 の報告の PR 4 本）が 3600 秒に収まるかは測っていない。リリースの後、修正担当が上限で止まった回数を cross-review の記録で数える |
| 設計の外の変更が減るか | 修正担当が指示の範囲に従うかは、AI の判断でテストでは確かめない（要求仕様の「前提とする取り決め」）。最初に設計の不足を起票したスプリントで、conductor が戻した設計の外の変更の件数を、#4182 の 21 本中 8 本と比べる（要求仕様の検証手段） |

## 外部の調査

| 種類 | 調べるか | 理由 |
| --- | --- | --- |
| 標準・仕様 | 調べる | 承認済みの設計の決定を後から変える手順に、決定の記録（ADR）の運用の標準がある |
| 主要な製品 | 調べる | AI がレビューの指摘を直す製品が、静的解析と会話の続け方をどう扱っているかを比べる |
| ライブラリとサービス | 調べる | 静的解析を実行する部品を新しく作るか、既にある部品を使うかを決める |

### 標準・仕様

| # | 標準・仕様 | 何を定めているか | 設計への反映 | 出典 |
| --- | --- | --- | --- | --- |
| STD1 | AWS Prescriptive Guidance の ADR の進め方 | 受け入れた決定の記録は変えず、新しい情報で別の選択が必要になったときは新しい記録を作り、古い記録を置き換えたものとする | 修正担当は承認済みの設計書を書き換えず、設計の不足として返し、設計のやり直しと設計承認ゲートで新しい決定にする（決定 5・6） | https://docs.aws.amazon.com/prescriptive-guidance/latest/architectural-decision-records/adr-process.html （2026-12-06） |

### 主要な製品

| # | 製品 | どう解いているか | 設計への反映 | 出典 |
| --- | --- | --- | --- | --- |
| PRD1 | GitHub Copilot coding agent | 作業の環境で、リポジトリにあるテストと静的解析を実行してから PR を更新する。PR のコメントでの変更の依頼は、書き込みの権限を持つ人のものだけに応じる | ラウンドの修正の後に、リポジトリの設定の静的解析を実行する（決定 9）。書き込みの権限の無い作者の PR では手元で実行しない | https://docs.github.com/en/copilot/concepts/agents/coding-agent/about-coding-agent （2026-12-06） |
| PRD2 | Claude Code のヘッドレス実行 | `claude -p` の会話は、会話の ID を残せば後の起動で `--resume <ID>` によって続けられる | 会話の ID を状態ファイルに残し、別の起動で続ける（決定 10） | https://code.claude.com/docs/en/headless （2026-12-06） |

### ライブラリとサービス

| # | 候補 | バージョン | ライセンス | 最後のリリースの日付 | 終了のアナウンス | 要件を満たすか | 出典 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| LIB1 | NDF の push の前の静的解析の部品（`core/route/lint.py` の `run_lint_suites` と `testing/scoped.py` の `lint_suites`。#5007） | NDF 11.3.1 の後の `main` | リポジトリと同じ | 2026-12-06（76ecf1863） | 無し | 満たす。設定の suite の選び方・上限・環境変数の絞り込み・認証情報を伏せる処理を持つ | `plugins/ndf/src/ndf/core/route/lint.py`（2026-12-06） |

### 確かめられなかったこと

| 対象 | 試した手段 | 結果と理由 |
| --- | --- | --- |
| Claude Code の `--session-id` の公式の記述 | 検索の語「Claude Code headless --resume --session-id continue conversation documentation」 | 公式の文書で `--resume` は確かめたが、`--session-id` の記述は見つからなかった。NDF は #4013 から `--session-id` で会話を始めており、この設計はその起動の形を変えない |
| 承認済みの設計から外れる変更を扱う標準の手順 | 検索の語「Architecture Decision Record scope change "superseded" design deviation process」 | 置き換え（superseded）の手順は見つかったが、実装の途中で設計から外れる変更を扱う標準の手順は見つからなかった |

調べた量: 候補 4 件・取得の試み 3 回。
