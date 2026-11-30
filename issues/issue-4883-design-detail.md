# #4883 の詳細設計: 文書のリンクの追跡をやめる

設計書 [issue-4883-design.md](./issue-4883-design.md) の構成要素を、ファイルと関数の粒度へ下ろした文書である。この文書の「変える」「削る」は、すべて実装でこれから行うことを指す。

別ファイルにしたのは、新設する関数が 5、シグネチャを変える既存の関数が 4 あるためである。

## 地図

パッケージ・モジュール構成（コード・テスト・CI の設定だけ。文書は下の表の最後の 3 行。`*` は新設）:

```text
.github/workflows/runtime-plugin-validate.yml
.ndf/project.json
scripts/
  check-plugin-links.py *
  check-markdown-links.py            (削る)
  check-plugin-refs.py
  check-skill-repo-assumptions.py
  ci-heavy-skip.py
  validate-runtime-plugins.sh
  pytest-shard-seconds.json
  lib/md.py
  tests/
    test_check_plugin_links.py *
    test_check_markdown_links.py     (削る)
    test_check_plugin_refs.py
    test_check_required_checks.py
    test_validate_wiring.py
```

この設計の変更の後、依存の向きは次のようになる。逆向きの依存と循環は作らない。

- `validate-runtime-plugins.sh` が `check-plugin-links.py` と `check-legacy-script-calls.py` を打つ
- `check-plugin-links.py` は `lib/ndf_wrappers.py` と `lib/md.py` を import する

`check-legacy-script-calls.py` は、`plugins/ndf/` の Skill とエージェントに、無くなった旧いスクリプトの呼び出しが残っていないかを調べる、今ある検査である。これまでは CI のジョブ `markdown-link-check` が打っていた。このジョブを削るので、`validate-runtime-plugins.sh` から打つようにする。このスクリプトの中身は変えないため、上の木と下の表には載せていない。

`lib/md.py` を読むほかのスクリプトは、`check-doc-staleness.py` と `check-skill-shell-vars.py` の 2 本である。これらが使う関数のシグネチャは変えない。

| パス | 種類 | 役割 1 文 | 依存する先 | クラスまたはモジュール | メソッドと最上位の関数 |
| --- | --- | --- | --- | --- | --- |
| `scripts/check-plugin-links.py` | 新設 | 配る Skill にプラグインの外を指す相対リンクがあれば失敗にする | `lib/ndf_wrappers.py`・`lib/md.py`・git | モジュール | `plugin_files`・`skill_documents`・`link_targets`・`escapes_plugin`・`main`（新設） |
| `scripts/tests/test_check_plugin_links.py` | 新設 | 上の検査を、一時ディレクトリに作ったファイルの構成で確かめる | 上のスクリプト | モジュール | テストの関数 |
| `scripts/check-markdown-links.py` | 削除 | — | — | — | — |
| `scripts/tests/test_check_markdown_links.py` | 削除 | — | — | — | — |
| `scripts/lib/md.py` | 変更 | Markdown の構造を読む | markdown-it-py | `Heading`・`Link` | `links`・`html_fragments`・`_tokens`・`_md_parser`・`headings`（変更） |
| `scripts/validate-runtime-plugins.sh` | 変更 | 残す 2 つの検査を打つ | 2 つの検査 | シェル | — |
| `scripts/tests/test_validate_wiring.py` | 変更 | 検査の呼び出しの行を確かめる | `validate-runtime-plugins.sh` | モジュール | `invocation_lines`（調べる名前を引数に取る） |
| `scripts/check-plugin-refs.py` | 変更 | 外から `plugins/ndf/` を指すパスの実在を確かめる | git | モジュール | `check_current`（変更） |
| `scripts/tests/test_check_plugin_refs.py` | 変更 | `.md` を判定しないことを確かめる | 上のスクリプト | モジュール | テストの関数 |
| `scripts/check-skill-repo-assumptions.py` | 変更 | 配る Skill にこのリポジトリだけの語があれば失敗にする | — | `DOC_WORDS`・`SCRIPT_WORDS` | — |
| `scripts/tests/test_check_required_checks.py` | 変更 | workflow と必須の一覧を突き合わせる | workflow | モジュール | 一覧の定数 |
| `scripts/ci-heavy-skip.py` | 変更 | 重いジョブを省くかを決める（説明だけ直す） | — | モジュール | — |
| `scripts/pytest-shard-seconds.json` | 変更 | テストのファイルごとの所要時間 | — | — | — |
| `.github/workflows/runtime-plugin-validate.yml` | 変更 | CI のジョブの定義 | `validate-runtime-plugins.sh` | — | — |
| `.ndf/project.json` | 変更 | 検査の一覧と必須のチェックの設定 | workflow | — | — |
| `plugins/ndf/skills/` の 9 ファイル（`AUTHORING.md` と 5 つの Skill の 8 ファイル） | 変更 | 製品の手順 | — | — | — |
| `AGENTS.md`・`CONTRIBUTING.md`・`.github/pull_request_template.md`・`issues/README.md` | 変更 | 指示書と案内 | — | — | — |
| `docs/specifications/` の 22 ファイル（設計書の「設計の結果」に挙げたもの） | 変更 | 確定仕様 | — | — | — |

## `scripts/check-plugin-links.py`

満たす決定: 決定 2・3、受け入れ条件 1・3、非機能の運用・保守性

引数・対象・読むリンク・出力・終了コードは、設計書の「入出力のコントラクト」が持つ。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `plugin_files` | `scripts/check-plugin-links.py` | 新設 | `(root: Path) -> list[Path]` | `plugins/` の下の、検査の対象になりうるファイルを並べる |
| `skill_documents` | 同上 | 新設 | `(root: Path) -> list[tuple[Path, Path]]` | 配る Skill の文書と、そのプラグインのルートの組を並べる |
| `link_targets` | 同上 | 新設 | `(text: str) -> list[str]` | 引用の外の Markdown のリンクと `<a href>` の宛先を返す |
| `escapes_plugin` | 同上 | 新設 | `(document: Path, href: str, plugin: Path) -> bool` | 宛先がプラグインのルートの外を指すかを返す |
| `main` | 同上 | 新設 | `(argv: list[str] \| None = None) -> int` | 全部の文書を調べ、違反を出力して終了コードを返す |

- `plugin_files`
  - 事後条件: `root` が git の作業ツリーの最上位なら、追跡中のファイルと、無視されていない未追跡のファイルのうち実在するものを返す。git で一覧を取るのは、無視されたファイル（`.venv` の中の依存の文書など）を読まないためである。最上位でなければ `plugins/` の下を再帰で辿る
  - 副作用: `git rev-parse` と `git ls-files` を打つ
- `skill_documents`
  - 事後条件: プラグインのルートは、`.claude-plugin/plugin.json` を持つディレクトリである。文書はその `skills/<名前>/` の下の `.md` で、`skills/` の直下の文書は含めない。並びはパスの順
- `link_targets`
  - 事後条件: 画像・コード・引用の中のリンクは含めない。`<a href>` は `md.html_fragments` の断片から正規表現で取る（今の `check-markdown-links.py` の通常の検査と同じ）
- `escapes_plugin`
  - 事前条件: `plugin` は `resolve()` 済み
  - 事後条件: 前後の空白を除いた宛先が次のどれかなら偽
    - 空
    - `#` で始まる
    - URL のスキームを持つ
    - `//` か `/` で始まる
    - `{` か `}` を含む
  - 事後条件: ほかは `#` より前をパーセント復号して文書のディレクトリから解決し、`plugin` の外なら真。宛先の実在は見ない
- `main`
  - 事後条件: 指摘が無ければ標準出力へ 1 行出して 0。あれば標準エラーへ次の行を出して 1。先頭に `Plugin link check failed:`、続けて 1 件ごとに `- <ルートからの文書のパス>: link escapes plugin: <書かれたままの宛先>`
  - 副作用: 文書を読む。書き込まない

モジュールの先頭は、今の `scripts/` の検査と同じく `require("md")` の後に `md` を読み込む。このファイルは `check-plugin-refs.py` の走査の対象（`scripts/check-*`）である。そのため、実在しない `plugins/ndf/` のパスを説明やコメントに書かない。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `plugin_files` | git で一覧を取れない | `root` が git の最上位でない、git が無い | git の終了コードと `OSError` | 既定値で続ける（ディレクトリを辿る） | 出さない | 後始末は要らない。再実行できる |
| `main` | 外向きリンクがある | 文書の書き方 | `escapes_plugin` | 全部の文書を調べ終えてから止める | 上の 2 種類の行、終了コード 1 | 文書を直して再実行する |
| `main` | 文書を UTF-8 で読めない | 壊れたファイル | 読み取りの例外 | 止める | 例外の表示、終了コード 1 | ファイルを直して再実行する |
| `main` | 依存を用意できない | uv を入れられない | `require("md")` | 止める | `require` の出力、終了コード 69 | 通信を直して再実行する |

`--root` の下に `plugins/` が無いときは、対象 0 件として終了コード 0 で終わる。

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `INLINE_HTML_RE` | 定数 | `scripts/check-plugin-links.py` | `<a ... href="...">` の宛先を取る正規表現（今の `check-markdown-links.py` から移す） |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `plugin_files` | `check-markdown-links.py` の `_git_markdown_files`・`iter_markdown_files` | 同ファイルを読んだ | 考え方を使う。元のファイルは削るので、`plugins/` の下に絞った 1 関数へまとめて移す |
| `skill_documents` | `shipped_skill_dirs`、`scripts/lib/plugin_families.py` | `check-markdown-links.py` を読んだ、`validate-runtime-plugins.sh` の呼び出しの説明を読んだ | 使えない。どちらも `manifests/` を持つプラグインに限られ、決定 3 の対象より狭い |
| `link_targets` | `md.links`・`md.blockquote_lines`・`md.html_fragments` | `scripts/lib/md.py` を読んだ | 使う |
| `escapes_plugin` | `should_skip`・`target_path`・`_plugin_failures` | `check-markdown-links.py` を読んだ | 考え方を使い、範囲の判定だけを移す |
| `main` | `check-markdown-links.py` の `main` | `check-markdown-links.py` を読んだ | 出力の形を引き継ぐ |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `plugin_files` | git でない一時ディレクトリで文書を読む | git の作業ツリーで、無視されたディレクトリの外向きリンクを読まない。未追跡の新しい文書は読む | — |
| `skill_documents` | `manifests/` の無いプラグインと、`plugins/mcp/<名前>/` の形のプラグインの Skill が対象になる | `skills/` の直下の文書と、`plugin.json` の無いディレクトリは対象外 | — |
| `link_targets` | Markdown のリンクと `<a href>` を取る | 画像・コード・引用の中は取らない | — |
| `escapes_plugin` | プラグインの中の無いファイルへのリンクは偽 | 外部の URL、`/` で始まる宛先、`{}` を含む宛先、`#見出し` だけの宛先は偽。パーセント符号化と `#見出し` の付いた外向きは真 | — |
| `main` | 指摘なしで 0 | `plugins/` が無くても 0 | 外向きリンクで 1。出力に文書のパスと書かれたままの宛先 |

## `scripts/check-markdown-links.py` の削除

満たす決定: 決定 1・2、受け入れ条件 1・2

スクリプトと `scripts/tests/test_check_markdown_links.py` を削る。テストのうち、配る Skill の外向きリンクを確かめる 2 件の内容は、`test_check_plugin_links.py` へ移す。ほかの観点は移さない。

## `scripts/lib/md.py`

満たす決定: 決定 2、受け入れ条件 6

この詳細設計では、削るスクリプトだけが使っていた「見出しのアンカー」と「行の中の位置の指定」を削る。次の関数は変えない: `md_tokens`・`fenced_lines`・`blockquote_lines`・`plain_text`・`md_sections`・`section_named`。

削るものは次のとおりである。

- `heading_anchor`、`Heading.anchor`、`Link.raw`、`_POS`、`_mark_positions`、`_flush_positions`、`_Lines`、`_parsed`
- 使わなくなる読み込み（`unicodedata`・`bisect_left`）

モジュールの説明からは、アンカーと `check-markdown-links.py` の記述を除く。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `links` | `scripts/lib/md.py` | 変更 | `(text: str) -> list[Link]`（`located` を削る） | インラインのリンクの宛先・文字列・行を返す |
| `html_fragments` | 同上 | 変更 | `(text: str) -> list[HtmlFragment]`（`located` を削る） | HTML の断片を、親の段落などの行と一緒に返す |
| `_tokens` | 同上 | 変更 | `(text: str) -> tuple[Token, ...]`（`located` を削る） | 解析の結果をキャッシュして返す |
| `_md_parser` | 同上 | 変更 | `() -> MarkdownIt`（`located` を削る） | 解析器を 1 つ作る |
| `headings` | 同上 | 変更 | `(text: str) -> list[Heading]`（`Heading` は `level`・`title`・`line`） | 見出しを返す。アンカーと重複の番号は作らない |

`_tokens` は `lru_cache(maxsize=16)` を直接持つ。引数が 1 つになり、呼び方の違いでキャッシュのキーが分かれることが無くなるためである。

### 単体テストの観点

| 関数 | 正常 |
| --- | --- |
| `links`・`html_fragments` | `test_check_plugin_links.py` の `link_targets` の観点で確かめる |
| `headings` | `section_named` を使う `test_doc_staleness.py` が今のまま通る |
| `_tokens`・`_md_parser` | `test_doc_staleness.py` と `skill-shell-vars` のテストが今のまま通る |

## `scripts/validate-runtime-plugins.sh`

満たす決定: 決定 1、受け入れ条件 3・4

`check-markdown-links.py` を打つ行を、次の 2 行に替える。位置は同じである。

```bash
run python3 "$ROOT_DIR/scripts/check-plugin-links.py" --root "$ROOT_DIR"
run python3 "$ROOT_DIR/scripts/check-legacy-script-calls.py" --root "$ROOT_DIR"
```

`set -euo pipefail` のため、前の行が落ちると後の行は打たれない。

テストでは、`test_validate_wiring.py` の `invocation_lines` が調べるスクリプト名を引数に取るようにする。2 つの検査それぞれで「呼び出しの行がある」「`--root` を渡す」を確かめる。

## `.github/workflows/runtime-plugin-validate.yml`

満たす決定: 決定 1・7、受け入れ条件 12

ジョブ `markdown-link-check` を丸ごと削る。ジョブの中にある、旧い呼び出しの検査の説明コメントは、`validate-runtime-plugins.sh` の呼び出しの行の上へ移す。起動の条件（`on`）は変えない。

## `scripts/check-plugin-refs.py`

満たす決定: 決定 4、受け入れ条件 1・5

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `check_current` | `scripts/check-plugin-refs.py` | 変更 | `(root: Path, refs: list[Ref]) -> Outcome`（変えない） | `.md` でないファイルにある参照だけ、今の `plugins/ndf/` に実在するかを判定する |

- 結果の `metrics.refs` は、判定した参照の件数にする
- `collect_refs`・`SCAN_PATHSPEC`・`check_swapped`・`apply_table` は変えない
- モジュールの説明の `check --tree current` の行に、`.md` の中の参照は判定しないと書く

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `check_current` | 存在しないパスを `AGENTS.md` だけが指すときは終了コード 0 | 同じ無いパスを `.md` と workflow の両方が指すと、指摘は workflow の 1 件 | workflow・設定・コードが指す無いパスで終了コード 1（今のテスト `test_current_tree` が通る） |

## テスト・設定・説明の追随

満たす決定: 決定 1、受け入れ条件 11・12・14

| ファイル | 変える中身 |
| --- | --- |
| `scripts/check-skill-repo-assumptions.py` | `DOC_WORDS` と `SCRIPT_WORDS` の `check-markdown-links` を、キーと正規表現の両方とも `check-plugin-links` にする |
| `scripts/tests/test_check_required_checks.py` | 必須の一覧の定数から `markdown-link-check` を外し、定数名とコメントの件数を 1 減らした数に合わせる |
| `scripts/pytest-shard-seconds.json` | `test_check_markdown_links.py` の行を削る。新しいテストの行は足さない（実測で作り直す表のため） |
| `scripts/ci-heavy-skip.py` | 説明の「行数の上限・リンク・古さ」を「行数の上限・古さ」にする |

## `.ndf/project.json`

満たす決定: 決定 1、受け入れ条件 11・12

次の表の項目を削る。ジョブの削除と同じ実装の単位（実装を PR に分ける単位）にする（設計書の「影響と危険」）。

| キー | 削るもの |
| --- | --- |
| `test.suites` | `name` が `markdown-link-check` の項目 |
| `ci.required_checks` | `markdown-link-check` |
| `workflow.unit_required_checks` | キーごと（実装の開始前にこのスプリントのためだけに足す。実装計画の「実装の開始前の準備」） |
| `docs.tested` | `docs/specifications/doc-consistency-checks.md` と `test_check_markdown_links.py` を組にした項目 |

`docs/specifications/doc-consistency-checks.md` を名指すテストは、削る `test_check_markdown_links.py` だけである。そのため組ごと削る（2026-11-30 に `git grep -n doc-consistency-checks -- '*.py'` で確かめた）。

## main の ruleset

満たす決定: 決定 7、受け入れ条件 12・13

ファイルの変更は無い。必須のチェックから `markdown-link-check` を外す操作の順と確かめ方は、設計書の「処理の流れ」が持つ。

## 製品の 5 つの Skill と `AUTHORING.md`

満たす決定: 決定 5、受け入れ条件 7〜10・15

文書ごとの変える中身は、設計書の「構成要素」の下の表が持つ。`AUTHORING.md` は、消すスクリプトの名前を書いている。その名前を残したままスクリプトを削ると、`check-legacy-script-calls.py` が実体の無いスクリプト名として落とす。そのため、`AUTHORING.md` はスクリプトの削除と同じ実装の単位で直す。

## 指示書・案内・確定仕様

満たす決定: 決定 1・6、受け入れ条件 11

| ファイル | 変える箇所と変え方 |
| --- | --- |
| `AGENTS.md` | `.md` の文言を照合するテストを書かないという行から、参照切れをチェックスクリプトが見るという記述を削る。テストを書かない決まりは残す |
| `CONTRIBUTING.md` | 手元で打つコマンドの `check-markdown-links.py` の行と、貢献の例の「リンク切れの修正」を削る |
| `.github/pull_request_template.md` | `check-markdown-links.py` のチェック項目を削る |
| `issues/README.md` | 「完了した課題の扱い」の、固定のコミットの URL へ付け替える指示を削る |
| `docs/specifications/` の 22 ファイル | 検査を打つ・CI が落とす・リンクを付け替えて保つという記述を直す（`doc-consistency-checks.md` の直した後の形は、設計書の「設計の結果」の下の段落）。直す箇所の候補は `git grep -nE 'check-markdown-links|markdown-link-check|リンク' -- docs/specifications` で引く |

`docs/ndf-swap-doc-destinations.md` にもスクリプト名があるが、変えない。終わった入れ替え（11.0.0）の扱いを決めた表で、今の振る舞いを述べる確定仕様ではないためである。
