# 実装のプラン: 単位の PR を push する前に設定の静的解析を手元で通す（#5007）

これまで、単位の PR の静的解析の落ち（書式・行数・禁止語・指紋）は push の後の CI で初めて分かり、そのたびに CI を待って直す往復が入っていた。この設計では、実装のプランのすべての push の前に静的解析のステップを置き、リポジトリの設定（`.ndf/project.json` の `test.suites`）のうち `kind` が `lint` の suite を手元で走らせる。落ちたら push せずに直す worker を起動し、同じ原因の落ちが上限（2 回）を超えて続けば、3 回目の落ちで止まる。比べた外部の仕組みは末尾の「外部の調査」、採らなかった案は「決定の記録」にある。

## 今の姿

何が起きたか・目的・受け入れ条件は要求仕様書（[issue-5007-requirements.md](./issue-5007-requirements.md)。要求の正本）にある。この文書は「どう解くか」と「なぜその解き方か」だけを書く。

この文書で使う NDF の言葉は次のとおりである。

| 言葉 | 意味 |
| --- | --- |
| 単位の PR | レビューの単位 1 つを載せ、スプリントブランチへ出す PR。実装のプランが作る |
| worker | プランのステップから起動され、実装や修正をしてコミットする AI（`plugins/ndf/agents/worker.md`）。`{{worker}} <作業の種類>` の形で起動し、作業の種類ごとの指示は `contracts/worker/kinds.json` にある |
| テストのスロット | 重いコマンドを同時に走らせる数を抑える仕組み（`ndf.testing.slots`）。スロットを取れるまで待ってから起動する |
| hook の guard `full-test` | worker がテストの全体を手元で打とうとしたときに止める Claude Code の hook。CI テストの設定があるリポジトリで働く |
| 工程からの起動 | スプリントの単位ごとに、工程（`ndf progress`）が実装のプランを組んで流すこと。単発の `ndf route render implement` と並ぶ、もう 1 つの入口 |
| 単位の PR に待つチェックが無いとき | 単位の PR に、CI の結果を待つ必須のチェックが 1 つも無い設定。このときプランから CI の待ちと、その失敗からしか行かないステップを外す |
| MVV・Value の番号 | このリポジトリの判断の基準（[プロジェクト MVV](../.ndf/mvv.md)。この設計はバージョン 11 で判定した）。決定の記録の「根拠」の Value 1〜7 は、その「Value」の節の項目の番号である。かぎ括弧の中は、その項目の箇条の文の引用である |

これまでの実装のプラン（テンプレート `plugins/ndf/contracts/templates/impl.json`）は、次の並びで push していた。CI テストの設定（`test.ci.only: true`）のあるリポジトリでは、手元のテストのステップがプランを組む時点で外れた。そのため push の前に手元で何も走らなかった。

```mermaid
graph LR
  work[work 実装] --> acc[acceptance]
  acc --> test[test 手元のテスト]
  test --> bm[base-merge]
  bm --> push[push]
  push --> pr[pr] --> cibr[ci-before-review]
  cibr -->|check_failed| fixl[ci-fix-lint-before-review] --> push
  cibr -->|test_failed| cifixb[ci-fix-before-review] --> cilb[ci-local-before-review] --> push
  cibr --> review[review] --> pushr[push-reviewed] --> ci[ci]
  ci -->|test_failed| cifix[ci-fix] --> cil[ci-local] --> pushf[push-fixed] --> ci
  push -.->|拒まれた| fixp[fix-push] --> push
```

外すステップの一覧（`LOCAL_TEST_STEPS`）は `test`・`test-all`・`ci-local`・`ci-local-before-review` の 4 つである。このうち `test-all` は `impl.json` に無いので、実装のプランから実際に外れるのは残りの 3 つだった。要求仕様書の受け入れ条件 8 とテスト設計の 8 が「無い」ことを確かめるのは、受け入れ条件 8 が挙げる `test`・`test-all`・`ci-local` の 3 つである（`test-all` は `impl.json` に無いが、受け入れ条件 8 が挙げるので含める）。`ci-local-before-review` も外れるが、受け入れ条件 8 の確かめには含めない。

- 設計に要る今の構造は次の 4 つである
  - これまで、プランを組む処理（`ndf.core.route` の `expanded`）は、手元のテストのステップ（`LOCAL_TEST_STEPS`）を外していた。外すのは CI テストの設定があるときで、`without_steps` を使う。そこへ向かうルートは後ろのステップへ付け替えていた
  - これまで、手元のテストのステップ（`ndf route test`）は渡されたコマンド 1 つだけを打ち、設定から静的解析の suite を選ばなかった
  - 同じ原因の続きは `ndf route repeat` が数えていた。原因のキーは、停止理由の種類と落ちたテストの集まりだった。上限（`contracts/limits/supervise.step-rerun.json` の `same_cause` = 2）を超えると `fix_limit` で止まった。数え方は、原因の記録のファイル（`--log` の JSON Lines）の末尾から同じキーが続いた行の数である。記録には落ちたときだけ行が足され、通ったときには消されなかった
  - 「検査 → 続きを数える → 直す → 検査」の輪には前例がある。設計のプラン（`design.json`）の `design-check`・`design-check-repeat`・`design-check-fix` である
- 静的解析の suite の選び方には前例がある。cross-refactoring の検証（`ndf.domains.crossrefactor.verify`）は、`kind` が `lint` の suite を既に手元で打っている。CI テストの設定には関わらない
- 2026-12-01 時点のこのリポジトリ（コミット `a2bcf9fff`）の設定では、`kind` が `lint` の suite は 10 本ある。要求仕様書の 11 本は、コミット `06865fe53` の数である。その後 `markdown-link-check` が外れた（#4883 の「文書のリンクの検査を外す」変更。コミット `34a09830b`）

## 文脈と制約

- 静的解析の suite は、リポジトリごとに設定の `test.suites` が持つ。手順書やコードに固定の一覧を書かない（要求の受け入れ条件 2・9）
- 設定の `test.suites` の形は変えない（要求の「影響」のデータの行）。suite の中にキーを足さない。suite 1 本ごとの上限を上書きするキー、落ちても止めない suite の名前の並び、push の前に打たない suite の名前の並びは、suite の中でなく `test` のセクションに置く（決定 4・決定 7・決定 9。前例は `test.local_total_minutes`）
- この設計では、走らせる静的解析を必須のチェック（`ci.required_checks`）から選び直さない（要求の前提 1 で設計に任された点）。必須のチェックの名前は CI のジョブの名前である。suite の `ci_jobs` はワークフローのファイルとジョブを指すが、それを必須のチェックの名前へ突き合わせる一覧は設定に無い。そこで、`kind` が `lint` の suite は、既定ではすべて push を止める検査として走らせる
  - これまで、CI の結果の待ち（`ndf ci watch`）は `--required` に挙げたチェックの落ちだけを失敗としていた。必須でないジョブの静的解析が落ちても、単位の PR は止まらなかった
  - この設計では、この違いを残したいリポジトリのために、設定のキー `test.lint_advisory_suites` を新しく足す。リポジトリはそこに suite の名前を挙げる。挙げた suite は走らせて結果を残すが、落ちても push を止めない（決定 7）
- テストの suite（`kind` が `test`）は、CI テストの設定があるリポジトリでは今と同じく手元で走らせない（受け入れ条件 8）。worker が全体テストを打つと、hook の guard `full-test` が止める。静的解析は止めない
- 静的解析の suite が 1 本も無いリポジトリでは、組んだプランが今と同じステップの並びになる（受け入れ条件 7）
- 同じ原因の続きの上限は、今の手元のテストの落ちと同じ `supervise.step-rerun` を使う（要求の前提 2）
- 実装のプランは 2 つの入口から組まれる。単発の `ndf route render implement` と、スプリントの単位の経路（`ndf.progress.units_invoke` → `ndf.progress.invoke`）である。どちらでも同じプランにする
- 次のものは変えない（要求の対象範囲「含まない」）: cross-review・cross-refactoring の中の push、`.githooks/pre-push`、単位の PR 以外のプラン

## 解き方の全体像

```mermaid
graph LR
  bm[base-merge] --> lint[lint 静的解析]
  lint --> push[push] --> pr[pr] --> cibr[ci-before-review] --> review[review]
  review --> lintr[lint-reviewed] --> pushr[push-reviewed] --> rh[review-head] --> ci[ci]
  ci -->|test_failed| cifix[ci-fix] --> lintf[lint-fixed] --> pushf[push-fixed] --> ci
  ci --> hr[head-reviewed]
  rh & hr -->|レビューした HEAD と違う| review
  lint -->|check_failed| fix0[lint-repeat → lint-fix] --> lint
  lintr -->|check_failed| fix1[lint-repeat-reviewed → lint-fix-reviewed] --> lintr
  lintf -->|check_failed| fix2[lint-repeat-fixed → lint-fix-fixed] --> lintf
  fix0 & fix1 & fix2 -->|上限を超えた| stop([fix_limit で止まる])
  lint & lintr & lintf -->|check_timeout| stopt([check_timeout で止まる])
  fixp[fix-push・fix-base・base-sync・ci-fix-lint-before-review・ci-local-before-review] --> lint
```

- この設計では、実装のプランの 3 つの push の直前に、静的解析のステップを 1 つずつ置く。`push` の前に `lint`、`push-reviewed` の前に `lint-reviewed`、`push-fixed` の前に `lint-fixed` である
- この設計では、静的解析のステップは新しく作るサブコマンド `ndf route lint` を打つ。打つ時点の作業場所の設定から `kind` が `lint` で `command` を持つ suite を読み、`command` を 1 本ずつ手元で走らせる
- この設計では、どれかが落ちると、プランは push せずに同じ原因の続きを数え、直す worker に直させてから、落ちた静的解析のステップへ戻る。数えて直すステップの組は push ごとに 1 組ずつ持つ（決定 1）。そのため、直した後は元の push へ進み、既にある PR の照会とレビューの前の CI を通り直さない。直したコミットは、既にあるレビューの確かめ（`review-head`・`head-reviewed`）がレビューへ戻す
- この設計では、上限を超えると、落ちた suite の名前を停止理由に載せて止まる。静的解析がすべて通ると原因の記録を消すようにするので、別の push の前に 1 回ずつ落ちても続きとは数えない
- この設計では、同じ内容（コミットの木）と同じ suite の一覧で既に通っていれば、suite を打たずにその合格を使う（決定 8）。そのため、修正の無いレビューの後の `lint-reviewed` は suite を起動しない
- この設計では、suite が時間の上限を超えたときは、その suite だけを自動で 1 回打ち直す。打ち直しでも超えたときは、直す worker へ回さずにその回で止めて人へ戻す（決定 4）。ステップ全体の上限（プランの `supervise.run-step` の 3600 秒）より手前で結果を返せるように、`ndf route lint` が残りの時間で suite の上限を縮める。落ちたら push を止める suite（既定ではすべて）を先に打ち、設定で「止めない」と挙げた suite（決定 7）は残りの時間で打つ
- この設計では、直した後に push へ向かうルートも `lint` へ向かう（`fix-push`・`fix-base`・`base-sync`・`ci-fix-lint-before-review`・`ci-local-before-review`）
- この設計では、設定に静的解析の suite が無いリポジトリでは、プランを組む時点で静的解析のステップを外し、ルートを push へ付け替える。組んだプランは今と同じになる

## 構成要素

「新設・変更」の列が「変更」の行は既にある要素で、「この設計で足す責務」の列にはこの設計で足すか変える分だけを書く。

| 要素 | 新設・変更 | この設計で足す責務 |
| --- | --- | --- |
| 実装のプランのテンプレート（`impl.json`） | 変更 | 3 つの push の前に静的解析のステップを置き、落ちたときに数えて直す輪を push ごとに 1 組持つ（`lint-repeat` → `lint-fix` → `lint`、`lint-repeat-reviewed` → `lint-fix-reviewed` → `lint-reviewed`、`lint-repeat-fixed` → `lint-fix-fixed` → `lint-fixed`）。既にあるステップの行き先を `lint` へ向ける上書きも、このファイルの各ステップの `next` に書く |
| 共有のステップ（`parts/steps.json`） | 変更 | 静的解析のステップ（`lint`・`lint-repeat`・`lint-fix`）の定義を足す。`impl.json` は 3 つとも `id` と `next`・`on_cause` を上書きして 3 回ずつ使う。既にある共有のステップ（`base-sync`・`fix-base`・`fix-push`・`ci-local`）の定義の `next: push` は変えない。設計・マージ・確定仕様化などほかのプランも同じ定義を使っており、それらのプランには `lint` が無いからである。`ci-local` の行き先は `impl.json` が既に `push-fixed` へ上書きしており、この設計ではその上書きを `lint-fixed` に変える（下の「実装のプランのステップ」の表） |
| 静的解析の実行（`ndf route lint`。モジュール `ndf.core.route.lint`） | 新設 | 打つ時点の作業場所の設定から静的解析の suite を選び、`command` を 1 本ずつ上限つきで走らせる。打つたびに番号つきの保存先を作り、suite ごとの出力と結果 JSON の写しを残す。合否を結果 JSON にする。すべて通れば原因の記録を消し、通った内容の印を残す。同じ内容で通った印があれば suite を打たない（決定 8） |
| 静的解析の suite の選び方（`ndf.testing.scoped`） | 変更 | 設定の `test` のセクションから、`kind` が `lint` で `command` を持ち、`test.lint_ci_only_suites` に名前の無い suite を設定の順で返す関数を足す。プランを組む側と実行する側が同じ関数を使う。cross-refactoring の検証の選び方は変えない（決定 9） |
| 設定の値の読み方（`ndf.testing.means`） | 変更 | 設定の `test.lint_suite_seconds` を読む関数を足す。無ければ `contracts/limits/route.lint.json` の値を使う（決定 4）。設定の `test.lint_advisory_suites` を読む関数を足す（決定 7）。`test.lint_ci_only_suites` は、suite を選ぶ関数（`ndf.testing.scoped`）が同じ `test` のセクションから読む（決定 9） |
| 設定の形（`contracts/schemas/ndf-settings/project.schema.json`） | 変更 | `test` のセクションに `lint_suite_seconds`（正の整数、省略可）と `lint_advisory_suites`・`lint_ci_only_suites`（どちらも suite の名前の並び、省略可）を足す。`test.suites` の形は変えない |
| プランを組む処理（`ndf.core.route` の `expanded` と、2 つの入口 `ndf route render`・`ndf.progress.invoke`） | 変更 | プランを組む作業場所の設定に静的解析の suite が無ければ、静的解析のステップを外して組む。CI テストの設定と同じ場所で読む。単位の再開で流し直す始まりは、組んだプランにあるステップへ合わせる（決定 5） |
| プランを組む値の形（`ndf.contracts.worker_kinds`） | 変更 | 保存する値と単発のプランが持つ値に `lint` を足す。`lint` の無い値は偽として読む。これまでの版が組んだプランは静的解析のステップを持たないので、版を上げた後もそのプランを止まった所から続けられる |
| 同じ原因の続きの数え方（`ndf.core.route.repeat` の `cause_key`） | 変更 | 落ちた suite の名前の集まりを原因のキーに含める。上限で止まるときの停止理由に suite の名前が載る |
| 停止理由の種類 `check_timeout`（`contracts/causes/check_timeout.json`） | 新設 | 「静的解析の suite が、自動の打ち直しでも時間の上限を超えた」を表す。行き先は人（`route: human`）で、プランのステップはこの種類へのルートを持たない。そのため、`ndf route lint` が `check_timeout` を返した回で、プランが止まる |
| 直す worker の作業（`contracts/worker/kinds.json` の `lint-fix`） | 新設 | 結果 JSON と suite ごとの出力を読んで直し、作業場所でコミットする。`.ndf/` 以下の設定は書き換えない（`test.suites` を編集して suite を外す・緩めると、落ちた検査を直さずに通せてしまうため） |
| 単位の経路の外すステップ（`ndf.progress.units_invoke` の `CI_STEPS`） | 変更 | 単位の PR に待つチェックが無いとき、CI の失敗からしか行かない `lint-fixed`・`lint-repeat-fixed`・`lint-fix-fixed` も外す |
| 手順書（`development-workflow` の「テストを CI に寄せる」と `agents/worker.md`） | 変更 | push の前に静的解析をプランが走らせると書き、静的解析のコマンドを起動指示に自分で書く手順を消す |

## 入出力のコントラクト

### `ndf route lint`（新設のサブコマンド）

| 項目 | 内容 |
| --- | --- |
| 名前 | `ndf route lint --result <結果 JSON のファイル> --log-dir <出力を置くディレクトリ> --causes-log <原因の記録のファイル>` |
| 入力 | 打った場所（作業場所）から親のディレクトリへたどって見つけた設定 `.ndf/project.json` の `test.suites`。`kind` が `lint` で `command` が文字列の suite のうち、`test.lint_ci_only_suites` に名前の無いものだけを、設定の順に使う。`scope_command` は使わない（決定 2）。`test.lint_ci_only_suites` と `test.lint_advisory_suites` の両方に名前のある suite は打たない（決定 9） |
| 出力（通った） | `--causes-log` のファイルを消す（無ければ何もしない）。`ndf route repeat` は記録の末尾から同じキーが続いた数を数えるので、通った時点で続きを切る。`status: ok`。`items` に suite ごとの `{"kind": "lint_run", "suite", "command", "exit_code", "passed", "log", "seconds"}`。走らせられなかった suite は `{"kind": "lint_run", "suite", "skipped": true, "skipped_by", "reason"}`。`skipped_by` は、コマンドが見つからない（127）なら `not_found`、全体の期限で打たなかった止めない suite なら `budget`。期限で打たなかった止める suite は件にせず `metrics.unrun_suites` に入れる。`metrics` に `runs`・`failed_suites`（空）・`timed_out_suites`・`skipped_suites`・`advisory_failed_suites`・`unrun_suites`・`seconds`（合計）・`reused`（同じ内容の合格を使ったか） |
| 出力（落ちた） | `status: stopped`、`cause.kind` が `check_failed`。`summary` に落ちた suite の名前を並べる。`metrics.failed_suites` に落ちた suite の名前、`metrics.failed_tests` は空の並び |
| 結果 JSON の書き先 | 通った・落ちた・上限を超えたのどれでも、同じ結果 JSON を標準出力と `--result` のファイルの両方へ書く |
| 打つごとの保存先 | 打つたびに `--log-dir` の下へ番号つきのディレクトリ（`001`・`002`…）を作り、suite ごとの出力と結果 JSON の写し（`lint.json`）をそこへ書く。`--result` のファイルは最後の回の結果で上書きされるが、落ちた回の出力と結果は番号つきのディレクトリに残る |
| 回のディレクトリの片付け | 1 つのプランに残る回のディレクトリは、落ちている間は新しいものから 3 つまで、通った後は 1 つにする。(1) 新しい回のディレクトリを作るたびに、その回を含めて新しいものから 3 つを残し、それより古い回を消す（印が指す合格の回は残す）。3 つは、同じ原因の続きの上限（`supervise.step-rerun` の `same_cause` = 2）で止まるまでに同じ原因で落ちる回の数（1 回目と続きの 2 回）である。直す worker と人は、落ちている間、直近 3 回の出力を読める。(2) 結果が `ok` になった回（同じ内容の合格を使った回を含む）に、その回と、印が指す合格の回のほかのディレクトリを消す。消せなかったディレクトリは次の回に消し直し、結果は変えない。(3) プランを取り下げて再開も修正もしなくなった後に残る回のディレクトリ（多くて 3 つ）は、プランの保存先の中にあり、プランの保存先と一緒に片付く。プランの保存先を片付ける契機と残す期間は、別の Issue（ https://github.com/devbasex/ai-plugins/issues/5130 ）が決める |
| 進行の記録に残るもの | プランの実行は、ステップの結果 JSON のうち `summary` と停止理由の種類を進行の記録へ残し、`items` と `metrics` は残さない（`ndf.core.plan.steps.outcome_of`）。そのため `summary` の先頭に、その回の番号つきのディレクトリのパスを書き、続けて落ちた suite の名前を書く。通るまでは、進行の記録からそのパスをたどって落ちた回の出力を読める。通った後は回のディレクトリが消えるので、落ちた suite の名前だけが進行の記録に残る |
| 通った内容の再利用 | 結果が `ok` になった回は、印のファイル（`--log-dir` の下の `passed.json`）を書く。印には照らし合わせる鍵（作業場所の HEAD の木の id（`git rev-parse HEAD^{tree}`）・上限の秒数・suite の名前とコマンドの並び）と、その回のディレクトリだけを入れる。suite ごとの結果は印に写さず、回のディレクトリの結果 JSON（`lint.json`）の `items` から読む。次に打ったとき、次の 4 つがそろえば suite を打たずに `ok` を返す。(1) 作業場所に未コミットの変更が無い（`git status --porcelain` が空）。(2) 鍵が印と同じ。(3) 印の回のディレクトリの `lint.json` を読める。(4) 今の設定で止める suite が、その `items` ですべて「通った」か「コマンドが見つからずに飛ばした（`skipped_by: not_found`）」である。全体の期限で打たなかった suite（`skipped_by: budget`。止める suite なら `metrics.unrun_suites`）、落ちた suite、上限を超えた suite は (4) を満たさない。そのため、止める扱いに戻した suite が前の回で落ちたか、時間切れか、打たれていなければ、打ち直す。使ったときは `metrics.reused` を真にし、`summary` に使った回のディレクトリを書く。止めない suite の落ちと上限超えは、その `items` から `metrics.advisory_failed_suites` と `summary` の両方へ、走った回と同じ形で載せる。原因の記録は消す（決定 8） |
| 止めない suite | 設定の `test.lint_advisory_suites` に名前のある suite は走らせて `items` に残すが、落ちても `failed_suites` に入れず、`advisory_failed_suites` に入れて `ok` にする。上限を超えたときも同じで、`check_timeout` にせず、打ち直さない。止める suite の 1 回目と打ち直しをすべて終えた後に、残りの時間で打つ。時間が残らなければ打たずに、`skipped`（`skipped_by: budget`）として残す。上限を超えた止めない suite と落ちた止めない suite は、どちらも `metrics.advisory_failed_suites` と `summary` に載せる。そのため、止めない suite が時間を使い切って、止める suite を打てなくなることは無い（決定 7） |
| ステップ全体の時間 | 実装のプランは静的解析のステップに `timeout` を書かないので、ステップ全体はプランの既定の上限 `supervise.run-step`（3600 秒）で打ち切られる。外側の時計は `ndf route lint` が起動する前から進んでおり、打ち切った suite の回収にも時間がかかる。そこで `ndf route lint` の期限は、起動した時刻に、全体の秒数から取り置きの秒数を引いた秒数を足した時刻にする。取り置きは、打ち切った suite のプロセスの組を回収する猶予（`procs.stop-test` の 10 秒。SIGTERM から SIGKILL までの上限）と、CLI の起動と結果の書き出しの分（`route.lint.json` の `margin`、既定 20 秒）の和で、既定では 30 秒である。`margin` は上限の設定の形（`contracts/schemas/limits.schema.json` と `limits.Policy`）に既にある項目（締め切りの手前に残す余白の秒）で、新しい項目は足さない。suite を打つ前に、suite の上限を期限までの残りに縮める。残りが無くなったら、まだ打っていない止める suite と打ち直しを打たず、`check_timeout` で止まる。期限は外側の打ち切りより取り置きの分だけ手前なので、この場合も結果 JSON と止めない suite の結果を返せる。`summary` には全体の上限に当たったことと、打たなかった suite の名前を書く。最後の止める suite が、残りに合わせて縮めた上限で時間切れになったときも、打たなかった suite が無くても同じく全体の上限を案内する。このとき `test.lint_suite_seconds` を上げても通らないので、1 本ごとの上限を上げる案内は書かない |
| 外から止められたとき | プランが外側の上限でステップを止めるときは、ステップのプロセスの組へ SIGTERM を送り、`procs.stop-tree` の 3 秒の後に SIGKILL を送る（`process_group.stop_group`）。suite は別のプロセスの組で動いているので、そのままでは残る。`slots.run_command` が時間切れで使う猶予（`procs.stop-test` の 10 秒）を待つと、その前に `ndf route lint` が SIGKILL で止められる。そこで、止める責任と猶予を次のように分ける。(1) `ndf route lint` は SIGTERM を受けたら、動いている suite のプロセスの組へ猶予なしで SIGKILL を送ってから終わる。外側の上限に当たった時点で検査の結果は使わないので、suite に後始末の時間を与えない。(2) 動いている suite の組の番号を、起動の直後に `--log-dir` の下の `running.json` へ書き、終わったら消す。(1) より前に `ndf route lint` が止められて suite が残っても、次に `ndf route lint` を打ったときに、`running.json` の組が残っていれば止めてから始める（`process_group.stop_detached_group`）。そのため、再開した検査が前の suite と同時に動くことは無い |
| 打つ順と、上限を超えた suite の打ち直し | 次の順に打つ。(1) 止める suite を設定の順にすべて 1 回ずつ打つ。(2) 期限の内で、上限を超えた止める suite だけを設定の順に 1 回だけ打ち直す。(3) その後、残りの時間で止めない suite を設定の順に 1 回ずつ打つ。止めない suite は打ち直さない。打ち直しの上限は 1 回目と同じ秒数（期限までの残りが短ければ残り）である。打ち直しの結果（通った・落ちた・超えた）をその suite の結果とし、`items` のその suite に `retried: true` と 1 回目の `seconds` を残す。マシンが一時的に混んだだけなら、ここで通って先へ進む |
| 出力（上限を超えた） | 打ち直しでも時間の上限を超えた suite が 1 本でもあれば、`status: stopped`、`cause.kind` が `check_timeout`。ほかに落ちた suite があっても、`check_timeout` を `check_failed` より優先する（直す worker が直しても、上限を超えた suite は通らないため）。`summary` に上限を超えた suite の名前・使った上限の秒数・上げ方（設定の `test.lint_suite_seconds`）を書き、落ちた suite があれば並べる。ただし、全体の残りに合わせて縮めた上限で時間切れになった suite か、期限で打たなかった止める suite があるときは、上げ方の代わりに全体の上限（下の「ステップ全体の時間」）を案内する。`metrics.timed_out_suites` に上限を超えた suite の名前を入れる |
| 失敗の形 | 設定を読めない: `invalid`（終了コードは `contracts/exit_codes` の `invalid`）。suite が 1 本も無い: `ok`（「静的解析の suite が無い」。プランを組む側が外すので通常は打たれない） |
| 走らせ方 | `command` を作業場所でシェルのコマンドとして打つ。新しいプロセスグループとして起動する（cross-refactoring の検証と同じ `ndf.testing.slots.run_command`）。`run_command` はテストのスロットを重い処理にだけ取らせ、重さの判定（`ndf.testing.weight.classify`）は `kind` が `lint` の suite を除いて見る。そのため静的解析の suite はスロットを取らず、スロットの同時の数とメモリの見張りの対象にならない。cross-refactoring の検証の静的解析も今は同じ扱いである。静的解析はこのリポジトリで 10 本の合計 18.1 秒と軽く、1 つのプランは suite を 1 本ずつ打つので、同時に動く suite は並行する単位のプランの数までにとどまる。上限は suite 1 本ごとに、設定の `test.lint_suite_seconds` があればその秒数、無ければ `contracts/limits/route.lint.json` の秒数（決定 4）。超えたらプロセスグループごと止め、その suite を上限超過として記録して次の suite へ進む |
| テストのための差し替え | コマンドを起動する関数（既定は `ndf.testing.slots.run_command`）と、上限の秒数を引数で受ける。テストは起動する関数を、決めた終了コードを返すか `subprocess.TimeoutExpired` を送る関数に差し替える。子のプロセスを起動せず、実際の時間も待たない |
| 走らせられない suite | 終了コード 127（コマンドが見つからない）の suite は落ちたとせず、`skipped` として残して次へ進む（決定 3） |
| 互換性 | 新しいサブコマンドで、既存の `ndf route test`・`ndf route repeat` の引数と結果 JSON の形は変えない |

### `ndf route repeat` の原因のキー

| 項目 | 変える前 | 変えた後 |
| --- | --- | --- |
| キー | `[種類, 落ちたテストの集まり]` | 結果の `metrics.failed_suites` が空でなければ `[種類, 落ちたテストの集まり, 落ちた suite の集まり]`。空ならこれまでと同じ形 |
| 上限で止まるときの `summary` | `同じ原因が N 回続いた（上限 M）: <キー>` | 同じ文。キーに suite の名前が入るため、停止理由に落ちた suite の名前が載る（受け入れ条件 4） |

### 実装のプランのステップ

| ステップ | 打つもの | ルート |
| --- | --- | --- |
| `lint` | `ndf route lint --result {state_dir}/lint.json --log-dir {state_dir}/lint-logs --causes-log {state_dir}/lint-causes.jsonl` | 通れば `push`。`check_failed` なら `lint-repeat`。`check_timeout` へのルートは持たず、停止理由の種類の定義（`contracts/causes/check_timeout.json` の `route: human`）のとおり人へ戻る |
| `lint-reviewed` | `lint` と同じ | 通れば `push-reviewed`。`check_failed` なら `lint-repeat-reviewed`。`check_timeout` は `lint` と同じ |
| `lint-fixed` | `lint` と同じ | 通れば `push-fixed`。`check_failed` なら `lint-repeat-fixed`。`check_timeout` は `lint` と同じ |
| `lint-repeat`・`lint-repeat-reviewed`・`lint-repeat-fixed` | `ndf route repeat --result {state_dir}/lint.json --log {state_dir}/lint-causes.jsonl` | 同じ原因の続きが上限の内なら、それぞれ `lint-fix`・`lint-fix-reviewed`・`lint-fix-fixed`。上限を超えたら `fix_limit` で止まる |
| `lint-fix`・`lint-fix-reviewed`・`lint-fix-fixed` | `{{worker}} lint-fix`（作業の種類は 3 つとも `lint-fix`） | それぞれ、落ちた静的解析のステップ `lint`・`lint-reviewed`・`lint-fixed` へ戻る |

直した後は、落ちた静的解析のステップへ戻り、元の push へ進む。`lint-reviewed` で落ちて直したコミットは、`push-reviewed` の後の `review-head` がレビューした HEAD と違うと見て `review` へ戻す。`lint-fixed` で落ちて直したコミットは、CI の後の `head-reviewed` が同じく `review` へ戻す。どちらの確かめも、これまで CI の修正のコミットに使っていたものである。

既にあるステップの行き先は、次の表のとおり `impl.json` の側だけで変える。共有のステップ（`parts/steps.json`）の `next: push` は変えない。`impl.json` の各ステップに `"next": "lint"` などを書いて上書きする。`base-merge` は既に `{"use": "base-sync", "id": "base-merge"}` の形で使っているので、そこへ `next` を足す。

| ステップ | 変える前の行き先 | 変えた後の行き先 |
| --- | --- | --- |
| `base-merge`・`base-sync`・`fix-base`・`fix-push`・`ci-fix-lint-before-review`・`ci-local-before-review` | `push` | `lint` |
| `review` の後・`mark-unresolved` | `push-reviewed` | `lint-reviewed` |
| `ci-local` | `push-fixed` | `lint-fixed` |

CI テストの設定では `ci-local-before-review` と `ci-local` が外れる。外れたステップへ向かうルートは、外れたステップの行き先へ付け替わる。そのため `ci-fix-before-review` は `lint` へ、`ci-fix` は `lint-fixed` へ向かう。

## 処理の流れ

```mermaid
sequenceDiagram
  participant P as 実装のプラン
  participant L as ndf route lint
  participant S as 設定 .ndf/project.json
  participant R as ndf route repeat
  participant W as lint-fix の worker
  P->>L: push の前に打つ
  L->>S: kind が lint の suite を読む
  loop suite ごと（設定の順）
    L->>L: command を上限つきで打ち、出力を lint-logs へ
  end
  alt すべて通った（127 は skipped）
    L-->>P: ok
    P->>P: push
  else 打ち直しでも時間の上限を超えた suite がある（超えた suite は 1 回だけ打ち直す）
    L-->>P: check_timeout（timed_out_suites）
    P->>P: 直さずに止まり、人へ戻る
  else 1 本でも落ちた
    L-->>P: check_failed（failed_suites）
    P->>R: 同じ原因の続きを数える
    alt 上限を超えた
      R-->>P: fix_limit（キーに suite の名前）
    else 上限の内
      P->>W: lint.json と出力を読んで直し、コミット
      W-->>P: 完了
      P->>L: もう一度打つ
    end
  end
```

## 非機能の実現方式

| 大項目 | 要求の条件 | 実現方式 | 確かめ方 |
| --- | --- | --- | --- |
| 性能・拡張性 | push の前に足す待ちは、設定の静的解析の suite を走らせる時間だけにし、ほかの待ちを足さない。待ちの上限の値は、このリポジトリで suite をすべて走らせて測った時間をもとに設計で決める | 静的解析のステップは設定の suite の `command` を 1 回ずつ順に打つだけで、ほかの処理を足さない。2026-12-01 にこのリポジトリの 10 本をすべて打った実測は合計 18.1 秒（最長は `runtime-plugin-validate` の 7.2 秒）。通常の待ちはこの合計に収まる。修正の無いレビューの後のように、同じ内容で既に通っていれば suite を打たないので、この待ちは足されない（決定 8）。suite 1 本ごとの上限 120 秒（最長の実測の約 16 倍）は、止まった検査を打ち切るための安全弁で、待ちの目標ではない。上限を超えた suite は 1 回だけ打ち直すので、10 本がすべて上限まで止まったときの最大は 2400 秒（120 秒 × 10 本 × 2 回）になる。これは検査が止まった異常のときだけ起きる。どの場合も、ステップ全体の上限は 3600 秒である。この設計では、`ndf route lint` が suite に渡す上限を、起動から 3570 秒の時点までの残り時間に縮める。3570 秒は suite を打ってよい期限で、結果を返す期限ではない。3600 秒までの残りの 30 秒（取り置き）は、打ち切った suite の停止と回収の猶予（10 秒）と、CLI の起動と結果の書き出し（20 秒）に使う | このリポジトリで単位の PR のプランを流し、`lint.json` で次の 2 つを見る。両方を満たせば合格とする。(1) `metrics.seconds` から `items` の `seconds` の合計を引いた差が 1 秒以内（ステップが suite の実行のほかに待ちを足さない）。(2) `metrics.seconds` が 36.2 秒（実測の合計 18.1 秒の 2 倍。マシンの混み具合の揺れの分）以内。上限で止まることは、テスト設計の「決定 4」の行の範囲テストで見る |
| 性能（CI との比較） | 手元で静的解析を走らせる時間が、CI が同じ静的解析の結果を返すまでの時間より短い（受け入れ条件 10） | 手元で打つのは範囲の限られた静的解析だけで、テストは CI に任せる（決定 1・決定 9）。手元は CI の起動とランナーの準備を待たない。2026-12-02 の実測では、手元で 10 本を順に打った合計が 12.4 秒、CI は push から同じコマンドのステップがすべて終わるまで最短 29 秒・中央値 39 秒・最長 131 秒（直近 20 回）だった。この CI の値は push から数えた時間である。条件 10 の確かめでは、CI の時間を実行が作られた時刻から数えた下限として使う（決定 9 の「条件 10 の確かめ方」の 3）ので、この値より短く出る。手元のほうが遅い suite は push の前に打たず、CI に任せる（決定 9） | 最後の単位の最初の push の前に、その単位の worker が手元で `ndf route lint` を 1 回打って計時し、決定 9 の選び方で選んだ、マージ済みの単位の PR の CI の実行と比べる（決定 9 の「条件 10 の確かめ方」）。CI の終わりは待たない。値と判定は計測の記録のファイル（`issues/issue-5007-criterion10.md`）に書く。手元が CI の下限より短ければ「マージ前」で記録する。そうでないときと比べられないときは、理由と未確認をファイルに書いて「リリース後」で記録し、リリース後テストで確かめ直す。どの判定でもマージは止めない。手元のほうが遅い suite は、決定 9 の確かめを経て `test.lint_ci_only_suites` に挙げる |
| 運用・保守性 | 静的解析が落ちたとき、プランの進行の記録とステップの結果に、落ちた suite の名前と出力の場所が残る | プランの実行が進行の記録へ残すのは、ステップの結果 JSON の `summary` と停止理由の種類だけである。そこで `summary` に、その回の番号つきのディレクトリ（`{state_dir}/lint-logs/<番号>`）と落ちた suite の名前を書く。そのディレクトリに、suite ごとの出力のファイルと結果 JSON の写しを残し、静的解析が通るまで消さない。通った回に、その回のほかのディレクトリを消すので、残るディレクトリはプランごとに 1 つに収まる。結果 JSON の `items` には suite ごとの名前・コマンド・終了コード・出力のファイルを載せる | 落ちる suite を持つ設定で `ndf route lint` を 2 回打ち、2 回目の後も 1 回目のディレクトリに出力と結果 JSON が残ること、`summary` がそのディレクトリを指すことを見る。続けて通る設定で打ち、通った回のディレクトリだけが残ることを見る |

## 決定の記録

### 決定 1: 3 つの push のどれにも同じ静的解析を当てるため、push の直前に静的解析のステップを置き、落ちたときに直す輪を push ごとに持つ

- **質問**: 静的解析を、実装のプランのどこで、どの push の前に走らせるか。落ちて直した後に、どこへ戻すか
- **選んだ案**: `push`・`push-reviewed`・`push-fixed` の直前に `lint`・`lint-reviewed`・`lint-fixed` を置く。落ちたときに数えて直す輪（同じ原因の続きを数えるステップと、直す worker のステップの組）は push ごとに 1 組持ち、直した後は落ちた静的解析のステップへ戻して元の push へ進める。`fix-push`・`fix-base`・`base-sync`・`ci-fix-lint-before-review`・`ci-local-before-review` の行き先は `lint` にする。この上書きは `impl.json` の側に書き、共有のステップの行き先は変えない。マージ先のブランチを取り込むステップ（`base-merge`）の後に置き、CI が見るマージ後の内容を確かめる
- どの push へ戻すかと、直したコミットをレビューし直すかは、別に決める。戻す先は輪の組で決める。レビューし直しは、既にある `review-head`（`push-reviewed` の後）と `head-reviewed`（CI の後）が、レビューした HEAD と今の HEAD を比べて決める
- 採らなかった案: push のステップの中で静的解析を打つ（落ちたときに直す worker へ分ける経路を、プランのルートで表せない）
- 採らなかった案: 輪を 1 組にし、直した後はどこで落ちても `lint` → `push` へ戻す。`lint-reviewed`・`lint-fixed` で落ちて直すたびに、PR の照会（`pr`）とレビューの前の CI（`ci-before-review`）を通り直す。その後のレビューは、輪を分けても `review-head`・`head-reviewed` が掛けるので減らない。減らないのに、CI の待ちと PR の照会が落ちるたびに 1 回ずつ増える
- 採らなかった案: `.githooks/pre-push` のような git の hooks で走らせる。AI の worktree で hooks を有効にする課題は #4300 が扱う。また hooks の拒否は `fix-push` が直す経路に入り、落ちた suite の名前を結果 JSON に残せない
- **代償**: 直す輪のステップ（続きを数えるステップと直す worker のステップ）は、輪を 1 組にする案なら 2 本だが、この案では 3 組で 6 本になる。輪の共有のステップの定義（`lint-repeat`・`lint-fix`）は 2 つのままで、静的解析のステップ `lint` と同じく、`impl.json` が `id` と行き先を上書きして 3 回使う。`fix-push` は、これまでどおりすべての push の拒否を受けて `lint` → `push` へ戻すので、`push-reviewed`・`push-fixed` の拒否を直した後は `pr` と `ci-before-review` を通り直す（これまでの `fix-push` と同じ経路）
- 作り方: 自前で作る
- 比べた候補: STD1 / PRD1 / LIB1 / LIB2
- 根拠: Value 3「判断の要らない手順（待ち・集計・検査・記録・整形・起動の組み立て）は仕組みが進めるので、結果が実行ごとにばらつかない」・Value 5「課題を指してから本番へ届くまでの時間が短い」（MVV バージョン 11）。STD1

### 決定 2: CI と同じ判定を手元で得るため、`scope_command` で範囲を絞らず suite の `command` を全体で走らせる

- **質問**: push の前の静的解析を、変えたファイルの範囲（`scope_command`）に絞るか、全体（`command`）で走らせるか（要求の未決 1）
- **選んだ案**: `command` を全体で走らせる。このリポジトリの 10 本を全体で打った実測は合計 18.1 秒（2026-12-01）で、範囲を絞って縮む時間は数秒にとどまる
- 採らなかった案: 変えたファイルを `scope_command` の `{paths}` へ入れる。CI は全体で打つため、変えていないファイルに現れる落ちを手元で見逃し、CI の往復が残る（コントラクトの指紋の不一致・行数の上限など）。`scope_command` を持たない suite は結局全体で打つ
- **代償**: suite の多いリポジトリや遅い静的解析を持つリポジトリでは、push の前の待ちが範囲を絞るより長い
- 根拠: Value 2「役に立たない繰り返し（同じ指摘の出し直し、指摘の無いレビューの追加）に費用を使わない」・Value 5「課題を指してから本番へ届くまでの時間が短い」（MVV バージョン 11）

### 決定 3: 手元の環境の不足で push を止めないため、終了コード 127 の suite は飛ばして記録する

- **質問**: 手元で走らせられない suite（外部の CLI が要るものなど）をどう扱うか（要求の未決 3）
- **選んだ案**: 終了コード 127（シェルがコマンドを見つけられない）の suite は落ちたとしない。`skipped` として理由とともに結果 JSON に残し、次の suite へ進む。判定は CI に任せる
- 採らなかった案: 落ちたとして数える（直す worker は環境に CLI を入れられず、上限で止まって人へ戻るだけになる）
- 採らなかった案: suite に「手元で走らせない」の印を設定へ足す（設定の `test.suites` の形を変えない要求の制約に反する）
- **代償**: 127 で終わる suite の落ちは、これまでどおり CI で初めて分かる
- 根拠: Value 4「テストのコマンド・起点のブランチ・配布の手段・言語・ランタイム・課題の置き場が違っても、設定か引数を渡せば同じ工程が使える」（MVV バージョン 11）

### 決定 4: 止まった検査で待ち続けないため、suite 1 本ごとに 120 秒の上限を置く

- **質問**: 静的解析の待ちの上限を、どの単位で、どの値にするか（要求の未決 2）
- **選んだ案**: 上限は suite 1 本ごとに置き、既定の値は新しい上限の設定 `contracts/limits/route.lint.json` の 120 秒にする。利用先は設定の `test.lint_suite_seconds`（秒）でこの値を上書きできる。超えた suite はプロセスグループごと止める。超えた止める suite は、止める suite をすべて 1 回ずつ打った後、止めない suite より先に 1 回だけ自動で打ち直す。止めない suite は打ち直さない。打ち直しでも超えたら、ステップは停止理由 `check_timeout` で止まり、直す worker へ回さずにその回で人へ戻る。`summary` には上限を超えた suite の名前と、`test.lint_suite_seconds` で上限を上げられることを書く
- ステップ全体は、プランの既定の上限（`supervise.run-step` の 3600 秒）で打ち切られる。`test.lint_suite_seconds` を上げると、suite 1 本ごとの上限より先にこの上限に当たりうる。そこで `ndf route lint` は、suite を打ってよい期限を決め、suite に渡す上限をその期限までの残りに縮める。期限は、同じ上限の設定から読んだ全体の秒数から取り置きの 30 秒を引いた時点で、既定では起動から 3570 秒である。この期限は suite の実行の枠で、結果を返す期限ではない。期限から全体の上限 3600 秒までの取り置きは、打ち切った suite の停止と回収の猶予（10 秒）と、CLI の起動と結果の書き出し（20 秒）に使う。suite を打つたびに、suite の上限を期限までの残りに縮める。残りが無くなれば、まだ打っていない止める suite を打たずに `check_timeout` で止まる。止めない suite は止める suite の後に打つので、止める suite の時間を使わない。それでも外側の上限で止められたときに備え、SIGTERM を受けたら動いている suite のプロセスの組を止めてから終わる
- 採らなかった案: ステップ全体の合計に上限を置く（どの suite が待たせたかを結果に残しにくく、上限に当たると残りの suite の合否が分からない）
- 採らなかった案: テストの上限 `test-run.test`（900 秒・実測の 3 倍）を使う。静的解析の実測は最長 7.2 秒で、900 秒は止まった検査を見つけるには長すぎる
- 採らなかった案: 上限を超えた suite を `check_failed` として直す worker（`lint-fix`）へ回す。worker は検査の速さを変えられないので、起動は役に立たない。同じ原因の上限（2 回）で止まるまでに、worker の起動が最大 2 回、上限までの待ち（既定 120 秒）が 3 回増える
- 採らなかった案: 上限を NDF の上限の設定だけに持たせる。実測で 120 秒を超える静的解析（型検査など）を持つ利用先では、その suite が毎回上限を超えて止まる。NDF の上限の設定を書き換えるまで、単位の PR を push できなくなる
- 採らなかった案: 上限を超えた回にすぐ止めて、打ち直しを人に任せる。マシンが一時的に混んだだけでも単位の PR のプランが止まり、利用者が打ち直しを指示するまで push へ進まない。Value 1「ワークフロー上の課題（再起動・告知・確認）で、利用者に操作を求めない」に反する
- 採らなかった案: プランの打ち直し（ステップの `retry`）で `ndf route lint` 全体を打ち直す。上限を超えていない suite も打ち直すので、待ちが長くなる
- 採らなかった案: 上限を超えた suite を `skipped` として記録する。止まった検査と遅いだけの検査を見分けられず、本当に止まった検査の落ちを手元で見逃す
- 採らなかった案: suite ごとに上限のキーを足す。設定の `test.suites` の形を変えない要求の制約に反する。上書きのキーは、suite の中でなく `test` のセクションに 1 つ置く。前例は、cross-refactoring の手元の検証の上限を上書きする `test.local_total_minutes` である
- **代償**: 上書きの値は suite ごとに分けず、すべての静的解析の suite に同じ 1 つの値を当てる。そのため、遅い suite が 1 本あるリポジトリで値を上げると、ほかの suite の上限も同じだけ延びる。また、上限を超えた suite は打ち直しの分だけ待ちが延びる（1 本あたり既定で最大 120 秒）。実測で常に 120 秒を超える suite を持つ利用先では、打ち直しでも超えてプランが止まり、人が停止理由を読んで上書きのキーを書くまで進まない
- 根拠: Value 1「ワークフロー上の課題（再起動・告知・確認）で、利用者に操作を求めない」・Value 2「費用・時間・繰り返しの上限に当たれば、手を広げずにやめるか縮める」・Value 4「テストのコマンド・起点のブランチ・配布の手段・言語・ランタイム・課題の置き場が違っても、設定か引数を渡せば同じ工程が使える」（MVV バージョン 11）

### 決定 5: プランを組む時点と走らせる時点で役割を分けるため、suite の有無は組む時点、suite の中身は走らせる時点の設定から読む

- **質問**: 走らせるコマンドの一覧を、プランを組む時点でプランに書き込むか、ステップを打つ時点で設定から読むか
- **選んだ案**: プランを組む時点では「静的解析の suite が 1 本以上あるか」だけを読み、無ければ静的解析のステップを外す。読む設定は、プランを流す作業場所（単発では `repo`、工程の単位では単位の作業場所）の設定である。コマンドの一覧は `ndf route lint` が打つ時点の作業場所の設定から読む
- 単位の再開で流し直す始まりは、設定から決めずに、組んだプランから決める。再開の判定（`units_flow.resume_of`）は「手元のテストから流し直す」とだけ返し、プランを流す処理が、組んだプランにある最初のステップを `test`・`lint`・`push` の順に選ぶ。これまで、再開の判定はスプリントの作業場所の設定から手元のテストの有無を読んでいた。単位の作業場所と設定が違うと、プランに無い `test` から始めようとして止まりえた。この選び方なら、静的解析の有無でも手元のテストの有無でも、プランに無いステップから始めない
- 採らなかった案: 組む時点でコマンドをプランへ書き込む。単位の PR のブランチが設定の suite を足し外ししたとき、CI はブランチの設定で打つのに、手元は古い一覧で打つ。#4883 は実装の途中で `markdown-link-check` を外した
- 採らなかった案: 再開の判定にも静的解析の有無を渡す。スプリントの作業場所と単位の作業場所の設定が違うと、静的解析を飛ばして push するか、プランに無い `lint` から始めようとして止まる
- **代償**: プランのファイルを見ても、走らせるコマンドは分からない。結果 JSON の `items` で見る。組む時点に suite が 1 本も無いプランは、実装の中で最初の suite を足しても静的解析のステップを持たない。その単位の PR の静的解析は、これまでどおり CI で確かめる
- 根拠: Value 3「同じ操作を打ち直しても、結果は 1 回打ったときと変わらない」・Value 4（MVV バージョン 11）

### 決定 6: 停止理由に落ちた suite を載せるため、同じ原因のキーへ落ちた suite の名前を足す

- **質問**: 静的解析の落ちの「同じ原因」を何で見分け、上限で止まったときの停止理由に suite の名前をどう載せるか
- **選んだ案**: `cause_key` が結果の `metrics.failed_suites` を読み、空でなければ 3 つ目の要素としてキーへ足す。空のときはこれまでと同じキーにし、手元のテストと CI の落ちの数え方を変えない
- 採らなかった案: 落ちた suite の名前を `metrics.failed_tests` に入れる。テストの id として読む処理が、suite の名前をファイルとして扱う（`ndf route test --failed-from`・CI の落ちの範囲の組み立て）
- 採らなかった案: 停止理由の種類を `check_failed` でなく新しい種類にする。停止理由の種類の定義（`contracts/causes/check_failed.json`）では、`check_failed` の意味は「テスト以外のチェック（静的解析・文書の検査・PR の本文の検査）が落ちた」で、静的解析の落ちにそのまま当たる。要求仕様書の失敗の集計の表は、CI の結果を読むステップが返した `check_failed` を「push の後の CI が落ちた」とまとめて数えたもので、この定義とは別の見出しである
- **代償**: 原因のキーの形が 2 通りになる
- 根拠: Value 1「AI が決められないことは、理由と根拠を添えて人へ戻ってくる」（MVV バージョン 11）

### 決定 7: CI で落ちても PR を止めない静的解析を手元でも止めない選択を残すため、設定に「止めない suite」の名前の並びを置く

- **質問**: 必須のチェックに入っていない CI のジョブに結んだ静的解析が手元で落ちたとき、push を止めるか
- **選んだ案**: 既定では、`kind` が `lint` の suite はすべて落ちれば push を止める。設定の `test.lint_advisory_suites` に名前を挙げた suite は、走らせて結果を `items` に残すが、落ちても上限を超えても push を止めない。落ちた名前は `metrics.advisory_failed_suites` と `summary` に載せる
- これまで、CI の結果の待ち（`ndf ci watch`）は `--required` に挙げたチェックの落ちだけを失敗としていた。必須でないジョブの静的解析が落ちても、単位の PR は止まらず、直す worker も起動しなかった。この選択を利用先が手元でも保てるようにする
- 採らなかった案: suite の `ci_jobs` を必須のチェックの名前と突き合わせ、必須に結ばれた suite だけを止める検査にする。`ci_jobs` はワークフローのファイルとジョブを指し、必須のチェックの名前とは形が違う。突き合わせるにはワークフローのファイルを読んでジョブの表示名を解く必要があり、表示名に式を使うワークフローでは決まらない
- 採らなかった案: suite の中に「止めない」の印を足す。設定の `test.suites` の形を変えない要求の制約に反する。上書きのキーは決定 4 の `test.lint_suite_seconds` と同じく `test` のセクションに置く
- 採らなかった案: 必須でない静的解析も既定で止めない。どの suite が必須に結ばれているかを NDF が決められないので、既定で止めないとすべての静的解析が止めない扱いになり、push の前に通す意味が無くなる
- **代償**: 必須でない静的解析が落ちたままのリポジトリは、名前を `test.lint_advisory_suites` に書くまで、単位の PR がその suite を直しに行くか、同じ原因の上限で止まる。止まったときの停止理由に suite の名前が載るので、書くべき名前は分かる
- 根拠: Value 4「テストのコマンド・起点のブランチ・配布の手段・言語・ランタイム・課題の置き場が違っても、設定か引数を渡せば同じ工程が使える」（MVV バージョン 11）

### 決定 8: 修正の無いレビューの後に同じ検査を繰り返さないため、同じ内容で通った結果を使う

- **質問**: `lint` が通った後、内容が変わらないまま `lint-reviewed` に来たとき、suite を打ち直すか
- **選んだ案**: 打ち直さない。`ndf route lint` は、結果が `ok` の回に、照らし合わせる鍵（HEAD の木の id・上限の秒数・suite の名前とコマンドの並び）とその回のディレクトリを印のファイルに残す。作業場所に未コミットの変更が無く、鍵が印と一致し、今の設定で止める suite が、印の回の `lint.json` の `items` ですべて通ったか、コマンドが見つからずに飛ばした（`skipped_by: not_found`）なら、suite を打たずに `ok` を返す。木の id で比べるので、コミットが変わっても内容が同じなら使う
- suite ごとの結果は印に写さない。結果の正本は回のディレクトリの `lint.json` で、印はそれを指すだけにする。合格を使う回に読むファイルは 1 つ（`lint.json`、このリポジトリで 10 件の `items`）増えるだけなので、写しを置いて読む時間を縮める理由が無い
- 止めるかどうかは、印を書いた時の設定でなく、使う時の設定で判定し直す。止める扱いへ戻した suite が前の回で落ちたか、上限を超えたか、全体の期限で打たれなかった（`skipped_by: budget`）なら、合格を使わずに打つ。コマンドが見つからずに飛ばした suite（終了コード 127、`skipped_by: not_found`）は、走った回の判定（決定 3）と同じく合格を妨げない
- 回のディレクトリは、結果が `ok` の回に、その回（合格を使った回では印の回）のほかを消して 1 つにする。印が指す回のディレクトリは、印と一緒に残る（入出力のコントラクトの「回のディレクトリの片付け」）
- 採らなかった案: HEAD のコミットの id で比べる。マージ先の取り込み直しなどで内容が同じままコミットだけ変わると、使えない
- 採らなかった案: プランのステップで印を比べ、`ndf route lint` を起動しない。比べる処理をシェルの文で `impl.json` に書くことになり、suite の一覧と上限の秒数を設定から読む処理を 2 か所に持つ
- **代償**: 印を比べるために、`ndf route lint` の起動 1 回と git の照会 2 回は残る。suite のコマンドが手元の環境（ツールの版など）で結果を変える場合、環境だけが変わったときも前の合格を使う。前の回で飛ばした suite は、その後に CLI を入れても、内容が同じ間は打たない。合格を使った回は止めない suite も打たないので、止めない suite の結果は前の回のものである
- 根拠: Value 2「役に立たない繰り返し（同じ指摘の出し直し、指摘の無いレビューの追加）に費用を使わない」・Value 5「課題を指してから本番へ届くまでの時間が短い」（MVV バージョン 11）

### 決定 9: 手元では範囲の限られた静的解析だけを打ち、手元のほうが遅い検査は CI に任せる。条件 10 は 1 回の計時と終わった CI の実行で確かめ、マージを止めない

- **質問**: 受け入れ条件 10（手元の時間が CI の時間より短い）をどう確かめ、手元のほうが遅かったらどうするか。条件 10 は、2026-12-02 の設計承認ゲートで利用者が求めた。2026-12-03 のゲートで、利用者は次の 2 つを指摘した。計測のために CI の終わりを待つ手順と、手元が遅ければマージを止めて設計へ戻す扱いが、速くするための対応なのに、かえって工程を遅くしている。全体テストは並列で流す CI のほうが速いことが多く、手元が速いのは限られた範囲を検査するときに限られる（ https://github.com/devbasex/ai-plugins/pull/5074 ）
- **実測と過去の事例**: このリポジトリの値で、利用者の示した傾向を確かめた。傾向は合っていた

  | 検査 | 手元 | CI | 速いほう |
  | --- | --- | --- | --- |
  | 静的解析 10 本（この設計が手元で打つもの） | 合計 12.4〜18.1 秒（2026-12-01・02 の実測、1 本ずつ順に打つ） | push から、同じコマンドを打つステップがすべて終わるまで、最短 29 秒・中央値 39 秒・最長 131 秒（2026-12-02、直近 20 回の push）。下の「条件 10 の確かめ方」の 3 は実行が作られた時刻から数えた下限なので、これより短く出る | 手元 |
  | 全体テスト（pytest） | 356.7〜395.8 秒（[cross-refactoring-init-test-and-phase-windows.md](../docs/specifications/cross-refactoring-init-test-and-phase-windows.md)・[cross-refactoring-implementation-window-and-readopt.md](../docs/specifications/cross-refactoring-implementation-window-and-readopt.md)）。ほかのレーンと重なると最大約 51 分（[cross-refactoring-implementation-budget.md](../docs/specifications/cross-refactoring-implementation-budget.md)） | 6 分割で並列に流し、実行の作成から完了まで中央値 333 秒・最短 274 秒・最長 551 秒（2026-12-03、`pytest.yml` の pull_request の成功した直近 30 回） | CI |

  手元でテストを打たない宣言（`test.ci.only`）も、この傾向から入れた。並列のレーンが手元でテストを同時に打つと、8 コアの負荷が 30〜60 になり、検査の工程が何時間も延びていた（[ndf-ci-only-tests.md](../docs/specifications/ndf-ci-only-tests.md)）。DB を使う Web アプリのように、テストの前にコンテナの起動が要るリポジトリでは、手元のほうがさらに遅くなりやすい
- **選んだ案**: 手元で打つのは、範囲の限られた静的解析（`kind: lint` の suite）だけにする（決定 1）。このリポジトリでは、`test.ci.only` に従ってテストの suite を CI で実行する。`test.ci.only` がないリポジトリでは、既存の手元のテストを引き続き実行する（受け入れ条件 6・8）。条件 10 は、マージを止める計測でなく、1 回の計時の記録で確かめる。比べられないときや手元が速いと言い切れないときは、理由と未確認であることを記録し、確かめをリリースの後へ回して工程を進める。手元のほうが遅かった検査は、手元で速くする方法を探さず、CI に任せる
- **条件 10 を確かめる時機と担当**: 最後の単位「実装のプランの静的解析のステップ」の Task 8 として、その単位の worker が、単位の最初の push の前に 1 回だけ確かめる。最後の単位は前の 2 つの単位のマージの後に始まるので、この時点で `ndf route lint` は作業場所で動き、前の 2 つの単位の PR の CI は終わっている。そのため CI の終わりを待たず、測るための push もしない。設定の変更（下の「手元のほうが遅い検査を CI に任せる」）も、最初の push に載せられる。最初の push の後（レビューの指摘や CI の失敗を直す間）は測り直さない。ただし、直したコミットが計測の対象を変えたときは、「マージ前」の記録をそのまま残さない。計測の対象を変えるコミットとは、`.ndf/project.json` の `test` のセクションか、静的解析の suite のコマンドが打つファイル（このリポジトリでは `scripts/` の下と `plugins/ndf/bin/ndf`・`plugins/ndf/src/ndf/core/route/lint.py`）を変えるコミットである。そのときは、直した worker が計測の記録のファイルに、最初の測定値を残したまま、計測の後に変えたコミットとファイルを書き足す。条件 10 の区分は `--post-release 10` で記録し直し、リリース後テストで確かめ直す。確認の記録は条件ごとに 1 行なので、記録し直すと「マージ前」の行は「リリース後」に置き換わる。条件 10 をこの単位に割り当てるので、記録はほかの条件と同じく単位の受け入れ条件の確かめで書かれ、スプリントの PR を作る処理（`units_criteria.all_recorded`）が記録の無さで止まることは無い
- **条件 10 の確かめ方**: 次の 4 つを行う
  1. **手元を 1 回測る**: 単位の作業場所で、作業場所の `plugins/ndf/bin/ndf route lint` を打ち、起動から終了までを外から計時する。PATH の `ndf` は導入済みの版で、`ndf route lint` を持たないためである。この 1 回は、実装計画の完了の定義にある手動確認（`lint.json` の `items` が設定の静的解析の suite と一致すること）と兼ねる。そのため、引数はプランの `lint` ステップと同じにし、`--result`・`--log-dir`・`--causes-log` には手動確認用の一時ディレクトリの中のパスを渡す。動いているプランの保存先を渡すと、そのプランの検査の結果と原因の記録を上書きするためである。手動確認と計測は、この 1 回の `lint.json` を両方に使い、別々に打たない。使える回は、次の 2 つを満たす回だけである
     - 結果 JSON の `status` が `ok` で、`metrics` の `reused` が偽、`timed_out_suites`・`skipped_suites`・`unrun_suites` が空である。飛ばした suite がある回は、検査の一部しか打っていない短い時間になるためである
     - suite ごとの出力（`items` の `log`）に、suite が中の検査の一部を飛ばした跡が無い。suite のスクリプトは、手元に無いツールの検査を飛ばしたまま成功で終わることがあり、その回は CI より少ない検査の時間になるためである。このリポジトリでは、`runtime-plugin-validate`（`scripts/validate-runtime-plugins.sh`）の出力に `claude CLI not found; skipped claude plugin validate` がある回が当たる。CI は同じワークフローで Claude Code の CLI を入れてから打つ

     1 つ目を満たさない回に限って、1 回だけ測り直す。測り直しも使えないときと、2 つ目を満たさないときは、手順 4 の「比べられない」にする。2 つ目は手元の環境で決まり、測り直しても変わらないので、測り直さない。手順 4 の計測の記録のファイルには、飛ばした検査の名前を書く
  2. **比べる CI の実行を 1 組選ぶ**: このスプリントでマージ済みの単位の PR の CI の実行から選ぶ。対象のワークフローは、設定の静的解析の suite が `ci_jobs` で指す `lint.yml`・`script-structure.yml`・`runtime-plugin-validate.yml` である。選び方は次のとおりで、同じ CI の履歴からはだれが選んでも同じ組になる
     - 候補は「単位の PR・head SHA・実行を起こしたイベント（実行の `event`）の組」である。PR の作成で始まる `pull_request` の実行も、その後の push で始まる実行も候補にする。同じ PR と head SHA でも、イベントが違う実行は別の組にする。push と PR の作成は別の時刻に起きるので、混ぜると起点の違う時刻を比べてしまうためである
     - 組を使えるのは、次のすべてを満たすときだけである。(a) 対象のワークフローのそれぞれに、その組の実行がちょうど 1 つあり、それが初回の試行（`run_attempt` が 1）である。同じ組に同じワークフローの実行が 2 つ以上あると、どれが同じ起点か確かめられないので、その組は使わない。(b) 実行がどれも終わっている。(c) 手元で打つ suite と同じコマンドを打つステップが、どれも最後まで動いて成功している。ステップの `conclusion` が `success` で、開始と終了の時刻を持つことで見る。`failure` のステップも使わない。suite のスクリプトは、最初に落ちたコマンドで残りを打たずに終わることがあり（`scripts/validate-runtime-plugins.sh` は `set -e`）、落ちたステップの秒数は検査をすべて打った時間とは限らないためである。`skipped`・`cancelled`・`timed_out` のステップも、途中で止まった時間を検査の時間として使ってしまうので、その組は使わない
     - 使える組が 2 つ以上あれば、組の実行が作られた時刻のうち最も早いものが最も新しい組を選ぶ。測った時点の設定に最も近いためである
     - 使える組が無ければ、待たずに、手順 4 の「比べられない」にする
  3. **CI の時間の下限を求める**: 選んだ組の実行が作られた時刻のうち最も早いものから、同じコマンドを打つステップがすべて終わった時刻までを、CI の時間とする。イベントが起きてから実行が作られるまでの待ちを含まないので、この値は push した人が実際に待つ時間の下限である。イベントの時刻は実行の記録から取れないので、下限のまま比べる
  4. **判定して記録する**: 次の表のとおり判定する。測った値と判定の正本は、単位の PR にコミットする計測の記録のファイル（`issues/issue-5007-criterion10.md`）1 つにする。ファイルには、判定・手元で測ったコミット（作業場所の HEAD）・測った時点の `.ndf/project.json` の `test` のセクションの静的解析の suite の名前とコマンド・手元の起動から終了までの秒数・suite ごとの手元の秒数・選んだ組（単位の PR・head SHA・イベント・ワークフローごとの run ID）・CI の下限の秒数を書く。判定保留のときは、下の「手元のほうが遅い検査を CI に任せる」の suite ごとの手元の下限と CI の上限も書く。判定保留と比べられないときは、理由と「未確認」も書く。受け入れ条件の確認の記録（`ndf loop acceptance record`）には、値を写さずに区分だけを書く。「マージ前」の手段の欄には、このファイルのパスだけを書く。Issue の本文は手で編集しない。記録の書き込みは `ndf loop acceptance record` が Issue ごとの排他の中で行うので、ほかの単位が同じ時期に書いた確認の記録を消さない

     | 判定 | 当てはまるとき | 確認の記録の区分 |
     | --- | --- | --- |
     | 速い | 手元の起動から終了までの秒数が、手順 3 の CI の下限より短い | `--pre-merge 10=issues/issue-5007-criterion10.md`（マージ前） |
     | 判定保留 | 手元の秒数が CI の下限以上。下限より実際の待ちは長いので、遅いとも速いとも言えない | `--post-release 10`（リリース後） |
     | 比べられない | 手順 1 の測り直しも使えない、または手順 2 で使える組が無い | `--post-release 10`（リリース後） |

     手段の欄のある「マージ前」の行は、確かめた条件として数えられる。そのため「マージ前」は、手元が速いと言い切れたときだけに使う。「リリース後」の行は手段の欄を持たず、確かめた条件としては数えられないが、記録のある条件として数えられるので、工程「実装」は止まらない。承認する人は、計測の記録のファイルで条件 10 が確かめ済みかどうかを読める
- **リリース後の確かめ方**: 判定が「判定保留」か「比べられない」だったときは、リリース後テストで条件 10 を確かめ直す。リリースの後の最初のスプリントで、最後の単位の最初の push の前に、手順 1〜3 を導入済みの `ndf route lint` で繰り返す。プランはステップの所要時間を残さず、`lint.json` の `metrics.seconds` は suite を打っていた区間だけなので、通常のプランの記録は使わず、手順 1 のとおり起動から終了までを外から測る。手元が CI の下限より短ければ、リリース後テストの記録に満たしたと書く。判定保留か比べられないなら、理由と「未確認」をリリース後テストの記録に書き、条件 10 を満たしたとはしない
- **手元のほうが遅い検査を CI に任せる**: 判定が「判定保留」のときだけ、suite ごとに、push した人がその suite の結果を受け取るまでの時間を、同じ起点から比べる。手元で遅いと確かめられた suite だけを外し、確かめられない suite は手元に残す。外した suite の落ちは CI の結果まで分からなくなるので、手元のほうが先に結果を返すかもしれない suite を外さないためである。比べる値は次の 2 つで、手元は短めに、CI は長めに見積もる
  - 手元: `ndf route lint` が打ち始めてからその suite の結果が出るまでの秒数の下限。手順 1 の `items` の `seconds` を、打った順（止める suite・打ち直し・止めない suite の順）に、その suite まで足した秒数である。打ち直した suite（`retried` が真）は 1 回目の `first_seconds` も足す。打ち直しの分も、push の前に手元で待つ時間だからである。CLI の起動の秒数は足さないので、実際より短い
  - CI: 選んだ組の head SHA のコミットの時刻（`git show -s --format=%cI <head SHA>`）から、その suite と同じコマンドを打つステップが終わった時刻までの秒数の上限。コミットは push より前に作られるので、push からの実際の待ちより長い

  手元の下限が CI の上限以上の suite だけを「手元のほうが遅い suite」とする。ステップの開始から終了までの秒数だけを比べると、CI でステップが始まるまでの待ちを捨てることになり、手元で先に分かる違反を CI へ回してしまう。手元のほうが遅い suite でも、`test.lint_ci_only_suites` に挙げてよいのは、次の 3 つを確かめた suite だけである
  - (a) その suite の `ci_jobs` が指すジョブと、同じコマンドを打つステップが、ブランチやパスの絞り込み（ワークフローの `on` の `branches`・`paths`、ジョブとステップの `if`）によらず、単位の PR とスプリントの PR のどれでも動く。絞り込みで動かない PR があると、挙げた suite が手元でも CI でも走らない PR ができるためである
  - (b) 手順 2 の組でも、そのステップが動いている
  - (c) push より前に見つける必要のある内容を検査する suite でない。認証情報や公開してはいけない情報を見つける検査は、push の後の CI で見つけても、その時点でリポジトリの閲覧者に届いている。このリポジトリでは `repo-secrets-check`（`scripts/check-repo-secrets.py`）が当たる。`.githooks/pre-push` もこの検査を打たないので、`ndf route lint` が push の前に打つ唯一の場所である

  (a)〜(c) のどれかを満たさない suite は挙げずに、計測の記録のファイルに名前と理由を書く。このリポジトリでは、挙げる名前を Task 8 が `.ndf/project.json` に書き、単位の最初の push に載せる。足した suite は、`ndf route lint` が push の前に打たなくなる。`kind` は `lint` のまま変えないので、次の 3 つは変わらない
  - CI との対応（`ci_jobs`）
  - cross-refactoring の検証（`ndf.domains.crossrefactor.verify`）が `kind: lint` の suite を手元で打つこと。cross-refactoring の検証には、この設定の影響が無い
  - 通常の手元のテスト（`ndf route test`）と hook の guard `full-test` の対象。`test.ci.only` の無いリポジトリでも、足した suite がテストとして手元で走ることは無い

  手元のほうが遅いと確かめられた suite が 1 本も無いときは、suite を外さない。どの suite も手元のほうが先に結果を返すかもしれず、外すと手元で先に落ちを見つける効果を失うためである。このとき全体の差には、手元で 1 本ずつ順に打つことと CI がジョブを並列に走らせることの違いのほか、CLI の起動や結果の書き出しなども含まれ、この計測では切り分けていない。そこで、計測の記録のファイルには「手元のほうが遅い suite は無く、全体の差の原因は未確認」と書き、記録の区分は「リリース後」のままにする。手元で速くする方法（suite を同時に打つなど）は探さない。速くするための対応が、かえって工程を待たせるためである。利用先のリポジトリでも、同じ手順と同じ 3 つの確かめで、手元のほうが遅い suite を `test.lint_ci_only_suites` に挙げる
- 採らなかった案: 単位の PR へ push した異なる 3 つのコミットで、同じ内容を検査した手元と CI の区間を比べ、1 つでも手元が遅ければマージせず設計へ戻す（2026-12-02 の設計）。比べ方は厳密だが、候補の CI の終わりを待つ時間と、マージを止めて設計へ戻る時間が工程に加わる。条件 10 は、手元の検査が待ちを増やさないことを確かめる条件である。確かめのために待ちを増やすのは、目的に反する。また、実測では手元（12〜18 秒）と CI（最短 29 秒）の差が大きく、同じ内容どうしで比べなくても、どちらが速いかは変わらない
- 採らなかった案: 手元の時間だけを固定の秒数（非機能の 36.2 秒）と比べる。CI が速いリポジトリや時期には、固定の秒数に収まっていても CI より遅くなりうる。36.2 秒の確かめは、ステップがほかの待ちを足さないことの確かめとして残す
- 採らなかった案: push のたびに `ndf route lint` が GitHub から CI の所要時間を読み、手元のほうが遅ければ手元の検査を飛ばす。push ごとに GitHub の API の呼び出しが増える
- 採らなかった案: 遅い suite を `kind: lint` から外す。`kind` は `test` と `lint` の 2 値で、省略は `test` と読まれる。外した suite はテストの suite になり、`test.ci.only` の無いリポジトリでは通常の手元のテストに入って、外したはずの遅い検査が手元で走る。cross-refactoring の検証の静的解析からも黙って抜ける。そこで、決定 4 の `test.lint_suite_seconds`・決定 7 の `test.lint_advisory_suites` と同じく、`test` のセクションに名前の並びを置き、push の前の起動だけを外す
- 採らなかった案: CI の時間を、CI の実行が作られた時刻から数えた値で「実際の待ち」として比べ、手元がそれ以上なら遅いとする。この値は実際の待ちの下限で、手元がそれ以上でも、実際の待ちより遅いとは言えない。手元が実際には速いのに遅いと判定し、手元の検査を外してしまう
- **代償**: 比べるのは、このリポジトリの 1 回の計時だけである。マシンが混んでいた回や CI が空いていた回は、その 1 回に表れない。CI の時間は下限なので、差が小さいと「判定保留」になり、条件 10 の確かめはリリースの後へ回る。設定の `test.lint_ci_only_suites` を新しく足すので、設定の形のキーが 1 つ増える。利用先で手元のほうが遅いかは、利用先で同じ確かめ方（手元を 1 回測り、終わった CI の実行と比べる）をすれば分かる（「未確認のまま残ること」）
- 根拠: Value 5「課題を指してから本番へ届くまでの時間が短い」・Value 2「役に立たない繰り返し（同じ指摘の出し直し、指摘の無いレビューの追加）に費用を使わない」・Value 3「判断の要らない手順（待ち・集計・検査・記録・整形・起動の組み立て）は仕組みが進めるので、結果が実行ごとにばらつかない」（MVV バージョン 11）

## 影響と危険

- **働く範囲**: 利用先のリポジトリでも働く。NDF の実装のプランを使うすべてのリポジトリで、設定に静的解析の suite があれば push の前に走る
- **プロジェクトごとに違うもの**: 走らせる静的解析は設定（`.ndf/project.json` の `test.suites`）で受ける。suite 1 本ごとの上限の秒数は設定の `test.lint_suite_seconds` で受け、書かなければ NDF の上限の設定（`contracts/limits/route.lint.json`）の 120 秒を使う。手元のほうが遅い静的解析は、設定の `test.lint_ci_only_suites` に挙げれば push の前に打たない（決定 9）
- **当たるモード**: 実装のプラン（テンプレート `impl`）を流すすべてのモード。設計・確定仕様化・スプリントの PR（テンプレート `pr`）のプランは変わらない
- 壊れうる箇所と扱い
  - ステップのルートの付け替え: 組んだプランのステップとルートを範囲テストで確かめる（テスト設計）。設定は、静的解析の suite が無いものと、CI テストの設定がある・無いものを組み合わせる
  - 単位の経路の `CI_STEPS`: `lint-fixed`・`lint-repeat-fixed`・`lint-fix-fixed` は CI の失敗からしか行かないため、待つチェックが無い単位では外す。外し忘れると、どこからも行かないステップが残る
  - プランの再開: 工程からの起動は、プランを組む値（`local_tests` など）を保存して再開に使う（`ndf.progress.invoke` の `PreparedPlan`）。静的解析の有無も同じ所に持たせ、再開で組んだプランが変わらないようにする。単位の再開で流し直す始まりは、組んだプランにあるステップから選ぶ（決定 5）
  - 保存先の大きさ: 静的解析の回のディレクトリは、落ちている間は 3 つまで、通った回の後は 1 つに収まる。取り下げたプランに残る分も多くて 3 つで、プランの保存先と一緒に片付く。プランの保存先（`progress-work` の下）そのものは、これまでも工程の後に片付ける処理が無く増え続けていた。これは静的解析より前からある問題なので、この設計では扱わず、別の Issue（ https://github.com/devbasex/ai-plugins/issues/5130 ）で片付けの仕組みを決める
  - 版をまたいだ再開: これまでの版が保存した値（`values.json`）と単発のプランの値（`work_values`）は `lint` を持たない。`lint` の無い値は偽として読むので、これまでの版が組んだプランは、版を上げた後も止まった所から続く。偽として読むのは、これまでの版が組んだプランに静的解析のステップが無いからである
  - コントラクトの検査: 共有のステップ・作業の種類・停止理由の種類・上限の設定・設定の形のキーを足すため、`scripts/check-ndf-contracts.py` の検査（指紋を含む）を通す
  - 同じファイルを触る別の変更: `impl.json` と `ndf.core.route` は cross-review の作り直し（#4850）でも変わる。マージ先の取り込みで衝突したら、ステップのルートを本設計の表に合わせて直す

### 代表のリポジトリでの振る舞い

| 代表のリポジトリ | 設定の要点 | 直した後に起きること | この種類で扱えなくなること |
| --- | --- | --- | --- |
| Web サービス（ESLint・Prettier・型検査を CI で走らせるリポジトリ） | `kind: lint` の suite に `npm run lint` などを書いている | 単位の PR の push の前に suite が走り、落ちれば push せずに直す。設計・設計の検査・cross-review・MVV 判定は変わらない | 無し |
| モバイルアプリ（SwiftLint・ktlint を macOS の CI で走らせるリポジトリ） | `kind: lint` の suite に macOS でしか動かない CLI を書くことがある | 手元に CLI が無ければ終了コード 127 で `skipped` として残り、push は止まらない。CLI があれば走る | 無し |
| 業務文書だけ（Markdown の文書だけを持つリポジトリ） | 静的解析の suite が無いか、textlint などの suite を 1 本持つ | suite が無ければプランは今と同じ。あれば push の前に走る | 無し |

### ai-plugins だけの事情

| 値 | 置く所 | 持つ Issue |
| --- | --- | --- |
| 静的解析の suite 10 本（`lint`・`script-structure`・`ndf-contracts` など）と、その実測（合計 18.1 秒） | このリポジトリの `.ndf/project.json` の `test.suites` | #5007 |
| CI テストの設定（`test.ci.only: true`） | このリポジトリの `.ndf/project.json` の `test.ci` | #3473 |

## テスト設計

| 受け入れ条件・不変条件 | どの振る舞いで縛るか | どう壊したら落ちるべきか |
| --- | --- | --- |
| 1. CI テストの設定と静的解析の suite を持つリポジトリで、`push` の前に静的解析のステップがある | その設定で実装のプランを組むと、`push`・`push-reviewed`・`push-fixed` へ向かう通常のルートの直前が `lint`・`lint-reviewed`・`lint-fixed` である | 静的解析のステップを `LOCAL_TEST_STEPS` に入れる、テンプレートから外す |
| 2. 走らせるコマンドが設定の suite の `command` から決まる | `ndf route lint` が設定の `kind: lint` の suite の `command` を設定の順に打ち、`items` に並べる。suite を 1 本足すか外すと `items` もそれに合わせて変わる。`kind: test` の suite は打たない | 一覧をコードに固定する、`kind` を見ずに全 suite を打つ、`scope_command` を打つ |
| 3. 落ちると push せずに直し、走らせ直してから push へ進む | 落ちる suite の設定でプランを流すと、`lint` → `lint-repeat` → `lint-fix` → `lint` の順に進み、通るまで `push` を打たない。`lint-reviewed` で落ちると `lint-repeat-reviewed` → `lint-fix-reviewed` → `lint-reviewed` → `push-reviewed` と進み、`pr`・`ci-before-review` を通らない。`lint-fixed` で落ちると `lint-repeat-fixed` → `lint-fix-fixed` → `lint-fixed` → `push-fixed` と進む | `lint` の `check_failed` のルートを消す、`lint-fix` の行き先を `push` にする、`lint-fix-reviewed`・`lint-fix-fixed` の行き先を `lint` にする |
| 4. 同じ原因が上限まで続くと止まり、停止理由に suite の名前が載る | 同じ suite が続けて落ちた結果を `ndf route repeat` に渡すと、上限を超えた回で `fix_limit` になり、`summary` に suite の名前が入る。落ちた suite の集まりが変われば別の原因として数え直す。`ndf route lint` がすべて通ると `--causes-log` の記録が消え、その後に同じ suite が 1 回落ちても 1 回目として数える | `cause_key` が `failed_suites` を読まない、通ったときに記録を消さない |
| 5. 修正の後の push の前にも同じ静的解析が走る | 組んだプランで、`review`・`mark-unresolved`・`ci-local`（プランから外れたときは `ci-fix`）・`ci-local-before-review`（プランから外れたときは `ci-fix-before-review`）・`fix-push`・`fix-base`・`base-sync`・`ci-fix-lint-before-review` から push へ向かうルートが静的解析のステップを通る。CI テストの設定がある・無いの両方で組む。設計・マージなどほかのテンプレートで組んだプランの `base-sync`・`fix-base`・`fix-push` の行き先は `push` のまま | どれか 1 つの行き先を `push` のまま残す、共有のステップの `next` を `lint` に変える |
| 6. CI テストの設定のないリポジトリでも静的解析が走る | CI テストの設定が無く静的解析の suite がある設定で組むと、静的解析のステップがあり、手元のテストのステップも残る | 静的解析のステップを CI テストの設定のときだけ足す |
| 7. 静的解析の suite が無いリポジトリでは今と同じステップ | suite が無い設定で組んだプランが、静的解析のステップの無いテンプレートから組んだプランとステップ・ルートとも一致する。単発の入口と工程からの入口の両方で一致する | 外すときにルートを付け替えない、片方の入口だけで外す |
| 8. CI テストの設定があれば手元でテストの suite を走らせない | CI テストの設定と静的解析の suite がある設定で組むと、`test`・`test-all`・`ci-local` のステップが無く、`ndf route lint` は `kind: test` の suite を打たない | 静的解析のステップの追加と一緒に手元のテストのステップを戻す |
| 9. 手順書が push の前の静的解析を書き、コマンドを自分で書く手順を求めない | 文言のテストは書かない（リポジトリの決まり）。`development-workflow` と `agents/worker.md` の差分をレビューで見る | — |
| 10. 手元の静的解析の時間が CI の結果がそろうまでの時間より短い | 範囲テストでは縛らない。実際の時間を測って比べるテストは、マシンの速さで合否が変わり、コードの振る舞いを表さないためである。マージの前に、決定 9 の手順で 1 回測って記録する | — |
| 決定 3: 127 の suite は飛ばす | コマンドを起動する関数を、ある suite で終了コード 127 を返す関数に差し替えて打つと、その suite が `skipped` として残り、ほかの suite が通れば `ok` になる（子のプロセスを起動しない） | 127 を落ちとして数える |
| 決定 4: suite ごとの上限 | コマンドを起動する関数を、ある止める suite で `subprocess.TimeoutExpired` を送る関数に差し替えて打つと、次の suite へ進み、止める suite をすべて打った後、止めない suite より先にその suite だけがもう 1 回打たれる（設定の順で止めない suite が先にあっても、打つ順は止める suite・打ち直し・止めない suite）。2 回目も送れば結果が `check_timeout` で止まり、`metrics.timed_out_suites` にその suite が入る。2 回目に 0 を返せば `ok` になり、`items` のその suite に `retried: true` が残る。打ち直しは 1 回だけで、3 回目は打たれない。別の suite が落ちていても `check_timeout` が選ばれる。組んだプランで、静的解析のステップが `check_timeout` へのルートを持たない。差し替えた関数が受けた上限の秒数が、`test.lint_suite_seconds` を書いた設定ではその値、書かない設定では `route.lint.json` の値である（実際の時間を待たない。プロセスグループごと止める処理は既にある `run_command` の責務で、この設計では変えないので、ここでは確かめない） | 上限を渡さずに打つ、設定の上書きを読まない、上限超過を `check_failed` にする、`check_timeout` を `lint-repeat` へ回す、打ち直さずに止める、超えていない suite も打ち直す、2 回より多く打つ |
| 決定 4: ステップ全体の上限 | 全体の秒数を小さくした上限の設定で打つと、差し替えた関数が受ける上限の秒数が、全体の秒数から取り置きを引いた期限までの残りに縮み、残りが無くなった後の止める suite は打たれずに `check_timeout` になる。止めない suite は止める suite の後に打たれ、残りが無ければ打たれずに `skipped` になって、結果は `ok` のまま | 全体の秒数を読まない、取り置きを引かない、残りの時間を超える上限を渡す、設定の順で止めない suite を先に打つ |
| 決定 4: 縮めた上限での時間切れの案内 | 最後の止める suite に渡す上限が残りに合わせて縮み、その suite が `TimeoutExpired` を送ると、打たなかった suite が無くても `check_timeout` の `summary` が全体の上限（`supervise.run-step`）を案内し、`test.lint_suite_seconds` を上げる案内を書かない | 縮めたかを `verdict` へ渡さない、1 本ごとの上限の案内を書く |
| 決定 4: 外から止められたとき | 差し替えた起動の関数が、起動した suite の組の番号を `running.json` へ書かせ、その間に SIGTERM の処理を呼ぶと、差し替えたシグナルの送り先がその組へ SIGKILL を 1 回受ける（子のプロセスを起動しない）。`running.json` が残った状態で打つと、差し替えた停止の関数がその組を受けてから suite を打つ | 猶予を待ってから SIGKILL を送る、組の番号を残さない、残った組を止めずに始める |
| 決定 5: 再開の始まり | 流し直しを求められたとき、`test` の無いプランでは `lint`、`test` も `lint` も無いプランでは `push` から始める。プランに `test` があれば `test` から始める | 設定から始まりを決める、プランに無いステップを始まりにする |
| 決定 5: 版をまたいだ再開 | `lint` の無い単発のプランを `ndf plan next` が読める。`lint` の無い `values.json` から組み直さずに、静的解析のステップの無いプランで続ける | `lint` を必須の形にする |
| 決定 7: 止めない suite | `test.lint_advisory_suites` に挙げた suite が落ちても上限を超えても `ok` で、`metrics.advisory_failed_suites` に名前が入る。挙げていない suite が落ちれば `check_failed` | 設定を読まない、止めない suite を `failed_suites` に入れる |
| 決定 9: push の前に打たない suite | `test.lint_ci_only_suites` に挙げた `kind: lint` の suite を、`ndf route lint` は打たず `items` にも載せない。`test.lint_advisory_suites` にも挙げていても打たない。挙げた suite だけが静的解析の suite だった設定で組むと、静的解析のステップが無い。挙げた suite は `kind: lint` のままなので、cross-refactoring の検証が選ぶ suite と、手元のテストのステップが選ぶ suite は変わらない | 設定を読まない、挙げた suite を打つ、プランを組む側と打つ側で別の選び方をする、cross-refactoring の検証の選び方まで変える |
| 決定 8: 同じ内容の合格を使う | 通った後に同じ木・同じ suite・同じ上限で打つと、起動する関数を呼ばずに `ok` で `metrics.reused` が真。木・suite のコマンド・上限のどれかが違うか、未コミットの変更があれば打つ。落ちた回の後は印を使わない。止めない suite が落ちて `ok` になった回の後に、その suite を `test.lint_advisory_suites` から外して打つと、印を使わずに打つ。止めない suite が全体の期限で打たれなかった（`skipped_by: budget`）回の後に、その suite を止める扱いへ戻して打つと、印を使わずに打つ。コマンドが見つからずに飛ばした suite（`skipped_by: not_found`）だけがある回の印は使う。合格を使った回の `metrics.advisory_failed_suites` と `summary` の止めない suite の落ちと上限超えが、印の回で走ったときと同じになる | 印を比べずに打つ、落ちた回でも印を残す、未コミットの変更を見ない、止める扱いを印を書いた時の設定で判定する、期限で打たなかった suite と 127 の suite を同じに扱う、合格を使った回に止めない suite の落ちを載せない |
| 非機能・運用: 出力の場所が残り、通った後に片付く | 落ちた suite の出力が `--log-dir` の下の番号つきのディレクトリに残り、`items` の `log` がそのパスを、`summary` がそのディレクトリを指す。落ちた後にもう一度打っても、1 回目のディレクトリは残る。通った回の後は、その回のディレクトリだけが残る。名前を置き換えると同じになる 2 本の suite（`web/lint` と `web_lint`）の出力が別のファイルになる | 出力を捨てる、落ちた回を通る前に消す、通った後も前の回を残す、名前の置き換えだけでファイル名を作る |

詳細設計（ファイル・関数の粒度）は [issue-5007-design-detail.md](./issue-5007-design-detail.md) にある。新設する関数が 2 つ以上あり、既存の関数のシグネチャも変えるため、別ファイルにした。

## 設計の結果

| 課題 | 扱い | 統合先 | 触るファイル |
| --- | --- | --- | --- |
| #5007 | 実装する | — | `plugins/ndf/contracts/templates/impl.json`、`plugins/ndf/contracts/templates/parts/steps.json`、`plugins/ndf/contracts/worker/kinds.json`、`plugins/ndf/contracts/limits/route.lint.json`（新設）、`plugins/ndf/contracts/causes/check_timeout.json`（新設）、`plugins/ndf/contracts/limits/procs.stop-test.json`、`plugins/ndf/contracts/limits/supervise.run-step.json`、`plugins/ndf/contracts/schemas/io/route.result.schema.json`、`plugins/ndf/contracts/schemas/io/route.args.schema.json`、`plugins/ndf/docs/contracts/commands.md`、`plugins/ndf/docs/contracts/exit-codes.md`、`plugins/ndf/docs/contracts/index.md`、`plugins/ndf/contracts/schemas/ndf-settings/project.schema.json`、`plugins/ndf/skills/development-workflow/schemas/project.schema.json`、`plugins/ndf/contracts/version.json`、`plugins/ndf/src/ndf/testing/means.py`、`plugins/ndf/src/ndf/testing/slots.py`、`plugins/ndf/src/ndf/contracts/worker_kinds.py`、`plugins/ndf/contracts/domains/launch-experiments.json`、`plugins/ndf/src/ndf/core/route/__init__.py`、`plugins/ndf/src/ndf/core/route/lint.py`（新設）、`plugins/ndf/src/ndf/core/route/repeat.py`、`plugins/ndf/src/ndf/testing/scoped.py`、`plugins/ndf/src/ndf/core/plan/model.py`、`plugins/ndf/src/ndf/progress/invoke.py`、`plugins/ndf/src/ndf/progress/units_invoke.py`、`plugins/ndf/src/ndf/progress/units_flow.py`、`plugins/ndf/skills/development-workflow/SKILL.md`、`plugins/ndf/agents/worker.md`、`plugins/ndf/tests/route/test_lint.py`（新設）、`plugins/ndf/tests/route/test_flows.py`、`plugins/ndf/tests/progress/test_invoke.py`、`plugins/ndf/tests/progress/test_invoke_per_unit.py`、`plugins/ndf/tests/progress/test_units_invoke.py`、`plugins/ndf/tests/testing/test_scoped.py`、`plugins/ndf/tests/testing/test_means.py`、`plugins/ndf/tests/contracts/test_worker_kinds_shape.py`、`issues/issue-5007-criterion10.md`（新設。条件 10 の計測の記録）、`.ndf/project.json`（決定 9 で手元のほうが遅い suite があったときだけ） |

## 未確認のまま残ること

| 項目 | 内容 |
| --- | --- |
| 静的解析のステップで減る CI の往復の回数 | 要求の S4 のとおり受け入れ条件にはしない。リリース後に流した最初のスプリントで、工程の履歴の `check_failed` の回数と、`lint.json` の実行の記録を見て分かる |
| 取り置きの 30 秒のうち、CLI の起動と結果の書き出しの分の 20 秒（残りの 10 秒は suite の回収の猶予） | 測っていない。このリポジトリで NDF の CLI の起動と結果の書き出しにかかる時間は数秒と見込み、余裕を持たせた。`lint.json` の `metrics.seconds` は suite を打っていた区間だけの経過秒なので、これだけでは分からない。実装の後に、プランが打つのと同じ引数の `ndf route lint` を、起動から終了まで外から計時して測る（プランはステップの所要時間を記録しないため）。その経過秒から `metrics.seconds` を引いた差が、CLI の起動・合格の印の照らし合わせ・結果の書き出し・回のディレクトリの片付けにかかった秒で、これが 20 秒に収まるかを見る。suite を打つ回と、合格を使う回（同じ内容でもう一度打つ）の両方を測る |
| 利用先のリポジトリで、手元の静的解析が CI より速いか | 受け入れ条件 10 はこのリポジトリだけで確かめる（決定 9）。型検査のように手元で遅い静的解析を持つ利用先では、手元のほうが遅くなりうる。利用先でも、`ndf route lint` の起動から終了までを外から 1 回計時し、終わった CI の実行（決定 9 の「条件 10 の確かめ方」の 2・3）と比べれば分かる。手元のほうが遅い suite は、`test.lint_ci_only_suites` に挙げて CI に任せる（決定 9 の「手元のほうが遅い検査を CI に任せる」）。`lint.json` の `items` の `seconds` の合計は、CLI の起動と結果の書き出し、打ち直した suite の 1 回目の秒数を含まず、手元の時間を短く見積もるので使わない |
| ほかのリポジトリの静的解析の所要時間 | 既定の上限 120 秒はこのリポジトリの実測から決めた。超える suite を持つ利用先があるかは、利用先で流したときの `lint.json` の `seconds` で分かる。超えた利用先は設定の `test.lint_suite_seconds` で上げる |

## 外部の調査

| 種類 | 調べるか | 理由 |
| --- | --- | --- |
| 標準・仕様 | 調べる | push の前に検査を走らせる仕組みは git の hooks が定めている |
| 主要な製品 | 調べる | 大きなプロジェクトが、レビューへ出す前の検査をどう走らせているかを比べる |
| ライブラリとサービス | 調べる | push の前の検査を走らせる既存の hooks の管理ツールを使えるかを決める |

### 標準・仕様

| # | 標準・仕様 | 何を定めているか | 設計への反映 | 出典 |
| --- | --- | --- | --- | --- |
| STD1 | git の `pre-push` フック（githooks） | `git push` の前に呼ばれ、0 以外で終わると push を止める。`--no-verify` で飛ばせるため、強制の手段に頼れない。置き場は `core.hooksPath` で変えられる | push を止める判定を push の直前に置く形に倣う。飛ばせる hooks ではなくプランのステップにし、落ちた理由を結果 JSON に残す（決定 1） | https://git-scm.com/docs/githooks （2026-12-01） |

### 主要な製品

| # | 製品 | どう解いているか | 設計への反映 | 出典 |
| --- | --- | --- | --- | --- |
| PRD1 | Chromium の depot_tools（presubmit） | `git cl upload` の前に、変更したファイルを囲むディレクトリの `PRESUBMIT.py` を集めて走らせる。検査はできる範囲のもので、すべて通っても CQ（Commit Queue）で落ちうると明記している | 検査の一覧をリポジトリ側の設定に置き、送る前に走らせる形に倣う。手元の検査は CI の判定の代わりにせず、CI の結果で確かめ続ける | https://chromium.org/developers/how-tos/depottools/presubmit-scripts （2026-12-01） |

### ライブラリとサービス

| # | 候補 | バージョン | ライセンス | 最後のリリースの日付 | 終了のアナウンス | 要件を満たすか | 出典 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| LIB1 | pre-commit | 4.7.0 | MIT | 2026-10-12 | 無し | 満たさない。`stages: [pre-push]` で push の前に hooks を走らせられるが、git の hooks として入れる必要があり（#4300 の範囲）、検査の一覧を `.pre-commit-config.yaml` に別に持つため、設定の `test.suites` を 1 か所にできない | https://pypi.org/pypi/pre-commit/json 、https://docs.gitguardian.com/ggshield-docs/integrations/git-hooks/pre-push （2026-12-01） |
| LIB2 | lefthook | 2.2.4 | PyPI に記載なし（未確認） | 2026-11-26 | 無し | 満たさない。`lefthook.yml` の `pre-push` に並列で検査を並べられるが、LIB1 と同じく git の hooks と別の設定ファイルが要る | https://pypi.org/pypi/lefthook/json 、https://github.com/Arkweid/lefthook/wiki （2026-12-01） |

### 確かめられなかったこと

| 対象 | 試した手段 | 結果と理由 |
| --- | --- | --- |
| lefthook のライセンス | https://pypi.org/pypi/lefthook/json の `info.license` と分類 | どちらにも記載が無かった。リポジトリのライセンスのファイルは取得していない |

調べた量: 候補 4 件・取得の試み 6 回。
