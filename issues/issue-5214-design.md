# ndf コマンド: uv で入れた 1 つのコマンドが、作り直しの後もほかのコンテナと取り合わずに動く（#5214）

これまで、devbase のコンテナを作り直すと `ndf` が消え、エントリポイントは `ndf` と `ndf-relay` の 2 つあり、共有の `~/.claude` に書くプラグインルートの向き先（`relay.root`）をコンテナどうしが書き換え合っていた。この設計では、`ndf` を標準ライブラリだけの小さなランチャーのパッケージ（`plugins/ndf/cli/`）にして `uv tool install` で入れ、ランチャーは起動のたびに導入済みのプラグインを探して、その `bin/ndf` を呼ぶ。devbase では、作り直しても残るシェルの設定のディレクトリの下へ入れ、`ndf self install` がその置き場と PATH の設定と古いエントリポイントの片付けを 1 回で行う。あわせて、利用者が打つ `claude` を `ndf relay run` へ渡す `claude` 関数を、シェルの設定のファイル `ndf.sh` に置く（devbase でない環境にも置く）。採らなかった案は「決定の記録」に、ほかのツールの入れ方の調査は末尾の「外部の調査」にある。

## 今の姿

何が起きたか・目的・受け入れ条件は要求仕様書（[issue-5214-requirements.md](./issue-5214-requirements.md)。要求の正）にある。この文書は「どう解くか」と「なぜその解き方か」だけを書く。

```mermaid
flowchart LR
  T[端末・tmux・Codex] --> E1["~/.local/bin/ndf<br/>~/.local/bin/ndf-relay"]
  E1 --> C["~/.claude/ndf/relay.py"]
  C -->|読む| R["~/.claude/ndf/relay.root<br/>（共有。最後に導入したコンテナのパス）"]
  C --> B["プラグインルート/bin/ndf"]
  S[SessionStart の hook] -->|置き直す・向け直す| E1
  S -->|書く| R
  W[ラッパーの大きな版上げの停止] -->|書く| R
```

- 端末の `ndf` は 3 段（シェルのスクリプト → `relay.py` → `bin/ndf`）を通る。`relay.py` は `relay.root` の 1 行でプラグインルートを知る
- `~/.local/bin` は devbase では作り直しで消える。消えたエントリポイントを戻すのは SessionStart の `restore_entries` だけで、claude を 1 度起動するまで端末から `ndf` を打てない
- `relay.root` は共有の `~/.claude` にあり、コンテナごとに違うプラグインルートを書き合う（要求仕様の「事象」）。書き手は `ndf relay install`・SessionStart の `follow`・ラッパーの `_stop_for_major`（`install.follow` と `install.points_at`）の 3 つである
- `plugins/ndf/pyproject.toml` は実行ファイルを持たず（`package = false`）、`uv tool install` で入れられない。要求仕様の「影響」は当初これに実行ファイルを持たせる形を挙げていたが、この設計は別のパッケージ `plugins/ndf/cli/` に持たせる（決定 1）。要求仕様の影響の行もそれに合わせた
- 調べた環境の事実（2026-12-04、このコンテナ）:
  - Claude Code の導入の記録は `~/.claude/plugins/installed_plugins.json` である。`ndf@<マーケットプレイス>` の行の各要素に `scope`・`installPath`・`version` を持つ（`installPath` の形: `~/.claude/plugins/cache/<マーケットプレイス>/ndf/<バージョン>` を展開した絶対パス）。パスは `~/.claude` の symlink を通るため、同じアカウントグループのどのコンテナでも同じ文字列で開ける。有効か無効かは導入の記録ではなく、設定（`~/.claude/settings.json` の `enabledPlugins`）が持つ
  - Codex は `~/.codex/plugins/cache/<マーケットプレイス>/ndf/<バージョン>/` に置く（導入の記録のファイルは無い）。有効か無効かは `~/.codex/config.toml` の `[plugins."ndf@<マーケットプレイス>"]` の `enabled` が持つ。キャッシュには、無効にしたプラグインのファイルも残りうる
  - devbase は `DEVBASE_SHELLRC_DIR` が指すディレクトリ（ホームの下の symlink で、実体はアカウントグループの共有ボリュームにある）の直下の `*.sh` を対話シェルのたびに読む（devbase のイメージのシェルの設定）。利用者の dotfiles は同じディレクトリの下の `.dotfiles/bin` を PATH に足している
  - uv は devbase のイメージの `~/.local/bin/uv`（0.13.12）にあり、Python はイメージの `python3`（3.14）だけで uv の管理の Python は無い
  - 10.x の残りとして `<DEVBASE_SHELLRC_DIR>/ndf-relay.sh` がある。これは、あるアカウントの設定ディレクトリ（`~/.claude/ndf/accounts/<名前>/ndf/`）の `shellrc` を読み、その中の `claude` 関数が同じディレクトリの `relay.py` を呼ぶ。アカウントの設定ディレクトリにも 11.x の `relay.py`・`relay.root`・`relay.version` がある

## 文脈と制約

- Claude Code のセッションの中では、プラグインの `bin/` が PATH の先頭にあり、プラグインの `bin/ndf` が使われる。この設計が変えるのはセッションの外の `ndf` だけである
- devbase のイメージ・entrypoint は別のリポジトリで、変えられない。作り直しで残る保存先は、共有ボリュームと作業ディレクトリと、そこへの symlink（`~/.claude`・`DEVBASE_SHELLRC_DIR` が指すディレクトリ）だけである
- `~/.claude` と `DEVBASE_SHELLRC_DIR` が指すディレクトリは、同じアカウントグループのコンテナが共有する。共有の保存先には、どのコンテナでも同じ意味になる値だけを書く
- 後方互換は求めない（Value 4「普及のフェーズに入るまで、後方互換は求めない」。MVV バージョン 11）。既に置かれた古いエントリポイントは、片付けの 1 回と導入の 1 回で新しい形へ移す
- PyPI などへの公開は行わない（共通原則 C5）。この設計では、入れ元は導入済みのプラグインのディレクトリ（ローカルのパス）だけにする。git の URL からは入れない。git の URL は ref を固定しなければ main を指し、main には版上げの承認の前のスプリントの変更も入るので、承認前のコードが利用者の端末で動く経路になるためである
- 端末へ出す前置き `ndf-relay:`・tmux のソケット名 `-L ndf-relay` は表示の名前で、変えない（要求仕様の対象範囲）

## 解き方の全体像

```mermaid
flowchart LR
  T[端末・tmux・Codex] --> L["ndf（uv tool のランチャー<br/>plugins/ndf/cli の ndf-cli）"]
  L -->|起動のたびに読む| I["installed_plugins.json<br/>Codex のプラグインの置き場"]
  L -->|exec| B["最も新しいプラグインルート/bin/ndf"]
  U["/ndf:install-wrapper"] --> SI["ndf self install"]
  SI -->|uv tool install --force| L
  SI -->|シェルの設定| RC["ndf.sh（PATH と claude 関数）<br/>devbase: シェルの設定のディレクトリ<br/>それ以外: ~/.config/ndf と rc の 1 行"]
  SI -->|片付け| OLD["relay.py・ndf-relay<br/>10.x のシェルの設定"]
```

- この設計では、利用者が打つ `ndf` は uv の tool として入れたランチャー 1 つになる。ランチャーは何も書かず、起動のたびに導入済みのプラグインを探して、その `bin/ndf` を同じ引数で exec する。プラグインを更新すれば、次の起動から新しいバージョンが動く
- この設計では、サブコマンド `ndf self` を新しく作る。`ndf self install` は、uv のツールの置き場を決めて `uv tool install` を打ち、シェルの設定のファイル `ndf.sh` を 1 つ置き、古いエントリポイントを片付け、置いたパスと消したパスを出す。`ndf.sh` は、devbase ではシェルの設定のディレクトリに置き、それ以外では `<XDG_CONFIG_HOME か ~/.config>/ndf/ndf.sh` に置いて、利用者のシェルの rc のファイルにそれを読む 1 行を足す。`ndf self uninstall` はランチャーと `ndf.sh` と rc の 1 行を消し、古いエントリポイントが残っていれば片付ける
- この設計では、`ndf.sh` に、利用者が打つ `claude` を `ndf relay run` へ渡す `claude` 関数を置く。development-workflow の手順は「利用者が `claude` と打つとラッパーが挟まる」ことを前提にしているためである。導入のときに `--no-claude-function` を付けると関数を置かない（決定 11）
- この設計では、`ndf self install`・`uninstall` は何かを変える前に、変えるパスと行う操作と、置くファイルの中身の全文（NDF が書く中身）を標準エラーへ出す。消すファイルはパスと「配った形と同じ」だけを出し、中身は出さない（決定 9）。`--dry-run` を付けると、出すだけで何も変えない。利用者が導入のコマンドを打つこと（Claude Code の中では `/ndf:install-wrapper` を頼むこと）を同意とし、対話の確認は求めない
- この設計では、`ndf self install` は、置き場の `ndf` と、uv が入れ直しで消す前の導入の実行ファイルが、どれも無いか NDF のものと確かめられたときだけ上書きする。`ndf self uninstall` は、uv が消す実行ファイルとツールの環境がどれも NDF のものと確かめられたときだけ uv の撤去を打ち、uv の撤去を打って成功したときだけ、NDF の uv が入れたと記録した Python を消す
- この設計では、シェルが読むファイル（`ndf.sh`・10.x の `ndf-relay.sh`・`shellrc`）は、中身が NDF の配った形と同じときだけ消す。利用者が書き足したファイルは残し、パスと理由だけを出す。どのファイルについても、利用者が書いた行は画面にも結果 JSON にも出さない
- この設計では古いエントリポイント（`relay.py`・`relay.root`・`relay.version`・`ndf-relay`）の設置を廃止し、SessionStart とラッパーによる更新も廃止する。共有の `~/.claude` にはコンテナごとに違うパスを書かなくなるため、取り合いが起きなくなる
- この設計では、中継の起動のコマンドは `ndf relay run` だけになり、利用者が端末で打つ `claude` は `ndf.sh` の `claude` 関数が `ndf relay run` へ渡す。`/ndf:install-wrapper` は、「`ndf` と `claude` 関数を入れる → `claude`（か `ndf relay run`）で起動する」を 1 つの手順として持つように書き直す

## 構成要素

| 要素 | 責務 |
| --- | --- |
| ランチャー（`plugins/ndf/cli/`。パッケージ `ndf-cli`・モジュール `ndf_cli`。新設） | 標準ライブラリだけで、有効にされた導入済みのプラグインルートを探し、その `bin/ndf` を exec する。自分のパッケージの `.py` のファイルすべてのダイジェスト（決定 3）を環境変数 `NDF_LAUNCHER_DIGEST` で子へ渡す。何もファイルを書かない。責務ごとのモジュール（起動・Claude Code の判定・Codex の判定と信頼・設定の読み取り・保存先・結果の形・ダイジェスト）に分ける |
| 自分の導入（`src/ndf/domains/entry/`。サブコマンド `ndf self`。新設） | `install`・`uninstall`・`status`。uv のツールの置き場の決定・入れ元のプラグインが有効な導入かの確かめ・置き場の `ndf` と uv が撤去で消す実行ファイルの持ち主の確かめ・変える前の表示（`--dry-run`）・`uv tool install` と `uv tool uninstall` の起動・NDF が入れた Python の記録と撤去・シェルの設定のファイル `ndf.sh`（PATH と `claude` 関数）と rc の 1 行の設置と撤去・古いエントリポイントの片付け |
| 古いエントリポイントの表（`contracts/domains/entry-legacy.json`。新設） | 片付けが消す名前・置き場・マーカーと、検査が除く箇所の一覧。古い名前を持つのはこの表とそれを読むテストだけにする |
| 古い名前の検査（`ndf check` の規則 `legacy-entry`。新設） | 受け入れ条件 6 の範囲の通常のファイル（シンボリックリンクと走査から除くディレクトリの下を除く）を、表の除く箇所を除いて確かめる。探す正規表現と範囲は受け入れ条件 6 にあり、表への格納の仕方は決定 7 にある |
| ランチャーの食い違いの確かめ（`src/ndf/cli.py` のサブコマンドの振り分けの前。新設） | `NDF_LAUNCHER_DIGEST` を読んだ直後に自分のプロセスの環境から外し、その値がプラグインの `cli/src/ndf_cli/` のランチャーのパッケージのダイジェストと違えば、入れ直しの 1 行を標準エラーへ出す。外すので、子のプロセス（claude・tmux・hook・AI のコマンド）の中の `ndf` は 1 行を出さない |
| `ndf --version`（`src/ndf/cli.py`。新設。今は無い） | `plugin.json` の `version` を出して 0 で終わる |
| `bin/ndf`（変更） | 使う uv のパスを `NDF_UV_BIN` で子へ渡す（`ndf self install` が同じ uv を使うため） |
| 中継（`relay/install.py`・`relay/cli.py`・`relay/wrapper.py`・`hooks/main.py`。変更と削除） | `install.py` を消し、`relay install`・`uninstall`・`status` を外す。SessionStart の `restore_entries`・`follow` と、ラッパーの `_stop_for_major` の向け直しを外す |
| 案内（変更。`skills/install-wrapper/SKILL.md`・`skills/restart/SKILL.md`・`development-workflow` の `references/relay*.md`・`parallel.md`・`glossary.md`・README・`.claude/skills/resume-suspended-claude`） | `ndf-relay`・`relay.py` を `ndf relay` へ書き換え、導入の手順を新しい形にする |

## 入出力のコントラクト

### ランチャーの探し方

この設計では、利用者が有効にしている取得元の導入だけを候補にする。無効にしたプラグインや、今の作業場所に当てはまらないプロジェクトの導入のファイルがキャッシュに残っていても、それを起動しない。

| 順 | 探す所 | 候補にするもの |
| --- | --- | --- |
| 1 | `<CLAUDE_CONFIG_DIR か ~/.claude>/plugins/installed_plugins.json` | `plugins` のキーが `ndf@` で始まる行の各要素のうち、次の 2 つを両方満たすものの `installPath`。(a) `scope` が `user` か `managed`（どちらも `projectPath` を持たず、すべてのプロジェクトに当てはまる。`managed` は組織が管理の設定で配った導入である）か、`projectPath` が今の作業ディレクトリかその祖先である。(b) そのキー（`ndf@<マーケットプレイス>`）が、下の「Claude Code の有効の判定」で有効と確かめられる。スコープによらず、ユーザーのスコープの導入にもプロジェクトの設定と管理の設定を当てる |
| 2 | Codex の設定（下の「Codex の有効の判定」）と `<CODEX_HOME か ~/.codex>/plugins/cache/<マーケットプレイス>/ndf/*/` | 下の「Codex の有効の判定」で `enabled` が `true` と確かめられたマーケットプレイスについてだけ、そのキャッシュのディレクトリ。どの設定にも表が無いマーケットプレイスは候補にしない |

この設計では、Claude Code のプロジェクトの設定を、今の作業ディレクトリの `.claude` から読む。Claude Code は、セッションを始めた作業ディレクトリの `.claude` の設定を読むためである（[設定のファイルの場所](https://code.claude.com/docs/en/settings#find-or-create-your-settings-files)）。この設計書の以前の版の案は、作業ディレクトリから上へたどった Git のルートの `.claude` を読んでいた。そのため、サブディレクトリで始めたセッションで無効にした導入も、同じ場所で打った `ndf` はルートやユーザーの設定の `true` で候補にしていた。

**Claude Code の有効の判定**: 次の設定のファイルを上から順に読み、`enabledPlugins` にそのキーを持つ最初のファイルの値が `true` のときだけ有効とする。どのファイルにも項目が無ければ無効とする（Claude Code は、`enabledPlugins` のどのスコープにも項目が無いマーケットプレイスのプラグインを有効にしない。[プラグインの有効化](https://code.claude.com/docs/en/settings-reference#enabledplugins)）。順は Claude Code の設定の優先の順（管理の設定 → ローカルのプロジェクト → プロジェクト → ユーザー）に倣う。

1. 管理の設定のファイル。Linux は `/etc/claude-code/managed-settings.json` と、同じディレクトリの追加の設定のディレクトリ（`managed-settings.d/*.json`）である。Claude Code は、`managed-settings.json` を先に読み、追加のディレクトリの `*.json` を名前の順に重ねて、1 つの管理の源にする。名前が `.` で始まる隠しファイルは読まない（[管理設定の分割](https://code.claude.com/docs/en/managed-settings#split-a-file-based-policy-across-teams)）。この設計では、ランチャーも同じ順に読み、同じ規則で重ねる。重ね方の規則は次のとおりである。

   - 単一の値は、後のファイルの値で置き換える
   - 一覧（`strictKnownMarketplaces` など）は、つなげて重複を除く。後のファイルが別のチームの許可先を足しても、前のファイルの許可先は残る
   - 表（`enabledPlugins` など）は、項目ごとに同じ規則で重ねる
   - `extraKnownMarketplaces` は、同じ名前のマーケットプレイスだけを後のファイルの記述で丸ごと置き換える。後のファイルが別の名前のマーケットプレイスを指定しても、前のファイルの NDF の取得元の指定は残る

   この設計書の以前の版の案は、名前が後のファイルを優先して項目ごとに 1 つの値を選んでいたので、一覧と `extraKnownMarketplaces` の表が最後のファイルのものだけになっていた。macOS は `/Library/Application Support/ClaudeCode/` の同じ 2 つを同じ順に読む（[管理設定の配布](https://code.claude.com/docs/en/managed-settings#choose-a-delivery-mechanism)）。追加の設定のディレクトリが無いときは、追加の設定が無いものとする。ディレクトリがあるのに一覧を取れない（権限が無いなど）ときは、追加の設定が無いときと区別し、管理の源を読めないときと同じに扱う
2. `<今の作業ディレクトリ>/.claude/settings.local.json`
3. `<今の作業ディレクトリ>/.claude/settings.json`
4. `<CLAUDE_CONFIG_DIR か ~/.claude>/settings.json`

管理者が配る管理の設定は、上の 1 のファイルだけではない。Claude Code は管理の設定を次の 3 つの源から得る。既定（`managedSourcesBehavior` が `first-wins`）では、方針の項目を 1 つでも持つ最も上の源だけを使い、下の源は無視する。管理者が `managedSourcesBehavior` を `merge` にすると、方針の項目を持つすべての源を組み合わせ、多くの項目は、その項目を持つ最も上の源の値を使う。`managedSourcesBehavior` は、この項目か方針の項目を持つ最も上の源からだけ読まれる（[管理の源の組み合わせ方](https://code.claude.com/docs/en/managed-settings#how-claude-code-combines-managed-sources)・[merge の組み合わせ方](https://code.claude.com/docs/en/settings-reference#managedsourcesbehavior)）。管理の設定は、利用者のファイルの設定より優先する（[設定の優先順位](https://code.claude.com/docs/en/settings#settings-precedence)）。

| 順 | 源 | ランチャーが読むもの |
| --- | --- | --- |
| 1 | サーバー管理設定（claude.ai の管理画面などから Claude Code が取得する） | Claude Code が残すキャッシュ `<CLAUDE_CONFIG_DIR か ~/.claude>/remote-settings.json`（[取得とキャッシュ](https://code.claude.com/docs/en/server-managed-settings#fetch-and-caching-behavior)） |
| 2 | MDM の方針（macOS の構成プロファイルのドメイン `com.anthropic.claudecode`） | macOS の `/Library/Managed Preferences/com.anthropic.claudecode.plist` と `/Library/Managed Preferences/<利用者名>/com.anthropic.claudecode.plist` を標準ライブラリの `plistlib` で読む。利用者名は、Claude Code と同じく OS のアカウント情報から求め、環境変数 `USER` には頼らない（`USER` の無いシェルでも同じプロファイルを読む）。Linux には無い |
| 3 | 管理の設定のファイル | 上の 1 のファイル |

この設計では、管理者の無効化を逃さないよう、3 つの源を次の規則で扱う。

- どれか 1 つの源でも `enabledPlugins` のそのキーが `false` なら、無効とする。Claude Code がその源を選ばない場合（上の源が方針の項目を持つ場合）も無効とし、起動しない側に倒す
- `true` で有効とするのは、方針の項目を 1 つでも持つ最も上の源（既定の `first-wins` で Claude Code が選ぶ源）の、そのキーの値だけである。その源にそのキーが無ければ、管理の源の値は使わず、上の一覧の 2〜4 のファイル（ローカルのプロジェクト・プロジェクト・ユーザー）で決める
- 管理者が `managedSourcesBehavior` を `merge` にしていても、この選び方を変えない。`merge` は Claude Code の v2.1.242 以降でだけ効き、それより前の版は `first-wins` で源を選ぶ（[すべての管理の源を組み合わせる](https://code.claude.com/docs/en/managed-settings#compose-every-managed-source)）。ランチャーは、管理設定を評価する Claude Code の実体の版を確かめられない（PATH の `claude` の版を読んでも、別の `claude` や旧版へ渡すラッパーがありうる）。`first-wins` の選び方なら、どちらの版が評価しても、Claude Code で無効な NDF を端末から起動しない
- この選び方の代償: `merge` の環境で、下の源だけが NDF を `true` にし、利用者の設定ファイルに項目が無いと、Claude Code では有効な NDF をランチャーは候補から外す。ほかに候補が無ければ、未導入のときとは別の 1 行で、管理設定が `merge` で優先の低い管理設定だけが有効にしていることと、利用者の設定に `true` を足すか、管理者が最も優先される管理設定で有効にすれば起動できることを出し、終了コード 3 で止まる。利用者の設定ファイルに `false` があるときも、Claude Code では管理設定の `true` が優先されて NDF を使えるが、ランチャーは同じく起動しない。このときは、利用者の設定を変える案内は出さず、管理設定の組み合わせが原因であることと、管理者に最も優先される管理設定で有効にするよう頼むことを 1 行で出す。外した理由は有効の判定の中で一緒に決め、案内は起動先を選んだときと同じ読み取りの結果から作る。設定を読み直さないので、ふだんの起動の処理も、候補が 0 件のときの処理も増やさない。利用者の設定に `true` を足しても、古い版の Claude Code（`first-wins` で源を選ぶ）でも NDF は有効になるので、無効な NDF を起動することにはならない。利用者の設定ファイルに `true` の項目があれば候補になる。Claude Code はプラグインを入れたときにその項目を書くので、ふつうの導入では表れない（詳細設計の `claude_decision` の箇条）
- どれかの源のファイルがあるのに読めない（壊れている・形が分からない・権限が無くて開けない）ときは、管理者の指定を確かめられないので、どの導入も有効と扱わない。この設計では、ファイルの有無を `Path.exists()` で見ず、開いたときに「無い」と返ったものだけを無い源とする。`Path.exists()` を使うと、権限が無くて開けない管理設定を無いものとして読み飛ばしてしまうためである（[Python 3.14 の `Path.exists()`](https://docs.python.org/3.14/library/pathlib.html#pathlib.Path.exists) は権限の誤りでも偽を返す）
- この設計では、サーバー管理設定のキャッシュがあれば、中身によらず Claude Code のどの導入も候補にしない。キャッシュの中身の形は Claude Code の説明に書かれておらず、実物でも確かめていない。確かめていない形を読んで判定すると、キャッシュにある禁止の設定を読み落としても、確かめた判定として起動してしまう。実物で形を確かめ、その形をテストの固定の例に置いてから、中身で判定するように変える（「未確認のまま残ること」）。それまでは、サーバー管理設定を使う組織の利用者は、端末の `ndf` から NDF を起動できない（Claude Code の中では使える）
- 管理以外の設定のファイルが読めないときは、その設定が無いものとして扱う
- `enabledPlugins` が表でない管理の源は、読めない源と同じに扱う
- ランチャーが結果を確かめられない管理者の方針が効くときは、Claude Code のどの導入も候補にしない。ランチャーはヘルパーを動かさず、サーバー管理設定を取得し直しもしないためである。対象は次の 2 つで、効く範囲が違う
  - `policyHelper`（管理者のヘルパーが返す設定を管理の方針に使う。[policyHelper](https://code.claude.com/docs/en/settings-reference#policyhelper)）は、Claude Code が選ぶ源（方針の項目を持つ最も上の源）にあるときだけ止める。`managedSourcesBehavior` が `merge` でも同じで、Claude Code はヘルパーを選んだ源からだけ読む（[policyHelper](https://code.claude.com/docs/en/settings-reference#policyhelper)）。下の源のヘルパーでは止めず、そのまま判定を進める
  - `forceRemoteSettingsRefresh`（サーバー管理設定を新たに取得できるまで起動しない。[取得に失敗したときの起動](https://code.claude.com/docs/en/server-managed-settings#enforce-fail-closed-startup)）は、どの管理の源にあっても、偽でない値なら止める
- 止めたときは、候補が 0 件なら、その項目の名前と、管理者に確かめることを 1 行で出す。利用者の設定を変える案内は出さない。この設計書の以前の版の案はこの 2 つを見ず、ヘルパーが NDF を禁止していても、キャッシュの内容だけで起動していた

**取得元の方針の判定**: Claude Code は、管理設定の取得元の許可リスト（`strictKnownMarketplaces`。別名 `allowedMarketplaces`）と禁止リスト（`blockedMarketplaces`）を、導入済みのプラグインにも起動のたびに当てる。許可リストが設定されていれば、そこに一致しない取得元のマーケットプレイスのプラグインを読み込まない。禁止リストに一致する取得元のマーケットプレイスのプラグインも読み込まない。管理設定の `extraKnownMarketplaces`（別名 `additionalMarketplaces`）が同じ名前のマーケットプレイスを指定すると、利用者の取得元を管理者の取得元に置き換える（[プラグインの管理](https://code.claude.com/docs/en/plugins/org#restrict-what-users-can-install)・[マーケットプレイスと有効化の配布](https://code.claude.com/docs/en/plugins/org#require-a-marketplace-and-its-plugins)）。この設計書の以前の版の案は `enabledPlugins` だけを見ていたため、管理者が禁止したマーケットプレイスのキャッシュからも `ndf` を起動できた。この設計では、管理の源のファイルのどれかがこれらの項目を持つときだけ、Claude Code の取得元の記録（`<CLAUDE_CONFIG_DIR か ~/.claude>/plugins/known_marketplaces.json` の `source`）を読み、キーごとに次の規則で比べる。正式名と別名が同じファイルにあれば、Claude Code と同じく正式名の値を使う（[キーの別名](https://code.claude.com/docs/en/plugins/org#aliases-for-the-marketplace-keys)）。

- 取得元の記録が無いマーケットプレイスは外す（Claude Code も、方針がある間は取得元を見つけられないマーケットプレイスのプラグインを読み込まない）
- Claude Code が方針に使う源（`first-wins` では方針の項目を持つ最も上の源、`merge` では方針の項目を持つすべての源のうち、その名前を持つ最も上の源）の `extraKnownMarketplaces` が、同じ名前で別の取得元を指定していれば外す。同じ取得元なら、`scope` が `managed` の導入（管理者が配ったもの）だけを候補にし、利用者のスコープに残る前の取得元の導入を動かさない
- 禁止リストは、管理の源のファイルを重ねずに 1 つずつ見て、どれかの項目が当たるか、当たるかを判定できない形なら外す（起動しない側に倒す）。禁止の側は Claude Code と同じく広く当て、`.git` の有無・ref・`github` と URL の違いを無視し、`github` の所有者の `*` も当てる
- 許可リストは、Claude Code と同じく、方針に使う源のうち許可リストを持つ最も上の源の一覧だけを使う。下の源に残った古い一覧は使わない。管理の設定のファイルの源の一覧は、上の「管理の設定のファイル」の規則で、`managed-settings.json` と追加のディレクトリのファイルの一覧をつなげたものである。源の中のファイルを重ねる規則と、源どうしで最も上の一覧を選ぶ規則は別のものである。その一覧に、完全に同じ項目か、当たる `hostPattern`・`pathPattern` が無いときは外す。項目を比べるときは、取得のときのヘッダー（`headers`）を除く。Claude Code は URL が一致すればヘッダーによらず一致とするためである。Claude Code のそれより広い当て方（`github` の所有者の `*` など）は再現せず、外す側に倒す
- 外したキーは、候補が 0 件なら、そのキーと外した理由、管理者に確かめることを 1 行で出す

キャッシュが無いサーバー管理設定（初めての起動の前など）は、ランチャーからは見えない。このとき Claude Code 自身も取得が終わるまで、サーバー管理設定なしで動く（上の「取得とキャッシュ」の説明）。この残る隙間は「人へ残す判断」の P1 の行と「未確認のまま残ること」に書いた。

**Codex の有効の判定**: Codex の設定の重ね方（[Codex の設定の優先順位](https://learn.chatgpt.com/docs/config-file/config-basic#configuration-precedence)）に倣い、`[plugins."ndf@<マーケットプレイス>"]` の `enabled` を、次の順に読んで、その表に `enabled` の項目を持つ最初のファイルの値で決める。Codex は設定を項目ごとに重ねるので、表があっても `enabled` を持たないファイル（MCP の設定だけを変える表など）は、下のファイルの `enabled` を消さない（[Codex の設定レイヤー](https://github.com/openai/codex/blob/main/codex-rs/config/src/loader/README.md)）。

1. macOS の MDM が強制した設定（構成プロファイルのドメイン `com.openai.codex` の `config_toml_base64`。base64 の TOML）。`/Library/Managed Preferences/com.openai.codex.plist` と、利用者別の同じ名前の plist（利用者名は OS のアカウント情報から求める）を読む。Linux には無い
2. 管理の設定のファイル（`/etc/codex/managed_config.toml`）
3. プロジェクトの設定。プロジェクトのルートから今の作業ディレクトリまでの各ディレクトリの `.codex/config.toml` を、作業ディレクトリに近いものから順に、信頼されたディレクトリのものだけ読む（下の「プロジェクトのルートと信頼」）
4. `<CODEX_HOME か ~/.codex>/config.toml`（ユーザーの設定）
5. システムの設定のファイル（`/etc/codex/config.toml`）

この順は Codex 0.173.0 の設定ローダーの層の順に倣った（[Codex の設定レイヤー](https://github.com/openai/codex/blob/rust-v0.173.0/codex-rs/config/src/loader/README.md)）。この設計書の以前の版の案は 1 の MDM の設定を読まなかったので、macOS で管理者が MDM で無効にした NDF も、`managed_config.toml` や利用者の設定の `true` で起動していた。

**プロジェクトのルートと信頼**: この設計では、Codex と同じく、プロジェクトの設定を除く層（1・2・4・5）を重ねてルートと信頼を決める。

- プロジェクトのルートは、それらの層のうち `project_root_markers` を持つ最も上の層の値（無ければ `[".git"]`）のどれかを持つ、作業ディレクトリから上へたどって最初のディレクトリである（[プロジェクトルートの設定](https://learn.chatgpt.com/docs/config-file/config-reference)）
- 信頼は、それらの層の `[projects."<絶対パス>"]` の `trust_level` を、パスごとに上の層を優先して重ねたものである
- 信頼を引く Git のリポジトリは、ルートのマーカーによらず、作業ディレクトリから上へたどった最初の `.git` から求める（[Codex 0.173.0 の Git のルートの判定](https://github.com/openai/codex/blob/rust-v0.173.0/codex-rs/git-utils/src/trust.rs#L99-L214)）。`.git` がディレクトリなら、そのチェックアウトである（`HEAD` の無い `.git` のディレクトリは飛ばして上へたどる）。`.git` がファイル（linked worktree）なら、次の 3 つを確かめたときだけ元のリポジトリとする。確かめられなければ、Git のリポジトリからは信頼を引かない
  - `.git` のファイルが指すディレクトリが、共有のディレクトリの下の `worktrees/<名前>` である
  - その `gitdir` の記録がこの worktree の `.git` を、`commondir` の記録が同じ共有のディレクトリを指す（元のリポジトリに登録された worktree である）
  - 元のリポジトリの `.git` が、同じ共有のディレクトリである
- これらの記録のファイル（worktree の `.git`・`gitdir`・`commondir` と、元のリポジトリの `.git` のファイル）は、Codex と同じく、シンボリックリンクでない通常のファイルで、64 KiB 以内のときだけ読む。条件に合わなければ、確かめられなかったものとする。記録を差し替えて、関係の無いチェックアウトの信頼を引かせないためである。調べたファイルと読むファイルを同じにするため、シンボリックリンクをたどらず、FIFO などの通常でないファイルでも待たない方法で開き、開いたファイルの種別と大きさを確かめてから読む
- ディレクトリごとに、そのディレクトリ → プロジェクトのルート → Git の信頼の判定に使うリポジトリの順で信頼の設定を探し、最初に見つかる値が `trusted` のときだけ、そのディレクトリの `.codex/config.toml` を読む（[Codex 0.173.0 の設定ローダー](https://github.com/openai/codex/blob/rust-v0.173.0/codex-rs/config/src/loader/mod.rs)の `decision_for_dir`）。どの場所も、Codex と同じく、実体のパス（シンボリックリンクを解いたもの）を、与えられたままのパスより先に探す
- 独自のマーカーで決まるプロジェクトのルートが Git のチェックアウトの内側にある場合も、同じ順で探す。最後の参照先は、ふつうのチェックアウトならそのルート、登録された worktree なら元のリポジトリである
- Git のリポジトリの記録は、前の 2 つの場所で信頼が決まらず、判定が Git のリポジトリまで進んだときに初めて読み、1 回の起動で使い回す。既定のマーカー（`.git`）のときは、ルートを求めたときの探索の結果も使い回す。そのため、ディレクトリかプロジェクトのルートで信頼が決まる場合は、Git の記録を読まない

この設計書の以前の版の案は、ユーザーの設定にあるルートの信頼だけで決めていた。そのため、ルートが `trusted` なら、利用者が明示的に `untrusted` にしたサブディレクトリの設定も読んでいた。

**Codex の管理要件**: Codex は、管理要件（`/etc/codex/requirements.toml` と、macOS の MDM の `requirements_toml_base64`）を、利用者の設定より先に当てる（[Codex の管理設定](https://learn.chatgpt.com/docs/enterprise/managed-configuration#control-plugin-availability)）。この設計では、ランチャーは次のいずれかに当たると Codex の導入をすべて候補から外す。候補が 0 件なら、その項目の名前と、管理者に確かめることを 1 行で出す。

- `plugins` の機能を固定する最も上の管理要件の値が `true` 以外のとき。管理要件は MDM の値が最も上で、`requirements.toml` がその下である（[管理要件の場所と優先順位](https://learn.chatgpt.com/docs/enterprise/managed-configuration#locations-and-precedence)）。Codex と同じく最も上の値だけで決めるので、MDM と `requirements.toml` が食い違えば MDM の値を使う。たとえば、MDM が `true`、`requirements.toml` が `false` なら、起動の候補にする
- どれか 1 つの管理要件でも、機能を固定する表が Codex の受け付けない形のとき。表の名前は `[features]` で、Codex 0.173.0 は旧名の `[feature_requirements]` も同じ表として読む（[Codex 0.173.0 の管理要件の定義](https://github.com/openai/codex/blob/rust-v0.173.0/codex-rs/config/src/config_requirements.rs#L1257-L1258)）。表の値は、原則として真偽値である。例外は `runtime_agent_instances` で、真偽値のほかに、`enabled`（真偽値）と `mode`（`dual_header` か `assertion_only`）だけを持つ表も受け付ける（[Codex 0.173.0 の機能要件の型](https://github.com/openai/codex/blob/fcff6f6317b59220fa4a928b10c8f75cc706960d/codex-rs/config/src/config_requirements.rs#L1048-L1084)）。ランチャーは両方の名前を見て、次の場合に当てはめる。同じ管理要件に両方の名前がある場合、表でない場合、値が真偽値でも `runtime_agent_instances` の受け付ける表でもない場合である。たとえば、`plugins = true` と `runtime_agent_instances` の表を併記した管理要件は、Codex と同じく受け付け、起動の候補に残す。Codex は形の違う管理要件が 1 つでもあると要件を受理しないので、ランチャーは、上の優先順位を当てる前にすべての管理要件の形を確かめる。そのため、上位の MDM が `true` に固定していても、`requirements.toml` の形が違えば候補にしない
- どれか 1 つの管理要件でも、取得元を制限する `[marketplaces]` の表が取得元を制限しているとき（`restrict_to_allowed_sources = true`）。ランチャーは、Codex の取得元の当て方（URL の正規化・ホストのパターン）を再現しないので、許可を確かめられないためである
- どれか 1 つの管理要件でも、`[marketplaces]` の表が Codex の受け付けない形のとき。Codex 0.173.0 は、`restrict_to_allowed_sources` を真偽値として読み、表には `restrict_to_allowed_sources` と `allowed_sources`（表）しか置けない（[Codex 0.173.0 の取得元制限の型](https://github.com/openai/codex/blob/fcff6f6317b59220fa4a928b10c8f75cc706960d/codex-rs/config/src/config_requirements.rs#L325-L331)）。`allowed_sources` の各項目も取得元ルールとして読む。ルールに置ける項目は、取得元の種類を示す `source`（`git`・`host_pattern`・`local` のどれか）と、文字列の `url`・`ref`・`host_pattern`・`path` だけである。個々の管理要件では、どの項目も省略できる。たとえば `url` だけのルールも Codex は受け付ける。ランチャーは、指定された項目の名前と型だけを確かめ、`source` を必須にしない（[Codex 0.173.0 の取得元ルールの型](https://github.com/openai/codex/blob/fcff6f6317b59220fa4a928b10c8f75cc706960d/codex-rs/config/src/config_requirements.rs#L325-L359)）。形の合わないルールが 1 つでもあれば、制限していなくても Codex は管理要件を受理しない。そのため、ランチャーは、表でない場合、ほかの項目がある場合、`restrict_to_allowed_sources` が真偽値でない場合（整数の `0` など）、`allowed_sources` が表でない場合、`allowed_sources` の項目がこのルールの形でない場合（真偽値の項目など）に当てはめる。管理要件を受理できるかを確かめられないので、制限しているときと同じく起動しない側に倒す。ルールが許す取得元と導入の取得元の照合はしない（制限しているときは、上の箇条のとおり照合の前に起動しない）
- どれか 1 つの管理要件でも、組織の設定サーバーの利用を必須にする `config_server` キーがあるとき。値の形式は問わない。表でない値（文字列など）でも候補から外す。Codex 0.173.0 は、この宣言があると、サーバーから届く管理の設定と要件を必須として読む（[Codex 0.173.0 の設定サーバーの定義](https://github.com/openai/codex/blob/rust-v0.173.0/codex-rs/config/src/config_server.rs)）。ランチャーはサーバーへ問い合わせないので、届く方針が NDF を禁止しているかを確かめられない。そのため、宣言があれば起動しない側に倒す。影響: 設定サーバーを必須にした組織の利用者は、端末の `ndf` から Codex に入れた NDF を起動できない（Claude Code に入れた NDF は、この表に関わらず Claude Code の規則で判定する）
- 設定の層を重ねた `features` を、Codex が受理しない形のとき。管理要件が認証方式を固定しているかどうかによらず当てる。Codex 0.173.0 は、設定を重ねた結果の型が合わなければ設定の読み込みを止めて起動しないためである（[Codex 0.173.0 の設定の読み込み](https://github.com/openai/codex/blob/rust-v0.173.0/codex-rs/core/src/config/mod.rs#L2232-L2252)・[Codex 0.173.0 の設定の型](https://github.com/openai/codex/blob/rust-v0.173.0/codex-rs/config/src/config_toml.rs#L482-L487)）。ランチャーは、上の 1〜5 の設定の層の `[features]` を、Codex と同じく下の層から重ねる（[Codex 0.173.0 の設定の重ね方](https://github.com/openai/codex/blob/rust-v0.173.0/codex-rs/config/src/merge.rs#L63-L103)）。Codex は `features` の階層から重ねるので、ある層の `features` が表でなければ、それより下の層の `features` はすべて置き換わる。さらに上の層が表を置けば、置き換わった下の層の項目は引き継がれない。当てはめるのは、重ねた `features` が表でないときと、重ねた `runtime_agent_instances` が受け付けない形のときである。受け付けない形とは、真偽値でも表でもない値（数値など）、`enabled` が真偽値でない表、`mode` が `dual_header`・`assertion_only` のどちらでもない表、ほかの項目を持つ表である（[Codex 0.173.0 の認証設定の型](https://github.com/openai/codex/blob/rust-v0.173.0/codex-rs/features/src/runtime_auth.rs#L18-L25)）
- 管理要件が認証方式を固定し、設定を重ねた結果に、管理要件と異なる方式が明示されているとき。認証方式は `[features.runtime_agent_instances]` の `mode` である。Codex 0.173.0 は、管理要件が `mode` を固定し、設定の層を重ねた結果の `mode` がそれと違えば、設定の読み込みを止めて起動しない（[Codex 0.173.0 の認証方式の判定](https://github.com/openai/codex/blob/rust-v0.173.0/codex-rs/core/src/config/managed_features.rs)の `resolve_runtime_auth_mode`）。ランチャーは、`mode` を持つ最も上の管理要件の値と、上の `features` の形の箇条で重ねた `runtime_agent_instances` の表の `mode` を比べる。比べるのは `mode` の値だけで、表のほかの項目は比べない。Codex 0.173.0 は、上の層の `runtime_agent_instances = true` のような真偽値を下の層の表の `enabled` にだけ入れ、下の層の `mode` を残す。そのため、真偽値の層を越えて下の層の `mode` が効く。重ねた結果が真偽値のときや、表に `mode` が無いときは、管理要件の方式がそのまま使われるので食い違わない

この設計書の以前の版の案は旧来の `managed_config.toml` だけを読み、管理要件を見ていなかった。

管理要件が `features.plugins` を固定していれば、Codex と同じく、その値を設定の層より先に当てる（[Codex 0.173.0 の管理要件の当て方](https://github.com/openai/codex/blob/rust-v0.173.0/codex-rs/core/src/config/managed_features.rs#L193-L206)）。`true` に固定されていれば、利用者の設定に `false` が残っていても止めない。管理要件に指定が無いときは、上の `features` の形の箇条で重ねた `features` の `plugins` を、個別のプラグインの `enabled` より先に見る。認証方式の判定と同じ重ねた結果を使うので、表でない `features` で置き換わった下の層の `plugins` は効かない。重ねた `plugins` が `true` 以外なら、Codex のどの導入も候補にしない。その値を決めた層が管理者の置くもの（MDM・`managed_config.toml`・システムの設定）なら、管理者に確かめる案内を出す。利用者の置くもの（ユーザーの設定・プロジェクトの設定）なら、その設定を確かめる案内を出す。Codex 0.173.0 では、この機能のフラグを MDM の設定・`managed_config.toml`・利用者の `config.toml` のどれでも設定でき、止まっていると個別の `enabled = true` があってもプラグインを読み込まないためである（[Codex 0.173.0 の機能フラグ](https://github.com/openai/codex/blob/rust-v0.173.0/codex-rs/features/src/lib.rs#L1918-L1923)）。

この設計では、ランチャーは設定のファイルを、判定に要るときだけ、1 回の起動で多くて 1 回読む。読んだ結果は、すべての導入とマーケットプレイスの判定で使い回す。設定を読むかどうかは、Claude Code と Codex で別々に決める。

- Claude Code の設定は、導入の記録に、今の作業場所に当てはまる NDF の導入があるときに読む。管理以外の 3 つの設定のファイルは、管理の設定で決まらないときに、優先の順に要るものだけを読む
- Codex の設定は、Codex のキャッシュに NDF の導入があるときに読む

そのため、Claude Code と Codex のどちらか一方だけに NDF を入れた利用者でも、その一方の設定を読んで候補を決める。

MDM の plist・管理の設定のファイル・管理要件のファイル・システムの設定のファイルのどれか 1 つでも、あるのに読めないとき（MDM の値が base64 の TOML でないときを含む）は、有効と確かめられないので、Codex のどの導入も候補にしない。

`ndf` が PATH に無いセッションで初めて入れるときは、手順書の Skill を読み込んだプラグインのディレクトリの `bin/ndf` を打たず、そのディレクトリのランチャーのモジュールを Python で直に打つ（`python3 -I <プラグインのディレクトリ>/cli/src/ndf_cli/__init__.py self install`）。`-I` では台本のディレクトリが `sys.path` に入らないので、`__init__.py` は台本として動いたときだけ自分の親（`cli/src`）を `sys.path` の先頭に足し、パッケージ `ndf_cli` として兄弟のモジュールを読む。Claude Code と Codex は有効にしたプラグインの Skill だけを読み込むので、このディレクトリは、ランチャーのコードを動かす前に有効な導入だと決まっている。手順書は、導入の記録やキャッシュの置き場から別のディレクトリを探して指す方法を載せない。そこには無効にした導入も並び、指したディレクトリのランチャーのコードは、有効かを確かめる前に動くためである。ランチャー自身は標準ライブラリだけでファイルを読み、何も書かず、本体の仮想環境の同期もしない。ランチャーは上の判定で候補を選び、選んだ導入の `bin/ndf` を `self install` の引数のまま exec する。本体の同期と実行は、この `bin/ndf` が行う。そのため、本体の同期と実行は、ランチャーが選ぶのと同じ導入（有効・今の作業場所に当てはまる・`bin/ndf` が実行できる・版の最も大きいもの）から始まり、入れたランチャーが初めに起動する本体とも同じになる。さらに `ndf self install` が、入れ元が候補の 1 つであることを確かめる（「`ndf self install`」の「入れ元の確かめ」）。手順書の調べ方だけに頼らず、無効にした導入や別のプロジェクトの導入の本体を動かすことを仕組みで止めるためである。

- 候補のうち `bin/ndf` が実行でき、`.claude-plugin/plugin.json` の `version` を読めるものから、バージョンの最も大きいものを選ぶ。バージョンは数の組で比べ、読めないものは候補から外す
- 最も大きいバージョンが複数並ぶときは、このランチャーの入れ元のプラグインルートが候補にあればそれを選び、無ければ先に並べたもの（Claude Code の導入 → Codex）を選ぶ。入れ元は、プラグインのディレクトリから直に打ったときはそのディレクトリ、`uv tool install` で入れたランチャーでは uv が残す入れ元の記録（`direct_url.json`）が指すディレクトリである。版上げ前の試用の版（リリースの前の変更を試すために、版番号を上げないまま導入したプラグイン）は、配布済みの版と同じ版番号を持ちうる。この規則により、試用の版の手順書から初めて入れるときも、入れた後に端末で打つときも、同じ試用の版へ渡し、同じ版番号の古い本体（`ndf self` も `--version` も無い）へ振り分けない。入れ元も、上の判定で有効と確かめられて候補に入ったときだけ選ぶ。同じバージョンが並ばない起動では、入れ元を求めない
- 導入の記録は `ndf@<マーケットプレイス>` ごとに行を持ち、1 つの行に複数の導入（スコープごと）を持ちうる。上の (a)・(b) を満たすものだけを候補にする。共有の記録にほかのコンテナにしか無いパスがあっても、そのパスは「`bin/ndf` が実行できない」ので外れ、自分から見える候補から選ぶ
- 管理とシステムの設定を除く設定のファイルが読めない（壊れている）ときは、その設定が無いものとして扱う。Claude Code も Codex も、項目が `true` と確かめられたものだけを有効とする
- 実行できてバージョンを読める起動先を 1 つも選べなかった（`pick` が何も返さなかった）ときは、候補の件数によらず、外した導入の案内に進む。管理者の方針や `merge` の組み合わせ方で外した導入のうち、同じ条件（`bin/ndf` が実行でき、`plugin.json` のバージョンを読める）を満たすものがあれば、外した理由の 1 行を導入ごとに標準エラーへ出し、終了コード 3 で終わる。候補が残っていても、ほかのコンテナにしか無いパスばかりなら、起動先は選べないので同じく案内に進む。この 1 行は、起動先を選んだときと同じ読み取りの結果から作り、設定を読み直さない
- それ以外で候補が無ければ、探した所と `/ndf:install-wrapper` の案内を 1 行で標準エラーへ出し、終了コード 3（終了コードの表の `precondition`。今の `relay.py` と同じ）で終わる
- 選んだ `bin/ndf` を `os.execve` で同じ引数のまま起動する。環境変数 `NDF_LAUNCHER_DIGEST` に自分のパッケージ（`ndf_cli`）のダイジェストを入れる。ダイジェストは、パッケージの `.py` のファイルすべてを、パッケージの中の相対パスの順に並べ、各ファイルの「相対パス・NUL・中身」を順に SHA-256 へ通した値である

### `ndf --version`

`ndf <バージョン>` の 1 行を標準出力へ出し、0 で終わる。バージョンはプラグインルートの `plugin.json` の `version` である。

### `ndf self install`

| 項目 | 値 |
| --- | --- |
| 引数 | `--dry-run`（省略可）。付けると、下の「変える前の表示」を出して、利用者の環境（シェルの設定・uv のツールと Python の置き場・`.ndf`・古いエントリポイント）を何も変えずに終わる。`--no-claude-function`（省略可）。付けると、`ndf.sh` に `claude` 関数を書かない（決定 11） |
| `--dry-run` が変えないもの | 上の利用者の環境である。`--dry-run` も、ほかの `ndf` のコマンドと同じく `bin/ndf` を通って本体を動かすので、本体の仮想環境（`<XDG_CACHE_HOME か ~/.cache>` の下。Claude Code の中で NDF を使えば同じものができる）が無ければ作って同期する。これは NDF のプラグイン自身の実行のためのキャッシュで、導入が変える利用者の環境には数えない。同期に失敗したときは、ほかの `ndf` のコマンドと同じく `bin/ndf` が止まり、表示まで進まない。手順書はこのことを `--dry-run` の説明に書く |
| 進め方 | 錠を取る → 入れ元を確かめる → 置き場を決める → `.ndf` と置き場の `ndf` と前の導入の実行ファイルの持ち主を確かめる → 変える前の表示を出す → devbase なら `.ndf` に持ち主の印を置き、前の導入が残した Python の記録を締める → Python の専用のディレクトリを用意する → uv を起動する → NDF の uv が入れた Python を記録する → `ndf.sh` を置き（か、置かないと決めたら前の `ndf.sh` を消し）、devbase でなければ rc の 1 行を足す → 片付ける → 錠を解く。錠のファイルは `.ndf` の外に置くので、持ち主を確かめる前に `.ndf` の中へ何も書かない。表示までの確かめで止まるとき（下の「失敗」の `precondition`）は、持ち主の印も Python の記録も、ほかのどのファイルも変えない。`--dry-run` は錠を取らず、何も作らずに表示までで終わる |
| 入れ元の確かめ | `<プラグインルート>`（この `ndf self install` を動かしているプラグインのディレクトリ）が、「ランチャーの探し方」の判定（有効・今の作業場所に当てはまるスコープ・`bin/ndf` が実行できる）で候補に入るかを確かめる。判定はランチャーの `candidates` をそのまま使う（本体は `<プラグインルート>/cli/src` を import の経路の先頭に足して `ndf_cli` を読む。同じ判定を本体に書き写さない）。候補に入らなければ、何も変えずに `stopped`・`precondition` で止まり、そのパスと「有効な導入ではない（無効にした・別のプロジェクトの導入）」を理由に出す。入れた後のランチャーが別のプラグインを起動する食い違いを、入れる前に止めるためである |
| 変える前の表示 | uv を起動する前に、これから行う変更を 1 行ずつ標準エラーへ出す。表示は、実際に変えるときと同じ判定（ファイルのマーカー・配った形と同じか・持ち主・10.x のラッパーが動いているか・残すファイルが読む先も残す規則・マーカーの無い `ndf.sh` を残す規則）で決めた操作である。入れる置き場（ツール・実行ファイル・Python）、uv が入れ直しで消す前の導入の実行ファイルのパスと持ち主、置く `ndf.sh` のパスと中身の全文（NDF が書く中身なので、利用者の行を含まない）、足す rc のファイルのパスと足す 1 行、消すファイル（古いエントリポイントと、置き直す前の `ndf.sh`）のパスと「配った形と同じ」、残すパスと理由を出す。消すファイルは配った形と同じものだけなので、中身は出さない。利用者が書き足したために残すファイルは、パスと「配った形と違う行が <数> 行ある。NDF の行を手で外す」だけを出し、違う行の中身は出さない。利用者が rc や `ndf.sh` に書いた API キーなどの秘密を、Claude Code の中から打ったときのツールの出力や結果 JSON に載せないためである。消そうとしたファイルが権限などで消せないことは、表示の時点では分からないので、実際の結果は `items` で確かめる。`--dry-run` でない限り、続けてそのとおりに変える。利用者が打った導入のコマンドを同意とし、対話の確認は求めない（決定 9） |
| 置き場の `ndf` の持ち主の確かめ | uv を起動する前に、実行ファイルの置き場の `ndf` を確かめる。無い、uv の tool の `ndf-cli` が置いたもの（ツールの置き場の `ndf-cli` の環境の中の実行ファイルを指す symlink で、その環境の導入記録に、symlink 自体のパスと指す先の実行ファイルの名前の組が記録されているもの。判定の詳細は詳細設計の `bin_owner`。環境の中を指していても、導入記録に対応しない symlink は利用者が向け直したものとして止まる）、古いエントリポイントの表のマーカーがあり、中身が NDF の配った形と同じ 11.x のシェルのスクリプト、のどれかなら進む。マーカーがあっても配った形と違うスクリプトは、利用者が編集したものとして扱い、上書きしない。それ以外（利用者や別のパッケージが置いたもの）なら、何も変えずに `stopped`・`precondition` で止まり、そのパスと「NDF が置いたものではないので上書きしない」を理由に出す。devbase でない環境では、置き場を `uv tool dir`・`uv tool dir --bin` で uv に聞いてから確かめる（uv の起動が 2 回増える。導入のときだけである）（決定 10） |
| 前の導入の実行ファイルの持ち主の確かめ | `uv tool install --force` は、前の導入の記録（`<ツールの置き場>/ndf-cli/uv-receipt.toml` の `[tool] entrypoints` の各 `install-path`）にある実行ファイルも、今の持ち主を確かめずに消す（[uv の再導入処理](https://github.com/astral-sh/uv/blob/0.13.12/crates/uv-tool-commands/src/install.rs#L989-L994)）。利用者が uv の実行ファイルの置き場を変えた後に入れ直すと、前の置き場にあるパスも消える。そのため、置き場の `ndf` の確かめと同じ錠の中で、前の導入の記録の各パスを同じ規則で確かめ、どれか 1 つでも NDF のものでなければ、何も変えずに `stopped`・`precondition` で止まり、そのパスを出す。前の導入の記録が読めない（ツールの環境があるのに記録が無い・壊れている）ときも、uv が何を消すか分からないので同じく止まる。ツールの環境が無いときは確かめるものが無い。`--force` は、置き場の `ndf` とこの確かめの両方を通った後にだけ付ける（決定 10） |
| 置き場の決め方 | 環境変数 `DEVBASE_SHELLRC_DIR` が空でなく、その値がディレクトリを指すなら、ツールを `<そのディレクトリ>/.ndf/tools`、実行ファイルを `<そのディレクトリ>/.ndf/bin`、uv の管理の Python を `<そのディレクトリ>/.ndf/python` に置く。`<そのディレクトリ>/.ndf` は NDF が作り、持ち主の印 `<そのディレクトリ>/.ndf/owner.json` を置く。作るときは、印を入れた一時のディレクトリを `.ndf` の名前へ移すので、印の無い `.ndf` が途中で残らない。`.ndf` が既にあり、空なら印を置いて使う。中身があるのに印が無ければ、NDF のものではないので何も変えずに `stopped`・`precondition` で止まる。それ以外の環境は uv の既定（`uv tool dir`・`uv tool dir --bin`）のままで、`ndf.sh` を `<XDG_CONFIG_HOME か ~/.config>/ndf/ndf.sh` に置く |
| 打つコマンド | devbase では `uv tool install --force --managed-python <プラグインルート>/cli` を打ち、`UV_TOOL_DIR`・`UV_TOOL_BIN_DIR`・`UV_PYTHON_INSTALL_DIR`（`.ndf/python` の直下の、NDF が作った専用のディレクトリ。下の「NDF が入れた Python の記録」）と `UV_PYTHON_INSTALL_BIN=0` を子の環境にだけ入れる。`UV_PYTHON_INSTALL_BIN=0` は、uv が管理の Python の実行ファイルを `.ndf` の外（`~/.local/bin` など）へ置かないようにするためである。それ以外では `uv tool install --force <プラグインルート>/cli`（Python の選び方は uv の既定）。`<プラグインルート>` は、この `ndf self install` を動かしている導入済みのプラグインのディレクトリ（ローカルのパス）である。uv は `NDF_UV_BIN`、無ければ PATH の `uv` |
| NDF が入れた Python の記録 | devbase だけ。NDF の uv が入れる Python は、`<そのディレクトリ>/.ndf/python` の直下に NDF が作る専用のディレクトリ（名前は乱数の識別子）だけに入れ、uv にはそのディレクトリを `UV_PYTHON_INSTALL_DIR` で渡す。名前は NDF の記録にしか現れないので、ほかの uv の処理がそこへ Python を入れることは無く、NDF の uv が `--managed-python` で見つける Python もそこにあるものだけになる。記録は `<そのディレクトリ>/.ndf/python.json` で、`installed`（NDF が作ったと確かめた専用のディレクトリ）と `pending`（作ったが記録を締めていない専用のディレクトリ）を持つ。各要素は、ディレクトリの名前と、その実体を表す番号（デバイスと inode）の組である。導入は、`installed` に番号の同じディレクトリがあればそれを使い回し（入れ直しのたびに Python を取得し直さない）、無ければ新しく作り、uv を起動する前に `pending` に書く。uv が成功しても失敗しても、その直後に「記録の締め」を行う。記録の締めは、`pending` のディレクトリの番号が今も同じなら `installed` に移して `pending` を消す。番号が違う・ディレクトリが無いときは `installed` に移さずに `pending` だけを消す（そのディレクトリは NDF が作ったと確かめられないので、撤去で消さない）。プロセスが強制終了されて `pending` が残ったときは、次の `install` と `uninstall` が、`.ndf` の持ち主を確かめた後、`.ndf` の下を変える最初の操作として同じ締めを行う。どちらの締めも、uv の成否や中断によらず `installed` に移すのは、そのディレクトリを作ったのが NDF で、中へ書くのが NDF の起動した uv だけだからである。置き場の前後の差分と、ツールの環境が参照する先から作り手を推し量る方法は採らない。参照する先しか分からない Python は、ほかの uv の処理が入れて NDF の uv が見つけて使っただけかもしれず、NDF が作ったとは確かめられないためである。`.ndf/python` の直下の、`installed` に無いディレクトリは、NDF が作ったと記録していないので撤去で消さず、`kept` と理由（「NDF が作ったと記録していない」）を出す（決定 10） |
| 排他 | `install` と `uninstall` は、`.ndf` の持ち主の確かめ・uv の起動・`ndf.sh` の設置と撤去・片付けの全体を 1 つの錠（devbase では `.ndf` の外の `<そのディレクトリ>/.ndf-self.lock`、それ以外は `<XDG_STATE_HOME か ~/.local/state>/ndf/self.lock`）の中で行う。シェルは `*.sh` だけを読むので、`.ndf-self.lock` は読まれない。錠のファイルは、ほかのコンテナとの排他に使うので `uninstall` でも消さず、`kept` と理由を出す。待つ上限はコントラクト `entry.self-lock`（120 秒）。devbase でない環境で錠と記録をこの状態の保存先に置くと、導入の後の最初の `ndf` の起動が、`format.json` の無いその保存先を 10.x の旧い状態と判定して `ndf.v10-<日付>` へ退避する。導入の記録も退避先へ移るので、`uninstall` が足した 1 行を見つけられなくなる。#5256 で錠と記録を `<XDG_CONFIG_HOME か ~/.config>/ndf/` へ移して直す（[issue-5256-design.md](./issue-5256-design.md)）。 |
| シェルの設定 | `ndf.sh`（中身は下）と rc の 1 行を置くか、書かずに済ませるかは、表の下の「シェルの設定を置くかの判定」で決まる。この行は、置くときの場所と足し方を書く。判定の 1（devbase）に当たる場合は、`<シェルの設定のディレクトリ>/ndf.sh` に置く。シェルが毎回読むので rc は書かない。判定の 3（devbase でなく、`SHELL` が bash か zsh）に当たる場合は、`<XDG_CONFIG_HOME か ~/.config>/ndf/ndf.sh` に置き、次の起動ファイルにそれを読む 1 行（下の「rc の 1 行」）を足す。判定の 2 と 4 では新しく置かず、rc の 1 行も足さない。起動ファイルは環境変数 `SHELL` の名前で決める。`bash` なら、対話シェルが読む `~/.bashrc` と、ログインシェルが読むファイル（`~/.bash_profile`・`~/.bash_login`・`~/.profile` のうち最初にあるもの。どれも無ければ `~/.bash_profile` を作る）の 2 つに足す。bash のログインシェルは `~/.bashrc` を読まないことがあるためである（[Bash の起動ファイル](https://www.gnu.org/software/bash/manual/html_node/Bash-Startup-Files.html)）。両方から読まれても、`ndf.sh` は PATH を重ねて足さず、関数を定義し直すだけである。`zsh` なら、ログインでも対話シェルなら読む `<ZDOTDIR か ~>/.zshrc` に足す。足したファイルの実体のパスと、NDF が作ったファイルかを、記録 `<XDG_STATE_HOME か ~/.local/state>/ndf/self.json` に残す。撤去は、この記録にあるファイルと、上の候補のファイルのすべてから、同じ 1 行を探して除く。導入の後に `SHELL` を変えても、導入のときに足したファイルから除くためである。PATH は新しいシェルから効くので、今のシェルのために、PATH を変えずに打てる絶対パスを `summary` に出す。devbase でない環境で錠と記録をこの状態の保存先に置くと、導入の後の最初の `ndf` の起動が、`format.json` の無いその保存先を 10.x の旧い状態と判定して `ndf.v10-<日付>` へ退避する。導入の記録も退避先へ移るので、`uninstall` が足した 1 行を見つけられなくなる。#5256 で錠と記録を `<XDG_CONFIG_HOME か ~/.config>/ndf/` へ移して直す（[issue-5256-design.md](./issue-5256-design.md)）。 |
| シェルの設定を書き換えるときの権限 | rc のファイルと `ndf.sh` を置き換えるときは、元のファイルの権限（`0600` など）と所有グループをそのまま保つ。置き換えに使う一時ファイルは、本文を書く前に元と同じ所有グループと権限にする（元が無いときは `0600`）。利用者が rc に秘密を書いて読み取りを自分だけにしていても、撤去や入れ直しの後に同じマシンのほかの利用者から読めるようにしないためである。置き換えは新しいファイルを作るので、元のファイルのアクセス ACL は引き継がれない。ACL があるとき、グループの権限ビットは ACL のマスクを表すことがあり、ビットだけを移すと、元の ACL で読めなかった所有グループのメンバーが読めるようになる（[ACL の項目と権限ビットの対応](https://man7.org/linux/man-pages/man5/acl.5.html#CORRESPONDENCE_BETWEEN_ACL_ENTRIES_AND_FILE_PERMISSION_BITS)）。置き換えの一時ファイルは新しく作るので、親ディレクトリのデフォルト ACL を受け継ぐことがあり、元の権限を設定すると受け継いだ ACL のマスクも変わる。そのため、rc のファイルから 1 行を除くための置き換えは、元のファイルの所有者が自分で、元のファイルに ACL が無く、一時ファイルも ACL を受け継いでいないと確かめられ、所有グループを付けられるときだけ行う。Linux では、元のファイルと、作った直後で本文を書く前の一時ファイルの拡張属性 `system.posix_acl_access` で確かめる。macOS では、`ls -lde` の 1 回の出力で、元のファイルの権限の欄の末尾の `+` と、親ディレクトリの ACL の継承の印 `file_inherit` を確かめる。macOS で `ls` を起動するのは、次の 3 つの操作だけである。(1) rc のファイルから 1 行を除くとき（`uninstall` と、`--no-claude-function` を付けた `install`）。(2) 既存の `ndf.sh` を別の中身で置き直すときと、中身が同じ `ndf.sh` を起動ファイルから新しく読ませるとき。後者は、起動ファイルを読んで 1 行を足すと決めたときと、読めない起動ファイルに手で 1 行を足す案内を出すときである。(3) `ndf.sh` を新しく置くとき。(1) と (2) は、そのファイル 1 つにつき、変える前の表示の判定で 1 回起動する。変える時は、対象のファイルと親ディレクトリの `os.stat` の 3 つの値（デバイス番号・inode 番号・変更時刻 `st_ctime`）が表示のときと同じなら、表示の判定を使い回し、起動し直さない。ACL を変えると `st_ctime` が変わるので、使い回せるのは ACL が変わっていないときだけである。(3) は表示の判定では起動せず、変える時に、作った一時ファイルについて 1 回だけ起動する（下の新しく置く `ndf.sh` の段落）。確かめられないとき（ACL がある・一時ファイルが ACL を受け継いだ・ACL の有無を確かめられない・所有者が自分でない・所有グループを付けられない）は置き換えず、そのファイルを `kept` と、1 行を手で消す案内で出す。残った 1 行は `ndf.sh` が無ければ何もしないので、シェルの起動で誤りを出さない。rc に 1 行を足すのは末尾への追記なので、所有者と ACL は変わらない。<br><br>ハードリンクでほかの名前と実体を共有する rc のファイル（リンクの数が 2 以上）からは、1 行を除くための置き換えをしない。撤去で調べる起動ファイルの候補と導入記録のうち、この実体を指す各パスを `kept` として表示し、「ハードリンクでほかの名前と中身を共有していて、置き換えるとリンクが切れる」と、1 行を手で消す案内を出す。その範囲の外にあるリンクの名前は探さない。予告（`--dry-run`）でも同じに出す。置き換えは新しい実体を作るので、置き換えた名前だけが元の実体から外れ、利用者が作ったリンクの関係（たとえば `~/.bash_profile` を `~/.bashrc` のハードリンクにしたもの）が撤去の後に壊れるためである。リンクの数は ACL より先に見るので、このときは macOS でも `ls` を起動しない。元の実体へ直に上書きしてリンクを保つ案は、書き込みの途中で止まると起動ファイルが壊れるので採らない。導入では末尾へ追記するだけなので、リンクの関係は変わらない。<br><br>既存の `ndf.sh` は、中身を置き直す場合も、同じ中身を使い続ける場合も、グループかほかの利用者が書き込めるときは `kept` にする（`chmod go-w` で外す案内を出す）。ほかの人が書き換えられる `ndf.sh` を読ませると、その人が後から書き換えた内容が利用者の権限で動くためである。中身を置き直すときは、これに加えて、rc から 1 行を除くときと同じ 4 つの条件（所有者が自分・元のファイルに ACL が無い・一時ファイルが ACL を受け継がない・所有グループを付けられる）を確かめ、確かめられなければ `kept` にする。このため macOS では、既存の `ndf.sh` を置き直す `install`（`--dry-run` を含む）でも `ls` を 1 回起動する。今の `ndf.sh` のバイト列が置く中身と同じなら、書き換えない。書き換えを省くかと、起動ファイルから読ませてよいかは分けて判定する。同じ中身でも、次のどれかなら `kept` にし、起動ファイルに 1 行を足さない。リンクか通常のファイルでない、所有者が自分でない、グループかほかの利用者に書き込みの権限がある、ACL がある、のどれかである。macOS で ACL を後から確かめるときは、判定のときに本文を読んだ実体と、権限と ACL を確かめた実体が同じかを、確かめる前と後で見る。違えば、差し替えられたものとして 1 行を足さない。確かめる途中の `OSError`（エディタの保存などで一時的に見えない）も、確かめられないものとして `kept` にする。ACL は、Linux ではプロセス内で毎回確かめる。macOS では、上の起動条件 (2) の後者のとき、つまり起動ファイルへ新しく 1 行を足すと決めたときと、読めない起動ファイルに手で 1 行を足す案内を出すときだけ `ls` で確かめる。どの起動ファイルにも追記せず、手で追記する案内も出さない入れ直しでは、`ls` を起動しない。何も新しく読ませないので、確かめても結果が変わらないためである。同じ中身をそのまま読ませるときは置き換えないので、見るのは `ndf.sh` 自体の ACL（`ls -lde <ndf.sh>` の権限の欄の `+`）だけで、親ディレクトリの継承の指定は見ない。継承の指定が関係するのは、新しいファイルを作る置き直しと新規作成だけである。足すかは、各起動ファイルの実体をそのステップで 1 回だけ読んだ本文で決め、ACL の確認と追記にも同じ本文を使う。読み直さないので、確認と追記の判断が別々の読み取りで食い違うことが無い。シンボリックリンクかハードリンクで同じ実体（デバイス番号と inode 番号）を指す起動ファイルは 1 つにまとめ、読み取りと追記を 1 回にする。まとめないと、片方への追記で大きさと更新時刻が変わり、もう片方は自分の追記を利用者の書き換えとみなして、手で足す案内を出してしまう。まとめた後も、変える前の表示と結果には、内容が変わる起動ファイルのパスをすべて出す。まとめた側のパスには、代表のパスと同じ `action` で、理由に「<代表のパス> と同じ実体」を添える。どのファイルの中身が変わるかを、利用者が表示から見落とさないためである。ただし、候補の外の名前ともハードリンクで共有している実体には足さない。候補の外にある名前（ほかのシェルの設定ファイルなど）は表示に出せないので、追記すると、利用者が表示で見ていないファイルの中身も変わるためである（決定 9）。判定では、起動ファイルの候補からシンボリックリンクをたどり、解決後のパスが同じものは 1 つにまとめる。その実体のハードリンクの数が、こうして把握した異なるパスの数より多ければ、追記しない。このときは候補のうちその実体を指す各パスを `kept` にし、共有先を確かめて 1 行を手で足す案内を出す。既に 1 行がある実体は変えないので、この判定をしない。実際に追記するときは、変える前の表示で足すと示したパスの集まりを使う。追記する実体を指すパスのうち、1 つでも表示で足すと示していなければ、その実体には足さず、`kept` にして手で足す案内を出す。uv の処理を待つ間に共有先が変わり、表示で `kept` とした起動ファイルが足す先になっても、表示した範囲を超えて書き換えないためである。追記は、リンクをたどらずに開いた実体が読んだときと同じかを確かめてから行い、違えば足さずに `kept` にする。読んだ後に末尾に改行の無い内容で保存されたとき、既存の最終行に続けて書かないためである。無い起動ファイルは排他的に作り、作れたときだけ NDF が作ったと記録する。起動を増やすのは、置き換えると元の ACL が外れ、利用者が ACL で設定した書き込みの拒否が消えるためである。`ndf.sh` は利用者のシェルが読み込むので、拒否されていた人が書き換えられるようになると、利用者のシェルでその人のコマンドが動く。起動しない案は 3 つ検討して採らなかった。macOS では ACL を確かめずに置き換える案は、上の書き込みの拒否を消す。ctypes で macOS の ACL の API（`acl_get_link_np` など）をプロセス内で呼ぶ案は、手元と CI に macOS が無く確かめられない。置き換えずに元のファイルへ上書きする案は、書き込みの途中で止まると `ndf.sh` が壊れ、次の導入がそれを利用者のファイルとみなして直せなくなる。<br><br>rc と `ndf.sh` は、判定のときに読んだ実体（デバイス番号・inode 番号・大きさ・更新と変更の時刻・リンクの数）を持ち、一時ファイルへ書き終えた後、置き換える直前（消すときは消す直前）に確かめ直す。替わっていれば、エディタの保存などで利用者が書き換えたものとして置き換えず、`kept` と打ち直しの案内で出す。確かめ直してから名前を変えるまでのごく短い間に保存した内容は失われうる。`ndf.sh` が無いと判定して新しく置くときは、一時ファイルをハードリンクで公開し（`os.link`。同じ名前が既にあれば失敗する）、既存の名前を上書きしない。判定の後に利用者が同じパスへ保存したファイルは、どの時点で現れても残り、`kept` で出る。<br><br>新しく置く `ndf.sh` は、実際に作った一時ファイルが ACL を受け継いでいないことを、本文を書く前（公開の前）に確かめる。ハードリンクで公開すると、一時ファイルが受け継いだ ACL がそのまま残り、ACL で許された別の利用者が、利用者のシェルが読み込む `ndf.sh` を書き換えられるためである。Linux では、rc と同じく一時ファイルの拡張属性で確かめる。macOS では、作った一時ファイルそのものを `ls -lde` で 1 回見て、権限の欄の 11 文字目が `+` でないことを確かめる。親や祖先のディレクトリの ACL から推測しないのは、実物を見れば次の 3 つの場合も正しく決まるためである。置く先がシンボリックリンクの先のディレクトリである場合、ディレクトリにだけ継承する ACL（`directory_inherit` だけの項目）がある場合、確かめた後に親の ACL が変わった場合である。一時ファイルが ACL を受け継いでいる場合と、受け継いだかを確かめられない場合は、公開せずに一時ファイルを消し、`kept` を返す。受け継いでいたときは、その ACL の用途を確かめ、外してよい場合だけ外して打ち直す案内を出す。確かめられなかった（`ls` を起動できない・出力の形が違う）ときは、ACL があるとは限らないので外す案内をせず、確かめられなかったことと、ACL は変えずに原因を確かめる案内を出す。変える前の表示（`--dry-run` を含む）は一時ファイルを作らないので、この確かめはできない。そのため、上の結果 JSON の行の書き方に従い、`placed` の理由に置く時に確かめることを添える |
| 配った形と同じかの判定 | 消す・置き直す・uv に上書きさせる前に、シェルが読むファイル（`ndf.sh`・`ndf-relay.sh`・`shellrc`）と、11.x の古いエントリポイント（`~/.local/bin` の `ndf`・`ndf-relay` と `relay.py`）の中身を、NDF が配った形と比べる。`ndf.sh` は `rc_body` の形（実行ファイルの置き場のパスの 1 行と、`claude` 関数の有無だけが違ってよい）と、ほかは古いエントリポイントの表に持つ版ごとの中身の型（パスの部分だけを変数にしたもの）と比べる。パスの部分は、その版の NDF が書いた引用の形（10.x は `"$HOME/…"` か `"<絶対パス>"`、11.x は `shlex.quote` の形）だけを受け、同じ変数が何度現れても、すべてが同じパスのときだけ同じとみなす。パスの後ろに `;true` などのコマンドを足した行や、読み込む側のパスだけを書き換えた行は、配った形と違う行に数える。本文は、リンクをたどらずに開いた通常のファイルだけを読み、消す直前には、判定したファイルがまだ同じパスにあるか（置き換えや書き換えが無いか）を確かめる。マーカーだけで判定しないのは、マーカーの行を残したまま利用者が編集したファイルを、上書きや削除で戻せなくしないためである。同じなら消すか置き直す。違えば、利用者が書き足したものとして残し、`kept` と「配った形と違う行が <数> 行ある。NDF の行を手で外してから打ち直す」を出す。違う行の中身は出さない |
| 片付け | 「古いエントリポイントの片付け」を通す |
| 結果 JSON | ほかのコマンドと同じ形（`summary` は人が読む文字列、`metrics` は値、`items` は 1 行ずつの結果）で、形は新しい `contracts/schemas/io/self.result.schema.json` に書く。`items` に置いた・消した・残したパスを 1 行ずつ（`path`・`action`（`placed`・`removed`・`kept`）・`reason`）。`metrics` に、入れた `ndf` のパス（`ndf_path`）と、予告だけで変えなかったか（`dry_run`。真偽値）と、`ndf.sh` に `claude` 関数を置いたか（`claude_function`。真偽値）。`--dry-run` では、実際に打ったときに選ぶ操作を同じ `action` で出し、`metrics.dry_run` を真にする。呼び出し元は `metrics.dry_run` で予告と実行を見分ける。ただし、変える時にファイルを作るか消すまで分からない条件は、予告では判定できない。該当するのは次の 4 つである。(1) 書き込みと削除の失敗。(2) 新しく置く `ndf.sh` の一時ファイルが ACL を受け継いだこと。(3) その ACL を受け継いだかを確かめられなかったこと。(4) 読んだ後に利用者が書き換えたこと。予告はこれらが起きない場合の `action` を出し、実行でそれが起きた項目だけが `kept` になる。新しく置く `ndf.sh` の項目では、理由の末尾に (2) と (3) を書く（「置く時に一時ファイルが ACL を受け継いでいるか、受け継いだかを確かめられなければ置かず kept になる」）。変える前の表示の最後の 1 行にも、この 4 つが結果の `items` に `kept` で出ると書く。呼び出し元は、予告の `placed` を「この条件の下で置く」と読み、置いたかは実行の結果で確かめる。`summary` は、入れた `ndf` のパスか、予告であることを文で書く。`warnings` に、共有の置き場を変えたことによるほかのコンテナへの影響 |
| 失敗 | uv の失敗は、uv が見つからない場合と、起動できて 0 以外で終わった場合で案内を分け、どちらも `stopped`・`deps_missing` を返して片付けは行わない。uv が見つからない場合は、uv の入手先（インストールの手順のページ）を案内する。起動していないので終了コードは無い。uv を起動できて終了コードが 0 以外だった場合（`uv tool dir`・`uv tool install`）は、その終了コード、実際に使った保存先（ツール・実行ファイル・devbase では Python）、復旧手順を出す。復旧手順は「ネットワークと索引の設定を確かめてから、プラグインの `bin/ndf` の絶対パスで元の `ndf self` を打ち直す」である。打ち直す 1 行には、元のサブコマンドとオプション（`--dry-run`・`--no-claude-function`）をそのまま載せ、シェル向けに引用する。オプションが落ちると、予告だけのつもりの利用者が実際に変えてしまい、外したはずの `claude` 関数が入るためである。uv の診断は転記しない。uv は索引の設定値を資格情報ごと出し、その形は決まっていないので、伏せる処理では漏れを防げないためである。uv を直に打つ案内もしない。案内どおりに打つと、NDF が子のプロセスにだけ渡す保存先（`UV_TOOL_DIR` など）が効かず、普段の uv の導入物を上書き・削除しうるうえ、`ndf self` の持ち主の確かめも通らないためである。錠を上限まで待っても取れない: `stopped`・`busy`。置き場の `ndf`・前の導入の実行ファイル・`.ndf` が NDF のものと確かめられない・前の導入の記録が読めない・入れ元が有効な導入の候補でない: `stopped`・`precondition`。錠を取れないときと、これらを確かめられないときは、何も変えない。uv が失敗したときも、上の「NDF が入れた Python の記録」のとおり記録を締める |

#### シェルの設定を置くかの判定

`ndf self install` は、次の表の上の行から順に当てはめ、最初に当たった行のとおりに `ndf.sh` と rc の 1 行を扱う。

| # | 環境 | 条件 | `ndf.sh` | rc の 1 行 |
| --- | --- | --- | --- | --- |
| 1 | devbase | 無し（`--no-claude-function` の有無と、使うシェルによらない） | いつも置く。`--no-claude-function` なら `claude` 関数の無い形 | 書かない（シェルの設定のディレクトリをシェルが毎回読む） |
| 2 | devbase でない | `--no-claude-function` を付け、実行ファイルの置き場が、NDF の `ndf.sh` が足した分を除いても PATH にある | 新しく書かない。前の導入が置いた NDF の `ndf.sh` があれば、撤去と同じ判定で消す | 新しく書かない。前の導入が足した 1 行があれば、撤去と同じ判定で除く |
| 3 | devbase でない | 2 に当たらず、`SHELL` が bash か zsh | 置く | 足す |
| 4 | devbase でない | 2 に当たらず、`SHELL` が bash・zsh 以外（fish など） | 新しくは置かない。前の導入が bash か zsh のときに置いた NDF の `ndf.sh` があれば、今回の指定（`--no-claude-function` の有無）で置き直す | 新しくは足さない |

- 1 の理由: コンテナを作り直した後に NDF の実行ファイルの置き場を PATH に足すものは、この `ndf.sh` のほかに無いためである
- 2 の理由: PATH に置き場が既にあれば、書かずに済む。前の導入が置いた NDF の `ndf.sh` と rc の 1 行を消すのは、前の `claude` 関数を残すと、関数を置かない指定をしても `claude` が中継を通り続けるためである。消すことは、変える前の表示と `--dry-run` にも出す
- 2 の「NDF の `ndf.sh` が足した分を除いても PATH にある」: PATH に置き場があっても、環境変数 `NDF_SELF_PATH` が同じ置き場を指していれば、その PATH は前の導入の `ndf.sh` が足したものなので、PATH に無いものとして扱う。この場合は 2 に当たらず、3 か 4 で `ndf.sh`（`claude` 関数の無いもの）を置き直して残す。消すと、同じ導入を打ち直しただけで次の端末から `ndf` が見つからなくなるためである
- 4 の理由: `ndf.sh` と rc の 1 行は bash と zsh の文法なので、そのシェルの起動ファイルに足すと読み込みで失敗するためである。代わりに `warnings` に、実行ファイルの置き場をそのシェルの方法で PATH に足すか、`ndf` を絶対パスで打つことと、`claude` 関数は使えないので `ndf relay run` で起動することを出す
- 4 で前の `ndf.sh` を置き直すのは、新しく置くかの判定（今のシェル）と、前の導入が置いた関数を片付ける判定を分けるためである。`SHELL` を fish に変えてから `--no-claude-function` で入れ直しても、後で開いた bash の `claude` が中継を通り続けることは無い

`install` と `uninstall` が同じ置き場で重なったときは、錠を後に取った側の操作が最終の状態を決める。どちらも、自分が錠の中で行った操作の結果だけを返す。そのため、`uninstall` が uv の環境を消した後に、先に始めた `install` が `ndf.sh` だけを置き直す（実行ファイルが無いのに PATH の設定だけが残る）状態は起きない。

`ndf.sh` の中身は次のとおりである。`<quoted>` には、実行ファイルの置き場のパスを、`shlex.quote` でシェル用に引用したリテラルとして書く。devbase では `DEVBASE_SHELLRC_DIR` の値（実体のパスへ解決しない）に `/.ndf/bin` を付けたパス、それ以外では `uv tool dir --bin` が返したパスである。PATH を調べる箇所と足す箇所は、同じ変数 `_ndf_bin` を二重引用符の中で展開して使う。展開の結果は再びシェルの構文として評価されないので、ディレクトリ名に `$`・`` ` ``・`"` などが含まれても、そのまま 1 つのパスとして扱われる。`--no-claude-function` を付けたときは、最後の `function claude` のブロックを書かない。PATH を足したときだけ、足した置き場を環境変数 `NDF_SELF_PATH` に入れて export する。次の導入は、この値を見て、今の PATH の置き場が `ndf.sh` の足した分かどうかを見分ける（上の「シェルの設定を置くかの判定」の 2 の判定）。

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

`claude` 関数の振る舞いは次のとおりである（bash で、2026-12-04 に確かめた。zsh は手元に無く未確認）。

| 打った所 | 動くもの | 理由 |
| --- | --- | --- |
| 中継の外の端末 | `ndf relay run -- <引数>` | 利用者の `claude` にラッパーを挟む。引数は `--` の後ろに置くので、`claude --help`・`--name`・`--prompt` も NDF のオプションとして読まれず、そのまま Claude Code へ渡る（`relay.cli._split_claude_args` は `--` から後ろを claude の引数として扱う） |
| 中継の中（ラッパーが子へ渡す `NDF_RELAY_DIR` がある） | 本物の `claude`（`command claude`） | ラッパーの中にラッパーを入れ子にしない |
| Claude Code のセッションの Bash（`CLAUDECODE` がある） | 本物の `claude` | Claude Code はシェルの関数を Bash の環境へ写すので、AI が打つ `claude -p` などに中継を挟まない |
| `ndf` が PATH に無い | 本物の `claude` | 入れる前や撤去の後もシェルが使える |

- 関数は自分自身を呼ばない。本物を呼ぶ所は `command claude` で、`ndf relay run` は claude を子のプロセスとして PATH から起動する（シェルの関数を通らない）
- 定義は `function claude {` の形にする。利用者が `alias claude=…` を先に定義していると、`claude() {` の形は bash の新しいシェルの起動で構文の誤りになる（2026-12-04 に bash で確かめた）。`function claude {` の形は誤りを出さず、利用者の別名が先に効く（利用者の設定を上書きしない）。`ndf.sh` を読むのは bash と zsh だけで、どちらもこの形を受ける
- devbase で 10.x の `ndf-relay.sh` を残したとき（10.x のラッパーが動いている間）は、2 つのファイルが `claude` を定義する。シェルは名前の順（`ndf-relay.sh` → `ndf.sh`）に読むので、後の `ndf.sh` の関数が効く

rc の 1 行（devbase でない環境だけ）は次のとおりである。`<quoted>` は `ndf.sh` のパスを `shlex.quote` で引用したものである。足す前に同じ行があれば足さない。rc のファイルがシンボリックリンクなら、リンクを残したまま実体のファイルの末尾へ追記する（dotfiles のリンクを壊さない）。消すときは、実体のファイルからこの 1 行だけを除いて置き換える。

1 行は、読んでいるシェルが bash か zsh のときだけ `ndf.sh` を読む。bash のログインシェルの起動ファイルに `~/.profile` を選んだとき、`~/.profile` は `dash` などほかのシェルのログインでも読まれる。`ndf.sh` は bash と zsh の文法（`function claude {`）なので、ほかのシェルが読むと起動処理が構文の誤りになる。そのため、bash か zsh だけが設定する変数 `BASH_VERSION`・`ZSH_VERSION` のどちらかがあるときだけ読む形にする。`${…:-}` は POSIX のシェルの文法なので、`dash` もこの 1 行自体は誤りなく読み飛ばす。

```sh
[ -n "${BASH_VERSION:-}${ZSH_VERSION:-}" ] && [ -f <quoted> ] && . <quoted>  # ndf self install が足した（ndf self uninstall で消える）
```

### `ndf self uninstall`

`ndf self uninstall` は、`install` が入れたものと古いエントリポイントを消す。`install` と同じ錠の中で、次の順に行う。

1. devbase で `.ndf` に持ち主の印があり、`pending` が残っていれば、記録の締めを行う（NDF が作った専用のディレクトリを `installed` に移す）。変える前の表示を出す。`install` と同じく、実際に消すときと同じ判定で決めた、uv に消させるツールの環境と実行ファイルのパスと持ち主、消すパスと「配った形と同じ」、残すパスと理由である
2. uv の撤去の前に、uv がその撤去で消すツールの環境と実行ファイルを確かめる。uv は撤去のとき、ツールの環境（`<ツールの置き場>/ndf-cli`）と、その導入記録（`uv-receipt.toml` の `[tool] entrypoints` の各 `install-path`）にあるパスを、今の持ち主を確かめずに消す（2026-12-04 に uv 0.13.12 で、`install-path` の symlink を利用者のスクリプトに差し替えてから `uv tool uninstall` を打ち、そのスクリプトが消えて終了コード 0 になることを確かめた）。導入記録の状態は次の 3 つに分けて扱う。(a) ツールの環境が無い: uv の撤去を飛ばす。(b) ツールの環境があるのに導入記録が無いか読めない: 環境が NDF のものと確かめられず、uv が消すパスも分からないので、uv の撤去を打たず、環境のパスと「導入記録が無いので撤去しない」を `kept` で出す。(c) 導入記録が読める: 記録の `install-path` のすべてが `bin_owner` で `ndf-cli`（ツールの置き場の `ndf-cli` の環境の中を指す symlink）か `absent` のときだけ、`uv tool uninstall ndf-cli` を `install` と同じ置き場の環境で打つ。記録の `entrypoints` が空でも、環境は NDF の導入記録を持つので打つ。1 つでも `other`（利用者か別のパッケージが置き換えた）なら、uv の撤去を打たず、そのパスと「NDF のものでないファイルを uv が消すので撤去しない。そのファイルを動かしてから打ち直す」を `kept` で出す。devbase では、さらに `.ndf` に持ち主の印があるときだけ打つ。devbase でない環境のツールは uv の既定の置き場にあり、`.ndf` も印も無いので、印は確かめない（導入記録の確かめは行う）
3. 手順 2 で uv の撤去を打つと決めた場合は、その uv を起動する直前に、導入記録と各パスと環境の実体が予告のときと同じかを確かめ直す（`install` と同じ確かめ直し）。変わっていたか、別の uv が置き場を変えている途中だった場合は、uv を起動せず、手順 4 以降へも進まずに止まる。uv の環境が残ったまま `ndf.sh` と rc の 1 行だけを消すと、端末から `ndf` を使えなくなるためである。手順 2 で uv の撤去を打たないと決めた場合は、そのまま手順 4 へ進む
4. NDF の `ndf.sh` が配った形と同じなら消し、devbase でなければ、記録と候補の起動ファイルから rc の 1 行を除く。「古いエントリポイントの片付け」を通す
5. devbase で、ツールの環境が無いときだけ、`.ndf/python.json` の `installed` にある Python のうち、今のディレクトリの実体の番号が記録と同じものだけを、NDF がそのディレクトリごと消す。消せたものを記録から外す。ツールの環境が無いのは、手順 2 の uv の撤去を打って成功したときと、手順 2 の確かめでツールの環境が初めから無かったとき（(a)）である。後者により、前の撤去が uv の撤去の後、Python の削除の前に中断していても、同じ撤去を打ち直せば Python の片付けから続く。`uv tool install` が Python を取得した後に環境を作れずに失敗した導入が残した Python も、撤去で消える。専用のディレクトリを使うのは NDF のツールの環境だけなので、環境が無ければ消しても困るものは無い。ツールの環境があるのに uv の撤去を打たなかった・失敗したときは、残ったツールの環境がその Python を使っているので、どの Python も消さず、`kept` と「ツールの環境が残っているので消さない」を出す。変える前の表示も同じ判定で決める。番号が違う（同じ名前のディレクトリが別の実体に置き換わった）もの・記録に無いもの・記録が読めないときも消さず、`kept` と理由を出す。Python の撤去に `uv python uninstall` は使わない。`uv python uninstall` は名前で対象を選び、Python のディレクトリのほかに実行ファイルの置き場のリンクも消すので、NDF が持ち主を確かめていないパスに触れるためである。`install` が `UV_PYTHON_INSTALL_BIN=0` で入れるので、`.ndf` の外に消すべき Python のファイルは無い
6. devbase で `.ndf` に持ち主の印が無ければ、手順 2〜5 のうち `.ndf` の下に触れる操作をせず、`kept` を出す。devbase でない環境では、手順 5 は無い（Python は uv の既定の置き場で利用者が管理する）

devbase の置き場（ツール・実行ファイル・Python・`ndf.sh`）は、同じアカウントグループのコンテナが共有している。そのため、あるコンテナで `uninstall` を打つと、ほかのコンテナの端末の `ndf` も動かなくなる。ほかのコンテナが使っているかはこのコンテナから確かめられないので、撤去は止めずに進め、結果の `warnings` に「この置き場は同じアカウントグループのコンテナが共有している。ほかのコンテナでも、入れ直すまで端末の `ndf` が動かない」を 1 行出す（古いエントリポイントの `relay.py` を消すときの警告と同じ扱い）。`--dry-run` は `install` と同じく、表示までで終わる。結果 JSON は `install` と同じ形である。

### `ndf self status`

入れた `ndf` の有無とパス・`ndf.sh` の状態（`claude` 関数の有無を含む）・rc の 1 行の有無・残っている古いエントリポイントを出す。`ndf` の有無とパスは、`uv tool list --show-paths` を 1 回だけ打って得た一覧から決め、uv をほかに起動しない（devbase では、`install` と同じ置き場の環境変数を子に渡す）。一覧には、ツールごとの環境のパス（`ndf-cli v<版> (<ツールの置き場>/ndf-cli)`）と、導入記録にある実行ファイルの登録先（`- ndf (<パス>)`）が並ぶ（2026-12-05 に uv 0.13.12 で確かめた）。登録先は導入記録の項目で、実行ファイルがあることの証拠にはならない（[uv の一覧表示の実装](https://raw.githubusercontent.com/astral-sh/uv/0.11.12/crates/uv/src/commands/tool/list.rs#L246-L273)）。そこで、一覧から `ndf` の登録先を得た後、そのパスに実行ファイルがあり、それが `<ツールの置き場>/ndf-cli/bin/ndf` を指すリンクであることを確かめて `present` を返す。登録先が無い・ファイルが無い・別の先を指すときは `absent` を返す。利用者が実行ファイルを消した後に、導入済みと表示しないためである。古いエントリポイントの一覧は、この出力の `ndf-cli` の環境のパスの親をツールの置き場として片付けの判定（`status`）に渡して作る。置き場の `ndf` が uv の置いたリンクかを見分けるためで、置き場を知るためだけに `uv tool dir` は打たない。`ndf-cli` が一覧に無いときは置き場を渡さず、置き場の位置にあるリンクは古いエントリポイントの残りとして出す。出す形は `install` と同じ `items` で、`action` は `present`・`absent`・`leftover` である。状態表示は、NDF の設定とシェルの設定と古いエントリポイントを書き換えない。ただし、uv の `tool list` は uv 自身の動きとして、ツールの置き場の `.lock` を排他的に取り、無ければ作る（[一覧処理](https://raw.githubusercontent.com/astral-sh/uv/0.11.12/crates/uv/src/commands/tool/list.rs#L39-L53)・[ロックのパス](https://raw.githubusercontent.com/astral-sh/uv/0.11.12/crates/uv-tool/src/lib.rs#L190-L197)・[ロックファイルの作成](https://raw.githubusercontent.com/astral-sh/uv/0.11.12/crates/uv-fs/src/locked_file.rs#L303-L338)）。そのため、置き場に `.lock` ができることと、ほかの uv の処理が終わるまで待つことがある。置き場が読み取り専用などで uv が 0 以外で終わったときは、`ndf` の行を出さずに、uv が失敗したことと終了コードを `warnings` に出し、`ndf.sh`・rc の 1 行・古いエントリポイントの状態は出す。このとき、devbase では置き場を `<そのディレクトリ>/.ndf/tools` と決められるので片付けの判定へ渡し、それ以外の環境では渡さない（置き場の位置のリンクは古いエントリポイントの残りとして出る）。

### 古いエントリポイントの片付け

| 対象 | 置き場 | 消す条件 |
| --- | --- | --- |
| `ndf-relay`・`ndf`（11.x のシェルのスクリプト） | `<XDG_BIN_HOME か ~/.local/bin>/` | `entry-legacy.json` の表のマーカーの行があり、中身が表の 11.x の型のどれかと同じ（「配った形と同じかの判定」） |
| `relay.py` | 下の「設定ディレクトリ」の `ndf/` | `entry-legacy.json` の表のマーカー（`# 中継の複製（ndf relay install が置いた）`）があり、中身が表の 11.x の型のどれかと同じ |
| `relay.root`・`relay.version` | 同じ所 | 消さない。あれば `kept` と理由（手で消してよい条件を含む）を一覧に出す（下の箇条） |
| `shellrc`（10.x の `claude` 関数） | 同じ所 | `entry-legacy.json` の表の 10.x のマーカーの行があり、中身が表の 10.x の型のどれかと同じ（「配った形と同じかの判定」） |
| `ndf-relay.sh`（10.x のシェルの設定） | `<DEVBASE_SHELLRC_DIR が指すディレクトリか ~/.shellrc.d>/` | 同上 |

- マーカーがあっても配った形と違うファイル（`shellrc`・`ndf-relay.sh`・11.x の `ndf`・`ndf-relay`・`relay.py`）は、利用者が編集したものとして消さず、`kept` と理由（違う行の数）を出す。下の「読む・呼ぶ先も残す」規則により、それが読む・呼ぶ `shellrc`・`relay.*` も残る。消すと利用者の追記を `uninstall` でも取り戻せないためである
- 設定ディレクトリは、`~/.claude`・`CLAUDE_CONFIG_DIR`・`NDF_SHARED_CONFIG_DIR`・アカウントの登録簿の各アカウントのディレクトリ（重なりは 1 つにする）である
- マーカーの無いファイルは消さず、`kept` と理由を出す
- devbase でない環境で、uv の実行ファイルの置き場が `~/.local/bin` のままだと、11.x の `~/.local/bin/ndf`（マーカーのあるスクリプト）は、`ndf self install` の `uv tool install --force` が `ndf-cli` のリンクで置き換える。片付けはこのパスを自分では消さず（uv が置き換える）、消す対象の古いエントリポイントとしても扱わない。結果には、このパスを `removed`、理由「uv の ndf で置き換えた」として 1 行出す。残す範囲を広げる規則（読む・呼ぶ先も残す）の起点にもしない。置き換えた後のリンクは `relay.py` を呼ばないので、その `relay.py` は残す理由が無い。変える前の表示も、uv が置き換えることを含めて同じ結果を出す
- `relay.root`・`relay.version` は自分ではマーカーを持たず、旧い NDF が書いたと裏づける記録も無いので、片付けは自動では消さずに `kept` と理由を一覧に出す。案内は、隣に旧い `relay.py` が残るかと、残したリンクや上流が 2 つを指しているかで変える。隣に `relay.py` が残るときは、`relay.py` と 2 つの両方を残し、手でも削除しないよう案内する。`relay.py` が無くても、ほかのアカウントのリンクなどが 2 つを指しているときは、参照元が残る間は手で削除しないよう案内する。`relay.root` は旧い `relay.py` が、`relay.version` は旧い NDF の SessionStart が読むので、`relay.py` の本文を調べても使われ方は分からないためである。どちらにも当たらないときも、同じ設定ディレクトリを使うほかのコンテナの旧い NDF が使っていないことを確かめてから削除するよう案内する。「不要なら手で消す」とだけ案内すると、利用者がまだ使っている 2 つを消し、残した旧い `ndf` が起動先を失ったり、旧い SessionStart が記録した版を判断できず、より古いプラグインへ `relay.root` を向け直したりするためである。中身が絶対パスやバージョンの形をしていても、NDF が書いた後に利用者が書き換えていないことの証拠にはならず、自動で消すと、利用者が手で書き換えた参照先やバージョンを、導入や撤去のコマンドを打っただけで失わせることになる（Value 6・共通原則 C4）。手で消すまで、打つたびに同じ行を出す。`ndf self status` も `leftover` で出す。理由の正本は、詳細設計の `sweep` の「`relay.root`・`relay.version` の扱い」である
- 今の NDF は `relay.root`・`relay.version` を読まず、`relay.py` を消した後はほかに読む者もいないので、残しても端末の `ndf` や新しいシェルの動きは変わらない。消す・残すの判定が無いので、片付けを中断して打ち直しても、この 2 つの扱いは 1 回打ったときと同じである
- 10.x のシェルの設定（`ndf-relay.sh`）・`shellrc`・`relay.py` は、この順に読む・呼ぶ 1 組として扱う。上流のファイルを残すときは、それが読む・呼ぶ下流のファイルも残す。`ndf-relay.sh` を残すときはすべての設定ディレクトリの `shellrc` と `relay.*` を残し、ある設定ディレクトリの `shellrc` を残すときは、同じ所と、`shellrc` の本文が指す設定ディレクトリ（決められなければすべて）の `relay.py`・`relay.root`・`relay.version` を残す。残したファイルが消したファイルを呼んで、新しいシェルや `claude` 関数が壊れることを防ぐためである
- 旧い NDF（10.x）のラッパーが動いている間（`registry.legacy_running`）は、10.x の対象（`shellrc`・`ndf-relay.sh`）を消さず `kept` と理由を出す。上の規則により、それらが呼ぶ `relay.py`・`relay.root`・`relay.version` も残る
- 片付けは、上の表のファイルの中身を、マーカーと配った形との比べのためにだけ読む。結果と表示には、パスと判定の結果と違う行の数だけを出し、中身は出さない
- 共有の設定ディレクトリの `relay.py` を消すと、同じアカウントグループで入れ直していないほかのコンテナの 11.x の `ndf`・`ndf-relay`（各コンテナの `~/.local/bin` のシェルのスクリプト）は、消えた `relay.py` を呼んで止まる。ほかのコンテナが使っているかはこのコンテナから確かめられないため、片付けは止めずに進め、結果 JSON の `warnings` に「同じアカウントグループのほかのコンテナでは、入れ直すまで端末の `ndf`・`ndf-relay` が止まる。各コンテナで導入の 1 行を打つ」を 1 行出す。同じことを `/ndf:install-wrapper` の手順と版上げの PR の本文にも書く。止まったコンテナでも、Claude Code の中の `ndf`（プラグインの `bin/ndf`）と導入の 1 行は使える
- 消したファイルは `items` に `removed` で出す。`kept` の行は、残っている限り打つたびに出す。2 回目は `removed` の行が無く、`kept` の行だけが出る（ファイルの状態は 1 回目の後と変わらない）

## 処理の流れ

```mermaid
sequenceDiagram
  participant U as 利用者
  participant S as ndf self install（プラグインの bin/ndf）
  participant UV as uv
  participant L as ndf（ランチャー）
  participant B as 最新のプラグインルート/bin/ndf
  U->>S: /ndf:install-wrapper の手順
  S->>S: 置き場の錠を取り、入れ元が有効な導入の候補かを確かめる
  S->>UV: uv tool install --force <root>/cli（devbase では --managed-python と置き場の環境変数）
  UV-->>S: 置いた ndf のパス
  S->>S: ndf.sh（PATH と claude 関数）を置く。devbase でなければ rc に 1 行を足す
  S->>S: 古いエントリポイントを片付け、錠を解く
  S-->>U: 置いた・消した・残したパス
  U->>L: 新しいシェルで claude（関数が ndf relay run へ渡す）
  L->>L: installed_plugins.json と Codex の置き場を読む
  L->>B: exec（NDF_LAUNCHER_DIGEST 付き）
```

## 決定の記録

### 決定 1: プラグインの更新に入れ直し無しで追従するため、ndf を「プラグインを探して呼ぶだけ」のランチャーにする

- **質問**: `uv tool install` で入れる `ndf` を、NDF の本体を丸ごと入れたものにするか、プラグインの `bin/ndf` を呼ぶだけのランチャーにするか
- **選んだ案**: 標準ライブラリだけのランチャーのパッケージ `ndf-cli`（`plugins/ndf/cli/`。実行ファイル `ndf`）を作る。ランチャーは起動のたびに導入済みのプラグインを探し、その `bin/ndf` を exec する
- 採らなかった案: `plugins/ndf/pyproject.toml` に実行ファイルを持たせ、本体を tool の環境へ入れる（本体はプラグインルートからの相対で `contracts/`・`skills/` を読むため入れた先では動かない。依存 26 個を tool の環境へもう 1 組入れる。入れたときのバージョンで固まり、プラグインの更新に追従しない）
- 採らなかった案: プラグインの `bin/ndf` へのシンボリックリンクを PATH に置く（リンク先がバージョンごとのディレクトリで、更新で古いバージョンを呼び続けるか、消えて止まる）
- **代償**: 本体とは別に、小さなパッケージを 1 つ持つ。ランチャー自身を直したときは利用者が入れ直す（決定 3 の知らせで分かる）。uv の tool の環境は導入した Python のマイナーバージョンに結び付くため、共有の置き場では Python の選び方を決める必要がある（決定 4）
- 作り方: 自前で作る・ライブラリやサービスを使う
- 比べた候補: LIB1 / LIB2 / STD1 / PRD1
- 根拠: Value 3「同じ手当てが繰り返されたら、まずその手順そのものを無くす」・Value 12「調べた製品と取り込んだ理由は設計文書に残る」（MVV バージョン 11）。STD1・PRD1

### 決定 2: コンテナどうしの取り合いを無くすため、向き先を書かずに起動のたびに導入の記録から探す

- **質問**: ランチャーはプラグインルートをどこから知るか
- **選んだ案**: 起動のたびに、Claude Code の導入の記録と Codex のプラグインの置き場を読む。導入の記録で読むのは `installed_plugins.json` の `ndf@*` の `installPath` である。そのうち、利用者が有効にしている取得元で、今の作業場所に当てはまる導入だけを候補にする（Claude Code の `enabledPlugins` と Codex の `enabled` を、「ランチャーの探し方」に書いた順で読んだ結果と、導入のスコープで決める）。`bin/ndf` が実行できる候補のうち、バージョンの最も大きいものを選ぶ。どこにも書かない
- 採らなかった案: キャッシュにあるものをすべて候補にする（Codex は無効にしたプラグインのファイルもキャッシュに残すので、利用者が止めた版を起動しうる）
- 採らなかった案: 今の `relay.root` のように向き先を 1 行のファイルに書く（共有の `~/.claude` にコンテナごとのパスを書き合い、要求仕様の「事象」の取り合いが残る。受け入れ条件 9 に反する）
- 採らなかった案: 導入の時点でプラグインルートを固定してランチャーに埋める（更新に追従せず、受け入れ条件 3 を満たすには毎回の入れ直しが要る）
- 採らなかった案: キャッシュのディレクトリの中で最も新しいものを選ぶ（Claude Code は古いバージョンのディレクトリを残すため、導入の記録と違う版を選びうる。Claude Code の側は記録を正にする）
- **代償**: 起動のたびに JSON を 1 つ読み、ディレクトリを 1 回列挙する（数ミリ秒。非機能の条件は実装で測る）。Claude Code の導入の記録の形が変わると探せなくなる（そのときは理由を出して止まる）
- 作り方: 自前で作る・標準に倣う
- 比べた候補: PRD2 / PRD1
- 根拠: Value 8「同じ事実を 2 か所に持たない」・Value 3「同じ手当てが繰り返されたら、まずその手順そのものを無くす」（MVV バージョン 11）。PRD2

### 決定 3: 古いランチャーで黙って動かないよう、本体がランチャーのファイルの中身を比べて入れ直しの 1 行を出す

- **質問**: 受け入れ条件 3 の 2 つの結果（更新したバージョンを出す・違いと合わせる 1 行を出す）のどちらを採るか
- **選んだ案**: プラグインの更新には決定 2 で自動で追従し、`ndf --version` は更新したバージョンを出す。ランチャー自身の古さは、ランチャーのパッケージ（`ndf_cli`）の中身で確かめる。ランチャーは自分のパッケージのダイジェスト（`.py` のファイルすべてを相対パスの順に並べ、各ファイルの「相対パス・NUL・中身」を順に SHA-256 へ通した値）を `NDF_LAUNCHER_DIGEST` で渡し、本体はプラグインの `cli/src/ndf_cli/` から同じ計算で求めた値と比べる。計算はランチャーの `digest.py` の 1 か所に置き、本体はそのファイルをパスで読み込んで同じ関数を呼ぶ（同じ計算を 2 か所に持たない）。違えば、入れ直しの 1 行 `ndf self install` を標準エラーへ出して続ける（古いランチャーでもこの 1 行は動き、置き場の決定と片付けもそろうため、uv の 1 行とは出し分けない）。ランチャーのコードを変えれば、人が版を上げなくても中身の値が変わるので、案内は必ず出る。本体は `NDF_LAUNCHER_DIGEST` を読んだ直後に自分のプロセスの環境から外す。そのため、1 行はランチャーが直接起動したその 1 回だけに出る。`ndf relay run` が起動した claude・tmux・hook・AI の Bash には値が引き継がれず、その中の `ndf` の呼び出しは 1 行を出さない
- 採らなかった案: ランチャーのバージョンを `cli/pyproject.toml` に置き、ランチャーのコードを変えた PR で人が上げる（上げ忘れると入れ直しの案内が出ず、利用者が直したランチャーへ移れない。上げ忘れをレビューで見るのは、判断の要らない手順を人に任せることになる）
- 採らなかった案: 上の案に、`plugins/ndf/cli/` を変えたのに版が変わらない差分を落とす検査を足す（版とコードの一致を検査で縛る形で、値の置き場が 2 つになる）
- 採らなかった案: ランチャーのバージョンをプラグインのバージョンと同じにする（リリースのたびに全員へ入れ直しの案内が出る）
- 採らなかった案: 比べる処理をランチャーに置く（ランチャーは入れたときのコードで固まるので、比べ方を直せなくなる）
- 採らなかった案: `NDF_LAUNCHER_DIGEST` を子へ引き継いだままにする（中継の下の claude の中で `ndf` を呼ぶたびに同じ 1 行が付き、hook と AI のコマンドの出力が呼び出しの回数だけ増えて AI の文脈を使う。AI が入れ直しの 1 行を自分で打つ誘因にもなる）
- 採らなかった案: ランチャーを 1 つのファイル（`ndf_cli/__init__.py`）に置き、そのファイルの SHA-256 を比べる（はじめに選んだ案。実装で 1150 行になり、`ndf check` の規則 lines の上限 1000 行を超えた。そのファイルを規則の対象から外すと、責務を分けないまま先送りになる。責務ごとのモジュールに分けると最終形が綺麗になるので、ランチャーをパッケージの複数のモジュールに分け、ダイジェストをパッケージの全ファイルの値に変えた。分けた後に 1 つのファイルだけを比べると、兄弟のモジュールを変えても入れ直しの案内が出ない）
- 採らなかった案: ダイジェストの計算を本体にも書き写す（同じ計算が 2 つになり、片方だけを直すと食い違う。本体は `digest.py` をパスで読み込む）
- **代償**: 起動のたびに、パッケージのファイルの読み取りとハッシュの計算が 2 回ずつ増える。ランチャーが自分のパッケージの `.py` のファイルを読んでダイジェストを取り、本体がプラグインの `cli/src/ndf_cli/` の `.py` のファイルを読んでダイジェストを取る。どちらも合わせて数十 KB のファイルだが、所要時間はまだ測っていない（「未確認のまま残ること」）。非機能の条件の測定（ランチャー経由の `ndf --help` の 10 回）にこの 2 回は含まれ、別に 2 回の分だけを測った値も PR の本文に残す。`cli/pyproject.toml` の `version` はパッケージの形に要るだけの固定の値で、比べには使わない
- 根拠: Value 3「判断の要らない手順（待ち・集計・検査・記録・整形・起動の組み立て）は仕組みが進める」・Value 13「確かめていないものは済んだと記録されない」（MVV バージョン 11）

### 決定 4: devbase で作り直しても残るよう、シェルの設定のディレクトリの下に入れて PATH を 1 行で足す

- **質問**: uv の tool の既定の置き場（`~/.local`）が消える devbase で、入れた `ndf` をどこに置き、新しいシェルの PATH へどう載せるか
- **選んだ案**: 環境変数 `DEVBASE_SHELLRC_DIR` がディレクトリを指していれば、ツールを `<そのディレクトリ>/.ndf/tools`、実行ファイルを `<そのディレクトリ>/.ndf/bin` に置く。tool の環境は、同じ置き場の下 `<そのディレクトリ>/.ndf/python` の、NDF が作る専用のディレクトリに入れた uv の管理の Python で作る（`--managed-python`。決定 10）。`UV_TOOL_DIR`・`UV_TOOL_BIN_DIR`・`UV_PYTHON_INSTALL_DIR` は `uv tool install` の子にだけ渡す。あわせて、PATH を足す `<そのディレクトリ>/ndf.sh` を置く。この環境変数の無い環境では、ツールと実行ファイルと Python は uv の既定の置き場に入れ、`.ndf` の下には何も書かない（`ndf.sh` と rc の 1 行は、「`ndf self install`」の「シェルの設定」の行のとおり置く）
- Python を共有の置き場に入れる理由: tool の環境はアカウントグループのコンテナで共有される。イメージの Python（`/usr/bin/python3`）で作ると、環境はそのマイナーバージョンに結び付く。Python のマイナーバージョンが違うコンテナ（イメージの更新の途中など）から入れ直すと、最後に入れた側でだけ動き、もう一方のコンテナの `ndf` は import の誤りで止まる。管理の Python を共有の置き場に入れれば、どのコンテナも同じ Python のファイルを使うので、イメージの Python によらず同じ環境が動く
- 採らなかった案: イメージの Python で作る（`--no-managed-python`。上の理由で、マイナーバージョンの違うコンテナどうしで入れ直しの取り合いになる）
- 採らなかった案: Python のマイナーバージョンごとに置き場を分け、`ndf.sh` が今のコンテナに合う置き場を選ぶ（シェルの起動のたびに Python のバージョンを調べる処理が要り、置き場もバージョンの数だけ増える）
- 採らなかった案: `UV_TOOL_DIR`・`UV_TOOL_BIN_DIR` をシェルの設定で常に export する（利用者のほかの uv の tool の置き場まで変わる）
- 採らなかった案: `uv tool update-shell` に任せる（`~/.bashrc` を書くが、devbase では作り直しで消える）
- 採らなかった案: `~/.claude` の下に入れる（シェルの設定のディレクトリと同じく共有される置き場だが、受け入れ条件 9 は `~/.claude` の下へ venv の場所を書くことそのものを禁じる。Claude Code が持つ設定の置き場に別のツールの環境を混ぜないためである。シェルの設定のディレクトリの下の tool の環境が持つパス（`<dir>/.ndf/python`・`<dir>/.ndf/tools`）は、同じアカウントグループのどのコンテナでも同じ値で、コンテナごとに違うパスではない）
- 採らなかった案: 利用者の dotfiles の `bin`（`<DEVBASE_SHELLRC_DIR>/.dotfiles/bin`）に置く（利用者のリポジトリの中である）
- 採らなかった案: 共有ボリュームのパスを名指しで使う（devbase の内部の配置で、環境変数で示された値ではない）
- **代償**: devbase の環境変数の名前（`DEVBASE_SHELLRC_DIR`）を NDF が 1 つ読む。devbase の初回の導入では、uv が管理の Python（数十 MB）を 1 回取得する。アカウントグループで 1 回だけで、2 回目からは使い回す。費用が増える理由は上の「Python を共有の置き場に入れる理由」で、代わりの案は採らなかった 2 つの案である。管理の Python は CPU のアーキテクチャごとに違うため、同じアカウントグループに CPU のアーキテクチャの違うコンテナが混ざると動かない（「未確認のまま残ること」）
- 作り方: ライブラリやサービスを使う
- 比べた候補: PRD1 / PRD3 / STD2
- 根拠: Value 4「設定か引数を渡せば同じ工程が使える」（MVV バージョン 11）。PRD1・STD2。devbase かどうかは環境変数で受け、同じコマンドで入れる

### 決定 5: 入れる・外す・片付けを 1 回で済ませるため、`ndf relay install` を `ndf self` に置き換える

- **質問**: 導入と片付けのサブコマンドを、今の `ndf relay install`・`uninstall`・`status` に残すか、別の名前にするか、uv の 1 行だけにするか
- **選んだ案**: `ndf self install`・`uninstall`・`status` を新しく作り、`ndf relay install`・`uninstall`・`status` は外す。`install` と `uninstall` はどちらも古いエントリポイントを片付ける。自分自身の導入を `self` と呼ぶ形は rustup（`rustup self`）・uv（`uv self`）に倣う
- 採らなかった案: `ndf relay install` の名前のまま中身を替える（入れるのは中継の部品ではなく `ndf` そのもので、名前が役割と合わない）
- 採らなかった案: サブコマンドを持たず、手順書に `uv tool install` の 1 行だけを書く（devbase の置き場・PATH の設定・片付けを人が手で行うことになり、手順がばらつく）
- **代償**: `ndf` が PATH に無いセッション（Codex など）で最初に入れるときは、`ndf` がまだ無い。そのため手順書の 1 行で、手順書の Skill を読み込んだ有効なプラグインのディレクトリのランチャーのモジュールを Python で直に打つ（`python3 -I <プラグインのディレクトリ>/cli/src/ndf_cli/__init__.py self install`。Python 3.11 以上）。ランチャーは「ランチャーの探し方」で導入を選び、その `bin/ndf` で `ndf self install` を呼ぶ。`ndf self install` は同じディレクトリの `cli/` をローカルのパスとして `uv tool install` に渡す。そのディレクトリの `bin/ndf` を直に打たないのは、ランチャーが選ぶ導入（版の最も大きいもの）と違うとき、入れ元の確かめより前にその本体の同期と実行が始まるためである。導入の記録やキャッシュの置き場から探したディレクトリを指す方法は採らない。無効にした導入のランチャーのコードが、有効かを確かめる前に動くためである。こうすると、動くコードはすべて、利用者が Claude Code か Codex で入れた承認済みのプラグインのものになり、git の URL から承認前のコードを取って動かす経路が無い。devbase でも uv の既定の置き場へ 1 度入れてから永続化先へ入れ直すことがなく、`uv tool install` は永続化先への 1 回だけになる。`ndf self uninstall` が見る置き場と、入れた置き場も同じになる。前提は、Claude Code か Codex に NDF のプラグインを入れてあることである。プラグインのディレクトリは、エージェントが読み込んだ手順書の `SKILL.md` を含むディレクトリ（`skills/install-wrapper/`）の 2 つ上で、手順書がその決め方を示す
- 採らなかった案: git の URL のランチャーを `uvx` で動かして `ndf self install` を呼ぶ（ref を固定しない URL は main を指し、版上げの承認の前のスプリントの変更が利用者の端末で動く。ref をリリースのタグに固定しても、タグとプラグインの版を合わせる手順が別に要る）
- 根拠: Value 3「判断の要らない手順は仕組みが進める」・Value 15「NDF の操作は、Skill の本文の手順だけでなく、`ndf` のコマンドと規約から同じように呼べる」（MVV バージョン 11）。PRD2

### 決定 6: 置き直しと向け直しの手当てを無くすため、SessionStart とラッパーは古いエントリポイントに触れない

- **質問**: SessionStart の `restore_entries`・`follow` と、ラッパーの大きな版上げの停止の向け直し（`install.follow`・`install.points_at`）を残すか
- **選んだ案**: すべて外す。ラッパーの大きな版上げの停止は、`ndf relay run` で打ち直す案内（今の `MAJOR_CHANGED_LINE`）だけを出す。古いエントリポイントからの移行は、`/ndf:install-wrapper` の手順・版上げの PR の本文・`ndf self status`（残りを `leftover` で出す）で案内する。起動し直しで元の起動の引数・名前・役割・計画を保つことは #5250 で補う（[issue-5250-design.md](./issue-5250-design.md)）
- 採らなかった案: 移行の間だけ `follow` を残す（後方互換は求めない。残すと共有の `relay.root` の取り合いが続く）
- 採らなかった案: SessionStart が古いエントリポイントを自動で消す（`~/.local/bin/ndf` を消すと、入れ直す前に端末の `ndf` が無くなる。シェルの設定を黙って消すのは、共通原則 C6「利用者のローカル環境（シェル・エディタの設定、`~/.claude/` の外）を黙って書き換える」に当たる）
- 採らなかった案: SessionStart が古いエントリポイントの残りを見つけて利用者へ知らせる（SessionStart の hook には利用者へ文を出す経路が無く、そのための出力の仕組みを新しく作ることになる）
- **代償**: 片付けていない利用者の端末の `ndf` は、最後に向けた古いバージョンを呼び続ける。移行を知る手がかりは案内と `ndf self status` だけになる。同じアカウントグループのあるコンテナで片付けると、共有の `relay.py` が消え、入れ直していないほかのコンテナの端末の `ndf`・`ndf-relay` は止まる（「古いエントリポイントの片付け」）。SessionStart はそれを自動では戻さない。止まったコンテナでは導入の 1 行を打てば戻る
- 根拠: Value 3「同じ手当てが繰り返されたら、まずその手順そのものを無くす」・Value 4「旧い設定の形を残す互換の仕組みを持たず、移行のコマンドできれいな最終形へ移す」（MVV バージョン 11）

### 決定 7: 古い名前の参照が戻らないよう、名前を 1 つの表に置き、検査はその表だけを除いて探す

- **質問**: 受け入れ条件 6 の検査の「除く箇所」をどう持つか
- **選んだ案**: 古いエントリポイントの名前・マーカー・置き場を `contracts/domains/entry-legacy.json` に置き、片付けのコードはこの表から名前を読む（コードに文字列リテラルで書かない）。`ndf check` の規則 `legacy-entry` は、受け入れ条件 6 の正規表現と範囲を探し、表の `allowed_paths`（この表自身と、表を読むテスト）だけを除く
  - 正規表現と範囲の正本は、要求仕様書の受け入れ条件 6 である。この設計では写さない。実装では、受け入れ条件 6 の正規表現を同じ表の `check.patterns` に、範囲のディレクトリとファイルを `check.paths` に格納する。規則 `legacy-entry` は、`check.patterns` を `check.paths` の範囲に当て、`check.allowed_paths` に挙げたファイルを検査から除く（コードに正規表現やパスを書かない）。表のキーと読み方は詳細設計の「古い名前の検査」にある
- 採らなかった案: 片付けのコードのファイルを除く一覧に入れる（除くファイルが増え、そのファイルへ新しい参照を足しても検査が見逃す）
- 採らなかった案: CI の `git grep` を 1 行のシェルで書く（除く一覧がワークフローの中に埋まり、表と食い違う）
- **代償**: 片付けのコードは名前を表から引くため、読むときに表を開く必要がある。CI では、`README.md` か `.claude/skills` だけを変えた Pull Request で、これまで 0 回だった `ndf check` の起動が 1 回（`--only legacy-entry`）に増える。ほかの規則の入力にも当たる Pull Request では、今どおり全規則の 1 回の起動にまとまり、増えない（詳細設計の「古い名前の検査」）
- 根拠: Value 11「同じ規則・定数・処理は 1 か所にまとまり、ほかはそこを参照する」・Value 3「判断の要らない手順（待ち・集計・検査・記録・整形・起動の組み立て）は仕組みが進める」（MVV バージョン 11）

### 決定 8: 片付けで利用者のファイルを壊さないよう、マーカーがあり、中身が配った形と同じ古いファイルだけを消す

- **質問**: 片付けが消す範囲をどう決めるか
- **選んだ案**: 「古いエントリポイントの片付け」の表の対象のうち、次の 2 つの条件をどちらも満たすファイルだけを消す。1 つ目は、NDF のマーカーの行があることである。2 つ目は、中身が NDF の配った形と同じであることである（「配った形と同じかの判定」）。マーカーだけでは消さない。マーカーを残したまま利用者が編集したファイルを消さないためである。`relay.root`・`relay.version` はマーカーを持たず、NDF が書いたままだと確かめる手段が無いので自動では消さず、`kept` と理由（手で消す案内を含む）を一覧に出す（理由は詳細設計の `sweep`）。設定ディレクトリは `~/.claude`・`CLAUDE_CONFIG_DIR`・`NDF_SHARED_CONFIG_DIR`・登録済みの各アカウントのディレクトリを見る。10.x のラッパーが動いている間は 10.x の対象を残し、残したシェルの設定が呼ぶ `relay.py` などもまとめて残す
- 採らなかった案: 隣の `relay.py` が無ければ `relay.root`・`relay.version` を消す（利用者が同じ名前で置いたファイルと区別できない）
- 採らなかった案: 隣のマーカーのある `relay.py` と、`relay.root` の指すプラグインのバージョンが `relay.version` と合う組で確かめて消す（組が合っても、利用者が同じバージョンの別のチェックアウトへ向け直したものと区別できない。旧い NDF は導入した先を別の所に記録していない）
- 採らなかった案: 隣にマーカーのある `relay.py` があり、`relay.root`・`relay.version` の中身が絶対パス・バージョンの形をしていれば消す（形が合うだけでは、利用者が別のパスやバージョンへ書き換えたものと区別できない。11.2 までの NDF は書いた中身の記録を残していないので、ほかに照らす証拠も無い）
- 採らなかった案: 消す前に、対象のパスを示して利用者に確認を求める（端末でない Claude Code の中では答えられない。読む者のいない 1 行のファイル 2 つのために対話の確認を足すより、残して案内するほうが単純である）
- 採らなかった案: 10.x の中継の中身（`relay-<バージョン>-<識別>/`・`relay.current`）も消す（マーカーを持たず、10.x のラッパーが動いている間に読む中身である。要求の対象範囲の外で、棚卸しで扱う）
- 採らなかった案: マーカーの無い 10.x の `relay.py` も名前で消す（利用者が置いた同じ名前のファイルを消しうる。要求仕様の境界「マーカーの無いファイルを消さない」）
- **代償**: マーカーの無い 10.x の `relay.py` と、すべての `relay.root`・`relay.version` は残り、`kept` として一覧に出る。`relay.root`・`relay.version` は利用者が手で消すまで、`install`・`uninstall` の結果と `ndf self status` に毎回出る
- 根拠: Value 6「自動で片付けるのは NDF が自分で作ったものだけである」・Value 3「同じ操作を打ち直しても、結果は 1 回打ったときと変わらない」（MVV バージョン 11）

### 決定 9: シェルの設定を黙って書き換えないよう、変える前にパスと置く中身を出し、打ったコマンドを同意とする

- **質問**: `ndf self install` が `ndf.sh`（PATH と `claude` 関数）を置き、devbase でない環境で rc のファイルに 1 行を足すこと、`install`・`uninstall` が 10.x の `ndf-relay.sh` と `shellrc` と前の `ndf.sh` を消し、`uninstall` が rc の 1 行を除くことは、利用者のシェルの設定を変える（共通原則 C6）。利用者の同意をどう取るか
- **選んだ案**: 変える前に、`install` と `uninstall` のどちらでも、変えるシェルの設定のパス・行う操作（置く・足す・消す・除く）・置くファイルの中身の全文（rc は足すか除く 1 行）を標準エラーへ出してから変える。消すのは NDF が配った形と同じファイルだけで、利用者が書き足したファイルは残してパスと違う行の数を出す。どちらの場合も、利用者が書いた行は出さない。表示する操作は、実際に変えるときと同じ判定で決める。`--dry-run` で、変えずに同じ表示だけを見られる。利用者が打った導入・撤去のコマンド（Claude Code の中では `/ndf:install-wrapper` を頼むこと）を同意とし、対話の確認は求めない。`/ndf:install-wrapper` の手順は、打つ前に次の 3 点を利用者へ示す。(1) `ndf.sh` を置く場所と、devbase でなければ rc の 1 行を足すこと、10.x の `ndf-relay.sh` があれば消すこと。(2) `--dry-run` で先に見られることと、`--no-claude-function` で `claude` 関数を置かずに入れられること。(3) 戻せる範囲（下の「代償」）
- 採らなかった案: `install` の中で対話の確認を挟む（端末でない Claude Code の中では答えられず、`--yes` のような引数を足すと結局いつも付けて打つことになる。導入のコマンドを打つ以上の情報を確認で得られない）
- 採らなかった案: 変えた後にだけパスを出す（変える前に分からないので、C6 の「黙って書き換える」に当たる）
- 採らなかった案: マーカーがあれば中身によらず消し、消す前の中身の全文を出す（利用者が `ndf-relay.sh` や前の `ndf.sh` に書き足した行も消え、`uninstall` でも戻らない。全文は Claude Code の中から打つとツールの出力として会話の履歴に残り、書き足した API キーなどの秘密も残る）
- 採らなかった案: 利用者が書き足したファイルを退避してから消す（退避先に秘密を含む写しが増え、置き場・持ち主・消す時点を別に決めることになる。残して手で直してもらうほうが、利用者のファイルを NDF が持たずに済む）
- **代償**: 対話の確認が無いので、表示を読まずに打てば、そのまま変わる。変わったものは結果の `items` に残る。戻せるものと戻せないものは次のとおりである
  - 置いた `ndf.sh`（PATH と `claude` 関数）・足した rc の 1 行・入れた `ndf` は、`ndf self uninstall` で消せる
  - 消した 10.x の `ndf-relay.sh`・`shellrc` と、古いエントリポイント（`relay.py` など）は、`ndf self uninstall` では戻らない。戻すには 10.x か 11.2 までの NDF を入れ直す。この範囲は `/ndf:install-wrapper` の手順の初めにも示す
- 根拠: Value 1「承認をどこまで AI に任せるかは利用者が決められ、任せても「必ず人の承認が要る操作」は人の手に残る」・Value 3「判断の要らない手順（待ち・集計・検査・記録・整形・起動の組み立て）は仕組みが進める」（MVV バージョン 11）

### 決定 10: 利用者や別のパッケージのファイルを消さないよう、上書きと削除を NDF が置いたと確かめたものに限る

- **質問**: `uv tool install --force` は置き場の同じ名前の実行ファイルを上書きし、`uv tool uninstall` は導入記録にあるパスを今の持ち主を確かめずに消し、`uv python uninstall --all` は置き場の Python をすべて消す（共通原則 C4 の戻せない操作）。どこまでを NDF が上書き・削除してよいか
- **選んだ案**: `--force` は、置き場の `ndf` と、前の導入の記録にある実行ファイルのすべてが、無いか、uv の tool の `ndf-cli` が置いたものか、NDF のマーカーがあり、中身が配った形と同じ 11.x のスクリプトのときだけ付ける。それ以外か前の導入の記録が読めないなら止まり、そのパスを出す。Python は、`.ndf/python` の直下に NDF が作る専用のディレクトリだけに入れ、そのディレクトリを名前と実体の番号（デバイスと inode）の組で `.ndf/python.json` に記録する。uv にはそのディレクトリだけを Python の置き場として渡す。作ったディレクトリは uv を起動する前に `pending` に書き、uv が成功しても失敗してもその直後に同じプロセスが `installed` へ移す。強制終了で締めが残ったときは、次の `install` と `uninstall` が持ち主を確かめた後に同じく移す。どちらも、そのディレクトリを作ったのが NDF で、名前が NDF の記録にしか現れないためである。ほかの uv の処理が `.ndf/python` の直下に置いた Python は、NDF の uv が見つけて使うことも、記録に入ることも無い。`uninstall` は、ツールの環境が uv の導入記録を持ち、その `install-path` がすべて NDF のものと確かめられたときだけ `uv tool uninstall` を打つ。`uninstall` は、ツールの環境が無いとき（uv の撤去が成功したときと、環境が初めから無いとき）だけ、記録と実体の番号が一致するディレクトリを NDF が消し、`uv python uninstall` は使わない。環境が初めから無いときも消すのは、撤去が Python の削除の前に中断した後の打ち直しと、環境を作れずに失敗した導入の後に、Python が残り続けないためである。`.ndf` は持ち主の印 `owner.json` を持ち、印の無い `.ndf` には触れない。錠のファイルは `.ndf` の外に置き、持ち主を確かめる前に `.ndf` へ書かない
- 採らなかった案: いつも `--force` で入れる（利用者が置いた `ndf` を黙って上書きする）
- 採らなかった案: `--force` を付けない（今の版の `ndf-cli` と NDF の 11.x のスクリプトも上書きできず、入れ直しと移行ができない）
- 採らなかった案: `uv python uninstall --all --install-dir` で置き場を丸ごと消す（その置き場に利用者が入れた Python も消える）
- 採らなかった案: 記録にある名前を `uv python uninstall` に渡す（名前が同じでも、利用者が入れ直した別の実体を消す。uv は実行ファイルの置き場のリンクなど、NDF が確かめていないパスも消す）
- 採らなかった案: 入れた後の一覧だけと比べる（記録を書く前に止まると、次の導入はその Python を前からあったものと扱い、NDF が入れたのに記録に入らない）
- 採らなかった案: 入れる前の一覧を残したまま、次の導入へ引き継ぐ（uv が失敗した後に利用者が入れた Python を、次の導入が増えたものとして記録し、撤去で消す）
- 採らなかった案: 専用のディレクトリを作らず、入れる前と後の `.ndf/python` の一覧の差分を記録する方式で、強制終了で残った差分も次の導入で `installed` に入れる（強制終了から打ち直しまでの間は錠が解けていて、その間に利用者が入れた Python を NDF のものとして撤去で消す）
- 採らなかった案: `.ndf/python` を直に uv へ渡し、入れる前と後の差分のうち、入れたツールの環境が使う Python を `installed` に入れる（差分を取った後にほかの uv の処理が同じ置き場へ入れた Python を、NDF の uv が見つけて使い回すと、NDF が入れたものとして撤去で消す）
- 採らなかった案: 導入記録を見ずに `uv tool uninstall` を打つ（利用者が `ndf` の位置へ置いたファイルを uv が消す）
- 採らなかった案: 入れ直しでは今の置き場の `ndf` だけを確かめる（`uv tool install --force` は前の導入の記録にある実行ファイルも消すので、利用者が置き場を変えた後に前の場所へ置き直したファイルが消える）
- 採らなかった案: uv の撤去を打って成功したときだけ Python を消す（撤去が uv の撤去の後、Python の削除の前に中断すると、打ち直しではツールの環境が無いので uv の撤去を打たず、Python が残り続ける。`uv tool install` が Python を取得した後に失敗した導入の Python も、撤去で消えない）
- 採らなかった案: uv の撤去を打たなかったときも記録した Python を消す（残ったツールの環境がその Python を使っているので、環境が動かなくなる）
- 採らなかった案: 入れる前と後の差分をすべて `installed` に入れる（NDF の錠を取らない uv の処理が同じ置き場へ並行して入れた Python を、後の撤去で消す）
- 採らなかった案: 導入記録の `install-path` が NDF のものでないとき、NDF がツールの環境のディレクトリを自分で消す（uv の導入記録と実体が食い違い、uv の次の操作が壊れる）
- 採らなかった案: 共有の置き場の Python は消さずに残す（`uninstall` は共有のツールの環境と実行ファイルも消すので、Python だけ残してもほかのコンテナの `ndf` は動かない。使われない Python が残り続ける）
- **代償**: 利用者が自分で同じ名前の `ndf` を置いていると、導入は止まる。利用者がそれを動かすか消してから打ち直す。Python の記録が壊れているか、NDF が入れた後に誰かが同じ名前で入れ直していると、`uninstall` はその Python を消さずに残す（`kept` で出る）。専用のディレクトリを作った直後、`pending` に書く前にプロセスが強制終了されると、そのディレクトリは記録に入らず撤去で残る（`kept` で出るので、利用者が見て消せる）。利用者が `ndf` の位置のファイルを置き換えていると、`uninstall` は uv の撤去を打たずに止まり、ツールの環境が残る。devbase の置き場はアカウントグループで共有するので、`uninstall` はほかのコンテナの `ndf` も止める（`warnings` で知らせる）
- 根拠: Value 6「自動で片付けるのは NDF が自分で作ったものだけである」・Value 3「同じ操作を打ち直しても、結果は 1 回打ったときと変わらない」（MVV バージョン 11）

### 決定 11: 利用者が打つ `claude` にラッパーを挟み続けるため、`ndf.sh` に `claude` 関数を置く

- **質問**: 10.x の `ndf-relay.sh` の `claude` 関数を片付けで消した後、利用者が端末で打つ `claude` をどう中継へ渡すか。development-workflow の手順（`relay.md` など）は「利用者が `claude` と打つとラッパーが挟まる」ことを前提にしている
- **選んだ案**: `ndf self install` が置く `ndf.sh` に、`claude` を `ndf relay run -- "$@"` へ渡す関数を置く。中継の中・Claude Code のセッションの Bash・`ndf` が無いときは `command claude` で本物を呼び、関数は自分自身を呼ばない（「`ndf self install`」の `ndf.sh` の表）。devbase でない環境（macOS・普通の Linux）でも、`<XDG_CONFIG_HOME か ~/.config>/ndf/ndf.sh` に置き、rc のファイルに読む 1 行を足して同じ関数を使えるようにする。関数を望まない利用者は `--no-claude-function` で置かずに入れ、`ndf self uninstall` で関数ごと消せる
- 採らなかった案: 関数を置かず、`ndf relay run` を打つよう案内する（手順書の前提と食い違い、利用者が `claude` と打つたびにラッパーの外で起動する。中継の切り替え・承認の取り次ぎが効かない）
- 採らなかった案: `alias claude='ndf relay run'`（別名は非対話のシェルで効かず、ラッパーが無い・`ndf` が無いときに本物へ戻す分岐を書けない）
- 採らなかった案: PATH の先頭に `claude` という名前の実行ファイルを置く（本物の `claude` を PATH から探す `ndf relay run` 自身がそれを見つけて入れ子になり、Claude Code のセッションの Bash の `claude -p` にも中継が挟まる）
- 採らなかった案: devbase でない環境では rc を書かず、読む 1 行を出して利用者に足してもらう（ワークフロー上の操作を利用者に求めることになる。bash と zsh 以外のシェルでは、`ndf.sh` の文法を読めないので、`ndf.sh` を置かず、PATH の足し方と絶対パスでの打ち方を案内する）
- 採らなかった案: `claude` 関数を `ndf.sh` とは別のファイルに置く（置き場・マーカー・撤去の処理が 2 組になる。PATH と関数は同じ導入で入れ、同じ撤去で消すので 1 つのファイルにまとめる）
- **代償**: 利用者のシェルに `claude` の名前の関数が増える。利用者が自分で `claude` の別名を定義していれば、別名が先に効き、関数は使われない（シェルの起動は誤りを出さない）。devbase でない環境では、利用者の rc のファイルに 1 行が足される（C6。決定 9 のとおり、変える前に出し、`--dry-run` で見られる）。zsh での振る舞いは手元で確かめていない（「未確認のまま残ること」）
- 根拠: Value 1「ワークフロー上の課題（再起動・告知・確認）で、利用者に操作を求めない」・Value 4「設定か引数を渡せば同じ工程が使える」（MVV バージョン 11）

## 影響と危険

- **働く範囲**: NDF を使うすべての利用者の環境（端末の `ndf` とラッパーの起動）。利用先のリポジトリの工程は変わらない
- **プロジェクトごとに違うもの**: 無い。環境ごとの違い（devbase か）は環境変数 `DEVBASE_SHELLRC_DIR` の有無で受ける
- **当たるモード**: すべてのモード（工程ではなくコマンドの入れ方の変更）
- **公開インタフェース**: `ndf-relay` と `ndf relay install`・`uninstall`・`status` が無くなり、`ndf self` と `ndf --version` と、`ndf.sh` の `claude` 関数が増える。端末の `ndf` は Claude Code の外で uv の tool になる
- **同時に動く変更**: 並行して進む別の課題 #5138（macOS で中継を動かす。PR #5216 など）が `relay/cli.py`・`accounts.py`・`account_*.py`・`contracts/domains/env.json`・`tests/domains/relay/test_relay_cli.py` を触る。この設計とは 2 つのファイルで重なる。この設計は、`relay/cli.py` から `install`・`uninstall`・`status` を消す（同じ設計 PR の #5215 も同じファイルの `_run` を変えるので、実装の順は下の「#5215 との関係」で決めた）。また `env.json` では `XDG_BIN_HOME`・`CLAUDE_CONFIG_DIR` の意味を書き換え、`DEVBASE_SHELLRC_DIR`・`NDF_LAUNCHER_DIGEST`・`NDF_UV_BIN`・`CODEX_HOME` を足す。後から入る側がマージで衝突を解く
- **壊れうる箇所**: この設計では、片付けが消すのは、NDF のマーカーのあるファイルと、中身が NDF の配った形と同じシェルの設定のファイル（10.x の `ndf-relay.sh`・`shellrc` と前の `ndf.sh`）だけである。10.x の `claude` 関数（`ndf-relay.sh`）を消しても、同じ `ndf self install` が置く `ndf.sh` の `claude` 関数が代わりに働く。`--no-claude-function` で入れた利用者は、`ndf relay run` で起動する
- **#5215 との関係**: 同じ設計 PR に載る #5215（アカウントの一覧と起動の選択を、打った時点の使用率で行う）は `relay/accounts.py`・`account_registry.py`・`account_decide.py`・`cli_account.py`・`wrapper_launch.py`・`launch_inputs.py` を触る。この課題の案内の書き換え（実装計画の単位「案内と検査」）も `account_registry.py`・`cli_account.py`・`wrapper_launch.py` の案内の文を書き換えるので、3 つのファイルが重なる。案内の書き換えは、#5215 の単位「一覧」と「起動の選択」の後に流す（実装計画と `issue-5214-plan.units.json` に依存として書いた）。また、#5215 は取得の記録の項目を足すために `contracts/domains/ndf-files.json` を書き換えるので、この課題の単位「古い経路の撤去」（同じファイルの `relay-copy-*` の行を消す）は #5215 の単位「使用率の取得」の後に流す。「古い経路の撤去」は `relay/cli.py` から `install`・`uninstall`・`status` を外し、#5215 の単位「起動の選択」は同じファイルの `_run` を変えるので、「古い経路の撤去」は「起動の選択」の後にも流す。「起動の選択」は「使用率の取得」の直後に流れ、「古い経路の撤去」は「自分の導入」も待つので、この順にしても待ちはほとんど増えない

### 代表のリポジトリでの振る舞い

| 代表のリポジトリ | 設定の要点 | 直した後に起きること | この種類で扱えなくなること |
| --- | --- | --- | --- |
| Web サービス | 設定に依らない（端末の `ndf` の入れ方） | 端末で `ndf` を打つ利用者は、`/ndf:install-wrapper` の手順（`ndf self install`）で入れ直す。工程は変わらない | 無し |
| モバイルアプリ | 同上 | 同上 | 無し |
| 業務文書だけ | 同上 | 同上 | 無し |

### ai-plugins だけの事情

- 無し（devbase の環境変数は環境の値で、リポジトリの設定に置かない）

## 用語

| 用語 | 意味 | 用語集への反映 |
| --- | --- | --- |
| ランチャー | `uv tool install` で入れる `ndf` のコマンド（パッケージ `ndf-cli`）。起動のたびに導入済みのプラグインを探し、その `bin/ndf` を呼ぶだけで、何も書かない | 意味の変更 |
| シェルの設定のディレクトリ | 対話シェルが起動のたびに直下の `*.sh` を読み、作り直しても残るディレクトリ。環境変数 `DEVBASE_SHELLRC_DIR` が指す。NDF はその下へランチャーを入れ、`ndf.sh` を置く | 追加 |
| `ndf.sh` | `ndf self install` が置くシェルの設定のファイル。PATH を足す 4 行と `claude` 関数を持つ。devbase ではシェルの設定のディレクトリに、それ以外では `<XDG_CONFIG_HOME か ~/.config>/ndf/` に置き、rc のファイルの 1 行で読ませる | 追加 |
| `claude` 関数 | 利用者が端末で打つ `claude` を `ndf relay run` へ渡すシェルの関数。中継の中と Claude Code のセッションの中では本物の `claude` を呼ぶ | 追加 |
| 古いエントリポイント | NDF 11.2 までの `relay.py`・`relay.root`・`relay.version`・`ndf-relay` と、それを呼ぶ 10.x の `claude` 関数のシェルの設定。`ndf self install`・`uninstall` が片付ける | 追加 |

## テスト設計

pytest は、子のプロセスを起動して確かめない。uv の起動は `run_uv` を、ランチャーの exec は `os.execve` を差し替え、渡した引数・環境変数・置いたファイルを確かめる。実際の `uv tool install` とシェルの読み込みは、リリース後テストの実機の確かめ（人が見る）で行う。

| 受け入れ条件 | どの振る舞いで縛るか | どう壊したら落ちるべきか |
| --- | --- | --- |
| 1 | pytest: `ndf self install` が、差し替えた `run_uv` に `tool install --force <root>/cli` と置き場の環境変数を渡し、`summary` に置き場の `ndf` のパスを出す。`cli/pyproject.toml` の `[project.scripts]` が `ndf = "ndf_cli:main"` を持つ。置き場の `ndf` が利用者のファイルだと `run_uv` を呼ばずに `precondition` で止まり、`ndf-cli` の symlink か NDF のマーカーのあるスクリプトなら `--force` で進む。前の導入の記録の `install-path` が今の置き場の外にあり、そこに利用者のファイルがあると、`run_uv` を呼ばずに `precondition` で止まり、変える前の表示にそのパスが出る。ツールの環境があって前の導入の記録が無いときも止まる。`--dry-run` は変える前の表示（`ndf.sh` の中身を含む）だけを出し、`run_uv` を呼ばずファイルを変えない。入れ元のプラグインのディレクトリが `candidates` に入らない（`enabledPlugins` で無効・別のプロジェクトの導入）と、`run_uv` を呼ばずに `precondition` で止まる。リリース後テスト: 手順書の 1 行を実際に打ち、`command -v ndf` か出したパスで `ndf` が打てる | `run_uv` へ渡す引数・環境変数を変える・実行ファイルの定義を消す・持ち主を確かめずに `--force` を付ける・`--dry-run` で変えると落ちる |
| 2 | pytest: 差し替えた `os.execve` に、ランチャーが受け取った引数（`--version`・`relay account list`・`progress --help`）がそのまま渡る。本体の `_run` が `--version` で `plugin.json` の `version` を出して 0 を返す。リリース後テスト: 入れた `ndf` をリポジトリの外で 3 つ打つ | ランチャーが引数を落とす・`--version` が別の値を出すと落ちる |
| 3 | pytest: 導入の記録の `installPath` を新しいバージョンへ書き換えると、`pick` が新しいルートを返す。`NDF_LAUNCHER_DIGEST` が `cli/src/ndf_cli/` のランチャーのパッケージのダイジェストと違うと（兄弟のモジュールだけを変えたときも）`launcher_hint` が入れ直しの 1 行を返す。`_run` は 1 行を出した後、`os.environ` に `NDF_LAUNCHER_DIGEST` を残さない（子の環境へ引き継がない）。Codex の `config.toml` で `enabled = false` のマーケットプレイスと、Claude Code の `enabledPlugins` で `false` の導入・今の作業場所の外のプロジェクトのスコープの導入は、版が大きくても `candidates` に入らない。ユーザーのスコープの導入も、今のプロジェクトの `.claude/settings.json`・`settings.local.json` か管理の設定（読む先を差し替える）が `false` にすれば入らず、管理の設定が `true` ならプロジェクトの `false` より先に効く。信頼済みのプロジェクトの `.codex/config.toml` の `enabled = false` はユーザーの `true` より先に効き、信頼していないプロジェクトの `.codex/config.toml` は読まない。どの設定にも `enabledPlugins` の項目が無い導入は入らない（模擬の導入には、ユーザーの設定に明示の `true` を置く）。管理の設定の追加のディレクトリの `false` は、ユーザーの `true` より先に効く。信頼済みのプロジェクトのサブディレクトリの `.codex/config.toml` の `false` は、ルートの `.codex/config.toml` とユーザーの `true` より先に効き、`project_root_markers` を替えるとルートの決め方が変わる。端末から初めて入れる 1 行（ランチャーのモジュールを直に打つ）は、指したディレクトリでなく、`pick` が選んだ導入の `bin/ndf` を差し替えた `os.execve` に渡す | 探し方が古い候補か無効な候補を選ぶ・項目の無い導入を有効と扱う・作業ディレクトリに近い設定を見ない・中身の比べを外す・値を子へ引き継ぐと落ちる |
| 4 | リリース後テストで、devbase のコンテナを作り直し、claude を起動せずに新しい端末で `ndf --version` を打つ（人が見る） | — |
| 5 | pytest: 一時の `HOME`・`CLAUDE_CONFIG_DIR` と差し替えた `run_uv` で `ndf self install` を打った後、設定ディレクトリの `ndf/` に `relay.py`・`relay.root`・`relay.version` が無く、置き場に `ndf-relay` が無い（前の NDF のファイルを置かずに始めるので、新しく作っていないことを見る）。前の NDF のファイルがある場合の消す・残すの扱いは 7 で見る | 導入が古いファイルを置くと落ちる |
| 6 | `ndf check` の規則 `legacy-entry` が 0 件で通る。対象の範囲に古い名前を 1 つ足すと落ちる | 表の除く箇所の外に古い名前を書くと落ちる |
| 7 | pytest: 古いエントリポイント（11.x のマーカーあり・10.x のマーカーあり・マーカー無し・`relay.root`・`relay.version`）を置いて片付けると、マーカーがあって配った形と同じものだけが消え、`relay.root`・`relay.version` は手で消してよい条件の案内（隣の `relay.py` を残したときは、それが使うので削除しない旨）とともに残り、消したパスと残したパスが `items` に出る。残した上流のファイル（`ndf-relay.sh`・`shellrc`）が読む・呼ぶファイルは残る。リリース後テスト: 片付けの後の新しいシェルの起動がエラーを出さない | マーカーを見ずに消す・上流を残して下流を消す・一覧に出さないと落ちる |
| 8 | pytest: 共有の設定ディレクトリと 2 つのプラグインルート（A・B）を一時ディレクトリで作る。共有の導入の記録に A・B の 2 つの行（`ndf@a`・`ndf@b`）を書く。B のルートを A から見えない状態にすると、A の `pick` は B の候補を「`bin/ndf` が実行できない」として外し、A のルートを選び、差し替えた `os.execve` に A の `bin/ndf` を渡す。B の `pick` は B のルートを選ぶ。devbase の置き場では、A・B のどちらから入れても `run_uv` へ渡す Python の置き場（`UV_PYTHON_INSTALL_DIR`）と `--managed-python` が同じである | ランチャーが共有の場所に向き先を書く・読む・置き場の Python がコンテナで変わると落ちる |
| 9 | 受け入れ条件 8 のテストで、導入の前後の設定ディレクトリの差分にプラグインルートと tool の置き場のパスが現れない | 導入が設定ディレクトリへ書くと落ちる |
| 10 | pytest: `DEVBASE_SHELLRC_DIR` があると、変える前の表示に `ndf.sh` のパスと中身を出してから置き、`items` にそのパスを出し、`uninstall` で消える。無い環境では、`SHELL` が bash か zsh なら `<XDG_CONFIG_HOME>/ndf/ndf.sh` を置いて rc に 1 行を足し（2 回打っても 1 行）、シンボリックリンクの rc はリンクを残して実体に足し、`uninstall` で `ndf.sh` と 1 行だけが消える。bash では `~/.bashrc` とログインシェルの起動ファイルの両方に 1 行を足し、`SHELL` を zsh に変えてから `uninstall` しても、記録にある bash の起動ファイルから 1 行が消える。ほかのシェル（fish）では `ndf.sh` も rc も書かず、`warnings` に PATH の足し方と絶対パスを出す（`.` で読ませる 1 行を出さない）。rc を `0600` にしておくと、1 行を除いた後も `0600` のままである。`--no-claude-function` で実行ファイルの置き場が PATH にあり、`NDF_SELF_PATH` がその置き場を指していなければ新しく書かず、前の導入の NDF の `ndf.sh` と rc の 1 行があれば消し、変える前の表示にも出す。`NDF_SELF_PATH` がその置き場を指していれば（前の `ndf.sh` が足した PATH）、`ndf.sh` と rc の 1 行を消さずに関数の無い形で残す。devbase では関数を置かない指定でも `ndf.sh` を置く。`install`・`uninstall` は、配った形と同じ `ndf-relay.sh`・`shellrc`・前の `ndf.sh` だけを消し、利用者が 1 行書き足したものは残して `kept` と違う行の数を出す。変える前の表示・`items`・`warnings` のどこにも、書き足した行の文字列（試験では秘密を模した文字列）が出ない。`install` は uv へ渡す Python の置き場を、`.ndf/python` の直下に NDF が作る専用のディレクトリにし、そのディレクトリだけを `python.json` の `installed` に記録する。導入の最中に専用のディレクトリの外へ置かれた Python は記録しない。`uninstall` は、ツールの環境が無いとき（uv の撤去が成功したとき・環境が初めから無いとき）だけ、実体の番号が記録と一致する Python のディレクトリを消し、環境があるのに uv の撤去を打たなかったときは Python を消さずに `kept` を出し、`run_uv` に `python uninstall` を渡さない。同じ名前で実体の違うディレクトリは残る。記録を締める前に止まった導入を打ち直すと、止まった導入が作った専用のディレクトリが `installed` に入り、`.ndf/python` の直下に前からあったディレクトリと、専用のディレクトリの外に現れたディレクトリは記録に入らず、撤去で `kept` になる。`uninstall` は、`uv-receipt.toml` の `install-path` が利用者のスクリプトに置き換わっていると `run_uv` に `tool uninstall` を渡さず `kept` を出し、導入記録が読めないときも同じ。持ち主の印の無い `.ndf` には触れず、錠のファイルも `.ndf` の外にだけ作る。`--dry-run` の表示は、マーカーの無い `ndf.sh`・残すファイルが読む先・10.x のラッパーが動いているときの 10.x の対象を `kept` で出す。`$`・`` ` ``・`"`・空白を含むディレクトリ名で、`rc_body` がそのパスを `shlex.quote` の 1 つのリテラルとして書く | `--no-claude-function` なのに書く・中身を出さない・パスを引用せずに書く・rc に 2 行足す・リンクを置き換える・中断の差分を消す・置き換えたファイルを uv に消させると落ちる |
| 11 | ドキュメントレビューと、リリース後テストで `/ndf:install-wrapper` の手順をそのまま打つ | — |
| 12 | pytest: `rc_body` が既定で `function claude` のブロックを持ち、`--no-claude-function` で持たない。`claude` 関数の分岐（中継の外・`NDF_RELAY_DIR`・`CLAUDECODE`・`ndf` が無い）は、pytest から対話シェルを起動しないので、リリース後テストで、新しいシェルで `claude` を打つとラッパーの 1 行が出ること、`claude --help` が Claude Code の使い方を出す（NDF の中継の使い方を出さない）こと、`command claude --version` が本物を呼ぶこと、`ndf self uninstall` の後の新しいシェルで `type claude` が関数を返さないことを見る（人が見る）。pytest で、`rc_body` の関数が `ndf relay run -- "$@"` の形で引数を渡し、`relay.cli` の引数の分け方が `run -- --help` の `--help` を claude の引数に残すことを確かめる | 関数を書かない・`--no-claude-function` で書く・引数を `--` の前に置くと落ちる |
| 並行 | pytest: 錠を別のスレッドが持つ間に `install` を打つと、上限の後に `busy` で止まり何も変えない（錠と時計を差し替え、本物の時間を待たない） | 錠を取らずに進めると落ちる |
| 性能 | 手元で、今のエントリポイントとランチャーの両方を `ndf --help` で 10 回ずつ測り、中央値を PR の本文に残す。今の CLI は `--version` を持たないため、両方で同じ成功の経路（使い方の表示）を測る。ランチャーの側の値には、ランチャーと本体の読み取りとハッシュの計算（2 回ずつ）が含まれる。その 2 回の分だけの所要時間も測って残す | — |

## 詳細設計

新設する関数が 2 つ以上あるため、詳細設計は [issue-5214-design-detail.md](./issue-5214-design-detail.md) にある。

## 設計の結果

| 課題 | 扱い | 統合先 | 触るファイル |
| --- | --- | --- | --- |
| #5214 | 実装する | — | `plugins/ndf/cli/pyproject.toml`（新設）、`plugins/ndf/cli/src/ndf_cli/`（新設。`__init__.py`・`launch.py`・`claude.py`・`codex.py`・`codex_trust.py`・`sources.py`・`places.py`・`report.py`・`digest.py`）、`plugins/ndf/src/ndf/domains/entry/__init__.py`（新設）、`plugins/ndf/src/ndf/domains/entry/cli.py`（新設）、`plugins/ndf/src/ndf/domains/entry/legacy.py`（新設）、`plugins/ndf/src/ndf/domains/entry/place.py`（新設）、`plugins/ndf/contracts/domains/entry-legacy.json`（新設）、`plugins/ndf/contracts/limits/entry.self-lock.json`（新設）、`plugins/ndf/contracts/schemas/io/self.args.schema.json`（新設）、`plugins/ndf/contracts/schemas/io/self.result.schema.json`（新設）、`plugins/ndf/docs/contracts/commands.md`（`ndf check --write-spec` の生成物）、`plugins/ndf/src/ndf/checks/legacy_entry.py`（新設）、`plugins/ndf/src/ndf/checks/model.py`、`plugins/ndf/src/ndf/checks/rules.json`、`plugins/ndf/src/ndf/checks/run.py`、`plugins/ndf/src/ndf/cli.py`、`plugins/ndf/bin/ndf`、`plugins/ndf/src/ndf/domains/relay/install.py`（削除）、`plugins/ndf/src/ndf/domains/relay/cli.py`、`plugins/ndf/src/ndf/domains/relay/wrapper.py`、`plugins/ndf/src/ndf/domains/hooks/main.py`、`plugins/ndf/src/ndf/identity.py`、`plugins/ndf/contracts/domains/env.json`、`plugins/ndf/contracts/domains/ndf-files.json`、`plugins/ndf/contracts/domains/launchers.json`、`plugins/ndf/skills/install-wrapper/SKILL.md`、`plugins/ndf/skills/restart/SKILL.md`、`plugins/ndf/skills/development-workflow/references/relay.md`、`plugins/ndf/skills/development-workflow/references/relay-accounts.md`、`plugins/ndf/skills/development-workflow/references/parallel.md`、`plugins/ndf/skills/development-workflow/references/glossary.md`、`README.md`、`.claude/skills/resume-suspended-claude/SKILL.md`、`plugins/ndf/tests/domains/entry/test_launcher.py`（新設）、`plugins/ndf/tests/domains/entry/test_launcher_codex.py`（新設）、`plugins/ndf/tests/domains/entry/test_self_install.py`（新設）、`plugins/ndf/tests/domains/entry/test_legacy.py`（新設）、`plugins/ndf/tests/checks/test_legacy_entry.py`（新設）、`plugins/ndf/tests/domains/relay/test_install.py`（削除）、`plugins/ndf/tests/domains/relay/test_relay_cli.py`、`.github/workflows/script-structure.yml` |

`relay/` の残りのファイルにある案内の文の書き換えは、規則 `legacy-entry` が指す箇所を直す作業として、詳細設計の「案内の書き換え」に挙げる。対象のファイルは次の 13 個である。

`account_login.py`・`account_metered.py`・`account_registry.py`・`cli_account.py`・`keep_cache.py`・`launch_target.py`・`notice.py`・`registry.py`・`wrapper_auth.py`・`wrapper_fetch.py`・`wrapper_launch.py`・`wrapper_stop.py`・`__init__.py`

## 人へ残す判断

「当たるレッドライン」の列は、人の承認を省かない操作の記号である。C で始まる記号は共通原則（`plugins/ndf/contracts/data/ndf-common-principles.md` の「必ず人の承認が要る操作」）、P1 はこのプロジェクトの MVV（`.ndf/mvv.md`）の項目である。この表に出るのは次の 5 つである。

- C1: 秘密（トークン・キー・認証情報）に触れる
- C2: 認証・認可を変える
- C4: 戻せない操作（履歴の書き換え・強制 push・データの削除）
- C6: 利用者のローカル環境（シェル・エディタの設定、`~/.claude/` の外）を黙って書き換える
- P1: 配布物の取得元・版の規則を変える

| 判断 | 当たるレッドライン | なぜ当たるか |
| --- | --- | --- |
| `ndf self install` が `ndf.sh`（PATH と `claude` 関数）を置き（devbase ではシェルの設定のディレクトリ、それ以外では `~/.config/ndf/` に置いて、bash なら `~/.bashrc` とログインシェルの起動ファイル、zsh なら `.zshrc` に読む 1 行を足す。ほかのシェルには何も足さない）、`ndf self install`・`uninstall` が配った形と同じ 10.x の `ndf-relay.sh`・`shellrc` と前の `ndf.sh` を消し、`uninstall` が rc の 1 行を除くこと（`--no-claude-function` を付けて入れ直したときの扱いは表の下の箇条）。この設計では、どちらのコマンドも変える前にパス・操作・置く中身の全文を出し、利用者が書き足したファイルは消さず、利用者が打った導入・撤去のコマンドを同意とする（決定 9・決定 11）。あわせて、`ndf self status` は状態を見るだけだが、uv の `tool list` が uv 自身の動きとしてツールの置き場に `.lock` を作ることがある（中身の無い錠のファイルで、uv がほかの uv の処理と排他するのに使う。NDF の設定とシェルの設定は書き換えない）。`install`・`uninstall` も、uv を起動する直前の確かめ直しで同じ `.lock`（無ければツールの置き場も）を作る。uv が続けて作るものと同じである。この書き込みも同じ承認の範囲に含める。この同意の取り方でよいかを設計承認で決める | C6 | 利用者のローカル環境のシェルの設定を書き換え、利用者が打つ `claude` の行き先を変える。対話の確認は求めず、`--dry-run` で先に見られ、`--no-claude-function` で関数を置かずに入れられる。置いた `ndf.sh` と rc の 1 行は `ndf self uninstall` で消せるが、消した 10.x の `ndf-relay.sh`・`shellrc` と古いエントリポイントは `uninstall` では戻らない |
| `ndf self install` が置き場の `ndf` を `--force` で上書きすること（uv はこのとき前の導入の記録にある実行ファイルも消す）、`ndf self uninstall` が uv の撤去でツールの環境と実行ファイルを消すことと Python を消すこと、`install`・`uninstall` が NDF の配った形と同じシェルの設定のファイルを消すこと。この設計では、今の置き場の `ndf` と前の導入の記録にある実行ファイルがすべて NDF のものと確かめたときだけ上書きする（変える前の表示に、uv が消すパスと持ち主を出す）。ツールの環境が uv の導入記録を持ち、その `install-path` がすべて NDF のものと確かめたときだけ uv の撤去を打つ（表示に、消す環境と実行ファイルのパスを出す）。Python は、NDF の導入が `.ndf/python` の直下に作り、uv にだけ渡した専用のディレクトリのうち、作ったと記録し、実体の番号（ディレクトリのデバイス番号と inode 番号）が記録と同じものだけを、ツールの環境が無いとき（uv の撤去が成功したときと、前の撤去の中断や失敗した導入のために環境が初めから無いとき）だけ消す。`.ndf/python` の直下のほかのディレクトリ（NDF が作ったと記録していないもの）は、NDF の uv が参照していても消さない。利用者が編集したファイルは上書きも削除もしない。上書きと削除の前に、マーカーだけでなく中身を NDF の配った形と照合する対象は、シェルの設定のファイル（`ndf.sh`・10.x の `ndf-relay.sh`・`shellrc`）と、11.x の古いエントリポイント（`~/.local/bin` の `ndf`・`ndf-relay`、`relay.py`）である。この設計書の以前の版の案は 11.x のスクリプトと `relay.py` をマーカーだけで判定し、マーカーを残して編集したものも上書き・削除していた（決定 9・決定 10）。devbase では置き場をアカウントグループで共有するので、`uninstall` はほかのコンテナの `ndf` も止める。消す前の確かめと、それでも防げない場合は、NDF 自身が消す片付けと、uv が消す・上書きする場合とで分けて書く。<br><br>**NDF の片付け**: 判定のときにほかのハードリンクが無いことを確かめ、消す直前に、判定したファイルがまだ同じパスにあることを確かめて、違えば消さない。上流のランチャー（`ndf`・`ndf-relay`・`shellrc` など）を消した後は、下流の `relay.py` を消す直前に、ランチャーが置き直されていないかを確かめ直し、置き直されていれば `relay.py` を残す。ただし、確かめ直してから `relay.py` を消すまでのごく短い間に利用者がランチャーを保存し直すと、ランチャーは残るが、その呼び先の `relay.py` は消える。このときランチャーは起動できなくなり、`uninstall` でも戻らない（`ndf self install` を打ち直せば、新しい `ndf` は使える）。片付けで失われうるのは、削除の直前に確かめた後のごく短い間に同じパスへ保存した内容と、判定より前から開いていたファイルへ保存した内容である。<br><br>**uv の導入・撤去**: uv が上書き・削除する置き場の `ndf` と導入記録にある実行ファイルは、変える前の表示の前に持ち主を確かめる。uv を起動する直前には、uv 自身の置き場の錠を取ってから、ツールの環境が予告のときと同じ実体か、導入記録のパスの並びと各パスの持ち主が同じかをもう一度確かめ、変わっていれば uv を起動しない。錠のファイルが無ければ uv と同じく作ってから取るので、錠を取らずに確かめる場合は無い。錠を取れないときも起動しない（別の処理が置き場を使っていれば、その旨を出す。置き場か錠のファイルを作れない・開けなければ、そのパスと理由を出す）。ツールの環境が予告のときと同じ実体かを比べられるのは、錠を持って確かめ直す時点までである。uv で失われうるのは次の 3 つで、どれも錠を放した後から uv が実際に上書き・削除するまでの間に起きたものである。<br>・利用者が同じパスへ保存した内容<br>・NDF の外で同時に動いた uv が導入記録へ足したパスの実行ファイル<br>・NDF の外で同時に動いた uv が、同じパス（`<ツールの置き場>/ndf-cli`）のツールの環境を入れ直したもの。導入記録の `install-path` の並びが予告のときと同じでも、後から起動した撤去がその環境を消し、入れ直した環境は元に戻せない<br>この間は短いとは限らない。uv は導入記録を読む前に Python の準備をし、別の uv が置き場を使っていればその終わりを待つためである。判定より前から開いていたファイルへ保存した内容も失われうる。<br><br>どちらも、OS に「この内容のままなら消す」操作も、利用者のエディタと排他する仕組みも無いためで、どの方式でも防げない。この範囲でよいかを設計承認で決める | C4 | 置き場のファイルの上書き、ツールの環境・Python・シェルの設定のファイルの削除は戻せない |
| `ndf self install`・`uninstall`・`status` が、利用者の秘密を含みうる既存のファイルを読むこと。読むのは次の 3 種類で、それぞれ目的に必要な範囲だけを読む。`install`・`uninstall` は 3 種類すべてを読む。`status` は (1) と (3) だけを読み、(2) は有無を見るだけで開かない。`status` が (1) を読むのは `ndf.sh` の状態と rc の 1 行の有無を出すため、(3) を読むのは `uv tool list --show-paths` に `ndf-cli` があるときに置き場の `ndf` が uv の置いたリンクかを見分けるためである。ここまでは NDF 自身が読むものである。これとは別に、NDF が起動する uv（`install` の `uv tool install`、`uninstall` の `uv tool uninstall`、`status` の `uv tool list`）は、uv 自身の動きとして、ツールの置き場にあるほかのツールを含む導入記録を開く（[uv 0.13.12 の導入記録の読み取り](https://raw.githubusercontent.com/astral-sh/uv/0.13.12/crates/uv-tool/src/lib.rs#L137-L180)）。uv はこのときリンクをたどりうる。これは利用者が同じ uv のコマンドを打ったときと同じ読み取りで、NDF は uv の出力のうち `ndf-cli` の行だけを使い、ほかのツールの内容を結果や表示に出さない。(1) rc のファイル（`~/.bashrc`・ログインシェルの起動ファイル・`.zshrc`）と、`ndf.sh`・10.x の `ndf-relay.sh`・`shellrc`。目的は NDF の 1 行やマーカーを探すことと、配った形と同じかを比べることである。(2) 11.x の古いエントリポイント（`~/.local/bin` の `ndf`・`ndf-relay`、各設定ディレクトリの `relay.py`）。目的は、マーカーを探して配った形と同じかを比べることと、残した `ndf`・`ndf-relay` の本文から、それが呼ぶ `relay.py` を決める（その `relay.py` を消さずに残す）ことである。(1) の `shellrc` も、残すと決めたもの（利用者が編集したもの・ほかのリンクが指すので残すもの・片付けの途中で置き直されたもの）は、同じく呼ぶ `relay.py` を決めるために本文を読む。読んだ本文はパスの照合にだけ使い、結果や表示に出さない。(3) uv の導入記録（`<ツールの置き場>/ndf-cli/uv-receipt.toml`）。目的は、置き場の `ndf` が uv の置いたリンクかを確かめることである。(2) と (3) は、リンクをたどらずに開いた通常のファイルだけを読み、リンクと特殊なファイルは開かずに残す側へ回す。(3) は、確かめた置き場から `ndf-cli` のディレクトリと導入記録を 1 段ずつリンクをたどらずに開き、`ndf-cli` がリンクなら導入記録を読まない。`relay.root`・`relay.version` は読まない。この設計では、変える前の表示（標準エラー）・結果 JSON・`warnings` に出すのは、パス・操作・NDF が書く中身（`ndf.sh` の本文と rc の 1 行）・違う行の数だけで、利用者が書いた行は出さない。Claude Code の中から `/ndf:install-wrapper` で打ったときも、ツールの出力と会話の履歴に利用者の行は残らない。この範囲でよいかを設計承認で決める | C1 | 利用者が rc やシェルの設定に書いた API キーなどの秘密を読む経路ができる |
| ランチャーと本体の取得元。この設計では、導入済みで有効にされたプラグインのディレクトリ（ローカルのパス）だけから入れ、git の URL から入れない（決定 5）。ランチャーは、管理者の方針で許可を確かめられ、プラグインを有効にする項目（Claude Code は `enabledPlugins` の `ndf@<マーケットプレイス>`、Codex は `[plugins."ndf@<マーケットプレイス>"]` の `enabled`）が `true` と確かめられた取得元の、今の作業場所に当てはまる導入だけを候補にし、そのうち版の最も大きいものを起動する。読む設定は、Claude Code では管理の 3 つの源（サーバー管理設定のキャッシュ・MDM の方針・管理の設定のファイルと追加のディレクトリ）と、今の作業ディレクトリの `.claude/settings.local.json` と `.claude/settings.json`、ユーザーの設定である。Codex では MDM が強制した設定・`managed_config.toml`・管理要件・信頼されたディレクトリの `.codex/config.toml`・ユーザー・システムの設定である（「ランチャーの探し方」）。初めて入れるときは、手順書の Skill を読み込んだ有効なプラグインのディレクトリのランチャーだけを動かし（Claude Code と Codex は有効なプラグインの Skill だけを読み込む。無効にした導入を指す方法は手順書に載せない）、そのファイルを読むだけのランチャーが同じ規則で導入を選び、その `bin/ndf` が `ndf self install` を動かす。`ndf self install` も入れ元がその候補であることを確かめる。管理者の方針は、確かめられないものを起動しない側に倒す。Claude Code では、どれか 1 つの源でも無効なら起動しない。Codex の管理要件では、この規則を当てない。Codex と同じく、プラグインの機能を固定する最も上の管理要件の値だけで決めるので、MDM と `requirements.toml` が食い違えば MDM の値を採る。たとえば、`requirements.toml` が `false` でも MDM が `true` なら、利用者は端末から NDF を起動できる。ただし、どれか 1 つの管理要件でも、機能を固定する表（`[features]` と旧名の `[feature_requirements]`）か、取得元を制限する表（`[marketplaces]`。`allowed_sources` の各取得元ルールを含む）が Codex の受け付けない形なら、起動しない。取得元を制限しているかを解釈できない場合（`restrict_to_allowed_sources` が整数の `0` など）と、取得元ルールが真偽値などの形の合わない項目を持つ場合も、これに含む。どれか 1 つの管理要件でも組織の設定サーバーの利用を必須にする `config_server` キーがあれば、値の形式に関わらず、サーバーから届く方針をランチャーが確かめられないので、起動しない。管理要件が固定した認証方式（`features.runtime_agent_instances.mode`）と、設定の層を Codex と同じく重ねた方式が食い違うときも、Codex が起動を拒むので起動しない。重ねた結果が Codex の受け付けない形のときも同じである。ランチャーが形を確かめるのは `[features]`・`[marketplaces]` の 2 つの表だけで、`config_server` はキーの有無だけを見る。管理要件のほかの項目は確かめない。読めない源（権限が無くて開けない源を含む）・列挙できない追加のディレクトリ・形を確かめていないサーバー管理設定のキャッシュ・方針に使う源の `policyHelper`・どの源の `forceRemoteSettingsRefresh` があれば、Claude Code のどの導入も起動しない。サーバー管理設定を使う組織の利用者は、キャッシュの形を確かめるまで、端末の `ndf` から NDF を起動できない。Claude Code の `strictKnownMarketplaces`・`blockedMarketplaces`・`extraKnownMarketplaces` で許可を確かめられないマーケットプレイスの導入も起動しない。Codex では、管理要件の `features.plugins` が `true` 以外なら、どの導入も起動しない。通常の設定の層（MDM の設定・`managed_config.toml`・プロジェクト・ユーザー・システムの設定）の `features.plugins` で判定するのは、管理要件に `features.plugins` の指定が無いときだけである。たとえば、管理要件が `true` に固定していれば、利用者の `config.toml` に `false` が残っていても、利用者は端末から NDF を起動できる。管理要件が取得元を制限しているときも、Codex のどの導入も起動しない。この設計書の以前の版の案は、`enabledPlugins` と `enabled` だけを見ていた。MDM とサーバー管理設定、取得元の方針、Codex の管理要件と MDM、ディレクトリごとの信頼も見ていなかったので、管理者が禁止した導入も、利用者の設定の `true` で起動していた。残る隙間: キャッシュがまだ無いサーバー管理設定（初めての起動の前など）と、端末の管理要件に `config_server` キーが無いまま Codex のクラウドから配られる管理の設定と要件はランチャーから見えず、無いものとして判定する（「未確認のまま残ること」） | P1・C2 | 利用者の端末で動くコードを、どの配布物から取るかを決める。管理者が無効にしたプラグインのコードを端末の `ndf` から動かせるかが、この判定で決まる（誰が何を動かせるかが変わる） |
| 同じ版番号の導入が並ぶときの起動先。この設計では、候補のうち最も大きい版が複数並ぶときだけ、ランチャーの入れ元の導入が並んだ候補にあればそれを選ぶ。入れ元は、プラグインのディレクトリから直に打ったときはそのディレクトリである。`uv tool install` で入れたランチャーでは、uv が残す入れ元の記録（`direct_url.json`）が指すディレクトリで、リンク方式（`UV_LINK_MODE=symlink`）で入れたランチャーも同じ記録から選ぶ。入れ元が候補に無ければ、これまでどおり先に並ぶもの（Claude Code の導入 → Codex）を選ぶ。この設計書の以前の版の案は、同じ版では常に先に並ぶものを選んでいた。この規則は、初めて入れるときにも、入れた後に端末で打つ `ndf` にも当てる。版上げ前の試用版を入れたとき、入れる前も後も同じ試用版へ渡すためである（「ランチャーの探し方」の同じ版の箇条）。影響: 同じ版番号の導入を複数有効にした利用者の端末では、`ndf` の起動先が、先に並ぶ配布物から、ランチャーを入れた元の配布物に変わる。devbase のように uv のツールの保存先をコンテナどうしで共有すると、ほかのコンテナで入れ直したランチャーの入れ元の記録が、このコンテナの起動先も決める。入れ元が候補に無い（ほかのコンテナにしか無い・無効にした）ときは、上の判定で候補に入らないので選ばれない。この範囲でよいかを設計承認で決める | P1 | 利用者の端末で動くコードを、同じ版番号の配布物のうちどれから取るかを決める規則が変わる |
| 管理設定の組み合わせ方の扱い。この設計では、Claude Code の管理の源の値で有効とするのは、方針の項目を 1 つでも持つ最も上の源の値だけである。源の扱いを決める項目（`managedSourcesBehavior`・`wslInheritsWindowsSettings`）だけを持つ源は、有効の根拠に選ばない。管理者が `managedSourcesBehavior` を `merge` にし、下の管理設定だけが NDF を有効にしているときは、Claude Code では使えても、ランチャーは起動しない。このとき、利用者の設定に項目が無ければ、利用者の設定に `true` を足すか、管理者に最も優先される管理設定で有効にするよう頼む案内を出す。利用者の設定に `false` があれば、利用者の設定は変えず、管理者に頼む案内を出す。`policyHelper` などで管理の方針を確かめられないときは、利用者の設定を変える案内を出さない。影響: `merge` の環境の利用者は、案内に従って自分の設定に `true` を足せば、端末から NDF を起動できる。古い版の Claude Code（`first-wins` で源を選ぶ）でも、その `true` で NDF は有効になるので、Claude Code で無効な NDF を起動することにはならない。この範囲でよいかを設計承認で決める | C2 | 管理者の設定の下で、誰が端末から NDF を起動できるかが変わる。利用者が自分の設定を変えれば起動できる場合があることを、承認者が判断する |
| ランチャーが、利用者の秘密を含みうる Claude Code と Codex の設定を読むこと。Claude Code の設定の `env` には API キーやトークンを、Codex の設定の MCP の表には OAuth のクライアントシークレットを置ける（[Claude Code の環境変数](https://code.claude.com/docs/en/env-vars)・[Codex の設定リファレンス](https://learn.chatgpt.com/docs/config-file/config-reference)）。ランチャーはファイルを丸ごと辞書に読むが、判定に使う項目は次のものだけである。Claude Code は `enabledPlugins`・`managedSourcesBehavior`・`policyHelper` と `forceRemoteSettingsRefresh` の有無・`strictKnownMarketplaces`・`allowedMarketplaces`・`blockedMarketplaces`・`extraKnownMarketplaces`・`additionalMarketplaces`、導入の記録の `installPath`・`scope`・`projectPath`、取得元の記録の `source` である。Codex は `plugins` の表の `enabled`・`project_root_markers`・`projects` の `trust_level`・管理要件の `features.plugins` と `marketplaces.restrict_to_allowed_sources`、形を確かめるための管理要件の `[features]`（旧名の `[feature_requirements]` を含む）と `[marketplaces]`（`allowed_sources` の取得元ルールを含む）の項目の名前と値の型、管理要件の `config_server` キーの有無、管理要件と設定の層の `features.runtime_agent_instances`（`enabled` と `mode`）である。この設計では、読んだ値を標準出力・標準エラー・ファイル・環境変数のどれにも渡さない。案内の 1 行に出すのは、キー（`ndf@<マーケットプレイス>`）、項目の名前、ランチャーが組み立てたパスだけで、設定の値は出さない。ランチャーは何も書かず、読んだ辞書は起動先を選んで exec した時点で消える（exec した子には、呼び出し元の環境変数に `NDF_LAUNCHER_DIGEST` を足したものだけを渡す）。この範囲でよいかを設計承認で決める | C1 | 利用者が Claude Code や Codex の設定に置いた認証情報を、端末で `ndf` を打つたびにランチャーのプロセスが読む |

C6 の行で、devbase でない環境で `--no-claude-function` を付けて入れ直したときは、前の導入の `ndf.sh` が足した分を PATH から除いて見て、次のように決める。

- 実行ファイルの置き場が PATH にある（ほかの設定が PATH を足していて `ndf.sh` が要らない）とき: 前の `claude` 関数を残さないよう、前の `ndf.sh` と rc の 1 行を消す
- それ以外のとき: PATH を保つため、関数の無い `ndf.sh` に置き直す

## 未確認のまま残ること

| 項目 | 内容 |
| --- | --- |
| CPU のアーキテクチャの違うコンテナ | 共有の置き場の管理の Python は CPU のアーキテクチャごとに違う。同じアカウントグループに x86_64 と aarch64 のコンテナが混ざるかは devbase の運用で決まり、ここでは確かめられない。Python のマイナーバージョンの違いは、管理の Python を共有することで起きなくなる（決定 4）。リリース後テストで、作り直した後に動くことを見る |
| 起動の時間 | 非機能の条件（中央値 +10% 以内）は、実装の後に手元で測る。ランチャーと本体がそれぞれ行うファイルの読み取りとハッシュの計算（起動 1 回につき 2 回ずつ）の所要時間も未測定で、同じときに測る |
| uv の管理の Python の置き方 | `UV_PYTHON_INSTALL_BIN=0` を渡すと、`uv tool install --managed-python` が取得した Python のファイルが `UV_PYTHON_INSTALL_DIR` の下だけに置かれることは、まだ実機で確かめていない。取り込み前の確かめ（詳細設計の「案内の書き換え」の手順 6）で、管理の Python が実際に新しく入ったことと、Python の置き場の外に Python の実行ファイルやリンクが無いことを、撤去の前に別々に見る |
| macOS | 受け入れ条件 1〜3・5〜9 の macOS での確かめは、CI の macOS のジョブ（#5138 と同じ）で行う。ジョブが入る前は確かめられない。macOS の端末は bash をログインシェルで開くので、この設計ではログインシェルの起動ファイルにも 1 行を足す。実際に効くかはリリース後テストで見る |
| zsh での `ndf.sh` | `function claude {` の形・`command claude`・PATH の行の振る舞いは bash で確かめた（2026-12-04）。sh（dash）は `function` の形を受けず構文の誤りになるが、`ndf.sh` を読むのは bash と zsh だけである（devbase は `~/.bashrc` から bash で読み、devbase でない環境は bash・zsh の起動ファイルからだけ読ませる）。zsh は手元に無く確かめていない。リリース後テストで macOS の zsh で見る |
| 設定の優先の順 | Claude Code の管理の設定のパス（追加のディレクトリを含む）と設定の優先の順、項目が無いときに無効になること、Codex の管理・システムの設定の置き場と、作業ディレクトリに近い設定の重ね方と `project_root_markers` の扱いは、各製品の説明に倣った。Claude Code の MDM の plist の置き場と、サーバー管理設定のキャッシュ `remote-settings.json` の中身の形は、手元で確かめていない（plist の置き場は macOS の管理の設定の一般の置き場に倣った。キャッシュの形は説明に無い）。この設計では、キャッシュの形を確かめるまで、キャッシュがあれば中身によらず Claude Code のどの導入も起動しない。実物で形を確かめ、その形をテストの固定の例に置いてから、中身で判定するよう変える。キャッシュがまだ無いサーバー管理設定は見えない（「人へ残す判断」の P1 の行）。手元で確かめたのは、Codex のユーザーの設定が `[projects."<パス>"]` の `trust_level = "trusted"` の形で信頼を持つことだけである。取得元の記録 `known_marketplaces.json` が、マーケットプレイスの名前ごとに `source`（`{"source": "git", "url": …}` など）を持つことは、手元の Claude Code の記録で確かめた。Claude Code が、管理者の配った導入を `installed_plugins.json` に `scope` が `managed` の要素として書くことは、説明に倣っただけで確かめていない。違えば、管理者が取得元を指定したマーケットプレイスの NDF は端末から起動されない（起動しない側に倒れる）。Codex の MDM は、構成プロファイルの強制された値だけを使う。ランチャーは `/Library/Managed Preferences` の plist のファイルを読むので、そこに無い強制された値は見えない。Codex のクラウドから配られる管理の設定と要件、利用者のプロファイルの設定も読まない。Codex の信頼のキーは、パスとその実体のパスの 2 通りで引く。Codex のパスの正規化（大文字と小文字の扱いなど）とは違いうる。ランチャーの判定がランタイムの判定と食い違えば、ランチャーは別の導入を起動しうる。リリース後テストで、無効にした導入が起動されないことを見る |
| 無効なプラグインの手順書を読み込まないこと | 初めて入れる入口は、Claude Code と Codex が有効にしたプラグインの Skill だけを読み込むことを前提にする。Claude Code は無効にしたプラグインの Skill を読み込まない。Codex の振る舞いは説明に倣っただけで、手元では確かめていない。前提が崩れても、ランチャーは「ランチャーの探し方」の判定で有効な導入だけを起動し、`ndf self install` も入れ元を確かめるので、無効な導入の本体は動かない。動きうるのは、そのディレクトリのファイルを読むだけのランチャーのコードである。リリース後テストで、Codex で無効にした NDF の Skill が読み込まれないことを見る |
| 同じ版が並ぶときの入れ元の記録 | 同じ版番号の正式版と試用版が並ぶとき、入れたランチャーは、uv が `site-packages` に残す入れ元の記録（`ndf_cli-*.dist-info/direct_url.json`）で試用版を選ぶ。pytest は、テストが自分で書いた記録を読むだけである。uv が実際にこの記録を書くこと、リンク方式（`UV_LINK_MODE=symlink`）で入れたときもそこに残ること、その記録から選んだ `bin/ndf` が実際に起動することは、まだ確かめていない。詳細設計の「案内の書き換え」の確かめの手順 9 で確かめるまで、この経路を確かめ済みとして扱わない |
| macOS の ACL の確かめ | rc のファイルの ACL の有無を、macOS では `ls -lde` の権限の欄の末尾の `+` で、親ディレクトリの ACL の継承を同じ出力の `file_inherit` で見る。この表示は macOS の `ls` の説明に倣っただけで、手元に macOS が無く確かめていない。確かめられないときは置き換えずに残す側へ倒れるので、ACL を持つファイルを置き換えることは無い。CI の macOS のジョブで、ACL を付けた rc が残ることを見る |

## 外部の調査

| 種類 | 調べるか | 理由 |
| --- | --- | --- |
| 標準・仕様 | 調べる | 実行ファイルの定義と、利用者の実行ファイルの置き場の決まりに倣うため |
| 主要な製品 | 調べる | 版を切り替えるツールの入れ方と、実行時の版の選び方を比べるため |
| ライブラリとサービス | 調べる | ランチャーを入れる道具と、パッケージを組む仕組みを選ぶため |

### 標準・仕様

| # | 標準・仕様 | 何を定めているか | 設計への反映 | 出典 |
| --- | --- | --- | --- | --- |
| STD1 | Python のパッケージの entry points（`[project.scripts]`） | パッケージが実行ファイルの名前と呼ぶ関数を定義する形 | `ndf-cli` は `ndf = "ndf_cli:main"` を定義し、uv がこれから実行ファイルを作る | `uv tool install` で `plugins/ndf` を入れて「No executables are provided」で止まることを確かめた（2026-12-04） |
| STD2 | XDG の実行ファイルの置き場（`XDG_BIN_HOME`） | 利用者の実行ファイルの置き場の既定 | `DEVBASE_SHELLRC_DIR` の無い環境では uv の既定（`$XDG_BIN_HOME` → `$XDG_DATA_HOME/../bin` → `~/.local/bin`）に任せる | https://docs.astral.sh/uv/reference/storage/（2026-12-04） |

### 主要な製品

| # | 製品 | どう解いているか | 設計への反映 | 出典 |
| --- | --- | --- | --- | --- |
| PRD1 | uv の tool | tool ごとの環境を `UV_TOOL_DIR` に作り、実行ファイルを `UV_TOOL_BIN_DIR` へ symlink で置く。PATH に無ければ `uv tool update-shell` を案内する。入れ元のディレクトリを消しても入れたものは動く。管理の Python の置き場は `UV_PYTHON_INSTALL_DIR` で替えられる。`uvx`（`uv tool run`）は tool の置き場へ入れずに一時の環境で動かす | 置き場の環境変数を子にだけ渡す。devbase では `--managed-python` と `UV_PYTHON_INSTALL_DIR` で、共有の置き場の Python を使う。端末から始める手順は `uvx` を使わない。導入済みのプラグインのランチャーのモジュールを `python3 -I` で直に打ち、ランチャーが選んだ導入の `bin/ndf` が `ndf self install` を動かす（決定 5） | `uv tool install --help`・試行（入れ元を消した後も動き、`--no-managed-python` では `bin/python` が `/usr/bin/python3` を指した）・`UV_PYTHON_INSTALL_DIR=<一時> uv python dir` が一時の置き場を返した（2026-12-04）、https://docs.astral.sh/uv/concepts/tools/（2026-12-04） |
| PRD2 | rustup | 入れた `cargo` などの代理のコマンドが、起動のたびに決まった順で版を決める（「rustup automatically determines which toolchain to use when one of the installed commands like rustc is executed」）。自分の導入は `rustup self` | 起動のたびに導入の記録から版を決める（決定 2）。`ndf self` の名前（決定 5） | https://rust-lang.github.io/rustup/overrides.html（2026-12-04） |
| PRD3 | devbase のシェルの設定 | 作り直しても残るディレクトリの `*.sh` を対話シェルのたびに読む。dotfiles は同じディレクトリの下に `bin` を置いて PATH に足す | 同じ形で `.ndf/bin` を置き、`ndf.sh` で PATH に足す（決定 4） | devbase のイメージのシェルの設定と、シェルの設定のディレクトリの dotfiles の設定（2026-12-04） |

### ライブラリとサービス

| # | 候補 | バージョン | ライセンス | 最後のリリースの日付 | 終了のアナウンス | 要件を満たすか | 出典 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| LIB1 | uv（`uv tool install`） | 0.13.12 | Apache-2.0 / MIT | 確かめていない | 無し | 満たす（ローカルのパスから入り、置き場を環境変数で替えられる。git の URL からも入るが、この設計では使わない） | `uv --version`・試行（2026-12-04） |
| LIB2 | pipx | 確かめていない | MIT | 確かめていない | 確かめていない | 採らない（NDF は既に uv を前提にしており、2 つ目の道具を求めることになる） | 「確かめられなかったこと」 |
| LIB3 | uv_build（パッケージを組む仕組み） | 0.13 の系列 | Apache-2.0 / MIT | 確かめていない | 無し | 満たす（標準ライブラリだけのパッケージを組める。試行で組めた） | `uv tool install ./cli` の試行（2026-12-04） |

### 確かめられなかったこと

| 対象 | 試した手段 | 結果と理由 |
| --- | --- | --- |
| pipx の置き場の環境変数と `ensurepath` | https://pipx.pypa.io/stable/installation/ ・ https://pipx.pypa.io/stable/ | 前者は HTTP 404、後者は該当の記述が無かった |
| uv・uv_build の最後のリリースの日付 | 試していない | 手元の版で振る舞いを確かめたことで足りるため取らなかった |

調べた量: 候補 8 件・取得の試み 9 回。
