# relay: macOS でも子を止めて切り替え、Keychain のロックと消えた作業ディレクトリを正しく案内するの実装計画（#5331）

受け入れ条件のハッシュ値: #5331=76cfaa23dfe9

## 関連リンク

- 要求仕様: [issue-5331-requirements.md](./issue-5331-requirements.md)（Issue の本文は報告で、受け入れ条件を持たない）
- 設計書: [issue-5331-design.md](./issue-5331-design.md)、詳細設計書: [issue-5331-design-detail.md](./issue-5331-design-detail.md)
- モード: standard（3 件の不具合を relay とエントリポイントの複数のファイルで直し、設計承認ゲートを通す。conductor の判定）

## 修正対象

詳細設計書の「モジュールマップ」から引き写す。テストのファイルは設計書の「設計の結果」の触るファイルから引き写す。

| ファイル | 変える中身 |
| --- | --- |
| `plugins/ndf/src/ndf/domains/relay/child_reap.py` | 新設。`reap(child, deadline, clock, tick) -> bool` |
| `plugins/ndf/src/ndf/domains/relay/wrapper_stop.py` | `_stop_child` が `reap` を呼ぶ。`_terminate_by` を消す |
| `plugins/ndf/src/ndf/domains/relay/launch_target.py` | `_reaped` が `reap` を呼ぶ |
| `plugins/ndf/src/ndf/adapters/keychain.py` | `keychain_info(path, seconds) -> Result` を足す |
| `plugins/ndf/src/ndf/domains/relay/account_files.py` | `keychain_locked() -> bool` を足す |
| `plugins/ndf/src/ndf/domains/relay/account_login.py` | `_read_pending_item` が、項目が無く予備のファイルがあるときロックを確かめる |
| `plugins/ndf/src/ndf/domains/relay/account_register.py` | `keychain_failure` の `locked` の文を `security unlock-keychain` を名指す文にする |
| `plugins/ndf/bin/start.py` | `emit_cwd_missing(label) -> int` を足す |
| `plugins/ndf/bin/ndf` | 最初に `pwd -P` で作業ディレクトリを確かめ、読めなければ `stop_cwd_missing` で止まる |
| `plugins/ndf/cli/src/ndf_cli/launch.py` | `main` の最初で作業ディレクトリを確かめる。`cwd_label(environ)` を足す |
| `plugins/ndf/skills/development-workflow/references/relay.md` | 子の止め方とロックの案内の記述 |
| `plugins/ndf/tests/domains/relay/test_relay_child_reap.py` | 新設。偽の子の契約のテストと本物の擬似端末の子の再現のテスト |
| `plugins/ndf/tests/domains/relay/test_account_register_mac.py`・`test_account_register_require_ok.py` | ロックの確かめと文のテスト |
| `plugins/ndf/tests/bin/test_start.py` | `bin/ndf` を消えた作業ディレクトリで打つテスト |
| `plugins/ndf/tests/domains/entry/test_launcher.py` | ランチャーを消えた作業ディレクトリで呼ぶテスト |

## タスク分解

分け方と順番の理由: 不具合なので、最初に A（#5329）の再現のテストを書き、この Mac で今のコードが落ちることを確かめる。A は macOS でしか本物の形で落ちず、偽の子の契約のテストが実物と同じ形を縛ることを先に確かめたいからである。B（#5326）と C（#5330）は A とも互いとも別のファイルを触るので、A の後に並べるだけで依存は無い。どのタスクも、先にテストを書いて落ちることを確かめてから直す（`tdd-cycle`）。文書の直し（T6）は、文が決まる T2・T3 の後に置く。

macOS の確かめの決まり（すべてのタスクに当たる）:

- macOS の振る舞いに関わるテストは、この Mac の手元で `cd plugins/ndf && uv run pytest <テストのファイル> -q` を打つ。直す前に落ちた結果と、直した後に通った結果を、コマンドと出力の末尾で実装の PR の本文かコメントに残す。CI（Linux）が通ったことを Mac で通った根拠にしない
- テストに実時間の `sleep` と、時間で区切った負荷試験を置かない。待ちは期限か回数で書く
- `security unlock-keychain` をテストもエージェントも打たない（利用者のパスワードが要る）
- 着手の前と PR の前に `main` を取り込む（同じ時期に別の担当が relay を触る。#5265・#2588 ほか）

### Task 1: 子の停止の再現テストを書き、Mac で落ちることを確かめる

- **対象ファイル:** `plugins/ndf/tests/domains/relay/test_relay_child_reap.py`
- **変更内容:** 設計書のテスト設計の条件 1・2・4 の行のテストを書く。(1) 読まれるまで生き続ける偽の子（`os.pipe` の読み口を `fd` に持ち、書き口のデータが読み切られるまで `isalive()` が真）を `_stop_child` と `_reaped` で止める契約のテスト。(2) 出力を続ける子を `PtyProcess.spawn` で起動し、マスター側を読まずに `_stop_child` で止める再現のテスト。この時点では `reap` が無いので、(1) は `_stop_child`・`_reaped` を通して書く
- **満たす受け入れ条件:** 無し（T2 で満たす条件を縛るテストを先に置く）
- **進め方:** 書いたテストを Mac で打ち、(1) と (2) が今のコードで落ちることを確かめて結果を残す。Linux（CI）では (1) が落ち、(2) は通る見込みで、その違いも記録に書く

### Task 2: 子を止める手順を `child_reap.reap` に寄せ、待つ間マスター側を読み捨てる

- **対象ファイル:** `plugins/ndf/src/ndf/domains/relay/child_reap.py`、`plugins/ndf/src/ndf/domains/relay/wrapper_stop.py`、`plugins/ndf/src/ndf/domains/relay/launch_target.py`
- **変更内容:** 詳細設計書の「子の停止（A: #5329）」のとおり。`reap` を新設し、`_stop_child` と `_reaped` から呼ぶ
- **満たす受け入れ条件:** #5331:1・#5331:2・#5331:4
- **進め方:** T1 のテストを通す最小の実装 → 既存の relay のテスト（`uv run pytest tests/domains/relay -q`）を Mac で通す → 整理

### Task 3: 項目が無く予備のファイルがあるとき Keychain のロックを確かめて解除を案内する

- **対象ファイル:** `plugins/ndf/src/ndf/adapters/keychain.py`、`plugins/ndf/src/ndf/domains/relay/account_files.py`、`plugins/ndf/src/ndf/domains/relay/account_login.py`、`plugins/ndf/src/ndf/domains/relay/account_register.py`、`plugins/ndf/tests/domains/relay/test_account_register_mac.py`、`plugins/ndf/tests/domains/relay/test_account_register_require_ok.py`
- **変更内容:** 詳細設計書の「Keychain のロック（B: #5326）」のとおり。`security` の結果は差し替えてテストする
- **満たす受け入れ条件:** #5331:5・#5331:6・#5331:7
- **進め方:** 設計書のテスト設計の条件 5〜7 の行のテストを先に書いて落ちることを確かめる → 実装 → 整理。Mac では、この SSH のセッションで `security show-keychain-info ~/Library/Keychains/login.keychain-db` が 36 を返すことと、`keychain_info` が `locked` を返すことを手元で確かめて残す（`account add` の実のログインは利用者の OAuth が要るので、リリース後テストで確かめる）

### Task 4: `bin/ndf` が依存の用意の前に作業ディレクトリを確かめて止まる

- **対象ファイル:** `plugins/ndf/bin/ndf`、`plugins/ndf/bin/start.py`、`plugins/ndf/tests/bin/test_start.py`
- **変更内容:** 詳細設計書の「消えた作業ディレクトリ（C: #5330）」のとおり
- **満たす受け入れ条件:** #5331:8・#5331:10
- **進め方:** 一時のディレクトリを作って `cwd` にし、消してから `bin/ndf relay run` を子のプロセスで打つテストを先に書き、`deps_missing`・69 で落ちることを確かめる → 実装 → 整理。`PWD` が無い・相対のときの「（不明）」も同じテストで縛る。Mac と Linux のどちらでも直す前に落ちる（設計書の前提 2）

### Task 5: ランチャーが導入を探す前に作業ディレクトリを確かめて 1 行で止まる

- **対象ファイル:** `plugins/ndf/cli/src/ndf_cli/launch.py`、`plugins/ndf/tests/domains/entry/test_launcher.py`
- **変更内容:** 詳細設計書の「消えた作業ディレクトリ（C: #5330）」のとおり
- **満たす受け入れ条件:** #5331:9・#5331:10
- **進め方:** 消えた作業ディレクトリで `main` を呼ぶテストを先に書き、`FileNotFoundError` で落ちることを確かめる → 実装 → 整理

### Task 6: relay.md の子の止め方とロックの案内を直す

- **対象ファイル:** `plugins/ndf/skills/development-workflow/references/relay.md`
- **変更内容:** 詳細設計書の「文書（relay.md）」のとおり
- **満たす受け入れ条件:** 無し（文書の追随）
- **進め方:** テスト駆動にしない（文書の記述だけ）。T2・T3 の文が決まった後に直す

## レビューの単位

分け方の理由: 課題は #5331 の 1 つで、見込みの差分（約 580 行）が上限の 1,000 行に収まるので 1 つの単位にする。目安の 400 行は超えるが、A・B・C はそれぞれ別のファイルを触り、レビューでは部分ごとに読める。

単位の外: #5331:3（リリース後、リリース後テスト）

| 単位 | 含むタスク | 満たす受け入れ条件 | 見込みの差分の行数 | 実行順 | 先に要る単位 | マージの順 | 実際の行数 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| macOS の relay の 3 件 | Task 1・2・3・4・5・6 | 5331:1・5331:2・5331:4・5331:5・5331:6・5331:7・5331:8・5331:9・5331:10 | 580 | 1 | 無し | 1 |  |

## 並列と直列

| 実行順 | この実行順の単位 | 並列に流れる単位（依存が無く、触るファイルが重ならない） | 直列に残す依存と理由 |
| --- | --- | --- | --- |
| 1 | macOS の relay の 3 件 | macOS の relay の 3 件: 無し | 無し |

## リファクタリングの時機

| 時機 | 対象 | 理由 |
| --- | --- | --- |
| 実装の前（準備のリファクタリング） | しない | 触る relay のファイルは `wrapper_stop.py` 349 行・`account_register.py` 548 行・`account_files.py` 975 行で、変える関数は各 1 つずつ。同じファイルを触るタスクは無い（6 タスクで 0 件）。子を止める手順の寄せ（決定 2）はタスク 2 そのものである |
| 実装の中 | 各タスクで行う | `tdd-cycle` のリファクタリングのステップ |
| スプリントの終わり（cross-refactoring） | しない | 単位が 1 つで、単位をまたぐ重複が生じない |

## リスクと対処

| リスク | 対処 |
| --- | --- |
| 同じ時期に relay を直す別の作業（#5265・#2588 ほか）が同じファイルを先に変える | 着手の前と PR の前に `main` を取り込み、衝突は後からマージする側（この課題）で直す |
| 本物の擬似端末の子のテストが Linux の CI で遅くなる | 直した後は待たずに終わる。直す前の Linux でも `terminate` で終わる。期限は `relay.child-exit` を超えない |

## 完了の定義

- [ ] 受け入れ条件（#5331:1〜#5331:10）をすべて満たし、条件ごとに確かめ方と結果が対応している。条件 3 はリリース後テストで確かめる
- [ ] Mac の手元で、T1〜T5 のテストが直す前に落ち（T1 の本物の子のテストは Mac で）、直した後に通ったことを、コマンドと結果で実装の PR に残した
- [ ] CI（Linux）の検査がすべて通った
- [ ] 実装の PR の本文に `Closes #5331`・`Closes #5326`・`Closes #5329`・`Closes #5330` を書いた（まとめ用の #5331 と、まとめた 3 件を同じ PR で閉じる）
