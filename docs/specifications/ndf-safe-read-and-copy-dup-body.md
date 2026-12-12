# NDF のコード: ファイルの安全な読み取り（`ndf.safe_read`）と、名前を変えたコピーを数える規則 `copy-dup-body`

## 概要

**リンクをたどらず、FIFO で止まらず、通常のファイルだけを読む処理は、NDF のコードでは `plugins/ndf/src/ndf/safe_read.py` の 1 か所だけが持つ。** 読み取りを行う呼び出し元はこのモジュールを呼び、自分で `os.open` と種類の確認を書かない。あわせて、`ndf check` の規則 `copy-dup-body` が「名前は違うが本体が同じ関数」を数える。名前を変えてコピーを隠しても件数に残り、ラチェットで落ちる。

変更の位置は次の 3 か所である。

| 位置 | 何をするか |
| --- | --- |
| `ndf.safe_read`（子 X0 に置く） | 安全に開く関数と、開いて読む関数を持つ。標準ライブラリだけを読む |
| `ndf check` の規則 `copy-dup-body`・`child-deps` | 本体の同じ関数を数える。子の表のすべての子について `needs` の輪を見つける |
| copy-dup の指摘を受けた側への指示 | worker と cross-review の修正担当に、改名で通さない直し方を渡す。直し方の本文は `plugins/ndf/src/ndf/checks/README.md` の「コピーで生まれた重複の規則」の 1 か所にある |

## 用語

| 用語 | 意味 |
| --- | --- |
| 子の表 | NDF のコードの作り直しの単位（子）ごとに、持つパッケージ（`packages`）・先に必要な子（`needs`）・順番（`order`）・レーン（`lane`）・閉じたか（`closed`）を持つ表。`plugins/ndf/src/ndf/checks/children.json` |
| `needs` の閉包 | `needs` を推移的にたどって届く子の集まり。子のモジュールが読んでよいのは、閉包（と追補 `A+` の閉包）にある子のモジュールである |
| ラチェット | 規則ごとの件数を `ratchet.json` の基準と比べ、一致しない変更を落とす検査。減らした変更も `ndf check --write-spec` で基準を下げるまで落ちる。基準を上げる経路は無い |
| 修正担当 | cross-review で指摘を直してコミットするサブエージェント |

## 背景

- 以前は、同じ読み取りの処理が 17 ファイルに別々にあった。そのうち 6 ファイル 8 か所は `O_NONBLOCK` を付けずに開いており、FIFO を渡すと開く時点で止まった
- 規則 `copy-dup` は最上位の関数を名前だけで数えるので、名前を変えるとコピーが件数から消えた。共通にするより改名のほうが検査を通しやすかった
- 共通の関数を読むために子の表の `needs` を 1 つ足すだけでも設計の承認が必要だったので、承認を待たずにコピーを残す直し方が選ばれやすかった

決めたことと理由は次のとおりである。

| 決めたこと | 理由 |
| --- | --- |
| 共有モジュールを X0 の `ndf.safe_read` に置く | X0 は、パッケージを持つすべての子から、追補に頼らず `needs` の閉包だけで読める唯一の子である。D1（`ndf.contracts`）は 4 つの子から追補を通してしか読めず、T1（`ndf/values.py` など）は X0・X1・D1 から読めない |
| 開く関数と読む関数を分ける | 呼び出し元の失敗の返し方（`None`・理由の文・独自の例外）がばらばらで、既存のテストがそれを固定している。`None` だけを返す 1 関数にすると、リンクと「無い」を区別する呼び出し元が情報を失う |
| 本体の比較を別の規則 `copy-dup-body` にする | `copy-dup` の件数に混ぜると基準を超え、基準を上げる経路が無いため導入できない。別の規則なら、導入時の件数を新しい基準の行にできる |
| 件数をコピーの本数（組の関数の数 − 1）で数える | 1 組 1 件では、名前の分かれた既存の組へコピーを足しても件数が増えず、ラチェットが見逃す |
| `contracts/worker_paths.py` は寄せない | 所有者・グループの書き込み・拡張 ACL の確認と一体で、失敗を種類名つきの `EntryUnsafe` で返す。`errno` だけを返す `safe_read` に寄せると失敗の種類が変わる |
| `needs` の追加だけは実装の PR の中で行ってよい | 依存の向きは `child-deps` が機械で確かめられる。子の数・順序・オーナーの範囲を変える判断は設計の承認に残す |
| worker には README を読ませず、どのプロジェクトにも当てはまる指示だけを渡す | worker の起動指示の経路では、承認済みの README を読ませる手段がまだ無い（ https://github.com/devbasex/ai-plugins/issues/5600 で設計する） |
| 修正担当には、宣言したプロジェクトでだけ README を読ませる | 宣言の無い利用先に ai-plugins の直し方を持ち込まないためである |

## 対象範囲

- 含む: `plugins/ndf/src/ndf/` の読み取りの処理、`ndf check` の規則 `copy-dup-body`・`child-deps`、worker と cross-review の修正担当への指示
- 含まない: 作る・追記する・ディレクトリを開く・リースを取るための `O_NOFOLLOW`、`copy-dup` が数えるほかのコピーの削減
- 利用者が打つコマンドとその結果、保存するファイルの形は変わらない。`.ndf/review.json` の任意のキー `copy_dup` だけが増えた

## 仕様

### 常に成り立つ条件

- 通常のファイルの中身を読む処理で、自分で開き方と種類の確認を持つのは `ndf.safe_read` と `contracts/worker_paths.py`（`_open_file`）だけである
- `safe_read` で開いた記述子は、リンクをたどらず（既定）、FIFO で待たず、通常のファイルだと開いた記述子の `fstat` で確かめたものである
- 返す状態は、種類の確認に使ったのと同じ 1 回の `fstat` の結果で、読み取りの前に取ったものである
- `copy-dup-body` の件数は、名前を変えても減らない
- 子の表の `needs` に輪があれば、輪に入る子がモジュールを持たなくても `child-deps` が検査を止める（`config_broken`）

### 共有モジュール `ndf.safe_read`

開くときのフラグは `O_RDONLY | O_NONBLOCK | O_CLOEXEC` で、既定では `O_NOFOLLOW` を足す。`O_NOFOLLOW` が効くのはパスの最後の要素だけなので、親のディレクトリのリンクをたどらせない呼び出し元は、自分で親を開いて `dir_fd` を渡す。

| 関数 | 返すもの | 失敗 |
| --- | --- | --- |
| `open_regular_stat(path, *, dir_fd=None, follow_links=False)` | 開いた記述子と、種類の確認に使った状態 | 下の表の例外。`fstat` の失敗だけは `StatError`（`OSError` の子。パスを持たない） |
| `open_regular(path, *, dir_fd=None, follow_links=False)` | 開いた記述子 | 下の表の例外 |
| `read_prefix(path, size)` | 先頭から 1 回の `os.read` で読んだ最大 `size` バイト | 下の表の例外（読む途中の失敗も `OSError`） |
| `read_regular(path, *, dir_fd=None)` | 中身と、読む前の状態 | 読めなければ `None` |

| 渡すもの | `open_regular`・`open_regular_stat` | `read_regular` |
| --- | --- | --- |
| 通常のファイル | 読み取りの記述子 | 中身と状態 |
| 最後の要素がシンボリックリンク（既定） | `OSError`（`ELOOP`） | `None` |
| FIFO・ディレクトリ・デバイス | `OSError`（`EINVAL`）。記述子は閉じてから送出する | `None` |
| 無い | `FileNotFoundError` | `None` |
| 開けない（権限など） | その `OSError` | `None` |

- 記述子は呼び出し元が持ち、閉じる。失敗を送出するときは、開いた記述子を閉じてから送出する。`read_prefix`・`read_regular` は自分で閉じる
- `follow_links=True` を渡してよいのは、起動の承認の候補の掃除で反映先（利用者の worktree の `.ndf/launch.json` など）の今の中身を照合する 1 か所だけである（`adapters/launch_candidates.py` の `_read_opened_regular` を `strict=False` で呼ぶ経路）。利用者が反映先やその親をリンクにしていることがあるためである。この場合も FIFO で待たず、リンク先の実体が通常のファイルかを確かめる

### 呼び出し元

読み取りを持っていた 17 ファイルは、次のどちらかの形で `safe_read` を通る。

- 直接呼ぶ（15 ファイル）: `adapters/launch_candidates.py`、`core/places.py`、`core/route/lint_secret.py`、`domains/entry/legacy.py`、`domains/records/cli.py`・`issues_ask.py`・`issues_files.py`・`issues_replace.py`、`domains/relay/account_dir.py`・`account_files.py`・`account_relogin.py`・`account_sync.py`・`key_helper.py`、`domains/release/record_share.py`、`progress/recover.py`
- `domains/records/issues_files.py` の関数を通して読む: `domains/records/issues_migrate_park.py`・`issues_quarantine.py`

呼び出し元の失敗の返し方は変えない。`read_regular` を使うのは、「無い・リンク・通常でない・開けない・読む途中の失敗」をすべて同じ「読めない」にまとめる呼び出し元だけである。1 つでも区別する、または例外か理由の文を返す呼び出し元は `open_regular`・`open_regular_stat` を使い、分け方を自分の側に残す。`StatError` を捕まえる呼び出し元（`account_dir`・`account_files`・`account_relogin`・`account_sync`）は、開いた後の状態の取得の失敗を、実体の違いと分けて扱う。

呼び出し元に残す処理は次のとおりである。

| 呼び出し元 | 残す処理 |
| --- | --- |
| `adapters/launch_candidates.py` の `_read_opened_regular` | 読む前と後の状態（デバイス番号・inode 番号・大きさ・更新時刻）を照合し、違えば読み取りを失敗にする |
| `domains/entry/place.py` | `legacy.py` が返した読む前の状態と追記の直前の状態を照合し、違えば追記しない |
| `domains/relay/key_helper.py` の `file_sha` | `os.path.realpath` で実パスに解決してから既定の `open_regular` で開く。dotfiles の管理で設定ファイルをリンクにしている利用者がいるためである。設定ファイルが無ければ `view_sha({})`、ほかの失敗（開けない・読めない・UTF-8 や JSON として解けない・object でない）は `None` を返す |

### 規則 `copy-dup-body`

実装は `plugins/ndf/src/ndf/checks/copy_dup.py`（`BODY_RULE`・`same_bodies`・`normalized_body`・`check_bodies`）である。

1. `src/` の最上位の関数を集める。本体の構文木のノードの数が `copy_dup.min_body_nodes`（20）に満たない関数は比べない
2. 正規化の前に、名前によらない値で 2 段に候補を絞る。段 1 は `async` かどうか・引数の数・本体の直下の文の型の並び、段 2 は本体のノードの型名の並びである。どちらの段も、組が 2 つ以上のファイルと 2 種類以上の関数名にまたがるときだけ次へ進める。絞っても、見つかる重複は全関数を正規化したときと同じである
3. 残った関数の本体を正規化して組にまとめ、2 つ以上のファイルにあり名前が 2 種類以上ある組について、先頭（ファイルと行の順）以外の関数ごとに 1 件の指摘を出す

正規化は次のとおりである。

- 関数の名前・docstring・引数と返り値の型注釈・デコレータを除く。内側の `def`・`async def` も同じく除く
- 引数は、束縛を持つスコープと宣言上の位置（位置専用・通常・`*args`・キーワード専用・`**kwargs` の順）で決まる記号にする。本体で使う順には左右されないので、`a - b` と `b - a` は別の本体になる
- 関数の中で束縛する局所名は、スコープと最初に束縛された順で決まる記号にする。`import` は束縛する対象を残し、局所名だけを記号にする。`nonlocal` の名前は外側の束縛と同じ記号にする
- `global` の名前、関数の中で束縛しない名前、属性名、定数、演算、`class` の本体で束縛する名前は置き換えない
- 比べる文字列は `ast.dump` を使わずに構文木から作る（`_key`）。Python 3.11 以上のどの版でも同じ文字列になる

| 変更 | `copy-dup`（名前ごとに 1 件） | `copy-dup-body`（組の本数 − 1） |
| --- | --- | --- |
| 同名の 2 本のうち 1 本を改名する | 1 件減る | 1 件増える |
| 同名の 3 本のうち 1 本を改名する | 変わらない | 2 件増える |
| 名前の分かれた既存の組へ、別の名前のコピーを足す | 変わらない | 1 件増える |

指摘は元の関数のファイルを `related` に持つ。ラチェットが基準を超えたときに出す指摘には、変えたファイルが指摘の位置か `related` のどちらかに当たるものを含める（`checks/run.py` の `ratcheted`）。コピーを足した側のファイルだけを変えた差分でも指摘が出る。

### 共通にせず残す関数（`copy_dup.kept`）

呼び出しの約束か副作用の違いを保てず共通にしない関数の組や、外から呼ばれる名前のために残す同名の関数は、`rules.json` の `copy_dup.kept` に載せる。項目は `{"functions": [{"path": "<src/ndf/ からのパス>", "name": "<名前>"}, ...], "reason": "<理由>", "body": "same" | "differs"}` で、`body` を省くと `same` になる。

| `body` | 数えない規則 | 検査で確かめること（成り立たなければ `config_broken`） |
| --- | --- | --- |
| `same` | `copy-dup` と `copy-dup-body` | 各関数がファイルの最上位にちょうど 1 つあり、正規化した本体がすべて一致する |
| `differs` | `copy-dup` だけ | 各関数がちょうど 1 つあり、すべて同じ名前で、正規化した本体が互いに違う |

- 外すのは載せた組の中の重複だけである。載せた関数を後から別のファイルへコピーした重複は数える
- `differs` の本体が同じになったら止めるのは、ラッパーへ処理を戻す変更を見逃さないためである。同じ名前の組は `copy-dup-body` に入らないので、止めなければどちらの規則にも現れない
- 同じ関数を 2 つの項目に載せると、形の誤りとして止まる（`checks/model.py` の `_copy_dup_error`）

### 子の表と `child-deps`

- `child_deps._every_closure` が、表のすべての子について `needs` の閉包を計算する。輪があれば `CheckError` で検査を止める
- X0 の `packages` に `ndf.safe_read` がある。X0 の `closed` は真のままである
- 子の表の変更は、原則として設計書の「子の表の変更」と設計の承認を経る。例外として、次の 4 つをすべて満たす `needs` の追加は、実装の PR の中で行ってよい（正本は `checks/README.md` の「子の表の規則」）
  1. 既にある子の `needs` へ、既にある子の記号を足すだけである（消さない・差し替えない）
  2. 足した後に `child-deps` が違反を出さず、輪でも止まらない
  3. 足したことと理由を PR の本文に書く
  4. レビューが `children.json` の差分を本文と 1 行ずつ突き合わせる

### copy-dup の指摘の直し方と、その届け方

直し方の本文は `checks/README.md` の「コピーで生まれた重複の規則」の「直し方」だけにある。要点は、本体が同じなら呼び出しの約束と副作用を比べて共通の関数にまとめる、本体が違うときだけ名前で分ける、外から呼ばれる名前は変えない、まとめられなければ `kept` に載せる、の 4 つである。文字列の指摘（`同じ文字列 …` で始まる指摘）には当てない。

```mermaid
graph TD
    A[copy-dup の関数の指摘<br/>または copy-dup-body の指摘] --> B{本体が同じか}
    B -->|違う| P{外から呼ばれる名前か}
    P -->|いいえ| D[名前を変えて分ける]
    P -->|はい| K2[kept に body: differs で載せる]
    B -->|同じ| H{呼び出しの約束と副作用が同じか}
    H -->|同じ| C[共通の関数へまとめる]
    H -->|違うが引数で保てる| C2[同じ処理だけを共通の関数へ移す]
    H -->|保てない| K[kept に body: same で載せる]
    C --> E{child-deps が落ちるか}
    C2 --> E
    E -->|落ちる| F[needs を実装の PR の中で足す]
```

| 受ける側 | 届け方 |
| --- | --- |
| worker | `plugins/ndf/agents/worker.md` の守る規則の、目印 `<!-- ndf-copy-dup-worker-begin -->` と `<!-- ndf-copy-dup-worker-end -->` の間に、どのプロジェクトにも当てはまる指示を置く。`ndf worker run` の規則文（`core/worker.py` の `system_prompt`）は、起動のたびに `copy_dup_rule` でこの間を読んで足し、文そのものは持たない。まとめられない指摘は直さず、作業の結果を `gate` で返す |
| cross-review の修正担当 | `.ndf/review.json` の `copy_dup` を宣言したプロジェクトでだけ、`contracts/data/review-criteria.json` の項目 `copy_dup` の文を指示へ足す（`criteria_decide.fixer_copy_dup`）。修正担当は、copy-dup の関数の指摘か `copy-dup-body` の指摘を直すために `code` の下のファイルを変えるとき、変える前に `git show` で読んだ README から宣言した節だけを読む |

修正担当に README を読ませる条件は次のとおりである（`domains/crossreview/fixer.py` の `_readme_commit`）。

- 確かめを始めるのは、MVV のスナップショットのコミットの `.ndf/review.json` に `copy_dup` があるときか、GitHub から読んだ PR の今のマージ先がスナップショットを読んだブランチと違うときである。どちらでもなければ Git の取得も GitHub の要求も増やさない
- 宣言の値と README は、取得元のリモートが PR のベースリポジトリと一致し、通信の検証が有効だと確かめた直後に、そのリモートへ `ls-remote` で照会した PR の今のマージ先の先頭を SHA で取得したコミットから読む（`reviewed_pr.readme_source_ok`）。HTTPS の転送には従わない
- PR の今のマージ先は修正担当を起動するラウンドごとに読み直し、付け替えられていれば決め直す。取得したコミットがスナップショットと違っても採用する
- 作業ツリーの README、差分の比較元のコミット、メインディレクトリの `.ndf/review.json` は使わない。PR の作成者が書き換えられるためである
- 取得の一時的な失敗では採用せず、次のラウンドでやり直す。ツリーを省く部分クローンでパスのツリーが手元に無ければ、ツリーを取得せずに採用せず、注意を 1 行残す
- 前の会話に渡した手順と今回の手順が違えば、修正担当の会話を続けない

## データ・設定

| 置き場 | キー | 値 |
| --- | --- | --- |
| `plugins/ndf/src/ndf/checks/rules.json` | `copy_dup.min_body_nodes` | 本体を比べる関数の最小のノード数（20） |
| 同上 | `copy_dup.kept` | 共通にせず残す関数の組の一覧（今は空） |
| `plugins/ndf/src/ndf/checks/ratchet.json` | `rules.copy-dup-body` | ラチェットの基準（`max`・`measured`・`commit`） |
| `plugins/ndf/src/ndf/checks/run.py` | `RATCHETED` | `copy-dup-body` を登録する |
| `plugins/ndf/src/ndf/checks/children.json` | X0 の `packages` | `ndf.safe_read` を含む |
| `.ndf/review.json` | `copy_dup` | 任意。`code`（対象のディレクトリ、`/` で終わる）・`readme`（リポジトリの根からの README のパス）・`section`（読ませる節の見出し）の 3 つの空でない文字列。形は `contracts/schemas/ndf-settings/review.schema.json` と `criteria_decide.copy_dup_of` が確かめる |

ai-plugins の宣言は次のとおりである。

```json
{"copy_dup": {"code": "plugins/ndf/src/ndf/", "readme": "plugins/ndf/src/ndf/checks/README.md", "section": "## コピーで生まれた重複の規則"}}
```

## エラー処理

| 起きたこと | 振る舞い |
| --- | --- |
| `rules.json` の `copy_dup` の形が違う（`min_body_nodes` が 1 以上の整数でない、`kept` の項目の形が違う、同じ関数が 2 回載る） | `ndf check` が検査を止める（`config_broken`） |
| `kept` の関数が最上位にちょうど 1 つ無い、`same` の本体が一致しない、`differs` に本体の同じ関数がある | 同上 |
| 子の表の `needs` に輪がある | 同上 |
| `copy-dup-body` の件数が 1 件以上で `ratchet.json` に行が無い | 同上 |
| `.ndf/review.json` の `copy_dup` が読めない・形が違う（確かめたコミット上） | 修正担当に README を渡さず、注意に理由を残す。レビューは止めない |

## セキュリティ

- リンクをたどらない・通常のファイルだけ・FIFO で止まらない、の 3 点を 1 か所で守るので、穴が見つかったときに直す場所は `safe_read` だけである
- 開いた記述子で種類を確かめるので、確かめた後にパスを差し替えられても、読むのは確かめた実体である
- `StatError` はパスを持たない。呼び出し元が文字列にして外へ出しても保存先が漏れない
- 修正担当に渡す手順は、マージ先を更新する権限の無い人が変えられないコミットからだけ読む

## 運用

- `copy-dup` と `copy-dup-body` の件数を減らしたら、`ndf check --write-spec` で `ratchet.json` の基準を下げて同じ PR に含める
- `needs` を実装の PR の中で足したら、足した行と理由を PR の本文に書く
- `kept` に項目を足す PR では、レビューが理由を読んで判断する。`differs` の項目の関数を変える PR では、ラッパーのままかを読んで確かめる

## テスト観点

- リンクを渡すと `open_regular` は `ELOOP`、`read_regular` は `None` になり、リンク先の中身は返らない
- `os.open` に渡すフラグに `O_NONBLOCK` と `O_NOFOLLOW` が含まれる。書き込む側の端を開いた FIFO を渡すと待たずに `EINVAL` になり、記述子が残らない
- 通常のファイルでは中身と状態が返り、ディレクトリは `EINVAL` になる
- `read_regular` が返す状態は読み取りの前のものである（`fstat` を記述子の読み取り位置で値を変える差し替えで確かめる）
- 寄せた呼び出し元の既存のテストが通り、失敗の返し方が変わらない。`launch_candidates` は読む前後で状態が違えば失敗する。`file_sha` は無い・壊れた JSON・UTF-8 でない・桁数の上限を超える整数・FIFO で、例外を出さずに決まった値を返す
- 名前だけが違う本体の同じ関数の組で `copy-dup-body` が 1 件出る。局所名・docstring・型注釈だけの違いも同じ。既存の組への追加と、同名の 3 本のうち 1 本の改名で、件数が表のとおり増える
- 引数の名前を付け替えただけの組は同じ本体、引数を逆の順で使う組は別の本体になる
- 本体が違う同名の関数の組は `copy-dup-body` に出ない。改名の後に `--write-spec` で基準を下げると、両方の規則が基準と一致して通る
- `kept` の `same`・`differs` の確かめが、成り立たない項目で検査を止める
- どのモジュールも持たない子を含む `needs` の輪で、`child-deps` が検査を止める
- 修正担当への指示に `copy_dup` の項目が入るのは、確かめたマージ先のコミットに有効な宣言があるときだけである。マージ先の付け替え・取得の失敗・ツリーの欠けたクローンでの振る舞いが上の条件どおりになる
- `ndf worker run` の規則文に、`agents/worker.md` の目印の間の文が入る

## 関連リンク

- Issue: https://github.com/devbasex/ai-plugins/issues/5233
- 実装の Pull Request: https://github.com/devbasex/ai-plugins/pull/5624
- worker に README を届ける経路の設計: https://github.com/devbasex/ai-plugins/issues/5600
- 規則の正本: `plugins/ndf/src/ndf/checks/README.md`（「コピーで生まれた重複の規則」「子の表の規則」）
- copy-dup とラチェットの確定仕様: [ndf-contract-fact-checks.md](ndf-contract-fact-checks.md)
- 子の表と作り直しの不変条件: [ndf-rebuild.md](ndf-rebuild.md)
