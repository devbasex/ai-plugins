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

依存の向き: `cli` → `glossary_migrate` → `glossary` → `glossary_store`・`glossary_decide`。`spec` は `glossary`・`glossary_store` を、`checks/words.py` は `glossary_store` だけを呼ぶ。`glossary_decide` は何も呼ばず、`glossary_store` は `jsonfile` と書き込みの補助（下の「既存の部品の再利用」）だけを呼ぶ。`glossary_migrate` は無視の確かめに `project.write.check_ignored` を呼ぶ。上へ戻る向きは無いので循環しない。この設計で足す型は、例外 2 つ（`StoreError`・`ReplaceError`）とデータクラス 1 つ（`SplitOutcome`）である。あわせて、既存の `GlossaryError` を `StoreError` の子にする。型が少なく、設計書にも型の関係の図が無いので、描かない。

| パス | 種類 | 役割 1 文 | 依存する先 | クラスまたはモジュール | メソッドと最上位の関数 |
| --- | --- | --- | --- | --- | --- |
| `plugins/ndf/src/ndf/domains/records/glossary_store.py` | 新設 | 本体を読んで辞書にし、語を 1 ファイルずつ書き、名前とパスの規則を持つ | `jsonfile`・標準ライブラリの `tempfile`（書き込み） | `StoreError`・`ReplaceError` | `is_legacy`・`check_context_id`・`term_key`・`term_filename`・`path_key`・`name_to_term`・`safe_path`・`check_separate`・`read`・`build_tree`・`format_term`・`write_terms`・`prepare_terms`・`replace_files`・`readme_text`・`tree_digest`・`is_temp`・`sweep_temps` |
| `plugins/ndf/src/ndf/domains/records/glossary_migrate.py` | 新設 | 用語集を新しく用意し（`init`）、旧い形の本体を新しい形へ移す（`split`） | `glossary`・`glossary_store`・`glossary_decide`・`project.write`（`check_ignored`） | `SplitOutcome` | `init`・`split`・`guide_text`、手順ごとの内部の関数 7 つ |
| `plugins/ndf/src/ndf/domains/records/glossary.py` | 変更 | 設定から保存先を求め、文書を `.ndf/glossary-doc/` へ作る | `glossary_store`・`glossary_decide`・`files` | `GlossaryError` | `layout`（変更）・`legacy_layout`（新設）・`load`（変更）・`doc_dir_items`（新設）・`render`（変更） |
| `plugins/ndf/src/ndf/domains/records/glossary_decide.py` | 変更 | 辞書から文書の本文を作る（保存先を知らない） | なし | `Layout`・`RenderError` | `render_files`（変更）、`DOC_MARK`（新設の定数） |
| `plugins/ndf/src/ndf/domains/records/spec.py` | 変更 | 確定仕様化で変わった語のファイルだけを書き戻し、途中で止まっても打ち直しとコミットまで続けられる記録を持つ | `glossary`・`glossary_store`・`spec_decide`・`adapters.git` | — | `_glossary`・`finalize`・`commit`（変更）、`_read_record`・`_settled`・`drop_record`（新設） |
| `plugins/ndf/src/ndf/domains/records/cli.py` | 変更 | `init`・`split` のサブコマンドを足し、止まった理由を `items` へ並べる | `glossary_migrate` ほか | — | `_glossary_init`・`_glossary_split`（新設）、`_glossary_render`・`_spec`・`_run`・`_parser`（変更） |
| `plugins/ndf/src/ndf/domains/records/__init__.py` | 変更 | モジュールの一覧の行に 3 つのモジュールの名前を足す | — | — | — |
| `plugins/ndf/src/ndf/checks/words.py` | 変更 | 禁止語を、新しい本体から読み、当てはまるすべての語で代わりを示す | `glossary_store` | `BannedWords` | `banned_words`・`_words_from`・`_standalone_from`（変更）、`_replacements`・`_choices`（新設） |
| `scripts/lib/diff_kinds.py` | 変更 | 用語集の本体をディレクトリ配下のパターンとして文書に数える | — | — | `_glossary_decl_files`（変更） |
| `plugins/ndf/contracts/domains/ndf-files.json`・`plugins/ndf/contracts/schemas/ndf-settings/glossary.schema.json`・`plugins/ndf/docs/contracts/ndf-settings.md`・`plugins/ndf/skills/requirements-design/references/glossary-format.md` | 変更 | 設定の項目を新しい形にそろえる（`format` は `json-files` だけ・`document`、`document_dir` を外す） | — | — | — |
| `plugins/ndf/contracts/schemas/io/records.args.schema.json`・`plugins/ndf/contracts/schemas/io/records.result.schema.json`・`plugins/ndf/docs/contracts/commands.md` | 変更 | `glossary init`・`glossary split` の引数と、止まったときの `items` の項目（`terms`・`file`・`detail`）を入出力の契約に足す。`commands.md` は `ndf check --write-spec` で作り直す | — | — | — |
| `plugins/ndf/skills/plan-to-spec/SKILL.md`・`plugins/ndf/skills/requirements-design/SKILL.md`・`plugins/ndf/skills/development-workflow/SKILL.md`・`plugins/ndf/skills/development-workflow/references/glossary.md`・`plugins/ndf/src/ndf/checks/README.md` | 変更 | 手順書の本体のパス・用語集を指す先・`init` を打つ手順を直す。`plan-to-spec` は廃止する `document` の代わりに本体の `README.md` を指し、`development-workflow/SKILL.md` の文書のファイルの判定は `source`・`document` でなく `source` の配下（`<source>/**`）を数える | — | — | — |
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
| `write_terms` | 同上 | 新設 | `write_terms(root: Path, source: str, terms: Sequence[Mapping[str, Any]]) -> list[str]` | 語ファイルをまとめて書き、実際に書いたファイルの根からの相対パスを返す。各語は `context` の項目で書く先のコンテキストを示す（`context` 自体はファイルに書かない）。1 語だけを書く呼び元も、長さ 1 の並びで呼ぶ |
| `prepare_terms` | 同上 | 新設 | `prepare_terms(root: Path, source: str, terms: Sequence[Mapping[str, Any]]) -> list[tuple[Path, str]]` | `write_terms` の前半。既存の語と同じかの判定と書く先の決定だけを行い、（書く先の実際のパス、本文）の並びを返す。何も書かない。名前を変える前に書く先を記録したい呼び元（`spec`）が使う |
| `replace_files` | 同上 | 新設 | `replace_files(pairs: Sequence[tuple[Path, str]], private: bool = False) -> None` | 渡したファイルをすべて一時ファイルへ書いてから、まとめて名前を変える。`write_terms`・`render`・`split` の記録と設定の書き込みが使う |
| `readme_text` | 同上 | 新設 | `readme_text() -> str` | 本体の `README.md` の固定の本文（1 行目がマーカー）を返す |
| `tree_digest` | 同上 | 新設 | `tree_digest(root: Path, source: str) -> str` | 新しい形の用語集を構成するファイル（`README.md`・`contexts/*.json`・`terms/<id>/*.json`）だけの内容を表す SHA-256 を返す（`split` の進行の記録が使う）。本体のディレクトリにあるほかのファイルは数えない |
| `is_temp`・`sweep_temps` | 同上 | 新設 | `is_temp(name: str) -> bool`・`sweep_temps(names: Iterable[str], directory: Path) -> None` | `replace_files` が作る一時ファイルの名前（`.tmp-<pid>-<8 文字の乱数>.tmp`）かを判定する。`sweep_temps` は、呼び元が既に読んだディレクトリの名前の一覧（`names`）から、pid のプロセスがもう無い一時ファイル（強制終了の残り）だけを消す。ディレクトリを読み直さない |

- `StoreError`
  - 事後条件: 例外は 2 種類の違反を表す
    - ファイルや語ごとの違反（読み込み・書き込み・`split` の止まる条件）: `items` は 1 件以上で、**どの項目も自分の `reason` を持つ**。項目の `reason` は、設計書の `split` の表の理由と、この設計で足す 5 つ（`no_store`・`invalid_file`・`legacy_format` と、確定仕様化の `spec_pending`・`spec_edited`。後の 2 つは「確定仕様化の書き戻し」の節）のどれかである。書き込みの `OSError` を受けたハンドラーが返す `os_error` は、`StoreError` の項目ではない（下の「エントリポイントと契約」）。項目のほかの欄は設計書の表のとおりで、`invalid_file` の項目は `{path, reason, detail}`、`no_store` と `legacy_format` は `{path, reason}` である。例外全体の `reason` は、すべての項目の `reason` が同じならその値、違う理由が混ざれば `mixed` にする。利用者と自動修正の側は、例外全体の `reason` でなく項目ごとの `reason` を見て対処を選ぶ
    - 設定全体の誤り（子の `GlossaryError` が表す、設定が無い・`source` が無いなど）: 例外全体の `reason` は `config` で、`items` は空でよい。指す先のファイルや語が無いためである。呼び元は、`items` が空でも `precondition` と本文の説明を返す
- `term_filename`
  - 事前条件: `term` は空でない文字列
  - 事後条件: 返す名前は NFC で、パスの区切り・予約文字・書式文字を含まず、UTF-8 で 255 バイト以下。同じ語からは常に同じ名前が返る
- `read`
  - 事後条件: `contexts` は id の昇順、`terms` は（コンテキストの id、語）の昇順（コードポイント順）。各語の辞書は項目に `context` を持つ。ファイルに設計書の項目表に無い項目があれば、そのまま辞書に残す（読み込みはそれを理由に止まらず、書き戻しも落とさない）
  - 副作用: 本体の下のファイルを読むだけ
- `build_tree`
  - 事前条件: `g` は旧い形（`contexts[]`・各語が `context` の項目を持つ）
  - 事後条件: 返す辞書の名前は `README.md`・`contexts/<id>.json`・`terms/<id>/<語のファイル名>`。`term` は NFC にして書く。`format_term` と同じ形で組む
- `write_terms`
  - 事前条件: 各語の `contexts/<context>.json` が既にある
  - ディレクトリの読み方: 語をコンテキストごとにまとめ、`terms/<context>/` を **コンテキストごとに 1 回だけ** `os.scandir` で読む。読んだ名前の一覧を、次の 3 つに使い回す。同じコンテキストの N 語を書くときも、ディレクトリを読むのは 1 回である
    - 既存の語と同じかどうかの判定
    - 一時ファイルの残りの片付け（`sweep_temps(names, directory)`）
    - 書く先のパスの決定
  - 既存の語と同じかどうかの判定: 置き換えるかどうかは、パスの存在の確かめ（`Path.exists` など）では決めない。大文字と小文字を区別しない保存先では、別の表記で保存された語のファイルでも、パスの存在の確かめが成功するためである。代わりに、読んだ実際のファイル名を NFC にしてから比べる
    - NFC にした実際のファイル名が `term_filename(term)` と完全に一致するファイルがあれば、その語の更新として扱う。書く先は、`os.scandir` が返した **実際のパス**（NFD で保存された名前ならその名前）である。規定の NFC の名前を組み直して書くと、NFC と NFD を別の名前として扱う保存先（Linux など）では、NFD の名前の古いファイルが残り、同じ語が 2 つになるためである
    - 完全に一致するファイルが無ければ、新しい語の追加として扱う。書く先は `term_filename(term)` の名前である。NFC にした既存のファイル名から `name_to_term` で戻した語と比べ、比べるキーかパスのキーが同じ語があれば、`duplicate`・`name_collision` で止まる（ファイルを開かない）。同じ呼び出しで足すほかの語どうしも同じく比べる
  - 事後条件: 語の本文は NFC の `term` を持つ。返すパスは、実際に書いたファイルのパス（更新なら既存の実際の名前）である。呼び元（確定仕様化のコミットの対象など）は、このパスをそのまま使う
  - 書き込み: すべての語の判定を通ってから、`replace_files` で全部の語ファイルを書く。判定で 1 つでも止まれば、何も書かない。`write_terms` は `prepare_terms` と `replace_files` をこの順に呼ぶだけで、判定と書く先の決定は `prepare_terms` が持つ
- `replace_files`
  - 一時ファイルの名前: 書く先のファイル名を含めず、`.tmp-<pid>-<8 文字の乱数>.tmp`（`tempfile.mkstemp` の `prefix`・`suffix`）にする。長さは、pid が 7 桁でも 25 バイトである。書く先の名前を含めると、許している 255 バイトちょうどの語ファイル名から作る一時ファイルの名前（`.<名前>.<pid>.tmp`）が 255 バイトを超え、作れないためである。この名前の形の判定は `is_temp` 1 つだけが持ち、`read`・`doc_dir_items`・`sweep_temps` はどれも `is_temp` を呼ぶ
  - アクセス権: 既存のファイルを置き換えるときは、置き換えた後のファイルが元と同じ人に同じ操作を許すようにする。`mkstemp` が作る一時ファイルは、作成者だけが読み書きできる権限（0600）と、作成者のグループ（ディレクトリに setgid があればそのグループ）を持ち、元のファイルの ACL を引き継がない（[Python の `mkstemp` の仕様](https://docs.python.org/3/library/tempfile.html#tempfile.mkstemp)）。そのまま名前を変えると、共同で使う作業場所で、これまで用語集を読めた別の利用者や実行アカウントが読めなくなったり、別のグループが読めるようになったりする。そこで、名前を変える前に一時ファイルへ次をそろえる
    - モードビット: 書く先に既存のファイルがあれば、その `st_mode & 0o7777` に `os.chmod` でそろえる。新しいファイルなら、ふつうに作ったファイルと同じ権限（`0o666` から今の umask を除いた値）にする
    - 所有者とグループ: 既存のファイルの `st_uid`・`st_gid` が一時ファイルと違えば、`os.chown` でそろえる。所有者が実行中の利用者と違うファイルは、特権が無ければ所有者を変えられないので、そろえられない
    - ACL: `os.listxattr` がある環境（Linux）では、既存のファイルの拡張属性 `system.posix_acl_access` を `os.getxattr` で読み、あれば `os.setxattr` で一時ファイルへ写す。`os.listxattr` が無い環境（macOS・Windows）では、Python の標準ライブラリで ACL を読み書きできない。この環境で設定できるのはモードビットと所有者・グループだけなので、その 2 つだけをそろえる
    - そろえられないとき: 上のどれかが失敗したら（`PermissionError` などの `OSError`）、どの書く先の名前も変えずに、一時ファイルをすべて消して止まる。そろえる処理は、すべての一時ファイルを書く段階（下の「進め方」）で行うので、1 つでも失敗すれば、どの語ファイルも変わらない。例外は書き込みの失敗と同じく `OSError` で、呼び元のハンドラーが `os_error` の `items`（`detail` に、そろえられなかった属性）にする
    - 引数 `private=True` を渡した呼び出し（`split` と `spec` の進行の記録）だけは、0600 のまま名前を変え、所有者・グループ・ACL もそろえない。記録は作成者が再開に使うだけで、ほかの利用者に見せる必要が無いためである
  - 進め方: まず渡したすべてのファイルの一時ファイルを、書く先と同じディレクトリに作って書き、上のアクセス権をそろえる。1 つでも失敗すれば、この呼び出しが作った一時ファイルをすべて消して、元の例外を投げ直す（書く先はどれも変わらない）。全部書けたら、`os.replace` で順に名前を変える
  - 名前の変更の途中の失敗: 一時ファイルを作れた後でも、`os.replace` は失敗しうる。たとえば Windows では、書く先のファイルを削除の共有を許さずに開いているプロセスがあると、置き換えが拒まれる（[Microsoft のファイル共有モードの仕様](https://learn.microsoft.com/en-us/windows/win32/api/fileapi/nf-fileapi-createfilew#parameters)）。このときは、残りの名前の変更をやめ、まだ名前を変えていない一時ファイルをすべて消してから、`ReplaceError`（`OSError` の子。属性 `replaced` に名前を変え終えた書く先のパス、`failed` に失敗した書く先のパス）を投げる。名前を変え終えたファイルは新しいまま残す（元へ戻すための置き換えも同じ理由で失敗しうるため、戻さない）。呼び元は、名前を変え終えたファイルを進行の記録で拾えるように、`replace_files` を呼ぶ前に書く先のパスを記録しておく（`spec` と `split` の各節）
  - 強制終了したとき: 名前の変更の途中で殺されたときも、一部のファイルだけが新しくなる。名前を変えていない一時ファイルは残るが、`read` が飛ばし、次の書き込みの `sweep_temps` が消す。利用者に一時ファイルを消させない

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

`read` は次の順に進み、止まる条件はすべて集めてから、まとめて 1 つの `StoreError` で返す（最初の 1 件で止めない）。集めた項目は、それぞれ下の表の `reason` を自分の欄に持つ。たとえば `outside_repo` と `duplicate` が同時に見つかれば、`items` は `{path, reason: "outside_repo"}` と `{context, term, reason: "duplicate"}` の 2 件になり、例外全体の `reason` は `mixed` になる。

| 順 | 見ること | 当たったときの `reason` |
| --- | --- | --- |
| 1 | `safe_path` で本体のディレクトリ（`source`）を確かめる | `outside_repo` |
| 2 | 本体のディレクトリと `README.md` がある | 無ければ `no_store` |
| 3 | `contexts/` の各ファイル。ファイル名（NFC）が `<id>.json`、`check_context_id` を通る。JSON のオブジェクトで、`name` が空でない文字列 | `invalid_context_id`・`invalid_file` |
| 4 | `terms/` の各ディレクトリに対応する `contexts/<id>.json` がある | 無ければ `invalid_file`（`detail` に対応するコンテキストが無いと書く） |
| 5 | `terms/<id>/` の各ファイル。ファイル名（NFC）が `.json` で終わる。JSON のオブジェクトで、`term` と `meaning` が空でない文字列。`term` が NFC である。`term_filename(term)` がファイル名（NFC）と完全に一致する | `invalid_file`（`detail` に原因）・`name_too_long` |
| 6 | 同じコンテキストの語の `term_key` が重ならない。`path_key` も重ならない | `duplicate`・`name_collision` |
| 7 | 上のどれにも当たらなければ、並べて返す | — |

上の手順の中で、`contexts/` と `terms/<id>/` の下に `.json` 以外のファイルやディレクトリがあれば `invalid_file`、ただし `is_temp` に当たる一時ファイルは読まずに飛ばす（同時に走る書き込みの途中のファイルと、強制終了の残りのため。残りは次の書き込みの `sweep_temps` が消す）。シンボリックリンクがあれば `outside_repo` にする。ディレクトリは `safe_path`（実パスを解く）で確かめ、ファイルは `os.scandir` の `is_symlink` で確かめる（約 1,330 ファイルのそれぞれで実パスを解くと、設計書の性能の見積り 15〜17 ms を超えうるため）。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `read` | 上の表の 1〜6 | 本体の欠け・形の誤り・名前の重なり | `read` の中 | `StoreError` を投げる（何も作らない） | 呼び元が `precondition` に `items` を並べて返す。終了コードは 3（終了コードの契約 `contracts/facts/exit-codes.json` の `precondition`） | 何も書かないので、本体を直して打ち直す |
| `write_terms` | `duplicate`・`name_collision` | 新しく足す語が、同じコンテキストの語と重なる | `write_terms` の中（書く前） | `StoreError` | 同上 | 書かない。語を直して打ち直す |
| `write_terms` | `outside_repo`・`invalid_context_id`・`name_too_long` | パスかコンテキストの id か名前の規則に反する | 同上 | `StoreError` | 同上 | 書かない |
| `write_terms` | `invalid_file` | `contexts/<context>.json` が無い | 同上 | `StoreError` | 同上 | 書かない。コンテキストを足してから打ち直す |
| `write_terms`・`replace_files` | 書き込みの失敗 | ディスクの容量・権限 | 一時ファイルの書き込みと権限の変更 | この呼び出しが作った一時ファイルをすべて消してから、`OSError` を呼び元へ返す。書く先のファイルはどれも変わらない | 呼び元のハンドラーが `precondition`（終了コード 3）にする（下の「エントリポイントと契約」の `OSError` の行） | 一時ファイルは残らない。強制終了で残った一時ファイルは、`read` が飛ばし、次の書き込みの `sweep_temps` が消す。利用者は何も消さずに打ち直す |
| `replace_files` | 名前の変更の失敗 | 書く先を別のプロセスが開いている（Windows の共有モード）など | `os.replace` | 残りの名前の変更をやめ、名前を変えていない一時ファイルを消して `ReplaceError`（`replaced`・`failed`）を投げる | 呼び元のハンドラーが `precondition`（終了コード 3）にし、`items` に失敗したパスを並べる | 名前を変え終えたファイルは新しいまま残る。呼び元の進行の記録がそのパスを持つので、打ち直しで拾える。開いているプロセスを閉じてから打ち直す |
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
| `replace_files` | `relay.signals.replace_text`（一時ファイルへ書いて名前を変える） | `grep -rn "def replace_text\|def write_file\|os.replace" src/ndf` | 使えない。一時ファイルの名前が `.<書く先の名前>.<pid>.tmp` で、255 バイトちょうどの語ファイル名では 255 バイトを超えて作れない。失敗しても一時ファイルを消さず、複数のファイルをまとめて書く形も無い。標準ライブラリの `tempfile.mkstemp` と `os.replace` で新設する（`slot_pool.replace_text` も親ディレクトリを作らず使えない） |
| `safe_path` | `release.plugins.inside` | `grep -rn "is_relative_to\|def inside" src/ndf` | 使えない（シンボリックリンクそのものを拒まず、例外が `PluginsError` で、`records` の例外と合わない） |
| `term_filename` | `urllib.parse.quote` | `grep -rn "urllib.parse" src/ndf` | 使えない（日本語を含む全体を符号化し、置き換える文字を選べない）。`name_to_term` の戻しには `urllib.parse.unquote` を使う |
| `tree_digest` | `hashlib.sha256` | `grep -rn hashlib src/ndf` | 標準ライブラリを直接使う（`README.md`・`contexts/*.json`・`terms/<id>/*.json` の相対パスと内容を、パスの昇順に `パス\0内容\0` で連ねてハッシュにする）。対象を絞るのは、このリポジトリのように旧い本体（`docs/glossary/glossary.json`）と旧い表（`docs/glossary/<id>.md`）が移行先と同じディレクトリにあり、手順 5・6 でそれらを消すと、移行した語が変わらなくてもハッシュが変わるためである |
| `is_temp`・`sweep_temps` | 一時ファイルの残りを片付ける既存の処理 | `grep -rn "\.tmp" src/ndf` | 無い。名前の形は `replace_files` が作る形に合わせる。pid のプロセスが生きているかは `os.kill(pid, 0)` で確かめ、生きていれば消さない |
| ほか（`is_legacy`・`check_context_id`・`term_key`・`path_key`・`check_separate`・`build_tree`・`format_term`・`readme_text`） | 同じ責務の関数 | `grep -rn "casefold\|unicodedata\|isreserved" src/ndf` | 無い（`casefold` は `mvv_gate`・`mvv_decide` で別の用途の文字列の比較に使うだけ、`unicodedata` は表示幅の計算だけ）。新設する |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `term_filename` | 日本語の語・`step / alive / worker / attention`・`%` を含む語が往復する（`name_to_term` で元に戻る） | 255 バイトちょうどと 256 バイト・`NUL`・`nul .txt`・`COM¹`・先頭と末尾の `.`・末尾の空白・U+200D を含む語 | 256 バイトで `name_too_long`・空文字 |
| `read` | 小さな本体（コンテキスト 2・語 3）が辞書になり、並びが昇順。`README.md` だけの本体が空の辞書になる | `index` のコンテキスト・語 0 件のコンテキスト・NFD の名前 | 上の表の 1〜6 の各行。`A.json` と `%41.json` が `invalid_file`。`ΐ` と `Ϊ́` が `name_collision`。`API` と `api` が `duplicate`。シンボリックリンクが `outside_repo`。複数の違反が `items` に全件並び、`outside_repo` と `duplicate` が混ざると各項目がそれぞれの `reason` を持ち、例外全体の `reason` が `mixed`。生きていない pid の一時ファイルを飛ばして読める |
| `write_terms` | 新しい語が足され、読み戻すと等しい。既存の語の意味だけを直せる（自分自身を重なりに数えない）。同じコンテキストの 3 語をまとめて書くと、`os.scandir` の呼び出しが 1 回（`os.scandir` を数える差し替えで確かめる） | 項目のすべてを持つ語・未知の項目を持つ語（落とさない）。`term_filename` が 255 バイトちょうどの名前を返す語を、新しく足すことも既存の語として書き直すこともでき、読み戻すと等しい。NFD の名前で保存された語ファイルを書き直すと、同じ NFD の名前のファイルが変わり、NFC の名前のファイルが増えず、返すパスが NFD の名前になる。`api.json` だけがある所へ `API` を書く（パスの存在の確かめでは当たるが、実際の名前が完全に一致しないので `duplicate` で止まり、`api.json` の中身が変わらない） | 重なる語・コンテキストが無い・外を指すパス。2 語目の一時ファイルへの書き込みを失敗させると、1 語目も書かれず、一時ファイルが残らず `read` が通る |
| `replace_files` | 既存のファイルを 0640 にしておいて置き換えると、置き換えた後も 0640。新しいファイルは umask に従う権限。`private=True` では 0600。既存のファイルのグループを、実行中の利用者が属する別のグループにしておくと、置き換えた後もそのグループ。Linux で既存のファイルに ACL（`setfacl` で別の利用者に読みを許す）を付けておくと、置き換えた後も同じ ACL を持つ | `os.listxattr` を持たない環境の差し替えで、モードビットとグループだけをそろえて置き換える | 2 件目の `os.replace` を差し替えて失敗させると、1 件目は新しく、2 件目は元のまま、一時ファイルが 1 つも残らず、`ReplaceError` の `replaced` に 1 件目、`failed` に 2 件目が入る。2 件目の `os.chown` か `os.setxattr` を差し替えて失敗させると、どちらの書く先も元のまま、一時ファイルが残らず、`OSError` が出る |
| `build_tree` | `format_term` と同じ本文になる。`README.md` を含む | 重複 0 件の 1,301 語相当 | 3 組の重複・重なり・規則違反の id がすべて `items` に出る |
| `safe_path`・`check_separate` | 内側のパスを返す。重ならないパスを通す | 本体が `.ndf/glossary-doc` の中と、その外側 | `..`・シンボリックリンク・絶対パス・重なり |
| `is_legacy` | `format` 無し・`json` が True、`json-files` が False | — | `yaml` で `StoreError` |
| `tree_digest` | 同じ内容で同じ値、1 バイト違うと違う値 | 空の本体。本体のディレクトリに旧い本体（`glossary.json`）と旧い表（`<id>.md`）があってもなくても同じ値 | — |
| `is_temp`・`sweep_temps` | 生きていない pid の一時ファイルだけが消える | 自分の pid・ほかの生きた pid の一時ファイルは残る | 一時ファイルの形でない名前は消さない |

## 文書の作成（`glossary.py`・`glossary_decide.py`）

満たす決定: 決定 5・6・7、受け入れ条件 1・3

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `layout` | `glossary.py` | 変更 | `layout(root: Path) -> gd.Layout` | 設定ファイル `.ndf/glossary.json` を読む前に、そのパスを `safe_path` で確かめる（設計書の「リポジトリの外に出ない規則」の対象に設定ファイルが入るため。シンボリックリンクやリポジトリの外を指すなら、読まずに `outside_repo`）。続けて設定から保存先を求める。`document`・`document_dir` は固定の `.ndf/glossary-doc/index.md`・`.ndf/glossary-doc/contexts` を返す。旧い形の設定は `StoreError`（`legacy_format`）で止める |
| `legacy_layout` | 同上 | 新設 | `legacy_layout(config: Mapping[str, Any]) -> gd.Layout` | 旧い形の設定から、旧い保存先（`document_dir` が無ければ `document` の拡張子を除いたディレクトリ）の `Layout` を返す |
| `load` | 同上 | 変更 | `load(root: Path, lay: gd.Layout) -> dict[str, Any]` | `glossary_store.read(root, lay.source)` を返す（呼び元のシグネチャは変えない） |
| `doc_dir_items` | 同上 | 新設 | `doc_dir_items(root: Path, allow: Mapping[str, str] = {}) -> list[dict[str, str]]` | `.ndf/glossary-doc/` の下に、マーカーの無いファイルを `{path, reason: "not_generated"}` で並べる。ファイルの種類ごとのマーカーの形は、設計書の「文書の保存先に置くもの」の表のとおり。`is_temp` に当たる一時ファイルは見ない（同時に走る `render` が書いている途中のファイルを、マーカーの無いファイルとして数えないため）。`allow`（パス → 本文）に載ったパスで中身が本文と完全に一致するファイルは、マーカーが無くても数えない（`split` が旧い `render` の出力を見分けるのに使う） |
| `render` | 同上 | 変更 | `render(root: Path, check: bool) -> list[dict[str, str]]` | `check` なら読み込みと上限だけを確かめて空を返す。書くときは、文書の保存先の守りを通してから、書いたファイルを返す |
| `render_files` | `glossary_decide.py` | 変更 | `render_files(g: Mapping[str, Any], layout: Layout, mark: str = "") -> dict[str, str]` | 文書の本文を パス → 本文 で作る。`mark` が空でなければ、各ファイルの 1 行目に置く。行数の上限（`max_lines`）は、マーカーの 1 行を数えずに確かめる。これまで上限ちょうどだった文書が、マーカーを足しただけで上限を超えないようにするためである。`split` は旧い設定の `max_lines` を引き継ぐので、移行の前後で上限の判定は変わらない |
| `DOC_MARK` | 同上 | 新設 | 定数 `<!-- ndf records glossary render が作る。手で直さない -->` | 新しい `render` が作る md の 1 行目のマーカー |

- `render`
  - 事前条件: `check` でないとき、`doc_dir_items` が空
  - 事後条件: `.ndf/glossary-doc/` に、`.gitignore`（1 行目 `# ndf records glossary render が書く。手で直さない`、2 行目 `*`）・`index.md`・`contexts/<id>.md` がある。本体から消えたコンテキストの `contexts/<id>.md` は無い。書いたのは、中身が変わったファイルだけである。2 回続けて打つと、2 回目は空を返す
  - 副作用: `.ndf/glossary-doc/` の下の書き込みと、消えたコンテキストの表（`contexts/<id>.md`）の削除

### 処理の手順

`render`（`check` でないとき）は次の順に進む。

| 順 | 処理 | 止まる条件 |
| --- | --- | --- |
| 1 | `layout`（設定ファイルのパスを読む前に確かめる）・`check_separate`・`safe_path`（`.ndf/glossary-doc/` とその下） | `StoreError`（`outside_repo`・`legacy_format`） |
| 2 | `doc_dir_items` が空かを確かめる（一時ファイルは見ない）。続けて `sweep_temps` で強制終了の残りを消す | 空でなければ `StoreError`（`not_generated`、`items` に全件） |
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
| `render` | 書き込みの失敗 | 容量・権限 | 手順 4 | 自分が作った一時ファイルを消してから `OSError` を投げる。`cli._glossary_render` が受ける | `precondition`（終了コード 3、`items` に書けなかったパス） | 一部のファイルだけが新しくなりうる。打ち直すと、違うファイルだけを書き直して完了する |

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| `render` と `render`（2 つの worktree は別のディレクトリなので重ならない。同じ作業場所での同時実行だけが対象） | `.ndf/glossary-doc/` の各ファイル | 取らない。どのファイルも一時ファイルから名前を変えるので、読む側は書きかけを見ない。手順 2 の検査は一時ファイル（`is_temp`）を見ないので、片方の書きかけの一時ファイルが、もう一方の `not_generated` の原因にならない。`sweep_temps` は生きているプロセスの一時ファイルを消さない。同じ本体からは同じ本文ができ、どちらが最後に書いても結果は同じ | 何度打っても同じ。どちらの実行順でも両方が成功する。中断した後は打ち直すだけ |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `layout` | 新しい形の設定から、固定の文書のパスを返す。`max_lines` を持つ設定と持たない設定 | `max_lines` が上限の方針 `glossary.max-lines` の既定値と同じ | 旧い形で `legacy_format`・`yaml` で止まる。`.ndf/glossary.json` がリポジトリの外を指すシンボリックリンクなら `outside_repo`。設定を読む関数（今の `glossary._read_json`）を、呼ばれたら失敗する差し替えに替えて、`outside_repo` で止まり、差し替えが 1 回も呼ばれないことで、開く前に拒んだことを確かめる（停止の結果を比べるだけでは、先に開こうとして権限エラーを受けた実装と区別できない） |
| `legacy_layout` | `document_dir` がある設定とない設定（`docs/glossary.md` から `docs/glossary`） | 拡張子の無い `document` | — |
| `doc_dir_items` | マーカーのあるファイルだけなら空。保存先が無くても空 | `.gitignore` と `split.json` のマーカーの形（設計書の「文書の保存先に置くもの」の表）。中身の空な一時ファイル（`.tmp-<pid>-<乱数>.tmp`）は数えない。`allow` の本文と完全に一致するマーカーの無いファイルは数えない | マーカーの無い md・マーカーの無い `.gitignore`・マーカーの無い JSON。`allow` のパスでも 1 バイト違えば数える |
| `render` | `.gitignore`・索引・表ができ、`git status --porcelain` が空。2 回目は空の返り | id が `index` のコンテキスト・上限ちょうどの行数（マーカーの 1 行を数えないので通る） | マーカーの無いファイルで何も書かない。上限超過で何も書かない。消えたコンテキストの表だけが消える。`--check` は利用者のファイルがあっても通る |
| `render_files` | `mark` を渡すと各ファイルの 1 行目に置く。渡さなければ今の本文と同じ | — | 上限超過で `RenderError` |

## 用語集の準備と移行（`glossary_migrate.py`）

満たす決定: 決定 6・7・8、受け入れ条件 4

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `SplitOutcome` | `glossary_migrate.py` | 新設 | `@dataclass(frozen=True)`。`state: str`（`migrated`・`already`）・`written: list[str]`・`removed: list[str]`・`kept_modified: list[str]` | `split` の結果 |
| `init` | 同上 | 新設 | `init(root: Path, source: str \| None) -> list[str]` | 用語集の設定と空の本体を、欠けたものだけ書く。書いたパスを返す（設計書の入出力のコントラクトの (1)〜(4)） |
| `split` | 同上 | 新設 | `split(root: Path, to: str \| None) -> SplitOutcome` | 旧い形の本体を新しい形へ移す（設計書の「`split` の手順と再実行」） |
| `guide_text` | 同上 | 新設 | `guide_text(index: str, source: str) -> str` | 旧い索引へ置く案内文書の固定の本文を返す。`index`（旧い索引のパス）と `source`（新しい本体のディレクトリ）は、どちらもリポジトリの根からの相対パスである。リンク先は、`index` の親ディレクトリから `<source>/README.md` への相対パス（`posixpath.relpath`）を求めた後、`/` で分けた各要素を `urllib.parse.quote(要素, safe="")` で URL エンコードしてから `/` でつなぐ。空白はリンク先を途中で切り、`#` はフラグメントの始まりとして解釈されるためである（[CommonMark のリンク先の仕様](https://spec.commonmark.org/0.31.2/#links)）。`..` はエンコードしても変わらない。このリポジトリでは、`docs/glossary.md` から `glossary/README.md` を指す。語の数やコンテキストの一覧は載せない |
| `_prepare` | 同上 | 新設 | `_prepare(root: Path, config: Mapping[str, Any], to: str \| None) -> tuple[gd.Layout, str]` | 手順 1。旧い保存先と移行先を決め、すべてのパスを `safe_path` で確かめ、移行先を返す |
| `_read_old` | 同上 | 新設 | `_read_old(root: Path, lay: gd.Layout) -> tuple[dict[str, Any], str]` | 手順 2。旧い本体を読み、`version` が `1` で `build_tree` が通ることを確かめ、バイト列の SHA-256 と一緒に返す |
| `_missing_files` | 同上 | 新設 | `_missing_files(root: Path, to: str, files: Mapping[str, str]) -> list[str]` | 手順 3。移行先が無視の対象でないことを確かめ、既存のファイルが旧い本体から作る中身と一致することを確かめ、まだ無いファイルのパスを返す |
| `_write_new` | 同上 | 新設 | `_write_new(root: Path, to: str, g: Mapping[str, Any], files: Mapping[str, str], missing: Sequence[str]) -> str` | 手順 4。一時ディレクトリへ書いて読み戻して確かめ、無かったファイルだけを移す。1 つ移すたびに、移す **前に** そのパスと中身の SHA-256 を `_log` で `split.log` に追記する。新しい本体の `tree_digest` を返す |
| `_tidy_docs` | 同上 | 新設 | `_tidy_docs(root: Path, g: Mapping[str, Any], old: gd.Layout, to: str) -> tuple[list[str], list[str]]` | 手順 5。旧い文書を片付け、（消したパス、`kept_modified` のパス）を返す。1 つ消すか案内文書に置き換えるたびに、変える **前に** そのパスと変える前の本文を `_log` で `split.log` に追記する |
| `_drop_old` | 同上 | 新設 | `_drop_old(root: Path, old: gd.Layout, digest: str, record: Mapping[str, Any]) -> None` | 手順 6。旧い本体を読み直して SHA-256 を比べ、同じなら消す。違えば、`_rollback` で、これまでのすべての実行が変えた旧い文書と移したファイルを戻してから止まる（下の異常系の `source_changed` の行） |
| `_rewrite_config` | 同上 | 新設 | `_rewrite_config(root: Path, config: Mapping[str, Any], to: str) -> None` | 手順 7。`format`・`source` を書き換え、`document`・`document_dir` を消す（一時ファイル経由） |
| `_record` | 同上 | 新設 | `_record(root: Path, fields: Mapping[str, Any] \| None) -> dict[str, Any] \| None` | 進行の記録 `.ndf/glossary-doc/split.json` を、`fields` が `None` なら記録を読み、マーカー（`written_by`）を確かめる。空でない辞書なら書き、空の辞書なら消す |
| `_log`・`_rollback` | 同上 | 新設 | `_log(root: Path, entry: Mapping[str, Any]) -> None`・`_rollback(root: Path, cfg: Mapping[str, Any], to: str) -> list[str]` | `_log` はファイルごとの操作を `.ndf/glossary-doc/split.log` に 1 行追記する。`_rollback` は記録にある前の実行の変更を戻し、戻せなかったパスを返す（下の「進行の記録」） |

- `init`
  - 事前条件: `source` が `None` なら既定の `docs/glossary`
  - 事後条件: 設定が `json-files` で `version: 1`・`source`・`check` を持つ。`check` は、設計書の入出力のコントラクトのとおり、今の `glossary-format.md` のテンプレートと同じ値にする。JSON では `"paths": ["issues/*-requirements.md", "issues/*-design.md", "issues/*-design-decisions.md"]`・`"term_sections": ["用語"]` と書く（スキーマの `check.term_sections` は文字列の配列なので、文字列 1 つで書くとスキーマの検査で落ちる）。本体の `README.md` があり、1 行目が `README_MARK`。書く順は `README.md`、設定（最後）。設定が既にあれば、設定の `source` を使い、`source` の引数が食い違えば `exists` で止める
  - 書く前の確かめ: 何かを書く前に、本体の `README.md` のパスを、`split` の手順 3 と同じ無視の確かめ（`project.write.check_ignored` を呼ぶ関数を `split` と共有する）に渡す。無視の対象なら、何も書かずに `ignored` で止まる。設定が無い新規作成のときも、既存の設定の `source` から `README.md` だけを書き直すときも、同じ確かめを通す。無視の対象に本体を置くと、元の作業場所では検査が通っても、新しいクローンには設定だけが届き、本体が無い状態で止まるためである（例: このリポジトリでは `.worktrees/glossary/README.md` が `.worktrees/` の除外の規則に当たる）
  - 副作用: 設定と `README.md` の書き込み
- `split`
  - 事後条件: `migrated` なら、設定が `json-files`、移行先の本体が旧い本体と並びを除いて一致、旧い本体が無く、記録が無い。`already` なら何も変えない（残った記録だけは消す）
  - 副作用: 手順 4〜7 の書き込みと削除。`.ndf/glossary-doc/.gitignore`・`split.json`・`split.log` を書く
- 進行の記録は 2 つのファイルに分ける（この節と下の表で「記録」と書くときは、`split.json` と `split.log` の両方を指す。記録を消すときは両方を消す）。ファイルごとの操作を 1 つの JSON に積んで毎回書き直すと、移すファイルの数 n に対して書き直す項目の数が n² に比例して増える（このリポジトリの約 1,330 ファイルでは、手順 4 だけで約 1,330 回の書き直しと、累計約 88 万件の項目の書き出しになる）。ファイルごとの操作は 1 行ずつ追記する形にし、追記 1 回あたりの書き出しを 1 件に保つ
  - `split.json`（`_record` が書く。`replace_files(private=True)` で書き直す）: `written_by`（`ndf records glossary split`）・`source`（旧い本体のパス）・`to`・`old_sha256`・`new_digest`（手順 4 の後）・`done`（終えた手順の番号の配列）・`kept_modified`（手順 5 で残した旧い文書のパス）。書き直すのは手順の区切りだけで、1 回の実行で 10 回に満たない
  - `split.log`（`_log` が追記する。0600 で作る）: JSON Lines。1 行目はマーカー `{"written_by": "ndf records glossary split"}`。2 行目から、ファイルを 1 つ変える **前に** 1 行を追記し、`flush` と `os.fsync` をしてから変える。行は次の 2 種類である
    - `{"op": "written", "path", "sha256"}`: 手順 4 で移行先へ移すファイル。移す前に書くので、移した直後に止まっても、移したファイルが記録から漏れない
    - `{"op": "tidied", "path", "text"}`: 手順 5 で消すか案内文書に置き換える旧い文書と、変える前の本文。手順 5 の途中で表を消した直後に止まっても、そのパスが記録に残る。打ち直した実行は、表が無いので「済んだもの」として飛ばすが、記録には残っているので戻せる
  - `split.log` の最後の行が途中で切れていれば（追記の途中で止まった）、その行は読まない。行を書き終える前にファイルは変えていないので、読まなくても戻し漏れは無い
  - 打ち直した実行は、`split.log` を消さずに続けて追記する。前の実行が移したファイルや片付けた文書も、戻す対象に残すためである。追記を始める前に、ファイルの末尾が改行で終わっているかを確かめ、終わっていなければ、最後の改行の直後の位置まで `os.truncate` で切り詰め、`os.fsync` してから追記する。切れた行を残したまま追記すると、次の正しい行が切れた行の後ろにつながって 1 行になり、その行を JSON として読めないので、打ち直した後に移したファイルや片付けた文書を戻せなくなるためである。マーカーの 1 行目が切れていれば（改行が 1 つも無い）、まだファイルを 1 つも変えていないので、長さ 0 まで切り詰めてマーカーの行を書き直す
  - `kept_modified` は手順 5 を終えたときに `split.json` へ書く（残すファイルは何も変えないので、途中で止まっても手順 5 をやり直せば同じ値になる）。旧い本体を消した後は旧い本文と比べ直せないので、手順 7 だけを行う再開はこの値を返す
- 記録を使って戻す処理（`_rollback`）: `split.log` の `tidied` の各文書を、記録した変える前の本文に書き戻す（今の中身が無いか、`split` が置いた案内文書と同じときだけ）。`written` の各ファイルを、今の中身の SHA-256 が記録と同じとき（`split` が作り、その後に変わっていないと確かめられるとき）だけ消す。戻せなかったパスを返す。最後に `split.json` と `split.log` を消す。`source_changed` で止まるときと、下の「記録を使う前の確かめ」で旧い本体が変わっていたときに使う
- `split` の結果の `kept_modified`: その実行で手順 5 を行ったときはその結果を、手順 7 だけを行う再開のときは記録の `kept_modified` を返す。どちらの経路でも、移行が完了した実行は、手で直したため残した旧い文書のパスを `items` で返す

### 処理の手順

`split` は、記録と設定の状態で次のとおりに分かれる。

| 条件 | 結果 |
| --- | --- |
| 設定が `json-files` で、記録が無いか、記録の `to` が設定の `source` と違う | `already` で終わる |
| 設定が `json-files` で、マーカーを持つ記録の `to` が設定の `source` と一致する | 記録を消して `already` で終わる |
| 設定が旧い形で、旧い本体がある | 手順 1 から 7 まで進める。記録が既にあれば、マーカー・旧い `source`・`to` が一致するときだけ使う。使う前に、手順 2 で読んだ旧い本体の SHA-256 を記録の `old_sha256` と比べる（下の「記録を使う前の確かめ」）。同じなら、`done` を引き継いで手順 3 へ進み、`split.log` に続けて追記する |
| 設定が旧い形で、旧い本体が無い | 記録があり、マーカー・旧い `source`・`to` が一致し、`done` に 6 があり、`tree_digest(to)` が `new_digest` と等しければ、手順 7 だけを行い、記録の `kept_modified` を結果に返す。どれかが欠けるときは `missing_source` |

**記録を使う前の確かめ**: 前の実行が手順 4 の後で止まり、その後に利用者が旧い本体を直すと、前の実行が移したファイルは、利用者が直した後の旧い本体と合わない。このまま手順 3 へ進むと、前の移行のファイルとの不一致で `exists` になり、利用者は先へ進めない。そこで、旧い本体の今の SHA-256 が記録の `old_sha256` と違うときは、手順 3 へ進む前に `_rollback` で前の実行の変更を戻し、記録を消してから、利用者が直した後の旧い本体を読み直して手順 3 から始め直す（新しい `old_sha256` で記録を作り直す）。`_rollback` が戻せなかったファイル（`split` が移した後に利用者が直したもの）があれば、手順 3 へ進まずに `exists` で止まり、`items` にそのパスを並べる（戻せたファイルは戻したままにする）。利用者がそのファイルを動かすか消せば、打ち直しで先へ進める。

手順 5 の分岐（旧い `document`・`document_dir` の実パスが `.ndf/glossary-doc/` の中にあるか）と、一致の判定は次のとおり。

| 条件 | 結果 |
| --- | --- |
| 旧い文書が `.ndf/glossary-doc/` の中にある | 旧い本文（`render_files(g, old)`）と一致するファイルを消すだけにし、案内文書は置かない。一致しないファイルは、下のマーカーの確かめで手順 5 の前に止まるので、ここへは来ない |
| 旧い表（`<document_dir>/<id>.md`）が無い | 済んだものとして飛ばす |
| 旧い表が旧い本文と一致する | 消す |
| 旧い索引が旧い本文と一致する | `guide_text(document, to)` に置き換える |
| 旧い索引が `guide_text(document, to)` と同じ | 済んだものとして飛ばす |
| 旧い索引が無い | 何もしない |
| 一致しない（手で直した・作り直していない） | 触らず `kept_modified` に入れる |
| 旧い本文が `RenderError` になる（旧い文書が上限を超えるとき） | 比べる本文が作れないので、旧い文書はすべて `kept_modified` にする |

`.ndf/glossary-doc/` のマーカーの確かめ（設計書の「文書の保存先に置くもの」の「書く前の確かめ」）は、`split` では手順 2 の後、何かを書く前に 1 回だけ行う。旧い `render` の文書にはマーカーが無いので、旧い文書が `.ndf/glossary-doc/` の中にある設定で手順 1 の直後に全件を確かめると、生成したままの旧い文書でも止まり、手順 5 へ届かないためである。

- 旧い文書が `.ndf/glossary-doc/` の中にあるときは、手順 2 で読んだ旧い本体から `render_files(g, old)` で旧い本文を作り、`doc_dir_items(root, allow=旧い本文)` で確かめる。旧い本文と完全に一致するマーカーの無いファイルだけを、旧い出力として数えない。それ以外のマーカーの無いファイル（手で直した旧い文書・利用者のファイル）が 1 つでもあれば、何も書かずに `not_generated` で止まり、`items` にそのパスを並べる
- 旧い本文が `RenderError` になるときは、旧い出力を見分けられないので、`allow` を空にして確かめる（マーカーの無いファイルはすべて `not_generated`）
- 旧い文書が `.ndf/glossary-doc/` の外にあるときは、`allow` を空にして確かめる
- この確かめを通ったので、`.ndf/glossary-doc/` の中の旧い文書は手順 5 で消すだけになり、`kept_modified` は出ない。手順 5 の後には `render` のマーカーの確かめを妨げるファイルが残らない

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
| `split` | `not_generated` | `.ndf/glossary-doc/` に、マーカーが無く、旧い本文とも一致しないファイルがある | 手順 2 の後（上の「マーカーの確かめ」） | `StoreError` | 同上 | 何も書かない。ファイルを動かして打ち直す |
| `split` | `duplicate`・`name_collision`・`invalid_context_id`・`name_too_long` | 旧い本体の重複・重なり・規則違反 | `_read_old` | `StoreError`（全件） | 同上 | 何も書かない。旧い本体を直して打ち直す |
| `split` | 旧い本体の `version` が `1` でない・形が読めない | 旧い本体の誤り | `_read_old` | `StoreError`（`invalid_file`） | 同上 | 何も書かない |
| `split` | `ignored` | 移行先が `.gitignore` などで無視される | `_missing_files` | `StoreError`（`items` に無視されたパス） | 同上 | 何も書かない。移行先を変える |
| `split` | `exists` | 移行先に、旧い本体と中身の違うファイルか、旧い本体から作らないファイルがある。記録の `source`・`to` が今回と違う | `_missing_files`・`_record` | `StoreError`（`items` に全件） | 同上 | 何も書かない（上書きしない）。移行先を変えるか、ファイルを動かして打ち直す |
| `split` | `source_changed` | 手順 6 の直前に、旧い本体が手順 2 と違う | `_drop_old` | `_rollback` で、`split.log` にある、これまでのすべての実行の変更を次の順に戻してから `StoreError` を投げる。(1) `tidied` の各文書を、記録した変える前の本文に書き戻す。今の中身が無いか、`split` が置いた案内文書と同じときだけ書き戻す。手順 5 は旧い本文と一致するファイルだけを触るので、書き戻すと旧い索引と旧い表が互いにそろい、索引は旧い表を指す状態に戻る。(2) `written` の各ファイルを、今の中身の SHA-256 が記録と同じとき（`split` が作り、その後に変わっていないと確かめられるとき）だけ消す。前の実行が移したファイルも含む。(3) `split.json` と `split.log` を消す | 同上。戻さなかったファイル（`tidied` で今の中身が変わっていたもの、`written` で SHA-256 が違ったもの）を `items` に `{path, reason: "source_changed", detail}` で並べる | 設定は旧い形のまま、旧い文書も旧い索引と表がそろった状態に戻り、移行先には `split` が作ったファイルが残らない。打ち直すと、直された旧い本体から手順 1 をやり直し、手順 3 が前の移行のファイルで `exists` を起こさない |
| `split` | `missing_source` | 旧い本体が無く、記録で手順 6 の完了を確かめられない | 「処理の手順」の最初の表の最後の行 | `StoreError`（設定は変えない） | 同上 | 旧い本体を戻すか、設定を手で直す |
| `split` | 書き込み・削除の失敗 | 容量・権限 | 手順 4〜7 | `OSError`。記録に終えた手順が残る。`cli._glossary_split` が `OSError` を受けて結果 JSON にする | `precondition`（終了コード 3、`items` に書けなかったパスと `detail`） | 打ち直すと、設計書の再実行の表のとおりに続く |
| `split` | 無視の判定ができない | リポジトリでない・`git` が使えない | 手順 3（`check_ignored` の `error`） | `StoreError`（`reason: ignored`、`detail` に `error`）。判定できないまま進めない | `precondition` | `git` の状態を直して打ち直す |
| `init` | `exists` | 設定が無く、本体の場所にマーカーの無い `README.md` がある。設定がある状態で `source` の引数が設定と違う | `init` の中 | `StoreError` | `precondition` | 何も書かない。`--source` を変えて打ち直す |
| `init` | `legacy_format` | 設定が旧い形 | `init` の中 | `StoreError`。`split` を打つよう示す | `precondition` | 何も書かない |
| `init` | `outside_repo` | `source` が外を指す・本体と文書の保存先が重なる | `init` の中 | `StoreError` | `precondition` | 何も書かない |
| `init` | `ignored` | 本体の `README.md` が Git の無視の対象か、無視の判定ができない | `init` の中（書く前） | `StoreError`（`items` にそのパス、判定できないときは `detail` に `error`） | `precondition` | 何も書かない。直し方は止まった原因で分かれる。`detail` に判定のエラーがあれば（Git が判定できなかった）、対象が Git のリポジトリの中であることと、`git` を実行できることを確かめてから、引数を変えずに打ち直す。無視の規則に当たった（`detail` が無い）ときは、設定の有無で分かれる。設定が無ければ、`--source` で Git が追跡する場所を選んで打ち直す。設定があれば、`--source` を変えると `exists` で止まるので、今の `source` が追跡の対象になるよう `.gitignore` などの除外の規則を直してから、引数を変えずに打ち直す（`source` 自体を変えたいときは、設定を手で直す） |
| `init` | 書き込みの失敗 | 容量・権限 | `README.md`・設定の書き込み | `OSError`。`cli._glossary_init` が受ける | `precondition`（終了コード 3、`items` に書けなかったパスと `detail`） | 設定を最後に書くので、打ち直すと欠けたものだけを書いて完了する |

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
| `_rewrite_config`・`_record` | `glossary_store.replace_files`・`jsonfile.read_object` | 上のストアの行と同じ | 使う |
| `guide_text`・`SplitOutcome` | 同じ責務 | `grep -rn "guide\|案内" src/ndf/domains/records` | 無い。新設する |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `init` | 設定も本体も無い所へ、`README.md` と設定が書かれ、設定が `glossary.schema.json` の検査を通り（`check.term_sections` が文字列の配列）、`render --check` と `ndf check` が通る。2 回目は何も書かない | `--source` で別の場所・設定だけがあり `README.md` が無い状態（`README.md` だけ書く） | マーカーの無い `README.md`・旧い形の設定・食い違う `--source`・外を指す `source`。無視の対象の `--source` で、設定も `README.md` も書かずに `ignored`。設定だけがあり、その `source` が無視の対象のときも `ignored` |
| `split` | 小さな旧い本体（`document` と表を持つ）が新しい形へ移り、設定が `json-files`。旧い本文と一致する旧い表が消え、索引が案内文書になる。`format` が無い設定も移る。もう一度打つと `already` | 手順 4 の途中・手順 5 の途中・手順 6 の後・手順 7 の後に止めた状態から打ち直して完了。旧い本体と移行先が同じディレクトリ（`docs/glossary/glossary.json` を `docs/glossary` へ移し、旧い表もそこにある）で、手順 6 で旧い本体を消した直後に止めた状態から打ち直すと、`missing_source` にならずに手順 7 で完了する。手で直した旧い表がある状態で手順 6 の後に止めて打ち直すと、完了した結果の `items` にその表が `kept_modified` で出る。旧い文書が `.ndf/glossary-doc/` の中にあり、生成したままの設定（`not_generated` で止まらずに移り、旧い文書が消える）。旧い文書が上限ちょうどの行数の設定で、移行の直後の `render --check` が通る | 重複・重なり・規則違反で何も書かない。手で直した旧い表が `kept_modified`。移行先の中身の違うファイルで `exists`。無視の対象の移行先で `ignored`。手順 2 の後に旧い本体を書き換えて `source_changed`（新しい本体のファイルが消え、手順 5 で消した旧い表と案内文書に置き換えた旧い索引が旧い本文に戻る）。手順 5 で表を 1 つ消した直後に止め、打ち直した実行の手順 6 の直前に旧い本体を書き換えると、`source_changed` で最初の実行が消した表も戻り、旧い索引から開ける。手順 4 の後に止め（移すファイルが無い打ち直しになる）、打ち直した実行の手順 6 の直前に旧い本体を書き換えると、`source_changed` で前の実行が移したファイルも消え、もう一度打ち直すと `exists` で止まらずに完了する。`split` が移した後に利用者が直した移行先のファイルは、`source_changed` で消えずに `items` に出る。手順 4 の後に止め、旧い本体の語を 1 つ直してから打ち直すと、前の実行が移したファイルが消えてから新しい旧い本体で移り、`exists` で止まらずに完了する。`split.log` の最後の行を途中で切った状態から打ち直しても、切れた行を読まずに続く。切った状態から打ち直して手順 4 で 1 つ移した後、手順 6 の直前に旧い本体を書き換えると、`source_changed` で、打ち直した後に移したファイルも消える（切れた行が切り詰められ、後の行が 1 行として読める）。移す 1,330 ファイルに対して `split.json` の書き直しが手順の区切りの回数（10 回未満）で済み、`split.log` は 1 ファイルにつき 1 行の追記である（書き込みの回数を数える差し替えで確かめる）。記録の無い手順 6 の後で `missing_source`。マーカーの無い `split.json`・1 行目にマーカーの無い `split.log`・利用者のファイルで `not_generated`。旧い文書が `.ndf/glossary-doc/` の中にあり、そのうち 1 つを手で直した設定で、何も書かずに `not_generated` |
| `_missing_files` | 既に一致するファイルがあるとき、無いものだけを返す | すべてあるとき空 | 違う中身・作らないファイル |
| `guide_text` | `guide_text("docs/glossary.md", "docs/glossary")` のリンク先が `glossary/README.md`。語の数を含まない | 索引が根にある（`glossary.md` と `docs/glossary` で `docs/glossary/README.md`）・索引と本体が別の枝にある（`a/glossary.md` と `b/glossary` で `../b/glossary/README.md`）・空白と `#` を含む移行先（`docs/glossary.md` と `docs/Team Glossary` で `Team%20Glossary/README.md`、`docs/C#` で `C%23/README.md`）。どれも、案内文書を CommonMark で解釈したリンク先を、索引の親ディレクトリから解いて URL デコードすると `<source>/README.md` の実パスになる | — |

## 確定仕様化の書き戻し（`spec.py`）

確定仕様化は、実装の後に、設計書の内容を `docs/specifications/` の仕様書へ移す工程である（設計書の「今の姿」）。

満たす決定: 決定 6・9、受け入れ条件 3

この設計では、確定仕様化が途中で止まっても、同じコマンドを打ち直せばコミットまで続けられるようにする。そのために、書き戻した語ファイルのパスを確定仕様化の記録 `.ndf/glossary-doc/spec.json` に残し、コミットが済んだと Git で確かめられるまで消さない。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `finalize` | `spec.py` | 変更 | `finalize(root: Path, specs: Sequence[str], removed: Sequence[str], overrides: Mapping[str, str]) -> list[str]`（変えない） | 下の「呼び出しの手順」の 1〜7 を行い、コミットに入れるパスを返す。記録は消さない（コミットするかどうかを知らないため） |
| `_glossary` | 同上 | 変更 | `_glossary(root: Path, lay: gd.Layout, g: Mapping[str, Any], removed: set[str], texts: Mapping[str, str], overrides: Mapping[str, str], record: Mapping[str, Any] \| None) -> list[str]` | 手順 5。語の `source` を付け替え、変わった語のファイルだけを書き戻して、コミットに入れる語ファイルのパス（下の「返すパス」）を返す。`lay`・`g` は `finalize` が手順 2 で読んだものを受け取り、読み直さない |
| `_read_record` | 同上 | 新設 | `_read_record(root: Path, lay: gd.Layout, g: Mapping[str, Any]) -> dict[str, Any] \| None` | 手順 2。記録を読み、マーカーと各パスを確かめて返す。記録が無ければ `None` |
| `_settled` | 同上 | 新設 | `_settled(root: Path, record: Mapping[str, Any]) -> bool` | 手順 3。記録の操作が、コミットまで済んだか、効果が何も残っていないかを確かめる。どちらかなら True |
| `drop_record` | 同上 | 新設 | `drop_record(root: Path) -> None` | 記録を消す。無ければ何もしない |
| `commit` | 同上 | 変更 | `commit(root: Path, paths: Sequence[str], message: str) -> str`（変えない） | これまでと同じく渡したパスだけをコミットする。`git add` と `git commit` に `--literal-pathspecs` を付け、パスをパターンとして展開させない。記録は消さない |
| `_spec` | `cli.py` | 変更 | `_spec(args, root)`（変えない） | `finalize` を呼んだ後、`args.message` が無ければパスを返して終える（記録は残す）。`args.message` があれば `commit` を呼び、成功した後で `drop_record` を呼ぶ |

記録を消す時機は、`finalize` ではなく `_spec` の分岐で決める。`finalize` は `-m` の有無を受け取らないので、`finalize` の中で記録を消すと、`-m` のコミットが失敗したときに再開に使う記録が先に消えるためである。`-m` を渡さないときは、利用者（`plan-to-spec` の手順 7）が後で `git add` と `git commit` を打つので、`_spec` も記録を消さない。その記録は、次に `finalize` を打ったときに手順 3 が片付ける。

### 記録の項目

| 項目 | 中身 |
| --- | --- |
| `written_by` | マーカー。`ndf records spec` |
| `specs` | 渡した確定仕様のパス（`_rel` でそろえ、重複を除いて昇順） |
| `removed` | 消す設計のパス（同じくそろえて昇順） |
| `source_of` | `--source-of` で渡した 語 → ファイル の対応（ファイルは `_rel` でそろえる） |
| `phase` | `write`（語ファイルの名前を変える前）か `delete`（設計を消し始める前） |
| `terms` | この操作が書いた語ファイルの並び。各要素は `{path, sha256}` と、必要なら `edited_sha256`。`path` は `prepare_terms` が返した実際のパス（根からの相対）、`sha256` は書いた本文の SHA-256 |

`specs`・`removed`・`source_of` の 3 つを、操作を見分ける鍵と呼ぶ。語の出所は、確定仕様の本文と `--source-of` で決まる。鍵が同じなら、同じ入力から同じ計画が立つので、前の実行が書いた語をそのまま引き継げる。

### 呼び出しの手順

`ndf records spec finalize` を打つと、次の順に進む。用語集の設定が無いプロジェクトでは、記録を使わず、手順 1・4・6・7 だけを行う（これまでと同じ）。

| 順 | 処理 | 担う関数 | 止まる条件 |
| --- | --- | --- | --- |
| 1 | 引数のパスを `_rel` でそろえ、確定仕様を読む | `finalize` | `SpecError`（これまでと同じ） |
| 2 | `glossary.layout`・`glossary.load` で本体を読む。続けて記録を読む（下の「記録の読み込み」） | `finalize`・`_read_record` | 本体の誤りは `StoreError`。記録の誤りは `invalid_file` |
| 3 | 記録があれば、コミットまで済んだか、効果が残っていないかを確かめ、どちらかなら記録を消して、記録が無いものとして続ける（下の「済んだ記録の片付け」） | `_settled`・`drop_record` | — |
| 4 | 消す設計の有無を確かめる。記録があり、鍵が今回と同じで、`phase` が `delete` なら、記録の `removed` にあって今は無い設計を、前の実行が消したものとして許す。それ以外で無い設計があれば止まる | `finalize` | `SpecError`（`消す設計が無い`） |
| 5 | 記録の鍵を今回と比べ、語を書き戻す（下の「書き戻し」） | `_glossary` | `spec_pending`・`spec_edited`・`not_generated`・`SourceError`・`RenderError`・`OSError` |
| 6 | 記録の `phase` を `delete` にして書き直してから、残っている設計を消す | `finalize` | `OSError` |
| 7 | コミットに入れるパスを返す。確定仕様、手順 5 の語ファイル、記録の `removed` のすべて（前の実行が消した設計も含む） | `finalize` | — |
| 8 | `-m` があれば `commit` で渡したパスをコミットし、成功したら `drop_record` で記録を消す。`-m` が無ければ、記録を残したまま結果を返す | `_spec` | `GitError` は `precondition`（記録は残る） |

手順 4 で記録を確かめるのは、手順 6 の途中で止まった実行の打ち直しのためである。これまでの `finalize` は、`--remove` の設計が 1 つでも無いと `_glossary` を呼ぶ前に止まった。そのため、2 つの設計のうち 1 つを消した後で止まると、同じコマンドを打ち直しても先へ進めず、前の実行が書き戻した語ファイルも返らなかった。

### 記録の読み込み（手順 2）

記録のパスと、記録の中のパスは、ファイルを開く前に次の順で確かめる。どれかに反すれば、何も書かずに `StoreError`（`{path: ".ndf/glossary-doc/spec.json", reason: "invalid_file", detail}`）で止まる。記録に別のファイルのパスが混ざっていると、手順 7 がそのパスを返し、`-m` のコミットが確定仕様化と関係の無い作業中のファイルを取り込むためである。

1. 記録のパスを `safe_path` で確かめ、JSON のオブジェクトで、`written_by` がマーカーと一致することを確かめる
2. `specs`・`removed` の各パスと `source_of` の各ファイルが、`_rel` でそろえた形のまま変わらない（リポジトリの外を指さず、`..` を含まない）ことを確かめる
3. `terms` の各 `path` が、手順 2 で読んだ本体に実在する語ファイルであることを確かめる。具体的には、`<lay.source>/terms/<id>/<名前>` の形で、`<id>` が `g` のコンテキストにあり、`<名前>` が `is_temp` に当たらず、`<名前>` を NFC にした値が、そのコンテキストのどれかの語の `term_filename(term)` と完全に一致すること。最後に `safe_path` で確かめる
4. 3 を通ったパスだけを、手順 3 と 5 で開く

### 済んだ記録の片付け（手順 3）

次のどちらかに当たる記録は、役目を終えたものとして消し、記録が無いものとして手順 4 へ進む。どちらにも当たらなければ、記録を残して手順 4 へ進む。

| 状態 | 確かめ方 | 片付けてよい理由 |
| --- | --- | --- |
| コミットまで済んだ | `HEAD` の木で、記録の `terms` のすべてのパスの中身の SHA-256 が記録の `sha256`（`edited_sha256` を持つ要素はその値）と一致し、記録の `removed` のどのパスも `HEAD` に無い | 書いた語と消した設計がコミットに入っている。`-m` のコミットの後、記録を消す前に止まった場合と、`-m` を渡さずに利用者がコミットした場合がこれに当たる |
| 効果が残っていない | 作業場所で、記録の `terms` のすべてのパスの中身が `HEAD` の中身と同じで、記録の `removed` のすべての設計が作業場所にある | 語ファイルの名前を変える前に止まったか、利用者が前の操作を取り消した（`git restore` で語ファイルと設計を戻した）。どの語ファイルにも前の操作の変更が残っていないので、記録を消しても失うものが無い。戻した語は `pending_source` を持つので、打ち直すと計画が選び直す。`spec_edited` で止まった後の記録は、編集された語ファイルが `HEAD` と違うので、これに当たらず残る |

`HEAD` の中身は、`git cat-file --batch` を 1 回起動し、`HEAD:<パス>` を記録のすべてのパスの分だけ渡して読む。パスはオブジェクト名として渡すので、パターンとして展開されない。この Git の起動は、記録があるときの `finalize` に 1 回だけ足す。記録が無いときは起動しない。

### 書き戻し（手順 5）

`_glossary` は次の順に進む。

1. **鍵の照合**: 記録があり、鍵が今回と違えば、何も書かずに `StoreError`（`spec_pending`）で止まる。`items` には、記録の `terms` の各パスと記録の `removed` の各パスを `{path, reason: "spec_pending"}` で並べ、`detail` に記録の鍵を書く。前の操作が書いた語は前の確定仕様を指しているので、鍵を変えた計画で上書きせず、利用者に次のどちらかを選ばせる
   - 前の操作を終える: `detail` の鍵と同じ引数で打ち直し、返ったパスをコミットする
   - 前の操作を取り消して、引数を変えてやり直す: `items` のパスを `git restore --source=HEAD --staged --worktree -- <パス>` で戻してから、新しい引数で打ち直す。戻すと記録は手順 3 の「効果が残っていない」に当たり、自動で消える
2. **計画**: `plan_glossary(g, removed, texts, overrides)` で計画を立て、`plan.sources` の語を `prepare_terms` に渡して、書く先と本文の並びを得る。上限の確かめは、`render_files(applied, lay, DOC_MARK)` で本文を作るだけで行う（文書は書かない）
3. **前の実行が書いた語の振り分け**: 記録の `terms` の各要素を、今の中身で次のとおりに分ける
   - 中身が `sha256` と一致する: 前の実行が書いた後、誰も直していない。引き継ぐ
   - 中身は違うが、パスが 2 の今回の書く先にある: 名前を変える前に止まった語で、`pending_source` が残っているので計画が選び直した。2 の新しい要素で置き換える
   - 中身が違い、今回の書く先にも無い: 前の実行の後に利用者が編集した語である。`edited_sha256` が今の中身と一致し、語の `source` が今回の `specs` のどれかで、`pending_source` を持たなければ、利用者が確かめた後の打ち直しなので、引き継ぐ（`sha256` を今の中身の値にする）。それ以外は `spec_edited` の対象に集める
4. **編集された語での停止**: 3 で `spec_edited` の対象があれば、それぞれの `edited_sha256` を今の中身の SHA-256 にして記録を書き直し、語ファイルにも設計にも触れずに `StoreError`（`spec_edited`）で止まる。`items` には `{path, reason: "spec_edited", detail}` を並べ、`detail` に、語の `source` が確定仕様を指しているかを書く。利用者の編集はそのまま残る。利用者は、語の `source` が確定仕様を指していることを確かめ（指していなければ直し）、同じコマンドを打ち直す。打ち直した実行は 3 の条件で引き継ぎ、編集を含めて返す。黙って外すと、コミットされた用語集でその語が消した設計を指したままになり、黙って含めると、利用者が見ていない編集がコミットに入るためである
5. **保存先の確かめ**: `doc_dir_items` で `.ndf/glossary-doc/` にマーカーの無いファイルが無いことを確かめる。あれば何も書かずに `not_generated` で止まる。この確かめを、次の `.gitignore` の書き込みより先に行う。利用者が `.ndf/glossary-doc/.gitignore` を手で置いていれば、ここで止まり、そのファイルを書き換えない
6. **記録を書く**: 保存先の `.gitignore` が無ければ書く（`split` と同じ本文）。続けて、記録を `phase: "write"` で `replace_files([...], private=True)` で書く。`terms` は、3 で引き継いだ要素と 2 の要素を、パスごとに 1 つにまとめた並びである（同じパスは 2 の要素を採る）。前の実行の要素を落とさずにまとめるので、2 回止まってから完了しても、1 回目に書いた語が返るパスから漏れない
7. **書き戻す**: `replace_files` で、2 の書く先の名前を変える。容量や権限で一時ファイルの書き込みが失敗すれば、どの語ファイルも変わらない。名前の変更の途中で失敗すれば一部の語だけが新しくなるが、6 の記録に書く先があるので、打ち直すと 3 で拾える
8. **返す**: 6 の `terms` のすべてのパスを返す

- これまで: 本体の 1 ファイルを書き直し、`glossary.render` で文書を作り直して、本体のパスと文書のパスを返していた
- 返すパス: この操作が書いた語ファイル（前の実行の分を含む）だけで、実際の名前である（NFD の名前で保存された語ならその名前）。`source` が今回の確定仕様と同じというだけの語は返さない。以前からその仕様を指している語の作業中の編集を、コミットへ取り込まないためである。結果の `items[].path` にも、`-m` を渡したときのコミットの対象にも `.ndf/glossary-doc/` は入らない
- 事前条件: 設定が新しい形
- 副作用: 変えた語のファイルと記録の書き込み。`plan` が無い（移す語が無い）ときは語ファイルを書かず、記録から引き継いだパスだけを返す

### Git へパスを渡すとき

返す語ファイルのパスは、角括弧を含みうる（ファイル名の規則は `[`・`]` を置き換えない）。Git はパスの引数をパターンとして解釈するので、`--` の後に置いても、`a[bc].json` は `ab.json` や `ac.json` にも一致する。そこで、返したパスを Git に渡す 2 か所では、どちらも `--literal-pathspecs` を付けて文字どおりに渡す。

- `commit`: `git --literal-pathspecs add -A -- <パス>` と `git --literal-pathspecs commit -q -m <件名> -- <パス>`
- `plan-to-spec` の手順 7: `git --literal-pathspecs add -A -- <items[] の path のすべて> [docs/specifications/README.md]` の後に `git commit -m <件名>`（パスを渡さない）

### 手順書（`plan-to-spec` の手順 7）に足すこと

`plan-to-spec` の手順 7 には、上の `git add` の形に加えて、次の再開の方法を書く。

- `finalize` の後、コミットの前に止まった（セッションが切れた）ときは、同じ引数で `finalize` を打ち直す。記録が残っているので、前の実行と同じパス（消した設計を含む）が返る。返ったパスでコミットする
- `spec_pending` で止まったときは、`detail` の引数で打ち直して前の操作を終えるか、`items` のパスを `git restore --source=HEAD --staged --worktree -- <パス>` で戻してから新しい引数で打ち直す
- `spec_edited` で止まったときは、`items` の語ファイルの `source` が確定仕様を指していることを確かめ、同じ引数で打ち直す
- 記録はコミットが済めば次の `finalize` が自動で消すので、手で消さない

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_read_record` | `invalid_file` | 記録が読めない・マーカーが無い・記録のパスが語ファイルでない | 手順 2 | `StoreError` | `precondition`（`items` に記録のパスと `detail`） | 何も書かない。記録を調べて直すか消してから打ち直す |
| `finalize` | 消す設計が無い | 記録で消したと確かめられない設計が無い | 手順 4 | `SpecError`（これまでと同じ） | `precondition` | 何も書かない |
| `_glossary` | `spec_pending` | 鍵の違う前の操作がコミットされていない | 手順 5 の 1 | `StoreError` | `precondition`（`items` に記録の語ファイルと設計） | 何も書かない。前の操作を終えるか、取り消してから打ち直す |
| `_glossary` | `spec_edited` | 前の実行の後に編集され、計画にも入らない語がある | 手順 5 の 4 | 記録の `edited_sha256` だけを書き直して `StoreError` | `precondition`（`items` にその語ファイル） | 語ファイルも設計も変えない。`source` を確かめて同じ引数で打ち直す |
| `_glossary` | `not_generated` | `.ndf/glossary-doc/` にマーカーの無いファイルがある | 手順 5 の 5 | `StoreError` | `precondition`（`items` に全件） | 何も書かない（`.gitignore` も書かない）。ファイルを動かしてから打ち直す |
| `_glossary` | `SourceError` | 確定仕様に語が無い・決められない | `plan_glossary`（これまでと同じ） | これまでと同じ（書く前に止まる） | `precondition`（これまでと同じ） | 何も書かない |
| `_glossary` | `RenderError` | 付け替えた後で上限を超える | 書く前の本文作り | これまでと同じ | `check_failed`（これまでと同じ） | 何も書かない |
| `_glossary` | `StoreError` | 本体の形の誤り・旧い形の設定・書き込む語の重なり | `load`・`prepare_terms` | `cli._spec` が `ValueError` より先に受けて `items` を並べる | `precondition` | 語ファイルは何も変わらない |
| `_glossary` | `OSError`（`ReplaceError` を含む） | 容量・権限・書く先を別のプロセスが開いている | 手順 5 の 6・7 | `cli._spec` の既存の `(ValueError, OSError)` の節が受ける | `precondition`（終了コード 3） | 一部の語だけが新しくなっても、記録に書く先があるので、打ち直すとそれらも返す |
| `finalize` | 設計の削除の失敗・強制終了 | 設計のファイルを消せない・プロセスが殺された | 手順 6 | 記録が `phase: "delete"` で残る | 削除の失敗は `precondition` | 打ち直すと、消した設計を許して残りを消し、すべての語ファイルと設計を返す |
| `_spec` | コミットの失敗 | フックの拒否・Git の誤り | 手順 8 | 記録を消さない | `precondition` | 原因を直して同じ引数で打ち直すと、同じパスでコミットする |
| `_spec` | コミットの後の停止 | コミットの後、`drop_record` の前にプロセスが殺された | 手順 8 | 記録が残る | — | 次の `finalize` の手順 3 が「コミットまで済んだ」として消す。`spec_pending` で止まらない |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `_glossary` | `pending_source` を持つ語の `source` が移り、`pending_source` が消える。返るパスが語ファイルだけで、`.ndf/glossary-doc/` を含まない。前後で、移していない語のファイルが変わらない | 移す語が 0 件（何も書かず空）。同じ確定仕様を前から `source` に持つ別の語に作業中の編集があっても、返すパスと `-m` のコミットに入らない。NFD の名前の語ファイルを移すと、返すパスが NFD の名前で、NFC の名前のファイルが増えない | 確定仕様に語が無い（何も書かない）・上限超過（何も書かない）。2 語を移す計画で 2 語目の一時ファイルの書き込みを失敗させると、どちらの語ファイルも変わらず、打ち直すと 2 語のファイルがどちらも返る。2 件目の `os.replace` を失敗させた後に打ち直すと、1 語目（記録から）と 2 語目（選び直し）の両方が返る。3 語を移す計画で、1 回目に 1 語目だけ、2 回目に 2 語目だけ名前を変えて止め、3 回目で完了すると、3 語のパスがすべて返り、`-m` のコミットに 3 語がそろう。`.ndf/glossary-doc/.gitignore` に利用者のファイル（マーカー無し）があると `not_generated` で止まり、その `.gitignore` も語ファイルも記録も変わらない |
| 記録の照合 | 鍵が同じ打ち直しで、前の実行の語を引き継ぐ | `--source-of` だけを変えた打ち直し・確定仕様だけを変えた打ち直しで、どちらも `spec_pending` で止まり、語ファイルが変わらない。`items` のパスを `git restore` で戻してから新しい引数で打ち直すと、記録が消えて完了する | 記録の `terms` に語ファイルでないパス（`README.md`・`issues/x.md`・`../x`・シンボリックリンク・一時ファイルの名前）があると、そのファイルを開かずに `invalid_file` で止まる（読む関数を呼ばれたら失敗する差し替えにして確かめる） |
| 編集された語 | — | 前の実行の後に語の意味を直してから打ち直すと、`spec_edited` で止まり、設計が消えず、編集が残る。そのまま打ち直すと、編集を含めて返り、設計が消える | `spec_edited` で止まった後、語の `source` を消した設計に戻してから打ち直すと、再び `spec_edited` で止まる |
| `finalize` | 2 つの設計を消す操作で、1 つ目を消した直後に止め、同じ引数で打ち直すと、止まらずに 2 つ目を消し、2 つの設計と語ファイルをすべて返す | 用語集の設定が無いプロジェクトで、記録を作らない | 記録の無いまま設計が 1 つ無いと、これまでどおり `消す設計が無い` で止まる |
| `_settled` | `-m` のコミットの後、記録を消す前に止めた状態で、別の設計の確定仕様化を打つと、記録が消えて進む（`spec_pending` にならない）。`-m` を渡さずに利用者がコミットした後も同じ | 名前を変える前に止めた記録は「効果が残っていない」として消え、打ち直しが計画から語を選び直す | コミットしていない記録は消えない。`git cat-file` の起動が、記録があるときだけ 1 回である（起動を数える差し替えで確かめる） |
| `_spec` | `-m` でコミットが成功すると、記録が消える。`-m` が無ければ記録が残り、同じ引数で打ち直すと同じパスが返る | — | コミットを失敗させると記録が残り、打ち直すと同じパスでコミットする |
| `commit` | 渡したパスだけがコミットに入る | 語の名前に角括弧を含む語ファイル（`a[bc].json`）と、同じパターンに一致する別の作業中の語ファイル（`ab.json`）があるとき、`ab.json` がステージにもコミットにも入らない | — |

## 禁止語の検査（`checks/words.py`）

満たす決定: 決定 9・10、受け入れ条件 3

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `banned_words` | `words.py` | 変更 | `banned_words(repo_root: Path, config_name: str) -> BannedWords` | 設定ファイルを読む前に、そのパスを `glossary_store.safe_path` で確かめる。続けて設定を読み、`glossary_store.read` で本体を読む。設定ファイルがリポジトリの外を指すとき・旧い形の設定・読み込みの失敗は `CheckError` にする |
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
| `banned_words` | 設定ファイルがリポジトリの外を指す・設定が旧い形・本体が読めない | 設定ファイルのシンボリックリンク・`split` 前の設定・本体の誤り | 設定ファイルを読む前の `safe_path`・`glossary_store.is_legacy`・`read` | `StoreError` を `CheckError("用語集を読めない: …")` に包んで投げる（`checks/run.py` が受ける） | `ndf check` が失敗の項目を出す | 設定か本体を直して打ち直す |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `_words_from`・`_standalone_from` | 1 つの廃止した語を 2 つの語が持つとき `「A」か「B」`、3 つで `「A」、「B」か「C」`。決定 10 の 10 語（`宣言`・`照合`・`行き先`・`控え`・`控える`・`区間`・`台帳`・`枠`・`段`・`印`）の理由が新しい文になる | 同じ語が複数のコンテキストに出る（1 回だけ）・設定の禁止語でもある `配布` の理由が「禁止語」のまま | — |
| `banned_words` | 新しい形の本体から前と同じ場所の語が当たる。設定が無ければ空 | 当てない語（`_exempt_from`）の結果が前と同じ | 旧い形の設定で `CheckError`。設定ファイルがリポジトリの外を指すシンボリックリンクなら `CheckError`。`banned_words` が設定を読む関数（今の `words._read`）を、呼ばれたら失敗する差し替えに替え、差し替えが 1 回も呼ばれないことで、開く前に拒んだことを確かめる |

## エントリポイントと契約（`cli.py`・`diff_kinds.py`・設定のスキーマ）

満たす決定: 決定 5・7、受け入れ条件 4

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `_glossary_init` | `cli.py` | 新設 | `_glossary_init(args: argparse.Namespace, root: Path) -> dict[str, Any]` | `init` を呼び、書いたパスを `items` で返す。`OSError` をこのハンドラーで受け、`precondition` を返す |
| `_glossary_split` | 同上 | 新設 | `_glossary_split(args: argparse.Namespace, root: Path) -> dict[str, Any]` | `split` を呼び、`migrated`・`already` の要約と `kept_modified` の `items` を返す。`OSError` をこのハンドラーで受け、`precondition` を返す |
| `_glossary_render` | 同上 | 変更 | `_glossary_render(args, root)`（シグネチャは同じ） | `--check` で返すのは、読み込みと上限の結果だけ（コミットした文書と比べないので、違うファイルは常に 0 件）。`StoreError` は `items` つきで返す。`OSError` をこのハンドラーで受け、`precondition` を返す |
| `_spec` | 同上 | 変更 | `_spec(args, root)`（同上） | `StoreError` を、`ValueError` を受ける節の前で受ける。`-m` のコミットが成功した後で `spec.drop_record` を呼ぶ（「確定仕様化の書き戻し」の呼び出しの手順 8） |
| `_run` | 同上 | 変更 | `_run(args)`（同上） | `StoreError` を `precondition` で返し、`items` を付ける。`GlossaryError` は `StoreError` の子にして、同じ節で受ける |
| `_parser` | 同上 | 変更 | `_parser() -> argparse.ArgumentParser` | `glossary init [--source <ディレクトリ>]` と `glossary split [--to <ディレクトリ>]` を足す |
| `_glossary_decl_files` | `scripts/lib/diff_kinds.py` | 変更 | `_glossary_decl_files(root: Path) -> tuple[str, ...]` | 設定の `source` を `<source>/**` のパターンとして返す（`document` は返さない。案内文書は `**/*.md` が数える） |

- `OSError` を受ける場所: 書き込みと削除を行う 3 つのハンドラー（`_glossary_render`・`_glossary_split`・`_glossary_init`）が、それぞれ `except OSError as exc` で受け、`result.stopped(TOOL, "precondition", <何をしようとして失敗したか>, items=[{"path": <exc.filename をリポジトリの根からの相対にした値>, "reason": "os_error", "detail": str(exc)}])` を返す（`exc.filename` が無ければ `items` は空）。これまでの `_run` は `OSError` を受けないので、ハンドラーで受けないと、容量不足や権限エラーの利用者は結果 JSON を受け取れない。`_spec` は今も `(ValueError, OSError)` を受けているので変えない
- 入出力のスキーマ: `plugins/ndf/contracts/schemas/io/records.args.schema.json` に、`glossary init`（`--cwd`・`--source`）と `glossary split`（`--cwd`・`--to`）の 2 つの下位の命令を足す。`plugins/ndf/contracts/schemas/io/records.result.schema.json` の `items` の要素に、この設計で返す項目のうち今の許可の一覧に無い `terms`（文字列の配列）・`file`（文字列）・`detail`（文字列）を足す（`path`・`reason`・`context`・`term` は既にある）。`plugins/ndf/docs/contracts/commands.md` は `ndf check --write-spec` で作り直す
- `_run`: `StoreError` を `GlossaryError` の親にする（`GlossaryError(StoreError)`、`reason` は `config`、`items` は空）。`glossary.py` の既存の `raise GlossaryError(...)` は変えない。
- 設定の契約: `ndf-files.json` の `keys` から `document`・`document_dir` を外す。スキーマは `format` の列挙を `json-files` だけにし、必須項目に `format`・`source` を足し、`document`・`document_dir` を消す。旧い形の設定がスキーマに反するようになるので、`ndf check` の設定の検査も `split` を促す。
- 手順書の直し: `glossary-format.md` の設定のテンプレートと文書の説明を新しい形にする。`requirements-design/SKILL.md` の手順 0 は用語集が無いときに `ndf records glossary init` を打つ。`plan-to-spec/SKILL.md` は、用語集を指す先を本体の `README.md` にし、手順 7 の `git add` に `--literal-pathspecs` を付け、止まったときの再開の方法を書く（「確定仕様化の書き戻し」の「手順書に足すこと」）。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_run` | `StoreError` | 設計書の理由の表 | 各関数の中 | `result.stopped(TOOL, "precondition", str(exc), items=exc.items)` | `precondition` と `items`。終了コードは 3（`result.emit` が終了コードの契約から決める） | 各関数の欄のとおり |
| `_glossary_render`・`_glossary_split`・`_glossary_init` | `OSError` | 容量・権限 | 各ハンドラー | 上の「`OSError` を受ける場所」のとおり | `precondition` と `items`。終了コードは 3 | 各関数の欄のとおり |
| `_glossary_render` | `RenderError` | 上限超過 | `render` | 今と同じ（`check_failed`・`items` にコンテキストの id と行数） | 今と同じ | 今と同じ |
| `_glossary_decl_files` | 設定が読めない | 設定の誤り | 今と同じ | 今と同じ（空を返す） | — | — |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `_glossary_init`・`_glossary_split` | 設計書の入出力のコントラクトの表どおりの終了コードと `items`。`split` の `kept_modified` が `items` に出る。結果が `records.result.schema.json` を通る | 打ち直して `already`・`ok` | `precondition` の `items` に理由が並び、終了コードが 3。`name_collision`（`terms`・`file`）と `invalid_file`（`detail`）の結果もスキーマを通る。書き込みで `OSError` を起こすと、例外で落ちずに `precondition` の結果 JSON が出る |
| `records.args.schema.json` | `glossary init --source x`・`glossary split --to x` が通る | 引数の無い `glossary init`・`glossary split` | 知らない引数（`glossary split --source`）が通らない |
| `_glossary_render` | `--check` が、文書をコミットしていない状態で `ok` を返す | — | 旧い形の設定で `legacy_format`。上限超過で `check_failed` |
| `_glossary_decl_files` | `source` から `<source>/**` を返す。`docs/glossary/terms/x/y.json` だけの変更が文書のみの変更になる | `source` が末尾に `/` を持つ | 設定が無い・読めない（空） |
