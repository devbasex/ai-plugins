# ndf コマンドのエントリポイントを ndf 1 つにし、uv で入れられてコンテナを作り直した後も残るようにする

元の Issue: https://github.com/devbasex/ai-plugins/issues/5214

## 何が起きたか

2026-12-04、利用者は `ndf` コマンドとラッパーの導入について 4 点を報告した。

1. devbase のコンテナでは `ndf` コマンドが残らない。コンテナを作り直すと消える
2. `relay.py` と `ndf-relay` は後方互換のための部品で、もう要らない。`ndf` だけにしたい
3. `ndf` を uv（`uv tool install` など）で入れられるようにしたい
4. 同じアカウントグループのほかのコンテナでラッパーが動いていると、`/ndf:install-wrapper` が動かない

困るのは、Claude Code のセッションの外（端末・tmux・Codex）から `ndf` を打つ利用者である。とくに、同じ `~/.claude` を複数のコンテナで共有する devbase の利用者が困る。

## 種類

機能追加。入れ方（uv）と保存先を足し、エントリポイントの形（`relay.py`・`ndf-relay`）を変える。4 点目（ほかのコンテナとの取り合い）は今の約束を守れていない不具合の性質を持つ。エントリポイントの形を変えると原因が消えるので、従の部分としてこの文書で扱う（「事象（従の部分）」）。

## 今の姿

### エントリポイントの置き方

`ndf relay install`（`plugins/ndf/src/ndf/domains/relay/install.py`）が次の 5 つを置く。

| もの | 保存先 | 役割 |
| --- | --- | --- |
| `relay.py` | `<CLAUDE_CONFIG_DIR か ~/.claude>/ndf/relay.py` | 標準ライブラリだけの Python。隣の `relay.root` が指すプラグインルートの `bin/ndf` を起動する。指す先が無ければ、同じ親の下で最も新しい `bin/ndf` へ向け直して `relay.root` を書き換える |
| `relay.root` | 同じ所 | プラグインルートのパス 1 行 |
| `relay.version` | 同じ所 | 書いたときのプラグインのバージョン 1 行。古いバージョンの SessionStart が置き直さないためのマーカー |
| `ndf-relay` | `<XDG_BIN_HOME か ~/.local/bin>/ndf-relay` | `exec python3 <relay.py> "$@"` |
| `ndf` | 同じ所 | `exec python3 <relay.py> --ndf "$@"` |

- プラグインの `bin/ndf`（bash）は、プラグインのバージョンごとの venv を uv で作り、`python -m ndf` を起動する。Claude Code はセッションの Bash の PATH の先頭にプラグインの `bin/` を足すので、セッションの中ではこちらが先に見つかる
- `plugins/ndf/pyproject.toml` は `name = "ndf-rebuild"`・`version = "0"`・`[tool.uv] package = false` で、実行ファイル（`[project.scripts]`）を持たない。`uv tool install plugins/ndf` は、依存の解決と組み立てまで通った後、`No executables are provided by package ndf-rebuild` で終了コード 2 で止まる（2026-12-04 に試した）
- コードはプラグインルートをファイルの位置から求め（`identity.py` の `ROOT = Path(__file__).resolve().parents[2]` ほか 4 か所）、`contracts/`・`skills/`・`hooks/`・`.claude-plugin/plugin.json` をそこからの相対で読む

### 作り直しで消える仕組み

devbase のコンテナでは、ホームディレクトリ（`~`）がコンテナの中だけの層にあり、作り直すと消える。残るのは共有ボリュームと作業ディレクトリで、`~/.claude` はアカウントグループの共有ボリュームの上の `.claude` への symlink である。

| 保存先 | 作り直しの後 |
| --- | --- |
| `relay.py`・`relay.root`・`relay.version`（`~/.claude/ndf/`） | 残る（同じアカウントグループのコンテナで共有） |
| `~/.local/bin/ndf`・`~/.local/bin/ndf-relay` | 消える |
| uv tool の既定の保存先（`~/.local/share/uv/tools`・`~/.local/bin`） | 消える |

消えたエントリポイントを置き直すのは SessionStart の `restore_entries`（#4535）だけで、claude を 1 度起動するまで端末・tmux・Codex から `ndf` を打てない。端末のシェルの PATH に入っていて残る bin は、利用者の dotfiles の `<DEVBASE_SHELLRC_DIR>/.dotfiles/bin` だけである。devbase は、環境変数 `DEVBASE_SHELLRC_DIR` が指すディレクトリ（以下、シェルの設定のディレクトリ）の `*.sh` を毎回のシェルで読む仕組みを持つ。

### 10.x の残り

devbase のこのコンテナには、10.x の `/ndf:install-wrapper` が置いた `<DEVBASE_SHELLRC_DIR>/ndf-relay.sh` が残る。これが `claude` 関数を定義し、今の 11.x の `relay.py` を呼んでいる。`uninstall` は `relay.version` を消さない（`install.py:243-254`）。

## 何を足すか・変えるか

| 項目 | 前 | 後 |
| --- | --- | --- |
| エントリポイント | `ndf` と `ndf-relay` の 2 つ。どちらも `relay.py` を通る | `ndf` の 1 つだけ。ラッパーの起動は `ndf relay run` |
| 入れ方 | `ndf relay install` が `relay.py` とエントリポイントを置く | uv の一般的な入れ方（`uv tool install`）で `ndf` が入る |
| コンテナの作り直しの後 | claude を起動するまで `ndf` が無い | 作り直した直後の新しいシェルで `ndf` が打てる |
| ほかのコンテナとの関係 | 共有の `~/.claude` に、コンテナごとに違うパス（`relay.root`）を書き合う | 共有の保存先に、コンテナごとに違うパスを書かない |
| 片付け | 無い（`uninstall` は `relay.version` を残す） | 置いてある `relay.py`・`relay.root`・`relay.version`・`ndf-relay` と、それを呼ぶ 10.x の残りを消す手段がある |

## 今の利用者への影響と互換

- `ndf-relay run` で claude を起動していた利用者は、`ndf relay run` に変える。案内（README・Skill）も変わる
- 10.x の `claude` 関数（`<DEVBASE_SHELLRC_DIR>/ndf-relay.sh`）を使っている利用者は、片付けの後、その関数が無くなる
- 後方互換は求めない（MVV の Value 4「普及のフェーズに入るまで、後方互換は求めない。移行のコマンドできれいな最終形へ移す」）。片付けの手段がその移行のコマンドに当たる

## 事象（従の部分）

報告の 4 点目は、このコンテナの形では再現できなかった（2026-12-04 に `ndf relay status` を打つと `ok`）。最も有力な原因の候補は、写しで確かめた次の振る舞いである。

```text
$ cat ~/.claude/ndf/relay.root
<共有ボリューム A>/.claude/plugins/cache/ai-plugins/ndf/11.2.2     ← このセッションのプラグインルートは ~/.claude/plugins/... で別

# relay.root をほかのコンテナにしか無いパスにした写しで打つ
$ python3 <写し>/ndf/relay.py --ndf --help
ndf-relay: 中継を呼ぶプラグインが見つからない（<写し>/ndf/relay.root）。プラグインの bin/ndf relay install で置き直す
exit=3
```

- 共有の `relay.root` は、最後に導入したコンテナのプラグインルートを指す。そのパスが無いコンテナでは、`~/.local/bin/ndf` と `ndf-relay` が終了コード 3 で止まる
- SessionStart の追従（`install.follow`）は記録のバージョンが同じなら向け直さない。`install.points_at` は指す先が使えるかを見ない。そのため、バージョンが同じ間は誰も直さない
- Claude Code の中で `/ndf:install-wrapper` を打つと通るが、`relay.root` が自分のパスへ書き換わり、今度はほかのコンテナのエントリポイントが同じ形で止まる（取り合い）

### 期待する結果

どのコンテナで導入しても、ほかのコンテナの `ndf` が止まらない。

### 再現手順

1. 同じ `~/.claude`（ここでは一時ディレクトリ）を 2 つの環境 A・B から使い、A と B のプラグインルートを別のパスにする
2. A で導入し、続けて B で導入する
3. B のプラグインルートを A から見えなくした状態で、A の `ndf --help` を打つ

今は手順 3 が終了コード 3 で止まる。

### 環境

devbase のコンテナ（Linux）。`~/.claude` はアカウントグループの共有ボリュームの上の `.claude` への symlink で、同じアカウントグループのコンテナが共有する。プラグインの導入先が 1 つのコンテナに 2 つ（2 つの別の共有ボリューム `<共有ボリューム A>`・`<共有ボリューム B>` の、それぞれの `.claude/plugins/cache`）ある。この文書のパスは、実際の値を `<共有ボリューム A>` などの表記に置き換えた。

## なぜ困るか

- コンテナを作り直すたびに、claude を起動するまで端末・tmux・Codex から `ndf` を打てない。中継の起動（`ndf relay run`）もできないため、claude を中継の外で 1 度起動する手間が要る
- `relay.py` の向け直しと SessionStart の置き直しは、エントリポイントを残すための手当てである。手当てが別の不具合（取り合い）を生み、直すほど手順が増える（MVV の Value 3「同じ手当てが繰り返されたら、まずその手順そのものを無くす」）
- エントリポイントが 2 つあると、案内と利用者の覚えることが 2 倍になる

## 目的

`ndf` を、uv の一般的な入れ方で入る 1 つのコマンドにする。入れた `ndf` は、コンテナを作り直した後も、ほかのコンテナで何が起きても、端末から打てる。

## 対象範囲

| 含む | 含まない |
| --- | --- |
| `ndf` を `uv tool install` で入れられるようにすること | PyPI など外部のパッケージの登録先へ公開すること（他のリポジトリへの公開（C5）に当たる） |
| devbase のコンテナで、入れた `ndf` が作り直しの後も残る置き方 | devbase 自体（イメージ・entrypoint）を変えること。devbase は別のリポジトリである |
| `relay.py`・`relay.root`・`relay.version`・`ndf-relay` を置かなくすることと、参照（コード・Skill・hook・コントラクト・README）の書き換え | 端末へ出す 1 行の前置き `ndf-relay:`・tmux のソケット名 `-L ndf-relay`・スレッド名。エントリポイントではなく表示の名前である |
| 置いてある `relay.py`・`relay.root`・`relay.version`・`ndf-relay` と、それを呼ぶ 10.x の `<DEVBASE_SHELLRC_DIR>/ndf-relay.sh` を片付ける手段 | 確定仕様（`docs/specifications/`）と `docs/archive/` の過去の記述の書き換え。書いた時点の記録である |
| `/ndf:install-wrapper` を、ほかのコンテナでラッパーが動いていても成り立つようにすること | 中継を別のプラグインへ分けること（#4171） |
| SessionStart の `restore_entries` と `follow` の扱いの見直し（要らなくなれば消す） | `bin/ndf-claude` |

## 前提

- 前提: uv は利用者の環境にある（無ければ導入の手順が uv の公式の入れ方を案内する）。プラグインの `bin/ndf` が今入れている固定の uv は、Claude Code のセッションの中の経路で使い続ける
- 前提: 「コンテナを作り直した後も残る」は devbase のコンテナで確かめる。devbase で残る保存先は、共有ボリュームと作業ディレクトリと、そこへの symlink（`~/.claude`・シェルの設定のディレクトリ）だけである。devbase でない環境（macOS・普通の Linux）では、uv tool の既定の保存先がそのまま残る
- 前提: Claude Code のセッションの中では、プラグインの `bin/ndf` が PATH の先頭にあり、今のとおりそちらが使われる。この課題が変えるのは、セッションの外の `ndf` である

## 受け入れ条件

- [ ] 1. ~~前提: `ndf` が入っていない環境で、uv がある~~ → 前提: `ndf` が入っていない環境で、uv があり、Claude Code か Codex に NDF のプラグインを入れてある
      ~~操作: 導入の手順に書いた `uv tool install` の 1 行を打つ~~ → ~~操作: 導入の手順に書いた 1 行（`uvx` でランチャーを動かし、`ndf self install` を呼ぶ。その中で `uv tool install` が 1 回だけ走る）を打つ~~ → 操作: 導入の手順に書いた 1 行（導入済みのプラグインのディレクトリの `bin/ndf` で `ndf self install` を呼ぶ。その中で、同じディレクトリの `cli/` をローカルのパスから入れる `uv tool install` が 1 回だけ走る）を打つ
      ~~結果: 終了コード 0 で終わり、`command -v ndf` が uv の tool の保存先の `ndf` を返す~~ → 結果: 終了コード 0 で終わり、入れた `ndf` のパスを出す。そのパスが PATH にあれば `command -v ndf` がそのパスを返す。PATH に無ければ、PATH を足す 1 行（`uv tool update-shell`）と、PATH を変えずに打てる絶対パスを出す
      （変更 2026-12-04、設計承認での利用者の変更要求による。`uvx` に渡す git の URL は ref を固定しないと main を指し、版上げの承認の前のコードが利用者の端末で動くため、git の URL を使わず、導入済みのプラグインのディレクトリから入れる形に替えた）
      （変更 2026-12-04、設計のレビューの指摘による。先に uv の既定の置き場へ入れると、devbase では永続化先へもう一度入れることになり、`ndf self uninstall` の後も既定の置き場の `ndf` が残る。uv は実行ファイルの置き場が PATH に無くても導入を成功させ、プラグインが無いとランチャーは呼ぶ先が無い。そのため、前提にプラグインを足し、操作を 1 回の導入にし、結果に PATH に無いときの扱いを足した）
- [ ] 2. 前提: 受け入れ条件 1 で入れた
      操作: リポジトリの外（`/tmp` など）で `ndf --version` と `ndf relay account list` と `ndf progress --help` を打つ
      結果: どれも終了コード 0 で終わる。`ndf --version` は導入したプラグインのバージョン（`plugin.json` の `version`）を出す
- [ ] 3. 前提: 受け入れ条件 1 で入れた後、Claude Code がプラグインを新しいバージョンへ更新した
      操作: 入れ直さずに端末で `ndf --version` を打つ
      結果: 更新したバージョンを出すか、入れたバージョンと導入されているプラグインのバージョンが違うことと、合わせるための 1 行のコマンドを出す。黙って古いバージョンで動かない
- [ ] 4. 前提: devbase のコンテナで導入の手順を終えた
      操作: コンテナを作り直し、claude を起動せずに新しい端末のシェルで `ndf --version` を打つ
      結果: 終了コード 0 でバージョンを出す
- [ ] 5. 導入は `relay.py`・`relay.root`・`relay.version`・`ndf-relay` を置かない。導入の後、`<CLAUDE_CONFIG_DIR か ~/.claude>/ndf/` に `relay.py`・`relay.root`・`relay.version` が無く、PATH に `ndf-relay` が無い
- [ ] 6. ~~`git grep -n -E 'relay\.py|relay\.root|relay\.version|ndf-relay run|bin/ndf-relay' -- plugins/ndf/src plugins/ndf/skills plugins/ndf/hooks plugins/ndf/contracts plugins/ndf/agents README.md .claude/skills` が 0 件である（片付けの手段が消す対象として名前を持つ箇所を除く。除く箇所は設計で決めて一覧にし、検査はその一覧を読む）~~ → `plugins/ndf/src`・`plugins/ndf/skills`・`plugins/ndf/hooks`・`plugins/ndf/contracts`・`plugins/ndf/agents`・`README.md`・`.claude/skills` の下の通常のファイルに、正規表現 `relay\.py|relay\.root|relay\.version|ndf-relay run|bin/ndf-relay` に当たる箇所が 0 件である。シンボリックリンクは、その先を読まない。走査から除くディレクトリ（`__pycache__`・`.venv`・`.pytest_cache`・`.git`・`.ruff_cache`）の下も見ない。片付けの手段が消す対象として名前を持つ箇所を除く。除く箇所は設計で決めて一覧にし、検査はその一覧を読む
      （変更 2026-12-04、4 回目のレビューの指摘による。元の文の `git grep` は、シンボリックリンクについてリンク先の本文ではなくリンクのパスの文字列を探し、走査から除くディレクトリの下の追跡されたファイルも探す。CI の検査はシンボリックリンクを読まず、そのディレクトリへ降りないので、検査と条件が見るファイルを同じにするため、範囲を文で書き直した。2026-12-04 の時点では、範囲の中に追跡されたシンボリックリンクも、そのディレクトリの下の追跡されたファイルも無いので、0 件になる箇所は変わらない）
- [ ] 7. 前提: 受け入れ条件 5 より前の導入で置いた `relay.py`・`relay.root`・`relay.version`・`~/.local/bin/ndf-relay`・`~/.local/bin/ndf`（NDF のマーカーのあるもの）と、10.x の `<DEVBASE_SHELLRC_DIR>/ndf-relay.sh` がある
      操作: 片付けの手段を打つ
      結果: 消したパスの一覧を出し、それらが無くなる。NDF のマーカーの無いファイルは消さず、残したことを一覧に出す。新しい端末のシェルが起動の時にエラーを出さない
- [ ] 8. 前提: 2 つの環境 A・B が同じ `~/.claude` を共有し、プラグインルートが違う（「事象」の再現手順）。B でラッパーが動いている
      操作: A で導入し、続けて B で導入する。B のプラグインルートを A から見えなくして、A で `ndf --help` を打つ。B でも `ndf --help` を打つ
      結果: どの導入も終了コード 0 で終わり、A と B の `ndf --help` がどちらも終了コード 0 で終わる。B のラッパーは止まらない
- [ ] 9. 導入は、共有の `~/.claude` の下に、コンテナごとに違うパス（プラグインルート・venv の場所）を書かない（受け入れ条件 8 のテストで、導入の前後の `~/.claude` の差分にそれらのパスが現れないことを確かめる）
- [ ] 10. 導入がシェルの設定（シェルの設定のディレクトリなど）を書くときは、書いたファイルのパスと中身を画面に出し、片付けの手段で消せる。シェルの設定を書かずに済む環境（uv の tool の保存先が残り、PATH に入っている）では書かない
- [ ] 11. `/ndf:install-wrapper`（か後継）の手順は、`ndf` が入っていない環境で `ndf` を入れるところから、`ndf relay run` で claude を起動するまでを 1 つの手順として持つ

## 非機能の条件

| 大項目 | 条件 |
| --- | --- |
| 性能 | 2 回目以降の ~~`ndf --version`~~ → `ndf --help` の起動の時間が、今のエントリポイント（`~/.local/bin/ndf` → `relay.py` → `bin/ndf`）と比べて遅くならない（同じコンテナで 10 回ずつ測り、中央値で +10% 以内）。（変更 2026-12-04、設計のレビューの指摘による。今の CLI は `--version` を持たず、未知の引数として終わるため、両方にある同じ成功の経路で比べる） |
| 移行性 | 今のエントリポイントと 10.x の残りから、片付けの手段の 1 回と導入の 1 回で新しい形へ移れる |
| システム環境 | Linux（devbase を含む）と macOS で、受け入れ条件 1〜3・5〜9 が成り立つ。macOS の確かめは、#5138 と同じく CI の macOS のジョブで行う |

## 影響

| 対象 | 影響 |
| --- | --- |
| 公開インタフェース | 変わる。`ndf-relay` のエントリポイントが無くなる。`ndf relay install` / `uninstall` / `status` の中身か名前が変わる。`uv tool install` で入れられる実行ファイル `ndf` を持つパッケージができる（置き場は設計で決める） |
| データ | 利用者の環境の `~/.claude/ndf/relay.*` と `~/.local/bin/ndf-relay`・10.x の `<DEVBASE_SHELLRC_DIR>/ndf-relay.sh` を、片付けの手段が消す |
| 既存の振る舞い | Claude Code のセッションの中の `ndf`（プラグインの `bin/ndf`）は変わらない。SessionStart がエントリポイントを置き直さなくなる |
| 利用者のローカル環境 | 導入がシェルの設定を書く場合がある（受け入れ条件 10。共通原則 C6。設計承認ゲートで見る） |
| 同時に動く変更 | 別のスプリントの #5138（macOS で中継を動かす）が `relay/cli.py`・`contracts/domains/env.json`・`tests/domains/relay/test_relay_cli.py` を触る。#5138 はまだ実装に入っていない。どちらが先に入っても、後の側がマージで衝突を解く |

## 用語

| 用語 | 意味 |
| --- | --- |
| エントリポイント | 利用者が呼ぶコマンドのパスとサブコマンドと引数と出力の形。この文書では、`ndf` の名前で PATH に置く実行ファイルを指す |
| ラッパー | 利用者の claude を包んで常駐し、セッションの切り替えなどを行う中継のプロセス。`ndf relay run` が起動する |
| プラグインルート | Claude Code・Codex が導入したプラグインの、`bin/`・`skills/`・`contracts/` が並ぶディレクトリ |

## ドメインイベント

| # | イベント | 引き金 | 失敗したとき | 順序の前提 |
| --- | --- | --- | --- | --- |
| E1 | 利用者が `ndf` を入れた | 導入の手順の `uv tool install` | uv が無い・ネットワークが無い。手順が理由と uv の入れ方を出して止まる（受け入れ条件 1） | 無し |
| E2 | Claude Code がプラグインを更新した | プラグインの自動更新か `/plugin` | 対象外（Claude Code の側） | E1 の後でも前でもよい |
| E3 | 利用者が端末で `ndf` を打った | 利用者 | バージョンが合わない。受け入れ条件 3 のとおり知らせる | E1 の後 |
| E4 | コンテナが作り直された | devbase | 対象外 | E1 の後。E4 の後の E3 が受け入れ条件 4 |
| E5 | ほかのコンテナで導入した | 利用者 | 受け入れ条件 8・9 | E1 と並行してよい |
| E6 | 利用者が古いエントリポイントを片付けた | 片付けの手段 | 消せないファイルを一覧に出して続ける（受け入れ条件 7） | E1 の前でも後でもよい |

## 検証手段

| 条件 | 手段 |
| --- | --- |
| 1・2 | pytest。uv の起動とランチャーの exec を差し替え、渡す引数・環境変数と出力を確かめる（テストから実際の `uv tool install` と導入した `ndf` を起動しない）。実際に入れて 3 つのコマンドを打つのは、リリース後テストで行う |
| 3 | pytest。プラグインルートのバージョンを差し替えた 2 つの一時ディレクトリで、バージョンの違いの出力を確かめる |
| 4 | リリース後テストで、devbase のコンテナを作り直して確かめる（人が見る。擬似端末では作り直せない） |
| 5・7・9・10 | pytest。一時の `HOME`・`CLAUDE_CONFIG_DIR` と差し替えた uv の起動で導入と片付けを打ち、ファイルの有無と出力を確かめる。受け入れ条件 7 の新しいシェルの起動は、リリース後テストで確かめる |
| 6 | ~~受け入れ条件の `git grep` を CI の検査にする~~ → 受け入れ条件 6 の範囲と正規表現を、`ndf check` の規則として CI で確かめる（変更 2026-12-04、4 回目のレビューの指摘による。受け入れ条件 6 を `git grep` の形から範囲の文へ書き直したため） |
| 8 | pytest。共有の設定のディレクトリと 2 つのプラグインルートを一時ディレクトリで作り、再現手順をランチャーの探し方に流す（exec は差し替える） |
| 11 | ドキュメントレビューと、リリース後テストで手順をそのまま打つ |
| 性能 | 手元で `hyperfine` か `time` の 10 回で前後を測り、PR の本文に値を残す |

## 境界

```text
常に行う       … 導入と片付けが置いた・消したパスを画面に出す。シェルの設定を変える前に、変えるパスと中身を画面に出す
確認してから行う … シェルの設定（シェルの設定のディレクトリなど）を書くこと（C6。利用者が打った導入のコマンドを確認とする。--dry-run で先に見られる。仕組みは設計承認ゲートとリリース承認ゲートで人が見る）
行わない       … NDF のマーカーの無いファイルを消す・書き換える。NDF が置いたと確かめられない実行ファイルを上書きする。NDF が入れたと記録していない Python を消す。git の URL から入れる。PyPI などへの公開
```

## 未決

- uv tool の保存先を devbase で残す手段（uv の環境変数 `UV_TOOL_DIR`・`UV_TOOL_BIN_DIR` を残る保存先へ向けるか、devbase のシェルの設定のディレクトリで PATH を足すか、ほかの手段か）。設計で、ほかのツールの入れ方を調べて決める
- 端末の `ndf` が、Claude Code のプラグインの更新にどう追従するか（入れ直しを案内するか、導入されたプラグインルートを毎回探すか）。受け入れ条件 3 の 2 つの結果のどちらを採るかは設計で決める
- `ndf relay install` / `uninstall` / `status` のサブコマンドを残すか、片付けの手段へ置き換えるか

## 起票者の推定

| # | 条件 | 推した出所 | この要求での扱い |
| --- | --- | --- | --- |
| 1 | `ndf-relay run` の代わりは `ndf relay run` | 起票者（Issue の「期待する結果」） | 受け入れ条件 5・6・11。今の `ndf relay run` は既にある |
| 2 | 既に置いた `relay.py`・`ndf-relay` の片付けの手段がある | 起票者（Issue の「期待する結果」） | 受け入れ条件 7。調べた結果から、`relay.py` を呼ぶ 10.x の `<DEVBASE_SHELLRC_DIR>/ndf-relay.sh` も片付けに含めた（消さないと、そのシェルの `claude` 関数が消えたファイルを呼ぶ） |
| 3 | 入れた `ndf` は devbase では永続する保存先に入る | 起票者（Issue の「期待する結果」） | 受け入れ条件 4。保存先の選び方は未決 |
| 4 | `/ndf:install-wrapper` が止まる原因は、共有の `~/.claude` の複製と `relay.root`・`relay.version` | 起票者（Issue の 4 点目の「今の振る舞い」） | 「事象（従の部分）」。調べた結果、`relay.root` の取り合いが最も有力な候補で、写しで止まることを確かめた。このコンテナの形では再現できなかった |
| 5 | 端末の `ndf` がプラグインの更新に追従する | 推した出所は #4528 の決定（エントリポイントは `relay.root` の向け直しに追従する） | 受け入れ条件 3。今の約束を失わないために足した。追従の形は未決 |

## リクエスト（原文）

> このコンテナ（devbase 管理）では ndf コマンドが永続化されない。永続化する（~/.local は永続化していない。~/.claude は <共有ボリューム>/.claude への symlink で残る）
>
> relay.py や ndf-relay は後方互換性のためのスクリプトなので既に不要。ndf コマンドのみを利用するようにする
>
> ndf コマンドを uv など（uv tool install など）でインストールできるようにする
>
> 他のコンテナでラッパーが動いていると /ndf:install-wrapper が動かない。動くようにする（どこで止まるかは未確認。再現して原因を確かめる。devbase では ~/.claude が同じアカウントグループのコンテナで共有される）
>
> — 利用者、2026-12-04（conductor の起動指示が利用者の指示として引用した文。公開する文書なので、実際の絶対パスだけを `~` と `<共有ボリューム>` の表記に置き換えた）

> 普及フェーズまで後方互換は不要（値の改名・作り直しは自由）。決まりはスクリプトと契約で固定する。設計は移行の手間より一番綺麗な最終形で決める
>
> — 利用者の方針、2026-12-04（conductor の起動指示が利用者の方針として引用した文）
