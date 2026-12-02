# ラッパーの周りの機能: macOS でも Linux と同じに動く（#5138）

ラッパーの子の判定・レーンのシェルの数・アカウントの登録などは、Linux にだけある `/proc` と資格情報のファイル（`.credentials.json`）を前提にしており、macOS では働かなかった。この設計では、プロセスの情報を psutil で OS によらず読み、claude をプロセスの名前だけでなく実行ファイルのパスでも見分ける。macOS の資格情報は、claude 自身が使う Keychain の項目を、claude と同じ `security` コマンドの形で読み書きする。比べた案は「決定の記録」に、調べた一次情報は末尾の「外部の調査」にある。

## 今の姿

何が起きたか・目的・受け入れ条件は要求仕様書（[issue-5138-requirements.md](./issue-5138-requirements.md)。要求の正）にある。この文書は「どう解くか」と「なぜその解き方か」だけを書く。

変える箇所は、ラッパーの中でプロセスの情報を読む 4 か所と、アカウントの資格情報を読み書きする 3 か所である。

```mermaid
graph TD
    subgraph proc["プロセスの情報を読む箇所（これまで /proc を直に読むか、名前で見分けていた）"]
        N["ラッパーの子の判定<br/>notice.py の first_claude"]
        O["シェルの数<br/>observe.py の process_children・live_shells"]
        C["作業ディレクトリの表示<br/>cli.py の _cwd"]
        S["一時ファイルの掃除<br/>account_choice.py の _cmdlines"]
    end
    subgraph cred["資格情報を読み書きする箇所（これまで .credentials.json だけ）"]
        L["登録<br/>account_login.py・account_register.py"]
        D["起動の前の確かめ<br/>account_dir.py の _check_credentials"]
        U["使用率の取得とトークンの更新<br/>account_files.py の read_auth・replace_auth"]
    end
```

設計に要る、これまでの構造は次のとおりである。

- **ラッパーの子の判定**: 呼び手から親をたどり、プロセスの名前が `claude` の最初の祖先を見つける。その親がラッパーの pid と同じなら子とする。最初の `claude` で止めるのは、conductor（ラッパーの子の claude の会話。「文脈と制約」）が Bash から起動した `claude -p` を「中でない」と判定するためである。この `claude -p` は子の claude の孫に当たる（`notice.py` の docstring）。macOS のネイティブインストールでは、名前がバージョンの番号（例: `2.1.332`）になり、`claude` に当たらない
- **シェルの数**: `/proc/<pid>/stat` から親ごとの子の一覧を組む（レーンの一覧を読み直す 1 回に 1 度）。`stat` を読めないプロセス（終わった・他の利用者のもの）は一覧に載せず、一覧は作る。ラッパーの子のうち、起動引数の先頭の要素のファイル名（basename）が `claude` のものを conductor とし、その子の Bash のシェルを数える。子の起動引数を読む間にプロセスが終わったとき（`ENOENT`・`ESRCH`）は空の引数として扱い、権限が無くて読めないときは `None` を返す。`/proc` が無くても `None` を返す。`None` のとき、判定は動いている（`alive`）になる
- **作業ディレクトリの表示**: `os.readlink("/proc/self/cwd")` の値、読めなければ `PWD`、それも無ければ「（不明）」を出す
- **一時ファイルの掃除**: `/proc` のすべてのプロセスの起動引数を読む。読む間に終わったプロセスは空として扱い、それ以外の理由で 1 つでも読めなければ何も消さない
- **資格情報**: 認証ファイルを読むのは `account_files.read_auth`、書くのは `replace_auth` だけである。起動の前の確かめ（`account_dir._check_credentials`）は同じファイルを別に読む。登録では、登録の途中の設定ディレクトリ（`<保存先>/.pending-<名前>/config`）でログインさせる。確定するとディレクトリごと `<保存先>/<名前>` へ移す。macOS では `account_login.check_name` が登録の前に断る

## 文脈と制約

- この文書の conductor は、ラッパーが起動した子の claude の会話のことである。利用者の作業の全体を進め、Bash の Tool でシェルや `claude -p`（別の会話）を起動する。ラッパーの子の判定とシェルの数は、どちらもこの会話のプロセスを見つける処理である
- Linux（コンテナを含む）の振る舞いを変えない。コマンド・引数・結果 JSON のキーと停止理由の種類も変えない（要求仕様の「今の利用者への影響と互換」）。例外は、子へ渡さない環境変数に `CLAUDE_SECURESTORAGE_CONFIG_DIR` を足すこと（決定 7）だけである
- CI は Linux だけで動く。macOS の振る舞いは、プロセスの情報と Keychain の読み書きを差し替えた単体テストで確かめ、実機ではリリース後に確かめる
- psutil 7.2.2 はすでに NDF の依存にある（`plugins/ndf/pyproject.toml`）。新しい依存を足すには設計承認ゲートでの確認が要る（要求仕様の「境界」）
- macOS の claude は資格情報を Keychain に置き、`CLAUDE_CONFIG_DIR` があると項目の名前の末尾へそのパスのハッシュを足す（要求仕様の前提 1。外部の調査の STD1・PRD1）。項目の名前は claude が決め、NDF は合わせる側である。ただし環境変数 `CLAUDE_SECURESTORAGE_CONFIG_DIR` があると、claude はその値で項目の名前と予備のファイルの場所を決める（PRD1）。これまで、この変数は子へそのまま渡っていた
- 資格情報の値を結果 JSON・ログ・アカウントの保存先の外のファイルに出さない（要求仕様の「非機能の条件」）。脅威の範囲は、うっかりの利用者と、同じマシンの別の利用者だけである（[ndf-relay-account-config-dir.md](../docs/specifications/ndf-relay-account-config-dir.md) の「セキュリティ」）
- ラッパーの外で `/proc` を読む箇所（停止の判定の hook など）は変えない（要求仕様の「対象範囲」）

## 解き方の全体像

```mermaid
graph TD
    subgraph callers["呼び手（今の関数の形を保つ）"]
        N["ラッパーの子の判定"]
        O["シェルの数"]
        C["作業ディレクトリの表示"]
        S["一時ファイルの掃除"]
        A["登録・起動の前の確かめ・使用率の取得"]
    end
    P["プロセスの情報の読み取り（procinfo.py、新設）<br/>psutil で読む。Linux も macOS も同じ経路"]
    F["資格情報の保存先（account_files.py）<br/>Linux はファイル、macOS は Keychain"]
    K["Keychain の読み書き（adapters/keychain.py、新設）<br/>security コマンドを claude と同じ形で打つ"]
    N --> P
    O --> P
    C --> P
    S --> P
    A --> F
    F --> K
```

この設計では、実装を終えた後に次の形にする。

- ラッパーの中でプロセスの情報を読む処理を、新設する `procinfo.py` の 1 か所に集め、psutil で読む。Linux も macOS も同じ経路を通り、`/proc` を直に読む箇所はラッパーの中に残らない
- claude かどうかは、プロセスの名前が `claude` か、実行ファイルのパスがネイティブインストールの形（`…/claude/versions/<バージョン>`）かで見分ける。ラッパーの子の判定とシェルの数の両方が同じ関数を使う
- 資格情報の読み書きは `account_files.py` に集め、OS で保存先を選ぶ。macOS では、子へ渡す `CLAUDE_CONFIG_DIR` の文字列から claude と同じ規則で Keychain の項目の名前を求め、その項目を読み書きする。呼び手（登録・起動の前の確かめ・使用率の取得）は保存先の違いを知らない
- 登録では、登録の途中の設定ディレクトリでログインした項目を、確定のときに本登録の設定ディレクトリの項目へ移す。登録を完了できないときは、理由と次にすることを出して止まり、途中の項目を残さない

## ドメインモデル

### コンテキスト

| コンテキスト | 何の語が 1 つの意味に決まるか |
| --- | --- |
| 中継（`ndf-relay`） | ラッパー・セッション・登録済みアカウント・アカウントの設定ディレクトリ・アカウントの資格情報 |

変更は中継のコンテキストの中で閉じる。claude（Claude Code）は外部の系で、NDF は claude の Keychain の項目の名前と中身の形にそのまま合わせる（順応者）。

### 集約

| 集約 | オーナー（書き換えてよいもの） | 根 | エンティティ | 値オブジェクト |
| --- | --- | --- | --- | --- |
| 登録済みアカウント | 登録のコマンド（`account_login.py`・`account_register.py`）。資格情報のトークンの更新だけは使用率の取得（`accounts.py`）も書く（今と同じ） | 登録の記録（`account.json`） | アカウントの資格情報 | 設定ディレクトリの文字列・Keychain の項目の名前 |

アカウントの資格情報の読み書きは、資格情報の保存先（`account_files.py`）の関数だけを通す。オーナーは今と同じで、保存先が OS で変わるだけである。

### 不変条件

番号は [ndf-relay-account-config-dir.md](../docs/specifications/ndf-relay-account-config-dir.md) の通し番号に続ける（I1・I5 はその文書の条件を macOS へ広げる）。

| # | 集約 | 条件 | 破れたときの扱い |
| --- | --- | --- | --- |
| I1 | 登録済みアカウント | 共有の設定ディレクトリの資格情報（Linux の `.credentials.json`、macOS の Keychain の項目）を読み書きも削除もしない。共有の設定ディレクトリは `account_registry.shared_config_dir` が決めるもので、`NDF_SHARED_CONFIG_DIR`（空なら `~/.claude`）、無ければ `CLAUDE_CONFIG_DIR`（空か無ければ `~/.claude`）の順に選ぶ | 読む・書く・消す関数は、項目に触れる前に次の 2 つを確かめ、外れれば触れずに `not_account_local` を返す。(1) 対象の設定ディレクトリが、登録済みの `<保存先>/<名前>` か登録の途中の `<保存先>/.pending-<名前>/config` である。確かめ方は既存の `account_dir.check_local`・`account_registry._refuse_shared_dir` と同じで、symlink でなく、実パスの親が保存先の実パスであることを見る。(2) 対象の実パスが共有の設定ディレクトリの実パスと違い、対象から求めた項目の名前が共有の設定ディレクトリの項目の名前（`~/.claude` なら末尾のハッシュの無い `Claude Code-credentials`）と違う |
| I5 | 登録済みアカウント | トークンの値を、画面・記録・結果 JSON と、`security` コマンドの起動引数に出さない | 値は標準入力でだけ渡す。理由は決まった文で出す |
| I17 | 登録済みアカウント | macOS で資格情報を置く Keychain の項目の名前は、そのアカウントで起動する子へ渡す `CLAUDE_CONFIG_DIR` の文字列と同じ文字列から求める | 文字列を 1 つの関数（`account_registry.child_config_dir`。決定 7）から得る。登録の確定のときに項目が見つからなければ、登録しない（受け入れ条件 11） |
| I18 | 登録済みアカウント | 登録を完了しなかったとき・登録の途中の状態を捨てたとき、登録の途中の設定ディレクトリの Keychain の項目を残さない | 捨てる処理（`discard_pending`）は、先に項目を消し、消せた（または項目が無かった）ときだけ途中のディレクトリを消す。消せなければディレクトリを残し、それが次の掃除で消し直す証跡になる。同じ名前の新しい登録は、この残りを消せるまで始めない（決定 6） |
| I19 | 登録済みアカウント | あるアカウントの登録・登録し直し・削除は、別のアカウントの資格情報を書き換えも削除もしない | 書く・移す・消す前に、対象から求めた項目の名前が、同じ保存先のほかの登録済みと登録の途中の設定ディレクトリから求めた名前のどれとも重ならないことを確かめる。重なれば触れずに `refused` で止め、名前を変えて登録するよう案内する |
| I20 | 登録済みアカウント | macOS で登録の確定を途中で止めても、同じ名前の `ndf relay account add` を打ち直せば、1 回で終えたときと同じ状態になる | 確定を始める前に、登録の途中のディレクトリへ確定の記録（`commit.json`）を書く。この記録があれば、打ち直しは新しいログインを始めずに確定を続ける（決定 6） |

### ドメインイベント

要求仕様の「ドメインイベント」の番号を引き継ぐ。振る舞いを変えるイベントだけを挙げる。

| # | イベント | 発生元 | 受け手 |
| --- | --- | --- | --- |
| E2 | 会話の中で、ラッパーの子かを判定した | `ndf relay notice`（`notice.py`） | 呼び手の claude（アナウンスの文） |
| E4 | レーンのバックグラウンドのシェルを数えた | レーンの一覧の読み直し（`hub.py`・`observe.py`） | レーンが止まっているかの判定（E5） |
| E7 | 資格情報を受け取り、アカウントを登録した | `ndf relay account add` の 2 回目（`account_login.py`） | 起動の前の用意・使用率の取得（E8） |
| E8 | 登録済みアカウントの使用率を読んだ | ラッパーの見回り（`accounts.py`） | アカウントの切り替えの判断（E9） |

要求仕様の E10（設定の一時ファイルの残りを消した）は受け手を持たない後始末なので、イベントとしては扱わず、構成要素の「一時ファイルの掃除」とテスト設計の受け入れ条件 14 で扱う。

## 構成要素

この設計では、次の要素を作るか変える。

| 要素 | 責務 |
| --- | --- |
| プロセスの情報の読み取り（`domains/relay/procinfo.py`、新設） | psutil で、親の pid・claude かどうか・親ごとの子の一覧・起動引数・作業ディレクトリ・掃除に使う起動引数の一覧を読む。読めないプロセスを持ち主で分ける判定は、このファイルだけが持つ（下の「読めないプロセスの扱い」） |
| ラッパーの子の判定（`notice.py`） | 親のたどりと claude の見分けを `procinfo.py` に任せる。最初の claude の親とラッパーの pid を比べる規則は変えない |
| シェルの数（`observe.py`・`hub.py`） | 子の一覧と起動引数を `procinfo.py` から得る。conductor の見分けは決定 1 の規則による。子の一覧を 1 回の読み直しに 1 度だけ組む形（`hub.py` の `functools.cache`）は変えない |
| 作業ディレクトリの表示（`cli.py`） | 消えたディレクトリの表示の文字列を `procinfo.py` から得る。`PWD`・「（不明）」へ落ちる順は変えない |
| 一時ファイルの掃除（`account_choice.py`） | 起動引数の一覧を `procinfo.py` の `sweep_cmdlines` から得る。返りが `None` なら今と同じく何も消さない。持ち主による判定はしない |
| 資格情報の保存先（`account_files.py`） | OS で保存先を選び、読む・置き換える・移す・消すを 1 か所で行う。Linux は今の認証ファイルの処理のまま。macOS は Keychain の項目だけを読み書きし、設定ディレクトリの認証ファイルは読まない（決定 4） |
| Keychain の読み書き（`adapters/keychain.py`、新設） | 項目の名前を claude と同じ規則で組み、`security` コマンドで読む・書く・消す。既定の Keychain のファイルのパスを、ラッパーのプロセスごとに 1 度だけ `security default-keychain -d user` で引く。値は標準入力の 16 進でだけ渡す。終了コードと打ち切りを決定 8 の表の結果へ分ける |
| 起動の前の確かめ（`account_dir.py`） | 資格情報を保存先の関数で読む。macOS の判定の材料のスタンプ（`stamps`）は下の「macOS の起動の前の確かめのスタンプ」による |
| 登録（`account_login.py`・`account_register.py`） | macOS で登録を断るのをやめる。ログインの確かめは保存先の関数で項目の有無を見る。確定は「処理の流れ」の順で行い、捨てるときは I18 の順で項目とディレクトリを消す |
| 削除（`account_registry.py`・`cli_account.py`） | 今の登録を外すとき（`remove_account` の 2 つ目の分岐）だけ、その設定ディレクトリの項目を消す。前の削除の残りだけを消す分岐（1 つ目の分岐）では項目に触れない（決定 6） |
| 子へ渡さない環境変数（`contracts/domains/env.json`） | `CLAUDE_SECURESTORAGE_CONFIG_DIR` の行を足し、`child` を `account-drop` にする（決定 7） |
| 待ちの上限（`contracts/limits/relay.keychain.json`・`relay.keychain-prompt.json`、新設） | ラッパーが `security` を打つときの待ちの上限。秒数と使い分けは決定 8 |

#### 読めないプロセスの扱い

この設計では、`procinfo.py` が、読めなかったプロセスを次の 4 つに分ける。持ち主の UID は psutil の `uids()` で引き、引けなければ「UID 不明」とする。

| 読めなかったプロセス | シェルの数（`children`・`args`） | 掃除（`sweep_cmdlines`） |
| --- | --- | --- |
| 読む間に終わった（`NoSuchProcess`・`ENOENT`・`ESRCH`） | 子の一覧に載せない。起動引数は空とする | 空とする（今と同じ） |
| 持ち主が別の UID | 子の一覧に載せない（今の `stat` を読めないプロセスと同じ）。conductor の子の起動引数なら、関数の返りを `None` にする | macOS では外して続ける。Linux では一覧の全体を `None` にする（今と同じ） |
| 持ち主が自分の UID | 起動引数なら、関数の返りを `None` にする | 一覧の全体を `None` にする |
| UID 不明 | 起動引数なら、関数の返りを `None` にする | 一覧の全体を `None` にする |

一覧の全体を作れないとき（psutil がプロセスの列挙に失敗したとき）は、どの関数も `None` を返す。呼び手は返りの `None` だけを見て、持ち主を見ない。

#### macOS の起動の前の確かめのスタンプ

起動の前の確かめのキャッシュは、`stamps` のどのパスの `stat` も前と同じなら、確かめをやり直さずに前の結果を使う（`launch_inputs.unchanged`）。この設計では、`unchanged` を変えず、macOS では Keychain の項目の代わりに、既定の Keychain のファイル（例: `~/Library/Keychains/login.keychain-db`）のパスを `stamps` に入れる。claude も NDF も Keychain を選ばずに書くので、項目は既定の Keychain に入る。

- 比べる側は今のまま、そのパスの `stat` を引き直すだけで、`security` を打たない
- このファイルの更新時刻は項目ごとでなく Keychain の全体で変わるので、別の項目の書き込みでも確かめをやり直す。やり直しは 1 回の読み取りで済み、古い判定は残らない
- 既定の Keychain のパスを引けないときは、そのアカウントの確かめを毎回やり直す（毎回 1 回読む）。そのために、`stamps` にはアカウントの設定ディレクトリのパスを鍵にし、`stat_stamp` の返りと決して一致しない値（例: `("keychain-unknown",)`）を入れる。`unchanged` は変えずに、比べるたびに「変わった」と判定する

## 処理の流れ

この設計で macOS のアカウントを登録する流れ（`ndf relay account add <名前>` の 2 回目）を示す。1 回目（認可の URL を出す）の流れはこれまでと同じで、この設計で変わるのは 2 点だけである。前の途中の状態を捨てる順（I18）と、確定の記録があるときに確定を続けること（I20）である。

この図に現れない構成要素は次の 9 つである。呼び手と部品の関係は「解き方の全体像」の図が示す。削除の順序は決定 6、それ以外の処理の順序はこれまでと変えない。

- プロセスの情報の読み取り・ラッパーの子の判定・シェルの数・作業ディレクトリの表示
- 一時ファイルの掃除・起動の前の確かめ・削除・子へ渡さない環境変数・待ちの上限

```mermaid
sequenceDiagram
    participant R as 登録（account_login・account_register）
    participant F as 資格情報の保存先（account_files）
    participant K as Keychain（security）
    R->>R: 認可コードを渡し、claude auth login の終わりを待つ
    R->>F: 途中の設定ディレクトリの資格情報があるか
    F->>K: 途中の項目を読む（1 回目の起動）
    alt 読めない・拒まれた・項目が無い・打ち切った
        F-->>R: 決定 8 の表の結果
        R->>F: 途中の項目を消し、消せたら途中のディレクトリを消す（I18）
        R-->>R: 理由と次にすることを summary に書いて止まる（登録しない）
    else 読めた
        R->>R: claude auth status で本人を確かめ、重複と項目の名前の重なり（I19）を確かめる
        R->>R: 途中のディレクトリへ確定の記録 commit.json を書く（I20）
        R->>R: 登録し直しなら、今の登録へ needs_relogin を立てる（今と同じ）
        R->>F: 読んだ資格情報を本登録の項目へ書く
        F->>K: 本登録の項目へ書く（2 回目の起動）
        R->>R: 設定ディレクトリを本登録の場所へ置き、account.json を書く（needs_relogin が外れる）
        R->>F: 途中の項目を消す
        F->>K: 途中の項目を消す（3 回目の起動）
        R->>R: 途中のディレクトリ（commit.json を含む）を消す
    end
```

図の途中の各時点で止まったときの状態と、同じ名前の `ndf relay account add` を打ち直したときの扱いは次のとおりである。打ち直しは、`commit.json` があれば新しいログインを始めずに確定を続ける（I20）。

| 止まった時点 | 残る状態 | 打ち直したとき |
| --- | --- | --- |
| `commit.json` を書く前 | 途中のディレクトリと途中の項目 | 今と同じく、途中の状態を捨てて新しい登録を始める |
| `needs_relogin` を立てた後、本登録の項目へ書く前 | 一覧の今の登録に `needs_relogin` が立ち、起動と使用率の取得はその登録を飛ばす。本登録の項目は前の資格情報のまま | 途中の項目を読み直し、本登録の項目へ書く手順から続ける |
| 本登録の項目へ書いた後、`account.json` を書く前 | 本登録の項目は新しい資格情報で、今の登録には `needs_relogin` が立っている（前の本人のまま使われない） | 本登録の項目へ書く手順からやり直す（同じ値の上書き）。続けて `account.json` を書く |
| `account.json` を書いた後 | 登録は終わっている。途中の項目か途中のディレクトリが残る | 途中の項目を消し、途中のディレクトリを消して、登録済みとして返す |

途中の項目は、本登録の `account.json` を書き終えるまで消さない。そのため、どの時点で止まっても、続きに要る資格情報は途中の項目に残る。期限を過ぎた途中の状態の掃除（`sweep_pending`）は、`commit.json` のあるディレクトリを捨てず、確定を続ける打ち直しに任せる。macOS でだけこの記録を使い、Linux の登録の手順は変えない。

使用率の取得でトークンを更新する手順は、これまでと同じ順序を保つ。これまでは、登録の排他と更新の排他（`.oauth_refresh.lock`。claude 自身も使う排他）の中で、使っている子がいないことを確かめ（`account_dir.in_use`）、認証ファイルを読み直し、読んだ後に中身が変わっていないことを `stat` で確かめてから書いていた。この設計では、Linux は従来の `stat` の比較を使う。macOS では、書く直前に項目を読み直し、既存の `account_files.pair_hash`（アクセストークンとリフレッシュトークンの組の SHA-256。今は保留の更新の比較に使っている）が、読んだときの値と同じときだけ書く。`read_auth` の返りの 2 つ目（決定 5）は、macOS ではこの `pair_hash` の値である。

この設計では、更新と書き込みを次のように扱う。

- 使っている子がいるアカウントは、今と同じく更新しない。トークンの更新はその子の claude に任せ、NDF と claude が同じ項目を書き合わないようにする
- 書く直前の読み直しで組が変わっていれば、書かずに読み直した側を残す（今の `changed`・`fresh` の扱い）
- 更新の API が成功した後に Keychain への書き込みだけが失敗したときは、今と同じく保留の更新（`.ndf-oauth-pending.json`）へ新しいトークンを書き、次の確かめで当てる。新しいトークンを捨てない
- 読み直しと書き込みの間は `security` の 2 回の起動に分かれ、この間の claude 自身の書き込みは止められない。この間に書くのは、ラッパーの外で同じ設定ディレクトリの claude を動かした場合だけで、脅威の範囲の外とする（Linux の `stat` の比較と置き換えの間と同じ）

## 非機能の実現方式

この設計では、要求仕様の非機能の条件を次の方式で満たす。

| 大項目 | 実現方式 |
| --- | --- |
| 性能・拡張性 | 親ごとの子の一覧は、`procinfo.py` が psutil の一覧（`process_iter` で pid と親の pid だけを引く）から組み、今と同じく 1 回の読み直しに 1 度だけ組んで全レーンで共有する。起動引数は、ラッパーの子（conductor の候補）と conductor の子（シェルの候補）にだけ引く。`security` を打つ回数と待ちの上限は、下の「macOS で `security` を打つ回数」の表のとおりで、Linux では 1 回も打たない |
| セキュリティ | トークンの値は `security -i` の標準入力へ 16 進（`-X`）で渡し、起動引数に出さない。読むときは `security find-generic-password -w` の標準出力からだけ受ける。理由の文は決まった文と項目の名前だけで、値を入れない。Keychain の項目は `security` コマンドが作る。そのため、claude が同じ `security` コマンドで読むときに利用者へ許可を求めない見込みである（実機では未確認。「未確認のまま残ること」） |
| システム環境 | macOS（Darwin 25.6.0）とネイティブインストールの claude で動く。Linux は psutil が `/proc` を読むので、今と同じ情報を得る |

### macOS で `security` を打つ回数

この設計では、macOS で `security` を次の回数だけ打つ。従来の macOS では登録を断っていたため、どの経路も 0 回だった。「上限」の列は 1 回の起動の待ちの上限で、秒数は決定 8 にある。

| 経路 | 回数 | 上限 | 再確認が要る理由・同じ処理の中で使い回す結果 |
| --- | --- | --- | --- |
| 登録の 2 回目（成功） | 3 回（途中の項目を読む・本登録の項目へ書く・途中の項目を消す） | `relay.keychain-prompt` | 読み取りの結果は、本登録の項目へ書く値に使い回す。書く・消すは別の項目への操作で、消すのは書いた後と決まっているため（処理の流れの表）、1 回の起動にまとめない |
| 登録の 2 回目（失敗） | 2 回（読む・途中の項目を消す） | `relay.keychain-prompt` | — |
| 登録の 1 回目 | 前の途中の状態が残っていれば 1 回（途中の項目を消す）、無ければ 0 回 | `relay.keychain-prompt` | — |
| 削除（今の登録を外す） | 1 回（本登録の項目を消す） | `relay.keychain-prompt` | — |
| 起動の前の確かめ | Keychain のファイルが前の確かめから変わっていれば 1 回、変わっていなければ 0 回。加えて、ラッパーのプロセスごとに 1 回（既定の Keychain のパス） | `relay.keychain` | スタンプの比較は `stat` だけで済み、`security` を打たない |
| 使用率の取得（更新なし） | アカウントごとに取得 1 回につき 1 回。取得の間隔は 1 アカウントにつき 300 秒以上（`relay.usage-fetch`） | `relay.keychain` | 読んだトークンを、同じ取得の API の呼び出しに使い回す |
| 使用率の取得（トークンの更新あり） | 上に加えて 3 回（更新の排他の中で読み直す・書く直前に読み直す・書く）。書き込みが偽なら、もう 1 回読み直す | `relay.keychain` | 2 回の読み直しは、それぞれ排他を取り直した後に他の書き込みを見つけるためで、前の読み取りを使い回せない。Linux も同じ箇所でファイルを読み直している |

定期の見回りで増えるのは、起動の前の確かめと使用率の取得の分である。採らなかった案は、ラッパーのプロセスの中に読み取りの結果を持ち回ることである。この案では起動を減らせるが、claude 自身の更新を見落として古いトークンで更新を始め、リフレッシュトークンを無効にしうる。そのため、排他ごとの読み直しは残す。

## 決定の記録

### 決定 1: macOS のネイティブインストールの claude を見分けるため、名前に加えて実行ファイルのパスで claude を見分ける

- **質問**: macOS で名前がバージョンの番号になる claude を、どう見分けるか
- **選んだ案**: プロセスの名前が `claude` か、実行ファイルのパス（psutil の `exe()`）の親のディレクトリが `versions` でその親が `claude` なら claude とみなす。`exe()` を読めないプロセス（他の利用者のもの）は claude でないとみなして親のたどりを続ける。最初の claude の親をラッパーの pid と比べる規則は変えない
- **シェルの数の conductor の見分け**: ラッパーの子のうち、次のどちらか 1 つに当たる最初のものを conductor とする（OR）。(a) 上の claude の判定（名前か実行ファイルのパス）に当たる。(b) 今の規則のとおり、起動引数の先頭の要素の basename が `claude` である。(a) だけで conductor になれるので、起動引数の先頭が `claude` でないネイティブインストールでも見つかる。(b) を残すのは、今の規則で conductor と判定されるプロセスを、Linux でも macOS でも引き続き conductor と判定するためである
  - 起動引数を読めないラッパーの子は、(a) で判定する。(a) に当たれば conductor とし、当たらなければ次の子を見る。起動引数を読めないことだけで返りを `None` にはしない。ラッパーの子は利用者自身のプロセスなので、Linux ではこの場合は起きず、Linux の振る舞いは変わらない。conductor の子（シェルの候補）の起動引数を読めないときは、「読めないプロセスの扱い」の表のとおり返りを `None` にする
  - テストの入力は、ラッパーの子の起動引数を空（読めない形）にし、名前と実行ファイルだけで conductor が決まるものにする（テスト設計の受け入れ条件 4）
- 採らなかった案: 名前に頼らず「呼び手の祖先に、ラッパーの pid を親に持つプロセスがいるか」で判定する。conductor が Bash から起動した `claude -p` は子の claude の孫だが、中と判定される。手順書 relay.md の「fork したセッションで進めたとき」の約束に反する
- 採らなかった案: 起動引数の先頭が `claude` かだけで見分ける（macOS の実機で確かめた値は `name()` と `exe()` だけで、起動引数の値は #4805 の記録に無い）
- **代償**: ネイティブインストールのディレクトリの形（`claude/versions/<バージョン>`）が変わると、macOS で再び外と判定される
- 作り方: ライブラリやサービスを使う
- 比べた候補: LIB1 / PRD2
- 根拠: Value 7「不具合が根本原因から直される」・Value 4「どのプロジェクトでもそのまま使える」（MVV バージョン 11）。STD3

### 決定 2: Linux と macOS で同じ経路を通すため、ラッパーの中のプロセスの情報は `/proc` を直に読まず psutil で読む

- **質問**: macOS で親子・起動引数・作業ディレクトリを得る手段を、Linux と分けるか
- **選んだ案**: 新設する `procinfo.py` が psutil で読み、Linux も macOS も同じ関数を通す。psutil は Linux では `/proc` を読み、macOS では OS の API（`sysctl`・`proc_pidinfo`）を使う
- 採らなかった案: Linux は今の `/proc` の読み方を残し、macOS だけ psutil にする（経路が 2 つになり、Linux の CI が macOS の経路を通らない）
- 採らなかった案: macOS では `ps`・`lsof` を打って出力を解析する（プロセスの数だけ外部コマンドの起動と解析が増え、出力の形の変化に追随が要る。psutil はすでに依存にある）
- **代償**: Linux でも psutil を通すため、`/proc` の読み方の細部（`hidepid` のときに他の利用者のプロセスが見えないなど）は psutil の振る舞いに従う。今のテストのうち `/proc` のファイルを置いて組むものは、psutil の返りを差し替える形へ書き直す
- 作り方: ライブラリやサービスを使う
- 比べた候補: LIB1 / LIB2
- 根拠: Value 11「重複と冗長が無い」・Value 12「調べて分析した、実績のある最新のやり方で作られる」（MVV バージョン 11）。STD2

### 決定 3: macOS で掃除が働くよう、他の利用者のプロセスで起動引数を読めないものは掃除の判定から外す

- **質問**: macOS では root などのプロセスの起動引数を読めない。「1 つでも読めなければ消さない」規則をそのまま使うか
- **選んだ案**: macOS でだけ、読めないプロセスのうち持ち主が別の UID のものを判定から外す。自分の UID のもの・UID 不明のもの（読む間の権限の変化など）があれば、今と同じく何も消さない。読む間に終わったプロセスは今と同じく空として扱う。判定は `procinfo.py` の `sweep_cmdlines` が持ち、OS の見分けもそこで行う（構成要素の「読めないプロセスの扱い」）
- Linux では今の規則のまま、別の UID のものでも読めなければ何も消さない。Linux で他の利用者の起動引数が読めないのは `hidepid` などの設定のときだけで、要求仕様の受け入れ条件 16 が Linux の振る舞いを変えないことを求めるためである
- 採らなかった案: 今の規則のまま（macOS では他の利用者のプロセスが常にあるため、掃除が一度も働かない。受け入れ条件 14 を満たさない）
- 採らなかった案: 読めないプロセスをすべて外す（自分のプロセスが一時ファイルを参照しているかを確かめないまま消すことがある）
- 採らなかった案: Linux にも同じ除外を当てる（Linux の利用者が、これまで削除を見送っていた条件で一時ファイルを消すようになる）
- **代償**: macOS では、他の利用者のプロセスが一時ファイルを参照していても消す。一時ファイルは 0600 で、他の利用者は開けないため、参照していても使えない。OS を見る箇所が、資格情報の保存先（決定 5）とこの関数の 2 か所になる
- 根拠: Value 4「どのプロジェクトでもそのまま使える」（MVV バージョン 11）

### 決定 4: claude と同じ資格情報を使うため、macOS では claude 自身の Keychain の項目を `security` コマンドで読み書きする

- **質問**: macOS で、登録済みアカウントの資格情報をどこに置き、どう読み書きするか
- **選んだ案**: claude が使う Keychain の項目をそのまま読み書きする。macOS では、設定ディレクトリの認証ファイル（claude が Keychain に書けなかったときの予備の保存先。PRD3）を、登録・確定・起動の前の確かめ・トークンの更新・削除のどれでも読み書きしない
  - 登録のとき、Keychain に項目が無ければ、予備のファイルがあっても登録しない（決定 8 の「項目なし」）。予備のファイルがあれば、案内の文に「claude が Keychain に書けなかった」と添える
  - 理由: 予備のファイルを認めると、登録の後に保存先が 2 つに分かれる。claude は Keychain を先に読むので、Keychain が使えるようになった後に、NDF が予備のファイルを更新しても claude はそれを使わない
  - サービス名: `Claude Code-credentials-<設定ディレクトリの文字列の NFC 正規化の SHA-256 の先頭 8 桁>`
  - アカウント名: 環境変数 `USER` の値。`USER` が無いとき、または英数字と `._-` 以外の文字を含むときは `claude-code-user`
  - 読む: `security find-generic-password -a <アカウント名> -s <サービス名> -w`
  - 書く: `security -i` の標準入力へ `add-generic-password -U -a "<アカウント名>" -s "<サービス名>" -X "<16 進>"` の 1 行を渡す。claude 2.1.334 が自分で書くときと同じ形である
- 採らなかった案: ログインの後に Keychain の項目を認証ファイルへ書き出し、項目を消して、以後はファイルだけを使う。claude はトークンを更新すると Keychain へ書くため、ファイルが古くなる。NDF が古いリフレッシュトークンで更新すると、Keychain の側のトークンも使えなくなる
- 採らなかった案: Python の keyring ライブラリで読み書きする（作った項目の利用許可が Python に付き、claude が `security` で読むと利用者に許可を求める。依存も 1 つ増える）
- 採らなかった案: トークンを環境変数 `CLAUDE_CODE_OAUTH_TOKEN` で子へ渡す（確定仕様が退けた形。コネクタと Remote Control が使えず、更新を NDF が持つことになる）
- **代償**: 項目の名前の規則と中身の形（`claudeAiOauth`）は claude が決めており、公開の仕様ではない。claude が規則を変えると、登録の確定のときに項目が見つからず止まる（I17 の扱い）
- 作り方: 標準に倣う・ライブラリやサービスを使う
- 比べた候補: STD1 / PRD1 / LIB3 / LIB4
- 根拠: Value 4「どのプロジェクトでもそのまま使える」・Value 12「調べて分析した、実績のある最新のやり方で作られる」（MVV バージョン 11）

### 決定 5: 呼び手が保存先の違いを知らずに済むよう、資格情報の読み書きを `account_files.py` の関数に集めて OS で保存先を選ぶ

- **質問**: macOS の Keychain の読み書きを、呼び手（登録・起動の前の確かめ・使用率の取得）ごとに分岐させるか、1 か所に集めるか
- **選んだ案**: `account_files.py` に、読む（今の `read_auth`）・置き換える（今の `replace_auth`）・移す・消すの関数を置き、OS を見るのはこのファイルの 1 つの関数だけにする。起動の前の確かめ（`account_dir._check_credentials`）と登録のログインの確かめも、このファイルの読む関数を使う。読む関数の返りの 2 つ目は、今は `os.stat_result` である。この設計では、これを書く前に比べるための値にする。呼び手は中身を見ない。Linux は今の `stat`、macOS は既存の `account_files.pair_hash` で求めたアクセストークンとリフレッシュトークンの組のハッシュを入れる。中身の全体のハッシュにしないのは、claude が書くほかの欄（期限・スコープなど）だけが変わったときに書き込みを止めないためで、保留の更新の比較と同じ範囲にそろえる。macOS で書く値は、書く直前に読み直した中身の `claudeAiOauth` だけを替えたものにし、ほかの欄は読み直した値を残す
- 採らなかった案: 呼び手ごとに `sys.platform` で分ける（今の `check_name` と同じ形が 4 か所に広がり、1 か所の直し漏れで macOS だけが壊れる）
- **代償**: Linux の読む関数の返りの型が「書く前に比べるための値」へ広がり、使用率の取得のテストの一部が型を合わせ直す
- 根拠: Value 9「責務の分かれた設計で作られる」・Value 11「重複と冗長が無い」（MVV バージョン 11）

### 決定 6: 登録し直しで今の資格情報を壊さないため、ログインは登録の途中の設定ディレクトリで行い、確定のときに Keychain の項目を移す

- **質問**: 項目の名前は設定ディレクトリの文字列で決まる。今の登録の流れ（途中の設定ディレクトリでログインし、確定でディレクトリを移す）を保つか
- **選んだ案**: 流れを保ち、確定のとき（`account_register.register_held`）に、途中の設定ディレクトリの項目を読んで本登録の設定ディレクトリの項目へ書く。登録し直しでは本登録の項目を上書きする（Linux で認証ファイルを置き換えるのと同じ時点で、その前に今の登録へ `needs_relogin` を立てる）。途中の項目は `account.json` を書き終えた後に消す。順序と、途中で止まったときの打ち直しは「処理の流れ」の表にある
- **確定の記録**: 確定を始める前に、途中のディレクトリへ `commit.json`（本人・新しい世代・始めた時刻）を書く。同じ名前の `ndf relay account add` は、1 回目・2 回目のどちらでも、この記録があれば新しいログインを始めずに確定を続け、終えたら登録済みとして返す（I20）。期限を過ぎた途中の状態の掃除（`sweep_pending`）は、この記録のあるディレクトリを捨てない
- **途中の状態を捨てるとき**: `discard_pending` は、途中の項目を消してから途中のディレクトリを消す。項目を消せない（Keychain がロックされているなど）ときは、ディレクトリを残して決定 8 の理由で止まる。ディレクトリが残るので、次の掃除か打ち直しが同じ項目を消し直せる。同じ名前の新しい登録の 1 回目は、前の途中の状態を捨て終えるまでログインを始めない。途中の項目の名前は名前ごとに同じなので、捨てる前に始めると、新しいログインの資格情報を後から消してしまうためである
- **削除のとき**: `ndf relay account remove` は、今の登録を外す分岐（`remove_account` の 2 つ目）でだけ、`release`（ログアウト）の後、登録のディレクトリを移す前に本登録の項目を消す。claude の `auth logout` が消せなかったときの残りを消すためである。前の削除の残りだけを消す分岐（1 つ目）は項目に触れない。本登録の項目の名前は名前ごとに同じなので、残りの後に同じ名前で登録し直したアカウントの資格情報を消さないためである。項目を消せなかったときは、登録は今と同じく外し、警告に項目の名前と、消すコマンド（`security delete-generic-password -a <アカウント名> -s <サービス名>`）を出す。残った項目は、同じ名前で登録し直したときに上書きされる
- 採らなかった案: 最初から本登録の設定ディレクトリでログインさせる（登録し直しで、ログインが通る前に今の登録の資格情報が上書きされ、失敗すると今の登録も使えなくなる）
- 採らなかった案: 子へ `CLAUDE_SECURESTORAGE_CONFIG_DIR` を渡し、項目の名前を設定ディレクトリと切り離す。この変数は claude 2.1.334 の実行ファイルにあるが、公開の文書に無い。採ると子の環境の変数が 1 つ増える。選んだ案でも、項目を移す処理は登録の 1 か所で済む
- 採らなかった案: 確定の途中で止まったら、次の掃除で途中の項目を消す（打ち直した利用者が、続きに要る資格情報を失い、ログインからやり直すことになる）
- **代償**: macOS の登録の途中の状態に、確定の記録が 1 つ増える。確定の途中で止まると、打ち直すまで途中の項目と本登録の項目が両方残る
- 根拠: Value 7「不具合が根本原因から直される」（MVV バージョン 11）。PRD1

### 決定 7: 項目の名前の食い違いを防ぐため、Keychain の項目の名前は子へ渡す `CLAUDE_CONFIG_DIR` と同じ文字列から求める

- **質問**: 項目の名前を組む設定ディレクトリの文字列に、実パス（`realpath`）を使うか、子へ渡す文字列を使うか
- **これまで**: 子へ渡す文字列を作る箇所が 3 つあり、作り方がそろっていなかった。起動の前の用意（`account_dir._where`）は `os.path.abspath(account_registry.account_dir(...))` で絶対パスにしていた。ログアウト（`account_login.logout`）は `account_registry.account_dir(...)` をそのまま渡していた。登録の途中は `account_login.pending_dir(...) / "config"` を渡していた。保存先が相対パスで指定されると、同じアカウントで文字列が変わる
- **選んだ案**: `account_registry` に `child_config_dir(store, name, pending=False) -> Path` を新設する。本登録は `<保存先の絶対パス>/<名前>`、`pending=True` なら `<保存先の絶対パス>/.pending-<名前>/config` を返す。絶対パスにするのは `os.path.abspath` だけで、symlink は解かない。次の呼び手は、すべてこの関数の返りを文字列にして使う。Keychain の項目の名前は、`adapters/keychain.py` の `service_name(この文字列)` で求める

| 呼び手 | これまで | この設計で使う値 |
| --- | --- | --- |
| 起動の前の用意（`account_dir._where` → `Prepared.config_dir`） | `os.path.abspath(account_dir(...))` | `child_config_dir(store, name)` |
| 登録の 1 回目・2 回目（`account_login._start`・`_register` が `auth_env` へ渡す値） | `pending_dir(...) / "config"` | `child_config_dir(store, name, pending=True)` |
| 登録の確定（`account_register.register_held`）が書く本登録の項目 | —（新設） | `child_config_dir(store, name)` |
| 使用率の取得とトークンの更新（`accounts.py` が `account_files` へ渡す値） | 認証ファイルを記述子で開くので文字列を使わない | `child_config_dir(store, name)` |
| 削除（`account_login.logout` と項目の削除） | `account_dir(...)` | `child_config_dir(store, name)` |

- **保存先を上書きする変数**: `CLAUDE_SECURESTORAGE_CONFIG_DIR` を `contracts/domains/env.json` に足し、`child` を `account-drop` にする。`auth_env`（登録とログアウト）と登録済みアカウントの子の環境（`session_env`）は、この宣言から外す変数を引くので、どちらからも外れる。これで claude も NDF も、`CLAUDE_CONFIG_DIR` だけから項目の名前を決める。外さないと、利用者がこの変数を設定しているとき、claude がアカウントの専用の項目の外（共有の項目など）へ資格情報を書き、I1 が破れる。Linux でも同じ宣言で外れる。Linux の claude はこの変数で認証ファイルの場所を変えるため、これまでこの変数を設定していた利用者では、登録済みアカウントの子が専用のディレクトリの外へ資格情報を書いていた（未確認: 実際に設定している利用者がいるか）。外すと、確定仕様の約束（資格情報をアカウントの設定ディレクトリに置く）どおりになる
- 採らなかった案: 実パスに解いた文字列を使う（macOS の `/var` → `/private/var` のような symlink があると、claude が求める名前と食い違う。claude は受け取った文字列をそのまま正規化して使う）
- 採らなかった案: `CLAUDE_SECURESTORAGE_CONFIG_DIR` を子へ渡し、NDF もその値で名前を求める（利用者の値が共有の項目を指していると、登録が共有の資格情報を上書きする）
- **代償**: 保存先（`NDF_ACCOUNTS_DIR`）を別の書き方（symlink 越しなど）へ変えると項目の名前が変わり、再登録が要る
- 根拠: Value 3「同じ手順は毎回同じ結果になる」（MVV バージョン 11）。PRD1

### 決定 8: 登録の失敗を黙らせないため、macOS で資格情報を読めないときは理由と次にすることを出して登録しない

- **質問**: Keychain の利用を利用者が拒んだ・Keychain がロックされている・項目が無いとき、登録を止めるか、ファイルへ書くなどの代わりで進めるか
- **選んだ案**: 登録しない。結果 JSON の `summary` に理由と次にすることを書く。原因の種類は今の `refused` と `precondition` を使い、`security` の結果ごとに次の表のとおり割り当てる。終了コードは、macOS の Keychain の誤りの番号の下位 8 ビットが `security` の終了コードになる見込みで決めた値で、実機では確かめていない（「未確認のまま残ること」）

| `security` の結果 | 見分け方 | 原因の種類 | `summary` の文 |
| --- | --- | --- | --- |
| Keychain がロックされている | 終了コード 36（`errSecInteractionNotAllowed`） | `precondition` | Keychain がロックされている。ロックを解除してから ndf relay account add <名前> をやり直す |
| 利用者が許可の画面で拒否した | 終了コード 128（`errSecUserCanceled`）か 51（`errSecAuthFailed`） | `refused` | Keychain の利用を許可されなかった。許可してから ndf relay account add <名前> をやり直す |
| 項目が無い | 終了コード 44（`errSecItemNotFound`） | `refused` | claude がこの設定ディレクトリの資格情報を Keychain に置かなかった。claude を更新してから ndf relay account add <名前> をやり直す（予備のファイルがあれば「claude が Keychain に書けなかった」を添える） |
| `security` を起動できない | 起動の `OSError` | `precondition` | security コマンドを起動できない（/usr/bin/security）。macOS の環境を直してから ndf relay account add <名前> をやり直す |
| 上限の秒を超えた | 待ちの打ち切り。プロセスを止める | `precondition` | Keychain の応答が <秒> 秒の間に返らなかった。許可の画面が出ていれば応答してから ndf relay account add <名前> をやり直す |
| ほかの失敗 | 上のどれでもない 0 以外の終了コード | `precondition` | security が失敗した（終了コード <番号>）。ndf relay account add <名前> をやり直す |

- **待ちの上限**: 利用者がその場で操作する経路（登録・削除）は `relay.keychain-prompt`（120 秒）を使う。Keychain の許可の画面が出ても、利用者が読んで応答する時間を残すためである。ラッパーが利用者の操作なしに打つ経路（起動の前の確かめ・使用率の取得）は `relay.keychain`（10 秒）を使う。許可の画面を待たずに打ち切り、次の見回りで読み直す
- **ラッパーが打つ経路で読めないとき**: 起動の前の確かめは、項目が無ければ今の `no_credentials`、それ以外の失敗（ロック・拒否・打ち切り・起動できない）なら新しい理由の符号 `keychain_unavailable`（「Keychain を読めない（ロック・拒否・応答なし）。ロックを解除して許可すると次の起動で使う」）を返し、そのアカウントを飛ばす。使用率の取得は、その回の取得を失敗として扱い、最後に成功した値で判断する（要求仕様の E8 の今の振る舞い）。この符号は macOS でだけ出る
- 採らなかった案: 読めなくても登録し、起動の前の確かめで飛ばす（使えないアカウントが一覧に載り、切り替えの候補を読み誤る）
- **代償**: Keychain の許可の画面で利用者が「拒否」を選ぶと、登録をやり直すまで使えない
- 根拠: Value 13「確かめたことだけが済んだとされる」（MVV バージョン 11）

## 影響と危険

- **働く範囲**: 利用先のリポジトリでも働く。ラッパー（`ndf relay`）か、`ndf plan` が登録済みアカウントで `claude -p` を起動する機能を使う利用者のうち、macOS の利用者の振る舞いが変わる。Linux の利用者の振る舞いは変えない
- **プロジェクトごとに違うもの**: 無い。OS は実行時に `sys.platform` で見分け、設定も引数も足さない
- **当たるモード**: どのモードにも依らない（ラッパーの機能）
- **壊れうる箇所と扱い**:
  - プロセスの情報を `/proc` のファイルで組むテストは、psutil の返りを差し替える形へ書き直す（`test_relay_observe.py`・`test_relay_cli.py`・`test_relay_key_recovery.py`）。書き直した後も、今の受け入れ条件 3・6 の前提の確認のテストが通ることを確かめる
  - 使用率の取得のテスト（`test_relay_usage_fetch.py`）は、読む関数の返りの 2 つ目を書く前に比べるための値として扱う形へ合わせる
  - claude が Keychain の項目の名前の規則か中身の形を変えると、macOS の登録が確定のときに止まる（決定 4 の代償）。実機の確かめ（リリース後テスト）で見る
  - `CLAUDE_SECURESTORAGE_CONFIG_DIR` を子へ渡さなくなる（決定 7）。Linux でこの変数を設定している利用者では、登録済みアカウントの子の資格情報の置き場が、アカウントの設定ディレクトリへ戻る
  - `adapters/training_cache.py` にも Keychain を読む処理がある（学習の設定の確かめ。既定の設定ディレクトリだけを読む）。ラッパーの外の処理なので、この設計では変えない
  - 次の箇所は macOS で働かないと書いているため、実装の中で直す
    - 確定仕様: [ndf-relay-account-config-dir.md](../docs/specifications/ndf-relay-account-config-dir.md) ・ [ndf-lane-idle-conductor.md](../docs/specifications/ndf-lane-idle-conductor.md) ・ [ndf-relay-launch-failure.md](../docs/specifications/ndf-relay-launch-failure.md)
    - 手順書 [relay-accounts.md](../plugins/ndf/skills/development-workflow/references/relay-accounts.md) の「Linux だけで使える」

### 代表のリポジトリでの振る舞い

| 代表のリポジトリ | 設定の要点 | 直した後に起きること | この種類で扱えなくなること |
| --- | --- | --- | --- |
| Web サービス | 開発者の手元が macOS のこともある。工程はラッパーと `ndf plan` で進める | 設計・設計の検査・cross-review・MVV 判定は変わらない。macOS の開発者がラッパーを使うと、カットポイントの自動の切り替え・止まったレーンの知らせ・アカウントの切り替えが働く | 無し |
| モバイルアプリ | iOS の開発では手元が macOS になる。工程は Web サービスと同じ | Web サービスと同じ | 無し |
| 業務文書だけ | コードを持たず、文書の工程をラッパーで進める | Web サービスと同じ（ラッパーの機能だけが変わり、工程と文書の扱いは変わらない） | 無し |

### このリポジトリだけの事情

- 無し（OS の見分けは実行時に行い、このリポジトリの運用で決めた値を作るものへ入れない）

## 用語

| 用語 | 意味 | 用語集への反映 |
| --- | --- | --- |
| アカウントの資格情報 | 登録済みアカウントの OAuth のトークン（`claudeAiOauth`）。Linux ではアカウントの設定ディレクトリの認証ファイル（`.credentials.json`）、macOS では設定ディレクトリの文字列から名前が決まる Keychain の項目に置く | 追加（`ndf-relay`） |
| アカウントの設定ディレクトリ | 登録済みアカウントごとのディレクトリ（アカウントの保存先の `<名前>/`）。登録の記録を実体で持ち（Linux ではアカウントの資格情報の認証ファイルも持つ）、そのアカウントで起動する claude の `CLAUDE_CONFIG_DIR` になる | 意味の変更（`ndf-relay`） |

## テスト設計

macOS の振る舞いは、psutil の返りと `security` コマンドの実行を差し替えて確かめる。

| 受け入れ条件・不変条件 | どの振る舞いで縛るか | どう壊したら落ちるべきか |
| --- | --- | --- |
| 1 | 名前が `2.1.332`・実行ファイルが `…/claude/versions/2.1.332` の祖先の親がラッパーの pid なら、`position` が `relay`・`inside` が真 | 実行ファイルのパスの見分けを外す |
| 2 | 1 と同じ形の祖先の親がラッパーの pid でなければ `not-child`。その上にラッパーの子の claude がいても `not-child` | 最初の claude で止めずにたどり続ける |
| 3 | 名前が `claude` の直接の子は `relay`（今の `test_direct_child_even_through_a_shell` が通る） | 名前の見分けを外す |
| 4 | `/proc` の無い状態で、psutil の一覧にラッパー → claude → Bash のシェル 2 つがあれば `background` が 2。claude は、起動引数を空（読めない形）にし、名前が `2.1.332`・実行ファイルが `…/claude/versions/2.1.332` のものと、名前が `claude` のものの 2 通りで確かめる（決定 1 の OR） | `/proc` を読む経路を残す・conductor の見分けを起動引数だけにする・名前と起動引数の両方を求める（AND） |
| 5 | 4 の一覧からシェルが消え、応答を終えてから 10 分を過ぎたレーンが `idle_conductor` | シェルの数を `None` にする |
| 6 | 読めない場合を分けて確かめる。(a) 親の pid を読めない個々のプロセスは子の一覧に載らず、一覧は作られる（今の `test_4036_process_children_skips_a_pid_whose_stat_is_denied`）。(b) conductor の子の起動引数が権限で読めなければ `background` が `null` で `alive`（今の `test_4036_live_shells_is_none_when_cmdline_cannot_be_read`）。(c) conductor の子が読む間に終われば、そのプロセスを数えずに残りのシェルを数える。(d) プロセスの列挙そのものが失敗すれば `null` で `alive` | 読めないプロセスを 0 件と数える・終わったプロセス 1 つで全体を `null` にする |
| 7・12・I17・I19 | macOS で登録の 2 回目を終えると、本登録の設定ディレクトリの文字列から求めた名前の項目に資格情報があり、途中の項目が無く、一覧に載る。2 つ目を登録しても 1 つ目の項目は変わらない | 実パスで名前を求める・途中の項目を移さない・書く先を固定の名前にする |
| 8 | macOS で使用率の取得が Keychain の項目からアクセストークンを読み、更新したトークンを同じ項目へ書く。書く直前の読み直しで組の `pair_hash` が変わっていれば書かない。更新の API が成功した後に書き込みが失敗すれば、新しいトークンが保留の更新（`.ndf-oauth-pending.json`）に残る。使っている子がいるアカウントは更新しない | 認証ファイルだけを読む・読み直さずに書く・書き込みの失敗で新しいトークンを捨てる |
| 9・10 | macOS で Keychain に項目があるアカウントは起動の前の確かめを通り、子の `CLAUDE_CONFIG_DIR` が項目の名前を求めた文字列と同じ | 確かめが認証ファイルだけを見て `no_credentials` にする |
| 11・I18 | `security` の結果ごとに分けて確かめる（ロック 36・拒否 128・項目なし 44・起動できない・打ち切り）。どれでも登録せず、`summary` が決定 8 の表の文で、原因の種類が表のとおり。項目なしで予備のファイルだけがあっても登録しない。途中の項目を消せればディレクトリも消え、消せなければディレクトリが残り、同じ名前の新しい登録の 1 回目はログインを始めずに止まる | 理由を出さずに止まる・登録する・拒否と項目なしを同じ理由にする・項目を消せないのにディレクトリを消す |
| 13 | 作業ディレクトリが消えたとき、子を起動せずに止まる。psutil がパスを返せば、末尾の ` (deleted)` を外した文字列が停止理由に出る。返さなければ `PWD`、無ければ「（不明）」が出る（要求仕様の受け入れ条件 13 の 2 つの場合） | `/proc/self/cwd` を読む経路を残す・パスを読めないときに子を起動する |
| 14 | macOS で、別の UID のプロセスの起動引数が読めなくても、終わったプロセスの一時ファイルは消え、動いている自分のプロセスが参照する一時ファイルは残る。自分の UID か UID 不明のプロセスで読めないものがあれば何も消さない。Linux では、別の UID のプロセスで読めないものがあっても今と同じく何も消さない | 読めないプロセスを一律に「消さない」・一律に「外す」にする・Linux にも除外を当てる |
| 16 | Linux の既存のテストがすべて通る | 名前の見分け・`/proc` 相当の情報の扱いを Linux で変える |
| I1 | 次の文字列を渡すと、読み書きも削除もせずに `not_account_local`。`shared_config_dir` が返す共有の設定ディレクトリ（`NDF_SHARED_CONFIG_DIR`・`CLAUDE_CONFIG_DIR`・既定の `~/.claude` の 3 通り）、その別表記（末尾の `/`・`./` を挟む・NFD の正規化）、共有の設定ディレクトリを指す symlink を保存先の下に置いたもの、保存先の外のディレクトリ | 文字列の一致だけで比べる・共有側の項目を読む |
| I5 | `security` の起動引数にトークンの値が無く、標準入力にだけ 16 進で渡る。理由の文に値が無い | `-w <値>` を起動引数で渡す |
| I17 | 起動の前の用意・登録の途中・確定・使用率の取得・削除が、保存先を相対パスで指定しても同じ `child_config_dir` の文字列から項目の名前を求める | 呼び手ごとに文字列を組む |
| I19 | 項目の名前を求める関数を差し替えて 2 つのアカウントの名前を重ねると、書く・移す・消すをせずに `refused` で止まり、もう一方の項目は変わらない | 重なりを確かめずに書く |
| I20 | 確定の各時点（`commit.json` を書いた後・本登録の項目へ書いた後・`account.json` を書いた後）で止め、同じ名前の `account add` を打ち直すと、新しいログインを始めずに登録済みになり、途中の項目とディレクトリが消える。期限を過ぎても `sweep_pending` は `commit.json` のあるディレクトリを捨てない | 途中の項目を先に消す・打ち直しで新しいログインを始める |
| 削除 | 今の登録を外すときは本登録の項目が消える。前の削除の残りだけを消す打ち直しでは、同じ名前で登録し直したアカウントの項目が残る。項目を消せなければ登録は外れ、警告に消すコマンドが出る | 残りの分岐で項目を消す |
| 起動の前の確かめのスタンプ | macOS で、既定の Keychain のファイルの `stat` が同じなら `security` を打たずに前の結果を使い、変われば読み直す。既定の Keychain のパスを引けなければ毎回読む | スタンプを付けずに毎回読む・Keychain が変わっても前の結果を使う |
| 子へ渡さない環境変数 | 親に `CLAUDE_SECURESTORAGE_CONFIG_DIR` があっても、登録・ログアウトの `auth_env` と登録済みアカウントの子の環境に入らない | 宣言に足さない |

受け入れ条件 15（実機で次のセッションへ自動で切り替わる）は、受け入れ条件 1 が満たされたうえでの通しの確かめで、リリース後テストで利用者の Mac で確かめる。

## 設計の結果

| 課題 | 扱い | 統合先 | 触るファイル |
| --- | --- | --- | --- |
| #5138 | 実装する | — | `plugins/ndf/src/ndf/domains/relay/procinfo.py`（新設）、`plugins/ndf/src/ndf/domains/relay/notice.py`、`plugins/ndf/src/ndf/domains/relay/observe.py`、`plugins/ndf/src/ndf/domains/relay/hub.py`、`plugins/ndf/src/ndf/domains/relay/cli.py`、`plugins/ndf/src/ndf/domains/relay/account_choice.py`、`plugins/ndf/src/ndf/adapters/keychain.py`（新設）、`plugins/ndf/src/ndf/domains/relay/account_files.py`、`plugins/ndf/src/ndf/domains/relay/account_dir.py`、`plugins/ndf/src/ndf/domains/relay/account_login.py`、`plugins/ndf/src/ndf/domains/relay/account_register.py`、`plugins/ndf/src/ndf/domains/relay/account_registry.py`、`plugins/ndf/src/ndf/domains/relay/accounts.py`、`plugins/ndf/src/ndf/domains/relay/cli_account.py`、`plugins/ndf/contracts/limits/relay.keychain.json`（新設）、`plugins/ndf/contracts/limits/relay.keychain-prompt.json`（新設）、`plugins/ndf/contracts/domains/env.json`、`plugins/ndf/skills/development-workflow/references/relay-accounts.md`、`docs/specifications/ndf-relay-account-config-dir.md`、`docs/specifications/ndf-lane-idle-conductor.md`、`docs/specifications/ndf-relay-launch-failure.md`、`plugins/ndf/tests/domains/relay/test_procinfo.py`（新設）、`plugins/ndf/tests/adapters/test_keychain.py`（新設）、`plugins/ndf/tests/domains/relay/test_notice.py`、`plugins/ndf/tests/domains/relay/test_relay_observe.py`、`plugins/ndf/tests/domains/relay/test_relay_cli.py`、`plugins/ndf/tests/domains/relay/test_relay_key_recovery.py`、`plugins/ndf/tests/domains/relay/test_account_dir.py`、`plugins/ndf/tests/domains/relay/test_account_registry.py`、`plugins/ndf/tests/domains/relay/test_relay_usage_fetch.py` |

## 未確認のまま残ること

| 項目 | 内容 |
| --- | --- |
| macOS の psutil の `cwd()` | 作業ディレクトリが消えたプロセスで、macOS の psutil がそのパスを返すかは確かめていない（要求仕様の前提 2）。返さなければ今と同じく `PWD` か「（不明）」を出す。リリース後テストの受け入れ条件 13 で分かる |
| 項目の名前の規則の実機での一致 | サービス名の規則は claude 2.1.334 の Linux 用の実行ファイルで読んだ（外部の調査の PRD1）。macOS 用の claude が同じ規則で、受け取った `CLAUDE_CONFIG_DIR` を実パスに解かずに使うかは、macOS の実機で確かめていない。リリース後テストの受け入れ条件 7 で分かり、食い違えば登録の確定のときに「項目が無い」で止まる |
| macOS の claude の予備の保存先 | macOS の claude が、Keychain に項目が無いときに設定ディレクトリの認証ファイルを読むかは、macOS 用の実行ファイルで確かめていない（公開されたソースのコピーの記述による。PRD3）。この設計では、NDF は予備の保存先を読まず、項目が無ければ登録しない（決定 4）。そのため claude の振る舞いがどちらでも、NDF の読み書きの先は Keychain の 1 つに決まる。リリース後テストでは項目のあるアカウントだけを確かめる |
| `security` の終了コードと書き込みの結果 | 決定 8 の表の終了コード（ロック 36・拒否 128 か 51・項目なし 44）と、`security -i` の書き込みが失敗したときに 0 以外で終わるかは、macOS の実機で確かめていない。この開発環境は Linux で、`security` を打てないためである。食い違えば、表の「ほかの失敗」に入り、原因の種類は `precondition` になる |
| Keychain の許可の画面 | `security` コマンドが作った項目を、claude が `security` で読むときに許可の画面が出ないことは、macOS の実機で確かめていない。リリース後テストの受け入れ条件 9 で分かる |

## 外部の調査

| 種類 | 調べるか | 理由 |
| --- | --- | --- |
| 標準・仕様 | 調べる | Keychain の generic password の扱いと、psutil の各 OS での読み方の公開の文書を確かめる |
| 主要な製品 | 調べる | 資格情報の置き方を決めるのは claude 自身なので、claude の実装と、同じ項目を読むほかの製品の解き方を確かめる |
| ライブラリとサービス | 調べる | プロセスの情報と Keychain の読み書きに使える既存のライブラリを比べる |

### 標準・仕様

| # | 標準・仕様 | 何を定めているか | 設計への反映 | 出典 |
| --- | --- | --- | --- | --- |
| STD1 | Claude Code の公式文書「Authentication」の資格情報の管理 | `CLAUDE_CONFIG_DIR` をアカウントごとに分ける手順と、macOS の Keychain の項目がその設定ディレクトリごとに分かれること | 決定 4（設定ディレクトリごとの項目を使う） | https://code.claude.com/docs/en/authentication.md （2026-12-02、Web 検索の結果の抜粋で確かめた。本文は取得していない） |
| STD2 | psutil の文書（`exe()`・`cmdline()`・`name()`） | `exe()` は絶対パスで、決められなければ空文字。`cmdline()` と `name()` は変わりうるのでキャッシュしない。macOS の `name()` は `ps -o comm` に当たる | 決定 2（psutil で読む）。決定 1 の `exe()` が空のときは claude でないとみなす | https://psutil.readthedocs.io/latest/api.html ・ https://psutil.readthedocs.io/latest/shell-equivalents.html （2026-12-02、Web 検索の結果の抜粋） |
| STD3 | macOS の psutil の実測（#4805 の記録） | ネイティブインストールの claude で `name()` が `2.1.332`、`exe()` が `~/.local/share/claude/versions/2.1.332` | 決定 1（実行ファイルのパスで見分ける） | https://github.com/devbasex/ai-plugins/issues/4805 （2026-11-29 の記録） |

### 主要な製品

| # | 製品 | どう解いているか | 設計への反映 | 出典 |
| --- | --- | --- | --- | --- |
| PRD1 | Claude Code 2.1.334（Linux 用の実行ファイル） | サービス名は `Claude Code-credentials`。`CLAUDE_CONFIG_DIR` があるときだけ、末尾に `-` と `sha256(設定ディレクトリの文字列の NFC 正規化)[:8]` を足す。アカウント名は `USER`（使えない文字なら `claude-code-user`）。書くときは `security -i` の標準入力へ `add-generic-password -U -a "…" -s "…" -X "<16 進>"` を渡す。`CLAUDE_SECURESTORAGE_CONFIG_DIR` があると、名前と予備のファイルの場所をその値で決める | 決定 4・6・7 | `~/.local/share/claude/versions/2.1.334` を Python の mmap で検索（`function qqe(`・`add-generic-password`・`CLAUDE_SECURESTORAGE_CONFIG_DIR`）（2026-12-02） |
| PRD2 | Claude Code のネイティブインストールの形 | `~/.local/bin/claude` が `~/.local/share/claude/versions/<バージョン>` へのシンボリックリンク | 決定 1 | `ls ~/.local/share/claude/versions/`（2026-12-02、この開発環境）と #4805 の記録 |
| PRD3 | Claude Code の公開されたソースのコピー（`macOsKeychainHelpers.ts`） | 設定ディレクトリが既定でないときだけ、パスのハッシュを名前に足す。Keychain に書けないときは平文のファイルへ書く | 決定 4（予備のファイルがあっても登録しない理由と、案内の文） | https://tangled.org/oppi.li/claude-code/blob/main/utils/secureStorage/macOsKeychainHelpers.ts （2026-12-02、Web 検索の結果の抜粋。本文は取得していない） |
| PRD4 | ai-usagebar（使用率を表示する Rust 製のツール。Keychain の claude の項目を読む） | `Claude Code-credentials-<ハッシュ>` の名前で項目を読む | 決定 4（ほかの製品も claude の項目をそのまま読んでいる） | https://docs.rs/crate/ai-usagebar/0.21.0/source/src/anthropic/keychain.rs （2026-12-02、Web 検索の結果の抜粋） |

### ライブラリとサービス

| # | 候補 | バージョン | ライセンス | 最後のリリースの日付 | 終了のアナウンス | 要件を満たすか | 出典 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| LIB1 | psutil | 7.2.2（NDF の依存） | BSD-3-Clause | 確かめていない | 無し | 満たす。Linux と macOS で親の pid・名前・実行ファイル・起動引数・作業ディレクトリを読める。採る | `plugins/ndf/pyproject.toml`（2026-12-02）・STD2 |
| LIB2 | `ps`・`lsof`（macOS の標準のコマンド） | OS 付属 | — | — | 無し | 満たすが、プロセスごとに外部コマンドを起動して出力を解析する。採らない | STD2 の対応表 |
| LIB3 | `security` コマンド（macOS 付属） | OS 付属 | — | — | 無し | 満たす。claude 自身が読み書きに使い、作った項目の利用許可が `security` に付く。採る | PRD1・`adapters/training_cache.py` の `_keychain_oauth`（既存の読み取り） |
| LIB4 | keyring（PyPI） | 25.7.0（Debian の取り込み） | MIT | 確かめていない | 無し | 読み書きはできるが、項目を作るのが Python になり、claude が `security` で読むときに許可を求めうる。依存も増える。採らない | https://github.com/jaraco/keyring/ ・ https://sources.debian.org/src/python-keyring/25.7.0-1/keyring/backends/macOS/__init__.py （2026-12-02、Web 検索の結果の抜粋） |

### 確かめられなかったこと

| 対象 | 試した手段 | 結果と理由 |
| --- | --- | --- |
| macOS 用の claude の保存先の選び方 | この開発環境（Linux）の claude 2.1.334 の実行ファイルを検索 | Linux 用は平文のファイルの保存先だけを返す（`function Xo(){return C}`）。macOS 用の実行ファイルはこの環境に無く、確かめられない |
| psutil・keyring の最後のリリースの日付 | 試していない | 依存の判断に要らない（psutil はすでに依存にあり、keyring は採らない）ため取得していない |
| STD1・PRD3・PRD4 の本文 | Web 検索の結果の抜粋だけを読んだ | 取得の手段（URL の取得）をこの作業で使わなかったため、本文は読んでいない |

調べた量: 候補 11 件・取得の試み 13 回。
