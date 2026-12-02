# #2884: 用語集を 1 語 1 ファイルで保存し、並行の Pull Request が別々の語を足しても衝突しないようにする（実装計画）

受け入れ条件のハッシュ値: #2884=88e0413f8cbf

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
- **変更内容:** 詳細設計書の「本体の読み書き」のうち、`read`・`build_tree`・`format_term`・`write_term`・`readme_text`・`tree_digest`・`is_temp`・`sweep_temps` を作る。`read` は止まる条件をすべて集めて 1 つの `StoreError` で返す。書き込みは `relay.signals.replace_text` を使い、`records` から `relay` を呼ぶ向きが `ndf check` の規則に通るかをこのタスクで確かめる
- **満たす受け入れ条件:** 2884:5
- **進め方:** `read` の止まる条件の各行（`A.json` と `%41.json`・`API` と `api`・NFC でない `term`・対応するコンテキストの無い語）と、`write_term` が自分自身を重なりに数えないことの失敗するテスト → 通す最小実装 → 整理

### Task 4: 旧い形から新しい形へ移す `split` を作る
- **対象ファイル:** `plugins/ndf/src/ndf/domains/records/glossary_migrate.py`（新設）、`plugins/ndf/src/ndf/domains/records/glossary.py`（`legacy_layout`・`doc_dir_items` の新設と、`GlossaryError` を `StoreError` の子にする変更）、`plugins/ndf/src/ndf/domains/records/glossary_decide.py`（定数 `DOC_MARK` の新設だけ）、`plugins/ndf/src/ndf/domains/records/cli.py`（`_glossary_split` の新設と `_parser`・`_run`）、`plugins/ndf/src/ndf/domains/records/__init__.py`、`plugins/ndf/contracts/schemas/io/records.args.schema.json`（`glossary split`）、`plugins/ndf/contracts/schemas/io/records.result.schema.json`（`items` の `terms`・`file`・`detail`）、`plugins/ndf/docs/contracts/commands.md`（`ndf check --write-spec` で作り直す）、`plugins/ndf/tests/domains/records/test_glossary_migrate.py`（新設）
- **変更内容:** 詳細設計書の「用語集の準備と移行」のうち、`split` と手順ごとの関数（`_prepare`・`_read_old`・`_missing_files`・`_write_new`・`_tidy_docs`・`_drop_old`・`_rewrite_config`・`_record`）、`SplitOutcome`・`guide_text` を作る。`split` が使う保存先のマーカーの確かめ（`doc_dir_items` と `DOC_MARK`）と、CLI で `StoreError` を `precondition` と `items` に変える処理（`_run`）、`OSError` を `_glossary_split` で受ける処理も、このタスクで作る。後の Task 5 は、これらを `render` から使うだけにする。読む側（`layout`・`load`・`render`）はまだ旧い形のままなので、このタスクの後もこのリポジトリの CI は旧い形で通る。`records` から `project.write.check_ignored` を呼ぶ向きが `ndf check` の規則に通るかを確かめる
- **満たす受け入れ条件:** 2884:4
- **進め方:** 詳細設計書の `split` の単体テストの観点（重複で何も書かない・`kept_modified`・`exists`・`ignored`・`source_changed`・`missing_source`・`not_generated`・手順 4〜7 の途中からの打ち直し）の失敗するテスト → 通す最小実装 → 整理。旧い形の読み込みの経路（`layout`・`load`・`render`）を変えないまま、このタスクだけで CLI の `ndf records glossary split` の成功と停止を試す。成功の結果と、`not_generated`・`duplicate` で止まった結果が、終了コード 3 と `items` を持ち、`records.result.schema.json` を通ることを確かめる

### Task 5: 読む側を新しい本体へ切り替え、このリポジトリの用語集を移す
- **対象ファイル:** `plugins/ndf/src/ndf/domains/records/glossary.py`（`layout`・`load`・`render`）、`plugins/ndf/src/ndf/domains/records/glossary_decide.py`（`render_files`）、`plugins/ndf/src/ndf/domains/records/spec.py`、`plugins/ndf/src/ndf/domains/records/cli.py`（`_glossary_render`・`_spec`）、`plugins/ndf/skills/plan-to-spec/SKILL.md`、`plugins/ndf/skills/development-workflow/SKILL.md`、`plugins/ndf/skills/development-workflow/references/glossary.md`、`docs/specifications/` の参照を持つファイル、`plugins/ndf/src/ndf/checks/words.py`、`scripts/lib/diff_kinds.py`、`plugins/ndf/contracts/domains/ndf-files.json`、`plugins/ndf/contracts/schemas/ndf-settings/glossary.schema.json`、テスト（`plugins/ndf/tests/domains/records/test_glossary.py`・`test_spec.py`・`plugins/ndf/tests/checks/test_words.py`・`scripts/tests/test_ci_heavy_skip.py`）、`.ndf/glossary.json`、`.ndf/project.json`、`.github/workflows/glossary.yml`、`.github/workflows/script-structure.yml`、`docs/glossary/`・`docs/glossary.md`（`split` が書き換える）
- **変更内容:** 詳細設計書の「文書の作成」「確定仕様化の書き戻し」「禁止語の検査」「エントリポイントと契約」を実装する。続けて、設計書の決定 6 のとおり、このリポジトリで `ndf records glossary split --to docs/glossary` を打ち、`docs/glossary.md` が案内文書になり、旧いコンテキストごとの表 30 本が消え、`kept_modified` が 0 件であることを確かめる。設定の形を切り替える同じタスクで、廃止するキーと消すパスを参照する手順とリンクも新しい形へ直す。切り替えと別のタスクにすると、その間に確定仕様化を行う利用者が、廃止した `document` を引く手順に当たり、確定仕様から消した旧い表を開けなくなるためである。直すのは次の 3 つ
  - `plan-to-spec/SKILL.md` が確定仕様の「用語」の章から指す先を、`document` から本体の `README.md` にする
  - `development-workflow/SKILL.md` の文書のファイルの判定の説明を、`source`・`document` から `source` の配下（`<source>/**`）にする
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
  - 移行の後、`grep` で確定仕様とプラグインの手順書に `docs/glossary/glossary.json`・`docs/glossary/<id>.md` を指す参照と、`plan-to-spec`・`development-workflow` に設定の `document` を引く手順が 0 件（文言のテストは書かず、手で確かめる）

### Task 6: 用語集を新しく用意する `init` を作る
- **対象ファイル:** `plugins/ndf/src/ndf/domains/records/glossary_migrate.py`（`init`）、`plugins/ndf/src/ndf/domains/records/cli.py`（`_glossary_init` の新設と `_parser`）、`plugins/ndf/contracts/schemas/io/records.args.schema.json`（`glossary init`）、`plugins/ndf/docs/contracts/commands.md`（`ndf check --write-spec` で作り直す）、`plugins/ndf/tests/domains/records/test_glossary_migrate.py`、`plugins/ndf/skills/requirements-design/SKILL.md`（手順 0 で `init` を打つ）
- **変更内容:** 詳細設計書の `init` の事前条件・事後条件と、設計書の入出力のコントラクトの (1)〜(4) を作る。書く順は本体の `README.md`、設定（最後）。`requirements-design` の手順 0 は、用語集が無いときにこのコマンドを打つ
- **満たす受け入れ条件:** 2884:4（新規作成の経路）
- **進め方:** 設計書のテスト設計の「条件 4: 新規作成」「`init` の保全と再開」の失敗するテスト（`README.md` だけの本体を新しいクローンで読む・マーカーの無い `README.md` で `exists`・設定だけある状態から `README.md` を書く）→ 通す最小実装 → 整理

### Task 7: 手順書と確定仕様の参照を新しい形へ直す
- **対象ファイル:** `plugins/ndf/docs/contracts/ndf-settings.md`、`plugins/ndf/skills/requirements-design/references/glossary-format.md`、`plugins/ndf/src/ndf/checks/README.md`
- **変更内容:** 設定のテンプレートと文書の説明を新しい形にし、利用先のリポジトリが `split` で移す手順を `glossary-format.md` に書く。消すパスと廃止するキーを参照する手順とリンク（`plan-to-spec`・`development-workflow`・確定仕様の参照）は、切り替えと同時に直すため Task 5 で直す
- **満たす受け入れ条件:** 2884:4（移す手順が文書にある）
- **進め方:** テスト駆動を適用しない（`.md` の文言を縛るテストは書かない決まり）。書いた手順のコマンドを実際に打って通ることを確かめる

### 見込みの行数の数え方

見込みの行数には、`split` と `render` が作り直す `docs/glossary/**` と `docs/glossary.md` を数えない（約 1,330 の語ファイルとコンテキストのファイルの追加と、旧い本体と旧い文書 31 本の削除）。数え方は `git diff --shortstat <ベース>...HEAD -- . ':(exclude)docs/glossary/**' ':(exclude)docs/glossary.md' ':(exclude)uv.lock'` である。Task 1 の旧い本体の手の修正（約 30 行）は除くパスに含まれるが、見込みには入れた。

## レビューの単位
（`ndf plan units render` が単位のファイルから表を作る。手で書かない）

| 単位 | 含むタスク | 満たす受け入れ条件 | 見込みの差分の行数 | 実行順 | 先に要る単位 | マージの順 | 実際の行数 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 重複の統合 | Task 1 | 無し | 30 | 1 | 無し | 1 |  |
| ストアの名前とパスの規則 | Task 2 | 2884:2 | 350 | 1 | 無し | 2 |  |
| ストアの読み書き | Task 3 | 2884:5 | 450 | 2 | ストアの名前とパスの規則（読み書きが名前とパスの規則を使い、同じ新設のファイルとテストファイルに積む） | 3 |  |
| split による移行 | Task 4 | 2884:4 | 830 | 3 | ストアの読み書き（split が build_tree・read・tree_digest で新しい本体を組んで確かめる） | 4 |  |
| 読む側の切り替えとこのリポジトリの移行 | Task 5 | 2884:1・2884:2・2884:3・2884:4 | 950 | 4 | split による移行（このリポジトリの用語集を split で移し、読む側がストアの read を使う）、重複の統合（重複が残ると split が duplicate で止まる。同じ旧い本体と旧い文書を触る） | 5 |  |
| init による新規作成 | Task 6 | 2884:4 | 250 | 5 | 読む側の切り替えとこのリポジトリの移行（init が書く新しい形の設定は、読む側を切り替えた後でないと render と ndf check が読めない。cli.py の _parser も split の単位から続けて触る） | 6 |  |
| 手順書と参照の書き換え | Task 7 | 2884:4 | 120 | 5 | 読む側の切り替えとこのリポジトリの移行（手順書が説明する設定の形と移す手順が、読む側の切り替えの後の形にそろう） | 7 |  |

## 並列と直列
（同じく `render` が作る）

| 実行順 | この実行順の単位 | 並列に流れる単位（依存が無く、触るファイルが重ならない） | 直列に残す依存と理由 |
| --- | --- | --- | --- |
| 1 | 重複の統合、ストアの名前とパスの規則 | 重複の統合: ストアの名前とパスの規則、ストアの読み書き、split による移行<br>ストアの名前とパスの規則: 重複の統合 | 無し |
| 2 | ストアの読み書き | ストアの読み書き: 重複の統合 | ストアの名前とパスの規則 → ストアの読み書き: 読み書きが名前とパスの規則を使い、同じ新設のファイルとテストファイルに積む |
| 3 | split による移行 | split による移行: 重複の統合 | ストアの読み書き → split による移行: split が build_tree・read・tree_digest で新しい本体を組んで確かめる |
| 4 | 読む側の切り替えとこのリポジトリの移行 | 読む側の切り替えとこのリポジトリの移行: 無し | split による移行 → 読む側の切り替えとこのリポジトリの移行: このリポジトリの用語集を split で移し、読む側がストアの read を使う<br>重複の統合 → 読む側の切り替えとこのリポジトリの移行: 重複が残ると split が duplicate で止まる。同じ旧い本体と旧い文書を触る |
| 5 | init による新規作成、手順書と参照の書き換え | init による新規作成: 手順書と参照の書き換え<br>手順書と参照の書き換え: init による新規作成 | 読む側の切り替えとこのリポジトリの移行 → init による新規作成: init が書く新しい形の設定は、読む側を切り替えた後でないと render と ndf check が読めない。cli.py の _parser も split の単位から続けて触る<br>読む側の切り替えとこのリポジトリの移行 → 手順書と参照の書き換え: 手順書が説明する設定の形と移す手順が、読む側の切り替えの後の形にそろう |

## リファクタリングの時機

| 時機 | 対象 | 理由 |
| --- | --- | --- |
| 実装の前（プレリファクタリング） | しない | 触るファイルの行数は `cli.py` が 832、`words.py` が 159、`glossary_decide.py` が 172、`spec.py` が 88、`glossary.py` が 78 で、大きいのは `cli.py` だけである。`cli.py` を触るタスクは 7 つのうち 3 つ（Task 4・5・6）で、どれも口の登録と例外の受けだけを足し、処理は新設の `glossary_migrate.py` に置く。覆うテストは `test_glossary.py` が 12 件、`test_spec.py` が 14 件、`test_words.py` が 12 件ある |
| 実装の中 | 各タスクで行う | `tdd-cycle` のリファクタリングのステップ |
| スプリントの終わり（cross-refactoring） | `glossary_store.py` と `glossary_migrate.py` と `glossary.py` のファイルの書き込みとマーカーの確かめ | 3 つの単位（ストアの読み書き・`split`・読む側の切り替え）が、一時ファイル経由の書き込みと、`.ndf/glossary-doc/` のマーカーの確かめを別々に持ちうるため |

## リスクと対処

| リスク | 対処 |
| --- | --- |
| 3 つの単位（ストアの読み書き 450 行・split による移行 830 行・読む側の切り替えとこのリポジトリの移行 950 行）が、レビューの目安の 400 行を超える（上限の 1,000 行は下回る） | 読む側の切り替えは、旧い形を読まない決定（決定 7）のため、このリポジトリの移行と分けると間の単位で CI が落ちる。廃止するキーと消すパスを参照する手順書と確定仕様の参照も、同じ理由で切り替えと同じ Task 5 に置いた。生成するファイルを見込みから除き、`init` は Task 6、設定のテンプレートと移す手順の説明は Task 7 へ分けた。`split` の単位には、`split` が使うマーカーの確かめと CLI の停止の結果の変換を含めたので、単独でレビューと CLI の試しができる。`split` は 7 つの手順と打ち直しの扱いが 1 つの関数の流れにまとまり、分けると単独で動かない。承認の後は分け直さないので、設計 Pull Request のレビューで見込みを確かめ、超えそうなら承認の前に分ける |
| 移行の単位のマージ時点で、旧い本体を触る未マージの Pull Request が 1 回衝突する | 設計書の「影響と危険」のとおり、マージの時期は並行開発の計画を立てる側が、並行の設計 Pull Request の少ない時点を選ぶ |
| `records` から `relay`・`project` を呼ぶ向きが `ndf check` の依存の規則で止まる | Task 3 と Task 4 で確かめ、止まれば詳細設計書の「既存の部品の再利用」の結果を直して、同じ責務の補助を `records` の中に置く |
| macOS の NFD と `str.casefold` の対応表は確かめていない | 設計書の「未確認のまま残ること」のとおり、Task 5 の Pull Request で macOS の CI か実機で確かめ、HFS Plus の対応表と突き合わせる |

## 切り戻し手順
- Task 1〜4・6・7 は、単位の Pull Request を `revert` すれば戻せる
- Task 5 は、`revert` すると読む側が旧い形に戻り、移行で消した旧い本体（`docs/glossary/glossary.json`）と旧い文書も戻る。ただし、移行の後には語の追加だけでなく、既存の語の意味や出所（`source`）の更新、語やコンテキストの削除も起きうる。`revert` だけでは、これらが移行の時点の値に戻り、削除した語が旧い用語集に復活する。そこで次の順に切り戻す
  1. Task 6・7 が入っていれば、マージと逆の順（Task 7、Task 6）に先に `revert` する。どちらも新しい形の設定（`init` が書く設定・`glossary-format.md` の説明）に依存し、旧い形の読み込みと合わないためである
  2. Task 5 を `revert` する前に、今のコンテキストと語の一式を確保する。`git diff --name-status <Task 5 のマージのコミット> HEAD -- docs/glossary/contexts docs/glossary/terms` で、移行の後に足した・直した・消したコンテキストと語のファイルを列挙し、新しい本体のディレクトリを作業場所の外へ写しておく
  3. Task 5 を `revert` する。旧い形に依存する設定（`.ndf/glossary.json`・`.ndf/project.json`・CI のワークフロー）と手順書（`plan-to-spec`・`development-workflow`）も、同じ `revert` で読み込み側と一緒に旧い形へ戻る
  4. 手順 2 で列挙した変更を、旧い本体 `docs/glossary/glossary.json` へ移す。足した語とコンテキストは足し、直した語は写しておいたファイルの値で項目を置き換え、消した語とコンテキストは消す
  5. 旧い形のまま `ndf records glossary render` を打って旧い文書を作り直し、`render --check`・`meanings`・`ndf check` が通ることを確かめてからコミットする

## 完了の定義
- [ ] 受け入れ条件 1〜5 をすべて満たし、条件ごとに検証手段と結果が対応している
- [ ] Task 2〜6 が変更・追加したテストの CI の結果を、実行する場所ごとに確かめ、チェック名と結論を記録する。`.github/workflows/pytest.yml` は、分けたジョブ（`pytest (n/6)`）の中で、根の pytest（ステップ「根のテスト」）と `plugins/ndf` の pytest（ステップ「NDF のテスト」）を別々のステップで実行する
  - NDF 側（ステップ「NDF のテスト」）: `test_glossary_store.py`・`test_glossary_migrate.py`・`test_glossary.py`・`test_spec.py`・`test_words.py`
  - 根の側（ステップ「根のテスト」）: `scripts/tests/test_ci_heavy_skip.py`（新しい用語集のパスを文書として数える退行テスト）
- [ ] CI の `glossary.yml` と `script-structure.yml` のジョブが通る
- [ ] Task 5 の Pull Request 本文に、全コンテキストの 59 組の `git merge-tree` の結果、1 度だけ確かめた組の結果、`glossary.yml` の所要時間の前後を書いた
- [ ] リポジトリの根で `bash scripts/check-lint.sh` が通る
