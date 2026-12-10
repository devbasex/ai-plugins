# プランの CI の待ち: 分割した pytest のジョブの落ちをテストの落ちとして読み、CI の修正へ進む（#4605）

元の Issue: https://github.com/devbasex/ai-plugins/issues/4605

## 何が起きたか

2026-11-27、スプリント（ https://github.com/devbasex/ai-plugins/issues/1959 ）の実装の工程で、ユニットの PR #4596 の実装のプランが、CI の待ちのステップ（`ci`）で止まった。CI では pytest を 6 つのジョブに分けて走らせており、そのうち `pytest (1/6)` でテストが 1 件落ちていた。CI の待ち（`ndf ci watch`）は、この落ちをテスト以外のチェックの落ち（停止理由 `check_failed`）と読んだ。

当時の実装のプランにも、テストの落ち（`test_failed`）と判定した場合に、落ちたテストを読んで自動で直すステップ（`repeat-check` → `ci-fix`）へ進む経路があった。`check_failed` だったため、この経路へ進まずに人の手当てを待つ状態になった。supervisor が手で CI のログを読み、テストを直してプランを `--from ci` で実行し直した。

## 種類

不具合（実装のプランのテンプレートは、CI の待ちにテストを走らせるチェックの名前を渡し、分割したジョブの落ちもテストの落ちとして読んで直すと定めているのに、名前が渡らず、その経路が働かないため）

## 今の姿

プランのテンプレートの CI の待ちのステップは、`ndf ci watch` へ `--test={{tests}}` を渡す（`plugins/ndf/contracts/templates/parts/steps.json` の `ci`）。`tests` は「テストを走らせるチェックの名前（分割したジョブも数える）」で、既定は空の並びである（`plugins/ndf/contracts/templates/params.json`）。

`ndf ci watch` は、落ちたチェックの名前から末尾の分割の番号 `(k/n)` を外し、`--test` の名前と一致すればテストの落ち（`test_failed`）、一致しなければテスト以外の落ち（`check_failed`）と分ける（`plugins/ndf/src/ndf/adapters/ci.py` の `is_test_check`。分割したジョブの照合の仕方は https://github.com/devbasex/ai-plugins/issues/3730 で直した）。

**根本原因**: `tests` の値を埋める所が無い。

- `ndf progress` が差し込みの値を埋める出所の表（`plugins/ndf/src/ndf/progress/invoke.py` の `FILL_SOURCES`）に、`tests` の行が無い。そのため既定の空の並びが使われる
- 単発でプランを組む `ndf route render` も、値を補わない（ https://github.com/devbasex/ai-plugins/issues/4589 ）

`--test` が 1 つも渡らないので、`ndf ci watch` はどのチェックもテストを走らせるチェックと数えず、`pytest (1/6)` の落ちを `check_failed` にする。

2026-12-07 に、このリポジトリで直近に組まれたプラン（`.ndf/var/state/progress-work/73d1f2e68f2d/design/design-g0/design.json`）の CI の待ちのステップを確かめると、`--required=…` は 14 個あり、`--test=…` は 1 つも無かった。main（7c143e01e、NDF 11.3.5）の `FILL_SOURCES` にも `tests` の行は無い。

このリポジトリの設定（`.ndf/project.json`）は、テストの suite として `pytest` と `pytest-ndf` を持ち（`runner` が `pytest`）、どちらも CI のワークフロー `.github/workflows/pytest.yml` で走る。必須のチェックの名前は `pytest` である。

## 起きている問題

PR #4596 の実装のプランの `ci` ステップが返した結果 JSON（抜粋）:

```json
{"summary": "#4596（fbb30d72a40d）の CI: check_failed", "items": [{"kind": "check", "name": "pytest (1/6)", "result": "failure", "job": 140260446970, "test": false}]}
```

組んだプランの `ci` ステップの引数に `--test` が 1 つも無かった。

## 期待する結果

プランの CI の待ちが、待っている PR の HEAD のコミットの設定とワークフローから、テストを走らせるチェックの名前を決める（このリポジトリでは `pytest`）。分割したジョブ（`pytest (1/6)` など）の落ちは `test_failed` になり、実装のプランは `repeat-check` → `ci-fix` へ進む。

## 再現手順

1. `.ndf/project.json` に `test.ci.only: true` があり、pytest を 6 つのジョブに分けて走らせるリポジトリ（ai-plugins）で、実装の工程のプランを組む（`ndf progress` でも `ndf route render implement --set … --add required=…` でもよい。`tests` は渡さない）
2. 組んだプランを流し、ユニットの PR の CI で pytest のテストが 1 件落ちる
3. `ci` ステップが `check_failed` で止まる

## 環境

- 発生: NDF 11.0.43、Claude Code、Linux
- 2026-12-07 の main（7c143e01e、NDF 11.3.5）でも、`FILL_SOURCES` に `tests` が無く、組まれたプランに `--test` が無いことを確かめた

## なぜ困るか

- CI テストの設定を持つリポジトリでは、テストが落ちるたびに実装のプランが自動で直さずに止まる。supervisor か conductor が手でログを読み、直してプランを実行し直すことになる
- 分割したジョブの照合の仕方を直した #3730 の効果が、11 系のテンプレートの経路では出ていない
- PR を作った直後の CI の待ち（`ci-before-review`）では、`check_failed` は静的解析の修正の経路（`repeat-check-lint-before-review`）へ進む。この経路は落ちたテストを手元で通してから push する手順を通らないので、テストの落ちを静的解析の落ちとして扱うことになる

## 目的

- テストの落ちを、プランが自動で直す経路へ確実に乗せることです（プロジェクト MVV の Value 3「同じ手順は毎回同じ結果になる」は、判断が不要な手順は仕組みが進めると定めている。落ちたテストを自動で直す経路へ進めるのは、判断が不要な手順である。あわせて、人の手当てを減らすため）
- どのチェックがテストを走らせるかを、プランを組むたびに人や AI が渡さなくても決まるようにすることです（渡し忘れで経路が変わらないため）

## 対象範囲

含む:
- ~~`ndf progress` が組むプランで、CI の待ちのステップ（`ci-before-review`・`ci` と、ほかのテンプレートの同じステップ）にテストを走らせるチェックの名前が入ること~~ → プランの CI の待ちのステップ（`ci-before-review`・`ci` と、ほかのテンプレートの同じステップ）が、待っている PR の HEAD のコミットから、テストを走らせるチェックの名前を決めること（2026-12-07、設計レビューの指摘。理由は受け入れ条件 1 の変更と同じ）
- 名前の出所は、待っている PR の HEAD のコミットにある次の 2 つである。1 つはリポジトリの設定（`.ndf/project.json`）のテストの suite と必須のチェックである。もう 1 つは、テストの suite の `ci_jobs` が指すワークフローである

含まない:
- `ndf route render` が Issue と設定の値を補わない件（ https://github.com/devbasex/ai-plugins/issues/4589 で扱う。`tests` の補いも同じ Issue の範囲に入るかは、その Issue の要求で決める）
- テスト以外の静的な検査の落ちを CI の修正が拾わない件（ https://github.com/devbasex/ai-plugins/issues/3516 で扱う）
- 分割したジョブの名前の照合の仕方（#3730 で直してある）

## 前提

- 前提 1: テストを走らせるチェックの名前は、リポジトリの設定のテストの suite（`kind` が `test` か、`kind` の無い suite）の CI のジョブ（`ci_jobs`）と必須のチェックの並びから、機械で決められる。決められないリポジトリでは、今と同じく空の並びになり、受け入れ条件 4 の振る舞いになる

## 受け入れ条件

- ~~1. ai-plugins の設定（`.ndf/project.json`）で `ndf progress` が実装の工程のプランを組むと、`ci-before-review` と `ci` のステップの引数に `--test=pytest` が入る~~ → 次の条件へ変更（2026-12-07、設計レビューの指摘。同じスプリントの https://github.com/devbasex/ai-plugins/issues/5041 により、CI の待ちは必須のチェックの並びを PR の HEAD のコミットの設定から読む。テストのチェックの名前だけをプランを組んだ時点の設定から決めると、マージ先の取り込みでテストのジョブが改名されたときに、新しい名前を待てても、その落ちをテストの落ちと読めない）
- [ ] 1. ai-plugins の設定（`.ndf/project.json`）で組んだ実装の工程のプランの `ci-before-review` と `ci` で、CI の待ちが、待っている PR の HEAD のコミットの設定とワークフローから、テストを走らせるチェックの名前を `pytest` と決める
- [ ] 2. 条件 1 のプランで CI の待ちが `pytest (1/6)` の落ちを読むと、停止理由は `test_failed` になり、結果の項目の `test` が真になる
- [ ] 3. 条件 2 の後、実装のプランは `ci` の後に `repeat-check` → `ci-fix` へ進み、`ci-before-review` の後に `repeat-check-before-review` へ進む
- ~~4. テストの suite を持たないリポジトリでもプランを組めて、今と同じく `--test` の無い CI の待ちになる（退行しない）~~ → 次の条件へ変更（2026-12-07、条件 1 の変更に合わせた）
- [ ] 4. テストの suite を持たないリポジトリでもプランを組めて、CI の待ちはテストを走らせるチェックを持たず、今と同じ結果を返す（退行しない）
- [ ] 5. テスト以外のチェック（`lint` など）の落ちは、今と同じく `check_failed` になる（退行しない）

## 影響

| 対象 | 影響 |
| --- | --- |
| 公開インタフェース | ~~変わらない（`ndf ci watch` の引数と結果 JSON の形、プランのテンプレートの差し込みの名前は同じ。組まれたプランの引数に `--test` が増える）~~ → 結果 JSON の形は変わらない。これまで、プランのテンプレートの CI の待ちは `--test={{tests}}` を持っていた。#5041 が入ると、テンプレートから `--test={{tests}}` が消え、`ndf ci watch` の `--test` は、手で必須のチェックの名前（`--required`）を渡す呼び出しでだけ使うようになる。この修正では、プランの CI の待ちがテストを走らせるチェックの名前を決める（2026-12-07、受け入れ条件 1 の変更に合わせた） |
| 重さ | これまで、テストが落ちるたびに実装のプランが止まり、人の手当てを待っていた。修正までの回避の手段は、手でログを読んで直し、プランを `--from ci` で実行し直すことである |
| データ | 変わらない |
| 既存の振る舞い | この Issue の修正により、CI テストの設定を持つリポジトリで、テストを走らせるチェックの落ちが `check_failed` から `test_failed` に変わり、プランの進む先が変わる |

## 検証手段

| 項目 | 手段 |
| --- | --- |
| テスト | `uv run --frozen --project plugins/ndf pytest -c plugins/ndf/pyproject.toml --rootdir plugins/ndf plugins/ndf/tests -q -n 4`（CI テストの設定があるので、合否は PR の CI の `pytest` で決める） |
| 静的解析・型検査 | `bash scripts/check-lint.sh` |
| 手動確認 | リリースの後、テストの落ちたユニットの PR で、実装のプランが `ci-fix` へ進んだことを、プランの状態ディレクトリの `ci.json`（`cause.kind` が `test_failed`）と進捗ログで確かめる |

## 起票者の推定

| # | 条件 | 推定の根拠 | この要求での扱い |
| --- | --- | --- | --- |
| S1 | `ndf progress` の経路でも `tests` が埋まらない | Issue の本文の「起票者の推定」（`FILL_SOURCES` に `tests` のキーが無いことを読んだだけ） | 確かめて採る。2026-12-07 に、`ndf progress` が組んだプランに `--test` が無いことを確かめた（「今の姿」） |
| S2 | `tests` は `.ndf/project.json` の `test.suites` のうちテストの suite の名前（ここでは `pytest`）から埋まる | Issue の本文の「期待する結果」 | 前提 1 として採る。名前の決め方（suite の名前か、CI のジョブの名前か）は設計で決める |

## リクエスト（原文）

Issue の本文（書き手: 起票者、日付: 2026-11-27）を、書き換えずに載せる。

```text
## 起きている問題

実装のプランの `ci` ステップが、分割した pytest のジョブ（`pytest (1/6)`）の失敗を、テストではないチェックの失敗（`check_failed`）と読んで止まった。`ci-fix`（テストの失敗を直す経路）は走らない。

{"summary": "#4596（fbb30d72a40d）の CI: check_failed", "items": [{"kind": "check", "name": "pytest (1/6)", "result": "failure", "job": 140260446970, "test": false}]}

組んだプランの `ci` ステップの引数に `--test` が 1 つも無かった。テンプレート（`contracts/templates/parts/steps.json` の 59 行）は `--test={{tests}}` を持つが、差し込みの値 `tests` を埋める所が無い。

- `ndf route render` は値を補わない（#4589）
- `ndf progress` の経路の出所の表（`src/ndf/progress/invoke.py` の `FILL_SOURCES`）にも `tests` の行が無い

このため、`ci watch` は `is_test_check(name, tests)` を空の `tests` で照合し、`pytest (1/6)` をテストと数えない。

## 期待する結果

`tests` が `.ndf/project.json` の `test.suites` のうちテストの suite の名前（ここでは `pytest`）から埋まり、`ci` ステップが `--test=pytest` を持つ。分割したジョブの失敗は `test_failed` になり、`repeat-check` → `ci-fix` へ進む（#3730 で直した照合の仕方が効く）。

## 再現手順

1. `.ndf/project.json` に `test.ci.only: true` があり、pytest を matrix で分けたリポジトリ（ai-plugins）で、`ndf route render implement --set ... --add required=...` を打つ（`tests` を渡さない）
2. 組んだプランを流し、pytest のテストが 1 件落ちる
3. `ci` が `check_failed` で止まる

## 環境

- NDF 11.0.43（`/home/ubuntu/.claude/plugins/cache/ai-plugins/ndf/11.0.43`）
- Claude Code、Linux

## 影響

CI テストの設定を持つリポジトリでは、実装のプランがテストの失敗を自動で直さず、毎回止まる。supervisor が手でログを読み、直して `--from ci` で打ち直すことになる。#3730 の直しが、11.x のテンプレートの経路では効いていない。

## 起票者の推定

- `ndf progress` の経路でも `tests` が埋まらない。推した出所: `FILL_SOURCES` に `tests` のキーが無いことを読んだだけで、`ndf progress new` の書き出しは試していない

## 由来

PR #4596（#1959 の単位 A2）。プランの `ci` ステップの結果（`plan.state/ci.json`）とプランの引数で見つけた。この単位の受け入れ条件（1959:9・10・14）は起動の承認が対象で、プランのテンプレートの差し込みは含まないため範囲外とした。根拠: Value 3（同じ手順は毎回同じ結果になる）、MVV バージョン 11。関連: #3730（matrix のジョブの照合の仕方。閉じた）、#4589（route render が値を補わない）、#3516（静的な検査の落ちを ci-fix が拾わない）。
```
