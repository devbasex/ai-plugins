# 設定（.ndf/）

<!-- ndf check --write-spec が生成する。手で直さない（SSOT は各節の出典） -->

リポジトリの `.ndf/` に置く設定（人が決める設定のファイル）である。SSOT は保存先の表（`contracts/domains/ndf-files.json` の種類 `ndf_settings` の行）と設定のスキーマで、読み手は表の `keys` に無いキーを読まない。範囲のチームは git が追跡するファイル、個人は追跡しないファイルである

消した設定の項目は、改名表（`contracts/data/ndf-settings-renames.json`）が持つ。消した項目が残る設定は、読む側があれば項目の名前を示して止まる（指示書の設定は読むコマンドが無く止まらない）。消すのは `ndf settings migrate --root <リポジトリ>` で、差分を示し、承認してから `--apply <差分のハッシュ>` を付けて書く

## `.ndf/ask.json`（ask）

worktree・チーム・公開・[ask.schema.json](../../contracts/schemas/ndf-settings/ask.schema.json)。読む工程: `ndf hooks`（人への質問の hook（PreToolUse）で区分を照らすとき）

人へ問う区分（AskUserQuestion の守り）と費用の閾値

| キー | 型 | 既定値 | 取りうる値 | 必須か | 説明 |
| --- | --- | --- | --- | --- | --- |
| `$schema` | string | — | — | 任意 | 編集のときの補完に使うスキーマの位置。読み手は参照しない |
| `allow` | array of string | — | — | 任意 | 許す区分（既定は cost・irreversible・human-action・legal） |
| `cost` | object | — | — | 任意 | 費用の区分 |
| `extra` | array of object | — | — | 任意 | 足す区分 |
| `mode` | string | `"enforce"` | `"enforce"`・`"advise"`・`"off"` | 任意 | 区分の無い質問の扱い。enforce は断る、advise は案内する、off は見ない |
| `version` | integer | — | `1` | 必須 | 設定の形のバージョン。読み手は知らないバージョンを読まない |

例: `{"version": 1, "mode": "enforce", "cost": {"threshold_usd": 10}}`

## `.ndf/backlog.json`（backlog）

worktree・チーム・公開・[backlog.schema.json](../../contracts/schemas/ndf-settings/backlog.schema.json)。読む工程: `ndf issues`（棚卸しの順位を付けるときと、深さの秒の上限を決めるとき）

棚卸しの順位の設定（容量・ラベルの下限・尺度・実害の目安ほか）と品質のクォータ、深さごとの秒の上限と起動の条件

| キー | 型 | 既定値 | 取りうる値 | 必須か | 説明 |
| --- | --- | --- | --- | --- | --- |
| `$schema` | string | — | — | 任意 | 編集のときの補完に使うスキーマの位置。読み手は参照しない |
| `auto_threshold` | integer | `8` | — | 任意 | 自動で進める閾値（尺度の値） |
| `capacity` | integer | — | — | 任意 | 容量（引数の --capacity が上書きする）。無ければ容量で区切らない |
| `dependents_steps` | array of array of integer | `[[0, 1], [1, 5], [2, 8], [3, 13], [5, 20]]` | — | 任意 | [被依存の数の下限, 段階（尺度の値）] の列（下限の昇順） |
| `depths` | object | — | — | 任意 | 深さ（review・overhaul・research など）→ その深さの設定 |
| `harm_guide` | object | `{"全体": [13, 20], "機能": [5, 8], "表示": [2, 3], "なし": [1, 1]}` | — | 任意 | 実害の目安（区分 → UBV の帯 [下限, 上限]。どちらも尺度の値）。見積の ubv.impact の区分の帯を rank が確かめる。書かなければ既定の帯で、その端が尺度に無ければ帯を確かめない |
| `label_floor` | object | `{}` | — | 任意 | ラベル → 段階（尺度の値）の下限 |
| `large_min_size` | integer | — | — | 任意 | 大きな課題とみなす最小の大きさ（尺度の値）。無ければ尺度の最後から 2 番目 |
| `large_slot_ratio` | number | `0.5` | — | 任意 | 大きな課題のクォータの割合（0 以上 1 未満） |
| `margin_steps` | integer | `1` | — | 任意 | 前倒しの閾値の余白（尺度のステップの数） |
| `quality` | object | — | — | 任意 | 品質のクォータ。無ければスロットを取らない。書いたスロットの省略した項目は既定値 |
| `scale` | array of integer | `[1, 2, 3, 5, 8, 13, 20]` | — | 任意 | 尺度（2 個以上の正の整数の狭義の昇順） |
| `size_exponent` | number | `0.3` | — | 任意 | 大きさの指数 |
| `version` | integer | — | `1` | 任意 | 設定の形のバージョン。読み手は知らないバージョンを読まない |

例: `{"quality": {"label": "quality", "ratio": 0.2, "min": 1}}`
例: `{"capacity": 1, "label_floor": {"bug": 13}}`
例: `{"harm_guide": {"全体": [13, 20], "機能": [5, 8], "表示": [2, 3], "なし": [1, 1]}}`

## `.ndf/design.json`（design-settings）

worktree・チーム・内部（予告なく変えてよい）・[design-settings.schema.json](../../contracts/schemas/ndf-settings/design-settings.schema.json)。読む工程: `design の Skill`（設計書と詳細設計書を書くとき）

設計の工程が使う設定。代表のリポジトリと、詳細設計の層の名前を持つ。どちらも設計者（AI）が読み、NDF のコードは読まない

| キー | 型 | 既定値 | 取りうる値 | 必須か | 説明 |
| --- | --- | --- | --- | --- | --- |
| `$schema` | string | — | — | 任意 | エディタが読むスキーマの場所 |
| `layers` | array of string | — | — | 任意 | 詳細設計のモジュールマップと関数の仕様の表の「層」の列に書く名前。無ければ API・アプリケーション・ドメイン・インフラ を使う。設計者が読み、NDF のコードは読まない |
| `representative_repos` | object | — | — | 任意 | NDF が扱えることを保つリポジトリの種類と、設計の振る舞いを代表のリポジトリで確かめる変更のパス。設計者が読み、NDF のコードは読まない |
| `version` | integer | — | `1` | 任意 | 設定の形のバージョン |

例: `{"version": 1, "layers": ["画面", "ユースケース", "ドメイン", "ゲートウェイ"]}`

## `.ndf/estimate.json`（estimate）

worktree・チーム・公開・[estimate.schema.json](../../contracts/schemas/ndf-settings/estimate.schema.json)。読む工程: `ndf issues`（棚卸しの見積もりのとき）・`ndf refactor`（リファクタリングの予算を決めるとき）

見積もりに使う実績の保存先と、Size の基準。読み手（estimate_records.Decl）は下のほかのキー（version・$schema を含む）を知らないキーとして止める

| キー | 型 | 既定値 | 取りうる値 | 必須か | 説明 |
| --- | --- | --- | --- | --- | --- |
| `allocation_minutes` | object | — | — | 任意 | cross-refactoring の配分の 1 件あたりの分を種類ごとに上書きする。省いた種類は初期値（skills/cross-refactoring/data/allocation-defaults.json）を使う。初期値に無い種類は止める。まだ読まない（M4 で読む。配分を決める処理は M4 #3298 で入る） |
| `records_dir` | string | — | — | 任意 | 実績の記録の保存先（リポジトリの根から。絶対パスも可） |
| `scale` | array of integer | — | — | 任意 | Size の取りうる値（小さい順に並べ替えて使う）。省くか空なら 1・2・3・5・8・13・20 |
| `size_unit_seconds` | number | — | — | 任意 | Size 1 の基準の秒。省くと、実績のある課題のうち所要時間の短い 4 分の 1 の中央値（4 課題以上のとき） |

例: `{"size_unit_seconds": 60, "scale": [1, 2, 3]}`

## `.ndf/glossary.json`（glossary）

worktree・チーム・公開・[glossary.schema.json](../../contracts/schemas/ndf-settings/glossary.schema.json)。読む工程: `ndf records glossary`（用語集の生成と検査のとき）・`ndf records spec`（確定仕様化で用語を照らすとき）

用語集の SSOT と生成する文書の保存先、検査の範囲

| キー | 型 | 既定値 | 取りうる値 | 必須か | 説明 |
| --- | --- | --- | --- | --- | --- |
| `$schema` | string | — | — | 任意 | 編集のときの補完に使うスキーマの位置。読み手は参照しない |
| `check` | object | — | — | 任意 | 検査の範囲 |
| `document` | string | — | — | 任意 | 生成する索引の文書のパス |
| `document_dir` | string | — | — | 任意 | 領域ごとに分けて生成する文書の保存先 |
| `format` | string | `"json"` | `"json"` | 任意 | SSOT の形 |
| `max_lines` | integer | — | — | 任意 | 生成する文書 1 本の行数の上限 |
| `source` | string | — | — | 任意 | 用語集の SSOT のパス（リポジトリの根から） |
| `terms_dir` | string | — | — | 任意 | 語の断片（*.json。1 語 1 ファイルで、中身は SSOT の terms の 1 件と同じ形）の保存先。SSOT の語の後に名前の順で足して読む。省くと SSOT だけを読む |
| `version` | integer | — | `1` | 必須 | 設定の形のバージョン。読み手は知らないバージョンを読まない |

例: `{"version": 1, "format": "json", "source": "docs/glossary/glossary.json", "document": "docs/glossary.md"}`

## `.ndf/instructions.json`（instructions）

worktree・チーム・公開・[instructions.schema.json](../../contracts/schemas/ndf-settings/instructions.schema.json)。読む工程: `工程: 指示書の確かめ`（リリースの前に指示書の読み込みと予算を確かめるとき）

指示書（AGENTS.md・CLAUDE.md など）のファイル・読み込みの許可・リリース済みバージョンの取り出し方・予算。無ければ既定の判定だけが動く

| キー | 型 | 既定値 | 取りうる値 | 必須か | 説明 |
| --- | --- | --- | --- | --- | --- |
| `$schema` | string | — | — | 任意 | 編集のときの補完に使うスキーマの位置。読み手は参照しない |
| `budget` | object | — | — | 任意 | budget（このリポジトリの設定にある最上位のキー） |
| `decisions` | string | — | — | 任意 | 退避先の文書。指摘の文面に出す |
| `files` | array of string | — | — | 任意 | 走査する指示書の名前。/ を含まない値はファイル名の一致、含む値は根からの相対パスの一致。書くと既定の 3 つ（AGENTS.md / CLAUDE.md / KIRO.md）を置き換える |
| `imports` | object | — | — | 任意 | 許可する@インポート。キーは根からの相対パス、値は {参照先: 理由}。書けば許可の外を指摘する。{} は「許可が 1 つも無い」で、未指定とは別の値 |
| `pending_marker` | string | — | — | 任意 | バージョンが決まる前の段落の目印（例: の次のバージョンで）。空文字列は設定の不正 |
| `released` | object | — | — | 任意 | リリース済みバージョンの取り出し方。pattern は名前付きの捕捉 (?P<version>…) を 1 つ持つ |
| `version` | integer | — | `1` | 必須 | 設定の形のバージョン。読み手は知らないバージョンを読まない |

例: `{"version": 1, "files": ["AGENTS.md", "CLAUDE.md"], "budget": {"bytes": 24000}}`

## `.ndf/issue-items.json`（issue-items）

worktree・チーム・公開・[issue-items.schema.json](../../contracts/schemas/ndf-settings/issue-items.schema.json)。読む工程: `工程: 起票`（Issue の本文の項目を決めるとき）

Issue の種類ごとの記載項目（必須・該当時・不要）と水準。あれば NDF の既定の代わりに使う

| キー | 型 | 既定値 | 取りうる値 | 必須か | 説明 |
| --- | --- | --- | --- | --- | --- |
| `$schema` | string | — | — | 任意 | 編集のときの補完に使うスキーマの位置。読み手は参照しない |
| `items` | array of object | — | — | 必須 | 記載項目の並び |
| `kind_labels` | object | — | — | 任意 | 種類 → GitHub のラベルの名前 |
| `kinds` | array of string | — | — | 必須 | Issue の種類の並び |
| `last` | string | `"request"` | — | 任意 | 書き手が書くセクションの最後に置く項目の id |
| `record_headings` | array of string | — | — | 任意 | 工程が足すセクションの見出しの語 |
| `version` | integer | — | `1` | 必須 | 設定の形のバージョン。読み手は知らないバージョンを読まない |

例: `{"version": 1, "kinds": ["不具合", "機能"], "items": [{"id": "purpose", "name": "目的", "need": {"不具合": "必須", "機能": "必須"}, "level": "何を良くするかを 1〜2 文で書く"}]}`

## `.ndf/local-env.json`（local-env）

worktree・チーム・内部（予告なく変えてよい）・[local-env.schema.json](../../contracts/schemas/ndf-settings/local-env.schema.json)。読む工程: `ndf local-env`（ローカル検証環境を立ち上げるとき（up））

所有PC の中で動かすアプリと DB などの定義。nd-factory の nd ランタイムと ndf local-env が同じ形を読む。知らない項目が 1 つでもあれば立てない（ホストのフォルダ・特権・デバイス・ホストのネットワークを書ける項目は持たない）

| キー | 型 | 既定値 | 取りうる値 | 必須か | 説明 |
| --- | --- | --- | --- | --- | --- |
| `open` | name | — | — | 必須 | ブラウザーで開くサービスの名前。そのサービスは port を持つ |
| `services` | object | — | — | 必須 | サービスの名前ごとの定義 |
| `version` | integer | — | `1` | 必須 | 環境定義の形のバージョン |

例: `{"version": 1, "open": "web", "services": {"web": {"image": "node:24-slim", "command": ["sh", "-c", "npm install && exec npm run dev"], "port": 3000, "code": "/app", "caches": {"modules": "/app/node_modules"}, "needs": ["db"]}, "db": {"image": "postgres:17", "port": 5432, "env": {"POSTGRES_PASSWORD": "example"}, "volumes": {"data": "/var/lib/postgresql/data"}}}}`

## `.ndf/mvv.json`（mvv）

worktree・チーム・公開・[mvv.schema.json](../../contracts/schemas/ndf-settings/mvv.schema.json)。読む工程: `ndf records mvv`（MVV 判定と改訂の提案のとき）

プロジェクト MVV の本文の保存先・改訂の設定・承認されたバージョンの並び。人の承認（M7）で書く

| キー | 型 | 既定値 | 取りうる値 | 必須か | 説明 |
| --- | --- | --- | --- | --- | --- |
| `$schema` | string | — | — | 任意 | 編集のときの補完に使うスキーマの位置。読み手は参照しない |
| `body` | string | `"mvv.md"` | — | 任意 | body（このリポジトリの設定にある最上位のキー） |
| `settings` | MvvSettings | — | — | 任意 | settings（このリポジトリの設定にある最上位のキー） |
| `version` | integer | — | `1` | 必須 | 設定の形のバージョン。読み手は知らないバージョンを読まない |
| `versions` | array of MvvVersion | — | — | 必須 | versions（このリポジトリの設定にある最上位のキー） |

例: `{"version": 1, "body": "mvv.md", "settings": {"revise_after": {"overrides": 3}}, "versions": [{"version": 1, "sha256": "0000000000000000000000000000000000000000000000000000000000000000", "approved_at": "2026-01-01T00:00:00+00:00", "approved_by": "example", "reason": "初版", "validation": {"result": "pass", "checked_at": "2026-01-01T00:00:00+00:00"}, "changes": [], "body": "# 例のプロジェクト MVV\n"}]}`

## `.ndf/mvv.md`（mvv-body）

—・チーム・公開・[mvv-body.sections.json](../../contracts/schemas/ndf-settings/mvv-body.sections.json)。読む工程: `ndf records mvv`（MVV 判定で本文を読むとき）

Markdown の設定。セクションの並び:

| 順 | 見出し | 必須か | 持つもの |
| --- | --- | --- | --- |
| 1 | # <プロジェクト名> のプロジェクト MVV | 必須 | 表題と、この MVV が何の基準かの 1 段落 |
| 2 | ## Mission | 必須 | 何のためにやるか |
| 3 | ## Vision | 必須 | 目指す姿 |
| 4 | ## Value | 必須 | 判断の基準（番号つきの項目） |
| 5 | ## NDF の共通原則との関係 | 任意 | 共通原則の範囲で読むこと |
| 6 | ## 必ず人の承認が要る操作 | 任意 | プロジェクトが足す操作（P の番号） |
| 7 | ## 改訂 | 任意 | 改訂の規則 |

## `.ndf/pace.json`（pace）

worktree・チーム・内部（予告なく変えてよい）・[pace.schema.json](../../contracts/schemas/ndf-settings/pace.schema.json)。読む工程: `ndf records mvv gate`（MVV 判定でレッドラインのパスを照らすとき）

MVV 判定が照らすレッドラインのパス

| キー | 型 | 既定値 | 取りうる値 | 必須か | 説明 |
| --- | --- | --- | --- | --- | --- |
| `$schema` | string | — | — | 任意 | 編集のときの補完に使うスキーマの位置。読み手は参照しない |
| `boundary_paths` | array of string | — | — | 任意 | レッドラインのパス（触れる変更は人の承認が要る）の glob |
| `version` | integer | — | `1` | 必須 | 設定の形のバージョン。読み手は知らないバージョンを読まない |

例: `{"version": 1, "boundary_paths": [".github/workflows/**"]}`

## `.ndf/policy.md`（policy）

—・チーム・内部（予告なく変えてよい）・[policy.sections.json](../../contracts/schemas/ndf-settings/policy.sections.json)。読む工程: —

Markdown の設定。セクションの並び:

| 順 | 見出し | 必須か | 持つもの |
| --- | --- | --- | --- |
| 1 | # <プロジェクト名> のプロジェクトの指針 | 任意 | 表題と、その下にオーナーが決めた判断の基準とやってよいことの箇条書き。MVV に反してはならず、コードの書き方・手順・コマンドは書かない |

## `.ndf/project.json`（project）

worktree（抑制コメントのキーはメインディレクトリ）・チーム・公開・[project.schema.json](../../contracts/schemas/ndf-settings/project.schema.json)。読む工程: `ndf release-steps`（本番のマージで branch_strategy（マージの主体・方式・迂回）をメインディレクトリから読む）・`ndf refactor`（push の前の手元の検査で test.suites を作業場所から読む（ndf run の検査の工程と同じコマンド））・`ndf cross-review run`（push の前の手元の検査で test.suites を作業場所から読む（ndf run の検査の工程と同じコマンド））

テスト・CI・リリースの経路・課題の保存先の設定。人と解析（M7）が書く。無ければ既定で動く

| キー | 型 | 既定値 | 取りうる値 | 必須か | 説明 |
| --- | --- | --- | --- | --- | --- |
| `$schema` | string | — | — | 任意 | 編集のときの補完に使うスキーマの位置。読み手は参照しない |
| `accountability` | array of object | — | — | 任意 | 説明責任のある所（開発方法論の A。外の監査人・認証機関・顧客とのコントラクトへ統制を示す責任のある所）の一覧。人が設定する。運用中（initial でないフェーズ）で、課題発見（ndf discover）が起票した Issue の変える見込みの所が paths に当たると、owner が決めるまで流さない（#6304・#6602）。無ければ当たる所は無い |
| `analysis` | Analysis か null | — | — | 任意 | 解析（M7）が書いた値の指紋。人は書かない。解析の記録は .ndf/analysis/project.json（git で追跡しない）にある |
| `branch_strategy`（メインディレクトリから読む） | BranchStrategy | — | — | 任意 | ブランチ戦略の設定。ブランチの名前・リリース方式・リリース・承認・マージを 1 か所で持ち、ndf project branch-strategy だけが作る・更新する・移す・消す。工程の部品は ndf.core.branch_strategy で読む |
| `budget` | Budget | — | — | 任意 | このリポジトリの件数の上限と、使われない依存の数え方。検査（ndf check の規則 budget）が読む。キーが無い項目は上限と比べない |
| `ci` | Ci か Unknown か null | — | — | 任意 | CI の必須のチェック |
| `docs` | Docs か Unknown か null | — | — | 任意 | 差分の文書のファイルの分け方（文書・振る舞いを決める文書・テストが読む文書とそのテスト） |
| `issues` | Issues か Unknown か null | — | — | 任意 | 課題の保存先（primary と others）。人が書き、解析（M7）は書かない |
| `materials` | Materials か Unknown か null | — | — | 任意 | 材料の設定（見直しと大整理が読むニーズとシーズの調査の読み先・後回しのマイルストーン・原因の型・裏付けの計測） |
| `phase` | string | — | `"initial"`・`"early"`・`"production"` | 任意 | リポジトリのフェーズ。initial（初期開発）は使うのが作る人だけ。early（立ち上げ）は作る人のほかに使う人が出てきた。production（運用中）は多くの人が業務で使っている。無ければ未設定で、ndf run と ndf supervisor は production と同じに扱う |
| `test` | Test か Unknown か null | — | — | 任意 | テストの戦略（suites）。テストのコマンドの SSOT |
| `toolchain` | Toolchain | — | — | 任意 | このリポジトリの CI が何で回すか。検査（ndf check の規則 toolchain）が読む。キーごとに独立して効き、無いキーは突き合わせない。NDF 自身が動く条件は配るコントラクト（contracts/data/toolchain.json）が持つ |
| `version` | integer | — | `1` | 必須 | 設定の形のバージョン。読み手は知らないバージョンを読まない |
| `workflow` | object | — | — | 任意 | 工程の設定。マージで作り直すファイル（regenerate）と、commit の hook に要る道具（commit_tools）と、まとめの文書の置き方（assembled_docs）と、衝突しやすい文書を断片へ切り替えるか（split_docs）と、健全さの見張りの目標としきい値（health）と、利用者向けの文書の巡回（doc_patrol）と、ndf run が出す PR の担当者とラベル（pull_request） |

例: `{"version": 1, "test": {"suites": [{"name": "pytest", "runner": "pytest", "command": "uv run pytest -q"}]}}`

## `.ndf/release.json`（release）

worktree・チーム・公開・[release.schema.json](../../contracts/schemas/ndf-settings/release.schema.json)。読む工程: `ndf release-steps`（リリースの手順で、段階に合うコマンドを順に打つとき）

リリースの段階ごとに打つコマンドの並び。無ければ何もしない

| キー | 型 | 既定値 | 取りうる値 | 必須か | 説明 |
| --- | --- | --- | --- | --- | --- |
| `$schema` | string | — | — | 任意 | 編集のときの補完に使うスキーマの位置。読み手は参照しない |
| `bump_undistributed` | boolean | `false` | — | 任意 | リリース対象に関わらない変化だけのバージョンの単位もバージョンを上げるか |
| `debt` | object | — | — | 任意 | ndf run --release の最後に、前のバージョンのタグから今のバージョンまでの負債を測る範囲と量（#5800）。どれかの量を超えたらリファクタリングの Issue を 1 件起票する。ndf supervisor の巡回と全体の測り（#6153）も同じ値を使う。書かないキーは default |
| `queue` | object | — | — | 任意 | ndf supervisor が判断を回す起点（#5880）。前に判断した時点のデフォルトブランチのコミットから、どれかを超えたら回す。人の要望・Issue の止まり・キューが空いたときは値を待たずに回す。same_failures は同じ失敗の繰り返しを止める回数、ci_time_ratio は CI のジョブの所要時間を知らせる上限の割合（#6484）、patch_interval_hours は自動の PATCH の最短の間隔（#6076）、authors と go_label は流してよい Issue の作成者（#6000・#6134）。既定は仮の値で、実績を見て決め直す。書かないキーは default |
| `steps` | array of object | — | — | 任意 | コマンドの並び。書いた順に実行し、最初に落ちたコマンドで止める。無ければ手順なし |
| `undistributed` | array of string | — | — | 任意 | リリース対象に関わらないファイルの形（バージョンの単位の根からの gitignore の形）。テストのファイルの表（contracts/domains/test-files.json）から作る既定へ足す |
| `version` | integer | — | `1` | 必須 | 設定の形のバージョン。読み手は知らないバージョンを読まない |

例: `{"version": 1, "steps": [{"name": "記録", "stage": "production", "command": ["python3", "scripts/record.py"], "writes": ["docs/metrics/"]}]}`

## `.ndf/resources.json`（resources）

メインディレクトリ（既定ブランチの worktree）（抑制コメントのキーはメインディレクトリ）・チーム・内部（予告なく変えてよい）・[resources.schema.json](../../contracts/schemas/ndf-settings/resources.schema.json)。読む工程: `ndf test-slot・ndf run`（テストを流す前に、順番とメモリの空きを待つとき）・`AI の CLI の起動`（同時に動かす AI の数とメモリの下限を決めるとき）・`ndf run・ndf test-slot`（AI と検査の工程が静的解析を打つとき（lint_slots は作業場所から根へ向かって見つかる .ndf/ から読む））

同じマシンで同時に流すテストと静的解析（型検査と lint）の本数と、空きを待つ条件。`ndf run` の AI が打つものと検査の工程が打つものを、同じ上限で数える。マシンの性能で決まる値なので、テストの値は所有PC に書いた値がリポジトリの値より優先する

| キー | 型 | 既定値 | 取りうる値 | 必須か | 説明 |
| --- | --- | --- | --- | --- | --- |
| `$schema` | string | — | — | 任意 | 編集のときの補完に使うスキーマの位置。読み手は参照しない |
| `lint_slots` | object | — | — | 任意 | 静的解析（`test.suites` のうち `kind` が `lint` の suite）の同時の本数。テストとは別に数える。書かなければ静的解析を待たせない |
| `test_slots`（メインディレクトリから読む） | object | — | — | 任意 | テストを流す前に、ほかのテストが終わるのとメモリの空きを待つ決まり |
| `version` | integer | — | `1` | 任意 | 設定の形のバージョン。書かなくてよい |

例: `{"test_slots": {"max_runs": 2, "scoped": true}, "lint_slots": {"max_runs": 1, "suites": ["typecheck"]}}`

スコープを持つキー（注釈 `x-ndf`）:

| キー | 既定 | 置けるスコープ | 重ね方 | 効く時点 | 説明 |
| --- | --- | --- | --- | --- | --- |
| `resources.test_slots.max_runs`（本） | マシンの CPU とメモリから決まる | 所有PC・リポジトリ | 所有PC を優先 | すぐ | このマシンで同時に流すテストの本数。超えた分は、前のテストが終わるまで待つ。AI の起動も同じスロットで数えるので、減らすと同時に動かせる AI の数も減る |
| `resources.test_slots.scoped` | `false` | 所有PC・リポジトリ | 所有PC を優先 | すぐ | 一部のファイルだけに絞った軽いテストも、順番を待たせるか。false なら、全体テストなど重いテストだけを待たせる |
| `resources.test_slots.memory_floor_mib`（MiB） | マシンの CPU とメモリから決まる | 所有PC・リポジトリ | 所有PC を優先 | すぐ | 残しておくメモリの量。使えるメモリがこれを下回る間は、新しいテストと AI の起動を待たせ、流れているテストを止めることもある |
| `resources.test_slots.wait_limit_seconds`（秒） | `1800` | 所有PC・リポジトリ | 所有PC を優先 | すぐ | テストの順番とメモリの空きを待つ時間の上限。超えたら、テストを流さずに諦める |

## `.ndf/review.json`（review）

worktree・チーム・公開・[review.schema.json](../../contracts/schemas/ndf-settings/review.schema.json)。読む工程: `ndf cross-review run`（相手役と修正担当へ重点（基準 3）を渡すとき・修正担当の会話を続けるかを決めるとき。version 1 の focus と fixer_sessions と limits だけを読み、version 2・3 は invalid で止める（#3941・#4013・#2468）。copy_dup は修正担当を起動するときに、取得元を確かめた PR のマージ先のコミットから読む（#5233））

レビューで必ず見る観点の並びと、指摘の基準・見送り・返信を差し替えるプロファイル。ndf cross-review run は、メインディレクトリ（レビュー対象の worktree を作った元の clone）の .ndf/review.json を開き、シンボリックリンクならリンク先を読む。レビュー対象の worktree にある .ndf/review.json は、メインディレクトリの設定がそこを指すリンクである場合を除いて読まない。fixer_sessions が true で、設定ファイルの実体がレビュー対象の worktree の中にある場合、ndf cross-review run は相手役も修正担当も起動せずに invalid で停止する。メインディレクトリの .ndf ディレクトリか review.json がシンボリックリンクなら、limits は読まない（リンク先は問わない）。バージョンごとのキーの必須・許可・禁止の条件は、このスキーマの allOf を参照する。ndf cross-review run が読むキーは、このスキーマの x-ndf-read-by を参照する

| キー | 型 | 既定値 | 取りうる値 | 必須か | 説明 |
| --- | --- | --- | --- | --- | --- |
| `$schema` | string | — | — | 任意 | 編集のときの補完に使うスキーマの位置。読み手は参照しない |
| `copy_dup` | copy_dup | — | — | 任意 | ndf cross-review run の修正担当に、copy-dup の関数の指摘を直す前に読ませる README のセクション（#5233）。code は対象のディレクトリ（/ で終わる）、readme はリポジトリの根から README への相対のパス、section は読ませるセクションの ATX 見出しの行。メインディレクトリのこのキーは読まず、取得元（PR のベースリポジトリ）と通信の検証を確かめて取得した PR のマージ先のコミットの .ndf/review.json から読む。設定の値はマージ先へマージした後の起動から効く。設定した README は、読ませるセクションの範囲を 1 行ずつの判定で決めるため、次の 3 つの書き方に従う。見出しはすべて ATX 見出し（行頭の `#` で始まる見出し）で書く。HTML コメントは `<!--` で始め、`-->` で閉じる。コードのフェンスは、行頭にバッククォート（`` ` ``）かチルダ（`~`）を 3 つ以上並べて開き、開いたときと同じ文字を開いたとき以上の数だけ並べた行で閉じる。code と readme は、/ で始めず、空・.・.. の要素と : を含めない。どの値にも ' と改行などの制御文字を含めない（形が違えば項目を足さず、注意を 1 行残す） |
| `criteria` | criteria | — | — | 任意 | version 3 で全プロファイルに足す指摘の基準（番号 → 文）。番号はプロファイルか既定の基準と重ならない |
| `fixer_sessions` | boolean | `false` | — | 任意 | version 1 だけで書ける。真なら ndf cross-review run の修正担当が 2 ラウンド目から前のラウンドの会話を続け（#4013）、claude の設定の保存先の projects/<作業ディレクトリのキー>/<会話の ID>.jsonl に会話の記録が残る。止めるのは Claude の会話の記録だけで、値によらず状態の保存先の round<n>-fix.out・round<n>-fix-new.out の stream-json（修正担当が Tool で読んだファイルの中身と未公開の指摘を含む）は残る |
| `focus` | array of string | — | — | 任意 | レビューで必ず見る観点の文。version 1 では必須 |
| `limits` | limits | — | — | 任意 | version 1 だけで書ける。cross-review のラウンドの数と費用と時間の上限（#2468・#5120）。limits はオブジェクトです。design_rounds・code_rounds・extension_rounds は 1 以上の整数、seconds と usd は 0 より大きい数です。design_rounds は設計 PR の通常ラウンドの数、code_rounds は設計 PR 以外の通常ラウンドの数、extension_rounds は予備延長枠の基本の大きさ（1 つの区分で延長ラウンドを回せる数のもと。区分名を指定しないレビューでは承認者が修正を求めた回数を足す）、seconds はラウンドにかかった時間の合計の上限（秒。小数も書ける）、usd は計測できた Claude の費用の合計の上限（米ドル。小数も書ける）。0 や負の数は書けず、費用を 0 にする設定は無い。どのキーも省け、省いたキーは NDF の既定（contracts/limits/ の cross-review.max-rounds.design・cross-review.max-rounds・cross-review.extension-rounds・cross-review.max-seconds・cross-review.max-usd）を使う。旧版の limits.rounds は廃止した（ndf settings migrate が消す）。.ndf と review.json がどちらもシンボリックリンクでない場合に限り、ndf cross-review run と ndf cross-review review-scope は limits を検証し、形が違えば invalid で停止する（run は相手役を起動する前に停止する）。どちらかがシンボリックリンクなら、リンク先は PR が書き換えられることがあるので、リンク先によらずキーの有無も値も見ずに既定を使い、形が違っても停止しない。上限を変えたいときは、.ndf と review.json を通常のディレクトリとファイルとして置いてから書く。今の実装は 5 つの値を読み込んで検証するだけで、実行には使わない。通常ラウンドの上限は、今は引き続き ndf cross-review run の引数 --max-rounds か、引数を省いたときの従来の既定で決まり、design_rounds・code_rounds を書いても変わらない。設定したラウンドの数・秒・費用で実行を止める処理は後の変更で追加する |
| `not_written` | not_written | — | — | 任意 | version 3 で全プロファイルに足す、書かないものの並び |
| `profile` | profile | — | — | 任意 | version 2 のプロファイル（指摘の基準・書かないもの・見送りの種類・返信・観点の区分）。version 3 では書かず profiles に移す |
| `profiles` | array of profile_entry | — | — | 任意 | version 3 のプロファイルの候補。PR の変更ファイルのパスが paths に当たる先頭の 1 つを選ぶ。name は重ならず、paths を持たない候補は高々 1 つで末尾に置く |
| `version` | integer | — | `1`・`2`・`3` | 必須 | 設定の形のバージョン。読み手は知らないバージョンを読まない |

例: `{"version": 1, "focus": ["処理の回数と所要時間"]}`
例: `{"version": 1, "focus": [], "fixer_sessions": true}`
例: `{"version": 1, "focus": [], "limits": {"design_rounds": 5, "code_rounds": 10, "extension_rounds": 15, "seconds": 3600, "usd": 20}}`
例: `{"version": 3, "focus": ["処理の回数と所要時間"], "profiles": [{"name": "docs", "paths": ["docs/**"], "criteria": {"1": "読み手が違う手順を踏む食い違い"}}, {"name": "code"}]}`

## `.ndf/runtimes.json`（runtime-policy）

メインディレクトリ（既定ブランチの worktree）（抑制コメントのキーはメインディレクトリ）・チーム・公開・[runtime-policy.schema.json](../../contracts/schemas/ndf-settings/runtime-policy.schema.json)。読む工程: `工程: ランタイムの起動`（ランタイムを起動する前に設定の外の名前を止めるとき）・`ndf cross-review run`（相手役を選ぶとき）

起動してよいランタイム。認可に関わるため、メインディレクトリから読む。読み手は allowed のほかのキー（version・$schema を含む）を知らないキーとして止める。cross-review は相手役をこの中から選ぶ（#3941）。10 系の review_seats（cross-review の固定の組）は 11 系で読まない

| キー | 型 | 既定値 | 取りうる値 | 必須か | 説明 |
| --- | --- | --- | --- | --- | --- |
| `allowed`（メインディレクトリから読む） | array of string | — | `"claude"`・`"codex"`・`"agy"`・`"kiro"` | 必須 | 起動してよいランタイム（1 つ以上、重複なし） |

例: `{"allowed": ["claude", "codex"]}`

## `.ndf/settings.json`（scoped-settings）

worktree・チーム・内部（予告なく変えてよい）・[scoped-settings.schema.json](../../contracts/schemas/ndf-settings/scoped-settings.schema.json)。読む工程: `ndf settings`（効いている値と決めたスコープを返すとき）・`guard context-limit・ndf relay`（文脈の判断開始の値と運用上限（relay.context_*）を決めるとき）・`guard beginner-outbound`（外へ出る操作を止めるかを、段階の行の guard で決めるとき（beginner.stage・features.beginner_mode））・`guard kids`（子どものセッションの指示を会話の始めに入れるときと、受けられない段か字の表で発言を断るとき（kids.*））・`ndf relay`（名前つきのラッパーの数の上限（relay.max_named）を判定するとき）・`ndf supervisor`（同時に流す数・判断の間隔・リポジトリの優先と流してよい範囲（queue.*）と、確かめを流すかと環境（verify.*）を読むとき）・`ndf safety`（守りの検査をするか（features.safety_check）を読むとき）・`ndf run`（build の AI へ確かめに使える環境の名前（verify.environments）を渡すときと、工程 game で進めるかと基盤と例題を段（kids.stage）で決めるとき）・`ndf safety`（守りの検査をするか（features.safety_check）を読むとき）・`ndf run`（build の AI へ確認を済みとする時点を渡すときと、版上げの PR の承認資料に検証環境での確認の証跡を載せるか決めるとき（verify.settled_at））・`ndf run`（直す回数の上限（run.repairs・run.conflicts）を起動のときに、工程の時間の上限・モデル・考える深さ（run.steps.*）を工程ごとに読むとき）・`hook の知らせ・ndf ask・ndf supervisor`（Slack の宛て先とメンション（notify.*）を読むとき）・`guard organizer・計画の見張りの hook`（オーガナイザーの目録へプロジェクトとフロントの手段（organizer.commands）を足すとき）

複数の設定のスコープに置けるキー。ユーザー・所有PC の設定ファイルも、ほかの設定のキーと合わせて同じ入れ子の形で書く

| キー | 型 | 既定値 | 取りうる値 | 必須か | 説明 |
| --- | --- | --- | --- | --- | --- |
| `$schema` | string | — | — | 任意 | 編集のときの補完に使うスキーマの位置。読み手は参照しない |
| `beginner` | object | — | — | 任意 | ビギナーモードの設定。段階は人の性質なので、リポジトリには置けない |
| `features` | object | — | — | 任意 | フィーチャートグル。新しい機能ごとの On/Off（features.<名前>）。書いた値に 1 つでも false があれば Off になる |
| `kids` | object | — | — | 任意 | キッズモードの設定。段は人の性質なのでリポジトリには置けず、作業する AI が書き換えられる個人設定にも置けない |
| `notify` | object | — | — | 任意 | 通知の設定。チャンネルと宛て先は公開リポジトリに残さないよう、リポジトリには置けない |
| `organizer` | object | — | — | 任意 | オーガナイザー（セッションの対話の AI）の設定 |
| `queue` | object | — | — | 任意 | ndf supervisor の設定 |
| `relay` | object | — | — | 任意 | セッションの中継の設定 |
| `run` | object | — | — | 任意 | ndf run の設定 |
| `verify` | object | — | — | 任意 | ndf verify（マージ後に残る確かめを環境ごとにまとめて流す）の設定 |
| `version` | integer | — | `1` | 必須 | 設定の形のバージョン。読み手は知らないバージョンを読まない |

例: `{"version": 1, "relay": {"context_limit": 400000}}`

スコープを持つキー（注釈 `x-ndf`）:

| キー | 既定 | 置けるスコープ | 重ね方 | 効く時点 | 説明 |
| --- | --- | --- | --- | --- | --- |
| `relay.context_limit`（token） | `450000` | ユーザー・所有PC・リポジトリ・個人設定・起動ごと | 小さい方 | すぐ | 文脈の運用上限。これ以上になると引継ぎへ切り替える |
| `relay.context_decide_from`（token） | `400000` | ユーザー・所有PC・リポジトリ・個人設定 | 小さい方 | すぐ | 判断開始の値。文脈がこれ以上になると、次のカットポイントで切り替える。運用上限を上回れば運用上限まで下げる |
| `relay.max_named`（本） | `6` | 所有PC | 上書き | すぐ | 名前つきのラッパーを同時に動かす数の上限 |
| `queue.concurrency`（件） | `5` | 所有PC | 上書き | すぐ | 同時に流す ndf run の数の上限。環境（PC かコンテナ）ごとに数える |
| `queue.merge_full`（件） | — | 所有PC | 上書き | すぐ | 流している ndf run の数とマージを待つ数の合計がこの数に達したら、キューから新しい Issue を始めない（人が急ぎと指定した Issue は始める）。書かなければ同時に流す上限（queue.concurrency）の 2 倍で、書けば上限が変わっても変わらない |
| `queue.max_operations`（件） | `1` | ユーザー・所有PC | 上書き | すぐ | 運用の Issue（ラベル ndf: operation）を、オーガナイザーが同時に人へ渡す数の上限 |
| `queue.theme_mix_left`（件） | `2` | 所有PC・リポジトリ | 上書き | すぐ | 残りがこの件数以下の Issue のテーマを、人の指示が無くてもキューの前の方に混ぜる |
| `queue.theme_mix_days`（日） | `7` | 所有PC・リポジトリ | 上書き | すぐ | この日数進んでいない Issue のテーマの次の 1 件を、人の指示が無くてもキューの前の方に混ぜる |
| `queue.theme_mix_head`（件） | `5` | 所有PC・リポジトリ | 上書き | すぐ | Issue のテーマを混ぜる、キューの先頭の件数（このうち queue.theme_mix_count 件） |
| `queue.theme_mix_count`（件） | `1` | 所有PC・リポジトリ | 上書き | すぐ | キューの先頭の queue.theme_mix_head 件のうち、残りの少ないテーマと進んでいないテーマの Issue を入れる件数。0 なら混ぜない |
| `queue.judge_interval_seconds`（秒） | `300` | 所有PC | 上書き | すぐ | AI の判断を回す最短の間隔 |
| `queue.judge_talk` | `"fresh"` | 所有PC・リポジトリ | 上書き | すぐ | ndf supervisor の判断の AI を呼ぶ形。fresh は呼び出しのたびに新しい claude -p で呼ぶ（今の動き）。resume は同じリポジトリの前の判断の会話を claude -p --resume で続ける。secretary はリポジトリごとに tmux に常駐する対話の Claude（セクレタリー）に任せ、使えなければ fresh で呼ぶ。compare は fresh の回答だけを計画に使い、同じ材料を resume・secretary と、fresh に範囲外の Issueの共通ルールを足した形にも同時に解かせて記録する。比べる分だけ AI の使用量が増える。比べた判断が queue.judge_compare_count に達するか使用量の上限に近い間は、fresh だけで呼ぶ |
| `queue.judge_compare_count`（件） | `120` | 所有PC・リポジトリ | 上書き | すぐ | queue.judge_talk が compare のとき、リポジトリごとに比べる判断の数。そろうと自分で止まり、fresh だけで呼ぶ |
| `queue.judge_out_of_scope` | `false` | 所有PC・リポジトリ | 上書き | すぐ | ndf supervisor の判断の AI（レフェリー）の指示に、範囲外の Issue の決まり（見つけたその場で、すぐ直す・起票する・範囲に入れる・何もしないを決める）を入れるか。真なら、計画に使う判断が見つけた範囲外の Issue を、見つけた場所と理由を付けてオーガナイザーへ届ける。どちらでも Issue は自動で作らない。オーガナイザー・バトラー・ワーカーには、この設定によらず決まりを入れる |
| `queue.discover_below`（件） | `3` | 所有PC・リポジトリ | 上書き | すぐ | 着手できる待機の Issue がこの件数を下回ったら、ndf supervisor が課題発見を呼ぶ |
| `queue.discover_interval_seconds`（秒） | `604800` | 所有PC・リポジトリ | 上書き | すぐ | 前回の課題発見からこの秒がたったら、ndf supervisor が課題発見を呼ぶ（起票の無かった回の後に延ばす最短の間隔の上限も兼ねる） |
| `queue.discover_min_seconds`（秒） | `21600` | 所有PC・リポジトリ | 上書き | すぐ | 課題発見を呼ぶ最短の間隔。起票の無かった回が続くと、続いた回数だけ倍にする |
| `queue.debt_merged_pulls`（本） | — | 所有PC・リポジトリ | 上書き | すぐ | 前に負債を測ってからベースブランチへマージした PR がこの本数に達したら、ndf supervisor が負債を測る。0 ならこの契機で測らない。書かなければフェーズごとの既定（limits/queue.debt-patrol の phases の count） |
| `queue.debt_days`（日） | — | 所有PC・リポジトリ | 上書き | すぐ | 前に負債を測ってからこの日数がたったら、ndf supervisor が負債を測る。0 ならこの契機で測らない。書かなければフェーズごとの既定（limits/queue.debt-patrol の phases の days） |
| `queue.debt_audit_days`（日） | — | 所有PC・リポジトリ | 上書き | すぐ | リポジトリの全体の負債（前から変わっていない所も含む）をこの日数ごとに測り、今の値が上限を超えた所を起票する。0 なら全体を測らない。書かなければフェーズごとの既定（limits/queue.debt-patrol の phases の audit_days） |
| `queue.history_days`（日） | `90` | 所有PC | 上書き | すぐ | 計画の履歴（判断と、起動した子の起動と終わり）を残す日数。過ぎた日の分は自動で消す |
| `queue.stocktake_interval_seconds`（秒） | `604800` | 所有PC | 上書き | すぐ | リリースを持たないリポジトリで差分の棚卸しを流す間隔 |
| `queue.priority` | — | 個人設定 | 上書き | すぐ | リポジトリの優先。小さいほど先に流し、無ければ最後に流す |
| `queue.scope` | — | 個人設定 | 上書き | すぐ | 流してよい Issue の範囲（milestone:<題> か label:<名前>）。無ければ全部の Issue。範囲の中の Issue を ndf run が分けると、残りの Issue も範囲に入れる |
| `queue.assignee` | `"me"` | 個人設定 | 上書き | すぐ | 計画の対象を担当者で絞るか。me は本人（NDF が使っている管理先の利用者）が担当者に含まれる Issue だけを流し、queue.scope・release.queue.authors とは両方を満たすもので重ねる。all は担当者で絞らない。本人を読めない管理先では、me でも絞らずに知らせる |
| `queue.dependencies` | `true` | 所有PC・リポジトリ・個人設定 | 上書き | すぐ | ndf supervisor が依存の更新を見るか。真なら、依存の種類（npm・Python・GitHub Actions・イメージ・サブリポジトリなど）ごとに、更新を受け持つのが Renovate・Dependabot か ndf supervisor かを、動いた記録から決めて状態に出す。ndf supervisor が受け持つ種類は、新しいバージョンを探し、上げると決めたものの Issue を作って計画に入れる。CI で落ちた Renovate・Dependabot の PR は計画に入れて直す。サブリポジトリでは見ない |
| `queue.sub_patrols` | — | リポジトリ | 上書き | すぐ | このリポジトリをメインとする、サブリポジトリごとの巡回。キーはサブリポジトリの owner/repo、値は same_as_main（やることも頻度もメインと同じ）か、巡回の種類（discover・debt・health・stocktake・docs）ごとの頻度。書いた種類だけを巡回し、書いていない頻度はサブリポジトリの今の既定に従う。計画に入れたほかのリポジトリは、名前を書いていなくてもサブリポジトリになり、巡回は棚卸しと文書の巡回だけを行う。サブリポジトリは、必要な理由の行の無い Issue を流さず（人が名指しした Issue は流す）、棚卸しは queue.scope の範囲の中の Issue だけを見る（範囲を決めていなければ、開いている Issue をすべて見る）。独立したリポジトリは、自分の queue.sub_patrols に {} を書くと、ほかのメインに名前を書かれていない限り、サブリポジトリから外れる |
| `verify.enabled` | `true` | 所有PC | 上書き | すぐ | ndf supervisor が確かめのサイクル（check: の行を確かめの Issue にまとめ、待機中のキューの順に ndf verify で流す）を回すか。偽なら確かめを流さず、check: の行は人の作業待ちに残る。確かめの Issue は通常の Issue と同じキューに並び、確かめのための別枠は持たない |
| `verify.environments` | `{}` | 所有PC・リポジトリ | 下のキーごとに重ねる（`deep`） | すぐ | AI が確かめに使える環境。名前ごとに about（AI に渡す説明）・reach（届く手段）・parallel（同じ環境で同時に流してよい確かめの Issue の数）を書く。needs_env（任意）は届く手段に要る環境変数の名前の一覧で、値は持たない。1 つでも渡っていなければ、その環境の行を AI に渡さず、確かめの Issue も作らずに待たせる。writable_repos（任意）は、確かめの AI が Issue・PR・ブランチに書き込んでよい検証用のリポジトリの一覧で、1 件を {"repo": "<owner>/<名前>"} か、名前を入れた環境変数を指す {"env": "<環境変数の名前>"} で書く（設定が公開なら env で書く）。書かなければ書き込まない。環境変数が無いか形が違えば、その 1 件だけを許さない。同じリポジトリを使う確かめは、同時に流れないように 1 つの環境にまとめる |
| `verify.arrival` | `{}` | リポジトリ | 上書き | すぐ | 変更が確かめる環境に届いたかの調べ方。届くまで check: の行を確かめ始めない。by が session_ndf なら、変更を含む最初の GitHub Release のバージョンと、入っている NDF・動いている会話の NDF のバージョンを比べる。commit_header なら、環境変数 url_env（名前だけを書き、URL は書かない）の URL の応答のヘッダー header にあるコミットが、変更のマージのコミットを含むかを見る。commit_header に deploy_paths（反映が必要なパスの glob の並び）を足すと、マージで変えたファイルがどれにも当たらない変更は、URL を読まずにマージで届いたとする。deploy_paths を書かなければ、どの変更もヘッダーのコミットで決める。by を書かなければ、GitHub Release を作るリポジトリは変更を含む Release の公開で、作らないリポジトリと verify.settled_at が staging のリポジトリはマージで、届いたとする |
| `verify.settled_at` | `"release"` | リポジトリ | 上書き | すぐ | 確認を済みとする時点。release はリリースして配ったバージョンで確かめる（今の動き）。staging は本番のリリースの前に検証環境で確かめたら済みとし、リリースの後に確かめる行と Issue を作らず、版上げの PR の承認資料に検証環境での確認の証跡（済んだ行と残った行）を載せる |
| `run.repairs`（回） | `3` | ユーザー・所有PC・リポジトリ | 小さい方 | 次の起動から | AI が失敗を直す回数の上限 |
| `run.conflicts`（回） | `5` | ユーザー・所有PC・リポジトリ | 小さい方 | 次の起動から | AI がマージ先との衝突を解く回数の上限 |
| `run.steps.<ai_step>.seconds`（秒） | `workflow/run#steps.<ai_step>.seconds` の値 | 所有PC・リポジトリ | 大きい方 | 次の工程から | 工程の時間の上限 |
| `run.steps.<ai_step>.model` | — | ユーザー・所有PC・リポジトリ・個人設定 | 上書き | 次の工程から | 工程で使うモデルの名前。無ければ claude の既定 |
| `run.steps.<ai_step>.effort` | — | ユーザー・所有PC・リポジトリ・個人設定 | 上書き | 次の工程から | 工程で使う考える深さ（effort）。無ければ claude の既定 |
| `run.steps.<plain_step>.seconds`（秒） | `workflow/run#steps.<plain_step>.seconds` の値 | 所有PC・リポジトリ | 大きい方 | 次の工程から | 工程の時間の上限 |
| `run.review_paths` | `[]` | リポジトリ | 上書き | すぐ | 初期開発（prototype）で、触れたら AI の見分けに頼らずにレビューするパス（認証・権限・データの移行など）。gitignore の書き方で、リポジトリの根から見たパスの全体に当てる（!で始めれば外す）。文書とテストのパスにも効く |
| `run.split_files`（ファイル） | `25` | リポジトリ | 上書き | すぐ | 1 つの PR で変えるファイルの数の目安（生成物と文書（.md）は数えない）。着手の前の見積もりが超えたら、単独でマージできる Issue に分けて順番（after:）を付ける。実装の後に 2 倍（見積もりが目安に収まっていれば 1.5 倍）を超えたら、PR を出す前に分けられるかを見直す。0 なら分けない |
| `run.talk` | `"fresh"` | 所有PC・リポジトリ | 上書き | すぐ | ndf run が実装・直し・文書合わせの AI を呼ぶ形。fresh は呼び出しのたびに新しい claude -p で呼ぶ（今の動き）。resume は同じ Issue の前の会話を claude -p --resume で続ける。secretary は Issue ごとに tmux に常駐する対話の Claude（セクレタリー）に任せ、使えなければ fresh で呼ぶ。ab は A/B テストで、モードごとに着手した順に fresh・resume・secretary を回して Issue に割り当て、流し直しても替えない（途中でやめた群は fresh にする） |
| `notify.slack_channel` | — | ユーザー・所有PC・個人設定・起動ごと | 上書き | すぐ | 通知を送る Slack のチャンネル。無ければ通知しない |
| `notify.slack_mention` | — | ユーザー・所有PC・個人設定・起動ごと | 上書き | すぐ | 通知に付ける Slack のメンション |
| `organizer.commands` | `{}` | ユーザー・所有PC・リポジトリ | 下のキーごとに重ねる（`deep`） | すぐ | オーガナイザーの目録（Skill development-workflow の organizer-commands.json）へ足す、プロジェクトとフロントに固有の手段。名前ごとに when（何のときに）・command（打つコマンド）・avoid（打たない場面）・window（出す窓口。cli か screen。無ければどちらにも出す）・events（使う時機を知らせる出来事。approval・escalated・human_work・newer_version）を書く。目録と同じ名前は置き換える |
| `beginner.stage` | — | ユーザー・所有PC・個人設定・起動ごと | 小さい方 | 次の起動から | 人へ出す文を合わせる段階（段階ごとの決まりは contracts/beginner/stages.json）。並びの前ほど小さく、書いた値の中で最も前の段階が効く。無ければビギナーモードを使わない |
| `kids.stage` | — | ユーザー・所有PC・起動ごと | 小さい方 | 次の起動から | 子どものセッションの段（段ごとの決まりは contracts/kids/writing.json）。会話の指示の先頭に、使ってよい字・言葉の調子・1 文の長さの決まりを入れ、ndf run は工程 game で、段の基盤と例題（contracts/kids/game.json）の順に進める。並びの前ほど小さく、書いた値の中で最も前の段が効く。知らない段なら、理由を出して発言を断り、ndf run は止まる。無ければ何も変えない。features.beginner_mode には依らない |
| `kids.kanji` | — | ユーザー・所有PC・起動ごと | 上書き | 次の起動から | 子どもが読める字の表（読みを付けずに書いてよい漢字を、区切らずに並べた文字列）。kids.stage があるときだけ使う。無ければ、段の学年の漢字の表（contracts/beginner/kanji.json）を使う |
| `features.beginner_mode` | `true` | ユーザー・所有PC・起動ごと | 小さい方 | すぐ | ビギナーモードとキッズモードを使うか。Off なら、段階（beginner.stage）を書いていても使わない。リポジトリと個人設定には置けない（作業する AI が書き換えて、段階の守りを外せないようにするため） |
| `features.design_first` | `true` | ユーザー・所有PC・リポジトリ・個人設定・起動ごと | 小さい方 | 次の工程から | ndf run が着手のときに、設計書か画面モックを実装より先に作るかを判定し、結果と理由を Issue の本文に残し、作る前の承認を分けるか。先に作る Issue は設計の承認だけを求め、先に作らない Issue は prototype なら承認を求めず、ほかは要求の承認を求める。本文に判定があれば、それに従う。実装の後は、設計書の章と画面モックを実装に合わせて整えさせ、整うまで PR を出さず、本番へ入れる前の承認の資料に Issue ごとに並べる。light と hotfix の Issue では、どれも行わない。Off ならどれも行わない |
| `features.issue_approval` | `true` | ユーザー・所有PC・起動ごと | 小さい方 | 次の起動から | ndf run が、ほかの人の書いた Issue の文を、AI へ渡す前とマージの前に確かめるか。既定は On。本人（NDF が使う GitHub の利用者）の文はそのまま使い、メンバー（nd-factory が置く、チームの一覧にいる人）の文は、確かめの AI が範囲の中と見たものだけを承認なしで取り入れ、他人（ほかの人）の文は、本人が承認するまで使わない。題と本文は、着手・AI へ渡す所・マージの直前で確かめ、承認の無い内容があれば、AI へ渡さず、マージもせずに止まる。計画が流す棚卸しも、AI が選んだ確かめ待ちの Issue を確かめへ回し、通るまで本人に付けない。コメントは、本人が決めるものを 1 つの Issue につき 1 件の質問で聞き、渡すと決めたものだけを渡す（渡せないものがあっても開発は止めない）。マージの前には 2 つのことも確かめ、当たれば止まって本人に聞く。取り入れた文のある Issue の変更が守りのファイル（CI・権限・NDF とエージェントの設定）に触れているときと、取り入れた文を書いた人がメンバーの一覧から外れたときである。取り入れた文・使わなかった書き換え・渡していないコメントの件数は PR の本文に載せる。Off なら、どれも確かめず、今の題と本文をそのまま使い、コメントは本人のものだけを渡して、ほかは件数だけを出す。リポジトリと個人設定には置けない（作業する AI が書き換えて、守りを外せないようにするため） |
| `features.safety_check` | `false` | ユーザー・所有PC・リポジトリ・個人設定・起動ごと | 小さい方 | すぐ | ndf safety check が、作るものの宛て先・量・費用・禁じた手口を調べるか（守りの検査）。ビギナーモードかどうかに関わらず効く。Off なら調べず、結果を返さない |

- `<ai_step>` は `run.steps` の `write_tests`・`build`・`switch_build`・`docs`・`write_design`・`need_review`・`review_criteria`・`split`・`split_built`・`review`・`switch_deploy`・`read_guides`・`review_docs`・`fix`・`fix_docs`・`fix_commit`・`resolve`
- `<plain_step>` は `run.steps` の `check`・`check_docs`・`preview`・`pr`・`verify`・`approve_merge`・`merge`

## `.ndf/settings.local.json`（scoped-settings-local）

メインディレクトリ（既定ブランチの worktree）・個人・内部（予告なく変えてよい）・[scoped-settings-local.schema.json](../../contracts/schemas/ndf-settings/scoped-settings-local.schema.json)。読む工程: `ndf settings・ndf supervisor`（その clone の値を共有設定に重ねるとき（リポジトリの優先と流してよい範囲など））

その clone の値。git が追跡しない。共有設定（settings.json）と同じ形で書き、キーごとに置けるスコープに個人設定（local）があるものだけを使う（queue.priority・queue.scope・queue.assignee など）。ndf settings set --scope local・ndf supervisor --priority・--scope が書く

| キー | 型 | 既定値 | 取りうる値 | 必須か | 説明 |
| --- | --- | --- | --- | --- | --- |
| `$schema` | string | — | — | 任意 | 編集のときの補完に使うスキーマの位置。読み手は参照しない |
| `beginner` | beginner | — | — | 任意 | ビギナーモードの設定（段階） |
| `features` | features | — | — | 任意 | フィーチャートグル（新しい機能ごとの On/Off） |
| `notify` | notify | — | — | 任意 | 通知の設定 |
| `queue` | queue | — | — | 任意 | ndf supervisor の設定（リポジトリの優先・流してよい範囲・サブリポジトリとして扱うか） |
| `relay` | relay | — | — | 任意 | セッションの中継の設定（個人設定に置けるのは文脈の 2 つの値） |
| `run` | run | — | — | 任意 | ndf run の設定（個人設定に置けるのは工程ごとのモデルと考える深さ） |
| `version` | integer | — | `1` | 任意 | 設定の形のバージョン。読み手は知らないバージョンを読まない |

例: `{"version": 1, "queue": {"priority": 1, "scope": "milestone:03 今"}}`

## `.ndf/worktree.json`（worktree）

メインディレクトリ（既定ブランチの worktree）（抑制コメントのキーはメインディレクトリ）・チーム・公開・[worktree.schema.json](../../contracts/schemas/ndf-settings/worktree.schema.json)。読む工程: `ndf worktree`（worktree を作る・片付ける・環境を用意するとき）・`ndf release-steps`（本番チャネルとリリースの範囲を決めるとき）

worktree の用意（メインディレクトリの追従・依存・ローカルの動作検証・テスト環境）の設定。メインディレクトリから読む。無ければ worktree の運用を使わない。スプリントの起点と PR のマージ先はブランチ戦略の設定（.ndf/project.json の branch_strategy）が持つ

| キー | 型 | 既定値 | 取りうる値 | 必須か | 説明 |
| --- | --- | --- | --- | --- | --- |
| `$schema` | string | — | — | 任意 | 編集のときの補完に使うスキーマの位置。読み手は参照しない |
| `deps`（メインディレクトリから読む） | object | — | — | 任意 | 依存の用意。worktree を作った直後に copy_from_main・copy_as_real・run の順に行う。無いか空なら何もしない。uv_sync_args は copy_from_main などと別に、uv.lock のある worktree で作った直後に打つ uv sync --frozen へ足す引数。個人設定からは反映しない |
| `disk`（メインディレクトリから読む） | disk | — | — | 任意 | ディスクの空きの下限（#5008）。worktree の作成の前に確かめ、下回れば止める |
| `follow_branch`（メインディレクトリから読む） | boolean | `false` | — | 任意 | true のときだけ、セッション開始 hook がメインディレクトリのブランチを稼働中のworktree（1 つだけのとき）か、ブランチ戦略の設定の branches.base が指すコミットへ detached HEAD で追従させる。既定ではメインディレクトリの HEAD を動かさない。真偽値以外は false と同じ |
| `localenv`（メインディレクトリから読む） | object | — | — | 任意 | ローカルの動作の確かめ（compose）の設定。個人設定の値を重ねる |
| `remote`（メインディレクトリから読む） | string | `"origin"` | — | 任意 | 取得・検証・差分の基準・送信に使う git のリモートの名前。未指定なら既定の名前を使う。- で始まる名前は受けない |
| `testenv`（メインディレクトリから読む） | object | — | — | 任意 | テスト環境（ポートの採番・ゴールデンのタグ・リセット）の設定。個人設定の値を重ねる |
| `version` | integer | — | `1` | 必須 | 設定の形のバージョン。読み手は知らないバージョンを読まない |

例: `{"version": 1, "follow_branch": true}`

スコープを持つキー（注釈 `x-ndf`）:

| キー | 既定 | 置けるスコープ | 重ね方 | 効く時点 | 説明 |
| --- | --- | --- | --- | --- | --- |
| `worktree.follow_branch` | `false` | リポジトリ・個人設定 | 上書き | 次の工程から | true のときだけ、セッション開始 hook がメインディレクトリのブランチを稼働中のworktree（1 つだけのとき）か、ブランチ戦略の設定の branches.base が指すコミットへ detached HEAD で追従させる。既定ではメインディレクトリの HEAD を動かさない。真偽値以外は false と同じ |
| `worktree.disk.free_floor_gib`（GiB） | — | 所有PC・リポジトリ | 大きい方 | すぐ | 空きの下限の GiB。0 は確かめない。無ければファイルシステムの大きさの 10% を 5 GiB 以上・20 GiB 以下に収めた値（上限の設定 worktree.disk-floor） |
| `worktree.localenv` | — | リポジトリ・個人設定 | 下のキーごとに重ねる（`deep`） | 次の工程から | ローカルの動作の確かめ（compose）の設定。個人設定の値を重ねる |
| `worktree.testenv` | — | リポジトリ・個人設定 | 下のキーごとに重ねる（`deep`） | 次の工程から | テスト環境（ポートの採番・ゴールデンのタグ・リセット）の設定。個人設定の値を重ねる |

## `.ndf/worktree.local.json`（worktree-local）

メインディレクトリ（既定ブランチの worktree）・個人・内部（予告なく変えてよい）・[worktree-local.schema.json](../../contracts/schemas/ndf-settings/worktree-local.schema.json)。読む工程: `ndf worktree`（worktree の運用の設定を読むとき（共有設定に重ねる））

各自の機械の値。git が追跡しない。共有設定（worktree.json）の follow_branch・localenv・testenv だけを重ね、ほかのキーは反映しない

| キー | 型 | 既定値 | 取りうる値 | 必須か | 説明 |
| --- | --- | --- | --- | --- | --- |
| `$schema` | string | — | — | 任意 | 編集のときの補完に使うスキーマの位置。読み手は参照しない |
| `follow_branch` | boolean | `false` | — | 任意 | true のときだけ、セッションの開始の hook がメインディレクトリのブランチを稼働中の worktree へ追従させる |
| `localenv` | object | — | — | 任意 | ローカルの動作の確かめの個人の値（共有設定の localenv に重ねる） |
| `testenv` | object | — | — | 任意 | テスト環境の個人の値（共有設定の testenv に重ねる） |
| `version` | integer | — | `1` | 必須 | 設定の形のバージョン。読み手は知らないバージョンを読まない |

例: `{"version": 1, "follow_branch": true}`
