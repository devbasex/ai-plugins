# NDF のコード: ファイルの安全な読み取りを 1 か所にまとめ、名前を変えて隠したコピーを copy-dup が数える（#5233）

これまで、リンクをたどらず通常のファイルだけを読む処理が 17 ファイルに別々に書かれ、名前を変えたコピーは検査 copy-dup に数えられなかった（経緯は [requirements.md](./requirements.md)）。この設計では、どの子からも読める子 X0 に共有モジュール `ndf.safe_read` を置き、17 ファイルの処理をそこへ寄せる。あわせて copy-dup に「名前が違っても本体が同じ関数」を数える規則 `copy-dup-body` を足し、子の表の `needs` の追加を実装の PR の中で行えるようにする。調べた標準・製品・ライブラリは「外部の調査」に、採らなかった案は「決定の記録」にある。

## 今の姿

変更の位置は、NDF のコードの読み取りの処理（左）と、検査・手順（右）の 2 か所である。

```mermaid
graph TD
    A[呼び出し元 17 ファイル<br/>adapters・core・domains・progress] -->|それぞれが持つ| B[開く + 種類の確認 + 読む<br/>O_NOFOLLOW・S_ISREG]
    C[copy-dup<br/>同じ名前だけを数える] -.名前を変えると数えない.-> B
    D[子の表 children.json<br/>needs の追加も設計の承認] -.共通にするなら表の変更.-> A
```

- **読み取りのコピー**: `plugins/ndf/src/ndf/` で `O_NOFOLLOW` を使うファイルは 31 個ある（2026-12-10、`git grep -c O_NOFOLLOW -- 'plugins/ndf/src/ndf/*.py'`）。そのうち、開いた先の通常のファイルの中身を読むものが 18 ファイルある。17 ファイルは自分の関数を持ち、1 ファイル（`contracts/worker_paths.py`）は所有者・ACL の検査と一体の読み取りを持つ。残りの 13 ファイルは、作る・追記する・ディレクトリを開く・リースを取るための `O_NOFOLLOW` で、読み取りではない。分類は下の表にある
- **コピーの違い**: 17 ファイルは「リンクをたどらない」「通常のファイルだけ」「FIFO で止まらない」の 3 点を揃えていない。`O_NONBLOCK` が無いまま開く箇所が 6 ファイル 8 か所ある（FIFO を渡すと開く時点で止まる。`O_RDONLY | O_NOFOLLOW` だけで FIFO を開く実測は 3 秒で戻らなかった。`O_NONBLOCK` を足すと開けた）
- **子の表の言葉**: NDF のコードは、作り直しの計画で「子」と呼ぶまとまりに分かれ、子ごとの行を子の表（[children.json](../../plugins/ndf/src/ndf/checks/children.json)）が持つ。行には、子が持つパッケージ（`packages`）、先に必要な子（`needs`）、流す順番（`order`）、作業を流す並びの名前（`lane`、レーン）、中身を入れ終えたか（`closed`）がある。子のモジュールが読んでよいのは、`needs` を推移的にたどって届く子（`needs` の閉包）のモジュールである。追補 `A+` は、閉じた子 A へ作業を足すときに足す子で、A のモジュールは `A+` の閉包も読んでよい
- **どの子から読めるか**: パッケージを持つ子は 38 ある。何を数えるかで、どの子からも読める子の数が変わる（2026-12-10、このブランチの基点 81c61cda0 で数えた）

  | 数え方 | 38 の子すべてから読める子 | T1（`ndf/values.py` など）を読めない子 |
  | --- | --- | --- |
  | `needs` の閉包だけ（要求仕様書の数え方） | X0 だけ | X0・X1・D1 |
  | `needs` の閉包に追補 `A+` の閉包を足す（規則 child-deps が許す範囲） | X0 と D1 | X0・X1 |

  2 行目で D1 が加わるのは、D1 を `needs` の閉包に持たない 4 つの子（X0・X1・T1・AD2）が、どれも自分の追補（X0+・X1+・T1+・AD2+）の閉包を通して D1 を読めるからである。この設計は、追補に頼らず `needs` の閉包だけで読める X0 を置き場の条件にする（決定 1）
- **検査**: `copy-dup` は、2 つ以上のファイルの最上位に同じ名前の関数があると数え、本体は比べない（`plugins/ndf/src/ndf/checks/copy_dup.py`）。名前を変えれば件数から消える。件数は `ratchet.json` の 640 件で縛り、基準を上げる経路は無い
- **決まり**: 子の表の変更は、`needs` を 1 つ足すだけでも、設計書の「子の表の変更」と設計の承認を経る（`plugins/ndf/src/ndf/checks/README.md` の「子の表の規則」）。copy-dup の指摘を受けた側が読む手順は、`plugins/ndf/skills`・`plugins/ndf/agents` に無い（`copy-dup` を検索して 0 件。2026-12-10）

### `O_NOFOLLOW` を使う 31 ファイルの分類

| 分類 | ファイル | この設計での扱い |
| --- | --- | --- |
| 中身を読む（寄せる。17） | `adapters/launch_candidates.py`、`core/places.py`、`core/route/lint_secret.py`、`domains/entry/legacy.py`、`domains/records/cli.py`、`domains/records/issues_ask.py`、`domains/records/issues_files.py`、`domains/records/issues_migrate_park.py`、`domains/records/issues_quarantine.py`、`domains/records/issues_replace.py`、`domains/relay/account_dir.py`、`domains/relay/account_files.py`、`domains/relay/account_relogin.py`、`domains/relay/account_sync.py`、`domains/relay/key_helper.py`、`domains/release/record_share.py`、`progress/recover.py` | `ndf.safe_read` を使う |
| 中身を読む（例外。1） | `contracts/worker_paths.py` | 寄せない（決定 5） |
| 作る・追記する・書き換える | `adapters/launch_settings.py`、`domains/crossrefactor/workspace.py`、`domains/crossreview/outputs.py`、`domains/entry/place.py`、`domains/records/mvv.py`、`domains/relay/account_register.py`、`domains/relay/cli_account.py`、`domains/relay/made_files.py` | 対象外（読み取りではない） |
| ディレクトリを開く | `contracts/noreplace.py`、`contracts/worker_paths_open.py`、`core/route/lint_pending.py` | 対象外（読み取りではない） |
| リースを取って消す | `domains/records/issues_purge.py`、`progress/requirements_stage.py` | 対象外（中身を読まず、同じ実体かを確かめて消す） |

上の表には、読み取りと読み取り以外が同じファイルにあるものがある。それらは読み取りの箇所だけを寄せ、残りは変えない。該当するのは次の箇所などである。

- `core/places.py` の書き込み 2 か所
- `domains/records/cli.py` の一時ファイルの作成
- `domains/relay/key_helper.py`・`domains/relay/account_files.py`・`domains/relay/account_sync.py`・`domains/records/issues_quarantine.py` の作成・追記・ディレクトリ・同期

## 文脈と制約

- 利用者が打つコマンドとその結果、保存するファイルの形は変えない（要求仕様の「影響」）
- 寄せた呼び出し元の既存のテストは、変更の前と同じく通る。呼び出し元ごとの失敗の返し方（`None`・例外・理由の文）は変えない
- `ndf check` の 2 つの規則を満たす。規則 child-deps は、子の表とコードの import を照らす。子が読んでよい範囲の外の子のモジュールを読むと違反にする（IG1）。閉じていない子の順番とレーンの重なりも違反にする（IG2）。IG1・IG2 は、作り直しの仕様書（docs/specifications/ndf-rebuild.md）の不変条件の番号である。規則 layer は、下の層が上の層を読む import を違反にする。層は下から `ndf.contracts`・`ndf.adapters`・`ndf.core`・`ndf.progress`・`ndf.domains` である（どちらも `plugins/ndf/src/ndf/checks/README.md`）。共有の関数を持つモジュールは、パッケージを持つすべての子の `needs` の閉包に入る子に置く。置く場所は、X0 の既存のモジュール `ndf.identity` と同じ `ndf/` 直下で、上の 5 つの層の外である
- 決定の記録の「根拠」にある Value <番号> は、このリポジトリの MVV（使命・目指す姿・大事にする価値の宣言。版 11）の Value の番号である。見出しの文を引いて添える
- ラチェットの基準を上げる経路は無い。新しく数える件数は、基準の行を持たない新しい規則に置く
- 要求仕様の「含まない」（読み取り以外の `O_NOFOLLOW`・ほかのコピーの削減・#5223・#4183）は扱わない

## 解き方の全体像

設計どおりに実装を終えると、安全に開く処理は `ndf.safe_read` の 1 つの関数だけが持ち、17 ファイルはそれを呼ぶ。copy-dup は名前の一致に加えて本体の一致を見るので、名前を変えて隠したコピーは件数に残る。子の表の `needs` の追加は、実装の PR の中で行える。

```mermaid
graph TD
    S[ndf.safe_read<br/>X0 に置く] --> T[開く: リンクをたどらず・FIFO で待たず<br/>通常のファイルだけ]
    U[17 ファイル<br/>adapters・core・domains・progress] -->|呼ぶ| S
    V[copy-dup-body<br/>名前の違う同じ本体を数える] -.改名で隠せない.-> U
```

この設計で、次の 3 点が変わる。

- 3 つの保証（リンクをたどらない・通常のファイルだけ・FIFO で止まらない）が 1 か所に集まるので、穴が見つかったときに直す場所が 1 つになる（決定 1・2）
- 名前を変えただけのコピーも件数に残るので、改名では通らない。共通にするほうが検査の面でも近道になる（決定 3・4）
- 共通の関数を読むための表の変更は、条件に合えば承認を待たずに実装の中で済む。承認を待つ間にコピーを増やす直し方を選ばせない（決定 6）

## 構成要素

| 要素 | 責務 |
| --- | --- |
| `plugins/ndf/src/ndf/safe_read.py`（新設。子 X0 に置く） | リンクをたどらず・FIFO で止まらず通常のファイルだけを読み取りで開く関数 `open_regular` と、開いて中身と状態を返す関数 `read_regular`。標準ライブラリだけを読む |
| 17 ファイルの呼び出し元 | 自分の `os.open` と種類の確認を `safe_read` の呼び出しに替える。見つからない・リンク・通常でない場合の返し方は、呼び出し元ごとに今のまま |
| `contracts/worker_paths.py` | 変えない。所有者・ACL・種類名つきの `EntryUnsafe` を返す読み取りを、その検査と一体で持つ（決定 5） |
| `checks/copy_dup.py` の `copy-dup-body`（新しい規則） | 最上位の関数の本体を正規化して比べ、2 つ以上のファイルにあり名前が 2 種類以上ある組について、組の関数の数から 1 を引いた数を件数にする（決定 3） |
| `checks/run.py`・`rules.json`・`ratchet.json` | 新しい規則を `RATCHETED` へ登録し、閾値を `rules.json` の `copy_dup` に、基準の最初の行を `ratchet.json` に置く |
| `agents/worker.md`・`contracts/data/review-criteria.json`・`criteria_decide.py`・`fixer.py` | copy-dup の指摘を受けた worker と cross-review の修正担当に、README の直し方の決まりを読む指示を渡す（決定 7） |
| `checks/README.md`・`checks/children.json` の `summary` | 実装の PR の中で行える子の表の変更とその条件（決定 6）を持つ。README は、copy-dup の指摘の直し方の決まりの正本も持つ（決定 7） |

```mermaid
graph TD
    X[X0: パッケージを持つ全ての子から読める] --> M[ndf.safe_read]
    A[adapters・core<br/>3 ファイル] --> M
    D[domains<br/>13 ファイル] --> M
    P[progress<br/>1 ファイル] --> M
```

## 子の表の変更

設計の承認の後、実装の PR が次の 1 行のとおりに `children.json` を直す。

| 記号か表 | 項目 | 変更の前 | 変更の後 |
| --- | --- | --- | --- |
| X0 | `packages` | `ndf.child_command`・`ndf.cli`・`ndf.core.canonical_digest`・`ndf.identity` | 上の 4 つに `ndf.safe_read` を足す |

`closed`（子の中身を入れ終えた印。真にした子は偽へ戻さない）は真のままにする（決定 1）。ほかの行・`needs`・`order`・`lane` は変えない。

## 入出力のコントラクト

`safe_read` の 2 つの関数が、渡されたパスごとに返すものを次の表に決める。表は既定（`follow_links` が偽）の振る舞いで、最後の要素のリンクを拒否する。リンクをたどる例外は表の後に書く。`dir_fd` を渡すと、パスはそのディレクトリの中の名前になる。

| 渡すもの | `open_regular` | `read_regular` |
| --- | --- | --- |
| 通常のファイル | 読み取りの記述子 | 中身と、開いた記述子の状態（`fstat` の結果。取得の時点は下の「状態を取る時点」） |
| 最後の要素がシンボリックリンク（既定） | `OSError`（`errno` は `ELOOP`） | `None`（読めない） |
| FIFO・ディレクトリ・デバイス | `OSError`（`errno` は `EINVAL`。記述子は閉じてから送出する） | `None` |
| 無い | `FileNotFoundError` | `None` |
| 開けない（権限など） | その `OSError` | `None` |

- 書き込む側のプロセスがいない FIFO を渡しても、開く時点で待たない（`O_NONBLOCK`）。開いた記述子で種類を確かめるので、確かめた後にパスを差し替えられても読むのは確かめた実体である
- 親のディレクトリのリンクは、この関数ではたどらない保証を持たない（`O_NOFOLLOW` は最後の要素にだけ効く）。親をたどらせない呼び出し元は、今までどおり自分で親を開いて `dir_fd` を渡す

### 状態を取る時点

`read_regular` が返す状態は、読み取りの前に、読むのと同じ記述子で `fstat` して取る。読み取りの後に取り直した状態は返さない。

今の呼び出し元はこの時点を前提にしている。`domains/entry/legacy.py` の `_read_nofollow` は、読む前に取った状態を返す。`domains/entry/place.py` は、その状態とシェル設定のファイルへ追記する直前の状態を照合し、読んだ後に別の手で書き換えられていれば追記しない。読み取り後の状態を返すと、照合に使う状態と読んだ中身が別の版から来ることがあり、この同時編集の検出が効かなくなる。

読み取りの前後で状態を照合している呼び出し元は、その照合を自分の側に残す。`adapters/launch_candidates.py` の `_read_opened_regular` は、読む前と後の状態（デバイス番号・inode 番号・大きさ・更新時刻）が違えば読み取りを失敗にする。この呼び出し元は `open_regular` を使い、記述子を自分で保持して前後の照合を続ける。

### リンクをたどる例外（`follow_links`）

既定では最後の要素のリンクを拒否する。承認候補の掃除で反映先の内容を照合するときだけ、呼び出し元は `follow_links` を真にして既存のリンクをたどる。どちらの場合も FIFO で待たず、開いた記述子で通常のファイルと確かめてから読む（FIFO・ディレクトリ・デバイスは表のとおり `EINVAL`）。

- **反映先とは**: 起動の承認（`adapters/launch_approval.py`）で、承認の候補（`candidate.json`）を反映する先の、利用者の worktree の中のファイルである。候補のディレクトリの `source.json` の `target` にパスがある
- **たどる理由**: 掃除は、反映先の今の中身のハッシュを、候補を作った時のハッシュと照合する。そして、反映先が変わった候補を片付ける（`launch_approval._moved_target`）。利用者の worktree では、反映先そのものや親のディレクトリが利用者の置いたリンクであることがある。リンクを拒否すると反映先の今の中身を照合できず、反映先を変えた候補を片付けられない。今のコードも、反映先だけはリンクをたどって読む（`regular_version(..., strict=False)`）
- **候補の側は今の契約のまま**: 候補のディレクトリの中の項目（`candidate.json`・`source.json` など）は、今までどおり、親のディレクトリもファイルもリンクをたどらずに開く。親は呼び出し元が `O_NOFOLLOW` で開いて `dir_fd` で渡し、ファイルは既定の `open_regular` で開く。読み取りの前後の状態の照合も、上のとおり呼び出し元に残す
- `follow_links` を真にしてよい呼び出し元は、反映先を読むこの 1 か所だけである。偽のときだけが「リンクをたどらない」の保証である

引数の名前・型・返り値の型は詳細設計が決める。この節で決めるのは、上の表の振る舞い、状態を取る時点、リンクをたどる例外の範囲である。

## 処理の流れ

copy-dup の指摘を受けた側（worker・cross-review の修正担当）は、本体が同じでも、呼び出し契約と副作用を確かめてから、共有できる処理だけをまとめる。`copy-dup-body` は、デコレータ・型注釈・docstring・名前を除いて本体を比べる（決定 4）。そのため、本体が一致しても、関数として同じ振る舞いだとは限らない。たとえば、片方だけが `functools.cache` で結果を覚える、片方だけがデコレータで一覧に登録される、型注釈が呼び出し元への約束になっている、といった違いが残りうる。直す側は次の順に直し方を選ぶ。`copy-dup-body` の指摘は、図の「呼び出し契約と副作用を比べる」から始まる。

```mermaid
graph TD
    A[copy-dup が<br/>同名の関数を指摘] --> B{同名の関数の<br/>本体を比べて同じか}
    B -->|違う| D[名前を変えて分ける]
    B -->|同じ| H{呼び出し契約と副作用を比べる<br/>デコレータ・型注釈・既定値}
    A2[copy-dup-body が<br/>本体の同じ組を指摘] --> H
    H -->|同じ| C[関数ごと共通の関数へまとめる]
    H -->|違う| C2[同じ本体の処理だけを共通の関数へ移し<br/>デコレータなどの違いは各関数に残す]
    C --> E{共通の関数を読むと<br/>child-deps が落ちるか}
    C2 --> E
    E -->|落ちる| F[needs を足す<br/>実装の PR の中で]
    E -->|落ちない| G[そのまま呼ぶ]
```

呼び出し契約と副作用で比べるのは、デコレータ（キャッシュ・登録・再試行など）、引数と返り値の型注釈、引数の既定値である。違いがあれば、関数そのものは別々に残し、本体の処理だけを共通の関数へ移して各関数から呼ぶ。

## 決定の記録

### 決定 1: コピーを 1 か所に寄せるため、共有モジュールを X0 の新しいモジュール `ndf.safe_read` に置く

- 質問: どの子からも読める子のうち、どこに共有の読み取りを置くか
- 選んだ案: X0 の `packages` に `ndf.safe_read` を足し、`ndf/safe_read.py` を新設する。X0 は `closed` のまま、`packages` の 1 項目だけを足す
- 理由: X0 は、パッケージを持つ 38 の子すべてから、追補に頼らず `needs` の閉包だけで読める唯一の子である（X0 自身を除く 37 の子の閉包に入る。「今の姿」の表）。標準ライブラリだけを読むモジュールを置けば、どの子の呼び出し元も表を変えずに読める。X0 が既に持つ `ndf.core.canonical_digest`（正規化した JSON の SHA-256）のように、依存を持たない小さな共有の部品を置く前例がある
- 採らなかった案: D1 の `ndf.contracts` に置く（表を変えずに置ける。ただし、X0・X1・T1・AD2 の 4 つの子は、D1 を `needs` の閉包に持たず、追補 `A+` の閉包を通してだけ読める。追補が外れると読めなくなる。契約の表とスキーマの層に、ファイルを読む部品を足すことになる）
- 採らなかった案: T1（`ndf/values.py` など）に置く（D1 とその先の子から読めず、D1 の `worker_paths` 側のコピーを寄せられない。D1 の `needs` に T1 を足すと表の変更が大きい）
- 採らなかった案: `ndf.identity` に足す（674 行で、プラグインの根と状態の保存先を求めるモジュール。読み取りの部品とは責務が違う）
- 採らなかった案: 追補 X0+ に置く（X0+ を `needs` に持たない子から読めず、どの子からも読める 1 か所にならない）
- 代償: `children.json` の X0 の行が変わる。この設計が「子の表の変更」を書き、承認の後に実装の PR が直す今の手順をこの 1 回は通る。この表は直近 90 日に 178 回変わっている（2026-12-10、このブランチの基点 81c61cda0 で `git log --oneline --since=90.days -- plugins/ndf/src/ndf/checks/children.json` の行数。うちマージのコミットは 53 回）。そのため、同じファイルを触る別の変更との衝突は、1 行の追加に留めて解く。なお、要求仕様書の 166 回は、同じコマンドを同じ日の `origin/main` の 1e80c9399 で数えた値である（数え直して一致を確かめた）。数えたコミットの時点だけが違い、その間に表を変えるコミットが 12 回入った。Issue の 147 回は、起票した 2026-12-05 に数えた値である
- 作り方: 自前で作る・標準に倣う
- 比べた候補: STD1 / STD2 / LIB1 / LIB2 / PRD3
- 根拠: Value 11「同じ規則・定数・処理は 1 か所にまとまり、ほかはそこを参照する」・Value 9「責務の分かれた設計で作られる」（MVV バージョン 11）。STD1

### 決定 2: 呼び出し元ごとの失敗の返し方を保つため、開く関数 `open_regular` と、読んで返す関数 `read_regular` の 2 つにする

- 質問: 共有の関数を 1 つにするか、複数にするか
- 選んだ案: 安全に開く処理（`O_NOFOLLOW`・`O_NONBLOCK`・`O_CLOEXEC`・通常のファイルの確認）は `open_regular` だけが持つ。`read_regular` は `open_regular` を呼び、中身と状態を返し、読めなければ `None` を返す。次の呼び出し元は `open_regular` を使う

  | 呼び出し元の形 | 呼び出し元 |
  | --- | --- |
  | 例外の種類を使い分ける（リンクだけ別扱いする） | `account_dir`・`recover` |
  | 例外の種類を使い分ける（権限の失敗を別扱いする） | `account_files` |
  | 記述子を保持する | `account_sync`・`launch_candidates` |
  | 一部だけ読む | `places`・`issues_ask`・`lint_secret` |

- 理由: 17 ファイルの失敗の返し方は、`None`・理由の文・独自の例外とばらばらで、既存のテストがそれを固定している。1 つの関数が `None` だけを返すと、`ELOOP` と無いこととを区別する呼び出し元が情報を失う。開く処理を 1 つの関数に閉じれば、安全上の 3 点は `open_regular` を直すだけで揃う
- 採らなかった案: `read_regular` だけの 1 関数にする（記述子を保持する・一部だけ読む・失敗の種類を区別する呼び出し元が自分で開き直すことになり、`O_NOFOLLOW` のコピーが残る）
- 採らなかった案: 例外の型を足す（`NotRegular` など。`errno` で足りる。呼び出し元が `except OSError` で受ける形を変えずに済む）
- 代償: 関数が 2 つになるので、詳細設計を別ファイルに書く。`read_regular` は読み取りの途中の I/O の失敗も「読めない」にまとめる。そのため、これまで例外を送出していた呼び出し元は `open_regular` に残し、挙動を変えない（割り当ての規則は「テスト設計」の後の契約の表にある）
- 作り方: 自前で作る
- 比べた候補: LIB1 / LIB2 / PRD3
- 根拠: Value 9「1 つのモジュール・クラス・関数が 1 つの責務を持ち」・Value 11「重複と冗長が無い」（MVV バージョン 11）。LIB1

### 決定 3: 改名で隠した重複を数えるため、本体を比べる規則 `copy-dup-body` を `copy-dup` と別に足す

- 質問: 名前を変えただけのコピーを、どの規則で数えるか
- 選んだ案: 新しい規則 `copy-dup-body` を足す。この規則は、コピーの数を数える。最上位の関数を、本体を正規化した値で組にまとめる。2 つ以上のファイルにあり名前が 2 種類以上ある組について、組の関数の数から 1 を引いた数を件数にする（組の 1 つ目を元とし、残りの 1 本ごとに指摘を 1 件出す）。ラチェットの基準は、規則ごとに別の行（`ratchet.json` の `rules.copy-dup-body`）を持つ。名前だけを数える `copy-dup` は変えない
- 集計の単位をコピーの本数にする理由: 1 組 1 件と数えると、名前が初めて分かれたときにしか件数が増えない。既に数えている組へ同じ本体を別のファイルから足しても件数が変わらず、ラチェットがコピーの追加を見逃す。本数で数えれば、次のどの変更でも件数が増える

  | 変更 | `copy-dup`（名前ごとに 1 件） | `copy-dup-body`（組の本数 − 1） |
  | --- | --- | --- |
  | 同名の 2 本のうち 1 本を改名する | 1 件減る | 0 → 1 件（1 件増える） |
  | 同名の 3 本のうち 1 本を改名する | 変わらない（同名の 2 本が残る） | 0 → 2 件（2 件増える） |
  | 同名の 3 本のうち 2 本をそれぞれ別の名前へ改名する | 1 件減る | 0 → 2 件（2 件増える） |
  | 名前の分かれた既存の組へ、別の名前のコピーを足す | 変わらない | 1 件増える |

  どの改名でも、改名したコピーは `copy-dup-body` の件数に残る。既に名前の分かれた組の中での改名は、`copy-dup-body` の件数を変えない。ラチェットは規則ごとに基準と比べるので、`copy-dup-body` の基準を超える変更は、`copy-dup` が減っても落ちる
- 理由: 名前の違う同じ本体を `copy-dup` の件数に混ぜると、今の 640 件の基準を上回り、基準を上げる経路が無いために導入の PR が落ちる。別の規則にすれば、導入時の件数を新しい行の最初の値にでき、既に `banned-word-migrating` が同じ形で別の行を持つ（`checks/run.py` の `RATCHETED`）。名前を変えて隠すと `copy-dup-body` の件数が増える（上の表）ので、改名では通らない。試算では、`plugins/ndf/src/ndf/` の最上位の関数のうち、2 つ以上のファイルにあり名前が 2 種類以上ある同じ本体は 34 組あった（本体の構文木のノードが 20 以上のもの。2026-12-10 の試算。本数で数えた件数は実装で測る）
- 採らなかった案: `copy-dup` に本体の一致を足し、基準を上げる（基準を上げる経路は無く、ラチェットの目的を損なう）
- 採らなかった案: 導入の前に 34 組をすべて共通にする（要求仕様の範囲外で、この変更の PR が大きくなりすぎる）
- 採らなかった案: 名前の一致をやめ、本体の一致だけにする（同名で本体が違う関数の衝突を、改名で分ける今の手順が成り立たなくなる。要求仕様の目的は改名を無くすことでなく、中身が同じなら共通にすることである）
- 代償: 規則が 1 つ増え、基準の行も 1 つ増える。基準の最初の値は、実装で測った件数を `ratchet.json` に足す（新しい規則の最初の行であり、基準を上げる経路ではない）。`copy-dup` の基準は、寄せて減った分だけ `ndf check --write-spec` で下げる
- 作り方: 自前で作る・標準に倣う
- 比べた候補: LIB3 / LIB4 / LIB5 / PRD1 / PRD2 / STD3
- 根拠: Value 11「重複と冗長が無い」・Value 3「同じ手順は毎回同じ結果になる」・Value 10「使い続けても、読みやすく直しやすい」（MVV バージョン 11）。LIB3・PRD1

### 決定 4: 名前の付け替えだけを同じと見なすため、本体の比較は構文木のうち関数の名前・docstring・型注釈・局所の名前を除いて行う

- 質問: 「本体が同じ」をどこまで広く見るか
- 選んだ案: 関数の構文木から、関数の名前・docstring・引数と返り値の型注釈・デコレータを除き、引数と局所変数の名前を下の規則で記号へ置き換える。残りの構文木が一致すれば同じ本体とする。本体の構文木のノードの数が `rules.json` の `copy_dup.min_body_nodes`（初期値 20）に満たない関数は比べない

  名前の置き換えは、名前の文字ではなく、その名前がどの束縛を指すかで決める。参照の出現順だけで置き換えると、引数を逆の順で使う別の処理（`a - b` と `b - a`）が同じに見えるためである。

  | 名前の種類 | 置き換え |
  | --- | --- |
  | 関数の引数 | 宣言上の位置で決まる記号にする。位置は、位置専用・通常・`*args`・キーワード専用・`**kwargs` の順に数える。本体で使う順序には左右されない |
  | 関数の中で束縛する局所名（代入・`for`・`with ... as`・`except ... as`・`import`・内側の `def` と `class` の名前） | 本体を先頭から読んで、最初に束縛された順に記号にする |
  | 引数や局所名を関数として呼ぶ名前（`f(x)` の `f` が引数か局所名） | 上の 2 行と同じ記号にする。呼ぶ形かどうかでなく、どの束縛を指すかで決める |
  | 内側のスコープ（内側の `def`・`lambda`・内包表記） | 内側のスコープごとに、上の規則を入れ子に当てる。内側から外側の名前を参照する場合は、外側の記号を使う |
  | `global`・`nonlocal` を宣言した名前、関数の中で束縛しない名前（モジュールの関数・組み込み・インポート済みの名前） | 置き換えずに残す。呼ぶ関数の名前・属性の名前・定数・演算も残す |
- 理由: 名前の変更で隠れるのは、関数名と局所の名前の違いである。呼ぶ先や定数まで無視すると、別の処理を同じと見なす。試算（2026-12-10）では、節が 20 以上のとき 34 組、40 以上のとき 6 組だった。20 未満には `_never`・`_no_revoke` のような 1〜2 文の関数が混ざり、偶然の一致が増える。20 以上で、`_read_json`・`_replace_text`・`_sha256` のように実際にコピーされた本体が拾える
- 採らなかった案: 構文木が完全に一致するものだけを同じとする（局所の名前を 1 つ変えれば隠れ、改名で通す直し方が変数名の改名に移るだけである）
- 採らなかった案: 閾値を 40 にする（6 組に絞れるが、`_sha256` のような短い本体のコピーが残る）
- 採らなかった案: トークン列の類似度で見る（近いが同じでない本体を拾うが、閾値の根拠が示せず、`ndf check` が毎回同じ結果を返す保証が弱くなる）
- 代償: 同じ処理を少しだけ書き換えたコピー（呼ぶ先を変えた・ノードを 1 つ足した）は拾えない。拾えるのは、機械的に名前を付け替えたコピーである。`min_body_nodes` の値は、実装で数え直して決める
- 作り方: 自前で作る
- 比べた候補: LIB3 / LIB4 / PRD1 / STD3
- 根拠: Value 11「重複と冗長が無い」・Value 3「同じ手順は毎回同じ結果になる」（MVV バージョン 11）。STD3

### 決定 5: 所有者の検査と一体の読み取りを守るため、`contracts/worker_paths.py` は寄せずに残す

- 質問: 通常のファイルの中身を読む 18 ファイルのうち、`contracts/worker_paths.py` も寄せるか
- 選んだ案: 寄せない。この 1 ファイルは受け入れ条件 2 の例外として、設計書に理由を残す
- 理由: `read_bytes` は、開いた記述子の種類を `EntryUnsafe` の種類名（`symlink`・`fifo`・ディレクトリなど）で返す。呼び出し元の指定があれば、所有者・グループの書き込み・拡張 ACL を同じ記述子で確かめる。`open_regular` の失敗は `errno` だけで種類名を持たないので、寄せると既存の失敗の種類（`EntryUnsafe` と `EntryUnreadable`）が変わる。作業ディレクトリ配下の読み書きの契約として持つ検査と切り離せない
- 採らなかった案: `open_regular` を使い、種類名を `fstat` で付け直す（開いた後の確認が二重になり、`EntryUnsafe` の種類名の付け方が 2 か所に分かれる）
- 代償: `O_NOFOLLOW | O_NONBLOCK` の開き方のコピーが 1 か所残る。コピーは D1 の中の 1 関数（`_open_file`）で、種類名の返し方を変えるときに同時に見直す
- 根拠: Value 9「責務の分かれた設計で作られる」・Value 7「直す場所が現象の場所と違うときは、共通の層へ寄せてから設計される」（MVV バージョン 11）

### 決定 6: 設計が実装を止めないため、子の表の `needs` の追加だけを、実装の PR の中で行ってよい

- 質問: 設計の承認を取り直さずに実装の中で行ってよい子の表の変更を、どこまでにするか（要求仕様の未決 4）
- 選んだ案: 次の条件をすべて満たす変更だけを、実装の PR の中で行ってよい
  1. 既にある子の `needs` へ、既にある子の記号を足す（消さない・差し替えない）
  2. `ndf check` の `child-deps` が、足した後に違反を出さない。見るのは、読む先が `needs` の閉包にあること（IG1）、順番とレーン（IG2）、`needs` の輪（循環）である
  3. 足したことと理由（どの関数を共通にするためか）を PR の本文に書く
  4. レビューが `children.json` の差分を、本文に書いた行と 1 行ずつ突き合わせる

  子を足す・消す、`packages`・`tables`・`closed`・`order`・`lane` の変更は、今までどおり設計書の「子の表の変更」を経る。決まりは `checks/README.md` の「子の表の規則」に書き、`children.json` の `summary` にも要点を足す
- 理由: `needs` の追加は、依存の向きの検査（child-deps）が機械で見られる。順番とレーンを変えない追加は、他の子の流れに影響しない。足せる範囲を `needs` の追加に絞れば、構造そのもの（子の数・順序・オーナーの範囲）を変える判断は設計の承認に残る
- 採らなかった案: 足す先を X0 などの共通の層に限る（機械で見分ける材料が無く、レビューが「共通の層」を判断することになる。child-deps が見る条件で足りる）
- 採らなかった案: 足す数に上限を置く（上限の根拠が示せない。条件 (2) が逸脱を止める）
- 採らなかった案: `packages` の追加も許す（追加で別の子のモジュールのオーナーが変わり、読める範囲が静かに変わる。この設計では X0 への追加を設計の承認で行う）
- 代償: 承認を待たずに依存が増えうる。歯止めは child-deps の検査と、レビューの突き合わせである
- 根拠: Value 5「速く届く」・Value 7「不具合が根本原因から直される」（MVV バージョン 11）

### 決定 7: 指摘を受けた側が改名で通さないよう、直し方の決まりを README の 1 か所に置き、worker と修正担当の手順から読ませる

- 質問: copy-dup の指摘を受けた worker と cross-review の修正担当に、どこで直し方を渡すか
- 選んだ案: 決まりの本文は `checks/README.md` の「コピーで生まれた重複の規則」の 1 か所だけに書く。決まりの中身は「同名の関数は本体を比べ、同じなら呼び出し契約と副作用を比べたうえで共有できる処理を共通の関数にまとめ、違うときだけ名前を変えて分ける。`copy-dup-body` の指摘も同じ手順で直す。共通にするために子の表の `needs` を足すのは実装の PR の中でよい（条件は子の表の規則）」である（手順の図は「処理の流れ」）。残りの 2 経路には、決まりの本文を写さず、読む指示だけを置く
  1. `agents/worker.md` の守る規則に、「`copy-dup`・`copy-dup-body` の指摘を直す前に、`plugins/ndf/src/ndf/checks/README.md` の『コピーで生まれた重複の規則』を読み、その手順で直す」を足す
  2. 修正担当への指示。`contracts/data/review-criteria.json` に、上と同じ読む指示の項目を足す。`criteria_decide.py` がその項目を `fixer.py` の指示へ足す（テストを `run` が打つ旨の項目 `fixer_tests_by_run` と同じ形）
- 理由: 指摘を受けた側は、worker は agent の定義、修正担当は組み立てられた指示を読む。どちらにも、指摘を受けたときに読む節を名指しで置かなければ、決まりを読まずに改名で通す直し方が続く。読む指示が直す前の手順に入るので、受け入れ条件 9 の「読む手順に決まりがある」を満たす。本文を 1 か所に置くので、決まりを改訂しても worker と修正担当が同じ版を読む（Value 11「文書も正本が 1 か所にあり、写さずに指す」）。修正担当への指示は `review-criteria.json` の項目から組むので、毎回同じ文が渡る（Value 3「同じ手順は毎回同じ結果になる」）
- 採らなかった案: worker.md と `review-criteria.json` の項目にも決まりの本文を写す（読む指示を飛ばされても本文が目に入る。ただし、改訂のたびに 3 か所を揃える必要があり、ずれると worker と修正担当が違う直し方を利用者の PR に当てる。Value 11 に反する）
- 採らなかった案: `copy-dup` の指摘の文（`ndf check` の出力）へ足す（指摘の文を照合する既存のテストが多く、直すテストが増える。指摘を受けた側が必ず読む手順を置く場所を優先した。`copy-dup-body` の指摘の文は新しく作るので、共通にするとよい旨を含める）
- 採らなかった案: 専用の Skill を新設する（既存の手順に 1 項目を足せば足りる。Skill の数を増やさない）
- 代償: worker と修正担当は、指摘を受けるたびに README の節を 1 回読む。読む量は 1 節で、決まりの本文を写した場合と比べて増えるのはファイルを開く 1 回だけである
- 根拠: Value 3「同じ手順は毎回同じ結果になる」・Value 11「重複と冗長が無い」（MVV バージョン 11）

## 影響と危険

- **働く範囲**: `plugins/ndf/` の NDF のコードと、そのコードに対する検査・手順である。NDF を使う利用先のリポジトリでは、コードの内部だけが変わり、利用者が打つコマンド・設定・保存するファイルは変わらない
- **プロジェクトごとに違うもの**: 無し。`min_body_nodes` と基準は NDF 自身の検査（このリポジトリで `ndf check` が `plugins/ndf/` に当てる）の値で、利用先の設定ではない
- **当たるモード**: `standard`。NDF の開発の工程（`development-workflow`）が変更の種類ごとに決める進め方の 1 つで、要求・設計・詳細設計・テスト駆動の実装をすべて通る。この変更は複数のモジュールにまたがるので `standard` に当たる
- **壊れうる箇所 1（失敗の返し方）**: 17 ファイルは、読めなかったときの返し方が違う。寄せると返し方が変わりうるので、呼び出し元ごとに既存のテストで固定する。失敗の返し方を持つ関数だけを替え、呼び出し元の外には出さない
- **壊れうる箇所 2（FIFO で止まる 6 ファイル）**: 対象は `lint_secret`・`key_helper`・`account_dir`・`places`・`issues_ask`・`recover` である。寄せると FIFO で止まらず「読めない」になる。止まる挙動に依存するテストが無いことは、実装で既存のテストを通して確かめる
- **壊れうる箇所 3（`copy-dup-body` の初回の件数）**: 導入の PR では、最初の基準の値を測った件数にそろえる。実装の途中で寄せたコピーは件数から外れるので、寄せた後に測り直す
- **壊れうる箇所 4（衝突）**: `domains/relay/*`・`domains/records/*` と `children.json` を触る別のレーン・別の変更とは同じファイルで衝突しうる。`children.json` は 1 行の追加に留める。ほかは該当の関数だけを替える
- **壊れうる箇所 5（秘密・認証の設定を読む箇所）**: 秘密や認証の設定のファイルを読む箇所がある。`lint_secret`（HMAC のキー）・`key_helper`・`account_*`（アカウントの設定）・`issues_ask`（拒否のキー）である。寄せても、読める対象は増えない。所有者・モード・リンク数・実体の一致の確認は呼び出し元に残し、変えるのは開く処理（リンクをたどらない・FIFO で待たない・通常のファイルだけ）だけである。保証は強まる側にしか動かない
- **人の承認（共通原則 C1「秘密（トークン・キー・認証情報）に触れる」）**: 上の読み取りの経路を変えることは、NDF の共通原則で必ず人の承認が要る操作 C1 に当たる。新しい承認の工程は足さず、既存の承認ゲートで人が見る。自動の承認（MVV の判定で承認ゲートを通す進め方）では通さない
  - 設計承認ゲート: 承認資料に、変える読み取りの経路（上に挙げた呼び出し元と、それぞれが読むキー・認証情報のファイル）と、呼び出し元に残す検査（所有者・モード・リンク数・実体の一致）を載せ、人の承認を得る
  - リリース承認ゲート: 実装の PR の承認資料に、同じ経路の差分と、残した検査を守る既存のテストが通ったことを載せ、人の承認を得る
- **書きかけの文書**: `issues/5233/requirements.md` はこの設計と同じ差分に載る。設計のレビューで、受け入れ条件 7 に判定の対象・規則名・落ちる条件を書き足した（元の条件は取り消し線で残した）。ほかの内容は変えない

### 代表のリポジトリでの振る舞い

| 代表のリポジトリ | 設定の要点 | 直した後に起きること | この種類で扱えなくなること |
| --- | --- | --- | --- |
| Web サービス | 運用・リリースの形・テストのツール・CI は設定で選ぶ | NDF のコードの内部の重複が減り、ファイルを読む処理の失敗の返し方は呼び出し元ごとに今のまま。利用先の設定は読まれ方が変わらない | 無し |
| モバイルアプリ | 同上 | 同上 | 無し |
| 業務文書だけ | 同上 | 同上 | 無し |

### このリポジトリだけの事情

| 値 | 置く所 | 持つ Issue |
| --- | --- | --- |
| `copy-dup-body` のラチェットの基準（最初の行） | `plugins/ndf/src/ndf/checks/ratchet.json` | #5233 |
| `copy-dup` のラチェットの基準（寄せて減った分だけ下げる） | `plugins/ndf/src/ndf/checks/ratchet.json` | #5233 |

## テスト設計

| 受け入れ条件 | どの振る舞いで縛るか | どう壊したら落ちるべきか |
| --- | --- | --- |
| 1 | `ndf check` の child-deps が、`ndf.safe_read` を読む 17 ファイルと X0 の行について違反を出さない | モジュールを X0 の `packages` に足さないと、オーナーの子が無いとして落ちる |
| 2 | レビューが、分類の表のとおり、自分で読み取りの処理を持つ（`O_NOFOLLOW` と `S_ISREG` と読み取りを持つ）のが `safe_read` と `worker_paths` だけであることを `git grep` で確かめる（要求仕様の検証手段のとおり手動） | コピーが残ればレビューで見つかる |
| 3 | リンクを渡すと、`open_regular` は `ELOOP` の `OSError`、`read_regular` は `None`。リンク先の中身は返らない | `O_NOFOLLOW` を外すとリンク先を読み、落ちる |
| 4 | 2 つのテストで確かめ、どちらも実時間の待ちと子のプロセスを使わない。(a) `os.open` を差し替えて渡されたフラグを捕まえ、`O_NONBLOCK` と `O_NOFOLLOW` が含まれることを確かめる。(b) 書き込む側の端を先に開いた FIFO（`os.mkfifo` の後、同じプロセスで `O_RDWR` などで開いておく）を渡すと、すぐに `EINVAL` の `OSError`（`read_regular` は `None`）になり、開いた記述子を閉じる（開いている記述子の数が呼ぶ前と同じ） | `O_NONBLOCK` を外すと (a) が落ちる。種類の確認を外すか、送出の前に閉じないと (b) が落ちる |
| 5 | 通常のファイルを渡すと、`read_regular` は中身と状態を返し、`open_regular` は読める記述子を返す | 種類の確認を外し、ディレクトリを通すと落ちる（ディレクトリで `EINVAL`）。確認の順序を誤り、中身を返さなければ落ちる |
| 6 | 寄せた 17 ファイルの既存のテストが、変更の前と同じく通る | 呼び出し元の失敗の返し方（`None`・例外の種類・理由の文）を変えると、その呼び出し元のテストが落ちる |
| 7 | ノードが `min_body_nodes` 以上で、本体が同じで名前だけが違う 2 つの最上位の関数を別のファイルに置くと、`copy-dup-body` が 1 件出る。局所変数名・docstring・型注釈だけが違う組も同じ。名前の分かれた既存の組へ別の名前のコピーを足すと 1 件増える。同名の 3 本のうち 1 本を改名すると 2 件増える。CLI の検証（子のプロセスを起動せず、`ndf check` の入口の関数を同じプロセスで呼ぶ）では、基準の行を持つ `ratchet.json` の下で、このコピーを足した差分を検査すると、`copy-dup-body` の指摘が出て、ラチェットが基準を超えたとして失敗を返す | 名前を比べる実装に戻すと出ず、落ちる。局所の名前を比べに含めると、局所名を変えた組が出ず落ちる。1 組 1 件で数えると、既存の組への追加と 3 本の改名で件数が増えず落ちる |
| 7（区別） | 引数の名前を付け替えただけの組（`def f(a, b): return a - b` と `def g(x, y): return x - y` の形）は同じ本体として数える。引数を逆の順で使う組（`def f(a, b): return a - b` と `def g(a, b): return b - a` の形）は数えない。テストでは、どちらの組も本体のノードが `min_body_nodes` 以上になるよう、同じ前後の処理を足して書く | 参照の出現順だけで名前を置き換えると、逆の順で使う組が同じになり落ちる |
| 8 | 本体が違う同名の関数の組は `copy-dup-body` に出ない（`copy-dup` が名前で数える）。片方を別の名前に変えた後も、`copy-dup-body` の件数は増えない（本体が違うので組にならない） | 本体の一致を見ずに名前の違いだけで数えると、本体が違う組が出て落ちる |
| 9 | 修正担当への指示を組む関数の出力に、表の新しい項目が入る（項目の文面は照合しない） | 項目を表から外す・指示へ足さないと、指示に入らず落ちる |
| 10・11 | レビューが README の「子の表の規則」を読んで確かめる。子の表の既存の規則（child-deps のテスト）が通る | 子を足す・消す・`closed`・`order`・`lane` を実装の中で許す書き方にすると、レビューで見つかる |
| 12 | `ndf check` 全体（ラチェット）が、`copy-dup`・`copy-dup-body` の両方で基準以下の件数で通る | 寄せずに基準だけを下げる・`copy-dup-body` の基準を実測より小さくすると落ちる |

詳細設計は、別ファイル `issues/5233/design-detail.md` に書く。新設する関数が 2 つ（`open_regular`・`read_regular`）あるためである。このファイルはまだ無い。この設計書のレビューの指摘を直した後に、同じ設計 PR へ足し、設計承認ゲートで設計書とまとめて見る（`design` の Skill の「詳細設計を書く」の順序）。

詳細設計は、この設計書で確定させる次の契約に従う。詳細設計が決めるのは、引数の名前・型・返り値の型と、モジュールの中の関数の分け方である。

| 契約 | 内容 |
| --- | --- |
| 記述子の持ち主 | `open_regular` が返した記述子は、呼び出し元が持ち、閉じる。`open_regular` が失敗を送出するときは、開いた記述子を閉じてから送出し、呼び出し元に記述子を渡さない。`read_regular` は開いた記述子を自分で閉じ、呼び出し元に渡さない |
| 状態を取る時点 | 読み取りの前に、読むのと同じ記述子で取る（「入出力のコントラクト」の「状態を取る時点」）。読み取りの前後の照合は呼び出し元に残す |
| 呼び出し元ごとの割り当て | `read_regular` を使うのは、今の関数が「無い・リンク・通常でない・開けない・読む途中の失敗」をすべて同じ「読めない」（`None`）にまとめている呼び出し元だけである。1 つでも区別するか、例外か理由の文を返す呼び出し元は `open_regular` を使い、今の分け方を自分の側に残す。決定 2 の表の 8 ファイルに加え、`domains/records/cli.py`（理由の文を返す）・`domains/records/issues_replace.py`（通常でないと `OSError` を送出する）・`domains/relay/key_helper.py`（`FileNotFoundError` と `ValueError` を送出する）も `open_regular` を使う。ほかの 6 ファイルは、詳細設計でこの規則に照らして割り当てる |

## 設計の結果

| 課題 | 扱い | 統合先 | 触るファイル |
| --- | --- | --- | --- |
| #5233 | 実装する | — | `plugins/ndf/src/ndf/safe_read.py`、`plugins/ndf/tests/test_safe_read.py`、`plugins/ndf/src/ndf/adapters/launch_candidates.py`、`plugins/ndf/src/ndf/core/places.py`、`plugins/ndf/src/ndf/core/route/lint_secret.py`、`plugins/ndf/src/ndf/domains/entry/legacy.py`、`plugins/ndf/src/ndf/domains/records/cli.py`、`plugins/ndf/src/ndf/domains/records/issues_ask.py`、`plugins/ndf/src/ndf/domains/records/issues_files.py`、`plugins/ndf/src/ndf/domains/records/issues_migrate_park.py`、`plugins/ndf/src/ndf/domains/records/issues_quarantine.py`、`plugins/ndf/src/ndf/domains/records/issues_replace.py`、`plugins/ndf/src/ndf/domains/relay/account_dir.py`、`plugins/ndf/src/ndf/domains/relay/account_files.py`、`plugins/ndf/src/ndf/domains/relay/account_relogin.py`、`plugins/ndf/src/ndf/domains/relay/account_sync.py`、`plugins/ndf/src/ndf/domains/relay/key_helper.py`、`plugins/ndf/src/ndf/domains/release/record_share.py`、`plugins/ndf/src/ndf/progress/recover.py`、`plugins/ndf/src/ndf/checks/copy_dup.py`、`plugins/ndf/src/ndf/checks/run.py`、`plugins/ndf/src/ndf/checks/rules.json`、`plugins/ndf/src/ndf/checks/ratchet.json`、`plugins/ndf/src/ndf/checks/children.json`、`plugins/ndf/src/ndf/checks/README.md`、`plugins/ndf/tests/checks/test_copy_dup.py`、`plugins/ndf/agents/worker.md`、`plugins/ndf/contracts/data/review-criteria.json`、`plugins/ndf/src/ndf/domains/crossreview/criteria_decide.py`、`plugins/ndf/src/ndf/domains/crossreview/fixer.py`、`plugins/ndf/tests/domains/crossreview/test_crossreview_criteria.py` |

## 未確認のまま残ること

| 項目 | 内容 |
| --- | --- |
| 寄せる呼び出し元の洗い出し | 分類の表は、`O_NOFOLLOW` を使う 31 ファイルを読んで作った（2026-12-10）。読み取りの箇所の見落としが無いかは、実装で `git grep` を打ち直して確かめる。見つかれば、分類の表の理由とともに寄せる |
| `copy-dup-body` の件数と閾値 | 34 組と閾値 20 は、設計の時点の試算である（本体のノードの数え方が実装と違いうる）。実装で数え直し、最初の基準の値と `min_body_nodes` を実測で決める |
| FIFO で止まる 6 ファイルの既存のテスト | 止まる挙動に依存するテストが無いことは、実装でテストを通して確かめる |

## 外部の調査

| 種類 | 調べるか | 理由 |
| --- | --- | --- |
| 標準・仕様 | 調べる | リンクをたどらない・FIFO で止まらない開き方は、OS の仕様（`open(2)`・`fifo(7)`）が定める。構文木の正規化は Python の `ast` が定める |
| 主要な製品 | 調べる | 重複したコードの検出を、主要な既存の検査器がどう行うかを比べる。ファイルの安全な読み取りは、リポジトリ内の既存の実装（`worker_paths`）と比べる |
| ライブラリとサービス | 調べる | 自前で書く前に、標準ライブラリと既存の検出器で足りるかを決める |

### 標準・仕様

| # | 標準・仕様 | 何を定めているか | 設計への反映 | 出典 |
| --- | --- | --- | --- | --- |
| STD1 | `open(2)`（Linux man-pages）の `O_NOFOLLOW`・`O_NONBLOCK` | `O_NOFOLLOW` は、最後の要素がシンボリックリンクなら `ELOOP` で失敗し、それより前の要素のリンクはたどる。`O_NONBLOCK` は、可能なら非ブロッキングで開き、`open()` も以後の I/O も待たせない。通常のファイルとブロックデバイスには効かない | 決定 1・2。`open_regular` は `O_NOFOLLOW \| O_NONBLOCK` で開き、親のディレクトリのリンクはたどらない保証を持たない（入出力のコントラクト） | https://man7.org/linux/man-pages/man2/open.2.html （2026-12-10） |
| STD2 | `fifo(7)`（Linux man-pages） | FIFO を開くと、通常は相手の端が開かれるまで止まる。非ブロッキングなら、読み取り専用の open は書き込む側がいなくても成功する | 決定 2。止まらないために `O_NONBLOCK` を付け、開いた後に `fstat` で通常のファイルかを確かめる。手元の実測は、`O_RDONLY \| O_NOFOLLOW` だけで FIFO を開くと 3 秒で戻らず、`O_NONBLOCK` を足すと開けた（2026-12-10、`python3` の `subprocess` で 3 秒の上限つき） | https://man7.org/linux/man-pages/man7/fifo.7.html （2026-12-10） |
| STD3 | Python 標準 `ast`（`NodeTransformer`） | 構文木を走査して、ノードを書き換える枠組み | 決定 3・4。局所変数の名前を出現順の記号へ置き換える正規化を `NodeTransformer` で書く | https://docs.python.org/3/library/ast.html （2026-12-10） |

### 主要な製品

| # | 製品 | どう解いているか | 設計への反映 | 出典 |
| --- | --- | --- | --- | --- |
| PRD1 | pylint の `duplicate-code`（R0801） | 複数のファイルにある似た行の並びを検出し、リファクタリングを促す。単位は行の並びで、関数の組ではない | 決定 3・4。`ndf check` の件数は組（関数）単位でラチェットに載せるため、行の並びでなく関数の本体の一致で数える | https://pylint.readthedocs.io/en/stable/user_guide/messages/refactor/duplicate-code.html （2026-12-10） |
| PRD2 | jscpd | コピー＆ペーストの検出器。224 言語を対象に、重複を HTML・JSON などで報告し、閾値を超えると CI を落とす | 決定 3。閾値で落とす形は、ラチェットの基準と同じ発想である。ただし、単位がトークン列で、関数の組と件数が取れない | https://registry.npmjs.org/jscpd/latest （2026-12-10） |
| PRD3 | このリポジトリの `contracts/worker_paths.py`（`read_bytes`・`_open_file`） | 作業ディレクトリを記述子で保持し、`O_NOFOLLOW \| O_NONBLOCK` で開いた記述子の種類・所有者・ACL を確かめて読む | 決定 2・5。開く処理と確認を同じ記述子で行う形を `safe_read` が採る。所有者・ACL の検査は `worker_paths` に残す | `plugins/ndf/src/ndf/contracts/worker_paths.py`（2026-12-10） |

### ライブラリとサービス

| # | 候補 | バージョン | ライセンス | 最後のリリースの日付 | 終了のアナウンス | 要件を満たすか | 出典 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| LIB1 | Python 標準 `os`・`stat`（`os.open`・`os.fstat`・`stat.S_ISREG`） | 3.11 以上（`plugins/ndf/pyproject.toml` の `requires-python`） | PSF | 標準ライブラリ | 無し | 満たす。`O_NOFOLLOW`・`O_NONBLOCK`・記述子の `fstat` を持ち、依存は増えない | https://docs.python.org/3/library/os.html （確認は STD1 の `open(2)` と手元の実行。2026-12-10） |
| LIB2 | Python 標準 `pathlib.Path.read_bytes` | 同上 | PSF | 標準ライブラリ | 無し | 満たさない。`O_NOFOLLOW`・`O_NONBLOCK` を指定できず、リンクをたどる | 標準ライブラリの仕様（2026-12-10） |
| LIB3 | Python 標準 `ast` | 同上 | PSF | 標準ライブラリ | 無し | 満たす。`copy_dup.py` が既に `ast` で最上位の関数を読んでいる。局所名の置き換えは `NodeTransformer` で書ける | `plugins/ndf/src/ndf/checks/copy_dup.py`、STD3（2026-12-10） |
| LIB4 | pylint（`duplicate-code`） | 4.2.0 | GPL-2.0-or-later | 2026-12-09 | 無し | 満たさない。行の並びの類似を検出し、組の件数と位置を `ndf check` の指摘の形で返せない。`ndf check` の依存も増える | https://pypi.org/pypi/pylint/json （2026-12-10） |
| LIB5 | jscpd | 5.4.3 | MIT | 未確認（レジストリの応答から日付を読んでいない） | 無し（応答に非推奨の表示は無い） | 満たさない。トークン列の類似で、関数の組と件数が取れず、Node.js の依存が増える | https://registry.npmjs.org/jscpd/latest （2026-12-10） |

### 確かめられなかったこと

| 対象 | 試した手段 | 結果と理由 |
| --- | --- | --- |
| jscpd の最後のリリースの日付 | `registry.npmjs.org/jscpd/latest` の応答を読んだ | 応答にはバージョン・ライセンス・説明があり、日付の項目は読んでいない。設計の判断（組の単位が合わない）には影響しない |
| `Path.read_bytes` が FIFO で止まること | 試していない | `Path.read_bytes` は `O_NONBLOCK` を付けない `open` を使う。止まるかどうかは未確認で、実測は `os.open` の 2 つの組み合わせだけで行った |

調べた量: 候補 11 件・取得の試み 7 回。
