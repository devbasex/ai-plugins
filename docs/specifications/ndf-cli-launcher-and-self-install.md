# ndf コマンドのランチャーと `ndf self`: uv で入れた 1 つの `ndf` が、コンテナを作り直しても残り、ほかのコンテナと取り合わずに動く

端末で打つ `ndf` は、uv の tool として入れた小さなランチャー（パッケージ `ndf-cli`）1 つである。ランチャーは起動のたびに有効な導入済みのプラグインを探し、その `bin/ndf` を同じ引数で exec する。何もファイルに書かない。入れる・外す・古いエントリポイントの片付けは `ndf self install`・`uninstall`・`status` が行う。あわせて、利用者が端末で打つ `claude` を `ndf relay run` へ渡す `claude` 関数を、シェルの設定のファイル `ndf.sh` に置く。

由来は #5214（ https://github.com/devbasex/ai-plugins/issues/5214 ）である。

## 用語

用語の定義の正は用語集（[docs/glossary.md](../glossary.md)）にある。この文書で使う主な語は次のとおりである。

| 用語 | この文書での意味 |
| --- | --- |
| ランチャー | `uv tool install` で入れる `ndf` のコマンド（パッケージ `ndf-cli`・モジュール `ndf_cli`）。起動のたびに導入済みのプラグインを探し、その `bin/ndf` を呼ぶだけで、何も書かない |
| シェルの設定のディレクトリ | 対話シェルが起動のたびに直下の `*.sh` を読み、作り直しても残るディレクトリ。環境変数 `DEVBASE_SHELLRC_DIR` が指す（devbase の環境） |
| `ndf.sh` | `ndf self install` が置くシェルの設定のファイル。PATH を足す行と `claude` 関数を持つ |
| `claude` 関数 | 利用者が端末で打つ `claude` を `ndf relay run` へ渡すシェルの関数 |
| 古いエントリポイント | NDF 11.2 までの `relay.py`・`relay.root`・`relay.version`・`ndf-relay` と、それを呼ぶ 10.x の `claude` 関数のシェルの設定（`shellrc`・`ndf-relay.sh`） |
| 入れ元 | `ndf self install` を動かしているプラグインのディレクトリ（ローカルのパス） |

## 構成要素

| 要素 | 場所 | 責務 |
| --- | --- | --- |
| ランチャー | `plugins/ndf/cli/`（`pyproject.toml` の `[project.scripts]` が `ndf = "ndf_cli.launch:main"`） | 標準ライブラリだけで、有効で今の作業場所に当てはまる導入を探し、その `bin/ndf` を exec する。自分のパッケージのダイジェストを `NDF_LAUNCHER_DIGEST` で子へ渡す。モジュールは起動（`launch.py`）・Claude Code の判定（`claude.py`）・Codex の判定と信頼（`codex.py`・`codex_trust.py`）・設定の読み取り（`sources.py`）・保存先（`places.py`）・結果の形（`report.py`）・ダイジェスト（`digest.py`）に分ける |
| 自分の導入 | `plugins/ndf/src/ndf/domains/entry/`（`cli.py`・`place.py`・`legacy.py`）。サブコマンド `ndf self` | `install`・`uninstall`・`status`。保存先の決定、入れ元の確かめ、持ち主の確かめ、変える前の表示、uv の起動、NDF が入れた Python の記録、`ndf.sh` と rc の 1 行、古いエントリポイントの片付け |
| 古いエントリポイントの表 | `plugins/ndf/contracts/domains/entry-legacy.json` | 片付けが消す名前・保存先・マーカー・配った形の中身の型と、検査が除く箇所（`allowed_paths`）。古い名前を持つのはこの表と、表を読むテストだけである |
| 古い名前の検査 | `ndf check` の規則 `legacy-entry`（`plugins/ndf/src/ndf/checks/legacy_entry.py`） | 下の「常に成り立つ条件」の範囲に古い名前が無いことを確かめる |
| ランチャーの食い違いの確かめ | `plugins/ndf/src/ndf/cli.py`（`entry.cli.launcher_hint` を呼ぶ） | `NDF_LAUNCHER_DIGEST` を読んだ直後に自分の環境から外し、プラグインのランチャーのダイジェストと違えば入れ直しの 1 行を標準エラーへ出す |
| `ndf --version` | `plugins/ndf/src/ndf/cli.py` | `ndf <バージョン>`（`plugin.json` の `version`）を出して 0 で終わる |
| `bin/ndf` | `plugins/ndf/bin/ndf` | 本体の仮想環境を作るのに使った uv のパスを `NDF_UV_BIN` で子へ渡す |

## 背景

この仕組みを入れる前は、端末の `ndf` は `~/.local/bin` のシェルのスクリプト → 共有の `~/.claude/ndf/relay.py` → プラグインの `bin/ndf` の 3 つを通っていた。次の 3 つが問題だった。

- devbase では `~/.local/bin` がコンテナの作り直しで消え、claude を 1 度起動するまで端末から `ndf` を打てなかった
- `relay.py` が読むプラグインルートの向き先（`relay.root`）が共有の `~/.claude` にあり、コンテナごとに違うパスを書き合った。ほかのコンテナにしか無いパスを指すと `ndf` が止まった
- エントリポイントが `ndf` と `ndf-relay` の 2 つあった

決定と理由（結論だけ）:

| 決定 | 理由 |
| --- | --- |
| `ndf` を「プラグインを探して呼ぶだけ」のランチャーにし、本体を tool の環境へ入れない | 本体はプラグインルートからの相対で `contracts/`・`skills/` を読むので、入れた先では動かない。ランチャーならプラグインの更新に入れ直し無しで追従する |
| 向き先を書かず、起動のたびに導入の記録から探す | 共有の保存先にコンテナごとに違う値を書かなければ、取り合いが起きない |
| ランチャー自身の古さは、パッケージの中身のダイジェストで確かめる | ランチャーのコードを変えれば、人がバージョンを上げなくても値が変わり、入れ直しの案内が必ず出る |
| devbase ではシェルの設定のディレクトリの下に入れる | 作り直しで残る保存先は共有ボリュームと、そこへの symlink だけである |
| `ndf relay install` を `ndf self` に置き換える | 入れる・外す・片付けを 1 回で済ませる。自分自身の導入を `self` と呼ぶ形は rustup・uv に倣った |
| SessionStart とラッパーは古いエントリポイントに触れない | 置き直しと向け直しの手当てそのものを無くす。ラッパーの大きなバージョン上げの停止は、再実行の案内（`MAJOR_CHANGED_LINE`。端末のラッパーは履歴のコマンドへ `NDF_RELAY_AGAIN` を付ける形。[ndf-relay-major-upgrade-rerun.md](ndf-relay-major-upgrade-rerun.md)）だけを出す |
| 片付けは、マーカーがあり中身が配った形と同じファイルだけを消す | マーカーを残したまま利用者が編集したファイルを、上書きや削除で戻せなくしない |
| 変える前にパスと置く中身を出し、打ったコマンドを同意とする | シェルの設定を黙って書き換えない。利用者が書いた行（秘密を含みうる）は出さない |
| 上書きと削除は、NDF が置いたと確かめたものに限る | 利用者や別のパッケージのファイルを消さない |
| `ndf.sh` に `claude` 関数を置く | development-workflow の手順は「利用者が `claude` と打つとラッパーが挟まる」ことを前提にする |
| 入れ元は導入済みのプラグインのディレクトリだけにし、git の URL から入れない | ref を固定しない git の URL は main を指し、バージョン上げの承認の前のコードが利用者の端末で動く経路になる |

## 対象範囲

- 対象: Claude Code のセッションの外で打つ `ndf`（端末・tmux・Codex）、`ndf self`、`ndf --version`、`ndf.sh`、古いエントリポイントの片付け、規則 `legacy-entry`
- 対象外: Claude Code のセッションの中の `ndf`（プラグインの `bin/` が PATH の先頭にあり、プラグインの `bin/ndf` が使われる）。端末へ出す前置き `ndf-relay:` と tmux のソケット名 `-L ndf-relay`（表示の名前で、変えない）

## 仕様

### 常に成り立つ条件

- ランチャーは何もファイルに書かない。共有の `~/.claude` の下に、コンテナごとに違うパス（プラグインルート・venv の場所）を書くものは無い
- ランチャーが起動するのは、利用者が有効にしていると確かめられた導入だけである。確かめられない（管理の設定が読めない・ランチャーが再現できない方針が効く）ときは、起動しない側に倒す
- `ndf self install`・`uninstall` は、変える前の表示を出してから変える。表示する操作は、実際に変えるときと同じ判定で決める
- 消す・上書きするのは、NDF が置いたと確かめたものだけである。利用者が書いた行は、画面にも結果 JSON にも出さない
- 導入は `relay.py`・`relay.root`・`relay.version`・`ndf-relay` を新しく作らない
- `plugins/ndf/src`・`skills`・`hooks`・`contracts`・`agents`・`README.md`・`.claude/skills` の下の通常のファイル（シンボリックリンクと、走査から除くディレクトリの下を除く）に、正規表現 `relay\.py|relay\.root|relay\.version|ndf-relay run|bin/ndf-relay` に当たる行は、表 `entry-legacy` の `allowed_paths` の外に無い（規則 `legacy-entry`）

### ランチャーの探し方

| 順 | 探す所 | 候補にするもの |
| --- | --- | --- |
| 1 | `<CLAUDE_CONFIG_DIR か ~/.claude>/plugins/installed_plugins.json` | キーが `ndf@` で始まる行の各要素のうち、(a) `scope` が `user` か `managed`、または `projectPath` が今の作業ディレクトリかその祖先で、(b) 下の「Claude Code の有効の判定」で有効なものの `installPath` |
| 2 | `<CODEX_HOME か ~/.codex>/plugins/cache/<マーケットプレイス>/ndf/*/` | 下の「Codex の有効の判定」で `enabled` が `true` と確かめられたマーケットプレイスのものだけ |

- 候補のうち `bin/ndf` が実行でき、`.claude-plugin/plugin.json` の `version` を読めるものから、バージョン（数の組で比べる）の最も大きいものを選ぶ。ほかのコンテナにしか無いパスは「`bin/ndf` が実行できない」ので外れる
- 最も大きいバージョンが並ぶときは、ランチャーの入れ元が候補にあればそれを選び、無ければ先に並べたもの（Claude Code → Codex）を選ぶ。入れ元は、プラグインのディレクトリから直に打ったときはそのディレクトリ、uv で入れたランチャーでは uv が残す `direct_url.json` が指すディレクトリである。バージョンを上げずに試用のバージョンを導入しても、同じ試用のバージョンへ渡すためである
- 選んだ `bin/ndf` を `os.execve` で同じ引数のまま起動し、`NDF_LAUNCHER_DIGEST` にパッケージのダイジェストを入れる。ダイジェストは、パッケージの `.py` のファイルすべてを相対パスの順に並べ、各ファイルの「相対パス・NUL・中身」を順に SHA-256 へ通した値である。計算は `digest.py` の 1 か所にあり、本体はこのファイルをパスで読み込んで同じ関数を呼ぶ
- 起動先を選べず、管理者の方針や組み合わせ方で外した導入があれば、外した理由の 1 行を導入ごとに出して終了コード 3（`precondition`）で終わる。それ以外で候補が無ければ、探した所と `/ndf:install-wrapper` の案内を 1 行出して終了コード 3 で終わる
- 設定のファイルは、判定に要るときだけ 1 回の起動で多くて 1 回読み、すべての導入の判定で使い回す。Claude Code の設定は今の作業場所に当てはまる導入があるときに、Codex の設定は Codex のキャッシュに NDF があるときに読む

**Claude Code の有効の判定**: 次のファイルを上から順に読み、`enabledPlugins` にそのキーを持つ最初のファイルの値が `true` のときだけ有効とする。どこにも項目が無ければ無効とする。

1. 管理の設定のファイル（Linux は `/etc/claude-code/managed-settings.json` と `managed-settings.d/*.json`、macOS は `/Library/Application Support/ClaudeCode/` の同じ 2 つ）。Claude Code と同じ規則で重ねる。単一の値は後のファイルで置き換え、一覧はつなげて重複を除き、表は項目ごとに重ね、`extraKnownMarketplaces` は同じ名前だけを置き換える。名前が `.` で始まるファイルは読まない
2. `<今の作業ディレクトリ>/.claude/settings.local.json`
3. `<今の作業ディレクトリ>/.claude/settings.json`
4. `<CLAUDE_CONFIG_DIR か ~/.claude>/settings.json`

管理の設定の源は、サーバー管理設定のキャッシュ（`remote-settings.json`）・macOS の MDM（`com.anthropic.claudecode` の plist）・管理の設定のファイルの 3 つである。次の規則で扱う。

- どれか 1 つの源でもそのキーが `false` なら無効とする
- `true` で有効とするのは、方針の項目を持つ最も上の源（`first-wins` で Claude Code が選ぶ源）の値だけである。`managedSourcesBehavior` が `merge` でも、この選び方を変えない。`merge` は Claude Code v2.1.242 以降でだけ効き、ランチャーは評価する Claude Code のバージョンを確かめられないためである。`merge` のせいで外したときは、未導入とは別の 1 行で原因と直し方を出す
- サーバー管理設定のキャッシュは、最も上の源として読む。実物の形は管理の設定のファイルと同じ表（`enabledPlugins`・`extraKnownMarketplaces` など）である。12.0.0 までは、形を確かめていないことを理由に、キャッシュがあれば中身によらず Claude Code のどの導入も候補にしなかった。そのため、サーバー管理設定を受けた利用者は `ndf self install` で入れられなかった（#5757）
- Claude Code が選ぶ源の `policyHelper` と、どの源にあっても偽でない `forceRemoteSettingsRefresh` があれば、Claude Code のどの導入も候補にしない
- 源のファイルがあるのに読めないときは、どの導入も有効と扱わない。有無は `Path.exists()` ではなく、開いたときに「無い」と返ったかで決める（`Path.exists()` は権限の誤りでも偽を返す）
- 管理以外の設定のファイルが読めないときは、その設定が無いものとして扱う

**取得元の方針の判定**: 管理の源が `strictKnownMarketplaces`（別名 `allowedMarketplaces`）・`blockedMarketplaces`・`extraKnownMarketplaces`（別名 `additionalMarketplaces`）を持つときだけ、`<CLAUDE_CONFIG_DIR か ~/.claude>/plugins/known_marketplaces.json` の `source` を読んで比べる。取得元の記録が無いマーケットプレイス、禁止リストに当たるか判定できないもの、許可リストに当たらないもの、管理者が同じ名前で別の取得元を指定したものは外す。比べ方の詳細は `cli/src/ndf_cli/claude.py` にある。

**Codex の有効の判定**: `[plugins."ndf@<マーケットプレイス>"]` の `enabled` を、次の順に読んで、その表に `enabled` を持つ最初のファイルの値で決める（Codex 0.173.0 の設定の層の順）。

1. macOS の MDM（`com.openai.codex` の `config_toml_base64`）
2. `/etc/codex/managed_config.toml`
3. プロジェクトのルートから作業ディレクトリまでの各 `.codex/config.toml`。作業ディレクトリに近いものから、信頼されたディレクトリのものだけ読む
4. `<CODEX_HOME か ~/.codex>/config.toml`
5. `/etc/codex/config.toml`

- プロジェクトのルートは `project_root_markers`（無ければ `[".git"]`）で、信頼は `[projects."<絶対パス>"]` の `trust_level` で決める。ディレクトリ → プロジェクトのルート → Git のリポジトリの順に信頼を探し、最初の値が `trusted` のときだけ読む。linked worktree の `.git` のファイルは、`gitdir`・`commondir` の記録が元のリポジトリと食い違わないと確かめたときだけ元のリポジトリとする。記録のファイルは、シンボリックリンクでない通常のファイルで 64 KiB 以内のときだけ読む（`codex_trust.py`）
- 管理要件（`/etc/codex/requirements.toml` と MDM の `requirements_toml_base64`）が次のどれかに当たると、Codex の導入をすべて候補から外す。`plugins` の機能を固定する最も上の値が `true` 以外、機能の表（`[features]`・旧名 `[feature_requirements]`）や `[marketplaces]` の表が Codex の受け付けない形、取得元を制限している（`restrict_to_allowed_sources = true`）、`config_server` キーがある、重ねた `features` が Codex の受理しない形、管理要件が固定した認証方式（`runtime_agent_instances` の `mode`）と設定が食い違う
- 重ねた `features` の `plugins` が `true` 以外なら、Codex の導入を候補にしない
- MDM・管理の設定・管理要件・システムの設定のどれかがあるのに読めないときは、Codex のどの導入も候補にしない

### ランチャーの食い違いの確かめ

本体の `_run` は、サブコマンドの振り分けの前に `NDF_LAUNCHER_DIGEST` を読み、すぐに自分の `os.environ` から外す。値がプラグインの `cli/src/ndf_cli/` のダイジェストと違えば、入れ直しの 1 行（`ndf self install`）を標準エラーへ出して続ける。外すので、子のプロセス（claude・tmux・hook）の中の `ndf` は 1 行を出さない。値が無ければ確かめない。

### `ndf self install`

引数は `--dry-run`（変える前の表示だけを出し、利用者の環境を何も変えない）と `--no-claude-function`（`ndf.sh` に `claude` 関数を書かない）である。`--dry-run` でも、本体の仮想環境が無ければ `bin/ndf` が作って同期する。これは NDF のプラグイン自身の実行のためのキャッシュで、利用者の環境には数えない。

```mermaid
flowchart TD
  A[ロックを取る] --> B[入れ元が有効な導入の候補かを確かめる]
  B --> C[保存先を決める]
  C --> D[".ndf・保存先の ndf・前の導入の実行ファイルの持ち主を確かめる"]
  D --> E[変える前の表示]
  E --> F["Python の記録を締め、専用のディレクトリを用意する（devbase）"]
  F --> G["uv tool install --force"]
  G --> H[Python を記録する]
  H --> I["ndf.sh を置き、rc に 1 行を足す（devbase でなければ）"]
  I --> J[古いエントリポイントを片付け、ロックを解く]
```

`--dry-run` はロックを取らず、何も作らずに表示までで終わる。表示までの確かめで止まるときは、どのファイルも変えない。

**入れ元の確かめ**: 入れ元が、ランチャーの `candidates`（本体は `<プラグインルート>/cli/src` を import の経路の先頭に足して読む。判定を書き写さない）で候補に入るかを確かめる。入らなければ `stopped`・`precondition` で止まる。

**保存先**:

| 環境 | 判定 | ツール・実行ファイル・Python | `ndf.sh` | ロック | 導入の記録 |
| --- | --- | --- | --- | --- | --- |
| devbase | `DEVBASE_SHELLRC_DIR` が空でなく、ディレクトリを指す | `<dir>/.ndf/tools`・`<dir>/.ndf/bin`・`<dir>/.ndf/python` | `<dir>/ndf.sh`（rc は書かない） | `<dir>/.ndf-self.lock` | 無し（`.ndf` の下の記録だけ） |
| それ以外 | 上に当たらない | uv の既定（`uv tool dir`・`uv tool dir --bin`）。Python は uv の既定 | `<XDG_CONFIG_HOME か ~/.config>/ndf/ndf.sh` | `<XDG_CONFIG_HOME か ~/.config>/ndf/self.lock` | `<XDG_CONFIG_HOME か ~/.config>/ndf/self.json` |

- devbase の `.ndf` は NDF が作り、持ち主のマーカー `owner.json` を置く。マーカーを入れた一時のディレクトリを `.ndf` の名前へ移すので、マーカーの無い `.ndf` が途中で残らない。中身があるのにマーカーが無い `.ndf` には触れず、`precondition` で止まる
- devbase でない環境でロックと記録を状態の保存先（`XDG_STATE_HOME`）に置かないのは、`format.json` の無いその保存先を最初の `ndf` の起動が 10.x の旧い状態と判定して退避するためである（#5256 https://github.com/devbasex/ai-plugins/issues/5256 ）
- ロックを待つ上限はコントラクト `entry.self-lock`（120 秒）。ロックのファイルは `uninstall` でも消さない

**打つコマンド**: devbase では `uv tool install --force --managed-python <プラグインルート>/cli` を、子の環境にだけ `UV_TOOL_DIR`・`UV_TOOL_BIN_DIR`・`UV_PYTHON_INSTALL_DIR`（`.ndf/python` の直下の専用のディレクトリ）・`UV_PYTHON_INSTALL_BIN=0` を入れて打つ。それ以外では `uv tool install --force <プラグインルート>/cli`。uv は `NDF_UV_BIN`、無ければ PATH の `uv` である。

**持ち主の確かめ**: `--force` は次の両方を通った後にだけ付ける。

- 保存先の `ndf` が、無い・uv の tool の `ndf-cli` が置いたもの（ツールの環境の中を指す symlink で、その環境の導入記録に記録されているもの）・表 `entry-legacy` のマーカーがあり中身が配った形と同じ 11.x のスクリプト、のどれかである
- 前の導入の記録（`<ツールの保存先>/ndf-cli/uv-receipt.toml` の `[tool] entrypoints` の各 `install-path`）のすべてが、同じ規則で NDF のものである。uv は入れ直しで、この記録のパスを今の持ち主を確かめずに消すためである。ツールの環境があるのに記録が読めないときも止まる

**NDF が入れた Python の記録**（devbase だけ）: Python は `.ndf/python` の直下に NDF が作る専用のディレクトリ（名前は乱数）だけに入れる。記録 `.ndf/python.json` は `installed` と `pending` を持ち、各要素はディレクトリの名前と実体の番号（デバイスと inode）の組である。新しく作ったディレクトリは uv の起動の前に `pending` に書き、uv の成否によらず直後に `installed` へ移す（番号が同じときだけ）。強制終了で `pending` が残ったときは、次の `install`・`uninstall` が持ち主を確かめた後に同じく締める。`installed` に無いディレクトリは撤去で消さない。

**シェルの設定を置くかの判定**（上の行から当てはめる）:

| # | 環境 | 条件 | `ndf.sh` | rc の 1 行 |
| --- | --- | --- | --- | --- |
| 1 | devbase | 無し | いつも置く。`--no-claude-function` なら関数の無い形 | 書かない |
| 2 | devbase でない | `--no-claude-function` で、実行ファイルの保存先が、NDF の `ndf.sh` が足した分（`NDF_SELF_PATH` が同じ保存先を指す）を除いても PATH にある | 新しく書かない。前の NDF の `ndf.sh` があれば撤去と同じ判定で消す | 新しく書かない。前の 1 行があれば除く |
| 3 | devbase でない | 2 に当たらず、`SHELL` が bash か zsh | 置く | 足す |
| 4 | devbase でない | 2 に当たらず、`SHELL` がそれ以外 | 新しくは置かない。前の導入が置いた NDF の `ndf.sh` があれば、今回の指定で置き直す | 足さない。`warnings` に PATH の足し方と `ndf relay run` での起動を出す |

`ndf.sh` の中身（`place.rc_body`）は次のとおりである。`<quoted>` は実行ファイルの保存先を `shlex.quote` で引用したもの（devbase では `DEVBASE_SHELLRC_DIR` の値に `/.ndf/bin` を付けたパス）である。`--no-claude-function` では `function claude` のブロックを書かない。

```sh
# ndf の PATH と claude 関数（ndf self install が置いた。ndf self uninstall で消える）
_ndf_bin=<quoted>
case ":$PATH:" in *":$_ndf_bin:"*) ;; *) PATH="$_ndf_bin:$PATH"; NDF_SELF_PATH="$_ndf_bin"; export NDF_SELF_PATH ;; esac
unset _ndf_bin
function claude {
  if [ -z "${NDF_RELAY_DIR:-}" ] && [ -z "${CLAUDECODE:-}" ] && command -v ndf >/dev/null 2>&1; then ndf relay run -- "$@"
  else command claude "$@"; fi
}
```

| 打った所 | 動くもの |
| --- | --- |
| 中継の外の端末 | `ndf relay run -- <引数>`。引数は `--` の後ろなので、`claude --help` などもそのまま Claude Code へ渡る |
| 中継の中（`NDF_RELAY_DIR` がある） | 本物の `claude`（入れ子にしない） |
| Claude Code のセッションの Bash（`CLAUDECODE` がある） | 本物の `claude` |
| `ndf` が PATH に無い | 本物の `claude` |

定義を `function claude {` の形にするのは、利用者が `alias claude=…` を先に定義していると、`claude() {` の形は bash の起動で構文の誤りになるためである。

rc の 1 行（devbase でない環境だけ。`place.rc_line`）は次のとおりである。`~/.profile` は dash などほかのシェルも読むので、bash か zsh のときだけ `ndf.sh` を読む。

```sh
[ -n "${BASH_VERSION:-}${ZSH_VERSION:-}" ] && [ -f <quoted> ] && . <quoted>  # ndf self install が足した（ndf self uninstall で消える）
```

- 足す先: bash は `~/.bashrc` とログインシェルの起動ファイル（`~/.bash_profile`・`~/.bash_login`・`~/.profile` のうち最初にあるもの。どれも無ければ `~/.bash_profile` を作る）。zsh は `<ZDOTDIR か ~>/.zshrc`。同じ行があれば足さない
- 足したファイルの実体のパスと、NDF が作ったかを導入の記録 `self.json` に残す。撤去は、記録にあるファイルと候補のファイルのすべてから同じ 1 行を除く。導入の後に `SHELL` を変えても除けるためである
- rc がシンボリックリンクなら、リンクを残して実体の末尾へ追記する。同じ実体を指す起動ファイルは 1 つにまとめて 1 回だけ追記し、候補の外の名前ともハードリンクで共有する実体には足さない

**シェルの設定を書き換えるときの守り**:

- 置き換えは、元のファイルの所有者が自分で、元にも一時ファイルにも ACL が無く、所有グループを付けられるときだけ行い、元の権限と所有グループを保つ。Linux は拡張属性 `system.posix_acl_access`、macOS は `ls -lde` の 1 回の出力で ACL を確かめる。確かめられないときは置き換えず、`kept` と手で直す案内を出す
- ハードリンクで共有する rc（リンクの数が 2 以上）からは 1 行を除く置き換えをしない。置き換えると利用者のリンクの関係が壊れるためである
- グループかほかの利用者が書き込める既存の `ndf.sh` は、置き直しも読ませることもしない（`chmod go-w` の案内を出す）
- 判定のときに読んだ実体（デバイス・inode・大きさ・時刻・リンクの数）を、置き換えや削除の直前に確かめ直し、変わっていれば `kept` にする
- 新しく置く `ndf.sh` は、一時ファイルが ACL を受け継いでいないことを確かめてから `os.link` で公開する（同じ名前があれば失敗し、既存の名前を上書きしない）

**配った形と同じかの判定**: シェルが読むファイル（`ndf.sh`・`ndf-relay.sh`・`shellrc`）と 11.x の古いエントリポイント（`ndf`・`ndf-relay`・`relay.py`）は、消す・置き直す・uv に上書きさせる前に、NDF が配った形と比べる。`ndf.sh` は `rc_body` の形（実行ファイルの保存先の 1 行と関数の有無だけが違ってよい）と、ほかは表 `entry-legacy` の `shipped`（バージョンごとの中身の型。パスの部分だけを変数にしたもの）と比べる。パスの部分は、そのバージョンの NDF が書いた引用の形だけを受け、同じ変数はすべて同じパスのときだけ同じとみなす。本文は、リンクをたどらずに開いた通常のファイルだけを読む。違えば残し、`kept` と「配った形と違う行が <数> 行ある」を出す。違う行の中身は出さない。

### `ndf self uninstall`

`install` と同じロックの中で、次の順に行う。

1. devbase で `pending` が残っていれば締める。変える前の表示を出す
2. uv の撤去を打つかを決める。ツールの環境が無ければ飛ばす。環境があるのに導入記録が無いか読めなければ打たず `kept`。導入記録のすべての `install-path` が `ndf-cli` の symlink か無いときだけ、`uv tool uninstall ndf-cli` を `install` と同じ保存先の環境で打つ。1 つでも利用者のファイルなら打たず `kept`。devbase では `.ndf` に持ち主のマーカーがあるときだけ打つ
3. 打つと決めたら、起動の直前に導入記録・各パス・環境の実体が表示のときと同じかを確かめ直す。変わっていれば uv を起動せず、手順 4 以降へも進まない
4. 配った形と同じ `ndf.sh` を消し、devbase でなければ rc の 1 行を除く。古いエントリポイントを片付ける
5. devbase で、ツールの環境が無いときだけ、`python.json` の `installed` にあり実体の番号が同じ Python のディレクトリを消し、記録から外す。`uv python uninstall` は使わない（名前で選び、持ち主を確かめていないリンクも消すため）

devbase の保存先は同じアカウントグループのコンテナが共有するので、`warnings` に「ほかのコンテナでも、入れ直すまで端末の `ndf` が動かない」を 1 行出す。撤去は止めない。

### `ndf self status`

`uv tool list --show-paths` を 1 回だけ打ち（devbase では `install` と同じ保存先の環境変数を渡す）、`ndf` の登録先が実在し `<ツールの保存先>/ndf-cli/bin/ndf` を指すときだけ `present`、ほかは `absent` を出す。`ndf.sh` の状態（関数の有無を含む）・rc の 1 行の有無・残っている古いエントリポイント（`leftover`）も出す。NDF の設定とシェルの設定を書き換えない。uv が 0 以外で終わったときは `ndf` の行を出さず、`warnings` に終了コードを出す。

### 古いエントリポイントの片付け

`install` と `uninstall` の両方が行う（`entry/legacy.py` の `sweep`）。

| 対象 | 保存先 | 消す条件 |
| --- | --- | --- |
| `ndf-relay`・`ndf`（11.x のシェルのスクリプト） | `<XDG_BIN_HOME か ~/.local/bin>/` | 表のマーカーがあり、中身が表の 11.x の型と同じ |
| `relay.py` | 各設定ディレクトリの `ndf/` | 表のマーカーがあり、中身が表の 11.x の型と同じ |
| `relay.root`・`relay.version` | 同じ所 | 消さない。`kept` と、手で消してよい条件を出す |
| `shellrc`（10.x の `claude` 関数） | 同じ所 | 表の 10.x のマーカーがあり、中身が表の 10.x の型と同じ |
| `ndf-relay.sh`（10.x のシェルの設定） | `<DEVBASE_SHELLRC_DIR か ~/.shellrc.d>/` | 同上 |

- 設定ディレクトリは、`~/.claude`・`CLAUDE_CONFIG_DIR`・`NDF_SHARED_CONFIG_DIR`・アカウントの登録簿の各アカウントのディレクトリ（重なりは 1 つにする）である
- `ndf-relay.sh` → `shellrc` → `relay.py` は、この順に読む・呼ぶ 1 組である。上流を残すときは、それが読む・呼ぶ下流（別のファイルを経由するものを含む）も残す。残したファイルが消したファイルを呼んで、新しいシェルや `claude` 関数が壊れることを防ぐためである
- 10.x のラッパーが動いている間（`registry.legacy_running`）は、10.x の対象を消さない。上の規則で、それが呼ぶ `relay.*` も残る
- `relay.root`・`relay.version` はマーカーを持たず、NDF が書いたままだと確かめる手段が無いので、自動では消さない。隣に `relay.py` が残るか、ほかの参照元が 2 つを指すときは、手でも削除しないよう案内する。どちらでもないときも、同じ設定ディレクトリを使うほかのコンテナの旧い NDF が使っていないことを確かめてから削除するよう案内する。今の NDF はこの 2 つを読まないので、残しても動きは変わらない
- devbase でない環境で uv の実行ファイルの保存先が `~/.local/bin` のままのとき、11.x の `~/.local/bin/ndf` は `uv tool install --force` が置き換える。片付けはこれを消さず、結果に `removed`・「uv の ndf で置き換えた」を出す
- 共有の設定ディレクトリの `relay.py` を消したときは、`warnings` に「同じアカウントグループのほかのコンテナでは、入れ直すまで端末の `ndf`・`ndf-relay` が止まる。各コンテナで導入の 1 行を打つ」を出す
- 中身はマーカーと配った形との比べのためにだけ読み、結果と表示にはパスと判定と違う行の数だけを出す

## データ・設定

| 名前 | 種類 | 中身 |
| --- | --- | --- |
| `contracts/domains/entry-legacy.json` | 表 | 古いエントリポイントの行（7 行）。名前・保存先・マーカー・配った形の型（`shipped`）・読む・呼ぶ先（`with`）と、規則 `legacy-entry` が除く `allowed_paths` |
| `contracts/limits/entry.self-lock.json` | 上限 | ロックを待つ上限 120 秒 |
| `contracts/schemas/io/self.args.schema.json` | 生成物 | `ndf self` の引数（`ndf check --write-spec` で作る） |
| `contracts/schemas/io/self.result.schema.json` | スキーマ | `ndf self` の結果 JSON |
| `contracts/domains/env.json` | 表 | `DEVBASE_SHELLRC_DIR`・`NDF_LAUNCHER_DIGEST`（子へは渡さない）・`NDF_UV_BIN`・`NDF_SELF_PATH`・`CODEX_HOME` の行 |
| `<dir>/.ndf/owner.json` | 状態（devbase） | `.ndf` の持ち主のマーカー |
| `<dir>/.ndf/python.json` | 状態（devbase） | NDF が作った Python のディレクトリ（`installed`・`pending`。名前と実体の番号の組） |
| `<XDG_CONFIG_HOME か ~/.config>/ndf/self.json` | 状態（devbase でない） | rc の 1 行を足したファイルの実体のパスと、NDF が作ったファイルか |

**結果 JSON**: ほかのコマンドと同じ形である。`items` は 1 行ずつの `path`・`action`（`install`・`uninstall` は `placed`・`removed`・`kept`、`status` は `present`・`absent`・`leftover`）・`reason` である。`metrics` は `ndf_path`・`dry_run`（真偽値）・`claude_function`（真偽値）を持つ。`--dry-run` は、実際に打ったときに選ぶ操作を同じ `action` で出す。ただし、書き込みと削除の失敗・新しい `ndf.sh` の一時ファイルの ACL・読んだ後の利用者の書き換えは予告では分からず、実行で起きた項目だけが `kept` になる。

## 外部連携

| 相手 | 使い方 |
| --- | --- |
| uv | `uv tool install --force`・`uv tool uninstall ndf-cli`・`uv tool list --show-paths`・`uv tool dir`（`--bin`）。保存先の環境変数は子にだけ渡す |
| Claude Code | `installed_plugins.json`・設定のファイル・管理の設定の源・`known_marketplaces.json` を読むだけ |
| Codex | プラグインのキャッシュ・設定の層・管理要件を読むだけ |

## エラー処理

| 状況 | 結果 |
| --- | --- |
| ランチャーの起動先が無い | 探した所か外した理由の 1 行。終了コード 3（`precondition`） |
| uv が見つからない | `stopped`・`deps_missing`。uv の入手先を案内する。片付けはしない |
| uv が 0 以外で終わった | `stopped`・`deps_missing`。終了コード・使った保存先・復旧手順（プラグインの `bin/ndf` の絶対パスで、元のサブコマンドとオプションをそのまま載せた `ndf self` を打ち直す）を出す。uv の診断は転記しない（索引の資格情報を含みうる）。uv を直に打つ案内もしない（保存先の環境変数が効かないため） |
| ロックを上限まで待っても取れない | `stopped`・`busy`。何も変えない |
| 保存先の `ndf`・前の導入の実行ファイル・`.ndf` が NDF のものと確かめられない、前の導入の記録が読めない、入れ元が候補でない | `stopped`・`precondition`。何も変えない |

## セキュリティ

- 利用者が rc や `ndf.sh` に書いた行（API キーなどの秘密を含みうる）は、画面にも結果 JSON にも出さない
- 置き換えで、元のファイルの権限・所有グループ・ACL による拒否を緩めない。ほかの人が書き込める `ndf.sh` を読ませない
- uv の診断（索引の設定値と資格情報を含みうる）を転記しない
- 入れ元はローカルの導入済みのプラグインだけで、git の URL や PyPI から入れない

## 運用

- 導入の手順は `/ndf:install-wrapper`（`plugins/ndf/skills/install-wrapper/SKILL.md`）が正である。`ndf` が PATH に無いときは、手順書を読み込んだプラグインのディレクトリのランチャーを `python3 -I <プラグインのディレクトリ>/cli/src/ndf_cli/__init__.py self install` で直に打つ。`__init__.py` は台本として動いたときだけ自分の親（`cli/src`）を `sys.path` の先頭に足す
- 手順書は、導入の記録やキャッシュの保存先から別のディレクトリを探して指す方法を載せない。無効にした導入のコードが、有効かを確かめる前に動くためである
- 共有の保存先で `uninstall` を打つと、同じアカウントグループのほかのコンテナの `ndf` も止まる。各コンテナで導入の 1 行を打ち直す

### 既知の限界

- サーバー管理設定を使う組織の利用者は、キャッシュの形を確かめるまで、端末の `ndf` から Claude Code に入れた NDF を起動できない
- `managedSourcesBehavior` が `merge` で、下の管理の源だけが NDF を `true` にしているときは、ランチャーは起動しない（未導入とは別の 1 行で原因を出す）
- 設定サーバーを必須にした Codex の組織では、Codex に入れた NDF を端末から起動できない
- `claude` 関数の振る舞いは bash で確かめた。zsh は未確認
- キャッシュが無いサーバー管理設定（初めての起動の前など）は、ランチャーからは見えない

## テスト観点

pytest は子のプロセスを起動しない。uv は `run_uv` を、exec は `os.execve` を差し替え、渡した引数・環境変数・置いたファイルで確かめる。実際の `uv tool install` とシェルの読み込みはリリース後テストで確かめる。

| 観点 | 確かめること |
| --- | --- |
| 導入 | `run_uv` に `tool install --force <root>/cli` と保存先の環境変数が渡る。保存先の `ndf` や前の導入の記録のパスが利用者のファイルなら、`run_uv` を呼ばずに `precondition`。入れ元が候補でなければ `precondition`。`--dry-run` は何も変えない |
| 引数の受け渡し | 差し替えた `os.execve` に、受け取った引数がそのまま渡る。`--version` が `plugin.json` の `version` を出す |
| 更新への追従と食い違い | 導入の記録を新しいバージョンへ書き換えると `pick` が新しいルートを返す。ダイジェストが違えば（兄弟のモジュールだけを変えても）入れ直しの 1 行が出て、`NDF_LAUNCHER_DIGEST` が子の環境に残らない |
| 有効の判定 | 無効・項目が無い・別のプロジェクトの導入、信頼していない `.codex/config.toml`、管理の設定の `false` は候補に入らない。管理の設定の `true` はプロジェクトの `false` より先に効く |
| 取り合いが無いこと | 共有の設定ディレクトリと 2 つのプラグインルートで、相手のルートが見えなくても自分のルートを選ぶ。導入の前後の設定ディレクトリの差分に、プラグインルートと tool の保存先のパスが現れない |
| 古いファイルを作らないこと | 導入の後に、設定ディレクトリに `relay.*` が無く、保存先に `ndf-relay` が無い |
| 片付け | マーカーがあり配った形と同じものだけが消える。`relay.root`・`relay.version` は案内とともに残る。残した上流が読む・呼ぶ下流は残る |
| シェルの設定 | `ndf.sh` と rc の 1 行の置き方（表の 4 行）、2 回打っても 1 行、シンボリックリンクの rc、`SHELL` を変えた後の撤去、権限 `0600` の保持、利用者が書き足したファイルを残すこと、利用者の行を出さないこと |
| `claude` 関数 | 既定で `function claude` のブロックを持ち、`--no-claude-function` で持たない。`ndf relay run -- "$@"` の形で、`run -- --help` の `--help` が claude の引数に残る |
| 排他 | ロックを別のスレッドが持つ間は、上限の後に `busy` で止まり何も変えない（本物の時間を待たない） |
| 古い名前の検査 | `ndf check` の規則 `legacy-entry` が 0 件。範囲に古い名前を足すと落ちる |
| リリース後テスト | 手順書の 1 行で入れて `ndf` が打てる、devbase のコンテナを作り直しても `ndf --version` が動く、新しいシェルの `claude` が中継を通る、撤去の後に `type claude` が関数を返さない |

## 関連リンク

- #5214 https://github.com/devbasex/ai-plugins/issues/5214
- #5256（devbase でない環境のロックと記録の保存先） https://github.com/devbasex/ai-plugins/issues/5256
- 導入の手順: `plugins/ndf/skills/install-wrapper/SKILL.md`
- 中継の手順: `plugins/ndf/skills/development-workflow/references/relay.md`
- 打った時点の使用率で一覧と最初のセグメントを選ぶ仕組み: [ndf-relay-fresh-usage.md](ndf-relay-fresh-usage.md)
