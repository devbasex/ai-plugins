# #5007 受け入れ条件 10 の計測の記録

条件 10 は「手元の静的解析が、CI が同じ静的解析の結果を返すまでより短い」である。確かめ方は設計書の決定 9（[issue-5007-design.md](./issue-5007-design.md)）にあり、この記録が値と判定の正本である。

## 判定

**速い**（手元 19.07 秒 ＜ CI の下限 24 秒）。記録の区分は `--pre-merge 10=issues/issue-5007-criterion10.md`（マージ前）。

## 手元の計測（手順 1）

- 測ったコミット: `2e95d443fe5a53aae5f3c5a93f085d725352a9f9`（作業場所の HEAD）
- 打ったコマンド: 作業場所の `plugins/ndf/bin/ndf route lint --result <一時ディレクトリ>/lint.json --log-dir <一時ディレクトリ>/lint-logs --causes-log <一時ディレクトリ>/lint-causes.jsonl`（プランの `lint` ステップと同じ引数。出力先は手動確認用の一時ディレクトリ）
- 起動から終了までを外から計時した秒数: **19.07 秒**（`lint.json` の `metrics.seconds` は 17.957 秒）
- 使える回の条件: `status` は `ok`、`metrics.reused` は偽、`timed_out_suites`・`skipped_suites`・`unrun_suites` は空。`runtime-plugin-validate` の出力に `claude CLI not found` は無い。測り直しはしていない。飛ばした検査は無い
- 完了の定義の手動確認: `lint.json` の `items` は設定の静的解析の suite 10 本（`script-structure`・`ndf-contracts`・`lint`・`runtime-plugin-build-check`・`skill-frontmatter-check`・`skill-repo-assumptions-check`・`skill-shell-vars-check`・`repo-secrets-check`・`runtime-plugin-validate`・`doc-line-limit-check`）と一致した。この 1 回の `lint.json` を計測と手動確認の両方に使い、別に打っていない

測った時点の `.ndf/project.json` の `test` のセクションの静的解析の suite（名前: コマンド）と、suite ごとの手元の秒数:

| suite | コマンド | 手元の秒数 |
| --- | --- | --- |
| script-structure | `python3 scripts/check-script-structure.py` | 0.498 |
| ndf-contracts | `python3 scripts/check-ndf-contracts.py` | 2.737 |
| lint | `bash scripts/check-lint.sh` | 1.969 |
| runtime-plugin-build-check | `bash scripts/build-runtime-plugins.sh --check` | 0.286 |
| skill-frontmatter-check | `python3 scripts/check-skill-frontmatter.py` | 0.204 |
| skill-repo-assumptions-check | `python3 scripts/check-skill-repo-assumptions.py` | 1.826 |
| skill-shell-vars-check | `python3 scripts/check-skill-shell-vars.py` | 0.147 |
| repo-secrets-check | `python3 scripts/check-repo-secrets.py` | 2.965 |
| runtime-plugin-validate | `bash scripts/validate-runtime-plugins.sh` | 7.12 |
| doc-line-limit-check | `python3 scripts/check-doc-line-limit.py --root .` | 0.102 |

## 比べた CI の実行（手順 2）

- 組: 単位の PR 5158（https://github.com/devbasex/ai-plugins/pull/5158 ）・head SHA `a50a33a90e471cc9658756bb699cdf3bff30ca5f`・イベント `pull_request`。このスプリントでマージ済みの単位の PR は 5153 と 5158 で、使える組は両方にあり、実行が作られた時刻が新しい 5158 を選んだ
- 使える条件: 対象の 3 つのワークフローに、その組の実行がちょうど 1 つずつあり、どれも `run_attempt` は 1 で完了している。手元と同じコマンドを打つステップはどれも `success` で、開始と終了の時刻を持つ
- run ID: `Script structure` 47069084793・`Lint` 47069084960・`Runtime plugin validation` 47069084970（どれも作成 2026-12-03T08:43:17Z）

## CI の時間の下限（手順 3）

実行が作られた 2026-12-03T08:43:17Z から、同じコマンドを打つステップがすべて終わった最後の時刻 08:43:41Z（`ndf-contracts-check` ジョブの `Check the NDF entrypoint contracts`）までの **24 秒**。イベントが起きてから実行が作られるまでの待ちを含まない下限である。

## 手元のほうが遅い suite

判定が「速い」なので、suite を外す手順は行わない。`test.lint_ci_only_suites` は書かない。`.ndf/project.json` は変えていない。

## 計測の後に変えたもの

無し（最初の push の前に測った）。
