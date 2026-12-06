# #2884: 用語集を 1 語 1 ファイルで保存し、並行の Pull Request が別々の語を足しても衝突しないようにする（実装計画）

受け入れ条件のハッシュ値: #2884=855147c62813

## 関連リンク
- 要求仕様: [issue-2884-requirements.md](./issue-2884-requirements.md)（元の課題は https://github.com/devbasex/ai-plugins/issues/2884 ）。受け入れ条件は番号で指す
- 設計書: [issue-2884-design.md](./issue-2884-design.md)、詳細設計書: [issue-2884-design-detail.md](./issue-2884-design-detail.md)
- モード: `standard`（設定 `.ndf/glossary.json` の形とコマンドのインターフェースが変わる機能追加。設計書と詳細設計書があり、公開インタフェースに触れ、触るファイルが 4 を超えるので、実装計画も省かない）

## 修正対象

詳細設計書の「地図」から引き写した。関数の仕様は詳細設計書の該当する節にある。

| ファイル | 変える中身 |
| --- | --- |
| `plugins/ndf/src/ndf/domains/records/glossary_store.py`（新設） | 本体を読んで辞書にし、語を 1 ファイルずつ書き、名前とパスの規則を持つ |
| `plugins/ndf/src/ndf/domains/records/glossary_migrate.py`（新設） | 用語集を新しく用意し（`init`）、旧い形の本体を新しい形へ移す（`split`） |
| `plugins/ndf/src/ndf/domains/records/glossary.py` | 設定から保存先を求め、文書を `.ndf/glossary-doc/` へ作る（`layout`・`load`・`render` の変更、`legacy_layout`・`doc_dir_items` の新設） |
| `plugins/ndf/src/ndf/domains/records/glossary_decide.py` | 文書の 1 行目にマーカーを置く（`render_files` の変更、定数 `DOC_MARK` の新設） |
| `plugins/ndf/src/ndf/domains/records/spec.py` | 確定仕様化で変わった語のファイルだけを書き戻す（`_glossary`） |
| `plugins/ndf/src/ndf/domains/records/cli.py` | `init`・`split` のサブコマンドを足し、止まった理由を `items` へ並べる |
| `plugins/ndf/src/ndf/domains/records/__init__.py` | モジュールの一覧の行に新設の 2 つを足す |
| `plugins/ndf/src/ndf/checks/words.py` | 禁止語を新しい本体から読み、当てはまるすべての語で代わりを示す |
| `scripts/lib/diff_kinds.py` | 用語集の本体をディレクトリ配下のパターンとして文書に数える（`_glossary_decl_files`） |
| `plugins/ndf/contracts/domains/ndf-files.json`・`plugins/ndf/contracts/schemas/ndf-settings/glossary.schema.json`・`plugins/ndf/docs/contracts/ndf-settings.md`・`plugins/ndf/skills/requirements-design/references/glossary-format.md` | 設定の項目を新しい形にそろえる |
| `plugins/ndf/contracts/schemas/io/records.args.schema.json`・`plugins/ndf/contracts/schemas/io/records.result.schema.json`・`plugins/ndf/docs/contracts/commands.md` | `glossary init`・`glossary split` の引数と、止まったときの `items` の項目を入出力の契約に足す |
| `plugins/ndf/skills/plan-to-spec/SKILL.md`・`plugins/ndf/skills/requirements-design/SKILL.md`・`plugins/ndf/skills/development-workflow/SKILL.md`・`plugins/ndf/skills/development-workflow/references/glossary.md`・`plugins/ndf/src/ndf/checks/README.md` | 手順書の本体のパス・用語集を指す先・文書のファイルの判定の説明・`init` を打つ手順を直す |
| `.ndf/glossary.json`・`.ndf/project.json`・`.github/workflows/glossary.yml`・`.github/workflows/script-structure.yml` | このリポジトリの設定と CI の `source` のパスを直す |
| `docs/glossary/glossary.json`・`docs/glossary.md`・`docs/glossary/`・`docs/specifications/` | 重複 3 組の統合、`split` による移行、確定仕様の参照の書き換え（設計書の決定 6・8） |
| `plugins/ndf/src/ndf/domains/records/glossary_lint.py`（新設）・`plugins/ndf/src/ndf/domains/records/glossary_lint_decide.py`（新設）・`plugins/ndf/src/ndf/domains/records/glossary_pr_body.py`（新設）・`plugins/ndf/src/ndf/adapters/github_queue.py`・`plugins/ndf/src/ndf/ci_queue.py`・`.github/workflows/glossary.yml`・`.github/workflows/glossary-pr-body.yml`（新設）・`.github/workflows/glossary-pr-body-trusted.yml`（新設）・`scripts/required-checks-allow.json` | 足した行と PR の本文の語の検査（`lint`）と、CI からの呼び出し、キューから外す処理、新しいジョブの必須のチェックの宣言（設計書の決定 12） |
| `plugins/ndf/agents/supervisor.md`・`plugins/ndf/agents/worker.md`・`plugins/ndf/skills/design/SKILL.md`・`plugins/ndf/skills/pr/SKILL.md`・`plugins/ndf/skills/issue-plan-strategy/SKILL.md`・`plugins/ndf/skills/deploy/SKILL.md`・`plugins/ndf/skills/cherry-pick-pr/SKILL.md`・`plugins/ndf/skills/cross-review/docs/02-fix-and-rotation.md` | 書く前に用語集を読み、書いた後に `lint` を打つ手順を指す（設計書の決定 11） |

## タスク分解

機能単位で分ける。各タスクは、それだけでテストが通り、終えた後もこのリポジトリの CI が通る大きさにした。旧い形の設定を読まない決定（設計書の決定 7）があるため、読む側の切り替えとこのリポジトリの移行は 1 つのタスクにまとめる。

### Task 1: 1 語 1 意味に反する重複 3 組を、旧い形のまま統合する
- **対象ファイル:** `docs/glossary/glossary.json`、`docs/glossary.md`、`docs/glossary/ndf-parallel.md`
- **変更内容:** 設計書の決定 8 のとおり、`ndf-parallel` の `見守りプロセス`・`回答の返送`・`リリースの提示のリクエスト` の重複を、項目ごとに後ろの行の値を採って 1 行にする（後ろに無い項目だけ前の行の値を採る。`回答の返送` の `code` は引き継ぐ）。旧い形のまま `ndf records glossary render` を打ち、文書をコミットする。統合した後の 1,301 語が、受け入れ条件 3 の比べる前の用語集になる
- **満たす受け入れ条件:** 無し（受け入れ条件 3 と 4 の前提を作る）
- **進め方:** テスト駆動を適用しない。用語集のデータの修正で、`render --check` と `meanings` が通ることと、3 組の重複が無くなったこと（同じコンテキストの同じ語が 0 件）を確かめる

### Task 2: ストアの名前とパスの規則を作る
- **対象ファイル:** `plugins/ndf/src/ndf/domains/records/glossary_store.py`（新設）、`plugins/ndf/src/ndf/domains/records/__init__.py`、`plugins/ndf/tests/domains/records/test_glossary_store.py`（新設）
- **変更内容:** 詳細設計書の「本体の読み書き」のうち、名前とパスの規則を作る。`StoreError`・`is_legacy`・`check_context_id`・`term_key`・`term_filename`・`path_key`・`name_to_term`・`safe_path`・`check_separate` と定数（`DOC_DIR`・`ESCAPED`・`MAX_NAME_BYTES`・`CONTEXT_ID`・`MAX_ID_LENGTH`・`RESERVED_IDS` など）。今の読み書きはまだ呼ばない
- **満たす受け入れ条件:** 2884:2（衝突したファイルの名前から語が読める）
- **進め方:** 詳細設計書の単体テストの観点（`term_filename` の往復・255 バイトの境界・予約デバイス名・`ΐ` と `Ϊ́` のパスのキー・`safe_path` のシンボリックリンク）の失敗するテスト → 通す最小実装 → 整理

### Task 3: ストアの読み書きを作る
- **対象ファイル:** `plugins/ndf/src/ndf/domains/records/glossary_store.py`、`plugins/ndf/tests/domains/records/test_glossary_store.py`
- **変更内容:** 詳細設計書の「本体の読み書き」のうち、`read`・`build_tree`・`format_term`・`write_terms`・`prepare_terms`・`replace_files`・`readme_text`・`tree_digest`・`is_temp`・`sweep_temps` と、内部の `_copy_access`・`_pid_state` を作る。`read` は止まる条件をすべて集めて 1 つの `StoreError` で返す。書き込みは、詳細設計書の `replace_files` のとおりに作る。要点は次の 4 つである（`relay.signals.replace_text` は一時ファイルの名前が長い語で作れないため使わない）
  - 一時ファイルは `tempfile.mkstemp` でなく `os.open(O_CREAT | O_EXCL | O_WRONLY, mode)` で作り、名前を変えるのは `os.replace` で行う。新しいファイルは `mode=0o666` で作り、ふつうに作ったファイルと同じアクセス権にする
  - 既存のファイルを置き換えるときは、`mode=0o600` で作り、本文を書く前に、モードビット・所有者とグループ・ACL を元のファイルにそろえる。ACL は Linux・macOS・Windows のそれぞれで写し（`_copy_access`）、元に ACL が無ければ引き継いだ ACL を外す。そろえられなければ、どのファイルの名前も変えずに止まる
  - `private=True` の書き込み（進行の記録）は、本文を書く前に作成者だけが読めるようにする。Windows では、DACL を作成者だけのものにする
  - 強制終了の残りの一時ファイルは、`_pid_state` が `dead` を返すときだけ消す。Windows では `os.kill` を使わない
- **満たす受け入れ条件:** 2884:5
- **進め方:** `read` の止まる条件の各行（`A.json` と `%41.json`・`API` と `api`・NFC でない `term`・対応するコンテキストの無い語）と、`write_terms` が自分自身を重なりに数えないこと・255 バイトちょうどの名前の語を書けること・NFD の名前の語ファイルをその名前のまま書き直すことの失敗するテスト → 通す最小実装 → 整理。アクセス権は、`_copy_access`・`os.chown`・`os.getxattr` などの差し替えで、本文を書く前に写すこと・元に ACL が無ければ外すこと・写せなければ止まることを、同じプロセスの中で確かめる。Windows の DACL と生存の確かめも差し替えで確かめる。実際の ACL での確かめ（Linux・macOS・Windows で各 1 回）は、子のプロセスを起動するので単体テストに入れず、この PR の手動確認で行い、PR 本文に書く

### Task 4: 旧い形から新しい形へ移す `split` を作る
- **対象ファイル:** `plugins/ndf/src/ndf/domains/records/glossary_migrate.py`（新設）、`plugins/ndf/src/ndf/domains/records/glossary.py`（`legacy_layout`・`doc_dir_items` の新設と、`GlossaryError` を `StoreError` の子にする変更）、`plugins/ndf/src/ndf/domains/records/glossary_decide.py`（定数 `DOC_MARK` の新設だけ）、`plugins/ndf/src/ndf/domains/records/cli.py`（`_glossary_split` の新設と `_parser`・`_run`）、`plugins/ndf/src/ndf/domains/records/__init__.py`、`plugins/ndf/contracts/schemas/io/records.args.schema.json`（`glossary split`）、`plugins/ndf/contracts/schemas/io/records.result.schema.json`（`items` の `terms`・`file`・`detail`）、`plugins/ndf/docs/contracts/commands.md`（`ndf check --write-spec` で作り直す）、`plugins/ndf/tests/domains/records/test_glossary_migrate.py`（新設）
- **変更内容:** 詳細設計書の「用語集の準備と移行」のうち、`split` と手順ごとの関数（`_prepare`・`_read_old`・`_missing_files`・`_write_new`・`_tidy_docs`・`_drop_old`・`_rewrite_config`・`_record`・`_log`・`_rollback`）、`SplitOutcome`・`guide_text` を作る。`split` が使う保存先のマーカーの確かめ（`doc_dir_items` と `DOC_MARK`）と、CLI で `StoreError` を `precondition` と `items` に変える処理（`_run`）、`OSError` を `_glossary_split` で受ける処理も、このタスクで作る。後の Task 5 は、これらを `render` から使うだけにする。読む側（`layout`・`load`・`render`）はまだ旧い形のままなので、このタスクの後もこのリポジトリの CI は旧い形で通る。`records` から `project.write.check_ignored` を呼ぶ向きが `ndf check` の規則に通るかを確かめる
- **満たす受け入れ条件:** 2884:4
- **進め方:** 詳細設計書の `split` の単体テストの観点（重複で何も書かない・`kept_modified`・`exists`・`ignored`・`source_changed`・`missing_source`・`not_generated`・手順 4〜7 の途中からの打ち直し）の失敗するテスト → 通す最小実装 → 整理。旧い形の読み込みの経路（`layout`・`load`・`render`）を変えないまま、このタスクだけで CLI の `ndf records glossary split` の成功と停止を試す。確かめることは次の 3 つである
  - 成功したときは、終了コード 0 と `status` の `ok` を確かめる
  - `not_generated`・`duplicate` で止まったときは、終了コード 3 と、項目ごとの理由（`reason`）を持つ `items` を確かめる
  - 成功と停止のどちらの結果 JSON も、`records.result.schema.json` で検証する

### Task 5: 読む側を新しい本体へ切り替え、このリポジトリの用語集を移す
- **対象ファイル:** `plugins/ndf/src/ndf/domains/records/glossary.py`（`layout`・`load`・`render`）、`plugins/ndf/src/ndf/domains/records/glossary_decide.py`（`render_files`）、`plugins/ndf/src/ndf/domains/records/spec.py`（`_glossary`・`commit`）、`plugins/ndf/src/ndf/domains/records/cli.py`（`_glossary_render`・`_spec`）、`plugins/ndf/skills/plan-to-spec/SKILL.md`、`plugins/ndf/skills/plan-to-spec/references/excerpt.md`、`plugins/ndf/skills/development-workflow/SKILL.md`、`plugins/ndf/skills/development-workflow/references/glossary.md`、`plugins/ndf/skills/requirements-design/SKILL.md`（手順 0）、`plugins/ndf/skills/requirements-design/references/glossary-format.md`（設定と用語集の「例」）、`docs/specifications/` の参照を持つファイル、`plugins/ndf/src/ndf/checks/words.py`、`scripts/lib/diff_kinds.py`、`plugins/ndf/contracts/domains/ndf-files.json`、`plugins/ndf/contracts/schemas/ndf-settings/glossary.schema.json`、テスト（`plugins/ndf/tests/domains/records/test_glossary.py`・`test_spec.py`・`plugins/ndf/tests/checks/test_words.py`・`scripts/tests/test_ci_heavy_skip.py`）、`.ndf/glossary.json`、`.ndf/project.json`、`.github/workflows/glossary.yml`、`.github/workflows/script-structure.yml`、`docs/glossary/`・`docs/glossary.md`（`split` が書き換える）
- **変更内容:** 詳細設計書の「文書の作成」「確定仕様化の書き戻し」「禁止語の検査」「エントリポイントと契約」を実装する。続けて、設計書の決定 6 のとおり、このリポジトリで `ndf records glossary split --to docs/glossary` を打ち、`docs/glossary.md` が案内文書になり、旧いコンテキストごとの表 30 本が消え、`kept_modified` が 0 件であることを確かめる。設定の形を切り替える同じタスクで、廃止するキーと消すパスを参照する手順とリンクも新しい形へ直す。切り替えと別のタスクにすると、その間に確定仕様化を行う利用者が、廃止した `document` を引く手順に当たり、確定仕様から消した旧い表を開けなくなるためである。直すのは次の 4 つ
  - `plan-to-spec/SKILL.md` が確定仕様の「用語」の章から指す先を、`document` から本体の `README.md` にする。あわせて、`plan-to-spec/SKILL.md` の手順 7 と、worker が受け取る `plan-to-spec/references/excerpt.md` の 2 か所で、`git add` と `git commit` の両方に `--literal-pathspecs` を付け、`git commit` にも返したパスと索引を渡す。`spec.py` の `commit` の `git add` と `git commit` にも `--literal-pathspecs` を付ける。語ファイルの名前は角括弧を含みうるので、付けないと、Git がパスをパターンとして展開し、同じパターンに一致する別の作業中の語ファイルまでコミットに入れるためである。`git commit` にパスを渡さないと、利用者が別件でステージしていた変更まで入る。語ファイルの名前が角括弧を含みうるようになるのはこのタスクからなので、Task 8 を待たずにここで直す。手順 7 を `-m` と `--include` の 1 回のコマンドに替えるのは Task 8 である
  - `development-workflow/SKILL.md` の文書のファイルの判定の説明を、`source`・`document` から `source` の配下（`<source>/**`）にする
  - 用語集を新しく作る入口を新しい形にする。これまで `requirements-design` の手順 0 は、用語集が無いときに `glossary-format.md` の「例」を手で書いていた。この「例」が旧い形のままだと、Task 5 を取り込んだ後に新しいリポジトリで要求を書き始めた利用者が、手順どおりに作った用語集を旧い形として拒まれ、設計へ進めない。そこで、`glossary-format.md` の「例」を新しい形の設定（`format: json-files`・`source` はディレクトリ）と本体の `README.md`（1 行目にマーカー）に直し、手順 0 もその形を手で書く手順にする。手順 0 を `init` を打つ手順に替えるのは、`init` を作る Task 6 である
  - 確定仕様の中の `docs/glossary/glossary.json` を指す 29 か所を `docs/glossary/` へ、`docs/glossary/<id>.md` を指す 12 か所を `docs/glossary/terms/<id>/` へ直し、プラグインの手順書（`development-workflow/references/glossary.md` など）で消す旧いパスを指すリンクも直す（`docs/glossary.md` を指す 163 か所は案内文書が残るので直さない）。直すファイルは実装で `grep` して列挙する

  受け入れ条件 1・2 の `git merge-tree` のテスト（通常の CI の 5 回）を足し、全コンテキストの 59 組とほかの組は 1 度だけ流して PR 本文に書く。CI の `glossary.yml` のジョブの所要時間を前後で測り、PR 本文に書く
- **満たす受け入れ条件:** 2884:1、2884:2、2884:3、2884:4
- **進め方:** 設計書のテスト設計の表の条件 1〜3 の振る舞いの失敗するテスト → 通す最小実装 → 整理。移行の後に `render --check`・`meanings`・`ndf check` を打って通す。テストにする振る舞いは次のとおり
  - 同じコンテキストと隣り合うコンテキストへの追加が衝突しない
  - `git status --porcelain` が空
  - `API` と `api` が `duplicate`
  - `split` で読み戻した辞書が元と等しい
  - `banned-word` の理由の文が決定 10 の 10 語だけ変わる
  - `spec` の `items[].path` に `.ndf/glossary-doc/` が入らない
  - 新しく作った空のリポジトリで、手順 0 のとおり `glossary-format.md` の「例」を書くと、`render --check` と `ndf check` が通る（手で確かめる）
  - 移行の後、`grep` で確定仕様とプラグインの手順書に `docs/glossary/glossary.json`・`docs/glossary/<id>.md` を指す参照と、`plan-to-spec`・`development-workflow` に設定の `document` を引く手順が 0 件（文言のテストは書かず、手で確かめる）

### Task 6: 用語集を新しく用意する `init` を作る
- **対象ファイル:** `plugins/ndf/src/ndf/domains/records/glossary_migrate.py`（`init`）、`plugins/ndf/src/ndf/domains/records/cli.py`（`_glossary_init` の新設と `_parser`）、`plugins/ndf/contracts/schemas/io/records.args.schema.json`（`glossary init`）、`plugins/ndf/docs/contracts/commands.md`（`ndf check --write-spec` で作り直す）、`plugins/ndf/tests/domains/records/test_glossary_migrate.py`、`plugins/ndf/skills/requirements-design/SKILL.md`（手順 0 で `init` を打つ）
- **変更内容:** 詳細設計書の `init` の事前条件・事後条件と、設計書の入出力のコントラクトの (1)〜(5) を作る。(5) は、何かを書く前に本体の `README.md` が Git の無視の対象でないかを確かめ、無視の対象なら何も書かずに `ignored` で止まる処理である。書く順は本体の `README.md`、設定（最後）。`requirements-design` の手順 0 は、Task 5 で入れた「例」を手で書く手順から、用語集が無いときにこのコマンドを打つ手順に替える
- **満たす受け入れ条件:** 2884:4（新規作成の経路）
- **進め方:** 設計書のテスト設計の「条件 4: 新規作成」「`init` の保全と再開」の失敗するテスト（`README.md` だけの本体を新しいクローンで読む・マーカーの無い `README.md` で `exists`・設定だけある状態から `README.md` を書く・無視の対象の `--source` での新規作成と、`source` が無視の対象の既存の設定からの `README.md` の書き直しの両方で、何も書かずに `ignored` で止まる）→ 通す最小実装 → 整理

### Task 7: 手順書と確定仕様の参照を新しい形へ直す
- **対象ファイル:** `plugins/ndf/docs/contracts/ndf-settings.md`、`plugins/ndf/skills/requirements-design/references/glossary-format.md`、`plugins/ndf/src/ndf/checks/README.md`
- **変更内容:** 設定の項目の説明（`ndf-settings.md`・`checks/README.md`・`glossary-format.md` の項目表）を新しい形にし、利用先のリポジトリが `split` で移す手順を `glossary-format.md` に書く。消すパスと廃止するキーを参照する手順とリンク（`plan-to-spec`・`development-workflow`・確定仕様の参照）と、新しく作る入口（`requirements-design` の手順 0 と `glossary-format.md` の「例」）は、切り替えと同時に直すため Task 5 で直す
- **満たす受け入れ条件:** 2884:4（移す手順が文書にある）
- **進め方:** テスト駆動を適用しない（`.md` の文言を縛るテストは書かない決まり）。書いた手順のコマンドを実際に打って通ることを確かめる

### Task 8: 確定仕様化が途中で止まっても、打ち直してコミットまで続けられるようにする
- **対象ファイル:** `plugins/ndf/src/ndf/domains/records/spec.py`（`_glossary`・`finalize`・`commit` の変更、`SpecOutcome`・`_check_paths`・`lock`・`_read_record`・`_settle`・`drop_record`・`mark_committing`・`_find_done`・`parse_trailers`・`new_op`・`spec_key`・`contents` の新設）、`plugins/ndf/src/ndf/domains/records/cli.py`（`_spec`・`_add_spec`）、`plugins/ndf/contracts/schemas/io/records.args.schema.json`（`spec finalize` の `--include`・`--accept-edited`・`--abandon`）、`plugins/ndf/docs/contracts/commands.md`（`ndf check --write-spec` で作り直す）、`plugins/ndf/skills/plan-to-spec/references/excerpt.md`（確定仕様化の手順の正本）、`plugins/ndf/skills/plan-to-spec/SKILL.md`（手順 7 を抜粋を指す形にする）、`plugins/ndf/tests/domains/records/test_spec.py`
- **変更内容:** 詳細設計書の「確定仕様化の書き戻し」のうち、確定仕様化の記録（`.ndf/glossary-doc/spec.json`）とロックを使う部分を作る。確定仕様化の途中で中断しても、同じコマンドで再開できるようにする。用語集を設定しているプロジェクトでは記録を使い、設定していないプロジェクトでは記録を使わずに、消した設計の扱いだけで再開する。作るのは次の 7 つである
  - 確定仕様化を 1 回のコマンドでコミットまで行う形にする。`finalize` に `--include`（索引など一緒にコミットするファイル）を足し、用語集を設定しているプロジェクトでは `-m` を必須にする。コミットするのは返したパスと `--include` のパスだけで、メッセージに操作の id のトレーラー（`NDF-Spec-Op`）を付ける。手順は `excerpt.md` を正本にし、`SKILL.md` の手順 7 はそれを指す
  - 同じ作業場所の確定仕様化が重ならないよう、`_spec` がロックを取る。ロックのファイルは、保存先の `.gitignore` を書いた後に、確かめてから切り詰めずに開く
  - 語ファイルの名前を変える前に、書く予定の語ファイルのパス・語・元の `pending_source`・この操作が見た本文と書こうとする本文の SHA-256 の並び（`known`）を、記録の `terms` に書く。打ち直したときは、前の実行が書いた語を今の確定仕様の本文で確かめ直し、結果の `items[].path` に含める。2 回止まっても前の実行の分が落ちないよう、記録を書き直すときは前の分と今回の分をまとめる
  - 記録には、操作を見分ける鍵として、確定仕様（`specs`）・消す設計（`removed`）・語の出所の指定（`source_of`）を書き、ほかに `--include` のパスも書く。鍵が今回の引数と違えば、設計の有無を確かめる前に `spec_pending` で止まり、取り消してよいパス（`ours`）と利用者の編集を含むパス（`edited`）を分けて示す
  - 前の実行の後に利用者が編集・削除・改名した語は、計画を立てる前に `spec_edited` で止め、記録を変えない。利用者が差分を確かめて `--accept-edited` で指定した語だけを、編集を含めて計画に入れ、出所は今の確定仕様の本文と `--source-of` で決め直す。名前を変える直前に語ファイルが保存されていれば、上書きせずに `spec_edited` で止まる。`--abandon` で記録だけを消せる
  - 作業場所に無い設計は、`HEAD` で追跡されていれば前の実行が消したものとして許し、削除をコミットに入れる。設計のパスの書き誤りは、語ファイルも記録も書く前に止める
  - 中断で残った記録は、次の `finalize` が、コミットまで済んだか、効果が残っていないかを確かめる。済んだかは、コミットを始めた後の記録（`committing_at`）でだけ確かめる。コミットのメッセージに付けた 4 行のトレーラー（操作の id・引数の鍵・`--include` とその本文のハッシュ・ほかのパスの中身のハッシュ）を持つコミットをメッセージで探し（`git log -1 --grep`）、同じ操作で、コミットする予定だった中身が今の `HEAD` に残っているか（`git status` と中身のハッシュ）で確かめる。コミットに渡したパスの並びと中身のハッシュは、コミットの前に記録の `paths` と `contents` に書く。コミットが成功したら記録を消す。記録を消した後で成功を伝える前に止まったときは、`-m` を付けた打ち直しが、誤りで止まる直前に、今回の引数の鍵でトレーラーを探して同じ確かめを行い、1 回目と同じパス（記録から引き継いだ `--include` を含む）で成功を返す。`-m` の有無は `_spec` が `finalize` へ明示的に渡す。完了を記録に残す方式は、打ち直しと新しい操作を見分ける条件が増えるので採らない

  Task 5 は、すべての語の一時ファイルを書き終えてから、語ファイルを 1 つずつ置き換える形までを作る。一時ファイルの書き込みで失敗すれば、どの語ファイルも変わらない。置き換えの途中で失敗すると、一部の語ファイルだけが新しくなり、その語は `pending_source` が外れているので、打ち直しの計画が選び直さない。Task 8 は、最初の置き換えの前に書く先のパスと本文のハッシュを記録し、打ち直したときに置き換え済みの語のパスも返す。記録を Task 5 から分けたのは、Task 5 の見込みが上限の 1,000 行を超えないようにするためである。Task 5 と Task 8 の間は、置き換えの途中の失敗・強制終了・設計の削除の失敗・コミットの前のセッションの切れ目のときだけ、打ち直しで語ファイルが返らない
- **満たす受け入れ条件:** 2884:3
- **進め方:** 詳細設計書の「確定仕様化の書き戻し」の単体テストの観点の失敗するテスト → 通す最小実装 → 整理。テストにする振る舞いは次のとおり
  - 2 件目の `os.replace` の失敗の後と、3 語で 2 回止めた後の打ち直しで、すべての語のパスが返る
  - 2 つの設計のうち 1 つを消した後の打ち直しと、その打ち直しの途中でもう一度止めた後の打ち直しで、止まらずに完了する。用語集の設定が無いプロジェクトでも同じ
  - 前の実行が消した設計を `--remove` に残して鍵を変えた打ち直しで `spec_pending` になり、`items` の `state` が `ours` と `edited` に分かれる
  - 編集した語で `spec_edited` になり、`--accept-edited` を足した打ち直しで編集を含めて進み、付けない打ち直しでは再び止まる
  - 確定仕様の間で語の説明を移した打ち直しで、前の実行が書いた語の出所が書き直される
  - 記録の中の、割り当てと合わない語ファイルのパスで、開かず Git も起動せずに `invalid_file` になる
  - コミットの後に記録を消す前に止め、リベースしてから同じ引数で打ち直すと、前の実行のコミットが成功として返る。記録を消した後に止め、取り込み先をマージして `HEAD` を進めてから、または別の確定仕様化が同じ索引に行を足した後に、同じ引数で打ち直しても、1 回目と同じコミットとパスが返る。`--include` を省いて打ち直しても、引き継いだ索引を含む同じパスが返る。仕様書に書き足す・変更の無かった確定仕様を替える・`--source-of` を替える・一部を外して `--amend` する・語の出所の変更を後のコミットで取り消すと、前のコミットを成功として返さない
  - 別件でステージした変更と、角括弧のパターンに一致する別の語ファイルが、コミットに入らない

### Task 9: 足した行と PR の本文の語を機械で確かめる `lint` を作る
- **対象ファイル:** `plugins/ndf/src/ndf/domains/records/glossary_lint_decide.py`（新設）、`plugins/ndf/src/ndf/domains/records/glossary_lint.py`（新設）、`plugins/ndf/src/ndf/domains/records/glossary_pr_body.py`（新設）、`plugins/ndf/src/ndf/domains/records/glossary_store.py`（`read_from`・`FsTree`・`IndexTree`）、`plugins/ndf/src/ndf/domains/records/glossary.py`（`layout` と `load` が読み先を受ける形）、`plugins/ndf/src/ndf/checks/words.py`（当て方を移す）、`plugins/ndf/src/ndf/domains/records/cli.py`（`_glossary_lint`・`pr-body-guard`・`pr-body-ready` の新設と `_parser`）、`plugins/ndf/src/ndf/domains/records/__init__.py`、`plugins/ndf/src/ndf/adapters/github_queue.py`（`group_ref` を移す）、`plugins/ndf/src/ndf/ci_queue.py`（`group_ref` を使う）、`plugins/ndf/contracts/schemas/io/records.args.schema.json`（`glossary lint`・`pr-body-guard`・`pr-body-ready`）、`plugins/ndf/contracts/schemas/io/records.result.schema.json`（`items` の `line`）、`plugins/ndf/docs/contracts/commands.md`（`ndf check --write-spec` で作り直す）、`.github/workflows/glossary.yml`、`plugins/ndf/skills/requirements-design/references/glossary-format.md`（「用語チェックの規則」の対象の行）、`plugins/ndf/tests/domains/records/test_glossary_lint.py`（新設）、`plugins/ndf/tests/domains/records/test_glossary_pr_body.py`（新設）、`plugins/ndf/tests/domains/records/test_glossary_store.py`、`plugins/ndf/tests/checks/test_words.py`
- **変更内容:** 詳細設計書の「語の検査」を作る。主な中身は次のとおり
  - 当て方: `words.py` の当て方（`pattern`・`_exempt_from` と、Task 5 で足した `_replacements`・`_choices`）を `glossary_lint_decide.py` へ移し、`words.py` はそこから使う。コードとして検査するファイルは `COMMENT_STYLES`（拡張子）と `SHEBANG_STYLES`（拡張子の無いファイルの shebang）で見分け、ブロックコメントの入れ子と Ruby の `=begin`・`=end` は言語ごとの値で扱う。`glossary-format.md` の「用語チェックの規則」の `deprecated_code` の行とコメントの除き方の行は、拡張子を並べずにこの 2 つの定数を指す形に直す
  - 読む範囲: `lint` は、分岐点から作業場所までで足した行（`git diff --merge-base <base>` に `adapters.git.FIXED_DIFF` と `--find-renames` を付ける。コミットしていない変更も含む）と追跡していないファイル、`--staged` ではインデックスの差分とインデックスの本文、`--body-file` か `--queue-ref` の本文に、`deprecated`・`unregistered`・`deprecated_code` を当てる。`--staged` では、当てる規則（`.ndf/glossary.json` と本体の語ファイル）もインデックスから、一時ファイルへ書き出さずに `IndexTree` で読む。ファイルの種別もインデックスのモードで決め、作業場所の状態は使わない
  - CI: `glossary.yml` に足した行の `lint` のステップを足し、`edited` は足さない。`glossary.yml` は PR の側の NDF で打つので、この単位の PR の中で動く。キューの一時のブランチの名前の解析は `github_queue.group_ref` に移して `ci_queue` と共有する
  - 本文の検査の入口: `lint --body-only` の `--body-file`（PR の出来事の本文）と `--queue-ref`（キューの項目の PR の本文を API で読む）をこの単位で作り、単体テストで確かめる。本文の検査のワークフローはこの単位では置かず、Task 11 で置く。本文のワークフローは、PR の側でなく取り込み先の NDF で `lint` を打つ（詳細設計書の「CI への組み込み」の「検査のコードと規則の採用元」）。この単位の PR の取り込み先（スプリントのブランチ）にはまだ `lint` が無いので、ここで置くと、違反の無い本文でも引数の解析で落ち、本文の違反を見つけたかを確かめられないためである
  - キューから外す命令: 信頼できるワークフローが打つ `pr-body-guard` を作る。PR の HEAD とリポジトリの一致・キューの項目の照会・今の本文の読み直しを確かめ、項目が入れ替わっていないときだけ外す（設計書の決定 12）。ワークフロー `glossary-pr-body-trusted.yml` は Task 11 で置く
  - 必須に加えてよいかの判定: `pr-body-ready` を作る。宛先のブランチへの開いている PR を全ページ読み、最新のコミットに `glossary-pr-body` の完了した結果が無い PR を `items` に並べて `check_failed` を返す。無ければ `ok` を返す。PR にも結果にも書き込まない（詳細設計書の「CI への組み込み」の「導入の段取り」）。必須に加える前に開いている PR へ結果を付ける専用の処理（`pr-body-backfill`）は作らない
  - 測ること（この単位の PR で）: `glossary.yml` の所要時間の前後と、`--staged` で本体を `cat-file` から読む時間を、この単位の PR の本文に書く。本文のジョブの所要時間と増える回数は、ワークフローを置く Task 11 で測る

- **満たす受け入れ条件:** 2884:7、2884:3（当て方を移した後も禁止語の検査の結果が同じ）
- **進め方:** 詳細設計書の「語の検査」の単体テストの観点の失敗するテスト（一部だけステージしたファイルの `--staged`、ステージしていない用語集の変更を規則に入れない `--staged`、ステージした後に作業場所だけをシンボリックリンクにしたファイル、ステージしていない改名、`.swift`・`.kt` の識別子、Kotlin・Rust の入れ子のブロックコメント、Ruby の `=begin`・`=end`、拡張子の無い shebang のシェルのスクリプト、`--body-only` の本文の指定が無いときと `--staged` と同時のときの `invalid`（CLI と `records.args.schema.json` の両方）、`group_ref`・`pr_body_guard`・`pr_body_ready` を含む） → 通す最小実装 → 整理。`test_words.py` と、`ci_queue` の既存のテストが、移した後もそのまま通ることを先に確かめてから移す

### Task 10: 書く前に用語集を読み、書いた後に `lint` を打つ手順を入口に置く
- **対象ファイル:** `plugins/ndf/skills/requirements-design/references/glossary-format.md`（新しい節「書く前に読む・書いた後に確かめる」と「用語チェックの規則」の前置き）、`plugins/ndf/skills/requirements-design/SKILL.md`（手順 0 と 3b）、`plugins/ndf/skills/design/SKILL.md`（手順 0 と書いた後の突き合わせ）、`plugins/ndf/skills/plan-to-spec/SKILL.md`、`plugins/ndf/skills/pr/SKILL.md`（手順 2 と 4）、`plugins/ndf/skills/issue-plan-strategy/SKILL.md`（Step 3・4・8）、`plugins/ndf/skills/deploy/SKILL.md`、`plugins/ndf/skills/cherry-pick-pr/SKILL.md`、`plugins/ndf/skills/cross-review/docs/02-fix-and-rotation.md`、`plugins/ndf/contracts/templates/parts/steps.json`・`plugins/ndf/contracts/templates/pr.json`・`plugins/ndf/contracts/templates/plan-to-spec.json`（工程が本文を作って送る入口）、`plugins/ndf/agents/supervisor.md`、`plugins/ndf/agents/worker.md`、`plugins/ndf/src/ndf/domains/crossreview/fixer.py`（修正担当の起動指示の `_fix_prompt`）
- **変更内容:** 詳細設計書の「用語集を読む手順」のとおり、手順を `glossary-format.md` の 1 か所に書き、Skill と supervisor・worker の定義と `cross-review` の修正担当の起動指示は、そこを指す 1 行だけにする。`pr` の Skill の手順 2 には、ステージする対象が決まった後、`git commit` の前に `lint --base <宛て先> --staged` を打つ 1 行を置く。手順 4 には、本文を書く直前にこの節の 1〜3 を指す 1 行と、`gh pr create`・`gh pr edit` へ渡す前に本文のファイルを `lint --body-only --body-file` に渡す 1 行を置く。PR を自分で作るほかの Skill（`issue-plan-strategy`・`deploy`・`cherry-pick-pr`・`cross-review` の出し直し）にも、PR を作る手順の直前に手順 4 と同じ 2 行を置き、本文を `--body` に直接渡している箇所は `--body-file` で渡す形に直す。これらの Skill は Codex にも配られ、supervisor・worker の定義を通らずに直接使われるためである。工程のテンプレートが本文を作って送る入口（`steps.json` の共通の PR の作成・`pr.json`・`plan-to-spec.json`）には、送る本文を `lint --body-only` で検査し、違反なら結果を返して止まる手順を置く（`--fill` の経路は PR を作った直後に検査する）。書く前の手順（`render` と読む）は `requirements-design` と `design` の手順 0 に、書いた後の手順（`lint` と、コミットの直前の `lint --staged`）は書いた後の位置に分けて置く。`_fix_prompt` は、NDF のインストール先から求めた手順書の絶対パスと、PR の取り込み先を起動指示に書き、コミットの前に `git fetch origin <取り込み先>` の後で `lint --staged --base origin/<取り込み先>` を打たせる。`pr` の手順 2 も `--base origin/<宛て先>` を渡す。手順 0 の `render --check` は `render` に替え、同じ作業で `render` を 2 回打たない。自己点検で照らしていた手順は、`lint` を打つ手順に替える
- **満たす受け入れ条件:** 2884:6、2884:7（すべてのモードの作業が書いた後に `lint` を打つ）
- **進め方:** テスト駆動を適用しない（`.md` の文言を縛るテストは書かない決まり）。`_fix_prompt` に 1 行を足す変更は、起動指示の文字列を縛るテストを書かず、詳細設計書の「確かめ方」の 5 つ（新しい作業場所での読み込みと `lint` の直し、読めないときの停止、Codex から `pr` の Skill を直接使う経路、Codex から `issue-plan-strategy` で Draft PR を作る経路、修正担当の経路）を `claude -p` の stream-json の記録（Codex の経路は `codex exec --json` の記録）で 1 度ずつ確かめ、修正担当の経路は NDF のソースを置かない利用先を模した作業場所で確かめ、結果を PR 本文に書く

### Task 11: PR の本文の検査のワークフローを置き、必須に加える段取りを整える
- **対象ファイル:** `.github/workflows/glossary-pr-body.yml`（新設）、`.github/workflows/glossary-pr-body-trusted.yml`（新設）、`scripts/required-checks-allow.json`（本文のジョブの宣言）、`plugins/ndf/skills/requirements-design/references/glossary-format.md`（利用先の CI の設定例と確かめる手順）
- **変更内容:** Task 9 がスプリントのブランチへ取り込まれた後に、詳細設計書の「CI への組み込み」の 2 つのワークフローを置く。本文のジョブは取り込み先の NDF で `lint` を打つので、取り込み先に `lint` と `pr-body-guard` がそろってから置く順序にした。主な中身は次のとおり
  - CI: 本文の検査は新設の `glossary-pr-body.yml`（`opened`・`synchronize`・`reopened`・`edited` と `merge_group`）で `lint --body-only` だけを打つ。PR の出来事では本文を環境変数からファイルへ書いて渡し、`merge_group` では `--queue-ref` で、その時点の PR の本文を API で読む。権限は `contents: read` と `pull-requests: read` だけにする
  - 信頼できるワークフロー: PR を書き換える操作は、取り込み先のコードだけを動かす `glossary-pr-body-trusted.yml` に置く。fork からの PR では、PR の側の実行が書き込めないためである。`workflow_run` で、本文の検査が違反で落ちた PR を `pr-body-guard` がキューから外す
  - 必須のチェックの宣言: `scripts/required-checks-allow.json` に、`glossary-pr-body` を `awaiting` に理由とともに登録する。登録しないと、`main` 宛てのスプリントの PR が `required-checks-check` の「未登録」で落ち、マージできないためである。`glossary-pr-body-trusted.yml` は PR の出来事で起動しないので登録しない
  - 利用先の手順: `glossary-format.md` に、利用先が置く CI の設定例を 1 か所にまとめる。置くワークフローの一覧（`glossary.yml` に当たる差分の検査は必須、`glossary-pr-body.yml` に当たる本文の検査は必須、信頼できるワークフローはキューから外すために置き、必須にはしない）、起動の出来事と権限の分け方、検査のコードを取り込み先か固定したバージョンから取ること、必須に加える前提、置いた後に試しの PR で本文の検査が落ちることを確かめる手順を書く。必須に加える前提は、マージキューを使う宛先と使わない宛先に分けて書く（詳細設計書の「CI への組み込み」の「宛先ごとの前提」）。設計書の決定 12 はここを指す
  - 測ること（この単位の PR で）: 本文のジョブの所要時間と、詳細設計書の「CI への組み込み」の取り方で数えた直近 30 件の PR の CI の実行と API の呼び出しの増える回数（実測と推定を分ける）を、この単位の PR の本文に書く。その PR 自身の本文に廃止した語を書いて、本文のジョブが落ちることも確かめる。`pull_request` のワークフローは宛先がスプリントのブランチでも動き、取り込み先には Task 9 の `lint` があるので、この時点で確かめられる

  `main` に届いた後の作業（この単位の PR の完了の後）: 信頼できるワークフローと必須のチェックは、既定のブランチ `main` にワークフローが届くまで動かせない。`workflow_run` は既定のブランチのワークフローしか動かさず、必須のチェックの対象も `main` 宛ての PR だからである。そこで、次の作業は、スプリントの PR が `main` へマージされた後に、`scripts/required-checks-allow.json` の `awaiting` から `glossary-pr-body` を外す `main` 宛ての PR（以下「導入の PR」）と組で行い、結果は導入の PR の本文に書く。必須に加えるのはリポジトリの設定の変更なので、Task 11 の PR の承認のときに利用者の承認を取る。結果の無い PR の作者にも導入する人にも、push や題・本文の編集を求めない
  1. `main` のキューのグループの方式が `ALLGREEN` であることを確かめる
  2. `ndf records glossary pr-body-ready --repo devbasex/ai-plugins --base main` を打つ。`check_failed` なら必須に加えず、並んだ PR を導入の PR の本文に書いて待つ。ワークフローが `main` に届いた後は、新しく開いた PR と、push・題や本文の編集があった PR に、通常の本文のジョブが結果を付ける。結果の無い PR は、届いた時点で開いていて、その後に出来事の無い PR だけなので、増えない。待つ間は、導入の作業を受け持つ側が、ほかの作業の区切りごとに打ち直す
  3. `ok` になったら必須のチェックに加え、加えた直後にもう一度打つ。この間に終わっていなかった実行が取り消されるなどで `check_failed` になれば、必須から外して 2 へ戻る
  4. 導入の PR で `awaiting` から `glossary-pr-body` を外す（`required-checks-check` の「追加済み」の知らせに従う）
  5. 詳細設計書の「CI への組み込み」の「導入の後の確かめ」（本文を直さずに push した PR の取り込みと、検証用の取り込み先での本文を読む前と後の編集）を行う。検証用のルールセットと環境の追加と削除、信頼できるワークフローを一時的に止めて戻すことも、利用者の承認を得てから行う
- **満たす受け入れ条件:** 2884:7
- **進め方:** テスト駆動を適用しない（ワークフローの定義と手順書の変更で、打つ命令は Task 9 の単体テストで確かめた）。この単位の PR で、本文に廃止した語を書いた試しの編集をして、本文のジョブが落ちることを 1 度確かめ、本文を戻す

### 見込みの行数の数え方

見込みの行数には、`split` と `render` が作り直す `docs/glossary/**` と `docs/glossary.md` を数えない（約 1,330 の語ファイルとコンテキストのファイルの追加と、旧い本体と旧い文書 31 本の削除）。数え方は `git diff --shortstat <ベース>...HEAD -- . ':(exclude)docs/glossary/**' ':(exclude)docs/glossary.md' ':(exclude)uv.lock'` である。Task 1 の旧い本体の手の修正（約 30 行）は除くパスに含まれるが、見込みには入れた。

## レビューの単位
（`ndf plan units render` が単位のファイルから表を作る。手で書かない）

| 単位 | 含むタスク | 満たす受け入れ条件 | 見込みの差分の行数 | 実行順 | 先に要る単位 | マージの順 | 実際の行数 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 重複の統合 | Task 1 | 無し | 30 | 1 | 無し | 1 |  |
| ストアの名前とパスの規則 | Task 2 | 2884:2 | 350 | 1 | 無し | 2 |  |
| ストアの読み書き | Task 3 | 2884:5 | 650 | 2 | ストアの名前とパスの規則（読み書きが名前とパスの規則を使い、同じ新設のファイルとテストファイルに積む） | 3 |  |
| split による移行 | Task 4 | 2884:4 | 870 | 3 | ストアの読み書き（split が build_tree・read・tree_digest で新しい本体を組んで確かめる） | 4 |  |
| 読む側の切り替えとこのリポジトリの移行 | Task 5 | 2884:1・2884:2・2884:3・2884:4 | 990 | 4 | split による移行（このリポジトリの用語集を split で移し、読む側がストアの read を使う）、重複の統合（重複が残ると split が duplicate で止まる。同じ旧い本体と旧い文書を触る） | 5 |  |
| init による新規作成 | Task 6 | 2884:4 | 250 | 5 | 読む側の切り替えとこのリポジトリの移行（init が書く新しい形の設定は、読む側を切り替えた後でないと render と ndf check が読めない。cli.py の _parser も split の単位から続けて触る） | 6 |  |
| 手順書と参照の書き換え | Task 7 | 2884:4 | 100 | 5 | 読む側の切り替えとこのリポジトリの移行（手順書が説明する設定の形と移す手順が、読む側の切り替えの後の形にそろう） | 7 |  |
| 確定仕様化の打ち直しの記録 | Task 8 | 2884:3 | 750 | 6 | 読む側の切り替えとこのリポジトリの移行（記録を足す spec.py の書き戻しは、読む側の切り替えで新しい形の書き込み（write_terms）に替わる。同じ spec.py と test_spec.py を続けて触る）、init による新規作成（spec finalize の --include を足す records.args.schema.json と、作り直す commands.md を、init の単位から続けて触る） | 8 |  |
| 語の機械検査 | Task 9 | 2884:3・2884:7 | 840 | 7 | 読む側の切り替えとこのリポジトリの移行（lint は新しい形の本体をストアで読み、words.py の当て方を Task 5 の形から移す）、確定仕様化の打ち直しの記録（cli.py の _parser と、records.args.schema.json・commands.md を続けて触る）、手順書と参照の書き換え（利用先の CI の設定例を、同じ glossary-format.md に続けて書く） | 9 |  |
| 書く前に読む手順 | Task 10 | 2884:6・2884:7 | 220 | 8 | 語の機械検査（手順が書いた後に打つ lint のコマンドを指す） | 10 |  |
| 本文の検査のワークフロー | Task 11 | 2884:7 | 220 | 9 | 語の機械検査（本文のジョブが取り込み先の NDF で lint と pr-body-guard を打つので、それらが取り込まれた後に置く）、書く前に読む手順（利用先の CI の設定例を、同じ glossary-format.md に続けて書く） | 11 |  |

## 並列と直列
（同じく `render` が作る）

| 実行順 | この実行順の単位 | 並列に流れる単位（依存が無く、触るファイルが重ならない） | 直列に残す依存と理由 |
| --- | --- | --- | --- |
| 1 | 重複の統合、ストアの名前とパスの規則 | 重複の統合: ストアの名前とパスの規則、ストアの読み書き、split による移行<br>ストアの名前とパスの規則: 重複の統合 | 無し |
| 2 | ストアの読み書き | ストアの読み書き: 重複の統合 | ストアの名前とパスの規則 → ストアの読み書き: 読み書きが名前とパスの規則を使い、同じ新設のファイルとテストファイルに積む |
| 3 | split による移行 | split による移行: 重複の統合 | ストアの読み書き → split による移行: split が build_tree・read・tree_digest で新しい本体を組んで確かめる |
| 4 | 読む側の切り替えとこのリポジトリの移行 | 読む側の切り替えとこのリポジトリの移行: 無し | split による移行 → 読む側の切り替えとこのリポジトリの移行: このリポジトリの用語集を split で移し、読む側がストアの read を使う<br>重複の統合 → 読む側の切り替えとこのリポジトリの移行: 重複が残ると split が duplicate で止まる。同じ旧い本体と旧い文書を触る |
| 5 | init による新規作成、手順書と参照の書き換え | init による新規作成: 手順書と参照の書き換え<br>手順書と参照の書き換え: init による新規作成、確定仕様化の打ち直しの記録 | 読む側の切り替えとこのリポジトリの移行 → init による新規作成: init が書く新しい形の設定は、読む側を切り替えた後でないと render と ndf check が読めない。cli.py の _parser も split の単位から続けて触る<br>読む側の切り替えとこのリポジトリの移行 → 手順書と参照の書き換え: 手順書が説明する設定の形と移す手順が、読む側の切り替えの後の形にそろう |
| 6 | 確定仕様化の打ち直しの記録 | 確定仕様化の打ち直しの記録: 手順書と参照の書き換え | 読む側の切り替えとこのリポジトリの移行 → 確定仕様化の打ち直しの記録: 記録を足す spec.py の書き戻しは、読む側の切り替えで新しい形の書き込み（write_terms）に替わる。同じ spec.py と test_spec.py を続けて触る<br>init による新規作成 → 確定仕様化の打ち直しの記録: spec finalize の --include を足す records.args.schema.json と、作り直す commands.md を、init の単位から続けて触る |
| 7 | 語の機械検査 | 語の機械検査: 無し | 読む側の切り替えとこのリポジトリの移行 → 語の機械検査: lint は新しい形の本体をストアで読み、words.py の当て方を Task 5 の形から移す<br>確定仕様化の打ち直しの記録 → 語の機械検査: cli.py の _parser と、records.args.schema.json・commands.md を続けて触る<br>手順書と参照の書き換え → 語の機械検査: 利用先の CI の設定例を、同じ glossary-format.md に続けて書く |
| 8 | 書く前に読む手順 | 書く前に読む手順: 無し | 語の機械検査 → 書く前に読む手順: 手順が書いた後に打つ lint のコマンドを指す |
| 9 | 本文の検査のワークフロー | 本文の検査のワークフロー: 無し | 語の機械検査 → 本文の検査のワークフロー: 本文のジョブが取り込み先の NDF で lint と pr-body-guard を打つので、それらが取り込まれた後に置く<br>書く前に読む手順 → 本文の検査のワークフロー: 利用先の CI の設定例を、同じ glossary-format.md に続けて書く |

## リファクタリングの時機

| 時機 | 対象 | 理由 |
| --- | --- | --- |
| 実装の前（プレリファクタリング） | しない | 触るファイルの行数は `cli.py` が 832、`words.py` が 159、`glossary_decide.py` が 172、`spec.py` が 88、`glossary.py` が 78 で、大きいのは `cli.py` だけである。`cli.py` を触るタスクは 8 つのうち 4 つ（Task 4・5・6・8）で、どれも口の登録と例外の受けだけを足し、処理は新設の `glossary_migrate.py` に置く。覆うテストは `test_glossary.py` が 12 件、`test_spec.py` が 14 件、`test_words.py` が 12 件ある |
| 実装の中 | 各タスクで行う | `tdd-cycle` のリファクタリングのステップ |
| スプリントの終わり（cross-refactoring） | `glossary_store.py` と `glossary_migrate.py` と `glossary.py` のファイルの書き込みとマーカーの確かめ | 3 つの単位（ストアの読み書き・`split`・読む側の切り替え）が、一時ファイル経由の書き込みと、`.ndf/glossary-doc/` のマーカーの確かめを別々に持ちうるため |

## リスクと対処

| リスク | 対処 |
| --- | --- |
| 5 つの単位（ストアの読み書き 650 行・split による移行 870 行・読む側の切り替えとこのリポジトリの移行 990 行・確定仕様化の打ち直しの記録 750 行・語の機械検査 840 行）が、レビューの目安の 400 行を超える（上限の 1,000 行は下回る） | 確定仕様化の打ち直しの記録は、ロック・記録の読み書き・済んだ記録の片付け・打ち直しの振り分けが、確定仕様化の 1 つの流れの中で互いの状態を前提にするので、分けると途中の単位で再開が中途半端に動く。ストアの読み書きは、アクセス権を環境ごとにそろえる処理が増えたが、`replace_files` の中に閉じるので分けない。読む側の切り替えは、旧い形を読まない決定（決定 7）のため、このリポジトリの移行と分けると間の単位で CI が落ちる。廃止するキーと消すパスを参照する手順書と確定仕様の参照も、同じ理由で切り替えと同じ Task 5 に置いた。生成するファイルを見込みから除き、`init` は Task 6、設定のテンプレートと移す手順の説明は Task 7 へ分けた。`split` の単位には、`split` が使うマーカーの確かめと CLI の停止の結果の変換を含めたので、単独でレビューと CLI の試しができる。`split` は 7 つの手順と打ち直しの扱いが 1 つの関数の流れにまとまり、分けると単独で動かない。語の機械検査は、当て方の移動と差分の読み取りと CI のステップが、同じ `lint` の結果を前提にするので分けない。本文の検査のワークフローは、取り込み先の `lint` を打つので、Task 11 の別の単位にして後に置いた。書く前に読む手順（Task 10）は手順書だけなので別の単位にした。承認の後は分け直さないので、設計 Pull Request のレビューで見込みを確かめ、超えそうなら承認の前に分ける |
| 移行の単位のマージ時点で、旧い本体を触る未マージの Pull Request が 1 回衝突する | 設計書の「影響と危険」のとおり、マージの時期は並行開発の計画を立てる側が、並行の設計 Pull Request の少ない時点を選ぶ |
| `lint` が既存の PR で誤って落ちる（止めすぎる） | 足した行だけを見て、今の規則の除き方をそのまま使う。Task 9 の PR で、直近の main の PR の差分と本文に当てて、当たりが本当の誤りだけかを確かめ、結果を PR 本文に書く。外すべき文書が見つかれば `check.banned.exclude` に足す |
| `records` から `project` を呼ぶ向きが `ndf check` の依存の規則で止まる | Task 4 で確かめ、止まれば詳細設計書の「既存の部品の再利用」の結果を直して、同じ責務の補助を `records` の中に置く |
| macOS の NFD と `str.casefold` の対応表は確かめていない | 設計書の「未確認のまま残ること」のとおり、Task 5 の Pull Request で macOS の CI か実機で確かめ、HFS Plus の対応表と突き合わせる |

## 切り戻し手順
- Task 1〜4・6〜11 は、単位の Pull Request を `revert` すれば戻せる。ただし Task 9 を戻すときは、Task 10 と Task 11 を先に `revert` するか、同じ切り戻しの Pull Request に含める。Task 10 の手順は Task 9 の `lint` を書いた後の必須の手順として呼び、Task 11 のワークフローは Task 9 の `lint` と `pr-body-guard` を打つので、Task 9 だけを戻すと無いコマンドを呼んで止まるためである
- Task 11 を戻すときは、`revert` の Pull Request を作る前に、`glossary-pr-body` を必須のチェックから外す。外さずに戻すと、ワークフローが消えて結果が届かず、切り戻しの Pull Request を含むすべての Pull Request が、マージキューに入れずに待ち続けるためである。ワークフロー（`.github/workflows/glossary-pr-body.yml`・`.github/workflows/glossary-pr-body-trusted.yml`）と、`scripts/required-checks-allow.json` の `glossary-pr-body` の宣言は、同じ切り戻しの Pull Request で一緒に消す。片方だけを残すと、`required-checks-check` が知らない名前の宣言か「未登録」のジョブで落ちるためである。順序は次のとおり
  1. 必須のチェックから外すことを、切り戻しの理由とともに利用者に示して承認を取る（リポジトリの設定の変更のため）
  2. 承認の後、ブランチの保護かルールセットの必須のチェックから `glossary-pr-body` を外し、外れたことを設定の画面か API で確かめる
  3. Task 11 の `revert` の Pull Request を作る（Task 9 も戻すときは、Task 10 と Task 9 の `revert` も同じ Pull Request に含める）。`revert` で 2 つのワークフローと、Task 11 が足した宣言が消えることを確かめる。必須に加えた後に `awaiting` から `glossary-pr-body` を外していれば、その宣言は既に無く、`revert` が宣言のファイルで衝突しうる。衝突したら、`glossary-pr-body` の行を消す側で解く
  4. マージする
- Task 9〜11 が入った後に Task 5 を戻すときは、下の手順の 2 で、Task 11・10・9 を先に（上の順序で、必須のチェックを外してから）`revert` する。`lint` は新しい形の本体をストアで読むので、旧い形に戻した後は読めずに止まるためである
- Task 5 は、`revert` するだけでは切り戻せない。移行の後には、語の追加だけでなく、既存の語の意味や出所（`source`）の更新、語やコンテキストの削除と改名も起きうる。`revert` だけでは、これらが移行の時点の値に戻り、消した語が旧い用語集に復活する。さらに、Task 5 が足した語ファイルを後から直していると、取り消し側の削除と今の側の編集が衝突し、`revert` が止まる。そこで、今の用語集を退避し、切り戻しの作業ブランチで旧い形を戻してから、退避した用語集の変更を旧い本体へ移し、確かめてからまとめてコミットする
  1. `main` から切り戻しの作業ブランチを作る
  2. Task 6〜11 が入っていれば、マージと逆の順に先に `revert` する。どれも新しい形の設定と書き込み（`init` が書く設定・`glossary-format.md` の説明・確定仕様化の記録・ストアで読む `lint` とそれを呼ぶ手順）に依存し、旧い形の読み込みと合わないためである。Task 11 を戻す前には、上のとおり必須のチェックを承認を得て外す
  3. 今の用語集を退避する。新しい本体のディレクトリ（`docs/glossary/contexts`・`docs/glossary/terms`）を作業場所の外へ写す。続けて `git diff --name-status -M <Task 5 のコミット> HEAD -- docs/glossary/contexts docs/glossary/terms` で、移行の後に足した（`A`）・直した（`M`）・消した（`D`）・改名した（`R`）コンテキストと語のファイルを列挙し、写しと一緒に残す
  4. `git revert --no-commit <Task 5 のコミット>` で Task 5 を取り消す（マージのコミットなら `-m 1` を付ける）。旧い形に依存する設定（`.ndf/glossary.json`・`.ndf/project.json`・CI のワークフロー）と手順書も、読み込み側と一緒に旧い形へ戻る
  5. 衝突したら、場所ごとに次のとおり解く。どちらの内容を残すかで迷わないよう、語の内容は手順 3 の退避から手順 6 で移すことにし、ここでは旧い形の状態を作ることだけを考える
     - `docs/glossary/contexts/`・`docs/glossary/terms/` の下のファイル: 旧い形には無いファイルなので、`git rm` で消す（中身は手順 3 で退避済み）
     - それ以外のファイル（設定・手順書・確定仕様）: 移行の後に直した内容が旧い形の読み込みと関係しなければ今の側を、旧い形の設定や旧いパスを指す箇所は取り消し側（旧い形）を残す
  6. 手順 3 で列挙した変更を、旧い本体 `docs/glossary/glossary.json` へ移す
     - 足した語とコンテキストは足し、消した語とコンテキストは消す。直した語は、退避したファイルの値で項目を置き換える
     - 語の改名（同じコンテキストの中でファイルの名前が変わった）は、元の名前の語を消して、新しい名前の語を足す
     - コンテキストの改名（`contexts/<id>.json` の名前が変わった）は、旧い本体の `contexts` の `id` を新しい id に直し、そのコンテキストに属するすべての語の `context` も新しい id に直す
     - コンテキストの間を移した語（`terms/<元の id>/` から `terms/<別の id>/` へ移った語）は、その語の `context` を移した先の id に直す
  7. 旧い形のまま `ndf records glossary render` を打って旧い文書を作り直し、`render --check`・`meanings`・`ndf check` が通ることと、手順 3 の一覧のすべてが旧い本体に反映されたことを確かめる。旧い本体のどの語の `context` も、`contexts` にある id を指すことも確かめる
  8. 確かめた後、衝突の有無にかかわらず、`docs/glossary/contexts/` と `docs/glossary/terms/` を作業ブランチから丸ごと取り除く（`git rm -r`）。`revert` は Task 5 が足したファイルだけを消すので、Task 5 の後に足した語やコンテキストのファイルは、衝突せずに残る（[Git の `revert` の説明](https://git-scm.com/docs/git-revert#_description)）。残すと、同じ語が新旧どちらの形にもあり、旧い形で意味を直した後にもう一度移行すると `split` が `exists` で止まる。中身は手順 3 で退避し、手順 6 で旧い本体へ移し済みである
  9. 取り消しと手順 6〜8 の変更を、1 つのコミットにまとめて Pull Request にする

## 完了の定義
- [ ] 受け入れ条件 1〜7 をすべて満たし、条件ごとに検証手段と結果が対応している。条件 6 は詳細設計書の「確かめ方」の 5 つの経路（新しい作業場所・読めないとき・Codex から `pr` の Skill・Codex から `issue-plan-strategy`・修正担当）の記録、条件 7 は `test_glossary_lint.py` の結果と、本文のジョブと足した行のジョブがそれぞれ試しの PR で落ちたことを対応させる
- [ ] Task 2〜6・8・9 が変更・追加したテストの CI の結果を、実行する場所ごとに確かめ、チェック名と結論を記録する。`.github/workflows/pytest.yml` は、分けたジョブ（`pytest (n/6)`）の中で、根の pytest（ステップ「根のテスト」）と `plugins/ndf` の pytest（ステップ「NDF のテスト」）を別々のステップで実行する
  - NDF 側（ステップ「NDF のテスト」）: `test_glossary_store.py`・`test_glossary_migrate.py`・`test_glossary.py`・`test_spec.py`・`test_words.py`・`test_glossary_lint.py`
  - 根の側（ステップ「根のテスト」）: `scripts/tests/test_ci_heavy_skip.py`（新しい用語集のパスを文書として数える退行テスト）
- [ ] CI の `glossary.yml` と `script-structure.yml` のジョブが通る
- [ ] Task 5 の Pull Request 本文に、全コンテキストの 59 組の `git merge-tree` の結果、1 度だけ確かめた組の結果、`glossary.yml` の所要時間の前後を書いた
- [ ] Task 9 の単位の Pull Request 本文に、`glossary.yml` の所要時間の前後と、`--staged` の読み込みの時間と、直近の PR に当てた結果を書いた
- [ ] Task 11 の単位の Pull Request 本文に、本文のジョブの所要時間と、増える回数（実測と推定を分けたもの）と、その PR 自身で本文のジョブが落ちたことを書いた
- [ ] スプリントの PR が `main` にマージされた後、導入の PR の本文に、必須に加える前と加えた直後の `pr-body-ready` の結果と、必須に加えた後に本文を直さずに push した PR が取り込めた結果と、検証用の取り込み先で本文を読む前と後に本文を直した PR（fork からと同じリポジトリから）の結果を書いた。この項目は Task 11 の単位の完了ではなく、スプリントの完了の後の導入の作業の完了で確かめる
- [ ] Task 10 の Pull Request 本文に、`claude -p` の記録で書く前の読み込みと止まる振る舞いを確かめた結果を書いた
- [ ] Task 10 の Pull Request 本文に、Codex から `pr` の Skill を直接使う経路と `issue-plan-strategy` で Draft PR を作る経路の `codex exec --json` の記録で、書く前の `render` と読み込み、コミットの前の `lint --staged`（`pr` の経路）、送る前の `lint --body-only` を確かめた結果を書いた
- [ ] リポジトリの根で `bash scripts/check-lint.sh` が通る
