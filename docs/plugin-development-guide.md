# プラグイン開発ガイド

## マーケットプレイスの構造

### marketplace.json

プラグインマーケットプレイスの中心となる設定ファイル：

```json
{
  "name": "ai-plugins",
  "owner": {
    "name": "takemi-ohama",
    "url": "https://github.com/takemi-ohama"
  },
  "plugins": [
    {
      "name": "ndf",
      "source": "./plugins/ndf",
      "description": "Claude Code plugin (v9.3.0): ... 31 focused NDF skills ...",
      "policy": {
        "installation": "AVAILABLE",
        "authentication": "ON_INSTALL"
      },
      "category": "Productivity",
      "interface": {
        "displayName": "NDF"
      }
    }
  ]
}
```

marketplace 定義はこの 1 つだけです。Codex は専用の定義を持たず、この定義へフォールバックして
同じ `source` を読みます。`policy` / `category` / `interface` は Codex が要求する項目で、同じ entry へ
含めます（Claude Code はこれらを読み込み時に無視し、`claude plugin validate` は warning 付きで通ります）。

導入先のランタイムは Claude Code と Codex の 2 つです。Kiro CLI と agy へはどのプラグインも配りません。この 2 つは
cross-review / cross-refactoring の相手役として CLI を起動するだけで、導入物を持ちません（`dev.kiro/`・`dev.agy/`・
`kiro-skills.txt`・`agy-skills.txt` を足すと `scripts/tests/test_distribution_runtimes.py` が落とします）。

## プラグイン構造

各プラグインは以下の構造を持ちます：

```
plugins/{plugin-name}/
├── plugin.json                  # Agent Plugins 形式のルートマニフェスト（条件を満たす場合のみ）
├── .claude-plugin/
│   └── plugin.json              # Claude Code のマニフェスト（必須）
├── .codex-plugin/
│   └── plugin.json              # Codex のマニフェスト（ルートマニフェストを置かない場合）
├── commands/                    # スラッシュコマンド（オプション）
│   └── *.md
├── agents/                      # サブエージェント（オプション）
│   └── *.md
├── skills/                      # Skill の実体（オプション）
│   └── {skill-name}/
│       └── SKILL.md
├── manifests/                   # ランタイム別の配る Skill 一覧（Skill を配る場合）
│   └── {claude,codex}-skills.txt  # NDF は 11.0.0 から skills.json の 1 本
├── hooks/                       # フック（オプション）
│   ├── claude.json              # Claude Code 用
│   └── codex.json               # Codex 用
└── README.md                    # プラグイン説明
```

2 ランタイムが同じディレクトリを読みます。読む対象はマニフェストが決めるため、
公開される Skill と hook はランタイムごとに異なります。

**`.codex-plugin/` を持つプラグインはルート直下に `plugin.json` を置きません。** 置くと Codex がそちらを
優先して読み、`skills/` の実体を全件配ってしまいます（`plugins/ndf` で実測）。

ルートの `plugin.json`（Agent Plugins 形式）は、`skills/` を全件公開してよく hook も持たない
プラグインにだけ置きます。ルートの `plugin.json` を読むランタイムは、`skills/` のすべてを公開し、hook の定義を読まないためです。

## plugin.json の作成

**必須フィールド**:
- `name`: プラグイン名（ケバブケース）
- `version`: セマンティックバージョニング（MAJOR.MINOR.PATCH）
- `description`: プラグインの説明
- `author`: 作成者情報

**例**:
```json
{
  "name": "example-plugin",
  "version": "1.0.0",
  "description": "Example plugin for demonstration",
  "author": {
    "name": "Your Name",
    "url": "https://github.com/yourname"
  },
  "keywords": ["example", "demo"],
  "commands": ["./commands/example.md"],
  "agents": ["./agents/example-agent.md"]
}
```

## 版とリリース

版数の付け方（セマンティックバージョニングと接尾辞）、正式版のリリースと開発版のデプロイ、版を上げるときの手順、
版数を書いた箇所は [versioning-and-distribution.md](versioning-and-distribution.md) にあります
（版数の扱いの正本）。

## 根の scripts/ の依存

リポジトリの根の `scripts/`（検査と CI の道具）は、配るプラグインと別の依存を持ちます。

- **依存は根の `pyproject.toml`（`[project.optional-dependencies]` のグループ）と `uv.lock` の 1 組で固定し、`require` が根の環境へ起動し直す。**
  パッケージをプラグインへ同梱する案と、スクリプトごとに PEP 723 で宣言する案は採りません。同梱はバイナリをアーキテクチャと Python の版ごとに要し、
  PEP 723 はライブラリのモジュールを読むエントリポイントのすべてに同じ宣言が要り、版が食い違うためです
- **汎用の処理は自作せず、外部ライブラリを `scripts/lib/` の包みの 1 か所から呼ぶ。** 包みはライブラリの振る舞いとこのリポジトリの約束の差
  （日本語のエラーの文・表の `\|` の逃がし・版の形）を吸収します。包みとライブラリは `md.py`（markdown-it-py）・`mdtable.py`（tabulate）・
  `schema.py`（pydantic）・`procs.py`（psutil）・`shparse.py`（tree-sitter-bash）・`versions.py`（semver）・`pathmatch.py`（pathspec）・
  `yamlio.py`（ruamel.yaml）です
- **`require()` は複数のグループを 1 回で入れる（`require("md", "versions")`）。** 1 回の起動し直しで 1 つのグループしか入らないと、2 つ目の
  `require` が起動し直した後なのに import できないとみなして止まるためです。`scripts/check-script-structure.py` の `require-groups` が、
  エントリポイントから届く依存のグループを `require` が並べているかを見ます

## 依存の更新

このリポジトリの依存（すべての lock・GitHub Actions・外部 CLI）は、公開から 7 日たった最新の安定版に保ちます。規則・7 日・固定の理由の値の正本は
[.github/renovate.json](../.github/renovate.json) です。

- **lock の遅れは Renovate が 1 件の Issue（依存の一覧）に知らせ、人がチェックを入れた更新だけを lock ごとに 1 本の PR で上げる。**
  Renovate は `.github/workflows/renovate.yml` が週 1 回と手動でだけ動かし、PR では走りません。Renovate の版も公開から 7 日たったものに限ります
- **Renovate の PR は、`renovate-gate.yml` が既定ブランチの検証器（`scripts/plugin-deps.py renovate-gate`）で、lock の作り直しの成否
  （`renovate/artifacts`）を Renovate の App が書いたかまで確かめ、commit status `ndf/renovate-gate` を付けてから merge queue に入れる。**
  PR の中で動く検査に置くと、関門の条件も検証器も PR の中で書き換えられるためです。この status は必須のチェックではなく、成功でなくても GitHub はマージを止めないので、
  マージする人が成功を確かめてから入れます
- **既知の脆弱性と解いてよくなった固定は、週 1 回の `deps-weekly.yml`（`plugin-deps.py report`）が別の 1 件の Issue に知らせる。**
  知らせが 0 行なら Issue を閉じます

## ドキュメント要件

各プラグインに必要なドキュメント:
- README.md: プラグインの概要、インストール方法、使用方法
- 各機能の説明とサンプルコード
- トラブルシューティングガイド
- 必要な環境変数や認証情報の説明

## 新しいプラグインの追加

1. **既存プラグインを参考に構造を理解**
   ```bash
   ls -la plugins/ndf/
   cat plugins/ndf/.claude-plugin/plugin.json
   ```

2. **ディレクトリ構造を作成**
   ```bash
   mkdir -p plugins/{plugin-name}/{.claude-plugin,.codex-plugin,commands,agents,skills,manifests,hooks}
   ```

   使わないディレクトリは作らなくて構いません。Skill を配らないなら `skills/` と
   `manifests/`、hook が無いなら `hooks/` は不要です。

3. **plugin.jsonを作成** - 必須フィールドをすべて含める

4. **プラグインコンテンツを実装** - スキル、コマンド、エージェントを追加

5. **marketplace.jsonに登録**

6. **ドキュメント作成** - README.md、使用例、トラブルシューティング

7. **テスト** - ローカルでプラグインをテスト

8. **コミット & PR作成**
   ```bash
   git checkout -b feature/add-{plugin-name}
   git add .
   git commit -m "Add {plugin-name} plugin"
   git push origin feature/add-{plugin-name}
   ```

## 既存プラグインの更新

1. 現在の状態を確認（plugin.json、README.md）
2. 変更を実施
3. plugin.jsonのバージョンをインクリメント
4. ドキュメント更新
5. テスト
6. コミット & PR作成

利用者が過去の版へ戻る手順は
[versioning-and-distribution.md の「利用者が過去の版へ戻る」](versioning-and-distribution.md#利用者が過去の版へ戻る)
にあります。

## 既存プラグインへ Skill を足す

NDF（`plugins/ndf/`）へ Skill を 1 個足すときに触る箇所は 15 あります。**チェックは食い違いを
指摘しますが、直す順序と、チェックが見ない箇所は教えません。** 表の上から順に進めます。
frontmatter と命名の書き方は [AUTHORING.md](../plugins/ndf/skills/AUTHORING.md) にあります。

**生成物の一致は `build-runtime-plugins.sh --check` だけが見ます。** `validate-runtime-plugins.sh` は
見ないため、両方を実行します。

| # | 触る箇所 | 書く値 | 取りこぼしを拾うチェック |
| ---: | --- | --- | --- |
| 1 | `plugins/ndf/skills/<名前>/SKILL.md` | 実体 | `check-skill-frontmatter.py`（形だけ） |
| 2 | `plugins/ndf/manifests/skills.json` | 行を 1 つ足し、`runtimes` に配るランタイムを並べる | `validate-runtime-plugins.sh`（どの manifest にも無いときだけ。配る先は判断） |
| 3 | `plugins/ndf/.codex-plugin/plugin.json` の `skills` 配列（Claude Code は `skills/` をすべて読むため配列を持たない） | `./skills/<名前>`（`ndf manifests render` が `manifests/skills.json` から作る） | `validate-runtime-plugins.sh` |
| 4 | `bash scripts/build-runtime-plugins.sh` の生成物 | `skills/<名前>/agents/openai.yaml`（`disable-model-invocation: true` のとき）をコミット | `build-runtime-plugins.sh --check` |
| 5 | `README.md` の概要「公開Skills」とプラグイン一覧表の `ndf` 行（2 行） | `Claude Code向け core 45個` の形で 2 ランタイム | `check-doc-staleness.py` |
| 6 | `README.md` の「元Skills（N個）」 | 実体の数 | `check-doc-staleness.py` |
| 7 | `README.md` のカテゴリ内訳 | `- 運用 (2): skill-stats, statusline` の形。名前と括弧の数 | `check-doc-staleness.py`（合計だけ。どのカテゴリに入れるかは判断） |
| 8 | `plugins/ndf/README.md` の導入先のランタイムの表 2 行 | `\| Claude Code \| 45 個 \|` の形 | `check-doc-staleness.py` |
| 9 | `plugins/ndf/README.md` のレイアウト図 | `唯一の実体（45 個）` | `check-doc-staleness.py` |
| 10 | `plugin.json` 2 本（claude・codex）の `description` | `45 focused NDF skills` の形 | `validate-runtime-plugins.sh` |
| 11 | `.claude-plugin/marketplace.json` の `ndf` の `description` | 10 と同じ形（Claude Code の数） | `validate-runtime-plugins.sh` |
| 12 | `plugins/ndf/README.md` の「Codex の暗黙起動抑止」の数と表 | `disable-model-invocation: true` のときだけ | **拾わない** |

**数の形は 3 通りあります。** `README.md` は `core 45個`（空白なし）、`plugins/ndf/README.md` は
`45 個`、`plugin.json` は `45 focused NDF skills` です。数だけを機械的に置き換えると、どれかに
当たりません。数はランタイムごとに `manifests/skills.json` の行から決めます。

```bash
for r in claude codex; do
  printf '%s ' "$r"; jq --arg r "$r" '[.skills[] | select(.runtimes | index($r))] | length' plugins/ndf/manifests/skills.json
done
ls -d plugins/ndf/skills/*/ | wc -l   # 実体の数（6・9）
```

最後に次を実行し、すべて終了コード 0 で終わることを確かめます。

```bash
bash scripts/build-runtime-plugins.sh --check
bash scripts/validate-runtime-plugins.sh
python3 scripts/check-doc-line-limit.py --root .
python3 scripts/check-doc-staleness.py --root .
python3 scripts/check-skill-frontmatter.py
uv run --with pytest --with pytest-xdist pytest scripts/tests -q -n auto
```

## 既存プラグインの削除

1. `.claude-plugin/marketplace.json` から該当プラグインの項目を削除
2. 必要ならプラグインディレクトリを削除
   ```bash
   rm -rf plugins/{plugin-name}
   ```
3. 作業ブランチでコミットし、`develop` 宛の Pull Request を作成（`main` / `develop` へ直接
   push しない。規則は [AGENTS.md](../AGENTS.md) の「Git運用ルール」）
   ```bash
   git checkout -b feature/remove-{plugin-name}
   git add .claude-plugin/marketplace.json plugins/{plugin-name}
   git commit -m "Update: {plugin-name} をマーケットプレイスから外す"
   git push origin feature/remove-{plugin-name}
   gh pr create --base develop
   ```

## 検証とテスト

### ローカルテスト

**ローカルのディレクトリをマーケットプレイスとして追加しない。** `marketplace.json` の `name`
がリポジトリと同じであるため、追加すると**利用者のグローバルな取得元がそのディレクトリへ
上書きされる**（`--scope local` を指定しても起きる）。続けて `marketplace remove` すると
clone と導入記録まで消える。

手元で確かめる手段は次のとおり。

```bash
# Claude Code: 1 つのプラグインをディレクトリから読み込む
claude --plugin-dir plugins/ndf
```

**通常の取得経路で確かめたい場合は、開発版のチャネル（`develop`）へ出す。** 版数へ
`-dev.<連番>` を付けて公開し、検証に参加する利用者が `#develop` を付けた登録で取得します。
常用する利用者は `main` を見ているため、この公開では届きません（[versioning-and-distribution.md](versioning-and-distribution.md) の
「開発版を試す」）。

### Runtime plugin 検証

プラグインを変更した場合は、以下を実行します。

```bash
bash scripts/build-runtime-plugins.sh
bash scripts/validate-runtime-plugins.sh
python3 scripts/check-doc-line-limit.py --root .
```

マーケットプレイスの定義は Claude Code でもチェックします。

```bash
claude plugin validate .
```

**`path` は必須の位置引数である。** 省くと `error: missing required argument 'path'` で
終了コード 1 になる（Claude Code 2.1.261 で実測、2.1.300 でも同じ文言）。マーケットプレイスの根で `.` を渡すと
`marketplace.json` と各プラグインの定義をチェックし、終了コード 0 で終わる。`policy` と
`interface` は Claude Code が読み込み時に無視するため未知フィールドの警告が出るが、
**警告は終了コードを変えない**。合否は終了コードで見る。

実ランタイムのインストール経路を Docker コンテナ内で確かめる smoke test の手順は
[tests/runtime-smoke/README.md](../tests/runtime-smoke/README.md) にあります。

`scripts/` 自体を変更した場合は、そのチェックのテストも実行します。

```bash
uv run --with pytest --with pytest-xdist pytest scripts/tests -q -n auto
```

`--with pytest` を省くと `Failed to spawn: pytest` で終わります。`-n auto` は `pytest-xdist` の指定で、コア数だけ並列に回します（`--with pytest-xdist` を省くと `-n` を解釈できずに終わります）。リポジトリの根に uv の
対象プロジェクト（`pyproject.toml`）が無く、`pytest` が環境にも入っていないためです。
`plugins/ndf/skills/*/tests/` の既存のテストも同じ形で実行します。

### テストを削る基準

全体テスト（`.ndf/project.json` の `test.suites` の全部）は手元で 180 秒以内に終わる大きさに保つ。テストの数がそのまま全体テストの長さと保守の費用になるため、守る振る舞いを別のテストが確かめているテストは残さない。次のどれかに当たるテストは消すか、1 件にまとめる。

| # | 基準 | 例 |
| --- | --- | --- |
| 1 | 重複: 同じ経路を、別の名前で同じ入力から確かめている | 同じ CLI を同じ引数で起動し、同じ終了コードを見るテストが 2 件ある |
| 2 | 消えた機能の残骸: 廃止した機能・オプションを確かめている | 外した副命令が「無い」ことだけを確かめる |
| 3 | `.md` の文言の固定 | Skill の本文に決まった文があるかを照合する |
| 4 | 実装の細部の固定: 内部の関数名・呼び出しの回数・中間の値を固定し、利用者に見える振る舞いを確かめていない | 判定は NDF の `tdd-cycle` の `references/test-quality.md` の「判定の基準」に従う |
| 5 | 総当たり: 1 つの振る舞いを、全テンプレート・全組み合わせで確かめている | 代表は「分岐ごとに 1 つ・境界の両側」で選び、残りを消す |
| 6 | suite・CI のジョブが既に走らせる検査を、テストの中でもう一度走らせる | `script-structure` の suite と同じ検査を、テストがリポジトリ全体へ流す |

消す・まとめるときは、1 件ごとに、当たった基準の番号と、守っていた振る舞いを今後どのテストが守るか（守らなくてよいならその理由）を PR から追える形で残す。落ちるから消すのは基準に当たらない。

遅いテストを速くするときは、確かめる振る舞いを弱めずに次の 6 つの手段を使う。テストを速くするためにテストの対象のコードを変えない。例外は 6 つ目の起動の短縮だけで、利用者から見える振る舞い（引数・標準出力・結果 JSON・終了コード・書くファイル）を変えない変更に限る。

- 待ちの値を、対象のコードが既に持つ環境変数で縮める
- 1 つの CLI の配線（引数・終了コード・結果 JSON）は代表の数件の起動で確かめ、分岐はプロセスの中で関数を呼んで確かめる（10 系の [`plugins/ndf/scripts/tests/inproc.py`](https://github.com/devbasex/ai-plugins/blob/30f9608fda36c712afac43fc3893ac6c038a0145/plugins/ndf/scripts/tests/inproc.py)）。スクリプトの起動だけで 1 件 0.2〜0.4 秒かかる
- git のリポジトリのような重い準備は、プロセスごとに 1 度作って複製する
- テストヘルパーの固定の待ちを縮める。偽の HTTP サーバーは `serve_forever(poll_interval=0.01)` で回す。既定の 0.5 秒では、後始末の `shutdown()` が 1 件ごとに 0.5 秒待つ
- プロセスの中で走るテストの待ちの間隔を、テストの側で差し替える。耐久ワークフローの問い合わせの間隔は 10 系の [`plugins/ndf/scripts/tests/conftest.py`](https://github.com/devbasex/ai-plugins/blob/30f9608fda36c712afac43fc3893ac6c038a0145/plugins/ndf/scripts/tests/conftest.py) のフィクスチャが縮める。上限の設定（`contracts/limits/`）は変えない
- テストの対象のスクリプトの起動を縮める。その起動で使わないサードパーティのライブラリ（`markdown_it`・`tabulate`・`filelock` など）は、使う関数の中で import する

テストが起こした子孫のプロセスは、pytest が SIGTERM で止められたときと終わったときに、根の `conftest.py` が読み込む `scripts/pytest_child_cleanup.py` が止める。テストの中で止め忘れても次のテストへ持ち越さないが、テストは自分で起こしたプロセスを自分で止める。

ローカル hook は任意で導入できます。

```bash
bash scripts/install-dev-hooks.sh
```

### 検証チェックリスト

- [ ] marketplace.jsonが正しい形式
- [ ] 各plugin.jsonが必須フィールドを含む
- [ ] バージョン番号が適切
- [ ] ドキュメントが完全
- [ ] 機密情報が含まれていない
- [ ] プラグインが正常にインストールできる
- [ ] 各機能が動作する

## トラブルシューティング

**Q: marketplace.jsonが認識されない**
- `.claude-plugin/marketplace.json`の配置を確認
- JSON形式の検証

**Q: プラグインがインストールできない**
- plugin.jsonの必須フィールドを確認
- パスが正しいか確認（相対パス）

**Q: バージョン更新が反映されない**
- `plugins/<名前>/.claude-plugin/plugin.json` の `version` を更新（**版を持つのはここだけ**。
  `marketplace.json` に `version` フィールドは置かない）
- 版数を書いた説明文書の記載（`description` の `(vX.Y.Z)`）を揃える。これは読み手向けの記載で、取得する版は
  変えない。その版の変化と移行の手順は実装の PR の本文の `## 利用者向けの変化` と `## 移行の手順` へ書き
  （版上げの PR の本文と GitHub Release に載る）、プラグインの README には版ごとの更新の節を置かない
  （README は [GitHub Releases の一覧](https://github.com/devbasex/ai-plugins/releases) を参照する「`## 更新情報`」の節だけを持つ）
- 取得元が自動更新されるとは限らない。利用者側で `claude plugin marketplace update` を実行する
- Claude Codeを再起動

## 参考リンク

- [Claude Code公式ドキュメント](https://docs.claude.com/en/docs/claude-code)
- [プラグインマーケットプレイス](https://code.claude.com/docs/ja/plugin-marketplaces)
- [プラグインスキル](https://docs.claude.com/en/docs/claude-code/skills)
- [MCP仕様](https://modelcontextprotocol.io)
