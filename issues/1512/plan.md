# `.ndf/` の設定: 作る・見直す・やめる時点を決め、個人の値を git に入れずに使う の実装計画（#1512）

受け入れ条件のハッシュ値: #1512=36eaeae1297f

## 関連リンク

- 要求仕様: [requirements.md](./requirements.md)（Issue https://github.com/devbasex/ai-plugins/issues/1512 ）。受け入れ条件は `1512:<番号>` で指す。番号は要求仕様書の受け入れ条件の番号である
- 設計書: [design.md](./design.md)。詳細設計書: [design-detail.md](./design-detail.md)
- モード: `standard`（機能追加で、手順 0 の出力と保存先の表の列が変わり公開インタフェースに触れ、触るファイルが 54 あるため）

## 修正対象

詳細設計書の「モジュールマップ」の表と、構成要素ごとの関数の仕様から写す。関数ごとの入力・返り・異常系は詳細設計書にあるので、ここには写さない。テストと文書のファイルは設計書の「設計の結果」の触るファイルから写し、各タスクの「対象ファイル」に載せる。パスは `plugins/ndf/` からの相対である。

| ファイル | 変える中身 |
| --- | --- |
| `contracts/domains/ndf-files.json` | 列 `step0`・`enables`・`create`・`review`・`retire`・`overlays` と、行 `document`・`document-local`・`settings-plan`・`settings-apply-log` を足す。`launch-questions`・`launch-answers` の `writer` を変える |
| `contracts/domains/entrypoints.json` | `ndf settings` の行の説明に `prepare`・`apply`・`show` を足す |
| `contracts/hooks/guards.json` | `launch-answer` の `summary` に設定の質問への回答を足す |
| `contracts/schemas/ndf-settings/document.schema.json` | 新設。提出先の共有設定の形 |
| `contracts/schemas/ndf-settings/document-local.schema.json` | 新設。提出先の個人設定の形（`auth` を不変条件 I5 で絞る） |
| `contracts/schemas/io/settings.args.schema.json` | `prepare`・`apply`・`show` の引数 |
| `contracts/schemas/io/settings.result.schema.json` | `metrics.protection`・`resume_plan`・`answers_needed`・`progressed`・`plan` |
| `contracts/schemas/io/project.result.schema.json` | `metrics.digest` |
| `src/ndf/core/places.py` | `_add_ignore_line` を `add_ignore_line` へ公開に改名し、引数 `effective` を足す |
| `src/ndf/core/settings_overlay.py` | 新設。`merge`・`overlay_destinations`・`auth_problems` |
| `src/ndf/adapters/launch_records.py` | `answer_session`・`chosen_labels`・`lock_at_path` を新設し、`file_lock` を `lock_at_path` の上に作り直す |
| `src/ndf/checks/spec_model.py` | `NdfSettingsSpec` に欄を足し、`ndf_settings` を変え、`scope_of` を新設 |
| `src/ndf/checks/spec_docs.py` | `lifecycle_errors` を新設し、`decl_findings` を変える |
| `src/ndf/checks/spec_render.py` | `page_ndf_settings`・`_ndf_settings` を変え、`_lifecycle_table` を新設 |
| `src/ndf/domains/settings/cli.py` | `_parser`・`main` を変え、`show` を新設する |
| `src/ndf/domains/settings/launch_config_cli.py` | `_answer_session` が `launch_records.answer_session` を呼ぶ |
| `src/ndf/domains/settings/prepare.py` | 新設。`prepare`・`probe_protection`・`plan_lock`・`load_plan`・`save_plan`・`drop_plan`・`repo_plans`・`checkout_key`・`repo_label` |
| `src/ndf/domains/settings/prepare_decide.py` | 新設。`personal_rels`・`classify`・`overall`・`build_items`・`build_question`・`prepare_exit`・`apply_exit`・`approved`・`settle`・`refused_before` |
| `src/ndf/domains/settings/apply.py` | 新設。`apply`・`_write_item`・`_reconcile`・`_log` |
| `src/ndf/domains/hooks/guards/launch_answer.py` | `check`・`_request` を変え、`_settings_answer` を新設する |
| `src/ndf/domains/project/cli.py` | `_write`・`_parser`・`_report_write` を変え、`_commit` を `commit` へ公開に改名する |
| `src/ndf/domains/project/write.py` | `plan_digest` を新設 |
| `src/ndf/domains/backlog/capacity_decide.py` | 新設。`capacity_draft` |
| `src/ndf/domains/backlog/issues_gh.py` | `closed_milestones` を新設 |
| `src/ndf/domains/worktree/ndf_settings.py` | `_merge` を消し、`settings_overlay.merge` を呼ぶ |
| `src/ndf/domains/worktree/create.py`・`cli.py` | `create` に引数 `add_ignore` と `--no-ignore-line` を足す。省いたときは `add_ignore=True` を渡す |
| `src/ndf/domains/worktree/guard_decide.py`・`session_decide.py` | 開発中の AI への案内の `ndf worktree create` に `--no-ignore-line` を付ける |
| `src/ndf/progress/units_invoke.py`・`redo.py` | 開発工程が打つ `ndf worktree create` に `--no-ignore-line` を付ける |
| `docs/contracts/ndf-settings.md`・`commands.md`・`files.md` | `ndf check --write-spec` で作り直す |
| `skills/` の手順書 10 本 | 詳細設計書の「手順書」の表のとおり |

## タスク分解

分け方と順番の理由: 依存の順に並べる。

| Task | 置いた位置の理由 |
| --- | --- |
| 1 | 機能追加なので、最初に今の振る舞いを退行テストで縛る。縛るのは、`ndf worktree init` が既にある設定を上書きせず、`.ndf/.gitignore` の行を残すことである。同じタスクで、後のタスクが共通に使う 2 つの部品（共有設定に個人設定を重ねる処理と、無視の行を足す関数）を公開の形へ移す。重ねる処理を移す変更は今のテストで守られるので、縛った直後に行うのが一番安全である |
| 2 | ほかのタスクがどれも読む保存先の表とスキーマを作る |
| 3・4・5 | 容量の案・回答の記録・解析の書き出しの指紋は、何にも依存しない |
| 6・7 | 計画の判定と実効設定の表示は、表とスキーマの後に作れる |
| 8 | 計画の作成は、これらをすべて呼ぶので後に置く |
| 9 | 計画の適用は、作成が保存した計画を読むのでさらに後に置く |
| 10 | 手順書は、コマンドがそろってから書き換える |

判定（純粋な処理）と作成・適用（git とファイルを触る処理）は別のタスクにした。詳細設計書の分け方のとおり、判定を git なしで網羅的に試してから I/O に組み込むためである。

### Task 1: 今の worktree の重ねと無視の行を退行テストで縛り、2 つの部品を公開の形へ移す

- **対象ファイル:** `plugins/ndf/src/ndf/core/settings_overlay.py`、`plugins/ndf/src/ndf/domains/worktree/ndf_settings.py`、`plugins/ndf/src/ndf/core/places.py`、`plugins/ndf/src/ndf/domains/worktree/create.py::create`、`plugins/ndf/src/ndf/domains/worktree/cli.py::_parser`、`plugins/ndf/src/ndf/domains/worktree/cli.py::_create`、`plugins/ndf/src/ndf/domains/worktree/guard_decide.py::CONTEXT`、`plugins/ndf/src/ndf/domains/worktree/session_decide.py::DIRTY`、`plugins/ndf/src/ndf/progress/units_invoke.py::_created`、`plugins/ndf/src/ndf/progress/redo.py::ensure_workspace`、`plugins/ndf/tests/domains/settings/test_settings_overlay.py`、`plugins/ndf/tests/domains/worktree/test_worktree_cli.py`、`plugins/ndf/tests/progress/test_units_invoke.py`、`plugins/ndf/tests/progress/test_redo.py`
- **変更内容:** `ndf_settings._merge` を `settings_overlay.merge` へ中身を変えずに移し、`places._add_ignore_line` を `add_ignore_line` に改名し、行が効いているかで足す引数 `effective`（既定は偽で今の動き）を足す。`ndf worktree create --no-ignore-line` を足し、NDF の開発工程が打つ `create`（単位の作業場所と設計の開き直し）と、hook が開発中の AI へ出す worktree の案内に付ける（詳細設計書の「開発工程から作る worktree と無視の行」）。`test_worktree_cli.py` では、受け入れ条件 10・11 の前提の確認で通した 2 件が今の振る舞いを縛ることを確かめ、足りなければ足す。このファイルは設計書の「設計の結果」に無いが、条件 10・11 の確かめ方がこのテストを指すため対象に入れた
- **満たす受け入れ条件:** 1512:10、1512:11
- **進め方:** 今のテストが通ることを確かめる → `merge` の配列の置き換えを縛るテストを先に書く → 移す → 今のテストがそのまま通る → `--no-ignore-line` で `.ndf/.gitignore` が変わらないテストと、開発工程の組み立てたコマンドに引数が入るテスト（コマンドを打つ部分を差し替える）を先に書く → 実装

### Task 2: 保存先の表に作る・見直す・やめる時点と範囲の列を足し、検査と規約の文書の生成を広げる

- **対象ファイル:** `plugins/ndf/contracts/domains/ndf-files.json`、`plugins/ndf/contracts/schemas/ndf-settings/document.schema.json`、`plugins/ndf/contracts/schemas/ndf-settings/document-local.schema.json`、`plugins/ndf/src/ndf/checks/spec_model.py`、`plugins/ndf/src/ndf/checks/spec_docs.py`、`plugins/ndf/src/ndf/checks/spec_render.py`、`plugins/ndf/docs/contracts/ndf-settings.md`、`plugins/ndf/docs/contracts/files.md`、`plugins/ndf/tests/checks/test_spec_docs.py`
- **変更内容:** 列 6 つと行 4 つを足し、設定ごとの列の値は設計書の「設定ごとの定義」の表から写す。`scope_of`・`lifecycle_errors`・`_lifecycle_table` を足し、範囲の語を 3 値にする。`ndf check --write-spec` で生成物を作り直す
- **満たす受け入れ条件:** 1512:2、1512:4、1512:5、1512:9
- **進め方:** `lifecycle_errors` が空の列を落とすテストと、`scope_of` の 3 値のテストを先に書く → 列と行を足す → 生成した文書の範囲を確かめる

### Task 3: 閉じたマイルストーンの実績から容量の案と根拠を出す

- **対象ファイル:** `plugins/ndf/src/ndf/domains/backlog/capacity_decide.py`、`plugins/ndf/src/ndf/domains/backlog/issues_gh.py::closed_milestones`、`plugins/ndf/tests/domains/backlog/test_capacity.py`
- **変更内容:** `capacity_draft`（純粋な処理）と `closed_milestones`（1 回の GraphQL）を足す
- **満たす受け入れ条件:** 1512:3
- **進め方:** 和が 19・102・45 で 45 になるテストと、数えない条件のテストを先に書く → 実装 → 取得を差し替えて呼ばれる回数を確かめる

### Task 4: 設定の質問への人の回答を、計画の ID と選んだ項目と一緒に記録する

- **対象ファイル:** `plugins/ndf/src/ndf/adapters/launch_records.py::answer_session`、`plugins/ndf/src/ndf/adapters/launch_records.py::chosen_labels`、`plugins/ndf/src/ndf/adapters/launch_records.py::lock_at_path`、`plugins/ndf/src/ndf/adapters/launch_records.py::file_lock`、`plugins/ndf/src/ndf/domains/hooks/guards/launch_answer.py`、`plugins/ndf/src/ndf/domains/settings/launch_config_cli.py::_answer_session`、`plugins/ndf/contracts/hooks/guards.json`、`plugins/ndf/tests/domains/hooks/test_launch_answer.py`
- **変更内容:** `chosen_labels`・`answer_session`・`lock_at_path` を足し、hook が `prepare` の書いたロックのパスをそのまま（`.lock` を足さずに）取って、`source: "settings"` のリクエストへの回答を、ロックの中で 1 件目だけ記録する。最初に実際の複数選択の質問を 1 回出し、回答が hook に届く形を確かめる（詳細設計書の「回答の記録」の未確認の点）
- **満たす受け入れ条件:** 無し（不変条件 I6・I7 を満たし、受け入れ条件 1・7・8 の承認を Task 9 が確かめる前提を作る）
- **進め方:** 2 件目の回答を書かないテストと、`unattended` の会話で書かないテストを先に書く → 実装 → 今の起動の承認のテストがそのまま通る

### Task 5: 解析の書き出しを、計画の指紋が合うときだけ書く

- **対象ファイル:** `plugins/ndf/src/ndf/domains/project/write.py::plan_digest`、`plugins/ndf/src/ndf/domains/project/cli.py::_write`、`plugins/ndf/src/ndf/domains/project/cli.py::_parser`、`plugins/ndf/src/ndf/domains/project/cli.py::_report_write`、`plugins/ndf/src/ndf/domains/project/cli.py::_commit`、`plugins/ndf/contracts/schemas/io/project.result.schema.json`、`plugins/ndf/tests/domains/project/test_project_cli.py`
- **変更内容:** `plan_digest` を足し、`ndf project write --digest` と `--dry-run` の `metrics.digest` を足す。`_commit` を `commit` に改名する。テストは今の `test_project_cli.py` に足す（設計書の「設計の結果」に無いファイルだが、`ndf project write` の今のテストがここにあるため）
- **満たす受け入れ条件:** 1512:10
- **進め方:** 指紋が合わないと書かずに 1 で終わるテストと、`--digest` を省くと今のまま書くテストを先に書く → 実装

### Task 6: 計画の項目・質問・個人設定の保護の状態・終了コードを判定する

- **対象ファイル:** `plugins/ndf/src/ndf/domains/settings/prepare_decide.py::personal_rels`、`plugins/ndf/src/ndf/domains/settings/prepare_decide.py::classify`、`plugins/ndf/src/ndf/domains/settings/prepare_decide.py::overall`、`plugins/ndf/src/ndf/domains/settings/prepare_decide.py::build_items`、`plugins/ndf/src/ndf/domains/settings/prepare_decide.py::build_question`、`plugins/ndf/src/ndf/domains/settings/prepare_decide.py::prepare_exit`、`plugins/ndf/src/ndf/domains/settings/prepare_decide.py::refused_before`、`plugins/ndf/src/ndf/domains/settings/prepare_decide.py::approved`、`plugins/ndf/src/ndf/domains/settings/prepare_decide.py::settle`、`plugins/ndf/tests/domains/settings/test_settings_prepare.py`
- **変更内容:** 詳細設計書の「計画の作成」の判定の関数 7 つと、型 `Item`・`Write`、定数を足す（純粋な処理）。回答の照合 `approved` と項目の状態を決める `settle` もここで足す。`prepare` が古い計画を置き換える前に、記録済みの回答を照合するのに使うためである（`apply` も同じ 2 つを使う）
- **満たす受け入れ条件:** 1512:7、1512:8
- **進め方:** 決定 9 の表の各行と `prepare_exit` の表の 7 行のテストを先に書く → 実装

### Task 7: 共有設定に個人設定を重ねた実効設定を `ndf settings show` で返す

- **対象ファイル:** `plugins/ndf/src/ndf/core/settings_overlay.py::overlay_destinations`、`plugins/ndf/src/ndf/core/settings_overlay.py::auth_problems`、`plugins/ndf/src/ndf/domains/settings/cli.py::show`、`plugins/ndf/src/ndf/domains/settings/cli.py::_parser`、`plugins/ndf/src/ndf/domains/settings/cli.py::main`、`plugins/ndf/contracts/schemas/io/settings.args.schema.json`、`plugins/ndf/contracts/schemas/io/settings.result.schema.json`、`plugins/ndf/contracts/domains/entrypoints.json`、`plugins/ndf/docs/contracts/commands.md`、`plugins/ndf/tests/domains/settings/test_settings_overlay.py`
- **変更内容:** 提出先の `auth` を本番でない要素にだけ重ねる処理と、`auth` の形の検査（値を出さない）と、`show` を足す
- **満たす受け入れ条件:** 1512:5、1512:6
- **進め方:** 個人設定が勝つテスト・本番の `auth` を重ねないテスト・値を診断に出さないテストを先に書く → 実装

### Task 8: 手順 0 の計画と承認の質問を `ndf settings prepare` で作る

- **対象ファイル:** `plugins/ndf/src/ndf/domains/settings/prepare.py`、`plugins/ndf/src/ndf/domains/settings/cli.py::_parser`、`plugins/ndf/src/ndf/domains/settings/cli.py::main`、`plugins/ndf/contracts/schemas/io/settings.args.schema.json`、`plugins/ndf/contracts/schemas/io/settings.result.schema.json`、`plugins/ndf/contracts/domains/entrypoints.json`、`plugins/ndf/docs/contracts/commands.md`、`plugins/ndf/tests/domains/settings/test_settings_prepare.py`
- **変更内容:** `prepare` と、計画の保存・読み込み・ロック・保護の確かめの関数を足す。保護だけを確かめる `--protection-only` も足す（手順 0 を通らない `pr` と、開発工程の作業場所の用意が使う）。設定ファイルと `.gitignore` は 1 バイトも書かない
- **満たす受け入れ条件:** 1512:1、1512:3、1512:7、1512:8
- **進め方:** 設定の無いリポジトリで 10 を返し何も書かないテストと、設定がそろうと 0 を返すテストを先に書く → 実装 → 設計書の「テスト設計」の `prepare` の行を順に足す

### Task 9: 承認された項目だけを書き、記録を残す `ndf settings apply` を作る

- **対象ファイル:** `plugins/ndf/src/ndf/domains/settings/apply.py`、`plugins/ndf/src/ndf/domains/settings/prepare_decide.py::apply_exit`、`plugins/ndf/src/ndf/domains/settings/cli.py::_parser`、`plugins/ndf/src/ndf/domains/settings/cli.py::main`、`plugins/ndf/contracts/schemas/io/settings.args.schema.json`、`plugins/ndf/contracts/schemas/io/settings.result.schema.json`、`plugins/ndf/contracts/domains/entrypoints.json`、`plugins/ndf/docs/contracts/commands.md`、`plugins/ndf/tests/domains/settings/test_settings_apply.py`
- **変更内容:** 設計書の「計画の適用の約束」の 1〜6 を `apply` に並べ、`apply_exit` を判定のモジュールに足す
- **満たす受け入れ条件:** 1512:3、1512:7、1512:8、1512:10
- **進め方:** 回答の記録が無いと承認が必要な項目を書かないテストと、承認の後に前提が変わると書かないテストを先に書く → 実装 → 無視の行を承認した `apply` の後に保護の確かめが `ok` になるテスト（索引と無視の判定の結果を差し替え、`git add -A` は打たない）。実際に個人設定がステージされないことは、受け入れ条件 7 の手動の確認で見る

### Task 10: 手順 0・提出先・棚卸し・振り返りの手順書を新しいコマンドへ替え、用語集を直す

- **対象ファイル:** `plugins/ndf/skills/development-workflow/SKILL.md`、`plugins/ndf/skills/development-workflow/references/project-analysis.md`、`plugins/ndf/skills/development-workflow/references/document-destinations.md`、`plugins/ndf/skills/document-systems/SKILL.md`、`plugins/ndf/skills/worktree/SKILL.md`、`plugins/ndf/skills/issue-plan-strategy/SKILL.md`、`plugins/ndf/skills/pr/SKILL.md`、`plugins/ndf/skills/development-workflow/references/issue-trackers.md`、`plugins/ndf/skills/backlog-refinement/SKILL.md`、`plugins/ndf/skills/retrospective/SKILL.md`、`docs/glossary/glossary.json`、`docs/glossary.md`、`docs/glossary/ndf-project-settings.md`、`docs/glossary/ndf-worktree.md`
- **変更内容:** 詳細設計書の「手順書」の表のとおり。`document.json` の手順書の例が新しいスキーマに通ることを確かめる
- **満たす受け入れ条件:** 1512:1、1512:3、1512:7、1512:8、1512:9
- **進め方:** 手順書は文言のテストを書かない（設計書の「テスト設計」の末尾）。書き換えた例をスキーマで検査し、手順 0 の流れを設定の無い作業場所で 1 回通す

## レビューの単位

分け方の理由: 合わせた見込みは約 4,470 行で、上限の 1,000 行を超える。そこで、詳細設計書の構成要素ごとに単位を分けた。並びは依存の向きで「共有の部品 → 判定 → 作成 → 適用 → 手順書」である。どの単位も単独でテストが通り、マージした後も今の振る舞いを変えない（新しいコマンドは手順書が呼ぶまで使われない）。

- **最初に並列に流す単位:** 併合の共通化・表と検査・容量の案・回答の記録・解析の書き出しの指紋。どれも先に要る単位が無い
- **表の後に並列に流す単位:** 判定と実効設定の表示
- **直列にした単位:** 表示・作成・適用の 3 単位は、同じものを順に書き換える。対象は `settings/cli.py` の `_parser`・`main`、2 つの入出力のスキーマ、入口の表、生成するコマンドの規約の文書（`commands.md`）である。小さく先に終わる表示を先にし、作成 → 適用の順にした。`commands.md` は解析の書き出しの指紋も作り直すので、表示はその後に置いた
- **目安の 400 行を超える単位:** 4 つある（表と検査 700・判定 450・作成 750・適用 850）。表と検査の大半は、表の 21 行に 6 列を足す値の写しである。判定・作成・適用は、詳細設計書の 1 つの構成要素にそれぞれ当たる。これ以上分けると関数の途中で単位が切れ、単独でテストを通せない。そのため、このまま上限の 1,000 行の内に収めた

行数は次のコマンドで数える。`ndf check --write-spec` が作る規約の文書は数えない。

```bash
git diff --shortstat <ベース>...HEAD -- . ':(exclude)plugins/ndf/docs/contracts/*.md'
```

| 単位 | 含むタスク | 満たす受け入れ条件 | 見込みの差分の行数 | 実行順 | 先に要る単位 | マージの順 | 実際の行数 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 併合の共通化 | Task 1 | 1512:10・1512:11 | 220 | 1 | 無し | 1 |  |
| 表と検査 | Task 2 | 1512:2・1512:4・1512:5・1512:9 | 700 | 1 | 無し | 2 |  |
| 容量の案 | Task 3 | 1512:3 | 300 | 1 | 無し | 3 |  |
| 回答の記録 | Task 4 | 無し | 300 | 1 | 無し | 4 |  |
| 解析の書き出しの指紋 | Task 5 | 1512:10 | 200 | 1 | 無し | 5 |  |
| 計画の判定 | Task 6 | 1512:7・1512:8 | 450 | 2 | 表と検査（personal_rels が保存先の表の行 document-local を個人設定として数え、build_items が行 settings-plan の定義に沿って項目を作る） | 6 |  |
| 実効設定の表示 | Task 7 | 1512:5・1512:6 | 400 | 2 | 併合の共通化（show が worktree の設定を settings_overlay.merge で重ね、同じテストのファイル test_settings_overlay.py に足す）、表と検査（overlay_destinations と auth_problems が document-local.schema.json の pattern を読み、show が表の行 document・document-local を引く）、解析の書き出しの指紋（同じ生成物 commands.md を作り直す。解析の書き出しの指紋が ndf project write の引数を先に変えておく） | 7 |  |
| 計画の作成 | Task 8 | 1512:1・1512:3・1512:7・1512:8 | 750 | 3 | 計画の判定（prepare が prepare_decide の判定の関数を呼び、同じテストのファイル test_settings_prepare.py に足す）、容量の案（prepare が backlog.json の案に capacity_draft と closed_milestones を使う）、回答の記録（prepare が answer_session で質問を出せる会話かを決め、hook が読むリクエストの行を書く）、解析の書き出しの指紋（prepare が project の項目の指紋に write.plan_digest を使う）、実効設定の表示（同じ関数 settings/cli.py の _parser・main と、同じ入出力のスキーマ・entrypoints.json・commands.md を書き換える） | 8 |  |
| 計画の適用 | Task 9 | 1512:3・1512:7・1512:8・1512:10 | 850 | 4 | 計画の作成（apply が prepare の load_plan・plan_lock・probe_protection を呼び、同じ関数 settings/cli.py の _parser・main と同じスキーマを書き換える）、併合の共通化（apply の append-line が places.add_ignore_line を呼ぶ）、解析の書き出しの指紋（apply の project の項目が project.cli.commit と write.plan_digest を使う） | 9 |  |
| 手順書 | Task 10 | 1512:1・1512:3・1512:7・1512:8・1512:9 | 300 | 5 | 計画の適用（手順 0 の手順書が ndf settings prepare と apply を呼ぶ形に書き換わる）、実効設定の表示（提出先の手順書が ndf settings show で document.json を読む形に書き換わる） | 10 |  |

## 並列と直列

| 実行順 | この実行順の単位 | 並列に流れる単位（依存が無く、触るファイルが重ならない） | 直列に残す依存と理由 |
| --- | --- | --- | --- |
| 1 | 併合の共通化、表と検査、容量の案、回答の記録、解析の書き出しの指紋 | 併合の共通化: 表と検査、容量の案、回答の記録、解析の書き出しの指紋、計画の判定<br>表と検査: 併合の共通化、容量の案、回答の記録、解析の書き出しの指紋<br>容量の案: 併合の共通化、表と検査、回答の記録、解析の書き出しの指紋、計画の判定、実効設定の表示<br>回答の記録: 併合の共通化、表と検査、容量の案、解析の書き出しの指紋、計画の判定、実効設定の表示<br>解析の書き出しの指紋: 併合の共通化、表と検査、容量の案、回答の記録、計画の判定 | 無し |
| 2 | 計画の判定、実効設定の表示 | 計画の判定: 併合の共通化、容量の案、回答の記録、解析の書き出しの指紋、実効設定の表示<br>実効設定の表示: 容量の案、回答の記録、計画の判定 | 表と検査 → 計画の判定: personal_rels が保存先の表の行 document-local を個人設定として数え、build_items が行 settings-plan の定義に沿って項目を作る<br>併合の共通化 → 実効設定の表示: show が worktree の設定を settings_overlay.merge で重ね、同じテストのファイル test_settings_overlay.py に足す<br>表と検査 → 実効設定の表示: overlay_destinations と auth_problems が document-local.schema.json の pattern を読み、show が表の行 document・document-local を引く<br>解析の書き出しの指紋 → 実効設定の表示: 同じ生成物 commands.md を作り直す。解析の書き出しの指紋が ndf project write の引数を先に変えておく |
| 3 | 計画の作成 | 計画の作成: 無し | 計画の判定 → 計画の作成: prepare が prepare_decide の判定の関数を呼び、同じテストのファイル test_settings_prepare.py に足す<br>容量の案 → 計画の作成: prepare が backlog.json の案に capacity_draft と closed_milestones を使う<br>回答の記録 → 計画の作成: prepare が answer_session で質問を出せる会話かを決め、hook が読むリクエストの行を書く<br>解析の書き出しの指紋 → 計画の作成: prepare が project の項目の指紋に write.plan_digest を使う<br>実効設定の表示 → 計画の作成: 同じ関数 settings/cli.py の _parser・main と、同じ入出力のスキーマ・entrypoints.json・commands.md を書き換える |
| 4 | 計画の適用 | 計画の適用: 無し | 計画の作成 → 計画の適用: apply が prepare の load_plan・plan_lock・probe_protection を呼び、同じ関数 settings/cli.py の _parser・main と同じスキーマを書き換える<br>併合の共通化 → 計画の適用: apply の append-line が places.add_ignore_line を呼ぶ<br>解析の書き出しの指紋 → 計画の適用: apply の project の項目が project.cli.commit と write.plan_digest を使う |
| 5 | 手順書 | 手順書: 無し | 計画の適用 → 手順書: 手順 0 の手順書が ndf settings prepare と apply を呼ぶ形に書き換わる<br>実効設定の表示 → 手順書: 提出先の手順書が ndf settings show で document.json を読む形に書き換わる |

## リファクタリングの時機

| 時機 | 対象 | 理由 |
| --- | --- | --- |
| 実装の前（プレリファクタリング） | しない | 一番大きい `spec_render.py`（702 行）は Task 2 だけが触る。次の `spec_docs.py`（552 行）・`launch_config_cli.py`（535 行）も触るタスクは 1 つで、`launch_config_cli.py` の変更は 1 関数の中身を差し替えるだけである。同じファイルを触るタスクが一番多いのは `settings/cli.py`（161 行）の 3 タスク（10 のうち 3 割）で、覆うテストは `test_cli.py` の 8 件である。#436 のように大きな 1 ファイルにタスクが集まる形ではない。共有の部品を公開の形へ移す 2 つの改名は、退行テストで縛った直後の Task 1 で行う |
| 実装の中 | 各タスクで行う | `tdd-cycle` のリファクタリングのステップ |
| スプリントの終わり（cross-refactoring） | (1) `settings/cli.py` の `_parser`・`main`、(2) `prepare.py` と `apply.py` のロック・計画の読み込み・保護の確かめの呼び方、(3) 記録の追記（hook の `_settings_answer` と `apply._log` が使う `launch_records.write_row`） | (1) は 3 つの単位が順に同じ関数を書き換えるので、単位をまたいで見ないと引数の扱いの重複が分からない。(2) は作成と適用が別の単位で同じ部品を呼ぶ。(3) は回答の記録と適用の記録が別の単位で同じ追記の形を使う |

## リスクと対処

| リスク | 対処 |
| --- | --- |
| `AskUserQuestion` の複数選択の回答が hook に届く形が分からない（詳細設計書の「回答の記録」） | Task 4 の最初に実際の質問を 1 回出して形を確かめ、`chosen_labels` のテストをその形から作る |
| 重ねる処理を移すと worktree の設定の読み方が変わる（受け入れ条件 11） | Task 1 で今のテストを先に通し、移した後もそのまま通ることを確かめる |
| 表の列を必須にすると、行を足す他の変更が `ndf check` で落ちる | 列は `"optional": true` にし、種類 `ndf_settings` の行でだけ `lifecycle_errors` が必須として扱う（詳細設計書の「保存先の表の列と設定の検査」） |

## 完了の定義

- [ ] 受け入れ条件（1512:1〜11）をすべて満たし、条件ごとに確かめ方と結果が対応している
- [ ] 単位ごとの範囲テストと `ndf check`（規約の文書の生成を含む）が通る
- [ ] 受け入れ条件 1・7 の手動の確認（設定の無いリポジトリで手順 0 を実行する）を、要求仕様書の「リリース後の確認の計画」のとおりリリースの後に記録する
- [ ] 設計書の「未確認のまま残ること」の手順 0 の所要時間を、実装の後に前後で測る
