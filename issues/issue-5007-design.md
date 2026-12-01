# 実装のプラン: 単位の PR を push する前に設定の静的解析を手元で通す（#5007）

これまで、単位の PR の静的解析の落ち（書式・行数・禁止語・指紋）は push の後の CI で初めて分かり、そのたびに CI を待って直す往復が入っていた。この設計では、実装のプランのすべての push の前に静的解析のステップを置き、リポジトリの設定（`.ndf/project.json` の `test.suites`）のうち `kind` が `lint` の suite を手元で走らせる。落ちたら push せずに直す worker を起動し、同じ原因が上限を超えて続けば止まる。比べた外部の仕組みは末尾の「外部の調査」、採らなかった案は「決定の記録」にある。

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
- 設定の `test.suites` の形は変えない（要求の「影響」のデータの行）。suite を手元で走らせないための新しいキーを足さない。suite 1 本ごとの上限を上書きするキーは、suite の中でなく `test` のセクションに置く（決定 4。前例は `test.local_total_minutes`）
- この設計では、走らせる静的解析を必須のチェック（`ci.required_checks`）とは対応させない（要求の前提 1 で設計に任された点）。必須のチェックの名前は CI のジョブの名前で、suite との結び付きは suite の `ci_jobs` が既に持つ。必須でないジョブの静的解析も CI で落ちれば同じ往復になるので、`kind` が `lint` の suite はすべて走らせる。必須のチェックから選び直すと、設定の `test.suites` のほかに一覧の元がもう 1 つ増える
- テストの suite（`kind` が `test`）は、CI テストの設定があるリポジトリでは今と同じく手元で走らせない（受け入れ条件 8）。worker が全体テストを打つと、hook の guard `full-test` が止める。静的解析は止めない
- 静的解析の suite が 1 本も無いリポジトリでは、組んだプランが今と同じステップの並びになる（受け入れ条件 7）
- 同じ原因の続きの上限は、今の手元のテストの落ちと同じ `supervise.step-rerun` を使う（要求の前提 2）
- 実装のプランは 2 つの入口から組まれる。単発の `ndf route render implement` と、スプリントの単位の経路（`ndf.progress.units_invoke` → `ndf.progress.invoke`）である。どちらでも同じプランにする
- 次のものは変えない（要求の対象範囲「含まない」）: cross-review・cross-refactoring の中の push、`.githooks/pre-push`、単位の PR 以外のプラン

## 解き方の全体像

```mermaid
graph LR
  bm[base-merge] --> lint[lint 静的解析]
  lint --> push[push] --> pr[pr] --> review[review]
  review --> lintr[lint-reviewed] --> pushr[push-reviewed] --> ci[ci]
  ci -->|test_failed| cifix[ci-fix] --> lintf[lint-fixed] --> pushf[push-fixed]
  lint & lintr & lintf -->|check_failed| rep[lint-repeat]
  rep -->|上限を超えた| stop([fix_limit で止まる])
  lint & lintr & lintf -->|check_timeout| stopt([check_timeout で止まる])
  rep --> fix[lint-fix 直す worker] --> lint
  fixp[fix-push・fix-base・base-sync・ci-fix-lint-before-review・ci-local-before-review] --> lint
```

- この設計では、実装のプランの 3 つの push の直前に、静的解析のステップを 1 つずつ置く。`push` の前に `lint`、`push-reviewed` の前に `lint-reviewed`、`push-fixed` の前に `lint-fixed` である
- 静的解析のステップは新しいサブコマンド `ndf route lint` を打つ。打つ時点の作業場所の設定から `kind` が `lint` で `command` を持つ suite を読み、`command` を 1 本ずつ手元で走らせる
- この設計では、どれかが落ちると、プランは push せずに `lint-repeat` で同じ原因の続きを数え、`lint-fix` の worker に直させてから `lint` へ戻る。上限を超えると、落ちた suite の名前を停止理由に載せて止まる。静的解析がすべて通ると原因の記録を消すので、別の push の前に 1 回ずつ落ちても続きとは数えない
- この設計では、suite が時間の上限を超えたときは、その suite だけを自動で 1 回打ち直す。打ち直しでも超えたときは、直す worker へ回さずにその回で止めて人へ戻す（決定 4）
- この設計では、直した後に push へ向かうルートも `lint` へ向かう（`fix-push`・`fix-base`・`base-sync`・`ci-fix-lint-before-review`・`ci-local-before-review`）
- この設計では、設定に静的解析の suite が無いリポジトリでは、プランを組む時点で静的解析のステップを外し、ルートを push へ付け替える。組んだプランは今と同じになる

## 構成要素

「新設・変更」の列が「変更」の行は既にある要素で、「この設計で足す責務」の列にはこの設計で足すか変える分だけを書く。

| 要素 | 新設・変更 | この設計で足す責務 |
| --- | --- | --- |
| 実装のプランのテンプレート（`impl.json`） | 変更 | 3 つの push の前に静的解析のステップを置き、落ちたときの `lint-repeat` → `lint-fix` → `lint` の輪を持つ。既にあるステップの行き先を `lint` へ向ける上書きも、このファイルの各ステップの `next` に書く |
| 共有のステップ（`parts/steps.json`） | 変更 | 静的解析のステップ（`lint`・`lint-repeat`・`lint-fix`）の定義を足す。既にある共有のステップ（`base-sync`・`fix-base`・`fix-push`・`ci-local`）の定義の `next: push` は変えない。設計・マージ・確定仕様化などほかのプランも同じ定義を使っており、それらのプランには `lint` が無いからである。`ci-local` の行き先は `impl.json` が既に `push-fixed` へ上書きしており、この設計ではその上書きを `lint-fixed` に変える（下の「実装のプランのステップ」の表） |
| 静的解析の実行（`ndf route lint`。モジュール `ndf.core.route.lint`） | 新設 | 打つ時点の作業場所の設定から静的解析の suite を選び、`command` を 1 本ずつ上限つきで走らせる。suite ごとの出力をファイルへ残し、合否を結果 JSON にする。すべて通れば原因の記録を消す |
| 静的解析の suite の選び方（`ndf.testing.scoped`） | 変更 | 設定の `test` のセクションから、`kind` が `lint` で `command` を持つ suite を設定の順で返す関数を足す。プランを組む側と実行する側が同じ関数を使う |
| suite 1 本ごとの上限の読み方（`ndf.testing.means`） | 変更 | 設定の `test.lint_suite_seconds` を読む関数を足す。無ければ `contracts/limits/route.lint.json` の値を使う（決定 4） |
| 設定の形（`contracts/schemas/ndf-settings/project.schema.json`） | 変更 | `test` のセクションに `lint_suite_seconds`（正の整数、省略可）を足す。`test.suites` の形は変えない |
| プランを組む処理（`ndf.core.route` の `expanded` と、2 つの入口 `ndf route render`・`ndf.progress.invoke`） | 変更 | 設定に静的解析の suite が無ければ、静的解析のステップを外して組む。CI テストの設定と同じ場所で読む |
| 同じ原因の続きの数え方（`ndf.core.route.repeat` の `cause_key`） | 変更 | 落ちた suite の名前の集まりを原因のキーに含める。上限で止まるときの停止理由に suite の名前が載る |
| 停止理由の種類 `check_timeout`（`contracts/causes/check_timeout.json`） | 新設 | 「静的解析の suite が、自動の打ち直しでも時間の上限を超えた」を表す。行き先は人（`route: human`）で、プランのステップはこの種類へのルートを持たない。そのため、`ndf route lint` が `check_timeout` を返した回で、プランが止まる |
| 直す worker の作業（`contracts/worker/kinds.json` の `lint-fix`） | 新設 | 結果 JSON と suite ごとの出力を読んで直し、作業場所でコミットする。`.ndf/` 以下の設定は書き換えない（`test.suites` を編集して suite を外す・緩めると、落ちた検査を直さずに通せてしまうため） |
| 単位の経路の外すステップ（`ndf.progress.units_invoke` の `CI_STEPS`） | 変更 | 単位の PR に待つチェックが無いとき、CI の失敗からしか行かない `lint-fixed` も外す |
| 手順書（`development-workflow` の「テストを CI に寄せる」と `agents/worker.md`） | 変更 | push の前に静的解析をプランが走らせると書き、静的解析のコマンドを起動指示に自分で書く手順を消す |

## 入出力のコントラクト

### `ndf route lint`（新設のサブコマンド）

| 項目 | 内容 |
| --- | --- |
| 名前 | `ndf route lint --result <結果 JSON のファイル> --log-dir <出力を置くディレクトリ> --causes-log <原因の記録のファイル>` |
| 入力 | 打った場所（作業場所）から親のディレクトリへたどって見つけた設定 `.ndf/project.json` の `test.suites`。`kind` が `lint` で `command` が文字列の suite だけを、設定の順に使う。`scope_command` は使わない（決定 2） |
| 出力（通った） | `--causes-log` のファイルを消す（無ければ何もしない）。`ndf route repeat` は記録の末尾から同じキーが続いた数を数えるので、通った時点で続きを切る。`status: ok`。`items` に suite ごとの `{"kind": "lint_run", "suite", "command", "exit_code", "passed", "log", "seconds"}`。走らせられなかった suite は `{"kind": "lint_run", "suite", "skipped": true, "reason"}`。`metrics` に `runs`・`failed_suites`（空）・`skipped_suites`・`seconds`（合計） |
| 出力（落ちた） | `status: stopped`、`cause.kind` が `check_failed`。`summary` に落ちた suite の名前を並べる。`metrics.failed_suites` に落ちた suite の名前、`metrics.failed_tests` は空の並び |
| 結果 JSON の書き先 | 通った・落ちた・上限を超えたのどれでも、同じ結果 JSON を標準出力と `--result` のファイルの両方へ書く |
| 上限を超えた suite の打ち直し | すべての suite を 1 回ずつ打った後、上限を超えた suite だけを設定の順にもう 1 回打つ。上限は 1 回目と同じ秒数で、打ち直しは 1 回だけにする。打ち直しの結果（通った・落ちた・超えた）をその suite の結果とし、`items` のその suite に `retried: true` と 1 回目の `seconds` を残す。マシンが一時的に混んだだけなら、ここで通って先へ進む |
| 出力（上限を超えた） | 打ち直しでも時間の上限を超えた suite が 1 本でもあれば、`status: stopped`、`cause.kind` が `check_timeout`。ほかに落ちた suite があっても、`check_timeout` を `check_failed` より優先する（直す worker が直しても、上限を超えた suite は通らないため）。`summary` に上限を超えた suite の名前・使った上限の秒数・上げ方（設定の `test.lint_suite_seconds`）を書き、落ちた suite があれば並べる。`metrics.timed_out_suites` に上限を超えた suite の名前を入れる |
| 失敗の形 | 設定を読めない: `invalid`（終了コードは `contracts/exit_codes` の `invalid`）。suite が 1 本も無い: `ok`（「静的解析の suite が無い」。プランを組む側が外すので通常は打たれない） |
| 走らせ方 | `command` を作業場所でシェルのコマンドとして打つ。テストのスロットの下で、新しいプロセスグループとして起動する（cross-refactoring の検証と同じ `ndf.testing.slots.run_command`）。上限は suite 1 本ごとに、設定の `test.lint_suite_seconds` があればその秒数、無ければ `contracts/limits/route.lint.json` の秒数（決定 4）。超えたらプロセスグループごと止め、その suite を上限超過として記録して次の suite へ進む |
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
| `lint-reviewed` | `lint` と同じ | 通れば `push-reviewed`。`check_failed` なら `lint-repeat`。`check_timeout` は `lint` と同じ |
| `lint-fixed` | `lint` と同じ | 通れば `push-fixed`。`check_failed` なら `lint-repeat`。`check_timeout` は `lint` と同じ |
| `lint-repeat` | `ndf route repeat --result {state_dir}/lint.json --log {state_dir}/lint-causes.jsonl` | 同じ原因の続きが上限の内なら `lint-fix`。上限を超えたら `fix_limit` で止まる |
| `lint-fix` | `{{worker}} lint-fix` | `lint` |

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
| 性能・拡張性 | push の前に足す待ちは、設定の静的解析の suite を走らせる時間だけにし、ほかの待ちを足さない。待ちの上限の値は、このリポジトリで suite をすべて走らせて測った時間をもとに設計で決める | 静的解析のステップは設定の suite の `command` を 1 回ずつ順に打つだけで、ほかの処理を足さない。2026-12-01 にこのリポジトリの 10 本をすべて打った実測は合計 18.1 秒（最長は `runtime-plugin-validate` の 7.2 秒）。通常の待ちはこの合計に収まる。suite 1 本ごとの上限 120 秒（最長の実測の約 16 倍）は、止まった検査を打ち切るための安全弁で、待ちの目標ではない。上限を超えた suite は 1 回だけ打ち直すので、10 本がすべて上限まで止まったときの最大は 2400 秒（120 秒 × 10 本 × 2 回）になる。これは検査が止まった異常のときだけ起きる | このリポジトリで単位の PR のプランを流し、`lint.json` で次の 2 つを見る。両方を満たせば合格とする。(1) `metrics.seconds` から `items` の `seconds` の合計を引いた差が 1 秒以内（ステップが suite の実行のほかに待ちを足さない）。(2) `metrics.seconds` が 36.2 秒（実測の合計 18.1 秒の 2 倍。マシンの混み具合の揺れの分）以内。上限で止まることは、テスト設計の「決定 4」の行の範囲テストで見る |
| 運用・保守性 | 静的解析が落ちたとき、プランの進行の記録とステップの結果に、落ちた suite の名前と出力の場所が残る | 結果 JSON（`{state_dir}/lint.json`）の `items` に suite ごとの名前・コマンド・終了コード・出力のファイル（`{state_dir}/lint-logs/<suite の名前>.log`）を、`summary` と `metrics.failed_suites` に落ちた suite の名前を載せる。プランの実行はステップの結果 JSON を進行の記録へそのまま残す | 落ちる suite を持つ設定で `ndf route lint` を打ち、結果 JSON の `summary`・`items` と出力のファイルを見る |

## 決定の記録

### 決定 1: 3 つの push のどれにも同じ静的解析を当てるため、push の直前に静的解析のステップを置き、直した後のルートを静的解析へ向ける

- **質問**: 静的解析を、実装のプランのどこで、どの push の前に走らせるか
- **選んだ案**: `push`・`push-reviewed`・`push-fixed` の直前に `lint`・`lint-reviewed`・`lint-fixed` を置く。落ちたときの輪（`lint-repeat` → `lint-fix` → `lint`）は 1 本にし、直した後は `lint` → `push` の経路へ戻す。`fix-push`・`fix-base`・`base-sync`・`ci-fix-lint-before-review`・`ci-local-before-review` の行き先も `lint` にする。この上書きは `impl.json` の側に書き、共有のステップの行き先は変えない。マージ先のブランチを取り込むステップ（`base-merge`）の後に置き、CI が見るマージ後の内容を確かめる
- 採らなかった案: push のステップの中で静的解析を打つ（落ちたときに直す worker へ分ける経路を、プランのルートで表せない）
- 採らなかった案: 静的解析の輪を push ごとに 3 本持つ。理由は次の 3 つである
  - ステップが 9 本に増える
  - 直した後はどの経路でも `review` を通り直すため、行き先を分けても流れは変わらない
  - `fix-push` が既に、すべての push の拒否を `push` へ戻す形をとっている
- 採らなかった案: `.githooks/pre-push` のような git の hooks で走らせる。AI の worktree で hooks を有効にする課題は #4300 が扱う。また hooks の拒否は `fix-push` が直す経路に入り、落ちた suite の名前を結果 JSON に残せない
- **代償**: `lint-reviewed`・`lint-fixed` で落ちて直すと、`lint` → `push` → `pr` → `ci-before-review` の経路を通り直す。そのため CI の待ちが 1 回増えることがある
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
- **選んだ案**: 上限は suite 1 本ごとに置き、既定の値は新しい上限の設定 `contracts/limits/route.lint.json` の 120 秒にする。利用先は設定の `test.lint_suite_seconds`（秒）でこの値を上書きできる。超えた suite はプロセスグループごと止める。超えた suite は、ほかの suite をすべて打った後に 1 回だけ自動で打ち直す。打ち直しでも超えたら、ステップは停止理由 `check_timeout` で止まり、直す worker へ回さずにその回で人へ戻る。`summary` には上限を超えた suite の名前と、`test.lint_suite_seconds` で上限を上げられることを書く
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
- **選んだ案**: プランを組む時点では「静的解析の suite が 1 本以上あるか」だけを読み、無ければ静的解析のステップを外す。コマンドの一覧は `ndf route lint` が打つ時点の作業場所の設定から読む
- 採らなかった案: 組む時点でコマンドをプランへ書き込む。単位の PR のブランチが設定の suite を足し外ししたとき、CI はブランチの設定で打つのに、手元は古い一覧で打つ。#4883 は実装の途中で `markdown-link-check` を外した
- **代償**: プランのファイルを見ても、走らせるコマンドは分からない。結果 JSON の `items` で見る
- 根拠: Value 3「同じ操作を打ち直しても、結果は 1 回打ったときと変わらない」・Value 4（MVV バージョン 11）

### 決定 6: 停止理由に落ちた suite を載せるため、同じ原因のキーへ落ちた suite の名前を足す

- **質問**: 静的解析の落ちの「同じ原因」を何で見分け、上限で止まったときの停止理由に suite の名前をどう載せるか
- **選んだ案**: `cause_key` が結果の `metrics.failed_suites` を読み、空でなければ 3 つ目の要素としてキーへ足す。空のときはこれまでと同じキーにし、手元のテストと CI の落ちの数え方を変えない
- 採らなかった案: 落ちた suite の名前を `metrics.failed_tests` に入れる。テストの id として読む処理が、suite の名前をファイルとして扱う（`ndf route test --failed-from`・CI の落ちの範囲の組み立て）
- 採らなかった案: 停止理由の種類を `check_failed` でなく新しい種類にする。停止理由の種類の定義（`contracts/causes/check_failed.json`）では、`check_failed` の意味は「テスト以外のチェック（静的解析・文書の検査・PR の本文の検査）が落ちた」で、静的解析の落ちにそのまま当たる。要求仕様書の失敗の集計の表は、CI の結果を読むステップが返した `check_failed` を「push の後の CI が落ちた」とまとめて数えたもので、この定義とは別の見出しである
- **代償**: 原因のキーの形が 2 通りになる
- 根拠: Value 1「AI が決められないことは、理由と根拠を添えて人へ戻ってくる」（MVV バージョン 11）

## 影響と危険

- **働く範囲**: 利用先のリポジトリでも働く。NDF の実装のプランを使うすべてのリポジトリで、設定に静的解析の suite があれば push の前に走る
- **プロジェクトごとに違うもの**: 走らせる静的解析は設定（`.ndf/project.json` の `test.suites`）で受ける。suite 1 本ごとの上限の秒数は設定の `test.lint_suite_seconds` で受け、書かなければ NDF の上限の設定（`contracts/limits/route.lint.json`）の 120 秒を使う
- **当たるモード**: 実装のプラン（テンプレート `impl`）を流すすべてのモード。設計・確定仕様化・スプリントの PR（テンプレート `pr`）のプランは変わらない
- 壊れうる箇所と扱い
  - ステップのルートの付け替え: 組んだプランのステップとルートを範囲テストで確かめる（テスト設計）。設定は、静的解析の suite が無いものと、CI テストの設定がある・無いものを組み合わせる
  - 単位の経路の `CI_STEPS`: `lint-fixed` は CI の失敗からしか行かないため、待つチェックが無い単位では外す。外し忘れると、どこからも行かないステップが残る
  - プランの再開: 工程からの起動は、プランを組む値（`local_tests` など）を保存して再開に使う（`ndf.progress.invoke` の `PreparedPlan`）。静的解析の有無も同じ所に持たせ、再開で組んだプランが変わらないようにする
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
| 3. 落ちると push せずに直し、走らせ直してから push へ進む | 落ちる suite の設定でプランを流すと、`lint` → `lint-repeat` → `lint-fix` → `lint` の順に進み、通るまで `push` を打たない | `lint` の `check_failed` のルートを消す、`lint-fix` の行き先を `push` にする |
| 4. 同じ原因が上限まで続くと止まり、停止理由に suite の名前が載る | 同じ suite が続けて落ちた結果を `ndf route repeat` に渡すと、上限を超えた回で `fix_limit` になり、`summary` に suite の名前が入る。落ちた suite の集まりが変われば別の原因として数え直す。`ndf route lint` がすべて通ると `--causes-log` の記録が消え、その後に同じ suite が 1 回落ちても 1 回目として数える | `cause_key` が `failed_suites` を読まない、通ったときに記録を消さない |
| 5. 修正の後の push の前にも同じ静的解析が走る | 組んだプランで、`review`・`mark-unresolved`・`ci-local`（プランから外れたときは `ci-fix`）・`ci-local-before-review`（プランから外れたときは `ci-fix-before-review`）・`fix-push`・`fix-base`・`base-sync`・`ci-fix-lint-before-review` から push へ向かうルートが静的解析のステップを通る。CI テストの設定がある・無いの両方で組む。設計・マージなどほかのテンプレートで組んだプランの `base-sync`・`fix-base`・`fix-push` の行き先は `push` のまま | どれか 1 つの行き先を `push` のまま残す、共有のステップの `next` を `lint` に変える |
| 6. CI テストの設定のないリポジトリでも静的解析が走る | CI テストの設定が無く静的解析の suite がある設定で組むと、静的解析のステップがあり、手元のテストのステップも残る | 静的解析のステップを CI テストの設定のときだけ足す |
| 7. 静的解析の suite が無いリポジトリでは今と同じステップ | suite が無い設定で組んだプランが、静的解析のステップの無いテンプレートから組んだプランとステップ・ルートとも一致する。単発の入口と工程からの入口の両方で一致する | 外すときにルートを付け替えない、片方の入口だけで外す |
| 8. CI テストの設定があれば手元でテストの suite を走らせない | CI テストの設定と静的解析の suite がある設定で組むと、`test`・`test-all`・`ci-local` のステップが無く、`ndf route lint` は `kind: test` の suite を打たない | 静的解析のステップの追加と一緒に手元のテストのステップを戻す |
| 9. 手順書が push の前の静的解析を書き、コマンドを自分で書く手順を求めない | 文言のテストは書かない（リポジトリの決まり）。`development-workflow` と `agents/worker.md` の差分をレビューで見る | — |
| 決定 3: 127 の suite は飛ばす | コマンドを起動する関数を、ある suite で終了コード 127 を返す関数に差し替えて打つと、その suite が `skipped` として残り、ほかの suite が通れば `ok` になる（子のプロセスを起動しない） | 127 を落ちとして数える |
| 決定 4: suite ごとの上限 | コマンドを起動する関数を、ある suite で `subprocess.TimeoutExpired` を送る関数に差し替えて打つと、次の suite へ進み、すべての suite の後にその suite だけがもう 1 回打たれる。2 回目も送れば結果が `check_timeout` で止まり、`metrics.timed_out_suites` にその suite が入る。2 回目に 0 を返せば `ok` になり、`items` のその suite に `retried: true` が残る。打ち直しは 1 回だけで、3 回目は打たれない。別の suite が落ちていても `check_timeout` が選ばれる。組んだプランで、静的解析のステップが `check_timeout` へのルートを持たない。差し替えた関数が受けた上限の秒数が、`test.lint_suite_seconds` を書いた設定ではその値、書かない設定では `route.lint.json` の値である（実際の時間を待たない。プロセスグループごと止める処理は既にある `run_command` の責務で、この設計では変えないので、ここでは確かめない） | 上限を渡さずに打つ、設定の上書きを読まない、上限超過を `check_failed` にする、`check_timeout` を `lint-repeat` へ回す、打ち直さずに止める、超えていない suite も打ち直す、2 回より多く打つ |
| 非機能・運用: 出力の場所が残る | 落ちた suite の出力が `--log-dir` の下の suite の名前のファイルに残り、`items` の `log` がそのパスを指す | 出力を捨てる |

詳細設計（ファイル・関数の粒度）は [issue-5007-design-detail.md](./issue-5007-design-detail.md) にある。新設する関数が 2 つ以上あり、既存の関数のシグネチャも変えるため、別ファイルにした。

## 設計の結果

| 課題 | 扱い | 統合先 | 触るファイル |
| --- | --- | --- | --- |
| #5007 | 実装する | — | `plugins/ndf/contracts/templates/impl.json`、`plugins/ndf/contracts/templates/parts/steps.json`、`plugins/ndf/contracts/worker/kinds.json`、`plugins/ndf/contracts/limits/route.lint.json`（新設）、`plugins/ndf/contracts/causes/check_timeout.json`（新設）、`plugins/ndf/contracts/schemas/ndf-settings/project.schema.json`、`plugins/ndf/skills/development-workflow/schemas/project.schema.json`、`plugins/ndf/contracts/version.json`、`plugins/ndf/src/ndf/testing/means.py`、`plugins/ndf/src/ndf/contracts/worker_kinds.py`、`plugins/ndf/contracts/domains/launch-experiments.json`、`plugins/ndf/src/ndf/core/route/__init__.py`、`plugins/ndf/src/ndf/core/route/lint.py`（新設）、`plugins/ndf/src/ndf/core/route/repeat.py`、`plugins/ndf/src/ndf/testing/scoped.py`、`plugins/ndf/src/ndf/core/plan/model.py`、`plugins/ndf/src/ndf/progress/invoke.py`、`plugins/ndf/src/ndf/progress/units_invoke.py`、`plugins/ndf/src/ndf/progress/units_flow.py`、`plugins/ndf/skills/development-workflow/SKILL.md`、`plugins/ndf/agents/worker.md`、`plugins/ndf/tests/route/test_lint.py`（新設）、`plugins/ndf/tests/route/test_flows.py`、`plugins/ndf/tests/progress/test_invoke.py`、`plugins/ndf/tests/progress/test_invoke_per_unit.py`、`plugins/ndf/tests/progress/test_units_invoke.py`、`plugins/ndf/tests/testing/test_scoped.py`、`plugins/ndf/tests/testing/test_means.py`、`plugins/ndf/tests/contracts/test_worker_kinds_shape.py` |

## 未確認のまま残ること

| 項目 | 内容 |
| --- | --- |
| 静的解析のステップで減る CI の往復の回数 | 要求の S4 のとおり受け入れ条件にはしない。リリース後に流した最初のスプリントで、工程の履歴の `check_failed` の回数と、`lint.json` の実行の記録を見て分かる |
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
