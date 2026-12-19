---
covers:
  - "plugins/ndf/src/ndf/domains/gws/**"
  - "plugins/ndf/src/ndf/domains/tickets/**"
  - "plugins/ndf/src/ndf/core/tracker.py"
  - "plugins/ndf/src/ndf/core/issue_body.py"
  - "plugins/ndf/tests/core/test_issue_body*.py"
  - "plugins/ndf/src/ndf/adapters/__init__.py"
  - "plugins/ndf/src/ndf/adapters/git.py"
  - "plugins/ndf/src/ndf/adapters/git_*.py"
  - "plugins/ndf/src/ndf/adapters/github*.py"
  - "plugins/ndf/src/ndf/adapters/http.py"
  - "plugins/ndf/src/ndf/adapters/keychain.py"
  - "plugins/ndf/src/ndf/adapters/markdown.py"
  - "plugins/ndf/src/ndf/adapters/merge_queue.py"
  - "plugins/ndf/src/ndf/adapters/notify.py"
  - "plugins/ndf/src/ndf/adapters/paths.py"
  - "plugins/ndf/src/ndf/adapters/publish.py"
  - "plugins/ndf/src/ndf/adapters/redmine.py"
  - "plugins/ndf/src/ndf/adapters/secret_lines.py"
  - "plugins/ndf/src/ndf/adapters/write_gate.py"
  - "plugins/ndf/skills/docker-container-access/**"
  - "plugins/ndf/skills/chrome-cdp/**"
  - "plugins/ndf/tests/adapters/test_git_fetch_race.py"
  - "plugins/ndf/tests/adapters/test_markdown.py"
  - "plugins/ndf/tests/adapters/test_notify*.py"
  - "plugins/ndf/tests/adapters/test_github*.py"
  - "plugins/ndf/tests/adapters/test_redmine*.py"
  - "plugins/ndf/tests/core/test_tracker*.py"
  - "plugins/ndf/tests/domains/gws/**"
  - "plugins/ndf/tests/domains/tickets/**"
  - "plugins/ndf/tests/support/fake_redmine.py"
  - "plugins/ndf/tests/support/redmine_cli_fake.py"
  - "plugins/ndf/tests/support/tickets_world.py"
  - "plugins/ndf/tests/adapters/test_git.py"
  - "plugins/ndf/tests/adapters/test_git_remote_source.py"
---

# 外部サービスとの接続 詳細設計書

NDF が Git・GitHub・Redmine・Google Workspace・Slack とどうつながるかを書く。要求は [要求定義書の 6](../requirements.md#6-外部サービスとの接続中)、層の向きは [設計書](../design.md#層の向き) にある。

## 何をするか

**ほかの機能は、外のコマンドとサービスをこの機能の部品を通してだけ使う。** `ndf run` もリリースも、git の出力の形や GitHub の API の形を知らない。外の形が変わったときに直す所を、ここに閉じ込める。

認証は利用者のものをそのまま使う。GitHub は環境変数 `GH_TOKEN`・`GITHUB_TOKEN` か `gh auth token`、Redmine は redmine-cli（`redmine`）の資格情報（`redmine auth login` か、環境変数 `REDMINE_SERVER`・`REDMINE_API_KEY`）、Google Workspace は gws の認証、Slack は `SLACK_BOT_TOKEN` である。NDF は認証の値を保存しない。Redmine の API キーは読みもしない。

Slack の宛て先とメンションは、環境変数（`SLACK_CHANNEL_ID`・`SLACK_USER_MENTION`）と `.env` にあればその値、無ければ設定の `notify.*`（ユーザー・所有PC などのスコープ）を使う。マシンごとに `.env` を置かなくても同じ宛て先へ届くようにするためである。トークンは秘密の値なので設定に置かず、環境変数だけから読む（[設定のスコープ](settings.md#設定のスコープ)）。

## モジュールの構成

| まとまり | モジュール | 責務 |
| --- | --- | --- |
| Git | `adapters/git.py`・`git_*.py` | git を起動するのは `Git` だけ。出力の読み取り（`git_parse`）、利用者の設定を読まない一時の作業場所（`git_isolated`）、メインディレクトリの割り出し（`git_layout`）、リモートの取得（`git_remote`）を分ける |
| GitHub | `adapters/github.py` と `github_*.py` | githubkit の上で REST と GraphQL を呼ぶ。マージの方式と保護の判定（`github_merge`・`github_rules`）、merge queue（`github_queue`・`merge_queue`）、上限の見分け（`github_limits`）、Actions の実行の読み取りと落ちたジョブの再実行（`github_actions`。コミットごとの実行の起動のイベントと、ブランチの終わった実行を読む）を分ける |
| 書き込みの順番 | `adapters/write_gate.py` | 同じマシンの GitHub への書き込みに順番を取らせる |
| 本文の公開 | `adapters/publish.py`・`secret_lines.py` | Issue・PR・コメントへ書く本文から、秘密と私的な情報を落とす |
| HTTP と通知 | `adapters/http.py`・`notify.py` | HTTP は httpx だけが行う。Slack への送信と送信待ちの送り出し |
| Redmine | `adapters/redmine.py`・`core/tracker.py`・`domains/tickets/` | 管理先の判定、redmine-cli（`redmine api`）を子のプロセスで呼ぶ REST の読み書き、`ndf tickets` とチケットのコピー |
| Issue の本文 | `core/issue_body.py` | 本文のうち NDF のセクションだけを、番号ごとのロックの中で差し替える |
| Google Workspace | `domains/gws/`・`skills/document-systems/references/google-workspace.md` | gws の有無とログインの状態の確かめ、Slides のサムネイルの保存 |
| macOS の Keychain | `adapters/keychain.py` | Claude Code と同じ項目を `security` で読み書きする |
| 文書とパスの読み取り | `adapters/markdown.py`・`paths.py` | Markdown は markdown-it-py、パスのパターンは pathspec だけが読む |
| 調べる手順 | `skills/docker-container-access/`・`skills/chrome-cdp/` | コンテナに届かないときの切り分けと、利用者の Chrome へ CDP でつなぐ手順 |

## 主な処理の流れ

### GitHub への書き込み

```mermaid
sequenceDiagram
    participant D as 呼ぶ側（run・release）
    participant P as Publisher
    participant G as GitHub
    participant W as write_gate
    participant API as GitHub API
    D->>P: 本文（PR・Issue・コメント）
    P->>P: 書き先の公開範囲を読み、秘密と私的な情報を落とす
    P->>G: 落とした後の本文
    G->>W: 順番を取る
    W-->>G: 前の書き込みから 1 秒、作る書き込みは 1 分 80 件・1 時間 500 件まで
    G->>API: 送る
    API-->>G: 応答（二次レート制限なら待ちの終わりを記録）
```

1. 本文を書く操作は `Publisher` だけを通す。秘密はどの書き先でも落とす。公開のリポジトリと、公開範囲を読めない書き先では、公開でないリポジトリへの参照・ホームのパス・メールも落とす
2. `write_gate` が、マシン全体の 1 つの記録で順番を予約する。間隔と件数の上限は `contracts/limits/github.*` が持つ
3. 二次レート制限に当たったら、待ちの終わりを同じ記録へ書く。後の書き込みはそれを読んで待つ

読み取りは REST の ETag で読み直し、変わっていない応答を上限に数えさせない。番号ごとの読み取りは GraphQL のエイリアスで 1 回にまとめる。

### マージ

`github_merge` がマージの方式をリポジトリの規則と設定から選び、merge queue があればキューへ入れる。送る直前に PR のマージ先・HEAD とマージ先の設定を読み直し、判定したときから変わっていれば送らない。必須のチェックと必須のレビューは GitHub のブランチの規則が守らせる。

merge queue に入れた PR の項目の位置と状態も読む。`ndf run` が merge queue を待つ間に、項目が進んでいるかを見るのに使う（[工程の中の動きを記録へ映す](run.md#工程の中の動きを記録へ映す)）。

マージの要求か merge queue への追加を GitHub が断ったら、PR を読み直し、衝突・遅れ・必須のチェックの不足などの種類を付けた結果で返す。断りの文面からは種類を決めない。`ndf run` は衝突と遅れを受けてマージ先を取り込む（[直す流れ](run.md#直す流れ)）。

PR をドラフト PR にする・ドラフトを外す操作は REST に無いので、PR を読んで GraphQL の mutation（`convertPullRequestToDraft`・`markPullRequestReadyForReview`）を送る。PR がもうその状態なら送らない。`ndf run` が落ちて同じ工程を流し直しても、同じ結果になるようにするためである。どの PR に使うかは [承認の前にマージしない指定](approval.md#issue-ごとの承認の前にマージしない指定) が決める。PR がドラフトかを読むだけの口は REST で足りるので分け、指定の無い Issue の PR でも、マージの前に使う。

### Redmine のチケット

`.ndf/project.json` の `issues.primary` が `redmine` のリポジトリだけ、Issue の代わりにチケットを読み書きする。分けるのは `core/tracker.kind_of` の 1 か所である。書き込みは送った後に読み直して確かめ、起票と注記は識別子と書き込みの記録で 2 度送らない。

1. 要求ごとに redmine-cli の `redmine api` を子のプロセスで起動する。接続先と資格情報は CLI が決め、子へは親の環境をそのまま渡す
2. `redmine` が PATH にあれば Redmine を読んでチケットのコピーを置き、無いプロセスはコピーだけを読む。コピーと書き込みの記録は、`REDMINE_SERVER`（無ければ設定の `issues.redmine.url`）で接続先ごとに分ける
3. CLI の無いプロセスで生まれた書き込み（リリース後テストの確認の記録、リリースの対応の記録、振り返りの注記）は手元に残し、CLI を使える会話が次にその記録を読むときに書く

読む範囲は、設定の `project` に子プロジェクトを含めるかを `issues.redmine.include_subprojects`（既定 `false`）で決める。検索・一覧・棚卸し・起票の済みの探索は、同じ値を `domains/tickets/read.py` の 1 か所から得る。含めないときは一覧へ `subproject_id=!*` を足し、含めるときは一覧に何も足さず、検索へ `scope=subprojects` を足す。

`ndf run` と `ndf supervisor` は、Issue の読み書きを管理先のアダプターへ渡す。`domains/run/trackers.py` が `kind_of` を 1 回だけ読み、`issues.primary` の値ごとの表から、GitHub Issues なら `issues.py`、Redmine なら `issues_redmine.py` の管理先のアダプターを返す。どちらも同じ名前の口（起票・本文の追記・閉じる・開き直す・着手の条件・承認の前にマージしない指定・開いている一覧・マイルストーンとラベルの付与）を持つので、各工程は管理先で分岐しない。管理先を足すときは、同じ口の管理先のアダプターを 1 つ書いて表へ足す。コードと PR は管理先によらず GitHub に置く。NDF のリポジトリへの不具合の起票・Issue と PR の検索・利用先の blocking の相手のように、管理先によらず GitHub を相手にする操作も、GitHub Issues の管理先のアダプターの口を通し、各工程から GitHub の Issue の API を直接呼ばない。

GitHub にあって Redmine に無い概念は、棚卸しと同じく、対応先がある・読み取りだけ・対応先が無いの 3 つに分けて写す。

| GitHub | Redmine | 扱い |
| --- | --- | --- |
| 本文 | 説明 | 説明の末尾の NDF のまとまりに NDF の章を置き、人の文は書き換えない |
| ラベル（条件待ち・承認の前にマージしない指定） | NDF のまとまりの章 `## ndf のマーカー` の行 | 対応先がある |
| 範囲のラベル | 章 `## ndf のマーカー` の行と、トラッカー・優先度の名前 | トラッカー・優先度は読み取りだけ |
| マイルストーン | 対象バージョン | 名前で照らす |
| 閉じる・開き直す | 状態の遷移（`statuses.done`・`statuses.reopen`） | 閉じる理由を同じ更新の注記に書く |
| closing keywords | 無い | PR とコミットは `Refs redmine#<番号>` にし、マージの後に `ndf run` がチケットを閉じて、マージした PR を注記に書く |
| blocked by | 無い | 読み書きしない。関連を読み書きする口が redmine-cli に無いため |
| ラベル `ndf: running (<マシン>)` | 無い | 付けない。ロックの正本は git ref で、ラベルは人が見る補助だけだから |
| 作成者の絞り（`ndf: go`） | 無い | 絞らない。チケットを書けるのはプロジェクトのメンバーだけだから |

### 秘密の受け渡し

1. **NDF はマシンの秘密に関与しない。** 置き場所と読み方は `gh`・`gws`・`aws`・Claude Code など、それぞれの CLI の管理方法に従う。NDF は秘密を保存せず、秘密ごとの届け方を持たない
2. **子へは親の環境をそのまま受け継がせる。** ラッパーの会話・耐久ワークフロー・人のいない実行・NDF が作業を任せた AI（`NDF_AI_CHILD`）のどれも同じで、表に行の無い変数も `secret: true` の変数も届く
3. **止めるのは、受け継ぐと子が壊れると自明なものだけ。** 環境変数の表（`contracts/domains/env.json`）の列 `child` が `drop` の行（VS Code の git 認証など）と、アカウントを切り替える子の Claude の認証の変数（`account-drop`・`account-only-drop`）である。渡すと子が動かないか、利用者が選んだのと違うアカウント・課金先で動くためで、秘密かどうかでは外さない
4. **守るのは書き出しだけ。** 実行ログ・結果の JSON・実行の記録・Issue と PR の本文へは秘密を書かない（`run_log` の伏せ字と `Publisher`）。伏せるのは、名前が秘密の形の変数と表で `secret: true` の変数の 8 文字以上の値と、値の形で分かる秘密（URL の資格情報・トークン・秘密鍵など）である。どれにも当たらない値は、子が出力すればログに残る。全部を伏せるとログで原因を追えなくなるためである
5. **新しい秘密を足すときは、コードに秘密ごとの分岐を書かない。** 表に `secret: true` の行を足すのは、ログで伏せたいときだけである

| 秘密 | ありか | 子への届き方 |
| --- | --- | --- |
| GitHub（`gh`）・Claude のサブスクリプション・AWS のプロファイル・GCP | ファイル | 2 で受け継ぐ。各 CLI が自分で読む。アカウントを切り替える子の Claude は 3 で替える |
| Claude の API キー・AWS のアクセスキー・LLM ゲートウェイの認証 | 環境変数だけ | 2 で受け継ぐ。アカウントを切り替える子は 3 で外す |
| Redmine の API キー | redmine-cli の管理（`redmine auth login` の保存か環境変数） | 2 で受け継ぐ。redmine-cli が自分で読む |
| Slack のトークン・`GH_TOKEN` | 環境変数だけ | 2 で受け継ぐ |

例外は 2 つある。テストと静的解析のコマンドへは、PR の変更で中身が変わりうるので、許可した変数だけを渡す。リリースの設定の手順へは、GitHub の認証と git の設定の上書きだけを消し、ほかの資格情報は親の環境のまま渡す。GitHub の認証は、`github_auth` が真の報告の手順にだけ残す（[リリース](release.md#設定の手順ndfreleasejson)）。

## 異常系の扱い

| 起きたこと | 扱い |
| --- | --- |
| git・GitHub・Redmine の失敗 | それぞれ `GitError`・`GitHubError`・`RedmineError` で返す。空の値を返して成功に見せない。git と GitHub の失敗が、間を置けば通りうるものかの見分けは `git_parse.is_passing` と `GitHubError.passing` が持ち、`ndf run` はそれを読んで工程をリトライする（[一時的な失敗のリトライ](run.md#一時的な失敗のリトライ)） |
| `Git.fetch` を通る取得が、別のプロセスの git と同じ git ref の更新でぶつかった | 少し待って実行し直す。回数の上限（`FETCH_ATTEMPTS`）まで続けてぶつかれば失敗を返す。ほかの理由の失敗は、ここでは実行し直さずに呼ぶ側へ返す |
| GitHub の上限 | 代われる読み取りは REST と GraphQL のもう片方で読む。代われない操作は待ちの残りの内で待ち、越えれば待つ秒を呼ぶ側へ返す |
| merge queue への追加を GitHub が断った | PR のマージの状態を読み直し、断りの種類を返す。GitHub が状態を計算中なら、間隔を空けて回数の上限まで読み直し、決まらなければ種類を `unknown` とする。不達・上限・権限の不足・一時的な失敗は断りとせず、`GitHubError` のまま返す |
| 送った結果が分からない | マージ・キュー・チケットの書き込みは、今の状態を読み直してから送り直す |
| 書き込みの記録を読めない | 書き込みを止めず、プロセスの中だけで間隔を空け、標準エラーに 1 行を出す |
| 書き先の公開範囲を読めない | 公開の書き先と同じに落とす |
| `redmine` が無い | 読み取りはコピーへ倒す。書き込みが必要な所は、導入の場所と資格情報の渡し方を添えて止まる |
| Redmine の書き込みで、CLI が応答を得ずに終わった・時間切れ | 送ったか分からない失敗として返し、呼ぶ側が読み直してから送り直す |
| gws が無い | `ndf gws check` が `gate` で返す。AI は利用者に問わずに `--install` を付けて実行し直して入れ、取得元・入る先・戻し方を報告に添える。導入は戻せる操作で、人へ聞く操作（戻せないもの）に当たらないためである |
| gws が未認証 | `ndf gws check` と `ndf gws thumbnails` が `gate` で返し、`gws auth login` を利用者に頼む。ログインは人にしかできない。Docker か Podman のコンテナの中では、ブラウザの callback が届かないときの手順も案内に足す |
| Slack に送れない | hook の待ち通知は送信待ちのファイルを残し、次の送り出しで送り直す。`ndf supervisor` の知らせは送り直さず、状態（`--status`）に任せる（[人へ知らせる](queue.md#人へ知らせる)） |

## 決めたことと理由

- **GitHub は gh の子プロセスでなく githubkit で呼ぶ。** 応答の形、上限、再試行を 1 か所で扱える。認証の値だけは `gh auth token` から借りる
- **merge queue への追加の断りは、失敗でなくマージの結果として返す。** CI を待つ間にほかの PR がマージされると、追加の時点で衝突していることがある。誤りのまま投げると、取り込めば直る衝突でも自動開発がその Issue を止めてしまう。断られた直後は GitHub がまだ衝突を計算していることがあるので、1 回の読み取りでは決めない
- **`git fetch` の再実行は、git ref の更新のぶつかりに限る。** worktree は git ref を共有するので、複数のプロセスが同じブランチを同時に取得すると、後から更新する側が失敗する。相手の更新が済めば次は通る。ブランチが無い・認証が通らないといった失敗は、実行し直しても変わらないので、すぐに返す。再実行は `Git.fetch` の中だけにあり、`attempt` などで直接呼ぶ `fetch` には掛からない
- **書き込みの間隔はマシン全体で数える。** `ndf run` が 5 件を同時に進めると、プロセスごとの間隔では GitHub の書き込みの上限に当たるためである
- **秘密は CLI に任せ、子へは親の環境をそのまま渡す。** 秘密ごとに届け方を決めると、子に届かない秘密が生まれ、届けるたびにキーを置くファイルや接続先の記録などの仕組みが積み重なる。同じ利用者のプロセスから守る手段を NDF は持たないので、守るのは書き出しに絞る
- **本文は送る前に必ず落とす。** AI が書いた PR の本文に、手元のパスや秘密が混ざりうる。書き先ごとに別の処理を持つと漏れるので、入り口を 1 つにした
- **Redmine の応答の形は `adapters/redmine.py` の中だけで扱う。** NDF の語のキーの dict に直して返し、ほかの部品は Redmine を知らない
- **Redmine の読み書きは redmine-cli に任せ、NDF は API キーを扱わない。** NDF がキーを持つと、子へ渡さない・送り先を確かめるといった防御を自前で保つことになり、キーを持てない中継の会話・人のいない実行で工程が止まる
- **Redmine の API キーの送り先を、NDF は確かめない。** キーも実際の接続先も redmine-cli が決め、NDF は持たない。プロジェクトの設定の `env` は Claude Code のセッション全体に効くので、NDF が呼ぶ前だけを確かめても、AI や利用者が `redmine` を直接実行すれば境界にならない。その設定を書き換えられる相手は、hook で任意のコマンドも動かせる
- **子プロジェクトを含めるかは設定で選び、既定は含めない。** 親だけでチケットを扱うリポジトリでは、子のチケットが混ざると棚卸しと重複の確かめを誤る。子に分けて管理するリポジトリでは、含めないと重複を見落とす。どちらの運用もあるので設定にする
- **Google Workspace と Slack は API を自前で広く持たない。** 公式の gws と Slack の Web API の 1 回の呼び出しに任せ、保守の費用を抑える（[要求定義書のやらないこと](../requirements.md#やらないこと)）
- **Gmail と Google Calendar も gws で使い、MCP サーバーは足さない。** gws なら `gws auth login` の認証 1 つを Drive などと共通に使え、足すコードも無い。使う Google アカウントは gws の設定ディレクトリ（`GOOGLE_WORKSPACE_CLI_CONFIG_DIR`）で決まり、中継が Claude のアカウントを切り替えても変わらない。採らなかったものは次のとおり
  - Google が提供する MCP サーバー: OAuth クライアントの用意とサーバーごとの認証が要り、Claude の設定ディレクトリを分けるとその数だけ認証が増える。MCP のツールとして使う必要が出たら、最初に見直す候補にする
  - 第三者の MCP サーバー: Google の認証を第三者のコードに渡すことになり、版の追従も要る
  - claude.ai のコネクタ: Claude のアカウントごとに別の接続で、CLI から切り替えられない。使う Google アカウントをそろえられない
- **claude.ai のコネクタは NDF からは止めない。** `disableClaudeAiConnectors: true` は Google 以外（Slack・Notion など）のコネクタも止めてしまう。gws と別の Google アカウントを触る混同を防ぎたい利用者は、自分の設定の `deniedMcpServers` に、`/mcp` に出る名前で Gmail と Google Calendar だけを書く（例: `{"serverName": "claude.ai Gmail"}`）。コネクタを 1 つも使わないなら `disableClaudeAiConnectors` でよい
- **コンテナの中の gws の認証は、callback の URL を利用者がコンテナの中で `curl` で開いて通す。** gws はコンテナの中の `127.0.0.1` で callback を待ち、ポートは起動ごとに変わって固定できない。前もってポートを公開しておけず、手元のブラウザからは届かないことがある。URL は認可コードを含むので、会話に貼らせず AI も受け取らない。手順は [document-systems の google-workspace.md](https://github.com/devbasex/ai-plugins/blob/main/plugins/ndf/skills/document-systems/references/google-workspace.md#コンテナの中での認証) にある
- **コンテナとブラウザへの接続は Skill の手順にする。** 環境ごとの違いが大きく、コードで持つより AI が読んで切り分ける方が速い
- **利用者の Chrome へは、SSH の転送だけでつなぐ。** Chrome のデバッグ用のポート（9222）は、つながれば利用者のログイン中のブラウザを操作できるので、ネットワークへ開かない。経路は環境で 3 つに分ける。コンテナと Chrome が同じ PC にあれば Docker のホストの名前で届き、リモートのホストならエディタの SSH の `RemoteForward` で届く。エディタと Chrome の PC がコンテナのホストと別で、ホストの 9222 が使用中なら、`RemoteForward` は番号がぶつかるので、ホストを踏み台にして利用者の PC の WSL の sshd へ入り、コンテナの `127.0.0.1` の空きポートへ転送する。この経路では、利用者の PC の IP が変わるので、ホストキーを IP でなく別名に結びつけて記録し、利用者が見せた指紋と比べてから使い、キーの違う相手を拒む。IP を接続元から推測するので、別の機械へつながる誤りをホストキーで防ぐためである。手順は [chrome-cdp の SKILL.md](https://github.com/devbasex/ai-plugins/blob/main/plugins/ndf/skills/chrome-cdp/SKILL.md) にある
- **踏み台から利用者の PC の IP を読むコマンドは、踏み台の OS で選ぶ。** 踏み台は Linux とは限らず、利用者の Mac のこともある。macOS には `ss` が無く、Linux 用のコマンドのままでは止まるので、先に踏み台の OS を確かめ、Linux なら `ss`、macOS なら `netstat` で 22 番の接続元を読む。手順は [chrome-cdp の wsl-ssh-route.md](https://github.com/devbasex/ai-plugins/blob/main/plugins/ndf/skills/chrome-cdp/references/wsl-ssh-route.md) にある
