# 中継のラッパーを macOS でも Linux と同じに動かす

中継のラッパー（`ndf relay`）の周りの機能は、Linux でも macOS でも同じに動く。対象は、ラッパーの子の判定・レーンのシェルの数・消えた作業ディレクトリの表示・設定の一時ファイルの掃除と、登録済みアカウントの資格情報の読み書き（登録・起動の前の確かめ・使用率の取得とトークンの更新・削除）である。

これらは Linux にだけある `/proc` と資格情報のファイル（`.credentials.json`）を前提にしていたため、macOS では働かなかった。プロセスの情報は `procinfo.py` の 1 か所で読み、macOS は psutil、Linux の親子と起動引数は `/proc` を直に読む。claude はプロセスの名前だけでなく実行ファイルのパスでも見分ける。macOS の資格情報は、claude 自身が使う Keychain の項目を、claude と同じ `security` コマンドの形で読み書きする。

由来は #5138（ https://github.com/devbasex/ai-plugins/issues/5138 ）である。登録済みアカウントの子を設定ディレクトリで起動する仕組みの全体（起動の前の確かめの理由の符号・削除の順序を含む）は [ndf-relay-account-config-dir.md](ndf-relay-account-config-dir.md) が正で、この文書はそのうち OS による違いを持つ。

## 用語

用語の定義の正は用語集（[docs/glossary.md](../glossary.md)）にある。この文書で使う主な語は次のとおりである。

| 用語 | この文書での意味 |
| --- | --- |
| conductor | ラッパーが起動した子の claude の会話。Bash の Tool でシェルや `claude -p`（別の会話）を起動する |
| アカウントの資格情報 | 登録済みアカウントの OAuth のトークン（`claudeAiOauth`）。Linux はアカウントの設定ディレクトリの `.credentials.json`、macOS は設定ディレクトリの文字列から名前が決まる Keychain の項目に置く |
| アカウントの設定ディレクトリ | 登録済みアカウントごとのディレクトリ（`<保存先>/<名前>`）。そのアカウントで起動する claude の `CLAUDE_CONFIG_DIR` になる |
| 途中の項目・本登録の項目 | 登録の途中の設定ディレクトリ（`<保存先>/.pending-<名前>/config`）の Keychain の項目と、本登録の設定ディレクトリの Keychain の項目 |
| 確定の記録 | macOS で登録の確定を始める前に途中のディレクトリへ書く `commit.json`。どこまで終えたか（`stage`）を持つ |
| 保留の更新 | トークンを更新した後に資格情報へ書けなかった新しいトークンを残すファイル（`.ndf-oauth-pending.json`） |

## 構成要素

```mermaid
graph TD
    subgraph callers["呼び手"]
        N["ラッパーの子の判定<br/>notice.py"]
        O["シェルの数<br/>observe.py・hub.py"]
        C["作業ディレクトリの表示<br/>cli.py"]
        S["一時ファイルの掃除<br/>account_choice.py"]
        A["登録・起動の前の確かめ・使用率の取得・削除"]
    end
    P["プロセスの情報の読み取り（procinfo.py）<br/>macOS は psutil、Linux の親子と起動引数は /proc"]
    F["資格情報の保存先（account_files.py）<br/>Linux はファイル、macOS は Keychain"]
    K["Keychain の読み書き（adapters/keychain.py）<br/>security コマンド"]
    N --> P
    O --> P
    C --> P
    S --> P
    A --> F
    F --> K
```

| 要素 | 場所 | 責務 |
| --- | --- | --- |
| プロセスの情報の読み取り | `plugins/ndf/src/ndf/domains/relay/procinfo.py` | 親の pid・claude かどうか（`parent_and_claude`・`is_claude`）・親ごとの子の一覧（`children_map`）・起動引数（`args`）・消えた作業ディレクトリの表示（`cwd_label`）・掃除に使う起動引数の一覧（`sweep_cmdlines`）を読む。読めないプロセスを持ち主で分ける判定と、保存先を本人だけが辿れるかの確かめ（`owner_only`・`shuts_out_others`）もここだけが持つ |
| ラッパーの子の判定 | `notice.py` | 親のたどりと claude の見分けを `procinfo` に任せる。最初の claude の親をラッパーの pid と比べる |
| シェルの数 | `observe.py`・`hub.py` | 子の一覧と起動引数を `procinfo` から得る。conductor を `_is_conductor` で見分ける。子の一覧は 1 回の読み直しに 1 度だけ組む |
| 作業ディレクトリの表示 | `cli.py` | 消えたディレクトリの表示を `procinfo.cwd_label` から得る。読めなければ `PWD`、それも無ければ「（不明）」 |
| 一時ファイルの掃除 | `account_choice.py` | 起動引数の一覧を `procinfo.sweep_cmdlines` から得る。macOS では候補ごとに開始時刻で判定する（`_blocked`） |
| Keychain の読み書き | `plugins/ndf/src/ndf/adapters/keychain.py` | 項目の名前を claude と同じ規則で組み（`service_name`・`account_name`）、`security` で読む・書く・消す・有無を見る。既定の Keychain のファイルのパスを引く。結果を種類へ分ける |
| 資格情報の保存先 | `account_files.py` | OS で保存先を選び（`keeps_in_keychain`）、読む・置き換える・移す・消すを 1 か所で行う。OS を見るのはこの関数だけで、呼び手は保存先の違いを知らない |
| 設定ディレクトリの文字列 | `account_registry.py` の `child_config_dir` | 子へ渡す `CLAUDE_CONFIG_DIR` と Keychain の項目の名前を同じ文字列から求める |
| 起動の前の確かめ | `account_dir.py`・`launch_inputs.py` | 資格情報を保存先の関数で読む。macOS の判定のスタンプ（`credential_stamps`）と読み直しの時刻（`_recheck_due`） |
| 登録 | `account_login.py`・`account_register.py`・`account_relogin.py` | macOS のログインの確かめ・確定の順序と再開・途中の状態を捨てる処理・登録し直しの受付の確かめ（`relogin_admission`） |
| 削除 | `account_registry.remove_account`・`cli_account.py` | macOS で本登録の項目を消し、消せなければ登録を外さない（順序は [ndf-relay-account-config-dir.md](ndf-relay-account-config-dir.md) の削除の表） |
| 使用率の取得とトークンの更新 | `accounts.py` | 資格情報を保存先の関数で読み書きする。書けなかったトークンを保留に残す |

## 背景

- macOS のネイティブインストールの claude は、プロセスの名前がバージョンの番号（例: `2.1.332`）になり、名前が `claude` かで見分けると当たらない。実行ファイルは `~/.local/share/claude/versions/<バージョン>` にある（#4805 の実測）
- macOS には `/proc` が無く、シェルの数・作業ディレクトリ・掃除が働かなかった。掃除は「1 つでも起動引数を読めなければ消さない」規則のため、root などのプロセスが常にある macOS では一度も働かなかった
- macOS の claude は資格情報を Keychain に置き、`CLAUDE_CONFIG_DIR` があると項目の名前の末尾にそのパスのハッシュを足す。NDF は `.credentials.json` だけを読んでいたため、macOS では登録の前に断っていた

決めたことと理由は次のとおりである。

| 決めたこと | 理由 |
| --- | --- |
| claude を、名前が `claude` か、実行ファイルのパスが `…/claude/versions/<バージョン>` かで見分ける | 名前だけでは macOS のネイティブインストールに当たらない。最初の claude で親のたどりを止める規則は残し、conductor が Bash から起動した `claude -p`（子の claude の孫）を「中でない」と判定し続ける |
| プロセスの情報を `procinfo.py` に集め、macOS は psutil、Linux の親子と起動引数は `/proc` を直に読む | psutil 7.2.2 は Linux の `cmdline` の CR を LF に変えるので、状態の保存先に CR を含むと掃除が稼働中の子の起動引数と照合できない。`process_iter` は `stat` を PID あたり 2〜3 回読む。`ps`・`lsof` を打つ形はプロセスの数だけ外部コマンドが増える |
| macOS の資格情報は claude 自身の Keychain の項目を `security` で読み書きする | claude はトークンを更新すると Keychain へ書くので、別の場所に写すと古くなる。Python の keyring や Security.framework で作った項目は利用許可が Python に付き、claude が読むときに許可を求めうる |
| 資格情報の読み書きを `account_files.py` に集める | 呼び手ごとに OS を分けると、1 か所の直し漏れで macOS だけが壊れる |
| ログインは登録の途中の設定ディレクトリで行い、確定で項目を移す | 最初から本登録の設定ディレクトリでログインすると、登録し直しの失敗で今の登録も使えなくなる |
| 項目の名前は子へ渡す `CLAUDE_CONFIG_DIR` と同じ文字列から求める | claude は受け取った文字列を実パスに解かずに使う。実パス（`/var` → `/private/var` など）で求めると名前が食い違う |
| 資格情報を読めないときは登録しない | 使えないアカウントが一覧に載ると、切り替えの候補を読み誤る |

## 対象範囲

- 対象: ラッパーの中でプロセスの情報を読む 4 か所と、登録済みアカウントの資格情報を読み書きする箇所
- 対象外: ラッパーの外で `/proc` を読む箇所（停止の判定の hook など）。`adapters/training_cache.py` の Keychain の読み取り（既定の設定ディレクトリだけを読む）
- Linux（コンテナを含む）の振る舞いは変えない。例外は、登録済みアカウントの子と、登録・ログアウトの環境へ `CLAUDE_SECURESTORAGE_CONFIG_DIR` を渡さないことだけである

## 仕様

### 常に成り立つ条件

番号は [ndf-relay-account-config-dir.md](ndf-relay-account-config-dir.md) の通し番号に続ける。I1・I5 はその文書の条件を macOS へ広げたものである。

| # | 条件 | 守り方 |
| --- | --- | --- |
| I1 | 共有の設定ディレクトリの資格情報（Linux の `.credentials.json`、macOS の Keychain の項目）を読み書きも削除もしない | 項目に触れる前に、(1) 対象が登録済みか登録の途中の専用ディレクトリであること（symlink でなく、実パスの親か親の親が保存先の実パス）、(2) 対象の実パスと項目の名前が共有の側と違うことを確かめ、外れれば `not_account_local` を返す。共有の側の名前には、共有の設定ディレクトリの名前と、共有の側の子へ渡る `CLAUDE_SECURESTORAGE_CONFIG_DIR`（親の環境・`NDF_SHARED_SECURESTORAGE_CONFIG_DIR`・保存した従量の接続の設定）から求めた名前を入れる。Linux は既存の `check_local` のまま |
| I5 | トークンの値を、画面・記録・結果 JSON と `security` の起動引数に出さない | 値は `security -i` の標準入力へ 16 進（`-X`）でだけ渡し、読むときは標準出力からだけ受ける。理由の文は決まった文と項目の名前だけ |
| I17 | macOS の Keychain の項目の名前は、そのアカウントで起動する子へ渡す `CLAUDE_CONFIG_DIR` と同じ文字列から求める | 文字列は `child_config_dir` だけから得る。確定のときに項目が見つからなければ登録しない |
| I18 | 登録を完了しなかったとき・途中の状態を捨てたとき、途中の項目を残さない | `discard_pending` は、ログインの子を起動した記録（`pending.json`）があれば先に途中の項目を消し、消せたときだけ途中のディレクトリを消す。記録が無ければ項目に触れない。消せなければディレクトリを残し、同じ名前の新しい登録はそれを消せるまで始めない |
| I19 | あるアカウントの登録・登録し直し・削除は、別のアカウントの資格情報を書き換えも削除もしない | 新しく項目を作る前に同じ名前の項目が無いことを確かめる（下の「新しく項目を作る前の確かめ」）。登録し直しで前の項目を消すときは、前の登録の世代を識別子（`security` の `-G`）に持つ項目だけを消す |
| I20 | macOS で登録の確定を途中で止めても、同じ名前の `ndf relay account add` を打ち直せば、1 回で終えたときと同じ状態になる | 確定の記録の `stage` の続きから確定を続ける。どの手順も、もう一度行っても結果が変わらない形にする |

### プロセスの情報の読み取り

claude かどうかは、プロセスの名前が `claude` か、実行ファイルのパス（psutil の `exe()`）が `claude/versions/<バージョン>` の形かで決める（`procinfo.NATIVE_EXE`）。実行ファイルを読めないプロセスは claude でないとみなし、親のたどりを続ける。

ラッパーの子の判定は、呼び手から親をたどって最初の claude を見つけ、その親がラッパーの pid なら子とする。

シェルの数の conductor は、ラッパーの子のうち、次のどちらかに当たる最初のものである（`observe._is_conductor`）。

- 上の claude の判定に当たる
- 起動引数の先頭の要素の basename が `claude` である

起動引数を読めないラッパーの子は、1 つ目の判定だけで決め、それだけで返りを `None` にしない。conductor の子のうち Bash のシェルを数える。

読めなかったプロセスは次のように扱う。持ち主は psutil の `uids()` で引き、実 UID・実効 UID・保存 UID のどれかが自分なら「自分の UID」とする。

| 読めなかったプロセス | シェルの数（`children_map`・`args`） | 掃除（`sweep_cmdlines`） |
| --- | --- | --- |
| 読む間に終わった（`NoSuchProcess`・`ENOENT`・`ESRCH`） | 子の一覧に載せない。起動引数は空とする | 空とする |
| 持ち主が別の UID | 親の pid を読めなければ、そのプロセスだけを一覧に載せない。conductor の子で起動引数を読めなければ返りを `None` にする | macOS: 一覧から外し、開始時刻（`create_time()`）を添える。開始時刻を読めないものがあれば全体を `None`。Linux: 全体を `None` |
| 持ち主が自分の UID・UID 不明 | 起動引数なら返りを `None` にする | 全体を `None` にする |

プロセスの列挙そのものが失敗したときは、どの関数も `None` を返す。シェルの数が `None` のとき、レーンの判定は動いている（`alive`）になる。

### 一時ファイルの掃除（macOS）

API キーで子を起動するときの設定の一時ファイル（`<状態の保存先>/settings` の中）は、macOS では候補ごとに判定して消す。`sweep_cmdlines` は、読めた起動引数の一覧と、外した別の UID のプロセスのうち最も遅い開始時刻（`blind_since`）を返す。

- 比べる時刻は、候補のファイルの名前（`<pid>-<開始時刻>-<乱数>.json` と `<同じ形>.pin.json`）にある作り手のプロセスの開始時刻である。ファイルの更新時刻は使わない（作成の後に変わりうる）
- `blind_since` が作り手の開始時刻より前なら、読めた起動引数だけで判定して消してよい。以後なら、その候補だけを残してほかの判定は続ける。残した候補は次の掃除で同じ判定をやり直す
- `settings` はリンクをたどって 1 回だけ開き、列挙・有無の確認・削除はその記述子で行う

別の UID のプロセスを外してよい根拠は、`settings` を別の UID が辿れないことである。開始時刻での除外は保守的な絞り込みで、根拠ではない（macOS は `exec` で起動引数が変わっても開始時刻を引き継ぐ）。そこで macOS では、`settings` を開いた記述子について次の 3 つをすべて確かめる（`procinfo.shuts_out_others`。本体は `owner_only`）。

- 持ち主が自分の UID で、グループと他人の権限ビットが無い（`fstat`）
- 拡張 ACL を持たない。`fstatx_np` が 0 を返し、`filesec_get_property(FILESEC_ACL)` が -1 と `ENOENT` を返したときだけ無いとみなす
- ボリュームが所有権を無視しない（`fstatfs` の `f_flags` に `MNT_IGNORE_OWNERSHIP` が無い）

ctypes で呼ぶシンボルと構造体は組で決める（`procinfo.DARWIN_SYMBOLS`）。`arm64` は `fstatfs`・`fstatx_np`、`x86_64` は `fstatfs$INODE64`・`fstatx_np$INODE64` で、どちらも 64 ビット inode の形の `struct statfs`（`f_flags` は 64 バイト目）を読む。ほかのアーキテクチャとシンボルを引けないときは確かめられないとする。

| 確かめる時点 | 確かめられなかったとき |
| --- | --- |
| API キーの子を起動する前（`key_target` が一時ファイルを書く前） | 書かずに起動を止め、`key_record` を返す（一時ファイルには `--settings` の秘密が写るため） |
| 掃除（`_sweep`） | 別の UID のプロセスを外さず、外すはずのプロセスがあれば何も消さない |

Linux では今の規則のまま、別の UID のものでも読めなければ何も消さず、この確かめもしない。

### Keychain の項目と `security` の打ち方

| 項目 | 値 |
| --- | --- |
| サービス名 | `Claude Code-credentials-<設定ディレクトリの文字列の NFC 正規化の SHA-256 の先頭 8 桁>` |
| アカウント名 | `USER`。無いか空なら実効 UID の利用者名。引けないか英数字と `._-` 以外を含めば `claude-code-user` |
| 読む | `security find-generic-password -a <アカウント名> -s <サービス名> -w` |
| 書く | `security -i` の標準入力へ `add-generic-password -U -a "<アカウント名>" -s "<サービス名>" -X "<16 進>"` の 1 行 |
| 有無の確かめ | サービス名だけで引く（`USER` によらず同じサービス名の項目を見つける） |
| 消す | アカウント名とサービス名で 1 回だけ消す。項目が無い（44）なら消せたとみなす。サービス名だけでは消さない |
| 1 行の上限 | 改行を除いて 4094 バイト（`keychain.LINE_LIMIT`）。超える行は `security` を起動せず `too_long` を返す（起動引数へ切り替えない） |

macOS では設定ディレクトリの予備の認証ファイルを読み書きしない。登録のとき Keychain に項目が無ければ、予備のファイルがあっても登録しない（保存先が 2 つに分かれ、claude は Keychain を先に読むため）。

### 新しく項目を作る前の確かめ

Keychain の項目の名前は 32 ビットのハッシュなので、別のアカウントの項目と偶然一致しうる。新しく項目を作る前に、同じ名前の項目の有無を値を読まずに見る（`account_files.item_absent`）。

| 結果 | 扱い |
| --- | --- |
| 終了コード 44（項目なし） | 続ける |
| 項目が見つかった | 誰の項目かを確かめられないので、触れずに `refused` で止め、名前を変えた登録を案内する |
| それ以外（ロック・拒否・打ち切り・起動できない） | 触れずに下の「エラー処理」の表の原因で止まる |

見るのは、登録の 1 回目でログインの子を起動する前（途中の項目の名前）と、今の登録が無い名前の確定で確定の記録を書く前（本登録の項目の名前）の 2 か所である。登録し直し・確定の再開・途中の状態を捨てる処理・削除は、その名前の登録が作った項目を対象にするので見ない。

### 登録の流れ（macOS の 2 回目）

```mermaid
sequenceDiagram
    participant R as 登録（account_login・account_register）
    participant F as 資格情報の保存先（account_files）
    participant K as Keychain（security）
    R->>R: 認可コードを渡し、claude auth login の終わりを待つ
    R->>F: 途中の資格情報を読む
    F->>K: 途中の項目を読む
    alt 読めない・項目が無い・1 行に収まらない
        R->>F: 途中の項目を消し、消せたら途中のディレクトリを消す（I18）
        R-->>R: 理由と次にすることを summary に書いて止まる
    else 読めた
        R->>R: claude auth status で本人と重複を確かめる
        R->>F: 今の登録が無い名前なら、本登録の項目が無いことを確かめる（I19）
        R->>R: commit.json（stage=started）を書く
        R->>R: 登録し直しなら needs_relogin を立てる
        R->>F: 登録し直しなら、前の世代の識別子の項目だけを消す
        R->>F: この確定の識別子を付けて本登録の項目を作る
        R->>R: stage=item_written、続けて stage=placing
        R->>F: 途中の項目を消す（途中の config があるうちに）
        R->>R: 設定ディレクトリを本登録の場所へ置き、最後に account.json を置く
        R->>R: 途中のディレクトリを消す
    end
```

途中の項目は、本登録の項目へ書き終えた後、設定ディレクトリを移す前に消す。移した後では I1 の確かめ（途中の `config` を見る）が通らず、消せなくなるためである。

### 確定の途中で止まったときの打ち直し

確定の記録があれば、打ち直しは 1 回目・2 回目のどちらでも新しいログインを始めず、`stage` の続きから確定を続ける（`account_register.STAGES`）。`stage` は手順を終えた後に書き替えるので、書く前に止まると同じ手順をもう一度行う。

| 止まった時点 | 打ち直したとき |
| --- | --- |
| 確定の記録を書く前 | 途中の状態を捨てて新しい登録を始める |
| `stage=started`（途中の項目が残り、突き合わせると一致する） | 途中の項目を読み直して突き合わせ、登録し直しなら `needs_relogin` を立て、前の項目を消し（消し終えた記録 `old_item_deleted` があれば打たない）、本登録の項目を作る |
| `stage=started`（途中の項目が無いか一致しない） | 本登録の項目にこの確定の識別子があれば書き込みは済んでいるので続ける。無ければ項目に触れずに確定の記録と途中のディレクトリを捨て、1 回目からのやり直しを案内する。`needs_relogin` は今の状態のまま変えない |
| `stage=item_written` / `stage=placing` | 途中の項目を `account_files.body_digest` で SHA-256 にして `pending_digest` と比べ、一致したときだけ消す。その後、途中の `config` に残ったファイルだけを移し、最後に `account.json` を置く |
| `account.json` を置いた後 | 途中のディレクトリを消して登録済みとして返す。`security` は打たない |

途中の項目は claude が作るので識別子を付けられず、止まっている間に置き換わっていないかを中身でしか確かめられない。`body_digest` は `json.dumps(body, ensure_ascii=False, separators=(",", ":"))` を UTF-8 でハッシュし、確定の開始と再開の両方がこれを呼ぶ。

期限を過ぎた途中の状態の掃除（`sweep_pending`）は、確定の記録のあるディレクトリのうち、本登録の `account.json` の世代が同じもの（確定が済んだもの）だけを消し、確定の途中のものは捨てない。

### 登録し直しの受付の確かめ

`needs_relogin` が立っていない登録への `ndf relay account add` は、1 回目・2 回目のどちらでも `account_relogin.relogin_admission` で受け付けるかを決める。保留の照合（`account_files.apply_pending_read`）と、ログインが切れているかの確かめの 2 段で項目を読む。

- 保留の照合は、まず更新の排他（`.oauth_refresh.lock`）を取る。取れなければ保留のファイルを開かずに止まる
- 受け付けるときは、直前に更新の排他が残っていないかを確かめる（`_lock_block`）。オーナーがいれば `BUSY`、分からなければ `LEFTOVER` で止まる
- 今の項目が使えるログインを持てば `LIVE` で断る
- 形式を検証できない保留と、同じ世代で項目が無い保留（`stuck`）は、ログインの切れを確かめずに受け付ける。保留は確定で `backups/` へ移す
- 同じ世代で照合の結果当てられる保留は、受付の前に項目へ書き戻して消す。世代の違う保留と当てる必要の無い保留は、受付の前に消す
- `needs_relogin` が立っていない登録の確定では、置き換える直前に更新の排他を取って項目を読み直し（`account_login._relogin_moot`）、受付のときの状態と比べる。読めない・使えるログインに戻った・保留で更新できるなら置き換えを止める

### 起動の前の確かめ（macOS）

起動の前の確かめのキャッシュは、`stamps` のパスの `stat` がすべて前と同じなら確かめをやり直さない。macOS では、Keychain の項目の代わりに既定の Keychain のファイル（`security default-keychain -d user` で引いたパス）を `stamps` に入れる（`account_dir.credential_stamps`）。

- 判定を作った時刻を `LaunchCache` に持ち、`relay.keychain-recheck`（60 秒）を過ぎた判定は成功でも `keychain_unavailable` でも読み直す（`launch_inputs._recheck_due`）。ロックの解除や許可は Keychain のファイルを変えないためである
- 既定の Keychain のパスは、引けた値をラッパーのプロセスの間使い回す。引けなければ 60 秒を過ぎるまで引き直さず、その間は `stamps` にファイルを入れない
- リフレッシュトークンの期限も同じ 1 回の読み取りから得る（`Probe.end` → `LaunchCache.end`）。確かめに掛ける名前は、再登録の記録の無い登録に広げる（外した間で保留のあるものを除く）
- 外した記録（ほかのラッパーがアカウントを一時的に外した記録）は、候補を確定する前と、子を止める直前の確かめ（`Reader.recheck`）の前後で読む
- 子を起動する直前の用意（`account_dir.prepare` の `check_account`）はキャッシュを使わずに項目を読み直す。読めなければその回の起動を `keychain_unavailable` で止める

Linux は期限を認証ファイルのスタンプで覚え、`security` を打たない。

### 使用率の取得とトークンの更新（macOS）

順序はこれまでと同じで、登録の排他と更新の排他の中で、使っている子がいないことを確かめ、資格情報を読み直してから書く。macOS では書く直前に項目を読み直し、`claudeAiOauth` の全体の SHA-256（`account_files.oauth_hash`）が読んだときと同じときだけ書く。書く値は読み直した中身の `claudeAiOauth` だけを替えたもので、ほかの欄は残す。

- 使っている子がいるアカウントは更新しない
- 更新の API を呼ぶ前に、`claudeAiOauth` が倍に伸びても書き込みの 1 行に収まるかを確かめる（`account_files.refresh_fits`）。収まらなければ更新せず（`skipped`）、更新は claude 自身に任せる
- 更新の API が成功した後、最初の読み直しの失敗・書き込みの失敗・書く直前か後の読み直しの失敗では、新しいトークンを保留の更新に書く。保留には世代・元の組の `pair_hash`（`base`）・元の `oauth_hash`（`before`）・新しい `claudeAiOauth` と、macOS では `seal` を書く
- 書き込みが失敗した後の読み直し（`_reread`）は、Keychain を読めなければ保留へ書き、応答と一致すれば `ok`、元の組が残れば保留へ書いて `kept_in_pending`、新しい組だけが一致すれば `ok`、それ以外は別の更新とみなして `fresh` か `changed` を返す

macOS では保留が Keychain の外に平文のトークンを置く唯一の場所になるので、置き場が本人だけの場所かを `procinfo.owner_only` で確かめる。

| 時点 | 確かめられなかったとき |
| --- | --- |
| 更新の API を呼ぶ前（`account_files.pending_safe`） | 更新せず `skipped` |
| 保留を書く直前（`write_pending`） | 書かずに `unsaved` |
| 保留を読む前（`apply_pending_read`。設定ディレクトリと保留のファイル） | 読まず・当てず・消さずに `untrusted`。使用率の取得は今の項目で続ける |
| 保留を当てる前（中身が UTF-8 に変換できること、`seal` が 16 進の 64 文字で作り直した値と合うこと） | 当てず・消さずに `untrusted` |

`seal` は、世代・`base`・`before`・新しい `claudeAiOauth` を覆う HMAC-SHA256 である（`account_files.pending_seal`）。鍵は元の組に決まった前置きを付けて SHA-256 にした 32 バイト（`seal_key`）で、保留に書いた `base` からは求められない。Linux では `seal` を書かず、置き場も確かめない（認証ファイル自体が同じ場所に平文で置かれているため）。

保留を当てるとき（`apply_pending`）は、世代が同じなら資格情報を読み、次の順に判定する。

1. 今の組が保留の元の組（`base`）と違えば、保留は要らないので捨てる
2. 今の組が元の組のままで、保留の組が新しければ当てる
3. 保留の組も元の組と同じ（期限などだけの更新）なら、今の `claudeAiOauth` が `before` と同じときだけ当て、違えば後から書かれた値を残して捨てる
4. `before` の無い旧版の保留で組が同じなら、保留の期限が今と同じか後（または比べられない）なら当てる。前なら、期限のほかが今と同じときは捨て、違うときは当てずに残す

当てる中身が書き込みの 1 行に収まらないときは、書かずに保留を残して `unwritable` を返す。`unwritable` の保留があっても `needs_relogin` は立てず、元の組が変わらない間は更新の API を呼ばない。使用率の取得に送るトークンは 1 つだけ選ぶ（`accounts._credentials`）。項目のトークンが期限内で使用率のスコープ（`user:profile`。`scopes` 欄が無ければ持つとみなす）を持てばそれを、使えなければ保留のトークンを送る。項目のトークンが 401 か送る直前の期限切れになり、保留のトークンが使えてアクセストークンが違うときだけ、保留のトークンで 1 度だけ送り直す（`accounts._send_or_spare`）。

### 削除（macOS）

`ndf relay account remove` は、今の登録を外すときだけ、今の登録の世代の識別子を持つ本登録の項目を消す。消せなければ登録を外さずに止まり、ロックの解除と打ち直しを案内する。前の削除の残りだけを片付ける打ち直しは項目に触れない。macOS では `claude auth logout` を打たない。手順の表は [ndf-relay-account-config-dir.md](ndf-relay-account-config-dir.md) の削除の段落が正である。

## データ・設定

| 名前 | 形・値 | 書き手 |
| --- | --- | --- |
| `contracts/limits/relay.keychain.json` | 10 秒。ラッパーが利用者の操作なしに打つ経路（起動の前の確かめ・使用率の取得）の `security` の待ちの上限 | 人 |
| `contracts/limits/relay.keychain-prompt.json` | 120 秒。利用者がその場で操作する経路（登録・削除）の上限。許可の画面に応答する時間を残す | 人 |
| `contracts/limits/relay.keychain-recheck.json` | 60 秒。起動の前の確かめの判定を使い回す上限と、既定の Keychain のパスを引き直すまでの間隔 | 人 |
| `contracts/domains/env.json` の `CLAUDE_SECURESTORAGE_CONFIG_DIR` | `child: account-only-drop`。登録済みアカウントの子と、登録・ログアウトの環境（`auth_env`）でだけ外す。従量の接続と API キーの子にはそのまま渡す | 人 |
| `contracts/domains/env.json` の `NDF_SHARED_SECURESTORAGE_CONFIG_DIR` | `child: account-set`。登録済みアカウントの子に外す前の値を持たせ、その子の中から起動した従量の接続と API キーの子で `CLAUDE_SECURESTORAGE_CONFIG_DIR` へ戻す | ラッパー |
| `<保存先>/.pending-<名前>/commit.json` | macOS の確定の記録。本人・新しい世代・始めた時刻・`stage`（`started`・`item_written`・`placing`）・`pending_digest`・`old_item_deleted` | 登録 |
| `<保存先>/<名前>/.ndf-oauth-pending.json` | 保留の更新。`generation`・`base`・`before`・新しい `claudeAiOauth`、macOS では `seal` | 使用率の取得 |

`CLAUDE_SECURESTORAGE_CONFIG_DIR` を外すのは、claude がこの値で項目の名前（Linux では認証ファイルの場所）を決めるためである。外さないと、利用者がこの変数を設定しているとき、登録やアカウントの子が共有の資格情報を読み書きし、I1 が破れる。

## 外部連携

| 相手 | 使い方 |
| --- | --- |
| claude（Claude Code） | 項目の名前の規則と中身の形（`claudeAiOauth`）は claude が決め、NDF は合わせる。規則は claude 2.1.334・2.1.337 の実行ファイルで確かめた。claude が規則を変えると、macOS の登録が確定のときに「項目なし」で止まる |
| `security`（`/usr/bin/security`、macOS 付属） | 項目の読み書き・削除・有無の確かめと、既定の Keychain のパスの取得 |
| psutil 7.2.2（NDF の依存） | macOS の親子・名前・実行ファイル・起動引数・作業ディレクトリ・持ち主・開始時刻 |
| libc（macOS、ctypes） | `fstatx_np`・`filesec_get_property`・`fstatfs` で ACL とボリュームの属性を読む |

## エラー処理

登録で資格情報を読めないときは、登録せずに結果 JSON の `summary` に理由と次にすることを書く。原因の種類は既存の `refused` と `precondition` だけを使う（`keychain._KINDS`）。

| `security` の結果 | 見分け方 | 原因の種類 | 次にすること |
| --- | --- | --- | --- |
| Keychain がロックされている | 終了コード 36 | `precondition` | ロックを解除してからやり直す |
| 許可の画面で拒否した | 終了コード 128 か 51 | `refused` | 許可してからやり直す |
| 項目が無い | 終了コード 44 | `refused` | claude を更新してからやり直す（予備のファイルがあれば「claude が Keychain に書けなかった」を添える） |
| `security` を起動できない | 起動の `OSError` | `precondition` | macOS の環境を直してからやり直す |
| 上限の秒を超えた | 待ちの打ち切り | `precondition` | 許可の画面に応答してからやり直す |
| ほかの失敗 | それ以外の 0 以外の終了コード | `precondition` | やり直す |
| 作る前の確かめで同じ名前の項目があった | 終了コード 0 | `refused` | 別の名前で登録する |
| 1 行に収まらない | 4094 バイトを超える。`security` を起動しない | `precondition` | 登録しない |

ラッパーが打つ経路で読めないときは次のように扱う。

- 起動の前の確かめは、項目が無ければ `no_credentials`、それ以外の失敗なら `keychain_unavailable` を返し、そのアカウントを飛ばす。`keychain_unavailable` は macOS でだけ出る
- 使用率の取得は、その回の取得を失敗として扱い、最後に成功した値で判断する

## セキュリティ

- 脅威の範囲は、うっかりの利用者と同じマシンの別の利用者である（[ndf-relay-account-config-dir.md](ndf-relay-account-config-dir.md) の「セキュリティ」）
- macOS でも、`ndf relay account list` とラッパーは登録済みアカウントの Keychain の項目から OAuth のトークンを読み、アクセストークンを使用率の API（`https://api.anthropic.com/api/oauth/usage`）へ、期限が近ければリフレッシュトークンを更新の API（`https://platform.claude.com/v1/oauth/token`）へ送る。Linux が `.credentials.json` から読んで同じ先へ送るのと同じである
- 起動の前の確かめの読み取りは、起動できるかとリフレッシュトークンの期限を確かめるだけで、値を外へ送らない
- 登録し直しの確定は、前の登録の項目（前の世代の識別子が付いたもの）を消してから新しい項目を作る。前の値は復元用に残さない。前の登録の保留は `backups/.ndf-oauth-pending.json.<時刻>`（0700）へ移す
- 項目の削除と登録し直しは、識別子の付いていない項目を消さない。消すコマンドも案内しない（案内のコマンドは確かめた項目に結び付かず、後で打つと登録し直した後の有効な項目まで消しうる）
- 有無を見てから項目を作るまでの間に、偶然名前が一致する別の登録が同時に項目を作ると見つけられない。32 ビットの一致が起きた場合だけで、排他や作り手の記録は足さない

## 運用

### macOS で `security` を打つ回数

Linux では 1 回も打たない。

| 経路 | 回数 | 上限 |
| --- | --- | --- |
| 登録の 1 回目 | 前の途中の状態があれば 1 回（途中の項目を消す）と、ログインの子の前の有無の確かめ 1 回。`needs_relogin` の立っていない登録し直しは受付の確かめの回数を足す | `relay.keychain-prompt` |
| 登録の 2 回目（新規） | 4 回（途中の項目を読む・本登録の項目が無いことを見る・作る・途中の項目を消す） | `relay.keychain-prompt` |
| 登録の 2 回目（登録し直し） | 4 回（途中の項目を読む・前の項目を消す・作る・途中の項目を消す）。`needs_relogin` の立っていない登録は、受付の確かめと置き換え前の比較の回数を足す | `relay.keychain-prompt` |
| 確定の再開 | `stage=started` なら 3 回、`item_written`・`placing` なら 2 回（読んで突き合わせる・消す）、`account.json` を置いた後なら 0 回 | `relay.keychain-prompt` |
| 削除 | 1 回。識別子の項目が無ければ残りの確かめに 1 回 | `relay.keychain-prompt` |
| 起動の前の確かめ | 再登録の記録の無い登録ごとに、Keychain のファイルが変わったか前の判定から 60 秒を過ぎたときだけ 1 回 | `relay.keychain` |
| 子を起動する直前の用意 | 起動 1 回につき 1 回（保留があれば当てる分を足す） | `relay.keychain` |
| 使用率の取得 | 取得 1 回につき 1 回。トークンを更新するときは 3 回（読み直す・書く直前に読み直す・書く）を足す | `relay.keychain` |

起動の前の確かめの読み取りはスレッドで並べる（上限 `PROBE_WORKERS`）。登録済みアカウント 3 件で `security` の読み取りを数えた計測では、ラッパーの起動の知らせから候補の作成までと、60 秒を過ぎた次の見回りのどちらも 1 件につき 1 回だった。

### 既知の限界

次のことは、開発環境が Linux のため macOS の実機で確かめていない。外れたときの振る舞いを右の列に書く。

| 項目 | 外れたとき |
| --- | --- |
| macOS の claude が同じ名前の規則で、`CLAUDE_CONFIG_DIR` を実パスに解かずに使うか | 登録の確定で「項目なし」で止まる |
| `security` の終了コード（36・128・51・44）と、`security -i` の書き込みの失敗が 0 以外で終わるか | 「ほかの失敗」（`precondition`）になる |
| `security -i` の 1 行の上限が 4094 バイトか | 小さければ書き込みが「ほかの失敗」、大きければ収まる行も断る |
| ACL とボリュームの読み方（`owner_only`） | 確かめられないとして、API キーの起動を止め（`key_record`）、更新の API を呼ばず、保留を書かず読まない（安全な側に倒れる） |
| 別の UID のプロセスの開始時刻を psutil で読めるか | 読めなければ掃除は何も消さない |
| 作業ディレクトリが消えたプロセスで psutil の `cwd()` がパスを返すか | 返さなければ `PWD` か「（不明）」を出す |
| 項目の書き込みで既定の Keychain のファイルの更新時刻が変わるか | 変わらなくても判定は 60 秒で読み直し、起動の直前の用意はキャッシュを使わない |
| `security` が作った項目を claude が許可の画面なしに読めるか | 許可の画面が出る |
| 本登録の項目の識別子（`-G`）が、トークンの更新で書き直した後も残るか | 外れると、登録し直しは前の項目を消せずに `refused` で止まり、利用者は別の名前で登録する |
| `security` の 1 回の読み取りの所要時間 | 1 回の待ちは最大 10 秒（`relay.keychain`） |

ネイティブインストールのディレクトリの形（`claude/versions/<バージョン>`）が変わると、macOS で再びラッパーの外と判定される。保存先（`NDF_ACCOUNTS_DIR`）を別の書き方（symlink 越しなど）へ変えると項目の名前が変わり、再登録が必要になる。

## テスト観点

CI は Linux だけで動く。macOS の振る舞いは `sys.platform` を `darwin` に差し替え、psutil の返りと `security` の実行を差し替えて確かめる。Linux の経路は `procinfo.PROC` を一時ディレクトリへ向けて確かめる。テストは `plugins/ndf/tests/domains/relay/test_procinfo.py`・`plugins/ndf/tests/adapters/test_keychain.py` と、`tests/domains/relay/` の既存のテストにある。

- 名前が `2.1.332`・実行ファイルが `…/claude/versions/2.1.332` の祖先の親がラッパーなら子と判定し、ラッパーでなければ、その上にラッパーの子の claude がいても子と判定しない。名前が `claude` の直接の子は今と同じく子と判定する
- `/proc` の無い状態で、ラッパー → claude → Bash のシェル 2 つの一覧からシェルを 2 と数える。conductor は起動引数を空にし、名前と実行ファイルのどちらか一方だけで決まる
- シェルが消え、応答を終えてから 10 分を過ぎたレーンが `idle_conductor` になる
- 親の pid を読めないプロセスは一覧に載らず、一覧は作られる。conductor の子の起動引数が権限で読めなければ `null` で `alive`。読む間に終わったプロセスは数えずに残りを数える。列挙の失敗は `null`
- 作業ディレクトリが消えたとき子を起動せずに止まり、psutil のパスの末尾の ` (deleted)` を外して出す。返らなければ `PWD`、無ければ「（不明）」
- macOS で、候補の作り手より前に始まった別の UID のプロセスは外し、後に始まったものがあればその候補だけを残す。固定用のファイルだけでも同じ判定になる。開始時刻を読めない・自分の UID か UID 不明で読めないプロセスがあれば何も消さない。更新時刻を変えても判定は変わらない。Linux では別の UID でも読めなければ何も消さない
- `security` の起動引数にトークンの値が無く、標準入力に 16 進でだけ渡る。4094 バイトちょうどの行は渡り、4095 バイトの行は起動せず `too_long`
- 登録の 2 回目を終えると、`child_config_dir` の文字列から求めた名前の項目に資格情報があり、途中の項目が無い。2 つ目を登録しても 1 つ目の項目は変わらない。保存先を相対パスで指定しても同じ文字列から名前を求める
- ロック・拒否・項目なし・起動できない・打ち切りのどれでも登録せず、`summary` と原因の種類が「エラー処理」の表のとおりになる。予備のファイルだけでは登録しない
- 途中の項目を消せればディレクトリも消え、消せなければディレクトリが残り、同じ名前の新しい登録はログインを始めずに止まる
- 項目の名前を重ねると、登録の 1 回目はログインの子を起動せずに `refused` で止まり、もう一方の項目は変わらない。今の登録が無い名前の確定では確定の記録を書かずに止まる。登録し直しは止まらない
- 確定の各時点で止めて打ち直すと、新しいログインを始めずに登録済みになり、移った設定のファイルは消えない。再開の読み取りをロックで失敗させると途中の項目と確定の記録が残り、ロックを外すと登録済みになる。途中の項目を消した `stage=started` は、識別子が無ければ記録を捨てて 1 回目からのやり直しを案内し、`needs_relogin` は止まった時点の状態のまま残る
- 期限を過ぎても確定の途中のディレクトリは掃除で捨てず、確定が済んだディレクトリは消す
- 項目を消せない削除は登録を外さず、打ち直すと項目が消えて登録が外れる。項目が既に無い打ち直しも登録を外す。前の削除の残りだけを片付ける打ち直しは、同じ名前で登録し直したアカウントの項目を残す
- 使用率の取得は項目からトークンを読み、更新したトークンを同じ項目へ書く。書く直前に `oauth_hash` が変わっていれば書かない。更新の後の書き込みや読み直しが失敗すると、新しいトークンが保留に残る。使っている子がいるアカウントは更新しない。倍に伸びると収まらない項目では更新の API を呼ばない
- 置き場を本人だけと確かめられないときは、更新の POST を送らず、保留を書かず、読まずに残す。権限が緩い間に書き換えられた保留・`before` を消した保留・形の違う `seal` は当てない
- macOS で既定の Keychain のファイルの `stat` が同じで 60 秒以内なら、成功でも `keychain_unavailable` でも `security` を打たない。60 秒を過ぎたか `stat` が変わったら読み直す。パスを引けなくても判定と引き直しは 60 秒に 1 回まで。成功の判定を使い回している間に読めなくなっても、起動の直前の用意が `keychain_unavailable` で止める
- 親の `CLAUDE_SECURESTORAGE_CONFIG_DIR` は、登録・ログアウトと登録済みアカウントの子に入らず、その子には `NDF_SHARED_SECURESTORAGE_CONFIG_DIR` として入る。従量の接続と API キーの子には元の値が入る
- 共有の設定ディレクトリ（3 通りの決まり方と、その別表記・symlink・保存先の外）と、共有の側の `CLAUDE_SECURESTORAGE_CONFIG_DIR` に対象と同じ文字列を指定した場合は、読み書きも削除もせず `not_account_local`。登録済みアカウントの子の中から同じアカウントを読むときは通る
- Linux の既存のテストがすべて通る

リリース後テストでは、利用者の Mac で、ラッパーがカットポイントで次のセッションへ自動で切り替わることと、「既知の限界」の項目を確かめる。

## 関連リンク

- 元の Issue: https://github.com/devbasex/ai-plugins/issues/5138
- 実装の Pull Request: https://github.com/devbasex/ai-plugins/pull/5314
- 登録済みアカウントの設定ディレクトリの全体: [ndf-relay-account-config-dir.md](ndf-relay-account-config-dir.md)
- アカウントの切り替えと使用率の取得: [ndf-relay-account-switching.md](ndf-relay-account-switching.md)・[ndf-relay-fresh-usage.md](ndf-relay-fresh-usage.md)
- レーンの止まりの判定: [ndf-lane-idle-conductor.md](ndf-lane-idle-conductor.md)
- 起動の失敗と一時ファイルの掃除: [ndf-relay-launch-failure.md](ndf-relay-launch-failure.md)
- 利用者向けの手順: [`development-workflow` の `references/relay-accounts.md`](../../plugins/ndf/skills/development-workflow/references/relay-accounts.md)
