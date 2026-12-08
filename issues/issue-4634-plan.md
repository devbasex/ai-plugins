# 工程「リファクタリング」: 範囲をスプリントの変更だけにし、ベースブランチが進んでも中断した実行を続けられるようにするの実装計画（#4634）

受け入れ条件のハッシュ値: #4634=c878caa161e2

## 関連リンク

- 要求仕様: [issue-4634-requirements.md](./issue-4634-requirements.md)
- 設計書: [issue-4634-design.md](./issue-4634-design.md)、詳細設計書: [issue-4634-design-detail.md](./issue-4634-design-detail.md)
- モード: `standard`（スプリントの課題が 3 つ（#4634・#4716・#5335）あり、実装計画を省く条件「課題 1」に当たらない）

## 修正対象

詳細設計書の「モジュールマップ」から引き写し、準備のリファクタリングで足すファイルを後ろに加えた。

| ファイル | 変える中身 |
| --- | --- |
| `plugins/ndf/src/ndf/progress/command.py` | `base_ref` が、リモート追跡ブランチを読めればそれを先に使い、読めないときだけ手元のブランチを使う（決定 1・2）。差分に渡す完全な名前の参照と、`--base` に渡す短い表記を `BaseRef` の組で返し、`_sprint_range` は完全な名前を使う |
| `plugins/ndf/src/ndf/progress/refactor_values.py` | `_default_launch` が、`BaseRef` の完全な名前を台本の起点に、短い表記を `--base` に渡す |
| `plugins/ndf/src/ndf/core/route/launch_scripts.py` | `refactor_launch` が、台本の起点と `--base` の値を別の引数で受ける |
| `plugins/ndf/src/ndf/core/converge/worktree.py` | `fetch_base` の中の、`--base` の値からブランチ名を求める規則を `base_branch` に切り出す（振る舞いは変えない） |
| `plugins/ndf/src/ndf/domains/crossrefactor/drive.py` | 再開の判定で `--base` を同じベースブランチかで比べる。引数を比べるだけでは判定できないときに限り、取得を比べる前へ移す。`ArgsMatch`・`_compare_args`・`_fetch_if_spelling`・`_accepted_args` を新設し、`_reused`・`_reverify`・`_resume_mismatch`・`_open` を変える（決定 3） |
| `plugins/ndf/tests/progress/test_command.py` | 起点を求める関数のテストを、新しいテストのファイルへ移す（下の準備の理由） |
| `plugins/ndf/tests/progress/test_invoke_refactor.py` | 既定の起動が `--base` と `--scope` に渡す値を、受け入れ条件 1〜5・7 で確かめる |
| `plugins/ndf/tests/route/test_templates.py` | 台本の `git diff` が完全な名前の参照を使い、同じ短い名前のタグに取り違えないことを確かめる |
| `plugins/ndf/tests/domains/crossrefactor/test_drive.py` | 再開の判定と取得の順序を、受け入れ条件 4〜6 で確かめる |
| `plugins/ndf/src/ndf/domains/crossrefactor/drive_types.py`（新設） | 準備のリファクタリングで、`drive.py` の実行の設定と状態のデータクラスを移す先 |
| `plugins/ndf/tests/progress/test_command_base_ref.py`（新設） | 起点を求める関数のテストを、`test_command.py` から移して決定 1 の期待値へ書き直す先 |

## タスク分解

分け方と順番の理由: この課題は不具合である。2 つの直し（起点の規則と、再開の判定の比べ方）は別のファイルにあり、互いを呼ばない（詳細設計書の「依存の向き」）。そこで直しごとにタスクを分ける。起点の規則（Task 2）は、受け入れ条件 1〜5・7 の再現テストを含む。このタスクだけで、範囲がスプリントの変更に戻る。条件 4・5 の主な場面（手元の `main` が進む・`origin/main` をマージする）も続くようになる。再開の判定（Task 3）は、版上げの前に `--base main` で止まった記録を続ける場面だけを受け持つ。`drive.py` は今 987 行で、Task 3 が関数を 3 つ足すと、行数の上限（`ndf check` の規則 `lines`、1,000 行）を超える。そこで、`drive.py` のデータクラスを先に別のファイルへ移す準備のタスク（Task 1）を Task 3 の前に置く。

### Task 1: `drive.py` の実行の設定と状態のデータクラスを別のファイルへ移す（準備のリファクタリング）

- **対象ファイル:**
  - `plugins/ndf/src/ndf/domains/crossrefactor/drive.py`
  - `plugins/ndf/src/ndf/domains/crossrefactor/drive_types.py`（新設）
- **変更内容:** `DriveStopped`・`RunConfig`・`Ports`・`Finish`・`_Run`（今の 80〜199 行、約 120 行）を `drive_types.py` へ移す。外から `drive.RunConfig` などで読む 37 か所が変わらないよう、`drive.py` から同じ名前で読めるようにする。設計が名指しした関数（`_open`・`_resume_mismatch`・`_reused`・`_reverify`・`_fetch_both`・`_Fetched`・`_final`）は `drive.py` に残す。詳細設計書のモジュールマップは変えない。`drive_types.py` は `drive.py` を import しない（`ndf check` の規則 `cycle`）。足す理由: 設計書の触るファイルに無いが、Task 3 の後も `drive.py` を 1,000 行以下に保つため
- **満たす受け入れ条件:** 無し（振る舞いを変えない）
- **進め方:** テストの差分を 0 件のまま移し、`crossrefactor` の下のテストと `ndf check` の規則 `lines`・`cycle` が通ることを確かめる

### Task 2: 起点をリモート追跡ブランチを先に、無ければ手元のブランチで求める

- **対象ファイル:**
  - `plugins/ndf/src/ndf/progress/command.py`
  - `plugins/ndf/src/ndf/progress/refactor_values.py`
  - `plugins/ndf/src/ndf/core/route/launch_scripts.py`
  - `plugins/ndf/tests/progress/test_command.py`
  - `plugins/ndf/tests/progress/test_command_base_ref.py`（新設）
  - `plugins/ndf/tests/progress/test_invoke_refactor.py`
  - `plugins/ndf/tests/route/test_templates.py`
- **変更内容:** `base_ref` を決定 1・2 のとおり変え、詳細設計書の「起点を求める関数」のとおり `BaseRef` の組で返す。`_sprint_range` と `refactor_values._default_launch` は、差分には完全な名前、`--base` には短い表記を使い分ける。`refactor_launch` は 2 つを別の引数で受ける。`test_command.py` は今ちょうど 1,000 行で、期待値の書き直しで上限を超える。そのため、`base_ref` のテスト（今の `test_base_ref_*` の 9 か所の参照を含むテスト）を `test_command_base_ref.py` へ移してから書き直す。足す理由: 上の行数の上限。`test_invoke_refactor.py` に、設計書のテスト設計の受け入れ条件 1・2・3・4・5・7 の行のテストを足す。`test_templates.py` では、新しいテストを足さない。台本を実際に打つ既存の正常系のテスト（`_run_refactor_wrap` を使う、PR の番号を渡す場面）の作業場所に、`origin/main` という名前のタグと、別のコミットを指すリモート追跡ブランチ `origin/main` を置く。そのうえで、差分の起点がリモート追跡ブランチになることを同じテストで確かめる。Bash と `git diff` を起動するテストの数を増やさないためである。#4716 の Task 5 がこのテストを置き換えるときも、この条件を引き継ぐ（#4716 の実装計画の Task 5）
- **満たす受け入れ条件:** 1・2・3・4・5・7
- **進め方:**
  1. 条件 1 のテスト（手元の `main` が古いリポジトリで `--scope` にベースブランチの側のファイルが入る）を先に書き、落ちることを確かめる
  2. `base_ref` を直して通す
  3. 退行の条件 2・3・7 を確かめる
  4. 整理

### Task 3: 再開の判定で `--base` を同じベースブランチかで比べる

- **対象ファイル:**
  - `plugins/ndf/src/ndf/domains/crossrefactor/drive.py`
  - `plugins/ndf/src/ndf/core/converge/worktree.py`
  - `plugins/ndf/tests/domains/crossrefactor/test_drive.py`
- **変更内容:** 詳細設計書の「再開の判定」のとおり、`ArgsMatch` と 3 つの関数を新設し、`worktree.fetch_base` の規則を `base_branch` に切り出す。`_reused`・`_reverify`・`_resume_mismatch`・`_open` を変える。設計書のテスト設計の次の行のテストを足す
  - 4・5（版上げの前の記録）
  - 4・5（取得の順序）
  - 4・5（ブランチでない表記の切り替え）
  - 4・5（追跡参照だけが残ったブランチ）
  - 4・5（範囲まで違う版上げの前の記録）
  - 条件 6 の行
- **満たす受け入れ条件:** 4・5・6
- **進め方:**
  1. 「版上げの前の記録」のテストを先に書き、今の文字列の比べ方で `invalid` になって落ちることを確かめる
  2. 比べ方を直して通す
  3. 取得の順序とブランチでない表記の確かめを足す
  4. 整理

## レビューの単位

| 単位 | 含むタスク | 満たす受け入れ条件 | 見込みの差分の行数 | 実行順 | 先に要る単位 | マージの順 | 実際の行数 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| drive の準備 | Task 1 | 無し | 280 | 2 | 最終ゲートの記録（#5335。同じ drive.py を触る。小さい不具合の直し（_final）を先に入れ、移す差分に含める） | 6 |  |
| 起点の規則 | Task 2 | 4634:1・4634:2・4634:3・4634:4・4634:5・4634:7 | 330 | 1 | 無し | 1 |  |
| 再開の判定 | Task 3 | 4634:4・4634:5・4634:6 | 420 | 3 | drive の準備（データクラスを移して drive.py を 1,000 行の上限より下げてから関数を足す）、最終ゲートの記録（#5335。test_drive.py を両方が足す） | 8 |  |

分け方の理由: 課題 1 つの見込みは約 1,000 行で上限に届くため、タスクの依存の向きで 3 つの単位に分ける。準備（Task 1）は振る舞いを変えないので、ほかと混ぜずに 1 つの単位にする。根拠は `implementation-plan` の `pre-refactoring.md` の「別の Pull Request へ分ける」である。起点の規則（Task 2）と再開の判定（Task 3）は、別のファイルを触り、どちらも単独でテストが通るので別の単位にする。起点の規則の単位は準備を待たずに流れる。同じスプリントの #5335 の単位は、`drive.py`（`_final`）と `test_drive.py` を触る。そのため、準備の単位をその後に置き、`drive.py` を移す差分に #5335 の直しを含める。

## 並列と直列

| 実行順 | この実行順の単位 | 並列に流れる単位（依存が無く、触るファイルが重ならない） | 直列に残す依存と理由 |
| --- | --- | --- | --- |
| 1 | 起点の規則 | 起点の規則: drive の準備、再開の判定、route と invoke の準備（#4716）、PR を選ぶ部品とリファクタリングのコマンド（#4716）、レビューのコマンドの PR の選択（#4716）、最終ゲートの出力（#4716）、最終ゲートの記録（#5335） | 無し |
| 2 | drive の準備 | drive の準備: 起点の規則、route と invoke の準備（#4716）、PR を選ぶ部品とリファクタリングのコマンド（#4716）、レビューのコマンドの PR の選択（#4716）、既定の起動の切り替え（#4716）、前のバージョンの起動の組み直し（#4716）、最終ゲートの出力（#4716） | 最終ゲートの記録（#5335） → drive の準備: 同じ drive.py を触る。小さい不具合の直し（_final）を先に入れ、移す差分に含める |
| 3 | 再開の判定 | 再開の判定: 起点の規則、route と invoke の準備（#4716）、PR を選ぶ部品とリファクタリングのコマンド（#4716）、レビューのコマンドの PR の選択（#4716）、既定の起動の切り替え（#4716）、前のバージョンの起動の組み直し（#4716）、最終ゲートの出力（#4716） | drive の準備 → 再開の判定: データクラスを移して drive.py を 1,000 行の上限より下げてから関数を足す<br>最終ゲートの記録（#5335） → 再開の判定: test_drive.py を両方が足す |

## リファクタリングの時機

| 時機 | 対象 | 理由 |
| --- | --- | --- |
| 実装の前（準備のリファクタリング） | `drive.py` のデータクラスを `drive_types.py` へ移す（Task 1）。`test_command.py` の `base_ref` のテストを `test_command_base_ref.py` へ移す（Task 2 の頭） | 測った値: `drive.py` 987 行・`command.py` 970 行・`test_command.py` 1,000 行・`test_invoke_refactor.py` 184 行・`test_drive.py` 281 行。`drive.py` と `test_command.py` は、この課題の差分を足すと行数の上限（1,000 行）を超える。同じファイルを触るタスクの割合は 3 つのうち 2 つ（`drive.py` を Task 1・3）。既存のテストは `test_command.py` 86 件・`test_invoke_refactor.py` 12 件・`test_drive.py` 14 件 |
| 実装の中 | 各タスクで行う | `tdd-cycle` のリファクタリングのステップ |
| スプリントの終わり（cross-refactoring） | `drive.py`（この課題の再開の判定と、#5335 の `_final`）と `test_invoke_refactor.py`（この課題と #4716 が足すテスト） | 同じスプリントの別の単位が同じファイルを変える。単位をまたいだテストの準備の重複と、再開の判定の散らばりを見る |

## リスクと対処

| リスク | 対処 |
| --- | --- |
| `command.py` は 970 行で、`base_ref` の直しが 30 行を超えると上限に届く | 直しは `base_ref` の中の順序の入れ替えに留める（詳細設計書の「起点を求める関数」）。超えたら、Task 2 の中で `base_ref` を含む責務のまとまりを別のファイルへ移し、理由を単位の PR に書く |
| データクラスを移すと、外から `drive.<名前>` で読む 37 か所の解決が変わる | `drive.py` から同じ名前で読めるようにし、Task 1 ではテストの差分を 0 件にする |

## 完了の定義

- [ ] 受け入れ条件（1〜7）をすべて満たし、条件ごとに確かめ方と結果が対応している
- [ ] 触ったテストのファイルが通り、`ndf check` の規則 `lines`・`cycle` を含めて通る（`quality-gates` の確かめの段階）
