# 中継: 登録済みアカウントの名前を、ログインし直さずに 1 回のコマンドで変えられるようにするの実装計画（#5253）

受け入れ条件のハッシュ値: #5253=490ec8e77e91

## 関連リンク

- 要求仕様: [requirements.md](./requirements.md)（元の Issue: https://github.com/devbasex/ai-plugins/issues/5253 ）
- 設計書: [design.md](./design.md)、詳細設計書: [design-detail.md](./design-detail.md)
- モード: `standard`（機能追加で、公開インタフェース（`ndf relay account rename`）が増えるため、設計書と実装計画を省かない）

## 修正対象

詳細設計書の「モジュールマップ」と、構成要素ごとの関数の仕様から引き写す。関数を持たない契約・手順書・用語集のファイルは、設計書の「設計の結果」の触るファイルから引き写す。設計書の「設計の結果」にある `account_registry.py` と `account_register.py` は載せない。詳細設計書で変えないと決めたためである（詳細設計書の「モジュールマップ」の「設計書の構成要素から変えたこと」）。

| ファイル | 変える中身 |
| --- | --- |
| `plugins/ndf/src/ndf/domains/relay/rename_records.py`（新設） | `RenameRecord`・`RenameRecordError` と、`fingerprint`・`check_dirs`・`active`・`involving`・`done`・`write_active`・`finish`・`drop`・`moved_dir`・`new_matches`・`busy_text`、定数 `RENAMING_DIR`・`ACTIVE`・`DONE`・`MOVED_KINDS` |
| `plugins/ndf/src/ndf/domains/relay/rename_links.py`（新設） | `copy_fetch`・`drop_fetch`・`move_held`・`retarget_pin`・`name_through`・`pinned_through`・`chosen_through`・`held_through`・`unhold_through` |
| `plugins/ndf/src/ndf/domains/relay/account_rename.py`（新設） | `rename`・`Renamed`・`RenameError`・`Step` と、`_locks`・`_occupied`・`_judge`・`_source`・`_old_mark`・`_begin`・`_copy`・`_move`・`_fix_statusline`・`_retarget`・`_clean`・`_withdraw` |
| `plugins/ndf/src/ndf/domains/relay/accounts.py` | `pin_lock`・`pin_entry`・`held_entries` を新設し、`unhold`（`also` の項目も同じ錠の中で消す）・`use`（`store` を書く）・`clear`（錠の中で消す）・`pinned`（`pin_entry` を呼ぶ）・`held`（`held_entries` を呼ぶ）を変える |
| `plugins/ndf/src/ndf/domains/relay/account_metered.py` | `retarget_keys` を新設し、`add_api_key` の確定で結び付き先と終えていない改名を確かめ直す |
| `plugins/ndf/src/ndf/domains/relay/account_login.py` | `read_item_marked`・`put_item_copy`・`drop_item_marked` を新設し、`_admit`（終えていない改名の名前を拒む）・`_own_mark`（完了の記録の `new_mark` を引く）を変える |
| `plugins/ndf/src/ndf/adapters/keychain.py` | `Marked`・`read_marked`・`_run_both`・`_mark_of` を新設する |
| `plugins/ndf/src/ndf/domains/relay/cli_account.py` | `_acc_rename` を新設し、`_acc_remove`・`_account_registry`・`parser`・`ACCOUNT_REGISTRY`・`run`（`use` に登録簿のパスを渡し、外した間を解くときに `unhold_through` も呼ぶ）を変える |
| `plugins/ndf/src/ndf/domains/relay/cli.py` | モジュールの説明のサブコマンドの一覧に `rename` を足す |
| `plugins/ndf/src/ndf/domains/relay/wrapper.py` | `Wrapper._explicit` が `rename_links.pinned_through` を読む |
| `plugins/ndf/src/ndf/domains/relay/wrapper_launch.py` | 取得の判断で指定を読む 1 か所が `rename_links.pinned_through` を読む |
| `plugins/ndf/src/ndf/domains/relay/session_env.py` | `_set_values` が `rename_links.chosen_through` を呼ぶ |
| `plugins/ndf/src/ndf/domains/relay/launch_inputs.py` | `Reader.renames` を新設し、`Reader.read` が 1 回呼んで `Inputs.renames` に入れる。`Reader._held_until` が `rename_links.held_through` を呼び、キャッシュの鍵に `.renaming/active/` の stat を足す |
| `plugins/ndf/src/ndf/domains/relay/account_choice.py` | `usable` が `rename_links.held_through` を呼ぶ |
| `plugins/ndf/contracts/domains/ndf-files.json` | 改名の記録の置き場 `relay-renaming-active`・`relay-renaming-done` の行を足す |
| `plugins/ndf/contracts/schemas/io/relay.args.schema.json`・`relay.result.schema.json` | `rename` の引数と、結果の `moved`（`MOVED_KINDS` と同じ列挙）を足す |
| `plugins/ndf/docs/contracts/commands.md`・`plugins/ndf/docs/contracts/files.md` | `ndf check --write-spec` で作り直す（手で直さない） |
| `plugins/ndf/skills/development-workflow/references/relay-accounts.md` | 改名の使い方と、警告（別の場所の `use` の指定・残した Keychain 項目）への対処を書く |
| `docs/glossary/ndf-relay.md` | 設計書の「用語」の 3 語（改名・改名の記録・登録の指紋）を足す |
| `plugins/ndf/tests/domains/relay/test_rename_records.py`・`test_rename_links.py`・`test_rename_keychain.py`・`test_account_rename.py`・`test_rename_refusals.py`・`test_rename_launch.py`（いずれも新設）・`test_cli_account.py`・`test_account_metered.py` | 詳細設計書の各節の「単体テストの観点」と、設計書の「テスト設計」の行 |

## タスク分解

分け方と順番の理由: 機能追加なので、最初に今の `add`・`remove`・`use`・`list` の引数・出力・終了コードを縛る退行テストを置く（Task 1）。以降は詳細設計書の依存の向きの下から順に作る。末端の部品（改名の記録・Keychain の読み書き・記録の移し方・API キーの付け替え。Task 2〜5）は互いに依存しないので並列に作れる。改名の手順（`account_rename.py`）は部品を使う側で、4 つのタスクを順に積む。順は、通常の改名を 1 回で終える経路（Task 6）、書き始める前の確かめ（Task 7）、途中で失敗した後の再実行と取り下げ（Task 8）、macOS の Keychain の写し（Task 9）である。通常の経路を先に通すと、受け入れ条件 1〜8 を最初に確かめられ、確かめと再実行はその経路の前後へ足す形になるためである。Keychain の写しを最後にするのは、コピー処理の再実行と取り下げの分岐（決定 4 の表）が、Task 8 の再実行の判定の上に乗るためである。Task 10 と Task 11 は、改名の記録を読むだけなので、手順の完成を待たずに作れる。Task 10 は終えていない改名を `add`・`add-api-key`・`remove` が拒む処理で、Task 11 は起動の読み替えである。手順書と用語集（Task 12）は、コマンドの振る舞いが決まった後に書く。

### Task 1: 今の `add`・`remove`・`use`・`list` を縛る退行テスト

- **対象ファイル:** `plugins/ndf/tests/domains/relay/test_cli_account.py`
- **変更内容:** 設計書のテスト設計の条件 18 の行のとおり、既存のテスト（`test_account_add.py`・`test_account_registry.py`・`test_relay_cli.py`・`test_cli_account.py`）で、4 つのコマンドの引数・出力・終了コードを縛るものが無い組み合わせだけを足す。既存のテストの期待値は変えない
- **満たす受け入れ条件:** 18
- **進め方:** 今のコードで通るテストを書く（退行の基準なので失敗から始めない）。以降のタスクの後も通り続けることで条件 18 を確かめる

### Task 2: 改名の記録の置き場と読み書き

- **対象ファイル:** `plugins/ndf/src/ndf/domains/relay/rename_records.py`（新設）、`plugins/ndf/contracts/domains/ndf-files.json`、`plugins/ndf/docs/contracts/files.md`（生成）、`plugins/ndf/tests/domains/relay/test_rename_records.py`（新設）
- **変更内容:** 詳細設計書の「改名の記録」の関数と定数を作る。保存先の表に 2 つの置き場を足し、`ndf check --write-spec` で `files.md` を作り直す
- **満たす受け入れ条件:** 無し（条件 16・19・20・21 の土台。I3 を縛る）
- **進め方:** 単体テストの観点の表（指紋・置き場の検査・壊れた記録・完了への移し）を先に書いて落とし、実装で通す

### Task 3: Keychain の項目の識別子と値を 1 回で読み、写し、識別子で消す

- **対象ファイル:** `plugins/ndf/src/ndf/adapters/keychain.py`、`plugins/ndf/src/ndf/domains/relay/account_login.py`、`plugins/ndf/tests/domains/relay/test_rename_keychain.py`（新設）
- **変更内容:** `keychain.Marked`・`read_marked`・`_run_both`・`_mark_of` と、`account_login.read_item_marked`・`put_item_copy`・`drop_item_marked` を足す
- **満たす受け入れ条件:** 無し（条件 17 の土台）
- **前提（着手の前に済ませる）:** 設計書の「確かめられなかったこと」のとおり、macOS の手元で作り物の項目（使っていないアカウント名・サービス名と、作り物の値・16 進の識別子）を作り、`security find-generic-password -a <アカウント名> -s <サービス名> -g` の標準出力と標準エラーを採る。識別子（`gena`）と値の行が、文字列で出る形と 16 進で出る形の両方を採る（値に英数字以外を含む項目も作る）。採った出力を `test_rename_keychain.py` の入力として置き、採った後に作り物の項目を消す。開発の環境は Linux なので、採取は macOS の手元を持つ人に頼む。採った出力が設計書の想定と違えば、Task 3 に着手せず設計に戻す
- **進め方:** 前提で採った出力を偽の `security` の出力に使い、識別子と値を取り出す処理がその入力で正しく動くこと、`security` の起動を偽にして、1 回の起動で識別子と値を返すこと・起動引数と `repr` に値が出ないこと・終了コード 44 と失敗の種類のテストを先に書き、実装で通す

### Task 4: 使用率の記録・外したアカウント・`use` の指定を移す関数と、指定の錠

- **対象ファイル:** `plugins/ndf/src/ndf/domains/relay/accounts.py`、`plugins/ndf/src/ndf/domains/relay/rename_links.py`（新設）、`plugins/ndf/src/ndf/domains/relay/cli_account.py::run`、`plugins/ndf/tests/domains/relay/test_rename_links.py`（新設）
- **変更内容:** `accounts.pin_lock`・`accounts.pin_entry` を足し、`use`・`clear` を錠の中で書くように変える。`pinned` は `pin_entry` を、`held` は `held_entries` を呼ぶ形にする。`use` は `store` を書く。`rename_links` に `copy_fetch`・`drop_fetch`・`move_held`・`retarget_pin` を足す。`cli_account.run` は `use` へ登録簿のパスを渡す（詳細設計書の `use` の説明。モジュールマップの表には無いが、`use` の呼び手がここだけのため足す）
- **満たす受け入れ条件:** 無し（条件 4・5 の土台）
- **進め方:** 単体テストの観点の表（同じ中身のコピー・世代を持たない登録のファイル名・別の世代の項目を動かさない・決定 5 の表の 4 行・並行した `use` の書き込みが失われない）を先に書き、実装で通す

### Task 5: API キーの結び付きの付け替え

- **対象ファイル:** `plugins/ndf/src/ndf/domains/relay/account_metered.py::retarget_keys`、`plugins/ndf/tests/domains/relay/test_account_metered.py`
- **変更内容:** `retarget_keys` を足す。書き換えるのは記録の `keys` の行と、旧い名前が未登録のときのほかの旧い名前の行だけで、2 本以上になるなら何も書かずに `refused`
- **満たす受け入れ条件:** 無し（条件 6 の土台）
- **進め方:** 結び付いた行の `account` だけが変わりキーの値が同じこと・2 本になる場合のテストを先に書き、実装で通す

### Task 6: 通常の改名を 1 回で終える（`ndf relay account rename`）

- **対象ファイル:** `plugins/ndf/src/ndf/domains/relay/account_rename.py`（新設）、`plugins/ndf/src/ndf/domains/relay/cli_account.py::_acc_rename`・`::_account_registry`・`::parser`・`::ACCOUNT_REGISTRY`、`plugins/ndf/src/ndf/domains/relay/cli.py`、`plugins/ndf/contracts/schemas/io/relay.args.schema.json`、`plugins/ndf/contracts/schemas/io/relay.result.schema.json`、`plugins/ndf/docs/contracts/commands.md`（生成）、`plugins/ndf/tests/domains/relay/test_account_rename.py`（新設）、`plugins/ndf/tests/domains/relay/test_cli_account.py`
- **変更内容:** 改名の前の保留の解消（`account_dir.settle_pending` の呼び出し。詳細設計書の `rename` の手順 7）、`rename`・`Renamed`・`RenameError`・`Step`・`_locks`・`_begin`・`_copy`（使用率の記録）・`_move`・`_fix_statusline`・`_retarget`・`_clean`（使用率の記録と空の使用の届け）と、`_judge` の `FRESH` の行を作る。CLI に `rename` を足し、`ndf check --write-spec` で `commands.md` を作り直す。Keychain の分岐は Task 9 で足す（このタスクでは Linux の経路だけを通す）
- **満たす受け入れ条件:** 1・2・3・4・5・6・7・8・13
- **進め方:** 世代を持つ登録と持たない登録の両方で、条件 1〜8 の状態になる改名のテストと、同じ名前・形の違う同じ名前のテストを先に書いて落とし、実装で通す

### Task 7: 書き始める前の確かめで何も変えずに止まる

- **対象ファイル:** `plugins/ndf/src/ndf/domains/relay/account_rename.py`、`plugins/ndf/tests/domains/relay/test_account_rename.py`
- **変更内容:** `_occupied` と、`_judge` の拒否の行（使用中・削除の途中・旧い名前が未登録・新しい名前が空いていない）、`_locks` の時間切れ、名前の形の検査、`_begin` の API キーの名前との重なりを作る
- **満たす受け入れ条件:** 9・10・11・12・14・15
- **進め方:** 各拒否で保存先の全ファイルが改名前と同じであること（終わったプロセスの使用の届けを含む）と、`rename a b` と `rename b a` を同時に打ってもデッドロックしないことのテストを先に書き、実装で通す

### Task 8: 途中で失敗した後の再実行・取り下げ・完了の記録

- **対象ファイル:** `plugins/ndf/src/ndf/domains/relay/account_rename.py`、`plugins/ndf/tests/domains/relay/test_account_rename.py`
- **変更内容:** `_judge` の再実行の判定の表の残りの行（`DONE`・`RESUME`・`AFTER_MOVE`・`WITHDRAW`・`GONE_BEFORE`・`GONE_AFTER`・別の改名の途中・別の登録簿の記録）と `_withdraw` を作る。完了で記録を `.renaming/done/` へ移し、終えた後の打ち直しに同じ `moved` を返す
- **満たす受け入れ条件:** 16・20
- **進め方:** 4 つの処理の各直後に失敗を入れて同じ引数で打ち直すテストと、再実行の判定の表の各行のテストを先に書き、実装で通す

### Task 9: macOS の Keychain の項目を新しい名前へ写し、持ち主を確かめた旧い項目だけを消す

- **対象ファイル:** `plugins/ndf/src/ndf/domains/relay/account_rename.py`、`plugins/ndf/src/ndf/domains/relay/account_login.py::_own_mark`、`plugins/ndf/tests/domains/relay/test_account_rename.py`
- **変更内容:** `_source`（保留を当てた後にコピー元の項目を読み、`FRESH`・`RESUME` の両方で期待する識別子と照合する）と `_old_mark` を足し、`_copy`・`_clean`・`_withdraw`・`_judge` に、決定 4 の表の Keychain の分岐（コピー元の確かめ・前回のコピーの書き直し・`old_mark` での削除・確かめられない項目を残す警告）を足す。`_own_mark` は、世代を持たない登録で完了の記録の `new_mark` を返す
- **満たす受け入れ条件:** 17
- **進め方:** Task 3 の関数を偽にして、設計書のテスト設計の条件 17 の行（呼び出しの順・`create`・識別子・残す場合の警告）を先に書き、実装で通す

### Task 10: 終えていない改名の名前を `add`・`add-api-key`・`remove` が拒む

- **対象ファイル:** `plugins/ndf/src/ndf/domains/relay/account_login.py::_admit`、`plugins/ndf/src/ndf/domains/relay/account_metered.py::add_api_key`、`plugins/ndf/src/ndf/domains/relay/cli_account.py::_acc_remove`、`plugins/ndf/tests/domains/relay/test_rename_refusals.py`（新設）
- **変更内容:** 3 つの入口で `rename_records.active` と `involving` を見て、終えていない改名の旧い名前・新しい名前なら何も変えずに `refused`（`busy_text`）で止める。`_acc_remove` は、OAuth の登録かどうかの判定より前に確かめる
- **満たす受け入れ条件:** 19・21
- **進め方:** `rename_records.write_active` で記録を置き、3 つの入口が拒むこと・関わりの無い名前は今のまま通ることのテストを先に書き、実装で通す

### Task 11: 移動の後に止まった改名を、起動の側が新しい名前へ読み替える

- **対象ファイル:** `plugins/ndf/src/ndf/domains/relay/rename_links.py::pinned_through`・`::chosen_through`・`::held_through`、`plugins/ndf/src/ndf/domains/relay/wrapper.py::Wrapper._explicit`、`plugins/ndf/src/ndf/domains/relay/wrapper_launch.py`、`plugins/ndf/src/ndf/domains/relay/session_env.py::_set_values`、`plugins/ndf/src/ndf/domains/relay/launch_inputs.py::Reader._held_until`、`plugins/ndf/src/ndf/domains/relay/account_choice.py::usable`、`plugins/ndf/tests/domains/relay/test_rename_launch.py`（新設）
- **変更内容:** 詳細設計書の「起動の側の読み替え」のとおり、4 つの読み替えの関数（`name_through`・`pinned_through`・`chosen_through`・`held_through`）と外した間の解除（`unhold_through`。`cli_account.run` の `use` の枝が `accounts.unhold` の代わりに呼ぶ）と `Reader.renames` を足し、5 つの読み手が呼ぶ関数を替える。`.renaming/active/` は 1 回の判断で 1 回だけ一覧する
- **満たす受け入れ条件:** 無し（設計書の「移動処理の後に失敗したとき」の「この版のラッパー」の列を縛る）
- **進め方:** 旧い名前の指定が新しい名前へ読み替わり知らせが 1 回出ること・旧い名前に登録が有れば読み替えないこと・壊れた記録で起動が止まらないことのテストを先に書き、実装で通す

### Task 12: 手順書と用語集

- **対象ファイル:** `plugins/ndf/skills/development-workflow/references/relay-accounts.md`、`docs/glossary/ndf-relay.md`
- **変更内容:** 手順書に `rename` の使い方と、結果の警告（別の場所の `use` の指定・残した Keychain 項目）への対処を書く。用語集に設計書の「用語」の 3 語を足す
- **満たす受け入れ条件:** 無し
- **進め方:** 文書の変更なのでテスト駆動にしない。手順書に書くコマンドは、書く前に一時ディレクトリの登録簿で打って結果を確かめる

## レビューの単位

| 単位 | 含むタスク | 満たす受け入れ条件 | 見込みの差分の行数 | 実行順 | 先に要る単位 | マージの順 | 実際の行数 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 退行テスト | Task 1 | 5253:18 | 100 | 1 | 無し | 1 |  |
| 改名の記録 | Task 2 | 無し | 420 | 1 | 無し | 2 |  |
| Keychain の読み書き | Task 3 | 無し | 330 | 1 | 無し | 3 |  |
| 記録の移し方 | Task 4 | 無し | 400 | 1 | 無し | 4 |  |
| API キーの付け替え | Task 5 | 無し | 150 | 1 | 無し | 5 |  |
| 通常の改名 | Task 6 | 5253:1・5253:2・5253:3・5253:4・5253:5・5253:6・5253:7・5253:8・5253:13 | 600 | 2 | 退行テスト（改名の CLI のテストを退行テストと同じ test_cli_account.py に足し、改名を足す前の振る舞いを先に縛る）、改名の記録（改名の手順が rename_records の記録の書き込みと完了を使う）、記録の移し方（改名の手順が rename_links の copy_fetch・drop_fetch・move_held・retarget_pin を呼ぶ）、API キーの付け替え（付け替え処理が account_metered.retarget_keys を呼ぶ） | 6 |  |
| 確かめと拒否 | Task 7 | 5253:9・5253:10・5253:11・5253:12・5253:14・5253:15 | 300 | 3 | 通常の改名（同じ新設の account_rename.py の _judge と test_account_rename.py に拒否の行を足す） | 9 |  |
| 再実行と取り下げ | Task 8 | 5253:16・5253:20 | 400 | 4 | 確かめと拒否（再実行の判定が確かめの拒否の行の上に乗り、同じ account_rename.py と test_account_rename.py に足す） | 10 |  |
| Keychain の写し | Task 9 | 5253:17 | 350 | 5 | 再実行と取り下げ（コピー処理の再実行と取り下げの Keychain の分岐が再実行の判定と _withdraw の上に乗る）、Keychain の読み書き（写しと削除が account_login の read_item_marked・put_item_copy・drop_item_marked を使う） | 11 |  |
| 終えていない改名の拒否 | Task 10 | 5253:19・5253:21 | 260 | 2 | 改名の記録（3 つの入口が rename_records の active・involving・busy_text を読む） | 7 |  |
| 起動の読み替え | Task 11 | 無し | 350 | 2 | 改名の記録（読み替えが rename_records の RenameRecord と active を読む）、記録の移し方（読み替えの関数を新設の rename_links.py に足す） | 8 |  |
| 手順書と用語集 | Task 12 | 無し | 60 | 6 | Keychain の写し（手順書が改名の結果の警告（残した Keychain 項目）への対処を書くので、振る舞いが決まった後に書く） | 12 |  |

分け方の理由: 見込みの差分が合わせて約 3,900 行あり、1 つの単位の上限（1,000 行）を超えるので、詳細設計書の依存の向きで分けた。末端の部品（改名の記録・Keychain の読み書き・記録の移し方・API キーの付け替え）は別々の単位にして並列に流す。改名の手順は同じ新設の `account_rename.py` と `test_account_rename.py` を 4 つのタスクが順に育てるので、通常の改名・確かめ・再実行・Keychain の写しの 4 つの単位を直列にした。通常の改名の単位は約 600 行で目安の 400 行を超えるが、CLI の入口と条件 1〜8 の状態を一度に通さないと単独で動く改名にならないため、これ以上は分けない。改名の記録の単位（約 420 行）も目安を少し超えるが、記録の形・読み書き・検索は 1 つの新設モジュールの中で互いに使い合うので分けない。終えていない改名の拒否と起動の読み替えは、改名の記録を読むだけなので、手順の単位と並列に流す。行数には、`ndf check --write-spec` が作り直す `plugins/ndf/docs/contracts/commands.md`・`plugins/ndf/docs/contracts/files.md` を数えない。数え方の例: `git diff --shortstat <ベース>...HEAD -- . ':(exclude)plugins/ndf/docs/contracts/commands.md' ':(exclude)plugins/ndf/docs/contracts/files.md'`

## 並列と直列

| 実行順 | この実行順の単位 | 並列に流れる単位（依存が無く、触るファイルが重ならない） | 直列に残す依存と理由 |
| --- | --- | --- | --- |
| 1 | 退行テスト、改名の記録、Keychain の読み書き、記録の移し方、API キーの付け替え | 退行テスト: 改名の記録、Keychain の読み書き、記録の移し方、API キーの付け替え、終えていない改名の拒否、起動の読み替え<br>改名の記録: 退行テスト、Keychain の読み書き、記録の移し方、API キーの付け替え<br>Keychain の読み書き: 退行テスト、改名の記録、記録の移し方、API キーの付け替え、通常の改名、確かめと拒否、再実行と取り下げ、終えていない改名の拒否、起動の読み替え<br>記録の移し方: 退行テスト、改名の記録、Keychain の読み書き、API キーの付け替え、終えていない改名の拒否<br>API キーの付け替え: 退行テスト、改名の記録、Keychain の読み書き、記録の移し方、終えていない改名の拒否、起動の読み替え | 無し |
| 2 | 通常の改名、終えていない改名の拒否、起動の読み替え | 通常の改名: Keychain の読み書き、終えていない改名の拒否、起動の読み替え<br>終えていない改名の拒否: 退行テスト、Keychain の読み書き、記録の移し方、API キーの付け替え、通常の改名、確かめと拒否、再実行と取り下げ、Keychain の写し、起動の読み替え、手順書と用語集<br>起動の読み替え: 退行テスト、Keychain の読み書き、API キーの付け替え、通常の改名、確かめと拒否、再実行と取り下げ、Keychain の写し、終えていない改名の拒否、手順書と用語集 | 退行テスト → 通常の改名: 改名の CLI のテストを退行テストと同じ test_cli_account.py に足し、改名を足す前の振る舞いを先に縛る<br>改名の記録 → 通常の改名: 改名の手順が rename_records の記録の書き込みと完了を使う<br>記録の移し方 → 通常の改名: 改名の手順が rename_links の copy_fetch・drop_fetch・move_held・retarget_pin を呼ぶ<br>API キーの付け替え → 通常の改名: 付け替え処理が account_metered.retarget_keys を呼ぶ<br>改名の記録 → 終えていない改名の拒否: 3 つの入口が rename_records の active・involving・busy_text を読む<br>改名の記録 → 起動の読み替え: 読み替えが rename_records の RenameRecord と active を読む<br>記録の移し方 → 起動の読み替え: 読み替えの関数を新設の rename_links.py に足す |
| 3 | 確かめと拒否 | 確かめと拒否: Keychain の読み書き、終えていない改名の拒否、起動の読み替え | 通常の改名 → 確かめと拒否: 同じ新設の account_rename.py の _judge と test_account_rename.py に拒否の行を足す |
| 4 | 再実行と取り下げ | 再実行と取り下げ: Keychain の読み書き、終えていない改名の拒否、起動の読み替え | 確かめと拒否 → 再実行と取り下げ: 再実行の判定が確かめの拒否の行の上に乗り、同じ account_rename.py と test_account_rename.py に足す |
| 5 | Keychain の写し | Keychain の写し: 終えていない改名の拒否、起動の読み替え | 再実行と取り下げ → Keychain の写し: コピー処理の再実行と取り下げの Keychain の分岐が再実行の判定と _withdraw の上に乗る<br>Keychain の読み書き → Keychain の写し: 写しと削除が account_login の read_item_marked・put_item_copy・drop_item_marked を使う |
| 6 | 手順書と用語集 | 手順書と用語集: 終えていない改名の拒否、起動の読み替え | Keychain の写し → 手順書と用語集: 手順書が改名の結果の警告（残した Keychain 項目）への対処を書くので、振る舞いが決まった後に書く |

## リファクタリングの時機

| 時機 | 対象 | 理由 |
| --- | --- | --- |
| 実装の前（準備のリファクタリング） | しない | 既存のファイルで最も大きい `account_registry.py`（1,000 行）は、詳細設計で新設の `rename_records.py` へ逃がしたので触らない。触る既存のファイルは `accounts.py` 966 行・`account_login.py` 896 行・`account_metered.py` 415 行・`cli_account.py` 559 行で、どれも 12 タスクのうち 1〜3 タスクだけが触る。4 タスクが触る `account_rename.py` は新設である。覆うテストは `test_account_add.py` 48 件・`test_account_registry.py` 45 件・`test_account_keychain_check.py` 26 件・`test_cli_account.py` 13 件・`test_account_metered.py` 8 件 |
| 実装の中 | 各タスクで行う | `tdd-cycle` のリファクタリングのステップ |
| スプリントの終わり（cross-refactoring） | `account_rename.py` の `_judge`・`_clean`・`_withdraw` の片付けの重複、`rename_links.py` の 3 つの読み替えの関数（`pinned_through`・`chosen_through`・`held_through`）の共通の条件、`test_account_rename.py` に 4 つの単位が足すテストの準備（一時ディレクトリの登録簿・偽の Keychain） | `account_rename.py` は 4 つの単位が順に育て、取り下げと「もう無い」の片付けが同じ形の削除を持つ。読み替えの 3 関数は同じ条件（`moved` と指紋の照合）を使う。テストの準備は 4 つの単位が同じファイルへ足すので重複しやすい |

## リスクと対処

| リスク | 対処 |
| --- | --- |
| 既存のファイルが検査の規則 `lines`（1,000 行の上限）を超える。`accounts.py`（966 行）に `pin_lock` と `use`・`clear` の変更、`account_login.py`（896 行）に Task 3・9・10 の変更、`wrapper.py`（926 行）・`account_choice.py`（939 行）に読み替えの呼び出しを足す | 各単位で `ndf check` の `lines` を通してからマージする。超えるときは、その単位の中で足す関数を新設のモジュール（`rename_links.py`・`rename_records.py`）へ寄せ、詳細設計書の分け方の理由と同じ考え方で処理する |
| 同じファイルを触る別の Issue「登録するつもりのアカウントを確かめない」（ https://github.com/devbasex/ai-plugins/issues/5252 ）が `cli_account.py`・`account_login.py` を変える | 実装のマージのときに突き合わせる（設計書の「影響と危険」）。この計画の単位は関数の名前で触る範囲を書いたので、衝突した関数を特定しやすい |
| macOS の Keychain の写しは開発の環境で実機を確かめられない | `security -g` の出力の形は、Task 3 の前提として実装の前に macOS の手元で採り、テストの入力にする。Task 3・9 は `security` の起動を偽にして、呼び出しの順と引数を縛る。改名の全体の実機の確認はリリース後（要求仕様書の「リリース後の確認の計画」の条件 17） |
| 開発者の手元の実際の登録簿を書き換える | テストはすべて一時ディレクトリの登録簿で行う（要求仕様書の「境界」） |

## 完了の定義

- [ ] 受け入れ条件（1〜21）をすべて満たし、条件ごとに確かめ方と結果が対応している
- [ ] `uv run --frozen --project . --all-extras pytest plugins/ndf/tests/domains/relay -q -n 4` が通る
- [ ] `bash scripts/check-lint.sh` と `ndf check` が通る
- [ ] リリース後に、Linux と macOS の手元で条件 2・4・17 を確かめる（要求仕様書の「リリース後の確認の計画」）
