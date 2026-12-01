# #5009: ndf progress show の工程の一覧に、失敗した工程の原因を載せる

受け入れ条件のハッシュ値: #5009=2ebefa63f179

## 関連リンク

- 要求仕様: [issue-5009-requirements.md](./issue-5009-requirements.md)（課題 https://github.com/devbasex/ai-plugins/issues/5009 ）。受け入れ条件は `5009:<番号>` で指す。番号は要求仕様書の受け入れ条件の番号である
- 設計書: [issue-5009-design.md](./issue-5009-design.md)。詳細設計は設計書の「どこを変えるか」に畳んである（新設する関数 1・シグネチャを変える関数 0）
- モード: `standard`（`ndf progress show` の出力の規約にキーを足し、スプリントの課題が 3 件あるため）

## 修正対象

設計書の「どこを変えるか」の表から引き写す。

| ファイル | 変える中身 |
| --- | --- |
| `plugins/ndf/src/ndf/progress/command.py` | `_cause` を新設する。`_row` の責務を変え、1 行に `cause` を足す（シグネチャは変えない） |
| `plugins/ndf/contracts/schemas/io/progress.result.schema.json` | `items` の要素の `properties` に `cause`（`kind` と `detail` を持つ object か null）を足す |
| `plugins/ndf/docs/contracts/commands.md` | `ndf check --write-spec` で作り直す。手で書かない |
| `plugins/ndf/tests/progress/test_progress_show_cause.py`（新設） | 受け入れ条件 1〜5 を縛る |

見込みの行数は追加と削除の和である。工程が書く `issues/issue-*` と、`ndf check --write-spec` で作り直す `commands.md` は数えない（`git diff --shortstat <ベース>...HEAD -- . ':(exclude)issues/issue-*' ':(exclude)plugins/ndf/docs/contracts/commands.md'`）。

## タスク分解

### Task 1: 工程の一覧の今のキーと値を縛る退行テスト
- **対象ファイル:** `plugins/ndf/tests/progress/test_progress_show_cause.py`
- **変更内容:** 失敗の事象を持つスプリントで、`ndf progress show` の失敗した工程の項目が今の 8 つのキー（`stage`・`phase`・`state`・`label`・`at`・`reason`・`gates`・`outputs`）を今の値で持つことを縛るテストを足す
- **満たす受け入れ条件:** 5009:6
- **進め方:** 今の振る舞いで通るテストを書いてコミットする。既存の `pytest plugins/ndf/tests/progress -k show` の 40 件が通ることも確かめる

### Task 2: 失敗した工程の項目に原因を載せる
- **対象ファイル:** `plugins/ndf/src/ndf/progress/command.py`・`plugins/ndf/contracts/schemas/io/progress.result.schema.json`・`plugins/ndf/tests/progress/test_progress_show_cause.py`
- **変更内容:** `_cause` を新設し、`_row` が 1 行に `cause` を足す。状態が失敗で、中身の `cause` が `kind` と `detail` の文字列を持つときだけ載せ、それ以外は `null`（設計書の決定 1・2）。結果のスキーマは `additionalProperties: false` なので、出力と同じタスクで `cause` を足す
- **満たす受け入れ条件:** 5009:1・5009:2・5009:3・5009:4・5009:5
- **進め方:** 失敗するテスト（原因が同じ種類と説明で載る・2 回目の原因になる・打ち直して失敗でなくなると `null`・1 度も失敗していないと `null`・中身の形が違うと `null` で `show` は `ok`）→ 通す最小実装 → 整理

### Task 3: コマンドの規約の文書を作り直す
- **対象ファイル:** `plugins/ndf/docs/contracts/commands.md`
- **変更内容:** `ndf check --write-spec` で作り直し、`ndf progress show` の `items` の要素に `cause` が載ることを確かめる
- **満たす受け入れ条件:** 5009:7
- **進め方:** 生成のタスクなのでテスト駆動を適用しない。CI の規約の検査（生成の食い違い）で確かめる

## レビューの単位

（`ndf plan units render` が単位のファイルから表を作る。手で書かない）

| 単位 | 含むタスク | 満たす受け入れ条件 | 見込みの差分の行数 | 実行順 | 先に要る単位 | マージの順 | 実際の行数 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 工程の一覧の原因 | Task 1・2・3 | 5009:1・5009:2・5009:3・5009:4・5009:5・5009:6・5009:7 | 170 | 1 | 無し | 3 |  |

## 並列と直列

（同じく `render` が作る）

| 実行順 | この実行順の単位 | 並列に流れる単位（依存が無く、触るファイルが重ならない） | 直列に残す依存と理由 |
| --- | --- | --- | --- |
| 1 | 工程の一覧の原因 | 工程の一覧の原因: サブエージェントの終わりの判定（#4635）、退行テストとアダプタ（#5006）、遅れの判定（#5006）、知らせの開閉（#5006） | 無し |

## リファクタリングの時機

| 時機 | 対象 | 理由 |
| --- | --- | --- |
| 実装の前（プレリファクタリング） | しない | 触るコードは `command.py` の 970 行の 1 ファイルで、変えるのは `_row` の 1 か所と新設の関数 1 つ。3 タスクのうち `command.py` を触るのは Task 2 の 1 つ（33%）。覆うテストは既存の `-k show` の 40 件 |
| 実装の中 | 各タスクで行う | `tdd-cycle` のリファクタリングのステップ |
| スプリントの終わり（cross-refactoring） | しない | ほかの課題と重なるのは生成する `commands.md` だけで、同じ形の処理を足さない |

## 完了の定義

- [ ] 受け入れ条件 5009:1〜7 をすべて満たし、条件ごとに検証手段と結果が対応している
- [ ] `standard` の検証の段階（`quality-gates`）を通している
