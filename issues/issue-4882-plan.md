# 4882: 変更点を版上げの PR の本文に機械で組み、GitHub Release で届ける

受け入れ条件のハッシュ値: #4882=dc6f419755b2

## 関連リンク

- 要求仕様: [issue-4882-requirements.md](./issue-4882-requirements.md)（課題は https://github.com/devbasex/ai-plugins/issues/4882 ）。受け入れ条件は番号で指す
- 設計書: [issue-4882-design.md](./issue-4882-design.md)。決定 1〜7・不変条件（I1〜I6）・テスト設計はこの文書を引く
- 詳細設計書: [issue-4882-design-detail.md](./issue-4882-design-detail.md)。関数の仕様・異常系・単体テストの観点はこの文書を引く
- モード: `standard`（設定の 3 項目を無くし、公開インタフェースが互換なしで変わる機能追加。要求仕様の「影響」の表による）

## 修正対象

詳細設計書の「地図」と「手順書・文書」の表から引き写した。パスの起点は、断りが無ければ `plugins/ndf/src/ndf/` である。`*` は新設、`-` は削除を表す。関数ごとの中身は詳細設計書の各節にある。

| ファイル | 変える中身 | Task |
| --- | --- | --- |
| `domains/release/notes_decide.py` *、`plugins/ndf/contracts/domains/pr-body.json`、`plugins/ndf/contracts/limits/github.body-chars.json` * | PR の本文から変更点のブロックを組む部品と、セクションの見出し・長さの上限 | 1 |
| `domains/release/notes_decide.py`、`domains/release/record_decide.py` | ブロックの読み戻し・置き換え・Release の本文・`Ndf-Notes` の行の読み書きと照合 | 2 |
| `adapters/publish.py` | 呼び手が渡した範囲に、打つ環境に依らない伏せ字の規則を当てる | 3 |
| `domains/release/gather.py`、`domains/release/record.py`、`domains/release/materials_decide.py` | 含む PR の本文・コミット・変えたファイル・単位の外の PR の範囲と、版上げの PR の探し方 | 4 |
| `domains/release/assemble.py`、`domains/release/materials_decide.py`、`domains/release/cli.py`、`plugins/ndf/contracts/causes/github.json` *、`plugins/ndf/contracts/causes/limit.json` * | CHANGELOG を書かず、変更点を本文に、SHA-256 をコミットに書く | 5 |
| `domains/release/trail.py`、`domains/release/approval_decide.py`、`domains/release/land.py` | 提示・回答・判定で本文のブロックをコミットの値と照らす | 6 |
| `domains/release/notes.py` *、`domains/release/cli.py` | サブコマンド `ndf release-steps notes` | 7 |
| `domains/release/tagging.py`、`domains/release/record.py`、`domains/release/cli.py`、`domains/release/changelog_decide.py` -、`plugins/ndf/contracts/limits/github.commit-pulls-retry.json` *、`.github/workflows/release-cd.yml` | 版上げの PR の本文から Release の本文を作り、照らしてから作る | 8 |
| `domains/records/reading.py`、`domains/docrebuild/gate.py`、`domains/docrebuild/gate_decide.py`、`plugins/ndf/contracts/worker/document-rebuild-gate.md` | 承認資料の確認（`--gate release`）で読み手役にブロックを渡さず、終わったら戻す | 9 |
| `contracts/settings_renames.py`、`domains/settings/renames.py`、`domains/settings/cli.py`、`core/branch_strategy.py`、`domains/release/ndf_settings.py`、`domains/release/names_decide.py`、`domains/release/{route_decide,version_decide,__init__}.py`、`plugins/ndf/contracts/data/ndf-settings-renames.json`、`plugins/ndf/contracts/domains/ndf-files.json`、スキーマ 6 本、`.ndf/instructions.json` | 設定の 3 項目を無くし、残っていれば止め、`ndf settings migrate` で消す | 10 |
| `scripts/lib/release_map.py`、`scripts/token-usage-snapshot.py`、`scripts/token-usage.py`、`scripts/measure/claude-p-usage.py`、`scripts/check-doc-line-limit.py`、`scripts/check-doc-staleness.py`、`scripts/validate-runtime-plugins.sh` | PR とバージョンの対応をリリースのコミットの行から読み、CHANGELOG を前提にした規則と説明を消す | 11 |
| `plugins/ndf/skills/` の手順書（`release`・`pr`・`development-workflow`・`document-style`・`quality-gates`）、`plugins/ndf/docs/contracts/ndf-settings.md`、`docs/glossary/glossary.json`、`docs/glossary/ndf-release.md` | CHANGELOG の手順を消し、変更点・`notes`・上限を超えたときの直し方・公開の打ち直し・設定の移行を書く | 12 |
| README 13 本、`AGENTS.md`、`CLAUDE.md`、`docs/versioning-and-distribution.md`、`docs/plugin-development-guide.md`、`docs/specifications/` の 24 本、`.ndf/project.json`、`.ndf/glossary.json`、`.github/workflows/runtime-plugin-validate.yml`、`checks/experimental.py`、`CHANGELOG.md` -、`docs/changelog/before-ndf-v10.md` - | 変更点の参照先を GitHub Release に改め、CHANGELOG を消す | 13 |

テストの保存先は、詳細設計書の「単体テストの観点」の各表にある。各タスクの「対象ファイル」にも書いた。

## タスク分解

変更の種類は機能追加なので、各タスクは今の振る舞いを縛るテストから始める（例: 組み立ての前に、今の本文の取得と単位の振り分けのテストが通ることを確かめてから変える）。

### Task 1: PR の本文から単位ごとの変更点のブロックを組む

- **対象ファイル:** `plugins/ndf/src/ndf/domains/release/notes_decide.py`（新設）、`plugins/ndf/contracts/domains/pr-body.json`、`plugins/ndf/contracts/limits/github.body-chars.json`（新設）、テスト `plugins/ndf/tests/domains/release/test_release_notes.py`（新設）
- **変更内容:** 詳細設計書の「変更点の部品」のうち、組む側の関数（`sections`・`has_notes`・`build`・`render_block`・`digest`・`excess`・`pull_chars`・`unmatched_line`・`placement_lines`）と型を作る（決定 1・決定 2）。セクションの見出し 3 つは `pr-body.json` の行で持ち、コードに文字列リテラルを置かない
- **満たす受け入れ条件:** 2・3・4・5。不変条件 I1
- **進め方:** 失敗するテスト → 通す最小実装 → 整理

### Task 2: ブロックを読み戻し、置き換え、コミットの値と照らす部品を作る

- **対象ファイル:** `plugins/ndf/src/ndf/domains/release/notes_decide.py`、`plugins/ndf/src/ndf/domains/release/record_decide.py`、テスト `plugins/ndf/tests/domains/release/test_release_notes.py`
- **変更内容:** 詳細設計書の「変更点の部品」のうち、読む側の関数（`blocks`・`inner_spans`・`replace_blocks`・`release_body`・`notes_trailer`・`notes_of_message`・`recorded`・`mismatched`）を作る（決定 3）。`record_decide._first_parent_messages` を公開の名前 `first_parent_messages` にする
- **満たす受け入れ条件:** 無し（Task 5〜9 が使う部品。照らし合わせの振る舞いは各タスクで縛る）
- **進め方:** 失敗するテスト → 通す最小実装 → 整理

### Task 3: ブロックの内側に、打つ環境に依らない伏せ字の規則を当てる

- **対象ファイル:** `plugins/ndf/src/ndf/adapters/publish.py`、テスト `plugins/ndf/tests/adapters/test_publish.py`
- **変更内容:** 詳細設計書の「本文の伏せ字」のとおり、`guarded`・`edit_body`・`comment_unchanged` に引数 `steady` を足し、`_steady_scrub`・`whole`・`SteadySecret`・`locate` を作る。`steady` を渡さない呼び手（コメント・Issue の作成）の検査は変えない
- **満たす受け入れ条件:** 無し（不変条件 I4 の伏せ字の部分。設計書のテスト設計の「伏せ字の規則」の行で縛る）
- **進め方:** 失敗するテスト（アカウント名の違う 2 つの環境を差し替えて比べる）→ 通す最小実装 → 整理

### Task 4: 含む PR の本文・コミット・変えたファイルと、単位の外の PR を集める範囲を読む

- **対象ファイル:** `plugins/ndf/src/ndf/domains/release/gather.py`、`plugins/ndf/src/ndf/domains/release/record.py`、`plugins/ndf/src/ndf/domains/release/materials_decide.py`、テスト `plugins/ndf/tests/domains/release/test_release_assemble.py`・`test_release_repos.py`
- **変更内容:** 詳細設計書の「含む PR の取得」のとおり、`pull_facts` で本文を読み（`PullFact.body` を足す）、`included_commits`・`changed_by_pull`・`outside_span` を作る。`outside_span` が使う版上げの PR の探し方 `record.bump_pull`・`_by_branch_name` もここで作る（詳細設計書では「公開」の節にあるが、先に使うのがこのタスクのため）
- **満たす受け入れ条件:** 2（単位への振り分けの材料）・6（本文を読めないときに送出する）。不変条件 I2
- **進め方:** 失敗するテスト（git の履歴の模型と GitHub の偽物で、squash・rebase・`merge_base_branch` の履歴を作る）→ 通す最小実装 → 整理

### Task 5: 版上げの PR の本文に変更点を載せ、CHANGELOG を書かない

- **対象ファイル:** `plugins/ndf/src/ndf/domains/release/assemble.py`、`plugins/ndf/src/ndf/domains/release/materials_decide.py`、`plugins/ndf/src/ndf/domains/release/cli.py`、`plugins/ndf/contracts/causes/github.json`（新設）、`plugins/ndf/contracts/causes/limit.json`（新設）、テスト `plugins/ndf/tests/domains/release/test_release_assemble.py`・`test_release_decide.py`・`test_release_files.py`
- **変更内容:** 詳細設計書の「組み立て」「承認資料」のとおり、`assemble`・`_write` から CHANGELOG の書き込みと引数 `today`・`formats` を外し、`_compose`・`_notes_trailers`・`TooLong` を作る。振り分けの表の 4 行を `_facts` に入れ、承認資料の「利用者向けの変化」にブロックと振り分けの 3 行を出す。`cli._ERRORS` で `TooLong` を `limit` に、組み立ての `GitHubError` を `github` に写す
- **満たす受け入れ条件:** 1・2・3・4・5・6・12。不変条件 I1・I2・I6
- **進め方:** 失敗するテスト（`CHANGELOG.md` を持つ作業場所と持たない作業場所の両方で組み立てる）→ 通す最小実装 → 整理

### Task 6: 承認の提示・回答・判定で、本文のブロックをコミットの値と照らす

- **対象ファイル:** `plugins/ndf/src/ndf/domains/release/trail.py`、`plugins/ndf/src/ndf/domains/release/approval_decide.py`、`plugins/ndf/src/ndf/domains/release/land.py`、テスト `plugins/ndf/tests/domains/release/test_trail.py`・`test_release_approval.py`
- **変更内容:** 詳細設計書の「承認の提示と判定」のとおり、`recorded_notes`・`notes_gap`・`notes_stale` を作り、`judged`・`present`・`answer`・`_review_state`・`Lander._review_refusal`・`Lander._approved_at` で照らす（決定 3）。同じ head のコミットの読み取りは 1 回の実行で 1 度にする
- **満たす受け入れ条件:** 無し（不変条件 I3。承認していない変更点を判定が承認と数えないことを、設計書のテスト設計の I3 の行で縛る）
- **進め方:** 失敗するテスト（本文のブロックを 1 字変えると `stale`、戻すと `approved`）→ 通す最小実装 → 整理

### Task 7: 版上げの PR を閉じずに変更点を組み直すサブコマンドを足す

- **対象ファイル:** `plugins/ndf/src/ndf/domains/release/notes.py`（新設）、`plugins/ndf/src/ndf/domains/release/cli.py`、テスト `plugins/ndf/tests/domains/release/test_release_notes.py`
- **変更内容:** 詳細設計書の「組み直し」のとおり、`rebuild`・`_add_commit`・`_notify_reset`・`cmd_notes` を作る（決定 4）。順序は、知らせのコメント → コミットの追加 → 本文の置き換えとする
- **満たす受け入れ条件:** 6（組み直しで上限を超えたとき）・7。不変条件 I2
- **進め方:** 失敗するテスト（含む PR の本文を差し替えてから打つ。打ち直しで `changed` が偽）→ 通す最小実装 → 整理

### Task 8: 公開の処理が、版上げの PR の本文から Release の本文を作る

- **対象ファイル:** `plugins/ndf/src/ndf/domains/release/tagging.py`、`plugins/ndf/src/ndf/domains/release/record.py`、`plugins/ndf/src/ndf/domains/release/cli.py`、`plugins/ndf/src/ndf/domains/release/changelog_decide.py`（削除）、`plugins/ndf/contracts/limits/github.commit-pulls-retry.json`（新設）、`.github/workflows/release-cd.yml`、テスト `plugins/ndf/tests/domains/release/test_release_repos.py`・`test_release_files.py`・`test_release_decide.py`
- **変更内容:** 詳細設計書の「公開」のとおり、`publish`・`_publish_at`・`_released` を変え、`_release_notes`・`looks_like_bump`・`PublishStopped` を作る（決定 1・決定 3・決定 7）。`cmd_publish` は止まったコミットの SHA と再実行の打ち方と、伏せ字の検査に当たった単位・行番号・規則の種類を書く。書き写す文を確かめる `cmd_notes_check`（`ndf release-steps notes-check`）を作る。CHANGELOG を読まなくなるので `changelog_decide.py` とそのテストを消す。`release-cd.yml` は公開のステップの説明と停止の案内を直す
- **満たす受け入れ条件:** 8・9・10・11・12。不変条件 I4・I5
- **進め方:** 失敗するテスト（時計を差し替え、実時間を待たずに読み直しを確かめる）→ 通す最小実装 → 整理

### Task 9: 承認資料の確認で、読み手役に変更点のブロックを渡さない

- **対象ファイル:** `plugins/ndf/src/ndf/domains/records/reading.py`、`plugins/ndf/src/ndf/domains/docrebuild/gate.py`、`plugins/ndf/src/ndf/domains/docrebuild/gate_decide.py`、`plugins/ndf/contracts/worker/document-rebuild-gate.md`、テスト `plugins/ndf/tests/domains/records/test_reading.py`・`plugins/ndf/tests/domains/docrebuild/test_docrebuild_gate.py`
- **変更内容:** 詳細設計書の「承認資料の確認」のとおり、`mask_notes`・`restore_notes`・`_unmask_material` を作り、`material_hashes`・`material_matches`・`plan_reads`・`verify_worker`・`drive_gate`・`write_records`・`body_edited`・`Run.publish_all` を変える。止まる経路でも、抜けた後の `material.md` が必ずブロックを含むようにする
- **満たす受け入れ条件:** 2（AI の編集なしで載る）。不変条件 I1
- **進め方:** 失敗するテスト（読み手役に渡るファイルにブロックの中身が無く、終了後の資料が元と 1 字も変わらない）→ 通す最小実装 → 整理

### Task 10: CHANGELOG の設定の項目を無くし、残っていれば止めて移行させる

- **対象ファイル:** `plugins/ndf/src/ndf/contracts/settings_renames.py`、`plugins/ndf/src/ndf/domains/settings/renames.py`、`plugins/ndf/src/ndf/domains/settings/cli.py`、`plugins/ndf/src/ndf/core/branch_strategy.py`、`plugins/ndf/src/ndf/domains/release/ndf_settings.py`、`plugins/ndf/src/ndf/domains/release/names_decide.py`、`plugins/ndf/src/ndf/domains/release/route_decide.py`・`version_decide.py`・`__init__.py`、`plugins/ndf/contracts/data/ndf-settings-renames.json`、`plugins/ndf/contracts/domains/ndf-files.json`、`plugins/ndf/contracts/schemas/ndf-settings/{release,project,instructions}.schema.json`、`plugins/ndf/skills/release/schemas/{release,instructions}.schema.json`、`plugins/ndf/skills/development-workflow/schemas/project.schema.json`、`.ndf/instructions.json`、テスト `plugins/ndf/tests/domains/settings/test_renames.py`・`test_cli.py`・`plugins/ndf/tests/domains/release/test_release_names.py`
- **変更内容:** 詳細設計書の「設定」のとおり、その場で消す 3 行を改名表に足し、`drops_in_place` を作り、`removes`・`renames_in_place`・`Rename`・`LegacyKey`・`legacy_keys`・`_apply_row`・`migrate`・`legacy_detail` を変える（決定 5）。`ndf_settings` と `branch_strategy` は項目が残っていれば止まる。`names_decide` から CHANGELOG の見出しの書式を消す。このリポジトリの `.ndf/instructions.json` の `released` をタグの読み方（`source: tags`）にする（設計書の「ai-plugins だけの事情」）。この変更を入れると旧い項目を持つ設定で止まるので、同じタスクで直す
- **満たす受け入れ条件:** 13・14
- **進め方:** 失敗するテスト（3 項目を持つ設定がスキーマで落ち、`migrate --apply` の後に通る。`released.source: tags` は消さない）→ 通す最小実装 → 整理

### Task 11: このリポジトリのスクリプトを CHANGELOG から切り離す

- **対象ファイル:** `scripts/lib/release_map.py`、`scripts/token-usage-snapshot.py`、`scripts/token-usage.py`、`scripts/measure/claude-p-usage.py`、`scripts/check-doc-line-limit.py`、`scripts/check-doc-staleness.py`、`scripts/validate-runtime-plugins.sh`、テスト `scripts/tests/test_token_usage_snapshot.py`・`test_token_usage.py`・`test_claude_p_usage.py`・`test_doc_line_limit.py`・`test_doc_staleness.py`・`doc_staleness_helpers.py`
- **変更内容:** 詳細設計書の「このリポジトリのスクリプト」のとおり、`release_commit_prs` を作り、`changelog_prs` を消し、寄せ方の値を `changelog` から `release_commit` にする（決定 6）。`token-usage-snapshot.py` の引数 `--changelog` を消し、「表に出ない版」の注記をタグから作る。`CHANGELOG.md` の行の上限の規則と更新情報の文を消す。ただし `scripts/check-doc-line-limit.py` の除外の一覧（`EXEMPT`）から `CHANGELOG.md` を外す変更は、この Task では行わず Task 13 で行う（ファイルを消すのと同じコミットにしないと、どちらの順でも行の上限の検査が落ちる。2026-11-30 に conductor が決めた）
- **満たす受け入れ条件:** 20・21
- **進め方:** 失敗するテスト（リリースのコミットの行を持つ git の履歴の模型）→ 通す最小実装 → 整理。条件 21 は、11.0.49〜11.0.58 の対応づけを変更の前後で比べた結果を単位の PR の本文に載せる

### Task 12: 手順書と NDF の文書を、変更点と GitHub Release に合わせる

- **対象ファイル:** `plugins/ndf/skills/release/SKILL.md`・`references/release-steps.md`・`references/form-package-plugin.md`・`references/instruction-files.md`、`plugins/ndf/skills/pr/SKILL.md`、`plugins/ndf/skills/development-workflow/references/production-merge.md`・`waiting.md`・`glossary.md`、`plugins/ndf/skills/document-style/SKILL.md`、`plugins/ndf/skills/quality-gates/references/design-match.md`、`plugins/ndf/docs/contracts/ndf-settings.md`、`docs/glossary/glossary.json`、`docs/glossary/ndf-release.md`
- **変更内容:** 詳細設計書の「手順書・文書」の表の上 3 行と用語集の行のとおり、CHANGELOG を書く・読む・組み直す手順を消し、変更点・`notes`・上限を超えたときの直し方・公開が止まったときの再実行・止まったバージョンの変更点の届け方・`## 置き換える箇条` の書き方・設定の移行を書く。`release` の手順は、移行の手順に載せたコマンドの確認を版上げの PR の本文に対して行う
- **満たす受け入れ条件:** 15
- **進め方:** テスト駆動を適用しない（文書の変更。`.md` の文言を照合するテストは書かない）。手順書に書くコマンドは書く前に実行して確かめ、参照切れはチェックスクリプトと `ndf check` で見る

### Task 13: リポジトリの文書の参照を GitHub Release に改め、CHANGELOG を消す

- **対象ファイル:** `README.md`、`plugins/ndf/README.md`、`plugins/playwright-kit/README.md`、`plugins/mcp/mcp-{aws-docs,bigquery,chrome-devtools,dbhub,devin,markitdown,notion,playwright,redash,serena}/README.md`、`AGENTS.md`、`CLAUDE.md`、`docs/versioning-and-distribution.md`、`docs/plugin-development-guide.md`、`docs/specifications/` の 24 本（設計書の「設計の結果」の一覧）、`.ndf/project.json`、`.ndf/glossary.json`、`.github/workflows/runtime-plugin-validate.yml`、`plugins/ndf/src/ndf/checks/experimental.py`、`scripts/check-doc-line-limit.py`（`EXEMPT` だけ）、テスト `plugins/ndf/tests/checks/test_experimental.py`、`CHANGELOG.md`（削除）、`docs/changelog/before-ndf-v10.md`（削除）
- **変更内容:** README の更新情報の参照先を GitHub Releases の一覧（ https://github.com/devbasex/ai-plugins/releases ）にする。指示書・版とリリースの文書・今の振る舞いを述べる確定仕様の `CHANGELOG.md` の参照を、変更点と GitHub Release に改める。`.ndf/project.json`・`.ndf/glossary.json`・`runtime-plugin-validate.yml` と `experimental.DOC_FILES`、`scripts/check-doc-line-limit.py` の `EXEMPT` から `CHANGELOG.md` を外し、2 つのファイルを消す（`EXEMPT` の変更と `CHANGELOG.md` の削除は同じコミットにする。Task 11 から移した）。設計書の「設計の結果」の「変えないファイル」は触らない
- **満たす受け入れ条件:** 16・17・18・19・22
- **進め方:** テスト駆動を適用しない（文書と設定の変更）。`experimental.DOC_FILES` だけは、`test_experimental.py` を先に直してから変える。条件 16〜19 は `git ls-files` と受け入れ条件 18 のコマンドを打った結果を単位の PR の本文に載せ、条件 22 は全体テスト・`claude plugin validate .`・CI で確かめる

## レビューの単位

| 単位 | 含むタスク | 満たす受け入れ条件 | 見込みの差分の行数 | 実行順 | 先に要る単位 | マージの順 | 実際の行数 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 変更点を組む部品 | Task 1 | 4882:2・4882:3・4882:4・4882:5 | 450 | 1 | 無し | 1 |  |
| ブロックの読み戻しと照合 | Task 2 | 無し | 350 | 2 | 変更点を組む部品（notes_decide.py と test_release_notes.py を同じく触り、読み戻すブロックの形を先の単位の render_block が決める） | 4 |  |
| ブロックの伏せ字 | Task 3 | 無し | 250 | 1 | 無し | 2 |  |
| 含む PR の取得 | Task 4 | 4882:2・4882:6 | 600 | 3 | ブロックの読み戻しと照合（record._by_branch_name が notes_decide.notes_of_message で Ndf-Notes の行を読み、outside_span が record_decide.first_parent_messages を使う） | 5 |  |
| 組み立て | Task 5 | 4882:1・4882:2・4882:3・4882:4・4882:5・4882:6・4882:12 | 750 | 4 | 変更点を組む部品（_compose が notes_decide.build と excess を呼ぶ）、ブロックの伏せ字（_compose と _open_pr が Publisher.guarded と edit_body に steady を渡す）、含む PR の取得（_facts が pull_facts の本文・changed_by_pull・outside_span を使い、materials_decide.py と test_release_assemble.py を同じく触る） | 8 |  |
| 承認の照らし合わせ | Task 6 | 無し | 450 | 3 | ブロックの読み戻しと照合（notes_gap が notes_decide.recorded と mismatched を使う）、ブロックの伏せ字（present が提示のコメントに steady=notes_decide.inner_spans を渡す） | 6 |  |
| 組み直し | Task 7 | 4882:6・4882:7 | 500 | 5 | 組み立て（rebuild が組み立てと同じ変更点の組み方と TooLong を使い、cli.py を同じく触る）、承認の照らし合わせ（rebuild が承認済みかを land.approval_state で読み、_notify_reset が trail の印つきのコメントの判定を使う） | 9 |  |
| 公開 | Task 8 | 4882:8・4882:9・4882:10・4882:11・4882:12 | 700 | 6 | ブロックの伏せ字（_release_notes が Publisher.guarded に steady=whole を渡す）、含む PR の取得（_release_notes が record.bump_pull で版上げの PR を探し、record.py と test_release_repos.py を同じく触る）、組み直し（cli.py を同じく触り、cmd_publish の停止の写し方を cmd_notes の後で足す） | 10 |  |
| 承認資料の確認 | Task 9 | 4882:2 | 450 | 3 | ブロックの読み戻しと照合（mask_notes と restore_notes が notes_decide.blocks を使う）、ブロックの伏せ字（Run.publish_all が --gate release で steady=notes_decide.inner_spans を渡す） | 7 |  |
| 設定の項目の削除と移行 | Task 10 | 4882:13・4882:14 | 550 | 7 | 組み立て（assemble が ndf_settings.changelog_path と names_decide.changelog_heading を読まなくなってから項目を消す）、公開（tagging が CHANGELOG を読まなくなってから見出しの書式を消す） | 11 |  |
| このリポジトリのスクリプト | Task 11 | 4882:20・4882:21 | 450 | 1 | 無し | 3 |  |
| 手順書と NDF の文書 | Task 12 | 4882:15 | 450 | 8 | 組み直し（手順書がサブコマンド notes の打ち方と出力を説明する）、公開（手順書が公開の停止と再実行の打ち方を説明する）、設定の項目の削除と移行（ndf-settings.md と手順書が消した項目と ndf settings migrate の移行を説明する） | 12 |  |
| リポジトリの文書と CHANGELOG の削除 | Task 13 | 4882:16・4882:17・4882:18・4882:19・4882:22 | 400 | 9 | このリポジトリのスクリプト（token-usage-snapshot.py と文書の検査のスクリプトが CHANGELOG.md を読まなくなってから消す）、手順書と NDF の文書（確定仕様と README が指す手順書の記述を先に直す） | 13 |  |

単位の外: #4882:23（リリース後、リリース後テスト）

見込みの行数は追加と削除の和で、Task 13 で丸ごと消す `CHANGELOG.md`（4,189 行）と `docs/changelog/before-ndf-v10.md`（488 行）は数えない。ファイルの削除はレビューで読む中身が無く、分けても読む量が減らないためである。実際の行数は次のコマンドで数える。

```bash
git diff --shortstat <ベース>...HEAD -- . ':(exclude)CHANGELOG.md' ':(exclude)docs/changelog/before-ndf-v10.md' ':(exclude)uv.lock'
```

## 並列と直列

| 実行順 | この実行順の単位 | 並列に流れる単位（依存が無く、触るファイルが重ならない） | 直列に残す依存と理由 |
| --- | --- | --- | --- |
| 1 | 変更点を組む部品、ブロックの伏せ字、このリポジトリのスクリプト | 変更点を組む部品: ブロックの伏せ字、このリポジトリのスクリプト<br>ブロックの伏せ字: 変更点を組む部品、ブロックの読み戻しと照合、含む PR の取得、このリポジトリのスクリプト<br>このリポジトリのスクリプト: 変更点を組む部品、ブロックの読み戻しと照合、ブロックの伏せ字、含む PR の取得、組み立て、承認の照らし合わせ、組み直し、公開、承認資料の確認、設定の項目の削除と移行、手順書と NDF の文書 | 無し |
| 2 | ブロックの読み戻しと照合 | ブロックの読み戻しと照合: ブロックの伏せ字、このリポジトリのスクリプト | 変更点を組む部品 → ブロックの読み戻しと照合: notes_decide.py と test_release_notes.py を同じく触り、読み戻すブロックの形を先の単位の render_block が決める |
| 3 | 含む PR の取得、承認の照らし合わせ、承認資料の確認 | 含む PR の取得: ブロックの伏せ字、承認の照らし合わせ、承認資料の確認、このリポジトリのスクリプト<br>承認の照らし合わせ: 含む PR の取得、組み立て、承認資料の確認、このリポジトリのスクリプト<br>承認資料の確認: 含む PR の取得、組み立て、承認の照らし合わせ、組み直し、公開、設定の項目の削除と移行、このリポジトリのスクリプト、手順書と NDF の文書、リポジトリの文書と CHANGELOG の削除 | ブロックの読み戻しと照合 → 含む PR の取得: record._by_branch_name が notes_decide.notes_of_message で Ndf-Notes の行を読み、outside_span が record_decide.first_parent_messages を使う<br>ブロックの読み戻しと照合 → 承認の照らし合わせ: notes_gap が notes_decide.recorded と mismatched を使う<br>ブロックの伏せ字 → 承認の照らし合わせ: present が提示のコメントに steady=notes_decide.inner_spans を渡す<br>ブロックの読み戻しと照合 → 承認資料の確認: mask_notes と restore_notes が notes_decide.blocks を使う<br>ブロックの伏せ字 → 承認資料の確認: Run.publish_all が --gate release で steady=notes_decide.inner_spans を渡す |
| 4 | 組み立て | 組み立て: 承認の照らし合わせ、承認資料の確認、このリポジトリのスクリプト | 変更点を組む部品 → 組み立て: _compose が notes_decide.build と excess を呼ぶ<br>ブロックの伏せ字 → 組み立て: _compose と _open_pr が Publisher.guarded と edit_body に steady を渡す<br>含む PR の取得 → 組み立て: _facts が pull_facts の本文・changed_by_pull・outside_span を使い、materials_decide.py と test_release_assemble.py を同じく触る |
| 5 | 組み直し | 組み直し: 承認資料の確認、このリポジトリのスクリプト | 組み立て → 組み直し: rebuild が組み立てと同じ変更点の組み方と TooLong を使い、cli.py を同じく触る<br>承認の照らし合わせ → 組み直し: rebuild が承認済みかを land.approval_state で読み、_notify_reset が trail の印つきのコメントの判定を使う |
| 6 | 公開 | 公開: 承認資料の確認、このリポジトリのスクリプト | ブロックの伏せ字 → 公開: _release_notes が Publisher.guarded に steady=whole を渡す<br>含む PR の取得 → 公開: _release_notes が record.bump_pull で版上げの PR を探し、record.py と test_release_repos.py を同じく触る<br>組み直し → 公開: cli.py を同じく触り、cmd_publish の停止の写し方を cmd_notes の後で足す |
| 7 | 設定の項目の削除と移行 | 設定の項目の削除と移行: 承認資料の確認、このリポジトリのスクリプト | 組み立て → 設定の項目の削除と移行: assemble が ndf_settings.changelog_path と names_decide.changelog_heading を読まなくなってから項目を消す<br>公開 → 設定の項目の削除と移行: tagging が CHANGELOG を読まなくなってから見出しの書式を消す |
| 8 | 手順書と NDF の文書 | 手順書と NDF の文書: 承認資料の確認、このリポジトリのスクリプト | 組み直し → 手順書と NDF の文書: 手順書がサブコマンド notes の打ち方と出力を説明する<br>公開 → 手順書と NDF の文書: 手順書が公開の停止と再実行の打ち方を説明する<br>設定の項目の削除と移行 → 手順書と NDF の文書: ndf-settings.md と手順書が消した項目と ndf settings migrate の移行を説明する |
| 9 | リポジトリの文書と CHANGELOG の削除 | リポジトリの文書と CHANGELOG の削除: 承認資料の確認 | このリポジトリのスクリプト → リポジトリの文書と CHANGELOG の削除: token-usage-snapshot.py と文書の検査のスクリプトが CHANGELOG.md を読まなくなってから消す<br>手順書と NDF の文書 → リポジトリの文書と CHANGELOG の削除: 確定仕様と README が指す手順書の記述を先に直す |

## リファクタリングの時機

| 時機 | 対象 | 理由 |
| --- | --- | --- |
| 実装の前（プレリファクタリング） | しない | 触る src のファイルで最も大きいのは `land.py`（789 行）と `gate.py`（752 行）で、足す見込み（それぞれ約 40 行と約 70 行）を足してもファイルの上限 1,000 行の内に収まる。同じファイルを触るタスクの割合は、最も多い `cli.py`（611 行）で 13 タスク中 3 つ（Task 5・7・8）で、足すのはそれぞれ 1 関数か対応表の行だけである。`tests/domains/release/` のテストは 413 件ある |
| 実装の中 | 各タスクで行う | `tdd-cycle` のリファクタリングのステップ |
| スプリントの終わり（cross-refactoring） | `Ndf-Notes` の行と既存の `Ndf-Unit-Pulls`・`Ndf-Included-Pulls` の行の読み書き（`notes_decide.py`・`record_decide.py`）、版上げの PR の探し方（`record.bump_pull` と `tagging` の `_landed_here`） | 行の読み書きは Task 2 が既存と別の関数で足し、探し方は Task 4 と Task 8 が別の単位で使うので、同じ形の処理が重なりやすい |

## リスクと対処

| リスク | 対処 |
| --- | --- |
| リリースに含む PR の範囲の誤りを直す別の変更（#4660 https://github.com/devbasex/ai-plugins/issues/4660 ・#4279 https://github.com/devbasex/ai-plugins/issues/4279 ）が `gather.py` を変える | 先にマージされた側に合わせる（設計書の「影響と危険」）。Task 4 の着手の時点で、2 つの課題の PR がマージ済みかを確かめる |
| Task 10 を入れた時点で、旧い項目を持つ設定を読むコマンドが止まる | このリポジトリの `.ndf/instructions.json` を Task 10 で直し、`.ndf/project.json` には `changelog_heading` が無いことを確かめた（`grep -n changelog .ndf/*.json`） |
| `test_docrebuild_gate.py` は 910 行あり、Task 9 のテストを足すと 1,000 行を超えうる | ファイルの上限の検査（`plugins/ndf/src/ndf/checks/rules.json` の `structure.max_lines`）が当たるのは src のモジュールである。テストのファイルが長くなりすぎるときは、Task 9 の中で新しいテストのファイルに分け、その理由を単位の PR に書く |
| 13 の単位のうち 10 が、見込みの行数で目安の 400 行を超える（最も大きいのは組み立ての 750 行と公開の 700 行。上限の 1,000 行はどれも超えない） | 1,000 行を超えそうになったら、単位の中のタスクの依存の向きで分ける案を `ndf plan units check` の `split` から選び、承認を取り直す |
| この変更を含むリリースは、旧い NDF の組み立てで版上げの PR が作られうる | 受け入れ条件 23 はリリース後テストで確かめる（要求仕様の「リリース後の確認の計画」）。単位の表には載せない |

## 切り戻し手順

- 各単位は revert 1 つで戻せる。データの移行は無い
- Task 10 を戻すと、利用者が `ndf settings migrate --apply` で消した項目は戻らない。項目が無くても旧い版は既定値で読むので、戻した後も動く
- Task 13 で消した `CHANGELOG.md` は revert で戻る。全文は git の履歴とタグ（`ndf--v11.0.58` など）にも残る

## 完了の定義

- [ ] 受け入れ条件 1〜22 をすべて満たし、条件ごとに検証手段と結果が対応している。23 はリリース後テストで確かめる
- [ ] 不変条件 I1〜I6 を縛るテストが通っている
- [ ] 単位ごとに変えた範囲のテストと `ndf check` が通り、スプリントの全体テストが通っている（`standard` の検証の段階。詳細は `quality-gates`）
