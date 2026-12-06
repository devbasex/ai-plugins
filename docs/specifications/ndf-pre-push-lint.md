# push の前の静的解析: 単位の PR を push する前に、設定の静的解析を手元で通す

## 概要

NDF の実装のプランは、単位の PR（レビューの単位 1 つを載せてスプリントブランチへ出す PR）の 3 つの push の直前に、静的解析のステップを置く。静的解析のステップは `ndf route lint` を打ち、リポジトリの設定（`.ndf/project.json` の `test.suites`）のうち `kind` が `lint` の suite を手元で走らせる。

- 落ちたら push せずに、直す worker（作業の種類 `lint-fix`）に直させてから、落ちた静的解析のステップへ戻る
- 同じ原因の落ちが上限（2 回）を超えて続くと、3 回目の落ちで `fix_limit` で止まる。停止理由に落ちた suite の名前が載る
- suite が時間の上限を打ち直しでも超えたら、直す worker へ回さずに `check_timeout` で止まり、人へ戻る
- 同じ内容（コミットの木）と同じ suite の一覧で既に通っていれば、suite を打たずにその合格を使う
- 設定に静的解析の suite が無いリポジトリでは、プランは静的解析のステップを持たず、これまでと同じ並びになる

テストの suite（`kind` が `test`）の扱いは変えない。CI テストの宣言（`test.ci.only: true`）のあるリポジトリでは、これまでどおり手元でテストを走らせない（[ndf-ci-only-tests.md](ndf-ci-only-tests.md)）。

## 用語

この仕様で使う語（CI テストの宣言・手元のテスト・テストのスロットなど）の定義は、用語集 [docs/glossary.md](../glossary.md) にある。この仕様だけで使う語は次のとおりである。

| 語 | 意味 |
| --- | --- |
| 止める suite | 落ちたら push を止める静的解析の suite。既定ではすべての `kind: lint` の suite が当たる |
| 止めない suite | 設定の `test.lint_advisory_suites` に名前のある suite。走らせて結果を残すが、落ちても push を止めない |
| 回のディレクトリ | `ndf route lint` を打つたびに `--log-dir` の下に作る番号つきのディレクトリ（`001`・`002`…）。suite ごとの出力と結果 JSON の写し（`lint.json`）を置く |
| 合格の記録 | 結果が `ok` の回に `--log-dir` の下へ書く `passed.json`。照らし合わせる鍵と、合格した回のディレクトリを持つ |

## 背景

これまで、単位の PR の静的解析の落ち（書式・行数・禁止語・コントラクトの指紋）は、push の後の CI で初めて分かった。cross-review を作り直す課題（ https://github.com/devbasex/ai-plugins/issues/4850 ）のスプリントでは、約 26 時間に工程の失敗が 26 回あり、うち 9 回が push の後の CI の落ちだった。少なくとも 5 回は、手元で静的解析を走らせてから push すれば CI を待たずに分かった。1 回の落ちごとに、CI を待ち、理由を読み、直して push し直す往復が入っていた（ https://github.com/devbasex/ai-plugins/issues/5007 ）。

CI テストの宣言のあるリポジトリでは、手元のテストのステップがプランから外れ、push の前に手元で何も走らなかった。宣言の無いリポジトリでも、手元のテストのステップは渡されたコマンドだけを打ち、設定から静的解析を選ばなかった。

手元で打つのは範囲の限られた静的解析だけにし、テストは CI に任せる。全体テストは並列で流す CI のほうが速いことが多く、手元が速いのは限られた範囲の検査に限られるためである。このリポジトリでの実測は次のとおりである。

| 検査 | 手元 | CI | 速いほう |
| --- | --- | --- | --- |
| 静的解析 10 本 | 起動から終了まで 19.07 秒（2026-12-03） | 実行の作成から同じコマンドのステップがすべて終わるまで 24 秒（待ちの下限。2026-12-03） | 手元 |
| 全体テスト（pytest） | 356.7〜395.8 秒 | 6 分割の並列で中央値 333 秒（2026-12-03） | CI |

push を止める判定は、git の `pre-push` フックではなくプランのステップに置いた。フックは `--no-verify` で飛ばせ、拒否は push の失敗の直し（`fix-push`）の経路に入るため、落ちた suite の名前を結果 JSON に残せない。pre-commit・lefthook も、git のフックとして入れる必要があり、検査の一覧を設定の `test.suites` と別のファイルに持つことになるので使わない。

## 対象範囲

| 対象 | 振る舞い |
| --- | --- |
| 実装のプラン（テンプレート `impl`） | 3 つの push の前に静的解析のステップを置く |
| `ndf route lint`（新設のサブコマンド） | 設定の静的解析の suite を打ち、合否を結果 JSON にする |
| `ndf route repeat` | 同じ原因のキーに、落ちた suite の名前の集まりを含める |
| 作業の種類 `lint-fix` | 結果 JSON と suite ごとの出力を読んで直し、コミットする |
| 手順書（`development-workflow` の「テストを CI に寄せる」、`agents/worker.md`） | push の前に静的解析をプランが走らせると書く。静的解析のコマンドを起動指示に自分で書く手順は無い |

次のものは変えない: cross-review・cross-refactoring の中の push、`.githooks/pre-push`、単位の PR 以外のプラン（設計・マージ・確定仕様化・スプリントの PR）。

## 仕様

### 構成要素と責務

| 要素 | 責務 |
| --- | --- |
| 実装のプランのテンプレート（`contracts/templates/impl.json`） | 3 つの push の前の静的解析のステップと、push ごとの数えて直す輪を持つ。既にあるステップの行き先を静的解析のステップへ向ける上書きも、このファイルに書く |
| 共有のステップ（`contracts/templates/parts/steps.json`） | `lint`・`lint-repeat`・`lint-fix` の定義を持つ。`base-sync`・`fix-base`・`fix-push` の `next: push` は変えない（ほかのプランも同じ定義を使い、そこには静的解析のステップが無いため） |
| `ndf route lint`（`ndf.core.route.lint`） | 打つ時点の作業場所の設定から suite を選び、上限つきで 1 本ずつ走らせ、回のディレクトリと結果 JSON を書く |
| 静的解析のステップの組と判定（`ndf.core.route.lint_steps`） | ステップの名前の組（`LINT_STEPS`）、プランに静的解析のステップを含めるかの判定（`plan_switches`・`declares_lint`）、単位の再開の始まり（`restart_step`）、設定の探し方（`locate_settings`） |
| suite の選び方（`ndf.testing.scoped.lint_suites`） | `kind` が `lint` で `name` と `command` が空でない文字列の suite を、`test.lint_ci_only_suites` の名前を除いて設定の順に返す。プランを組む側と打つ側が同じ関数を使う |
| 設定の値の読み方（`ndf.testing.means`） | `lint_suite_seconds`・`lint_suite_limit`・`lint_advisory_suites` |
| 同じ原因のキー（`ndf.core.route.repeat.cause_key`） | 結果の `metrics.failed_suites` が空でなければ、`[種類, 落ちたテストの集まり, 落ちた suite の集まり]` をキーにする。空ならこれまでと同じ `[種類, 落ちたテストの集まり]` |
| 停止理由の種類 `check_timeout`（`contracts/causes/check_timeout.json`） | 静的解析の suite が時間切れになったことを表す。行き先は人（`route: human`） |

### 実装のプランのステップ

```mermaid
graph LR
  bm[base-merge] --> lint[lint]
  lint --> push[push] --> pr[pr] --> cibr[ci-before-review] --> review[review]
  review --> lintr[lint-reviewed] --> pushr[push-reviewed] --> rh[review-head] --> ci[ci]
  ci -->|test_failed| cifix[ci-fix] --> lintf[lint-fixed] --> pushf[push-fixed] --> ci
  lint -->|check_failed| fix0[lint-repeat → lint-fix → lint-test] --> lint
  lintr -->|check_failed| fix1[lint-repeat-reviewed → lint-fix-reviewed → lint-test-reviewed] --> lintr
  lintf -->|check_failed| fix2[lint-repeat-fixed → lint-fix-fixed → lint-test-fixed] --> lintf
  fix0 & fix1 & fix2 -->|上限を超えた| stop([fix_limit で止まる])
  lint & lintr & lintf -->|check_timeout・deps_missing| human([人へ戻る])
```

| ステップ | 打つもの | ルート |
| --- | --- | --- |
| `lint`・`lint-reviewed`・`lint-fixed` | `ndf route lint --result {state_dir}/lint.json --log-dir {state_dir}/lint-logs --causes-log {state_dir}/lint-causes.jsonl` | 通ればそれぞれ `push`・`push-reviewed`・`push-fixed`。`check_failed` ならそれぞれの `lint-repeat*`。`check_timeout` と `deps_missing` へのルートは持たず、停止理由の種類の定義のとおり人へ戻る |
| `lint-repeat`・`lint-repeat-reviewed`・`lint-repeat-fixed` | `ndf route repeat --result {state_dir}/lint.json --log {state_dir}/lint-causes.jsonl` | 上限の内ならそれぞれの `lint-fix*`。上限を超えたら `fix_limit` で止まる |
| `lint-fix`・`lint-fix-reviewed`・`lint-fix-fixed` | `{{worker}} lint-fix` | それぞれの `lint-test*` |
| `lint-test`・`lint-test-reviewed`・`lint-test-fixed` | 手元のテスト（`ndf route test`）。直したコミットを手元のテストで確かめ直す | 通ればそれぞれ `lint`・`lint-reviewed`・`lint-fixed`。落ちたら `lint-test` は共有の `test-repeat` → `fix` へ、ほかは同じテストへ戻る自分の数えて直す組へ進む |

- 直した後は落ちた静的解析のステップへ戻り、元の push へ進む。`lint-reviewed`・`lint-fixed` で落ちて直しても、PR の照会（`pr`）とレビューの前の CI（`ci-before-review`）を通り直さない
- 直したコミットのレビューし直しは、既にある `review-head`（`push-reviewed` の後）と `head-reviewed`（CI の後）が、レビューした HEAD と今の HEAD を比べて決める
- `lint-test*` は手元のテストのステップとして扱い、CI テストの宣言のあるリポジトリでは外れる。そのときのルートは `lint-fix*` から静的解析のステップへ直接向かう

既にあるステップの行き先は、`impl.json` の側だけで次のとおり上書きする。

| ステップ | 行き先 |
| --- | --- |
| `base-merge`・`base-sync`・`fix-base`・`fix-push`・`ci-fix-lint-before-review`・`ci-local-before-review` | `lint` |
| `review` の後・`mark-unresolved` | `lint-reviewed` |
| `ci-local` | `lint-fixed` |

CI テストの宣言では `ci-local-before-review` と `ci-local` が外れ、そこへ向かうルートは外れたステップの行き先へ付け替わる。そのため `ci-fix-before-review` は `lint` へ、`ci-fix` は `lint-fixed` へ向かう。単位の PR に待つ CI のチェックが無いときは、CI の失敗からしか行かない `lint-fixed`・`lint-repeat-fixed`・`lint-fix-fixed` と `lint-test-*-fixed` も外す（`ndf.progress.units_invoke` の `CI_STEPS`）。

### 静的解析のステップを組むか（プランを組む時点）

プランを組む時点では「静的解析の suite が 1 本以上あるか」だけを読み、コマンドの一覧は `ndf route lint` が打つ時点の作業場所の設定から読む。単位の PR のブランチが suite を足し外ししても、手元と CI が同じ一覧で打つためである。

- 単発の入口（`ndf route render`・`ndf route run`）と工程の入口（`ndf.progress.invoke.prepare_plan`）は、同じ判定（`lint_steps.plan_switches`）で組む
- 判定は、テンプレートが静的解析のステップを持ち、ステップを打つ場所で `ndf route lint` が suite を見つけるときだけ真になる。読めない設定は真として扱い、ステップを残す（打つ時点で `ndf route lint` が止める）
- 設定の探し方（`locate_settings`）は、打つ場所を含むリポジトリの中で根へ向かって最初に見つかる `.ndf/project.json` である。`.git` を持つ所で止め、linked worktree ならメインディレクトリの設定を見る。別のプロジェクトの配下に置いた独立したリポジトリは、外側の設定を引き継がない
- suite が無ければ静的解析のステップを外し、そこへ向かうルートを push へ付け替える
- 単位の再開で流し直す始まりは、組んだプランにある最初のステップを `test`・`lint`・`push` の順に選ぶ（`restart_step`）。設定からは決めない。プランに無いステップから始めないためである
- 組む値（`values.json` と単発のプランの値）は `lint` を持つ。`lint` の無い値は偽として読む。前の版が組んだ、静的解析のステップの無いプランを止まった所から続けるためである

### `ndf route lint` の打つ順と上限

1. 止める suite を設定の順にすべて 1 回ずつ打つ
2. 時間の上限を超えた止める suite だけを、設定の順に 1 回だけ打ち直す。マシンが一時的に混んだだけなら、ここで通る
3. 残りの時間で止めない suite を設定の順に 1 回ずつ打つ。打ち直さない

- suite は作業場所でシェルのコマンドとして、新しいプロセスグループで起動する（`ndf.testing.slots.run_command`）。静的解析の suite はテストのスロットを取らない
- suite 1 本の上限は、設定の `test.lint_suite_seconds` があればその秒数、無ければ `contracts/limits/route.lint.json` の `seconds`（120 秒）である。超えたらプロセスグループごと止める
- ステップ全体は、プランの既定の上限 `supervise.run-step`（3600 秒）で打ち切られる。そこで suite を打ってよい期限を、起動から「全体の秒数 − 取り置き」の時点に置く。取り置きは `procs.stop-test` の `seconds`（10 秒。打ち切った suite を回収する猶予）と `route.lint.json` の `margin`（20 秒。CLI の起動と結果の書き出し）の和で、既定では起動から 3570 秒が期限になる
- suite を打つたびに、その上限を期限までの残りに縮める。残りが無くなれば、まだ打っていない止める suite と打ち直しを打たない。止めない suite は打たずに `skipped`（`skipped_by: budget`）として残す
- 終了コード 127（コマンドが見つからない）の suite は `skipped`（`skipped_by: not_found`）として残し、次の suite へ進む
- suite へ渡す環境変数は `slots.allowed_env` で絞る。追加で渡してよい変数は、リモートの既定ブランチにコミットされた設定の `test.env_allow` だけが決める。作業ブランチの設定は読まない

### `ndf route lint` の判定

結果 JSON は標準出力と `--result` のファイルの両方へ書く。`summary` の先頭には、その回のディレクトリのパスを書く。プランの進行の記録に残るのは `summary` と停止理由の種類だけなので、記録からたどって落ちた回の出力を読めるようにするためである。

| 判定 | 当てはまるとき | `summary` |
| --- | --- | --- |
| `check_timeout` | 止める suite が打ち直しでも上限を超えた、打ち直す残りが無かった、または期限で打たなかった止める suite がある。ほかに落ちた suite があっても優先する（直しても時間切れは通らないため） | 上限を超えた suite と使った秒数、`test.lint_suite_seconds` で上げられること。全体の残りで縮めた上限での時間切れ・打ち直せなかった suite・打たなかった suite があるときは、代わりに全体の上限に当たったことを書く |
| `check_failed` | 止める suite が 1 本でも落ちた | 落ちた suite の名前と出力の場所 |
| `deps_missing` | 止める suite のコマンドが見つからなかった（127） | 見つからない suite の名前と、コマンドを入れるか設定を直すこと |
| `ok` | 止める suite がすべて通った。止めない suite の落ち・上限超え・127 は `ok` を妨げない | 打った本数。止めない suite の落ちと上限超えがあれば併記する |

止める suite の 127 を `ok` にしないのは、見つからない検査を飛ばして通ったように見せないためである。CI の必須のチェックが無いリポジトリでは、ほかに誰もその検査を打たない。

suite が 1 本も無いときは `ok`、設定を読めないときは `invalid` である。

### 回のディレクトリと合格の記録

- 1 つのプランに残る回のディレクトリは、落ちている間は新しいものから 3 つまで（`route.lint.json` の `count`）、`ok` の回の後は 1 つにする。3 つは、同じ原因の上限で止まるまでに同じ原因で落ちる回の数である。消すのは NDF が作った回のディレクトリ（`.ndf-lint-run` の印のあるもの）だけで、合格の記録が指す回は残す
- `ok` の回は `--causes-log` の原因の記録を消す。そのため、別の push の前に 1 回ずつ落ちても続きとは数えない
- `ok` の回は合格の記録（`passed.json`）を書く。鍵は、作業場所の HEAD の木の id（`git rev-parse --verify HEAD^{tree}`）・上限の秒数・suite の名前とコマンドの並びである
- 次に打ったとき、次の 4 つがそろえば suite を打たずに `ok` を返し、`metrics.reused` を真にする
  1. 作業場所に未コミットの変更が無い
  2. 鍵が記録と同じ
  3. 記録が指す回の `lint.json` を読める
  4. 今の設定で止める suite が、その回の `items` ですべて通っている
- 止めるかどうかは、記録を書いた時でなく使う時の設定で判定し直す。止める扱いへ戻した suite が前の回で落ちたか、時間切れか、打たれていなければ打ち直す
- 合格を使った回にも、止めない suite の落ちと上限超えを、走った回と同じ形で `metrics.advisory_failed_suites` と `summary` に載せる
- 木の id で比べるので、マージ先の取り込み直しなどでコミットだけが変わっても合格を使う。修正の無いレビューの後の `lint-reviewed` は suite を起動しない

### 外から止められたとき

- `ndf route lint` は、動いている suite のプロセスの組の番号を、起動の直後に `--log-dir` の下の `running.json` へ書き、終わったら消す
- SIGTERM を受けたら、動いている suite の組へ猶予なしで SIGKILL を送ってから終わる。外側の上限に当たった時点で検査の結果は使わないので、suite に後始末の時間を与えない
- 次の回の最初に `running.json` の組が残っていれば、止めてから始める。止めるのは、ホスト・OS の起動時刻・PID の名前空間・組の先頭の起動時刻で前の回の組と確かめられたときだけである。確かめられなければ止まる

### 常に成り立つ条件

| # | 条件 |
| --- | --- |
| I1 | 静的解析のステップのある実装のプランで、`push`・`push-reviewed`・`push-fixed` へ向かう通常のルートの直前は `lint`・`lint-reviewed`・`lint-fixed` である |
| I2 | 修正の後に push へ向かうルート（`fix-push`・`fix-base`・`base-sync`・`ci-fix-lint-before-review`・`ci-local-before-review`・`ci-local` と、外れたときの `ci-fix-before-review`・`ci-fix`）は静的解析のステップを通る |
| I3 | 静的解析の suite が無い設定で組んだプランは、静的解析のステップの無いテンプレートから組んだプランとステップ・ルートとも一致する。単発と工程の両方の入口で成り立つ |
| I4 | CI テストの宣言のあるリポジトリのプランは、手元のテストのステップ（`test`・`test-all`・`ci-local`・`lint-test*`）を持たない。`ndf route lint` は `kind: test` の suite を打たない |
| I5 | 静的解析のステップは `check_timeout`・`deps_missing` へのルートを持たない。直す worker では直せない停止だからである |
| I6 | ほかのテンプレートで組んだプランの `base-sync`・`fix-base`・`fix-push` の行き先は `push` のままである |
| I7 | プランを組む側と `ndf route lint` は、同じ `scoped.lint_suites` で suite を選ぶ |

## データ・設定

### `.ndf/project.json` の `test` のセクション

`test.suites` の形は変えない。suite の中にはキーを足さず、次のキーを `test` のセクションに置く。

| キー | 形 | 意味 |
| --- | --- | --- |
| `lint_suite_seconds` | 正の数（省略可） | suite 1 本ごとの上限の秒数。すべての静的解析の suite に同じ値を当てる |
| `lint_advisory_suites` | suite の名前の並び（省略可） | 止めない suite。CI で必須でないジョブに結んだ静的解析など、落ちても PR を止めたくない suite を挙げる |
| `lint_ci_only_suites` | suite の名前の並び（省略可） | push の前に打たない suite。手元のほうが CI より遅いと確かめた suite を挙げる。`kind` は `lint` のままなので、cross-refactoring の検証と CI との対応は変わらない |

`lint_ci_only_suites` に挙げてよいのは、次の 3 つを確かめた suite だけである。

- その suite の CI のジョブとステップが、ブランチやパスの絞り込みによらず、単位の PR とスプリントの PR のどれでも動く
- 比べた CI の実行でも、そのステップが動いている
- push より前に見つける必要のある内容（認証情報など）を検査する suite でない。このリポジトリでは `repo-secrets-check` が当たり、`ndf route lint` が push の前に打つ唯一の場所である

`lint_ci_only_suites` と `lint_advisory_suites` の両方に名前のある suite は打たない。

### 上限（`contracts/limits/route.lint.json`）

| 項目 | 値 | 意味 |
| --- | --- | --- |
| `seconds` | 120 | suite 1 本ごとの既定の上限。このリポジトリの最長の実測（7.2 秒）の約 16 倍で、止まった検査を打ち切る安全弁である |
| `margin` | 20 | ステップ全体の上限から取り置く、CLI の起動と結果の書き出しの分 |
| `count` | 3 | 落ちている間に残す回のディレクトリの数 |

### `--log-dir` の下のファイル

| ファイル | 中身 |
| --- | --- |
| `<番号>/` | 回のディレクトリ。suite ごとの出力と結果 JSON の写し `lint.json` |
| `passed.json` | 合格の記録。suite の名前とコマンドは HMAC で持つ |
| `.ndf-lint-key` | HMAC のキー。この利用者だけが読み書きできる |
| `running.json` | 動いている suite のプロセスの組の番号と、確かめに使う識別子 |

## 外部連携

### `ndf route lint`

```
ndf route lint --result <結果 JSON のファイル> --log-dir <回のディレクトリの保存先> --causes-log <同じ原因の記録>
```

結果 JSON の `items` は suite ごとに 1 件で、`kind: lint_run` である。

| 欄 | 意味 |
| --- | --- |
| `suite`・`position`・`command` | suite の名前、選んだ一覧の中の 1 から数えた位置、コマンド |
| `exit_code`・`passed` | 終了コードと合否（打った suite） |
| `skipped`・`skipped_by`・`reason` | 打たなかった suite。`skipped_by` は `not_found`（127）か `budget`（期限で打たなかった止めない suite） |
| `timed_out`・`limit`・`capped` | 時間切れ、使った上限、全体の残りで縮めた上限だったか |
| `retried`・`first_seconds` | 打ち直したか、1 回目の秒数 |
| `advisory` | 止めない suite か |
| `log`・`seconds` | 出力のファイル、秒数 |

`metrics` は `runs`・`failed_suites`・`timed_out_suites`・`skipped_suites`・`advisory_failed_suites`・`unrun_suites`（期限で打たなかった止める suite）・`unretried_suites`・`seconds`・`reused` を持つ。止まった結果では `failed_tests` を空の並びで持つ。

### 作業の種類 `lint-fix`（`contracts/worker/kinds.json`）

プランの保存先の `lint.json` の `items` と、`log` が指す suite ごとの出力を読んで直し、作業場所でコミットする。検査は打ち直さない。`.ndf/` 以下の設定は書き換えない。`test.suites` を編集して suite を外す・緩めると、落ちた検査を直さずに通せてしまうためである。

## エラー処理

| 状況 | 扱い |
| --- | --- |
| 止める suite が落ちた | `check_failed`。`lint-repeat*` が同じ原因の続きを数え、上限の内なら `lint-fix*` が直す |
| 同じ原因の落ちが上限を超えた | `ndf route repeat` が `fix_limit` で止める。キーに suite の名前が入るので、`summary` に載る |
| 止める suite が打ち直しでも時間切れ | `check_timeout` で止まり人へ戻る。上限を上げるには `test.lint_suite_seconds` を書く |
| ステップ全体の期限に当たった | `check_timeout` で止まる。結果 JSON と止めない suite の結果は返す |
| 止める suite のコマンドが見つからない | `deps_missing` で止まり人へ戻る |
| 設定を読めない | `invalid` |
| 回のディレクトリを消せなかった | 結果は変えず、次の回に消し直す |
| 外側の上限で止められた | suite の組へ SIGKILL を送ってから終わる。残った組は次の回の最初に確かめてから止める |

## セキュリティ

- suite の出力・コマンド・名前は、ログ・結果 JSON・状態のファイルへ書く前に認証情報を伏せる（`ndf.adapters.run_log.redact_output`）
- 合格の記録は suite の名前とコマンドを HMAC で持つ。キーの無いハッシュは、短い秘密なら総当たりで戻せるためである
- suite へ渡す追加の環境変数は、リモートの既定ブランチの設定だけが決める。承認を経ていない作業ブランチの変更で、秘密の変数を子へ渡させないためである
- `--result`・`passed.json`・`--causes-log`・`running.json` は、NDF の書いたファイルと確かめられたときだけ消すか置き換える
- 直す worker は `.ndf/` 以下の設定を書き換えない

## 運用

- 静的解析が落ちたときは、進行の記録の `summary` が指す回のディレクトリで、suite ごとの出力を読む
- 必須でない静的解析が落ちたままのリポジトリは、その suite の名前を `test.lint_advisory_suites` に書くまで、単位の PR が直しに行くか同じ原因の上限で止まる。止まった停止理由に suite の名前が載るので、書くべき名前は分かる
- 実測で 120 秒を超える静的解析（型検査など）を持つリポジトリは、`test.lint_suite_seconds` で上げる
- 手元のほうが遅い静的解析は、`ndf route lint` の起動から終了までを外から 1 回計時し、終わった CI の実行と比べて確かめてから `test.lint_ci_only_suites` に挙げる
- 回のディレクトリはプランの保存先の中にあり、プランの保存先と一緒に片付く。片付けの契機は https://github.com/devbasex/ai-plugins/issues/5130 が決める

## テスト観点

- CI テストの宣言と静的解析の suite を持つ設定で組んだプランで、3 つの push の直前が静的解析のステップである
- `ndf route lint` が設定の `kind: lint` の suite の `command` を設定の順に打ち、`kind: test` の suite と `scope_command` を打たない。`test.lint_ci_only_suites` の suite を打たない
- 落ちる suite の設定で流すと、`lint` → `lint-repeat` → `lint-fix` → `lint` と進み、通るまで `push` を打たない。`lint-reviewed`・`lint-fixed` で落ちて直すと元の push へ戻り、`pr`・`ci-before-review` を通らない
- 同じ suite が続けて落ちると上限を超えた回で `fix_limit` になり、`summary` に suite の名前が入る。suite の集まりが変われば数え直し、`ndf route lint` が通った後は 1 回目から数える
- 修正の後に push へ向かうルートが、CI テストの宣言がある・無いの両方で静的解析のステップを通る。ほかのテンプレートの `base-sync`・`fix-base`・`fix-push` の行き先は `push` のまま
- CI テストの宣言が無く静的解析の suite がある設定では、静的解析のステップと手元のテストのステップの両方がある
- 静的解析の suite が無い設定では、単発と工程の両方の入口で、組んだプランが今までのプランと一致する
- 時間切れの止める suite は止める suite をすべて打った後に 1 回だけ打ち直され、2 回目も超えれば `check_timeout` になる。全体の秒数を小さくすると、上限が期限までの残りに縮む
- 止めない suite の落ちと上限超えは `ok` で、`advisory_failed_suites` に載る
- 止める suite の 127 は `deps_missing`、止めない suite の 127 は `skipped` で `ok` になる
- 同じ木・同じ suite・同じ上限で打つと、起動する関数を呼ばずに `reused` が真になる。未コミットの変更があるか、止める扱いへ戻した suite が前の回で通っていなければ打つ
- 落ちた回のディレクトリが次の回の後も残り、通った回の後はその回だけが残る
- SIGTERM で suite の組へ SIGKILL が送られ、残った組は次の回の最初に止められる
- 再開の始まりは組んだプランにある `test`・`lint`・`push` の最初のステップになる。`lint` の無い前の版の値からは静的解析のステップの無いプランで続ける
- テストはコマンドを起動する関数・時計・木の照会を差し替え、子のプロセスを起動せず実際の時間を待たない。手元と CI の速さの比較は範囲テストで縛らない（マシンの速さで合否が変わるため）

## 関連リンク

- 元の Issue: https://github.com/devbasex/ai-plugins/issues/5007
- スプリントの PR: https://github.com/devbasex/ai-plugins/pull/5202
- CI テストの宣言: [ndf-ci-only-tests.md](ndf-ci-only-tests.md)
- 手順書: `plugins/ndf/skills/development-workflow/SKILL.md` の「テストを CI に寄せる」、`plugins/ndf/agents/worker.md`
