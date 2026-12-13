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
  - "plugins/ndf/skills/google-workspace/**"
  - "plugins/ndf/skills/docker-container-access/**"
  - "plugins/ndf/skills/chrome-cdp/**"
  - "plugins/ndf/tests/adapters/test_markdown.py"
  - "plugins/ndf/tests/adapters/test_notify*.py"
  - "plugins/ndf/tests/adapters/test_github*.py"
  - "plugins/ndf/tests/adapters/test_redmine.py"
  - "plugins/ndf/tests/core/test_tracker.py"
  - "plugins/ndf/tests/domains/tickets/**"
  - "plugins/ndf/tests/support/fake_redmine.py"
  - "plugins/ndf/tests/support/redmine_cli_fake.py"
  - "plugins/ndf/tests/support/tickets_world.py"
---

# 外部サービスとの接続 詳細設計書

NDF が Git・GitHub・Redmine・Google Workspace・Slack とどうつながるかを書く。要求は [要求定義書の 6](../requirements.md#6-外部サービスとの接続中)、層の向きは [設計書](../design.md#層の向き) にある。

## 何をするか

**ほかの機能は、外のコマンドとサービスをこの機能の部品を通してだけ使う。** `ndf run` もリリースも、git の出力の形や GitHub の API の形を知らない。外の形が変わったときに直す所を、ここに閉じ込める。

認証は利用者のものをそのまま使う。GitHub は環境変数 `GH_TOKEN`・`GITHUB_TOKEN` か `gh auth token`、Redmine は redmine-cli（`redmine`）の資格情報（`redmine auth login` か、環境変数 `REDMINE_SERVER`・`REDMINE_API_KEY`）、Google Workspace は gws の認証、Slack は `SLACK_BOT_TOKEN` である。NDF は認証の値を保存しない。Redmine の API キーは読みもしない。

## モジュールの構成

| まとまり | モジュール | 責務 |
| --- | --- | --- |
| Git | `adapters/git.py`・`git_*.py` | git を起動するのは `Git` だけ。出力の読み取り（`git_parse`）、利用者の設定を読まない一時の作業場所（`git_isolated`）、メインディレクトリの割り出し（`git_layout`）、リモートの取得（`git_remote`）を分ける |
| GitHub | `adapters/github.py` と `github_*.py` | githubkit の上で REST と GraphQL を呼ぶ。マージの方式と保護の判定（`github_merge`・`github_guard`・`github_rules`）、merge queue（`github_queue`・`merge_queue`）、上限の見分け（`github_limits`）、Actions の起動（`github_actions`）を分ける |
| 書き込みの順番 | `adapters/write_gate.py` | 同じマシンの GitHub への書き込みに順番を取らせる |
| 本文の公開 | `adapters/publish.py`・`secret_lines.py` | Issue・PR・コメントへ書く本文から、秘密と私的な情報を落とす |
| HTTP と通知 | `adapters/http.py`・`notify.py` | HTTP は httpx だけが行う。Slack への送信と送信待ちの送り出し |
| Redmine | `adapters/redmine.py`・`core/tracker.py`・`domains/tickets/` | 管理先の判定、redmine-cli（`redmine api`）を子のプロセスで呼ぶ REST の読み書き、`ndf tickets` とチケットのコピー |
| Issue の本文 | `core/issue_body.py` | 本文のうち NDF のセクションだけを、番号ごとのロックの中で差し替える |
| Google Workspace | `domains/gws/`・`skills/google-workspace/` | gws の有無とログインの状態の確かめ、Slides のサムネイルの保存 |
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

`github_merge` がマージの方式をリポジトリの規則と設定から選び、merge queue があればキューへ入れる。キューの無いブランチでは、送る直前に規則と PR を読み直し、必須のチェックと必須のレビューが満たされているかを `github_guard` が判定する。打つアカウントが管理者でも、満たさない PR は送らない。

### Redmine のチケット

`.ndf/project.json` の `issues.primary` が `redmine` のリポジトリだけ、Issue の代わりにチケットを読み書きする。分けるのは `core/tracker.kind_of` の 1 か所である。書き込みは送った後に読み直して確かめ、起票と注記は識別子と書き込みの記録で 2 度送らない。

1. 要求ごとに redmine-cli の `redmine api` を子のプロセスで起動する。接続先と資格情報は CLI が決め、子へは親の環境をそのまま渡す
2. `redmine` が PATH にあれば Redmine を読んでチケットのコピーを置き、無いプロセスはコピーだけを読む。コピーと書き込みの記録は、`REDMINE_SERVER`（無ければ設定の `issues.redmine.url`）で接続先ごとに分ける
3. CLI の無いプロセスで生まれた書き込み（リリース後テストの確認の記録、リリースの対応の記録、振り返りの注記）は手元に残し、CLI を使える会話が次にその記録を読むときに書く

## 異常系の扱い

| 起きたこと | 扱い |
| --- | --- |
| git・GitHub・Redmine の失敗 | それぞれ `GitError`・`GitHubError`・`RedmineError` で返す。空の値を返して成功に見せない |
| GitHub の上限 | 代われる読み取りは REST と GraphQL のもう片方で読む。代われない操作は待ちの残りの内で待ち、越えれば待つ秒を呼ぶ側へ返す |
| 送った結果が分からない | マージ・キュー・チケットの書き込みは、今の状態を読み直してから送り直す |
| 書き込みの記録を読めない | 書き込みを止めず、プロセスの中だけで間隔を空け、標準エラーに 1 行を出す |
| 書き先の公開範囲を読めない | 公開の書き先と同じに落とす |
| `redmine` が無い | 読み取りはコピーへ倒す。書き込みが必要な所は、導入の場所と資格情報の渡し方を添えて止まる |
| Redmine の書き込みで、CLI が応答を得ずに終わった・時間切れ | 送ったか分からない失敗として返し、呼ぶ側が読み直してから送り直す |
| gws が無い | `ndf gws check` が `gate` で返す。AI は利用者に問わずに `--install` を付けて打ち直して入れ、取得元・入る先・戻し方を報告に添える。導入は戻せる操作で、人へ聞く操作（戻せないもの）に当たらないためである |
| gws が未認証 | `ndf gws check` が `gate` で返し、`gws auth login` を利用者に頼む。ログインは人にしかできない |
| Slack に送れない | 送信待ちのファイルを残し、次の送り出しで送り直す |

## 決めたことと理由

- **GitHub は gh の子プロセスでなく githubkit で呼ぶ。** 応答の形、上限、再試行を 1 か所で扱える。認証の値だけは `gh auth token` から借りる
- **書き込みの間隔はマシン全体で数える。** `ndf run` が 5 件を同時に進めると、プロセスごとの間隔では GitHub の書き込みの上限に当たるためである
- **本文は送る前に必ず落とす。** AI が書いた PR の本文に、手元のパスや秘密が混ざりうる。書き先ごとに別の処理を持つと漏れるので、入り口を 1 つにした
- **Redmine の応答の形は `adapters/redmine.py` の中だけで扱う。** NDF の語のキーの dict に直して返し、ほかの部品は Redmine を知らない
- **Redmine の読み書きは redmine-cli に任せ、NDF は API キーを扱わない。** `gh` に任せる GitHub と同じ形である。NDF がキーを持つと、子へ渡さない・送り先を確かめるといった防御を自前で保つことになり、キーを持てない中継の会話・レーン・人のいない実行で工程が止まる。CLI に任せればどのプロセスからでも進められ、キーがログや結果に出ることもない
- **Google Workspace と Slack は API を自前で広く持たない。** 公式の gws と Slack の Web API の 1 回の呼び出しに任せ、保守の費用を抑える（[要求定義書のやらないこと](../requirements.md#やらないこと)）
- **コンテナとブラウザへの接続は Skill の手順にする。** 環境ごとの違いが大きく、コードで持つより AI が読んで切り分ける方が速い
