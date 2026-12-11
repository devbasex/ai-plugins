# 設定（.ndf/）

<!-- ndf check --write-spec が生成する。手で直さない（SSOT は各節の出典） -->

リポジトリの `.ndf/` に置く設定（人が決める設定のファイル）である。SSOT は保存先の表（`contracts/domains/ndf-files.json` の種類 `ndf_settings` の行）と設定のスキーマで、読み手は表の `keys` に無いキーを読まない。範囲のチームは git が追跡するファイル、個人は追跡しないファイルである

旧い設定の項目と移し先は、改名表（`contracts/data/ndf-settings-renames.json`）が持つ。旧い項目が残る設定は、読む側があれば項目の名前を示して止まる（指示書の設定は読むコマンドが無く止まらない）。移すコマンドは、改名表の行によって次の 2 つに分かれる

- 同じファイルの中で名前を改める項目と、その場で消す項目（`new` が null で、キー `new_file` を持たない行）: `ndf settings migrate --root <リポジトリ>` で差分を示し、承認してから `--apply <差分のハッシュ>` を付けて書く
- `.ndf/project.json` の `branch_strategy` へ移す項目と、移した後に消す項目: `ndf project branch-strategy migrate --root <リポジトリ>` で差分を示し、承認してから `--digest <差分のハッシュ>` を付けて書く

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

棚卸しの順位の設定（容量・ラベルの下限・尺度・実害の目安ほか）と品質のクォータ、深さごとの頻度・閾値・上限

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

## `.ndf/code-metrics.json`（code-metrics）

worktree・チーム・公開・[code-metrics.schema.json](../../contracts/schemas/ndf-settings/code-metrics.schema.json)。読む工程: `ndf refactor`（リファクタリングでコードを測るとき）

リファクタリングが言語ごとに使う測りの Tool。null はその言語を測らない

| キー | 型 | 既定値 | 取りうる値 | 必須か | 説明 |
| --- | --- | --- | --- | --- | --- |
| `tools` | object | — | — | 必須 | 言語 → 測りの Tool の名前。言語は python・javascript・typescript・php・go・ruby・java・kotlin・swift・rust・c・cpp・csharp・lua・shell、Tool は lizard・ruff-complexipy（python だけ）・null（測らない）。形が違えば読み手は設定の全体を使わず既定で測る |
| `version` | integer | — | `1` | 必須 | 設定の形のバージョン。読み手は知らないバージョンを読まない |

例: `{"version": 1, "tools": {"python": "ruff-complexipy", "go": null}}`

## `.ndf/design.json`（design-settings）

worktree・チーム・内部（予告なく変えてよい）・[design-settings.schema.json](../../contracts/schemas/ndf-settings/design-settings.schema.json)。読む工程: `ndf records design mock`（設計承認ゲートの前に画面モックを確かめるとき（screen_mock））

設計の工程が使う設定。代表のリポジトリ（設計者が読む）と、画面モックの検査（screen_mock。無ければ検査は無効）を持つ。形が違えば画面モックのコマンドは precondition で止まる

| キー | 型 | 既定値 | 取りうる値 | 必須か | 説明 |
| --- | --- | --- | --- | --- | --- |
| `$schema` | string | — | — | 任意 | エディタが読むスキーマの場所 |
| `representative_repos` | object | — | — | 任意 | NDF が扱えることを保つリポジトリの種類と、設計の振る舞いを代表のリポジトリで確かめる変更のパス。設計者が読み、NDF のコードは読まない |
| `screen_mock` | object | — | — | 任意 | 画面モックの検査。あれば検査は有効で、画面のパターンに当たるファイルに触る設計は、画面モックが足りなければ設計承認ゲートの前で止まる。無ければ検査は無効 |
| `version` | integer | — | `1` | 任意 | 設定の形のバージョン |

例: `{"version": 1, "screen_mock": {"paths": ["src/pages/**/*", "src/**/*.vue"]}}`

## `.ndf/environments.json`（environments）

メインディレクトリ（既定ブランチの worktree）（抑制コメントのキーはメインディレクトリ）・チーム・内部（予告なく変えてよい）・[environments.schema.json](../../contracts/schemas/ndf-settings/environments.schema.json)。読む工程: `ndf records environments`（共通原則の C1〜C4 が当たるかを、ベースブランチ（`branch_strategy.branches.base` が指定するブランチ）の定義から決めるとき）

共通原則の C1〜C4 の当たる範囲を限る、未公開環境（開発環境と公開前の本番環境）の定義。NDF はベースブランチ（リモートの既定ブランチにある `.ndf/project.json` の `branch_strategy.branches.base` が指定するブランチ。指定が無い場合はリモートの既定ブランチ）の定義だけを読む。このファイルは Git で追跡する。公開リポジトリでは、`targets` と `private` には公開できる値だけを記入する

| キー | 型 | 既定値 | 取りうる値 | 必須か | 説明 |
| --- | --- | --- | --- | --- | --- |
| `$schema` | string | — | — | 任意 | 編集のときの補完に使うスキーマの位置。読み手は参照しない |
| `unreleased`（メインディレクトリから読む） | array of object | — | — | 必須 | 未公開環境の並び。番号は並びの位置（0 から）。名前は重ならない |
| `version` | integer | — | `1` | 必須 | 設定の形のバージョン。読み手は知らないバージョンを読まない |

例: `{"version": 1, "unreleased": [{"name": "開発環境", "stage": "development", "targets": ["compose.dev.yml で起動する DB と API"], "private": []}]}`

## `.ndf/estimate.json`（estimate）

worktree・チーム・公開・[estimate.schema.json](../../contracts/schemas/ndf-settings/estimate.schema.json)。読む工程: `ndf issues`（棚卸しの見積もりのとき）・`ndf refactor`（リファクタリングの予算を決めるとき）

見積もりに使う実績の保存先と、Size の基準。読み手（estimate_records.Decl）は下のほかのキー（version・$schema を含む）を知らないキーとして止める

| キー | 型 | 既定値 | 取りうる値 | 必須か | 説明 |
| --- | --- | --- | --- | --- | --- |
| `allocation_minutes` | object | — | — | 任意 | cross-refactoring の配分の 1 件あたりの分を種類ごとに上書きする。省いた種類は初期値（skills/cross-refactoring/data/allocation-defaults.json）を使う。初期値に無い種類は止める。まだ読まない（M4 で読む。配分を決める処理は M4 #3298 で入る） |
| `min_samples`（非推奨。読み手は読まない） | integer | — | — | 任意 | 読み手は読まない。書いてある設定を断らないために残す（#2505） |
| `records_dir` | string | — | — | 任意 | 実績の記録の保存先（リポジトリの根から。絶対パスも可） |
| `scale` | array of integer | — | — | 任意 | Size の取りうる値（小さい順に並べ替えて使う）。省くか空なら 1・2・3・5・8・13・20 |
| `size_unit_seconds` | number | — | — | 任意 | Size 1 の基準の秒。省くと、実績のある課題のうち所要時間の短い 4 分の 1 の中央値（4 課題以上のとき） |
| `window`（非推奨。読み手は読まない） | integer | — | — | 任意 | 読み手は読まない。書いてある設定を断らないために残す（#2505） |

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

## `.ndf/launch.json`（launch）

worktree・チーム・内部（予告なく変えてよい）・[launch.schema.json](../../contracts/schemas/ndf-settings/launch.schema.json)。読む工程: `工程: full の起動`（worker と Skill を回す起動が、工程の指定と承認を確かめるとき）・`ndf models pick`（起動のモデルと effort を選ぶとき（experiments だけを読む。#2944））

Claude Code の非対話の起動のうち、利用者の設定・プラグイン・hook を読み込む構成（full。worker と Skill を回す起動）について、工程ごとの指定を置く（#1959）。工程ごとに、組み込みの Tool の追加、読み込む MCP サーバー、確認なしで使える操作を指定できる。MCP は、定義ファイルを列挙するとそのファイルのサーバーだけを読み込み、inherit を指定すると環境の MCP 設定を読み込む。工程の `mcp` が省略されていれば `steps["*"]` の `mcp` を使う。どちらにも `mcp` がなければ、MCP サーバーを読み込まない。判定・相手役・修正担当の最小構成の起動には、この工程ごとの指定を当てない。相手役の起動と外部 AI への委譲については、サンドボックスが使えない環境で安全装置を外して起動してよいランタイムを指定できる。NDF は `permissions` 全体と、各工程の `mcp` に列挙した定義ファイルの内容が、承認した内容と同じかを確かめる。`mcp` に `inherit` を指定した工程があれば、リポジトリの `.mcp.json` も確かめる。full の起動で承認を確かめるかどうかは、工程の指定に `steps["*"]` を重ねた後の値で決める。工程の指定に無いキーには、`steps["*"]` の値を使う。その結果、組み込みの Tool の追加（`load`）と確認なしで使える操作（`allow`）がどちらも空で、MCP サーバーの読み込み（`mcp`）の指定も無い場合に限り、NDF は承認を確かめずに起動する。許可が広がらないためである。それ以外の場合は、承認の対象が利用者のマシンで承認した内容と同じときだけ起動する。相手役の起動と外部 AI への委譲で承認が要るのは、安全装置を外す必要がある起動である。この起動は、`unsandboxed` にそのランタイムがあり、いまの設定が承認済みのときだけ実行し、そうでなければ止める。ランタイムごとの扱いは次のとおりである。Codex は、サンドボックスが使える環境では、承認があってもサンドボックスの中で起動する。Kiro と agy には、委譲時に使えるサンドボックスの起動引数がない。そのため、ホストでサンドボックスが使える場合も、対象ランタイムが `permissions.unsandboxed` に含まれ、現在の設定が承認済みの場合に限り起動する。どちらかの条件を満たさなければ起動を止める。Kiro のレビューは、承認の有無に関わらず、これまでの読むだけの指定で起動する。agy はレビューに使わず、レビューの起動は止める。Claude Code の起動には、この設定による安全装置やサンドボックスの引数を足さない。用途とランタイムごとの条件は、確定仕様 ndf-launch-permissions-and-approval.md の「安全装置を外す指定」の表にある。`inherit` の工程では、利用者の設定やプラグインにある MCP 定義も Claude Code が読み込む。NDF は、これらの定義を承認した内容と比べない。置かなくてよい。モデルと effort の実験の選択肢は experiments に書く（承認の対象ではない。#2944）

| キー | 型 | 既定値 | 取りうる値 | 必須か | 説明 |
| --- | --- | --- | --- | --- | --- |
| `$schema` | string | — | — | 任意 | 編集のときの補完に使うスキーマの位置。読み手は参照しない |
| `experiments` | object | — | — | 任意 | モデルと effort の実験（#2944）。同梱の既定（表 launch-experiments）のうち、書いたキーだけを置き換える。承認の対象ではない（permissions の外にあり、承認のハッシュに入らない）。値の制約（選択肢が 1 組以上で重ならない、effort が順位にある、floor が 0 より大きく floor × 組の数が 1 以下、min_units が 2 以上、window_days が 1 以上 365 以下、margin が 0 以上 1 以下）に外れると、実験の値を使う起動が理由と直す場所を示して止まる |
| `permissions` | object | — | — | 任意 | 許可を広げる指定。`.ndf/launch.json` の中で承認の対象になるのは、この下だけである。あわせて承認した内容と比べる MCP の定義ファイルは、このファイルの説明のとおり |
| `version` | integer | — | `1` | 必須 | 設定の形のバージョン。読み手は知らないバージョンを読まない |

例: `{"version": 1, "permissions": {"steps": {"*": {"load": ["LSP"]}, "design": {"mcp": "inherit"}, "impl": {"mcp": [".ndf/mcp/search.json"], "allow": ["mcp__search__query"]}}, "unsandboxed": ["codex"]}, "experiments": {"enabled": true, "stages": {"impl": {"arms": {"claude": [{}, {"model": "sonnet", "effort": "medium"}]}}, "design": {"arms": {"claude": [{"model": "opus", "effort": "high"}]}}}, "allocation": {"window_days": 60}}}`

## `.ndf/mvv.json`（mvv）

worktree・チーム・公開・[mvv.schema.json](../../contracts/schemas/ndf-settings/mvv.schema.json)。読む工程: `ndf records mvv`（MVV 判定と改訂の提案のとき）・`ndf records preflight`（工程の前の確かめで本文の保存先を読むとき）・`ndf answer`（承認ゲートで MVV のバージョンを照らすとき）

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

—・チーム・公開・[mvv-body.sections.json](../../contracts/schemas/ndf-settings/mvv-body.sections.json)。読む工程: `ndf records mvv`（MVV 判定で本文を読むとき）・`ndf records preflight`（工程の前に本文があるかを確かめるとき）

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

worktree・チーム・公開・[pace.schema.json](../../contracts/schemas/ndf-settings/pace.schema.json)。読む工程: `ndf answer`（承認ゲートでレッドラインのパスを照らすとき）・`ndf loop`（開発ループの選定と予算を決めるとき）

進め方（fast・auto）の許可と、共通の層の範囲・レッドラインのパス・閾値・開発ループの設定

| キー | 型 | 既定値 | 取りうる値 | 必須か | 説明 |
| --- | --- | --- | --- | --- | --- |
| `$schema` | string | — | — | 任意 | 編集のときの補完に使うスキーマの位置。読み手は参照しない |
| `areas` | array of object | — | — | 任意 | 共通の層の範囲の並び |
| `auto` | object | — | — | 任意 | 進め方の許可 |
| `boundary_paths` | array of string | — | — | 任意 | レッドラインのパス（触れる変更は人の承認が要る）の glob |
| `business_hours` | object | — | — | 任意 | 業務時間（日をまたがない）。不正なら警告して設定なしとして扱う |
| `fast` | object | — | — | 任意 | 進め方の許可 |
| `loop` | object | — | — | 任意 | 開発ループの設定 |
| `parallel` | object | — | — | 任意 | 並列開発計画の設定 |
| `triggers` | object | — | — | 任意 | 進め方を切り替える閾値 |
| `version` | integer | — | `1` | 必須 | 設定の形のバージョン。読み手は知らないバージョンを読まない |

例: `{"version": 1, "fast": {"enabled": true, "modes": ["light"]}, "boundary_paths": [".github/workflows/**"], "loop": {"enabled": true, "budget": {"laps": 10}}}`

## `.ndf/project.json`（project）

worktree（抑制コメントのキーはメインディレクトリ）・チーム・公開・[project.schema.json](../../contracts/schemas/ndf-settings/project.schema.json)。読む工程: `ndf records preflight`（工程の前の確かめで、知らないキーを数える）・`ndf release-steps`（本番のマージで branch_strategy（マージの主体・方式・迂回）をメインディレクトリから読む）・`ndf refactor`（リファクタリングで test.suites の収集のコマンドを読む）・`ndf progress`（ステートマシンを作るときに workflow.stages の工程の有効・無効を読む）・`ndf records close-check`（課題を閉じてよいかを決めるときに workflow.close の条件の要否を読む）・`ndf cross-review run`（残した指摘を起票するかを決めるときに issues.primary をメインディレクトリから読む（ndf cross-review report も同じ。#3780））・`ndf lanes`（並列開発計画の検査と順序付けで、workflow.merge_files（重なってもマージで解くファイルの一覧）を計画のリポジトリの主の作業ディレクトリの設定ファイルから読む（#5298））

テスト・CI・リリースの経路・課題の保存先の設定。人と解析（M7）が書く。無ければ既定で動く

| キー | 型 | 既定値 | 取りうる値 | 必須か | 説明 |
| --- | --- | --- | --- | --- | --- |
| `$schema` | string | — | — | 任意 | 編集のときの補完に使うスキーマの位置。読み手は参照しない |
| `analysis` | Analysis か null | — | — | 任意 | 解析（M7）が書いた値の指紋。人は書かない。解析の記録は .ndf/analysis/project.json（git で追跡しない）にある |
| `branch_strategy`（メインディレクトリから読む） | BranchStrategy | — | — | 任意 | ブランチ戦略の設定。ブランチの名前・リリース方式・リリース・承認・マージを 1 か所で持ち、ndf project branch-strategy だけが作る・更新する・移す・消す。工程の部品は ndf.core.branch_strategy で読む |
| `budget` | Budget | — | — | 任意 | このリポジトリの件数の上限と、使われない依存の数え方。検査（ndf check の規則 budget）が読む。キーが無い項目は上限と比べない |
| `ci` | Ci か Unknown か null | — | — | 任意 | CI の必須のチェック |
| `docs` | Docs か Unknown か null | — | — | 任意 | 差分の文書のファイルの分け方（文書・振る舞いを決める文書・テストが読む文書とそのテスト） |
| `issues` | Issues か Unknown か null | — | — | 任意 | 課題の保存先（primary と others）。人が書き、解析（M7）は書かない。ndf cross-review run と ndf cross-review report は、メインディレクトリの primary が github のときだけ、残した指摘を起票する（#3780） |
| `materials` | Materials か Unknown か null | — | — | 任意 | 材料の設定（見直しと大整理が読むニーズとシーズの調査の読み先・後回しのマイルストーン・原因の型・裏付けの計測） |
| `test` | Test か Unknown か null | — | — | 任意 | テストの戦略（suites）。テストのコマンドの SSOT |
| `toolchain` | Toolchain | — | — | 任意 | このリポジトリの CI が何で回すか。検査（ndf check の規則 toolchain）が読む。キーごとに独立して効き、無いキーは突き合わせない。NDF 自身が動く条件は配るコントラクト（contracts/data/toolchain.json）が持つ |
| `version` | integer | — | `1` | 必須 | 設定の形のバージョン。読み手は知らないバージョンを読まない |
| `workflow` | object | — | — | 任意 | 工程の有効・無効の設定（stages）と、プランのテンプレートの起動（launch）と、レビューの単位の行数の目安と上限（review_units）と、課題を閉じる条件の要否（close）と、重なってもマージで解くファイルの一覧（merge_files） |

例: `{"version": 1, "test": {"suites": [{"name": "pytest", "runner": "pytest", "command": "uv run pytest -q"}]}}`

## `.ndf/projects.json`（projects）

worktree・チーム・公開・[projects.schema.json](../../contracts/schemas/ndf-settings/projects.schema.json)。読む工程: `工程: 起票と進行`（課題をボードへ載せ、状態を動かすとき）

課題を載せる GitHub Projects のボードと、項目の名前

| キー | 型 | 既定値 | 取りうる値 | 必須か | 説明 |
| --- | --- | --- | --- | --- | --- |
| `$schema` | string | — | — | 任意 | 編集のときの補完に使うスキーマの位置。読み手は参照しない |
| `fields` | object | — | — | 任意 | キー（status など）→ ボードの項目の名前 |
| `number` | integer | — | — | 必須 | ボードの番号 |
| `owner` | string | — | — | 必須 | ボードのオーナー（組織か利用者の名前） |
| `version` | integer | — | `1` | 必須 | 設定の形のバージョン。読み手は知らないバージョンを読まない |

例: `{"version": 1, "owner": "example-org", "number": 1, "fields": {"status": "Status"}}`

## `.ndf/release.json`（release）

worktree・チーム・公開・[release.schema.json](../../contracts/schemas/ndf-settings/release.schema.json)。読む工程: `ndf release-steps`（リリースの手順で、段階に合うコマンドを順に打つとき）

リリースの段階ごとに打つコマンドの並び。無ければ何もしない

| キー | 型 | 既定値 | 取りうる値 | 必須か | 説明 |
| --- | --- | --- | --- | --- | --- |
| `$schema` | string | — | — | 任意 | 編集のときの補完に使うスキーマの位置。読み手は参照しない |
| `bump_undistributed` | boolean | `false` | — | 任意 | リリース対象に関わらない変化だけのバージョンの単位もバージョンを上げるか |
| `steps` | array of object | — | — | 任意 | コマンドの並び。書いた順に実行し、最初に落ちたコマンドで止める。無ければ手順なし |
| `undistributed` | array of string | — | — | 任意 | リリース対象に関わらないファイルの形（バージョンの単位の根からの gitignore の形）。テストのファイルの表（contracts/domains/test-files.json）から作る既定へ足す |
| `version` | integer | — | `1` | 必須 | 設定の形のバージョン。読み手は知らないバージョンを読まない |

例: `{"version": 1, "steps": [{"name": "記録", "stage": "production", "command": ["python3", "scripts/record.py"], "writes": ["docs/metrics/"]}]}`

## `.ndf/review.json`（review）

worktree・チーム・公開・[review.schema.json](../../contracts/schemas/ndf-settings/review.schema.json)。読む工程: `ndf loop`（レビューの引数を組むとき）・`工程: コードレビュー`（レビューの観点を足すとき）・`ndf cross-review run`（相手役と修正担当へ重点（基準 3）を渡すとき・修正担当の会話を続けるかを決めるとき。version 1 の focus と fixer_sessions と limits だけを読み、version 2・3 は invalid で止める（#3941・#4013・#2468）。copy_dup は修正担当を起動するときに、取得元を確かめた PR のマージ先のコミットから読む（#5233））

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

## `.ndf/supervise.json`（supervise）

worktree・チーム・公開・[supervise.schema.json](../../contracts/schemas/ndf-settings/supervise.schema.json)。読む工程: `工程: プランの実行`（実装の後に同期とチェック・整形を打つとき）

プランの実行で打つ同期とチェック・整形のコマンドと、リリースの形。テストのコマンドは project.json の test だけが持つ

| キー | 型 | 既定値 | 取りうる値 | 必須か | 説明 |
| --- | --- | --- | --- | --- | --- |
| `$schema` | string | — | — | 任意 | 編集のときの補完に使うスキーマの位置。読み手は参照しない |
| `format` | array of object | — | — | 任意 | 整形のコマンドの並び。チェックの前に打つ |
| `impl_stall_seconds` | integer か null | — | — | 任意 | 実装の無進捗の許容時間（秒）。引数が先に効く。null は書かないのと同じ |
| `impl_timeout` | integer か null | — | — | 任意 | 実装の上限（秒）。引数が先に効く。null は書かないのと同じ |
| `queue` | object | — | — | 任意 | プランを流す待ち行列の資源のクォータと共有の一覧。無ければ既定（graphql のスロット 2 本・共有の一覧は無し） |
| `refactor_budget_minutes` | integer か null | — | — | 任意 | リファクタリングの想定最大時間（分）。引数が先に効く。null は書かないのと同じ |
| `sync_checks` | array of object | — | — | 任意 | 同期とチェックのコマンドの並び。書いた順に打ち、落ちたら止める |
| `test`（非推奨。読み手は読まない） | object | — | — | 任意 | 読み手は読まない（今のバージョンの読み手が読む値。テストのコマンドは project.json の test が持つ） |
| `version` | integer | — | `1` | 必須 | 設定の形のバージョン。読み手は知らないバージョンを読まない |

例: `{"version": 1, "sync_checks": [{"name": "lint", "command": "bash scripts/check-lint.sh"}], "format": [{"name": "lint-fix", "command": "bash scripts/check-lint.sh --fix"}]}`

## `.ndf/worktree.json`（worktree）

メインディレクトリ（既定ブランチの worktree）（抑制コメントのキーはメインディレクトリ）・チーム・公開・[worktree.schema.json](../../contracts/schemas/ndf-settings/worktree.schema.json)。読む工程: `ndf worktree`（worktree を作る・片付ける・環境を用意するとき）・`ndf release-steps`（本番チャネルとリリースの範囲を決めるとき）

worktree の用意（書き込みの案内・メインディレクトリの追従・依存・ローカルの動作検証・テスト環境）の設定。メインディレクトリから読む。無ければ worktree の運用を使わない。スプリントの起点と PR のマージ先はブランチ戦略の設定（.ndf/project.json の branch_strategy）が持つ

| キー | 型 | 既定値 | 取りうる値 | 必須か | 説明 |
| --- | --- | --- | --- | --- | --- |
| `$schema` | string | — | — | 任意 | 編集のときの補完に使うスキーマの位置。読み手は参照しない |
| `deps`（メインディレクトリから読む） | object | — | — | 任意 | 依存の用意。worktree を作った直後に copy_from_main・copy_as_real・run の順に行う。無いか空なら何もしない。個人設定からは反映しない |
| `follow_branch`（メインディレクトリから読む） | boolean | `false` | — | 任意 | true のときだけ、セッション開始 hook がメインディレクトリのブランチを稼働中のworktree（1 つだけのとき）か、ブランチ戦略の設定の branches.base が指すコミットへ detached HEAD で追従させる。既定ではメインディレクトリの HEAD を動かさない。真偽値以外は false と同じ |
| `guard`（メインディレクトリから読む） | object | — | — | 任意 | メインディレクトリでの編集の案内（guard）。allow_paths は案内を出さないパス |
| `localenv`（メインディレクトリから読む） | object | — | — | 任意 | ローカルの動作の確かめ（compose）の設定。個人設定の値を重ねる |
| `remote`（メインディレクトリから読む） | string | `"origin"` | — | 任意 | 取得・検証・差分の基準・送信に使う git のリモートの名前。未指定なら既定の名前を使う。- で始まる名前は受けない |
| `testenv`（メインディレクトリから読む） | object | — | — | 任意 | テスト環境（ポートの採番・ゴールデンのタグ・リセット）の設定。個人設定の値を重ねる |
| `version` | integer | — | `1` | 必須 | 設定の形のバージョン。読み手は知らないバージョンを読まない |

例: `{"version": 1, "guard": {"allow_paths": ["issues/", "docs/"]}}`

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
