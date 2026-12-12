# #5007: 単位の PR を push する前に設定の静的解析を手元で通す

受け入れ条件のハッシュ値: #5007=ff4ce8ea9196

## 関連リンク

- 課題: https://github.com/devbasex/ai-plugins/issues/5007
- 要求仕様: [issue-5007-requirements.md](./issue-5007-requirements.md)。受け入れ条件は `5007:<番号>` で指す。番号は要求仕様書の受け入れ条件の番号である
- 設計書: [issue-5007-design.md](./issue-5007-design.md)
- 詳細設計書: [issue-5007-design-detail.md](./issue-5007-design-detail.md)。関数の仕様・異常系・単体テストの観点は詳細設計書にある
- モード: `standard`（実装のプランのステップの並びと手順書が変わり、公開インタフェースに触れるため。実装計画を省く条件を満たさない）

## 修正対象

触るファイルの一覧と、ファイルごとに足す・変える関数と定数は、詳細設計書の「地図」の表を正とする。ここには写さず、ファイルごとに中身を書いた節を指す。パスは `plugins/ndf/` からの相対で書く。

| ファイル | 中身を書いた詳細設計書の節 |
| --- | --- |
| `src/ndf/testing/scoped.py` | 静的解析の suite の選び方 |
| `src/ndf/testing/means.py`・`contracts/schemas/ndf-settings/project.schema.json`・`skills/development-workflow/schemas/project.schema.json` | suite 1 本ごとの上限と止めない suite の読み方と設定の形 |
| `src/ndf/core/route/lint.py`・`src/ndf/testing/slots.py`・`contracts/limits/route.lint.json`・`contracts/limits/supervise.run-step.json`・`contracts/limits/procs.stop-test.json`・`contracts/schemas/io/route.result.schema.json` | 静的解析の実行 |
| `src/ndf/core/route/__init__.py`・`src/ndf/contracts/worker_kinds.py`・`src/ndf/progress/invoke.py`・`src/ndf/progress/units_flow.py`・`src/ndf/progress/units_invoke.py` | プランを組む処理（`units_invoke.py` の `CI_STEPS` は「単位の経路の外すステップ」） |
| `contracts/templates/parts/steps.json`・`contracts/templates/impl.json` | 実装のプランのテンプレートと共有のステップ |
| `src/ndf/core/route/repeat.py` | 同じ原因の続きの数え方 |
| `contracts/causes/check_timeout.json`・`contracts/version.json` | 停止理由の種類 `check_timeout` |
| `contracts/worker/kinds.json`・`contracts/domains/launch-experiments.json`・`src/ndf/core/plan/model.py` | 直す worker の作業 |
| `skills/development-workflow/SKILL.md`・`agents/worker.md` | 手順書 |
| `contracts/schemas/io/route.args.schema.json`・`docs/contracts/commands.md`・`docs/contracts/exit-codes.md`・`docs/contracts/index.md` | 生成物。手で書かず `ndf check --write-spec` で作り直す（「地図」の表） |
| `tests/` の下 | 各節の「単体テストの観点」 |

見込みの行数は追加と削除の和である。工程が書く `issues/issue-*` は数えない（`git diff --shortstat <ベース>...HEAD -- . ':(exclude)issues/issue-*'`）。

## タスク分解

### Task 1: 今のプランの組み方を固定する退行テスト
- **対象ファイル:** `tests/route/test_flows.py`・`tests/progress/test_invoke.py`
- **変更内容:** 静的解析の suite を持たない設定で、単発の入口（`ndf route render implement`）と工程からの入口の両方で組んだ実装のプランのステップとルートを、今の形のまま固定する。CI テストの設定があるときに `test`・`test-all`・`ci-local` のステップが無いことも固定する
- **満たす受け入れ条件:** 5007:7・5007:8
- **進め方:** 今の振る舞いで通るテストを書いてコミットする（後のタスクで、静的解析の suite の無いリポジトリのプランが変わらないことを確かめるためのもの）

### Task 2: 設定から静的解析の suite と 1 本ごとの上限を読む
- **対象ファイル:** `src/ndf/testing/scoped.py`・`src/ndf/testing/means.py`・`contracts/limits/route.lint.json`・`contracts/schemas/ndf-settings/project.schema.json`・`skills/development-workflow/schemas/project.schema.json`・`tests/testing/test_scoped.py`・`tests/testing/test_means.py`
- **変更内容:** `LintSuite`・`lint_suites`（`kind: lint` で `name` と `command` を持つ suite を設定の順に返す。`scope_command` は読まない。決定 2）・`lint_suite_seconds`（正の数だけを返す）・`lint_advisory_suites`（止めない suite の名前の集まり。決定 7）・上限の既定値 120 秒（決定 4）・`lint_suites` が `test.lint_ci_only_suites` に名前のある suite を除くこと（決定 9）・設定の形に `test.lint_suite_seconds` と `test.lint_advisory_suites` と `test.lint_ci_only_suites`
- **満たす受け入れ条件:** 5007:2
- **進め方:** 失敗するテスト（`kind` を省いた suite と `kind: test` の suite を返さない・形の違う要素を読まない・0・負・真偽値の上限は None・止めない suite の並びの形の違う要素を読まない）→ 通す最小実装 → 整理

### Task 3: `ndf route lint` で設定の静的解析の suite を打ち、結果 JSON にする
- **対象ファイル:** `src/ndf/core/route/lint.py`・`src/ndf/testing/slots.py`・`src/ndf/core/route/__init__.py`・`contracts/causes/check_timeout.json`・`contracts/limits/supervise.run-step.json`・`contracts/limits/procs.stop-test.json`・`contracts/version.json`・`contracts/schemas/io/route.result.schema.json`・`contracts/schemas/io/route.args.schema.json`・`docs/contracts/commands.md`・`docs/contracts/exit-codes.md`・`docs/contracts/index.md`・`tests/route/test_lint.py`
- **変更内容:** `ndf route lint` の本体（関数と型は詳細設計書の「静的解析の実行」の関数の表）と、`_parser` のサブコマンド `lint`。要点は次のとおり
  - 打つ順: 止める suite をすべて 1 回ずつ打つ。期限の内で、時間切れの止める suite を 1 回だけ打ち直す。その後、残りの時間で止めない suite を打つ（打ち直さない）。2 回目も時間切れなら `check_timeout`（決定 4）。終了コード 127 の suite は `skipped_by: not_found` で飛ばす（決定 3）。止めない suite の落ちは `ok`（決定 7）
  - 期限: ステップ全体の上限（`supervise.run-step`）から取り置きを引く。取り置きは `procs.stop-test` の `seconds`（10 秒）と `route.lint.json` の `margin`（20 秒）の和。`margin` は上限の設定の形に既にある項目なので、`limits.schema.json` と `limits.Policy` は変えない。残りに合わせて縮めた上限で時間切れになったら、`summary` は全体の上限を案内する
  - 外からの停止: SIGTERM を受けたら、`running.json` に書いた suite の組へ猶予なしで SIGKILL を送ってから終わる。次の回の最初に、残った組を止める。組の番号は `slots.run_command` に足す `on_start` で受ける
  - 記録: 打つたびに番号つきの回のディレクトリへ出力と結果の写しを残し、`summary` の先頭にそのパスを書く。落ちている間は新しいものから 3 つを残し、結果が `ok` の回にその回のほかを消す
  - 合格の再利用: 印には鍵（木の id・上限・suite の並び）と回のディレクトリだけを書き、suite ごとの結果は回の `lint.json` から読む。今の設定で止める suite がすべて通ったか `not_found` で飛ばしたときだけ使い、止めない suite の落ちは走った回と同じ形で載せる（決定 8）。木の id は `Git.rev_parse` でなく `Git.run("rev-parse", "--verify", "HEAD^{tree}")` で得る
  - 契約: 停止理由の種類 `check_timeout` を足し、`scripts/check-ndf-contracts.py` が示す指紋でコントラクトのバージョンを上げる。`supervise.run-step.json`・`procs.stop-test.json` の `read_by` に `ndf.core.route.lint` を足す。`route.result.schema.json` に `lint_run` の項目と静的解析の欄を足す。引数のスキーマ・サブコマンドの一覧・停止理由の表（`exit-codes.md`）・ページの件数（`index.md`）を `ndf check --write-spec` で作り直す
- **満たす受け入れ条件:** 5007:2・5007:8
- **進め方:** 失敗するテスト（コマンドを起動する関数・時計・木の照会を差し替え、子のプロセスを起動せず実際の時間を待たない。設定の順に打つ・`kind: test` を打たない・127 は飛ばす・上限超過の打ち直しは 1 回だけ・設定の上書きの秒数を渡す・全体の残りで上限が縮む・止めない suite の落ちは `ok`・落ちた suite の出力が回のディレクトリに残り次の回で消えない・名前を置き換えると同じになる suite が別のファイルになる・同じ内容の合格では起動しない・止める扱いへ戻した suite が前の回で落ちたか期限で打たれなかったなら合格を使わない・合格を使った回にも止めない suite の落ちが載る・止めない suite が先にあっても止める suite と打ち直しを先に打つ・縮めた上限で時間切れになると全体の上限を案内する・SIGTERM で suite の組へ SIGKILL を送り、残った組を次の回に止める・通った回の後に前の回のディレクトリが消える・`tree_state` が偽の `Git` から木の id を求める）→ 通す最小実装 → 整理

### Task 4: 同じ原因のキーに落ちた suite の名前を含める
- **対象ファイル:** `src/ndf/core/route/repeat.py`・`tests/route/test_lint.py`
- **変更内容:** `_failed_suites` を足し、`cause_key` が `metrics.failed_suites` を整列してキーに含める。空なら今と同じキー（決定 6）
- **満たす受け入れ条件:** 5007:4
- **進め方:** 失敗するテスト（同じ suite が上限まで続くと `fix_limit` で `summary` に suite の名前が入る・集まりが変われば数え直す・`ndf route lint` が通った後は 1 回目から数える・`failed_suites` の無い結果のキーは今と同じ）→ 通す最小実装 → 整理

### Task 5: 実装のプランの 3 つの push の前に静的解析のステップを置く
- **対象ファイル:** `contracts/templates/parts/steps.json`・`contracts/templates/impl.json`・`contracts/worker/kinds.json`・`contracts/domains/launch-experiments.json`・`src/ndf/core/plan/model.py`・`src/ndf/core/route/__init__.py`・`src/ndf/contracts/worker_kinds.py`・`tests/route/test_flows.py`・`tests/contracts/test_worker_kinds_shape.py`
- **変更内容:** 共有のステップ `lint`・`lint-repeat`・`lint-fix` と、`impl.json` の `lint`・`lint-reviewed`・`lint-fixed`、push ごとの数えて直す輪（`lint-repeat*`・`lint-fix*` の 3 組）と行き先の上書き（決定 1）。作業の種類 `lint-fix`（`summary` に「`.ndf/` 以下の設定は書き換えない」を書く）・`CHECK_FIXES`・工程 `fix` の作業の並び。`LINT_STEPS`・`_declared_test` と、`expanded`・`rendered`・`render`・`kinds_of`・`work_values`・`_write_plan` が設定に静的解析の suite が無いとき静的解析のステップを外す（決定 5）。`worker_kinds.py` の値に `lint` を足し、`lint` の無い値は偽として読む（前のバージョンのプランを止まった所から続けるため。決定 5）
- **満たす受け入れ条件:** 5007:1・5007:3・5007:5・5007:6・5007:7・5007:8
- **進め方:** 失敗するテスト（落ちる suite の結果で `lint` → `lint-repeat` → `lint-fix` → `lint` と進み通るまで `push` を打たない・`lint-reviewed`・`lint-fixed` で落ちて直すと元の push へ戻り `pr`・`ci-before-review` を通らない・`lint` の無い単発のプランを読める・修正の後の push へ向かうルートが CI テストの設定がある・無いの両方で静的解析を通る・`check_timeout` へのルートが無い・ほかのテンプレートの `base-sync`・`fix-base`・`fix-push` の行き先は `push` のまま・suite の無い設定では Task 1 のプランと一致）→ 通す最小実装 → 整理

### Task 6: 工程からの起動と単位の再開でも、静的解析の有無でプランを組む
- **対象ファイル:** `src/ndf/progress/invoke.py`・`src/ndf/progress/units_invoke.py`・`src/ndf/progress/units_flow.py`・`tests/progress/test_invoke.py`・`tests/progress/test_invoke_per_unit.py`・`tests/progress/test_units_invoke.py`
- **変更内容:** `has_lint_suites`・`PreparedPlan` の `lint`・`prepare_plan`・`_prepared`（保存した値の `lint` で組み、再開で設定を読み直さない）・`plan_path`。`CI_STEPS` に `lint-fixed`・`lint-repeat-fixed`・`lint-fix-fixed`。`route.restart_step` と `plan_argv`（流し直しの始まりを組んだプランにある `test`・`lint`・`push` の順で決める。決定 5）。`resume_of` は手元のテストの有無を受けずに `test` を返し、`Context` から `local_tests` を消す
- **満たす受け入れ条件:** 5007:1・5007:7
- **進め方:** 失敗するテスト（工程からの入口でも suite の無い設定は Task 1 のプランと一致・`lint` の無い前のバージョンの `values.json` から静的解析のステップの無いプランで続ける・待つチェックが無い単位に `lint-fixed` とその組が無く `lint` と `lint-reviewed` は残る・再開の始まりが組んだプランにあるステップになる）→ 通す最小実装 → 整理

### Task 7: 手順書に push の前の静的解析を書く
- **対象ファイル:** `skills/development-workflow/SKILL.md`・`agents/worker.md`
- **変更内容:** 「テストを CI に寄せる」から、静的解析のコマンドを `ndf route test` に自分で渡す手順を消し、プランが 3 つの push の前に設定の `kind: lint` の suite を走らせること、上限は `test.lint_suite_seconds` で上げられることを書く。worker の定義は、静的解析は push の前にプランが走らせ、`lint-fix` は結果（`lint.json`）と suite ごとの出力を読み、`.ndf/` 以下の設定は書き換えないと書き直す
- **満たす受け入れ条件:** 5007:9
- **進め方:** テスト駆動を適用しない。文書だけの変更で、文言のテストは書かない（リポジトリの決まり）。差分をレビューで見る

### Task 8: 受け入れ条件 10 を測って記録し、手元のほうが遅い suite を CI に任せる
- **対象ファイル:** `issues/issue-5007-criterion10.md`（新設）・`.ndf/project.json`（手元のほうが遅い suite があったときだけ）
- **変更内容:** 単位の最初の push の前に 1 回だけ、設計書の決定 9 の「条件 10 の確かめ方」の手順 1〜4 を行う。作業場所の `plugins/ndf/bin/ndf route lint` を、プランの `lint` ステップと同じ引数・手動確認用の一時ディレクトリの出力先で 1 回打って起動から終了までを計時し、このスプリントでマージ済みの単位の PR の CI の実行から、決定 9 の選び方で 1 組を選んで比べる。値と判定は `issues/issue-5007-criterion10.md` だけに書く。判定が「判定保留」で、決定 9 の 3 つの確かめ（CI がどの PR でも動く・選んだ組でも動いた・push より前に見つける必要のある検査でない）を満たす手元のほうが遅い suite があれば、その名前を `.ndf/project.json` の `test.lint_ci_only_suites` に書く。この 1 回の `lint.json` は、完了の定義の手動確認（`items` が設定の静的解析の suite と一致すること）にも使い、手動確認のために別に打たない。打ち直すのは、決定 9 の手順 1 で最初の回を計測に使えないときだけである。最初の push の後は測り直さない。直したコミットが計測の対象（`.ndf/project.json` の `test` のセクションか、静的解析の suite が打つファイル）を変えたときは、最初の測定値を残したまま変えたことをファイルに書き足し、条件 10 を `--post-release 10` で記録し直す（決定 9 の「条件 10 を確かめる時機と担当」）
- **満たす受け入れ条件:** 5007:10
- **進め方:** テスト駆動を適用しない。実際の時間を測る確かめで、範囲テストでは縛らない（設計書のテスト設計の 10）。判定が「速い」なら `--pre-merge 10=issues/issue-5007-criterion10.md`、「判定保留」か「比べられない」なら `--post-release 10` で記録する

## レビューの単位
（`ndf plan units render` が単位のファイルから表を作る。手で書かない）

受け入れ条件 10（手元の静的解析が、CI が同じ静的解析の結果を返すまでより短い）は、最後の単位の Task 8 が担う。比べるには、`ndf route lint` が手元で動き（単位「静的解析のコマンド」のマージの後）、比べる CI の実行が終わっている必要がある。最後の単位は前の 2 つの単位のマージの後に始まるので、その最初の push の前なら両方がそろい、CI の終わりを待たず、測るための push もしない。手元のほうが遅い suite を設定から外す変更も、その最初の push に載せられる。手元が CI の下限より短いときだけ「マージ前」で記録し、そうでないときと比べられないときは「リリース後」で記録してリリース後テストで確かめ直す（設計書の決定 9）

| 単位 | 含むタスク | 満たす受け入れ条件 | 見込みの差分の行数 | 実行順 | 先に要る単位 | マージの順 | 実際の行数 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 退行テストと設定の読み方 | Task 1・2 | 5007:2・5007:7・5007:8 | 250 | 1 | 無し | 1 |  |
| 静的解析のコマンド | Task 3・4 | 5007:2・5007:4・5007:8 | 670 | 2 | 退行テストと設定の読み方（ndf route lint が scoped.lint_suites と means.lint_suite_seconds と上限の設定 route.lint.json を読む） | 2 |  |
| 実装のプランの静的解析のステップ | Task 5・6・7・8 | 5007:1・5007:3・5007:5・5007:6・5007:7・5007:8・5007:9・5007:10 | 645 | 3 | 静的解析のコマンド（テンプレートのステップが ndf route lint を打ち、同じ core/route/__init__.py を触る）、退行テストと設定の読み方（静的解析の suite の無い設定のプランが今と同じことを、先に固定した退行テストで確かめ、同じ test_flows.py・test_invoke.py を触る） | 3 |  |

## 並列と直列
（同じく `render` が作る）

| 実行順 | この実行順の単位 | 並列に流れる単位（依存が無く、触るファイルが重ならない） | 直列に残す依存と理由 |
| --- | --- | --- | --- |
| 1 | 退行テストと設定の読み方 | 退行テストと設定の読み方: 無し | 無し |
| 2 | 静的解析のコマンド | 静的解析のコマンド: 無し | 退行テストと設定の読み方 → 静的解析のコマンド: ndf route lint が scoped.lint_suites と means.lint_suite_seconds と上限の設定 route.lint.json を読む |
| 3 | 実装のプランの静的解析のステップ | 実装のプランの静的解析のステップ: 無し | 静的解析のコマンド → 実装のプランの静的解析のステップ: テンプレートのステップが ndf route lint を打ち、同じ core/route/__init__.py を触る<br>退行テストと設定の読み方 → 実装のプランの静的解析のステップ: 静的解析の suite の無い設定のプランが今と同じことを、先に固定した退行テストで確かめ、同じ test_flows.py・test_invoke.py を触る |

## リファクタリングの時機

| 時機 | 対象 | 理由 |
| --- | --- | --- |
| 実装の前（プレリファクタリング） | しない | 触るファイルで大きいのは `core/route/__init__.py` 969 行・`progress/units_invoke.py` 967 行・`progress/invoke.py` 921 行。7 タスクのうち同じファイルを触る割合が最も高いのは `core/route/__init__.py` の 2 タスク（29%）で、どのタスクも関数の引数を 1 つ足すか定数を足す変更である。覆うテストは `test_invoke.py` 64・`test_flows.py` 46・`test_units_invoke.py` 40 件 |
| 実装の中 | 各タスクで行う | `tdd-cycle` のリファクタリングのステップ |
| スプリントの終わり（cross-refactoring） | 設定の `test` のセクションから `local_tests` と `lint` を求める処理（`core/route/__init__.py` の `_write_plan`・`progress/invoke.py` の `prepare_plan`・`progress/units_invoke.py` の `_unit_context`） | 3 つの入口が同じ 2 つの真偽値を別々に求め、同じ引数の組で `render` 系へ渡すため |

## リスクと対処

| リスク | 対処 |
| --- | --- |
| `impl.json` と `core/route/__init__.py` は cross-review の作り直し（ https://github.com/devbasex/ai-plugins/issues/4850 ）でも変わる | マージ先を取り込んで衝突したら、ステップのルートを設計書の「実装のプランのステップ」の表に合わせて直し、Task 5 のテストで確かめる |
| 単位「静的解析のコマンド」をマージした後、単位「実装のプランの静的解析のステップ」より前に工程からの起動で組んだプランは、まだ静的解析のステップを持たない | 振る舞いは今と同じで、壊れない。静的解析が走るのは最後の単位のマージの後である |
| 単位「静的解析のコマンド」（見込み 670 行）と「実装のプランの静的解析のステップ」（見込み 640 行）は、1 単位の目安 400 行を超え、レビューの差分が大きい | 上限 1,000 行には収まる。`render` が示した分け方の案は採らない。Task 4 は Task 3 と同じテストのファイルを触る 70 行で、分けても読む量が減らない。Task 5 は `worker_kinds.write_values` の引数に `lint` を足し、Task 6 の `progress/invoke.py` がそれを呼ぶ。分けると、間の単位で呼び出しの引数が合わずテストが通らない |
| `values.json` と単発のプランの値に `lint` を足すため、前のバージョンで保存した値は `lint` を持たない | `lint` の無い値は偽として読み、前のバージョンが組んだ静的解析のステップの無いプランを止まった所から続ける（設計書の決定 5）。Task 5・6 のテストで確かめる |

## 切り戻し手順

- データ移行は無い。単位の PR を revert すれば戻る。保存済みの `values.json` に `lint` が残っても、戻したバージョンはそのキーを読まずに値を使う（`worker_kinds._has_shape` は形に無いキーを見ない）。戻したバージョンのテンプレートには静的解析のステップが無いので、組んだプランは今と同じになる

## 完了の定義

- [ ] 受け入れ条件 1〜9 は、満たしたことを条件ごとの検証手段と結果で記録している
- [ ] 受け入れ条件 10 は、マージ前に確かめた結果（判定「速い」）か、リリース後に確かめる理由（判定「判定保留」か「比べられない」）を記録していれば、実装を完了できる。測り方・記録の書き方・手元のほうが遅い suite の扱いは Task 8 と設計書の決定 9 にある
- [ ] 範囲テスト（`uv run --frozen --project . --all-extras pytest <変えた処理のテスト> -q`）と、設定の静的解析の suite が通る。全体テストは CI で通す
- [ ] このリポジトリで、要求仕様書の「検証手段」の手動確認の引数で、実装済みの worktree の `plugins/ndf/bin/ndf route render implement` を打ってプランを書き、`push` の前に静的解析のステップがあることを確かめる。走らせたコマンドの一覧は、要求仕様書の「検証手段」の手順どおり、プランを流さずに、プランの `lint` ステップの引数で実装済みの worktree の `plugins/ndf/bin/ndf route lint` だけを実行し（出力先は手動確認専用のパス）、その `lint.json` の `items` が設定の静的解析の suite と一致することを見る。この実行は Task 8 の計時と同じ 1 回で、別に打たない
