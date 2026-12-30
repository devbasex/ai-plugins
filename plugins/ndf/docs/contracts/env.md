# 環境変数

<!-- ndf check --write-spec が生成する。手で直さない（SSOT は各節の出典） -->

NDF が読む環境変数と、NDF が子のプロセスへ渡す環境変数である。SSOT は `contracts/domains/env.json`。公開は、公開する面の表のエントリポイントの `env` に載る変数である。値が秘密の変数は値をログ・結果・記録へ出さない

| 名前 | 設定する者 | 型 | 秘密か | 意味 | 公開か |
| --- | --- | --- | --- | --- | --- |
| `ANTHROPIC_API_KEY` | ndf | string | 秘密 | 子の claude へ渡した API キー。親の環境の値は、登録済みアカウントと従量の接続の子へ渡さない（認証の変数） | 内部（予告なく変えてよい） |
| `ANTHROPIC_AUTH_TOKEN` | user | string | 秘密 | Claude Code が Authorization に載せるトークン（ログインより上の認証の源）。登録済みアカウントと従量の接続の子へ渡さない | 内部（予告なく変えてよい） |
| `ANTHROPIC_AWS_API_KEY` | user | string | 秘密 | AWS の上の Claude Platform の API キー（Claude Code が読む）。保存した従量の接続の設定は持てず、保存した設定の子へ親の値を渡さない | 内部（予告なく変えてよい） |
| `ANTHROPIC_AWS_BASE_URL` | user | string | — | AWS の上の Claude Platform の接続先（Claude Code が読む）。従量の接続の子へ切り替える前に、期待値と実効値を比べる。API キーの設定が併用できる | 内部（予告なく変えてよい） |
| `ANTHROPIC_AWS_WORKSPACE_ID` | user | string | — | AWS の上の Claude Platform のワークスペース（Claude Code が読む）。従量の接続の子へ切り替える前に、期待値と実効値を比べる | 内部（予告なく変えてよい） |
| `ANTHROPIC_BASE_URL` | user | string | — | Claude の API の接続先（Claude Code が読む）。従量の接続の子へ切り替える前に、期待値と実効値を比べる。API キーの設定が併用できる | 内部（予告なく変えてよい） |
| `ANTHROPIC_BEDROCK_BASE_URL` | user | string | — | Bedrock の接続先（Claude Code が読む）。従量の接続の子へ切り替える前に、期待値と実効値を比べる。API キーの設定が併用できる | 内部（予告なく変えてよい） |
| `ANTHROPIC_BEDROCK_MANTLE_BASE_URL` | user | string | — | Bedrock の Mantle の接続先（Claude Code が読む）。従量の接続の子へ切り替える前に、期待値と実効値を比べる。API キーの設定が併用できる | 内部（予告なく変えてよい） |
| `ANTHROPIC_CUSTOM_HEADERS` | user | string | 秘密 | Claude Code が要求に足すヘッダー（Authorization などの資格情報を含みうる）。保存した従量の接続の設定は持てず、保存した設定の子へ親の値を渡さない | 内部（予告なく変えてよい） |
| `ANTHROPIC_FEDERATION_RULE_ID` | user | string | — | 認証のプロファイルのフェデレーションの規則（認証の優先順位でログインより上に来る源）。登録済みアカウントと従量の接続の子へ渡さない | 内部（予告なく変えてよい） |
| `ANTHROPIC_FOUNDRY_API_KEY` | user | string | 秘密 | Foundry の API キー（Claude Code が読む）。保存した従量の接続の設定は持てず、保存した設定の子へ親の値を渡さない | 内部（予告なく変えてよい） |
| `ANTHROPIC_FOUNDRY_AUTH_TOKEN` | user | string | 秘密 | Foundry の認証のトークン（Claude Code が読む）。保存した従量の接続の設定は持てず、保存した設定の子へ親の値を渡さない | 内部（予告なく変えてよい） |
| `ANTHROPIC_FOUNDRY_BASE_URL` | user | string | — | Foundry の接続先（Claude Code が読む）。従量の接続の子へ切り替える前に、期待値と実効値を比べる。API キーの設定が併用できる | 内部（予告なく変えてよい） |
| `ANTHROPIC_FOUNDRY_RESOURCE` | user | string | — | Foundry のリソースの名前（Claude Code が読む）。従量の接続の子へ切り替える前に、期待値と実効値を比べる | 内部（予告なく変えてよい） |
| `ANTHROPIC_GOOGLE_CLOUD_BASE_URL` | user | string | — | Google Cloud の上の Claude Platform の接続先（Claude Code が読む）。従量の接続の子へ切り替える前に、期待値と実効値を比べる。API キーの設定が併用できる | 内部（予告なく変えてよい） |
| `ANTHROPIC_GOOGLE_CLOUD_LOCATION` | user | string | — | Google Cloud の上の Claude Platform の地域（Claude Code が読む）。従量の接続の子へ切り替える前に、期待値と実効値を比べる。API キーの設定が併用できる | 内部（予告なく変えてよい） |
| `ANTHROPIC_GOOGLE_CLOUD_PROJECT` | user | string | — | Google Cloud の上の Claude Platform のプロジェクト（Claude Code が読む）。従量の接続の子へ切り替える前に、期待値と実効値を比べる | 内部（予告なく変えてよい） |
| `ANTHROPIC_GOOGLE_CLOUD_WORKSPACE_ID` | user | string | — | Google Cloud の上の Claude Platform のワークスペース（Claude Code が読む）。従量の接続の子へ切り替える前に、期待値と実効値を比べる | 内部（予告なく変えてよい） |
| `ANTHROPIC_MODEL` | user | string | — | Claude Code が使うモデル。Bedrock の接続確認と、従量の接続の子の起動の --model が読む。AWS のアカウント ID を含む ARN を指定できるので tmux の引数に載せない | 内部（予告なく変えてよい） |
| `ANTHROPIC_ORGANIZATION_ID` | user | string | — | 認証のプロファイルの組織（認証の優先順位でログインより上に来る源）。登録済みアカウントと従量の接続の子へ渡さない | 内部（予告なく変えてよい） |
| `ANTHROPIC_PROFILE` | user | string | — | 認証のプロファイルの名前（認証の優先順位でログインより上に来る源）。登録済みアカウントと従量の接続の子へ渡さない | 内部（予告なく変えてよい） |
| `ANTHROPIC_VERTEX_BASE_URL` | user | string | — | Vertex AI の接続先（Claude Code が読む）。従量の接続の子へ切り替える前に、期待値と実効値を比べる。API キーの設定が併用できる | 内部（予告なく変えてよい） |
| `ANTHROPIC_VERTEX_PROJECT_ID` | user | string | — | Vertex AI のプロジェクト（Claude Code が読む）。従量の接続の子へ切り替える前に、期待値と実効値を比べる | 内部（予告なく変えてよい） |
| `AWS_ACCESS_KEY_ID` | user | string | 秘密 | AWS のアクセスキーの ID。保存した従量の接続の設定は持てず、保存した設定の子へ親の値を渡さない。保存した設定の確かめで AWS の CLI を打つときも渡さない | 内部（予告なく変えてよい） |
| `AWS_BEARER_TOKEN_BEDROCK` | user | string | 秘密 | Bedrock の API キー（Claude Code と AWS の CLI が読む）。保存した従量の接続の設定は持てず、保存した設定の子へ親の値を渡さない | 内部（予告なく変えてよい） |
| `AWS_CONFIG_FILE` | user | path | — | AWS の設定ファイルのパス。従量の接続の子へ切り替える前に、期待値と実効値を比べる | 内部（予告なく変えてよい） |
| `AWS_DEFAULT_REGION` | user | string | — | AWS の既定の地域。従量の接続の子へ切り替える前に、期待値と実効値を比べる。API キーの設定が併用できる | 内部（予告なく変えてよい） |
| `AWS_PROFILE` | user | string | — | AWS の資格情報のプロファイルの名前。従量の接続の子へ切り替える前に、期待値と実効値を比べる | 内部（予告なく変えてよい） |
| `AWS_REGION` | user | string | — | AWS の地域。従量の接続の子へ切り替える前に、期待値と実効値を比べる。API キーの設定が併用できる | 内部（予告なく変えてよい） |
| `AWS_SECRET_ACCESS_KEY` | user | string | 秘密 | AWS のシークレットアクセスキー。保存した従量の接続の設定は持てず、保存した設定の子へ親の値を渡さない。保存した設定の確かめで AWS の CLI を打つときも渡さない | 内部（予告なく変えてよい） |
| `AWS_SESSION_TOKEN` | user | string | 秘密 | AWS の一時的な資格情報のセッショントークン。保存した従量の接続の設定は持てず、保存した設定の子へ親の値を渡さない。保存した設定の確かめで AWS の CLI を打つときも渡さない | 内部（予告なく変えてよい） |
| `AWS_SHARED_CREDENTIALS_FILE` | user | path | — | AWS の資格情報のファイルのパス。従量の接続の子へ切り替える前に、期待値と実効値を比べる | 内部（予告なく変えてよい） |
| `CLAUDECODE` | runtime | flag | — | Claude Code の中で動いているマーカー（ホストの推定）。中継が起動するセッションへ渡さない（残ると claude が入れ子の起動を断る） | 内部（予告なく変えてよい） |
| `CLAUDE_CODE_EFFORT_LEVEL` | user | string | — | Claude Code が読む effort の指定で、子の中で --effort より優先する。NDF は値を検証しない（#2944）。あれば NDF の起動は選択肢の effort を足さずに子へ引き継ぎ、実験に数えない。NDF_LAUNCH_EFFORT か起動の引数で effort を指定した起動では子の環境から外す | 内部（予告なく変えてよい） |
| `CLAUDE_CODE_ENABLE_PROMPT_SUGGESTION` | ndf | string | — | 中継が起動する claude へ false を渡し、入力欄のサジェストを止める（人の入力と取り違えない） | 内部（予告なく変えてよい） |
| `CLAUDE_CODE_OAUTH_SCOPES` | user | string | — | Claude Code の OAuth のスコープ。登録済みアカウントと従量の接続の子へ渡さない | 内部（予告なく変えてよい） |
| `CLAUDE_CODE_OAUTH_TOKEN` | user | string | 秘密 | Claude Code の OAuth のトークン（ログインより上の認証の源）。登録済みアカウントと従量の接続の子へ渡さない | 内部（予告なく変えてよい） |
| `CLAUDE_CODE_PLUGIN_CACHE_DIR` | ndf | path | — | Claude Code のプラグインのキャッシュの保存先。登録済みアカウントの子には、親にあればその値、無ければ <共有の設定ディレクトリ>/plugins を入れる（アカウントを替えてもプラグインを入れ直さない） | 内部（予告なく変えてよい） |
| `CLAUDE_CODE_SESSION_ID` | runtime | string | — | Claude Code の今のセッションの ID。判定の記録と再起動の行をセッションに結ぶ。中継が起動するセッションへ親の ID を渡さない | 内部（予告なく変えてよい） |
| `CLAUDE_CODE_SKIP_ANTHROPIC_AWS_AUTH` | user | flag | — | AWS の上の Claude Platform の認証を省く指定（Claude Code が読む）。従量の接続の子へ切り替える前に、期待値と実効値を比べる | 内部（予告なく変えてよい） |
| `CLAUDE_CODE_SKIP_ANTHROPIC_GOOGLE_CLOUD_AUTH` | user | flag | — | Google Cloud の上の Claude Platform の認証を省く指定（Claude Code が読む）。従量の接続の子へ切り替える前に、期待値と実効値を比べる | 内部（予告なく変えてよい） |
| `CLAUDE_CODE_SKIP_BEDROCK_AUTH` | user | flag | — | Bedrock の認証を省く指定（Claude Code が読む）。従量の接続の子へ切り替える前に、期待値と実効値を比べる | 内部（予告なく変えてよい） |
| `CLAUDE_CODE_SKIP_FOUNDRY_AUTH` | user | flag | — | Foundry の認証を省く指定（Claude Code が読む）。従量の接続の子へ切り替える前に、期待値と実効値を比べる | 内部（予告なく変えてよい） |
| `CLAUDE_CODE_SKIP_MANTLE_AUTH` | user | flag | — | Bedrock の Mantle の認証を省く指定（Claude Code が読む）。従量の接続の子へ切り替える前に、期待値と実効値を比べる | 内部（予告なく変えてよい） |
| `CLAUDE_CODE_SKIP_VERTEX_AUTH` | user | flag | — | Vertex AI の認証を省く指定（Claude Code が読む）。従量の接続の子へ切り替える前に、期待値と実効値を比べる | 内部（予告なく変えてよい） |
| `CLAUDE_CODE_USE_ANTHROPIC_AWS` | user | flag | — | AWS 上の Claude Platformを選ぶ提供元の選択の変数（Claude Code が読む）。登録済みアカウントと従量の接続の子へ親の値を渡さない | 内部（予告なく変えてよい） |
| `CLAUDE_CODE_USE_ANTHROPIC_GOOGLE_CLOUD` | user | flag | — | Google Cloud 上の Claude Platformを選ぶ提供元の選択の変数（Claude Code が読む）。登録済みアカウントと従量の接続の子へ親の値を渡さない | 内部（予告なく変えてよい） |
| `CLAUDE_CODE_USE_BEDROCK` | user | flag | — | Amazon Bedrockを選ぶ提供元の選択の変数（Claude Code が読む）。登録済みアカウントと従量の接続の子へ親の値を渡さない | 内部（予告なく変えてよい） |
| `CLAUDE_CODE_USE_FOUNDRY` | user | flag | — | Microsoft Foundryを選ぶ提供元の選択の変数（Claude Code が読む）。登録済みアカウントと従量の接続の子へ親の値を渡さない | 内部（予告なく変えてよい） |
| `CLAUDE_CODE_USE_MANTLE` | user | flag | — | Bedrock の Mantleを選ぶ提供元の選択の変数（Claude Code が読む）。登録済みアカウントと従量の接続の子へ親の値を渡さない | 内部（予告なく変えてよい） |
| `CLAUDE_CODE_USE_VERTEX` | user | flag | — | Google Vertex AIを選ぶ提供元の選択の変数（Claude Code が読む）。登録済みアカウントと従量の接続の子へ親の値を渡さない | 内部（予告なく変えてよい） |
| `CLAUDE_CONFIG_DIR` | user | path | — | Claude Code の設定の保存先。無ければ ~/.claude。登録済みアカウントの子にはアカウントの設定ディレクトリの絶対パスを入れ、従量の接続と API キーの子には共有の設定ディレクトリを入れ直す | 内部（予告なく変えてよい） |
| `CLAUDE_PLUGIN_ROOT` | runtime | path | — | プラグインの根。無ければ読み手の位置から求める。ホストの推定では Claude Code のマーカー。bin/ndf が自分の根を入れるため、中継が起動するセッションへ渡さない（セッションの hook には Claude Code が入れる） | 内部（予告なく変えてよい） |
| `CLAUDE_SECURESTORAGE_CONFIG_DIR` | user | path | — | claude が資格情報の保存先（macOS の Keychain の項目の名前と予備のファイルの場所）を決める設定ディレクトリの上書き。登録済みアカウントの子と、登録とログアウトの環境では外し、アカウントの設定ディレクトリ（CLAUDE_CONFIG_DIR）だけから決めさせる（外さないと登録とアカウントの子が共有の資格情報を読み書きする。#5138 の決定 7）。従量の接続と API キーの子へはそのまま渡す（登録済みアカウントの子の中からは NDF_SHARED_SECURESTORAGE_CONFIG_DIR の値を戻す） | 内部（予告なく変えてよい） |
| `CLOUD_ML_REGION` | user | string | — | Vertex AI の地域（Claude Code が読む）。従量の接続の子へ切り替える前に、期待値と実効値を比べる。API キーの設定が併用できる | 内部（予告なく変えてよい） |
| `CODEX_HOME` | runtime | path | — | Codex の設定の保存先（ホストの推定と使用量の読み取り）。ランチャー（cli/src/ndf_cli）は <CODEX_HOME か ~/.codex>/plugins/cache から NDF の導入を探す | 内部（予告なく変えてよい） |
| `CODEX_PLUGIN_ROOT` | runtime | path | — | Codex のプラグインの根（ホストの推定） | 内部（予告なく変えてよい） |
| `CODEX_THREAD_ID` | runtime | string | — | Codex の会話の ID。Codex が会話の中で打つコマンドに渡す。AI の中で動いているマーカーとして、有無だけを見る（#7654） | 内部（予告なく変えてよい） |
| `DEVBASE_SHELLRC_DIR` | user | path | — | devbase のシェルの設定のディレクトリ（devbase のイメージが /etc/environment で入れる）。値がディレクトリを指すとき、ndf self は uv のツール・実行ファイル・Python を <dir>/.ndf の下に置き、ndf.sh を <dir>/ndf.sh に置く。値が空か未設定か、ディレクトリを指さないときは devbase 以外として扱い、uv の既定の保存先を使い、ndf.sh を $XDG_CONFIG_HOME/ndf/ に置く。XDG_CONFIG_HOME が空か未設定なら、ndf.sh は ~/.config/ndf/ に置く。古いエントリポイントの片付けは、10.x の ndf-relay.sh をこの変数のディレクトリから探し、この変数が空か未設定なら ~/.shellrc.d から探す | 内部（予告なく変えてよい） |
| `GH_CONFIG_DIR` | user | path | — | GitHub CLI の設定の保存先。無ければ XDG_CONFIG_HOME の下の gh | 内部（予告なく変えてよい） |
| `GH_HOST` | user | string | — | GitHub CLI が、PR の URL などにホストが無いときに接続するホスト。gh pr merge を止める hook は、値が github.com 以外なら ndf ci merge のコマンドを示さない | 内部（予告なく変えてよい） |
| `GH_REPO` | ndf | string | — | gh の対象の owner/repo。ndf cross-review run --repo が相手役と修正担当の gh へ渡す値を入れる。gh pr merge を止める hook は、利用者の置いた値をマージ先のリポジトリの判定に読む。ndf records requirements pr-body は、PR の作り先が --remote のリポジトリと同じかの判定に読む | 内部（予告なく変えてよい） |
| `GH_TOKEN` | user | string | 秘密 | GitHub の API のトークン | 公開 |
| `GITHUB_EVENT_PATH` | ci | path | — | GitHub Actions の事象の JSON。検査が PR 本文を読む | 内部（予告なく変えてよい） |
| `GITHUB_OUTPUT` | ci | path | — | GitHub Actions の手順の出力のファイル。release-steps merge --approval が done_comment（後処理の完了の記録のコメントの ID）を足す。無ければ書かない | 内部（予告なく変えてよい） |
| `GITHUB_REPOSITORY` | ci | string | — | GitHub Actions が渡す owner/repo | 内部（予告なく変えてよい） |
| `GITHUB_RUN_ID` | ci | string | — | GitHub Actions の実行の ID。release-steps merge --approval が後処理の完了の記録に書く。無ければ 0 を書く（#4795） | 内部（予告なく変えてよい） |
| `GITHUB_SERVER_URL` | ci | string | — | GitHub の URL。release-steps merge --approval が後処理の完了の記録に書く実行の URL を組む。無ければ https://github.com | 内部（予告なく変えてよい） |
| `GIT_ASKPASS` | user | path | — | git の認証の問い合わせ先。VS Code の窓の中の値は窓を閉じると固まるため、中継が起動するセッションへ渡さない | 内部（予告なく変えてよい） |
| `GOOGLE_APPLICATION_CREDENTIALS` | user | path | — | Google Cloud の資格情報のファイルのパス。従量の接続の子へ切り替える前に、期待値と実効値を比べる | 内部（予告なく変えてよい） |
| `GOOGLE_WORKSPACE_CLI_TOKEN` | user | string | 秘密 | gws（Google Workspace の CLI）へ渡すトークン。あれば gws の認証の確かめは、gws auth status が auth_method: none を返しても認証済みとする。無ければ gws auth status で決め、credential_source が none のときと、client_secret.json で auth_method が none のときだけ未認証とする | 内部（予告なく変えてよい） |
| `HOME` | user | path | — | 利用者のホームディレクトリ。worktree の書き込み先の判定が ~ で始まるパスを解くときと、学習の結果のキャッシュの保存先を求めるときに読む。無ければ ~ を空として解く | 内部（予告なく変えてよい） |
| `KIRO_AGENT` | runtime | string | — | Kiro のエージェントの名前（ホストの推定） | 内部（予告なく変えてよい） |
| `KIRO_PLUGIN_ROOT` | runtime | path | — | Kiro のプラグインの根（ホストの推定） | 内部（予告なく変えてよい） |
| `LANG` | user | string | — | 利用者のロケール。届け先の結果を読むコマンドへそのまま渡す。無ければ渡さない | 内部（予告なく変えてよい） |
| `LANGUAGE` | user | string | — | メッセージの言語の優先順。cross-review のラウンドテストのコマンドへそのまま渡す。無ければ渡さない | 内部（予告なく変えてよい） |
| `LC_*` | user | string | — | ロケールの分類ごとの上書き（LC_ALL・LC_CTYPE など。末尾の * は前方一致）。cross-review のラウンドテストのコマンドへそのまま渡す。無ければ渡さない | 内部（予告なく変えてよい） |
| `LC_ALL` | user | string | — | 利用者のロケールの上書き。届け先の結果を読むコマンドへそのまま渡す。無ければ渡さない | 内部（予告なく変えてよい） |
| `LOGNAME` | user | string | — | ログインの名前。cross-review のラウンドテストのコマンドへそのまま渡す。無ければ渡さない | 内部（予告なく変えてよい） |
| `NDF_ACCOUNTS_DIR` | user | path | — | アカウントの登録の保存先（ndf relay account の登録のサブコマンド）。無ければ <共有の設定ディレクトリ>/ndf/accounts（旧いプラグインと同じ保存先） | 内部（予告なく変えてよい） |
| `NDF_ACCOUNT_GENERATION` | ndf | string | — | 登録済みアカウントの子で、起動を確かめた登録の世代（空文字は世代の無い登録）。子が起動する claude -p がリースと上限の後の替え先の判断に使う。従量の接続と API キーの子には渡さない | 内部（予告なく変えてよい） |
| `NDF_AI_CHILD` | ndf | flag | — | NDF が非対話で起動した AI の子（worker・Skill を回す起動・判定・相手役・修正担当・委譲）のマーカー。起動の承認と取り消しはこの値があれば拒む（#1959）。無ければ NDF が起動した AI の中ではない。中継が起動する対話のセッションへは渡さない | 内部（予告なく変えてよい） |
| `NDF_API_KEY_CHECK_MODEL` | user | string | — | API キーの確かめに使うモデル。無ければ claude-haiku-4-5 | 内部（予告なく変えてよい） |
| `NDF_ASK_SCREEN` | service | flag | — | 会話を起動したフロントが、ndf ask list で質問を読み ndf ask answer で回答を返すマーカー。人との窓口を選ぶ: 有れば screen（質問はフロントの一覧に置き、承認ゲートも AskUserQuestion を使わず承認待ちの行に 1 行で出す）、無ければ cli（ndf ask open は質問を残さず、AskUserQuestion で聞く案内を返す）（#5995・#6475・#6487） | 公開 |
| `NDF_BEGINNER_STAGE` | user | string | — | ビギナーモードの段階。設定 beginner.stage の起動ごとの値で、ほかのスコープに書いた値と比べて段階の並びの前の方が効く。知らない段階は無視する | 内部（予告なく変えてよい） |
| `NDF_CALLER_PATH` | ndf | string | — | bin/ndf が子へ自分の値を入れる前に写した、呼び出し元の PATH（無ければ写しを持たない）。bin/start.py が自分のパッケージを呼ぶ前に呼び出し元の値へ戻して消す（#4029）。中継が起動するセッションへ渡さない | 内部（予告なく変えてよい） |
| `NDF_CALLER_PLUGIN_ROOT` | ndf | path | — | bin/ndf が子へ自分の根を渡す前に写した、呼び出し元の CLAUDE_PLUGIN_ROOT（空なら無かった）。bin/start.py が自分のパッケージを呼ぶ前に CLAUDE_PLUGIN_ROOT へ戻して消す（#4029）。残っていれば（bin/ndf を通らずに打った子）ほかのプラグインの根のとき旧い状態の保存先を退避しない。中継が起動するセッションへ渡さない | 内部（予告なく変えてよい） |
| `NDF_CALLER_PYTHONPATH` | ndf | string | — | bin/ndf が子へ自分の値を入れる前に写した、呼び出し元の PYTHONPATH（無ければ写しを持たない）。bin/start.py が自分のパッケージを呼ぶ前に呼び出し元の値へ戻して消す（#4029）。中継が起動するセッションへ渡さない | 内部（予告なく変えてよい） |
| `NDF_CALLER_UV_ISOLATED` | ndf | string | — | bin/ndf が消す前に保存した、呼び出し元の UV_ISOLATED（無ければ保存しない）。uv sync はこの変数を受けず uv run --no-sync だけが受けるため、bin/ndf は消して同期した環境で start.py を動かす。bin/start.py が自分のパッケージを呼ぶ前に呼び出し元の値へ戻して消す。保存した値が無ければ環境ファイル（UV_ENV_FILE）から uv が入れた値を残す（#3687）。中継が起動するセッションへ渡さない | 内部（予告なく変えてよい） |
| `NDF_CALLER_UV_MANAGED_PYTHON` | ndf | string | — | bin/ndf が消す前に保存した、呼び出し元の UV_MANAGED_PYTHON（無ければ保存しない）。uv が Python のバージョンを選ぶ変数で、残すと使用中の仮想環境を別のバージョンで作り直すため、bin/ndf は消して uv を呼ぶ。bin/start.py が自分のパッケージを呼ぶ前に呼び出し元の値へ戻して消す（#7647）。中継が起動するセッションへ渡さない | 内部（予告なく変えてよい） |
| `NDF_CALLER_UV_NO_MANAGED_PYTHON` | ndf | string | — | bin/ndf が消す前に保存した、呼び出し元の UV_NO_MANAGED_PYTHON（無ければ保存しない）。uv が Python のバージョンを選ぶ変数で、残すと使用中の仮想環境を別のバージョンで作り直すため、bin/ndf は消して uv を呼ぶ。bin/start.py が自分のパッケージを呼ぶ前に呼び出し元の値へ戻して消す（#7647）。中継が起動するセッションへ渡さない | 内部（予告なく変えてよい） |
| `NDF_CALLER_UV_PROJECT_ENVIRONMENT` | ndf | path | — | bin/ndf が子へ自分の値を入れる前に写した、呼び出し元の UV_PROJECT_ENVIRONMENT（無ければ写しを持たない）。bin/start.py が自分のパッケージを呼ぶ前に呼び出し元の値へ戻して消す（#4029）。中継が起動するセッションへ渡さない | 内部（予告なく変えてよい） |
| `NDF_CALLER_UV_PYTHON` | ndf | string | — | bin/ndf が消す前に保存した、呼び出し元の UV_PYTHON（無ければ保存しない）。uv が Python のバージョンを選ぶ変数で、残すと使用中の仮想環境を別のバージョンで作り直すため、bin/ndf は消して uv を呼ぶ。bin/start.py が自分のパッケージを呼ぶ前に呼び出し元の値へ戻して消す（#7647）。中継が起動するセッションへ渡さない | 内部（予告なく変えてよい） |
| `NDF_CALLER_UV_PYTHON_PREFERENCE` | ndf | string | — | bin/ndf が消す前に保存した、呼び出し元の UV_PYTHON_PREFERENCE（無ければ保存しない）。uv が Python のバージョンを選ぶ変数で、残すと使用中の仮想環境を別のバージョンで作り直すため、bin/ndf は消して uv を呼ぶ。bin/start.py が自分のパッケージを呼ぶ前に呼び出し元の値へ戻して消す（#7647）。中継が起動するセッションへ渡さない | 内部（予告なく変えてよい） |
| `NDF_CALLER_UV_RUN_RECURSION_DEPTH` | ndf | integer | — | bin/ndf が子へ自分の値を入れる前に写した、呼び出し元の UV_RUN_RECURSION_DEPTH（無ければ写しを持たない）。bin/start.py が自分のパッケージを呼ぶ前に呼び出し元の値へ戻して消す（#4029）。中継が起動するセッションへ渡さない | 内部（予告なく変えてよい） |
| `NDF_CALLER_VIRTUAL_ENV` | ndf | path | — | bin/ndf が子へ自分の値を入れる前に写した、呼び出し元の VIRTUAL_ENV（無ければ写しを持たない）。bin/start.py が自分のパッケージを呼ぶ前に呼び出し元の値へ戻して消す（#4029）。中継が起動するセッションへ渡さない | 内部（予告なく変えてよい） |
| `NDF_CHARGE_TO` | ndf | string | — | プランの実行がステップの子へ渡す、その起動の費用を手戻りとして負う割り付け ID（#2944）。ndf worker run は作業 fix・ci-fix のときだけ使用量ログの行の charge_to にし、ほかの作業は worker の子の環境から外す | 内部（予告なく変えてよい） |
| `NDF_CLAUDE_ACCOUNT` | user | string | — | 子の claude を起動する登録済みのアカウントの名前 | 内部（予告なく変えてよい） |
| `NDF_CLAUDE_API_KEY_GENERATION` | ndf | integer | — | 子へ渡した API キーの世代。入れ子の監督が読む | 内部（予告なく変えてよい） |
| `NDF_CLAUDE_API_KEY_NAME` | ndf | string | — | 子へ渡した API キーの名前。入れ子の監督が読む | 内部（予告なく変えてよい） |
| `NDF_CLAUDE_KEY_ACCOUNT` | ndf | string | — | API キーで起動した子が、キーを外したときに戻る登録済みのアカウントの名前 | 内部（予告なく変えてよい） |
| `NDF_CONTEXT_DIR` | user | path | — | 文脈の切り替えの判定の記録と費用の見込みの保存先（ndf relay context）。無ければ旧い状態の根の context（旧いプラグインと同じ保存先） | 内部（予告なく変えてよい） |
| `NDF_CONTEXT_LIMIT` | user | integer | — | 文脈の量の運用上限（正の整数）。設定 relay.context_limit の起動ごとの値で、ほかのスコープに書いた値と比べて小さい方が効く。guard・中継のラッパー・ndf relay context resolve が読む。判断開始の値がこれを上回れば同じ値へ下げる。正の整数でなければ無視する | 内部（予告なく変えてよい） |
| `NDF_FACTORY_RUN` | service | flag | — | サービスの実行ジョブの中で動いているマーカー | 公開 |
| `NDF_FEATURE_*` | user | string | — | フィーチャートグル features.<名前> の起動ごとの値（末尾の * は名前の大文字。NDF_FEATURE_ISSUE_DIGEST など）。1 か true は On、0 か false は Off で、ほかのスコープに書いた値に 1 つでも Off があれば Off になる。ほかの値は無視する | 内部（予告なく変えてよい） |
| `NDF_HOOK_OFF` | user | string | — | 止める guard の名前をカンマでつなぐ。all で全部を止める。無ければ全部の guard が働く。閾値はこの変数で受けず、上限の設定から読む | 内部（予告なく変えてよい） |
| `NDF_HOST_DISK_FILE` | user | path | — | PC 本体（Docker Desktop などの仮想ディスクの外）のディスクの空きを nd ランタイムが書く JSON のファイル（{"free_bytes": 空きのバイト数}）。あれば空きの確認はコンテナから見える空きとこの空きの小さい方で下限を判断する。無い・読めなければコンテナから見える空きだけで判断する（#6751） | 内部（予告なく変えてよい） |
| `NDF_HOST_PATHS` | user | string | — | ホストのパスの対応表。<開発コンテナの中のパス>=<ホストのパス> を ; で区切って並べる。あれば設定の testenv.host_paths を読まない | 内部（予告なく変えてよい） |
| `NDF_IN_CONTAINER` | user | string | — | 1 ならコンテナの中とみなす（#6247）。/.dockerenv も /run/.containerenv も作らない実行環境で、起動する側が渡す。ndf settings が、書けるスコープ（コンテナの中は container、外は pc）を決めるのに読む | 内部（予告なく変えてよい） |
| `NDF_ISSUE_REQUEST_FILE` | service | path | — | 作業のリポジトリと別の起票先への起票を、承認資料を書かずにリクエストの 1 行（{repo, title, body, labels} の JSON）として足すファイル。サービスが起票するかを決める。無ければ承認資料で止まる | 公開 |
| `NDF_KIDS_KANJI` | user | string | — | 子どもが読める字の表（漢字を区切らずに並べた文字列）。設定 kids.kanji の起動ごとの値で、kids.stage があるときだけ使う | 内部（予告なく変えてよい） |
| `NDF_KIDS_STAGE` | user | string | — | キッズモードの段。設定 kids.stage の起動ごとの値で、ほかのスコープに書いた値と比べて段の並びの前の方が効く。知らない段なら、理由を出して発言を断る | 内部（予告なく変えてよい） |
| `NDF_LAUNCHER_DIGEST` | ndf | string | — | ランチャー（cli/src/ndf_cli）が bin/ndf を起動するときに渡す、自分のパッケージの .py のファイルすべてのダイジェスト。本体は読んだ直後に自分の環境から外し、プラグインのランチャーと違えば入れ直しの 1 行を出す。無ければ確かめない | 内部（予告なく変えてよい） |
| `NDF_LAUNCH_CODEX_EFFORT` | user | string | — | NDF が起動する Codex の推論の強さ（model_reasoning_effort）の一時的な上書き（#2944）。値は表 launch-experiments の codex の順位にあるものだけで、無い値は起動しない。効いた起動は実験に数えない。無ければ実験の割り付けか基準の組の値 | 内部（予告なく変えてよい） |
| `NDF_LAUNCH_CODEX_MODEL` | user | string | — | NDF が起動する Codex のモデルの一時的な上書き（#2944）。効いた起動は実験に数えない。無ければ実験の割り付けか基準の組の値。改行を含む値は起動しない | 内部（予告なく変えてよい） |
| `NDF_LAUNCH_EFFORT` | user | string | — | NDF が起動する claude -p の effort の一時的な上書き（#2944）。値は表 launch-experiments の claude の順位にあるものだけで、無い値は起動しない。効いた起動は実験に数えず、子の環境から CLAUDE_CODE_EFFORT_LEVEL を外す。無ければ CLAUDE_CODE_EFFORT_LEVEL か実験の値 | 内部（予告なく変えてよい） |
| `NDF_LAUNCH_MODEL` | user | string | — | NDF が起動する claude -p のモデルの一時的な上書き（#2944）。すべての層（worker・Skill を回す起動・判定・相手役）に効き、効いた起動は実験に数えない。無ければ実験の割り付けか基準の組の値。改行を含む値は起動しない | 内部（予告なく変えてよい） |
| `NDF_LOCK_DIR` | user | path | — | 旧い NDF の Issue の本文を守る錠の保存先。無ければ ~/.claude/<名前>/locks。新しい NDF は読むだけで、状態の保存先の退避がこの保存先を含まないかを確かめる | 内部（予告なく変えてよい） |
| `NDF_MACHINE` | user | string | — | マシン間の Issue のロック（refs/ndf/lock/<番号>）に書くマシンの名前。無ければホスト名。同じホストで 2 つの queue を別のマシンとして回すときに変える（#5926） | 内部（予告なく変えてよい） |
| `NDF_MISSION_SESSION` | service | flag | — | ミッションのセッション（nd-factory）の中で動いているマーカー。空でなければ、Claude の操作を断つ guard（hooks/guards.json の mission_off）を止め、Skill の本文は行いの縛りの文（skills/<名前>/restraints.md）を出さない。承認ゲートの回答と共通原則の C3〜C5 は変わらない（#7163） | 公開 |
| `NDF_MVV_STATE_DIR` | service | path | — | 判断の記録（ask.jsonl）の保存先。無ければ状態の保存先 | 公開 |
| `NDF_PLAN_RUN_ID` | ndf | string | — | プランの実行がステップの子へ渡す、プランの実行の id。使用量ログの行の run_id になる（#1959）。実行ログの親を指す NDF_RUN_ID とは別の値で、実行ログを開いた実行でも上書きされない。無ければプランの外の起動で、行の欄を省く。中継が起動する対話のセッションへは渡さない | 内部（予告なく変えてよい） |
| `NDF_RELAY_AGAIN` | user | string | — | 大きな版上げや再起動ループで止まった端末のラッパーを打ち直すとき、利用者が履歴のコマンドの先頭に付ける値（止まったときの案内の 1 行が出す）。ndf relay run が読んで自分の環境から消し、ラッパーの名前（--name・NDF_RELAY_NAME）を使わずに、値に従って引数を作り直す。start は元のコマンドのまま、new は最初の入力・会話の指定・最初の会話だけの引数を外して新しい会話、first:<UUID> はその会話を --resume で開き最初の入力だけを外す、first は利用者の --resume か --session-id の会話を --resume で開き最初の入力だけを外す、resume:<UUID> はその会話を --resume で開き最初の入力・会話の指定・最初の会話だけの引数を外す。同じ会話を開く 3 つは、外した最初の入力の代わりに続きを頼む固定の 1 文を最初の入力として送る。同じ会話を開く 3 つ（first・first:<UUID>・resume:<UUID>）の後ろに +handover:<アカウントの名前> を付けた値は、最初の子がその名前のアカウントで起動したときだけ引継ぎを頼む固定の文を付ける。UUID は小文字、アカウントの名前は登録の名前の形。ほかの値と元のコマンドに合わない値は起動せずに止まる。メジャーバージョンをまたいで読む。形を変えるときは、前のメジャーバージョンが出す形も読む | 内部（予告なく変えてよい） |
| `NDF_RELAY_DIR` | ndf | path | — | 中継のラッパーが子のセッションへ渡すセグメントのやり取りの保存先。hook が次のセグメントのマーカーと問い合わせをここへ書く。無ければ中継の外。NDF が起動する計画と AI の子へは渡さない（子の Stop が親の会話の記録を書かない。#7709） | 内部（予告なく変えてよい） |
| `NDF_RELAY_EXTENSION` | user | string | — | 1 なら、ラッパーを起動した側が文脈の上限の延長に回答できると名乗る（nd-factory）。会話が切り替えに入ると、ラッパーは ndf relay context extension の回答を最長 3 分待つ。無いかほかの値と、役が butler・worker・referee のラッパーでは待たない。会話の中から起動するラッパーが名乗らないよう、子の会話へは渡さない | 内部（予告なく変えてよい） |
| `NDF_RELAY_HUB_WAIT` | user | seconds | — | 頼む側がリレーハブの回答を待つ上限。無ければ上限の設定の値 | 内部（予告なく変えてよい） |
| `NDF_RELAY_LAUNCH` | ndf | string | — | 中継のラッパーが子の起動ごとに作って渡す起動の ID。hook が記録に書き、ラッパーは今の子の記録かを照らす。NDF_RELAY_DIR と同じく、NDF が起動する計画と AI の子へは渡さない（#7709） | 内部（予告なく変えてよい） |
| `NDF_RELAY_NAME` | user | string | — | 名前つきのラッパーの名前。無ければリレーハブが t1・t2… を付ける | 内部（予告なく変えてよい） |
| `NDF_RELAY_PIN` | ndf | string | — | 親の接続の識別。ラッパーが従量の接続と API キーの子にだけ入れ、ほかの子では外す。入れ子の claude -p は、読み直した設定の識別がこの値と同じときだけ起動する（値はキーを含まないハッシュか名前と世代） | 内部（予告なく変えてよい） |
| `NDF_RELAY_REWAKE` | ndf | string | — | 中継のラッパーが起床の hook の登録を渡した子にだけ 1 で渡す。起床の hook はこれが 1 でなければ眠らず状態と記録を読まずに終わる（#4068） | 内部（予告なく変えてよい） |
| `NDF_RELAY_ROLE` | ndf | string | — | リレーハブが spawn --role で起動したラッパーの役割 | 内部（予告なく変えてよい） |
| `NDF_RELAY_SESSION` | ndf | string | — | 中継のラッパーが子へ渡す子の会話の ID。hook は入力の session_id がこれと同じ会話を中継の対象としてバックグラウンドの作業の記録を書き、書けない開始を止める（子のシェルから起動した claude を外す）。計画と AI の子も継ぎ、NDF_CLAUDE_ACCOUNT が中継の子から継いだ起動先かを見分ける（#7709） | 内部（予告なく変えてよい） |
| `NDF_RELAY_SPAWNED` | ndf | flag | — | リレーハブが tmux で起動したラッパーのマーカー | 内部（予告なく変えてよい） |
| `NDF_RELAY_SPIN` | user | seconds | — | 再起動ループとみなすセグメントの秒。0 で検出を切る。無ければ上限の設定の値 | 内部（予告なく変えてよい） |
| `NDF_RELAY_STOP_WAIT` | user | seconds | — | 名前つきの stop がラッパーの終わりを待つ上限。無ければ上限の設定の値 | 内部（予告なく変えてよい） |
| `NDF_RELAY_TMUX` | user | path | — | リレーハブが呼ぶ tmux の実行ファイル。無ければ PATH の tmux | 内部（予告なく変えてよい） |
| `NDF_RETRY_CAUSE` | ndf | string | — | プランの実行が、同じ失敗への 2 回目以降の修正のステップの子へ渡す失敗の理由（#2944。表 launch-experiments の retries の値）。ndf worker run は失敗の理由をもとに、引き上げの規則に従ってモデルか effort を 1 段階上げる。手動の指定（引数か環境変数）が優先される場合や、規則で上げられる値が無い場合は、選んだ値のまま起動する。無いか空なら上げない。表に無い値なら起動せずに止まり、誤りの文に値を出さない | 内部（予告なく変えてよい） |
| `NDF_RUNTIME_SESSION` | user | string | — | ランタイムのセッションを <pid>:<開始時刻> で指定する（テストと CI）。無ければ祖先のプロセスから探す | 内部（予告なく変えてよい） |
| `NDF_SELF_PATH` | ndf | path | — | ndf self install が置いた ndf.sh が PATH に実行ファイルの保存先を足したときに入れる、その保存先。次の導入は、PATH の保存先がこの値と同じなら前の ndf.sh の足した分として扱う | 内部（予告なく変えてよい） |
| `NDF_SHARED_CONFIG_DIR` | ndf | path | — | アカウントの子の中で、元の CLAUDE_CONFIG_DIR を持つ（空なら ~/.claude）。アカウントの登録の保存先を決める。登録済みアカウントの子には、親にあれば親の値、無ければ子へ渡す前の CLAUDE_CONFIG_DIR（無ければ空文字）を入れる | 内部（予告なく変えてよい） |
| `NDF_SHARED_SECURESTORAGE_CONFIG_DIR` | ndf | path | — | 登録済みアカウントの子へ渡さない CLAUDE_SECURESTORAGE_CONFIG_DIR の元の値を、その子の中で持つ。登録済みアカウントの子には、親にこの変数があれば親の値、無ければ親の CLAUDE_SECURESTORAGE_CONFIG_DIR を入れ、どちらも無ければ入れない。従量の接続と API キーの子には NDF_SHARED_SECURESTORAGE_CONFIG_DIR を渡さず、その値を CLAUDE_SECURESTORAGE_CONFIG_DIR に戻す。保存した従量の接続の設定に CLAUDE_SECURESTORAGE_CONFIG_DIR があれば、設定の値を優先する（#5138 の決定 7） | 内部（予告なく変えてよい） |
| `NDF_STATE_HOME` | user | path | — | 状態の保存先の根。保存先は <値>/<プラグイン名>（XDG_STATE_HOME と同じ読み方。入れ替えの前に旧い NDF と同じ値を渡されても、旧い保存先を退避しない）。無ければ XDG_STATE_HOME の下 | 公開 |
| `NDF_STATUS_SIGNAL_DIR` | service | path | — | 状態の合図（計画か実行の見える状態が変わったときに置く run-<クローンの場所の要約値>-<番号>.json と plan.json）を置くフォルダー。形は schemas/status-signal.schema.json。無ければ何も置かない（#7710） | 公開 |
| `NDF_STEP_ATTEMPT` | ndf | integer | — | プランの実行がステップの子へ渡す、そのプランの実行でそのステップを実行した何回目か（最初が 1。打ち直しと、遷移で戻った実行の両方で 1 増える）。使用量ログの行の attempt になる（#1959）。無いか 1 以上の整数でなければ行の欄を省く。中継が起動する対話のセッションへは渡さない | 内部（予告なく変えてよい） |
| `NDF_STEP_ID` | ndf | string | — | プランの実行がステップの子へ渡す、ステップの id。使用量ログの行の step になる（#1959）。無ければプランの外の起動で、行の欄を省く。中継が起動する対話のセッションへは渡さない | 内部（予告なく変えてよい） |
| `NDF_SUPERVISE_CLAUDE_FALLBACK` | user | string | 秘密 | 従量の接続の設定（KEY=VALUE を空白区切り）。定義されていれば保存した設定（metered.json）より先に読む | 内部（予告なく変えてよい） |
| `NDF_UNIT_ID` | ndf | string | — | プランの実行がステップの子へ渡す、モデルと effort の割り付けの単位の ID（#2944）。ndf worker run は --unit が無ければこの値を単位にし、Skill を回す起動も読む。無いか空なら割り付けない。中継が起動する対話のセッションへは渡さない | 内部（予告なく変えてよい） |
| `NDF_UPKEEP_STATE_DIR` | user | path | — | 棚卸しの状態（候補・順位・却下・見積・付け直しの前の状態・深さの記録）の保存先。無ければメインディレクトリの .ndf/backlog/state | 内部（予告なく変えてよい） |
| `NDF_USAGE_DIR` | user | path | — | 使用量の使用量ログ（usage.jsonl）の保存先。hook から書いてもスクリプトから書いても同じ保存先になる。無ければ状態の保存先の usage | 内部（予告なく変えてよい） |
| `NDF_UV_BIN` | ndf | path | — | bin/ndf が本体の仮想環境を作るのに使った uv のパス。ndf self が同じ uv で uv tool install・uninstall・list を打つ。無ければ PATH の uv | 内部（予告なく変えてよい） |
| `NDF_VERSION` | service | string | — | サービスの実行ジョブが入れた NDF のバージョン（開発版は <version>@<コミットの SHA>） | 公開 |
| `NDF_WORKFLOW_MODE` | ndf | string | — | プランの実行がステップの子へ渡す工程のモード（工程の入力の mode。standard など。#2944）。起動の値を選ぶ処理は、引数の mode が無ければこの値を使用量ログと実験の記録の行の mode にする。割り付ける組と確率は変えない。工程の入力に mode が無ければプランの実行が子の環境から外し、行の欄を省く。中継が起動する対話のセッションへは渡さない | 内部（予告なく変えてよい） |
| `NDF_WORKTREE_BASE` | user | path | — | cross 系の作業場所の保存先。無ければメインディレクトリの下 | 内部（予告なく変えてよい） |
| `PATH` | user | string | — | 外部 CLI（gh・claude・codex）の実行ファイルを探す道。下限の比べ（cli_floor）が、起動へ渡す環境に無ければこのプロセスの値で、起動と同じ実行ファイルを解く。どちらにも無ければ既定の道（os.defpath） | 内部（予告なく変えてよい） |
| `REDMINE_API_KEY` | user | string | 秘密 | Redmine の API キー。NDF は読まず、redmine-cli（redmine コマンド）が資格情報として読む。redmine auth login で保存した資格情報があれば不要。子のプロセスへは親の環境のまま渡す（#5574） | 内部（予告なく変えてよい） |
| `REDMINE_SERVER` | user | string | — | Redmine の接続先の URL。redmine-cli が接続先として読み、NDF はチケットのコピーと書き込みの記録を接続先ごとに分ける識別に読む。無ければ設定の issues.redmine.url を識別に使う（#5574） | 内部（予告なく変えてよい） |
| `SHELL` | user | path | — | 利用者のシェル。ndf self install は名前が bash か zsh のときだけ起動ファイルに ndf.sh を読む 1 行を足す。cross-review のラウンドテストのコマンドへそのまま渡す。無ければ渡さない | 内部（予告なく変えてよい） |
| `SLACK_BOT_TOKEN` | user | string | 秘密 | Slack の通知のトークン。無ければ通知しない | 内部（予告なく変えてよい） |
| `SLACK_CHANNEL_ID` | user | string | — | Slack の通知先のチャンネル | 内部（予告なく変えてよい） |
| `TERM` | user | string | — | 端末の種類。cross-review のラウンドテストのコマンドへそのまま渡す。無ければ渡さない | 内部（予告なく変えてよい） |
| `TMPDIR` | user | path | — | 一時ファイルの置き先。届け先の結果を読むコマンドへそのまま渡す。無ければ渡さない | 内部（予告なく変えてよい） |
| `TZ` | user | string | — | 利用者のタイムゾーン。届け先の結果を読むコマンドへそのまま渡す。無ければ渡さない | 内部（予告なく変えてよい） |
| `USER` | user | string | — | 利用者の名前。cross-review のラウンドテストのコマンドへそのまま渡す。無ければ渡さない | 内部（予告なく変えてよい） |
| `UV_PROJECT_ENVIRONMENT` | ndf | path | — | bin/ndf が NDF の依存の環境（<キャッシュ>/ndf/venv/<バージョン>。導入先でない作業場所では <バージョン>+src.<uv.lock の hash>）を指して uv へ渡す。中継が起動するセッションへ渡すと、セッションの中の uv run が NDF の環境を書き換えるため渡さない | 内部（予告なく変えてよい） |
| `UV_RUN_RECURSION_DEPTH` | runtime | integer | — | uv run が入れ子の深さとして入れる。中継が起動するセッションへ渡すと、セッションの中の uv run の深さを誤って数えるため渡さない | 内部（予告なく変えてよい） |
| `VIRTUAL_ENV` | runtime | path | — | uv run が NDF の依存の環境を指して入れる。中継が起動するセッションへ渡すと、セッションの中の uv と python が NDF の環境を使うため渡さない | 内部（予告なく変えてよい） |
| `VSCODE_GIT_ASKPASS_EXTRA_ARGS` | user | string | — | VS Code の git 認証の部品。中継が起動するセッションへ渡さない | 内部（予告なく変えてよい） |
| `VSCODE_GIT_ASKPASS_MAIN` | user | path | — | VS Code の git 認証の部品。中継が起動するセッションへ渡さない | 内部（予告なく変えてよい） |
| `VSCODE_GIT_ASKPASS_NODE` | user | path | — | VS Code の git 認証の部品。中継が起動するセッションへ渡さない | 内部（予告なく変えてよい） |
| `VSCODE_GIT_IPC_HANDLE` | user | path | — | VS Code の git 認証の通り道。中継が起動するセッションへ渡さない | 内部（予告なく変えてよい） |
| `XDG_BIN_HOME` | user | path | — | PATH のエントリポイント（ndf-relay）を置く保存先。無ければ ~/.local/bin | 内部（予告なく変えてよい） |
| `XDG_CACHE_HOME` | user | path | — | キャッシュの置き先。cross-review のラウンドテストのコマンドへそのまま渡す。無ければ渡さない | 内部（予告なく変えてよい） |
| `XDG_CONFIG_HOME` | user | path | — | XDG の設定の保存先。無ければ ~/.config。GitHub CLI などの子のコマンドが設定を読む場所を決める | 内部（予告なく変えてよい） |
| `XDG_DATA_HOME` | user | path | — | データの置き先。cross-review のラウンドテストのコマンドへそのまま渡す。無ければ渡さない | 内部（予告なく変えてよい） |
| `XDG_STATE_HOME` | user | path | — | XDG の状態の保存先。無ければ ~/.local/state | 内部（予告なく変えてよい） |
| `ZDOTDIR` | user | path | — | zsh の設定の保存先。ndf self が rc の 1 行を足す .zshrc の場所。無ければ ~ | 内部（予告なく変えてよい） |
