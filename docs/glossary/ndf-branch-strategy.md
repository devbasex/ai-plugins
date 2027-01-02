# 用語集: NDF のブランチ戦略（`ndf-branch-strategy`）

この文書は `docs/glossary/glossary.json` から作る。手で直さない。索引は `docs/glossary.md` にある。

ブランチ戦略の設定がベースブランチ・スプリントブランチ・リリース方式・ユニット・承認の受け方を決めるときの語

| 語 | 識別子 | 意味 | 廃止した語 | 廃止した識別子 | SSOT |
| --- | --- | --- | --- | --- | --- |
| ベースブランチ | — | Pull Request のマージ先で、スプリントどうしを結合して試すブランチ。開発版のチャネルを兼ねることがある。設定の `base_branch`。worktree とスプリントブランチの分岐元はスプリントの起点が決める | 起点のブランチ | — | `plugins/ndf/skills/development-workflow/references/glossary.md` |
| スプリントブランチ | — | Issue の Pull Request を集め、ベースブランチへの Pull Request をスプリントで 1 本にするブランチ（`sprint/<名前>`） | ミッションブランチ、ミッションのブランチ | — | `plugins/ndf/skills/development-workflow/references/glossary.md` |
| ブランチ運用の設定 | — | 旧い設定の 1 つ。スプリントの起点・ベースブランチへ入れる時点・文書の Pull Request のマージ先・本番へのリリース方式を書いた `.ndf/worktree.json` の `branch_flow`。ブランチ戦略の設定（`.ndf/project.json` のセクション `branch_strategy`）へ移し、残っていると読む部品が止まる | — | — | `plugins/ndf/skills/development-workflow/references/glossary.md` |
| スプリントの起点 | — | スプリントブランチと worktree を切る元のブランチ。ベースブランチか本番チャネルをチャネルの名前で指す。ブランチ運用の設定が決め、無ければベースブランチ | — | — | `plugins/ndf/skills/development-workflow/references/glossary.md` |
| 結合ブランチ | — | ベースブランチを、スプリントブランチを入れてスプリントどうしの組み合わせを試す役割で呼ぶときの名前。開発版のチャネルを兼ねることがある | — | — | `plugins/ndf/skills/development-workflow/references/glossary.md` |
| リリースブランチ | — | 本番チャネルへ入れる変更を集め、バージョンを上げるブランチ（`release/v<バージョン>`） | — | — | `plugins/ndf/skills/development-workflow/references/glossary.md` |
| 本番へのリリース方式 | — | 本番チャネルへ何をどう入れるか。ベースブランチを丸ごと出すか、本番チャネルから切ったリリースブランチへ選んだリリースするスプリントを集めるか。ブランチ運用の設定が決める。リリースの組み方（まとめたリリースを組むか）とは別の軸 | — | — | `plugins/ndf/skills/development-workflow/references/glossary.md` |
| 本番チャネルの設定 | — | 本番チャネルのブランチの origin 上の先頭にあるブランチ運用の設定（`origin/<本番チャネル>:.ndf/worktree.json`）。本番チャネル宛の検査とスプリントに属さないリリースのプランが読む | — | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-branch-flow-declaration.md` |
| 開始時の記録 | — | スプリントの目録（`sprint.json`）の `ブランチ運用` に、スプリントを始めたときに書いたブランチ運用の設定の値。スプリントの後の工程はこれを読み、設定を読み直さない | — | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-branch-flow-declaration.md` |
| 文書の Pull Request のマージ先 | — | 設計 PR と確定仕様化の PR のマージ先。ほかの PR と同じベースブランチ（ブランチ戦略の設定の `branches.base`。設定が無ければリモートの既定ブランチ）で、文書だけの宛て先を選ぶ設定は無い | — | — | `plugins/ndf/src/ndf/domains/run/destination.py` |
| リリースするスプリント | — | 選んで集めるリリース方式で、リリースが選ぶ 1 つのブランチ。本番チャネルに含まれていないコミットを持つスプリントブランチ | リリースの単位 | — | `plugins/ndf/skills/development-workflow/references/glossary.md` |
| ユニット | — | 1 本の PR にまとめ、1 回のコードレビューを掛ける変更のまとまり。実装計画の欄が決め、実装のプラン 1 本・ユニットの PR 1 本になる。スプリント実行計画はスプリントごとに作業を並べ、ユニットはスプリントの中の実装計画が決める（旧い意味の、ブランチ戦略の設定の `reviews` が書いた PR の種類ごとのレビューの組は、読み手が無いため #3881 で設定ごと消した） | レビューの単位、単位 | — | `plugins/ndf/skills/worktree/references/ndf-settings.md` |
| ユニットの PR | — | ユニット 1 つを載せ、スプリントブランチへ出す PR。実装のプランがこの PR に cross-review を収束まで掛ける | 単位の PR | — | `plugins/ndf/skills/worktree/references/ndf-settings.md` |
| ユニットのファイル | — | 実装計画と組の JSON ファイル。タスクとユニットの SSOT で、実装計画のユニットの表はここから作る | 単位のファイル | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-review-units-file-and-design-gate.md` |
| 実行順 | — | ユニットの依存の深さを表す番号。先に必要なユニットの実行順の最大に 1 を足した値である。ユニットは、先に必要なユニットをすべてマージしたら始める | — | — | `plugins/ndf/skills/tdd-cycle/references/test-quality.md` |
| 分け方の案 | — | 大きさの目安や上限を超えたユニットを、タスクの依存の順に区切り直した案 | — | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-review-units-file-and-design-gate.md` |
| つなぎ目 | — | スプリントの PR の差分のうち、すべてのユニットの PR をスプリントブランチへマージした時点（集めた時点）の後に入ったコミット。工程「コードレビュー」はここだけをレビューし、ここにコードのファイルが無ければ工程を飛ぶ | — | — | `plugins/ndf/skills/tdd-cycle/references/testing-levels.md` |
| 集めた時点 | `gathered` | すべてのユニットの PR をスプリントブランチへマージした時点のスプリントブランチのコミット。工程「実装」の出力 `gathered` に書き、工程「コードレビュー」の起点になる | — | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-review-units-and-refactoring-timing.md` |
| PR の種類 | — | NDF のプランが出す PR の分け方。実装 PR・スプリントの PR・リリースブランチの PR・設計 PR・確定仕様化の PR の 5 つ | — | — | `plugins/ndf/skills/worktree/references/ndf-settings.md` |
| スプリントの PR | — | スプリントブランチからベースブランチへ出す、検査のプランの PR | — | — | `docs/ndf/detail/release.md` |
| 未検査の差分 | — | 前回の検査の後に入った差分。最後の検査の範囲（#3126）と同じ取り方 | — | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-branch-flow-review-units.md` |
| リリース方式 | `release_strategy` | スプリントの変更を本番チャネルへ入れる方法。ブランチ戦略の設定の `branch_strategy.release_strategy`。`merge_base_branch` はベースブランチを丸ごと、`release_branch` は選んだスプリントブランチだけをリリースブランチへ集めて入れ、`trunk` はスプリントブランチを本番ブランチへ直接入れる | 取り込み方 | — | `docs/ndf/detail/run.md` |
| 環境ブランチ | — | 検証や本番の環境へ載せるブランチ（`qa/*`・`staging/*`・`release/*` など）。`/ndf:cherry-pick-pr` の引数で指し、短命ブランチの Pull Request のマージ先になる | — | — | `docs/ndf/detail/release.md` |
| 短命ブランチ | — | 環境ブランチの HEAD から切り、選んだコミットだけを cherry-pick して環境ブランチ宛の Pull Request を出すためのブランチ（`<元のブランチ>-for-<環境ブランチのスラッシュ以降>`）。マージした後に消す | — | — | `docs/ndf/detail/worktree.md` |
| ブランチ戦略の一覧 | — | 選べるブランチ戦略（merge_base_branch・release_branch・trunk）の一覧 | 取り込み方の表、取り込み方の行 | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-next-terms-and-settings-renames.md` |
| 検証ブランチ | — | マージの前に変更を試すためのブランチ（preview ブランチ） | 検証用ブランチ | — | `docs/ndf/detail/run.md` |
| 一時マージコミット | — | merge queue が必須のチェックに通すために作る一時のマージコミット（merge group） | 一時のコミット | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-next-terms-and-settings-renames.md` |
| merge queue への追加 | — | 承認済みのコミットを指定して PR を merge queue へ入れること（enqueue） | キューへの投入 | — | `docs/ndf/detail/external-services.md` |
| マージ先 | — | PR をマージする先のブランチ | 宛先 | — | `docs/ndf/detail/run.md` |
| ブランチ戦略の設定 | — | リポジトリのブランチ戦略・リリース・マージの方法論を表す、1 つの設定ファイルの 1 つのセクション。スプリントの起点・PR のマージ先・結合のしかた・リリースの形と版数の保存先・チャネル・承認を取る場所・マージの主体と方式・マージ前に試す場・CD の有無を持つ | — | — | `plugins/ndf/skills/pr/SKILL.md` |
| 承認前の試用 | — | リリース承認ゲートの前に、変更を入れて使えるところ。ブランチ戦略の設定の値から、開発版のデプロイ・版上げの PR の head からのインストール・verify の試す場のどれかに決まる。pace: auto / fast を使ってよい条件になる | — | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-release-production-land-and-trunk-sprint.md` |
| 旧い設定 | — | ブランチ戦略の設定へ移す前の、.ndf/worktree.json・.ndf/project.json・.ndf/release.json などに分かれたブランチ戦略・マージ・リリースのキー。移行のコマンドと旧い設定の検査だけが読む | — | — | `plugins/ndf/skills/worktree/references/ndf-settings.md` |
| 値の根拠 | — | 既存リポジトリでブランチ戦略の設定の値を決めた事例（PR・ブランチ・タグ・Release・ruleset・CI のワークフロー）か文書の箇所。番号・パス・行で指し、設定の作成の結果に残す | — | — | `plugins/ndf/skills/refactoring/references/characterization-tests.md` |
| 代表のリポジトリの種類の既定 | — | 代表のリポジトリの種類（web-develop・web-trunk・mobile・docs・plugin）ごとのブランチ戦略の設定の値の行。branch-strategy-presets.json に持ち、新規のリポジトリで設定を作るときに書く | — | — | — |
| 承認の対象 | — | リリース承認ゲートで承認する PR。release_pr（版上げの PR）か production_pr（本番ブランチ宛ての各 PR）で、ブランチ戦略の設定の approval.target が決める | — | — | `plugins/ndf/skills/release/references/release-workflow.md` |
| 承認の受け方 | — | リリースの承認をどこで受けるか。gate（リリース承認ゲート）か review（GitHub のレビューの承認をゲートの回答として読む）で、ブランチ戦略の設定の approval.via が決める | — | — | `plugins/ndf/skills/release/references/operation-run.md` |
| 承認の要る所 | `approval_paths` | 差分が触れたら、承認の対象やフェーズによらず、Issue の PR のマージの前に人の承認を待つファイルのパターンの並び。ブランチ戦略の設定の approval.required_paths が決める | — | — | `docs/ndf/detail/approval.md` |
