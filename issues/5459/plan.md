# design: 画面を変える設計を、画面の画像を見て承認できるようにするの実装計画（#5459）

受け入れ条件のハッシュ値: #5459=9dafff03923e

## 関連リンク

- 要求仕様: [requirements.md](./requirements.md)（課題 https://github.com/devbasex/ai-plugins/issues/5459 ）。受け入れ条件は `5459:<番号>` で指す。番号は要求仕様書の受け入れ条件の番号である
- 設計書: [design.md](./design.md)。詳細設計書: [design-detail.md](./design-detail.md)
- モード: `standard`（設定の項目と工程のステップを足して公開インタフェースが変わり、触るファイルが 31 あるため）

## 修正対象

詳細設計書の「モジュールマップ」の表と、構成要素ごとの関数の仕様からコピーする。関数ごとの入力・返り・異常系は詳細設計書にあるので、ここにはコピーしない。

| ファイル | 変える中身 |
| --- | --- |
| `plugins/ndf/src/ndf/domains/records/screen_mock_rules.py`（新設） | 判定（副作用なし）。`settings_of`・`section_of`・`touched`・`judge`・`block_of`・`body_with`・`outside_of`・`outputs_of`・`_span` と、型 `MockError`・`Image`・`Section`・`Folder`・`Verdict` |
| `plugins/ndf/src/ndf/domains/records/screen_mock.py`（新設） | 読み書き。`gate`・`by_pr`・`_read`・`_mock_paths`・`_publish` |
| `plugins/ndf/src/ndf/domains/records/cli.py` | `_design_mock` を新設し、`_add_design` に `design mock` を登録する |
| `plugins/ndf/src/ndf/domains/records/__init__.py` | 責務の表に「画面モックの判定と掲載」の行を足す |
| `plugins/ndf/src/ndf/progress/design_record.py` | `STALE_STEPS` に `design-mock` を足す |
| `plugins/ndf/src/ndf/progress/gate/asking.py` | `mock_lines`・`_mock_section` を新設し、`material` で「## MVV 判定」の欄の後に足す |
| `plugins/ndf/contracts/workflow/stages/document-review.json` | `docs-ci` と `design-mvv` の間にステップ `design-mock`（`modes: ["standard"]`）を置く |
| `plugins/ndf/contracts/workflow/context.schema.json` | `$defs/screen_mock` を足す |
| `plugins/ndf/contracts/schemas/result.schema.json` | `outputs.screen_mock` を足す |
| `plugins/ndf/contracts/schemas/io/records.args.schema.json`・`records.result.schema.json` | `design mock` の引数（生成）と結果の形 |
| `plugins/ndf/contracts/schemas/ndf-settings/design.schema.json`（新設） | `.ndf/design.json` の形 |
| `plugins/ndf/contracts/domains/ndf-files.json`・`pr-body.json` | 行 `design-settings`・`design-mock`・`screen-mock` を足す |
| `plugins/ndf/docs/contracts/index.md`・`commands.md`・`files.md`・`ndf-settings.md` | `ndf check --write-spec` で作り直す |
| `plugins/ndf/skills/design/SKILL.md`・`references/screen-mock.md`（新設）・`deliverables.md`・`interface-ui.md`・`design-template.md`・`design-writing.md` | 画面モックを求める手順と書き方 |
| `plugins/ndf/skills/requirements-design/references/document-roles.md` | 画面を変える変更は設計書を省く条件に当たらない |
| `plugins/ndf/skills/development-workflow/SKILL.md`・`references/approval-request.md`、`plugins/ndf/skills/pr/SKILL.md` | 承認資料の欄と、工程のプランを使わないときの打ち方 |
| `plugins/ndf/tests/domains/records/test_screen_mock.py`（新設）・`tests/progress/test_screen_mock_material.py`（新設）・`tests/progress/test_design_record.py` | 詳細設計書の「単体テストの観点」と設計書の「テスト設計」の行 |

見込みの行数は追加と削除の和である。工程が書く `issues/5459/` と、`ndf check --write-spec` が作る `plugins/ndf/docs/contracts/*.md`・`records.args.schema.json` は数えない。数えるコマンドは次のとおりである。

```bash
git diff --shortstat <ベース>...HEAD -- . ':(exclude,glob)issues/[0-9]*/**' ':(exclude)plugins/ndf/docs/contracts' ':(exclude)plugins/ndf/contracts/schemas/io/records.args.schema.json'
```

## タスク分解

分け方と順番の理由: 種類は機能追加なので、最初に今の振る舞いを縛る退行テスト（開始済みのスプリントのスナップショットが `docs-ci` の後に `design-mvv` へ進む）を置く。続きは詳細設計書の依存の向き（`cli` → `screen_mock` → `screen_mock_rules`）を下から積む。設定の形と見出しの定数を先に置くのは、判定・コマンド・承認資料のどれもがそれを読むためである。工程のステップは、打つコマンドができてから定義へ足す。先に足すと、新しく始めたスプリントが存在しないコマンドで止まる。手順書は最後に置き、書いたコマンドを実装のとおりに打って確かめる（受け入れ条件 7）。

### Task 1: 開始済みのスナップショットが今の順に進むことを縛る退行テスト

- **対象ファイル:** `plugins/ndf/tests/progress/test_design_record.py`
- **変更内容:** 退行テストを足す。縛るのは、`design-mock` を持たない工程の定義のスナップショットで始めたステートマシンが、`docs-ci` を終えた後に `design-mvv` へ進むことである（設計書のテスト設計の「進行中のスプリント」の前半）
- **満たす受け入れ条件:** 5459:16
- **進め方:** 今の実装で通るテストを書いてコミットする。Task 5 でステップを足した後も通り続けることで退行を縛る

### Task 2: 設定のスキーマと保存先の表を置き、設定を読む

- **対象ファイル:** `plugins/ndf/contracts/schemas/ndf-settings/design.schema.json`（新設）・`plugins/ndf/contracts/domains/ndf-files.json`・`plugins/ndf/contracts/domains/pr-body.json`・`plugins/ndf/src/ndf/domains/records/screen_mock_rules.py`（`settings_of` と `MockError`）・`plugins/ndf/tests/domains/records/test_screen_mock.py`・`plugins/ndf/docs/contracts/index.md`・`files.md`・`ndf-settings.md`
- **変更内容:** 詳細設計書の「設定のスキーマと保存先の表」のとおりに 3 つの規約を置き、`settings_of` を書く。規約のページは `ndf check --write-spec` で作り直す
- **満たす受け入れ条件:** 5459:13・5459:16
- **進め方:** `settings_of` の単体テスト（今の `representative_repos` だけの設定で None、形の違う設定で `MockError`）→ 通す最小の実装 → 整理

### Task 3: 画面を変えるか・不足・本文のセクションを決める

- **対象ファイル:** `plugins/ndf/src/ndf/domains/records/screen_mock_rules.py`・`plugins/ndf/tests/domains/records/test_screen_mock.py`
- **変更内容:** 詳細設計書の「画面モックの判定」の関数（`section_of`・`touched`・`judge`・`block_of`・`body_with`・`outside_of`・`outputs_of`・`_span`）と型を書く
- **満たす受け入れ条件:** 5459:11・5459:13・5459:14・5459:15・5459:16
- **進め方:** 詳細設計書の「単体テストの観点」の行ごとに、失敗するテスト → 通す最小の実装 → 整理。`judge` は設計書のテスト設計の 13・14・15・16 の行から、`body_with` は 11・I4 の行（2 回打っても同じ本文）から始める

### Task 4: コマンド `ndf records design mock` で PR の本文に画像を載せ、不足で止める

- **対象ファイル:** `plugins/ndf/src/ndf/domains/records/screen_mock.py`（新設）・`cli.py`・`__init__.py`・`plugins/ndf/contracts/workflow/context.schema.json`・`plugins/ndf/contracts/schemas/result.schema.json`・`plugins/ndf/contracts/schemas/io/records.args.schema.json`・`records.result.schema.json`・`plugins/ndf/docs/contracts/index.md`・`commands.md`・`plugins/ndf/tests/domains/records/test_screen_mock.py`
- **変更内容:** 詳細設計書の「画面モックのコマンド」の関数を書き、結果の形を規約に足す。引数のスキーマと規約のページは `ndf check --write-spec` で作り直す
- **満たす受け入れ条件:** 5459:11・5459:13・5459:14・5459:16
- **進め方:** git の一時リポジトリと GitHub の偽物を使う単体テスト（無効で何も無いと GitHub を 1 回も呼ばない、head が違うと `approval_stale`、不足があると本文を書いた後に `check_failed`）→ 通す最小の実装 → 整理

### Task 5: 工程「ドキュメントレビュー」にステップ `design-mock` を置き、流し直しの対象にする

- **対象ファイル:** `plugins/ndf/contracts/workflow/stages/document-review.json`・`plugins/ndf/src/ndf/progress/design_record.py`（`STALE_STEPS`）・`plugins/ndf/tests/progress/test_design_record.py`
- **変更内容:** 詳細設計書の「工程の定義と承認の記録」のとおりにステップと定数を足す
- **満たす受け入れ条件:** 5459:13・5459:16
- **進め方:** 失敗するテスト（`design-mock` の `approval_stale` で `design-pr-review` から `design-gate` までが未了に戻る、スナップショットが `design-mock` を持てば `docs-ci` の後に `design-mock` へ進む）→ 定義と定数を足す → Task 1 のテストも通ることを確かめる

### Task 6: 設計承認ゲートの承認資料に「画面モック」の欄を出す

- **対象ファイル:** `plugins/ndf/src/ndf/progress/gate/asking.py`（`mock_lines`・`_mock_section`・`material`）・`plugins/ndf/tests/progress/test_screen_mock_material.py`（新設）
- **変更内容:** 詳細設計書の「承認資料の組み立て」の関数を書く
- **満たす受け入れ条件:** 5459:12
- **進め方:** 失敗するテスト（出力を持つ資料に絶対 URL の欄が出る、出力が無いと欄が出ない、head が違うと画像を載せない）→ 通す最小の実装 → 整理

### Task 7: 画面モックの参照文書と、画面モックを求める手順書

- **対象ファイル:** `plugins/ndf/skills/design/references/screen-mock.md`（新設）・`plugins/ndf/skills/design/SKILL.md`・`references/deliverables.md`・`interface-ui.md`・`design-template.md`・`design-writing.md`・`plugins/ndf/skills/requirements-design/references/document-roles.md`・`plugins/ndf/skills/development-workflow/SKILL.md`・`references/approval-request.md`・`plugins/ndf/skills/pr/SKILL.md`
- **変更内容:** 詳細設計書の「手順書」の表のとおりに書く
- **満たす受け入れ条件:** 5459:1〜5459:10・5459:12（1・2・3・4・5・6・7・8・9・10・12）
- **進め方:** 手順書は文言のテストを書かない（`AGENTS.md` の「DON'T」）。撮影と測定のコマンドは、見本の HTML で書いたとおりに打ち、2 つの幅の PNG ができ、日本語が日本語の字形で描かれることを確かめる（受け入れ条件 7・9）。`python3 scripts/check-skill-frontmatter.py` と `ndf check` を通す

## レビューの単位

分け方の理由: 合わせた見込みは約 1,600 行で、上限の 1,000 行を超える。そこで、詳細設計書の依存の向き（規約と判定 → コマンド → 工程と承認資料 → 手順書）で分けた。どの単位も単独でテストが通り、マージした後も既存の振る舞いを変えない（ステップは「工程」の単位まで定義に載らず、コマンドは打たれない）。退行テスト（Task 1）は小さいので、最初の単位「設定」にまとめた。「工程」と「承認資料」は触るファイルが重ならず、どちらも「コマンド」の後で並列に流せる。「コマンド」は見込みが 420 行で、目安の 400 行を少し超える。それでも分けない。コマンドのエントリポイント（`cli.py`）と読み書き（`screen_mock.py`）と結果の形（スキーマ）は、片方だけでは動かず単独でテストできないためである。

| 単位 | 含むタスク | 満たす受け入れ条件 | 見込みの差分の行数 | 実行順 | 先に要る単位 | マージの順 | 実際の行数 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 設定 | Task 1・2 | 5459:13・5459:16 | 210 | 1 | 無し | 1 |  |
| 判定 | Task 3 | 5459:11・5459:13・5459:14・5459:15・5459:16 | 380 | 2 | 設定（判定が設定の読み方（settings_of）と pr-body.json の見出しを使い、同じテストのファイルを触る） | 2 |  |
| コマンド | Task 4 | 5459:11・5459:13・5459:14・5459:16 | 420 | 3 | 判定（コマンドが判定（judge・block_of・body_with）を呼び、同じテストのファイルを触る） | 3 |  |
| 工程 | Task 5 | 5459:13・5459:16 | 70 | 4 | コマンド（ステップ design-mock がコマンド ndf records design mock --design-gate を打つ）、設定（同じテストのファイル test_design_record.py を触り、退行テストの後に流し直しのテストを足す） | 4 |  |
| 承認資料 | Task 6 | 5459:12 | 160 | 4 | コマンド（欄がステップの出力の形（context.schema.json の $defs/screen_mock）を読む） | 5 |  |
| 手順書 | Task 7 | 5459:1・5459:2・5459:3・5459:4・5459:5・5459:6・5459:7・5459:8・5459:9・5459:10・5459:12 | 380 | 5 | コマンド（手順書がコマンド ndf records design mock --pr の打ち方を書く）、承認資料（approval-request.md が承認資料に出る欄の形を書く） | 6 |  |

## 並列と直列

| 実行順 | この実行順の単位 | 並列に流れる単位（依存が無く、触るファイルが重ならない） | 直列に残す依存と理由 |
| --- | --- | --- | --- |
| 1 | 設定 | 設定: 無し | 無し |
| 2 | 判定 | 判定: 無し | 設定 → 判定: 判定が設定の読み方（settings_of）と pr-body.json の見出しを使い、同じテストのファイルを触る |
| 3 | コマンド | コマンド: 無し | 判定 → コマンド: コマンドが判定（judge・block_of・body_with）を呼び、同じテストのファイルを触る |
| 4 | 工程、承認資料 | 工程: 承認資料、手順書<br>承認資料: 工程 | コマンド → 工程: ステップ design-mock がコマンド ndf records design mock --design-gate を打つ<br>設定 → 工程: 同じテストのファイル test_design_record.py を触り、退行テストの後に流し直しのテストを足す<br>コマンド → 承認資料: 欄がステップの出力の形（context.schema.json の $defs/screen_mock）を読む |
| 5 | 手順書 | 手順書: 工程 | コマンド → 手順書: 手順書がコマンド ndf records design mock --pr の打ち方を書く<br>承認資料 → 手順書: approval-request.md が承認資料に出る欄の形を書く |

## リファクタリングの時機

| 時機 | 対象 | 理由 |
| --- | --- | --- |
| 実装の前（準備のリファクタリング） | しない | 既存のファイルへの変更はどれも関数か定数を足すだけである。触る既存のコードは `cli.py` 834 行・`asking.py` 819 行・`design_record.py` 374 行で、同じ既存のファイルを触るタスクは 7 つのうち最大 2 つ（`test_design_record.py`）。`test_design_record.py` のテストは 19 個ある |
| 実装の中 | 各タスクで行う | `tdd-cycle` のリファクタリングのステップ |
| スプリントの終わり（cross-refactoring） | `asking.py` の `mock_lines` と `mvv_lines`（同じ組み方の欄）、`screen_mock_rules._span` と `release.notes_decide` のセクションの境界、3 つの単位が触る `test_screen_mock.py` | どれも同じ形の処理が 2 か所に分かれるか、複数の単位が同じファイルを積み重ねる |

## リスクと対処

| リスク | 対処 |
| --- | --- |
| 承認資料の定義を作り直す課題 #2721（ https://github.com/devbasex/ai-plugins/issues/2721 ）と、`approval-request.md`・`asking.py` が重なる | この変更は「画面モック」の欄を足すだけにする（設計書の「影響と危険」）。先にマージされた側に合わせて取り込む |
| `ndf check --write-spec` が作るページが、単位ごとに同じファイル（`index.md`）を書き換える | 単位を直列にし、各単位で作り直してコミットする |

## 完了の定義

- [ ] 受け入れ条件（5459:1〜5459:16）をすべて満たし、条件ごとに確かめ方と結果が対応している
- [ ] `uv run --frozen --project . --all-extras pytest plugins/ndf/tests -q -n 4`、`python3 scripts/check-skill-frontmatter.py`、`ndf check`、`claude plugin validate .` が通る
- [ ] 手動確認: 参照文書のコマンドで撮った見本の PNG を本文に載せた PR を GitHub の画面で開き、画像が表示され日本語が日本語の字形で描かれている（受け入れ条件 7・9・11）
