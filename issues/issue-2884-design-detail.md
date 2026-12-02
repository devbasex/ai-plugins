# #2884 の詳細設計: 用語集を 1 語 1 ファイルで保存し、旧い形から移す

設計書 [issue-2884-design.md](./issue-2884-design.md) の構成要素を、ファイルと関数の粒度へ下ろした文書である。決定と規則（ファイル名の導き方・読み込みの止まる条件・`split` の手順など）は設計書にあるので、ここへは写さず、節の名前と決定の番号で指す。ここで決めるのは、どのファイルのどの関数がそれを受け持つか、各関数の入力・返り・失敗の扱いである。

この設計では、本体の保存の形を知るモジュールをストア（`glossary_store.py`）1 つにし、`init` と `split` は別のモジュール（`glossary_migrate.py`）に置く。`glossary_decide.py` は保存先を知らないまま、文書の本文だけを作る。

## 地図

パッケージ・モジュール構成（触るコードだけ。`*` は新設）:

```text
plugins/ndf/src/ndf/
├── domains/records/
│   ├── glossary_store.py *    … 本体の読み書き・名前の規則・パスの安全
│   ├── glossary_migrate.py *  … init と split
│   ├── glossary.py            … 設定の読み・文書の作成・文書の保存先の守り
│   ├── glossary_decide.py     … 文書の本文を作る・意味の説明に残った廃止した語を見つける
│   ├── spec.py                … 確定仕様化の語の書き戻し
│   ├── cli.py                 … init・split のサブコマンドと、止まったときの出力
│   └── __init__.py            … モジュールの一覧の行
└── checks/words.py            … 禁止語の読み込みと、代わりに書く語
scripts/lib/diff_kinds.py      … 文書のみの変更の判定
```

依存の向き: `cli` → `glossary_migrate` → `glossary` → `glossary_store`・`glossary_decide`。`spec` は `glossary`・`glossary_store` を、`checks/words.py` は `glossary_store` だけを呼ぶ。`glossary_decide` は何も呼ばず、`glossary_store` は `jsonfile` と書き込みの補助（下の「既存の部品の再利用」）だけを呼ぶ。`glossary_migrate` は無視の確かめに `project.write.check_ignored` を呼ぶ。上へ戻る向きは無いので循環しない。型の関係の図は設計書に無く、この設計で型を足すのは例外 1 つとデータクラス 1 つだけなので、描かない。

| パス | 種類 | 役割 1 文 | 依存する先 | クラスまたはモジュール | メソッドと最上位の関数 |
| --- | --- | --- | --- | --- | --- |
| `plugins/ndf/src/ndf/domains/records/glossary_store.py` | 新設 | 本体を読んで辞書にし、語を 1 ファイルずつ書き、名前とパスの規則を持つ | `jsonfile`・`relay.signals`（書き込み） | `StoreError` | `is_legacy`・`check_context_id`・`term_key`・`term_filename`・`path_key`・`name_to_term`・`safe_path`・`check_separate`・`read`・`build_tree`・`format_term`・`write_term`・`readme_text`・`tree_digest` |
| `plugins/ndf/src/ndf/domains/records/glossary_migrate.py` | 新設 | 用語集を新しく用意し（`init`）、旧い形の本体を新しい形へ移す（`split`） | `glossary`・`glossary_store`・`glossary_decide`・`project.write`（`check_ignored`） | `SplitOutcome` | `init`・`split`・`guide_text`、手順ごとの内部の関数 7 つ |
| `plugins/ndf/src/ndf/domains/records/glossary.py` | 変更 | 設定から保存先を求め、文書を `.ndf/glossary-doc/` へ作る | `glossary_store`・`glossary_decide`・`files` | `GlossaryError` | `layout`（変更）・`legacy_layout`（新設）・`load`（変更）・`doc_dir_items`（新設）・`render`（変更） |
| `plugins/ndf/src/ndf/domains/records/glossary_decide.py` | 変更 | 辞書から文書の本文を作る（保存先を知らない） | なし | `Layout`・`RenderError` | `render_files`（変更）、`DOC_MARK`（新設の定数） |
| `plugins/ndf/src/ndf/domains/records/spec.py` | 変更 | 確定仕様化で変わった語のファイルだけを書き戻す | `glossary`・`glossary_store`・`spec_decide` | — | `_glossary`（変更） |
| `plugins/ndf/src/ndf/domains/records/cli.py` | 変更 | `init`・`split` のサブコマンドを足し、止まった理由を `items` へ並べる | `glossary_migrate` ほか | — | `_glossary_init`・`_glossary_split`（新設）、`_glossary_render`・`_spec`・`_run`・`_parser`（変更） |
| `plugins/ndf/src/ndf/domains/records/__init__.py` | 変更 | モジュールの一覧の行に 3 つのモジュールの名前を足す | — | — | — |
| `plugins/ndf/src/ndf/checks/words.py` | 変更 | 禁止語を、新しい本体から読み、当てはまるすべての語で代わりを示す | `glossary_store` | `BannedWords` | `banned_words`・`_words_from`・`_standalone_from`（変更）、`_replacements`・`_choices`（新設） |
| `scripts/lib/diff_kinds.py` | 変更 | 用語集の本体をディレクトリ配下のパターンとして文書に数える | — | — | `_glossary_decl_files`（変更） |
| `plugins/ndf/contracts/domains/ndf-files.json`・`plugins/ndf/contracts/schemas/ndf-settings/glossary.schema.json`・`plugins/ndf/docs/contracts/ndf-settings.md`・`plugins/ndf/skills/requirements-design/references/glossary-format.md` | 変更 | 設定の項目を新しい形にそろえる（`format` は `json-files` だけ・`document`、`document_dir` を外す） | — | — | — |
| `plugins/ndf/skills/plan-to-spec/SKILL.md`・`plugins/ndf/skills/requirements-design/SKILL.md`・`plugins/ndf/skills/development-workflow/references/glossary.md`・`plugins/ndf/src/ndf/checks/README.md` | 変更 | 手順書の本体のパス・用語集を指す先・`init` を打つ手順を直す | — | — | — |
| `.ndf/glossary.json`・`.ndf/project.json`・`.github/workflows/glossary.yml`・`.github/workflows/script-structure.yml` | 変更 | このリポジトリの設定と CI の `source` のパスを直す | — | — | — |

## 本体の読み書き（`glossary_store.py`）

満たす決定: 決定 1・2・4・9、受け入れ条件 1〜5

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `StoreError` | `glossary_store.py` | 新設 | `class StoreError(ValueError)`。属性 `reason: str`・`items: list[dict[str, Any]]` | 止まった理由の分類（`reason`）と、利用者へ返す `items` を持つ例外 |
| `is_legacy` | 同上 | 新設 | `is_legacy(config: Mapping[str, Any]) -> bool` | 設定の `format` が無いか `json` なら True、`json-files` なら False を返す |
| `check_context_id` | 同上 | 新設 | `check_context_id(cid: str) -> None` | コンテキストの id が規則（設計書の「コンテキストの id の規則」）に合うかを確かめる |
| `term_key` | 同上 | 新設 | `term_key(term: str) -> str` | 「同じ語」の比べるキー（NFC にして `casefold`）を返す |
| `term_filename` | 同上 | 新設 | `term_filename(term: str) -> str` | 語から語ファイルの名前（`.json` 付き）を導く |
| `path_key` | 同上 | 新設 | `path_key(filename: str) -> str` | 「同じパス」のパスのキー（NFD → `casefold` → NFD）を返す |
| `name_to_term` | 同上 | 新設 | `name_to_term(filename: str) -> str` | 導いた名前から語を戻す（`%XX` を戻して NFC にする）。読み込みを通った本体の名前にだけ使う |
| `safe_path` | 同上 | 新設 | `safe_path(root: Path, rel: str) -> Path` | `root` からの相対パスを、リポジトリの外に出ない・シンボリックリンクでない場合だけ返す |
| `check_separate` | 同上 | 新設 | `check_separate(root: Path, source: str) -> None` | 本体のディレクトリと `.ndf/glossary-doc/` が実パスで重ならないことを確かめる |
| `read` | 同上 | 新設 | `read(root: Path, source: str) -> dict[str, Any]` | 本体を読み、`{contexts, terms}` の辞書（`glossary_decide` の入力と同じ形）で返す |
| `build_tree` | 同上 | 新設 | `build_tree(g: Mapping[str, Any]) -> dict[str, str]` | 旧い形の辞書から、本体のすべてのファイルを 本体からの相対パス → 本文 で組む |
| `format_term` | 同上 | 新設 | `format_term(term: Mapping[str, Any]) -> str` | 語ファイルの本文を固定の形（字下げ 2・項目 1 行・順序固定・末尾の改行）で組む |
| `write_term` | 同上 | 新設 | `write_term(root: Path, source: str, context: str, term: Mapping[str, Any]) -> str` | 語ファイルを 1 つ書き、根からの相対パスを返す |
| `readme_text` | 同上 | 新設 | `readme_text() -> str` | 本体の `README.md` の固定の本文（1 行目がマーカー）を返す |
| `tree_digest` | 同上 | 新設 | `tree_digest(root: Path, source: str) -> str` | 本体の下のすべてのファイルの内容を表す SHA-256 を返す（`split` の進行の記録が使う） |

- `StoreError`
  - 事後条件: `reason` は設計書の `split` の表の理由と、この設計で足す 3 つ（`no_store`・`invalid_file`・`legacy_format`）のどれかである。`items` は 1 件以上で、項目の形は設計書の表のとおり。`invalid_file` の項目は `{path, detail}`、`no_store` と `legacy_format` は `{path, reason}`
- `term_filename`
  - 事前条件: `term` は空でない文字列
  - 事後条件: 返す名前は NFC で、パスの区切り・予約文字・書式文字を含まず、UTF-8 で 255 バイト以下。同じ語からは常に同じ名前が返る
- `read`
  - 事後条件: `contexts` は id の昇順、`terms` は（コンテキストの id、語）の昇順（コードポイント順）。各語の辞書は項目に `context` を持つ。ファイルに設計書の項目表に無い項目があれば、そのまま辞書に残す（読み込みはそれを理由に止まらず、書き戻しも落とさない）
  - 副作用: 本体の下のファイルを読むだけ
- `build_tree`
  - 事前条件: `g` は旧い形（`contexts[]`・各語が `context` の項目を持つ）
  - 事後条件: 返す辞書の名前は `README.md`・`contexts/<id>.json`・`terms/<id>/<語のファイル名>`。`term` は NFC にして書く。`format_term` と同じ形で組む
- `write_term`
  - 事前条件: `contexts/<context>.json` が既にある。`term` に `context` の項目があっても、書かない
  - 事後条件: 語の本文は NFC の `term` を持つ。同じ名前のファイルがあれば中身を置き換え、無ければ同じコンテキストの語と重ならないことを確かめてから足す。名前の重なりの判定には、同じコンテキストの既存のファイル名から `name_to_term` で戻した語を使う（ファイルを開かない）
  - 副作用: 1 ファイルを一時ファイル経由で書き換える

### 処理の手順

`term_filename` は次の順に当てる。前の置き換えの結果に次を当てる。

| 順 | 条件 | 結果 |
| --- | --- | --- |
| 1 | 常に | `term` を NFC にする |
| 2 | `% / \ : * ? " < > \|`・制御文字（U+0000〜U+001F）・一般カテゴリ `Cf` の文字 | その文字を `%` と UTF-8 のバイトの大文字 16 進 2 桁（複数バイトなら連ねる）に置き換える |
| 3 | 先頭が `.` | 先頭の 1 文字を `%2E` にする |
| 4 | 末尾が `.` か空白 | 末尾の 1 文字を `%2E`・`%20` にする（置き換えた後の末尾は `E` か `0` で、`.` でも空白でもない） |
| 5 | 最初の `.` より前の部分を取り、末尾の空白を除いて大文字小文字を区別せずに比べると、設計書の予約デバイス名に当たる（`ntpath.isreserved` と同じ判定。上付きの `¹`・`²`・`³` を含む） | 先頭の 1 文字を `%XX` にする |
| 6 | 常に | 末尾に `.json` を付ける。UTF-8 で 255 バイトを超えれば `name_too_long` |

`read` は次の順に進み、止まる条件はすべて集めてから、まとめて 1 つの `StoreError` で返す（最初の 1 件で止めない）。

| 順 | 見ること | 当たったときの `reason` |
| --- | --- | --- |
| 1 | `safe_path` で本体のディレクトリ（`source`）を確かめる | `outside_repo` |
| 2 | 本体のディレクトリと `README.md` がある | 無ければ `no_store` |
| 3 | `contexts/` の各ファイル。ファイル名（NFC）が `<id>.json`、`check_context_id` を通る。JSON のオブジェクトで、`name` が空でない文字列 | `invalid_context_id`・`invalid_file` |
| 4 | `terms/` の各ディレクトリに対応する `contexts/<id>.json` がある | 無ければ `invalid_file`（`detail` に対応するコンテキストが無いと書く） |
| 5 | `terms/<id>/` の各ファイル。ファイル名（NFC）が `.json` で終わる。JSON のオブジェクトで、`term` と `meaning` が空でない文字列。`term` が NFC である。`term_filename(term)` がファイル名（NFC）と完全に一致する | `invalid_file`（`detail` に原因）・`name_too_long` |
| 6 | 同じコンテキストの語の `term_key` が重ならない。`path_key` も重ならない | `duplicate`・`name_collision` |
| 7 | 上のどれにも当たらなければ、並べて返す | — |

上の手順の中で、`contexts/` と `terms/<id>/` の下に `.json` 以外のファイルやディレクトリがあれば `invalid_file`、シンボリックリンクがあれば `outside_repo` にする。ディレクトリは `safe_path`（実パスを解く）で確かめ、ファイルは `os.scandir` の `is_symlink` で確かめる（約 1,330 ファイルのそれぞれで実パスを解くと、設計書の性能の見積り 15〜17 ms を超えうるため）。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `read` | 上の表の 1〜6 | 本体の欠け・形の誤り・名前の重なり | `read` の中 | `StoreError` を投げる（何も作らない） | 呼び元が `precondition` に `items` を並べて返す。終了コードは 1 | 何も書かないので、本体を直して打ち直す |
| `write_term` | `duplicate`・`name_collision` | 新しく足す語が、同じコンテキストの語と重なる | `write_term` の中（書く前） | `StoreError` | 同上 | 書かない。語を直して打ち直す |
| `write_term` | `outside_repo`・`invalid_context_id`・`name_too_long` | パスかコンテキストの id か名前の規則に反する | 同上 | `StoreError` | 同上 | 書かない |
| `write_term` | `invalid_file` | `contexts/<context>.json` が無い | 同上 | `StoreError` | 同上 | 書かない。コンテキストを足してから打ち直す |
| `write_term` | 書き込みの失敗 | ディスクの容量・権限 | 一時ファイルの書き込み | `OSError` を呼び元へ返す | 呼び元の既存の扱い（`precondition`） | 一時ファイルを残すが、名前の先頭が `.` で `.json` で終わらないので、次の `read` は `invalid_file` で止まる。消して打ち直す |
| `build_tree` | `duplicate`・`name_collision`・`invalid_context_id`・`name_too_long` | 旧い本体に重複・重なり・規則違反がある（`context` が `contexts` に無い語を含む） | `build_tree` の中 | すべて集めて `StoreError`（`items` に全件） | `split` の手順 2 で `precondition` | 何も書かない。旧い本体を直して打ち直す |
| `is_legacy` | `format` が `json`・`json-files` のどちらでもない | 設定の誤り | `is_legacy` の中 | `StoreError`（`reason: legacy_format`、`detail` に値） | `precondition` | 設定を直す |
| `safe_path` | 外を指す・シンボリックリンク | 設定の値・実際のファイル | `safe_path` の中 | `StoreError`（`outside_repo`） | `precondition` | 何も触らない |

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `DOC_DIR` | 定数 | `glossary_store.py` | `.ndf/glossary-doc`（`glossary.py`・`glossary_migrate.py` もここから引く） |
| `README`・`CONTEXTS_DIR`・`TERMS_DIR` | 定数 | `glossary_store.py` | `README.md`・`contexts`・`terms` |
| `README_MARK` | 定数 | `glossary_store.py` | `<!-- ndf records glossary が作る。手で直さない -->` |
| `TERM_KEYS`・`CONTEXT_KEYS` | 定数（書く項目の順序） | `glossary_store.py` | 設計書の項目表の順。ファイルにこれ以外の項目があれば、その後に項目名の昇順で書く |
| `CONTEXT_ID`・`MAX_ID_LENGTH`・`RESERVED_IDS` | 定数 | `glossary_store.py` | 設計書の「コンテキストの id の規則」の値（正規表現・64・予約デバイス名） |
| `ESCAPED`・`MAX_NAME_BYTES` | 定数 | `glossary_store.py` | `% / \ : * ? " < > \|` と 255 |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `read` | `jsonfile.read_object` | `jsonfile.py` を読んだ | 使う（JSON のファイルを読んでオブジェクトを返す。エラーは `StoreError` へ包む） |
| `write_term` | `relay.signals.replace_text`（一時ファイルへ書いて名前を変える） | `grep -rn "def replace_text\|def write_file\|os.replace" src/ndf` | 使う。`slot_pool.replace_text` は親ディレクトリを作らず使えない。`records` から `relay` を呼ぶ向きが `ndf check` の規則に通るかは、実装で確かめる |
| `safe_path` | `release.plugins.inside` | `grep -rn "is_relative_to\|def inside" src/ndf` | 使えない（シンボリックリンクそのものを拒まず、例外が `PluginsError` で、`records` の例外と合わない） |
| `term_filename` | `urllib.parse.quote` | `grep -rn "urllib.parse" src/ndf` | 使えない（日本語を含む全体を符号化し、置き換える文字を選べない）。`name_to_term` の戻しには `urllib.parse.unquote` を使う |
| `tree_digest` | `hashlib.sha256` | `grep -rn hashlib src/ndf` | 標準ライブラリを直接使う（ファイルの相対パスと内容を、パスの昇順に `パス\0内容\0` で連ねてハッシュにする） |
| ほか（`is_legacy`・`check_context_id`・`term_key`・`path_key`・`check_separate`・`build_tree`・`format_term`・`readme_text`） | 同じ責務の関数 | `grep -rn "casefold\|unicodedata\|isreserved" src/ndf` | 無い（`casefold` は `mvv_gate`・`mvv_decide` で別の用途の文字列の比較に使うだけ、`unicodedata` は表示幅の計算だけ）。新設する |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `term_filename` | 日本語の語・`step / alive / worker / attention`・`%` を含む語が往復する（`name_to_term` で元に戻る） | 255 バイトちょうどと 256 バイト・`NUL`・`nul .txt`・`COM¹`・先頭と末尾の `.`・末尾の空白・U+200D を含む語 | 256 バイトで `name_too_long`・空文字 |
| `read` | 小さな本体（コンテキスト 2・語 3）が辞書になり、並びが昇順。`README.md` だけの本体が空の辞書になる | `index` のコンテキスト・語 0 件のコンテキスト・NFD の名前 | 上の表の 1〜6 の各行。`A.json` と `%41.json` が `invalid_file`。`ΐ` と `Ϊ́` が `name_collision`。`API` と `api` が `duplicate`。シンボリックリンクが `outside_repo`。複数の違反が `items` に全件並ぶ |
| `write_term` | 新しい語が足され、読み戻すと等しい。既存の語の意味だけを直せる（自分自身を重なりに数えない） | 項目のすべてを持つ語・未知の項目を持つ語（落とさない） | 重なる語・コンテキストが無い・外を指すパス |
| `build_tree` | `format_term` と同じ本文になる。`README.md` を含む | 重複 0 件の 1,301 語相当 | 3 組の重複・重なり・規則違反の id がすべて `items` に出る |
| `safe_path`・`check_separate` | 内側のパスを返す。重ならないパスを通す | 本体が `.ndf/glossary-doc` の中と、その外側 | `..`・シンボリックリンク・絶対パス・重なり |
| `is_legacy` | `format` 無し・`json` が True、`json-files` が False | — | `yaml` で `StoreError` |
| `tree_digest` | 同じ内容で同じ値、1 バイト違うと違う値 | 空の本体 | — |

## 文書の作成（`glossary.py`・`glossary_decide.py`）

満たす決定: 決定 5・6・7、受け入れ条件 1・3

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `layout` | `glossary.py` | 変更 | `layout(root: Path) -> gd.Layout` | 設定から保存先を求める。`document`・`document_dir` は固定の `.ndf/glossary-doc/index.md`・`.ndf/glossary-doc/contexts` を返す。旧い形の設定は `StoreError`（`legacy_format`）で止める |
| `legacy_layout` | 同上 | 新設 | `legacy_layout(config: Mapping[str, Any]) -> gd.Layout` | 旧い形の設定から、旧い保存先（`document_dir` が無ければ `document` の拡張子を除いたディレクトリ）の `Layout` を返す |
| `load` | 同上 | 変更 | `load(root: Path, lay: gd.Layout) -> dict[str, Any]` | `glossary_store.read(root, lay.source)` を返す（呼び元のシグネチャは変えない） |
| `doc_dir_items` | 同上 | 新設 | `doc_dir_items(root: Path) -> list[dict[str, str]]` | `.ndf/glossary-doc/` の下に、マーカーの無いファイルを `{path, reason: "not_generated"}` で並べる。ファイルの種類ごとのマーカーの形は、設計書の「文書の保存先に置くもの」の表のとおり |
| `render` | 同上 | 変更 | `render(root: Path, check: bool) -> list[dict[str, str]]` | `check` なら読み込みと上限だけを確かめて空を返す。書くときは、文書の保存先の守りを通してから、書いたファイルを返す |
| `render_files` | `glossary_decide.py` | 変更 | `render_files(g: Mapping[str, Any], layout: Layout, mark: str = "") -> dict[str, str]` | 文書の本文を パス → 本文 で作る。`mark` が空でなければ、各ファイルの 1 行目に置く |
| `DOC_MARK` | 同上 | 新設 | 定数 `<!-- ndf records glossary render が作る。手で直さない -->` | 新しい `render` が作る md の 1 行目のマーカー |

- `render`
  - 事前条件: `check` でないとき、`doc_dir_items` が空
  - 事後条件: `.ndf/glossary-doc/` に、`.gitignore`（1 行目 `# ndf records glossary render が書く。手で直さない`、2 行目 `*`）・`index.md`・`contexts/<id>.md` がある。本体から消えたコンテキストの `contexts/<id>.md` は無い。書いたのは、中身が変わったファイルだけである。2 回続けて打つと、2 回目は空を返す
  - 副作用: `.ndf/glossary-doc/` の下の書き込みと、消えたコンテキストの表（`contexts/<id>.md`）の削除

### 処理の手順

`render`（`check` でないとき）は次の順に進む。

| 順 | 処理 | 止まる条件 |
| --- | --- | --- |
| 1 | `layout`・`check_separate`・`safe_path`（`.ndf/glossary-doc/` とその下） | `StoreError`（`outside_repo`・`legacy_format`） |
| 2 | `doc_dir_items` が空かを確かめる | 空でなければ `StoreError`（`not_generated`、`items` に全件） |
| 3 | `load`・`render_files(g, lay, DOC_MARK)` で全文を作る | 上限を超えれば `RenderError`（まだ何も書いていない） |
| 4 | `.gitignore`・`index.md`・`contexts/<id>.md` の順に、中身が違うものを一時ファイル経由で書く | 書き込みの失敗は `OSError` |
| 5 | `contexts/` の下の `.md` のうち、手順 3 の結果に無いものを消す（手順 2 で全部にマーカーがあると分かっている） | — |

`check` のときは、手順 1 と 3 だけを行い、手順 2 を通さない（書かないので、利用者のファイルがあっても止めない）。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `layout` | 設定が無い・`source` が無い | 設定の誤り | `layout` の中 | `GlossaryError`（今と同じ） | `precondition` | 設定を作る（`init`）か直す |
| `layout` | 設定が旧い形 | `format` が無いか `json` | 同上 | `StoreError`（`legacy_format`）。`split` を打つよう示す | `precondition`（`items`: `{path: ".ndf/glossary.json", reason: "legacy_format"}`） | `split` を打ってから打ち直す |
| `render` | マーカーの無いファイルがある | 利用者のファイル・旧い `render` の文書 | 手順 2 | `StoreError`（`not_generated`） | `precondition`（`items` に全件） | 何も書かない。ファイルを動かすか消して打ち直す |
| `render` | 上限を超える | コンテキストの語が多い | 手順 3 | `RenderError`（今と同じ） | `check_failed`（今と同じ） | 何も書かない |
| `render` | 書き込みの失敗 | 容量・権限 | 手順 4 | `OSError` | `precondition` | 一部のファイルだけが新しくなりうる。打ち直すと、違うファイルだけを書き直して完了する |

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| `render` と `render`（2 つの worktree は別のディレクトリなので重ならない。同じ作業場所での同時実行だけが対象） | `.ndf/glossary-doc/` の各ファイル | 取らない。どのファイルも一時ファイルから名前を変えるので、読む側は書きかけを見ない。同じ本体からは同じ本文ができ、どちらが最後に書いても結果は同じ | 何度打っても同じ。中断した後は打ち直すだけ |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `layout` | 新しい形の設定から、固定の文書のパスを返す。`max_lines` を持つ設定と持たない設定 | `max_lines` が上限の方針 `glossary.max-lines` の既定値と同じ | 旧い形で `legacy_format`・`yaml` で止まる |
| `legacy_layout` | `document_dir` がある設定とない設定（`docs/glossary.md` から `docs/glossary`） | 拡張子の無い `document` | — |
| `doc_dir_items` | マーカーのあるファイルだけなら空。保存先が無くても空 | `.gitignore` と `split.json` のマーカーの形（設計書の「文書の保存先に置くもの」の表） | マーカーの無い md・マーカーの無い `.gitignore`・マーカーの無い JSON |
| `render` | `.gitignore`・索引・表ができ、`git status --porcelain` が空。2 回目は空の返り | id が `index` のコンテキスト・上限ちょうどの行数（マーカーの 1 行を含む） | マーカーの無いファイルで何も書かない。上限超過で何も書かない。消えたコンテキストの表だけが消える。`--check` は利用者のファイルがあっても通る |
| `render_files` | `mark` を渡すと各ファイルの 1 行目に置く。渡さなければ今の本文と同じ | — | 上限超過で `RenderError` |

## 用語集の準備と移行（`glossary_migrate.py`）

満たす決定: 決定 6・7・8、受け入れ条件 4

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `SplitOutcome` | `glossary_migrate.py` | 新設 | `@dataclass(frozen=True)`。`state: str`（`migrated`・`already`）・`written: list[str]`・`removed: list[str]`・`kept_modified: list[str]` | `split` の結果 |
| `init` | 同上 | 新設 | `init(root: Path, source: str \| None) -> list[str]` | 用語集の設定と空の本体を、欠けたものだけ書く。書いたパスを返す（設計書の入出力のコントラクトの (1)〜(4)） |
| `split` | 同上 | 新設 | `split(root: Path, to: str \| None) -> SplitOutcome` | 旧い形の本体を新しい形へ移す（設計書の「`split` の手順と再実行」） |
| `guide_text` | 同上 | 新設 | `guide_text(source: str) -> str` | 旧い索引へ置く案内文書の固定の本文（`<source>/README.md` を指す。語の数やコンテキストの一覧を載せない） |
| `_prepare` | 同上 | 新設 | `_prepare(root: Path, config: Mapping[str, Any], to: str \| None) -> tuple[gd.Layout, str]` | 手順 1。旧い保存先と移行先を決め、すべてのパスを `safe_path` で確かめ、移行先を返す |
| `_read_old` | 同上 | 新設 | `_read_old(root: Path, lay: gd.Layout) -> tuple[dict[str, Any], str]` | 手順 2。旧い本体を読み、`version` が `1` で `build_tree` が通ることを確かめ、バイト列の SHA-256 と一緒に返す |
| `_missing_files` | 同上 | 新設 | `_missing_files(root: Path, to: str, files: Mapping[str, str]) -> list[str]` | 手順 3。移行先が無視の対象でないことを確かめ、既存のファイルが旧い本体から作る中身と一致することを確かめ、まだ無いファイルのパスを返す |
| `_write_new` | 同上 | 新設 | `_write_new(root: Path, to: str, g: Mapping[str, Any], files: Mapping[str, str], missing: Sequence[str]) -> str` | 手順 4。一時ディレクトリへ書いて読み戻して確かめ、無かったファイルだけを移す。新しい本体の `tree_digest` を返す |
| `_tidy_docs` | 同上 | 新設 | `_tidy_docs(root: Path, g: Mapping[str, Any], old: gd.Layout, to: str) -> tuple[list[str], list[str]]` | 手順 5。旧い文書を片付け、（消したパス、`kept_modified` のパス）を返す |
| `_drop_old` | 同上 | 新設 | `_drop_old(root: Path, old: gd.Layout, digest: str) -> None` | 手順 6。旧い本体を読み直して SHA-256 を比べ、同じなら消す |
| `_rewrite_config` | 同上 | 新設 | `_rewrite_config(root: Path, config: Mapping[str, Any], to: str) -> None` | 手順 7。`format`・`source` を書き換え、`document`・`document_dir` を消す（一時ファイル経由） |
| `_record` | 同上 | 新設 | `_record(root: Path, fields: Mapping[str, Any] \| None) -> dict[str, Any] \| None` | 進行の記録 `.ndf/glossary-doc/split.json` を、`fields` が `None` なら記録を読み、マーカー（`written_by`）を確かめる。空でない辞書なら書き、空の辞書なら消す |

- `init`
  - 事前条件: `source` が `None` なら既定の `docs/glossary`
  - 事後条件: 設定が `json-files` で `version: 1`・`source`・`check`（`paths`: `issues/*-requirements.md`・`issues/*-design.md`・`issues/*-design-decisions.md`・`issues/*-design-detail.md`、`term_sections`: `用語`）を持つ。本体の `README.md` があり、1 行目が `README_MARK`。書く順は `README.md`、設定（最後）。設定が既にあれば、設定の `source` を使い、`source` の引数が食い違えば `exists` で止める
  - 副作用: 設定と `README.md` の書き込み
- `split`
  - 事後条件: `migrated` なら、設定が `json-files`、移行先の本体が旧い本体と並びを除いて一致、旧い本体が無く、記録が無い。`already` なら何も変えない（残った記録だけは消す）
  - 副作用: 手順 4〜7 の書き込みと削除。`.ndf/glossary-doc/.gitignore` と `split.json` を書く
- `_record` の項目: `written_by`（`ndf records glossary split`）・`source`（旧い本体のパス）・`to`・`old_sha256`・`new_digest`（手順 4 の後）・`done`（終えた手順の番号の配列）

### 処理の手順

`split` は、記録と設定の状態で次のとおりに分かれる。

| 条件 | 結果 |
| --- | --- |
| 設定が `json-files` で、記録が無いか、記録の `to` が設定の `source` と違う | `already` で終わる |
| 設定が `json-files` で、マーカーを持つ記録の `to` が設定の `source` と一致する | 記録を消して `already` で終わる |
| 設定が旧い形で、旧い本体がある | 手順 1 から 7 まで進める（記録が既にあれば、マーカー・旧い `source`・`to` が一致するときだけ使い、`old_sha256` と `done` は手順 2 からやり直して置き換える） |
| 設定が旧い形で、旧い本体が無い | 記録があり、マーカー・旧い `source`・`to` が一致し、`done` に 6 があり、`tree_digest(to)` が `new_digest` と等しければ、手順 7 だけを行う。どれかが欠けるときは `missing_source` |

手順 5 の分岐（旧い `document`・`document_dir` の実パスが `.ndf/glossary-doc/` の中にあるか）と、一致の判定は次のとおり。

| 条件 | 結果 |
| --- | --- |
| 旧い文書が `.ndf/glossary-doc/` の中にある | 旧い本文（`render_files(g, old)`）と一致するファイルを消すだけにし、案内文書は置かない。一致しないファイルは `kept_modified` |
| 旧い表（`<document_dir>/<id>.md`）が無い | 済んだものとして飛ばす |
| 旧い表が旧い本文と一致する | 消す |
| 旧い索引が旧い本文と一致する | `guide_text(to)` に置き換える |
| 旧い索引が `guide_text(to)` と同じ | 済んだものとして飛ばす |
| 旧い索引が無い | 何もしない |
| 一致しない（手で直した・作り直していない） | 触らず `kept_modified` に入れる |
| 旧い本文が `RenderError` になる（旧い文書が上限を超えるとき） | 比べる本文が作れないので、旧い文書はすべて `kept_modified` にする |

- 手順 3 の無視の確かめ: 移行先に書くすべてのパス（`README.md`・`contexts/<id>.json`・`terms/<id>/<語>.json`）を、既存の `domains.project.write.check_ignored(root, rels)`（`git check-ignore -v -z --stdin` を 1 回打ち、終了コード 0 と 1 を成功として読む）に渡す。返った `rules` に入ったパスがあれば、`ignored` で止める（`items` にそのパス）。`error` が空でなければ、判定できなかったので `ignored`（`detail` に `error`）で止める。出力は `precondition` である。2026-12-02 に一時リポジトリで `git check-ignore` を確かめた結果は次のとおり
  - 一部が無視の対象のとき、出力は無視の対象のパスだけで、終了コードは 0
  - どれも無視の対象でなければ、出力は空で、終了コードは 1
  - パスを渡さなければ、終了コードは 128
  - 日本語のパスは、`-z` を付ければ引用符で囲まれずにそのまま出る
- 手順 4 は、移行先の既存のファイルと一時ディレクトリのファイルを合わせて `read` で読み、`contexts` と `terms` が旧い本体と並びを除いて一致するかを比べる。旧い本体の側は、比べる前に `term` だけを NFC にする（設計書の手順 4）

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `split` | `outside_repo` | 設定・移行先・旧い文書のパスが外を指す・シンボリックリンク・本体と文書の保存先が重なる | `_prepare` | `StoreError` | `precondition` | 何も書かない |
| `split` | `not_generated` | `.ndf/glossary-doc/` にマーカーの無いファイルがある | 手順 1 の後 | `StoreError` | 同上 | 何も書かない。ファイルを動かして打ち直す |
| `split` | `duplicate`・`name_collision`・`invalid_context_id`・`name_too_long` | 旧い本体の重複・重なり・規則違反 | `_read_old` | `StoreError`（全件） | 同上 | 何も書かない。旧い本体を直して打ち直す |
| `split` | 旧い本体の `version` が `1` でない・形が読めない | 旧い本体の誤り | `_read_old` | `StoreError`（`invalid_file`） | 同上 | 何も書かない |
| `split` | `ignored` | 移行先が `.gitignore` などで無視される | `_missing_files` | `StoreError`（`items` に無視されたパス） | 同上 | 何も書かない。移行先を変える |
| `split` | `exists` | 移行先に、旧い本体と中身の違うファイルか、旧い本体から作らないファイルがある。記録の `source`・`to` が今回と違う | `_missing_files`・`_record` | `StoreError`（`items` に全件） | 同上 | 何も書かない（上書きしない）。移行先を変えるか、ファイルを動かして打ち直す |
| `split` | `source_changed` | 手順 6 の直前に、旧い本体が手順 2 と違う | `_drop_old` | 手順 4 で書いた新しい本体のファイル（この実行が移したものだけ）と記録を消し、`StoreError` を投げる | 同上 | 打ち直すと、直された旧い本体から手順 1 をやり直す |
| `split` | `missing_source` | 旧い本体が無く、記録で手順 6 の完了を確かめられない | 「処理の手順」の最初の表の最後の行 | `StoreError`（設定は変えない） | 同上 | 旧い本体を戻すか、設定を手で直す |
| `split` | 書き込み・削除の失敗 | 容量・権限 | 手順 4〜7 | `OSError`。記録に終えた手順が残る | `precondition` | 打ち直すと、設計書の再実行の表のとおりに続く |
| `split` | 無視の判定ができない | リポジトリでない・`git` が使えない | 手順 3（`check_ignored` の `error`） | `StoreError`（`reason: ignored`、`detail` に `error`）。判定できないまま進めない | `precondition` | `git` の状態を直して打ち直す |
| `init` | `exists` | 設定が無く、本体の場所にマーカーの無い `README.md` がある。設定がある状態で `source` の引数が設定と違う | `init` の中 | `StoreError` | `precondition` | 何も書かない。`--source` を変えて打ち直す |
| `init` | `legacy_format` | 設定が旧い形 | `init` の中 | `StoreError`。`split` を打つよう示す | `precondition` | 何も書かない |
| `init` | `outside_repo` | `source` が外を指す・本体と文書の保存先が重なる | `init` の中 | `StoreError` | `precondition` | 何も書かない |

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| `split` と `split`（同じ作業場所） | 旧い本体・移行先・記録 | 取らない（設計の範囲外。同じ作業場所で同時に打たない）。手順 6 の直前の読み直しと、各手順の「無いものだけを書く」で、片方が先に進んだときは `source_changed` か `exists` で止まる | 設計書の再実行の表のとおり。何回打っても同じ結果 |
| `split` と、別の worktree が旧い本体を直す | 旧い本体 | 取らない。別の worktree の変更はコミットされるまで見えないので、`split` は作業場所の旧い本体だけを見る | — |

### ログと記録の出力

| 関数 | 出すもの | レベルまたは書き先 | 出さないもの |
| --- | --- | --- | --- |
| `split` | 終えた手順の番号・旧い本体と新しい本体の SHA-256 | 進行の記録 `.ndf/glossary-doc/split.json`（コミットしない） | 語の本文 |
| `split`・`init` | 書いた・消した・`kept_modified` のパス | 結果 JSON の `items` | — |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `init`・`split` と手順ごとの関数 | 用語集を移す・分ける既存の処理 | `grep -rn "split\|migrate" src/ndf/domains/records` | 無い（`slot_pool`・`relay.signals` に書き込みの補助だけがある）。新設する |
| `_missing_files` の無視の確かめ | `domains.project.write.check_ignored` | `grep -rn "check-ignore" src/ndf` | 使う（終了コード 1 を成功として読み、判定の失敗を `error` で返す。`records` から `project` を呼ぶ向きが `ndf check` の規則に通るかは、実装で確かめる） |
| `_rewrite_config`・`_record` | `relay.signals.replace_text`・`jsonfile.read_object` | 上のストアの行と同じ | 使う |
| `guide_text`・`SplitOutcome` | 同じ責務 | `grep -rn "guide\|案内" src/ndf/domains/records` | 無い。新設する |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `init` | 設定も本体も無い所へ、`README.md` と設定が書かれ、`render --check` と `ndf check` が通る。2 回目は何も書かない | `--source` で別の場所・設定だけがあり `README.md` が無い状態（`README.md` だけ書く） | マーカーの無い `README.md`・旧い形の設定・食い違う `--source`・外を指す `source` |
| `split` | 小さな旧い本体（`document` と表を持つ）が新しい形へ移り、設定が `json-files`。旧い本文と一致する旧い表が消え、索引が案内文書になる。`format` が無い設定も移る。もう一度打つと `already` | 手順 4 の途中・手順 5 の途中・手順 6 の後・手順 7 の後に止めた状態から打ち直して完了。旧い文書が `.ndf/glossary-doc/` の中にある設定 | 重複・重なり・規則違反で何も書かない。手で直した旧い表が `kept_modified`。移行先の中身の違うファイルで `exists`。無視の対象の移行先で `ignored`。手順 2 の後に旧い本体を書き換えて `source_changed`（新しい本体のファイルが消える）。記録の無い手順 6 の後で `missing_source`。マーカーの無い `split.json`・利用者のファイルで `not_generated` |
| `_missing_files` | 既に一致するファイルがあるとき、無いものだけを返す | すべてあるとき空 | 違う中身・作らないファイル |
| `guide_text` | `<source>/README.md` を含む。語の数を含まない | — | — |

## 確定仕様化の書き戻し（`spec.py`）

確定仕様化は、実装の後に、設計書の内容を `docs/specifications/` の仕様書へ移す工程である（設計書の「今の姿」）。

満たす決定: 決定 6・9、受け入れ条件 3

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `_glossary` | `spec.py` | 変更 | `_glossary(root: Path, removed: set[str], texts: Mapping[str, str], overrides: Mapping[str, str]) -> list[str]` | 語の `source` を付け替え、変わった語のファイルだけを書き戻して、書いた語ファイルのパスを返す |

- `_glossary`
  - これまで: 本体の 1 ファイルを書き直し、`glossary.render` で文書を作り直して、本体のパスと文書のパスを返していた
  - この設計では: `load` で辞書を読み、`plan_glossary` の結果の `plan.sources` の語（`(context, term)`）だけを `write_term` で書き戻す。文書は作らず、返すのは書いた語ファイルのパスだけである（結果の `items[].path` にも、`-m` を渡したときのコミットの対象にも `.ndf/glossary-doc/` が入らない）。上限の確かめは、書く前に `render_files(applied, lay, DOC_MARK)` を呼んで本文を作るだけで行う（文書は書かない）
  - 事前条件: 設定が新しい形
  - 副作用: 変えた語のファイルの書き込み。`plan` が無い（移す語が無い）ときは何も書かず空の一覧を返す

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_glossary` | `SourceError` | 確定仕様に語が無い・決められない | `plan_glossary`（今と同じ） | 今と同じ（書く前に止まる） | `precondition`（今と同じ） | 何も書かない |
| `_glossary` | `RenderError` | 付け替えた後で上限を超える | 書く前の本文作り | 今と同じ | `check_failed`（今と同じ） | 何も書かない |
| `_glossary` | `StoreError` | 本体の形の誤り・旧い形の設定・書き込む語の重なり | `load`・`write_term` | `cli._spec` が `ValueError` より先に受けて `items` を並べる | `precondition` | 読み込みで止まれば何も書かない。語の書き込みの途中で止まったときは、書いた語だけが新しい。設計の削除はまだ行っていないので、打ち直すと残りの語だけを移す |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `_glossary` | `pending_source` を持つ語の `source` が移り、`pending_source` が消える。返るパスが語ファイルだけで、`.ndf/glossary-doc/` を含まない。前後で、移していない語のファイルが変わらない | 移す語が 0 件（何も書かず空） | 確定仕様に語が無い（何も書かない）・上限超過（何も書かない）・途中で止めた後の打ち直し |

## 禁止語の検査（`checks/words.py`）

満たす決定: 決定 9・10、受け入れ条件 3

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `banned_words` | `words.py` | 変更 | `banned_words(repo_root: Path, config_name: str) -> BannedWords` | 設定を読み、`glossary_store.read` で本体を読む。旧い形の設定と読み込みの失敗は `CheckError` にする |
| `_replacements` | 同上 | 新設 | `_replacements(glossary: Mapping[str, Any], key: str) -> dict[str, list[str]]` | 廃止した語（項目 `key` の語）→ それを持つ語の `term` の一覧を、コンテキストの id の昇順・語の昇順で返す（同じ `term` は 1 回） |
| `_choices` | 同上 | 新設 | `_choices(terms: Sequence[str]) -> str` | 代わりに書く語を言葉にする。1 つなら `「A」`、2 つなら `「A」か「B」`、3 つ以上なら `「A」、「B」か「C」` |
| `_words_from` | 同上 | 変更 | `_words_from(config: dict[str, Any], glossary: dict[str, Any]) -> dict[str, str]` | 廃止した語の理由を `廃止した語。{_choices}と書く` にする。設定の禁止語（`check.banned.words`）が上書きする優先順位は変えない |
| `_standalone_from` | 同上 | 変更 | `_standalone_from(glossary: dict[str, Any]) -> dict[str, str]` | 単独の廃止した語の理由を `廃止した語（単独の出現）。{_choices}と書く` にする |

- `banned_words`
  - これまで: 設定の `source` を 1 つの JSON として読み、`terms` の先に出た語を代わりに書く語として示していた
  - 事後条件: `_exempt_from` は辞書の `terms` だけを見るので変えない。当たる場所と語は、本体の中身が同じなら変わらない
- `_replacements`: `glossary` は `read` が返した並びの辞書である（`_replacements` は並べ直さない）

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `banned_words` | 設定が旧い形・本体が読めない | `split` 前の設定・本体の誤り | `glossary_store.is_legacy`・`read` | `StoreError` を `CheckError("用語集を読めない: …")` に包んで投げる（`checks/run.py` が受ける） | `ndf check` が失敗の項目を出す | 設定か本体を直して打ち直す |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `_words_from`・`_standalone_from` | 1 つの廃止した語を 2 つの語が持つとき `「A」か「B」`、3 つで `「A」、「B」か「C」`。決定 10 の 10 語（`宣言`・`照合`・`行き先`・`控え`・`控える`・`区間`・`台帳`・`枠`・`段`・`印`）の理由が新しい文になる | 同じ語が複数のコンテキストに出る（1 回だけ）・設定の禁止語でもある `配布` の理由が「禁止語」のまま | — |
| `banned_words` | 新しい形の本体から前と同じ場所の語が当たる。設定が無ければ空 | 当てない語（`_exempt_from`）の結果が前と同じ | 旧い形の設定で `CheckError` |

## エントリポイントと契約（`cli.py`・`diff_kinds.py`・設定のスキーマ）

満たす決定: 決定 5・7、受け入れ条件 4

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `_glossary_init` | `cli.py` | 新設 | `_glossary_init(args: argparse.Namespace, root: Path) -> dict[str, Any]` | `init` を呼び、書いたパスを `items` で返す |
| `_glossary_split` | 同上 | 新設 | `_glossary_split(args: argparse.Namespace, root: Path) -> dict[str, Any]` | `split` を呼び、`migrated`・`already` の要約と `kept_modified` の `items` を返す |
| `_glossary_render` | 同上 | 変更 | `_glossary_render(args, root)`（シグネチャは同じ） | `--check` で返すのは、読み込みと上限の結果だけ（コミットした文書と比べないので、違うファイルは常に 0 件）。`StoreError` は `items` つきで返す |
| `_spec` | 同上 | 変更 | `_spec(args, root)`（同上） | `StoreError` を、`ValueError` を受ける節の前で受ける |
| `_run` | 同上 | 変更 | `_run(args)`（同上） | `StoreError` を `precondition` で返し、`items` を付ける。`GlossaryError` は `StoreError` の子にして、同じ節で受ける |
| `_parser` | 同上 | 変更 | `_parser() -> argparse.ArgumentParser` | `glossary init [--source <ディレクトリ>]` と `glossary split [--to <ディレクトリ>]` を足す |
| `_glossary_decl_files` | `scripts/lib/diff_kinds.py` | 変更 | `_glossary_decl_files(root: Path) -> tuple[str, ...]` | 設定の `source` を `<source>/**` のパターンとして返す（`document` は返さない。案内文書は `**/*.md` が数える） |

- `_run`: `StoreError` を `GlossaryError` の親にする（`GlossaryError(StoreError)`、`reason` は `config`、`items` は空）。`glossary.py` の既存の `raise GlossaryError(...)` は変えない。
- 設定の契約: `ndf-files.json` の `keys` から `document`・`document_dir` を外す。スキーマは `format` の列挙を `json-files` だけにし、必須項目に `format`・`source` を足し、`document`・`document_dir` を消す。旧い形の設定がスキーマに反するようになるので、`ndf check` の設定の検査も `split` を促す。
- 手順書の直し: `glossary-format.md` の設定のテンプレートと文書の説明を新しい形にする。`requirements-design/SKILL.md` の手順 0 は用語集が無いときに `ndf records glossary init` を打つ。`plan-to-spec/SKILL.md` は、用語集を指す先を本体の `README.md` にする。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_run` | `StoreError` | 設計書の理由の表 | 各関数の中 | `result.stopped(TOOL, "precondition", str(exc), items=exc.items)` | 終了コード 1 | 各関数の欄のとおり |
| `_glossary_render` | `RenderError` | 上限超過 | `render` | 今と同じ（`check_failed`・`items` にコンテキストの id と行数） | 今と同じ | 今と同じ |
| `_glossary_decl_files` | 設定が読めない | 設定の誤り | 今と同じ | 今と同じ（空を返す） | — | — |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `_glossary_init`・`_glossary_split` | 設計書の入出力のコントラクトの表どおりの終了コードと `items`。`split` の `kept_modified` が `items` に出る | 打ち直して `already`・`ok` | `precondition` の `items` に理由が並ぶ |
| `_glossary_render` | `--check` が、文書をコミットしていない状態で `ok` を返す | — | 旧い形の設定で `legacy_format`。上限超過で `check_failed` |
| `_glossary_decl_files` | `source` から `<source>/**` を返す。`docs/glossary/terms/x/y.json` だけの変更が文書のみの変更になる | `source` が末尾に `/` を持つ | 設定が無い・読めない（空） |
