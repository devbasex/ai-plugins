# 用語集: NDF のラッパー（`ndf-relay`）

この文書は `docs/glossary/glossary.json` から作る。手で直さない。索引は `docs/glossary.md` にある。

ラッパーがセッションを切り替え、シェルの設定へ組み込まれるときの語

| 語 | 識別子 | 意味 | 廃止した語 | 廃止した識別子 | SSOT |
| --- | --- | --- | --- | --- | --- |
| セッション | `session` | ラッパーが起動する claude の 1 回の起動（1 つの会話）。番号を付けて「セッション 4」と呼ぶ | — | — | `plugins/ndf/skills/development-workflow/references/glossary.md` |
| シグナルファイル | — | 中継のラッパーが動きを決めるために読むファイル（次のセグメントへ切り替える `next.json`・次のセッションを起動させない `stop`・バックグラウンドの作業の記録など） | 合図 | — | `plugins/ndf/skills/development-workflow/references/glossary.md` |
| バックグラウンドの作業 | — | Claude Code が会話の外で動かし、終わると会話へ知らせるもの（バックグラウンドの Agent・`run_in_background` の Bash・Monitor など）。Stop の hook の入力の `background_tasks` に載る。作業と監視に分かれる | — | — | `plugins/ndf/skills/development-workflow/references/relay-background.md` |
| 監視 | — | バックグラウンドの作業のうち、待つだけで止めてよいもの。実行するコマンドが `ndf lanes wait`・`ndf plan wait`・`ndf ci watch` だけの、Monitor とバックグラウンドの Bash | — | — | `plugins/ndf/skills/development-workflow/references/relay-background.md` |
| 作業 | — | バックグラウンドの作業のうち、監視でないもの。止めると成果が失われる。監視だと確かめられないものも作業とする | — | — | `plugins/ndf/skills/development-workflow/references/relay-background.md` |
| バックグラウンドの作業の記録 | — | 中継のラッパーが起動した claude（子）ごとに、残っている作業と監視の件数を書くシグナルファイル（`busy-<起動の ID>.json`。起動の ID はラッパーが起動のたびに振る）。子の会話の hook（SessionStart・PreToolUse・Stop）が書き、ラッパーが読む | — | — | `plugins/ndf/skills/development-workflow/references/relay-background.md` |
| アナウンス | — | ndf-next のブロックの直前にそのまま置く 1 文 | 告知 | — | `plugins/ndf/skills/development-workflow/references/glossary.md` |
| アイドル | — | シグナルファイル・会話の記録・利用者の入力が動かない秒数。この秒数がたつまでラッパーは `/exit` を入力しない | 静止 | — | `plugins/ndf/skills/development-workflow/references/glossary.md` |
| パススルー | — | ラッパーを挟まず、本物の claude をそのまま起動すること | 素通し | — | `plugins/ndf/skills/development-workflow/references/glossary.md` |
| 管理ブロック | — | シェルの設定の # >>> ndf relay >>> から # <<< ndf relay <<< までの行 | — | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-relay-install-and-restart.md` |
| 自動追加ブロック | — | 10.17.4〜10.17.6 の SessionStart hook が足した管理ブロック。状態ディレクトリの rc-added に載り、rc-user に載らない | 自動の囲み | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-relay-install-and-restart.md` |
| コピー | — | 元のファイルをそのまま別の場所へ置いたもの。ラッパーの relay.py（バージョンは横の relay.version。新しいバージョンを古いバージョンで置き直さない）・マイルストーンの説明から作る mvv.md・承認資料の issues/approval-*.md | — | — | `plugins/ndf/skills/development-workflow/references/glossary.md` |
| 状態ディレクトリ | `state_dir` | ${XDG_STATE_HOME:-~/.local/state}/ndf/relay/。記録（rc-added など）と作業ディレクトリを持つ | 状態の親 | — | `plugins/ndf/skills/development-workflow/references/relay.md` |
| 質問シグナルファイル | — | 作業ディレクトリの question。質問が表示されているあいだ在る | 質問のシグナルファイル | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-relay-install-and-restart.md` |
| 入力注入 | — | ラッパーが子の擬似端末へ /exit 以外の入力を書くこと | 送り込み | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-relay-install-and-restart.md` |
| 起動オプション | — | 最初のセッションの claude の引数のうち、セッションごとに変わらないもの（--dangerously-skip-permissions など） | 起動の方針の引数 | — | `plugins/ndf/skills/development-workflow/references/relay.md` |
| ラッパー | `relay` | 利用者の claude を包んで常駐し、ndf-next のブロックを拾って /exit・プラグインの更新・次のセッションの起動を行う（Claude Code だけ） | — | — | `plugins/ndf/skills/development-workflow/references/glossary.md` |
| 停止シグナルファイル | — | ラッパーに次のセッションを起動させないために置く空のファイル（stop） | 停止のシグナルファイル | — | `plugins/ndf/skills/development-workflow/references/relay.md` |
| 再起動ループ | — | 起動から短い時間（既定 120 秒）で次のセグメントへ移ったセグメントが 3 つ続き、進まずに起動だけが重なる状態。ラッパーは次のセグメントを起動しない。続きの中で初めて使う起動先へアカウントを替えたセグメントは数えない | — | — | `docs/ndf/detail/relay.md` |
| 再開コマンド | — | 新しい会話の最初に入力すれば、その工程から再開できるコマンド。ndf-next のブロックの中身 | 再開用のコマンド、引継ぎの 1 行 | — | `plugins/ndf/skills/restart/SKILL.md` |
| 引継ぎ文書 | `handoff` | 会話を切って新しいセッションで続けるための文書。メインディレクトリの .ndf/handoff/<名>.md に置く。1 本が 1 つの引継ぎの対象を受け持つ。通常の作業ブランチには引継ぎ文書をコミットしない。計画の登録を有効にしたリポジトリでは、並列開発計画とそのレーンのスプリントの引継ぎ文書の本文と履歴を、計画の登録専用の git ref（refs/ndf/plans/<計画名>）に送ることがある。送るかどうかの承認の条件は 設計 issues/issue-5391-design-behavior.md の「公開する値の扱い（I9）」と「公開の範囲の確認（I3）」に従う。本文と履歴に残った秘密・メールアドレス・絶対パスなどを伏せる規則は 設計 issues/issue-5391-design-detail.md の「公開の検査」に従う | — | — | `plugins/ndf/skills/development-workflow/references/glossary.md` |
| 引継ぎの対象 | — | 引継ぎ文書 1 本が受け持つ仕事のまとまり（並列開発計画・開発ループ・スプリント・マイルストーン・Issue のどれか）。名の頭（parallel- / loop- / sprint- / milestone- / issue-）になる | — | — | `plugins/ndf/skills/development-workflow/references/handoff.md` |
| 引継ぎの履歴 | — | 引継ぎ文書の本体から終わった項目を移す文書。本体と同じ場所の <名>-history.md | — | — | `plugins/ndf/skills/development-workflow/references/handoff.md` |
| ndf-next | — | 次のセッションの最初の入力を置く、情報文字列が ndf-next のコードブロック。最後の応答に 1 つだけ置く | — | — | `plugins/ndf/skills/development-workflow/references/glossary.md` |
| 起動し直し | — | 同じ作業を続けるために claude を起動すること。経路は同じ会話の --resume と新しい会話の 2 つ。どちらの経路を選ぶかは、基準の SSOT（plugins/ndf/skills/development-workflow/references/context-window.md の「起動し直しの経路」）に従う | — | — | `docs/ndf/detail/queue.md` |
| ndf-resume | — | 同じ会話の起動し直しをラッパーへ頼む、情報文字列が ndf-resume のコードブロック。中身が開き直した会話の最初の入力になる | — | — | `https://github.com/devbasex/ai-plugins/blob/05f5c5dca31075db087fada044c01392b656687c/issues/issue-5339-design.md` |
| 引継ぎ文書の登録 | — | 会話の ID と、その会話が ndf records handoff check を通した引継ぎ文書のパスの対応。--resume に失敗したときの戻り先を決める | — | — | `https://github.com/devbasex/ai-plugins/blob/05f5c5dca31075db087fada044c01392b656687c/issues/issue-5339-design.md` |
| ランチャー | `launcher` | uv tool install で入れる ndf のコマンド（パッケージ ndf-cli）。起動のたびに導入済みのプラグインを探し、その bin/ndf を呼ぶだけで、何も書かない | — | — | `docs/ndf/detail/install.md` |
| 登録済みアカウント | — | 利用者が登録のコマンドで認証情報を預けた claude のアカウント。アカウントの切り替えの候補になる | — | — | `docs/ndf/detail/relay.md` |
| アカウントの切り替え | — | ラッパーが子の claude を、別の登録済みアカウントか従量の接続の認証で起動し直すこと（見回りの閾値・利用上限・認証の失敗の後）。同じ会話の --resume で行い、動いているプロセスの認証は替えない。ndf plan の worker（claude -p）は、利用上限に当たったときだけ替え先のアカウントで実行し直す | — | — | `docs/ndf/detail/relay.md` |
| 使用率 | — | 登録済みアカウントの 5 時間と 7 日の利用上限に対する使用の割合（%）。ラッパーが使用率の API（GET /api/oauth/usage）で、動いていないアカウントを含むすべての登録済みアカウントから取り、最後に成功した取得の値だけで判断する。リセットの時刻を過ぎていない窓ごとに判断に使う（一覧はその大きいほうを出す） | — | — | `docs/ndf/detail/queue.md` |
| 使用率の記録 | — | 使用率の API の最後に成功した取得の値を持つファイル（<アカウントの登録簿>/.usage-fetch/<名前>/<登録の世代>.json）。成功した取得が窓を丸ごと置き換える。ラッパーの見回りはこれを読み、一覧と最初のセグメントの選択は打った時刻以後に書かれた値だけを使う | — | — | `docs/ndf/detail/queue.md` |
| 支出上限 | — | 追加利用の支出の上限（individual spend limit）。extra_usage.spend_limit_reached が真なら達したとする。spend.percent ≥ 100・spend.severity = critical は表示の補足だけに使う（#2036） | — | — | `plugins/ndf/skills/development-workflow/references/relay-accounts.md` |
| 従量の接続 | — | 利用上限の無い、使った分だけ費用が掛かる claude の接続（Bedrock か Anthropic API の API キー）。中身は利用者が定義し、登録済みアカウントがすべて上限か認証できないときに使う。付与のある登録済み API キーだけは、ndf run がアカウントと同じ並びで先に使う | — | — | `docs/ndf/detail/queue.md` |
| アカウントの保存先 | — | 登録済みアカウントごとの設定ディレクトリを並べた <共有の設定ディレクトリ>/ndf/accounts/。NDF の側で書くのは lib/claude_accounts.py とその部品だけで、認証ファイルと .claude.json は claude 自身も書く | — | — | `plugins/ndf/skills/development-workflow/references/relay-accounts.md` |
| 従量の接続の設定 | — | 従量の接続で起動する子へ足す変数の並び（KEY=VALUE を空白区切り）。環境変数 NDF_SUPERVISE_CLAUDE_FALLBACK か、relay の保存先に保存した設定が持ち、環境変数があればそちらだけが効く。ラッパーと supervise.py が同じものを読む | — | — | `plugins/ndf/skills/development-workflow/references/relay-accounts.md` |
| 登録の途中の状態 | — | OAuth の account add を 2 回の呼び出しに分けたとき、1 回目（認可の URL を出す）と 2 回目（認可コードで登録を終える）の間に relay の保存先へ残す状態。期限を過ぎたら捨てる | — | — | `plugins/ndf/skills/development-workflow/references/relay-accounts.md` |
| 待機中のログイン | — | OAuth の account add の 1 回目で起動し、認可コードを受け取るまで生かしておく claude auth login のプロセス。登録の途中の状態が持ち、標準入力の FIFO でコードを受ける | — | — | `plugins/ndf/skills/development-workflow/references/relay-accounts.md` |
| スロットの大きさ | — | 1 つのスロット（5 時間のクォータ・週のクォータ・モデル別の週のクォータ）が 0% から 100% になるまでに使える量（USD 換算）。支出上限とは別の量 | — | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-relay-account-config-dir.md` |
| スロットの大きさの設定 | — | 利用者が登録済みアカウントごとに書くスロットの大きさ（account.json の capacity）。対応表の値より先に効く | — | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-relay-account-config-dir.md` |
| モデル別の週のクォータ | — | 使用量の応答の limits[] のうち kind が weekly_scoped のもの。特定のモデル（例: Fable）だけの週の上限 | — | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-relay-metered-and-api-keys.md` |
| claude.ai のコネクタ | — | 利用者が claude.ai で接続した MCP サーバー（Slack・Notion・Google Drive など）。Claude Code は起動時に claude.ai から一覧を取り、claude mcp list に claude.ai <名前> として並べる | — | — | `plugins/ndf/skills/development-workflow/references/relay-accounts.md` |
| アカウントの設定ディレクトリ | `account_dir` | 登録済みアカウントごとのディレクトリ（アカウントの保存先の <名前>/）。登録の記録を実体で持ち（Linux ではアカウントの資格情報の認証ファイルも持つ）、そのアカウントで起動する claude の CLAUDE_CONFIG_DIR になる | — | — | `docs/ndf/detail/run.md` |
| アカウントの資格情報 | — | 登録済みアカウントの OAuth のトークン（claudeAiOauth）。Linux ではアカウントの設定ディレクトリの認証ファイル（.credentials.json）、macOS では設定ディレクトリの文字列から名前が決まる Keychain の項目に置く | — | — | `plugins/ndf/skills/development-workflow/references/relay-accounts.md` |
| 共有の設定ディレクトリ | — | ラッパーを通さずに起動した claude が使う設定ディレクトリ（${CLAUDE_CONFIG_DIR:-~/.claude}）。会話の記録・プラグイン・設定の正を持ち、登録済みアカウントの claude の中ではアカウントの設定ディレクトリの symlink の参照先になる | — | — | `docs/ndf/detail/run.md` |
| アカウント固有の項目 | — | アカウントの設定ディレクトリに実体で持ち、共有の設定ディレクトリへの symlink にしない項目（認証ファイル・.claude.json・更新の排他・NDF の記録など） | — | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-relay-account-config-dir.md` |
| 同期のバックアップ | — | 前の同期で両側へ書いた共有する設定の部分の写しと、その時点のアカウント側の userID（アカウントの設定ディレクトリの .ndf-shared-base.json） | — | — | `plugins/ndf/skills/development-workflow/references/relay-accounts.md` |
| 更新の排他 | — | Claude Code がトークンを更新するときに設定ディレクトリの中に作る排他（.oauth_refresh.lock のディレクトリ） | — | — | `docs/ndf/detail/relay.md` |
| 条件の Skill | — | `/goal` の条件の先頭の語が `/<プラグイン>:<Skill>` の形で名指しする Skill（例: `/ndf:development-workflow`） | — | — | `plugins/ndf/skills/development-workflow/references/relay.md` |
| 承認待ちの文 | — | `AskUserQuestion` を呼ばずに、応答の本文で利用者の承認・判断を待つと書いた文。判定は `lib/wait_notice.py` の `classify_reply_wait` で、回答待ちか承認待ちに当たる文を指す。待ち通知の `classify_text` より狭く、操作の案内（再起動・インストールなど）は待ちに数えない | — | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-relay-goal-skill-and-prose-wait.md` |
| 承認待ちの変更要求 | — | ラッパーの直接の子の応答が承認待ちの文で終わったとき、Stop hook が Stop を 1 度止め、`AskUserQuestion` で出し直すよう伝えること | — | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-relay-goal-skill-and-prose-wait.md` |
| 既定のログイン | — | 共有の設定ディレクトリ（${CLAUDE_CONFIG_DIR:-~/.claude}。親から引き継いだ CLAUDE_CONFIG_DIR の指定を含む）のログイン。登録済みアカウントでも従量の接続でもなく、relay のセグメントのアカウントが None のときに子が親から引き継いで使う | — | — | `docs/ndf/detail/run.md` |
| 再登録が必要 | `needs_relogin` | 登録の記録の needs_relogin が真の登録済みアカウントの状態。アカウントの切り替えの候補から外れ、ndf relay account add で登録し直すまで戻らない | 再登録が要る | — | `docs/ndf/detail/run.md` |
| リレーハブ | `relay_hub` | 同じマシンで最初に起動したラッパーが兼ねるプロセス。名前つきのラッパーの登録・起動・同時に動かす数の判定・一覧だけを持ち、判断を持たず、各ラッパーの状態機械には触れない | 統括役 | — | `plugins/ndf/skills/development-workflow/references/relay.md` |
| プラグインの更新 | `plugin_update` | ラッパーが claude を起動する前（回答の受け渡しを除く）に、マーケットプレイスと NDF を claude plugin のコマンドで最新のバージョンへ上げること。失敗しても今のバージョンで起動する | — | — | `docs/ndf/detail/relay.md` |
| 名前つきのラッパー | `named_relay` | リレーハブに名前で登録され、tmux の 1 つの window で動く relay.py run の 1 本。カットポイントでセグメントを切り替えても同じ名前で続く | — | — | `plugins/ndf/skills/development-workflow/references/relay.md` |
| 人の起動 | `human_launch` | 端末で利用者が打った claude が、リレーハブへ by: terminal で頼んだ起動（端末の 2 本目）。上限で断らず、上限の数にも入れない | — | — | `plugins/ndf/skills/development-workflow/references/relay.md` |
| AI の起動 | `ai_launch` | リクエストの by が spawn・restart・block:<作業ディレクトリ> の起動。リレーハブが上限で判定する | — | — | `docs/ndf/detail/run.md` |
| 端末の結び付け | `attach` | 利用者の端末を、名前つきのラッパーの tmux の window へ attach すること。端末を閉じても window の中のラッパーは動き続ける | — | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-relay-multi-session-supervisor.md` |
| 登録簿 | `relay_registry` | リレーハブだけが書く、名前つきのラッパーの名前と cwd（親エージェントのリポジトリ）・最初の引数・tmux のセッションの表（registry.json。作業ディレクトリのパスは持たない） | — | — | `docs/ndf/detail/run.md` |
| 起動のリクエスト | `spawn_request` | 頼む側がリレーハブの受付箱へ置く 1 件のファイル。起動・やり直しの種類と名前・作業ディレクトリ・引数を持つ | — | — | `plugins/ndf/skills/development-workflow/references/relay.md` |
| 起動のブロック | `spawn_block` | conductor の応答に置く、情報文字列が ndf-spawn <名前> の囲み。中身が最初の入力になる | — | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-relay-multi-session-supervisor.md` |
| 共有の環境 | — | NDF のスクリプトとラッパーが使う Python の環境。保存先は ~/.cache/ndf/venv/<バージョン>（NDF_DEPS_VENV で変えられる）。プラグインのバージョンごとに 1 つで、同じバージョンのスクリプトとラッパーが共に使う | — | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-shared-venv-and-relay-ls-failure.md` |
| tmux の専用サーバー | — | 中継のレーンを動かす tmux サーバー（tmux -L ndf-relay）。利用者の既定の tmux サーバーとは別である | — | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-relay-lane-parent-session-env.md` |
| 親のセッションの環境 | — | 動いている claude のセッションとそのラッパーに固有の環境変数。別のプロセスへ継がれると、そのプロセスを親のセッションの中にいると誤らせる | — | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-relay-lane-parent-session-env.md` |
| アカウントの選定 | — | ラッパーがセグメントを起動するときに、指定・残量・上限から使うアカウントを決める手順 | — | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-relay-lane-parent-session-env.md` |
| サブスクリプション | — | 利用者が Anthropic と結ぶ Claude のコントラクト（Max・Ultra・Team）。利用上限（5 時間・週）と月の API クレジットを持つ。supervise.py の「プラン」とは別の物 | — | — | `docs/ndf/detail/external-services.md` |
| API クレジット | — | サブスクリプションにリンクした Console 組織へ毎月付く API の残高。利用上限と別枠で、未使用分は請求の周期の終わりで消える | — | — | `plugins/ndf/skills/development-workflow/references/relay-accounts.md` |
| 登録済み API キー | — | 利用者が預けた Anthropic の API キー。名前と、結び付いた登録済みアカウントを持つ。11 系は、API キーの使い方の設定が「使わない」でなければ、上限か認証の失敗の後の復帰先として子の起動に使い、付与があれば ndf run の並びにも入れる | — | — | `docs/ndf/detail/ai-launch.md` |
| 残高切れ | — | API キーの要求が "credit balance is too low" で失敗した状態。そのキーはその 1 回の起動の中でだけ候補から外れる | — | — | `docs/ndf/detail/run.md` |
| API キーの使い方の設定 | — | 登録済み API キーを使うかを決める 1 つの設定。値は「使わない」「常に使う」「上限に近いとき使う」で、既定は「使わない」。11 系は「使わない」でなければ上限か認証の失敗の後の復帰先にキーを使う（10 系はこの値で worker の起動を選んだ） | — | — | `docs/ndf/detail/run.md` |
| API キーの登録簿 | — | 登録済み API キーと API キーの使い方の設定を持つ、アカウントの保存先の 1 つのファイル（0600） | — | — | `docs/ndf/detail/run.md` |
| 起動先の決定 | — | 1 回の起動について、どのアカウントか、どの API キーか、待つかを決めた結果。当たった規則の名前と根拠の値を持つ | — | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-relay-metered-and-api-keys.md` |
| 週の使用率 | — | 週のクォータとモデル別の週のクォータの使用率のうち最も大きい値 | — | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-relay-metered-and-api-keys.md` |
| 月の額 | — | API キーごとに定義する、月に付与されるクレジットの額（ドル） | — | — | `plugins/ndf/skills/development-workflow/references/relay-accounts.md` |
| 週の利用枠 | — | API キーごとの、直近 7 日に使ってよい額。月の額 × 7 ÷ 30 | — | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-relay-metered-and-api-keys.md` |
| 使用の割合 | — | API キーの直近 7 日の使用額 ÷ その API キーの週の利用枠 | — | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-relay-metered-and-api-keys.md` |
| 区切り | — | relay がもともと起動し直す時点（フェーズの境・文脈の量による切り替え）。戻るためだけに作らない | — | — | `docs/ndf/methodology.md` |
| 子の起動の失敗 | `launch_failure` | ラッパーが子の claude を起動できなかったこと。作業ディレクトリが無いか、擬似端末の起動が OSError を出した。ラッパーは実行し直さずに precondition で終わる | — | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-relay-launch-failure.md` |
| 回答待ちの質問 | `pending_question` | hook が書いた質問のファイル（question.json）のうち、まだ hook かラッパーが消していないもの。ラッパーはこの間、子を止めず、子の端末へ書かない | — | — | `plugins/ndf/skills/development-workflow/references/relay.md` |
| 質問の ID | `question_id` | 1 つの質問を見分ける値。質問のファイル（question.json）の tool_use_id、無ければ質問を書いた時刻 at。ラッパーは転送した質問の ID を覚え、同じ質問を 2 度転送しない | 質問の印 | — | `docs/ndf/detail/ask.md` |
| 起動の前の用意 | — | 登録済みアカウントで子を起動する前に、そのアカウントが使えるかを確かめ、アカウントの設定ディレクトリの symlink を張り、共有する設定の部分を同期すること | — | — | `plugins/ndf/skills/development-workflow/references/relay-accounts.md` |
| 外した間 | — | 認証の失敗を見たアカウントを替え先と指定の候補から外す 1 時間。状態の保存先の relay/accounts/held.json が終わりの時刻を持つ | — | — | `docs/ndf/detail/run.md` |
| 選ぶ順の組 | — | 上限でない登録済みアカウントを使用率で分けた 4 つの組。余裕の組（5 時間が閾値 A より下で 7 日が閾値 B より下）・使用率の分からないもの・B 越えの組（7 日が B 以上 C より下）・使い切りの組（5 時間が A 以上か 7 日が C 以上）の順に選ぶ。同じ組では 7 日の窓のリセットの早いものが先 | — | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-relay-account-switching.md` |
| 起動の見込みの量 | — | 起動 1 つが 5 時間と 7 日の窓それぞれで使う見込みの使用率（百分率の点）。ndf run の 1 回の呼び出し（call）は小さく、直接対話の会話 1 本（talk）は大きい。値は contracts/limits/relay.launch-need.json の 1 か所に置く | — | — | `plugins/ndf/skills/development-workflow/references/relay-accounts.md` |
| 入りきる | — | 起動の見込みの量と、同時に動いている起動（使用の届けで数える）の見込みの合計を、5 時間と 7 日のそれぞれの使用率に足して 100% を超えないこと。入りきるアカウントを先に、その中は 7 日の窓のリセットの早い順に選ぶ | — | — | `plugins/ndf/skills/development-workflow/references/relay-accounts.md` |
| 切り替えの余裕 | — | 今のアカウントが最良の候補と同じ選ぶ順の組にあれば替えない、という切り替えを抑える条件 | — | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-relay-account-switching.md` |
| 止めてよい時点 | — | ラッパーがセグメントの途中で子を止めてアカウントを替えてよい時点。子の出力が静かな時間止まり、回答待ちの質問が無く、会話の記録の最後が終わった応答（結果を待つ Tool の呼び出しが無い）で、その応答がラッパーの最後の入力より後の時点 | — | — | `docs/ndf/detail/relay.md` |
| 最後の砦 | — | 上限で停まった子を、上限でない登録済みアカウント・従量の接続（保存した設定・API キー）・最も早く上限が解けるアカウントの順に、人の入力無しで同じ会話へ戻すラッパーの振る舞い | — | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-relay-account-switching.md` |
| キャッシュの寿命 | — | プロンプトのキャッシュが、書くか読む要求の始まりから保たれる時間。Claude Code のメインの会話は 1 時間、サブエージェントは主に 5 分（実測。#4068） | — | — | `plugins/ndf/skills/development-workflow/references/relay.md` |
| キャッシュの起床 | — | 寿命の内に裏の作業を待つ子を起床させて短く応答させ、文脈を読み出しの値段で読ませてキャッシュの寿命を延ばすこと（#4068） | — | — | `plugins/ndf/skills/development-workflow/references/relay.md` |
| 起床の hook | `rewake` | 中継の子の Stop でバックグラウンドに起動し（asyncRewake）、起床の時点に確かめ直して、起床させるなら終了コード 2 で終わる NDF の hook。確かめた Claude Code のバージョンの子にだけラッパーが登録を渡す（#4068） | — | — | `plugins/ndf/skills/development-workflow/references/relay.md` |
| 起床の記録 | `cache_log` | 起床の hook が中継の保存先の cache-log.jsonl に書く、待ちの始まりと終わり・起床・その結果・やめた理由の行の記録。ndf relay cache report が集計する（#4068） | — | — | `plugins/ndf/skills/development-workflow/references/relay.md` |
| 起床の間隔 | — | 最後の応答の時刻から起床までの秒。寿命から余白（cache.wake の seconds）を引いた値（#4068） | — | — | `plugins/ndf/skills/development-workflow/references/relay.md` |
| 起床の回数の上限 | `n_max` | 起床の費用の合計が、書き直し 1 回の追加の費用 (w − r) × S を上回らない最大の回数（#4068） | — | — | `plugins/ndf/skills/development-workflow/references/relay.md` |
| 書き直し | — | キャッシュが切れた後の応答で、文脈の全体をキャッシュへ書き込むこと（キャッシュの再書き込み。入力の 1.25 倍か 2 倍の値段。#4068） | — | — | `plugins/ndf/skills/development-workflow/references/relay.md` |
| 起床の hook の世代 | `generation` | 起床させてよい hook を 1 つに決める値（応答の記録の時刻か入力・起床の時刻、書き込み元の ID、取った応答の message.id の 3 つの組）。会話ごとの起床の状態に置き、新しい時刻でだけ書き換わる（#4068） | — | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-relay-cache-rewake.md` |
| 待ち（起床の記録の） | `wait_id` | 待つ子の Stop で始まり、通常の入力（利用者の入力・裏の作業の知らせ）で始まったと確かめた応答の Stop で終わる 1 回の待ち。長さは待ちを終えた入力の時刻までで数え、wait_id で見分ける（#4068） | — | — | `docs/ndf/detail/queue.md` |
| 取り合い | `contested` | 2 つの起床の hook が同じ応答（同じ message.id）を自分の Stop の応答として取りに来た状態。世代の書き込み元を contested に替え、どちらの hook も起床させない（#4068） | — | — | `docs/ndf/detail/queue.md` |
| 寿命別の書き込み | `cache_creation` | 応答の記録が持つ、1 時間のキャッシュへの書き込みと 5 分のキャッシュへの書き込みの token（usage.cache_creation の 2 つの項目）。寿命を決め、起床の書き込みの費用を寿命ごとの倍率で数えるのに使う（#4199） | — | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-relay-cache-rewake.md` |
| シェルの設定のディレクトリ | — | 対話シェルが起動のたびに直下の *.sh を読み、作り直しても残るディレクトリ。環境変数 DEVBASE_SHELLRC_DIR が指す。NDF はその下へランチャーを入れ、PATH を足す ndf.sh を置く | — | — | `plugins/ndf/skills/install-wrapper/SKILL.md` |
| 古いエントリポイント | — | NDF 11.2 までの relay.py・relay.root・relay.version・ndf-relay と、それを呼ぶ 10.x の claude 関数のシェルの設定。ndf self install・uninstall が片付ける | — | — | `plugins/ndf/skills/install-wrapper/SKILL.md` |
| 打った時点の使用率 | — | コマンドを打った時刻以後に使用率の API から取れた値。自分の取得でも、ほかのプロセスが同じ時間に取った結果でもよい。一覧と最初のセグメントの選択はこれだけを使う | — | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-relay-fresh-usage.md` |
| 改名 | — | 登録済みアカウントの名前を、ログインし直さずに別の名前へ変えること（ndf relay account rename <旧> <新>）。設定ディレクトリと、名前に結び付く記録をまとめて移す | — | — | `docs/ndf/detail/release.md` |
| API キーの付与 | `grants` | 登録済み API キーの組織に配られた、有効期限のあるクレジット。額・付与の日時・有効期限を API キーの登録簿に持つ。ndf run は、有効期限を 7 日の窓のリセットの代わりに置いてアカウントと同じ並びに入れ、見込みの費用が残りに入る間だけ使う | — | — | `plugins/ndf/src/ndf/domains/relay/account_budget.py` |
| 管理用のプロファイル | `ndf-admin-<組織>` | 組織の API キーの消費を読むための、ant CLI の org:admin のサインイン。名前は ndf-admin-<組織> で、同じ組織のキーが使い回す。ant を使えなければ Admin API キーを代わりに登録する | — | — | `plugins/ndf/src/ndf/domains/relay/account_admin.py` |
| ログインの期限 | `login_expires_at` | 登録済みアカウントのログインそのものが切れる時刻（資格情報の refreshTokenExpiresAt）。過ぎるとアクセストークンを更新できず、再登録が必要になる。約 8 時間で切れるアクセストークンの期限とは別のもの | — | — | `plugins/ndf/skills/development-workflow/references/relay-login-expiry.md` |
| 上限とみなす値 | `relay.account-full` | 登録済みアカウントを上限として扱う使用率（百分率）。設定の relay.account-full の 1 か所だけが持ち、既定は 98%。5 時間と 7 日のどちらかの過ぎていない窓がこの値以上なら、NDF のどの仕掛けもそのアカウントで claude を起動しない（名指ししても同じ）。例外は、動いている会話に引継ぎを書かせる 1 回の応答だけである | — | — | `plugins/ndf/skills/development-workflow/references/relay-accounts.md` |
| 共有文書 | `shared_docs` | nd-factory の会話のコンテナに置かれる nd-doc コマンドで AI が出し、URL で利用者へ渡して直し続ける文書。中継が会話を切り替えるとき、nd-doc のある環境では引継ぎ文書の「共有文書」のセクションに文書ごとの URL とまだ直す所を残し、次の会話が URL を貼り直してもらわずに続ける。artifact とは別で、NDF は artifact に関与しない | — | — | `plugins/ndf/skills/development-workflow/references/handoff.md` |
| 引継ぎ文書の頭書き | `handoff` | 引継ぎ文書の先頭に `---` で囲んで書く YAML。会話の目的（purpose）・中継の wrapper（wrapper）・最後に書いた時刻（written_at）・状態（status。active か done）・関係する Issue（issues）を持つ。ndf records handoff check が欠けを指摘し、ndf records handoff list がこれを読んで生きている引継ぎ文書を並べる | — | — | `plugins/ndf/skills/development-workflow/references/handoff.md` |
