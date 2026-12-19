# NDF の文書

NDF が何をし、どう作られているかを読むための一式である。機能の分け方を、すべての文書の共通の軸にする。

| 知りたいこと | 文書 |
| --- | --- |
| なぜ作り、何ができるか | [要求定義書](requirements.md) |
| 手続きの目的と、変更ごとに通す手続き | [開発方法論](methodology.md) |
| 全体の組み立てと、その理由 | [設計書](design.md) |
| 機能ごとの作りと、その理由 | [詳細設計書](detail/) |
| コマンドの使い方の例 | [コマンドの見本](mock/ndf-run.md) |
| これから作るもの | [実装計画](plan.md) |

## 機能の一覧

機能ごとの詳細設計書が、先頭の `covers:` で受け持つコードのパス（根からの glob）を持つ。テスト（`tests/`）・説明（`README.md`・`docs/`）・`uv.lock` を除くすべてのファイルが、ちょうど 1 つの機能に当たる。長くて分けた続きの文書（`detail/run-status.md`・`detail/run-report.md`・`detail/run-refactoring.md`・`detail/run-skills.md`・`detail/queue-verify.md`・`detail/roles.md`）は `covers:` を持たず、元の文書が受け持つ。`ndf run` を使った例は[コマンドの見本](mock/ndf-run.md)にある。

| # | 機能 | 詳細設計書 |
| --- | --- | --- |
| 1 | Issue からマージ・リリースまでの自動開発 | [detail/run.md](detail/run.md)（進み具合の読み方は [detail/run-status.md](detail/run-status.md)、時間と費用の集計は [detail/run-report.md](detail/run-report.md)、負債の測定とリファクタリングは [detail/run-refactoring.md](detail/run-refactoring.md)、AI に読ませる Skill の基準は [detail/run-skills.md](detail/run-skills.md)）・人の承認 [detail/approval.md](detail/approval.md)・並行開発の計画を回し続ける [detail/queue.md](detail/queue.md)（マージ後に残る確かめを流す設計は [detail/queue-verify.md](detail/queue-verify.md)。作る前の承認待ち） |
| 2 | リリース | [detail/release.md](detail/release.md) |
| 3 | テスト・CI・マージ | [detail/ci.md](detail/ci.md) |
| 4 | 作業場所の用意と片付け | [detail/worktree.md](detail/worktree.md) |
| 5 | AI の起動 | [detail/ai-launch.md](detail/ai-launch.md) |
| 6 | 外部サービスとの接続 | [detail/external-services.md](detail/external-services.md) |
| 7 | 操作の見張り | [detail/hooks.md](detail/hooks.md) |
| 8 | 導入と起動 | [detail/install.md](detail/install.md) |
| 9 | 設定と規約 | [detail/settings.md](detail/settings.md)（ユーザー・所有PC・コンテナごとに設定を分ける[設定のスコープ](detail/settings.md#設定のスコープ)を含む） |
| 10 | 開発の手順と知識 | [detail/skills-development.md](detail/skills-development.md) |
| 11 | 文書の作成 | [detail/documents.md](detail/documents.md) |
| 12 | Issue の棚卸しと作業の記録 | [detail/backlog.md](detail/backlog.md) |
| 14 | 複数の AI によるレビューとリファクタリング | [detail/cross.md](detail/cross.md) |
| 15 | E2E テストの計画・実装・証跡（別のプラグイン playwright-kit） | [detail/playwright-kit.md](detail/playwright-kit.md) |
| 16 | 判断の材料を持つ質問 | [detail/ask.md](detail/ask.md)（3 つの役・判断のはしご・人との窓口のアダプターの設計は [detail/roles.md](detail/roles.md)） |
| 17 | 会話の入り口と中継 | [detail/relay.md](detail/relay.md) |
