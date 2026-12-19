# 用語集: NDF の外部 CLI 委譲（`ndf-agent-cli`）

この文書は `docs/glossary/glossary.json` から作る。手で直さない。索引は `docs/glossary.md` にある。

cross-review / cross-refactoring が参加者の CLI を選び、起動し、監視し、結果を読むときの語。ランタイム・ホスト・参加者プール・起動結果

| 語 | 識別子 | 意味 | 廃止した語 | 廃止した識別子 | SSOT |
| --- | --- | --- | --- | --- | --- |
| 起動結果 | `launch_outcome` | 担当 CLI の起動 1 回の終わり方。監視の状態と理由、結果ファイルの有無と読めるかを合わせて持つ（LaunchOutcome） | 結末 | — | `https://github.com/devbasex/ai-plugins/blob/2640862b6d16aacac0842b6c6448c7bbe96835be/docs/specifications/cross-review-launch-outcome.md` |
| リトライ可否 | — | 同じ担当を同じ条件で起動し直せば解ける理由か（assignment.relaunch_same_agent）。起動結果ではなく振り替えの規則が持つ | 起動し直しの可否 | — | `https://github.com/devbasex/ai-plugins/blob/2640862b6d16aacac0842b6c6448c7bbe96835be/docs/specifications/cross-review-launch-outcome.md` |
| 結果ファイル | `result_file` | 担当 CLI が書く判定の要約の JSON（<stem>-result.json） | — | — | `docs/ndf/detail/ai-launch.md` |
| 監視結果ファイル | `monitor_outcome` | 監視が起動 1 回ごとに状態と理由を書く JSON（<stem>-monitor.json） | 監視の結果ファイル | — | `https://github.com/devbasex/ai-plugins/blob/2640862b6d16aacac0842b6c6448c7bbe96835be/docs/specifications/cross-review-launch-outcome.md` |
| 監視ログ | — | 起動結果を追記だけで積む記録（monitor-outcomes.jsonl） | 監視の記録 | — | `https://github.com/devbasex/ai-plugins/blob/2640862b6d16aacac0842b6c6448c7bbe96835be/docs/specifications/cross-review-launch-outcome.md` |
| ランタイム | `runtime` | エージェントの CLI の種類。claude / codex / agy / kiro の 4 つで、並びは固定（ALL_RUNTIMES） | — | — | `docs/ndf/detail/hooks.md` |
| ホスト | `host` | 収束ループを起動している CLI のランタイム（host） | — | — | `docs/ndf/detail/worktree.md` |
| 参加者プール | — | Skill ごとに決まる参加者の出発点。cross-review と cross-refactoring で共通の claude / codex / kiro とホスト（default_pool） | 参加の母集合 | — | `https://github.com/devbasex/ai-plugins/blob/2640862b6d16aacac0842b6c6448c7bbe96835be/docs/specifications/cross-review-participants-and-seats.md` |
| 参加者 | `participant` | 参加者プールに --include の者を加え、--exclude の者を除いた一覧。認証確認の対象 | — | — | `docs/ndf/detail/backlog.md` |
| 利用可能な参加者 | — | 参加者のうち参加の確認を通った者（participants.available） | 使える者 | — | `https://github.com/devbasex/ai-plugins/blob/2640862b6d16aacac0842b6c6448c7bbe96835be/docs/specifications/cross-participant-admission-check.md` |
| 認証確認 | — | 参加の確認の最初の種類。確認コマンド（AUTH_PROBES）を走らせ、認証を通っているかだけを見る | 認証の確認 | — | `https://github.com/devbasex/ai-plugins/blob/2640862b6d16aacac0842b6c6448c7bbe96835be/docs/specifications/cross-participant-admission-check.md` |
| スロット | `slot` | 同時に流せる場所の 1 つ分（英語は slot）。ndf supervisor では同時に流す ndf run の 1 本、cross 系では 1 ラウンドで 1 つの CLI プロセスが 1 つを占める | 枠（単独） | — | `docs/ndf/detail/queue.md` |
| フォールバック | `fallback` | 利用可能な参加者が 2 者に満たないとき、足りない分を埋める参加者（participants.fallback） | 埋め合わせ | — | `plugins/playwright-kit/skills/playwright-planning/docs/04-playwright-mapping.md` |
| 実測値 | `observed_model` | CLI の出力かランタイムのセッションの記録から取った、実際に動いたモデル名。状態ファイルの observed | — | — | `plugins/ndf/skills/external-ai/references/cli-claude.md` |
| 指定値 | — | --model で CLI へ渡したモデル名。状態ファイルの requested。未指定なら null | — | — | `plugins/ndf/skills/external-ai/references/cli-claude.md` |
| 主たるモデル | — | 1 回の起動で複数のモデルが動いたとき、実測値として記録する 1 つ | — | — | `plugins/ndf/skills/external-ai/references/cli-claude.md` |
| 分離 | — | 何が動いたか分からない実行を、モデル別の集計に入れず理由だけを報告すること | — | — | `docs/ndf/methodology.md` |
| 起動の記録 | — | 起動 1 回の開始の時刻・作業ディレクトリ・ランタイムを、起動が自分で書いたファイル（<stem>-launch.json） | — | — | `docs/ndf/detail/relay.md` |
| ランタイムの設定 | — | .ndf/runtimes.json。NDF が CLI として起動してよいランタイムの一覧（allowed）と、cross-review の固定の組（review_seats）を持つ。無ければ制限しない | — | — | `plugins/ndf/skills/worktree/references/ndf-settings.md` |
| 固定の組 | `review_seats` | ランタイムの設定の review_seats。cross-review の毎ラウンドのスロットを交代させずにこの 2 つにする | — | — | `https://github.com/devbasex/ai-plugins/blob/2640862b6d16aacac0842b6c6448c7bbe96835be/docs/specifications/cross-assignee-reassignment-on-no-result.md` |
| 担当 | — | レビュー・提案・実装を受け持つ CLI の起動 1 つ。ランタイムと、claude ではアカウントで決まる | — | — | `docs/ndf/methodology.md` |
| 結果なし | — | 担当が結果ファイルを残さずに終わったこと（judge の verdict = no_result、cross-refactoring の failed_attempts） | — | — | `plugins/ndf/skills/pr-review/SKILL.md` |
| 利用上限 | — | 担当の CLI が使用量の上限に当たって止まったこと（起動結果の理由 usage_limit） | — | — | `docs/ndf/detail/queue.md` |
| 振り替え | — | 結果なしの担当の役割を、同じ実行の中で別の担当へ移すこと。同じ担当で起動し直すことは含まない | — | — | `plugins/ndf/skills/AUTHORING.md` |
| 結果なしの記録 | `no_results` | 状態ファイルの no_results。結果なしの 1 回ごとに、担当・理由・振り替えの規則の回答（relaunch / reassign / abort）・振り替え先を追記だけで積む | — | — | `https://github.com/devbasex/ai-plugins/blob/2640862b6d16aacac0842b6c6448c7bbe96835be/docs/specifications/cross-assignee-reassignment-on-no-result.md` |
| 外した担当 | — | 結果なしの記録から導く、同じ実行の残りで割り当てないランタイム（claude ではアカウント） | — | — | `https://github.com/devbasex/ai-plugins/blob/2640862b6d16aacac0842b6c6448c7bbe96835be/docs/specifications/cross-assignee-reassignment-on-no-result.md` |
| 最小の呼び出し | — | 担当を起動するときと同じモデルの指定で、短い固定の質問を 1 回投げて応答が返るかを見る確認。認証確認に続けて行う | — | — | `https://github.com/devbasex/ai-plugins/blob/2640862b6d16aacac0842b6c6448c7bbe96835be/docs/specifications/cross-participant-admission-check.md` |
| 既定のモデル | — | 利用者の CLI の設定も引数の指定も無いときに、CLI が使うモデル | — | — | `plugins/ndf/skills/external-ai/SKILL.md` |
| 参加の確認 | — | 参加者ごとに、認証確認・最小の呼び出し・（設定のモデルを引けなければ）既定のモデルでの引き直しを順に行い、担当に入れるかと理由を決めること（auth.probe_auth が走らせ、assignment.admit が判断する） | — | — | `https://github.com/devbasex/ai-plugins/blob/2640862b6d16aacac0842b6c6448c7bbe96835be/docs/specifications/cross-participant-admission-check.md` |
| モデルを引けない | `model_unavailable` | 担当の CLI が、指定か設定のモデルを使えないと返したこと（参加の確認と起動結果の理由 model_unavailable） | — | — | `https://github.com/devbasex/ai-plugins/blob/2640862b6d16aacac0842b6c6448c7bbe96835be/docs/specifications/cross-participant-admission-check.md` |
| 認証の失効 | `auth_expired` | 認証の状態確認は通るが、更新トークンの失効などで実行のときに認証を作り直せないこと（参加の確認と起動結果の理由 auth_expired） | — | — | `https://github.com/devbasex/ai-plugins/blob/2640862b6d16aacac0842b6c6448c7bbe96835be/docs/specifications/cross-participant-admission-check.md` |
| 既定のモデルへの切り替え | `default_models` | 引数で明示していないモデルを引けない CLI を、既定のモデルで担当に入れること（participants.default_models） | — | — | `https://github.com/devbasex/ai-plugins/blob/2640862b6d16aacac0842b6c6448c7bbe96835be/docs/specifications/cross-participant-admission-check.md` |
| 相手役 | — | cross-review のレビュー担当、cross-refactoring の提案・実装の担当として、ホストから CLI プロセスで起動されるランタイム（#2231） | — | — | `docs/ndf/detail/cross.md` |
| 下限（外部 CLI の） | — | NDF が動くために必要な外部 CLI と本体（gh・claude・codex）の最も古いバージョン。NDF は起動の前に比べ、古ければ起動しない | — | — | `docs/ndf/detail/worktree.md` |
| 起動の設定 | — | NDF が AI を起動するときの、リポジトリごとの指定を持つ .ndf/launch.json。工程ごとの MCP と Tool の指定、安全装置を外すランタイム、起動の実験の指定を持つ | — | — | `plugins/ndf/skills/external-ai/references/cli-codex.md` |
| 起動の承認 | — | 起動の設定の許可を広げる指定を、利用者がそのマシンで認めた記録。内容のハッシュで持つ | — | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-launch-permissions-and-approval.md` |
| 起動の選択肢 | — | 工程とランタイムごとに設定する、起動で選べるモデルと effort の組の並び。先頭が基準の組 | — | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-launch-model-experiment.md` |
| 実験の試行 | — | 起動の組を 1 つ割り付け、効果指標を 1 つ記録する作業のまとまり | 実験の単位 | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-launch-model-experiment.md` |
| 効果指標 | — | 実験の試行の成果の良さを 0〜1 で表す値 | — | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-launch-model-experiment.md` |
| 出現率 | — | 実験の割り付けで、組が選ばれる確率 | — | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-launch-model-experiment.md` |
| 値の出所 | — | 起動のモデルか effort を決めた元（引数・環境変数・実験の割り付け・指定なし） | — | — | `plugins/ndf/skills/quality-gates/references/definition-of-done.md` |
| 値の引き上げ | — | 同じ失敗への 2 回目以降の起動で、モデルか effort を 1 つ上にすること | — | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-launch-model-experiment.md` |
