# Skill と起動スクリプト

<!-- ndf check --write-spec が生成する。手で直さない（SSOT は各節の出典） -->

配る Skill（`manifests/skills.json` の行で `skills/<名前>/SKILL.md` があるもの）と、公開する面に載る Skill の入出力である。SSOT は公開する Skill の引数と環境変数がエントリポイントの表、ほかは `contracts/domains/skill-io.json`。引数の形は正規表現で、どれか 1 つに全体が一致する

## Skill

| Skill | 公開か | 引数の形 | /goal の終わりの条件 | 読む設定 | 読む環境変数 | 結果 | 意味 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `account-relogin` | 内部（予告なく変えてよい） | 引数を受けない | — | — | — | none | ログインの期限が近い・切れた登録済みアカウントを、認可の URL と認可コードの受け渡しで登録し直す |
| `approval-settings` | 内部（予告なく変えてよい） | 引数を受けない | — | `project` | — | none | 承認の停止理由になった設定を示し、承認の回数と承認する所を人に選んでもらって書く |
| `backlog-refinement` | 内部（予告なく変えてよい） | （引数なし）<br>`.*` | — | `backlog`・`estimate`・`issue-items`・`project`・`worktree` | — | none | 開いている課題を読み、重複と古いものを整理して優先順位を付ける。課題 1 件の見積もりと、出した変更の振り返りの手順も参照に持つ |
| `butler` | 内部（予告なく変えてよい） | 引数を受けない | — | `handoff`・`mvv-body`・`policy` | — | none | バトラーの会話で、オーガナイザーの受け付けの質問を自分で回答する・人へ出す・取り下げるのどれかに捌く |
| `chrome-cdp` | 内部（予告なく変えてよい） | 引数を受けない | — | — | — | none | 開発コンテナから利用者の Chrome へ CDP で繋ぎ、ログインと目視の確かめをする |
| `cross-refactoring` | 内部（予告なく変えてよい） | （引数なし）<br>`.*` | — | `estimate`・`project` | — | report | 複数の AI ランタイムで同じ範囲をリファクタリングし、テストの通るものを採る |
| `cross-review` | 内部（予告なく変えてよい） | （引数なし）<br>`.*` | — | `project` | — | report | 複数の AI ランタイムで Pull Request をレビューし、指摘が無くなるまで修正と再レビューを回す |
| `decision-request` | 内部（予告なく変えてよい） | 引数を受けない | — | `ask` | — | none | 人へ判断を求める前に、経緯・根拠・選択肢を示す手順 |
| `design` | 内部（予告なく変えてよい） | 引数を受けない | — | `backlog` | — | none | 領域ごとの設計の観点と手順 |
| `development-workflow` | 公開 | `#[1-9][0-9]*` | — | `ask`・`backlog`・`glossary`・`handoff`・`mvv`・`mvv-body`・`project`・`release`・`worktree`・`worktree-local` | `NDF_FACTORY_RUN`・`NDF_VERSION`・`NDF_STATE_HOME`・`NDF_ISSUE_REQUEST_FILE`・`NDF_MVV_STATE_DIR`・`GH_TOKEN`・`NDF_ASK_SCREEN`・`NDF_MISSION_SESSION`・`NDF_STATUS_SIGNAL_DIR` | block | 課題を指して、要求から本番のリリースまでの開発の工程を回す |
| `docker-container-access` | 内部（予告なく変えてよい） | 引数を受けない | — | — | — | none | コンテナへの接続と localhost の経路の失敗を調べる |
| `document-drafting` | 内部（予告なく変えてよい） | 引数を受けない | — | — | — | none | 文書の下書きを書く手順 |
| `document-rebuild` | 内部（予告なく変えてよい） | 引数を受けない | — | — | — | none | 既存の文書を作り直す手順 |
| `document-sources` | 内部（予告なく変えてよい） | 引数を受けない | — | — | — | none | 文書の材料の集め方と出典の残し方 |
| `document-style` | 内部（予告なく変えてよい） | 引数を受けない | — | — | — | none | 文書の書き方の規則 |
| `document-systems` | 内部（予告なく変えてよい） | 引数を受けない | — | — | — | none | 文書の保存先（Google Drive・Notion・Confluence・SharePoint・リポジトリ）ごとの読み書きの手順を持つ。gwscli（gws しか無い環境では gws）での Google Drive の操作と Notion のページの書き方も持つ |
| `external-ai` | 内部（予告なく変えてよい） | 引数を受けない | — | `runtime-policy` | — | none | 外部の AI ランタイム（codex・agy・kiro）を呼ぶ手順 |
| `fix` | 内部（予告なく変えてよい） | （引数なし）<br>`.*` | — | `review` | — | none | 人が打つエントリポイント。pr-review --fix と同じく、Pull Request のレビューの指摘を振り分けて直す |
| `install-wrapper` | 内部（予告なく変えてよい） | `install`<br>`uninstall`<br>`status` | — | — | — | none | Claude Code の中継（ラッパー）を入れる・外す・状態を見る |
| `issue-discovery` | 内部（予告なく変えてよい） | `(--aspect (design\|bug\|nonfunctional\|development))?( ?--place [^ ]+)?` | — | `mvv` | — | none | 人が打つエントリポイント。ndf discover でプロジェクトの MVV に照らして 4 つの観点（設計・不具合・非機能・開発）を調べ、根拠のそろった問題だけを起票し、起票した Issue と落とした候補を理由とともに報告する |
| `layout-review` | 内部（予告なく変えてよい） | 引数を受けない | — | — | — | none | 画面の配置をレビューする手順 |
| `local-env` | 内部（予告なく変えてよい） | 引数を受けない | — | `local-env`・`scoped-settings` | — | none | 所有PC の中にローカル検証環境（Web アプリ・スマートフォンのアプリの Web で動く形・GAS の検証用のスプレッドシート）を作り、立ち上げ・確かめ・停止の手順を持つ |
| `logging-guidelines` | 内部（予告なく変えてよい） | 引数を受けない | — | — | — | none | ログのレベルの選び方と、秘密と個人の情報をログに出さない規則 |
| `merge-settings` | 内部（予告なく変えてよい） | 引数を受けない | — | `project` | — | none | 承認した PR がマージされない理由を示し、マージする主体を人に選んでもらって書く |
| `merged` | 内部（予告なく変えてよい） | （引数なし）<br>`[1-9][0-9]*` | — | `worktree` | — | none | 人が打つエントリポイント。ndf worktree merged でメインディレクトリへベースブランチを fast-forward でマージし、マージ済みの Pull Request の作業場所とブランチを片付けてから ndf worktree sweep を打つ。引数は Pull Request の番号（省いてよい） |
| `ml-model-structure` | 内部（予告なく変えてよい） | 引数を受けない | — | — | — | none | 機械学習の学習と推論のコードの置き方 |
| `ndf-policies` | 内部（予告なく変えてよい） | 引数を受けない | — | `worktree` | — | none | ブランチの運用と Pull Request の運用の基準。利用者が明示して頼んだときだけ行う、環境ブランチへの cherry-pick とデプロイの Pull Request の手順も参照に持つ |
| `ndf-setup` | 内部（予告なく変えてよい） | 引数を受けない | — | `project` | — | none | リポジトリで NDF を使い始めるときの設定（段階・ブランチ戦略）を、人に選んでもらって書く |
| `official-skills-autoloader` | 内部（予告なく変えてよい） | 引数を受けない | — | — | — | none | 公式の Skill を必要なときに読み込む |
| `out-of-scope` | 内部（予告なく変えてよい） | 引数を受けない | — | `issue-items` | — | none | 範囲外の指摘を課題として起票する |
| `pr` | 内部（予告なく変えてよい） | （引数なし）<br>`.*` | — | `worktree` | — | none | 今のブランチから Pull Request を作る |
| `pr-review` | 内部（予告なく変えてよい） | （引数なし）<br>`.*` | — | `review` | — | report | Pull Request かブランチをレビューし、承認か変更の要求を判定する。`--fix` では Pull Request のレビューの指摘を振り分けて直し、返信して決着させる |
| `pr-tests` | 内部（予告なく変えてよい） | （引数なし）<br>`[1-9][0-9]*` | — | — | — | none | 人が打つエントリポイント。Pull Request の本文のテストの計画を流し、結果を Pull Request のコメントに書く。引数は Pull Request の番号（無ければ今のブランチの Pull Request） |
| `problem-solving` | 内部（予告なく変えてよい） | 引数を受けない | — | — | — | none | 不具合の根本原因を切り分ける手順と、調べた手段を示さずに「無い」と書かないための規則 |
| `qa-security-scan` | 内部（予告なく変えてよい） | 引数を受けない | — | — | — | none | セキュリティの検査を流して結果をまとめる |
| `quality-gates` | 内部（予告なく変えてよい） | （引数なし）<br>`[1-9][0-9]*` | — | `project` | — | none | テスト・静的解析・型の検査をまとめて流す。引数に Pull Request の番号を受けたとき（無ければ今のブランチの Pull Request）は、その本文のテストの計画を流し、結果を Pull Request のコメントに書く |
| `refactoring` | 内部（予告なく変えてよい） | 引数を受けない | — | — | — | none | 言語ごとのリファクタリングの手順 |
| `release` | 内部（予告なく変えてよい） | 引数を受けない | — | `instructions`・`project`・`release`・`worktree` | — | none | バージョンを作り、開発版と本番へリリースする |
| `release-settings` | 内部（予告なく変えてよい） | 引数を受けない | — | `project` | — | none | ブランチの運用とリリースの形を測り、人に選んでもらってブランチ戦略の設定を書く |
| `release-verification` | 内部（予告なく変えてよい） | 引数を受けない | — | — | — | none | リリースしたバージョンを実際に使って受け入れ条件を確かめる |
| `repository-split` | 内部（予告なく変えてよい） | 引数を受けない | — | — | — | none | 動いているプロジェクトの実装済みの機能を、8 つの段で別のリポジトリへ移す（今の段は ndf repo-split が返す） |
| `requirements-design` | 内部（予告なく変えてよい） | 引数を受けない | — | `glossary`・`issue-items` | — | none | 課題から要求と受け入れ条件をまとめる |
| `restart` | 内部（予告なく変えてよい） | （引数なし）<br>`.*` | — | `handoff` | — | block | 再開のコマンドで claude を再起動する（中継の下では応答の末尾の ndf-next ブロックで切り替える） |
| `satellite` | 内部（予告なく変えてよい） | 引数を受けない | — | — | — | none | nd-factory のセッションを外の会話から監視して報告し、頼まれた介入と、フロントでしかできない設定を利用者の Chrome で代行する |
| `session-transfer` | 内部（予告なく変えてよい） | 引数を受けない | — | — | — | none | 動いている計画の Issue を、別のセッション・別の PC へ渡すか受け取る（手順は development-workflow の references/session-transfer.md） |
| `skill-stats` | 内部（予告なく変えてよい） | 引数を受けない | — | — | — | none | Skill の使われ方を集計する |
| `slack-post` | 内部（予告なく変えてよい） | 引数を受けない | — | — | — | none | 利用者の Chrome の Slack の画面を CDP で操作し、利用者の投稿として送る |
| `statusline` | 内部（予告なく変えてよい） | `status`<br>`set`<br>`restore` | — | — | — | none | Claude Code の statusline を切り替える・戻す・状態を見る |
| `tdd-cycle` | 内部（予告なく変えてよい） | 引数を受けない | — | — | — | none | テストを先に書いて実装する手順 |
| `theme` | 内部（予告なく変えてよい） | 引数を受けない | — | — | — | none | テーマの相談を 1 回に 1 つの質問で進め、決めたことと理由・次に考えることを theme.md に残す |
| `url-login` | 内部（予告なく変えてよい） | 引数を受けない | — | — | — | none | 認証の URL を会話に出し、コードか戻り先の URL を会話で受けて、CLI か MCP サーバーのログインを終える |
| `worktree` | 内部（予告なく変えてよい） | 引数を受けない | — | `project`・`worktree`・`worktree-local` | — | none | 作業場所（git worktree）を作り、依存を用意する。マージの後は `ndf worktree sweep` で片付ける |

## 応答の末尾の報告

| 結果の行の項目 | 値 | 環境変数 |
| --- | --- | --- |
| `結果` | `判断が要る`・`完了`・`できなかった` | `NDF_FACTORY_RUN` |

## 起動スクリプト

利用者と AI が打つ `bin/` のスクリプトである（SSOT は `contracts/domains/launchers.json`）。`ndf` のサブコマンドは [サブコマンドの引数と結果](commands.md) にある。

| 名前 | 渡し先 | 意味 |
| --- | --- | --- |
| `ndf` | ndf | 依存の環境を用意し、ndf <サブコマンド> [引数...] をサブコマンドの表の main へ渡す。結果 JSON を標準出力の最後の 1 行に出す |
| `ndf-claude` | claude | このプラグインだけを読む claude を起動する。引数はそのまま claude の後ろへ渡す |
