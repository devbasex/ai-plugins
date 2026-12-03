# #5120: cross-review のラウンドの上限を、実績から決めた既定とプロジェクトの設定で決める（実装計画）

受け入れ条件のハッシュ値: #5120=53712b82df02

## 関連リンク
- 要求仕様: [issue-5120-requirements.md](./issue-5120-requirements.md)（元の課題は https://github.com/devbasex/ai-plugins/issues/5120 ）。受け入れ条件は番号で指す
- 設計書: [issue-5120-design.md](./issue-5120-design.md)
- 詳細設計書: [issue-5120-design-detail.md](./issue-5120-design-detail.md)
- 実績の集計: [issue-5120-design-evidence.md](./issue-5120-design-evidence.md)
- モード: `standard`（公開インタフェース（`.ndf/review.json` の `limits` のキー）が変わる機能追加。設計書と詳細設計書があるため、実装計画も省かない）

## 修正対象

詳細設計書の「地図」と、設計書の「設計の結果」の触るファイルから引き写した。関数の仕様は詳細設計書の該当する節にある。

| ファイル | 変える中身 |
| --- | --- |
| `plugins/ndf/src/ndf/domains/crossreview/criteria_decide.py` | `ProjectLimits` の `rounds` を `design_rounds`・`code_rounds`・`extension_rounds` に置き換え、`project_limits_of` で検証する。定数 `ROUND_KEYS` を新設する |
| `plugins/ndf/src/ndf/domains/crossreview/settings.py` | `_with_defaults` が 3 つの値にも既定を入れる。`RunConfig` に `extension_rounds` を足し、定数 `EXTENSION_ROUNDS` を `drive.py` から移す |
| `plugins/ndf/src/ndf/domains/crossreview/cli.py` | `_run_config` が `--max-rounds` か設定の値を `max_rounds` に、設定の値を `extension_rounds` に入れる。`_ready` と `_state_session` は、11.0.54 までの状態の移行へ、設定も新規のレビューの既定も含まない移行用の上限（`settings.legacy_max_rounds`）を渡す |
| `plugins/ndf/contracts/limits/cross-review.legacy-max-rounds.design.json`、`cross-review.legacy-max-rounds.json`（新設） | 移行用の旧い上限（設計 PR 3・ほか 4）。Task 5 で新規のレビューの既定を上げても変えない（設計書の「設定を変えて再開するとき」の 3 行目） |
| `plugins/ndf/src/ndf/domains/crossreview/drive.py` | `_plan` が予備延長枠の基本の大きさを `cfg.extension_rounds` から取る。`_rounds_from` が始めに延長枠切れを判定する。`EXTENSION_ROUNDS` を消す |
| `plugins/ndf/src/ndf/domains/crossreview/rounds_decide.py` | `reserve_short` を新設し、`no_reserve_detail` に引数 `ignored` を足して停止の文に次の操作を載せる |
| `plugins/ndf/contracts/schemas/ndf-settings/review.schema.json`、`plugins/ndf/contracts/data/ndf-settings-renames.json` | `limits` のキーを置き換え、`limits.rounds` を消す移行の行を足す |
| `plugins/ndf/contracts/limits/cross-review.max-rounds.design.json`、`cross-review.max-rounds.json`、`cross-review.extension-rounds.json` | 数を、設計 PR の通常 3 から 5、ほかの通常 4 から 10、延長 2 から 15 に変える（設計書の決定 1。Task 5）。説明に、集計で規則が値を決められず、多めの初期値を置いて集計で絞ることを書く。`cross-review.extension-rounds.json` の `read_by` は、読み手を変えるコードと同じタスクで直す。`settings` が読み始める Task 2 で `settings` を足し、`drive` が読まなくなる Task 3 で `drive` を外す |
| `experimental/ndf/cross_review_rounds.py`（新設） | 過去の状態ファイルからラウンド数の分布を数える集計スクリプト（`collect`・`percentile`・`main`） |
| `plugins/ndf/docs/contracts/ndf-settings.md` | スキーマから `ndf check --write-spec` で生成し直す（Task 2。手で書かない） |
| `plugins/ndf/src/ndf/progress/run_failed.py`、`plugins/ndf/src/ndf/progress/run.py`、`plugins/ndf/src/ndf/progress/recover.py`（新設）、`plugins/ndf/src/ndf/progress/command.py`、`plugins/ndf/src/ndf/progress/folding.py`、`plugins/ndf/src/ndf/contracts/result.py`、`plugins/ndf/src/ndf/domains/crossreview/finish_decide.py` | `_failed_report` が対象の停止の結果に `metrics.recovery`（続け方の選択肢）を載せる。`ndf progress recover` が回答を記録し、設定を書き換え、工程を動かす。`carry_cwd` が選択肢のコマンドにも `--cwd` を足す。延長枠切れの欠けの名前に要る値を入れ、未解決の指摘の欠けに重要度（`severity`）を載せ、`_well_formed_gaps` がその欄を落とさないようにする |
| `plugins/ndf/contracts/workflow/progress.json` | 事象の表に `recovery_answered`・`recovery_applying`・`recovery_applied` の行（書き手 `conductor`・対象 `row`・書ける状態 `failed`・状態を変えない）を足す。`store.append_events` は表に無い事象を断るため |
| `plugins/ndf/contracts/schemas/io/progress.result.schema.json`、`plugins/ndf/contracts/schemas/result.schema.json`、`plugins/ndf/contracts/schemas/io/progress.args.schema.json`（生成物）、`plugins/ndf/docs/contracts/commands.md`（生成物） | `progress` の結果の `metrics` に `recovery` の形を定義する（今は `metrics` の知らない欄を拒むため）。欠けの形に、省いてよい `severity` を足す。`recover` のサブコマンドを足した引数の定義から、引数のスキーマと `commands.md` を `ndf check --write-spec` で生成し直す（手で書かない） |
| `plugins/ndf/skills/cross-review/SKILL.md`、`plugins/ndf/skills/cross-review/docs/03-rounds-and-tests.md`、`plugins/ndf/skills/progress-tracking/SKILL.md`、`plugins/ndf/skills/development-workflow/references/approval-answer.md`、`docs/glossary/glossary.json`、`docs/glossary/ndf-cross-review.md` | 設定の 3 つのキーと、延長枠切れの停止で続ける操作を書く。`next` と `wait` の失敗を扱う 2 つの入口に、結果に `metrics.recovery` があれば利用者へ問う手順へ進む分岐を書く |
| `plugins/ndf/tests/domains/crossreview/test_crossreview_limits.py`、`test_crossreview_max_rounds.py`、`test_crossreview_rounds.py`、`plugins/ndf/tests/progress/test_incomplete_report.py`、`plugins/ndf/tests/route/test_templates.py`、`plugins/ndf/tests/core/plan/test_runner.py` | 設計書の「テスト設計」の表のとおりに縛る |

## タスク分解

機能単位で分ける。各タスクは、それだけでテストが通り、検証できる大きさにした。変更の種類は機能追加なので、最初に今の振る舞いを縛る退行テストを置く。

### Task 1: 秒と費用の上限と `--max-rounds` の今の振る舞いを退行テストで縛る
- **対象ファイル:** `plugins/ndf/tests/domains/crossreview/test_crossreview_limits.py`、`plugins/ndf/tests/domains/crossreview/test_crossreview_max_rounds.py`
- **変更内容:** 秒と費用だけを書いた設定で、`read_settings` が返す秒と費用の値が今と同じになることを縛る。`--max-rounds` を渡した起動で、`RunConfig.max_rounds` が引数の値になることを縛る。既定の値はテストにリテラルで書かず、`contracts/limits/` から読んだ値と比べる
- **満たす受け入れ条件:** 9、11
- **進め方:** 今の実装で通るテストを先に足し、以後のタスクで壊れないことを確かめる（退行テストなので失敗するテストからは始めない）

### Task 2: 設定の 3 つのキーを受けて検証し、書かれない値を既定で埋める
- **対象ファイル:** `criteria_decide.py`（`ProjectLimits`・`project_limits_of`・`ROUND_KEYS`）、`settings.py`（`_with_defaults`）、`review.schema.json`、`ndf-settings-renames.json`、`cross-review.extension-rounds.json`（`read_by`）、`plugins/ndf/docs/contracts/ndf-settings.md`（生成物）、`test_crossreview_limits.py`
- **変更内容:** `rounds` をやめて 3 つのキーを受け、1 以上の整数値だけを通す（`4.0` は `4` にする）。ラウンドの設定の誤りは `ReviewDeclInvalid` で止める。止める文に載せる内容は、次の 3 つの場合で分ける。どの場合も、書かれた値は文に載せない。(1) 新しい 3 つのラウンドのキーの値が不正（0・負・`4.5`・文字列・真偽値）なら、キーの名前と、1 以上の整数値が要ることを示す。`seconds`・`usd` の検証（正の数を受け、`4.5` も通す）と、`limits` がオブジェクトでないときの扱いは、これまでの規則のまま変えない。(2) 旧版のキー `rounds` があれば、廃止の理由と、`ndf settings migrate` で移す手順（差分を確かめてから `--apply` で適用する）を示す。(3) それ以外の知らないキーなら、許すキーの一覧だけを示し、書かれたキーの名前は示さない（キーの位置に誤って貼られた認証情報を結果に出さないため）。`_with_defaults` は 3 つの値にも `contracts/limits/` の既定を入れる。スキーマと改名表を同じ形にそろえる。スキーマを変えたら、`ndf check --write-spec` で設定の説明（`docs/contracts/ndf-settings.md`）を生成し直し、その差分を同じコミットに含める（`spec-docs` の検査は、スキーマから生成し直した中身との一致を見るため）。`_with_defaults` が延長ラウンドの既定を読み始めるので、`cross-review.extension-rounds.json` の `read_by` に `settings` を足す（この時点では `drive` もまだ読むので残す。`limit-readers` の検査は、宣言と実際の読み手の一致を見るため）
- **満たす受け入れ条件:** 7、8、11
- **進め方:** 失敗するテスト（3 つのキーの受け付け・不正な値で止まる・書かない値が既定になる）→ 通す最小実装 → 整理

### Task 3: レビューの起動で設定の通常ラウンドと延長ラウンドを使う
- **対象ファイル:** `settings.py`（`RunConfig`・`EXTENSION_ROUNDS`）、`cli.py`（`_run_config`・`_ready`）、`drive.py`（`_plan`・`EXTENSION_ROUNDS`）、`cross-review.extension-rounds.json`（`read_by`）、`settings.py`（`legacy_max_rounds`）、`cli.py`（`_state_session`）、`cross-review.legacy-max-rounds.design.json`・`cross-review.legacy-max-rounds.json`（新設）、`test_crossreview_max_rounds.py`、`test_crossreview_rounds.py`、`test_crossreview_store.py`
- **変更内容（移行の上限）:** 11.0.54 までの状態の移行で使う上限を、新規のレビューの既定から分ける。移行用の契約のファイル 2 つ（設計 PR 3・ほか 4）を置き、`settings.legacy_max_rounds` で読む。`_ready` は `--max-rounds` か `legacy_max_rounds(cfg.every_section)` を、`_state_session` は `legacy_max_rounds(False)` を移行へ渡す。Task 5 が既定を上げる前に入れるのは、上げた後では旧版で止まった判定待ちが移行で別の種類になるからである。旧い設計 PR の第 3 ラウンドの判定待ちを `run` と `report` の両方から移し、`default_max_rounds` を差し替えて上げても移した結果が変わらないことを `test_crossreview_store.py` で縛る（設計書の「テスト設計」の 11.0.54 までの状態の移行の行）
- **変更内容:** `_run_config` が、`--max-rounds` があれば引数を、無ければ設計 PR は `design_rounds`・ほかは `code_rounds` を `max_rounds` に入れる。`extension_rounds` は引数の有無によらず設定の値を入れる。`drive._plan` は契約の既定を直接読まず `cfg.extension_rounds` を使う。`drive` が延長ラウンドの既定を読まなくなるので、同じコミットで `cross-review.extension-rounds.json` の `read_by` から `drive` を外す。`_ready` は 11.0.54 までの状態の移行へ、設定を含まない上限を渡す。工程が組むレビューの起動（`launch_scripts.review_command`）が `--max-rounds` を含まないことを縛る。`.ndf` か `review.json` がシンボリックリンクなら既定になり警告が付くことも縛る
- **満たす受け入れ条件:** 3、4、5、6、9
- **進め方:** 失敗するテスト（設定の値が `max_rounds`・`extension_rounds`・`_plan` の予備延長枠に入る、移行の上限が設定にも新規のレビューの既定にも左右されない）→ 通す最小実装 → 整理

### Task 4: 延長枠切れで止まるとき、続けるための設定の値を示す
- **対象ファイル:** `rounds_decide.py`（`reserve_short`・`no_reserve_detail`）、`drive.py`（`_rounds_from`）、`finish_decide.py`（延長枠切れの欠け）、`test_crossreview_rounds.py`、`plugins/ndf/tests/progress/test_incomplete_report.py`、`plugins/ndf/tests/route/test_templates.py`、`plugins/ndf/tests/core/plan/test_runner.py`
- **変更内容:** `unreviewed_fix`（最後のラウンドに、相手役がまだ読んでいない修正のコミットが残っているか。重要度は見ない）と `reserve_short` を新設する。`reserve_short`・`first_extend`・`next_slot` の誤りの検知は、`unreviewed_fix` に critical の印（修正担当を起動する前に付く `critical_like`）の条件を加えた `fixed_critical` を使い、見送りだけのラウンドではテストの再開へ進める。`reserve_short` が真になるのは、判定待ちの再開でなく、区分の最後のラウンドについて `fixed_critical` が真で、それを読む延長ラウンドが残らないときである（詳細設計の `reserve_short`）。前の修正を読む延長ラウンドで、修正が無くテストだけが止まった記録は偽にし、テストの再開へ進める。`_rounds_from` の始め（テストの再開の前）でそれが真なら、`incomplete`・欠けの種類 `no_extension_round` で止め、状態の `rounds` を変えない。延長枠切れの欠け（`finish_decide.py`）の名前を `extension_rounds>=<要る値>` にし、区分の最後のラウンドが責了で終わっておらず、`rounds_decide.unreviewed_fix` が真なら、重要度にかかわらず種類 `unreviewed_fix`・名前 `last_round` の欠けを足す。この判定は `reserve_short` とは独立に行う。未レビューの修正が残っているかは、詳細設計の `unreviewed_fix` の仕様に従って判定する（設計書の「延長枠切れの欠けに載せる値」）。テストの修正の記録にも、修正担当の起動の前後で HEAD が進んだか（`advanced`）を残す。`no_reserve_detail` に `ignored` を足し、停止の文に、元の clone の `.ndf/review.json` で `limits.extension_rounds` を要る値以上にする操作と、続け方（工程から始めたレビューは `routes.retry` の後に、同じステートマシン ID を指定した `ndf progress next <machine_id>`、単独のレビューは同じ区分での再実行）と、リンクのときは実体にする操作を載せる。工程からの続け方には、工程の打ち直しがレビューのステップを通る場合に限ることを添える（設計書の「延長枠切れで止まったときの工程の経路」の最後）。判定待ちのラウンドを変えた上限で再開しても、保存した `kind` と `last` のままになることを縛る。`ndf progress next` の結果の組み立てと `design-pr-review` の `incomplete` の経路に、上限で終わった結果と延長枠切れの結果の例を足す。経路のテストは設計の検査への遷移を確かめ、`test_runner.py` では push まで終わったプランが `no_extension_round` の欠けを持つと、工程の最終結果が `incomplete` になる（設計承認ゲートへ進まない）ことを確かめる
- **満たす受け入れ条件:** 10
- **進め方:** 失敗するテスト（進行中に `extension_rounds` を下げた再開・修正の無い記録ではテストを再開する・停止の文の要る値・`progress next` が終了コード 2 にならない・プランの最終結果が `incomplete`）→ 通す最小実装 → 整理

### Task 5: 実績の集計スクリプトを置き、既定の値を初期値へ上げて決め方を契約の説明に書く
- **対象ファイル:** `experimental/ndf/cross_review_rounds.py`（新設）、`issues/issue-5120-design-evidence.md`、`plugins/ndf/contracts/limits/cross-review.max-rounds.design.json`、`cross-review.max-rounds.json`、`cross-review.extension-rounds.json`、`plugins/ndf/tests/domains/crossreview/test_crossreview_max_rounds.py`
- **変更内容:** `collect`・`percentile`・`main` を置く。[実績の集計](./issue-5120-design-evidence.md) の「集計の入力」の表は、PR と区分の組ごとに数え終えた行（日時を固定した当時の入力）で、スクリプトの入力の形（状態 JSON を置いたディレクトリ）ではない。固定表を読む入力の形は新設しない。確かめは次の 2 つで行う。(1) 当時の表の件数・90 パーセンタイル・据え置くか動かすかの判定は、固定表の行から設計書の決定 1 の規則で再計算する。(2) スクリプトには、固定表の各行と同じ組・通常ラウンド数・延長ラウンド数・`reviewed_sections` の有無・最後の判定になる作り物の状態 JSON を一時ディレクトリに置いて渡す。出力の設計側・実装側の件数、延長を使った組の数、90 パーセンタイル、3 つの値の判定が、(1) の再計算と一致することを照合する。集計文書の当時の表は書き換えない。ai-plugins と nd-factory の今の置き場を渡して得た結果は、計測時点と入力範囲（リポジトリ・置き場・件数）を付けて、集計文書の別の表に記録する（集計文書の「再現の手順」）。今の置き場の結果で件数が下限に届き、規則が初期値と違う値を出すなら、契約を書き換えず設計へ戻す（設計書の「未確認のまま残ること」）。契約の 3 つの `count` を、設計 PR の通常 5（`cross-review.max-rounds.design.json`）・ほかの通常 10（`cross-review.max-rounds.json`）・延長 15（`cross-review.extension-rounds.json`）に変える。契約の 3 つの説明（`summary`）に、集計で規則が値を決められず、利用者の決定で多めの初期値を置き、集計を取り直して絞ることを書く（`read_by` は Task 2・3 で直し終えている）。既定の数に依る既存のテストは、期待値を新しい値に合わせる。`test_crossreview_max_rounds.py` の `test_default_max_rounds_depends_on_the_purpose` は、`--max-rounds` を省いた行の期待値（設計 3・ほか 4）を文字列リテラルで持つ。この期待値を契約から読んだ値（設計 5・ほか 10）と比べる形に直す（設計書の「テスト設計」の 7 の行）。ほかに既定の数に依って落ちるテストが CI で出たら、同じく契約から読む形か、`RunConfig` に上限を明示する形に直す
- **満たす受け入れ条件:** 1、2
- **進め方:** 集計スクリプトにはテスト駆動を適用しない。単体テストを持たない実験版で（設計書の決定 5）、詳細設計書の「単体テストの観点」の表を作り物の状態データで手元で打って確かめる。既定の値の変更は、先に既存のテストの期待値を契約から読む形に直し、契約の数を変えても通ることを CI で確かめる

### Task 6: 手順書・設定の説明・用語集に 3 つのキーと停止の操作を書く
- **対象ファイル:** `plugins/ndf/skills/cross-review/SKILL.md`、`plugins/ndf/skills/cross-review/docs/03-rounds-and-tests.md`、`plugins/ndf/skills/progress-tracking/SKILL.md`、`plugins/ndf/skills/development-workflow/references/approval-answer.md`、`docs/glossary/glossary.json`、`docs/glossary/ndf-cross-review.md`
- **変更内容:** 手順書に、設定の 3 つのキーと既定・`--max-rounds` の優先・延長枠切れで続ける操作を書く。conductor が停止を受ける 2 つの入口に、結果に `metrics.recovery` があれば `routes` を自分で選ばずに利用者へ問う手順へ進む分岐を書く。`ndf progress next` の失敗は `progress-tracking` の SKILL.md、`ndf progress wait` の失敗は `development-workflow` の `references/approval-answer.md` が扱う。結果に `pending` があれば質問を出さずにそのコマンドを打ち、`ask_source` が空なら問わずに報告して待つ。問う手順（区分・質問の前の読み手役の記録・並列開発のレーンでの回答の受け取りと `recover` の `--by`・`--via`・`--answer-id`・材料・回答が無いときの扱い）は `progress-tracking` の SKILL.md に書き、設計書の「止まった後に利用者へ問う手順」のとおりにする。選択肢と条件は結果の `metrics.recovery` から読み、手順書に写さない。設定の説明（`docs/contracts/ndf-settings.md`）はスキーマから生成する文書なので、ここでは触らない（Task 2 で生成し直す）。用語集の「通常ラウンド」「予備延長枠」の定義の既定の値を「5・10」と「15」に直し、設定で変えられることを書き足す（設計書の「用語」）。手順書の既定の値も同じ値で書き、これまでの上限に戻す設定（`design_rounds: 3`・`code_rounds: 4`・`extension_rounds: 2`）を例として載せる
- **満たす受け入れ条件:** 12（手順書の側。選択肢と条件は Task 7 が縛る）。ほかは無し（振る舞いは Task 2〜4 が縛る）
- **進め方:** テスト駆動を適用しない。文書だけの変更で、`.md` の文言を照らすテストは書かない方針のため。書いたコマンドは打って確かめる

### Task 7: 延長枠切れで止まった工程の結果に続け方の選択肢を載せ、回答を受けるコマンドを足す
- **対象ファイル:** `plugins/ndf/src/ndf/progress/run_failed.py`（`recovery_target`・`recovery_of`・`Restart`・`recovery_reason`・`_well_formed_gaps`）、`plugins/ndf/src/ndf/progress/run.py`（`_failed_report`）、`plugins/ndf/src/ndf/progress/recover.py`（新設）、`plugins/ndf/src/ndf/progress/command.py`（`recover` のサブコマンド）、`plugins/ndf/src/ndf/progress/folding.py`（事象 `recovery_answered`・`recovery_applying`・`recovery_applied` の読み方）、`plugins/ndf/contracts/workflow/progress.json`（同じ 3 つの事象の書き手・対象・書ける状態）、`plugins/ndf/src/ndf/contracts/result.py`（`carry_cwd`）、`plugins/ndf/src/ndf/domains/crossreview/finish_decide.py`（未解決の指摘の欠けの `severity`）、`plugins/ndf/contracts/schemas/io/progress.result.schema.json`（`metrics.recovery` の形）、`plugins/ndf/contracts/schemas/result.schema.json`（欠けの `severity`）、`plugins/ndf/contracts/schemas/io/progress.args.schema.json`・`plugins/ndf/docs/contracts/commands.md`（生成物）、`plugins/ndf/tests/progress/test_incomplete_report.py`、`plugins/ndf/tests/progress/test_recover.py`
- **変更内容:** 詳細設計書の「止まった工程の続け方」のとおりにする。対象はテンプレートと欠けの組（`design-pr-review` の `no_extension_round`）だけで、プランの記録などを読む前に `recovery_target` で決める。A は、前の回の記録から打ち直しがレビューを通ると確かめられ、元の clone の設定に書け、工程が既定のレビューの起動を使ったときだけ載せる。A を載せない停止では選択肢を空にし、問わない。`ndf progress recover` が、回答の検証・記録・設定の書き換え・工程の操作を段ごとに行い、3 つの事象を事象の規約の表に定義し、実物の `store.append_events` を通るテストで追記を確かめる。中断しても記録から残りの段だけを続ける。同じ回答の再送（`--value` を省いた再送を含む）には成功の結果を返し、記録と違う回答は断る。中断をまたいだ書き換えは、この操作が書いたと確定できないので確定済みとは記録せず、設定が目的の状態にあれば `confirmed` を偽で記録し、足りなければ読み直した値から新たに置き換える。設定の書き換えは、ロックと置き換え前の読み直しで並列のレーンと手での編集から守る。`--cwd` を選択肢のコマンドにも引き継ぐ。`metrics.recovery` の形を `progress.result.schema.json` に定義し、結果を形の検証に通す。`recover` を足した引数の定義から、`ndf check --write-spec` で引数のスキーマと `commands.md` を生成し直し、その差分を同じコミットに含める（`spec-docs` の検査は、生成し直した中身との一致を見るため）
- **満たす受け入れ条件:** 12（設計書の「この設計で実装する範囲」。保留した範囲は含まない）
- **進め方:** 失敗するテスト（設計書の「テスト設計」の 12 の行の (a)〜(e)）→ 通す最小実装 → 整理。失敗の事象とプランの保存先の記録はメモリ上か一時ディレクトリで組み、子のプロセスを起動しない。選択肢のコマンドは `ndf progress` の実物の引数解析器で解析して確かめる

## レビューの単位

| 単位 | 含むタスク | 満たす受け入れ条件 | 見込みの差分の行数 | 実行順 | 先に要る単位 | マージの順 | 実際の行数 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 設定のキーと既定 | Task 1・2 | 5120:7・5120:8・5120:9・5120:11 | 330 | 1 | 無し | 1 |  |
| 起動と延長の計画 | Task 3 | 5120:3・5120:4・5120:5・5120:6・5120:9 | 260 | 2 | 設定のキーと既定（RunConfig へ入れる値を、検証して既定で埋めた設定の 3 つのキーから取る） | 2 |  |
| 延長枠切れの停止 | Task 4 | 5120:10 | 350 | 3 | 起動と延長の計画（停止の判定が cfg.extension_rounds を使い、drive.py と test_crossreview_rounds.py を同じく触る） | 3 |  |
| 止まった工程の続け方 | Task 7 | 5120:12 | 390 | 4 | 延長枠切れの停止（no_extension_round の欠けを返す停止の上に選択肢を組み、test_incomplete_report.py を同じく触る） | 4 |  |
| 集計と文書 | Task 5・6 | 5120:1・5120:2・5120:12 | 420 | 5 | 起動と延長の計画（同じ契約のファイルを触る。説明は、延長ラウンドの既定の読み手を settings へ移し終えた形に書き足す）、延長枠切れの停止（手順書が案内する停止の文と続ける操作がそろってから書く）、止まった工程の続け方（手順書は結果の metrics.recovery を読む手順を書くので、その形がそろってから書く） | 5 |  |

## 並列と直列

| 実行順 | この実行順の単位 | 並列に流れる単位（依存が無く、触るファイルが重ならない） | 直列に残す依存と理由 |
| --- | --- | --- | --- |
| 1 | 設定のキーと既定 | 設定のキーと既定: 無し | 無し |
| 2 | 起動と延長の計画 | 起動と延長の計画: 無し | 設定のキーと既定 → 起動と延長の計画: RunConfig へ入れる値を、検証して既定で埋めた設定の 3 つのキーから取る |
| 3 | 延長枠切れの停止 | 延長枠切れの停止: 無し | 起動と延長の計画 → 延長枠切れの停止: 停止の判定が cfg.extension_rounds を使い、drive.py と test_crossreview_rounds.py を同じく触る |
| 4 | 止まった工程の続け方 | 止まった工程の続け方: 無し | 延長枠切れの停止 → 止まった工程の続け方: no_extension_round の欠けを返す停止の上に選択肢を組み、test_incomplete_report.py を同じく触る |
| 5 | 集計と文書 | 集計と文書: 無し | 起動と延長の計画 → 集計と文書: 同じ契約のファイルを触る。説明は、延長ラウンドの既定の読み手を settings へ移し終えた形に書き足す<br>延長枠切れの停止 → 集計と文書: 手順書が案内する停止の文と続ける操作がそろってから書く<br>止まった工程の続け方 → 集計と文書: 手順書は結果の metrics.recovery を読む手順を書くので、その形がそろってから書く |

## リファクタリングの時機

| 時機 | 対象 | 理由 |
| --- | --- | --- |
| 実装の前（プレリファクタリング） | しない | 触るファイルの行数は `cli.py` 939・`drive.py` 984・`criteria_decide.py` 434・`rounds_decide.py` 289・`settings.py` 183 で、どれも中身の数か所を変えるだけである。同じファイルを触るタスクは `drive.py` と `settings.py` の各 2 タスク（7 タスク中）にとどまる。覆うテストは `test_crossreview_limits.py` 22・`test_crossreview_max_rounds.py` 17・`test_crossreview_rounds.py` 39 で、積む前に整える理由が無い |
| 実装の中 | 各タスクで行う | `tdd-cycle` のリファクタリングのステップ |
| スプリントの終わり（cross-refactoring） | `drive.py` の `_plan` と `_rounds_from` | 2 つの単位（起動と延長の計画・延長枠切れの停止）が同じファイルの予備延長枠の扱いを触る。延長枠の大きさの計算が 2 か所に分かれていないかを見る |

## リスクと対処

| リスク | 対処 |
| --- | --- |
| `limits.rounds` を書いたプロジェクトがレビューの前に止まる | 改名表の行で `ndf settings migrate` が消せるようにし、止まる文に廃止の理由と、差分を確かめてから適用する移行の手順を載せる（Task 2） |
| 集計を打ち直すと、件数が下限に届き、規則が初期値と違う値を出す | 契約を書き換えず、新しい集計と値を設計書へ戻して設計承認を取り直す（Task 5）。2026-12-03 に起き、利用者の回答で初期値（5・10・15）を採ると決まった（設計書の「未確認のまま残ること」）。Task 5 の契約の書き換えと Task 6 を、初期値で進める |
| 既定の値を上げるので、設定を書いていないプロジェクトでレビューの回数と費用が増える | 設計書の決定 1 の代償と「影響と危険」に増分を書く。これまでの上限に戻す設定（`design_rounds: 3`・`code_rounds: 4`・`extension_rounds: 2`）を手順書に書く（Task 6）。集計を取り直して絞る（Task 5 のスクリプト） |
| 既定の数に依る既存のテストが、値を上げると落ちる | 期待値を契約から読む形に直す（Task 5） |
| 単位をまたいで `drive.py` と `test_crossreview_rounds.py` が衝突する | 単位の依存で直列にする（「並列と直列」） |

## 切り戻し手順
旧版は `limits` の `design_rounds`・`code_rounds`・`extension_rounds` を知らないキーとして拒み、レビューを `invalid` で止める。そのため、revert の前に利用者の設定から 3 つのキーを外し、単位はマージと逆の順に戻す。

1. 新しい 3 つのキーを書いたプロジェクトでは、worktree を作った元の clone の `.ndf/review.json` の `limits` から `design_rounds`・`code_rounds`・`extension_rounds` を外してコミットする。旧版のプラグインへ戻す利用者も、戻す前に同じことをする。外さずに戻すと、次のレビューが設定の誤りで起動しない
2. 単位の Pull Request を、マージと逆の順（集計と文書 → 止まった工程の続け方 → 延長枠切れの停止 → 起動と延長の計画 → 設定のキーと既定）に revert する。後の単位は前の単位が足した `RunConfig.extension_rounds` などを使うので、前の単位だけを先に戻すと、後の単位のコードが動かない
3. 状態ファイルの形は変えないので、データの移行は無い。`limits.rounds` を消した利用者の設定は、旧版でも既定の値で動く

## 完了の定義
- [ ] 受け入れ条件 1〜12 をすべて満たし（12 は設計書の「この設計で実装する範囲」。保留した範囲は設計承認の決定に従う）、条件ごとに検証手段と結果が対応している。6 は単体テストで起動の組み立てまでを確かめ、実際の工程での確認はリリース後テストで行う
- [ ] `standard` の検証の段階（範囲のテスト・全体のテスト・CI）を通す。詳細は `quality-gates`
