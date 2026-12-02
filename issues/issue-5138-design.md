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

- **ラッパーの子の判定**: 呼び手から親をたどり、プロセスの名前が `claude` の最初の祖先を見つける。その親がラッパーの pid と同じなら子とする。最初の `claude` で止めるのは、conductor が Bash から起動した `claude -p` を「中でない」と判定するためである。この `claude -p` は子の claude の孫に当たる（`notice.py` の docstring）。macOS のネイティブインストールでは、名前がバージョンの番号（例: `2.1.332`）になり、`claude` に当たらない
- **シェルの数**: `/proc/<pid>/stat` から親ごとの子の一覧を組む（レーンの一覧を読み直す 1 回に 1 度）。ラッパーの子のうち起動引数の先頭が `claude` のものを conductor とし、その子の Bash のシェルを数える。`/proc` が無ければ `None` を返し、判定は動いている（`alive`）になる
- **作業ディレクトリの表示**: `os.readlink("/proc/self/cwd")` の値、読めなければ `PWD`、それも無ければ「（不明）」を出す
- **一時ファイルの掃除**: `/proc` のすべてのプロセスの起動引数を読み、どれか 1 つでも読めなければ何も消さない
- **資格情報**: 認証ファイルを読むのは `account_files.read_auth`、書くのは `replace_auth` だけである。起動の前の確かめ（`account_dir._check_credentials`）は同じファイルを別に読む。登録では、登録の途中の設定ディレクトリ（`<保存先>/.pending-<名前>/config`）でログインさせる。確定するとディレクトリごと `<保存先>/<名前>` へ移す。macOS では `account_login.check_name` が登録の前に断る

## 文脈と制約

- Linux（コンテナを含む）の振る舞いを変えない。コマンド・引数・結果 JSON のキーと停止理由の種類も変えない（要求仕様の「今の利用者への影響と互換」）
- CI は Linux だけで動く。macOS の振る舞いは、プロセスの情報と Keychain の読み書きを差し替えた単体テストで確かめ、実機ではリリース後に確かめる
- psutil 7.2.2 はすでに NDF の依存にある（`plugins/ndf/pyproject.toml`）。新しい依存を足すには設計承認ゲートでの確認が要る（要求仕様の「境界」）
- macOS の claude は資格情報を Keychain に置き、`CLAUDE_CONFIG_DIR` があると項目の名前の末尾へそのパスのハッシュを足す（要求仕様の前提 1。外部の調査の STD1・PRD1）。項目の名前は claude が決め、NDF は合わせる側である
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
| I1 | 登録済みアカウント | 共有の設定ディレクトリの資格情報（Linux の `.credentials.json`、macOS の Keychain の項目）を読み書きしない | 読み書きする関数が、アカウントの設定ディレクトリでない文字列を受けたら読まずに `not_account_local` を返す |
| I5 | 登録済みアカウント | トークンの値を、画面・記録・結果 JSON と、`security` コマンドの起動引数に出さない | 値は標準入力でだけ渡す。理由は決まった文で出す |
| I17 | 登録済みアカウント | macOS で資格情報を置く Keychain の項目の名前は、そのアカウントで起動する子へ渡す `CLAUDE_CONFIG_DIR` の文字列と同じ文字列から求める | 文字列を 1 つの関数から得る。登録の確定のときに項目が見つからなければ、登録しない（受け入れ条件 11） |
| I18 | 登録済みアカウント | 登録を完了しなかったとき・登録の途中の状態を捨てたとき、登録の途中の設定ディレクトリの Keychain の項目を残さない | 捨てる処理（`discard_pending`）が項目も消す。消せなければ次の登録の掃除で消す |
| I19 | 登録済みアカウント | あるアカウントの登録・登録し直しは、別のアカウントの資格情報を書き換えない | 書く先の項目の名前は、そのアカウントの設定ディレクトリの文字列からだけ求める |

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
| プロセスの情報の読み取り（`domains/relay/procinfo.py`、新設） | psutil で、親の pid・claude かどうか・親ごとの子の一覧・起動引数・作業ディレクトリ・掃除に使う起動引数の一覧を読む。読めないプロセスの扱い（終わった・他の利用者）をここで決め、呼び手には今と同じ「読めなければ None」の形で返す |
| ラッパーの子の判定（`notice.py`） | 親のたどりと claude の見分けを `procinfo.py` に任せる。最初の claude の親とラッパーの pid を比べる規則は変えない |
| シェルの数（`observe.py`・`hub.py`） | 子の一覧と起動引数を `procinfo.py` から得る。conductor の見分けは `procinfo.py` の claude の判定を使う。子の一覧を 1 回の読み直しに 1 度だけ組む形（`hub.py` の `functools.cache`）は変えない |
| 作業ディレクトリの表示（`cli.py`） | 消えたディレクトリの表示の文字列を `procinfo.py` から得る。`PWD`・「（不明）」へ落ちる順は変えない |
| 一時ファイルの掃除（`account_choice.py`） | 起動引数の一覧を `procinfo.py` から得る。他の利用者のプロセスで読めないものは外し、自分のプロセスで読めないものがあれば今と同じく消さない |
| 資格情報の保存先（`account_files.py`） | OS で保存先を選び、読む・置き換える・移す・消すを 1 か所で行う。Linux は今の認証ファイルの処理のまま。macOS は Keychain の項目を読み、無ければ設定ディレクトリの認証ファイルを読む（claude の読む順に合わせる） |
| Keychain の読み書き（`adapters/keychain.py`、新設） | 項目の名前を claude と同じ規則で組み、`security` コマンドで読む・書く・消す・更新時刻を引く。値は標準入力の 16 進でだけ渡す |
| 起動の前の確かめ（`account_dir.py`） | 資格情報を保存先の関数で読む。判定の材料のスタンプ（`stamps`）は、macOS では Keychain の項目の更新時刻を使う |
| 登録（`account_login.py`・`account_register.py`・`cli_account.py`） | macOS で登録を断るのをやめる。ログインの確かめは保存先の関数で項目の有無を見る。確定のときに途中の項目を本登録の項目へ移し、捨てるときと削除のときに項目を消す |
| 待ちの上限（`contracts/limits/relay.keychain.json`、新設） | ラッパーが `security` を打つときの待ちの上限 |

## 処理の流れ

この設計で macOS のアカウントを登録する流れ（`ndf relay account add <名前>` の 2 回目）を示す。1 回目（認可の URL を出す）はこれまでと同じである。

この図に現れない構成要素は次の 7 つである。呼び手と部品の関係は「解き方の全体像」の図が示し、処理の順序はこれまでと変えない。

- プロセスの情報の読み取り・ラッパーの子の判定・シェルの数・作業ディレクトリの表示
- 一時ファイルの掃除・起動の前の確かめ・待ちの上限

```mermaid
sequenceDiagram
    participant R as 登録（account_login・account_register）
    participant F as 資格情報の保存先（account_files）
    participant K as Keychain（security）
    R->>R: 認可コードを渡し、claude auth login の終わりを待つ
    R->>F: 途中の設定ディレクトリの資格情報があるか
    F->>K: 途中の項目を読む
    alt 読めない・拒まれた・項目が無い
        F-->>R: 理由のコード
        R->>F: 途中の項目を消す
        R-->>R: 理由と次にすることを summary に書いて止まる（登録しない）
    else 読めた
        R->>R: claude auth status で本人を確かめ、重複を確かめる
        R->>F: 途中の項目を本登録の項目へ移す
        F->>K: 本登録の項目へ書き、途中の項目を消す
        R->>R: 設定ディレクトリを本登録の場所へ置き、account.json を書く
    end
```

使用率の取得でトークンを更新するときの手順は、この設計でもこれまでと同じである。登録の排他と更新の排他（`.oauth_refresh.lock`）の中で、読んだ後に中身が変わっていないことを確かめてから書く。Linux は認証ファイルの `stat` で比べ、macOS は読み直した項目のアクセストークンとリフレッシュトークンの組のハッシュ（`account_files.pair_hash`）で比べる。

## 非機能の実現方式

この設計では、要求仕様の非機能の条件を次の方式で満たす。

| 大項目 | 実現方式 |
| --- | --- |
| 性能・拡張性 | 親ごとの子の一覧は、`procinfo.py` が psutil の一覧（`process_iter` で pid と親の pid だけを引く）から組み、今と同じく 1 回の読み直しに 1 度だけ組んで全レーンで共有する。起動引数は conductor の子にだけ引く。`security` は登録・起動の前の確かめ・使用率の取得の 1 回ごとに 1〜2 回打ち、上限の秒（`relay.keychain`）で打ち切る |
| セキュリティ | トークンの値は `security -i` の標準入力へ 16 進（`-X`）で渡し、起動引数に出さない。読むときは `security find-generic-password -w` の標準出力からだけ受ける。理由の文は決まった文と項目の名前だけで、値を入れない。Keychain の項目は `security` コマンドが作る。そのため、claude が同じ `security` コマンドで読むときに利用者へ許可を求めない見込みである（実機では未確認。「未確認のまま残ること」） |
| システム環境 | macOS（Darwin 25.6.0）とネイティブインストールの claude で動く。Linux は psutil が `/proc` を読むので、今と同じ情報を得る |

## 決定の記録

### 決定 1: macOS のネイティブインストールの claude を見分けるため、名前に加えて実行ファイルのパスで claude を見分ける

- **質問**: macOS で名前がバージョンの番号になる claude を、どう見分けるか
- **選んだ案**: プロセスの名前が `claude` か、実行ファイルのパス（psutil の `exe()`）の親のディレクトリが `versions` でその親が `claude` なら claude とみなす。`exe()` を読めないプロセス（他の利用者のもの）は claude でないとみなして親のたどりを続ける。最初の claude の親をラッパーの pid と比べる規則は変えない。シェルの数の conductor の見分けも同じ関数を使い、今の起動引数の先頭が `claude` の条件も残す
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
- **選んだ案**: 読めないプロセスのうち、持ち主が自分でないものは判定から外す。自分のプロセスで読めないもの（読む間の権限の変化など）があれば、今と同じく何も消さない。読む間に終わったプロセスは今と同じく空として扱う
- 採らなかった案: 今の規則のまま（macOS では他の利用者のプロセスが常にあるため、掃除が一度も働かない。受け入れ条件 14 を満たさない）
- 採らなかった案: 読めないプロセスをすべて外す（自分のプロセスが一時ファイルを参照しているかを確かめないまま消すことがある）
- **代償**: 他の利用者のプロセスが一時ファイルを参照していても消す。一時ファイルは 0600 で、他の利用者は開けないため、参照していても使えない
- 根拠: Value 4「どのプロジェクトでもそのまま使える」（MVV バージョン 11）

### 決定 4: claude と同じ資格情報を使うため、macOS では claude 自身の Keychain の項目を `security` コマンドで読み書きする

- **質問**: macOS で、登録済みアカウントの資格情報をどこに置き、どう読み書きするか
- **選んだ案**: claude が使う Keychain の項目をそのまま読み書きする。項目が無ければ設定ディレクトリの認証ファイルを読む（claude が Keychain に書けなかったときの予備の保存先）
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
- **選んだ案**: `account_files.py` に、読む（今の `read_auth`）・置き換える（今の `replace_auth`）・移す・消すの関数を置き、OS を見るのはこのファイルの 1 つの関数だけにする。起動の前の確かめ（`account_dir._check_credentials`）と登録のログインの確かめも、このファイルの読む関数を使う。読む関数の返りの 2 つ目は、今は `os.stat_result` である。この設計では、これを書く前に比べるための値にする。呼び手は中身を見ない。Linux は `stat`、macOS は中身のハッシュを入れる
- 採らなかった案: 呼び手ごとに `sys.platform` で分ける（今の `check_name` と同じ形が 4 か所に広がり、1 か所の直し漏れで macOS だけが壊れる）
- **代償**: Linux の読む関数の返りの型が「書く前に比べるための値」へ広がり、使用率の取得のテストの一部が型を合わせ直す
- 根拠: Value 9「責務の分かれた設計で作られる」・Value 11「重複と冗長が無い」（MVV バージョン 11）

### 決定 6: 登録し直しで今の資格情報を壊さないため、ログインは登録の途中の設定ディレクトリで行い、確定のときに Keychain の項目を移す

- **質問**: 項目の名前は設定ディレクトリの文字列で決まる。今の登録の流れ（途中の設定ディレクトリでログインし、確定でディレクトリを移す）を保つか
- **選んだ案**: 流れを保ち、確定のとき（`account_register.register_held`）に、途中の設定ディレクトリの項目を読んで本登録の設定ディレクトリの項目へ書き、途中の項目を消す。登録し直しでは本登録の項目を上書きする（Linux で認証ファイルを置き換えるのと同じ時点）。登録の途中の状態を捨てるときと、`ndf relay account remove` で登録を外すときも、その設定ディレクトリの項目を消す。claude の `auth logout` が消せなかったときの残りを消すためである
- 採らなかった案: 最初から本登録の設定ディレクトリでログインさせる（登録し直しで、ログインが通る前に今の登録の資格情報が上書きされ、失敗すると今の登録も使えなくなる）
- 採らなかった案: 子へ `CLAUDE_SECURESTORAGE_CONFIG_DIR` を渡し、項目の名前を設定ディレクトリと切り離す。この変数は claude 2.1.334 の実行ファイルにあるが、公開の文書に無い。採ると子の環境の変数が 1 つ増える。選んだ案でも、項目を移す処理は登録の 1 か所で済む
- **代償**: 確定の途中で止まると、途中の項目と本登録の項目が両方残ることがある。次の登録の掃除（`sweep_pending`）が途中の項目を消す
- 根拠: Value 7「不具合が根本原因から直される」（MVV バージョン 11）。PRD1

### 決定 7: 項目の名前の食い違いを防ぐため、Keychain の項目の名前は子へ渡す `CLAUDE_CONFIG_DIR` と同じ文字列から求める

- **質問**: 項目の名前を組む設定ディレクトリの文字列に、実パス（`realpath`）を使うか、子へ渡す文字列を使うか
- **選んだ案**: 子へ渡す `CLAUDE_CONFIG_DIR` の文字列（起動の前の用意が返す `Prepared.config_dir` と、登録の途中の `auth_env` が置く値）を作る関数から得た文字列だけを使う。`ndf relay account remove` の `auth logout` へ渡す文字列も同じ関数から得る
- 採らなかった案: 実パスに解いた文字列を使う（macOS の `/var` → `/private/var` のような symlink があると、claude が求める名前と食い違う。claude は受け取った文字列をそのまま正規化して使う）
- **代償**: 保存先（`NDF_ACCOUNTS_DIR`）を別の書き方（symlink 越しなど）へ変えると項目の名前が変わり、再登録が要る
- 根拠: Value 3「同じ手順は毎回同じ結果になる」（MVV バージョン 11）。PRD1

### 決定 8: 登録の失敗を黙らせないため、macOS で資格情報を読めないときは理由と次にすることを出して登録しない

- **質問**: Keychain の利用を利用者が拒んだ・Keychain がロックされている・項目が無いとき、登録を止めるか、ファイルへ書くなどの代わりで進めるか
- **選んだ案**: 登録しない。結果 JSON の `summary` に理由と次にすることを書く（例: 「Keychain の利用を許可されなかった。許可してから ndf relay account add <名前> をやり直す」「claude がこの設定ディレクトリの資格情報を Keychain に置かなかった。claude を更新してから ndf relay account add <名前> をやり直す」）。原因の種類は今の `refused`（拒まれた・無い）と `precondition`（`security` を起動できない）を使う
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
| 4 | `/proc` の無い状態で、psutil の一覧にラッパー → claude（名前か実行ファイルで見分け）→ Bash のシェル 2 つがあれば `background` が 2 | `/proc` を読む経路を残す・conductor の見分けを起動引数だけにする |
| 5 | 4 の一覧からシェルが消え、応答を終えてから 10 分を過ぎたレーンが `idle_conductor` | シェルの数を `None` にする |
| 6 | 親の pid か起動引数を読めない（アクセスの拒否・プロセスの終了）とき、`background` が `null` で `alive`（今の 2 つのテストを psutil の差し替えで書き直して通る） | 読めないプロセスを 0 件と数える |
| 7・12・I17・I19 | macOS で登録の 2 回目を終えると、本登録の設定ディレクトリの文字列から求めた名前の項目に資格情報があり、途中の項目が無く、一覧に載る。2 つ目を登録しても 1 つ目の項目は変わらない | 実パスで名前を求める・途中の項目を移さない・書く先を固定の名前にする |
| 8 | macOS で使用率の取得が Keychain の項目からアクセストークンを読み、更新したトークンを同じ項目へ書く | 認証ファイルだけを読む |
| 9・10 | macOS で Keychain に項目があるアカウントは起動の前の確かめを通り、子の `CLAUDE_CONFIG_DIR` が項目の名前を求めた文字列と同じ | 確かめが認証ファイルだけを見て `no_credentials` にする |
| 11・I18 | `security` が拒否・ロック・項目なしの終了コードを返すと、登録しない・`summary` に理由と次にすることがある・途中の項目が消える | 理由を出さずに止まる・登録する・途中の項目を残す |
| 13 | 作業ディレクトリが消えたとき、psutil が返すパスから末尾の ` (deleted)` を外した文字列が停止理由に出る。読めなければ `PWD`、無ければ「（不明）」 | `/proc/self/cwd` を読む経路を残す |
| 14 | 他の利用者のプロセスの起動引数が読めなくても、終わったプロセスの一時ファイルは消え、動いている自分のプロセスが参照する一時ファイルは残る。自分のプロセスで読めないものがあれば何も消さない | 読めないプロセスを一律に「消さない」・一律に「外す」にする |
| 16 | Linux の既存のテストがすべて通る | 名前の見分け・`/proc` 相当の情報の扱いを Linux で変える |
| I1 | 共有の設定ディレクトリの文字列を渡すと、読まずに `not_account_local` | 共有側の項目を読む |
| I5 | `security` の起動引数にトークンの値が無く、標準入力にだけ 16 進で渡る。理由の文に値が無い | `-w <値>` を起動引数で渡す |

受け入れ条件 15（実機で次のセッションへ自動で切り替わる）は、受け入れ条件 1 が満たされたうえでの通しの確かめで、リリース後テストで利用者の Mac で確かめる。

## 設計の結果

| 課題 | 扱い | 統合先 | 触るファイル |
| --- | --- | --- | --- |
| #5138 | 実装する | — | `plugins/ndf/src/ndf/domains/relay/procinfo.py`（新設）、`plugins/ndf/src/ndf/domains/relay/notice.py`、`plugins/ndf/src/ndf/domains/relay/observe.py`、`plugins/ndf/src/ndf/domains/relay/hub.py`、`plugins/ndf/src/ndf/domains/relay/cli.py`、`plugins/ndf/src/ndf/domains/relay/account_choice.py`、`plugins/ndf/src/ndf/adapters/keychain.py`（新設）、`plugins/ndf/src/ndf/domains/relay/account_files.py`、`plugins/ndf/src/ndf/domains/relay/account_dir.py`、`plugins/ndf/src/ndf/domains/relay/account_login.py`、`plugins/ndf/src/ndf/domains/relay/account_register.py`、`plugins/ndf/src/ndf/domains/relay/cli_account.py`、`plugins/ndf/contracts/limits/relay.keychain.json`（新設）、`plugins/ndf/skills/development-workflow/references/relay-accounts.md`、`docs/specifications/ndf-relay-account-config-dir.md`、`docs/specifications/ndf-lane-idle-conductor.md`、`docs/specifications/ndf-relay-launch-failure.md`、`plugins/ndf/tests/domains/relay/test_procinfo.py`（新設）、`plugins/ndf/tests/adapters/test_keychain.py`（新設）、`plugins/ndf/tests/domains/relay/test_notice.py`、`plugins/ndf/tests/domains/relay/test_relay_observe.py`、`plugins/ndf/tests/domains/relay/test_relay_cli.py`、`plugins/ndf/tests/domains/relay/test_relay_key_recovery.py`、`plugins/ndf/tests/domains/relay/test_account_dir.py`、`plugins/ndf/tests/domains/relay/test_account_registry.py`、`plugins/ndf/tests/domains/relay/test_relay_usage_fetch.py` |

## 未確認のまま残ること

| 項目 | 内容 |
| --- | --- |
| macOS の psutil の `cwd()` | 作業ディレクトリが消えたプロセスで、macOS の psutil がそのパスを返すかは確かめていない（要求仕様の前提 2）。返さなければ今と同じく `PWD` か「（不明）」を出す。リリース後テストの受け入れ条件 13 で分かる |
| 項目の名前の規則の実機での一致 | サービス名の規則は claude 2.1.334 の Linux 用の実行ファイルで読んだ（外部の調査の PRD1）。macOS 用の claude が同じ規則で、受け取った `CLAUDE_CONFIG_DIR` を実パスに解かずに使うかは、macOS の実機で確かめていない。リリース後テストの受け入れ条件 7 で分かり、食い違えば登録の確定のときに「項目が無い」で止まる |
| macOS の claude の予備の保存先 | macOS の claude が、Keychain に項目が無いときに設定ディレクトリの認証ファイルを読むかは、macOS 用の実行ファイルで確かめていない（公開されたソースのコピーの記述による。PRD3）。NDF の読む順は claude に合わせる。予備の保存先を使う利用者は少ない見込みのため、リリース後テストでは項目のあるアカウントだけを確かめる |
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
| PRD3 | Claude Code の公開されたソースのコピー（`macOsKeychainHelpers.ts`） | 設定ディレクトリが既定でないときだけ、パスのハッシュを名前に足す。Keychain に書けないときは平文のファイルへ書く | 決定 4（項目が無ければ認証ファイルを読む） | https://tangled.org/oppi.li/claude-code/blob/main/utils/secureStorage/macOsKeychainHelpers.ts （2026-12-02、Web 検索の結果の抜粋。本文は取得していない） |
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
