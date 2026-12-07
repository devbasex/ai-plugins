# 中継: 使用率 80% でアカウントを切り替え、上限に当たる前に替え終える実装計画（#2588）

受け入れ条件のハッシュ値: #2588=d3c55967449f

## 関連リンク

- 要求仕様: [issue-2588-requirements.md](./issue-2588-requirements.md) 。課題は https://github.com/devbasex/ai-plugins/issues/2588 である。受け入れ条件は `2588:<番号>` で指す。番号は要求仕様書の受け入れ条件の番号である
- 設計書: [issue-2588-design.md](./issue-2588-design.md)。詳細設計は設計書の「どこを変えるか」に畳んである（新設する関数 0・シグネチャを変える関数 0）
- モード: `standard`（スプリントの課題が 4 件あり、閾値の上限の設定と中継のテスト・手順書・確定仕様をまとめて変えるため）

## 修正対象

設計書の「どこを変えるか」の表からコピーする。

| ファイル | 変える中身 |
| --- | --- |
| `plugins/ndf/contracts/limits/relay.five-hour-guard.json` | `count` を 85 から 80 にする。`read_by` は変えない |
| `plugins/ndf/contracts/limits/relay.weekly-guard.json` | `count` を 90 から 80 にする。`read_by` は変えない |
| `plugins/ndf/tests/domains/relay/test_relay_decide.py` | 381 行の `G` を、`limits.value("relay.five-hour-guard", "count")` と `limits.value("relay.weekly-guard", "count")` から作る。境界のテストは、使用率を `G` の値ちょうどと `G` の値 − 1 から作る。今の値（80）を数値で書いたテストは置かない |
| `plugins/ndf/tests/support/relay_children.py::make_settings` | `guards` の既定の値を、上の 2 つの `limits.value` から作る。引数と返す型は変えない。呼び出し元が `guards` を渡したときは、今と同じく渡した値を使う |
| `plugins/ndf/skills/development-workflow/references/relay-accounts.md` | 6 行・240 行・241 行の閾値を 80% と 80% にする |
| `docs/specifications/ndf-relay-account-switching.md` | 11 行・45 行・190 行・344〜346 行・377 行・384 行を、閾値 A（80）と C（80）の 2 つの記述に直し、閾値 B と `relay.weekly-prefer` を消す。170〜182 行の組の表の前に、旧い判断の記述であることと、今の替え先の選び方は手順書を見ることを書き添え、179 行と 181 行は変えない |

見込みの行数は追加と削除の和である。工程が書く `issues/issue-*` は数えない。数えるコマンドは `git diff --shortstat <ベース>...HEAD -- . ':(exclude)issues/issue-*'` である。

## タスク分解

分け方と順番の理由: 種類は機能追加なので、最初に今の振る舞いを縛る。テストの閾値を上限の設定から読む形へ先に変え、値が 85 と 90 のままで中継の判断のテストとラッパーのテストがすべて通ることを確かめる。こうすると、次のタスクで設定の値だけを 80 に変えたときに、テストが新しい値で動き、境界の確かめが値の変更に付いてくる。手順書と確定仕様は値が決まった後に直す。コードもテストも読まない文書なので、最後に置く。

### Task 1: テストの閾値を上限の設定から読む

- **対象ファイル:** `plugins/ndf/tests/domains/relay/test_relay_decide.py`・`plugins/ndf/tests/support/relay_children.py::make_settings`
- **変更内容:** `G` と `make_settings` の `guards` の既定の値を、上限の設定から読んで作る（設計書の決定 2）。値を数値で書いた箇所を、`G` の値ちょうどと `G` の値 − 1 から作る形へ直す。読む値は次の 2 つである
  - `limits.value("relay.five-hour-guard", "count")`
  - `limits.value("relay.weekly-guard", "count")`
- **満たす受け入れ条件:** 2588:5・2588:8
- **進め方:** 値が 85 と 90 のままで、変えた後のテストが中継のテスト（`plugins/ndf/tests/domains/relay`）とともにすべて通ることを確かめる。これは今の振る舞いを縛る退行の確かめである。その後に整理する。条件 5 は、レビューする人が `G` と `make_settings` を読んで確かめる（設計書のテスト設計の 5）

### Task 2: 切り替えの閾値を 80% と 80% にする

- **対象ファイル:** `plugins/ndf/contracts/limits/relay.five-hour-guard.json`・`plugins/ndf/contracts/limits/relay.weekly-guard.json`・`plugins/ndf/tests/domains/relay/test_relay_decide.py`
- **変更内容:** 2 つの設定の `count` を 80 にする（決定 1）。テスト設計の条件 1〜4 の境界のテストを足す。閾値ちょうどで替える・閾値 − 1 で替えない・最初の起動で余裕の最も大きいアカウントを先頭に返す、のテストである
- **満たす受け入れ条件:** 2588:1・2588:2・2588:3・2588:4・2588:8
- **進め方:** 失敗するテスト → 設定の値を変える → 整理。失敗するテストの入力は、テスト設計の「どう壊したら落ちるべきか」に合わせる。例えば、7 日の窓が閾値ちょうどのとき替えることを、今の 90 とは違う使用率の組で縛る

### Task 3: 手順書と確定仕様の閾値を 80% と 80% にする

- **対象ファイル:** `plugins/ndf/skills/development-workflow/references/relay-accounts.md`・`docs/specifications/ndf-relay-account-switching.md`
- **変更内容:** 「修正対象」の表の 2 行のとおりに直す（決定 3）
- **満たす受け入れ条件:** 2588:6・2588:7
- **進め方:** 文書の変更なのでテスト駆動にしない。`.md` の文言を照合するテストは書かず、レビューする人が読んで確かめる（テスト設計の 6・7）

## レビューの単位

分け方の理由: 課題 1 つを 1 つの単位にする。見込みの差分は 120 行で、目安の 400 行に収まる。`relay_children.py` は #5241 の単位も触る。こちらは `make_settings`、#5241 は `run_wrapper` と新しい補助を触り、名前が交わらない。そのため依存を置かず並列に流す。

| 単位 | 含むタスク | 満たす受け入れ条件 | 見込みの差分の行数 | 実行順 | 先に要る単位 | マージの順 | 実際の行数 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 切り替えの閾値を 80% にする | Task 1・2・3 | 2588:1・2588:2・2588:3・2588:4・2588:5・2588:6・2588:7・2588:8 | 120 | 1 | 無し | 1 |  |

## 並列と直列

| 実行順 | この実行順の単位 | 並列に流れる単位（依存が無く、触るファイルが重ならない） | 直列に残す依存と理由 |
| --- | --- | --- | --- |
| 1 | 切り替えの閾値を 80% にする | 切り替えの閾値を 80% にする: uv.lock ごとの環境で起動する（#4006）、走っているプロセスのロック（#4006）、使われなくなった環境の片付け（#4006）、来歴の記録とロックのファイル（#5160）、保存先の見分けと用意（#5160）、取り直しの順序をテストが決める（#5241） | 無し |

## リファクタリングの時機

| 時機 | 対象 | 理由 |
| --- | --- | --- |
| 実装の前（準備のリファクタリング） | しない | 触るコードのファイルは `test_relay_decide.py`（674 行・テスト 58 件）と `relay_children.py`（312 行）の 2 つで、どちらも `G` と `make_settings` の既定の値の数行だけを変える。同じファイルを触るタスクは 3 つのうち 2 つ（`test_relay_decide.py`）だが、変える箇所は値の作り方だけで、構造の上に積む変更ではない |
| 実装の中 | 各タスクで行う | `tdd-cycle` のリファクタリングのステップ |
| スプリントの終わり（cross-refactoring） | `plugins/ndf/tests/support/relay_children.py` | #2588 の単位（`make_settings`）と #5241 の単位（`run_wrapper`・偽の壁時計・取得を流す偽の子）が同じ補助のファイルを触る。単位をまたいで、ラッパーのテストの設定と時計の組み立てに重複が出ていないかを見る |

## 完了の定義

- [ ] 受け入れ条件（2588:1〜2588:8）をすべて満たし、条件ごとに確かめ方と結果が対応している
- [ ] 中継のテスト（`plugins/ndf/tests/domains/relay`）がすべて通る
- [ ] 条件 5〜7 は、レビューする人がコードと文書を読んで確かめた
