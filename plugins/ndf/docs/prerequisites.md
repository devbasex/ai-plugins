# NDF を運用するのに必要なツール

NDF を初めて入れるときに、マシンに用意しておくツールの一覧である。NDF はこれらのツールを呼び出して工程を進める。秘密（トークン・キー・認証情報）の保存先と読み方は、それぞれのツールの管理方法に従い、NDF は関与しない（MVV の Value 12）。

- 最低限の 7 つ（「どの使い方でも必要なもの」）が無いと、NDF はほとんど動かない
- 残りは、使う機能・開発するプロジェクト・Issue の管理先によって必要になる
- 最低のバージョンは、記載のあるものだけを書いた。gh・claude・codex のバージョンは、NDF が起動の前に確かめて、古ければ止まる（`contracts/domains/cli-floors.json`）。gh の最低のバージョンは、NDF のコードが打つコマンドと、手順書（Skill）が打つコマンドの両方から決めた
- ツールのほかに、コンテナで動かすときの「マシン（コンテナ）の前提」と、リポジトリの「GitHub の側の前提」がある（下のセクション）

## どの使い方でも必要なもの

| ツール | 何に使うか | 最低のバージョン | 入れ方の例 |
| --- | --- | --- | --- |
| git | 作業場所（worktree）・差分・マージ。どの工程も使う | 2.38（cross-review とリリースの組み立てが `merge-tree --write-tree` を使う） | OS のパッケージ管理（`brew install git`・`apt install git`） |
| gh（GitHub CLI） | Pull Request・Issue・CI の結果の読み書き。GitHub の token もここから得る | 2.50.0（手順書（Skill）が CI の結果を `gh pr checks --json` で読む。`--json` は 2.50.0 から） | `brew install gh` などの後に `gh auth login` |
| claude（Claude Code） | NDF を動かす本体。工程の中で起動する会話とレビュー役も claude | 2.1.268（cross-review の claude の席は 2.1.316） | Claude Code の公式の手順 |
| uv | NDF の Python の環境を作って動かす。無ければ NDF の起動が curl で最新を入れ、1 日ごとに入れ直す | 記載なし | `curl -LsSf https://astral.sh/uv/install.sh \| sh` か `brew install uv` |
| python3 | NDF は 3.11 以上で動く（uv が用意する）。hook は、NDF の環境が無いときにシステムの python3 で動く。古くて読めないときは、何も出さずに通る（hook の働きは無い） | 3.11 | uv が入れるので、多くは別に入れる必要がない |
| jq | 手順書（Skill）が JSON の結果と設定を読む。ステータスライン | 記載なし | `brew install jq`・`apt install jq` |
| sed・curl・bash | 手順書と起動のスクリプトが使う。curl は uv が無いときの取得にも使う | bash 3.2 で動くように書いてある | macOS と多くの Linux に最初から入っている |

## 使う機能によって必要なもの

| ツール | 必要とする機能 | 最低のバージョン | 備考 |
| --- | --- | --- | --- |
| tmux | Agent Wrapper（中継）の名前つきのラッパー、`ndf run --detach`・`ndf supervisor`（会話と分離して動かす） | 記載なし | 名前つきのラッパーは `tmux -L ndf-lanes`、`--detach` と supervisor は実行ごとの専用のサーバー（`tmux -L ndf-run-<名前>`）で動く |
| codex（Codex CLI） | cross-review・cross-refactoring の既定のレビュー役、`external-ai` | 0.122.0 | `npm install -g @openai/codex` の後に `codex login` |
| kiro-cli | cross-review・cross-refactoring の既定のレビュー役、`external-ai` | 記載なし（2.18.0・2.24.1 で確かめた） | 認証は `kiro-cli whoami` で確かめる |
| agy（Antigravity CLI） | cross-review・cross-refactoring で名指ししたときのレビュー役（`--reviewer agy`） | 記載なし | 認証は `agy models` で確かめる |
| `gwscli`（Google の公式の Google Workspace CLI） | Google Drive・Docs・Slides への書き出しと読み込み（`document-systems` の Skill の `references/google-workspace.md`） | 記載なし（手順は 1.0.24 で確かめた） | `npm install -g @googleworkspace/gwscli`（Node.js 22 以上）。無ければ AI が入れることもある |
| gws（コミュニティーの Google Workspace CLI） | `gwscli` が無く gws しか無い環境での、同じ操作（`references/google-workspace-gws.md`） | 記載なし | 新しく入れなくてよい |
| node・npm | `gwscli` と codex の導入、リリースの形「スライド」（pptx の生成） | 記載なし | — |
| docker（compose を含む） | worktree ごとのテストの環境（`ndf worktree testenv`）、`ndf run` の検査がリポジトリの compose の環境を使うとき（Issue ごとに `COMPOSE_PROJECT_NAME` を分け、終わったら消す）、`chrome-cdp` の中継、ローカル検証環境（`ndf local-env`。Engine 25 以上） | 記載なし | `NDF_DOCKER_COMMAND` で別のコマンドに替えられる |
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

## マシン（コンテナ）の前提

**コンテナで NDF を動かすときは、状態の保存先を永続化し、マシンの名前を固定する。** コンテナを作り直した後も
`ndf supervisor --resume` と `ndf run` で止まった工程から続けるためである。どちらも作り直しで変わらないようにする。

| 何を | 既定 | 必要な扱い | 変わると起きること |
| --- | --- | --- | --- |
| 状態の保存先（`NDF_STATE_HOME`、無ければ `XDG_STATE_HOME`、どちらも無ければ `~/.local/state`。その下の `ndf/`） | `~/.local/state/ndf` | 永続する volume へ向ける。マシン（コンテナ）ごとに別にし、ほかのコンテナと共有しない | `ndf supervisor` の計画の記録 `queue/dbos.sqlite` が消え、`ndf supervisor --status` が `0 件の Issue が計画にある` になる。計画は最初から作り直しになる。計画の識別値も変わるので、前の計画が受け持っていた Issue は、期限（上限の設定 [`contracts/limits/run.owner.json`](../contracts/limits/run.owner.json) の `seconds` の秒数）まで始められない |
| マシンの名前（`NDF_MACHINE`） | ホスト名 | 作り直しでも同じ値に固定する | Issue のロック（`refs/ndf/lock/<番号>`）が前の名前のまま残り、別のマシンが流しているものとして、期限（上限の設定 [`contracts/limits/run.lock.json`](../contracts/limits/run.lock.json) の `seconds` の秒数）まで同じ Issue を流せない。人へ出していた決めることの質問も、別のマシンが聞いているものとして取り下げ、同じ期限の後に聞き直す |

- `ndf run` の記録は、状態の保存先ではなくリポジトリの `.ndf/run/dbos.sqlite` にある。リポジトリの作業場所（clone）が永続する場所にあれば、
  作り直しでも残る（2026-12-15 の作り直しで確かめた。#6140）
- 状態の保存先は、マシンに 1 本の `ndf supervisor` が複数のリポジトリを回すため、リポジトリの中ではなくマシンごとの場所に置く。
  複数のコンテナで共有する場所（例: devbase の `~/.claude`）に向けると、別のマシンの計画と記録が混ざる
- 永続化するのは `NDF_STATE_HOME` が指す場所だけにする。`~/.local` を丸ごと永続化すると `bin`・`share` がイメージのバージョンとずれ、
  `XDG_STATE_HOME` を永続の場所へ向けると Claude Code などほかのツールのロックまで残る
- 例（devbase。devbasex/devbase#574）: インスタンスごとの volume を `/persistent/state` に付け、`NDF_STATE_HOME=/persistent/state`・
  `NDF_MACHINE=ai-plugins-dev-1` をコンテナの環境変数に書く
- 固定する前に作り直したときは、前の名前で残った Issue のロックを期限を待たずに消してから流し直す
  （`git fetch origin '+refs/ndf/lock/*:refs/ndf/lock/*'` で写し、`git log -1 --format=%B refs/ndf/lock/<番号>` でマシンの名前が
  前のホスト名であることを確かめてから `git push origin --delete refs/ndf/lock/<番号>`）

## GitHub の側の前提

**NDF が前提にする GitHub の保護（ruleset と merge queue）は、`ndf project protect` で作る。** ブランチ戦略の設定
（`.ndf/project.json` の `branch_strategy`）を書いた後に打つ。手で `gh api` から ruleset を組まない（#6150）。

```bash
ndf project protect                    # GitHub を読み、差分とハッシュを示す（何も変えない）
ndf project protect --digest <ハッシュ>  # 差分を見て承認したら、示したハッシュを渡して変える
```

| ruleset の名前 | 作る条件 | 中身 |
| --- | --- | --- |
| `protect <本番ブランチ>` | いつも | 削除と強制 push の禁止・PR 必須・必須のチェック・`merge.method` が `merge-queue` なら merge queue（`strict` なら最新の要求。`direct` ならどちらも求めない） |
| `protect release tags` | `release.tag` があるとき | その形のタグの更新と削除の禁止 |

- 打つ人（`gh auth login` のアカウント）は、リポジトリの admin の権限を持っている必要がある（ruleset を作るため）
- 組み立てた文書の `docs` ブランチは守らない。main から CI が作り直す生成物の保存先で、SSOT の断片は本番ブランチの保護で守られている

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
