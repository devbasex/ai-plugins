# relay: macOS でも子を止めて切り替え、Keychain のロックと消えた作業ディレクトリを正しく案内するの実装計画（#5331）

受け入れ条件のハッシュ値: #5331=c68b30ca397e

## 関連リンク

- 要求仕様: [issue-5331-requirements.md](./issue-5331-requirements.md)（Issue の本文は報告で、受け入れ条件を持たない）
- 設計書: [issue-5331-design.md](./issue-5331-design.md)、詳細設計書: [issue-5331-design-detail.md](./issue-5331-design-detail.md)
- モード: standard（3 件の不具合を relay とエントリポイントの複数のファイルで直し、設計承認ゲートを通す。conductor の判定）

## 修正対象

詳細設計書の「モジュールマップ」から引き写す。テストのファイルは設計書の「設計の結果」の触るファイルから引き写す。

| ファイル | 変える中身 |
| --- | --- |
| `plugins/ndf/src/ndf/domains/relay/child_reap.py` | 新設。`reap_child(child, deadline, clock, tick) -> bool` |
| `plugins/ndf/src/ndf/domains/relay/wrapper_stop.py` | `_stop_child` が `reap_child` を呼ぶ。`_terminate_by` を消す |
| `plugins/ndf/src/ndf/domains/relay/launch_target.py` | `_reaped` が `reap_child` を呼ぶ |
| `plugins/ndf/src/ndf/adapters/keychain.py` | `keychain_info(path, seconds) -> Result` を足す |
| `plugins/ndf/src/ndf/domains/relay/account_files.py` | `keychain_locked() -> Optional[Path]` を足す |
| `plugins/ndf/contracts/limits/relay.keychain-recheck.json` | `read_by` に `ndf.domains.relay.account_files` を足す |
| `plugins/ndf/src/ndf/domains/relay/account_login.py` | `_read_pending_item` が、項目が無く予備のファイルがあるときロックを確かめる |
| `plugins/ndf/src/ndf/domains/relay/account_register.py` | `keychain_failure` に引数 `keychain_file` を足し、`locked` の文を `security unlock-keychain` を名指す文にする（ロックを確かめた Keychain があればそのパスを入れる） |
| `plugins/ndf/bin/start.py` | `emit_cwd_missing(environ) -> int` を足す（表示と文は `cli/src/ndf_cli/cwd_missing.py` を直に読む） |
| `plugins/ndf/bin/ndf` | 最初に `pwd -P` で作業ディレクトリを確かめ、読めなければ `stop_cwd_missing` で止まる |
| `plugins/ndf/cli/src/ndf_cli/launch.py` | `main` の最初で作業ディレクトリを確かめる。案内は `cwd_missing.message` |
| `plugins/ndf/cli/src/ndf_cli/cwd_missing.py` | 新設。消えた作業ディレクトリの表示 `label` と文 `message`（標準ライブラリだけ） |
| `plugins/ndf/skills/development-workflow/references/relay.md` | 子の止め方とロックの案内の記述 |
| `plugins/ndf/tests/domains/relay/test_relay_child_reap.py` | 新設。偽の子の契約のテスト（本物の擬似端末の子は起動しない） |
| `plugins/ndf/tests/domains/relay/test_account_register_mac.py`・`test_account_register_require_ok.py` | ロックの確かめと文のテスト |
| `plugins/ndf/tests/domains/relay/test_account_cleanup_mac.py` | 103・191 行目の「ロックを解除」を照らす箇所を、新しい文の `security unlock-keychain` に直す（設計書の決定 4） |
| `plugins/ndf/tests/bin/test_start.py` | `start.emit_cwd_missing` を同じプロセスで呼び、表示の 3 通りを確かめるテスト |
| `plugins/ndf/tests/domains/entry/test_launcher.py` | ランチャーを消えた作業ディレクトリで呼ぶテスト |

## タスク分解

分け方と順番の理由: 順序の決まりは 2 つだけで、ほかのタスクは独立して着手できる。

- A（#5329）は T1 → T2 の順に進める。最初に偽の子の契約のテストを書き、今のコードで落ちることを確かめ、あわせて本物の擬似端末の子での再現を Mac の手元で一度打つ。A は macOS でしか本物の形で落ちず、偽の子の契約のテストが実物と同じ形を縛ることを、直す前に確かめたいからである
- 文書の直し（T6）は、文が決まる T2・T3 の後に置く

B（#5326、T3）と C（#5330、T4・T5）は、A とも互いとも別のファイルを触り、先に要るタスクが無い（`issue-5331-plan.units.json` の `after` も空）。A の再現を Mac で打っている間も、B・C のテスト設計と実装を並べて進めてよい。どのタスクも、先にテストを書いて落ちることを確かめてから直す（`tdd-cycle`）。

macOS の確かめの決まり（すべてのタスクに当たる）:

- macOS の振る舞いに関わるテストは、この Mac の手元で `cd plugins/ndf && uv run pytest <テストのファイル> -q` を打つ。直す前に落ちた結果と、直した後に通った結果を、コマンドと出力の末尾で実装の PR の本文かコメントに残す。CI（Linux）が通ったことを Mac で通った根拠にしない
- テストに実時間の `sleep` と、時間で区切った負荷試験を置かない。待ちは期限か回数で書く
- `security unlock-keychain` をテストもエージェントも打たない（利用者のパスワードが要る）
- 着手の前と PR の前に `main` を取り込む（同じ時期に別の担当が relay を触る。#5265・#2588 ほか）

### Task 1: 子の停止の契約のテストを書いて落ちることを確かめ、Mac で本物の子の再現を `_stop_child` と `_reaped` で打つ

- **対象ファイル:** `plugins/ndf/tests/domains/relay/test_relay_child_reap.py`
- **変更内容:** 設計書のテスト設計の条件 1・2・4 の行のテストを書く。読まれるまで生き続ける偽の子（`os.pipe` の読み口を `fd` に持ち、書き口のデータが読み切られるまで `isalive()` が真）を `_stop_child` と `_reaped` で止める契約のテストである。期限を既に過ぎた `deadline` での呼び出しと、最後まで終わらない子（条件 4）は、ラッパーの `clock` を差し替えた `_stop_child` で確かめ、本物の `relay.child-exit` の秒を待たない（`_reaped` は `time.monotonic` で本物の 5 秒を待つので、終わらない子の確かめに使わない）。この時点では `reap_child` が無いので、`_stop_child`・`_reaped` を通して書く。本物の擬似端末の子を起動するテストはファイルに入れない（設計書の決定 7）
- **満たす受け入れ条件:** 無し（T2 で満たす条件を縛るテストを先に置く）
- **進め方:** 書いたテストが今のコードで落ちることを確かめて結果を残す。あわせて Mac の手元で、出力を続ける子を `PtyProcess.spawn` で起動し、マスター側を読まずに止める確かめを打つ（使い捨ての短いスクリプトか `python -c`。テストのファイルには残さない）。止める関数は 2 つで、`wrapper_stop._stop_child`（受け入れ条件 1）と `launch_target._reaped`（受け入れ条件 2）である。子は関数ごとに 1 つずつ起動する。どちらも今のコードで偽になることを、コマンドと結果で実装の PR に残す。T2 の後に同じコマンドを打ち、どちらも真になることも残す

### Task 2: 子を止める手順を `child_reap.reap_child` に寄せ、待つ間マスター側を読み捨てる

- **対象ファイル:** `plugins/ndf/src/ndf/domains/relay/child_reap.py`、`plugins/ndf/src/ndf/domains/relay/wrapper_stop.py`、`plugins/ndf/src/ndf/domains/relay/launch_target.py`
- **変更内容:** 詳細設計書の「子の停止（A: #5329）」のとおり。`reap_child` を新設し、`_stop_child` と `_reaped` から呼ぶ
- **満たす受け入れ条件:** #5331:1・#5331:2・#5331:4
- **進め方:** T1 のテストを通す最小の実装 → 既存の relay のテスト（`uv run pytest tests/domains/relay -q`）を Mac で通す → 整理

### Task 3: 項目が無く予備のファイルがあるとき Keychain のロックを確かめて解除を案内する

- **対象ファイル:** `plugins/ndf/src/ndf/adapters/keychain.py`、`plugins/ndf/src/ndf/domains/relay/account_files.py`、`plugins/ndf/src/ndf/domains/relay/account_login.py`、`plugins/ndf/src/ndf/domains/relay/account_register.py`、`plugins/ndf/contracts/limits/relay.keychain-recheck.json`、`plugins/ndf/tests/domains/relay/test_account_register_mac.py`、`plugins/ndf/tests/domains/relay/test_account_register_require_ok.py`、`plugins/ndf/tests/domains/relay/test_account_cleanup_mac.py`
- **変更内容:** 詳細設計書の「Keychain のロック（B: #5326）」のとおり。`account_files` が設定 `relay.keychain-recheck` を読むので、その契約の `read_by` に `ndf.domains.relay.account_files` を足す（足さないと `ndf check` の `limit-readers` が止める）。`security` の結果は差し替えてテストする。`locked` の文が「ロックを解除」を含まなくなるので、この文字列を照らす `test_account_register_mac.py`（76・161・248・361 行目）と `test_account_cleanup_mac.py`（103・191 行目）を `security unlock-keychain` に直す
- **既存のテストの差し替え:** 項目が無く予備のファイルがある経路を通る既存のテストは、新しいロックの確かめを通り、差し替えなければ実物の `security` を起動する。次の 2 つで `account_files.keychain_locked` を差し替え、None を返させる。どちらも今は項目の操作か `item_read` だけを差し替えている。差し替えないと、Keychain がロックされた Mac では従来の文を期待するテストが落ちる
  - `test_account_register_mac.py` の `test_5138_mac_register_mentions_the_fallback_file_when_the_item_is_missing`（`mac` の fixture は項目の操作だけを差し替える）
  - `test_account_register_require_ok.py` の `test_read_pending_item_raises_with_the_fallback_hint`（`item_read` だけを差し替える）
- **満たす受け入れ条件:** #5331:5・#5331:6・#5331:7
- **進め方:** 設計書のテスト設計の条件 5〜7 の行のテストを先に書いて落ちることを確かめる → 実装 → 整理。Mac では、この SSH のセッションで `security show-keychain-info ~/Library/Keychains/login.keychain-db` が 36 を返すことと、`keychain_info` が `locked` を返すことを手元で確かめて残す（`account add` の実のログインは利用者の OAuth が要るので、リリース後テストで確かめる）

### Task 4: `bin/ndf` が依存の用意の前に作業ディレクトリを確かめて止まる

- **対象ファイル:** `plugins/ndf/bin/ndf`、`plugins/ndf/bin/start.py`、`plugins/ndf/tests/bin/test_start.py`
- **変更内容:** 詳細設計書の「消えた作業ディレクトリ（C: #5330）」のとおり
- **満たす受け入れ条件:** #5331:8・#5331:10
- **進め方:** `start.emit_cwd_missing` を同じプロセスで呼ぶテストを先に書き（`PWD` が絶対・相対・無いの 3 通りを 1 つのテストのパラメータにする）、関数が無いことで落ちることを確かめる → 実装 → 整理。`bin/ndf` を子のプロセスで打つテストは置かない（`tdd-cycle` の「テストに書かないもの」。設計書の決定 5・7）。シェルの `pwd -P` の分岐は、Mac の手元で一時のディレクトリへ移って消し、`bin/ndf relay run` を直す前と後に打つ。直す前は `deps_missing`・69、直した後は `precondition`・3 になることを、コマンドと結果で実装の PR に残す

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
| macOS の relay の 3 件 | Task 1・2・3・4・5・6 | 5331:1・5331:2・5331:4・5331:5・5331:6・5331:7・5331:8・5331:9・5331:10 | 585 | 1 | 無し | 1 |  |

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
| 本物の擬似端末の子と `bin/ndf` の確かめが常設のテストに無いので、Mac での戻りを CI で拾えない | 戻りは偽の子の契約のテストと `start.emit_cwd_missing` のテストで止める。本物の子と `bin/ndf` は、実装の PR で Mac の手元で直す前と後に打った結果を残す |

## 完了の定義

- [ ] 受け入れ条件（#5331:1〜#5331:10）をすべて満たし、条件ごとに確かめ方と結果が対応している。条件 3 はリリース後テストで確かめる
- [ ] Mac の手元で、T1〜T5 のテストが直す前に落ち、直した後に通ったことを、コマンドと結果で実装の PR に残した
- [ ] Mac の手元で、本物の擬似端末の子の停止（T1。`_stop_child` と `_reaped` の両方）と、消えた作業ディレクトリからの `bin/ndf relay run`（T4）を直す前と後に打ち、コマンドと結果を実装の PR に残した
- [ ] CI（Linux）の検査がすべて通った
- [ ] 実装の PR の本文に `Refs #5331`・`Refs #5326`・`Refs #5329`・`Refs #5330` を書き、`Closes` を書かなかった（`Closes` だと既定のブランチへのマージで 4 件が閉じ、リリース後テストの前に完了の扱いになる）
- [ ] 直しを含む版のリリース後テストの結果を確かめてから、設計書の「設計の結果」の表の条件で 4 件を閉じた（#5329・#5326・#5330 は、それぞれの受け入れ条件が合格した後。#5331 は 3 件が閉じ、#5138 の条件 11・13・15 が合格した後）
