# 設定ファイルの書き方

worktree 運用の仕組みは、リポジトリごとの差を `.ndf/worktree.json` から読む。
**このファイルが無いリポジトリでは、すべての仕組みが何もせずに終わる。**

定義は [`../schemas/worktree.schema.json`](../schemas/worktree.schema.json) にある。
`$schema` を書いておくと編集時に補完が効く。読み取り側はこの項目を参照しない。

**目次:** [この文書が受け取る値](#この文書が受け取る値) / [作る](#作る) / [最小の設定](#最小の設定) / [ツールが書き換えるファイルを追跡しているリポジトリ](#ツールが書き換えるファイルを追跡しているリポジトリ) / [ブランチ名とブランチ戦略](#ブランチ名とブランチ戦略) / [取得と送信に使うリモートの名前](#取得と送信に使うリモートの名前) / [メインディレクトリのブランチを稼働中の worktree へ追従させる](#メインディレクトリのブランチを稼働中の-worktree-へ追従させる) / [ローカル環境を持つリポジトリ](#ローカル環境を持つリポジトリ) / [依存物を worktree へ用意するリポジトリ](#依存物を-worktree-へ用意するリポジトリ) / [テスト実行を分けるリポジトリ](#テスト実行を分けるリポジトリ) / [共用のストアを持つ](#共用のストアを持つ) / [機械ごとに違う値は個人設定へ書く](#機械ごとに違う値は個人設定へ書く) / [確かめる](#確かめる) / [互換性の規則](#互換性の規則)

## この文書が受け取る値

| 変数 | 値 | 決め方 |
| --- | --- | --- |
| `$main_dir` | メインディレクトリの絶対パス | [SKILL.md](../SKILL.md) の手順 1 |

**`ndf` のコマンドは 1 回の Bash の呼び出しで 1 つだけ打つ。** 2 つ以上をつなぐと hook が止める。ブロックに並ぶ `ndf` の行は 1 行ずつ打ち、シェルの変数（`$WT` など）は呼び出しをまたぐと消えるため、絶対パスをそのまま書く。

## 作る

```bash
ndf worktree init
```

`/ndf:worktree` を起動すると、手順 0 としてこれが走る。既にあるファイルは上書きしない。

## 最小の設定

編集時の案内だけを使うなら、これで足りる。手で書くなら次の内容になる。

```json
{
  "$schema": "https://raw.githubusercontent.com/devbasex/ai-plugins/main/plugins/ndf/skills/worktree/schemas/worktree.schema.json",
  "version": 1
}
```

`version` だけを書くと、案内を出さないパスは組み込みの既定を使う。

| パス | 扱う内容 |
| --- | --- |
| `issues/` | 計画と仕様の草案 |
| `docs/` | リポジトリ知識 |
| `.claude/` `.codex/` `.kiro/` `.agents/` | 各ランタイムの設定 |
| `.serena/` | コードインテリジェンスの設定と索引 |
| `.ndf/` | この設定ファイル |
| `.gitignore` | git の無視の設定 |

差し替えるときは `guard.allow_paths` を書く。**空の配列は「何も許可しない」という
指定になる**（既定へは戻らない）。

```json
{
  "version": 1,
  "guard": { "allow_paths": ["issues/", "notes/", ".gitignore"] }
}
```

## ツールが書き換えるファイルを追跡しているリポジトリ

CLI が起動したツール（Serena MCP など）は、利用者の操作なしに worktree の中のファイルを書き換える。
このパスを「ツールのパス」と呼び、cross-review・cross-refactoring・`pr` の手順は検査とコミットの
対象から外す。既定は `.serena/project.yml` と `.serena/serena_config.yml` の 2 つである。

| 工程 | 扱い |
| --- | --- |
| cross-review のレビュー worktree・cross-refactoring の書き込み用の作業ディレクトリ | 作った後に `git update-index --skip-worktree` を掛ける。HEAD を動かす前に外して HEAD の内容へ戻し、動かした後に掛け直す |
| ラウンドの開始・同期の前の検査 | ツールのパスの変更だけでは止まらない。外したパスを `↷ ツールのパスを検査から外した:` の 1 行で出す |
| push の直前 | 送るコミットにツールのパスがあれば push しない（追跡対象外のツールのパスは `.gitignore` へ入れる） |
| `pr` のコミット | ツールのパスを `git add` に含めない（ファイルの中身は残す）。意図した変更なら、そのパスを名指しして `git add` する |

足すときは `tool_paths.add`、既定から外すときは `tool_paths.remove` を書く。末尾が `/` の項目は
前方一致、それ以外は完全一致である。読むのは検査する worktree の直下のこのファイルだけで、
レビュー worktree では Pull Request の head の設定になる。`tool_paths` があるのに読めない
（JSON が壊れている・`version` が 1 でない・型が違う）ときは、既定へ戻さずに止まる。

```json
{
  "version": 1,
  "tool_paths": { "add": [".idea/workspace.xml"], "remove": [".serena/project.yml"] }
}
```

## ブランチ名とブランチ戦略

`.ndf/worktree.json` はブランチ名を持たない。ベースブランチ・本番ブランチ・スプリントの起点・本番へのリリース方式・
レビューの単位は、ブランチ戦略の設定（`.ndf/project.json` の `branch_strategy`）の 1 か所にある。
**このセクションは人もエージェントも手で書かない。** 作る・変える・移す・消すのは
`ndf project branch-strategy` だけで、手順は `development-workflow` の
`references/project-analysis.md` の「ブランチ戦略の設定」にある。

worktree の仕組みが読む値は次のとおりである。

| セクションのキー | 使う場面 |
| --- | --- |
| `branches.base` | `follow_branch: true` のときのメインディレクトリの追従先。スプリントの PR のマージ先 |
| `branches.production` | 本番ブランチ（承認を求める対象）。ベースブランチを流用しない |
| `sprint.start` | `ndf worktree create` の既定の起点（`base` ならベースブランチ、`production` なら本番ブランチ） |
| `reviews` | PR の種類ごとに掛けるレビュー（下の「レビューの単位」） |

- セクションが無い・スキーマに落ちる・旧い設定のキーが残るときは、読む側が理由（ファイル・キーの位置・打つコマンド）を
  出して止まる。既定ブランチへは落ちない
- 設定の名前が origin にもローカルにも無いときも、既定ブランチへは落ちず、解決が失敗する。落とすと、開発の変更が
  正式版から分岐したまま進む
- 変えた設定は、それから始めるスプリントにだけ効く。動いているスプリントは、開始時に目録（`sprint.json`）の
  `ブランチ戦略` へ書いたセクションの全体のまま進む
- スプリントに属さないリリース（並列開発計画のまとめたリリース・`ndf route render release`）は、本番ブランチの先頭
  （`origin/<本番ブランチ>`）の設定で組む。ベースブランチの Pull Request だけではリリースの範囲の決め方を変えられない
- 既存のリポジトリの使い方から案を作る・設定と実際の使い方のずれを見るときは `ndf project branch-strategy measure` を打つ
  （`development-workflow` の `references/project-analysis.md` の「ブランチ戦略の設定」）

### レビューの単位

どの PR に何のレビューを掛けるかは、セクションの `reviews` が PR の種類ごとに持つ。書いていない種類は既定値で動く。

| キー | 値 | 意味 |
| --- | --- | --- |
| `reviews.<種類>` | `impl`（実装 PR）・`sprint`（スプリントの PR）・`release`（リリースブランチの PR）・`design`（設計 PR）・`spec`（確定仕様化の PR） | PR の種類 |
| `reviews.<種類>.checks` | `cross-refactoring`・`cross-review`・`behavior`（振る舞いの確認）の重複の無い並び | 掛けるレビュー。ステップは常にリファクタリング → cross-review → 振る舞いの確認の順に置く |
| `reviews.<種類>.diff` | `pr`（PR の差分全体）・`unchecked`（未検査の差分）・`resolution`（衝突の解消の差分）・`none`（掛けない） | 対象の差分 |

`release` の行は、リリース方式（`release_strategy`）が `release_branch` のときだけ持てる。
書いていない種類の既定値は、課題のまとまりの記録（並列開発計画のレーンのまとまり）の有無で決まる。

| 種類 | まとまりの記録あり | まとまりの記録なし |
| --- | --- | --- |
| `impl` | `cross-review` / `pr` | 掛けない |
| `sprint` | `cross-refactoring`・`behavior` / `unchecked` | 3 つすべて / `unchecked` |
| `release` | 掛けない | 掛けない |
| `design` | `cross-review` / `pr` | `cross-review` / `pr` |
| `spec` | 掛けない | 掛けない |

成り立たない組み合わせは、セクションを書く前の検査（`ndf project branch-strategy`）と読む側（`ndf progress new`・`ndf project check`）が
直すキーと理由を 1 件 1 行で出して止める。

- `diff` が `none` なのに `checks` がある・`none` 以外なのに `checks` が空
- 実装の差分がどの PR でも cross-review されない。実装の差分を覆うのは `impl` の `pr`・`sprint` の `unchecked`・
  `release` の `pr` の 3 つで、`release` の `resolution` は衝突の解消の差分しか見ないため数えない
- 書いていない種類の既定値が、書いた行と同じ実装の差分を cross-review する（同じ差分を 2 回レビューする）

リファクタリングを止める条件（差分が文書のファイルだけ・テストを確かめる手段の無いリポジトリ・`workflow.stages` で無効にしたリポジトリ・リファクタリングの無いモード）は設定より先に効き、
`cross-refactoring` を選んでも外れる。リリースブランチの PR のレビューは、開発版のデプロイのプランが承認資料より前に
掛ける（`release` の `references/release-steps.md`）。

## 取得と送信に使うリモートの名前

NDF が取得・検証・差分の基準・送信に使う git のリモートの名前は `remote` に書く。書かなければ git の既定と同じ
`origin` を使う。フォークを `origin`、統合先を `upstream` に置く運用では、統合先を書く。

```json
{
  "version": 1,
  "remote": "upstream"
}
```

`-` で始まる名前は受けない。個人設定（`worktree.local.json`）の `remote` は反映しない（下の「機械ごとに違う値は個人設定へ書く」）。

## メインディレクトリのブランチを稼働中の worktree へ追従させる

**セッション開始 hook は、既定ではメインディレクトリの HEAD を動かさない。** 並列に動く
エージェントのどれが開始・再開しても、他の担当が読んでいるメインディレクトリの内容が入れ替わらない
ためである。1 人が 1 つの worktree で作業し、メインディレクトリを開いたエディタでその内容を見たい
ときは `follow_branch` を書く。

```json
{
  "version": 1,
  "follow_branch": true
}
```

| 項目 | 型 | 既定 | 意味 |
| --- | --- | --- | --- |
| `follow_branch` | boolean | `false` | `true` のときだけ、セッション開始 hook がメインディレクトリを稼働中の worktree へ追従させる。真偽値以外（`"true"` / `1` / `null`）は `false` と同じ |

有効にしたときの追従先は [SKILL.md](../SKILL.md) の「メインディレクトリのブランチ」にある。
worktree が 1 つならそのブランチのコミットへ、0 個または複数ならブランチ戦略の設定の `branches.base` へ
detached HEAD で合わせる（設定を読めなければ追従しない）。メインディレクトリに未コミットの変更があるときは追従しない。

## ローカル環境を持つリポジトリ

画面を触って動作を確かめるサービス一式があるなら、`localenv` を足す。

```json
{
  "version": 1,
  "localenv": {
    "kind": "compose",
    "layout": "indirect",
    "compose_files": ["docker-compose.dev.yml"],
    "app_service": "app",
    "src_target": "/src",
    "copy_from_main": ["vendor", "node_modules", "public/build", ".env"],
    "copy_as_real": ["vendor/composer"],
    "build_before_aim": ["npm ci", "npm run build"],
    "reload_signal": { "process": "php-fpm", "signal": "USR2" },
    "branch_probe": "curl -sI http://localhost/ | sed -n 's/^x-worktree: //p'",
    "isolated_services": ["app", "nginx"],
    "isolate_when": ["database/migrations/**", "docker/**", "docker-compose*.yml", "Dockerfile*"],
    "healthcheck": "curl -sf http://localhost/health"
  }
}
```

### 項目の決め方

| 項目 | 決め方 |
| --- | --- |
| `kind` | `compose` 以外は未対応。書かなければ `localenv` の仕組みは動かない |
| `layout` | コンテナ内のコードの置かれ方。[`local-environment.md`](local-environment.md) の「型を見分ける」で判定する |
| `src_target` | コンテナ内でコードが置かれる位置。`layout` が `indirect` のとき要る |
| `copy_from_main` | 追跡されないが動作に要るもの。依存物・ビルド成果物・環境ファイル |
| `copy_as_real` | `copy_from_main` の中で、実行中に書き換えられるもの。ハードリンクだとメインディレクトリ側も変わる |
| `branch_probe` | ローカル環境に載っているブランチ名を**標準出力へ 1 行で**返すコマンド。応答ヘッダやログへブランチ名を出す仕掛けを入れて読む |
| `isolate_when` | 分離モードを促す変更パス。シェルのパターンで書く。`*` はパス区切りも越える |
| `healthcheck` | 検証が通ったときだけ実行される。終了コードがそのまま返る |

`branch_probe` は**検証の要になる**。返す値が worktree のブランチ名と一致するかで、
ローカル環境に載っているコードを判定する。値を返せないとき（ローカル環境が動いていない、仕掛けが
入っていない）は「未起動または適用外」として扱われ、「不一致」とは区別される。

## 依存物を worktree へ用意するリポジトリ

pre-commit やテストが `vendor/`・`node_modules/`・`.env` などの追跡されないファイルを使うなら、`deps` を足す。
NDF が worktree を作った直後に、`copy_from_main`・`copy_as_real`・`run` の順に用意する（`ndf worktree deps`）。

```json
{
  "version": 1,
  "deps": {
    "copy_from_main": ["vendor", "node_modules"],
    "copy_as_real": [".env", "vendor/composer/autoload_real.php"],
    "run": ["uv sync --frozen"]
  }
}
```

| 項目 | 決め方 |
| --- | --- |
| `copy_from_main` | メインディレクトリからハードリンクで複製するパス（使えない配置では実体で複製する）。**worktree の中でその場で書き換えないパスだけを置く。** 書き換えるとメインディレクトリの同じファイルも変わる |
| `copy_as_real` | 実体で複製するパス。worktree の中で書き換えるもの（`.env`・自動読み込みの生成物）を置く。`copy_from_main` の内側を指してよい |
| `run` | 複製の後に、worktree を作業ディレクトリにして `sh -c` で順に走らせるコマンド。1 つでも 0 以外なら止まる |

- パスは worktree の根からの相対パスで書く。`..` と絶対パスは断る
- **複製元がメインディレクトリに無ければ失敗にする。** 依存物が無いまま「済み」と出すと、依存物に頼る検査が黙って飛ぶ
- 依存物は git が無視するパスに置く。用意の前後で `git status --porcelain` が変わると失敗にする。`run` が lock
  ファイルを書き換えた場合も同じである
- `run` がハードリンクで複製したファイルをその場で書き換えると失敗にする（そのパスは `copy_as_real` へ移す）
- **`deps` は個人設定から反映しない。** 走らせるコマンドは、レビューを通る共有設定に書いたものだけである
- `deps` が無いか空なら、worktree を作る処理は今までと同じ動きをする
- 設定が JSON として読めない・`deps` が object でない・3 つの項目が文字列の配列でないときは、何もせずに
  設定のファイルと誤りの箇所を出して終了コード 3 で終わる

NDF は依存の用意の設定を推測で書かない。同じリポジトリでも、使う人の環境で正しい手段（`composer install` が
使えるか、メインディレクトリから複製するか）が変わるためである。

## テスト実行を分けるリポジトリ

worktree ごとにテスト環境を立てるなら、`testenv` を足す。

```json
{
  "version": 1,
  "testenv": {
    "port_band": [20000, 29999],
    "port_roles": { "http": 0, "db": 1, "mail": 2, "object": 4, "search": 6 },
    "profiles": { "core": ["app", "mysql"], "browser": ["app", "mysql", "nginx"] },
    "shared_network": "",
    "discard_volumes": true,
    "golden_tag_paths": ["database/migrations", "database/seeders"],
    "golden_volumes": { "sail-mysql": "ndf-golden-mysql" },
    "test_kinds": {
      "pure":     { "select": "...", "run": "..." },
      "stateful": { "select": "...", "run": "...", "skip_reset": { "TEST_SKIP_MIGRATE_FRESH": "true" } },
      "browser":  { "run": "...", "base_url_env": "PWK_BASE_URL", "port_role": "http", "out_env": "PWK_OUT_DIR" }
    },
    "expose": {
      "enabled": false,
      "public_tag": "golden-public",
      "base_domain": "",
      "ttl": "8h",
      "open_command": "<公開の口を開けるコマンド>",
      "close_command": "<公開の口を閉じるコマンド>"
    }
  }
}
```

| 項目 | 決め方 |
| --- | --- |
| `port_band` | 他の用途と重ならない帯。スロット 1 つあたり 20 番を使う |
| `port_roles` | 役割ごとの番号。ポートは `帯の下限 + スロット*20 + 役割番号` |
| `discard_volumes` | `false` のとき、`ndf worktree testenv down` がテスト環境のボリュームを残す。**無しと `true` では消し、消えたデータは戻せない。** 作り直せないデータを持つプロジェクトは `false` を書く。真偽値以外の値は残す側に倒す。メインディレクトリの設定を読む |
| `golden_tag_paths` | データ構造を定める資産。**内容が同じなら基準を焼き直さない** |
| `test_kinds` | 種類ごとの選別と実行。**書かなければテスト実行の仕組みは何もせずに終わる** |
| `skip_reset` | 初期化を抑止する環境変数。渡さないと最初のテストが全体を作り直す構成がある |
| `port_role` | エントリポイントの URL を組み立てるときに使う `port_roles` の役割名。既定は `http` |
| `service` | その種類のテストを走らせるコンテナのサービス名。書くと、走らせる前にそのコンテナが worktree を見ているかを確かめ、見ていなければ走らせずに 1 で終わる（[test-execution.md](test-execution.md) の到達の確認） |
| `expose.enabled` | **既定は無効。** マスク済みデータが整い、明示的に有効化したときだけ公開する |
| `expose.open_command` | 公開のエンドポイントを開けるコマンド。**設定が無ければ公開しない。** `NDF_EXPOSE_URL` / `NDF_EXPOSE_HOST` / `NDF_EXPOSE_ENVIRONMENT` / `NDF_EXPOSE_SLOT` が渡る |

### 共用のストアを持つ

DB とキャッシュを worktree の数によらず 1 組にするなら、`testenv` に `shared_store` を足す。使い方と利用先が直すことは [`test-execution.md`](test-execution.md) の「共用のストアを使うテスト」にある。

```json
"shared_store": {
  "project": "example-store",
  "compose_files": ["docker/compose.store.yml"],
  "services": ["mysql", "valkey"],
  "prefix_env": "TEST_DB_PREFIX",
  "drop_command": "sh scripts/drop-test-data.sh"
}
```

| 項目 | 必須 | 決め方 |
| --- | --- | --- |
| `project` | 必須 | 共用のストアの compose プロジェクトの名前。小文字英数・`-`・`_` だけで、`<リポジトリ>-wt-` で始めない（worktree の環境名と重なるため） |
| `compose_files` | 必須 | 共用のストアの定義。メインディレクトリからの相対パスで、メインディレクトリの外と symlink は指せない |
| `services` | 必須 | 動いていなければテストを止めるサービス（1 件以上）。`shared_network` の上ではこの名前がホスト名になる |
| `prefix_env` | 必須 | テストのコマンドへデータの接頭辞を渡す環境変数の名前 |
| `drop_command` | 必須 | 1 つの接頭辞の DB とキャッシュのキーを消すコマンド。メインディレクトリで `sh -c` で打たれ、`NDF_STORE_PREFIX`・`NDF_STORE_PROJECT`・`prefix_env` の名前の変数が渡る。0 以外で終わると消せなかったとみなす。見本は `test-execution.md` にある |

**`shared_store` は共有設定にだけ書く。** `drop_command` は worktree を外すたびに人の操作なしで動く。個人設定からは重ねない（下の「上書きできる項目」）。必須の項目が欠けているか `project` が決まりに反すると、共用のモードの操作が止まる。

worktree レジストリの定義は [`../schemas/registry.schema.json`](../schemas/registry.schema.json) にある。

## 機械ごとに違う値は個人設定へ書く

ポートの帯や持ち込み物は機械ごとに違う。**共有設定を書き換えると、各自の値が差分に
載る。** 個人の値は `.ndf/worktree.local.json` へ書く。

| ファイル | 追跡 | 何を書くか |
| --- | --- | --- |
| `.ndf/worktree.json` | する | リポジトリの運用。clone した全員で同じ値のまま残る |
| `.ndf/worktree.local.json` | **しない** | 各自の機械に依存する値 |
| `.ndf/launch.json` | する | 非対話の起動で工程ごとに足す Tool・許可・MCP と、安全装置を外してよいランタイム。**承認はこのファイルに無く、各自の機械の状態の保存先に残る**ので、clone した各自が `/ndf:launch-config` で承認する。書き換えも同じ Skill で行う |

```json
{
  "version": 1,
  "testenv": { "port_band": [40000, 40999], "port_roles": { "db": 5 } },
  "localenv": { "copy_from_main": ["node_modules"] },
  "follow_branch": true
}
```

`version` は共有設定と同じく必須で、値は `1` である。追跡から外す登録は
`.ndf/.gitignore` が持ち、`ndf worktree init` が共有設定と一緒に作る。**既に
設定があるリポジトリでは作られない。** `git -C "$main_dir" check-ignore -q .ndf/worktree.local.json` が 0 以外で終われば
登録が無いので、`.ndf/.gitignore` へ `worktree.local.json` を足す。

### 上書きできる項目

| 項目 | 型 | 重ね方 |
| --- | --- | --- |
| `localenv` | オブジェクト | 共有の `localenv` へ深く併合する |
| `testenv` | オブジェクト | `expose` と `shared_store` を除いて、共有の `testenv` へ深く併合する |
| `follow_branch` | 真偽値 | 共有の値を置き換える |

**この 3 つ以外は反映しない。** `remote` / `guard` と未知の項目は、書いても共有設定の値が使われる。
ブランチ名は `.ndf/project.json` のブランチ戦略の設定にだけあり、個人設定では変えられない。個人設定は追跡されずレビューを通らないため、
リポジトリの運用を個人が変えると、手元の動作とCIの判定が食い違う。
`testenv.expose` と `testenv.shared_store` も反映しない。追跡されないファイルから、外部への公開を有効にしたり、
worktree を外すたびに動く `drop_command` を差し込んだりできる状態を作らないためである。除いた項目は
`testenv.expose`・`testenv.shared_store` の名前で `local_ignored` に出る。 **2 つを落として空になった `testenv` はセクションごと反映しない。**
空のセクションを重ねると、`testenv` を設定していないリポジトリで試験環境の仕組みが有効に変わる。

### 重ね合わせの規則

| 規則 | 内容 |
| --- | --- |
| オブジェクトは深く併合する | `port_roles` の役割を 1 つだけ変えても、他の役割は共有の値のまま残る |
| **配列は置き換える** | `copy_from_main` に `["node_modules"]` と書くと、共有の要素は残らない。継ぎ足す形にすると、共有の要素を個人が外せない |
| `null` は反映しない | 個人設定から共有のセクションを消せる形にしない。消せると、仕組みが手元でだけ黙って止まる |
| 型が合わない項目は、その項目だけ落ちる | `testenv` がオブジェクトでない・`follow_branch` が真偽値でないときは、その項目だけを無視して他は反映する |

### 読めないときの扱い

個人設定が読めない（JSON として壊れている・空・最上位が配列・`version` が `1` でない・
ディレクトリ）ときは、**共有設定だけで動く。** hook もコマンドも止まらない。
共有設定が無い・読めないときは、個人設定を使わない。

気づけるよう、置いた直後に状態を確かめる。

```bash
ndf worktree check
```

結果の `items` の `local_ignored` が、個人設定で反映しない項目の名前を出す。

## 確かめる

```bash
WT="$main_dir/.worktrees/<ブランチ名>"

# 設定が読めているか（設定かセクションが無ければ summary が適用外を示す）
ndf worktree localenv mode "$WT"

# 検証の状態（0 一致か適用外 / 1 不一致 / 3 未起動）
ndf worktree localenv verify "$WT"; echo $?
```

対象の worktree は引数で渡す。省略すると現在地が対象になる。

読めない設定（JSON として壊れている・`version` が未対応）では、どちらのコマンドも `precondition`（3）で止まり、
`summary` に読めないファイルと理由が出る。誤りに気づけるよう、置いた直後に上のコマンドで確かめる。

## 互換性の規則

`version` を上げるのは、既存の項目の意味を変えるときに限る。項目の追加では上げない。
読み取り側は知らない項目を無視する。

## 改名した旧いキーを書き換える

11.0 で改名したキーの旧い名前が残る設定を読むと、NDF は旧いキーと新しいキーを示して止まる。既定の値へは倒さない。
旧いキーと新しいキー・値の対応は改名表（`contracts/data/ndf-settings-renames.json`）の 1 つが持ち、キーの種類ごとに
書き換えるコマンドが分かれる。

- `.ndf/worktree.json` にあったブランチ戦略のキー（旧い名前は改名表にある）は、`.ndf/project.json` の
  `branch_strategy` へ移した。移すのは `ndf project branch-strategy migrate` で、手順は上の「ブランチ名とブランチ戦略」にある
- `.ndf/mvv.json` の各バージョンの確かめの記録（旧い `vet` → `validation`、その中の `verdict` → `result`・
  `at` → `checked_at`）は、次の `ndf settings migrate` が書き換える

書き換えは 2 回の実行に分ける。1 回目は差分を示すだけで、ファイルを書かない。

```bash
ndf settings migrate --root <リポジトリ>                       # 差分（JSON Patch）と差分のハッシュを示す
ndf settings migrate --root <リポジトリ> --apply <差分のハッシュ>  # 差分を承認した後に書き換える
```

`--apply` は差分を作り直し、示したハッシュと一致して、書き換えた設定がスキーマに通るときだけ書く。
差分を示した後に設定が変わると、1 バイトも書かずに止まる。利用者の設定を書き換えるため、差分を利用者に示して承認を取ってから打つ。
