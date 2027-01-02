# 用語集: NDF の開発ワークフロー（`ndf-workflow`）

この文書は `docs/glossary/glossary.json` から作る。手で直さない。索引は `docs/glossary.md` にある。

NDF が提供する工程・承認ゲート・モード・ステップの語。development-workflow/references/glossary.md が持つ

| 語 | 識別子 | 意味 | 廃止した語 | 廃止した識別子 | SSOT |
| --- | --- | --- | --- | --- | --- |
| インライン実行 | — | 仕事を渡す実行方式の 1 つ。いまの会話の文脈で行う | — | — | `plugins/ndf/skills/development-workflow/references/glossary.md` |
| オーケストレーター | — | `cross-refactoring` と `cross-review` で、公開・生成物の同期を持ち、担当を回す側。3 層では conductor に当たる | 進行側、レビューを回す側 | — | `plugins/ndf/skills/development-workflow/references/glossary.md` |
| 承認ゲート | `approval_gate` | 人手の承認を求める点。設計承認ゲート（設計 Pull Request のマージ）とリリース承認ゲート（本番系へ届く操作）の 2 つだけ | 関門 | `gate` | `plugins/ndf/skills/development-workflow/references/glossary.md` |
| 承認資料 | — | 承認を求めるときに示すもの。対象を開くためのものと、承認の判断に使うものの 2 層を持つ | 提示物 | — | `plugins/ndf/skills/development-workflow/references/glossary.md` |
| エビデンス | — | 承認資料のうち機械で作れる部分と、conductor が確かめて足した事実。MVV 判定へ渡す | 事実の材料 | — | `plugins/ndf/skills/development-workflow/references/glossary.md` |
| リファクタリング | — | 振る舞いを変えずに構造を直す工程 | 構造改善 | — | `plugins/ndf/skills/development-workflow/references/glossary.md` |
| コードレビュー | — | 実装の差分をレビューし、新しい指摘が出なくなるまで直す工程 | 実装レビュー | — | `plugins/ndf/skills/development-workflow/references/glossary.md` |
| 進捗記録 | — | 工程に入った時点で 1 回打つ記録。リリース後テストだけは、受け入れ条件ごとの記録を投稿してその工程を終えた時点で打つ。Issue の本文の「進行」も同じ 1 回で更新される | 進行の記録、記録のコマンド | — | `plugins/ndf/skills/development-workflow/references/glossary.md` |
| フェーズレポート | — | supervisor（またはプラン）が最後に返す報告 | フェーズの報告 | — | `plugins/ndf/skills/development-workflow/references/glossary.md` |
| 安定版と実験版 | — | NDF の変更の 2 つの経路（stable / experimental）。実験版の保存先は `experimental/ndf/`（配るディレクトリの `plugins/ndf/` の外） | 安定と試行 | — | `plugins/ndf/skills/development-workflow/references/glossary.md` |
| 即時修正 | — | 4 つの条件（`development-workflow` の SKILL.md の「即時修正」）を満たす不具合を、起票せず、その場のプランで直すこと | その場で直す | — | `plugins/ndf/skills/development-workflow/references/glossary.md` |
| 手順 | — | 1 つの Skill の中で順に通す作業。cross-refactoring の提案・リファクタリング計画・テスト追加・実装・検証/修正の 5 つ、document-rebuild の決める（文書形式・文書の目的・言語）・測る・組み直す・整える・測り直すの 5 つ（手順 0〜4） | — | — | `plugins/ndf/skills/development-workflow/references/glossary.md` |
| SSOT | `source` | その事柄の定義を持つ唯一の文書。食い違ったときはこれを正とする | 正本 | — | `docs/ndf/detail/queue.md` |
| conductor | `conductor` | スプリントを持ち、プランを流す役割。人へ問えるかは置かれた場所で決まる（計画の外のセッションは自分で質問、レーンは質問をオーガナイザーへ送る） | — | — | `plugins/ndf/skills/development-workflow/references/glossary.md` |
| worker | `worker` | 1 つの作業（調査・修正・検証・集計）を行うサブエージェント。別のサブエージェントを起動しない | — | — | `plugins/ndf/skills/development-workflow/references/glossary.md` |
| フェーズ | `phase` | supervisor 1 つ（またはプラン 1 本）が通す、連続する工程のグループ。設計・実装・検査・マージ・仕上げ・リリースの 6 つ | — | — | `plugins/ndf/skills/development-workflow/references/glossary.md` |
| 作業種別 | — | worker 1 つが行う作業の分類。調査 / 修正 / 検証 / 集計、どれにも当たらなければその他 | 作業の種類 | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-agent-layers-unattended-run.md` |
| 実行前確認 | — | Skill の手順の途中で、操作の対象を示して利用者の同意を得ること。承認ゲートとは別 | — | — | `plugins/ndf/skills/AUTHORING.md` |
| 取り消せる操作 | — | 失う状態を git 自身が拒むか、事後の手段（ハッシュからの復元・Restore branch・reopen）で元へ戻せる操作。実行前確認なしで進める | — | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-cleanup-and-bundle-closing.md` |
| 最終工程 | — | 棚卸しの前にその実行で最後に通る工程。振り返りを通るなら振り返り（retrospective）、通らずリリース後テストを通るならリリース後テスト（release-verification）、どちらも通らなければデプロイ（release） | 終わりの工程 | — | `plugins/ndf/skills/release/references/release-steps.md` |
| 企画承認 | — | documentation モードの設計承認ゲート。構成案と体裁設計を載せた設計 Pull Request のマージ | — | — | `plugins/ndf/skills/development-workflow/references/approval-request.md` |
| 制作物承認 | — | documentation モードのリリース承認ゲート。production が真の提出先への操作 | — | — | `plugins/ndf/skills/layout-review/SKILL.md` |
| 下書き先 | — | production が偽の提出先。承認の前に書き込んでよい唯一の場所 | — | — | `docs/ndf/detail/documents.md` |
| 工程 Skill | — | development-workflow の工程表が起動する Skill | 工程の Skill | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-worker-agent-and-skill-excerpts.md` |
| 中間通知 | — | 背景の処理を残したまま応答を終えたサブエージェントについて、親へ届く 1 回目の通知 | 途中の通知 | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-token-waits-and-context-cut.md` |
| 報告コピー | — | worker が起動指示の保存先のファイルの末尾へ書く作業の報告のセクション。最後の応答の報告と同じ中身 | 報告のコピー | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-token-waits-and-context-cut.md` |
| 完了マーカー | — | worker が報告コピーを書き終えた後に作る空のファイル（<置く場所>.done） | 完了の目印 | — | `plugins/ndf/skills/external-ai/references/cli-claude.md` |
| 待ちのテンプレート | — | waiting.md が持つ、背景で起動して条件が成り立つまで待つ until ループのコマンド。成り立てば 0、上限に達すれば 124 で終わり、exit=<終了コード> を出す | — | — | `plugins/ndf/skills/development-workflow/references/waiting.md` |
| 横断 Skill | — | 工程表に載らず、どの工程からも呼ばれる Skill（progress-tracking / out-of-scope など） | 工程の外の Skill | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-worker-agent-and-skill-excerpts.md` |
| 抜粋 | — | 呼ぶ側が必要な部分だけを Skill の本文から取り出したもの | — | — | `plugins/ndf/skills/development-workflow/references/glossary.md` |
| 実行方式 | — | 仕事を渡す先の実行の形。インライン実行 / サブエージェント / CLI 実行 / 最小構成の claude -p / スクリプト | — | — | `plugins/ndf/skills/refactoring/references/data-representation.md` |
| スケルトン | — | SKILL.md の実行のセクションに置く bash。利用者はこれをコピーして起動する | 骨組み | — | `plugins/ndf/skills/design/references/design-writing.md` |
| 通過記録 | — | 通過工程を Issue ごとに残したファイル | — | — | `plugins/ndf/skills/development-workflow/references/glossary.md` |
| 必須ルール | — | 分割と並行の手法を担当へ任せたうえで、それでも守る規則 | — | — | `plugins/ndf/skills/logging-guidelines/SKILL.md` |
| 収束ループ | — | 新しい指摘が出なくなるまで回すレビューと修正。リファクタリング・コードレビュー・ドキュメントレビューが持つ | — | — | `plugins/ndf/skills/development-workflow/references/glossary.md` |
| ボード | — | 進行を記録する GitHub Projects のプロジェクト 1 つ。設定が無ければ何も動かない | — | — | `plugins/ndf/skills/development-workflow/references/glossary.md` |
| 通過工程 | — | ある Issue について、進捗記録が実際に書かれた工程の集合 | — | — | `plugins/ndf/skills/development-workflow/references/glossary.md` |
| 承認ラベル | — | 人間が設計を承認したことを表す Pull Request のラベル。無ければ hook が設計 Pull Request のマージを拒む | — | — | `plugins/ndf/skills/development-workflow/references/glossary.md` |
| マイルストーン | `milestone` | 着手の順序を表す Issue のまとまり。スプリントはこの中から切り出す | — | — | `plugins/ndf/skills/development-workflow/references/glossary.md` |
| 工程 | `stage` | 工程表（モードごとに起動する Skill の表）の 1 行。要求と受け入れ条件・設計・実装・リリースなど | — | — | `plugins/ndf/skills/development-workflow/references/glossary.md` |
| スイッチポイント | — | フェーズの中で supervisor を替える点。収束ループの前で hook が決める | — | — | `plugins/ndf/skills/development-workflow/references/glossary.md` |
| 3 層 | — | スプリントの中の工程を conductor → supervisor → worker の順に起動して通す形。ロール層のうち conductor・supervisor・worker の 3 つ | — | — | `plugins/ndf/skills/development-workflow/references/glossary.md` |
| 最小構成の `claude -p` | — | Tool と指示を絞った 1 回の判断。judge のステップと MVV 判定が使う | — | — | `plugins/ndf/skills/development-workflow/references/glossary.md` |
| 実行レベル | — | 仕事を渡す実行方式の LLM の使い方の水準。レベル 1 = スクリプト、レベル 2 = 分類の判断、レベル 3 = インライン実行の LLM | — | — | `plugins/ndf/skills/development-workflow/references/glossary.md` |
| モード | `mode` | 変更の目的物で決める工程の振り分け。上から operation / documentation / standard / legacy-refactor / light | — | — | `plugins/ndf/skills/development-workflow/references/glossary.md` |
| モードの切り替え | `switch` | ndf run の途中（実装の後とデプロイの前）に、AI が Issue と差分から後の工程のモードを strict へ上げるか軽い工程へ下げるかを決め、その工程の定義へ移ること。一度上げた後は下げない | — | — | `plugins/ndf/contracts/workflow/run/switch.md` |
| 仕様の変化の説明 | `behavior_change` | 変更で仕様がどう変わるかを、変わる前と後の具体例（入力と結果）で、コードでなく要求と設計の言葉で書いた説明。ndf run が実装の後に実物から書かせ、本番へのマージの承認の材料に載せる | — | — | `docs/ndf/methodology.md` |
| 検査 | — | リファクタリング・コードレビュー・完了判定・Pull Request を通すフェーズ。fast ではトリガーが立ったときだけ、前回の検査からの差分に流す。コードレビューだけは開発版ごとに流す（--review-only） | — | — | `plugins/ndf/skills/development-workflow/references/glossary.md` |
| 完了判定 | — | コマンドの証跡で完了を判定する工程。スクラムの完了の定義に当たる | — | — | `plugins/ndf/skills/development-workflow/references/glossary.md` |
| 実装計画 | — | implementation-plan が issues/ に書く、実装の前の計画 | — | — | `plugins/ndf/skills/development-workflow/references/glossary.md` |
| 確定仕様化 | — | 完了した実装計画を docs/ の確定仕様へ書き直す工程 | — | — | `plugins/ndf/skills/development-workflow/references/glossary.md` |
| 振り返り | — | 進め方で変えることを記録し、起票の取りこぼしを拾う工程 | — | — | `plugins/ndf/skills/development-workflow/references/glossary.md` |
| スプリント | `sprint` | 1 回のリリースとして出す Issue と Pull Request のセット。版数を持つプロジェクトでは 1 つのバージョンになる。期間ではなく、1 回のリリースとして出す中身で切る。工程はスプリントごとに 1 回ずつ通し、モードもスプリントで 1 つにする | ミッション、ライン | — | `plugins/ndf/skills/development-workflow/references/glossary.md` |
| プロジェクト | — | 主リポジトリ 1 つとサブリポジトリの集まり（Neural Development Factory の定義）。リポジトリが 1 本だけのときもその場合として含む。GitHub Projects・Claude Code の project など他のサービスの名前は、そのサービスの意味のまま使う | — | — | `docs/ndf/detail/worktree.md` |
| スプリント状態ファイル | `sprint_state` | スプリントのプラン・done・承認ゲートの記録・MVV・バージョンを持つファイル（パスは呼ぶ側が決め、手順書の例は `sprint-state.json`。目録 `sprint.json` とは別のファイル） | ミッション状態ファイル、ミッションの状態 | — | `plugins/ndf/skills/development-workflow/references/glossary.md` |
| スプリント Issue | — | 「スプリントを閉じる」が閉じる対象にする Issue。スプリントの Pull Request の本文が GitHub の closing keywords（PR 本文に `Closes #123` のように書くと、マージ時にその Issue を自動で閉じる機能）か閉じる予定の参照で指す Issue と、--issues で渡した Issue の和 | ミッション課題、ミッションの課題、スプリント課題 | — | `plugins/ndf/skills/development-workflow/references/glossary.md` |
| closing keywords | `closing_words` | GitHub の機能。Pull Request の本文に `Closes #123` のように書くと、マージのときにその Issue を自動で閉じる。キーワードは Closes / Fixes / Resolves と活用形で、Issue の参照が続く。GitHub を使う人なら誰でも知っている機能ではないため、文書では使う箇所ごとに説明を添える | 閉じる語 | — | `plugins/ndf/skills/pr/SKILL.md` |
| 参照だけの Issue | `referenced_only` | スプリントの Pull Request の題か本文が番号で参照し、スプリント Issue に入らない開いた Issue | 参照だけの課題 | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-sprint-close-referenced-issues.md` |
| 承認の証跡 | — | 承認ゲートで利用者が承認したことを示す、プランの外で残った記録。スプリント状態ファイルの承認ゲートの記録（`--by user --outcome approved`）・承認ラベル・承認資料の承認の記録のどれか。プランのステップは承認の証跡があるときだけ、承認を前提にした操作へ進む | — | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-supervise-queue-resume-and-gate-evidence.md` |
| 手動確認の行 | — | 要求の検証手段の表で、項目が「手動確認」で始まり、2 列目が「無し」の形（「無し」「なし」「不要」「ない」「-」「—」「―」の単独か、直後に括弧・句読点・空白が続く形）でない行。項目が「手動確認（マージ前）」ならマージ前、それ以外はリリース後テストに確かめる | — | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-sprint-misjudgments-unknown-record-and-manual-none.md` |
| hook の上限 | — | ランタイムの hook の定義（hooks/*.json・dev.agy/hooks.json）の timeout。過ぎるとランタイムが hook を打ち切る | — | — | `https://github.com/devbasex/ai-plugins/blob/2640862b6d16aacac0842b6c6448c7bbe96835be/docs/specifications/cross-review-reopen-and-hook-deadline.md` |
| hook の締め切り | — | NDF の hook が自分で決める 1 回の実行の時間の上限（3.5 秒）。hook の上限より短く、過ぎたら残りの判定を飛ばして通し、標準エラーへ 1 行残す | — | — | `https://github.com/devbasex/ai-plugins/blob/2640862b6d16aacac0842b6c6448c7bbe96835be/docs/specifications/cross-review-reopen-and-hook-deadline.md` |
| 設計との突き合わせ | — | 完了判定で、設計に名前の出るテスト・既存の確定仕様・設計の決定を実装と照らし、食い違いを残すこと。確認 (a)(b)(c) の 3 つからなる | — | — | `plugins/ndf/skills/quality-gates/SKILL.md` |
| 独立に求めた値 | — | 段階 4 のうち実データに対する結合確認で動かすコードを通さずに、設計・要求の段階で実データについて求めた件数・金額・行数などの値。出力から逆算した値は当たらない | — | — | `plugins/ndf/skills/quality-gates/references/definition-of-done.md` |
| 独立に求めた値との突き合わせ | — | standard の完了判定で、段階 4 のうち実データに対する結合確認の出力を独立に求めた値と比べ、出所・期待値・出力の値・一致したかを証跡に残すこと。値が無ければ「突き合わせる値が無い」と書き、実データに対する結合確認が無ければ「対象が無い」と書く。フィクスチャで回す結合テストの出力は比べない。設計との突き合わせ (a)(b)(c) には含めない | — | — | `plugins/ndf/skills/quality-gates/references/definition-of-done.md` |
| 既存の確定仕様 | — | 比べるベースブランチとの merge-base の時点で確定仕様の保存先にあった文書。同じ差分で足した確定仕様は含まない | — | — | `plugins/ndf/skills/quality-gates/references/design-match.md` |
| 設計と違う点 | — | 実装 PR の本文のセクション。設計の決定・設計に名前の出るテスト・既存の確定仕様・受け入れ条件と実装の違いを、箇所・違い・理由の行で並べる | — | — | `plugins/ndf/skills/quality-gates/references/design-match.md` |
| 受け入れ条件の番号 | — | 要求仕様書の `## 受け入れ条件` のセクションで、コードブロックの外にある行頭のチェックボックスの行を上から数えた順（1 から）。リリース後テストの表の `受け入れ条件` の列は、セルの頭に `<番号>.` で書く | — | — | `plugins/ndf/skills/requirements-design/SKILL.md` |
| 起票者の推定 | — | Issue の題・本文に、利用者の指示の原文に無く起票者（Issue を書いた AI）が文書・コード・経緯から推して足した条件。設計承認ゲートで確かめるまで利用者の決定として扱わない。扱い（受け入れ条件・前提・含まない・採らない）を書いた推定は設計者が決めた判断として読み、MVV 判定が承認ゲートを省いたときはその判定が確かめた記録になる | — | — | `plugins/ndf/skills/development-workflow/references/approval-request.md` |
| 承認ゲートの変更要求 | — | 承認ゲートで利用者が承認せず、対象を直すよう戻したこと。MVV 判定の有無を問わず 1 回を 1 件と数える。MVV 判定との食い違いである覆しとは別の数 | — | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-gate-rejections-and-filer-assumptions.md` |
| 変更要求の記録 | — | 承認ゲートの変更要求を 1 回 1 行で追記する JSONL（NDF_MVV_STATE_DIR の gate-rejections.jsonl）。pace と状態ファイルの有無によらず唯一の保存先で、覆しの記録とは別のファイル | — | — | `plugins/ndf/skills/release/SKILL.md` |
| 作業の報告 | `work_report` | worker が応答の最後に書く「## 作業の報告」のセクション。人と conductor が読む。成否は作業の結果ファイルで決め、このセクションの文からは決めない（#2337） | — | — | `plugins/ndf/skills/release-verification/SKILL.md` |
| 問い合わせの区分 | `ask_category` | AskUserQuestion の metadata.source に AI が付ける値。ndf-gate:<番号>（承認ゲート）・ndf-ask:redline:<番号>（レッドライン。設定で外せない）・ndf-ask:<名前>（設定が許す区分）の 3 つの形。hook は質問の中身を読まず、この値が許された区分かだけを見る（#2206） | — | — | `plugins/ndf/skills/development-workflow/references/asking.md` |
| 問い合わせの設定 | `ask_declaration` | プロジェクトの .ndf/ask.json。人へ回してよい問い合わせの区分と hook の働き方（enforce / advise / off）を書く（#2206） | — | — | `plugins/ndf/skills/development-workflow/references/asking.md` |
| 代わりの判断 | `proxy_decision` | hook が質問を止めた後か、手順が「AI が決める」とした場面で AI が自分で下した判断。質問・選んだ回答・理由を質問の記録へ書く（#2206） | — | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-ask-guard.md` |
| 問い合わせの記録 | `ask_ledger` | 状態の保存先の ask.jsonl。hook の判定の行と代わりの判断の行を追記だけで持ち、振り返りと Factory のランナーのエージェントが読む（#2206） | — | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-ask-guard.md` |
| 最終工程の記録 | — | 最終工程を終えたことを示す、GitHub に残った記録。デプロイはリリース記録の `段階:`、リリース後テストはその Issue の行、振り返りは Issue の本文の `振り返り: <コメントの URL>` の行のうち、指すコメントの識別子が記録の PR の最後のリリース記録のコメントの識別子以上のもの（その実行の振り返り）。sprint-close.py が閉じる前に確かめる | — | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-sprint-close-final-stage.md` |
| 閉じる予定の参照 | — | Pull Request の本文に `最終工程の後に閉じる: #<番号>` と書く形。GitHub は閉じず、sprint-close.py がスプリント Issue として集める。マージ先が既定ブランチの Pull Request では、NDF の手順が closing keywords をこの形へ置き換える | — | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-sprint-close-final-stage.md` |
| Skill の対応表 | — | 工程（ステップの stage）から、そのステップの worker へ届ける Skill の一覧を引く表。NDF の scripts/lib/stage-skills.json の 1 か所に置き、プランの worker の起動と ndf:worker の起動指示の両方が読む（#2376） | — | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-worker-stage-skills.md` |
| Skill の渡し方 | — | Skill を worker へ届ける形。プランの worker には本文を system プロンプトへ入れ（本文）、ndf:worker には SKILL.md の絶対パスを起動指示の「読む Skill」に書く（パス。#2376） | — | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-worker-stage-skills.md` |
| 読む Skill | — | supervisor が ndf:worker の起動指示に書く項目。その作業で読む規則の Skill の名前と SKILL.md の絶対パスを並べ、worker はここに挙がった SKILL.md だけを読む（#2376） | — | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-worker-stage-skills.md` |
| 読む Skill の guard | — | supervisor が ndf:worker を起動する Agent の呼び出しを PreToolUse の hook で見て、「読む Skill」の欄が無い起動と、Skill の対応表を引かずに Skill を挙げた起動を止める判定。止めた理由に SSOT の「supervisor → worker」のセクションを添える（#2399） | — | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-supervisor-worker-skills-guard.md` |
| 規則の Skill | — | 手順を持たず、書き方・記録の仕方のような規則だけを持つ Skill（document-style・logging-guidelines など）。Skill の対応表に置けるのはこれだけで、工程 Skill は置かない（#2376） | — | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-worker-stage-skills.md` |
| 作業の結果ファイル | — | worker が報告を終える前に書く、結果 JSON の形の 1 行のファイル。supervise と supervisor はこのファイルの status だけで作業の成否を決める（#2337） | — | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-worker-report-prepare.md` |
| 設計承認ゲート | — | 設計 Pull Request のマージの前に人の承認を求める承認ゲート。documentation モードでは企画承認に当たる | 承認ゲート 1、ゲート 1、関門 1 | — | `plugins/ndf/skills/development-workflow/references/glossary.md` |
| リリース承認ゲート | — | 本番系へ届く操作（本番へのリリース・operation の実行・自動反映の本番チャネルへのマージ）の前に人の承認を求める承認ゲート。documentation モードでは制作物承認に当たる | 承認ゲート 2、ゲート 2、関門 2 | — | `plugins/ndf/skills/development-workflow/references/glossary.md` |
| 人へ出す文 | — | Skill・references・エージェントの定義の本文と、スクリプト・hook が人へ見せる文（質問・承認資料・報告・案内・エラーの文）。機械が読む識別子と対になる | — | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-approval-gate-names.md` |
| 機械が読む識別子 | — | スクリプトが値の一致で読む文字列（質問の区分・コントラクトの種類の値・記録の名前・ラベルなど）。人へ出す文と対になる | — | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-approval-gate-names.md` |
| 書いた日の記録 | — | 書いた日時点の内容を残し、以後の構成変更に追随しない文書。発表資料・記事・アーカイブ・開発履歴・変更履歴の出したバージョンの項・issues/ の作業記録 | — | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-deploy-and-release-terms.md` |
| 利用先のリポジトリ | — | NDF を導入して使っているリポジトリ | 配布先のリポジトリ | — | `docs/ndf/detail/skills-development.md` |
| 読み込まれたプラグイン | — | 起動したセッションに Claude Code が読み込んだ NDF。--plugin-dir で指したディレクトリか、導入したプラグインのキャッシュのディレクトリで、起動時の init の plugins の ndf の path に出る | — | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-supervisor-docs-guard.md` |
| 規約の文書 | — | supervisor が worker の起動指示を組むために読む、NDF の Skill の SKILL.md と references/ の下の文書（development-workflow の references/agent-layers.md、design の references/design-template.md など） | — | — | `docs/ndf/detail/settings.md` |
| 規約の文書の guard | — | supervisor が Read と Bash で読み込まれたプラグインの外の規約の文書を読もうとしたとき、PreToolUse の hook で止め、読み込まれたプラグインの中の同じ文書の絶対パスを理由で返す判定（#2813） | — | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-supervisor-docs-guard.md` |
| 機械的なターン | — | AI が判断を伴わずに行う Tool の呼び出し。出力の読み解き・状態の検証・スクリプトを 1 行打つ・手書きの待ち・本文の転記 | — | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-mechanical-turns-to-scripts.md` |
| ターンの型 | — | 機械的なターンを、何をしたか（変換・検証・往復・待ち・転記）と打ったコマンドで分けた分類 | — | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-mechanical-turns-to-scripts.md` |
| 手順の連続実行 | — | 判断が不要な NDF の手順のスクリプトを、結果 JSON が ok の間だけ続けて打ち、gate か stopped で止まって理由を返すこと（supervise.py advance） | — | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-mechanical-turns-to-scripts.md` |
| 判定表 | — | development-workflow の「上から順に条件を判定する」の表。順・モード・該当条件の 3 列を持ち、最初に当たった行のモードを採る | — | — | `plugins/playwright-kit/skills/playwright-planning/docs/03-test-techniques.md` |
| 判定の根拠 | — | 1 つの Issue について、判定表の当たった行（順とモード）・当たった条件の文・触るファイルの一覧の組 | — | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-sprint-mode-from-judgment-basis.md` |
| 判定の材料 | — | 判定の根拠を選ぶためにスクリプトが集める事実。触るファイルの候補・公開インタフェースの変更の有無・対象のテストの有無 | — | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-sprint-mode-from-judgment-basis.md` |
| スプリントのモード | — | 1 つのスプリントに掛けるモード。スプリントの Issue ごとの判定のうち、判定表で最も上の行のモード | — | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-sprint-mode-from-judgment-basis.md` |
| 判定の根拠のファイル | — | conductor が Issue ごとの判定の根拠を書き、開発ループの loop sprint に --judgments で渡す JSON のファイル | — | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-sprint-mode-from-judgment-basis.md` |
| モードの決め直し | — | ループの 1 回から Issue を外したとき、残った Issue の判定の根拠からスプリントのモードを決め直すこと | — | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-sprint-mode-from-judgment-basis.md` |
| 区分の無い質問 | — | 問い合わせの区分（承認ゲート・レッドライン・費用など）のどれにも当たらない質問。AI が決めて記録する | — | — | `plugins/ndf/skills/development-workflow/references/asking.md` |
| 文字列 | — | 文字の並びとして持つ値 | 字で持（単独） | — | `docs/ndf/detail/settings.md` |
| バージョン | — | ソフトウェア・文書・形式・設定を区別する番号か名前 | 版（単独） | — | `docs/ndf/detail/queue.md` |
| 保存先 | `location` | ファイル・ディレクトリを置く場所。ndf-next では保存先の表（contracts/domains/locations.json）が ID ごとに持つ | 置き場 | — | `docs/ndf/detail/queue.md` |
| 機械の状態のディレクトリ | — | メインディレクトリの `.ndf/var/`。ステートマシン・ロック・worktree レジストリ・退避した worktree・リリース記録の共有・cross 系の作業場所を置く、追跡しないディレクトリ。作るときに中へ `*` だけの `.gitignore` を置く | — | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-file-locations.md` |
| 定義 | — | コントラクトの表やスキーマに書いて決めること（「表に定義する」） | 宣言 | — | `docs/ndf/detail/settings.md` |
| キー | `key` | 行・記録・ロックを引く識別子 | 鍵（単独） | — | `docs/ndf/detail/run.md` |
| 起動 | `launch` | プロセス・セッションを始めること。始め直すことは再起動と呼ぶ。Issue を新しく作ることは起票と呼ぶ | 起こす、起こし、起こさ、起こせ | — | `docs/ndf/detail/run.md` |
| マージ | — | ブランチを合わせること | 取り込み、取り込む、取り込ん、取り込ま、取り込め | — | `docs/ndf/detail/run.md` |
| 移行先 | — | 旧い機能が ndf-next で移る先（同等性の表の to の列） | 行き先 | — | `plugins/ndf/skills/ndf-policies/SKILL.md` |
| クォータ | `budget` | 期間・対象ごとに使ってよい量（5 時間のクォータ・週のクォータ・品質のクォータ） | 枠（単独） | — | `plugins/ndf/skills/backlog-refinement/references/ranking.md` |
| マーカー | `markers` | 状態を示すファイル・ブランチ・チェックボックス | 印（単独） | — | `docs/ndf/detail/run.md` |
| フラグ | — | 引数や語で真偽を示すもの（導入の同意のフラグ・互換なしのフラグ） | 印（単独） | — | `docs/ndf/detail/relay.md` |
| コントラクト | `contracts` | 入出力・結果の形の約束と、それを書いた表（contracts/） | 契約 | — | `docs/ndf/requirements.md` |
| バックアップ | `backup` | 戻すために取ったコピー | 控え、控える | — | `docs/ndf/detail/release.md` |
| スナップショット | `snapshot` | 比べる・同じ値を使い回すために残したコピー（設定のスナップショット・解決のスナップショット） | 控え、控える | — | `plugins/ndf/skills/development-workflow/references/project-mvv.md` |
| 検証 | — | 2 つの値・内容を突き合わせて確かめること | 照合 | — | `docs/ndf/detail/run.md` |
| マッチ | — | パターンに一致するかを見ること | 照合 | — | `docs/ndf/detail/settings.md` |
| 変更要求 | `request_changes` | 承認・レビューで直しを求める判定。承認ゲートの回答の値は request_changes | 差し戻し、差し戻す、差し戻さ、差し戻せ | — | `docs/ndf/detail/hooks.md` |
| 基盤 | — | 共通の部品・仕組み | 土台 | — | `docs/ndf/detail/skills-development.md` |
| オーナー | `owner` | 書き換えてよい者・持つ者 | 持ち主 | — | `docs/ndf/detail/run.md` |
| テンプレート | `template` | 書き始めるときに写す型の文書・ファイル | 雛形 | — | `docs/ndf/detail/skills-development.md` |
| セグメント | — | 中継の下で 1 回の起動から切り替えまで | 区間 | — | `docs/ndf/detail/relay.md` |
| 期間 | — | 測る時間の範囲（復元の期間・引継ぎの期間） | 区間 | — | `docs/ndf/methodology.md` |
| 停止理由 | `cause` | 結果 JSON の cause。止まった原因の種類と説明 | 止まる理由、止まった理由 | — | `docs/ndf/detail/run.md` |
| ジャーナル | `journal` | 追記で状態を持つ記録（計画のジャーナル・反映の記録・指摘のジャーナル） | 台帳 | — | `plugins/ndf/skills/worktree/references/test-execution.md` |
| HEAD | — | ブランチの最新のコミット | 先端（単独） | — | `docs/ndf/detail/cross.md` |
| バージョンアップ | — | パッケージのバージョンを上げること（version bump） | バージョン上げ | — | `plugins/ndf/skills/release/references/release-steps.md` |
| バージョン種別のラベル | — | バージョンアップの種別（major・minor・patch）を示す PR のラベル | 上げ幅のラベル | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-next-terms-and-settings-renames.md` |
| パース | — | 設定や入力を読んで値を取り出すこと・解決すること | 読み分け | — | `plugins/ndf/skills/quality-gates/references/pr-test-plan.md` |
| セクション | — | 文書や設定ファイルの中の区切り | 節（単独） | — | `docs/ndf/detail/skills-development.md` |
| クリーンアップ | — | マージやリリースの後に、不要になったブランチ・worktree・一時ファイルを消すこと | 後片付け | — | `plugins/ndf/skills/worktree/references/test-execution.md` |
| 流れの設定 | — | `.ndf/project.json` の `workflow` のうち、リポジトリの種類・工程の要否・閉じる条件を指定する項目。書くのは利用者で、無ければ NDF の既定の流れになる | — | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-project-flow-close-and-unversioned-records.md` |
| 開き直し | — | 終えた工程や途中の工程を未着手に戻し、その工程で開き直す前に記録した結果と承認を、次の作業の判断に使わないこと。過去の記録は残る | — | — | `docs/ndf/detail/queue.md` |
| 有効な承認 | — | 承認ゲートを持つ工程の、最後に開き直した後の最新の回答が承認で、回答者に提示した対象が現在の対象と一致し、承認ゲートの承認の検査を満たすもの。比べる項目は、この語の SSOT が定める | — | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-stage-reopen-and-approval-hold.md` |
| Issue のディレクトリ | — | issues/ の直下にある、名前が Issue の番号か番号の並びのディレクトリ。単独の Issue の文書、または複数の Issue が共有する設計・計画などを置く | — | — | `plugins/ndf/skills/requirements-design/SKILL.md` |
| 閉じた Issue の文書 | — | Issue のディレクトリのうち、名前のすべての番号の Issue が GitHub で閉じているものの中の文書 | — | — | `docs/ndf/detail/backlog.md` |
| Issue の管理先 | — | Issue かチケットを読み書きする先。.ndf/project.json の issues.primary が決める | — | — | `docs/ndf/detail/settings.md` |
| 本文の NDF のセクション | — | チケットの本文のうち、NDF が進捗記録と確認の表を書く部分。GitHub の Issue では本文の `## 進行` などのセクション、Redmine では本文の中に目印で囲んで置く `<pre>` のまとまり（初めて書くときは末尾に足す） | — | — | `plugins/ndf/skills/backlog-refinement/references/issue-trackers.md` |
| 書き込みの記録 | — | Redmine への起票と注記ごとに、送ったかと結果を手元に残す記録。応答を受け取れなかった書き込みをやり直すときに使う | — | — | `docs/ndf/detail/external-services.md` |
| チケットのコピー | — | 前景のコマンドが Redmine から読んで手元に置いた題・本文・状態。API キーを持たないプロセスが読む | — | — | `docs/ndf/detail/external-services.md` |
| 前景のコマンド | — | 利用者がキーを入れて起動した会話で AI がシェルツールで打つか、利用者が端末で打つ `ndf` のコマンド。会話の中のサブエージェントが打つものも含む。`ndf relay run` が起動した会話（最初の会話と、ラッパーのシェル関数を通して `claude` と打って始めた会話を含む）、NDF が起動した AI、レーン、人のいない実行で打つものは含まない | — | — | — |
| チケット | — | 課題管理ツールの 1 件。GitHub Issues では Issue、Redmine ではチケットを指す。手順の本文はツールによらずこの語で書く | — | — | `docs/ndf/detail/external-services.md` |
| 課題管理ツールごとの事情 | — | GitHub Issues と Redmine で違う、チケットを指す書き方・コマンド・状態・本文と注記の使い分け・GitHub だけの概念の対応先などを、セクションごとに並べて持つ参照文書。手順はこの文書のセクションを指す | — | — | `docs/ndf/detail/backlog.md` |
| 作業の全体のブランチ | — | 1 回のスプリントの作業を集め、承認ゲートを通ってベースブランチへ入るブランチ。今は `sprint/<名前>` で、Issue ごとのブランチ（`feat/issue-<番号>-<名前>`）はここから切る。`redmine` のリポジトリでは `<branch_prefix><番号>-<要約>` も含む | — | — | `plugins/ndf/skills/backlog-refinement/references/issue-trackers.md` |
| 判断の材料 | — | 人に判断を求めるときに示す 5 つの項目。何を決めるか・分かったこと・根拠の場所・選択肢ごとに変わること・推奨と理由。ndf ask はどれかが欠けた質問を出さない | — | — | `docs/ndf/detail/ask.md` |
| 質問の受け手 | `receiver` | ndf ask の質問を別のプロセスから読み、人の回答を返すフロント。会話を起動するときに環境変数 NDF_ASK_SCREEN で居ることを伝える。居なければ AskUserQuestion で聞く | — | — | `docs/ndf/detail/ask.md` |
| A/B テストの群 | `arm` | 設定 `run.talk` を `ab` にしたときに、比べるために割り当てる呼び出しの形（`fresh`・`resume`・`secretary`）。`ndf run` が Issue ごとに、モードごとの着手した順で回す。途中でやめる条件に当たった群の割り当ては `fresh` にする | — | — | `docs/ndf/detail/run.md` |
| CI の全体の時間 | `pr-ci-time` | PR の CI が始まってからすべて終わるまでの時間。健全さの見張りの `pr-ci-time` が、成功した直近の数回の中央値で測り、設定の目標と比べる。ジョブごとの所要時間を時間切れの上限と比べる「CI の時間の見張り」とは別である | — | — | `docs/ndf/detail/queue.md` |
| CI の時間の見張り | `ci_time` | レフェリーの責務の 1 つ。`ndf supervisor` が休みの読み直しで、デフォルトブランチの CI のジョブの直近の所要時間の中央値をワークフローの `timeout-minutes` と比べ、その 2/3 を超えたか時間切れの回があるジョブを 1 つの Issue にする。同じジョブで開いた Issue があれば本文を直すだけにする | — | — | `docs/ndf/detail/queue.md` |
| GraphQL の点数 | `points` | GitHub が GraphQL の要求ごとに数え、1 時間の上限から引く量。NDF は要求ごとに用途（呼び手の関数の名前）と一緒に記録し、用途ごとの合計を `ndf records usage graphql` で読む | — | — | `plugins/ndf/src/ndf/adapters/github_points.py` |
| Issue の承認 | `issue_approval` | ほかの人が書いた Issue の題と本文を流してよいと、本人が決めること | — | — | `plugins/ndf/src/ndf/domains/run/issue_approval.py` |
| Issue の承認の証跡 | `Trail` | Issue の承認・却下・危険として閉じたこと・メンバーの文を取り入れたこと・コメントを渡すかの決定を残す、本人のアカウントの Issue のコメント。本人が書き、書いた後に編集されていないものだけが効く。リリースの PR に置く「承認の証跡」、本人の回答を示す「承認の証拠」、`decide:` の行の「承認の記録」とは別 | — | — | `plugins/ndf/src/ndf/domains/run/issue_trail.py` |
| PR の変更の種類 | — | ndf run が出す PR のラベルを選ぶ軸。不具合の修正（fix）・機能の追加か変更（feature）・文書だけ（docs）・リファクタリング（refactoring）・ほか（other）の 5 つで、実装の AI が選ぶ。文書のテンプレートを選ぶ「変更の種類」とも、NDF のプランが出す PR を分ける「PR の種類」とも別の軸 | — | — | `plugins/ndf/contracts/workflow/run/answer.schema.json` |
| PR を出してからマージまでの時間 | `pr_to_merge_seconds` | `ndf run --report` が Issue ごとに出す、最初に通った PR の工程の終わりからマージの工程が通るまでの秒。ドラフトの期間と人の承認を待つ時間を含む。着手からマージまでのうち、マージの詰まりだけを取り出して追うための値 | — | — | `plugins/ndf/src/ndf/domains/run/report.py` |
| Vision への提案 | — | MVV の Vision の文と今の実績の差から AI が作り、根拠・期待する変化・作る量・代わりにやめるものがそろった、足す・変える・減らす・消すのどれかの案。1 つの質問（区分 `ndf-ask:proposal`）に 3 件まで載せ、人が「作る・後で・作らない」を選ぶまで Issue にしない。`cross-refactoring` の提案とは別 | — | — | `issues/7895/design.md` |
| オーガナイザー | `organizer` | 3 つの役の 1 つ。セッション（nd-factory のフロントか端末）の対話の AI で、人の要望を聞いて起票し、レフェリーに流す順を頼み、人へ報告する。判断のはしごの最後の受け手で、人に届けるのは設計の承認・要求の承認・リリースの承認・取り返しのつかない操作だけ。仕組みの失敗の対処と計画の見張りは持たない。11 系の並列開発計画の conductor の役割（ndf-parallel の同じ語）とは別 | — | — | `docs/ndf/detail/roles.md` |
| オーガナイザーの受け付け | — | 窓口がフロント（screen）のとき、ndf supervisor とその AI（ワーカー・レフェリー）が人へ出す質問を、フロントへ出す前に置く所。オーガナイザーが自分で回答する・形を直して人へ出す（ndf ask forward）・取り下げるのどれかにし、人へ出した質問と、捌かれずに ask.intake の秒を過ぎた質問だけがフロントに出る。設計の承認・リリースの承認・取り返しのつかない操作は、オーガナイザーが代わりに承認しない。読むのは ndf ask list --intake | — | — | `docs/ndf/detail/roles.md` |
| オーガナイザーの目録 | `organizer-commands` | オーガナイザーが使うコマンドを、何のときに・何を打つか・打たない場面・使う時機を知らせる出来事の表にしたもの。NDF が Skill development-workflow の organizer-commands.json に持ち、プロジェクトとフロントに固有の手段は設定 organizer.commands で足す。セッションの始めに hook が会話へ入れ、承認ゲート・レフェリーの対処の頼み・人の作業・NDF の新しいバージョンが ndf supervisor の結果に出ると、使うコマンドを 1 行で添える | — | — | `docs/ndf/detail/roles.md` |
| ゲームの基盤 | `libraries` | キッズモードの作品が使うゲームのライブラリ。p5.js を使い、段 `junior_familiar` で本人が望んだときだけ Phaser に替えられる（#7511） | — | — | `docs/ndf/detail/beginner-mode.md` |
| セクレタリー | `secretary` | `ndf run`・`ndf supervisor` のスクリプトが ID つきの指示を送り、決まった JSON の回答を受け取る、中継の下で tmux に常駐する対話の Claude。会話のキー（Issue かリポジトリの計画の判断）ごとに 1 つで、オーガナイザーとは別の役。中継の名前は `secretary-` で始まり `session` にしないので、nd-factory のセッションの一覧に出ない。nd-factory のバトラー（人の承認・問い合わせを捌く会話）とは別のもの | — | — | `docs/ndf/detail/secretary.md` |
| テスト手順書 | `test-procedure` | 画面に変更があるときに、どのようにテストするかを、開く所・すること・よい状態の順に書く、エンジニアでない人が読む文書。`docs/<対象>/test-procedure/<機能>.md` に置く | — | — | `docs/ndf/detail/run.md` |
| バトラー | `butler` | nd-factory のセッションが置く常駐の会話で、オーガナイザーの受け付けの質問をフロントに出す前に捌く（自分で回答する・形を直して人へ出す・取り下げる）。回答してよい範囲はオーガナイザーの目録の intake の行と同じで、設計の承認・要求の承認・リリースの承認・取り返しのつかない操作・見守る人宛ての質問は必ず人へ出す。人との話と計画の見張りは持たない。読む Skill は butler | — | — | `plugins/ndf/skills/butler/SKILL.md` |
| プレリファクタリング | — | 実装が触る対象の構造が危ういとき、その上へ機能を積む前に、振る舞いを変えずに構造を整えるリファクタリング。本体の実装とは別の Pull Request で先に通す | 準備のリファクタリング | — | `plugins/ndf/skills/refactoring/references/pre-refactoring.md` |
| プロジェクトの指針 | `policy` | リポジトリの `.ndf/policy.md`。オーナーが決めた判断の基準とやってよいことを書き、ワーカー・レフェリー・オーガナイザーのどれにも読ませる。MVV に反してはならず、食い違えば MVV を採る。コードの書き方は持たない（`AGENTS.md` などが持つ） | — | — | `docs/ndf/detail/roles.md` |
| マニュアル | `manual` | 人の操作する手順か画面の構成に変更があるときに、新しい操作の流れを書く、エンジニアでない人が読む文書。`docs/<対象>/manual/<機能>.md` に置く | — | — | `docs/ndf/detail/run.md` |
| ミッションのセッション | `mission_session` | nd-factory で、利用者が会話で頼んだことを Claude ができる範囲のすべてで行うセッション。nd-factory が環境変数 NDF_MISSION_SESSION を渡し、NDF は Claude の操作を断つ guard と Skill の行いの縛りを外す。承認ゲートの回答は人が行う | — | — | `plugins/ndf/contracts/domains/env.json` |
| メンバー | `MEMBER` | nd-factory で、プロジェクトを割り当てたチームに今いて、GitHub のアカウントをつないだ、本人でない人。nd-factory が置く一覧の GitHub の利用者 ID だけで決まる | — | — | `plugins/ndf/src/ndf/domains/run/issue_members.py` |
| リポジトリの分離 | — | 動いているプロジェクトの実装済みの機能を、別のリポジトリへ移し、移す元から消すまでの作業。8 つの分離の段に分かれ、進みは移す元の親の Issue の本文に残る | — | — | `plugins/ndf/skills/repository-split/references/stages.md` |
| レフェリー | `referee` | 3 つの役の 1 つ。`ndf supervisor`（スーパーバイザー）のスクリプトと判断の AI で、計画の順・同時に流す数・止まった実行の対処・確かめ・棚卸しを持つ。ワーカーが上げた `decide:` をプロジェクトの指針と MVV で決め、決まらないものだけをオーガナイザーへ上げる。コマンドの名前はスーパーバイザーのまま | — | — | `docs/ndf/detail/roles.md` |
| ワーカー | `worker` | 3 つの役の 1 つ。`ndf run` のスクリプトと工程ごとの AI（`claude -p`）で、1 つの Issue を設計・実装・テスト・PR・CI・マージまで進める。推す案が 1 つに決まる方針は決めて PR に理由を書き、推す案が割れる方針だけを `decide:` でレフェリーへ上げる。アプリのキューを読む処理（キューとワーカー）とは別の語 | — | — | `docs/ndf/detail/roles.md` |
| 上限の延長 | `extension` | 中継の下の会話が新しい会話へ切り替わる前に、人の回答で、その会話だけ判断開始の値と運用上限を 10 万ずつ上げること。1 つの会話で 1 回だけ。回答を最長 3 分待ち、延長しないか時間切れなら切り替える | — | — | `plugins/ndf/skills/development-workflow/references/context-window.md` |
| 不要のマーカー | `unneeded` | 着手の条件の `human:` の行の前提が無くなったことを表す、行頭のチェックと、行の末尾の理由と根拠（前提を無くした PR か Issue）。棚卸しが付ける。付いた行は残りの条件に数えない | — | — | `plugins/ndf/src/ndf/domains/queue/stocktake_unneeded.py` |
| 人との窓口 | `window` | NDF が人に問う・回答を受ける・知らせる・材料のリンクを示す相手。会話を起動したフロント（NDF_ASK_SCREEN）があれば screen（nd-factory のフロント）、無ければ cli（対話の Claude Code）。どちらも問う・回答を受ける・知らせる・リンクを示すの 4 つの口を持ち、判断の決まりは窓口によらず 1 つ | — | — | `docs/ndf/detail/ask.md` |
| 人との窓口のアダプター | `interface` | 人との窓口の種類（対話の Claude Code の `cli` と nd-factory のフロントの `screen`）ごとに、問う・回答を受ける・知らせる・リンクを示すの 4 つの口を同じ名前で持つ部品。`NDF_ASK_SCREEN` の有無で選ぶ。判断の決まりは窓口によらず 1 つ | — | — | `docs/ndf/detail/roles.md` |
| 他人 | `OUTSIDER` | Issue の書き手のうち、本人でもメンバーでもない人。bot とワークフローと、だれか分からない人を含む | — | — | `plugins/ndf/src/ndf/domains/run/issue_members.py` |
| 会話のキー | `talk` | どの AI の呼び出しを同じ会話に続けるかを決める値。`ndf run` は `run:<リポジトリ>:<Issue の番号>`、`ndf supervisor` の判断は `supervisor:<リポジトリ>:judge`。同じキーの呼び出しだけが会話を続け、キーが終わってから決まった日数だけ会話の記録を残す | — | — | `docs/ndf/detail/secretary.md` |
| 会話ログのオーナー | `session_owner` | Claude Code が会話ログに書く、最後の `session-owner` の行のアカウントと組織。違うログインで `--resume` すると確認画面で止まるので、中継は、同じアカウントと組織の登録で会話を開く | — | — | `docs/ndf/detail/relay.md` |
| 何を決めるかの 1 文 | `headline` | 質問・承認の依頼・検証リクエストに付ける、何を決めるかを短く書いた文。任意の項目で、通知の題に使う。無ければ、通知は今の題を使う | — | — | `plugins/ndf/skills/decision-request/SKILL.md` |
| 作りの Issue | `inherited_approval` | 承認した要求か設計を実際に作るために、元の Issue から分けた Issue。元の Issue の本文がそう挙げていれば、ndf run は元の Issue の要求の承認か設計の承認を引き継ぎ、要求の承認を聞き直さない | — | — | `docs/ndf/detail/run.md` |
| 例題 | `sample_games` | キッズモードの作品を少しずつ大きくする見本。段ごとに 3 つあり、工程 `game` が順に 1 つずつ作らせる（#7511） | — | — | `docs/ndf/detail/beginner-mode.md` |
| 依頼の 4 項目 | `asks_for / target / background / happens_next` | 依頼の 6 見出しの 3 つの欄を持たない、前の形の質問・検証リクエストの先頭に置く、頼んでいること・対象・背景・すぐ起きることの 4 つ。見出しと順番は 1 か所が持ち、今のフロントが読む項目へは出力のときに写す | — | — | `plugins/ndf/src/ndf/domains/ask/brief.py` |
| 依頼の 6 見出し | `premise / problem / to_decide / brief` | 質問・承認の依頼・検証リクエストを人へ見せるときの共通の見出し。前提・困っていること・決めたいこと・推す回答と理由・選ぶとどうなるか・分かったことと資料の 6 つで、その前に頼んでいることと対象を 1 行ずつ置く。始めの 3 つの欄を書いた質問とリクエストだけがこの形になる | — | — | `plugins/ndf/src/ndf/domains/ask/brief.py` |
| 依頼の ID | — | 人へ見せる質問・検証リクエストの先頭の行の見出し。短い ID を書き、人が聞き返すときに写せるようにする | — | — | `plugins/ndf/src/ndf/domains/ask/brief.py` |
| 依頼元の Issue | `for` | 別のリポジトリの Issue を対象にした検証リクエストで、その確認を必要としている、リクエストを出した側のリポジトリの Issue。渡す形では target.for に書き、着手の条件のチェックはこの Issue に付ける | — | — | `plugins/ndf/src/ndf/domains/ask/other_target.py` |
| 信頼限界 | `low・high` | 対の差の平均が、決めた水準で入ると見込む幅の下の端と上の端。英語の confidence limits | — | — | `docs/ndf/detail/secretary.md` |
| 健全さの見張り | `health` | `ndf supervisor` が決まった間隔でリポジトリと clone の値を測り、しきい値を超えたら自分で直すか、根拠を添えた Issue を 1 件だけ起票する仕組み。見るものは定義とモジュールの 1 組で増やし、目標・しきい値は設定 `workflow.health` で変える。直しが入った後に測り直し、良くなったかを Issue に残す。AI は呼ばない | — | — | `docs/ndf/detail/queue.md` |
| 偽の世界 | `verify_world` | マージ後の確かめで、本物の GitHub・AI・登録済みアカウント・動いている計画に触れずに、導入済みの NDF を最後まで流すための、使い捨てのディレクトリ 1 つ。GitHub・origin・claude・登録済みアカウントだけを偽物にし、NDF は変えない | — | — | `docs/ndf/detail/queue-verify.md` |
| 公開の跡 | — | リポジトリを公開したことを示す、GitHub で読める記録。リリース・タグ・デプロイ・環境・Pages・公開したパッケージのどれか。1 つでもあれば、そのリポジトリを新しいかほとんど空と判定しない | — | — | `docs/ndf/detail/settings.md` |
| 内容の識別値 | `content_digest` | Issue の題と本文（か、コメント）から計算し、同じ内容かを見分ける値。改行の書き方の違いだけをそろえる | — | — | `plugins/ndf/src/ndf/domains/run/issue_trail.py` |
| 分離の段 | — | リポジトリの分離の 8 つの区切り。次へ進む条件と、移す機能を直すリポジトリを持つ。今の段は ndf repo-split status が、段の表・記録・2 つのリポジトリの状態から求める | — | — | `plugins/ndf/skills/repository-split/references/stages.md` |
| 初見の AI | `first_read` | 会話の経緯も道具も渡されず、人へのリクエストの文だけを読む AI。初めて読む人の代わりに、文から分かったことと、説明が無く分からない言葉を回答する。Issue の文が安全かを見る「確かめの AI」とは別である | — | — | `plugins/ndf/src/ndf/domains/ask/first_read.py` |
| 初見の確かめ | `first_read_call` | 人へのリクエストの文だけを初見の AI に読ませ、初めて読む人に通じるかを見る確かめ。通じなければ直す所を返し、同じリクエストを断るのは続けて 2 回までにする | — | — | `plugins/ndf/src/ndf/domains/queue/first_read_call.py` |
| 判断のはしご | `decision_ladder` | 判断を、決められる一番下の役で決め、決められないときだけワーカー → レフェリー → オーガナイザー → 人の順に 1 つずつ上の役へ上げる決まり。人に届くのは設計の承認・要求の承認・リリースの承認・取り返しのつかない操作の 4 つだけで、`decide:` と `human:` を人へ直に流さない | — | — | `docs/ndf/detail/roles.md` |
| 判断の比べ方 | `judge_compare` | 設定 `queue.judge_talk` を `compare` にしたときに、`ndf supervisor` の判断の材料を、計画に使う `fresh` と並べてほかの呼び出しの形にも同時に解かせ、決めた件数まで記録して比べること | — | — | `docs/ndf/detail/secretary.md` |
| 危ない変更 | — | 後から直すと高くつく 5 つの条件（秘密・権限・承認の経路、外部への公開、データの移行と保存の形、公開したコントラクト、内部統制に関係する所）のどれかに触れる差分。ndf run はモードを strict へ上げる条件と、初期開発（prototype）で差分をレビューするかの見分けに使う。条件の文は contracts/workflow/run/risks.json の 1 か所が持つ | — | — | `plugins/ndf/contracts/workflow/run/risks.json` |
| 取り入れる | `ADOPTED` | メンバーの文を、確かめの AI が範囲の中と判定したときに、本人の承認を待たずに開発に使うこと。Issue の承認の証跡を残す | — | — | `plugins/ndf/src/ndf/domains/run/issue_trail.py` |
| 取り消した PR | `reverted` | `ndf run --report` が数える、既定ブランチの履歴でマージした後に revert した PR かコミットで変更を取り消された PR。取り消しの取り消し（出し直し）は数えず、1 つの PR は何度取り消しても 1 件と数える | — | — | `plugins/ndf/src/ndf/domains/run/reverts.py` |
| 受け入れ条件の見直し | `review_criteria` | `ndf run` が作り始める前に、読むだけの AI が Issue の受け入れ条件を、実行して確かめられる文か・矛盾と漏れが無いか・既存の要求と MVV に反しないかで見直す工程。意味を変えない直しは Issue の本文に書いて直した所を残し、意味を変える直しと人にしか決められない点は `decide:` の行で人へ問う | — | — | `docs/ndf/detail/run.md` |
| 呼び出しの形 | `talk_form` | `ndf run`・`ndf supervisor` が AI を呼ぶ形。毎回新しい `claude -p`（`fresh`）・同じ会話を `claude -p --resume` で続ける続ける会話（`resume`）・セクレタリー（`secretary`）の 3 つで、呼び手から見た口と回答の形は同じ。設定 `run.talk`・`queue.judge_talk` で選ぶ | — | — | `docs/ndf/detail/secretary.md` |
| 基準の内容 | `Baseline` | Issue の題と本文のうち、本人が書いたか承認したものと、取り入れたもの。ほかの書き換えを除いて、管理先の編集の履歴と Issue の承認の証跡から作る。開発する AI へ渡すのはこれだけである | — | — | `plugins/ndf/src/ndf/domains/run/issue_authorship.py` |
| 学ぶ問い | `ndf-ask:learn` | ビギナーモードで、いま作っているものを例に 5 つの観点（機能の抜け漏れ・例外の扱い・非機能の要件・資源の管理・セキュリティ）を予想してもらう質問。区分は `ndf-ask:learn`。工程を待たせず、「承認待ち・問い合わせ」と知らせに出さず、同じ Issue の同じ場面に多くて 1 つで、回答は任意（#6728） | — | — | `docs/ndf/detail/beginner-mode.md` |
| 守りのファイル | `guarded_paths` | 変えると NDF の守りを外せるファイル。CI・権限・NDF とエージェントの設定を指し、一覧で決まる。メンバーの文を取り入れた Issue の変更がこれに触れると、マージの前に本人へ聞く | — | — | `plugins/ndf/src/ndf/domains/run/issue_guard.py` |
| 守りの検査 | `safety` | 作るものの宛て先・要求の量・禁じた手口・費用を、データの表（`contracts/safety/rules.json`）とスクリプトで調べ、「通す」「気をつける」「止める」と、受け止め・理由・別の道・次の一歩の 4 つの欄で返す検査（`ndf safety check`）。ビギナーモードと通常モードの両方で効き、フィーチャートグル `features.safety_check` の下に置く。操作を止める guard とは別（#6728） | — | — | `docs/ndf/detail/beginner-mode.md` |
| 守りの質問 | `permit` | guard `beginner-outbound` が止めた、外へ出る操作を 1 回だけ通してよいかを、許す人（保護者・先生など。誰かは nd-factory が決める）に問う質問。区分は `ndf-ask:guard` で、回答は人だけが記録し、AI の中からの回答を断る（#6703） | — | — | `docs/ndf/detail/beginner-mode.md` |
| 害の無い書き換え | `HARMLESS` | ほかの人による Issue の題か本文の書き換えのうち、頼む内容を変えないもの（誤字・チェック・書式など） | — | — | `plugins/ndf/src/ndf/domains/run/issue_authorship.py` |
| 工程の効き目の評価 | `pipeline_benchmark` | NDF の工程が品質を上げているかを、公開の評価（SWE-bench Live）の同じ問題を比べる形ごとに解かせ、点・費用・時間を並べて測ること。実験版で、ndf run の工程には入れない | — | — | `docs/ndf/detail/pipeline-benchmark.md` |
| 待たせている Issue | `holds` | 人が ndf supervisor --ask で、ほかの Issue（別のリポジトリも可）が始まる・閉じるまで流さないと頼んだ Issue。計画のリポジトリごとの holds に残り、条件が揃うまで判断がキューへ入れても流れず、揃うと判断を待たずにキューの先頭へ戻る。人が流すと頼み直すとやめる。本文の着手の条件で待つ条件待ちとは別 | — | — | `plugins/ndf/src/ndf/domains/queue/holds.py` |
| 承認の依頼 | `asks_for` | ndf ask の質問のうち、頼んでいること（asks_for）が承認のもの。選択肢から選んでもらう質問と、見せるときの題で分ける | — | — | `plugins/ndf/src/ndf/domains/ask/brief.py` |
| 承認の前にマージしない指定 | `ndf: approve-before-merge` | Issue に付けるラベル ndf: approve-before-merge か、承認の前にマージしないことを本文か受け入れ条件に書いた文。指定のある Issue は、フェーズ・モード・承認の設定・マージ先によらず、ndf run が PR をドラフト PR で出し、マージの前に人の回答（--approve・--reject）を待つ。承認でドラフトを外し、却下では理由を持って実装の工程へ戻る。ラベルは、人が付けるか、人の要望を読んだ ndf supervisor が付ける | — | — | `docs/ndf/detail/approval.md` |
| 承認の記録 | — | Issue の decide: の行（設計の承認・方針の選択）を人かレフェリーが承認したことを示す、本文の行。本文の「進行」か「ndf supervisor の追記」の、同じ判断の decide: の文と承認の語（承認する・レフェリーが決めた）を持つ行と、着手の条件の承認でチェックの付いた同じ判断の行のどれか。ndf run は、AI が何も変えなかった Issue の受け入れ条件に残る decide: の行を、承認の記録があれば満たされたものとして扱う | — | — | `plugins/ndf/src/ndf/domains/run/criteria_marks.py` |
| 承認の道筋 | — | 設定から決まる、承認の要否・受ける所・マージする主体・理由になった設定の組（コード名 `approval_route`）。止める側と案内する側が同じ関数で求め、値を 1 つ替えたときの違いも返す。承認の材料と `ndf run` の結果の行の `route` に入る | — | — | `plugins/ndf/src/ndf/core/approval_route.py` |
| 承認済みの設計の記録 | `approved_design` | 設計の承認で承認した中身を後から比べるための記録。設計の PR・承認したコミット・設計書と画面モックのパスを、Issue の本文の `## ndf run が残した承認済みの設計` に残す | — | — | `plugins/ndf/src/ndf/domains/run/approved_design.py` |
| 指示 ID | `request_id` | スクリプトがセクレタリーへ送る指示 1 つの識別（`<会話のキー>:<回>`）。指示の本文と回答はこの ID の名前のファイルで受け渡し、スクリプトはほかの ID の回答を読まない。落ちて送り直す指示は同じ ID のまま送る | — | — | `docs/ndf/detail/secretary.md` |
| 文書の巡回 | `doc_patrol` | `ndf supervisor` が、コードの変更行数と本番のリリースを契機に、利用者向けの文書と目次が今の機能と合っているかを調べ、直す所を 1 件の Issue にまとめる仕組み。目次は設定 `workflow.doc_patrol` で決め、設定の無いリポジトリでは動かない。文書を直すのは `ndf run` | — | — | `docs/ndf/detail/queue.md` |
| 文書の簡易レビュー | `review_docs` | `ndf run` が文書を書いた後に、読むだけの AI が文書の差分をコードの差分と Issue の受け入れ条件に照らして 1 回だけ読む工程。コードと食い違う記述・古くなったのに直していない記述・読み手が誤って操作する記述・受け入れ条件と食い違う記述と、設計を書くモード（`standard`・`strict`）では設計に書いたことの誤りを指摘にする。照らして気づいたコードの問題も返す。コードのレビュー（`review`）とは別に行う | — | — | `docs/ndf/detail/run.md` |
| 新しく読ませた量 | `new_read` | AI の呼び出しの、入力とキャッシュの書き込みのトークンの和。出力とキャッシュの読み取りを含まない。`ndf run --report` が工程ごとの使用量を並べる順と中央値に使う | — | — | `docs/ndf/detail/run-report.md` |
| 書き方の指示 | `beginner_writing` | ビギナーモードの段階の行から作り、オーガナイザーの目録に続けて会話の始めに入れる、人へ届く文の書き方の決まり。文の長さ・専門の語の書き方・質問の形・使ってよい漢字を持つ（#6701） | — | — | `docs/ndf/detail/beginner-mode.md` |
| 本筋 | `main` | `ndf run` の AI がコード・テスト・文書を書く工程。健全さの見張りの `token-use` では比べる相手としてだけ出し、消費が大きくても起票しない。計画の判断・棚卸し・確かめ・見張りと、`ndf run` のレビューや見積もりの工程は、本筋の外である | — | — | `docs/ndf/detail/queue.md` |
| 根拠の種類 | `criteria_marks.kind` | AI が何も変えなかった Issue を ndf run が閉じるとき、受け入れ条件を満たしたと回答した根拠の分け方。テスト（テストの名前）・ファイル（既定のブランチにあると確かめたファイルの場所。`パス#セクション` か `パス の「セクション」`）・Issue・PR（その URL）の 3 つで、閉じた理由の章に条件ごとに書く | — | — | `plugins/ndf/src/ndf/domains/run/criteria_marks.py` |
| 検証リクエスト | `verification` | 人にしかできない確認（本人のログイン・本人だけが持つ権限での操作）を、決まった書式の手順で人へ出すもの。ndf ask open で出し、人が期待どおり・期待と違う・できないのどれかで回答し、ndf supervisor が回答で対象の Issue を変える。操作が無く決めるだけのものは質問で出す | — | — | `plugins/ndf/skills/development-workflow/references/verification-request.md` |
| 段階の自動設定 | — | 新しいかほとんど空と判定したリポジトリに、NDF が人に聞かずに段階（phase）の initial を書くこと。会話か計画の始まりに行い、書いた値・根拠・変え方を 1 回知らせる | — | — | `docs/ndf/detail/settings.md` |
| 比べる形 | `form` | 工程の効き目の評価で、同じモデル・同じ問題に対して変える工程の組み方。1 回で書かせる single・light のモード・standard のモードの 3 つ | — | — | `docs/ndf/detail/pipeline-benchmark.md` |
| 渡せるコメント | `Handed` | 開発する AI への指示に載せてよい Issue のコメント。本人が書き、ほかの人が編集していないもの | — | — | `plugins/ndf/src/ndf/domains/run/issue_comments.py` |
| 状態の合図 | `status_signal` | 計画か実行の見える状態が変わったときに、NDF が環境変数 NDF_STATUS_SIGNAL_DIR のフォルダーへ置く小さなファイル（`run-<クローンの場所の要約値>-<番号>.json` と `plan.json`）。NDF を動かす外側のプログラムが、状態のコマンドを打ち続けなくても変化を知るために読む | — | — | `plugins/ndf/src/ndf/domains/run/status_signal.py` |
| 理由を選ぶ質問 | `choose` | 質問の形が「選ぶだけ」の段階の利用者が、検証リクエストに「期待と違う」か「できない」と回答したとき、文を書いてもらう代わりに理由を選んでもらう質問。区分は `ndf-ask:reason` で、この回答で NDF が元の検証リクエストに回答する（#6701） | — | — | `docs/ndf/detail/beginner-mode.md` |
| 番号だけの言及 | `number` | 質問の文の中で、題も説明も添えずに #123 のように Issue か PR の番号だけで指すこと。同じ番号を根拠・対象・資料のどれかに挙げてあれば数えない。質問の文と検証リクエストの題にあれば ndf ask open と ndf ask forward が止め、ほかの項目では知らせるだけにする | — | — | `plugins/ndf/src/ndf/domains/ask/wording.py` |
| 短い ID | `short_id` | ndf ask の質問の ID の始めの 8 文字。人が質問や検証リクエストを指すときに使う。2 つ以上に当たれば、何も変えずに候補を返す | — | — | `plugins/ndf/src/ndf/domains/ask/files.py` |
| 確かめの AI | `issue_check` | ほかの人が書いた Issue の文を読み、流してよいかの結論を返す AI。道具・シークレットを渡さずに起動する | — | — | `plugins/ndf/src/ndf/domains/run/issue_check.py` |
| 移す先の設定 | `design_settings` | 設計書の章。機能を移す先のリポジトリに書く `phase` とブランチ戦略の値を、決まった形の表で持つ。人が設計を承認すると、表の値を、表のリポジトリへ、設定ごとに 1 回だけ、質問を出さずに書ける（#7711） | — | — | `docs/ndf/detail/ask.md` |
| 管理先のアダプター | — | Issue の管理先の種類ごとに、Issue（チケット）の起票・本文の読み書き・閉じる・開いている一覧などを同じ名前の口で持つ部品（GitHub Issues と Redmine）。`ndf run` と `ndf supervisor` はこの口だけで Issue を読み書きし、管理先で分岐しない | — | — | `docs/ndf/detail/external-services.md` |
| 続ける会話 | `resume` | 呼び出しの形の 1 つ（`resume`）。会話のキーの最初の呼び出しを `claude -p --session-id` で始め、2 回目からは `claude -p --resume <会話の ID>` で同じ会話を続ける。プロセスは呼び出しごとに終わり、中継を使わない | — | — | `docs/ndf/detail/secretary.md` |
| 考える深さ | — | AI が応答を返す前にどれだけ推論するかの度合い。`claude` の effort に当たり、`ndf run` では工程ごとに設定のキー `run.steps.<工程>.effort` で選ぶ。書かなければ `claude` の既定 | — | — | `plugins/ndf/src/ndf/domains/run/step_settings.py` |
| 脱線 | `derailment` | ndf run の工程の AI が、記録は変わり続けている（固まっていない）のに、Issue に向かって進んでいないこと。頼まれていない所を直し続ける・同じ検査を同じ形で落とし続けるなど。2026-12-21 の過去の記録では 0 件で、検知は作っていない（#6827） | — | — | `docs/metrics/ndf-run-derailment/2026-12-21.md` |
| 行いの縛り | `restraint` | Skill の本文のうち、同意を取る・頼まれたことだけをする・人に決めてもらう、という AI の行動の決まり。Skill ごとの restraints.md に置き、ミッションのセッションでは出さない。承認ゲートの回答と共通原則の C3〜C5 は含まない | — | — | `docs/ndf/detail/skills-development.md` |
| 要求のスナップショット | `requirement_snapshot` | 要求の承認を求めたときの、受け入れ条件と「決めること」のスナップショット。Issue の本文の `## ndf run が残した要求のスナップショット` に残し、承認の後に意味が変わったかを、着手のときとマージの前に照らす | — | — | `docs/ndf/detail/run.md` |
| 要求の承認 | `requirement_approval` | 作り始める前に、Issue の受け入れ条件と「決めること」を人が承認すること。新しい機能・使い勝手の変更・オーナーの要望の Issue と、受け入れ条件に同じ行のある Issue に求め、設計の PR を持たない。設計書か画面モックを先に作るかの判定が On なら、先に作る Issue では設計の承認だけを求め、初期開発では受け入れ条件に同じ行のある Issue だけに求める。着手の条件の行 `decide: 要求の承認` で待ち、オーガナイザーとレフェリーは代わりに承認しない | — | — | `docs/ndf/detail/run.md` |
| 見当違いの数 | `wrong` | A/B テストで群を比べる数の 1 つ。Issue ごとの、レビューの `critical`・`major` の指摘の数と、失敗を直した回数（`repairs`）の和。`ndf run --report` の `wrong` | — | — | `docs/ndf/detail/run-report.md` |
| 設定の Skill | — | リポジトリの承認・マージ・リリースの設定を、人が選んだ値で決めるか見直す 4 つの Skill。使い始めの ndf-setup、承認の回数と受ける所の approval-settings、マージする主体の merge-settings、ブランチとリリースの形の release-settings | — | — | `docs/ndf/detail/relay.md` |
| 設定の選択の記録 | `setting_choice` | 守りに関わる設定（`phase`・`branch_strategy`）の値を人が選んだことを残し、書き込むコマンドが書く値と照らす記録。区分 `ndf-ask:setting` の質問への人の回答か、「移す先の設定」 を載せた設計の承認への人の回答で、AI の中からの書き込みは、`--choice` で渡した記録と値が合うときだけ 1 回通る（#7664・#7711） | — | — | `docs/ndf/detail/ask.md` |
| 設計書か画面モックを先に作るかの判定 | `design_first` | Issue の設計書か画面モックを、実装より先に作るかの判定。基準は Skill `design` の `references/design-first.md` で、Issue の本文の `## 設計書か画面モックを先に作るか` に 1 行残す。本文にあれば `ndf run` は AI に聞かずに従い、実装を始めるまで読み直す。フィーチャートグル `features.design_first`（既定は On）が On のときだけ働き、`light` と `hotfix` では行わない | — | — | `plugins/ndf/skills/design/references/design-first.md` |
| 読んだ版 | `answered_revision` | ndf ask の質問に回答した人が読んだのが、何回目の直しの後の中身か。0 は直す前。直した質問への回答で番号が渡されなければ「不明」とする | — | — | `plugins/ndf/src/ndf/domains/ask/files.py` |
| 運用の Issue | `operation` | コードを変えずに、外部のサービスや設定の操作で終わる Issue（例: 拡張機能をストアへ登録する）。ラベル ndf: operation（Redmine では同じ名前のマーカー）で見分ける。オーガナイザーが人と一緒に本文の手順を進め、ndf run は流さない。コードの Issue のマージ後に残る確かめ（human・check）とは別 | — | — | `plugins/ndf/src/ndf/domains/run/operation.py` |
