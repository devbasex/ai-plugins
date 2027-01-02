# 用語集: NDF の CI とテスト（`ndf-ci-test`）

この文書は `docs/glossary/glossary.json` から作る。手で直さない。索引は `docs/glossary.md` にある。

テストの戦略・範囲テストと全体テスト・CI のチェックの待ちと必須のチェックの突き合わせ・差分の種類の語

| 語 | 識別子 | 意味 | 廃止した語 | 廃止した識別子 | SSOT |
| --- | --- | --- | --- | --- | --- |
| スタックしたチェック | — | 実行が終わったのに pending のまま残った CI のチェック | 取り残されたチェック | — | `plugins/ndf/skills/development-workflow/references/glossary.md` |
| テストダブル | — | テストが本物の代わりに差し込む偽の相手 | — | — | `docs/ndf/detail/skills-development.md` |
| 見本 | — | 本物の相手の入出力を記録した JSON。テストダブルはこれだけから応答を組み立てる | — | — | `docs/ndf/detail/settings.md` |
| テストと CI の予算 | — | テストの関数・CI のジョブ・使われない依存・置き換えられる自作の件数の上限 | — | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-split-tables-toolchain-and-budget.md` |
| 文言固定テスト | — | リポジトリで追跡している .md を読み、その文字列・見出し・表の並びを検証するテスト。書かない | — | — | `https://github.com/devbasex/ai-plugins/blob/2640862b6d16aacac0842b6c6448c7bbe96835be/docs/specifications/cross-refactoring-round-tests-and-assess.md` |
| 範囲テスト | — | 変更が触った範囲に限って走らせるテスト | — | — | `plugins/ndf/skills/development-workflow/references/glossary.md` |
| suite の種別 | `kind` | テストの設定（.ndf/project.json の test.suites[]）の 1 件がテスト（test）か静的解析（lint。整形の検査を含む）か。キーは kind。書かなければ test | — | — | `plugins/ndf/skills/development-workflow/references/glossary.md` |
| 起動の失敗 | — | テストのコマンドのプロセスを起動できない、またはシェルが終了コード 126 / 127 を返したこと。テストが落ちたこととは別に扱う | — | — | `plugins/ndf/skills/development-workflow/references/glossary.md` |
| チェック | — | 機械が合否を返すもの。CI のジョブと、mvv-gate.py・doc-lint.py などのスクリプト | — | — | `plugins/ndf/skills/development-workflow/references/glossary.md` |
| 全体テスト | — | リポジトリ全体を範囲にするテストか静的解析。テストは設定の suites[].command、無ければ範囲テストのテンプレートの {paths} を . にしたもの（その旨を注記に残す）。静的解析は設定の command、無ければテンプレートの {paths} を範囲のパスで埋めたもの（範囲のパスが無ければ組まず、その旨を注記に残す） | 全体のテスト | — | `plugins/ndf/skills/development-workflow/references/glossary.md` |
| 消したテスト | — | 着手前に走っていて、着手後の結果（走った・skip・deselect）のどれにも無く、テストのジャーナルに載るテストの nodeid。計測のスクリプトの diff が、着手後の木にその定義が残っていないことを検証する対象 | — | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-whole-test-duration.md` |
| 現状固定テスト | — | 構造を変える前の出力をそのまま期待値にしたテスト。構造を変える前後で同じ出力が出ることを縛る（英語の characterization test） | — | — | `plugins/ndf/skills/refactoring/references/characterization-tests.md` |
| doc-lint | — | 追加した Markdown の行に、検討の痕跡・Issue 番号の由来・比較の語が無いかを見るチェック | — | — | `plugins/ndf/skills/development-workflow/references/glossary.md` |
| テストの戦略 | `strategy` | 範囲テストの走らせ方・全体テストの保存先（手元か CI か）・落ちたテストの見分け方の組。local-full / local-scoped-ci-whole / round-only の 3 つ。設定の test.strategy か、同じ関数が所要から導く（#1334） | — | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-ci-only-tests.md` |
| 範囲テストのテンプレート | `scope_command` | {paths} を引用の外の 1 字句として含むテストのコマンド（設定の scope_command か、{paths} を含む引数）。{paths} をシェルの引用で守った対象の並びへ置き換え、シェルで走らせる。{paths} には、改修の範囲テストではテストのファイルのパス、CI に任せる戦略の着手前のテストではテストの置く場所（ディレクトリかファイル）、静的解析では変更したファイルのパスが入る | 範囲テストの雛形 | — | `plugins/ndf/skills/development-workflow/references/glossary.md` |
| JUnit の保存先 | `junit` | テストのコマンドが JUnit XML を書くファイルの、作業ディレクトリからの相対パス（設定の suites[].junit）。NDF はコマンドへ引数を足さず、このファイルを読む | — | — | `plugins/ndf/skills/development-workflow/references/glossary.md` |
| ジョブの識別子 | — | CI のジョブを指す `<ワークフローのファイルのパス>#<job id>`。`#<job id>` を省くとそのファイルのジョブすべてを指す。設定の suites[].ci_jobs と test.ci_exempt が使う | — | — | `https://github.com/devbasex/ai-plugins/blob/2640862b6d16aacac0842b6c6448c7bbe96835be/docs/specifications/cross-refactoring-lint-suite-and-ci-coverage.md` |
| 除外したジョブ | `ci_exempt` | 手元の検証で走らせないと定義したジョブ。設定の test.ci_exempt に理由と組で書く | — | — | `https://github.com/devbasex/ai-plugins/blob/2640862b6d16aacac0842b6c6448c7bbe96835be/docs/specifications/cross-refactoring-lint-suite-and-ci-coverage.md` |
| 必須のチェック | — | ブランチの ruleset の required_status_checks に context の名前で載ったチェック。落ちるか結果が無いとマージを塞ぐ | — | — | `docs/ndf/detail/ci.md` |
| 定期実行 | `schedule` | ワークフローの実行のうち、起動のイベントが schedule のもの。ndf supervisor はデフォルトブランチの先頭でこれと必須でないチェックが落ちても、Issue にするだけでマージを止めない（#6094） | — | — | — |
| チェックの名前 | — | ジョブの結果が Pull Request に載るときの名前。ジョブの name:（無ければ job id）に matrix の値が付いたもの。必須のチェックはこの名前で検証する | — | — | `docs/ndf/detail/ci.md` |
| 必須にしないジョブ | — | 必須のチェックとの突き合わせで差に数えないと、理由と組で定義したジョブ | — | — | `docs/ndf/detail/ci.md` |
| 突き合わせのチェック | — | ワークフローのジョブから決まるチェックの名前と、マージ先のブランチの必須のチェックと、必須のチェックの設定を突き合わせ、差があれば落ちるチェック | — | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ci-required-checks-reconcile.md` |
| 追加待ちのチェック | — | ruleset の必須のチェックにまだ足していないチェック。足す条件か足さない理由と組で、scripts/required-checks-allow.json の awaiting に書く。突き合わせのチェックは差に数えず、知らせるだけにする | — | — | `docs/ndf/detail/ci.md` |
| 置き換わった失敗 | — | PR の先頭のコミットで、同じチェック（`workflowName` と `name` の組）により新しい項目があるときの古い項目の失敗。CI のチェックの結論に数えない | — | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-ci-wait-superseded-failures-and-infra-wait.md` |
| 基盤待ち | — | Runner が付かずに取り消された CI のジョブ（Runner が付かなかった取り消し）があり、ほかに中身の失敗が無い状態。修正へ回さず、再実行して待ち直す。待ち切れなければ `merge-when-green` は終了コード 75 で止まる | — | — | `docs/ndf/detail/settings.md` |
| Runner が付かなかった取り消し | — | 結論が `cancelled` で、ジョブのステップが 0 件、Runner の名前が空の CI のジョブ。GitHub Actions の障害や Runner 不足で起き、REST のジョブの照会で見分ける | — | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-ci-wait-superseded-failures-and-infra-wait.md` |
| push 前の検査 | — | `core.hooksPath` の `pre-push` フックが `git push` の前に打つ検査。不合格なら push が拒まれる。中身はプロジェクトごとに違う | — | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-sprint-acceptance-check-and-prepush-fix.md` |
| push の修正 | — | 実装のプランで、push 前の検査の不合格を直してコミットし、`pr` のステップを実行し直させる修正の worker（`fix-push` のステップ） | — | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-sprint-acceptance-check-and-prepush-fix.md` |
| 全体テストの実測 | — | 同じリポジトリで先に走った全体テストの壁時計の秒。後のプランと test-run.py が予算なしのテストの上限を決めるときに読む（#1631） | — | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-supervise-test-limits-from-whole-runs.md` |
| テストの上限 | `limits` | test_strategy.limits が返す init_test_timeout・test_timeout・whole_timeout（秒）。ステップの timeout はこれに with_margin の余裕を足した値で、テストの上限には余裕を足さない | — | — | `plugins/ndf/skills/worktree/references/test-execution.md` |
| 全体テストのキー | `whole_key` | 戦略の全体テストのコマンドの集合から作る識別子（whole_key）。全体テストの実測をコマンドごとに分け、コマンドの違う実測を混ぜない（#1631） | — | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-supervise-test-limits-from-whole-runs.md` |
| 文書のファイル | — | 差分のうち、文章として読まれるファイル。既定は Markdown と、用語集の設定が指す用語集のファイルで、プロジェクトの設定（.ndf/project.json の docs）で変えられる | — | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-diff-kinds-and-docs-only-checks.md` |
| コードのファイル | — | 差分のうち文書のファイルでないもの。スクリプト・設定・テスト・ワークフローを含む | — | — | `docs/ndf/detail/backlog.md` |
| テストが読む文書 | — | 文書のファイルのうち、プロジェクトの設定でテストとの対応を定義したもの（用語集・Skill の本文など） | — | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-diff-kinds-and-docs-only-checks.md` |
| 振る舞いの確認 | — | Skill の本文・エージェント定義・手順書を変えたとき、AI がその手順どおりに動くかを実際に起動して確かめること | — | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-diff-kinds-and-docs-only-checks.md` |
| 振る舞いを決める文書 | — | 文書のファイルのうち、AI の振る舞いを決めるもの（Skill の本文・手順書・エージェント定義）。既定は skills/ の下の Markdown と agents/ の直下の Markdown | — | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-diff-kinds-and-docs-only-checks.md` |
| CI テストの設定 | — | `.ndf/project.json` の `test.ci.only: true`。このリポジトリのテストは CI でだけ走らせると表し、設定があれば手元でテストを走らせない | — | — | `plugins/ndf/skills/quality-gates/SKILL.md` |
| 手元のテスト | — | worker・supervisor・プランのステップ・cross-refactoring が、作業しているマシンで走らせるテスト（範囲テスト・全体テスト・指摘の検証・再実行を含む） | — | — | `docs/ndf/detail/ci.md` |
| CI の結果の監視 | — | PR の CI のテストのチェックを、待たずに 1 回だけ読むステップ（`ci-peek`）をプランの区切りに置き、失敗を見つけたら CI の失敗の改修を起動する仕組み | — | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-ci-only-tests.md` |
| CI の失敗の改修 | — | CI の結果の監視が見つけたテストの失敗を直し、同じ PR へ push すること | — | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-ci-only-tests.md` |
| テストのチェック | — | 合否に使う PR のチェックの名前の集まり。`test.ci.check` があればその 1 つ、無ければ `ci.required_checks`、どちらも無ければ head のすべてのチェック | — | — | `docs/ndf/detail/ci.md` |
| 衝突の状態 | `mergeable` | Pull Request をベースブランチへマージできるかを GitHub が計算した値（`mergeable`。MERGEABLE・CONFLICTING・UNKNOWN）。CONFLICTING の Pull Request では GitHub が pull_request のワークフローを起動しない | — | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-whole-test-ci-wait-conflict-stop.md` |
| 字面の衝突 | — | `git merge` で、両側がファイルの同じ箇所を変えて自動で合わせられないこと。字面は合わさるがテストが落ちる振る舞いの衝突と区別する | — | — | `docs/ndf/design.md` |
| マージで作り直すファイル | `regenerate` | ほかのファイルから生成され、字面の衝突をしたら、AI を呼ばずに生成のコマンドで作り直して解くファイル（用語集の索引など）。`.ndf/project.json` の `workflow.regenerate` に、パスのパターンとコマンドの組で書く | — | — | `docs/ndf/detail/run.md` |
| CI の待ち | — | CI に任せる戦略の全体テストで、test-run.py が Pull Request のチェックの結論が出るまで照会を繰り返すこと。上限は ci_wait_timeout | — | — | `docs/ndf/detail/run.md` |
| CI | — | Pull Request ごとに自動で走る検査（GitHub Actions のワークフロー） | 継続的統合 | — | `docs/ndf/detail/run.md` |
| 時間で区切った負荷試験 | — | 「N 分流す」のように、流す時間と同時に動かす本数を決めて所要や失敗を測る試験。結果がマシンのスペックで変わるため、受け入れ条件に置かない | — | — | — |
| JUnit の成果物 | `junit_artifacts` | CI のジョブが上げた artifact のうち、JUnit の XML を持つもの。設定ファイルの `test.ci.junit_artifacts` が名前の glob で指し、CI で落ちたテストをログより先に読む元になる | — | — | `plugins/ndf/skills/development-workflow/references/project-analysis.md` |
| ログのパーサー | — | 1 つのテストランナー（suite の `runner`）の CI のログの形から、落ちたテストを `<テストのファイル>::<テストの名前>` の並びで読む部品。外部ライブラリを呼ぶ唯一のモジュールの意味の「アダプター」とは別 | — | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-next-ci-failed-tests-junit.md` |
| テストを確かめる手段 | — | 工程「リファクタリング」が変更の後のテストの合否を確かめる先。必須のチェックがある場合は、指定されたチェックの通過を CI で確認する。テストの合否まで分かるのは、そのチェックにテストが含まれる場合である。必須のチェックが無ければ、CI テストの設定（test.ci.only）が無効で、実行コマンドを持つテストの suite（kind が lint でないもの。省けば test）がある場合に手元で確かめる。どちらも使えなければ、既定の実行条件では理由を記録して工程を飛ばす | — | — | `https://github.com/devbasex/ai-plugins/blob/2640862b6d16aacac0842b6c6448c7bbe96835be/docs/specifications/cross-refactoring-local-test-gate.md` |
| 1 件の所要時間の上限 | — | 1 件のテストが準備を含めて終わるまでの秒の目安。テストの上限（NDF のステップがテストを打ち切る秒）とは別のもの | — | — | `plugins/ndf/skills/tdd-cycle/references/external-dependencies.md` |
| 投入のコントラクト | — | ジョブを積む側が、決めたジョブの種類・引数の形・キューへ積むことの約束。偽のキューで確かめる | — | — | `plugins/ndf/skills/tdd-cycle/references/external-dependencies.md` |
| シャード | — | テストを並列に走らせるために分けた 1 つ分。CI では 1 つのジョブが 1 つのシャードを走らせ、割り当てはテストのファイルごとに行う | — | — | `plugins/ndf/skills/tdd-cycle/references/ci-testing.md` |
| 集約ジョブ | — | すべてのシャードの結果をまとめて 1 つの結論を出すジョブ。必須のチェックにはこのジョブの名前だけを登録する | — | — | `plugins/ndf/skills/tdd-cycle/references/ci-testing.md` |
| 実測秒の表 | — | テストのファイルごとの実測の秒数を持つ表。シャードへの割り当ての重さに使い、JUnit XML から作る | — | — | `plugins/ndf/skills/tdd-cycle/references/ci-testing.md` |
| 件数の突き合わせ | — | 収集したテストの件数と、全シャードが走らせた件数の合計を比べ、違えば止めること | — | — | `plugins/ndf/skills/tdd-cycle/references/ci-testing.md` |
| サービスコンテナ | — | GitHub Actions のジョブが、ワークフローの `services:` で定義して立てるコンテナ | — | — | `plugins/ndf/skills/tdd-cycle/references/ci-testing.md` |
| 移行済みイメージ | — | マイグレーションを適用した DB を作り込んだコンテナのイメージ。タグは作り込みの手順のバージョン・DB のバージョン・移行ファイルの内容から決める | — | — | `plugins/ndf/skills/tdd-cycle/references/ci-testing.md` |
| CPU の割り当て | `cpus` | 手元の検査 1 本が使ってよい CPU の数。重いテストは 4、軽いテストと静的解析は 1 が既定で、suite の cpus で変えられる | — | — | `docs/ndf/detail/ci.md` |
| 割り当ての上限 | `cpu_percent` | マシンで同時に流す検査の、CPU の割り当ての合計の上限。既定は使えるコアの 70%（端数は切り捨て、最小は 2） | — | — | `docs/ndf/detail/ci.md` |
| 外の負荷 | `outside_load` | マシンで使われている CPU のうち、手元の検査の割り当てに入らない分。直近 1 分の平均から求め、空いている CPU が割り当てに足りなければ新しい検査を始めない | — | — | `docs/ndf/detail/ci.md` |
| 軽いテスト | `light` | 範囲テストのうち、並列の指定が無く、フォルダーを含まない 4 つまでのファイルだけを挙げたもの。1 CPU を割り当てて流し、記録には種類 light で残る | — | — | `docs/ndf/detail/ci.md` |
