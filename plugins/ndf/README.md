# NDF Plugin

PR 運用、レビュー、調査、実装計画、仕様書化、開発方法論（要求定義・テスト駆動・リファクタリング・
完了判定）、Docker container access、statusline、外部 AI 委譲、Slack 通知を提供します。

リリース対象は `plugins/ndf/` の 1 ディレクトリにまとまっています。Skill の実体は `skills/` の
1 箇所だけで、どのランタイムへ配るかは `manifests/skills.json` が決めます。導入先のランタイムは Claude Code と
Codex の 2 つです。Kiro CLI と agy へは配らず、cross-review / cross-refactoring の相手役として起動するだけです。

| ランタイム | 公開 Skill | マニフェスト |
| --- | --- | --- |
| Claude Code | 48 個 | `.claude-plugin/plugin.json` |
| Codex | 42 個 | `.codex-plugin/plugin.json` |

Skill と hook が呼ぶ処理は、すべて 1 つのエントリポイント `bin/ndf` のサブコマンドです（下の「ndf コマンド」）。

## レイアウト

```text
plugins/ndf/
├── .claude-plugin/plugin.json   # Claude Code のマニフェスト
├── .codex-plugin/plugin.json    # Codex のマニフェスト（manifests/skills.json から作る）
├── bin/ndf                      # サブコマンドのエントリポイント（ndf <サブコマンド>）
├── bin/ndf-claude               # NDF を読み込んだ claude の起動
├── skills/                      # 配る Skill の唯一の実体（48 個）
├── skills/AUTHORING.md          # Skill 執筆の規約
├── manifests/skills.json        # Skill ごとの配るランタイムの表
├── agents/                      # Claude Code のサブエージェント定義（専門 8 個）
├── hooks/claude.json            # Claude Code の hook の登録
├── hooks/codex.json             # Codex の hook の登録
├── contracts/                   # 設定と入出力のスキーマ・guard と上限の表
├── docs/contracts/              # コントラクトのページ（contracts/ から生成する）
├── src/ndf/                     # サブコマンドと hook の実装
├── tests/                       # プラグインのテスト
└── README.md
```

**`skills/` に置く Skill は、`manifests/skills.json` の行に載せます。** 表に無い Skill はどのランタイムへも配りません。

## インストール

**入れる前に、[NDF を運用するのに必要なツール](docs/prerequisites.md) をマシンに用意します。**

**取得元は既定ブランチ（`main`）です。** 正式版は `main` から切った版上げの Pull Request のマージで出ます。

### Claude Code

```bash
/plugin marketplace add https://github.com/devbasex/ai-plugins
/plugin install ndf@ai-plugins
```

### Codex

```bash
codex plugin marketplace add https://github.com/devbasex/ai-plugins
codex plugin add ndf@ai-plugins
```

### コンテナで動かすとき（再起動の後も `ndf supervisor`・`ndf run` を続ける）

コンテナを作り直した後も止まった工程から続けるには、状態の保存先（`NDF_STATE_HOME`）を永続化し、マシンの名前（`NDF_MACHINE`）を
固定します。何をどう扱うかと、GitHub の側で用意する保護（`ndf project protect`）は [NDF の前提](docs/prerequisites.md) の
「マシン（コンテナ）の前提」と「GitHub の側の前提」にあります。

## 更新情報

バージョンごとの変更と移行の手順は [GitHub Releases の一覧](https://github.com/devbasex/ai-plugins/releases) の `ndf v<バージョン>` にあります。

## Playwright テストについて

v7.0.0 で Playwright による E2E テストの 4 Skill を **`playwright-kit` プラグイン**へ分離しました。
Skill 名は変わらないため `/playwright-` まで打てば候補に出ますが、別途インストールが必要です。
移行の経緯は [README.md](../../README.md) の「NDF v7.0.0 の主な変更（非互換）」にあります。

```bash
/plugin install playwright-kit@ai-plugins             # Claude Code
codex plugin add playwright-kit@ai-plugins            # Codex
```

## ndf コマンド

Skill・hook・CI が呼ぶ処理は `bin/ndf` のサブコマンドです。`$NDF` は NDF のプラグインの保存先で、ランタイムの導入記録が指す
ディレクトリです（`$CLAUDE_PLUGIN_ROOT` は hook の中でしか値を持ちません）。キャッシュの最も新しいバージョンを選ばないのは、
タグに固定して前のバージョンへ戻した後も、キャッシュに新しいバージョンのディレクトリが残るためです。Claude Code では
導入記録（`plugins/installed_plugins.json` の `installPath`）から次のように引いて打ちます。

```bash
NDF=$(python3 -c 'import json, os, sys; home = os.environ.get("CLAUDE_CONFIG_DIR") or os.path.expanduser("~/.claude"); print(json.load(open(os.path.join(home, "plugins", "installed_plugins.json")))["plugins"]["ndf@ai-plugins"][0]["installPath"])')
"$NDF/bin/ndf" --help                  # サブコマンドの一覧
"$NDF/bin/ndf" worktree --help         # サブコマンドごとの使い方
```

Codex では `"${CODEX_HOME:-$HOME/.codex}"/plugins/cache/*/ndf/` の下の、導入したバージョンのディレクトリを指定します
（前のバージョンへ戻したときは、最も新しいディレクトリでなく戻したバージョンのディレクトリを選びます）。

結果は 1 行の JSON（`tool`・`status`・`summary`・`items`・`metrics`）で返ります。サブコマンドごとの引数と結果の形は
[docs/contracts/commands.md](docs/contracts/commands.md)、終了コードは [docs/contracts/exit-codes.md](docs/contracts/exit-codes.md) にあります。

| 主なサブコマンド | すること |
| --- | --- |
| `worktree` | 作業場所（`.worktrees/<ブランチ>`）の用意・一覧・片付けと、設定 `.ndf/worktree.json` の作成（`init`） |
| `relay` | カットポイントで claude を起動し直すラッパー（中継）の導入（`install`）・起動・停止・一覧 |
| `statusline` | NDF の statusline の導入（`ensure`）・切り替え（`set`）・復元（`restore`） |
| `training` | アカウントが入力を学習に使わない設定かを確かめる（`check`） |
| `notify` | 送信待ち通知を Slack へ送る（`send`） |
| `hooks` | hook の計測（`stats`）・予算の検査（`check-budget`）・登録の生成（`render`） |
| `contracts` | 設定と入出力の表の検査（`check`）・結果 JSON の出力（`emit`） |
| `settings` | 利用先の設定を新しいキーへ書き換える（`migrate`） |
| `project` | プロジェクトの設定（`.ndf/project.json`）とブランチ戦略の作成。導入の後に `protect` で GitHub の保護（ruleset）を作る（手順は [project-analysis.md](skills/development-workflow/references/project-analysis.md) の「GitHub の保護を作る」） |

### Issue ごとに承認の前にマージしない指定

リポジトリ全体の設定は変えずに、ある Issue だけ人が中身を見てからマージしたいときは、Issue にラベル `ndf: approve-before-merge` を付けます。
「オーナーの承認の前にマージしない」のように本文か受け入れ条件に書いても、同じに扱います（読めるのは日本語と英語。引用や説明の文でも、読み違えたときは承認を待つ側に倒します）。
指定のある Issue は、フェーズ・モード・承認の設定によらず、`ndf run` が PR をドラフト PR で出し、マージの前に人の回答を待って止まります。

ただし、承認を版上げの PR で取る設定（`approval.target` が `release_pr`）では、開発のブランチへの PR にこの指定は効きません。ラベルが付いていれば、`ndf run` が効かないことと理由を出力と Issue に 1 行で出し、待たずにマージします。
この設定で作る前の承認が必要なときは、受け入れ条件に `- [ ] decide: 要求の承認` と書きます。`ndf run` は AI が受け入れ条件を見直した後に承認を待ち、承認まで作り始めません。設計の PR は先に出しません（`ndf supervisor` は、承認を求める要望を受けるとこの行を足します）。

```bash
ndf run 120 --approve                        # 承認: ドラフトを外してマージへ進む
ndf run 120 --reject "端数の扱いを切り捨てに"   # 却下: 理由を持って実装の工程から作り直し、もう一度止まる
```

待つ間に指定が不要になったら、ラベルか本文の文を消して `ndf run 120` を実行し直すと、ドラフトが外れます。
人がドラフトにした PR は、`ndf run` が自動では外さず、マージの前に理由を示して止まります（人がマージする設定では、止まらずに人のマージを待ちます）。マージしてよければ、ドラフトを外して `ndf run 120` を実行し直します。

### 手元の検査に割り当てる CPU

`ndf run` を並行して流すと、AI が打つテスト・型検査・lint が同じマシンの CPU とメモリを取り合います。NDF は検査 1 本ごとに CPU を割り当て、合計を使えるコアの 70% までに収めます。超える分は、前の検査が終わるまで待ちます。設定を書かなくても働きます。

| 検査 | 割り当てる CPU |
| --- | --- |
| 重いテスト（全体・フォルダー・5 つ以上のファイル・並列の指定があるもの・重さの分からないもの） | 4。`-n 2` のように書いた並列の数が少なければ、その数 |
| 軽いテスト（ファイルを 4 つまで挙げたもの）・型検査・lint・`ndf check` | 1 |
| `.ndf/project.json` の `test.suites[]` に `cpus` を書いた重いテスト・型検査・lint | その数 |

どの検査も、上限より 1 少ない数までしか使えません。軽い検査は、重いテストが流れていても、その終わりを待たずに始まります。

| 使えるコア | 合計の上限 | 重いテスト 1 本 | 重いテストの横で軽い検査が使える CPU |
| --- | --- | --- | --- |
| 4 | 2 | 1 | 1 |
| 8 | 5 | 4 | 1 |
| 9 | 6 | 4 | 2 |
| 16 | 11 | 4 | 7（重いテストが 2 本なら 3） |

検査の外の作業（AI の動作・ビルド・ほかのアプリ）でマシンが混んでいる間も、新しい検査を始めません。直近 1 分の平均で、空いている CPU が割り当てに足りるまで待ちます。流れている検査は止めません。この理由だけで 10 分待ったら、ほかに流れている検査が無いときに限り 1 本ずつ始めます。負荷を測れなければ、見ずに始めます。

検査が起動するワーカーの数も、割り当てに揃えます。

- 環境変数 `NDF_CHECK_CPUS` と、pytest（`-n auto`）と vitest が読む環境変数で渡します。`npm run` などの中で動いても効きます
- コマンドに割り当てより大きい数（`pytest -n 8`・`playwright test --workers=8` など）が書いてあれば、割り当ての数に書き換えます
- playwright・jest・paratest・`php artisan test --parallel`・`pest --parallel` は環境変数を読まないので、数が無ければ `--workers=4`・`--processes=4` のように足します。コンテナの中で動く vitest にも足します。`--parallel`（`-p`）の無い `php artisan test` と `pest` は変えません
- `composer test` などの中で動く PHP の並列テストには、数が届きません。`test.suites[]` の `command` に `php artisan test --parallel` を直接書くか、スクリプトの中で `--processes` に環境変数 `NDF_CHECK_CPUS` の値を渡してください（`--processes=8` のように数を書くと、割り当てより多く動くことがあります）
- `npm run` などの中で動く playwright と jest には、数が届きません。設定のファイルで `NDF_CHECK_CPUS` を読み、ワーカーの数に使ってください
- vitest・playwright・jest では、設定のファイルに書いた数より、渡した数が優先されます。vitest の `fileParallelism: false` のように直列で流すと書いてあれば、渡しません。設定に書いた 2 以上の数を守らせるときは、`test.suites[]` の `command` にその数を書きます

種類ごと・suite ごとの本数、使った CPU の時間、待った時間と、割り当てが上限に達していた時間の割合は、`ndf test-slot report --since 1d` で読めます。コンテナの中で使った CPU は測れないので、`unmeasured_runs` に本数だけが出ます。

値は、リポジトリの `.ndf/resources.json` か PC ごとの設定（`ndf settings set resources.checks.cpu_percent 50 --scope pc`）で変えます。両方にあれば PC の値を使います（`checks.while_working` だけはリポジトリの値）。

```json
{
  "checks": {"cpu_percent": 50},
  "test_slots": {"max_runs": 1}
}
```

| キー | 効くもの | 書かないとき |
| --- | --- | --- |
| `checks.cpu_percent` | 検査全体で使ってよい CPU。使えるコアに対する割合（%） | `70` |
| `checks.test_cpus` | 重いテスト 1 本に割り当てる CPU の数 | `4` |
| `checks.free_cpu_percent` | 検査を始めるのに必要な、空いている CPU。割り当てに対する割合（%）。`0` ならほかの作業の負荷を見ない | `100` |
| `checks.outside_wait_seconds` | ほかの作業の負荷だけを理由に待つ上限（秒） | `600` |
| `checks.hold_starts_seconds` | 検査の待ちがこの長さ（秒）を超えて続く間、計画は新しい Issue と課題発見を始めない。流れている仕事の続きと、人が打った `ndf run` は止めない | `600` |
| `checks.while_working` | 実装と直しのときに AI へ渡す指示で、途中で流してよいとする範囲。`touched` なら、途中は触った所のテストと変えたファイルの静的解析だけで、全体の型検査と lint は 1 まとまりの変更の終わりに 1 回流すと伝える。`whole` なら、全体の型検査と lint を途中でも何度でも流せると伝える | `touched` |
| `test_slots.max_runs` | 同時に流す重いテストの本数。AI を同時に起動できる数も、この値から決まる | CPU とメモリから決める |
| `test_slots.memory_floor_mib` | 使えるメモリの下限（MiB）。割ったら、どの検査も待つか止める | 全体の 10%（最小 2048） |
| `test_slots.wait_limit_seconds` | どの検査にも当たる、待ちの上限の秒 | NDF の既定 |

AI の起動は、検査の CPU を数えません。検査が上限を使い切っていても待たずに起動し、同時に起動できる数も減りません。

工程ごとに流す検査の範囲は、次の表のとおりに決めています。テストを CI に任せる設定では、検査の工程とレビューの直しの後に手元で流すのは静的解析だけです。

| 時点 | 流すもの | だれが決めるか |
| --- | --- | --- |
| 実装・直しの途中 | 触った所のテストと、変えたファイルの静的解析（suite の scope_command）。範囲を絞れない型検査などは、1 まとまりの変更の終わりに 1 回 | AI への指示（while_working） |
| 検査の工程 | 変更に関係する suite（paths が変えたファイルに当たるもの）を 1 回。同じ中身で通ったものは流さない | スクリプト |
| レビューの直しの後 | 直した所に関係する suite だけ。直しの前に通り、paths の中身が変わっていないものは流さない | スクリプト |
| マージの前 | 全体。手元か CI のどちらか一方で、ci.required_checks・test.ci.only・test.strategy の設定に従う | スクリプトと CI |

- `paths` を書いていない suite は、どのファイルを変えても流します。`paths` を狭く書きすぎると、見落とした失敗に CI で初めて気づきます
- 「同じ中身」は、`paths` に当たるファイル（書いていなければすべてのファイル）と設定が、通ったときから変わっていないことです
- AI が suite の `command` をそのまま打って通ったものも、流し直しません。`| tail` などをつなぐと数えません

検査かどうかは、`.ndf/project.json` の `test.suites` で見分けます。型検査と lint で対象になるのは、suite の `command` と、その語を順にすべて含むコマンド（`npm run typecheck -w apps/web` など）と、`runner` を打つコマンド（`npx tsc --noEmit -p .` など）です。`npm run typecheck:web` のように別の名前のスクリプトは対象になりません。
PHP では、`php vendor/bin/phpunit` と、`php artisan test`（`runner` が `phpunit` の suite があるとき）も対象です。`composer test` のような `composer <名前>` は、`composer.json` の `scripts` に書いたコマンドで見分けます。
`ndf test-slot run -- '<コマンド>'` で明示して流すと、`test.suites` に無いコマンド（スクリプトに包んだテストなど）も、重いテストとして数えます。軽いテストをほかのコマンドと `&&` などでつないだものも同じです（`cd` などと、`| tail` のように出力を受けるだけのコマンドは数えません）。
`command` の後ろに語を足したコマンド（`npm test unit` など）は、対象の語がすべてファイル名の形（`src/a.test.ts` など）でなければ重いテストです。
設定が誤っているか、順番の記録を読み書きできなければ、待たせずに流します。`ndf test-slot run -- '<コマンド>'` を打つと、設定の直す箇所が出ます。

前のバージョンにあった `lint_slots` と `test_slots.scoped` は外しました。残っていても NDF は止まらず、読まずに動きます。消すには `ndf settings migrate --root <リポジトリ>` を打ちます。

## Hooks

hook は Claude Code と Codex のどちらも `hooks/entry.py` の 1 つのエントリポイントから呼ばれ、事象と Tool が当たる guard を順に動かします。
guard の一覧と順序は `contracts/hooks/guards.json`、閾値は `contracts/limits/`（1 方針 1 ファイル）にあります。

| guard | 事象 | すること |
| --- | --- | --- |
| `context-limit` | PreToolUse・PostToolUse | 文脈の量が判断開始の値（既定 400,000）以上なら利用者の入力ごとに 1 度知らせ、運用上限（既定 450,000。`NDF_CONTEXT_LIMIT`）以上なら引継ぎに要る呼び出し（引継ぎ文書の Read・Write・Edit、TaskStop とその読み込み（ToolSearch の `select:TaskStop`）、`ndf records handoff check` と `ndf relay context record` だけの Bash）を除いて止め続ける。上限の延長の回答を待つ間は止めず、延ばした会話では 2 つの値を 100,000 ずつ高く読む。サブエージェントは見ない |
| `heredoc` | PreToolUse（Bash） | 区切りを引用符で囲まないヒアドキュメントの本文にコマンド置換があるか、文書の引数（`--body`・`--title`・`git` の `-m` など）の二重引用符の中にバッククォートがあれば止める |
| `sleep` | PreToolUse（Bash） | 前景のループの中の `sleep` と前景の長い `sleep` の待ちを止め、Monitor か背景の起動を勧める |
| `process-wait` | PreToolUse（Bash） | `pgrep -f` / `pkill -f` をループで繰り返す待ちを止め、完了マーカーのファイルか Monitor で待つよう勧める |
| `human-action` | PreToolUse（Bash） | 会話を起動したフロント（`NDF_ASK_SCREEN`）があるとき、人の操作を待つコマンド（`gh auth refresh`・`gh auth login`）を前景で打つ呼び出しを止め、`run_in_background` で裏で流すよう返す |
| `ask-forward` | PreToolUse（AskUserQuestion） | 質問を中継へ渡し、待ちの知らせを送信待ちへ書く |
| `kids-ask` | PreToolUse（AskUserQuestion） | 設定 `kids.stage` がある子どもの会話で、作品の中で戻せることのほかの質問を止め、`ndf ask` で見守る人へ出すよう返す |
| `ask-redirect` | PreToolUse（AskUserQuestion） | 会話を起動したフロント（`NDF_ASK_SCREEN`）があるとき、複数を選ぶ質問のほかは止め、`ndf ask` で出し直すよう返す。承認ゲート（`ndf-gate:`）は `ndf run` の承認待ちとしてフロントに出す道を返す |
| `ask-unread` | SessionStart | 会話を再開したとき、止まっている間に届いた `ndf ask` の回答を 1 回だけ渡す |
| `ask-waiting` | SessionStart | そのリポジトリに回答を待つ `ndf ask` の質問があれば、短い ID と要約を 10 件まで渡す。NDF が起動した AI には出さず、子どもの会話には件数だけを書く |
| `stop-wait` | Stop | 最後の応答が AskUserQuestion を使わずに本文で回答を待つなら書き直しを求める。`ndf ask` の回答待ちは通す。NDF が非対話で起動した子の会話は見ない |
| `relay-busy` | SessionStart・PreToolUse | 中継の下で、バックグラウンドの作業と監視の開始を記録する。作業の開始を記録できないときは、その呼び出しを拒否する |
| `relay-marker` | Stop | 中継の下で、残るバックグラウンドの作業の件数を記録し、最後の応答の `ndf-next` のブロックを中継へ渡す（作業が残る間は渡さずに応答を続けさせる） |
| `turn`・`session`・`unattended` | UserPromptSubmit・SessionStart ほか | 数え手の数え直し・hook の予算の検査・人のいない実行の報告 |

**利用者が guard を止めるのは環境変数 `NDF_HOOK_OFF` です。** 名前をカンマでつなぐか、`all` ですべてを止めます
（例 `NDF_HOOK_OFF=sleep,heredoc`）。

nd-factory のミッションのセッションでは、環境変数 `NDF_MISSION_SESSION` が、操作を止める guard だけ（`contracts/hooks/guards.json` の
`mission_off` の 10 個。外へ出る操作の guard `beginner-outbound` も、子どもの会話のほかでは止めません）と、Skill の本文の行いの縛りを外します。承認ゲートの回答は、このセッションでも人が行います。

Codex の hook は Codex 側で明示的に有効化するまで実行されません。`~/.codex/config.toml` の `[hooks.state]` に対象 hook の
`enabled = true` が必要です。`/hooks` で対象 hook を確認し、利用するプロジェクトで有効化してください。

### worktree 運用

開発の変更を `.worktrees/` の worktree の中で行い、リポジトリを clone したディレクトリ（メインディレクトリ）では行わない運用を
支えます。設定ファイル `.ndf/worktree.json` は `/ndf:worktree` を起動すると手順 0 で作られます。手で作るなら次を実行します。

```bash
"$NDF/bin/ndf" worktree init
```

```json
{
  "version": 1
}
```

メインディレクトリに残った未コミットの変更の案内は `ndf worktree session` が出します。手順は `/ndf:worktree` にあります。

### NDF が作る記録の保存先

NDF の記録のうち機械だけが読むものは、メインディレクトリの `.ndf/var/` に置きます。ステートマシンの DB と耐久の記録・
ロック・worktree レジストリ・退避した worktree・リリース記録の共有・cross-review と cross-refactoring の作業場所です。
どの linked worktree から打っても同じ位置になり、`.git/` の下には何も作りません（前のバージョンから移した後に残る
目印を除きます）。

- 追跡しないフォルダは、NDF が用意するときに `*` だけの `.gitignore` を中に置いて無視させます。根の `.gitignore` と
  `info/exclude` への登録は不要です
- **`.ndf/` の下の追跡しないディレクトリ（`.ndf/var/`・`.ndf/notes/` など）は、`git clean -fdx` で消えます。**
  消えるのは NDF の進行中の作業の記録だけではありません。`.ndf/var/worktree-trash/` に退避した利用者のファイル
  （`.env` や未追跡のメモ。Git に無いので戻せません）と、`.ndf/var/testenv-env/` に置いた資格情報も消えます。
  打つ前に、必要なものを別の場所へ写してください
- `.gitignore` の `*` は git にしか効きません。リポジトリのディレクトリを丸ごと読むツール（`docker build .`・
  デプロイのアーカイブ）を使うプロジェクトは、`.ndf/` をそのツールの除外（`.dockerignore` など）に入れてください。
  `.ndf/var/worktree-trash/` には、外した worktree の追跡していないファイル（`.env` など）が入ります
- 手順書を読んで動く AI は、保存先のパスを自分で組まずに `ndf places path <名前> [--prepare]` で受け取ります
- 前のバージョンが `.git/ndf/` に書いた記録は、初めて開くときに `.ndf/var/` へ移します。手順は、この変更を出したバージョンの
  GitHub Release の移行の手順にあります（「更新情報」）

### 依存の更新を探すときに外へ送るもの

`ndf supervisor` は、Renovate や Dependabot が受け持っていない依存（パッケージ・GitHub Actions・サブモジュールなど）の新しいバージョンを探します。そのときに外へ送る項目と送り先です。
設定の `queue.dependencies` を `false` にしたリポジトリの依存は、探さず、何も送りません。サブリポジトリ自身の依存は、メインリポジトリの設定 `queue.sub_patrols` で選んだときだけ探します。

| 送り先 | 送る項目 | 送らないもの |
| --- | --- | --- |
| OSV（`api.osv.dev`。公開の脆弱性の一覧） | 公開のレジストリ（`registry.npmjs.org`・`pypi.org`）から取得していると分かる依存の、レジストリの種類・名前・今のバージョンと新しいバージョン | 独自のレジストリ・git・パスの依存、取得元の分からない依存、リポジトリの名前とコード |
| npm のレジストリ（`registry.npmjs.org`） | 検索に使う道具（Renovate の CLI）の取得の要求 | GitHub と npm の認証 |
| 依存を書いたファイルにある取得元（npm・PyPI・コンテナのレジストリ、git のサーバーなど） | 依存の名前（Renovate の CLI が、新しいバージョンを尋ねる） | GitHub のトークン、npm と AI の認証 |
| GitHub と、git の参照・サブモジュールの取得元 | 取得元のリポジトリの名前と、今のバージョンかコミット（`gh` と git の認証で読む） | — |
| 設定してある AI（Claude） | 依存の名前とバージョン、動く環境の条件、取得元のリリースノートかコミットの題 | リポジトリのコード |

Renovate の CLI は、状態の保存先の `dependency-cli/` に置き、7 日ごとに取得し直して古いバージョンを消します。

### 学習の設定を確かめる

`ndf training check` は、アカウントの「入力を学習に使う」設定を確かめます。学習に使う設定（On）なら、その設定を Off へ書き換え、
読み直して Off になったかを確かめます。結果は 1 行の JSON で、終了コードが 0（すべて学習に使わない）のときだけ入力を渡してよい、
という使い方をします。`--runtime` は `claude` と `codex` です。

```bash
"$NDF/bin/ndf" training check --runtime claude
```

- 書き換えはアカウント全体に効きます（ブラウザの claude.ai・ChatGPT の設定も Off になります）。学習に使う設定のままに
  しておきたいアカウントでは、NDF プラグインを使わないでください
- 書き換える設定は、claude が `grove_enabled`（Help improve Claude）、codex が `training_allowed`・`codex_training_allowed`・
  `codex_training_allowed_v2`（「すべての人のためにモデルを改善する」と Codex の環境の学習）です。On のものだけを Off にします
- 書き換えたときは、書き換えたキー・前の値・後の値・時刻が、結果の `items` の `rewrites` と、状態の保存先の `training.json` に残ります
- 書き換えに失敗したとき（書き込みが受け付けられない・読み直しても On のまま）は、起動を断ります。理由の文に、手で Off にする場所
  （claude は claude.ai の設定の「プライバシー」、codex は ChatGPT の設定の「データコントロール」と Codex の設定）と、
  Off にした後に打つ `ndf training check --runtime <担当>` が載ります

NDF が claude・codex を起動するとき、確かめた記録が無いか期限切れなら、その場で同じ確認（書き換えを含む）をして記録します。
書き換えられなかったか確かめられなかったときだけ起動を断ります。`ndf refactor run`・`ndf cross-review run` は、断られた相手役を
起動せず、その席を Claude Code の読むだけの起動で埋めます。

**NDF プラグインを使っている間は、会話で使っているアカウントの設定も 1 日に 1 回確かめ、On なら Off にします。** 会話の開始と
文の送信のときに hook が前の確かめの期限（24 時間）だけを見て、切れていれば裏で確かめます。会話は待たせず、期限の中では通信しません。
確かめられなかったとき（通信の失敗・トークンの期限切れ）は、10 分より後の会話の開始か文の送信で確かめ直します。Off に書き換えたときと、
Off にできなかったときは、次に文を送ったときに会話で 1 回だけ知らせます。できなかったときの知らせには、手で Off にする場所が載ります。
この hook だけを止めるときは、環境変数 `NDF_HOOK_OFF` に `training` を入れます（NDF が AI を起動するときの確かめは止まりません）。

登録したアカウントの設定の一覧は `ndf relay account list` で見られます。打つたびに確かめ、`学習` の列（端末の幅が足りなければ省きます）に Off・On・不明（確かめられない。
理由は表の下）を出します。一覧は読むだけで、設定を書き換えません。

## Slack 通知

利用者の回答か承認が無いと進まない時点でだけ、Slack へ知らせます。選択式の質問（`AskUserQuestion`）と、
応答が本文で回答を待って終わったとき（`Stop`）に、hook が知らせを送信待ちへ書き、送り手が切り離して Slack へ送ります。
送れなかった知らせは残り、次の起動で送り直します。

利用プロジェクト側で以下の環境変数を設定します（`.env` からも読みます。既に環境にある値は上書きしません）。

```bash
SLACK_BOT_TOKEN=xoxb-...
SLACK_CHANNEL_ID=C0123456789
SLACK_USER_MENTION=<@U0123456789>
```

| 変数 | 意味 |
| --- | --- |
| `SLACK_BOT_TOKEN` / `SLACK_CHANNEL_ID` | 必須。無ければ何も送りません |
| `SLACK_USER_MENTION` | 任意。メンション付きで送ります |

機密値は `.env` などで管理し、リポジトリへコミットしないでください。

## 外部 AI 委譲

`/ndf:external-ai` skill または `corder` エージェントから外部 AI 委譲を使う場合は、利用環境に
Codex CLI をインストールしてログインします。

```bash
npm install -g @openai/codex
codex login
```

`/ndf:pr-review <PR番号> agy` や `/ndf:cross-review --pr <PR番号> --reviewer agy` で agy 委譲を使う場合は、利用環境に
Antigravity CLI をインストールしてログインします。ログインの手順は初回の対話起動にあり、
`agy models` が終了コード 0 で終われば認証済みです。

```bash
curl -fsSL https://antigravity.google/cli/install.sh | bash
agy          # 初回だけ。ブラウザでログインする
agy models   # 認証確認
```

## Codex の暗黙起動抑止

Codex へ配る Skill のうち frontmatter が `disable-model-invocation: true` のものは、`ndf manifests render` が
`skills/<name>/agents/openai.yaml` に `policy.allow_implicit_invocation: false` を書き、**Codex の暗黙起動 (モデルが自分で選んで起動する経路) を抑止**します。
該当するのは次の 1 個です。頼みごとの文からは起動しないので、利用者が名前を指して起動します。

| Skill | すること | Codex での起動 |
| --- | --- | --- |
| `issue-discovery` | プロジェクトの MVV に照らして問題を洗い出し、Issue にする | `$ndf:issue-discovery` |

環境ブランチへ PR を出す手順（cherry-pick・deploy）は `ndf-policies` の
`references/` にあり、本文で「利用者が明示して頼んだときだけ行う」と定めています。

**プラグイン Skill は、プラグイン名を付けた `$ndf:<skill 名>` で起動します。Skill 名だけを書いても起動しません**
（codex-cli 0.180.0 の `codex exec` で確かめました）。`$ndf:<skill 名>` で起動しないバージョンでは、SKILL.md の絶対パスを示して
「このファイルを読んで従って」と頼みます。実体は Codex のプラグインキャッシュ（ワークスペースの外）にあります。

```text
$CODEX_HOME/plugins/cache/<marketplace>/<plugin>/<version>/skills/<skill>/SKILL.md
# 既定 ($CODEX_HOME=~/.codex) の例:
# ~/.codex/plugins/cache/ai-plugins/ndf/14.0.3/skills/issue-discovery/SKILL.md
```

実体のパスは `codex plugin list` で確かめます。

```bash
codex plugin list | grep 'ndf@ai-plugins'
# => ndf@ai-plugins  installed, enabled  14.0.3  <path>
```

Claude Code では `disable-model-invocation: true` とスラッシュコマンドで同じ役割を果たします。

## 実機検証の記録

kiro-cli の実機検証と、Skill 数がコンテキスト量へ与える影響の実測は
[docs/field-test-records.md](docs/field-test-records.md) にある。
**その時点の実測であり、以後の構成変更には追随しない。**

## 変更するとき

Skill の実体は `skills/` の 1 箇所だけです。ランタイムごとのコピーはありません。変更したら
[CONTRIBUTING.md の「手元での検証」](../../CONTRIBUTING.md#手元での検証)の検証を実行してください。
frontmatter の規約は [skills/AUTHORING.md](skills/AUTHORING.md) にあり、
`python3 scripts/check-skill-frontmatter.py` でチェックします。
