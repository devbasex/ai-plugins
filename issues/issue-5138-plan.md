# #5138: macOS で、ラッパーの子の判定・レーンの生死の判定・アカウントの登録を Linux と同じに動かす（実装計画）

受け入れ条件のハッシュ値: #5138=3f45d2393677

## 関連リンク
- 要求仕様: [issue-5138-requirements.md](./issue-5138-requirements.md)（元の課題は https://github.com/devbasex/ai-plugins/issues/5138 ）。受け入れ条件は番号で指す
- 設計書: [issue-5138-design.md](./issue-5138-design.md)、詳細設計書: [issue-5138-design-detail.md](./issue-5138-design-detail.md)
- モード: `standard`（主の部分は機能追加。触るファイルが 4 を超え、新設する関数があるため、設計書・詳細設計書・実装計画のどれも省かない）

## 修正対象

詳細設計書の「地図」と、設計書の「設計の結果」の触るファイル（テストと文書）から引き写した。関数の仕様は詳細設計書の該当する節にある。

| ファイル | 変える中身 |
| --- | --- |
| `plugins/ndf/src/ndf/domains/relay/procinfo.py`（新設） | psutil でプロセスの親子・名前・実行ファイル・起動引数・作業ディレクトリを OS によらず読む。読めないプロセスを持ち主で分ける |
| `plugins/ndf/src/ndf/domains/relay/notice.py` | ラッパーの子の判定を `procinfo` に任せる。`_parent_and_name` を削除 |
| `plugins/ndf/src/ndf/domains/relay/observe.py` | シェルの数を `procinfo` から数える。`_is_conductor` を新設し、`process_children`・`_parent_of`・`_args` を削除 |
| `plugins/ndf/src/ndf/domains/relay/hub.py` | 子の一覧を `procinfo.children_map` から組む |
| `plugins/ndf/src/ndf/domains/relay/cli.py` | 消えた作業ディレクトリの表示を `procinfo.cwd_label` から得る。定数 `PROC_CWD`・`DELETED_SUFFIX` を削除 |
| `plugins/ndf/src/ndf/domains/relay/account_choice.py` | 一時ファイルの掃除の起動引数を `procinfo.sweep_cmdlines` から得る。macOS では候補ごとに開始時刻で判定する（`_blocked` を新設、`_cmdline` を削除） |
| `plugins/ndf/src/ndf/adapters/keychain.py`（新設） | `security` コマンドで Keychain の項目を読む・書く・消す。結果を種類へ分ける |
| `plugins/ndf/contracts/limits/relay.keychain.json`・`relay.keychain-prompt.json`・`relay.keychain-recheck.json`（新設） | `security` の待ちの上限と、起動の前の確かめを読み直す間隔 |
| `plugins/ndf/src/ndf/domains/relay/account_files.py` | 資格情報の保存先を OS で選び、読む・置き換える・移す・消すを 1 か所で行う |
| `plugins/ndf/src/ndf/domains/relay/account_registry.py` | 設定ディレクトリの文字列を決める `child_config_dir` を新設し、`pending_dir` を `account_login` から移す。`remove_account`・`Removal` で項目を消せないときに登録を外さない |
| `plugins/ndf/src/ndf/domains/relay/account_dir.py` | 起動の前の確かめで資格情報を保存先の関数で読む。macOS のスタンプ（`credential_stamps` を新設） |
| `plugins/ndf/src/ndf/domains/relay/launch_inputs.py` | macOS で判定を作った時刻を持ち、60 秒を過ぎたら読み直す（`_recheck_due` を新設） |
| `plugins/ndf/src/ndf/domains/relay/account_login.py` | macOS で登録を断るのをやめ、ログインの確かめ・確定の再開・途中の状態を捨てる処理を保存先の関数で行う |
| `plugins/ndf/src/ndf/domains/relay/account_register.py` | `register_held` が macOS で確定の順に項目を移す |
| `plugins/ndf/src/ndf/domains/relay/accounts.py` | 使用率の取得とトークンの更新で、資格情報を保存先の関数で読み書きする |
| `plugins/ndf/src/ndf/domains/relay/cli_account.py` | `account remove` が項目を消せないときに止まる |
| `plugins/ndf/contracts/domains/env.json` | 子へ渡さない環境変数に `CLAUDE_SECURESTORAGE_CONFIG_DIR` を足す |
| `plugins/ndf/skills/development-workflow/references/relay-accounts.md`、`docs/specifications/ndf-relay-account-config-dir.md`・`ndf-lane-idle-conductor.md`・`ndf-relay-launch-failure.md` | 「macOS では働かない」「Linux だけで使える」の記述を直す |
| `plugins/ndf/tests/domains/relay/test_procinfo.py`（新設）、`plugins/ndf/tests/adapters/test_keychain.py`（新設）、`plugins/ndf/tests/domains/relay/` の `test_notice.py`・`test_relay_observe.py`・`test_relay_cli.py`・`test_relay_key_recovery.py`・`test_account_dir.py`・`test_account_registry.py`・`test_relay_usage_fetch.py` | 設計書の「テスト設計」の表のとおりに足し、`/proc` のファイルで組むテストを psutil の返りの差し替えへ書き直す |

## タスク分解

テストの観点は、設計書の「テスト設計」の表と、詳細設計書の各節の「単体テストの観点」にある。パスは `plugins/ndf/` からの相対で書く。

### Task 1: プロセスの情報を OS によらず読む部品を作る
- **対象ファイル:**
  - `src/ndf/domains/relay/procinfo.py`（新設）
  - `tests/domains/relay/test_procinfo.py`（新設）
- **変更内容:** 詳細設計書の「プロセスの情報の読み取り」の関数を作る。作る関数は `is_claude_name`・`parent_and_claude`・`is_claude`・`children_map`・`args`・`cwd_label`・`sweep_cmdlines`・`Sweep` である。読めないプロセスは、設計書の「読めないプロセスの扱い」の 4 区分で分ける
- **満たす受け入れ条件:** 6、16
- **進め方:** 機能追加なので、最初に今の Linux の振る舞いを縛るテスト（受け入れ条件 3・6 の前提の確認のテスト）が通ることを確かめる。続けて psutil の返りを差し替えた失敗するテスト → 通す最小実装 → 整理

### Task 2: ラッパーの子の判定をネイティブインストールの claude で通す
- **対象ファイル:**
  - `src/ndf/domains/relay/notice.py`
  - `tests/domains/relay/test_notice.py`
- **変更内容:** `first_claude`・`position` が親のたどりと claude の見分けを `procinfo` に任せる。`_parent_and_name` を削除する
- **満たす受け入れ条件:** 1、2、3
- **進め方:** 失敗するテスト（名前が `2.1.332`・実行ファイルが `…/claude/versions/2.1.332` の親）→ 通す最小実装 → 整理

### Task 3: `/proc` の無い環境でシェルの数を数える
- **対象ファイル:**
  - `src/ndf/domains/relay/observe.py`
  - `src/ndf/domains/relay/hub.py`
  - `tests/domains/relay/test_relay_observe.py`
- **変更内容:** `live_shells` が子の一覧と起動引数を `procinfo` から得る。conductor の見分けを `_is_conductor`（決定 1 の規則）にする。`hub.py` は呼ぶ先を `procinfo.children_map` へ替える。`/proc` のファイルで組むテストを psutil の返りの差し替えへ書き直す
- **満たす受け入れ条件:** 4、5、6、16
- **進め方:** 失敗するテスト → 通す最小実装 → 整理。書き直した後も受け入れ条件 6 の前提の確認のテストが通ることを確かめる

### Task 4: 消えた作業ディレクトリの表示を OS によらず出す
- **対象ファイル:**
  - `src/ndf/domains/relay/cli.py`
  - `tests/domains/relay/test_relay_cli.py`
- **変更内容:** `_cwd` が `procinfo.cwd_label` から表示を得る。`PWD`・「（不明）」へ落ちる順は変えない
- **満たす受け入れ条件:** 13
- **進め方:** 失敗するテスト → 通す最小実装 → 整理

### Task 5: macOS で設定の一時ファイルを掃除する
- **対象ファイル:**
  - `src/ndf/domains/relay/account_choice.py`
  - `tests/domains/relay/test_relay_key_recovery.py`
- **変更内容:** `_sweep`・`_cmdlines` が `procinfo.sweep_cmdlines` を使う。macOS では、設計書の「macOS の掃除の候補ごとの判定」で候補ごとに判定する（`_blocked` を新設、`_cmdline` を削除）。`procinfo.shuts_out_others` を新設し、macOS では、掃除が別の UID のプロセスを外す前と、`key_target` が一時ファイルを書く前に、`settings` を別の UID が辿れないことを確かめる（設計書の決定 3）。確かめられなければ、掃除は何も消さず、起動は `key_record` で止める。Linux は今と同じく、読めないプロセスがあれば何も消さず、起動の前にも確かめない
- **満たす受け入れ条件:** 14、16
- **進め方:** 失敗するテスト（候補 A だけが残り B が消える場合を含む）→ 通す最小実装 → 整理

### Task 6: Keychain の項目を読み書きする部品と待ちの上限を作る
- **対象ファイル:**
  - `src/ndf/adapters/keychain.py`（新設）
  - `tests/adapters/test_keychain.py`（新設）
  - `contracts/limits/relay.keychain.json`・`relay.keychain-prompt.json`・`relay.keychain-recheck.json`（新設）
- **変更内容:** 詳細設計書の「Keychain の読み書き」の関数を作る。項目の名前は claude と同じ規則で組み、値は標準入力の 16 進でだけ渡す。終了コードと打ち切りを決定 8 の表の結果へ分ける
- **満たす受け入れ条件:** 11
- **進め方:** `security` の実行を差し替えた失敗するテスト（起動引数に値が無いこと・終了コードごとの結果）→ 通す最小実装 → 整理

### Task 7: 資格情報の保存先を OS で選ぶ
- **対象ファイル:**
  - `src/ndf/domains/relay/account_files.py`
  - `src/ndf/domains/relay/account_registry.py`（`child_config_dir`・`pending_dir`・`PENDING_CONFIG`）
  - `src/ndf/domains/relay/account_login.py`（`pending_dir`・`PENDING_CONFIG` を移す元）
  - `src/ndf/domains/relay/account_dir.py`（`read_auth`・`replace_auth`・`apply_pending` の既存の呼び出し元: `_checked`・`prepare`）
  - `src/ndf/domains/relay/accounts.py`（既存の呼び出し元: `_ready`・`_credentials`・`_refresh_check`・`_refresh_apply`・`_reread`・`_keep`）
  - `tests/domains/relay/test_account_dir.py`・`tests/domains/relay/test_relay_usage_fetch.py`
- **変更内容:** 詳細設計書の「資格情報の保存先」の関数を作る。Linux は今の認証ファイルの処理のまま、macOS は Keychain の項目だけを読み書きする。共有の設定ディレクトリと保存先の外を `not_account_local` で断る（I1）。新しく項目を作る前に同じ名前の項目が無いことを確かめる関数（`item_absent`。設計書の決定 9）を作る（I19）。`account_login.py` を触るのは、`child_config_dir` が `account_login` を参照して循環しないよう `pending_dir` を移すためである
- **呼び出し元の移行:** `read_auth`・`replace_auth`・`apply_pending` に必須の引数 `target` を足すので、既存の呼び出し元（`account_dir.py` の `_checked`・`prepare`、`accounts.py` の `_ready`・`_credentials`・`_refresh_check`・`_refresh_apply`・`_reread`・`_keep`）も、この単位の中で `Target` を作って渡す形へ移す。移すのは引数を渡すところまでで、macOS の振る舞いは Task 8・Task 12 で足す。Linux は `target` を使わないので、この単位をマージした時点で既存のテストがそのまま通る。必須の引数を足す単位と呼び出し元を移す単位を分けると、先にマージした時点で起動の前の用意と使用率の取得が引数の不足で落ちるためである
- **満たす受け入れ条件:** 12、16
- **進め方:** 失敗するテスト → 通す最小実装 → 整理

### Task 8: 起動の前の確かめで Keychain の資格情報を見る
- **対象ファイル:**
  - `src/ndf/domains/relay/account_dir.py`
  - `src/ndf/domains/relay/launch_inputs.py`
  - `tests/domains/relay/test_account_dir.py`
- **変更内容:** `_check_credentials`・`check_account` が保存先の関数で読む（`Target` を渡す形は Task 7 で済んでいる）。macOS のスタンプを既定の Keychain のファイルにする（`credential_stamps`）。`relay.keychain-recheck`（60 秒）を過ぎた判定を読み直す（`LaunchCache`・`Reader._probe`・`_recheck_due`）
- **満たす受け入れ条件:** 9、10
- **進め方:** 失敗するテスト（設計書の「起動の前の確かめのスタンプ」の行）→ 通す最小実装 → 整理

### Task 9: macOS で登録のログインと確定を通す
- **対象ファイル:**
  - `src/ndf/domains/relay/account_login.py`（`check_name`・`_start`・`_register`・`_pass_code`・`add`・`_resume`・`_commit_path`・`keychain_failure`）
  - `src/ndf/domains/relay/account_register.py`
  - `tests/domains/relay/test_account_registry.py`
- **変更内容:** macOS で登録を断るのをやめる。ログインは途中の設定ディレクトリで行い、ログインの子を起動する前に、途中の項目と同じ名前の項目が無いことを確かめる（I19）。確定のときに設計書の「処理の流れ」の順で項目を移す。`commit.json` の `stage` があれば、記録した手順の続きから確定を続ける（I20）。途中の項目が無く続けられないときは、途中の状態を捨てて 1 回目からやり直せるようにする。`_pass_code` は `commit.json` を書いた後の失敗では途中の状態を捨てない。読めないときと 1 行に収まらないときは決定 8 の文で止まる
- **満たす受け入れ条件:** 7、11、12
- **進め方:** 失敗するテスト（確定の各時点で止めて打ち直す場合を含む）→ 通す最小実装 → 整理

### Task 10: 登録の途中の状態を捨てる処理とログアウトを macOS に合わせる
- **対象ファイル:**
  - `src/ndf/domains/relay/account_login.py`（`discard_pending`・`sweep_pending`・`_discard_expired`・`logout`）
  - `contracts/domains/env.json`
  - `tests/domains/relay/test_account_registry.py`
- **変更内容:** 途中の項目を先に消し、消せたときだけディレクトリを消す（I18）。確定の途中の `commit.json` のあるディレクトリは期限を過ぎても捨てず、確定が済んだ（本登録の `account.json` の世代が同じ）ディレクトリは掃除で消す。子へ渡さない環境変数に `CLAUDE_SECURESTORAGE_CONFIG_DIR` を足す（決定 7）
- **満たす受け入れ条件:** 11
- **進め方:** 失敗するテスト → 通す最小実装 → 整理

### Task 11: アカウントの削除で項目を消す
- **対象ファイル:**
  - `src/ndf/domains/relay/account_login.py`（`check_item`・`purge_item`）
  - `src/ndf/domains/relay/account_registry.py`（`remove_account`・`Removal`）
  - `src/ndf/domains/relay/cli_account.py`
  - `tests/domains/relay/test_account_registry.py`
- **変更内容:** 今の登録を外す分岐だけで本登録の項目を消す。対象の確かめ（I1）は `release`（ログアウト）より前に行い、拒めば `release` を呼ばずに止まる。消せなければ登録を外さずに `Removal.blocked` を返し、`account remove` がロックの解除と打ち直しを案内して止まる
- **満たす受け入れ条件:** なし（設計書の「テスト設計」の「削除」の行で縛る）
- **進め方:** 失敗するテスト（前の削除の残りだけを消す打ち直しで項目が残る場合と、確かめで拒むと `release` が呼ばれない場合を含む）→ 通す最小実装 → 整理

### Task 12: 使用率の取得とトークンの更新を Keychain で行う
- **対象ファイル:**
  - `src/ndf/domains/relay/accounts.py`
  - `tests/domains/relay/test_relay_usage_fetch.py`
- **変更内容:** `_refresh_check`・`_refresh_apply`・`_reread`・`_keep` に macOS の振る舞いを足す（`Target` を渡す形は Task 7 で済んでいる）。書く直前に読み直して組が変わっていれば書かず、書き込みに失敗した新しいトークンは保留の更新に残す。更新の API の成功の直後の最初の読み直しが失敗したときも、書き込みを試さずに保留に残す。書き込みの 1 行に収まらない中身なら、更新の API を呼ばずに更新を claude 自身に任せる
- **満たす受け入れ条件:** 8、10
- **進め方:** 失敗するテスト（設計書の「テスト設計」の 8 と 8（保留）の行）→ 通す最小実装 → 整理

### Task 13: 確定仕様と手順書の「macOS では働かない」を直す
- **対象ファイル:**
  - `skills/development-workflow/references/relay-accounts.md`（`plugins/ndf/` の下）
  - `docs/specifications/ndf-relay-account-config-dir.md`・`ndf-lane-idle-conductor.md`・`ndf-relay-launch-failure.md`（リポジトリの根の下）
- **変更内容:** 「macOS では働かない」「Linux だけで使える」の記述を、実装した振る舞いに合わせて直す
- **満たす受け入れ条件:** なし（設計書の「影響と危険」で直すと決めた箇所）
- **進め方:** 文書の変更なのでテスト駆動を適用しない。直した後に、直した記述が実装の振る舞いと合うかを読み比べる

## レビューの単位

<!-- ndf plan units render が単位のファイルから作る。手で書かない -->

| 単位 | 含むタスク | 満たす受け入れ条件 | 見込みの差分の行数 | 実行順 | 先に要る単位 | マージの順 | 実際の行数 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| プロセスの情報の読み取り | Task 1 | 5138:6・5138:16 | 350 | 1 | 無し | 1 |  |
| ラッパーの子の判定 | Task 2 | 5138:1・5138:2・5138:3 | 100 | 2 | プロセスの情報の読み取り（notice.py が procinfo.py の parent_and_claude を使う） | 3 |  |
| シェルの数 | Task 3 | 5138:4・5138:5・5138:6・5138:16 | 260 | 2 | プロセスの情報の読み取り（procinfo.py の children_map と args を使う） | 4 |  |
| 作業ディレクトリの表示と掃除 | Task 4・5 | 5138:13・5138:14・5138:16 | 360 | 2 | プロセスの情報の読み取り（procinfo.py の cwd_label と sweep_cmdlines を使う） | 5 |  |
| Keychain の読み書き | Task 6 | 5138:11 | 390 | 1 | 無し | 2 |  |
| 資格情報の保存先 | Task 7 | 5138:12・5138:16 | 520 | 2 | Keychain の読み書き（account_files.py が keychain.py の読む・書く・消すを使う） | 6 |  |
| 起動の前の確かめ | Task 8 | 5138:9・5138:10 | 330 | 3 | 資格情報の保存先（account_dir.py が account_files.py の関数で資格情報を読み、test_account_dir.py を同じく触る） | 7 |  |
| 登録 | Task 9 | 5138:7・5138:11・5138:12 | 420 | 3 | 資格情報の保存先（account_login.py が child_config_dir と account_files.py の関数を使う） | 8 |  |
| 途中の状態を捨てる処理と削除 | Task 10・11 | 5138:11 | 400 | 4 | 登録（account_login.py の keychain_failure を使い、test_account_registry.py を同じく触る） | 10 |  |
| 使用率の取得 | Task 12 | 5138:8・5138:10 | 350 | 3 | 資格情報の保存先（accounts.py が account_files.py の関数で読み書きする） | 9 |  |
| 確定仕様と手順書 | Task 13 | 無し | 120 | 5 | シェルの数（レーンの止まりの判定の記述を実装に合わせる）、作業ディレクトリの表示と掃除（起動の失敗と掃除の記述を実装に合わせる）、起動の前の確かめ（起動の前の確かめの記述を実装に合わせる）、途中の状態を捨てる処理と削除（登録と削除の記述を実装に合わせる）、使用率の取得（アカウントの切り替えの記述を実装に合わせる） | 11 |  |

単位の外: #5138:15（リリース後、リリース後テスト）

## 並列と直列

<!-- ndf plan units render が単位のファイルから作る。手で書かない -->

| 実行順 | この実行順の単位 | 並列に流れる単位（依存が無く、触るファイルが重ならない） | 直列に残す依存と理由 |
| --- | --- | --- | --- |
| 1 | プロセスの情報の読み取り、Keychain の読み書き | プロセスの情報の読み取り: Keychain の読み書き、資格情報の保存先、起動の前の確かめ、登録、途中の状態を捨てる処理と削除、使用率の取得<br>Keychain の読み書き: プロセスの情報の読み取り、ラッパーの子の判定、シェルの数、作業ディレクトリの表示と掃除 | 無し |
| 2 | ラッパーの子の判定、シェルの数、作業ディレクトリの表示と掃除、資格情報の保存先 | ラッパーの子の判定: シェルの数、作業ディレクトリの表示と掃除、Keychain の読み書き、資格情報の保存先、起動の前の確かめ、登録、途中の状態を捨てる処理と削除、使用率の取得、確定仕様と手順書<br>シェルの数: ラッパーの子の判定、作業ディレクトリの表示と掃除、Keychain の読み書き、資格情報の保存先、起動の前の確かめ、登録、途中の状態を捨てる処理と削除、使用率の取得<br>作業ディレクトリの表示と掃除: ラッパーの子の判定、シェルの数、Keychain の読み書き、資格情報の保存先、起動の前の確かめ、登録、途中の状態を捨てる処理と削除、使用率の取得<br>資格情報の保存先: プロセスの情報の読み取り、ラッパーの子の判定、シェルの数、作業ディレクトリの表示と掃除 | プロセスの情報の読み取り → ラッパーの子の判定: notice.py が procinfo.py の parent_and_claude を使う<br>プロセスの情報の読み取り → シェルの数: procinfo.py の children_map と args を使う<br>プロセスの情報の読み取り → 作業ディレクトリの表示と掃除: procinfo.py の cwd_label と sweep_cmdlines を使う<br>Keychain の読み書き → 資格情報の保存先: account_files.py が keychain.py の読む・書く・消すを使う |
| 3 | 起動の前の確かめ、登録、使用率の取得 | 起動の前の確かめ: プロセスの情報の読み取り、ラッパーの子の判定、シェルの数、作業ディレクトリの表示と掃除、登録、途中の状態を捨てる処理と削除、使用率の取得<br>登録: プロセスの情報の読み取り、ラッパーの子の判定、シェルの数、作業ディレクトリの表示と掃除、起動の前の確かめ、使用率の取得<br>使用率の取得: プロセスの情報の読み取り、ラッパーの子の判定、シェルの数、作業ディレクトリの表示と掃除、起動の前の確かめ、登録、途中の状態を捨てる処理と削除 | 資格情報の保存先 → 起動の前の確かめ: account_dir.py が account_files.py の関数で資格情報を読み、test_account_dir.py を同じく触る<br>資格情報の保存先 → 登録: account_login.py が child_config_dir と account_files.py の関数を使う<br>資格情報の保存先 → 使用率の取得: accounts.py が account_files.py の関数で読み書きする |
| 4 | 途中の状態を捨てる処理と削除 | 途中の状態を捨てる処理と削除: プロセスの情報の読み取り、ラッパーの子の判定、シェルの数、作業ディレクトリの表示と掃除、起動の前の確かめ、使用率の取得 | 登録 → 途中の状態を捨てる処理と削除: account_login.py の keychain_failure を使い、test_account_registry.py を同じく触る |
| 5 | 確定仕様と手順書 | 確定仕様と手順書: ラッパーの子の判定 | シェルの数 → 確定仕様と手順書: レーンの止まりの判定の記述を実装に合わせる<br>作業ディレクトリの表示と掃除 → 確定仕様と手順書: 起動の失敗と掃除の記述を実装に合わせる<br>起動の前の確かめ → 確定仕様と手順書: 起動の前の確かめの記述を実装に合わせる<br>途中の状態を捨てる処理と削除 → 確定仕様と手順書: 登録と削除の記述を実装に合わせる<br>使用率の取得 → 確定仕様と手順書: アカウントの切り替えの記述を実装に合わせる |

## リファクタリングの時機

| 時機 | 対象 | 理由 |
| --- | --- | --- |
| 実装の前（プレリファクタリング） | しない | 触る既存のファイルは 115〜999 行（最大は `account_dir.py` の 999 行）で、千行を大きく超えるものは無い。13 タスクのうち同じファイルを触るのは `account_login.py`（4 タスク）・`account_registry.py`（2 タスク）・`account_dir.py`（2 タスク）・`accounts.py`（2 タスク）・`test_account_registry.py`（3 タスク）・`test_account_dir.py`（2 タスク）・`test_relay_usage_fetch.py`（2 タスク）である。`accounts.py` の `_refresh_check`・`_refresh_apply`・`_reread`・`_keep` は Task 7（引数を渡す形への移行）と Task 12（macOS の振る舞い）の両方が触るが、Task 12 は Task 7 の後に直列で進む。ほかは触る関数が分かれる。触るファイルを覆うテストは 6〜56 件（`test_notice.py` 6 件・`test_relay_cli.py` 56 件） |
| 実装の中 | 各タスクで行う | `tdd-cycle` のリファクタリングのステップ |
| スプリントの終わり（cross-refactoring） | `procinfo` を呼ぶ 5 つのファイル（`notice.py`・`observe.py`・`hub.py`・`cli.py`・`account_choice.py`）に残る、読めないプロセスの扱いの重複。`keychain.Result` を原因の種類と文へ割り当てる処理（`account_login.keychain_failure`・`purge_item`・`account_files` の呼び手） | 複数の単位が同じ部品の返りを別々に扱うため、単位をまたいで同じ形の分岐が残りやすい |

## リスクと対処

| リスク | 対処 |
| --- | --- |
| `/proc` のファイルで組む既存のテストを書き直す間に、Linux の振る舞いを縛るテストが消える | Task 1 の最初に受け入れ条件 3・6 の前提の確認のテストが通ることを確かめ、Task 3 でも書き直した後に通ることを確かめる |
| CI が Linux だけで動き、macOS の `security` と psutil の実際の返りを確かめられない | 差し替えたテストで縛り、設計書の「未確認のまま残ること」の項目と受け入れ条件 15 をリリース後テストで利用者の Mac で確かめる |

## 完了の定義
- [ ] 受け入れ条件 1〜14・16 をすべて満たし、条件ごとに検証手段と結果が対応している
- [ ] 受け入れ条件 15 は、リリース後テストで利用者の Mac で確かめる計画が要求仕様書の「リリース後の確認の計画」にある
- [ ] `standard` の検証の段階（詳細は `quality-gates`）を通す
