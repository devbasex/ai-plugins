# NDF を運用するのに必要なツール

NDF を初めて入れるときに、マシンに用意しておくツールの一覧である。NDF はこれらのツールを呼び出して工程を進める。秘密（トークン・キー・認証情報）の保存先と読み方は、それぞれのツールの管理方法に従い、NDF は関与しない（MVV の Value 12）。

- 最低限の 7 つ（「どの使い方でも必要なもの」）が無いと、NDF はほとんど動かない
- 残りは、使う機能・開発するプロジェクト・Issue の管理先によって必要になる
- 最低のバージョンは、記載のあるものだけを書いた。gh・claude・codex のバージョンは、NDF が起動の前に確かめて、古ければ止まる（`contracts/domains/cli-floors.json`）

## どの使い方でも必要なもの

| ツール | 何に使うか | 最低のバージョン | 入れ方の例 |
| --- | --- | --- | --- |
| git | 作業場所（worktree）・差分・マージ。どの工程も使う | 2.38（cross-review とリリースの組み立てが `merge-tree --write-tree` を使う） | OS のパッケージ管理（`brew install git`・`apt install git`） |
| gh（GitHub CLI） | Pull Request・Issue・CI の結果の読み書き。GitHub の token もここから得る | 2.17.0 | `brew install gh` などの後に `gh auth login` |
| claude（Claude Code） | NDF を動かす本体。工程の中で起動する会話とレビュー役も claude | 2.1.268（cross-review の claude の席は 2.1.316） | Claude Code の公式の手順 |
| uv | NDF の Python の環境を作って動かす。無ければ NDF の起動が curl で 0.13.7 を入れる | 記載なし | `curl -LsSf https://astral.sh/uv/install.sh \| sh` か `brew install uv` |
| python3 | NDF は 3.11 以上で動く（uv が用意する）。hook は、NDF の環境が無いときにシステムの python3（3.9 以上）で動く | 3.11（hook は 3.9） | uv が入れるので、多くは別に入れる必要がない |
| jq | 手順書（Skill）が JSON の結果と設定を読む。ステータスライン | 記載なし | `brew install jq`・`apt install jq` |
| sed・curl・bash | 手順書と起動のスクリプトが使う。curl は uv が無いときの取得にも使う | bash 3.2 で動くように書いてある | macOS と多くの Linux に最初から入っている |

## 使う機能によって必要なもの

| ツール | 必要とする機能 | 最低のバージョン | 備考 |
| --- | --- | --- | --- |
| tmux | Agent Wrapper（中継）、並列開発計画のレーン、`ndf run --detach`・`ndf queue`（会話と分離して動かす） | 記載なし | レーンは `tmux -L ndf-lanes`、`--detach` と queue は実行ごとの専用のサーバー（`tmux -L ndf-run-<名前>`）で動く |
| codex（Codex CLI） | cross-review・cross-refactoring の既定のレビュー役、`external-ai` | 0.122.0 | `npm install -g @openai/codex` の後に `codex login` |
| kiro-cli | cross-review・cross-refactoring の既定のレビュー役、`external-ai` | 記載なし（2.18.0・2.24.1 で確かめた） | 認証は `kiro-cli whoami` で確かめる |
| agy（Antigravity CLI） | cross-review で名指ししたときのレビュー役（`--include agy`） | 記載なし | 認証は `agy models` で確かめる |
| gws（Google Workspace CLI） | Google Drive・Docs・Slides への書き出しと読み込み（`/ndf:google-workspace`） | 記載なし | `npm install -g @googleworkspace/cli`。同意を取って NDF が入れることもある |
| node・npm | gws と codex の導入、リリースの形「スライド」（pptx の生成） | 記載なし | — |
| docker（compose を含む） | worktree ごとのテストの環境（`ndf worktree testenv`）、`ndf run` の検査がリポジトリの compose の環境を使うとき（Issue ごとに `COMPOSE_PROJECT_NAME` を分け、終わったら消す）、`chrome-cdp` の中継 | 記載なし | `NDF_DOCKER_COMMAND` で別のコマンドに替えられる |
| aws（AWS CLI） | Agent Wrapper のアカウントを Bedrock で使うとき | 記載なし | — |
| ant（Anthropic CLI） | Agent Wrapper に登録した API キーの消費を、組織の管理用のサインイン（`org:admin`）で Anthropic から読むとき（#5935） | 記載なし（2.19.0 で確かめた） | 入れ方は下の「ant の入れ方」。Claude Code の `claude` とは別のツールで、Claude Console（platform.claude.com）の組織にサインインする |
| security（macOS に最初からある） | Agent Wrapper のアカウントの資格情報をキーチェーンに置く | — | macOS だけ |

## 開発するプロジェクトによって必要なもの

NDF は、プロジェクトの CI・デプロイ・Issue 管理の操作を、そのプロジェクトが使うツールに任せる。次は代表的なものである。

| ツール | 必要な場合 |
| --- | --- |
| aws（AWS CLI）か gcloud（Google Cloud CLI） | Web アプリケーションなどで、デプロイ先や検証の環境がクラウドにあるとき。多くの Web サービスはどちらかが必要 |
| redmine（[redmine-cli](https://github.com/aarondpn/redmine-cli)） | Issue の管理が Redmine のとき（`.ndf/project.json` の `issues.primary` が `redmine`）。NDF はチケットの読み書きをこの CLI に任せ、API キーを扱わない（#5574）。資格情報は `redmine auth login` か、環境変数 `REDMINE_SERVER`・`REDMINE_API_KEY` で渡す |
| commit の hook が使うツール（例: gitleaks） | リポジトリが `core.hooksPath` の hook で秘密の検査などを行うとき。`.ndf/project.json` の `workflow.commit_tools`（例 `["gitleaks"]`）に書くと、`ndf run` が工程 `prepare` で PATH にあるかを確かめ、足りなければ AI を呼ぶ前に止まる（#5812）。書かないと、AI の実装の後の commit で初めて止まる |
| プロジェクトのテスト・静的解析のツール | `.ndf/project.json` の `test` に書いたコマンドを手元で打つとき。CI でだけテストを流す設定（`test.ci.only`）なら手元には不要 |

## ant の入れ方

`ant` は Anthropic の公式の CLI である（[anthropics/anthropic-cli](https://github.com/anthropics/anthropic-cli)）。

```bash
# macOS
brew install anthropics/tap/ant

# Linux（リリースの tar.gz を取り、チェックサムを検証してから置く）
V=2.19.0
A=$(uname -s | tr A-Z a-z)_$(uname -m | sed -e s/x86_64/amd64/ -e s/aarch64/arm64/)
curl -fsSLO "https://github.com/anthropics/anthropic-cli/releases/download/v${V}/ant_${V}_${A}.tar.gz"
curl -fsSLO "https://github.com/anthropics/anthropic-cli/releases/download/v${V}/ant_${V}_checksums.txt"
grep "ant_${V}_${A}.tar.gz" "ant_${V}_checksums.txt" | sha256sum -c -
sudo tar -xzf "ant_${V}_${A}.tar.gz" -C /usr/local/bin ant
ant --version
```

- 新しいバージョンは [リリースの一覧](https://github.com/anthropics/anthropic-cli/releases) で確かめて `V` を替える
- 組織の管理用のサインインは `ant auth login --profile <名前> --admin` で行う。ブラウザの無いコンテナでは `--no-browser` を足すと、認可の URL を出してコードを端末で受け取る。サインインする人は組織の admin の役割を持っている必要がある。個人の Console アカウントは、先に Console の Organization settings で組織を設定する

## 確かめ方

NDF には、全部のツールを一度に確かめるコマンドは無い。次の順で確かめる。

```bash
git --version && gh --version && claude --version && jq --version
gh auth status
ndf --version   # uv と NDF の環境の用意も、ここで行う
```

機能ごとの確かめは、その機能が始まる前に NDF が行う（tmux が無ければ中継が止まる、`ndf gws check` が gws の導入と認証を確かめる、など）。
