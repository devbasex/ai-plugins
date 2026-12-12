# #2884 の詳細設計: 用語集を 1 語 1 ファイルで保存し、旧い形から移す

設計書 [issue-2884-design.md](design.md) の構成要素を、ファイルと関数の粒度へ下ろした文書である。決定と規則（ファイル名の導き方・読み込みの止まる条件・`split` の手順など）は設計書にあるので、ここへは写さず、節の名前と決定の番号で指す。ここで決めるのは、どのファイルのどの関数がそれを受け持つか、各関数の入力・返り・失敗の扱いである。

この文書の「本体」は、人か AI が直す語と意味の元データ（コミットする JSON。設定の `source` の下）であり、「文書」は、本体から `ndf records glossary render` が作る人が読む Markdown（索引とコンテキストごとの表）である。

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
│   ├── glossary_lint.py *     … 足した行と PR の本文を読み、語の検査を当てる（lint）
│   ├── glossary_lint_decide.py * … 廃止した語・識別子・未登録の語の当て方と代わりに書く語（I/O を持たない）
│   ├── glossary_pr_body.py *  … 違反の PR をキューから外す（信頼できるワークフローから呼ぶ）
│   ├── spec.py                … 確定仕様化の語の書き戻し
│   ├── cli.py                 … init・split・lint のサブコマンドと、止まったときの出力
│   └── __init__.py            … モジュールの一覧の行
└── checks/words.py            … 禁止語の読み込み（当て方は glossary_lint_decide から使う）
scripts/lib/diff_kinds.py      … 文書のみの変更の判定
plugins/ndf/agents/{supervisor,worker}.md … 書く前に用語集を読む手順を指す 1 行
.github/workflows/glossary.yml … 足した行に lint を打つステップ
.github/workflows/glossary-pr-body.yml * … PR の本文だけに lint を打つ
.github/workflows/glossary-pr-body-trusted.yml * … 違反の PR をキューから外す（PR の側のコードを動かさない）
scripts/required-checks-allow.json … 本文のジョブを必須のチェックの宣言に登録する
plugins/ndf/skills/pr/SKILL.md … PR の本文を書く前に読み、送る前に lint を打つ手順を指す
plugins/ndf/src/ndf/domains/crossreview/fixer.py … 修正担当の起動指示に、読む手順を指す 1 行
```

依存の向き: `cli` → `glossary_migrate` → `glossary` → `glossary_store`・`glossary_decide`。`cli` → `glossary_lint` → `glossary`・`glossary_lint_decide`・`adapters.github_queue`。`cli` → `glossary_pr_body` → `glossary`・`glossary_lint_decide`・`adapters.github`・`adapters.github_queue`。`ci_queue` → `adapters.github_queue`（`group_ref`）。`spec` は `glossary`・`glossary_store` を、`checks/words.py` は `glossary_store` と `glossary_lint_decide` を呼ぶ。`glossary_lint_decide` は何も呼ばない。`glossary_decide` は何も呼ばず、`glossary_store` は `jsonfile` と書き込みの補助（下の「既存の部品の再利用」）だけを呼ぶ。`glossary_migrate` は無視の確かめに `project.write.check_ignored` を呼ぶ。上へ戻る向きは無いので循環しない。この設計で足す型は、例外 2 つ（`StoreError`・`ReplaceError`）とデータクラス 4 つ（`glossary_migrate.py` の `SplitOutcome`・`spec.py` の `SpecOutcome`・`glossary_lint_decide.py` の `Matcher`・`CommentStyle`）、`glossary_store.py` の本体の読み先を表す `Protocol` の `TreeSource` とその実装 2 つ（`FsTree`・`IndexTree`）、`adapters/github_queue.py` の `GroupRef`、`glossary_lint_decide.py` の Ruby の文字列の状態 `RubyStrings`（今どの種類の文字列の中か・ヒアドキュメントの終わりの識別子・`%` の記法の区切り文字の深さを持つデータクラス）である。あわせて、既存の `GlossaryError` を `StoreError` の子にする。型が少なく、設計書にも型の関係の図が無いので、描かない。

| パス | 種類 | 役割 1 文 | 依存する先 | クラスまたはモジュール | メソッドと最上位の関数 |
| --- | --- | --- | --- | --- | --- |
| `plugins/ndf/src/ndf/domains/records/glossary_store.py` | 新設 | 本体を読んで辞書にし、語を 1 ファイルずつ書き、名前とパスの規則を持つ | `jsonfile`・`glossary_write`・`glossary_temps`・`glossary_access` | `StoreError`・`FsTree`・`IndexTree` | `is_legacy`・`check_context_id`・`term_key`・`term_filename`・`path_key`・`name_to_term`・`safe_path`・`check_separate`・`read`・`read_from`（Task 9）・`build_tree`・`format_term`・`write_terms`・`prepare_terms`・`replace_files`・`readme_text`・`tree_digest`・`is_temp`・`sweep_temps`（`replace_files`・`is_temp`・`sweep_temps` は下の 3 行のモジュールが持ち、ここからも呼べる） |
| `plugins/ndf/src/ndf/domains/records/glossary_write.py` | 新設 | 渡したファイルを一時ファイルへ書き、まとめて名前を変える | `glossary_temps`・`glossary_access` | `ReplaceError` | `replace_files` |
| `plugins/ndf/src/ndf/domains/records/glossary_temps.py` | 新設 | 一時ファイルを作って記録し、強制終了で残ったものを片付ける | `filelock`・`places`・`glossary_access` | `WriteLog` | `is_temp`・`temp_name`・`remove_temps`・`sweep_temps`、内部の `_pid_state` |
| `plugins/ndf/src/ndf/domains/records/glossary_access.py` | 新設 | OS ごとのアクセス権の扱いと、リンクをたどらない読み込みを持つ | 標準ライブラリの `os`・`ctypes` | — | `open_restricted`・`match_access`・`copy_access`・`make_private`・`confirm_mode`・`read_beneath`・`entry_identity`・`make_private_dir`・`is_private_dir`・`check_windows` |
| `plugins/ndf/src/ndf/domains/records/glossary_migrate.py` | 新設 | 用語集を新しく用意し（`init`）、旧い形の本体を新しい形へ移す（`split`） | `glossary`・`glossary_store`・`glossary_decide`・`project.write`（`check_ignored`） | `SplitOutcome` | `init`・`split`・`guide_text`、手順ごとの内部の関数 7 つ |
| `plugins/ndf/src/ndf/domains/records/glossary.py` | 変更 | 設定から保存先を求め、文書を `.ndf/glossary-doc/` へ作る | `glossary_store`・`glossary_decide`・`files` | `GlossaryError` | `layout`（変更）・`legacy_layout`（新設）・`load`（変更）・`doc_dir_items`（新設）・`render`（変更） |
| `plugins/ndf/src/ndf/domains/records/glossary_decide.py` | 変更 | 辞書から文書の本文を作る（保存先を知らない） | なし | `Layout`・`RenderError` | `render_files`（変更）、`DOC_MARK`（新設の定数） |
| `plugins/ndf/src/ndf/domains/records/spec.py` | 変更 | 確定仕様化で変わった語のファイルだけを書き戻し、途中で止まっても打ち直しとコミットまで続けられる記録を持つ | `glossary`・`glossary_store`・`spec_decide`・`adapters.git` | — | `_glossary`・`finalize`・`commit`（変更）、`SpecOutcome`・`_check_paths`・`lock`・`_read_record`・`_settle`・`drop_record`・`mark_committing`・`_find_done`・`parse_trailers`・`new_op`・`spec_key`・`contents`（新設） |
| `plugins/ndf/src/ndf/domains/records/cli.py` | 変更 | `init`・`split`・`lint` のサブコマンドを足し、止まった理由と当たった場所を `items` へ並べる | `glossary_migrate`・`glossary_lint` ほか | — | `_glossary_init`・`_glossary_split`・`_glossary_lint`（新設）、`_glossary_render`・`_spec`・`_run`・`_parser`（変更） |
| `plugins/ndf/src/ndf/domains/records/__init__.py` | 変更 | モジュールの一覧の行に 4 つのモジュールの名前（`glossary_store`・`glossary_migrate`・`glossary_lint`・`glossary_lint_decide`）を足す | — | — | — |
| `plugins/ndf/src/ndf/checks/words.py` | 変更 | 禁止語を、新しい本体から読み、当てはまるすべての語で代わりを示す。当て方は `glossary_lint_decide` から使う | `glossary_store`・`glossary_lint_decide` | `BannedWords` | `banned_words`・`_words_from`・`_standalone_from`（変更）。`pattern`・`_exempt_from` は `glossary_lint_decide` へ移す |
| `scripts/lib/diff_kinds.py` | 変更 | 用語集の本体をディレクトリ配下のパターンとして文書に数える | — | — | `_glossary_decl_files`（変更） |
| `plugins/ndf/src/ndf/domains/records/glossary_lint.py` | 新設 | 足した行と PR の本文を集め、語の検査を当てて結果を返す | `glossary`・`glossary_lint_decide`・`adapters.git`・`core.branch_strategy` | — | `lint` |
| `plugins/ndf/src/ndf/domains/records/glossary_pr_body.py` | 新設 | マージキューから違反の PR を外す処理（信頼できるワークフローからだけ呼ぶ）と、本文のジョブを必須に加えてよいかの判定を持つ | `glossary`・`glossary_lint_decide`・`adapters.github`・`adapters.github_queue` | — | `pr_body_guard`・`pr_body_ready` |
| `plugins/ndf/src/ndf/adapters/github_queue.py`・`plugins/ndf/src/ndf/ci_queue.py` | 変更 | キューの一時のブランチの名前の解析を `github_queue.group_ref` に移して共有する | — | `GroupRef` | `group_ref`（移動）・`queue_check`（変更） |
| `plugins/ndf/src/ndf/domains/records/glossary_lint_decide.py` | 新設 | 廃止した語・識別子・未登録の語の当て方と、代わりに書く語を持つ（I/O を持たない） | なし | `Matcher`・`CommentStyle` | `matcher`・`pattern`・`exempt_from`・`replacements`・`choices`・`code_forms`・`code_style`・`doc_hits`・`code_hits`・`body_hits` |
| `plugins/ndf/agents/supervisor.md`・`plugins/ndf/agents/worker.md`・`plugins/ndf/skills/design/SKILL.md`・`plugins/ndf/skills/requirements-design/SKILL.md`・`plugins/ndf/skills/plan-to-spec/SKILL.md`・`plugins/ndf/skills/pr/SKILL.md`・`plugins/ndf/skills/requirements-design/references/glossary-format.md` | 変更 | 書く前に用語集を読み、書いた後に `lint` を打つ手順を 1 か所に書き、ほかはそこを指す | — | — | — |
| `.github/workflows/glossary.yml`・`.github/workflows/glossary-pr-body.yml`・`.github/workflows/glossary-pr-body-trusted.yml` | 変更・新設・新設 | `glossary.yml` はすべての PR とマージキューで足した行に `lint` を打つ。`glossary-pr-body.yml` は PR を開いたとき・push したとき・題と本文を直したときと、マージキューの項目ごとに、本文だけに `lint` を打つ。`glossary-pr-body-trusted.yml` は取り込み先のコードだけで、違反の PR をキューから外す | — | — | — |
| `scripts/required-checks-allow.json` | 変更 | `glossary-pr-body` を `awaiting` に理由とともに登録する。ワークフローと同じ PR で足し、同じ PR で消す | — | — | — |
| `plugins/ndf/src/ndf/domains/crossreview/fixer.py` | 変更 | 修正担当の起動指示（`_fix_prompt`）に、書く前に読む手順を指す 1 行を足す | — | — | `_fix_prompt`（変更） |
| `plugins/ndf/contracts/domains/ndf-files.json`・`plugins/ndf/contracts/schemas/ndf-settings/glossary.schema.json`・`plugins/ndf/docs/contracts/ndf-settings.md`・`plugins/ndf/skills/requirements-design/references/glossary-format.md` | 変更 | 設定の項目を新しい形にそろえる（`format` は `json-files` だけ・`document`、`document_dir` を外す） | — | — | — |
| `plugins/ndf/contracts/schemas/io/records.args.schema.json`・`plugins/ndf/contracts/schemas/io/records.result.schema.json`・`plugins/ndf/docs/contracts/commands.md` | 変更 | `glossary init`・`glossary split`・`glossary lint` の引数、`spec finalize` の `--include`・`--accept-edited`・`--abandon`、結果の `items` の項目（`terms`・`file`・`detail`・`line`）を入出力の契約に足す（詳しくは「エントリポイントと契約」の「入出力のスキーマ」）。`commands.md` は `ndf check --write-spec` で作り直す | — | — | — |
| `plugins/ndf/skills/plan-to-spec/SKILL.md`・`plugins/ndf/skills/plan-to-spec/references/excerpt.md`・`plugins/ndf/skills/requirements-design/SKILL.md`・`plugins/ndf/skills/development-workflow/SKILL.md`・`plugins/ndf/skills/development-workflow/references/glossary.md`・`plugins/ndf/src/ndf/checks/README.md` | 変更 | 手順書の本体のパス・用語集を指す先・`init` を打つ手順を直す。`plan-to-spec` は廃止する `document` の代わりに本体の `README.md` を指し、`development-workflow/SKILL.md` の文書のファイルの判定は `source`・`document` でなく `source` の配下（`<source>/**`）を数える | — | — | — |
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
| `check_separate` | 同上 | 新設 | `check_separate(root: Path, source: str) -> None` | 本体のディレクトリと `.ndf/glossary-doc/` が実パスで重ならないことを確かめる。設定はクローンの間で共有するので、Windows で絶対パス・ドライブ指定・代替データストリームになる `source` は、どの OS でも拒む（`safe_path` は実行中の OS の規則だけで見る） |
| `read` | 同上 | 新設 | `read(root: Path, source: str) -> dict[str, Any]` | 本体を読み、`{contexts, terms}` の辞書（`glossary_decide` の入力と同じ形）で返す |
| `build_tree` | 同上 | 新設 | `build_tree(g: Mapping[str, Any]) -> dict[str, str]` | 旧い形の辞書から、本体のすべてのファイルを 本体からの相対パス → 本文 で組む |
| `format_term` | 同上 | 新設 | `format_term(term: Mapping[str, Any]) -> str` | 語ファイルの本文を固定の形（字下げ 2・項目 1 行・順序固定・末尾の改行）で組む |
| `write_terms` | 同上 | 新設 | `write_terms(root: Path, source: str, terms: Sequence[Mapping[str, Any]]) -> list[str]` | 語ファイルをまとめて書き、実際に書いたファイルの根からの相対パスを返す。各語は `context` の項目で書く先のコンテキストを示す（`context` 自体はファイルに書かない）。1 語だけを書く呼び元も、長さ 1 の並びで呼ぶ |
| `prepare_terms` | 同上 | 新設 | `prepare_terms(root: Path, source: str, terms: Sequence[Mapping[str, Any]]) -> list[tuple[Path, str]]` | `write_terms` の前半。既存の語と同じかの判定と書く先の決定だけを行い、（書く先の実際のパス、本文）の並びを返す。何も書かない。名前を変える前に書く先を記録したい呼び元（`spec`）が使う |
| `replace_files` | 同上 | 新設 | `replace_files(pairs: Sequence[tuple[Path, str]], private: bool = False, expected: Mapping[Path, str \| None] \| None = None) -> None` | 渡したファイルをすべて一時ファイルへ書いてから、まとめて名前を変える。`expected` を渡すと、名前を変える直前に書く先の本文が前提と同じかを確かめる。`write_terms`・`render`・`split` の記録と設定の書き込みが使う |
| `readme_text` | 同上 | 新設 | `readme_text() -> str` | 本体の `README.md` の固定の本文（1 行目がマーカー）を返す |
| `tree_digest` | 同上 | 新設 | `tree_digest(root: Path, source: str) -> str` | 新しい形の用語集を構成するファイル（`README.md`・`contexts/*.json`・`terms/<id>/*.json`）だけの内容を表す SHA-256 を返す（`split` の進行の記録が使う）。本体のディレクトリにあるほかのファイルは数えない。ファイルは、親のディレクトリから順にリンクをたどらずに開き、開いた実体から読む（`read_beneath`）。POSIX は `O_NOFOLLOW` と `dir_fd` で開く。Windows は、親から順に `FILE_FLAG_OPEN_REPARSE_POINT` で開いて名前を置き換える再解析ポイント（シンボリックリンク・ジャンクション）なら止まり、最後に開いたハンドルから読む。開いたハンドルは削除の共有を許さないので、読み終えるまで途中の名前を消したり変えたりできない。開いた後に最終パスを大文字小文字を区別せずに比べる方法は、大文字小文字を区別するディレクトリで別の実体を通すので使わない |
| `is_temp`・`sweep_temps` | `glossary_temps.py` | 新設 | `is_temp(name: str) -> bool`・`sweep_temps(listings: Iterable[tuple[Iterable[str], Path]]) -> None` | `is_temp` は、一時ファイルの名前（`.tmp-<pid>-<32 文字の乱数>.tmp`）の形かを判定する。`sweep_temps` は、呼び元が既に読んだ（名前の一覧、ディレクトリ）の並びを受け取り、強制終了で残った NDF の一時ファイルだけを消す。消すのは、書き手がもういない書き込みの記録に載っていて、入れるディレクトリの実体と一時ファイルの実体の両方が記録と一致するものだけである（下の「書き込みの記録」）。1 回の書き込みで 1 度だけ呼び、記録の一覧はディレクトリの数によらず 1 度だけ読む。ディレクトリの中身は読み直さない |
| `WriteLog` | `glossary_temps.py` | 新設 | `with WriteLog() as log: fd, tmp = log.create(dest, restricted)` | 1 回の書き込みが作る一時ファイルを記録しながら作る。`restricted` が真なら、作った時点から作成者だけが開ける。`replace_files` を使わずに一時ファイルを作る処理（`spec.lock` の作成）も、これで作る |
| `copy_access` | `glossary_access.py` | 新設 | `copy_access(src: Path, dst: Path) -> None` | 元のファイルの所有者・グループ・ACL を一時ファイルへ写す。環境（Linux・macOS・Windows）ごとに 1 つずつ持つ。写せなければ `OSError` |
| `make_private` | `glossary_access.py` | 新設 | `make_private(path: Path) -> None` | 作ったばかりの記録のファイルを、本文を書く前に作成者だけが読み書きできる状態にする（POSIX は引き継いだ ACL を外し、Windows は DACL を作成者だけにして継承を止める）。できなければ `OSError` |
| `_pid_state` | `glossary_temps.py` | 新設 | `_pid_state(pid: int) -> str` | pid のプロセスが `alive`・`dead`・`unknown` のどれかを返す。Windows でも対象へシグナルやイベントを送らない |

- `StoreError`
  - 事後条件: 例外は 2 種類の違反を表す
    - ファイルや語ごとの違反（読み込み・書き込み・`split` の止まる条件）: `items` は 1 件以上で、**どの項目も自分の `reason` を持つ**。項目の `reason` は、設計書の `split` の表の理由と、この設計で足す 6 つ（`no_store`・`invalid_file`・`legacy_format` と、確定仕様化の `spec_pending`・`spec_edited`・`spec_busy`。後の 3 つは「確定仕様化の書き戻し」の節）のどれかである。書き込みの `OSError` を受けたハンドラーが返す `os_error` は、`StoreError` の項目ではない（下の「エントリポイントと契約」）。項目のほかの欄は設計書の表のとおりで、`invalid_file` の項目は `{path, reason, detail}`、`no_store` と `legacy_format` は `{path, reason}` である。例外全体の `reason` は、すべての項目の `reason` が同じならその値、違う理由が混ざれば `mixed` にする。利用者と自動修正の側は、例外全体の `reason` でなく項目ごとの `reason` を見て対処を選ぶ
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
    - 一時ファイルの残りの片付け。すべてのコンテキストの（名前の一覧、ディレクトリ）をまとめて `sweep_temps` へ 1 回だけ渡す。コンテキストごとに呼ぶと、書き込みの記録の一覧を読む回数と、記録のロックを取る回数が、コンテキストの数だけ増えるためである
    - 書く先のパスの決定
  - 既存の語と同じかどうかの判定: 置き換えるかどうかは、パスの存在の確かめ（`Path.exists` など）では決めない。大文字と小文字を区別しない保存先では、別の表記で保存された語のファイルでも、パスの存在の確かめが成功するためである。代わりに、読んだ実際のファイル名を NFC にしてから比べる
    - NFC にした実際のファイル名が `term_filename(term)` と完全に一致するファイルがあれば、その語の更新として扱う。書く先は、`os.scandir` が返した **実際のパス**（NFD で保存された名前ならその名前）である。規定の NFC の名前を組み直して書くと、NFC と NFD を別の名前として扱う保存先（Linux など）では、NFD の名前の古いファイルが残り、同じ語が 2 つになるためである
    - 完全に一致するファイルが無ければ、新しい語の追加として扱う。書く先は `term_filename(term)` の名前である。NFC にした既存のファイル名から `name_to_term` で戻した語と比べ、比べるキーかパスのキーが同じ語があれば、`duplicate`・`name_collision` で止まる（ファイルを開かない）。同じ呼び出しで足すほかの語どうしも同じく比べる
  - 事後条件: 語の本文は NFC の `term` を持つ。返すパスは、実際に書いたファイルのパス（更新なら既存の実際の名前）である。呼び元（確定仕様化のコミットの対象など）は、このパスをそのまま使う
  - 書き込み: すべての語の判定を通ってから、`replace_files` で全部の語ファイルを書く。判定で 1 つでも止まれば、何も書かない。`write_terms` は `prepare_terms` と `replace_files` をこの順に呼ぶだけで、判定と書く先の決定は `prepare_terms` が持つ
- `replace_files`
  - 一時ファイルの名前: `.tmp-<pid>-<32 文字の乱数>.tmp` にし、書く先のファイル名を含めない。含めると、許している 255 バイトちょうどの語ファイル名から作る一時ファイルの名前が 255 バイトを超え、作れないためである。この名前は、pid が 7 桁でも 49 バイトに収まる。名前を作るのは `temp_name`、名前の形を判定するのは `is_temp` だけで、`read`・`doc_dir_items`・`sweep_temps` はどれも `is_temp` を呼ぶ
  - 一時ファイルの作り方: `os.open(名前, O_CREAT | O_EXCL | O_WRONLY, mode)` で作り、同じ名前が既にあれば、そのファイルに触らず別の乱数で作り直す。`tempfile.mkstemp` は権限を 0600 に固定し、下の「アクセス権」のとおりに作る時点の権限を選べないので使わない
  - 書き込みの記録: NDF が作った一時ファイルだと後から証明するために、`WriteLog` が記録を残す。名前の形や pid だけでは、利用者が置いた同じ形のファイルと見分けられないためである
    - 保存先: 利用者ごとの状態の保存先の `records/glossary-writes/own/`（表 `locations` の行 `glossary-writes` の下）。`own/` は、作る時から作成者だけが書けるディレクトリにする（Linux は `mode=0o700` で作る。macOS は、隣に乱数の名前で作って引き継いだ ACL を外してから `own/` へ名前を変え、ほかの書き込みが ACL を外す前の `own/` を使い始めないようにする。Windows は作成者だけの DACL を渡して `CreateDirectoryW` で作る）。記録とロックは、確かめた `own/` の実体の中に新しく作る。作り方は OS ごとに次のとおりで、どちらも確かめた実体の中に作れなければ記録を書かない（その書き込みが強制終了で残した一時ファイルは片付けない）。
      - POSIX: `own/` を `O_NOFOLLOW` で開き、所有者・モード・（macOS は）ACL を確かめた記述子を基準に（`dir_fd`）、`mode=0o600` で記録を新しく作る
      - Windows: `own/` を、再解析ポイントをたどらず、名前の変更と削除の共有を許さないハンドルで開く。再解析ポイントでないディレクトリで、所有者と DACL が作成者だけのものだと、そのハンドルで確かめる。ハンドルを持っている間は `own/` と親の名前を変えられないので、その中に、作成者だけの DACL を渡して `CreateFileW` で記録を新しく作る
    - 片付けも、確かめた `own/` の実体（POSIX は記述子、Windows は上のハンドル）を最後まで持ち続け、記録の一覧・ロック・記録の読み込み・記録の削除をすべてその中で行う。確かめた後に `own/` の名前を差し替えられても、別のディレクトリの記録を信頼しないためである。ロックは、パスで開くライブラリ filelock を使わず、同じ OS の排他（POSIX は `flock`、Windows は `msvcrt.locking`）を、確かめた実体の中で開いた記述子に掛ける。`places.prepare` の `chmod(0o700)` は Windows の DACL を絞らないので、記録を `glossary-writes` の直下には置かない。`replace_files` の 1 回の呼び出しが、記録 `<id>.jsonl` とロック `<id>.lock` を 1 組作り、一時ファイルが残らなければ終わるときに消す
    - 記録を消す根拠に使う条件: `sweep_temps` は、`own/` が作成者だけが書けるディレクトリだと確かめられたときだけ記録を使う。POSIX では、所有者が実行中の利用者で、グループとその他のビットが 0 で、macOS では ACL のエントリが無いこと、記録のファイルも所有者が実行中の利用者の通常ファイルで、ほかの名前から指されていないこと（リンク数 1）を確かめる。Windows では、`own/` の所有者が実行中の利用者（か Administrators）で、DACL が作成者だけのものであることを確かめる。確かめられなければ、何も消さない。ほかの利用者が書き換えた記録で、利用者のファイルを消さないためである
    - 記録の中身: 1 行目に pid と、その pid が同じプロセスを指す範囲（Linux は起動ごとの id と PID 名前空間、macOS・Windows はホスト名）と、そのプロセスが起動した時刻（`_process_start`。Linux は `/proc/<pid>/stat` の starttime、macOS は `sysctl` の `kp_proc.p_starttime`、Windows は `GetProcessTimes` の作成時刻）を書く。2 行目からは、一時ファイルを作る前に、入れるディレクトリのパスと実体（ボリュームと番号）と名前を、作った後に実体を見分ける値（ボリューム・番号・作成時刻・所有者）を書き足す。作成時刻は、番号が再利用された別の実体と見分けるための値で、Linux は `statx` の `stx_btime`、macOS は `st_birthtime`、Windows は作成時刻を使わない。同じ名前で作り直したファイルが、前のファイルの作成時刻を引き継ぐ（ファイルトンネリング）ためである。Windows では、番号の再利用と見分けられるファイルシステムでだけ番号を使う。NTFS の 64 ビットのファイル ID は上位 16 ビットに再利用の回数（シーケンス番号）を含み、ReFS は 128 ビットのファイル ID（`FILE_ID_INFO`）が一意である。FAT 系はディレクトリのエントリの位置をファイル ID にして再利用するので、見分ける値を持たない（記録は `id` を `null` にし、消さない）
    - 書き手が生きているかの見分け方: 書いている間は `<id>.lock` を持つ。ロックはプロセスが終わると OS が放すので、再起動やコンテナの作り直しの後でも、ロックを取れれば書き手はもういない。記録の範囲が今と同じなら、`_pid_state` が `dead` を返すか、その pid のプロセスの起動の時刻が記録と違う（pid を再利用した別のプロセス）ことも確かめる。macOS・Windows の起動の時刻は日時なので、再起動の後に同じ pid を使うプロセスとも見分けられる
    - 消す条件: 呼び元が読んだディレクトリの実体（ボリュームと番号）が記録したものと同じで、その中の一時ファイルが記録した実体と一致するものだけを消す。一致は、POSIX ではボリューム・番号・作成時刻が同じで、所有者が実行中の利用者であることで、Windows ではファイルシステム・ボリューム・ファイル ID が同じことで確かめる。旧い形の記録（作成時刻やファイルシステムを持たない）は、止まらずに読み、削除の根拠にしない。調べるときはファイルを開かないので、既存のファイルに合わせて読む権限の無いモードになった一時ファイルも確かめられる
      - POSIX の削除は名前に対して行うので、確かめた後に名前を差し替えられると、差し替えた先のファイルを消してしまう。そこで、ほかの利用者が名前を変えられないディレクトリでだけ消す。名前を変えられないとは、所有者が実行中の利用者か root で、グループとその他に書き込みのビットが無いか sticky ビットが立っていて、macOS では ACL のエントリが無いことである。共同作業者が書き込めるディレクトリでは消さない
      - Windows では、リンクをたどらずに、ほかのプロセスに名前の変更と削除を許さないハンドルで開いて確かめ、そのハンドルで消す
      - macOS で使うディレクトリは、作成者だけが書けるので、中の記録した実体を名前で消してから、空になったディレクトリを消す
      - 消さないもの: 記録に無いもの、別の実体に替わったもの、別の場所の同じ名前のもの。作れたと記録できなかったもの（作る前の行だけがあるもの）は、名前の衝突で既にあったものかもしれないので、空でも消さない。作成時刻を持たないファイルシステムのものは、番号の再利用と見分けられないので消さない
      - 記録を残す期間: 記録した実体が残っていれば、記録を残す。確かめられないもの（作れたと記録できなかったもの・調べられないもの・名前を変えられる場所にあるもの）が残っているときも、記録を 30 日は残し、その後に消す
    - 片付けられない場合: 状態の保存先が、コンテナの作り直しで一緒に消える環境では、記録も消えて作成元を証明できない。このとき一時ファイルは残すが、`read` は読み飛ばすので用語集の動作は変わらない
    - 記録が残り続けないための期限: 書いた先のディレクトリが見つからない記録（作業場所を消した場合など）は、30 日を過ぎたら次の書き込みが消す
  - アクセス権: 置き換えた後のファイルが、元のファイルと同じ人に同じ操作を許すようにする。書き込みの途中の一時ファイルも、元より広く読めないようにする。共同で使う作業場所で、これまで用語集を読めた利用者が読めなくなったり、読めなかった利用者が読めるようになったりしないためである。一時ファイルは、ディレクトリの既定の ACL（Linux の default ACL、Windows の継承できるアクセス制御エントリ）を作った時点で引き継ぐので、元のファイルに ACL が無い場合も、引き継いだ ACL を外さないと元より広く読める（[Linux の ACL](https://man7.org/linux/man-pages/man5/acl.5.html)、[Windows のファイルのアクセス権](https://learn.microsoft.com/en-us/windows/win32/fileio/file-security-and-access-rights)）。そこで、一時ファイルを次の順に扱う
    - 新しいファイルを書くとき: 一時ファイルを `mode=0o666` で作る。OS が umask かディレクトリの既定の ACL を当てるので、ふつうにファイルを作ったときと同じアクセス権になる。そのまま書いて名前を変える
    - 既存のファイルを置き換えるとき: 一時ファイルを、作成者だけが開ける状態で作る（下の「作成者だけが開ける一時ファイル」）。本文を書く **前に**、元のファイルのアクセス権を次のとおり写す。書く先がシンボリックリンクなら、たどらずに `OSError` で止まる
      - モードビット: 元の `st_mode & 0o7777` に `os.chmod` でそろえる。特権の無い書き込みは set-ID ビットを落とすので、本文を書いた後に確かめて 1 度だけ付け直し、戻らなければ止まる
      - 所有者とグループ: 元の `st_uid`・`st_gid` が一時ファイルと違えば、`os.chown` でそろえる。所有者が実行中の利用者と違うファイルは、特権が無ければ所有者を変えられないので、そろえられない
      - ACL（Linux）: 元のファイルの拡張属性 `system.posix_acl_access` を `os.getxattr` で読み、あれば `os.setxattr` で一時ファイルへ写す。元に無ければ、一時ファイルが引き継いだ `system.posix_acl_access` を `os.removexattr` で外してから、モードビットをそろえる。どちらの場合も、写した後の一時ファイルの ACL が元と同じバイト列（無ければ、どちらも無い）であることを読み直して確かめる
      - ACL（macOS）: 標準ライブラリに ACL の関数が無いので、`ctypes` で libc の `acl_get_file(ACL_TYPE_EXTENDED)` と `acl_set_file` を呼ぶ。元に ACL が無ければ、空の ACL（`acl_init(0)`）を一時ファイルに設定して、引き継いだエントリを外す
      - ACL（Windows）: `ctypes` で advapi32 の `GetNamedSecurityInfoW` と `SetNamedSecurityInfoW` を呼び、元のファイルの DACL と、継承を止めているか（`PROTECTED_DACL_SECURITY_INFORMATION`）を一時ファイルへ写す。所有者とグループも同じ関数で写す。継承を止めていない DACL は今の親から継承し直されるので、本文を書く前に読み戻し、元と違えば止まる
    - そろえられないとき: 上のどれかが失敗したら（関数を読み込めない環境を含む）、どの書く先の名前も変えずに、一時ファイルをすべて消して止まる。そろえる処理は、すべての一時ファイルを書く段階（下の「進め方」）で行うので、1 つでも失敗すれば、どの語ファイルも変わらない。例外は書き込みの失敗と同じく `OSError` で、呼び元のハンドラーが `os_error` の `items`（`detail` に、そろえられなかった属性）にする
    - ACL を写す関数（`copy_access(src: Path, dst: Path) -> None`）は環境ごとに 1 つずつ持ち、`replace_files` は実行中の環境のものを呼ぶ。単体テストは、この関数と `os.getxattr`・`os.setxattr`・`os.removexattr`・`os.chown` を差し替えて、受け渡しと失敗の分かれ道を同じプロセスの中で確かめる。実際の ACL での確かめ（Linux の `setfacl`、macOS の `chmod +a`、Windows の `icacls`）は、子のプロセスを起動するので単体テストに入れず、実装の PR の手動確認で各環境 1 回ずつ行い、PR 本文に書く
    - 引数 `private=True` を渡した呼び出し（`split` と `spec` の進行の記録）だけは、元のアクセス権を写さず、本文を書く **前に**、作成者だけが読み書きできる状態にする（`make_private`）。記録は作成者が再開に使うだけで、ほかの利用者に見せる必要が無く、`split.log` は旧い文書の本文も持つためである
      - POSIX: 作成者だけが開ける一時ファイルを作る。引き継いだ ACL が残っていれば、Linux では `system.posix_acl_access` を `os.removexattr` で外し、macOS では空の ACL を設定する
      - Windows: 作成者だけに読み書きを許し、継承を止める DACL を `CreateFileW` に渡し、作る時からその DACL を適用する。作った後、本文を書く前に、`SetNamedSecurityInfoW` で同じ DACL（`PROTECTED_DACL_SECURITY_INFORMATION` 付き）を設定し直し、アクセス権を扱えない保存先なら失敗させて止まる
      - どの環境でも、作成者だけにできなければ、本文を書かずにファイルを消して `OSError` で止まる
    - 作成者だけが開ける一時ファイル: 権限は、作った後に絞るのでなく、作る時に絞る。作った後に絞ると、その前にファイルを開いたほかの利用者が、後から書かれる本文を読めるためである。既存のファイルの置き換えと `private=True` の両方で使う
      - Linux: `mode=0o600` で作る。ディレクトリの既定の ACL を引き継いでも、グループのビットが 0 なので、ほかの利用者への許可は効かない
      - macOS: 引き継いだ ACL は `mode` で抑えられない。そこで、作成者だけのディレクトリを作って ACL を外し、その中で `mode=0o600` のファイルを作ってから、`os.link` で外にも名前を付け、ディレクトリを消す。`os.rename` は同じ名前のファイルを上書きするので使わない。ディレクトリの名前も `temp_name` で作り、ディレクトリと中のファイルの実体を書き込みの記録に載せるので、途中で強制終了しても `sweep_temps` が消す。ACL を外すまでの間に、ほかの利用者が中に同じ名前のファイルを置けば、作成は失敗する。このとき後始末で消すのは、このプロセスが作るのに成功したものだけで、置かれたファイルは消さない
      - Windows: `os.open` の `mode` は読み取り専用の属性にしか効かず、作ったファイルはディレクトリの DACL を引き継ぐ（[Microsoft のファイルのアクセス権](https://learn.microsoft.com/en-us/windows/win32/fileio/file-security-and-access-rights)）。そこで、作成者だけの DACL を渡して `CreateFileW` で作る
  - 進め方: まず渡したすべてのファイルの一時ファイルを、書く先と同じディレクトリに作り、上のアクセス権をそろえてから本文を書く。1 つでも失敗すれば、この呼び出しが作った一時ファイルをすべて消して、元の例外を投げ直す（書く先はどれも変わらない）。全部書けたら、`os.replace` で順に名前を変える
  - 名前の変更の途中の失敗: 一時ファイルを作れた後でも、`os.replace` は失敗しうる。たとえば Windows では、書く先のファイルを削除の共有を許さずに開いているプロセスがあると、置き換えが拒まれる（[Microsoft のファイル共有モードの仕様](https://learn.microsoft.com/en-us/windows/win32/api/fileapi/nf-fileapi-createfilew#parameters)）。このときは、残りの名前の変更をやめ、まだ名前を変えていない一時ファイルをすべて消してから、`ReplaceError`（`OSError` の子。属性 `replaced` に名前を変え終えた書く先のパス、`failed` に失敗した書く先のパス）を投げる。名前を変え終えたファイルは新しいまま残す（元へ戻すための置き換えも同じ理由で失敗しうるため、戻さない）。呼び元は、名前を変え終えたファイルを進行の記録で拾えるように、`replace_files` を呼ぶ前に書く先のパスを記録しておく（`spec` と `split` の各節）
  - 強制終了したとき: 名前の変更の途中で殺されたときも、一部のファイルだけが新しくなる。名前を変えていない一時ファイルは残るが、`read` が飛ばし、次の書き込みの `sweep_temps` が、書き込みの記録と照らし合わせて消す。利用者が一時ファイルを手で消す必要は無い
  - 書き換える直前の本文の確かめ（引数 `expected`）: 確定仕様化は、語ファイルを読んで計画を立ててから名前を変えるまでの間に、エディターなどが同じファイルを保存しうる。ロックは別の確定仕様化を防ぐだけで、ほかのプログラムの保存は防がない。そこで、呼び元は `expected`（書く先のパス → 計画が前提にした本文の SHA-256。新しいファイルは `None`）を渡せる。`replace_files` は、各ファイルの `os.replace` の直前に書く先を読み直し、`expected` と一致しなければ（`None` のときは書く先が既にあれば）、そのファイルとそれより後の名前の変更をやめる。まだ名前を変えていない一時ファイルを消し、`ReplaceError`（`failed` にそのパス、属性 `changed=True`）を投げる。読み直してから名前を変えるまでの間（ファイル 1 つを読む時間）の保存は防げない。OS にファイルの内容を条件にした置き換えの手段が無いためで、この間隔は計画から名前の変更までの全体より十分に短い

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

上の手順の中で、`contexts/` と `terms/<id>/` の下に `.json` 以外のファイルやディレクトリがあれば `invalid_file`、ただし `is_temp` に当たる一時ファイルは読まずに飛ばす（同時に走る書き込みの途中のファイルと、強制終了の残りのため。残りは次の書き込みの `sweep_temps` が消す）。シンボリックリンクか Windows のジャンクションがあれば `outside_repo` にする。ディレクトリとして読めない場所は `invalid_file` にして、残りの検査を続ける。エントリを 1 つ調べられなくても、ほかのエントリの検査は続ける。ディレクトリは `safe_path`（実パスを解く）で確かめ、ファイルは `os.scandir` の `is_symlink` で確かめる（約 1,330 ファイルのそれぞれで実パスを解くと、設計書の性能の見積り 15〜17 ms を超えうるため）。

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
| `replace_files` | `relay.signals.replace_text`（一時ファイルへ書いて名前を変える） | `grep -rn "def replace_text\|def write_file\|os.replace" src/ndf` | 使えない。一時ファイルの名前が `.<書く先の名前>.<pid>.tmp` で、255 バイトちょうどの語ファイル名では 255 バイトを超えて作れない。失敗しても一時ファイルを消さず、複数のファイルをまとめて書く形も無い。標準ライブラリの `os.open`（`O_EXCL`）と `os.replace` で新設する（`slot_pool.replace_text` も親ディレクトリを作らず使えない） |
| `safe_path` | `release.plugins.inside` | `grep -rn "is_relative_to\|def inside" src/ndf` | 使えない（シンボリックリンクそのものを拒まず、例外が `PluginsError` で、`records` の例外と合わない） |
| `term_filename` | `urllib.parse.quote` | `grep -rn "urllib.parse" src/ndf` | 使えない（日本語を含む全体を符号化し、置き換える文字を選べない）。`name_to_term` の戻しには `urllib.parse.unquote` を使う |
| `tree_digest` | `hashlib.sha256` | `grep -rn hashlib src/ndf` | 標準ライブラリを直接使う（`README.md`・`contexts/*.json`・`terms/<id>/*.json` の相対パスと内容を、パスの昇順に `パス\0内容\0` で連ねてハッシュにする）。対象を絞るのは、このリポジトリのように旧い本体（`docs/glossary/glossary.json`）と旧い表（`docs/glossary/<id>.md`）が移行先と同じディレクトリにあり、手順 5・6 でそれらを消すと、移行した語が変わらなくてもハッシュが変わるためである |
| `is_temp`・`sweep_temps` | 一時ファイルの残りを片付ける既存の処理と、プロセスが生きているかを確かめる既存の関数 | `grep -rn "\.tmp" src/ndf`・`grep -rn "def .*alive" src/ndf` | 片付ける処理は無い。名前の形は `replace_files` が作る形に合わせる。生きているかを確かめる既存の関数（`process_group.alive` など）は POSIX だけを扱うので、`_pid_state(pid) -> str`（`alive`・`dead`・`unknown`）を新設する。POSIX では `os.kill(pid, 0)` が `ProcessLookupError` なら `dead`、成功か `PermissionError` なら `alive`。Windows では `os.kill(pid, 0)` を使わない。Windows の `os.kill` は値 0 を `CTRL_C_EVENT` として送るので、成功してもプロセスの生存は分からず、対象へ Ctrl+C を送ってしまうためである（[コンソールのイベント](https://learn.microsoft.com/en-us/windows/console/generateconsolectrlevent)）。代わりに、`ctypes` で `OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION)` と `GetExitCodeProcess` を呼び、終了コードが `STILL_ACTIVE` なら `alive`、終わっていれば `dead`、`OpenProcess` が `ERROR_INVALID_PARAMETER`（その pid のプロセスが無い）で失敗すれば `dead` にする。それ以外の失敗は `unknown` にする。ロックには、依存に既にある `filelock` を使う |
| ほか（`is_legacy`・`check_context_id`・`term_key`・`path_key`・`check_separate`・`build_tree`・`format_term`・`readme_text`） | 同じ責務の関数 | `grep -rn "casefold\|unicodedata\|isreserved" src/ndf` | 無い（`casefold` は `mvv_gate`・`mvv_decide` で別の用途の文字列の比較に使うだけ、`unicodedata` は表示幅の計算だけ）。新設する |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `term_filename` | 日本語の語・`step / alive / worker / attention`・`%` を含む語が往復する（`name_to_term` で元に戻る） | 255 バイトちょうどと 256 バイト・`NUL`・`nul .txt`・`COM¹`・先頭と末尾の `.`・末尾の空白・U+200D を含む語 | 256 バイトで `name_too_long`・空文字 |
| `read` | 小さな本体（コンテキスト 2・語 3）が辞書になり、並びが昇順。`README.md` だけの本体が空の辞書になる | `index` のコンテキスト・語 0 件のコンテキスト・NFD の名前 | 上の表の 1〜6 の各行。`A.json` と `%41.json` が `invalid_file`。`ΐ` と `Ϊ́` が `name_collision`。`API` と `api` が `duplicate`。シンボリックリンクが `outside_repo`。複数の違反が `items` に全件並び、`outside_repo` と `duplicate` が混ざると各項目がそれぞれの `reason` を持ち、例外全体の `reason` が `mixed`。生きていない pid の一時ファイルを飛ばして読める |
| `write_terms` | 新しい語が足され、読み戻すと等しい。既存の語の意味だけを直せる（自分自身を重なりに数えない）。同じコンテキストの 3 語をまとめて書くと、`os.scandir` の呼び出しが 1 回（`os.scandir` を数える差し替えで確かめる） | 項目のすべてを持つ語・未知の項目を持つ語（落とさない）。`term_filename` が 255 バイトちょうどの名前を返す語を、新しく足すことも既存の語として書き直すこともでき、読み戻すと等しい。NFD の名前で保存された語ファイルを書き直すと、同じ NFD の名前のファイルが変わり、NFC の名前のファイルが増えず、返すパスが NFD の名前になる。`api.json` だけがある所へ `API` を書く（パスの存在の確かめでは当たるが、実際の名前が完全に一致しないので `duplicate` で止まり、`api.json` の中身が変わらない） | 重なる語・コンテキストが無い・外を指すパス。2 語目の一時ファイルへの書き込みを失敗させると、1 語目も書かれず、一時ファイルが残らず `read` が通る |
| `replace_files` | 既存のファイルを 0640 にしておいて置き換えると、置き換えた後も 0640。新しいファイルは umask に従う権限。`private=True` では 0600。既存のファイルのグループを、実行中の利用者が属する別のグループにしておくと、置き換えた後もそのグループ。`copy_access` の差し替えに、元の ACL のバイト列を渡すと、一時ファイルへ同じバイト列が渡り、本文の書き込みより前に呼ばれる | `os.getxattr` の差し替えが「元に ACL が無く、一時ファイルには引き継いだ ACL がある」を返すと、`os.removexattr` が一時ファイルに対して呼ばれる | 2 件目の `os.replace` を差し替えて失敗させると、1 件目は新しく、2 件目は元のまま、一時ファイルが 1 つも残らず、`ReplaceError` の `replaced` に 1 件目、`failed` に 2 件目が入る。2 件目の `os.chown` か `copy_access` を差し替えて失敗させると（関数を読み込めない環境を含む）、どちらの書く先も元のまま、一時ファイルが残らず、`OSError` が出る。`expected` を渡し、1 件目の名前を変えた後で 2 件目の書く先を別の本文に書き換える差し替えを入れると、2 件目はその本文のまま残り、一時ファイルが残らず、`ReplaceError`（`changed`）の `failed` に 2 件目が入る |
| `build_tree` | `format_term` と同じ本文になる。`README.md` を含む | 重複 0 件の 1,301 語相当 | 3 組の重複・重なり・規則違反の id がすべて `items` に出る |
| `safe_path`・`check_separate` | 内側のパスを返す。重ならないパスを通す | 本体が `.ndf/glossary-doc` の中と、その外側 | `..`・シンボリックリンク・絶対パス・重なり |
| `is_legacy` | `format` 無し・`json` が True、`json-files` が False | — | `yaml` で `StoreError` |
| `tree_digest` | 同じ内容で同じ値、1 バイト違うと違う値 | 空の本体。本体のディレクトリに旧い本体（`glossary.json`）と旧い表（`<id>.md`）があってもなくても同じ値。対象外の名前のリンクがあっても同じ値 | 対象のファイルかその親のディレクトリがリンクなら、列挙の後で替わった場合も `outside_repo` |
| `is_temp`・`sweep_temps` | 強制終了した書き込みの記録に載り、実体が一致する一時ファイルだけが消え、記録も消える | 別の起動・別のコンテナの記録でも、ロックを取れれば消える。同じ範囲の記録では、`_pid_state` が `alive`・`unknown` で、起動の時刻が記録と同じなら残り、違えば（pid の再利用）消える。別のディレクトリへ移った同じ番号のもの、作成時刻が違うもの・無いもの、ほかの利用者が名前を変えられるディレクトリ（sticky ビットの無い 0777）のもの、記録の置き場がほかの利用者にも書けるときは残る。読む権限の無い一時ファイルは消える。いくつのディレクトリを渡しても、記録の一覧は 1 度だけ読む。番号を書く前に止まった一時ファイルは、空でも中身があっても残り、記録は 30 日を過ぎてから消える。macOS のディレクトリは、空・中にファイルがある・外にも名前を付けた後のどの時点で止まっても消える。Windows の経路の差し替えで、`OpenProcess` が `ERROR_INVALID_PARAMETER` なら `dead`、`ERROR_ACCESS_DENIED` なら `unknown`、終了コードが `STILL_ACTIVE` なら `alive` になり、`os.kill` が呼ばれない | 一時ファイルの形でない名前、記録に無いファイル、同じ名前で実体が替わったファイル、ロックを持つ書き手のファイルは消さない |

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
| `doc_dir_items` | マーカーのあるファイルだけなら空。保存先が無くても空 | `.gitignore` と `split.json` のマーカーの形（設計書の「文書の保存先に置くもの」の表）。中身の空な一時ファイル（`temp_name` が作る名前）は数えない。`allow` の本文と完全に一致するマーカーの無いファイルは数えない | マーカーの無い md・マーカーの無い `.gitignore`・マーカーの無い JSON。`allow` のパスでも 1 バイト違えば数える |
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
  - `split.json`（`_record` が書く。`replace_files(private=True)` で書き直す）: `written_by`（`ndf records glossary split`）・`source`（旧い本体のパス）・`to`・`old_sha256`・`new_digest`（手順 4 の後）・`done`（終えた手順の番号の配列）・`kept_modified`（手順 5 で残した旧い文書のパス）・`planned`（手順 4 で初めて書く前に、その時の旧い本体から `build_tree` で求めた、移行先に置く予定のファイルの相対パスの並び。一度書いたら、記録を消すまで書き換えない）。書き直すのは手順の区切りだけで、1 回の実行で 10 回に満たない
  - `split.log`（`_log` が追記する）: JSON Lines。`split.log` が無ければ、作成時から作成者だけが開ける方法で新規作成してから、マーカーの行と記録を追記する。作り方は上の「作成者だけが開ける一時ファイル」と同じで、`WriteLog.create(dest, restricted=True)` で一時ファイルを作り、マーカーの行を書いて `os.fsync` してから、`os.link` で `split.log` の名前を付け、一時ファイルの名前を消す（`spec.lock` の作り方と同じ）。ふつうの権限で作ってから `make_private` で絞る方法は使わない。絞る前にファイルを開いた共同作業者が、後から追記される旧い文書の本文を読めるためである。再開して既にある `split.log` に追記するときも、開いた記録の実体が通常ファイルで、所有者とアクセス権が作成者だけに限られていることを確かめる。確かめられなければ、本文を追記せずに止まる。広い権限で残った記録に追記すると、共同作業者が移行前の文書の本文を読めるためである。1 行目はマーカー `{"written_by": "ndf records glossary split"}`。2 行目から、ファイルを 1 つ変える **前に** 1 行を追記し、`flush` と `os.fsync` をしてから変える。行は次の 2 種類である
    - `{"op": "written", "path", "sha256"}`: 手順 4 で移行先へ移すファイル。移す前に書くので、移した直後に止まっても、移したファイルが記録から漏れない
    - `{"op": "tidied", "path", "text"}`: 手順 5 で消すか案内文書に置き換える旧い文書と、変える前の本文。手順 5 の途中で表を消した直後に止まっても、そのパスが記録に残る。打ち直した実行は、表が無いので「済んだもの」として飛ばすが、記録には残っているので戻せる
  - `split.log` の最後の行が途中で切れていれば（追記の途中で止まった）、その行は読まない。行を書き終える前にファイルは変えていないので、読まなくても戻し漏れは無い
  - 打ち直した実行は、`split.log` を消さずに続けて追記する。前の実行が移したファイルや片付けた文書も、戻す対象に残すためである。追記を始める前に、ファイルの末尾が改行で終わっているかを確かめ、終わっていなければ、最後の改行の直後の位置まで `os.truncate` で切り詰め、`os.fsync` してから追記する。切れた行を残したまま追記すると、次の正しい行が切れた行の後ろにつながって 1 行になり、その行を JSON として読めないので、打ち直した後に移したファイルや片付けた文書を戻せなくなるためである。マーカーの 1 行目が切れていれば（改行が 1 つも無い）、まだファイルを 1 つも変えていないので、長さ 0 まで切り詰めてマーカーの行を書き直す
  - `kept_modified` は手順 5 を終えたときに `split.json` へ書く（残すファイルは何も変えないので、途中で止まっても手順 5 をやり直せば同じ値になる）。旧い本体を消した後は旧い本文と比べ直せないので、手順 7 だけを行う再開はこの値を返す
- 記録を使って戻す処理（`_rollback`）: 戻す前に、`split.log` の各行のパスが、その操作が触るはずのパスかを照らす。`written` のパスは、記録の `to` の下で、記録の `planned` のどれかでなければならない。今の旧い本体から `build_tree` で求め直さないのは、中断の後に利用者が旧い本体の語を消すか改名すると、前の実行が置いたファイルが今の予定から外れ、片付けられずに残って打ち直しが `exists` で止まるためである。`tidied` のパスは、記録の旧い `source` の設定から `legacy_layout` で求める旧い索引（`document`）か、旧い表の置き場（`document_dir`）の直下の `<id>.md` でなければならない。どちらも `safe_path` を通す。照らしに通らない行は、消しも書き戻しもせず、`items` に `{path, reason: "source_changed", detail: "not_in_operation"}` で並べる。ルートの中にあることとハッシュが合うことだけでは、壊れた記録が移行の対象の外のファイルを指していても見分けられないためである。照らしを通った行について、`split.log` の `tidied` の各文書を、記録した変える前の本文に書き戻す（今の中身が無いか、`split` が置いた案内文書と同じときだけ）。`written` の各ファイルを、今の中身の SHA-256 が記録と同じとき（`split` が作り、その後に変わっていないと確かめられるとき）だけ消す。戻せなかったパスを返す。最後に `split.json` と `split.log` を消す。`source_changed` で止まるときと、下の「記録を使う前の確かめ」で旧い本体が変わっていたときに使う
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
| `split` | 小さな旧い本体（`document` と表を持つ）が新しい形へ移り、設定が `json-files`。旧い本文と一致する旧い表が消え、索引が案内文書になる。`format` が無い設定も移る。もう一度打つと `already` | 手順 4 の途中・手順 5 の途中・手順 6 の後・手順 7 の後に止めた状態から打ち直して完了。旧い本体と移行先が同じディレクトリ（`docs/glossary/glossary.json` を `docs/glossary` へ移し、旧い表もそこにある）で、手順 6 で旧い本体を消した直後に止めた状態から打ち直すと、`missing_source` にならずに手順 7 で完了する。手で直した旧い表がある状態で手順 6 の後に止めて打ち直すと、完了した結果の `items` にその表が `kept_modified` で出る。旧い文書が `.ndf/glossary-doc/` の中にあり、生成したままの設定（`not_generated` で止まらずに移り、旧い文書が消える）。旧い文書が上限ちょうどの行数の設定で、移行の直後の `render --check` が通る | 重複・重なり・規則違反で何も書かない。手で直した旧い表が `kept_modified`。移行先の中身の違うファイルで `exists`。無視の対象の移行先で `ignored`。手順 2 の後に旧い本体を書き換えて `source_changed`（新しい本体のファイルが消え、手順 5 で消した旧い表と案内文書に置き換えた旧い索引が旧い本文に戻る）。手順 5 で表を 1 つ消した直後に止め、打ち直した実行の手順 6 の直前に旧い本体を書き換えると、`source_changed` で最初の実行が消した表も戻り、旧い索引から開ける。手順 4 の後に止め（移すファイルが無い打ち直しになる）、打ち直した実行の手順 6 の直前に旧い本体を書き換えると、`source_changed` で前の実行が移したファイルも消え、もう一度打ち直すと `exists` で止まらずに完了する。`split` が移した後に利用者が直した移行先のファイルは、`source_changed` で消えずに `items` に出る。手順 4 で一部のファイルを移した後に止め、旧い本体の語を 1 つ消し、別の 1 つを改名してから打ち直すと、前の実行が置いた未編集のファイル（消した語と改名前の語のファイルを含む）が `planned` で照らされて片付き、`exists` で止まらずに直した旧い本体で完了する。`split.log` に、移行先の外のファイル（`docs/other.md` など）を指す `written` の行と、旧い索引でも旧い表でもないファイルを指す `tidied` の行を書き足してから `source_changed` を起こすと、どちらのファイルも消えず書き換わらず、`items` に `not_in_operation` で出る。手順 4 の後に止め、旧い本体の語を 1 つ直してから打ち直すと、前の実行が移したファイルが消えてから新しい旧い本体で移り、`exists` で止まらずに完了する。`split.log` の最後の行を途中で切った状態から打ち直しても、切れた行を読まずに続く。切った状態から打ち直して手順 4 で 1 つ移した後、手順 6 の直前に旧い本体を書き換えると、`source_changed` で、打ち直した後に移したファイルも消える（切れた行が切り詰められ、後の行が 1 行として読める）。移す 1,330 ファイルに対して `split.json` の書き直しが手順の区切りの回数（10 回未満）で済み、`split.log` は 1 ファイルにつき 1 行の追記である（書き込みの回数を数える差し替えで確かめる）。記録の無い手順 6 の後で `missing_source`。マーカーの無い `split.json`・1 行目にマーカーの無い `split.log`・利用者のファイルで `not_generated`。旧い文書が `.ndf/glossary-doc/` の中にあり、そのうち 1 つを手で直した設定で、何も書かずに `not_generated` |
| `_missing_files` | 既に一致するファイルがあるとき、無いものだけを返す | すべてあるとき空 | 違う中身・作らないファイル |
| `guide_text` | `guide_text("docs/glossary.md", "docs/glossary")` のリンク先が `glossary/README.md`。語の数を含まない | 索引が根にある（`glossary.md` と `docs/glossary` で `docs/glossary/README.md`）・索引と本体が別の枝にある（`a/glossary.md` と `b/glossary` で `../b/glossary/README.md`）・空白と `#` を含む移行先（`docs/glossary.md` と `docs/Team Glossary` で `Team%20Glossary/README.md`、`docs/C#` で `C%23/README.md`）。どれも、案内文書を CommonMark で解釈したリンク先を、索引の親ディレクトリから解いて URL デコードすると `<source>/README.md` の実パスになる | — |

## 確定仕様化の書き戻し（`spec.py`）

確定仕様化は、実装の後に、設計書の内容を `docs/specifications/` の仕様書へ移す工程である（設計書の「今の姿」）。

満たす決定: 決定 6・9、受け入れ条件 3

この設計では、確定仕様化の途中で中断しても、同じコマンドを打ち直せば続きから終えられるようにする。用語集を設定しているプロジェクトでは、書き戻した語ファイルを確定仕様化の記録 `.ndf/glossary-doc/spec.json` に残す。記録は、確定仕様化のコミットが成功した時点で消す。記録が残るのは、途中で中断したときだけである。コミットの成功を呼び出し元へ伝える前に中断したときは、記録が無くても、作業場所と Git の今の状態から前の完了を確かめる（下の「完了を伝える前の中断」）。用語集を設定していないプロジェクトは記録を作らないが、消した設計の扱い（下の手順 6）は同じなので、同じ引数で打ち直せば続きから終えられる。

これまでの `plan-to-spec` の手順 7 は、`finalize` を `-m` なしで打ち、返ったパスを利用者が `git add` と `git commit` に渡していた。この設計では、`finalize` に `-m` と、索引のように一緒にコミットするファイル（`--include`）を渡し、1 回のコマンドでコミットまで行う。用語集を設定しているプロジェクトでは、`-m` を必須にする。次の 3 つの理由で、コミットを `finalize` の側に寄せる。

- コミットする対象を、返したパスと `--include` のパスに限れる。利用者が引数なしの `git commit` を打つと、別件でステージしていた変更まで入る（[Git の commit の説明](https://git-scm.com/docs/git-commit)）
- コミットが確定仕様・語ファイル・設計の削除をまとめて 1 つにするので、そのコミットを見つければ、操作が済んだと言える。利用者が別々にコミットできる形では、どのコミットで何が入ったかを確かめる手段が無い
- 記録を消す時機を、コミットの成功に結び付けられる。中断が無ければ、次の確定仕様化は記録を見つけないので、済んだかを確かめる Git の起動が要らない

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `SpecOutcome` | `spec.py` | 新設 | `@dataclass(frozen=True)`。`paths: list[str]`・`op: str \| None`・`commit: str \| None` | `finalize` の結果。`paths` はコミットに入れるパス、`op` は記録を作った操作の id（用語集の設定が無ければ `None`）、`commit` は前の実行で済んでいたときのコミット |
| `finalize` | 同上 | 変更 | `finalize(root: Path, specs: Sequence[str], removed: Sequence[str], overrides: Mapping[str, str], include: Sequence[str], accepted: Sequence[str], message: str \| None, op: str \| None) -> SpecOutcome` | 下の「呼び出しの手順」の 1〜10 を行う。`message` は `-m` の値で、`-m` が無ければ `None`。`finalize` は `message` が `None` でなく記録が無いときに限り、手順 6 で `_find_done` を呼ぶ。`op` は `_spec` が `new_op` で作った id で、記録が無いときにだけ記録の `op` に使う。`accepted` は `--accept-edited` のパス。前の実行が済んでいた記録（手順 4 の `done`）と、引数の違う記録のほかは、記録を消さない |
| `new_op` | 同上 | 新設 | `new_op() -> str` | 新しい操作の id（`secrets.token_hex(16)`。32 文字の 16 進）を返す。`lock` と、用語集の設定が無いプロジェクトで `-m` を渡したときの `_spec` が使う |
| `spec_key` | 同上 | 新設 | `spec_key(specs: Sequence[str], removed: Sequence[str], overrides: Mapping[str, str]) -> str` | 鍵の SHA-256 を返す（上の「トレーラーに残すもの」の `NDF-Spec-Key`） |
| `contents` | 同上 | 新設 | `contents(root: Path, paths: Sequence[str]) -> dict[str, str \| None]` | パス → 作業場所の本文の SHA-256（無ければ `None`）を返す。`mark_committing` の記録と、`commit` のトレーラーに使う |
| `_glossary` | 同上 | 変更 | `_glossary(root: Path, lay: gd.Layout, g: Mapping[str, Any], removed: set[str], texts: Mapping[str, str], overrides: Mapping[str, str], accepted: set[str], record: dict[str, Any]) -> list[str]` | 手順 7・8。語の `source` を付け替え、変わった語のファイルだけを書き戻して、コミットに入れる語ファイルのパスを返す。`lay`・`g` は `finalize` が読んだものを受け取り、読み直さない |
| `_find_done` | 同上 | 新設 | `_find_done(root: Path, key: str, op: str \| None, specs: Sequence[str], removed: Sequence[str], include: Sequence[str], terms_dir: str \| None, record: Mapping[str, Any] \| None) -> SpecOutcome \| None` | 前の確定仕様化のコミットをトレーラーで見つけ、同じ操作で、コミットする予定だった中身が今の `HEAD` に残っているかを確かめる（下の「完了を伝える前の中断」）。手順 3 では `op` と `record`（記録の `paths`・`contents`）を渡し、手順 6・11 では `op` と `record` に `None` を渡す。手順 3 の `done` の判定と、`-m` を渡した呼び出しで手順 6・11 が誤りで止まる直前にだけ使う |
| `parse_trailers` | 同上 | 新設 | `parse_trailers(message: str) -> dict[str, Any] \| None` | コミットのメッセージから 4 種類のトレーラー（`op`・`key`・`include`・`content`）を読む。件名を除くすべての行のうち、行の全体が各形（`NDF-Spec-Op: <32 文字の 16 進>`・`NDF-Spec-Key: <64 文字の 16 進>`・`NDF-Spec-Include: <JSON のオブジェクト>`・`NDF-Spec-Content: <64 文字の 16 進>`）に一致する行が、どれもちょうど 1 行なら辞書を返す。どれかが 0 行か 2 行以上なら `None` を返し、そのコミットは候補から外す（下の「トレーラーの書き方と読み方」） |
| `_check_paths` | 同上 | 新設 | `_check_paths(root: Path, paths: Sequence[str], kind: str) -> list[str]` | 引数と記録のパスを `_rel` でそろえた後、`safe_path` で途中のシンボリックリンクとリポジトリの外を拒み、`kind` が `file` なら、今あるパスが通常のファイルであることを確かめる |
| `lock` | 同上 | 新設 | `lock(root: Path) -> ContextManager[str]` | 同じ作業場所で確定仕様化が重ならないよう、ロックを取り、`new_op` で作った新しい操作の id を返す |
| `_read_record` | 同上 | 新設 | `_read_record(root: Path, lay: gd.Layout, g: Mapping[str, Any]) -> dict[str, Any] \| None` | 手順 2。記録を読み、形と中のパスを確かめる（下の「記録の確かめ」）。記録が無ければ `None` |
| `_settle` | 同上 | 新設 | `_settle(root: Path, record: Mapping[str, Any]) -> tuple[str, str \| None, list[tuple[str, str]]]` | 手順 3。記録の操作が、コミットまで済んだ（`done` と、そのコミット）か、効果が何も残っていない（`void`）か、続きがある（`open`）かを Git で確かめる。3 つ目は `git status` が返した、パスと状態の記号の組（手順 5 の `state` に使い回す） |
| `drop_record` | 同上 | 新設 | `drop_record(root: Path, op: str) -> None` | 記録の `op` が渡した id と同じときだけ記録を消す |
| `mark_committing` | 同上 | 新設 | `mark_committing(root: Path, op: str, paths: Sequence[str], sums: Mapping[str, str \| None]) -> None` | 手順 11 で、コミットを始める直前に、記録の `committing_at` に今の時刻を、`paths` に `commit` へ渡すパスの並びを、`contents` に `sums`（`contents` が返した値）を書く |
| `commit` | 同上 | 変更 | `commit(root: Path, paths: Sequence[str], message: str, op: str, key: str, include: Sequence[str], sums: Mapping[str, str \| None]) -> str` | 渡したパスだけをコミットする。`git add` と `git commit` に `--literal-pathspecs` を付け、パスをパターンとして展開させない。メッセージの末尾に、空行に続けて「トレーラーに残すもの」の 4 行を足す。`NDF-Spec-Include` と `NDF-Spec-Content` は `sums` から作る。用語集の設定が無いプロジェクトでも、`-m` を渡したときは `new_op` で作った id で同じ 4 行を付ける |
| `_spec` | `cli.py` | 変更 | `_spec(args, root)`（変えない） | 用語集の設定があり `-m` も `--abandon` も無ければ、何もせずに `invalid` で止まる。設定があればロックを取り、その中で `finalize` を呼ぶ。設定が無く `-m` があれば、ロックを取らずに `new_op` で id を作る。`finalize` には `-m` の値を `message` で渡す。結果に `commit` があればそれを成功として返す。無ければ `contents` で返すパスの本文の SHA-256 を 1 回求め、`mark_committing`（記録があるとき）と `commit` に渡す。コミットが成功したら、ロックを持ったまま、結果の `op` で `drop_record` を呼ぶ。コミットが失敗したら、`_find_done` で前の完了を確かめる。`--abandon` なら、ロックを取って手順 2 だけを行い、記録を消す |
| `_add_spec` | 同上 | 変更 | — | `spec finalize` に 3 つの引数を足す。`--include <パス>`（繰り返して複数）は、`finalize` が返すパスと一緒にコミットするファイル（確定仕様の索引など）で、用語集の処理には使わない。`--accept-edited <パス>`（繰り返して複数）は、`spec_edited` で示された語ファイルのうち、利用者が編集をコミットに含めてよいと確かめたもの。`--abandon` は、前の確定仕様化の記録だけを消して終わる（語ファイルと設計には触れない） |

記録を消す時機は、`finalize` ではなく `_spec` で決める。`finalize` はコミットしないので、`finalize` の中で記録を消すと、コミットが失敗したときに再開に使う記録が先に消えるためである。`drop_record` に渡す id は、`lock` が作った新しい id ではなく、`finalize` が返した `op` である。打ち直した実行は前の記録の `op` を引き継ぐので、新しい id を渡すと一致せず、記録が残ってしまうためである。これまでは、用語集の有無に関わらず `-m` を省けた（省くとコミットせず、パスだけを出す）。この設計の後に `-m` を省けるのは、用語集を設定していないプロジェクトだけになる。省いたときの振る舞いは、これまでと同じである。

### 記録の項目

| 項目 | 中身 |
| --- | --- |
| `written_by` | マーカー。`ndf records spec` |
| `op` | 記録を作った操作の id（`lock` が作る乱数）。打ち直した実行は、この id を引き継ぐ。コミットのトレーラーにも使う |
| `specs`・`removed` | 渡した確定仕様と消す設計のパス（`_rel` でそろえ、重複を除いて昇順） |
| `source_of` | `--source-of` で渡した 語 → ファイル の対応（ファイルは `_rel` でそろえる） |
| `include` | `--include` で渡したパス。打ち直しのたびに、今回の `--include` と合わせて増やす |
| `message` | 最後に渡した `-m` の値。`spec_pending` で、前の操作を終えるコマンドを組むのに使う |
| `terms` | この操作が書いた語の並び。各要素は `{path, context, term, from, known}` |
| `dropped` | `--accept-edited` で、利用者が消した・改名したことを受け入れた語の並び。各要素は `terms` から `known` を除いた `{path, context, term, from}`。計画には入れず、`HEAD` で追跡されていれば、その削除をコミットに入れる |
| `committing_at` | `commit` を始めた時刻（UTC の ISO 8601、秒まで）。コミットを始める前は `null`。`null` の記録では、コミットが済んだかを確かめない |
| `paths` | `commit` を始める直前に書く、`commit` へ渡したパスの並び（手順 10 が返したパスそのもの）。コミットを始める前は `null`。前の実行が済んでいたとき、1 回目と同じパスを返すのに使う。コミットの後の `HEAD` からは、削除した語ファイルが元から追跡されていたかを復元できないため、コミットの前に書く |
| `contents` | `paths` と同時に書く、パス → コミットを始める直前の作業場所の本文の SHA-256（無いファイルは `null`）。コミットを始める前は `null`。手順 3 で、コミットする予定だった中身が今の `HEAD` に残っているかを、パスごとに確かめるのに使う |

`terms` の要素の項目は次のとおりである。

- `path`: `prepare_terms` が返した実際のパス（根からの相対）
- `context`・`term`・`from`: その語のコンテキスト・語・書き戻す前の `pending_source`（消す設計のパス）。記録を、この操作の割り当てに結び付けるために持つ
- `known`: この操作が見た、書こうとした、または利用者が `--accept-edited` で受け入れた語ファイルの本文の SHA-256 の並び。最初の値は書き戻す前の本文で、書き戻すたびに、名前を変える前に、書こうとする本文の値を足す。どれも作業場所のファイルのバイト列から求める。今の本文が `known` のどれかと一致すれば、その語は、この操作か、利用者が確かめた編集のほかでは変わっていない。Git のオブジェクトと比べるときは、`git cat-file --filters` で作業場所の形へ変換した本文を使う（改行の変換などで、作業場所と Git のバイト列が一致しないため。[Git の属性と改行の変換](https://git-scm.com/docs/gitattributes)）

`spec_edited` を示したことは記録に書かない。示したことを書いても、結果の出力の前に中断すれば利用者は見ておらず、利用者が編集を見たかを表さないためである。編集を引き継ぐのは、利用者が `--accept-edited` でパスを指定した打ち直しだけである。

`specs`・`removed`・`source_of` の 3 つを、操作を見分ける鍵と呼ぶ。鍵は語の割り当てを決める入力で、`include` は含めない。鍵はパスと上書きの指定だけで、確定仕様の本文は含まない。本文は打ち直しの間に変わりうるので、前の実行が書き戻した語の出所も、打ち直すたびに今の本文で確かめ直す（下の「書き戻し」の 3）。

### 呼び出しの手順

`ndf records spec finalize` を打つと、次の順に進む。用語集の設定が無いプロジェクトでは、ロックと記録を使わず、手順 1・6・9・10・11 だけを行う（手順 11 の `mark_committing` と `drop_record` は呼ばない）。

| 順 | 処理 | 担う関数 | 止まる条件 |
| --- | --- | --- | --- |
| 0 | 用語集の設定があれば、`-m` があることを確かめ（`--abandon` のときは要らない）、ロックを取る | `_spec`・`lock` | `-m` が無ければ `invalid`。ロックが取れなければ `spec_busy` |
| 1 | 引数のパス（`--spec`・`--remove`・`--source-of` のファイル・`--include`）を `_check_paths` で確かめ、確定仕様を読む | `finalize`・`_check_paths` | `outside_repo`・`SpecError` |
| 2 | 本体を読む（`glossary.layout`・`glossary.load`）。続けて記録を読み、確かめる | `finalize`・`_read_record` | 本体の誤りは `StoreError`。記録の誤りは `invalid_file` |
| 3 | 記録があれば、`_settle` で状態を確かめる | `_settle` | — |
| 4 | `done` のとき、記録の鍵が今回と同じで、今回の `--include` のパスがすべて前回の実効的な `--include`（記録の `include`。コミットのトレーラーの `NDF-Spec-Include` のパスと同じ集まり）にあれば、前の実行のコミットと記録の `paths` を成功として返し、記録を消す。それ以外の `done` は記録を消し、記録が無いものとして手順 6 へ進む。`void` のとき、鍵が今回と同じなら、記録を残して `open` と同じく続ける（記録の `include` を引き継ぐ）。鍵が違えば、利用者が前の操作を取り消したものとして記録を消し、手順 6 へ進む | `finalize`・`drop_record` | — |
| 5 | `open` のとき、鍵を今回と比べる。違えば止まる | `finalize` | `spec_pending` |
| 6 | 消す設計を確かめる。作業場所に無い設計は、`HEAD` で追跡されているときだけ、前の実行が消したものとして許す。`HEAD` でも追跡されていなければ、記録が無く `message` が `None` でない（`-m` を渡した）呼び出しに限り、`_find_done(root, spec_key(...), None, specs, removed, include, terms_dir, None)` を呼び、前の確定仕様化が済んでいれば、それを成功として返す | `finalize`・`_find_done` | `SpecError`（`消す設計が無い`） |
| 7 | 記録の語を振り分け、書き戻しの計画を立てる（下の「書き戻し」の 1〜4） | `_glossary` | `spec_edited`・`SourceError`・`RenderError`。`--accept-edited` が記録の語ファイルでなければ `invalid` |
| 8 | 記録を書いてから、語ファイルを書き戻す（下の「書き戻し」の 5〜6） | `_glossary` | `not_generated`・`spec_edited`（書き換えの直前に本文が変わっていた）・`OSError` |
| 9 | 残っている設計を消す | `finalize` | `OSError` |
| 10 | コミットに入れるパスを返す。確定仕様、手順 8 の語ファイル、記録の `dropped` のうち `HEAD` で追跡されていて作業場所に無いもの（手順 7 の `restored` の確かめを通ったもの）、消す設計のすべて（前の実行が消したものも含む）、今回と記録の `--include` のパス | `finalize` | — |
| 11 | `contents` で返したパスの本文の SHA-256 を求め、`mark_committing` で記録に `committing_at`・`paths`・`contents` を書いてから、`commit` で返したパスをコミットする。成功したら `drop_record(root, op)` で記録を消し、成功を返す。ロックを外す。コミットが失敗したら（`-m` を渡した呼び出しだけがここへ来る）、`_find_done(root, spec_key(...), None, specs, removed, include, terms_dir, None)` を呼び、前の確定仕様化が済んでいれば（確定仕様が前のコミットから変わっておらず、コミットする変更が無かったなど）、記録を消して成功として返す | `_spec`・`_find_done` | `GitError` は `precondition`（記録は残る） |

手順 5 の鍵の照合と手順 6 の設計の確かめを、どちらも手順 8 の書き込みより前に置く。手順 5 を手順 6 より前に置くのは、前の実行が消した設計を `--remove` に残したまま `--source-of` だけを直して打ち直したときに、`消す設計が無い` でなく `spec_pending` を返し、前の操作を終えるための引数を示すためである。手順 6 を書き込みより前に置くのは、`--remove` のパスを書き誤ったときに、語ファイルも記録も書かずに止まるためである。

手順 6 で `HEAD` で追跡されている設計を許すのは、設計の削除の後やコミットの失敗の後に打ち直すためである。これまでの `finalize` は、`--remove` の設計が 1 つでも無いと止まった。そのため、2 つの設計のうち 1 つを消した後で止まると、同じコマンドを打ち直しても先へ進めなかった。追跡されていて作業場所に無い設計は、確定仕様化が消したか、利用者が消したかのどちらかで、どちらでも `--remove` に渡した以上は消すことが意図である。そのパスを返すパスに含め、削除をコミットに入れる。追跡の確かめは `git cat-file --batch-check` に `HEAD:<パス>` を渡して 1 回で行い、作業場所に無い設計があるときだけ起動する。追跡されていないパスは、書き誤りとして止まる（記録が無く `-m` を渡した呼び出しでは、その前に次の「完了を伝える前の中断」の `_find_done` を確かめる）。

### 完了を伝える前の中断（手順 3・6・11）

この設計では、コミットが成功した後、成功の結果を出力する前に中断しても、同じ引数で打ち直せば 1 回目と同じ成功が返るようにする。前の完了は、記録に残さず、作業場所と Git の今の状態から確かめる。

完了を記録に残す案は採らない。記録に残すと、同じ操作の打ち直しと、コミットの後に中身が変わった新しい操作を見分ける条件を、記録の側に持たなければならない。ブランチの切り替えや `git revert` で前の結果を無効にする条件や、別の確定仕様化を挟んだ後の扱いも、同じく記録の側に要る。記録は作業場所ごとに 1 つなので、別の確定仕様化を挟むと前の操作の記録が上書きされ、打ち直しで前の成功を返せなくなる。

そこで、前の操作を見分けるのに要る情報を、確定仕様化のコミットのメッセージに固定の形の行（トレーラー）として残す。コミットは履歴に残り、別の確定仕様化を挟んでも、記録が無くても読める。記録が無い打ち直しでも、今回の引数とトレーラーを突き合わせれば、前の操作と同じ操作かどうかと、前の操作の結果が今の `HEAD` に残っているかを確かめられる。

#### トレーラーに残すもの

`commit` は、利用者の `-m` のメッセージの後に、空行と次の 4 行を足す。値はどれも、コミットを始める直前（`git add` の前）の作業場所から求める。

| 行 | 値 | 何を確かめるのに使うか |
| --- | --- | --- |
| `NDF-Spec-Op: <op>` | 操作の id（128 ビットの乱数の 16 進、32 文字） | 記録が残っているとき（手順 3）に、記録の操作のコミットを探す |
| `NDF-Spec-Key: <64 文字の 16 進>` | 鍵（`specs`・`removed`・`source_of`）の SHA-256。各パスを `_rel` でそろえて重複を除いて昇順にし、`{"removed": [...], "source_of": {...}, "specs": [...]}` を `json.dumps(sort_keys=True, ensure_ascii=False, separators=(",", ":"))` で書いたバイト列から求める | 記録が無いとき（手順 6・11）に、今回の引数と同じ操作のコミットを探す。変更の無かった確定仕様も、`--source-of` の指定も、鍵に入る |
| `NDF-Spec-Include: <JSON>` | コミットに入れた `--include` のパス（記録から引き継いだものを含む）→ その本文の SHA-256 の対応。1 行の JSON のオブジェクトで書く | 記録から引き継いだ `--include` を、記録が無くても戻す。前の操作が索引に足した行が今も残っているかを確かめる |
| `NDF-Spec-Content: <64 文字の 16 進>` | コミットに入れたパスのうち `--include` を除くすべてについて、`<パス>\0<作業場所の本文の SHA-256。無ければ ->\n` をパスの昇順に連ねたバイト列の SHA-256 | 確定仕様・語ファイル・消す設計が、コミットする予定だった中身のまま今の `HEAD` にあるかを、記録が無くても確かめる |

トレーラーと記録の `contents` に書く本文の SHA-256 は、どれも、本文の改行を LF にそろえた（CRLF を LF に置き換えた）バイト列から求める。書く側は作業場所のファイルを読んでそろえる。比べる側は、作業場所のファイルを読むとき（`NDF-Spec-Content` と記録の `contents`）も、前のコミットの本文を読むとき（`NDF-Spec-Include`）も同じくそろえる。前のコミットの本文は `git cat-file blob <コミット>:<パス>` で Git に保存された形のまま読み、`--filters` を付けない。`--filters` は利用者の今の設定（`core.autocrlf=true` など）で作業場所の形へ変換するので、作業場所が LF のままの索引でも CRLF を返し、書いたときの値と合わなくなるためである。改行の変換のほかの変換（`filter` や `ident` の属性）を使うファイルは、値が合わずに成功を返さない側に倒れる

記録があるときは、`mark_committing` が記録に `paths` と一緒に `contents`（パス → 本文の SHA-256。無いファイルは `null`）を書く。トレーラーの `NDF-Spec-Content` はパス全体で 1 つの値なので、パスごとに外せない。記録の `contents` はパスごとの値なので、手順 3 で作業場所に無い語ファイルだけを外せる（下の「確かめる対象」）。

#### `_find_done` の確かめ方

`_find_done` は、次の 1〜4 をすべて満たすときだけ、前の確定仕様化が済んでいると判定する。

1. **前の操作のコミットを見つける**: `git log -1 -F --grep=<探す行> --no-renames --name-status -z --format=%H%x00%B%x00 HEAD` を 1 回打つ。探す行は、手順 3 では `NDF-Spec-Op: <記録の op>`、手順 6・11 では `NDF-Spec-Key: <今回の鍵>` である。パスで範囲を限らずメッセージで探すので、後のコミットが共通の索引（`docs/specifications/README.md` など）を変えていても、前の操作のコミットが見つかる。見つけたコミットのメッセージを `parse_trailers` で読み、4 つの行がちょうど 1 回ずつあり、`NDF-Spec-Key` が今回の鍵（手順 3 では記録の鍵）と一致することを確かめる
2. **同じ操作である**: 次をすべて満たす。その前に、トレーラーの `NDF-Spec-Include` のパスと、手順 3 では記録の `paths` と `contents` のキーを、`_check_paths(kind="file")` で確かめる（作業場所に無いパスは途中のディレクトリだけを確かめる）。1 つでも通らなければ、ハッシュを求めず、ファイルを読まず、結果にも採らずに、当たらなかったものとして元の誤りで止まる。履歴のコミットの本文や壊れた記録が、確定仕様化と関係の無いファイルを指していても、読んだり返したりしないためである
   - 今回の `--include` のパスが、すべてトレーラーの `NDF-Spec-Include` にある。今回 `--include` を省いた打ち直しも、前の操作と同じ操作として扱う
   - 消す設計がすべて、削除（`D`）として名前の一覧に載っている
   - 名前の一覧のファイルが、すべて下の「確かめる対象」の名前を照らす集まりの中にある
3. **今の作業場所が `HEAD` と同じである**: `git --literal-pathspecs status --porcelain -z --untracked-files=all -- <本文を確かめる集まり>` の出力が空である
4. **コミットする予定だった中身が今の `HEAD` に残っている**: 次をすべて満たす
   - `--include` を除く本文を確かめる集まりの本文が、コミットを始める直前の本文と同じである。手順 3 では記録の `contents` とパスごとに比べ、手順 6・11 では今の本文から `NDF-Spec-Content` と同じ形の値を求めて比べる。仕様書への追記だけを外して `--amend` したコミットや、語の出所の変更だけを後のコミットで取り消した状態は、ここで外れる
   - `--include` の各パスについて、見つけたコミットのその本文（`git cat-file blob <コミット>:<パス>` で読み、改行を LF にそろえたもの）の SHA-256 が `NDF-Spec-Include` の値と同じで、その本文の行が、今の本文（改行を LF にそろえたもの）の行に同じ順序ですべて含まれる。後のコミットが索引に行を足しただけなら満たし、前の操作が足した行を消すか書き換えたら満たさない。索引の変更だけを外して `--amend` したコミットも、SHA-256 が違うので外れる

1〜4 を満たせば、そのコミットを結果の `commit` にして成功を返す。満たさなければ、元の誤り（`消す設計が無い` かコミットの失敗）で止まる。どちらの場合も、`_find_done` は何も書かず、何も消さない。

#### 確かめる対象

手順 3・6・11 のそれぞれで、3 の `git status` と 4 の中身の比べに渡すパス（確かめる対象）と、返すパスを次のとおりにする。

確かめる対象は 2 つの集まりに分ける。**名前を照らす集まり**は、2 で、コミットの名前の一覧がその中に収まるかを見る集まりである。**本文を確かめる集まり**は、3 の `git status` と 4 の中身の比べに渡す集まりである。

| 呼び元 | 名前を照らす集まり（2） | 本文を確かめる集まり（3・4） | 返すパス |
| --- | --- | --- | --- |
| 手順 3（記録があり、`committing_at` がある） | 記録の `paths` のすべて（作業場所に無い語ファイルも含む） | 記録の `paths` から、作業場所に無い語ファイル（コミットの後に利用者が消した・改名した）を除いたもの。完了の後に利用者が最後の語とコンテキストを消しても、済んだ記録として片付けるためである | 記録の `paths` |
| 手順 6（記録が無く、`-m` を渡した） | 今回の `--spec`・`--remove`、トレーラーの `NDF-Spec-Include` のパス、見つけたコミットの名前の一覧のうち `<lay.source>/terms/` の下のファイル（用語集の設定が無ければ語ファイルは無い） | 名前を照らす集まりと同じ。前の操作のコミットが変えた語ファイルを含め、ほかの語ファイルは含めない。含めた語ファイルに未コミットの差分があれば、作業場所の中身が前の操作の結果と同じとは言えないので成功を返さず、元の誤りで止まる。利用者は、その編集をコミットするか退避してから打ち直す | 名前を照らす集まりと同じ |
| 手順 11（コミットが失敗した） | 手順 6 と同じ | 手順 6 と同じ | 手順 6 と同じ |

手順 6・11 で返すパスは、1 回目の手順 10 が返したパスと同じになる。変更の無かった確定仕様は鍵が一致するので今回の `--spec` にあり、記録から引き継いだ `--include` はトレーラーにあり、書き戻した語ファイルと削除した語ファイルはコミットで変わるので名前の一覧にあるためである。

#### 打ち直す前に起きたことごとの結果

| 打ち直す前に起きたこと | 結果 |
| --- | --- |
| 取り込み先をマージした・別の確定仕様化で別のファイルをコミットした・別の確定仕様化が共通の索引に行を足した | 1 はメッセージで探すので前のコミットが見つかる。索引は 4 の行の含み方で確かめるので、後から足した行があっても満たす。成功が返る |
| 前回と同じ引数で `--include` だけを省いた | 2 を満たし、トレーラーの `NDF-Spec-Include` のパスを返すパスに含める。成功が返り、返すパスは 1 回目と同じである |
| 確定仕様を A から B に替えた・`--source-of` を替えた・消す設計を前回の一部に絞った | 鍵が違うので、1 でコミットが見つからない。元の誤りで止まる |
| `--include` に前回に無いパスを足した | 2 を満たさない。元の誤りで止まる |
| 仕様書に書き足した・前回の書き戻しの語ファイルを直して未コミットのまま残した | 3 の `git status` に差分が出る。元の誤りで止まる |
| 前のコミットを `git reset` や `git revert` で取り消した・仕様書か語の出所の変更だけを外して `--amend` した・語の出所の変更だけを後のコミットで取り消した | 消す設計が作業場所に戻るか、4 の中身が合わない。元の誤りで止まる |
| 別のブランチへ切り替えた | 切り替え先で前回の設計が作業場所に戻っているか、前回の変更を 1〜4 で確かめられなければ、成功を返さない。切り替え先でも同じ変更を確かめられれば（たとえば同じコミットを指すブランチ）、成功を返す。判定に使うのは今の `HEAD` と作業場所だけで、ブランチの名前は使わない |

`_find_done` を呼ぶかどうかは、`-m` の有無と記録の有無で決める。`-m` の有無は、`_spec` が `finalize` の引数 `message` で明示的に渡す（`-m` が無ければ `None`）。`finalize` は、`message` が `None` でなく、記録が無いときに限り、手順 6 で `_find_done` を呼ぶ。`_spec` は、手順 11 のコミットが失敗したときに `_find_done` を呼ぶ（コミットは `-m` があるときだけ打つので、ここへ来るのは `-m` を渡した呼び出しだけである）。どちらも、ロックや操作の id の有無では判別しない。用語集の設定が無いプロジェクトはロックを使わないが、`-m` を渡せば同じく確かめる。`-m` を省いた呼び出しは、これまでどおりパスを返すだけの操作なので、`_find_done` を呼ばず、手順 6 の誤りで止まる。

Git の起動は、`git log -1` と `git status` の 2 回に、`--include` のパス 1 つにつき `git cat-file blob` が 1 回加わる。記録が無い呼び出しでは、誤りで止まる直前にだけ起動する。`git log -1 --grep` は一致したコミットに着いた所で止まるが、一致するコミットが無いときは履歴の全体を読む。この場合も、起動は誤りで止まる直前の 1 回だけである。本文で同じ行を引用しただけのコミットが前の操作のコミットより新しいと、そちらが先に見つかり、2〜4 を満たさないので元の誤りで止まる。

### トレーラーの書き方と読み方

`commit` は、利用者の `-m` のメッセージの後に、空行と上の「トレーラーに残すもの」の 4 行を足す。Git の `--trailer` や `git interpret-trailers` は使わず、NDF がこの 4 行を文字どおりに書く。

読む側（`_find_done`）は、Git の `%(trailers)` を使わず、`%B`（メッセージの全文）を `parse_trailers` で読む。Git のトレーラーの解釈は利用先の設定（`trailer.separators` など）で変わり、たとえば `trailer.separators` を `=` にすると `:` で区切った行の値が空になる（[Git のトレーラーの設定](https://git-scm.com/docs/git-interpret-trailers#_configuration_variables)）。NDF が書く形と読む形を同じ固定の行にそろえるので、利用先の設定で判定が変わらない。

`parse_trailers` は、最後の段落に限らず、件名を除くすべての行から探す。コミットのフックが後ろに段落を足しても、NDF が書いた行は見つかる。4 種類の行のどれかが 0 行か 2 行以上あるコミットは、どれが NDF の書いた行か決められないので、候補から外す。本文の中で同じ行を引用しただけのコミットも読めてしまうが、`_find_done` は、効果が `HEAD` にあることと、名前の一覧が確かめる対象の中にあることも確かめる。そのため、引用だけで成功と判定することは無い。

### ロック（手順 0）

同じ作業場所で 2 つの `finalize` が同時に走ると、両方が「記録が無い」と判断した後で同じ記録を上書きし、片方が書き戻した語を追えなくなる。そこで、`_spec` は手順 1 から手順 11 の記録の削除まで、ロックを持ち続ける。ロックのファイルを開く前に、次の順で保存先を用意する。

1. `.ndf/glossary-doc/` を `safe_path` で確かめる。無ければ作る
2. `doc_dir_items` で、マーカーの無いファイルが無いことを確かめる。あれば何も書かずに `not_generated` で止まる。利用者が `.ndf/glossary-doc/.gitignore` や `spec.lock` を手で置いていれば、ここで止まり、そのファイルを書き換えない
3. `.gitignore` が無ければ書く（`render` と同じ本文）。ロックのファイルと記録を作るより前に書くので、新しいクローンで初めて確定仕様化を打っても、ロックのファイルと記録はコミットにも `git status` にも出ない
4. ロックのファイル `.ndf/glossary-doc/spec.lock` を `safe_path` で確かめる。無ければ、マーカーを書き終えたファイルとして作る。`WriteLog` の `create` で一時ファイルを作り、マーカーの 1 行（`ndf records spec`）を書いて `os.fsync` してから、`os.link` で `spec.lock` の名前を付け、一時ファイルの名前を消す。`os.link` は、同じ名前が既にあれば失敗して上書きしないので、2 つのプロセスが同時に作っても、先に名前を付けた 1 つだけが残る（失敗した側は一時ファイルを消して、残ったファイルを使う）。固定の名前で見えるファイルは、いつもマーカーを持つ。名前を付ける前に中断した一時ファイルは、`doc_dir_items` が数えず、次の確定仕様化の `sweep_temps` が消す
5. `spec.lock` を開く直前に、シンボリックリンクでない通常のファイルで、1 行目がマーカーであることを確かめる（2 で確かめ済みだが、2 との間に置き換えられていないかを、もう一度見る）。マーカーが無ければ利用者のファイルとして `not_generated` で止まる
6. ロックのファイルを、作らず切り詰めずに開く（`os.open(O_RDWR)`。`O_CREAT` と `O_TRUNC` を付けない。POSIX では `O_NOFOLLOW` も付ける）。開いた後にロックを取る。ロックの対象のファイルを開いた後で書き換えたり差し替えたりしない

ロックの取り方は次のとおりである。

- POSIX では、`fcntl.flock(LOCK_EX | LOCK_NB)` でファイル全体をロックする
- Windows では、ファイルの先頭に移動してから、常に先頭の 1 バイトを `msvcrt.locking(LK_NBLCK, 1)` で待たずにロックする。`msvcrt.locking` は今の位置からロックするので、開いた経路やマーカーを読んだ後の位置からロックすると、2 つの実行が別の範囲をロックしてしまう（[Python の `msvcrt.locking` の説明](https://docs.python.org/3.12/library/msvcrt.html#msvcrt.locking)）。ファイルの終わりより先の範囲もロックできるので、空のファイルでも同じ範囲になる
- どちらも、プロセスが終われば OS が外すので、強制終了の後に残ったロックで止まることは無い
- 取れなければ、何も読まずに `StoreError`（`{path: ".ndf/glossary-doc/spec.lock", reason: "spec_busy"}`）で止まる。利用者は、走っている確定仕様化が終わってから打ち直す

ロックのファイルは消さずに使い回す。消すと、消した直後に別のプロセスが作り直したファイルとで、2 つのロックが並ぶためである。ファイルは 1 つだけで、増えない。マーカーは設計書の「文書の保存先に置くもの」の表に載せる。

### 記録の確かめ（手順 2）

記録から読んだパスは、Git に渡す前にも、利用者に返す `items` に並べる前にも、次のすべてを通す。どれかに反すれば、何も書かず、Git も起動せずに `StoreError`（`{path: ".ndf/glossary-doc/spec.json", reason: "invalid_file", detail}`）で止まる。壊れた記録のパスを `spec_pending` の `items` に出すと、利用者や worker がそれを取り消しの対象として扱い、確定仕様化と関係の無いファイルに `git restore` をかけるためである。

1. 記録のパスを `safe_path` で確かめ、通常のファイルで、JSON のオブジェクトで、`written_by` がマーカーと一致することを確かめる。各項目が上の表の型を持つことを確かめる
2. `specs`・`include`・`source_of` のファイルを `_check_paths(kind="file")` で確かめる
3. `removed` を `_check_paths(kind="file")` で確かめる。作業場所に無いパスは、`safe_path` で途中のディレクトリだけを確かめる
4. `paths` と `contents` のキーを確かめる。どちらも、`specs`・`removed`・`include`・`terms` のパス・`dropped` のパスのどれかに一致するパスだけを持つ（`contents` のキーは `paths` と同じ集まり）。ほかのパスがあれば、記録を作った操作が使ったパスではないので止まる
5. `terms` と `dropped` の各要素を確かめる。`context` がコンテキストの id の規則（`check_context_id`）に合い、`path` が `<lay.source>/terms/<context>/` の下で、名前を NFC にした値が `term_filename(term)` と完全に一致すること。`from` が記録の `removed` のどれかであること。`is_temp` に当たる名前でないこと。最後に `safe_path` で途中のディレクトリを確かめ、ファイルがあれば通常のファイルであることを確かめる。ここで確かめるのは記録自身のパスと構造だけで、そのコンテキストや語ファイルが今の本体にあることは求めない。完了の後に利用者が最後の語とコンテキストを消していても、手順 3 で済んだ記録として片付けるためである。今の本体にあるかは、記録を使って作業を続けるとき（手順 7）に確かめる

### 済んだ記録の片付け（手順 3・4）

記録が残っているのは、前の確定仕様化が途中で中断したときである。`_settle` は、記録を次の 3 つに分ける。表の上から順に確かめ、最初に当たった状態にする。中断が無い通常の確定仕様化では、記録が無いので `_settle` を呼ばず、Git も起動しない。Git の起動は、コミットを始める前の記録（`committing_at` が `null`）では `git status` の 1 回、コミットを始めた後の記録では、`git log -1` と `git status` の 2 回に、`--include` のパス 1 つにつき `git cat-file` の 1 回を足した数である。`git status` は、`done` と `void` の確かめで 1 回を使い回す。

| 状態 | 確かめ方 | 扱い |
| --- | --- | --- |
| `done`（コミットまで済んだ） | 記録の `committing_at` が `null` なら確かめず、`done` にしない（コミットを始めていないので、済んだコミットは無い）。`committing_at` があれば、`_find_done(root, 記録の鍵, 記録の op, 記録の specs, 記録の removed, 記録の include, terms_dir, 記録)` が当たること（上の「完了を伝える前の中断」） | 手順 4 のとおり。記録の `op` のトレーラーを持つコミットをメッセージで探し、記録の `paths` の外を変えていないことと、記録の `contents` の中身が今の `HEAD` に残っていることを確かめるので、`--amend` で書き足しだけを外したコミットや、取り消したコミットは当たらない。メッセージで探すので、リベース・`--amend`・取り込み先のマージの後でも、日時の逆転した履歴でも、後のコミットが共通の索引を変えていても見つかる。記録の語ファイルのうち作業場所に無いもの（コミットの後に利用者が語を消した・改名した）は、`git status` と中身の比べの対象から外す（上の「確かめる対象」）。作業場所にあって中身が `contents` と違う語ファイルは外さないので、`--amend` で語の書き戻しを外したコミットは当たらない |
| `void`（効果が残っていない） | 記録の `terms` と `dropped` のパスと `removed` が 1 つも無ければ、Git を起動せずに `void` とする。あれば、`git --literal-pathspecs status --porcelain -z --untracked-files=all -- <それらのパス>` の出力が空（記録の語ファイルにも設計にも、`HEAD` との差分が無く、追跡していないファイルも無い） | 手順 4 のとおり。鍵が同じなら記録を残して続け、違えば記録を消す。名前を変える前に止まったか、利用者が前の操作を取り消した。この出力は、インデックスと作業場所の両方を `HEAD` と比べ、Git の改行の変換を通した結果である。ステージだけに変更が残っていても空にならないので、ステージ済みの出所の変更を残したまま記録を消すことは無い。`--untracked-files=all` を付けるのは、利用者の設定 `status.showUntrackedFiles=no` で、書き戻した新しい語ファイル（`HEAD` に無い）が出力から消え、効果が残っているのに `void` と判定しないためである。パスが 1 つも無いときに Git を起動しないのは、パスを渡さない `git status` がリポジトリ全体を調べるためである |
| `open`（続きがある） | 上のどちらにも当たらない | 記録を残して手順 5 へ進む |

この設計 Pull Request のレビューの途中の版（以前の案）では、記録を最初に書いたときの `HEAD`（起点）を持ち、起点からの差分で済んだかを判定していた。今の製品にこの判定は無く、記録そのものがこの設計で新しく足すものである。この版ではトレーラーとコミットの中身で判定するので、起点を持たない。起点を取るための `git rev-parse` の起動が要らず、リベースで起点が祖先でなくなって記録が片付かなくなることも無い。別のブランチで作った記録は、鍵が違えば手順 5 の `spec_pending` で止まり、鍵が同じなら同じ操作として続ける。

手順 4 で、`done` の記録の鍵が今回と同じで、今回の `--include` がすべて記録の `include` にあるときは、同じ操作を打ち直したものとして扱う。この場合は、前回のコミットと、記録の `paths`（コミットの前に書いた、1 回目の手順 10 が返したパスそのもの）を成功の結果として返す。完了した操作の記録は削除する。確定仕様・語ファイル・設計には触れない。同じ操作を打ち直しても、1 回打ったときと同じ成功が返るようにするためである。今回の `--include` に記録の `include` に無いパスがあれば、前回とは違う操作なので、記録を消して新しい操作として進む。記録の `paths` ではなく `include` と比べるのは、記録を消した後に打ち直したときの `_find_done`（トレーラーの `NDF-Spec-Include` と比べる）と同じ判定にするためである。`paths` と比べると、確定仕様のパスを新しく `--include` に足した打ち直しが、記録の有無によって成功になったり新しい操作になったりする。

### 書き戻し（手順 5・7・8）

1. **鍵の照合（手順 5）**: 記録があり、鍵が今回と違えば、何も書かずに `StoreError`（`spec_pending`）で止まる。前の操作を終えるコマンドは、結果の `next.argv` に、前の操作の `--spec`・`--remove`・`--source-of`・`--include`・`-m` を、引数ごとに 1 要素ずつ並べて返す（`result.command` で組む。記録の `message` を `-m` の値に使う）。説明の文字列（`cause.detail`）にパスを並べないのは、空白を含むパスや複数の `--source-of` を、呼び出し元が元の引数どおりに分けられないためである。`items` には、手順 2 を通った記録の語ファイル（`terms` と `dropped`）と設計のパスのうち、`HEAD` との差分があるものを、今の状態とともに並べる（`{path, reason: "spec_pending", state}`）。差分の無いもの（まだ削除していない無変更の設計など）は、戻す必要が無いので並べない。`state` は、そのパスを `git restore` で `HEAD` へ戻したときに、前の操作の効果だけが消えるかで決める
   - `ours`（この操作の変更だけがあり、`HEAD` へ戻しても失うものが無い）: 語ファイルなら、次の 3 つをすべて満たす。今の本文が記録の `known` のどれかと一致する。そのパスが `HEAD` にある。`HEAD` の本文を作業場所の形にした値が `known` の最初の値（書き戻す前の本文）と一致する。設計なら、`_settle` の `git status` が削除だけを示す（記号が `D` と空白の組）
   - `edited`（ほかの変更があるか、あるかを確かめられない）: `ours` に当たらないもの。語ファイルの今の本文が `known` のどれとも一致しない・語ファイルが無い・`dropped` の語・`HEAD` に無い（追跡していない新しいファイルで、`git restore` が失敗する）・確定仕様化の前から未コミットの編集があった（`known` の最初の値が `HEAD` と違う）語ファイルと、削除のほかの変更がある設計
   - 確かめに使う Git の起動は、`_settle` の `git status` の結果を使い回すほかに、`ours` の候補の語ファイル（今の本文が `known` のどれかと一致し、`HEAD` にあるもの）1 つにつき `git cat-file --filters HEAD:<パス>` を 1 回打つだけである。この形は、オブジェクトの名前からパスを読み取り、作業場所の形へ変換した本文だけを出力する（[`git cat-file` の `--filters`](https://git-scm.com/docs/git-cat-file)）。`--batch` と `--filters` を組み合わせると、見出しの大きさが変換の前の大きさになり、変換で本文の長さが変わる利用先（`core.autocrlf=true` など）では、続く応答の境界を読み違えるので使わない。どれも `spec_pending` で止まるときだけで、通常の確定仕様化では起動しない

   利用者は次のどれかを選ぶ。
   - 前の操作を終える: `next.argv` をそのまま打つ
   - 前の操作を取り消して、引数を変えてやり直す: `state` が `ours` のパスだけを `git --literal-pathspecs restore --source=HEAD --staged --worktree -- <パス>` で戻す。`edited` のパスは、戻すと確定仕様化の前からあった編集や後からの編集がインデックスと作業場所の両方から消えて戻せないので、利用者が内容を見て、退避するか戻すかを決める。AI は `edited` のパスを、利用者の確認なしに戻さない。すべてのパスに `HEAD` との差分が無くなれば、記録は手順 3 の `void` に当たり、鍵の違う打ち直しで自動で消える。`--literal-pathspecs` を付けるのは、角括弧を含む語ファイルのパスが、同じパターンに一致する別の語の作業中の編集まで戻さないためである
   - ファイルを戻さずに前の操作をやめる: `--abandon` を付けて打つ。記録だけを消し、語ファイルと設計の変更は作業場所に残す。`items` の `edited` を退避できない場合や、前の操作の変更を残したまま別の確定仕様化へ進む場合に使う
2. **記録の語の振り分け（手順 7）**: 計画を立てる前に、記録の `terms` の各要素を、今の本文で次のとおりに分ける。`--accept-edited` のパスが記録の `terms` にも `dropped` にも無ければ、何も書かずに `invalid` で止まる。`dropped` にあるパスは、前の実行で既に受け入れて記録したものなので、同じ指定で打ち直しても止めずに読み飛ばす。ただし、`dropped` のパスに語ファイルが今あるとき（受け入れた後に利用者が元のパスへ戻した）は読み飛ばさない。今ある本文は利用者が確かめていないので、`spec_edited`（`detail` は `restored`）の対象に集める。利用者がその本文を確かめて `--accept-edited <パス>` を付けて打ち直したときだけ、要素を `dropped` から `terms` へ戻し（`known` に今の本文の値を入れる）、3 で計画に加える。もう一度消して打ち直せば、`dropped` のまま削除がコミットに入る
   - 語ファイルが無いか、そのコンテキストが今の本体に無い（中断中に利用者が語を消した・改名した）: `--accept-edited` に含まれていれば、記録の `dropped` へ移し、計画に入れない。含まれていなければ、`spec_edited`（`detail` は `missing`）の対象に集める
   - 今の本文が `known` のどれかと一致する: この操作と、利用者が受け入れた編集のほかでは変わっていない。3 で計画に加える
   - `known` のどれとも一致せず、`--accept-edited` に含まれる: 利用者が編集を確かめて、コミットに含めると伝えた語である。今の本文の値を 5 で `known` に足し、3 で計画に加える。編集を引き継いでも、出所は計画で決め直す
   - それ以外: `spec_edited`（`detail` は `edited`）の対象に集める
3. **計画（手順 7）**: `spec_edited` の対象があれば、計画を立てずに 4 へ進む。利用者が `pending_source` を戻した語が、どの確定仕様にも無いと、計画（`plan_glossary`）が `SourceError` で止まり、`spec_edited` の案内に届かないためである。対象が無ければ、2 で計画に加える語の `pending_source` を記録の `from` に戻したものとみなして、`plan_glossary(g, removed, texts, overrides)` で計画を立てる。`plan.sources` の語を `prepare_terms` に渡して、書く先と本文の並びを得る。続けて、書く先が既にある語ファイルを 1 回ずつ読み、そのバイト列を解釈した語が、計画に使った語（2 で読んだ記録の語は 2 の本文、新しく計画に入った語は手順 2 の `load` の値）と同じかを確かめる。同じなら、そのバイト列の SHA-256 を、その語ファイルの「計画が前提にした本文」とする。違えば、計画を立てる間に保存されたので、何も書かずに `spec_edited`（`detail` は `edited`）で止まる。新しく作る書く先は、前提の本文を `None` とする。書く本文は、今の語ファイルの本文の `source` を計画の出所に替え、`pending_source` を外したもので、利用者が受け入れた意味などのほかの項目はそのまま残る。前の実行が書いた語も、利用者が編集を受け入れた語も、今の確定仕様の本文と `--source-of` の指定で出所を確かめ直す。確定仕様の間で語の説明を移した後に打ち直すと、その語の出所も説明のある確定仕様へ書き直し、`--source-of` で指定した語は指定のファイルにする。どの確定仕様にも説明が無ければ `SourceError` で止まる。本文が今と同じ語は、書き直さない。上限の確かめは、`render_files(applied, lay, DOC_MARK)` で本文を作るだけで行う（文書は書かない）。`applied` は、読み込んだ用語集の辞書に今回の計画（出所の書き換え）を当てた後の辞書で、今の `spec.py` の `_glossary` が `sd.apply_plan(g, plan)` で作る同じ名前の値である
4. **編集された語での停止（手順 7）**: 2 で `spec_edited` の対象があれば、記録も語ファイルも設計も変えずに `StoreError`（`spec_edited`）で止まる。`items` には `{path, reason: "spec_edited", detail}` を並べる。`detail` は、前の実行の後に本文が変わった（`edited`）か、語ファイルが無い（`missing`）か、削除を受け入れた語ファイルが元のパスに戻っている（`restored`）かである。利用者の編集はそのまま残る。黙って外すと、コミットされた用語集でその語が消した設計を指したままになり、黙って含めると、利用者が見ていない編集がコミットに入るためである。利用者は次のどれかを選ぶ
   - 編集をコミットに含める: `git --literal-pathspecs diff HEAD -- <パス>` で、その語ファイルがコミットに入れる差分（前の操作の書き戻しと、その後の編集）を確かめてから、同じ引数に `--accept-edited <パス>` を足して打ち直す。出所は 3 で決め直すので、利用者が `source` や `pending_source` を直す必要は無い。AI は、利用者が差分を確かめる前に `--accept-edited` を付けない
   - 消した・改名した語（`missing`）: 元のパスへ戻して同じ引数で打ち直すか、変更を保ったまま `--accept-edited <元のパス>` を足して打ち直す。保つ場合、元のパスが `HEAD` にあれば、その削除がコミットに入る。改名した先のファイルは、`pending_source` が消す設計を指したままなら 3 の計画が拾う。指していなければ `--include` で渡す
   - 前の操作をやめる: `--abandon` を付けて打ち、記録だけを消す。語ファイルと設計の変更は作業場所に残る
5. **記録を書く（手順 8）**: 記録を `replace_files([...], private=True)` で書く。記録が無かったときは、`op` を `finalize` が受け取った id にし、`committing_at` を `null` にする。`include` には今回の `--include` を足し、`message` には今回の `-m` の値を書く。`dropped` には 2 で移した要素を足す。`terms` は、記録の要素と今回の書く先の要素を、パスごとに 1 つにまとめた並びである。同じパスの要素は、`known` を合わせ、`--accept-edited` で受け入れた今の本文の値と、今回書こうとする本文の値を足す。前の実行の要素を落とさずにまとめるので、2 回中断してから完了しても、1 回目に書いた語が返るパスから漏れない。書き込みの前の本文も、前の打ち直しで書こうとした本文も `known` に残るので、どの時点で中断しても、未編集の語を編集された語と取り違えない
6. **書き戻す（手順 8）**: `replace_files` で今回の書く先の名前を変え、記録の `terms` のすべてのパスを返す。`expected` には、今回のすべての書く先（記録から引き継いだ語も、新しく計画に入った語も）について、3 で決めた「計画が前提にした本文」の SHA-256（新しく作るファイルは `None`）を渡す。計画を立ててから名前を変えるまでに、エディターなどが語ファイルを保存していれば、`replace_files` がその語とそれより後の名前の変更をやめ、`ReplaceError`（`changed`）を投げる。`_glossary` はこれを `StoreError`（`spec_edited`、`detail` は `edited`）にして止まる。保存された編集は上書きされずに残る。名前を変え終えた語は記録にあるので、打ち直すと続きから進み、変わった語は 4 の案内で利用者が確かめる

- これまで: 本体の 1 ファイルを書き直し、`glossary.render` で文書を作り直して、本体のパスと文書のパスを返していた
- 返すパス: この操作が書いた語ファイル（前の実行の分を含む）だけで、実際の名前である（NFD の名前で保存された語ならその名前）。`source` が今回の確定仕様と同じというだけの語は返さない。以前からその仕様を指している語の作業中の編集を、コミットへ取り込まないためである。結果の `items[].path` にも、コミットの対象にも `.ndf/glossary-doc/` は入らない
- 事前条件: 設定が新しい形
- 副作用: 変えた語のファイルと記録の書き込み。移す語が無いときは語ファイルを書かず、記録から引き継いだパスだけを返す

### 費用

中断の無い確定仕様化で増えるのは、記録の書き込み 2 回（手順 8 と、手順 11 の `committing_at`・`paths`・`contents`）・削除 1 回・ロックのファイルを開く 1 回と、計画の後と名前を変える前に語ファイルを 1 つずつ読み直す回数（移す語の数の 2 倍）で、どれも小さなファイルである。トレーラーの値を求めるために、コミットするファイルを 1 回ずつ読む（Git は起動しない）。Git の起動は増えない。起点のコミットを持たないので、`HEAD` を読む起動も要らない。`git add` と `git commit` は、これまで利用者が打っていたものを `commit` が打つので、回数は変わらない。中断の後に記録が残っているときだけ、手順 3 で Git を起動する。コミットを始める前の記録では `git status` の 1 回だけで、履歴を読まない。コミットを始めた後の記録では、メッセージで探す `git log -1` を足した 2 回に、`--include` のパス 1 つにつき `git cat-file` の 1 回を足す。`spec_pending` で止まるときは、`ours` の候補の語ファイル 1 つにつき `git cat-file` が 1 回増える。作業場所に無い設計があるときだけ、手順 6 で 1 回起動する。記録が無く `-m` を渡した呼び出しで、誤りで止まる直前にだけ、`_find_done` が同じ数だけ起動する。

比べた代わりの案は次の 3 つである。

| 案 | 採らない理由 |
| --- | --- |
| 記録を持たない | 名前の変更の途中で止まると、`pending_source` が外れた語が打ち直しで返らず、確定仕様化のコミットから漏れる |
| これまでどおり `-m` なしで打ち、利用者がコミットする | 記録が次の確定仕様化まで残り、どのコミットで何が入ったかを確かめる手段が無い。引数なしの `git commit` が別件のステージを取り込む |
| 記録に起点のコミットを持ち、起点からの差分で済んだかを判定する | 起点を取るために、中断の無い確定仕様化にも `git rev-parse` の起動が 1 回増える。リベースや `--amend` で起点が祖先でなくなると、記録が片付かない。確定仕様を以前からある仕様に書き足す場合に、仕様の変更がコミットに入ったかを差分の名前だけでは確かめられない |

### Git へパスを渡すとき

返す語ファイルのパスは、角括弧を含みうる（ファイル名の規則は `[`・`]` を置き換えない）。Git はパスの引数をパターンとして解釈するので、`--` の後に置いても、`a[bc].json` は `ab.json` や `ac.json` にも一致する。そこで、この節の Git の呼び出しと、手順書が案内する Git のコマンドは、すべて `--literal-pathspecs` を付けて文字どおりに渡す。

- `commit`: `git --literal-pathspecs add -A -- <パス>` と `git --literal-pathspecs commit -q -m <件名> -- <パス>`
- `_settle`: `git --literal-pathspecs status --porcelain -z --untracked-files=all`
- 手順 6: `git cat-file --batch-check` には `HEAD:<パス>` をオブジェクト名として渡すので、パターンとして展開されない
- `_find_done`: `git --literal-pathspecs status` は `--` の後にパスを渡す。`git log -1 -F --grep=...` はパスを渡さない。`git cat-file blob <コミット>:<パス>` はパスをオブジェクトの名前の一部として渡す
- 手順 5 の `state`: `git cat-file --filters HEAD:<パス>` はパスをオブジェクトの名前の一部として渡すので、パターンとして展開されず、空白を含むパスもそのまま渡せる
- 取り消しの案内: `git --literal-pathspecs restore --source=HEAD --staged --worktree -- <パス>`

### 手順書に書くこと

確定仕様化の手順は、worker（NDF で、supervisor から 1 つの作業を任されて動くサブエージェント）が受け取る `plan-to-spec/references/excerpt.md` を正本にする。確定仕様化を任された worker は、`plan-to-spec/SKILL.md` を読まず、`contracts/worker/kinds.json` が指定するこの抜粋だけを手順として読む。`plan-to-spec/SKILL.md` の手順 7 は、コマンドと再開の方法を写さず、抜粋の「呼び出し」と「結果の読み方」を指す。2 か所に同じ本文を書くと、再開の条件を直したときに片方だけが古くなり、確定仕様化を worker に任せた場合だけ古い手順で動くためである。抜粋に書くのは次のとおりである。

- 仕様書と消す設計は、ファイルごとに `--spec` と `--remove` を繰り返して渡す（1 つのオプションの後に複数のパスを並べない）。仕様書 2 つと設計 2 つを渡す例を載せる

  ```bash
  ndf records spec finalize --spec docs/specifications/a.md --spec docs/specifications/b.md --remove issues/issue-1-design.md --remove issues/issue-1-plan.md --include docs/specifications/README.md -m "Docs: a と b を確定仕様にする"
  ```

- `--source-of <語>=<ファイル>` も、語ごとに繰り返す
- `--include` には、索引を足したときだけ索引を渡す。コミットに入るのは、返したパスと `--include` のパスだけで、ほかにステージしていた変更は入らない
- 途中で中断した（セッションが切れた・コミットが失敗した・成功の結果を受け取れなかった）ときは、同じ引数で打ち直すと、続きから終える。用語集の設定の有無によらない。前の実行が既にコミットしていれば、そのコミットが成功として返る
- `spec_pending` で止まったときは、結果の `next.argv` をそのまま打って前の操作を終えるか、`items` のうち `state` が `ours` のパスだけを `git --literal-pathspecs restore --source=HEAD --staged --worktree -- <パス>` で戻してから新しい引数で打ち直す。`state` が `edited` のパスは、利用者に内容を見せて確認を取るまで戻さない。ファイルを戻さずに前の操作をやめるときは `--abandon` を付けて打つ
- `spec_edited` で止まったときは、`items` の語ファイルごとに `git --literal-pathspecs diff HEAD -- <パス>` の差分を利用者に見せる。利用者がコミットに含めてよいと答えた語は、同じ引数に `--accept-edited <パス>` を足して打ち直す。出所は確定仕様化が決め直すので、`source` と `pending_source` は直さない。`detail` が `missing`（語ファイルが無い）なら、元のパスへ戻して打ち直すか、利用者が変更を保つと答えたときに `--accept-edited <元のパス>` を足す。改名した先のファイルが消す設計を指していなければ、`--include` で渡す。利用者の答えが無いまま `--accept-edited` を付けない
- `spec_busy` で止まったときは、同じ作業場所で走っている確定仕様化が終わってから打ち直す
- 記録とロックのファイルは自動で扱うので、手で消さない

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_spec` | `invalid` | 用語集の設定があるのに `-m` も `--abandon` も無い | 手順 0 | 何もしない | `invalid` | `-m` を付けて打ち直す |
| `lock` | `spec_busy` | 同じ作業場所で別の確定仕様化が走っている | 手順 0 | `StoreError` | `precondition` | 何も読まず書かない。走っているほうが終わってから打ち直す |
| `lock` | `not_generated`・`outside_repo` | 保存先にマーカーの無いファイルがある・ロックのファイルがシンボリックリンクか通常のファイルでない | 手順 0 | `StoreError` | `precondition`（`items` にそのパス） | 何も書かない。ファイルを動かしてから打ち直す |
| `_check_paths` | `outside_repo` | 引数のパスが、シンボリックリンクを通る・リポジトリの外を指す・通常のファイルでない | 手順 1 | `StoreError` | `precondition`（`items` にそのパス） | 何も書かず、何も消さない |
| `_read_record` | `invalid_file` | 記録が読めない・マーカーが無い・形が違う・パスが確かめを通らない・語が割り当てと合わない | 手順 2 | `StoreError` | `precondition`（`items` は記録のパスだけ。記録の中のパスは並べない） | 何も書かず、Git も起動しない。記録を調べて直すか消してから打ち直す |
| `finalize` | `spec_pending` | 鍵の違う前の操作が終わっていない | 手順 5 | `StoreError` | `precondition`（`items` に差分のある記録の語ファイルと設計と `state`、`next.argv` に前の操作を終えるコマンド） | 何も書かない。`next.argv` で前の操作を終えるか、`ours` だけを戻してから打ち直すか、`--abandon` で記録だけを消す |
| `finalize` | 消す設計が無い | `--remove` のパスが作業場所に無く、`HEAD` でも追跡されておらず、`HEAD` がこの引数の確定仕様化のコミットでもない | 手順 6 | `SpecError`（これまでと同じ） | `precondition` | 語ファイルも記録も書かない。パスを直して打ち直す |
| `_glossary` | `spec_edited` | 前の実行の後に編集・削除・改名された語がある。または、書き換えの直前に語ファイルが保存された | 手順 7・8 | 記録も語ファイルも変えずに `StoreError`（手順 8 では、名前を変え終えた語だけが新しい） | `precondition`（`items` にその語ファイルと `detail`） | 利用者が差分を確かめ、`--accept-edited` を足して打ち直すか、`--abandon` で記録だけを消す |
| `_glossary` | `invalid` | `--accept-edited` のパスが記録の語ファイルでない | 手順 7 | 何も書かない | `invalid` | パスを直して打ち直す |
| `_glossary` | `SourceError` | 確定仕様に語が無い・決められない | `plan_glossary`（これまでと同じ） | これまでと同じ（書く前に止まる） | `precondition`（これまでと同じ） | 何も書かない |
| `_glossary` | `RenderError` | 付け替えた後で上限を超える | 書く前の本文作り | これまでと同じ | `check_failed`（これまでと同じ） | 何も書かない |
| `_glossary` | `StoreError` | 本体の形の誤り・旧い形の設定・書き込む語の重なり | `load`・`prepare_terms` | `cli._spec` が `ValueError` より先に受けて `items` を並べる | `precondition` | 語ファイルは何も変わらない |
| `_glossary` | `OSError`（`ReplaceError` を含む） | 容量・権限・書く先を別のプロセスが開いている | 手順 8 | `cli._spec` の既存の `(ValueError, OSError)` の節が受ける | `precondition`（終了コード 3） | 一部の語だけが新しくなっても、記録に書く先があるので、打ち直すとそれらも返す |
| `finalize` | 設計の削除の失敗・強制終了 | 設計のファイルを消せない・プロセスが殺された | 手順 9 | 記録が残る | 削除の失敗は `precondition` | 打ち直すと、手順 6 が消した設計を許し、残りを消して、すべての語ファイルと設計を返す。打ち直しの途中で再び中断しても同じ |
| `_spec` | コミットの失敗 | フックの拒否・Git の誤り | 手順 11 | 記録を消さない | `precondition` | 原因を直して同じ引数で打ち直すと、同じパスでコミットする |
| `_spec` | コミットの後の停止 | コミットの後、`drop_record` の前にプロセスが殺された | 手順 11 | 記録が残る（`committing_at`・`paths`・`contents` を持つ） | — | 同じ引数で打ち直すと、手順 3 の `_find_done` が前の実行のコミットを見つけ、記録の `paths` とともに成功として返す。別の確定仕様化を打つと、記録が消えて進む。どちらも、その間のリベース・取り込み先のマージ・共通の索引への後からの追記の影響を受けない |
| `_spec` | 成功を伝える前の停止 | `drop_record` の後、結果を出力する前にプロセスが殺された | 手順 11 | 記録は無い | — | `-m` を付けた同じ引数で打ち直すと、手順 6 の `消す設計が無い` か手順 11 のコミットの失敗の直前に、`_find_done` が今回の鍵のトレーラーで前のコミットを見つけ、1 回目と同じパス（変更の無かった確定仕様と、記録から引き継いだ `--include` を含む）とともに成功として返す。間に取り込み先のマージ・別の確定仕様化・共通の索引への追記があっても同じ。`--include` を省いて打ち直しても同じ。前のコミットの後に仕様書を直した・取り消した・`--amend` で一部を外したなど、コミットする予定だった中身が今の `HEAD` に無ければ、成功を返さず元の誤りで止まる |

### 単体テストの観点

Git を使う確かめ（`_settle`・手順 6・`commit`）は、これまでの `test_spec.py` と同じく一時のリポジトリで行う。

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `_glossary` | `pending_source` を持つ語の `source` が移り、`pending_source` が消える。返るパスが語ファイルだけで、`.ndf/glossary-doc/` を含まない。前後で、移していない語のファイルが変わらない | 移す語が 0 件（何も書かず空）。同じ確定仕様を前から `source` に持つ別の語に作業中の編集があっても、返すパスとコミットに入らない。NFD の名前の語ファイルを移すと、返すパスが NFD の名前で、NFC の名前のファイルが増えない | 確定仕様に語が無い（何も書かない）・上限超過（何も書かない）。2 語を移す計画で 2 語目の一時ファイルの書き込みを失敗させると、どちらの語ファイルも変わらず、打ち直すと 2 語のファイルがどちらも返る。2 件目の `os.replace` を失敗させた後に打ち直すと、1 語目（記録から）と 2 語目（選び直し）の両方が返る。3 語を移す計画で、1 回目に 1 語目だけ、2 回目に 2 語目だけ名前を変えて止め、3 回目で完了すると、3 語のパスがすべて返り、コミットに 3 語がそろう |
| 出所の確かめ直し | 1 語を書き戻した後に止め、確定仕様 A から B へその語の説明を移してから打ち直すと、語の `source` が B になる | 確定仕様の本文が前と同じなら、前の実行が書いた語を書き直さない。出所 A を書いた後に止め、B を予定して記録を書いた直後にもう一度止めてから 3 回目を打つと、語は編集されたと判定されず、`source` が B になる | 書き戻した後に止め、利用者が語の意味を直し、確定仕様 A から B へ説明を移してから `--accept-edited` で打ち直すと、意味の編集が残り、`source` が B になる。`--source-of` で C を指定していれば C になる。どの確定仕様にも説明が無ければ `SourceError` で止まる |
| 鍵の照合 | 鍵が同じ打ち直しで、前の実行の語を引き継ぐ。`--include` を省いて打ち直しても、前の実行の `--include` のパスがコミットに入る。記録を書いた直後（語ファイルの名前を変える前）に止め、`--include` を省いて打ち直しても、記録の `--include` のパスがコミットに入る（`void` でも鍵が同じなら記録を残す） | 前の実行が消した設計を `--remove` に残したまま、`--source-of` だけを変えて打ち直すと、`消す設計が無い` でなく `spec_pending` で止まり、`next.argv` が前の鍵・`include`・`-m` を引数ごとに持つ（空白を含むパスと 2 つの `--source-of` でも、要素が元の引数と同じ）。`items` の `state` が、未編集の語ファイルで `ours`、利用者が直した語ファイルで `edited`、確定仕様化の前から未コミットの編集があった語ファイルと `HEAD` に無い語ファイルで `edited`、消しただけの設計で `ours` になる。まだ消していない無変更の設計は `items` に出ない。`ours` のパスを `git --literal-pathspecs restore` で戻し、`edited` の語の編集を退避してから新しい引数で打ち直すと、記録が消えて完了する | `--abandon` で打つと、語ファイルと設計を変えずに記録だけが消える |
| `_read_record` | 割り当てから導いた語ファイルだけの記録を通す | コミットの後に語を改名した記録でも、`invalid_file` で止まらず、手順 3 へ進む。コミットの後、記録を消す前に止め、その語の最後の語とコンテキストを消してから別の確定仕様化を打つと、`invalid_file` で止まらず、記録が `done` として消える | 記録の `terms` に、語ファイルでないパス（`README.md`・`issues/x.md`・`../x`・シンボリックリンク・ディレクトリ・一時ファイルの名前）、`from` が `removed` に無い語、`term` から導いた名前とパスが違う語があると、そのファイルを開かず、Git も起動せずに `invalid_file` で止まり、`items` に記録の中のパスが出ない（読む関数と Git の起動を、呼ばれたら失敗する差し替えにして確かめる） |
| 編集された語 | — | 前の実行の後に語の意味を直してから打ち直すと、`spec_edited`（`edited`）で止まり、設計が消えず、編集が残り、記録が変わらない。同じ引数のまま打ち直すと、再び `spec_edited` で止まる。`--accept-edited <そのパス>` を足して打ち直すと、編集を含めて返り、`pending_source` が外れ、設計が消える。`pending_source` が残ったままの語でも、`source` を直さずに `--accept-edited` だけで進む。`spec_edited` の結果を出力する前に止めた状態から、`--accept-edited` なしで打ち直すと、編集がコミットに入らずに再び止まる。中断中に語ファイルを消すか改名して打ち直すと `spec_edited`（`missing`）で止まる。`--accept-edited <元のパス>` を足すと、元のパスの削除と、消す設計を指したままの改名先の語がコミットに入る | 前の実行の後に `pending_source` をどの確定仕様にも無い設計に戻して意味も直した語は、`SourceError` でなく `spec_edited` で止まる。`--accept-edited` で受け入れた後に意味をもう一度直してから打ち直すと、再び `spec_edited` で止まる。`--accept-edited` に記録に無いパスを渡すと、何も書かずに `invalid` で止まる。消した語を `--accept-edited` で受け入れて記録を書いた後に止め、その語ファイルを元のパスへ戻して同じ引数で打ち直すと、`spec_edited`（`restored`）で止まり、戻した本文はコミットに入らない。`--accept-edited <そのパス>` を足して打ち直すと、戻した本文を計画に入れて進む。消した語を `--accept-edited` で受け入れて記録を書いた直後に止め、同じ引数で打ち直すと、`invalid` で止まらずに続く。初回の確定仕様化で、計画を立てた後、名前を変える前に、新しく計画に入った語ファイルを別の本文に書き換える差し替えを入れると、その語は書き換えた本文のまま残って `spec_edited` で止まる。名前を変える前の読み直しで、2 語目の語ファイルを別の本文に書き換える差し替えを入れると、1 語目だけが新しくなり、2 語目は書き換えた本文のまま残って `spec_edited` で止まる |
| `finalize` | 2 つの設計を消す操作で、1 つ目を消した直後に止め、同じ引数で打ち直すと、止まらずに 2 つ目を消し、2 つの設計と語ファイルをすべて返す | その打ち直しで記録の書き直しの直後にもう一度止め、3 回目を打っても完了する。用語集の設定が無いプロジェクトでも、1 つ目を消した直後に止めて同じ引数で打ち直すと、2 つの設計の削除がコミットに入る。用語集の設定が無いプロジェクトで、記録もロックも作らない。記録を消した後、結果を出力する前に止めた状態で、`-m` を付けた同じ引数で打ち直すと、`_find_done` が前のコミットを見つけ、1 回目と同じコミットとパス（差分の無い `--spec` と `--include`、削除した語ファイルを含む）が返る。用語集の設定の有無によらない。その間に取り込み先をマージして `HEAD` を進めても、別の確定仕様化で別のファイルをコミットしても、別の確定仕様化が同じ索引（`--include`）に行を足すコミットを後に積んでも、コミットの日時が親より古い履歴があっても同じ。記録から `--include` を引き継いで完了した操作を、`--include` を省いた同じ引数で打ち直しても、引き継いだ索引を含む 1 回目と同じパスが返る。前のコミットと同じコミットを指す別のブランチへ切り替えてから打ち直しても、同じ成功が返る。`--remove` を渡さない操作では、コミットの失敗の後に同じく返る。メッセージの後ろにフックが段落を足したコミットでも見つかる。利用先の設定 `trailer.separators` を `=` にしたリポジトリでも見つかる。`-m` を省いて打ち直すと、`_find_done` を呼ばずに `消す設計が無い` で止まる | 初回に変更の無かった確定仕様 A を B に替える（消す設計は同じで B も変更なし）・`--source-of` を替える・`--remove` を前回の一部に絞る・仕様書に書き足す・`--include` に前回に無いパスを足す・前の操作が索引に足した行を後のコミットで消す・前のコミットを `git revert` で取り消す・仕様書か索引の変更だけを外して `--amend` し作業場所もそろえる・語の出所の変更だけを後のコミットで取り消す・前のコミットに無い別のブランチへ切り替えてから打ち直すと、前のコミットを成功として返さない。前のコミットが書き戻した語ファイルに未コミットの編集があると、成功を返さない。前のコミットが変えていない語ファイルに未コミットの編集があっても、成功が返る。4 種類のトレーラーのどれかが 2 行あるコミットは候補から外れる。`--remove` に追跡されていない無いパスを書き誤ると、語ファイルも記録も書かずに `消す設計が無い` で止まる。途中のディレクトリがリポジトリの外へのシンボリックリンクである設計のパスを `--remove` に渡すと、何も消さずに `outside_repo` で止まる
| `_settle` | コミットの後、記録を消す前に止めた状態で、同じ引数で打ち直すと、前の実行のコミットと、記録の `paths`（コミットの前の `HEAD` で追跡されていた削除した語ファイルを含む）が成功として返り、確定仕様・語ファイル・設計を変えず、記録が消える。別の確定仕様化を打つと、記録が消えて進む | コミットの後に記録を消す前に止め、そのブランチをリベースしてから打ち直しても `done` になる。改行を変換する属性（`* text=auto`）を持つリポジトリでも `done` になる。名前を変える前に止めた記録は、鍵の違う確定仕様化では `void` として消え、同じ鍵の打ち直しでは残って計画から語を選び直す | 語ファイルをステージした後で作業場所だけを戻した記録は `void` にならない。既にある仕様書に書き足した操作で、コミットの後に止め、トレーラーを残したまま `--amend` で書き足しだけを外したコミットは `done` にならない。`committing_at` のある記録の確かめで、Git の起動は `git log -1` と `git status` の 2 回と、`--include` のパスごとの `git cat-file` の 1 回だけである。別の確定仕様化が同じ索引に行を足したコミットを後に積んでも `done` になる。作業場所の索引が LF のまま `core.autocrlf=true` を設定したリポジトリでも、`--include` の索引を添えた操作が `done` になる（`.gitattributes` の `* text=auto` があるときと無いときの両方）。コミットの後に記録の語ファイルを 1 つ消してから打ち直すと、名前を照らす集まりはその語を含むので 2 を満たし、本文を確かめる集まりからは外れるので `done` になる。トレーラーの `NDF-Spec-Include` か記録の `paths` に、リポジトリの外やシンボリックリンクを通るパスがあると、そのファイルを読まず（読む関数を呼ばれたら失敗する差し替えで確かめる）、`done` にならない。記録の `paths` に、`specs`・`removed`・`include`・`terms`・`dropped` のどれでもないパスがあると、`invalid_file` で止まる。後のコミットで語の出所の変更だけを取り消すと `done` にならない。利用先の設定 `trailer.separators` を `=` にしたリポジトリでも、確定仕様化のコミットが `done` になる。今回の `--include` に記録の `include` に無いパスがあると、前のコミットを返さず、記録が消えて新しい操作として進む。確定仕様のパスを `--include` に足した打ち直しは、記録を消す前でも消した後でも、同じく新しい操作として進む。`status.showUntrackedFiles=no` の作業場所で、`HEAD` に無い新しい語ファイルを書き戻した直後に止めた記録は `void` にならない。記録が無い確定仕様化では Git を起動しない。`committing_at` が `null` の記録では `git log` を起動しない（起動を数える差し替えで確かめる）。`parse_trailers` は、4 種類の行がそれぞれ 1 行ずつのときだけ辞書を返し、どれかが欠けるか 2 行あると `None` を返す。`spec_key` は、パスの並びと重複が違うだけの引数で同じ値を返し、`--source-of` の指定が違えば違う値を返す。`spec_pending` で、空白を含むパスの語ファイルの `state` が、`git cat-file` のエラーで止まらずに求まる。`core.autocrlf=true` のリポジトリで、2 つの語ファイルの `state` が、どちらも `HEAD` の本文を読み違えずに求まる。本文で `NDF-Spec-Op: <op>` の行を引用しただけのコミットと、トレーラーを残したまま `--amend` で語ファイルの変更を外したコミットは `done` にならない。語ファイルと設計の記録が 1 つも無い記録では、パスを渡さない `git status` を起動しない |
| `lock`・`drop_record` | ロックを持つ間に、同じプロセスの中で別にファイルを開いて `lock` を呼ぶと `spec_busy`。最初のロックのファイルを閉じると、次の `lock` が取れる。新しいクローンで初めて打つと、`.gitignore` がロックのファイルより先にでき、`git status` にロックのファイルが出ない | Windows の経路の差し替えで、`msvcrt.locking` を呼ぶ前の位置が、マーカーを読んだ後でも作った直後でも先頭になる | 保存先に利用者の `spec.lock`（マーカー無し）か、リポジトリの外を指すシンボリックリンクの `spec.lock` があると、そのファイルを開かず書き換えずに止まる。ロックのファイルの一時ファイルを作った後、`os.link` の前に止めた状態から打ち直すと、`not_generated` で止まらずにロックを取り、残った一時ファイルが消える。`os.link` が「既にある」で失敗する差し替えでは、自分の一時ファイルを消して、既にあるファイルでロックを取る。記録の `op` が渡した id と違うと、`drop_record` は記録を消さない。打ち直しでコミットが成功すると、`lock` の新しい id でなく記録の `op` で `drop_record` が呼ばれ、記録が消える。その直後に結果の出力を止めた状態から、`-m` を付けた同じ引数で打ち直すと、`_find_done` が同じコミットとパスを返す |
| `_spec` | コミットが成功すると、記録が消える。`--include` の索引がコミットに入る。コミットのメッセージの末尾に `NDF-Spec-Op` のトレーラーが付く | 別件でステージしたファイルが、コミットに入らない | 用語集の設定があり `-m` が無いと、何もせずに `invalid` で止まる。コミットを失敗させると記録が残り、`committing_at` が書かれ、打ち直すと同じパスでコミットする |
| `commit` | 渡したパスだけがコミットに入る | 語の名前に角括弧を含む語ファイル（`a[bc].json`）と、同じパターンに一致する別の作業中の語ファイル（`ab.json`）があるとき、`ab.json` がステージにもコミットにも入らない | — |

`lock` の確かめに子のプロセスは要らない。`fcntl.flock` のロックは開いたファイルごとに持つので、同じプロセスでも別に開いたファイルどうしは競合する（`msvcrt.locking` も開いたファイルごと）。

## 禁止語の検査（`checks/words.py`）

満たす決定: 決定 9・10、受け入れ条件 3

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `banned_words` | `words.py` | 変更 | `banned_words(repo_root: Path, config_name: str) -> BannedWords` | 設定ファイルを読む前に、そのパスを `glossary_store.safe_path` で確かめる。続けて設定を読み、`glossary_store.read` で本体を読む。設定ファイルがリポジトリの外を指すとき・旧い形の設定・読み込みの失敗は `CheckError` にする |
| `_replacements` | `words.py`（Task 9 で `glossary_lint_decide.py` の `replacements` へ移す） | 新設 | `_replacements(glossary: Mapping[str, Any], key: str) -> dict[str, list[str]]` | 廃止した語（項目 `key` の語）→ それを持つ語の `term` の一覧を、コンテキストの id の昇順・語の昇順で返す（同じ `term` は 1 回） |
| `_choices` | 同上（Task 9 で `choices` へ移す） | 新設 | `_choices(terms: Sequence[str]) -> str` | 代わりに書く語を言葉にする。1 つなら `「A」`、2 つなら `「A」か「B」`、3 つ以上なら `「A」、「B」か「C」` |
| `_words_from` | `words.py` | 変更 | `_words_from(config: dict[str, Any], glossary: dict[str, Any]) -> dict[str, str]` | 廃止した語の理由を `廃止した語。{_choices}と書く` にする。設定の禁止語（`check.banned.words`）が上書きする優先順位は変えない |
| `_standalone_from` | 同上 | 変更 | `_standalone_from(glossary: dict[str, Any]) -> dict[str, str]` | 単独の廃止した語の理由を `廃止した語（単独の出現）。{_choices}と書く` にする |

- `banned_words`
  - これまで: 設定の `source` を 1 つの JSON として読み、`terms` の先に出た語を代わりに書く語として示していた
  - 事後条件: `_exempt_from` は辞書の `terms` だけを見るので変えない。当たる場所と語は、本体の中身が同じなら変わらない
- `_replacements`: `glossary` は `read` が返した並びの辞書である（`_replacements` は並べ直さない）
- 置き場の段取り: この節の関数は、Task 5（読む側の切り替え）ではすべて `words.py` に置く。`glossary_lint_decide.py` は Task 9 で新しく作るので、Task 5 の時点では参照しない。Task 9 で、`pattern`・`_part`・`_exempt_from`・`_exempted`・`_exempt_hit`・`_replacements`・`_choices` を `glossary_lint_decide.py` へ移し、外から使うもの（`pattern`・`exempt_from`・`exempt_hit`・`replacements`・`choices`）は名前の先頭の `_` を外す（`_part`・`_exempted` は内部のまま）。`words.py` はそこから使い、振る舞いは変えない。禁止語の検査と `lint` が、同じ語を同じ規則で当てるためである（設計書の決定 12）

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `banned_words` | 設定ファイルがリポジトリの外を指す・設定が旧い形・本体が読めない | 設定ファイルのシンボリックリンク・`split` 前の設定・本体の誤り | 設定ファイルを読む前の `safe_path`・`glossary_store.is_legacy`・`read` | `StoreError` を `CheckError("用語集を読めない: …")` に包んで投げる（`checks/run.py` が受ける） | `ndf check` が失敗の項目を出す | 設定か本体を直して打ち直す |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `_words_from`・`_standalone_from` | 1 つの廃止した語を 2 つの語が持つとき `「A」か「B」`、3 つで `「A」、「B」か「C」`。決定 10 の 10 語（`宣言`・`照合`・`行き先`・`控え`・`控える`・`区間`・`台帳`・`枠`・`段`・`印`）の理由が新しい文になる | 同じ語が複数のコンテキストに出る（1 回だけ）・設定の禁止語でもある `配布` の理由が「禁止語」のまま | — |
| `banned_words` | 新しい形の本体から前と同じ場所の語が当たる。設定が無ければ空 | 当てない語（`_exempt_from`）の結果が前と同じ | 旧い形の設定で `CheckError`。設定ファイルがリポジトリの外を指すシンボリックリンクなら `CheckError`。`banned_words` が設定を読む関数（今の `words._read`）を、呼ばれたら失敗する差し替えに替え、差し替えが 1 回も呼ばれないことで、開く前に拒んだことを確かめる |

## 語の検査（`glossary_lint.py`・`glossary_lint_decide.py`）

満たす決定: 決定 12、受け入れ条件 7

この設計では、これまで書いた AI の自己点検に任せていた 3 つの規則（`deprecated`・`unregistered`・`deprecated_code`）を、`ndf records glossary lint` が機械で確かめる。規則の定義（当たる条件と除き方）は `glossary-format.md` の「用語チェックの規則」にあり、ここでは写さず、どの関数が受け持つかを決める。ただし、コードとして検査するファイルの見分け方とコメントの書き方は、下の定数 `COMMENT_STYLES`・`SHEBANG_STYLES` だけが持つ。「用語チェックの規則」の `deprecated_code` の行とコメントの除き方の行は、拡張子を並べずにこの 2 つを指す形に Task 9 で書き直す（下の「指す入口」）。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `Matcher` | `glossary_lint_decide.py` | 新設 | `@dataclass(frozen=True)`。`words: re.Pattern[str] \| None`・`reasons: dict[str, str]`・`exempt: Mapping[str, frozenset[str]]`・`live: frozenset[str]`・`codes: re.Pattern[str] \| None`・`code_reasons: dict[str, str]`・`live_forms: frozenset[str]`・`sections: tuple[str, ...]` | 1 回の `lint` で使う当て方をまとめる |
| `matcher` | 同上 | 新設 | `matcher(glossary: Mapping[str, Any], config: Mapping[str, Any]) -> Matcher` | 用語集の辞書と設定から `Matcher` を作る。`reasons` は `deprecated` と `deprecated_standalone` の語 → 代わりに書く語（`replacements` と `choices`）。`live` は生きた語の比べるキー。`live_forms` と `code_reasons` は `code` と `deprecated_code` の書き方（`code_forms`）から作る |
| `pattern`・`exempt_from`・`exempt_hit`・`replacements`・`choices` | 同上 | 移動 | 上の「禁止語の検査」の表と「置き場の段取り」のとおり。Task 5 が `words.py` に置いたものを、この単位で移す | 禁止語の検査と共有する |
| `code_forms` | 同上 | 新設 | `code_forms(code: str) -> frozenset[str]` | 識別子の基本形から、`glossary-format.md` の書き方の表の 4 つの形（基本形・PascalCase・大文字・kebab-case）を返す |
| `doc_hits` | 同上 | 新設 | `doc_hits(m: Matcher, path: str, text: str, added: Set[int] \| None, term_doc: bool) -> list[dict[str, Any]]` | Markdown の全文を行ごとに読み、コードブロックの内外を追いながら、`added` の行（`None` なら全行）にだけ `deprecated`・`deprecated_standalone` を当てる。`term_doc` なら、`sections` の見出しの下の表の 1 列目に `unregistered` も当てる。インラインコードの中は当てない |
| `code_hits` | 同上 | 新設 | `code_hits(m: Matcher, path: str, text: str, added: Set[int] \| None, style: CommentStyle) -> list[dict[str, Any]]` | コードの全文を読み、`style` のコメントを除いた `added` の行に `deprecated_code` を当てる。複数行のコメントを追うため全文を読む。ブロックコメントは `style.block` の開始と終了の記号で追う。`style.block_at_line_start` が真なら、記号が行頭にあり、その位置が文字列の外であるときだけ開始と終了に数える（Ruby の `=begin`・`=end`）。文字列の内外は `style.strings` で追う。`style.nested` が真なら開始と終了の深さを数え、深さが 0 に戻るまでをコメントとする。偽なら最初の終了の記号で閉じる |
| `CommentStyle` | 同上 | 新設 | `@dataclass(frozen=True)`。`line: str`（行コメントの記号）・`block: tuple[str, str] \| None`（ブロックコメントの開始と終了の記号。無ければ `None`）・`block_at_line_start: bool`（記号が行頭にあるときだけブロックコメントになるか）・`nested: bool`（ブロックコメントの入れ子を許すか）・`strings: str`（複数行にまたがる文字列の追い方。`none` か `ruby`） | 1 つの言語のコメントの書き方 |
| `_ruby_string_state` | 同上 | 新設 | `_ruby_string_state(line: str, state: RubyStrings) -> RubyStrings` | 1 行を読み、次の行の先頭が Ruby の文字列の中かを返す。追うのは、ヒアドキュメント（`<<ID`・`<<-ID`・`<<~ID` と、識別子を引用符で囲んだ形。終わりの識別子の行まで）と、行をまたぐ引用符の文字列（`"`・`'`・`` ` ``）と `%` の記法（`%q(`・`%Q[`・`%w{`・`%(` などの、対になる区切り文字の深さ）である。`#` の行コメントの中の記号は数えない。文字列の中の行頭の `=begin` は、Ruby が文字列として読むので、ブロックコメントの始まりにしない |
| `COMMENT_STYLES` | 同上 | 新設 | 定数。拡張子 → `CommentStyle` | `#` の行コメントだけ: `.py`・`.sh`。`#` の行コメントと、行頭の `=begin` から行頭の `=end` までのブロックコメント（どちらも文字列の外の行頭にあるときだけ）: `.rb`（[Ruby のコメント](https://docs.ruby-lang.org/en/master/syntax/comments_rdoc.html)。`strings` は `ruby`）。`//` の行コメントと入れ子にならない `/* */`: `.js`・`.jsx`・`.ts`・`.tsx`・`.java`・`.go`・`.c`・`.h`・`.cpp`・`.cs`。`//` の行コメントと入れ子になる `/* */`: `.kt`・`.kts`・`.swift`・`.rs`・`.dart`（設計書の決定 12 の言語仕様のリンク）。これまでの規則の 4 つ（`.py`・`.sh`・`.js`・`.ts`）に、代表のリポジトリ（Web サービス・モバイルアプリ）の主な言語を足した。言語を足すときは、この表に 5 つの値を書くだけで当て方が決まる。ここに無い拡張子は、下の `SHEBANG_STYLES` に当たらない限り検査しない。コードとして検査する対象の一覧はこの定数と `SHEBANG_STYLES` だけが持ち、設計書と手順書はここを指す |
| `SHEBANG_STYLES` | 同上 | 新設 | 定数。インタープリターの名前 → `CommentStyle` | 拡張子の無いファイルで、1 行目が `#!` で始まるとき、そのインタープリターの名前（`#!/bin/bash` なら `bash`、`#!/usr/bin/env bash` なら `env` の次の語。`-S` などの `env` のオプションは飛ばす）で引く。シェル（`sh`・`bash`・`zsh`・`dash`・`ksh`）を `#` の行コメントとして、`ruby` を `.rb` と同じ値として持つ。Rails の `bin/rails` のように、Ruby のプロジェクトでは拡張子の無い Ruby の実行ファイルを置くのがふつうであるため（[Rails の初期化](https://guides.rubyonrails.org/initialization.html)）。このリポジトリが配る `plugins/ndf/bin/ndf`・`plugins/ndf/bin/ndf-claude` は拡張子が無く、1 行目が `#!/usr/bin/env bash` である |
| `code_style` | 同上 | 新設 | `code_style(path: str, first_line: str \| None) -> CommentStyle \| None` | 拡張子が `COMMENT_STYLES` にあればその値を、拡張子が無ければ `first_line` を `SHEBANG_STYLES` で引いた値を返す。どちらにも当たらなければ `None`（検査しない） |
| `body_hits` | 同上 | 新設 | `body_hits(m: Matcher, text: str) -> list[dict[str, Any]]` | PR の本文を `doc_hits(m, "<PR の本文>", text, None, False)` で確かめる |
| `lint` | `glossary_lint.py` | 新設 | `lint(root: Path, base: str \| None, body: Path \| None, body_only: bool, staged: bool, queue_ref: str \| None = None, repo: str \| None = None) -> list[dict[str, Any]]` | 設定と本体を読み、足した行を集め、各ファイルと本文に当てた結果を返す。`staged` なら、検査する本文と当てる規則（設定と本体）の両方をインデックス（次のコミットに入る版）から読み、そうでなければ両方を作業場所（下書き）から読む。`body_only` なら差分を取らず本文だけを確かめる（CI の本文だけのジョブが使う）。`queue_ref` を渡すと、`github_queue.group_ref` で PR の番号を求め、`repo` のその PR の今の本文を API で読んで確かめる（`body_only` のときだけ）。設定が無ければ空を返す |
| `pr_body_guard` | `glossary_pr_body.py`（新設） | 新設 | `pr_body_guard(root: Path, hub: GitHub, number: int, head_sha: str, head_repo: str) -> dict[str, Any]` | 「CI への組み込み」の「キューから外す条件」を順に確かめ、満たせば `github_queue.dequeue(hub, number, entry_at=<最初に読んだ項目の追加時刻>, keep=<今の HEAD が head_sha と違えば真>)` で外す。結果の `items` に外したか・外さなかった理由（`pr_mismatch`・`head_changed`・`body_ok`・`not_queued`・`entry_changed` など）を返す |
| `pr_body_ready` | `glossary_pr_body.py` | 新設 | `pr_body_ready(hub: GitHub, base: str) -> list[dict[str, Any]]` | 「CI への組み込み」の「導入の段取り」の判定を行う。`base` 宛ての開いている PR のうち、最新のコミットに `glossary-pr-body` の完了した結果が無いものを `{"pr", "head_sha", "reason": "no_result"}` で返す。読むだけで書き込まない |
| `group_ref` | `adapters/github_queue.py` | 移動 | `group_ref(ref: str) -> GroupRef \| None`。`GroupRef` は `base: str`・`number: int`・`head: str` の `NamedTuple` | `ci_queue.py` の `_GROUP` と `queue_check` の中の解析を移す。`queue_check` もここから使う |
| `read_from`・`FsTree`・`IndexTree` | `glossary_store.py` | 新設 | `read_from(tree: TreeSource, source: str) -> dict[str, Any]`。`TreeSource` は `entries(rel: str) -> list[TreeEntry]`（名前と種別 `file`・`dir`・`symlink`・`other`）と `read(rel: str) -> bytes` を持つ `Protocol`。`FsTree(root)` は作業場所を、`IndexTree(modes: Mapping[str, str], blob: Callable[[str], bytes])` はインデックスのファイルの一覧と種別（`git ls-files -s` のモード）と本文を読む関数を受ける | `read` の止まる条件と並べ方を `read_from` 1 つにし、作業場所とインデックスの読み方の違いだけを `TreeSource` に分ける。`read(root, source)` は `read_from(FsTree(root), source)` を呼ぶ。`glossary.load` も `TreeSource` を受ける形にし、`glossary.layout` は設定の本文を受ける `layout_of(config_text: bytes)` を内側に持つ |
| `_glossary_lint` | `cli.py` | 新設 | `_glossary_lint(args: argparse.Namespace, root: Path) -> dict[str, Any]` | `lint` を呼び、空なら `ok`、当たりがあれば `check_failed` で `items` に並べる |

- 結果の項目: `{path, line, rule, word, detail}`。`rule` は `deprecated`・`unregistered`・`deprecated_code` のどれかで、単独の出現の廃止した語も `deprecated` にする（理由の文で区別する）。`detail` は、廃止した語・識別子では「`「A」か「B」と書く`」の形の代わりに書く語、未登録の語では「用語集へ足すか、用語集にある語へ言い換える」の案内である。未登録の語に近い語を選んで示すことはしない。似た語を機械で選ぶ規則を持たないためで、言い換え先は書いた AI が、書く前に読んだ表（「用語集を読む手順」）から選ぶ
- 当たりの並び: パスの昇順、行の昇順。PR の本文は最後に並べる

### 処理の手順

`lint` は次の順に進む。

| 順 | 処理 | 止まる条件 |
| --- | --- | --- |
| 1 | 設定と本体を読み、`matcher` を作る。設定が無ければ空を返す。下書きを調べるとき（`staged` でない）は、`glossary.layout(root)` と `glossary.load` で作業場所から読む。コミットの直前に調べるとき（`staged`）は、規則も次のコミットに入る版から読む。`git cat-file --batch` を 1 つ起動し、`:.ndf/glossary.json` を読んで `layout_of` に渡す（インデックスに無ければ設定が無いとみなして空を返す）。続けて `git -c core.quotePath=false --literal-pathspecs ls-files -s -z -- .ndf/glossary.json <source>` で、インデックスにある設定と本体のファイルを、種別（モード）とともに列挙する。設定のモードが通常のファイル（`100644`・`100755`）でなければ `outside_repo` で止まる。列挙を `IndexTree` に渡し、本文は同じ `cat-file` のプロセスから `:<パス>` で読む。`glossary.load` が `read_from` で、作業場所と同じ止まる条件と並べ方で読む。モード `120000`（シンボリックリンク）は種別 `symlink` として渡り、作業場所と同じく `outside_repo` になる。作業場所にだけある変更（ステージしていない語ファイルの編集・追跡していない語ファイル）は規則に入らない。一時ディレクトリへ書き出さないのは、約 1,330 の語ファイルの書き込みと読み直しを毎回払わないためで、`read_from` を共有するので検査の規則は 2 つに分かれない。`cat-file` のプロセスは閉じずに手順 5 の本文の読み込みにも使う | `StoreError`・`GlossaryError`（`precondition`） |
| 2 | `--base` が無ければ、`core.branch_strategy` がプロジェクトの宣言から求める取り込み先（`base`）を使う。宣言のブランチ名は、リモート追跡の参照 `refs/remotes/origin/<base>` があればそれに解決し、無いときだけローカルのブランチを使う。ローカルのブランチが無い作業場所や、古いローカルのブランチが残る作業場所で、分岐点を誤らないためである。PR を作る作業の手順は、実際の PR の取り込み先（単位の PR ならスプリントのブランチ）を必ず `--base` で渡す（下の「用語集を読む手順」の 4）。既定の取り込み先は、手で打つときの省略のためだけにある | 宣言が読めなければ `precondition` |
| 3 | 下書きを調べるとき（`staged` でない）: `git -c core.quotePath=false --literal-pathspecs diff --merge-base <base> -U0 --inter-hunk-context=0 --find-renames <FIXED_DIFF>` を 1 回打つ。`<FIXED_DIFF>` は `adapters.git.FIXED_DIFF`（色・外部の差分ツール・テキストの変換を止め、パスの接頭辞を `a/`・`b/` に固定する）である。`--merge-base` に比べる先のコミットを渡さないので、分岐点と **作業場所**（ステージと未ステージの変更を含む）を比べる。コミットする前に打っても、既存のファイルに足した行が漏れない。足した行の番号は作業場所の本文の行番号なので、手順 5 で読む作業場所の本文と行がずれない。`--find-renames` で改名を見つけ、改名先では改名元から変えた行だけを足した行に数える（`records.design_check` の差分の取り方と同じ）。続けて `git ls-files --others --exclude-standard -z` を 1 回打ち、追跡していないファイルを全行の対象にする。コミットの直前に調べるとき（`staged`）: 同じ差分に `--cached` と `--raw` を付けて、分岐点とインデックスを比べる。`--raw` の行から、各ファイルのインデックスでの種別（変更後のモード）を同じ 1 回の起動で得る。追跡していないファイルは次のコミットに入らないので見ない。手順 5 では、作業場所でなくインデックスの本文を、手順 1 で起動した `git cat-file --batch` に `:<パス>` を渡して読む。差分・本文・規則が同じ版（インデックス）を指すので、一部だけステージしたファイルでも、用語集を同じ変更で直していても、次のコミットに入る行を次のコミットに入る規則で確かめる | `GitError` は `precondition` |
| 4 | 対象のファイルを分ける。本体（`source` の下）と `.ndf/glossary-doc/` の下、`check.banned.exclude` に当たるファイルは外す。Markdown で `check.paths` か `check.banned.paths` に当たるものは `doc_hits`（`check.paths` に当たれば `term_doc`）に渡す。それ以外は `code_style` で見分け、`None` でなければ `code_hits` に渡す。拡張子の無いファイルだけは、見分けるために 1 行目を読む（手順 5 で読む本文の 1 行目を使い、別に開かない）。ほかのファイルは見ない | — |
| 5 | 下書きを調べるとき: 各ファイルを `safe_path` で確かめてから作業場所から読み、当てる。コミットの直前に調べるとき（`staged`）: 作業場所を見ず、手順 3 の `--raw` のモードで決める。通常のファイル（`100644`・`100755`）はインデックスの本文を読んで当てる。シンボリックリンク（`120000`）とサブモジュール（`160000`）は、コミットに入るのがリンク先のパスかコミットの番号で本文ではないので、読まずに飛ばす。作業場所の状態（ステージした後に置き換えたシンボリックリンクなど）は、ステージしたファイルを検査するかどうかに使わない。消したファイルは読まない | 下書きで外を指すファイルは読まずに飛ばす |
| 6 | `--body-file` があれば読み、`body_hits` に渡す。`--queue-ref` があれば、`group_ref` で PR の番号を求め、`--repo` のその PR の本文を API（`GET /repos/<所有者>/<リポジトリ>/pulls/<番号>`）で読み、`body_hits` に渡す | 読めない・名前を解析できない・API が失敗したら `precondition` |

Git の起動は、CLI の入口が作業場所の根を求める `git rev-parse --show-toplevel`（`records/cli.py` の `_root`。今のすべての `ndf records` のコマンドと同じ）の 1 回を含めて、下書きを調べるときは 3 回（根・差分・追跡していないファイル）、コミットの直前に調べるとき（`staged`）は 4 回（根・設定と本体と本文を読む `cat-file` の 1 プロセス・差分・インデックスの設定と本体の列挙）、`body_only` では根の 1 回だけである。用語集の読み込みは 1 回で、下書きでは定常の読み込みと同じ 15〜17 ms である。`staged` では、約 1,330 の語ファイルを 1 つの `cat-file` のプロセスから読む分が加わり、一時ファイルは書かない。この時間は見積もっていないので、実装の PR で測って PR 本文に書く。`staged` で起動を 1 回増やすのは、インデックスにある本体のファイルの一覧と種別は、差分（変わったファイルだけを返す）からは得られないためである。作業場所の用語集で当てると、ステージしていない用語集の変更を基準にして、次のコミットに入る廃止した識別子を手元で見逃す。

改名の扱い: 改名を見つけるのは、改名先が Git に知られているときだけである。まだステージしていない改名（作業場所で名前を変えただけ）は、改名先が追跡していないファイルになるので、全行が対象になる。そこで、手順（「用語集を読む手順」の 4）は、ファイルの名前を変えたら `git mv` か `git add` でステージしてから `lint` を打つと定める。

CI では、チェックアウトしたままの作業場所で打つので、作業場所の本文は検査するコミットの本文と同じである。手元では、コミットしたかどうかによらず、分岐点から作業場所までの差分を見る。どちらも、差分と読む本文が同じ版を指す。

`body_only` のときは、手順 3〜5 を行わず、手順 1 と 6 だけを行う。`body_only` には `--body-file` か `--queue-ref` のどちらか 1 つが要り（無いか両方なら `invalid`）、`--queue-ref` には `--repo` が要る。`body_only` は `staged` とは同時に使えない（両方なら `invalid`）。本文だけの検査には、ステージした版という区別が無いためである。

### CI への組み込み

PR の本文の編集で、`render --check`・`meanings`・差分の検査まで打ち直さないよう、差分の検査と本文の検査を別のワークフローに分ける。本文の検査のうち、PR を書き換える操作（キューから外す）は、PR の側のコードを動かさない信頼できるワークフローに分ける。公開リポジトリの fork からの PR では、`pull_request` の `GITHUB_TOKEN` は読み取りだけになり、`permissions` で書き込みを指定しても書けないためである（[fork からの PR のワークフロー](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#workflows-in-forked-repositories)）。

| ワークフロー | 起動する出来事 | すること |
| --- | --- | --- |
| `.github/workflows/glossary.yml`（今のジョブ `glossary-check`） | 今と同じ（`pull_request` の既定の `opened`・`synchronize`・`reopened` と `merge_group`）。`edited` は足さない | 今の `render --check`・`meanings` の後に、`lint --base HEAD^1` のステップを足す。本文は渡さない。`actions/checkout` に `fetch-depth: 2` を足す。PR のイベントでは `HEAD` は GitHub が作る取り込みのコミットで、マージキューでも 1 つ目の親が取り込み先である |
| `.github/workflows/glossary-pr-body.yml`（新設。ジョブ `glossary-pr-body`） | `pull_request` の `opened`・`synchronize`・`reopened`・`edited` と `merge_group` | 本文だけに `lint --body-only` を打つ。差分を取らず、`render` も `meanings` も打たない。`actions/checkout` は既定の深さ 1 で、用語集の本体を読むためだけに取る。PR の出来事では、本文をイベントの `pull_request.body` からファイルへ書いて `--body-file` で渡す。`lint` が `check_failed`（終了コード 1）を返したときだけ、PR の番号を 1 行に書いた成果物 `glossary-pr-body-violation` を上げる。準備の失敗など、ほかの理由で落ちたときは上げない。`merge_group` では `lint --body-only --queue-ref "$HEAD_REF" --repo "$REPO"`（`HEAD_REF` は `github.event.merge_group.head_ref`）を打ち、`lint` がその時点の PR の本文を API で読んで確かめる |
| `.github/workflows/glossary-pr-body-trusted.yml`（新設。ジョブ `glossary-pr-body-guard`） | `workflow_run`（`glossary-pr-body` の `completed`） | 取り込み先の既定のブランチのコードだけを動かし、PR の側のコードをチェックアウトしない。`workflow_run` は fork からの PR でも取り込み先のリポジトリの権限で動く（[workflow_run](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#workflow_run)）。`glossary-pr-body-guard` は、元の実行が `pull_request` の出来事で失敗し、成果物 `glossary-pr-body-violation` があるときだけ、`ndf records glossary pr-body-guard` を打つ（下の「キューから外す条件」）。`--pr` は成果物の番号、`--head-sha` と `--head-repo` は元の実行の `workflow_run.head_sha` と `workflow_run.head_repository.full_name` を `env` で受けて渡す。権限は `contents: read`・`actions: read`・`pull-requests: write` にする。PR の出来事では起動しないので、必須のチェックの照合（`check-required-checks.py`）の対象にならない |

- 本文は `env` で `PR_BODY: ${{ github.event.pull_request.body }}` として受け、`printf '%s' "$PR_BODY" > "$RUNNER_TEMP/pr-body.md"` で書いてから渡す。本文を `run` の中へ式で直接埋め込まない。本文に引用符やコマンドの置き換えがあっても、シェルが解釈しないためである（[GitHub Actions のスクリプト インジェクション](https://docs.github.com/en/actions/security-for-github-actions/security-guides/security-hardening-for-github-actions#understanding-the-risk-of-script-injections)）。`HEAD_REF` と `REPO` も `env` で受ける
- `glossary-pr-body.yml` の権限は `contents: read` と `pull-requests: read` だけにする。本文のジョブは PR の側のファイル（用語集）をチェックアウトし、同じリポジトリのブランチからの PR ではワークフローの定義も PR の側のものが動きうるので、省くと利用先の既定の権限（書き込みを許す設定がある）を引き継ぎ、PR の側の変更が Issue などを書き換えられるためである（[GitHub Actions のトークンの権限](https://docs.github.com/en/actions/reference/workflows-and-actions/workflow-syntax#permissions)）。`pull-requests: read` は `merge_group` で本文を読むために要る。書き込みは `glossary-pr-body-trusted.yml` だけが持つ。利用先の設定例にも同じ権限の分け方を書く
- 検査のコードと規則の採用元: 本文のジョブが PR の側の NDF のコードを動かすと、PR の作者がその PR の変更だけで、必須の検査そのものを弱められる。そこで、検査のコードは取り込み先のコードを使う。このリポジトリでは `actions/checkout` を `ref: ${{ github.event.pull_request.base.sha }}`（`merge_group` では `github.event.merge_group.base_sha`）で別のパスへ取り、そこの `plugins/ndf/bin/ndf` を打つ。利用先では、ワークフローが固定したバージョンの NDF を入れて打ち、PR の側のファイルから入れない。規則（設定と用語集の本体）は、検査する PR の取り込みのコミットから読む。用語集を直して同じ PR の本文でその語を使う変更は、差分の検査（`glossary.yml`）と同じ版の規則で判定されなければならないためである。用語集を弱める変更（廃止した語を戻すなど）は、用語集の差分としてレビューで見え、`meanings` と `ndf check` の形の検査も通す必要がある。PR の側の規則を使うことは、その PR の変更を他の変更と同じく人がレビューして承認するという前提に立つ。PR は `glossary-pr-body.yml` の定義そのものも書き換えうるが、その変更も同じくワークフローの差分としてレビューで見えるので、同じ前提で扱う。ルールセットの `workflows` の規則で定義をコミットの SHA に固定する案（`ndf-release-config` と同じ方法）は採らない。次の 3 つの理由で、固定した版では本文の検査が成り立たないためである
  - 固定した版は `pull_request` の `edited` で起動しないので、本文の編集を確かめられない。固定した版の結果と通常のジョブの結果は別の実行になり、どちらが必須の条件を満たすかを区別して管理する必要も出る
  - 規則を足す前から開いている PR では、固定した版が自動で走らない（[既存の PR での実行条件](https://docs.github.com/en/enterprise-cloud@latest/repositories/configuring-branches-and-merges-in-your-repository/managing-rulesets/troubleshooting-rules#ruleset-workflows-for-open-pull-requests)）
  - `workflows` の規則は組織かエンタープライズのルールセットでしか使えず、個人が所有するリポジトリでは必須化の手順を選べない

  必須のチェックの結果は、通常のジョブ `glossary-pr-body` の 1 種類だけにする
- 必須のチェックは、PR の最新のコミットとマージキューの一時のコミットの両方で結果を求める（[マージキューと必須のチェック](https://docs.github.com/en/pull-requests/how-tos/merge-and-close-pull-requests/troubleshooting-required-status-checks#status-checks-with-github-actions-and-a-merge-queue)）。そこで、本文のジョブは `synchronize`（push）でも起動し、新しいコミットに今の本文の結果を付ける
- キューの一時のブランチの名前の解析: 名前（`gh-readonly-queue/<取り込み先>/pr-<番号>-<SHA>`。先頭の `refs/heads/` は有っても無くてもよい）の解析は、今の `ci_queue.py` の `_GROUP` を `adapters/github_queue.py` の `group_ref(ref: str) -> GroupRef | None`（`base`・`number`・`head`）へ移して 1 か所にし、`ci_queue.queue_check` と `lint --queue-ref` の両方がそこから使う。ワークフローの中で別の正規表現を書かない。名前を解析できないか、API で本文を読めなければ、`lint` は `precondition` を返し、成功にしない
- キューのグループの方式の前提: `merge_group` の本文のジョブは、一時のブランチの名前が指す PR 1 件の本文だけを読む。これで足りるのは、キューのグループの方式が `ALLGREEN`（グループの各 PR の項目で必須のチェックの成功を求める）のときだけである。`HEADGREEN` では末尾の項目のチェックだけで先の PR も取り込まれ、先の PR の本文が落ちていても取り込まれる（[マージキューの設定](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/configuring-pull-request-merges/managing-a-merge-queue)）。そこで、本文のジョブを必須に加える前提に `ALLGREEN` を加える。必須に加える前に、導入する人がルールセットを読んで確かめる（実装計画の Task 11 の「`main` に届いた後の作業」の 1）。`glossary-format.md` の利用先の設定例にも、この前提と確かめ方を書く
- 宛先ごとの前提: 本文のジョブを必須にする条件は、取り込み先のブランチがマージキューを使うかで分ける。マージキューは組織が所有するリポジトリでしか使えない（[マージキューの利用条件](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/configuring-pull-request-merges/managing-a-merge-queue)）ので、個人が所有するリポジトリは下の表の 2 行目になる。`glossary-format.md` の利用先の設定例にもこの表を載せる

  | 取り込み先 | 置くワークフロー | 必須にする方法と前提 |
  | --- | --- | --- |
  | マージキューを使う | `glossary-pr-body.yml`（`merge_group` を含む）と `glossary-pr-body-trusted.yml` | ルールセットかブランチの保護の必須のチェックに `glossary-pr-body` を加える。キューのグループの方式が `ALLGREEN` であることを前提にする |
  | マージキューを使わない | `glossary-pr-body.yml`（`merge_group` は起動しないので残してよい）。信頼できるワークフローは要らない（キューが無く、外す項目が無い） | ルールセットかブランチの保護の必須のチェックに `glossary-pr-body` を加える。`ALLGREEN` は関係しない。本文を直すと `edited` の結果が最新のコミットの結果を置き換えるので、違反を足した本文ではマージの画面で止まる。必須のチェックをプランの都合で使えないリポジトリでは、検査は走って落ちた結果を示すだけで、取り込みは止めない |
- 本文の版と検査の結果を結び付ける: マージキューは、一時のコミットに付いた必須のチェックの結果だけで取り込みを決める（[マージキューの仕組み](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/configuring-pull-request-merges/managing-a-merge-queue#how-merge-queues-work)）。キューへ入れた後に本文を直すと、`edited` の結果は PR の最新のコミットに付き、キューの一時のコミットには付かない。そこで、本文の編集の時点ごとに次のとおり扱う
  - キューへ入れる前に直した: PR の最新のコミットに `edited` の結果が付く。落ちていれば、必須のチェックが通らずキューへ入れない
  - キューへ入れた後、キューの側の本文のジョブが本文を読む前に直した: キューの側のジョブが直した後の本文を API で読んで確かめる。落ちれば、キューの一時のコミットの必須のチェックが落ち、取り込まれない
  - キューの側のジョブが本文を読んだ後、取り込まれる前に直した: `edited` の検査が違反で落ちると、`glossary-pr-body-guard` がその PR をキューから外す。外す前に取り込みが済んだ場合は防げない。GitHub にキューの項目へ本文の版を条件にする手段が無いためで、この間隔は許すと決めた（設計書の決定 12。間隔の長さは設計書の「未確認のまま残ること」）
- **信頼できるワークフローの範囲（決定 12 で決めたこと）**: 今は、本文の検査そのものが無く、キューへ入れた後に本文を直しても何も起きない。この設計の後は、キューの側の検査の後に本文を直して違反が見つかった PR を、`glossary-pr-body-trusted.yml` の `pr-body-guard` がキューから外す（設計書の決定 12）。設計レビューで挙がった点は、次のとおり決めた
  - 成果物の PR 番号を元の出来事の PR に結び付ける: 番号の PR の今の HEAD の SHA とそのリポジトリ（fork なら fork の側）が、元の実行の `workflow_run.head_sha`・`workflow_run.head_repository.full_name` の両方と一致するときだけ進む（違えば `pr_mismatch`）。成果物は PR の側のコードが書くので偽れるが、外す前に取り込み先のコードで今の本文を読み直して違反を確かめるので、偽った番号で外せるのは本文が実際に違反している PR だけである。正しい PR を外し損ねる向きにしか誤らない
  - キューの項目の差し替わりを拒む: 最初にキューの今の項目を照会して追加時刻を覚え、本文を読み直した後、`github_queue.dequeue` に `entry_at`（覚えた追加時刻）と `keep`（今の HEAD が確かめた HEAD と違えば真）を渡す。`dequeue` は照会と外す変更の間にほかの要求を挟まず、項目が入れ直されていれば `entry_changed` で外さない。本文を読み直した後、外すまでの間に本文を直した場合は、直した PR を外しうる。この誤りは作者がキューへ入れ直せば戻り、違反を取り込む向きには誤らないので許す
  - 必須に加える前に開いている PR へ結果を付ける処理（`pr-body-backfill`）は作らない。専用の処理には、`GITHUB_TOKEN` で付けた結果が必須のチェックの発行元として数えられず `Expected` のまま残りうること、並行に打ったときの重複、規則の版が通常の検査と違うこと、チェック名を固定することの 4 つの未解決の点があった。結果の無い PR の作者にも導入する人にも、結果を付けるための push や題・本文の編集を求めない。下の「導入の段取り」のとおり、通常の本文のジョブが結果を付け終わってから必須に加える。決定 12 はキューから外す処理を採ったが、結果を付ける処理には触れていないので、矛盾しない
- キューから外す条件（`pr-body-guard`）: 古い実行や準備の失敗で、直した本文の PR を外さないよう、次のすべてを満たすときだけ外す
  - 元の実行が違反を示した（成果物 `glossary-pr-body-violation` がある）。成果物は PR の側のコードが書いたものなので、中身は PR の番号としてだけ読み、その PR の今の HEAD とそのリポジトリが元の実行の `workflow_run.head_sha`・`workflow_run.head_repository.full_name` と同じかを API で確かめる。違えば外さない（別の PR を名指しした成果物と、古いコミットの実行を退ける）
  - 取り込み先のコードの `lint` で、その時点の本文を読み直して確かめ、`check_failed` になる。本文を直した後なら `ok` になるので、遅れて終わった古い実行は何もしない
  - 本文を読み直す前に、キューの今の項目を照会して追加時刻を覚える。キューに無ければ何もしない（`not_queued`）
  - キューの今の項目を、既存の `adapters/github_queue.py` の `dequeue`（照会と外す変更の間にほかの要求を挟まない）で外す。`entry_at` に覚えた追加時刻を、`keep` に「今の HEAD が確かめた HEAD と違えば外さない」を渡し、照会で読んだ項目が、本文を確かめる前から同じ項目で、確かめた PR の版のままのときだけ外す
- 題だけの編集でも本文のジョブは走る。`github.event.changes.body` が無いときにジョブを飛ばす案は採らない。飛ばしたジョブは成功と同じに数えられ（[GitHub のジョブの条件](https://docs.github.com/en/actions/writing-workflows/choosing-what-your-workflow-does/using-conditions-to-control-job-execution)）、本文の検査が落ちた後に題を直すと、落ちた結果が飛ばした結果で上書きされて通ってしまうためである。本文のジョブは本文 1 つを読むだけなので、1 回の費用はチェックアウトと準備の分に収まる
- 本文のジョブは、本文の検査が落ちたまま取り込まれないよう、必須のチェックに加える。必須のチェックの一覧はリポジトリの設定なので、このリポジトリでは、ワークフローが `main` に届き（Task 11 の単位の PR はスプリントのブランチ宛てなので、スプリントの PR のマージを待つ）、開いている PR に結果が付いた後に（下の「導入の段取り」）、人の承認を得てから加える。必須のチェックの設定を変えても PR の出来事は起きず、結果の無い PR はキューに入れなくなる（[必須のチェックは最新のコミットで成功が要る](https://docs.github.com/en/pull-requests/how-tos/merge-and-close-pull-requests/troubleshooting-required-status-checks#required-check-needs-to-succeed-against-the-latest-commit-sha)）ためである。PR を閉じて開き直すと、ほかの `pull_request` のワークフローもすべて起動し、自動マージの設定が外れうるので、開き直さない。この作業はスプリントの PR が `main` にマージされた後に、導入の PR と組で行う（実装計画の Task 11）。利用者の承認は Task 11 の PR の承認と同時に取る。利用先のリポジトリでの加え方は、`glossary-format.md` の CI の設定例に書く
- 必須のチェックの宣言: このリポジトリは、ワークフローのジョブと `scripts/required-checks-allow.json` を `scripts/check-required-checks.py`（CI のジョブ `required-checks-check`）で突き合わせる。どちらにも無いジョブは「未登録」で落ちるので、ワークフローを足す同じ PR で、`glossary-pr-body` を `awaiting`（必須に加える承認を待つ。失敗にならない「追加待ち」になる）に、理由とともに登録する。`glossary-pr-body-trusted.yml` のジョブは PR の出来事で起動しないので登録しない。必須に加えた後は「追加済み」の知らせに従って `awaiting` から外す。戻すときは、ワークフローと宣言を同じ PR で消す
- 導入の段取り（`pr-body-ready`）: 必須のチェックの設定を変えても PR の出来事は起きないので、加えた時点で開いていて結果の無い PR は、キューに入れなくなる。そこで、結果の無い PR が無くなってから必須に加える。無くなったかは `ndf records glossary pr-body-ready` が機械で判定する
  - 判定: 宛先のブランチへの開いている PR を全ページ読み、各 PR の最新のコミットのチェックの結果（GraphQL の `statusCheckRollup` を全ページ）に、名前が `glossary-pr-body` で完了した結果があるかを見る。無い PR を `items`（`{"pr": <番号>, "head_sha": <SHA>, "reason": "no_result"}`）に並べて `check_failed` を返し、無ければ `ok` を返す。PR にも結果にも書き込まない
  - 結果の無い PR は増えない: ワークフローが宛先に届いた後は、新しく開いた PR と、push・題や本文の編集があった PR に、通常の本文のジョブが結果を付ける。結果が無いままなのは、届いた時点で開いていて、その後に出来事の無い PR だけである。そこで、`check_failed` の間は必須に加えずに待つ。結果を付けるために、作者にも導入する人にも push や題・本文の編集を求めない
  - 切り替えの直前と直後に打つ: `ok` を確かめてから必須に加え、加えた直後にもう一度打つ。直前の判定の後に、終わっていなかった実行が取り消されると、結果の無い PR が残りうるためである。直後が `check_failed` なら必須から外し、待ちに戻る。外す操作も、加える承認の範囲で行う
  - 代償: 出来事の無い古い PR が残る間は、必須に加えるのが遅れる。その間も本文のジョブは出来事ごとに走って結果を示し、取り込みを止めないだけである
  - 導入で増える CI の実行: 結果を付けるための操作を求めないので、導入のためだけに増える実行は無い。仮に題・本文の編集で結果を付けると、編集 1 回につき本文のジョブに加えて既存の `release-cd.yml`（`pull_request_target` の `edited`・`synchronize` を購読する）が 1 回起動する。push で付けると、さらに `glossary.yml` などパスの絞り込みの無い `pull_request` のワークフローも 1 回ずつ起動する。この段取りは、これらの実行を起こさない
- 測ることと、測る時点: Task 11 の単位の PR はスプリントのブランチ宛てなので、`workflow_run` で起動するワークフローは、その PR の時点では動かない（既定のブランチの `main` にあるワークフローしか動かさない）。そこで、確かめを 2 つの時点に分け、結果を書く場所を分ける
  - Task 9 の単位の PR: 単体テストの結果と、`glossary.yml` の所要時間の前後、`--staged` で本体を読む時間を、単位の PR の本文に書く
  - Task 11 の単位の PR（`main` に届く前）: 本文のジョブの所要時間と、その PR 自身で本文に廃止した語を書いて本文のジョブが落ちることを、単位の PR の本文に書く。`pull_request` のワークフローは、宛先のブランチによらず、PR の取り込みのコミットにあるワークフローで動き、取り込み先のスプリントのブランチには Task 9 の `lint` があるので、この時点で確かめられる
  - `main` に届いた後: 下の「導入の後の確かめ」を行い、結果は、必須のチェックの宣言を `awaiting` から外す `main` 宛ての PR の本文に書く。必須に加える作業は、その PR と組で行う
- 増える回数の見積もり: 本文の検査で増える CI の実行と API の呼び出しの回数を、直近にマージした `main` 宛ての 30 件の PR について数え、Task 11 の単位の PR の本文に書く。実行の記録から数えた値（実測）と、編集の履歴から推定した値を、表の列を分けて書く
  - `opened`・`synchronize`・`reopened`（実測）: パスの絞り込みの無い `glossary.yml` の実行を、`gh api --paginate repos/<所有者>/<リポジトリ>/actions/workflows/glossary.yml/runs?event=pull_request&per_page=100` で全ページ読み、`pull_requests[].number` が対象の PR のものを数える。`glossary.yml` はこの 3 つの出来事で 1 回ずつ起動するので、1 実行が 1 出来事に当たる（再実行は `run_attempt` が 2 以上の記録なので、`id` ごとに 1 回と数える）
  - `merge_group`（実測）: 同じ `glossary.yml` の実行を `event=merge_group` で全ページ読み、`head_branch` を `github_queue.group_ref` で解析して PR の番号ごとに数える。先に並ぶ PR の失敗などでグループが作り直されると、後ろの PR はキューへ入れ直さずに項目ごとの実行が増える（[グループの作り直し](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/configuring-pull-request-merges/managing-a-merge-queue#failing-ci)）ので、キューへ入れた回数でなく実行の記録から数える。本文のジョブと、本文を読む API の呼び出しは、この実行ごとに 1 回ずつ増える
  - `edited`（推定）: 題の編集（REST の Issue のイベントの `renamed`）と本文の編集（GraphQL の `PullRequest.userContentEdits`）。今は `edited` で起動するワークフローの実行記録が無いので、履歴からの推定とする。題と本文を 1 回で直したときは、GitHub の `edited` は 1 回なので、時刻が同じ秒のものは 1 回に数える（[REST のイベント](https://docs.github.com/en/rest/using-the-rest-api/issue-event-types#renamed)・[GraphQL の PullRequest](https://docs.github.com/en/graphql/reference/pulls#pullrequest)）
  - 信頼できるワークフロー（推定）: `glossary-pr-body` の実行が終わるたびに 1 回起動し、本文の検査が違反で落ちた `pull_request` の実行のときだけ `pr-body-guard` を打つ。起動の回数は上の 3 行の `pull_request` の出来事の数の和、`pr-body-guard` を打つ回数の上限は `edited` の推定の回数として書く。API の呼び出しは `pr-body-guard` 1 回につき 4〜5 回（成果物の取得・PR の照会・キューの項目の照会・本文の読み直しと、外すときの外す変更）である
- 導入の後の確かめ（`main` に届いた後に 1 度だけ）: 本文を直さずに push し、本文のジョブが新しいコミットに付くことと、マージキューから取り込めることを確かめる。続けて、キューの検査の後に本文を直す振る舞いを、`main` と別の検証用の取り込み先で確かめる。`main` のキューで試すと、キューの側の検査を通った後に本文を直す試しでは、外す前に取り込みが済みうるためである
  1. `main` から検証用のブランチ `verify/glossary-pr-body` を作り、そのブランチにだけ、マージキューと必須のチェックを求めるルールセットを置く。検証用のブランチの `glossary-pr-body.yml` だけを、キューの側で本文を読む前と後に承認を待つ形に書き換える。`merge_group` のワークフローは、キューの一時のコミット（検証用のブランチに PR を重ねたもの）にある定義で動くので、書き換えは検証用のブランチの中だけに効く。書き換えた定義では、`merge_group` のときだけ、本文のジョブ `glossary-pr-body` の前にジョブ `verify-hold-before` を、後にジョブ `verify-hold-after` を置く。どちらも、承認者を求める環境（`environment: verify-hold`。承認者は検証する人）で承認を待つ。`pull_request` のときは、2 つとも承認を待たずに成功する。必須のチェックは `glossary-pr-body` と `verify-hold-after` にする。キューのグループを作るまでの最小の項目数の設定は使わない。この設定が効くのは、チェックを終えたグループを取り込むときで、グループの検査が始まる前には待たないためである（[GitHub のマージ件数の設定](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/configuring-pull-request-merges/managing-a-merge-queue#managing-a-merge-queue)）。ルールセットと環境の追加と削除はリポジトリの設定の変更なので、利用者の承認を得てから行う
  2. 本文を読む前の編集: 検証用のブランチ宛ての試しの PR を、fork からと同じリポジトリのブランチからの 2 つ作る。本文を直すと、`edited` の検査が落ち、`glossary-pr-body-guard` が PR をキューから外して、キューの側の結果を観測できなくなる。そこで、この手順の間だけ、`gh workflow disable glossary-pr-body-trusted.yml` で信頼できるワークフローを止める（利用者の承認を得てから行う）。PR をキューへ入れ、`verify-hold-before` が承認を待っている間に、本文に廃止した語を足す。この時点では、キューの側の本文のジョブはまだ本文を読んでいない。`edited` の検査が落ちることを確かめてから `verify-hold-before` を承認し、キューの側の本文のジョブが直した後の本文で落ち、PR が取り込まれないことを確かめる。終えたら `gh workflow enable glossary-pr-body-trusted.yml` で信頼できるワークフローを戻す
  3. 本文を読んだ後の編集: 本文を戻し、`edited` の検査が成功してから入れ直す。`verify-hold-before` を承認し、キューの側の本文のジョブが成功した後、`verify-hold-after` が承認を待っている間に本文に廃止した語を足す。`edited` の検査が落ちることと、`glossary-pr-body-guard` がその PR をキューから外すことを確かめる（決定 12）
  4. 待っている承認を取り消し、試しの PR を閉じ、ルールセット・環境・検証用のブランチを消す。信頼できるワークフローが有効に戻っていることを確かめる

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `lint` | 当たりがある | 足した行か本文に廃止した語・未登録の語・廃止した識別子がある | 手順 4〜6 | 返す | `check_failed`（終了コード 1）。`items` に場所・規則・語・代わりに書く語 | 何も書かない。語を直すか、説明のための語はインラインコードかコメントで囲み、ファイルごと外すなら `check.banned.exclude` に足してから打ち直す |
| `lint` | 設定か本体が読めない | 旧い形の設定・本体の誤り | 手順 1 | `StoreError` | `precondition`（`items` に理由） | `split` を打つか本体を直す |
| `lint` | 取り込み先が分からない・差分が取れない | 宣言が無い・`--base` の参照が無い（浅いクローン） | 手順 2・3 | `precondition` | `precondition`（`detail` に Git の誤り） | `--base` を渡すか、取り込み先を取得して打ち直す |
| `lint` | キューの本文が読めない | `--queue-ref` がキューの一時のブランチの名前の形でない・API の失敗 | 手順 6 | `precondition` | `precondition`（`detail` に名前か API の誤り）。キューの側の必須のチェックは落ちる | キューの再実行で打ち直す |
| `pr_body_guard` | 外さない | 成果物の PR の HEAD かリポジトリが元の実行と違う・今の本文が `ok`・キューに無い・項目が入れ替わった | 各確かめ | 返す | `ok` と、外さなかった理由を `items` に | 何もしない |
| `pr_body_guard` | API の失敗 | 照会・外す変更の失敗 | 各要求 | `precondition` | `precondition`（`detail` に API の誤り） | ワークフローを打ち直す。外す前に本文と項目を確かめ直すので、打ち直しても誤って外さない |
| `pr_body_ready` | API の失敗 | 一覧・チェックの照会の失敗 | 各要求 | `precondition` | `precondition`（`detail` に API の誤り）。`ok` にしない | 打ち直す。読むだけなので、何度打っても状態を変えない |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `doc_hits` | 足した行の廃止した語が、代わりに書く語とともに当たる。`check.paths` の文書の「用語」の表の 1 列目の、用語集に無い語が `unregistered` で当たる | 足していない行の廃止した語・インラインコードとコードブロックの中・生きた語の出現の内側（`カートン` の `カート`）・`deprecated_except` の語・前後が漢字の単独の語は当たらない。本文や別の表でだけ使った語は `unregistered` にならない | — |
| `code_hits` | `.py` の足した行の廃止した識別子が、4 つの書き方のどれでも当たる | `#` のコメントの中・`/* */` が複数行にまたがるコメントの中は当たらない。文字列の中（`"--gate"`）は当たる。生きた識別子の内側（`approval_gate` の `gate`）は当たらない。`/* a /* b */ gate */` の行は、`.kt`・`.rs` では `gate` が外側のコメントの中なので当たらず、`.java`・`.c` では最初の `*/` で閉じるので当たる。`.rb` で、行頭の `=begin` と行頭の `=end` の間の行の識別子は当たらず、行の途中の `=begin`（`x = 1 =begin`）はコメントの始まりにならない。ヒアドキュメント（`<<~TEXT` から `TEXT` まで）と、行をまたぐ `"` の文字列と `%q(` の文字列の中に行頭の `=begin` があっても、文字列の後のコードの行の識別子は当たる | — |
| `code_style` | `.kts` と `.rs` が入れ子になる書き方、`.java` が入れ子にならない書き方を返す。拡張子が無く 1 行目が `#!/usr/bin/env bash`・`#!/bin/sh`・`#!/usr/bin/env -S bash -e` のファイルが `#` の行コメントを返す。1 行目が `#!/usr/bin/env ruby` のファイル（`bin/rails` の形）が `.rb` と同じ値を返す | 拡張子が無く shebang の無いファイル・`#!/usr/bin/env python3` のファイル・拡張子が表に無いファイル（`.md` 以外の `.txt`）は `None` | — |
| `body_hits` | 本文の廃止した語が `<PR の本文>` の場所で当たる | 本文のインラインコードの中は当たらない | — |
| `lint` | 一時リポジトリで、ベースから分岐して文書・コードに語を足すと当たる。ベースが先へ進んでも、ほかの変更が足した行は当たらない。追跡していない文書は全行が対象になる。コミットしていない既存の文書への追記（ステージ済みと未ステージの両方）も当たり、その行番号は作業場所の行番号である。設定が無いと空 | 本体の語ファイルと `.ndf/glossary-doc/`・`check.banned.exclude` のファイルは当たらない。廃止した語を含む設計書の名前だけを変えて `git mv` でステージすると当たらず、改名と同時に足した行だけが当たる。ステージしていない改名では、改名先の全行が対象になる（手順で禁じる形を、振る舞いとして固定する）。`staged` では、廃止した語を含む行をステージした後に作業場所だけを直しても当たり、ステージしていない作業場所の追記は当たらない。`staged` では規則もインデックスから読む。語ファイルに廃止した識別子を足した版をステージし、作業場所だけでその識別子を消しておくと、ステージしたコードの足した行の識別子が当たる。逆に、作業場所だけで語ファイルに足した（ステージしていない）廃止した識別子と、追跡していない語ファイルの廃止した識別子は、ステージしたコードで当たらない。拡張子の無い `bin/tool`（1 行目 `#!/usr/bin/env bash`）と `bin/rails`（1 行目 `#!/usr/bin/env ruby`）に足した廃止した識別子が当たる。`staged` で、廃止した識別子を足した通常のファイルをステージした後、作業場所だけでそのパスをシンボリックリンクに置き換えても当たる。シンボリックリンクとしてステージしたパスは読まずに飛ばす。`diff.noprefix=true`・`color.diff=always`・`diff.external` を設定したリポジトリでも、足した行が同じく当たる。`.swift`・`.kt` の足した行の廃止した識別子が当たり、`//` のコメントの中は当たらない。CLI の入口から打ったときの Git の起動が、下書きで 3 回、`staged` で 4 回、`body_only` で 1 回である（起動を数える差し替えで確かめる） | 旧い形の設定で `precondition`。無い `--base` で `precondition` |
| `_glossary_lint` | 当たりなしで `ok`、当たりありで `check_failed` と終了コード 1。結果が `records.result.schema.json` を通る。`--queue-ref refs/heads/gh-readonly-queue/main/pr-12-<40 桁>` と `--repo` で、API の差し替えが返す PR 12 の本文に当てる | `refs/heads/` の無い名前でも同じ PR を読む | `--body-only` と `--staged` を同時に渡すと `invalid` で止まり、Git を起動しない。`--body-file` も `--queue-ref` も無い `--body-only`、両方を渡した `--body-only` も `invalid`。キューの名前の形でない `--queue-ref` と、API の失敗は `precondition` |
| `group_ref` | `refs/heads/` の有る名前と無い名前の両方から、取り込み先・番号・HEAD を返す。取り込み先に `/` を含む名前も返す | — | 形の違う名前で `None`。`ci_queue.queue_check` の既存のテストが、移した後もそのまま通る |
| `read_from`（`IndexTree`） | 作業場所から読んだ辞書と、同じ内容をインデックスの一覧から読んだ辞書が等しい | — | `read` の止まる条件の各行が `IndexTree` でも同じ理由で止まる。モード `120000` の語ファイルが `outside_repo` |
| `pr_body_guard` | 違反のある本文で、キューに入っていて HEAD とリポジトリが同じ PR を外す（`github_queue.dequeue` の差し替えで、`entry_at` に最初の照会の追加時刻が渡ることも確かめる） | 本文を直した後の古い実行で `body_ok` を返して外さない。今の HEAD が違えば `head_changed`、HEAD の SHA が同じでもリポジトリが違えば `pr_mismatch` で外さない。キューに無ければ `not_queued`。本文を確かめた後に項目が入れ直されていれば `entry_changed` で外さない | 照会の失敗で外さずに `precondition` |
| `pr_body_ready` | すべての PR の最新のコミットに完了した `glossary-pr-body` があれば `ok`（API の応答は差し替えで与える） | 古いコミットにだけ結果がある PR・実行中の結果だけの PR を `no_result` で返す。チェックの結果が 2 ページ目にある PR を結果ありと数える | API の失敗で `precondition`。PR にも結果にも書き込みの要求を出さない |

## 用語集を読む手順（手順書と定義）

満たす決定: 決定 11、受け入れ条件 6

この設計では、AI が語を書く前に用語集を読み、書いた後に `lint` で確かめる手順を、`glossary-format.md` の新しい節「書く前に読む・書いた後に確かめる」1 か所に書く。ほかの入口は、この節を指すだけにする。

### 節に書くこと

1. 書く前に `ndf records glossary render` を打つ。`ok` なら、`.ndf/glossary-doc/index.md` と、書く内容に関わるコンテキストの表 `.ndf/glossary-doc/contexts/<id>.md` を読む。新しい作業場所で文書が無くても、このコマンドが作る。`render` は本体を読み、上限の行数も確かめるので、`render --check` を別に打たない
2. `render` が `precondition` で、`.ndf/glossary.json` が無いことを示したときは、用語集の無いプロジェクトなので、読まずに書いてよい
3. それ以外で `ok` でないとき（旧い形の設定・本体の誤り・上限超過）は、書かずに止まり、結果の `summary` と `items` を呼び出し元（supervisor なら conductor、worker なら supervisor）へ報告する。読めないまま書き進めない
4. 書いた後、コミットの前に `git fetch origin <取り込み先>` を打ってから `ndf records glossary lint --base origin/<取り込み先>` を打ち、`git add` でステージした後、コミットの直前に `--staged` を足して打ち直す。`<取り込み先>` は、その変更を出す PR の取り込み先のブランチ名である（単位の PR ならスプリントのブランチ）。`--base` にはブランチ名をそのまま渡さず、リモート追跡の参照 `origin/<取り込み先>` を渡す。ローカルのブランチが無い作業場所では名前を解決できずに `precondition` で止まり、古いローカルのブランチがあれば違う分岐点を使うためである。ファイルの名前を変えたときは、`git mv` か `git add` でステージしてから打つ（ステージしていない改名は、改名先の全行が対象になる）。PR を作る作業では、本文のファイルを `--body-file` で渡す。`check_failed` なら、`items` の `detail` のとおりに直し、`ok` になるまで打ち直す。`ok` になる前に作業を終えたと報告しない。廃止した語を説明のために書くときは、インラインコードで囲む

1 つの作業の中で 1〜3 は 1 回だけ行う。エージェントの定義と Skill の両方がこの節を指していても、同じ作業で既に `render` が `ok` を返し、その後に本体を変えていなければ、打ち直さずに読んだ表を使う。本体を変えたとき（語を足したときなど）は、4 の前に `render` を打ち直す。

### 指す入口

| 入口 | 変える内容 |
| --- | --- |
| `requirements-design/SKILL.md` の手順 0 | 書く前の 1〜3 をここに置く。今の 1 の `render --check` を `render` に替え、`ok` なら索引と表を読んで手順 0a へ進む。`precondition` で設定が無ければ、今の 2〜4（Task 6 の後は `init`）で用語集を用意してから `render` を打ち直して読む。それ以外の `precondition`・`check_failed` は 3 のとおり止まる |
| `requirements-design/SKILL.md` の手順 3b | 書いた後の 4 だけを置く。下書きを `issues/issue-<番号>-requirements.md` に書いてから `lint` を打つ（追跡していないファイルは全行が対象になり、`check.paths` に当たるので「用語」の表も確かめられる）。今の「用語集と照らす」自己点検は外す。用語集へ語を足したら、節の後書きのとおり `render` を打ち直す |
| `design/SKILL.md` の手順 0 | 書く前の 1〜3 を置く。今の `render --check` を `render` に替える |
| `design/SKILL.md` の「書いた後に語を用語集と突き合わせる」 | 書いた後の 4 だけを置き、自己点検を外す。今の `meanings` は残す |
| `plan-to-spec/SKILL.md` の確定仕様を書く手順 | 書く前に 1〜3、書いた後に 4 を行う |
| `pr/SKILL.md` の手順 2（コミット） | `git add -A` とツールのパスを外す `git restore --staged` の後、`git commit` の前に、`ndf records glossary lint --base origin/<宛て先> --staged` を打ち（直後の `closing-check` と同じく `origin/<宛て先>` を渡す）、`ok` でなければコミットせずに直す 1 行を置く。ステージする対象が決まった後でコミットの前なので、次のコミットに入る行を確かめられる。今の手順 2 は `git add` の直後にコミットするので、ここに置かないと、Codex から直接使う利用者は push の後に CI で初めて違反を知る |
| `pr/SKILL.md` の手順 4（PR の作成・更新） | 本文を書く直前に、節の 1〜3 を指す 1 行を置く。`gh pr create`・`gh pr edit`（と REST での打ち直し）へ本文のファイルを渡す前に、`ndf records glossary lint --body-only --body-file <本文のファイル>` を打ち、`ok` でなければ送らずに直す 1 行を置く。この Skill は Claude Code と Codex の両方に配られ、Codex では supervisor・worker の定義を通らずに直接使われるので、ここで覆う。相対のリンク（`../requirements-design/references/glossary-format.md`）で指す。同じプラグインの中の Skill どうしなので、どちらの配り先でも開ける |
| PR を直接作るほかの Skill: `issue-plan-strategy/SKILL.md` の Step 3・4・8（Draft PR の作成と本文の最終化）、`deploy/SKILL.md` のデプロイの PR の作成、`cherry-pick-pr/SKILL.md` の PR の作成、`cross-review/docs/02-fix-and-rotation.md` の出し直しの PR の作成 | どれも `pr` の Skill を通らずに自分で本文を書いて `gh pr create`（`issue-plan-strategy` の Step 8 は `gh pr edit`）を打ち、Codex にも配られる。そこで、`pr` の手順 4 と同じ 2 行（本文を書く直前に節の 1〜3 を指す行と、送る前に `lint --body-only --body-file` を打つ行）を、それぞれの PR を作る手順の直前に置く。本文を `--body` に直接渡している箇所（`deploy`・`cherry-pick-pr`・`issue-plan-strategy`）は、本文をファイルに書いて `--body-file` で渡す形に直してから 2 行を置く。PR を作る手順を `pr` の Skill へ寄せる案は採らない。`issue-plan-strategy` の Draft PR は差分の無い状態で先に作り、`deploy` の PR はデプロイのブランチを作って push した直後に作るなど、`pr` の手順 1〜3（計画・コミット・push の同意）と合わないためである。`release` の `form-package-plugin.md` の `gh pr create` は本文を渡さないので対象にしない |
| 工程のテンプレートが本文を作って送る入口: `contracts/templates/parts/steps.json` の共通の PR の作成（`--body-file {{body_file}}`。`design.json` などは `body_from` で `ndf records requirements pr-body` が作った本文を渡す）、`contracts/templates/pr.json` の PR の作成（`refs` があればコミットの一覧と `Refs` から本文を組み、無ければ `--fill`）、`contracts/templates/plan-to-spec.json` の PR の作成（`--fill`） | これらは AI が手で本文を書かず、コマンドか Factory から工程を進める利用者の経路で本文を作って送る。そこで、送る本文そのものを検査する。本文をファイルで渡す経路（`steps.json`）は、`gh pr create` の前に `ndf records glossary lint --body-only --body-file "$3"` を打ち、`ok` でなければ送らずに、`lint` の結果（場所と代わりに書く語）をそのまま工程の結果にして止まる。`pr.json` の本文を組む経路は、組んだ本文をファイルに書いてから同じく検査して送る。`--fill` の経路（`pr.json` の `refs` が空のときと `plan-to-spec.json`）は、本文を `gh` が作るので送る前に読めない。PR を作った直後に `gh pr view <番号> --json body` で本文を読んで検査し、`ok` でなければ同じく結果を返して止まる。版上げの PR（`release` の `assemble.py` は空の本文で作る）の本文を後から書き込む処理も、書き込む直前に同じ検査を置く（未確認: 書き込む処理の場所。実装の PR で探して同じ扱いにする） |
| `agents/supervisor.md`・`agents/worker.md` | 「用語集の設定があるプロジェクトで文書・PR の本文・Issue を書く作業では、書く前と書いた後に `glossary-format.md` の『書く前に読む・書いた後に確かめる』を行う（Skill の手順が同じ節を指していれば、そちらで 1 回だけ行う）」の 1 行を足す。Skill を通らない作業（すべてのモードの PR の本文など）をここで覆う |
| `cross-review` の修正担当の起動指示（`plugins/ndf/src/ndf/domains/crossreview/fixer.py` の `_fix_prompt`） | 修正担当は `claude -p` に直接渡され、supervisor・worker の定義を読まない。利用先の作業場所には NDF のソースが無いので、相対のパスでは手順書を開けない。そこで `_fix_prompt` は、NDF のインストール先（`ndf` パッケージの位置から求めるプラグインの根）から `skills/requirements-design/references/glossary-format.md` の絶対パスを求め、cross-review が既に読んでいる PR の取り込み先（`baseRefName`）と一緒に、起動指示の 1 行に書く。1 行は「用語集の設定があれば、書く前に <絶対パス> の『書く前に読む・書いた後に確かめる』の 1〜3 を行い、コミットの前に `git fetch origin <baseRefName>` を打ってから `ndf records glossary lint --base origin/<baseRefName> --staged` を打って `ok` を確かめる」である。修正担当はコミットして終わり push しないので、期限はコミットの前にする。指示の本文に節の中身は写さない |
| `glossary-format.md` の「用語チェックの規則」 | 「機械が確かめるのは `stale_document` と `deprecated_meaning` の 2 つだけ」を、`lint` が `deprecated`・`unregistered`・`deprecated_code` も確かめる形に書き直す（Task 9）。あわせて、`deprecated_code` の行の対象（今は「コード（`.py` / `.sh` / `.js` / `.ts`）」）と、コメントの除き方の行（今は「`.py` / `.sh` の `#`、`.js` / `.ts` の `//` と `/* */`」）から拡張子の一覧を外し、「コードとして検査するファイルとコメントの書き方は `ndf` の `glossary_lint_decide.COMMENT_STYLES`・`SHEBANG_STYLES` が決める（拡張子の無いシェルのスクリプトを含む。ブロックコメントの入れ子は言語ごと）」と指す形にする。一覧を手順書にも書くと、言語を足したときに 2 か所を直すことになり、手順書だけを読んだ実装担当が古い一覧で当てるためである |

定義の 1 行と修正担当の起動指示の 1 行は、起動するたびに読み込まれる。1 行に留め、手順の本文は節に置いて、読む量を増やさない。

### 確かめ方

`.md` の文言を縛るテストは書かない。実装の PR で、次の 5 つを `claude -p` の stream-json の記録（Codex の経路は `codex exec --json` の記録）で 1 度ずつ確かめ、結果を PR 本文に書く。

- 用語集の文書が無い新しい作業場所で、要求仕様書の下書きを書かせる。依頼の文には、廃止した語を 1 つ含めておく。記録で次のすべてを確かめる。`render` の実行が文書の書き込みより前にある。索引と、依頼に関わるコンテキストの表（`.ndf/glossary-doc/contexts/<id>.md`）の読み込みが、書き込みより前にある。書いた後に `lint` を打っている。`lint` が `check_failed` を返したら、文書を直してから `lint` を打ち直し、`ok` を受けてから終えている
- `.ndf/glossary.json` の `source` を無いディレクトリに変えた作業場所で、同じ指示を与える。書き込みが無く、`render` の `summary` を報告して止まる
- Codex で `pr` の Skill を直接使い、廃止した語を含む依頼で変更と PR の本文を作らせる（試しの PR は作らず、`gh pr create` の直前で止めるよう依頼する）。`codex exec --json` の記録で、本文の書き込みより前に `render` と索引の読み込みがあること、`git commit` の前に `lint --staged` を打っていること、`gh pr create` に渡す前に `lint --body-only` を打って、`check_failed` なら本文を直してから打ち直していることを確かめる
- Codex で `issue-plan-strategy` の Step 4 の Draft PR の作成を、同じく `gh pr create` の直前で止めるよう依頼して行わせ、`render` と `lint --body-only` が送る前にあることを確かめる。ほかの PR を直接作る Skill（`deploy`・`cherry-pick-pr`・`cross-review` の出し直し）は、同じ 2 行を置いただけなので、記録での確かめはこの 2 経路で代表させる
- `cross-review` の修正担当の経路で、廃止した語を含む修正を求める指摘を 1 件与えて `ndf cross-review run` の修正担当を起動する。作業場所は、NDF のソースを置かず用語集だけを持つ利用先を模したリポジトリにする。修正担当の記録で、起動指示の絶対パスの手順書を読んだこと、書き込みの前の `render`、コミットの前の `lint --staged` の `ok` を確かめる

## エントリポイントと契約（`cli.py`・`diff_kinds.py`・設定のスキーマ）

満たす決定: 決定 5・7、受け入れ条件 4

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `_glossary_init` | `cli.py` | 新設 | `_glossary_init(args: argparse.Namespace, root: Path) -> dict[str, Any]` | `init` を呼び、書いたパスを `items` で返す。`OSError` をこのハンドラーで受け、`precondition` を返す |
| `_glossary_split` | 同上 | 新設 | `_glossary_split(args: argparse.Namespace, root: Path) -> dict[str, Any]` | `split` を呼び、`migrated`・`already` の要約と `kept_modified` の `items` を返す。`OSError` をこのハンドラーで受け、`precondition` を返す |
| `_glossary_render` | 同上 | 変更 | `_glossary_render(args, root)`（シグネチャは同じ） | `--check` で返すのは、読み込みと上限の結果だけ（コミットした文書と比べないので、違うファイルは常に 0 件）。`StoreError` は `items` つきで返す。`OSError` をこのハンドラーで受け、`precondition` を返す |
| `_spec` | 同上 | 変更 | `_spec(args, root)`（同上） | `StoreError` を、`ValueError` を受ける節の前で受ける。用語集の設定があれば `-m` を必須にして（`--abandon` のときを除く）`spec.lock` を取り、コミットの前に `spec.mark_committing` を、成功した後で `finalize` が返した `op` で `spec.drop_record` を呼ぶ。`-m` を渡した呼び出しでコミットが失敗したときは、用語集の設定の有無によらず `spec._find_done` を呼ぶ。`--include`・`--accept-edited`・`--abandon` を足す（「確定仕様化の書き戻し」の呼び出しの手順 0・11） |
| `_run` | 同上 | 変更 | `_run(args)`（同上） | `StoreError` を `precondition` で返し、`items` を付ける。`GlossaryError` は `StoreError` の子にして、同じ節で受ける |
| `_parser` | 同上 | 変更 | `_parser() -> argparse.ArgumentParser` | `glossary init [--source <ディレクトリ>]`・`glossary split [--to <ディレクトリ>]`・`glossary lint [--base <参照>] [--body-file <ファイル>] [--queue-ref <名前> --repo <所有者>/<リポジトリ>] [--body-only] [--staged]`・`glossary pr-body-guard --repo <所有者>/<リポジトリ> --pr <番号> --head-sha <SHA> --head-repo <所有者>/<リポジトリ>`・`glossary pr-body-ready --repo <所有者>/<リポジトリ> --base <ブランチ>` を足す。`--body-only` は `--body-file` と `--queue-ref` のちょうど 1 つを求め、そうでなければ `invalid` で止まる。`--queue-ref` は `--repo` を求める。`--body-only` と `--staged` は同時に渡せず、両方を渡すと `invalid` で止まる。入出力のスキーマにも同じ条件を書く |
| `_glossary_decl_files` | `scripts/lib/diff_kinds.py` | 変更 | `_glossary_decl_files(root: Path) -> tuple[str, ...]` | 設定の `source` を、その配下のすべてのファイルに当たるパターンとして返す（`document` は返さない。案内文書は `**/*.md` が数える）。`source` は実際のディレクトリ名なので、パターンの特別な文字（`\`・`*`・`?`・`[`・`]` と、先頭の `!`・`#`）を `\` で打ち消してから、末尾の `/` を除いて `/**` を足す。打ち消さないと、`lib/pathmatch.py`（gitwildmatch の書き方）が `docs/glossary[ja]` の `[ja]` を文字の集合として読み、語ファイルを文書と数えず、`docs/glossaryj/` の下のコードを文書と数えるためである |

- `OSError` を受ける場所: 書き込みと削除を行う 3 つのハンドラー（`_glossary_render`・`_glossary_split`・`_glossary_init`）が、それぞれ `except OSError as exc` で受け、`result.stopped(TOOL, "precondition", <何をしようとして失敗したか>, items=[{"path": <exc.filename をリポジトリの根からの相対にした値>, "reason": "os_error", "detail": str(exc)}])` を返す（`exc.filename` が無ければ `items` は空）。これまでの `_run` は `OSError` を受けないので、ハンドラーで受けないと、容量不足や権限エラーの利用者は結果 JSON を受け取れない。`_spec` は今も `(ValueError, OSError)` を受けているので変えない
- 入出力のスキーマ: `plugins/ndf/contracts/schemas/io/records.args.schema.json` に、`glossary init`（`--cwd`・`--source`）・`glossary split`（`--cwd`・`--to`）・`glossary lint`（`--cwd`・`--base`・`--body-file`・`--queue-ref`・`--repo`・`--body-only`（真偽値）・`--staged`（真偽値）。`--body-only` が真なら `--body-file` と `--queue-ref` のちょうど 1 つを求める `oneOf` と、`--queue-ref` に `--repo` を求める `dependentRequired` を持つ。`--body-only` と `--staged` がどちらも真の組を拒む `not`（`{"properties": {"--body-only": {"const": true}, "--staged": {"const": true}}, "required": ["--body-only", "--staged"]}`）を持つ）と、`glossary pr-body-guard`（`--repo`・`--pr`・`--head-sha`・`--head-repo` が必須。`--cwd` は省略でき、ほかの `records` の命令と同じくカレントディレクトリを既定にする）と、`glossary pr-body-ready`（`--repo`・`--base` が必須。`--cwd` は同じく省略できる）の 5 つの下位の命令を足し、`spec finalize` に `--include`・`--accept-edited`（どちらも文字列の配列）と `--abandon`（真偽値）を足す。`plugins/ndf/contracts/schemas/io/records.result.schema.json` の `items` の要素に、この設計で返す項目のうち今の許可の一覧に無い `terms`（文字列の配列）・`file`（文字列）・`detail`（文字列）・`line`（整数）を足す（`path`・`reason`・`context`・`term`・`rule`・`word` は既にある）。`plugins/ndf/docs/contracts/commands.md` は `ndf check --write-spec` で作り直す
- `_run`: `StoreError` を `GlossaryError` の親にする（`GlossaryError(StoreError)`、`reason` は `config`、`items` は空）。`glossary.py` の既存の `raise GlossaryError(...)` は変えない。
- 設定の契約: `ndf-files.json` の `keys` から `document`・`document_dir` を外す。スキーマは `format` の列挙を `json-files` だけにし、必須項目に `format`・`source` を足し、`document`・`document_dir` を消す。旧い形の設定がスキーマに反するようになるので、`ndf check` の設定の検査も `split` を促す。
- 手順書の直し: `glossary-format.md` の設定のテンプレートと文書の説明を新しい形にする。`requirements-design/SKILL.md` の手順 0 は用語集が無いときに `ndf records glossary init` を打つ。`plan-to-spec/SKILL.md` は、用語集を指す先を本体の `README.md` にする。確定仕様化のコマンドと再開の方法は `plan-to-spec/references/excerpt.md` を正本にして書き、`plan-to-spec/SKILL.md` の手順 7 はそれを指す（「確定仕様化の書き戻し」の「手順書に書くこと」）。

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
| `records.args.schema.json` | `glossary init --source x`・`glossary split --to x`・`glossary lint --staged`・`glossary lint --body-only --body-file x`・`glossary lint --body-only --queue-ref r --repo o/r`・`glossary pr-body-guard --repo o/r --pr 1 --head-sha s --head-repo o/r`（`--cwd` なし）・`glossary pr-body-ready --repo o/r --base main` が通る | 引数の無い `glossary init`・`glossary split`・`glossary lint` | 知らない引数（`glossary split --source`）が通らない。`glossary lint --body-only --body-file x --staged` と、`--body-file` の無い `glossary lint --body-only` と、`--pr` の無い `glossary pr-body-guard` が通らない |
| `_glossary_render` | `--check` が、文書をコミットしていない状態で `ok` を返す | — | 旧い形の設定で `legacy_format`。上限超過で `check_failed` |
| `_glossary_decl_files` | `source` から `<source>/**` を返す。`docs/glossary/terms/x/y.json` だけの変更が文書のみの変更になる | `source` が末尾に `/` を持つ。`source` が `docs/glossary[ja]` のとき、`docs/glossary[ja]/terms/x/y.json` が文書になり、`docs/glossaryj/a.py` はコードのまま。`source` が `*`・`?`・`!` を含むときも文字どおりに当たる | 設定が無い・読めない（空） |
