# 計測の記録

**消える記録から集計値だけを残す置き場である。** 生の記録・会話の本文・リポジトリ名・会話の ID は
置かない。各ファイルは集計した日時点の値で、以後の記録の増減には追随しない。

| 置き場所 | 中身 | 作り方 |
| --- | --- | --- |
| [ndf-token-usage/](ndf-token-usage/README.md) | ndf の版ごとのトークン消費と所要時間（#893）。`records.jsonl` が 1 行 1 記録で版・モード・モデル・Claude Code の版・cross-review の担当で分けた値、`latest.md` が最新の記録の版の軸の表（#2976） | `python3 scripts/token-usage.py`（引数はファイルの「作り方」の節） |
| [ndf-cost-and-lead-time/](ndf-cost-and-lead-time/2026-11-10.md) | 開発の費用（層・起動の形・工程・Skill 別の token と USD）と速さ（リリース・課題とスプリントのリードタイム・テストの時間）の週次の集計と、無駄の仮説の検証。`<集計日>.md` が結論、同名のディレクトリが CSV | transcript と使用量の帳簿（`plugins/ndf/scripts/usage-report.py`）、`gh`・`git` の集計（手順はファイルの「作り方」の節） |
| [ndf-run-derailment/](ndf-run-derailment/2026-12-21.md) | `ndf run` の脱線（動いているが進んでいない AI）を上限の前に見つける印の、過去の記録での効き目（見つけた割合・誤って止めた割合・節約と判定の費用。#6827） | `ndf run` の記録の DB と `git` の集計（手順はファイルの「作り方」の節） |
| [ndf-run-risk-review/](ndf-run-risk-review/2026-12-21.md) | 初期開発（`prototype`）の見分けとレビュー（#6873）を、マージ済みの PR 30 件に掛けた実測（レビューに回る割合・critical と major の数・見当違いの数・費用。#6891） | `ndf.domains.run` の工程の関数を、マージの前へ戻した作業場所に掛ける（手順はファイルの「作り方」の節） |
| [ndf-merge-batch/](ndf-merge-batch/2026-12-22.md) | マージを待つ PR をまとめて検査し、落ちたら二分する案（#6825）の効き目。流し直しの回数と原因・マージまでの時間の中央値・縮む上限 | `ndf run` の記録の DB と `gh` の集計（手順はファイルの「作り方」の節） |
| [ndf-step-conditions/](ndf-step-conditions/2026-12-26.md) | ほぼ動かない 2 つの工程（受け入れ条件の見直し・実装の後の分割の見直し）が動くべきだった例と、条件を広げたときの読ませる量の増え（#7199） | `ndf run` の記録の DB と `gh` の集計、工程の指示を過去の Issue に掛けた実測（手順はファイルの「作り方」の節） |
| [pipeline-benchmark/](pipeline-benchmark/2026-12-21.md) | 工程の効き目の評価（SWE-bench Live。#6826）の、比べる形ごとの点・費用・時間と落ちた問題の分類 | `experimental/ndf/pipeline_benchmark.py`・`pipeline_benchmark_run.py`（[設計](../ndf/detail/pipeline-benchmark.md)の「流す手順」） |
