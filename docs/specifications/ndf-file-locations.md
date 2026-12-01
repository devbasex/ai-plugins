# NDF が作るファイルの保存先: 1 つの表に載せ、1 か所でパスを求め、追跡しないものは作る側が無視させる

## 概要

NDF が作るファイルとフォルダは、すべて保存先の表（`plugins/ndf/contracts/domains/locations.json`）に載る。パスを求める処理は 1 か所で、メインディレクトリに 1 つの保存先は、どの worktree のどのディレクトリから打っても同じパスになる。追跡しないフォルダは NDF が作るときに無視させる。機械だけが読む状態はメインディレクトリの `.ndf/var/` に置き、NDF は `.git/` の下に記録を作らない。

例: linked worktree `.worktrees/feature-x` から `ndf places path ndf-state` を打つと、`<メインディレクトリ>/.ndf/var/state` が返る。同じコマンドをメインディレクトリで打っても同じ値になる。前のバージョンの記録が `.git/ndf/` に残っていれば、この呼び出しで `.ndf/var/` へ移してから返す。

## 用語

用語の定義は用語集（[ndf-workflow](../glossary/ndf-workflow.md)・[ndf-worktree](../glossary/ndf-worktree.md)・[ndf-code-structure](../glossary/ndf-code-structure.md)）にある。保存先・機械の状態のディレクトリ・worktree レジストリ・チェックアウトの保存先を使う。この文書だけで使う呼び名は次のとおりである。

| 呼び名 | 意味 |
| --- | --- |
| cross 系 | cross-review と cross-refactoring |
| 担当 | cross-refactoring の 1 つの工程を受け持って起動される AI の CLI |
| 主 worktree | git ディレクトリと共通ディレクトリが同じ worktree。その最上位をメインディレクトリと呼ぶ |
| 旧位置 | 前のバージョンが記録を書いた `<git の共通ディレクトリ>/ndf/` |

## コンテキスト

| コンテキスト | この仕様で 1 つの意味に決まる語 |
| --- | --- |
| `ndf-workflow` | 保存先・起点・用意する |
| `ndf-worktree` | メインディレクトリ・worktree レジストリ |
| `ndf-code-structure` | チェックアウトの保存先 |

保存先の表はスキーマを持つ共通の形式である。worktree とステートマシンは保存先の名前を渡してパスを受け取り、起点の求め方を持たない。

## 背景

呼び出し元がそれぞれ起点を決めてパスを組んでいたため、次のことが起きていた。

- 同じ保存先が、打った worktree によって別の場所になった。計画の実行ログは linked worktree の下に書かれ、片付けで消えた
- 表に載らない保存先があり、書き込み元・消してよい時点を管理できなかった
- 追跡しない保存先の無視が保存先ごとに違い、NDF が何もしない保存先があった
- 状態の一部が `.git/` の下にあり、`.git` の下への書き込みを拒む Claude Code では、AI の worker が作業ファイルを直接書けなかった

## 対象範囲

保存先の表、パスを求めて用意する処理、追跡しないものの無視、前のバージョンの記録の移し替え、`.cross_refactoring/` の作り直しを扱う。

| 扱わないもの | 扱う Issue |
| --- | --- |
| 引継ぎ文書の保存先（表の行 `ndf-handoff`） | [#4245](https://github.com/devbasex/ai-plugins/issues/4245) |
| 外部サービスへ示すパスのコントラクト（行 `ndf-loop` ほか） | [#4237](https://github.com/devbasex/ai-plugins/issues/4237) |
| 旧位置の目印・10 系の記録・`.worktrees/.ndf/` の片付け | [#4246](https://github.com/devbasex/ai-plugins/issues/4246) |
| `.ndf/worktree.json` の `deps`・`testenv` をブランチの値から読むこと | [#4932](https://github.com/devbasex/ai-plugins/issues/4932) |
| 担当が `git add -f` で入れた作業ファイルを、そのコミットから除くこと | — |

## 仕様

### 構成要素と責務

| 要素 | 責務 |
| --- | --- |
| 保存先の表 `locations.json`・ファイルの一覧 `ndf-files.json` | 保存先の定義。表の行はすべてフォルダで、ファイルは一覧の行が保存先の id と相対パスで持つ |
| `ndf.core.places` | パスを求める（`resolve`・`file_path`）、用意する（`prepare`・`prepare_file`）、メインディレクトリを求める（`main_dir`）、設定を読む位置を返す（`settings_path`） |
| `ndf.place_paths` | 表の列 `path` を読み、起点からの相対パスを返す。`places` を読めない下の層と hook も同じものを呼ぶ |
| `ndf places path` | 手順書の AI と外部のコマンドへパスを返す |
| `ndf.core.legacy_store` | 旧位置の記録を移し、記録が持つ旧位置の絶対パスを読み替える。呼ぶのは `places` を通る処理である |
| 検査 `places`（`ndf check`） | 呼び出し元が自分でパスを求める形を落とす |

### 集約

| 集約 | 書き換えてよいもの | エンティティと値 |
| --- | --- | --- |
| 保存先の定義 | `locations.json`・`ndf-files.json`（人が直し、`ndf check` が形を見る）。パスを求めるのは `ndf.core.places` だけ | 保存先の行（起点・相対パス・追跡するか・環境変数名） |
| 機械の状態のディレクトリ `.ndf/var/` | 作るのは `ndf.core.places`。中のファイルの読み書きは各ドメイン | 状態のディレクトリ・ロックのファイル・レジストリのファイル |

### 常に成り立つ条件

| # | 条件 | 破れるときの扱い |
| --- | --- | --- |
| I1 | メインディレクトリに 1 つの保存先のパスは、どの worktree・サブディレクトリから求めても同じになる | 求められないときは推測のパスを返さず、前提の不足（`precondition`）で止まる |
| I2 | 保存先のパスを求める処理は NDF のコードに 1 か所だけある | 検査 `places` が落とす |
| I3 | NDF は `.git/` の下に記録を作らない。例外は移し替えの作業（旧位置の名前の付け替え、排他のためのロックのファイル、移し替え済みの目印）だけである | 検査 `places` とテストが落とす |
| I4 | 追跡しないフォルダは、作った時点で無視させる仕組みを持つ。既にある `.gitignore` は書き換えない | 無視させられなければ、書く前に止まる |
| I5 | 前のバージョンの記録は、移し先で読めると確かめてから元を消す。確かめる前のコピーは最終の名前を持たない | 一時の名前のコピーを消し、元を残して止まる |
| I6 | 移し替えの前後で、ステートマシンの状態が同じに読める | I5 と同じ |
| I7 | `.cross_refactoring/` の作り直しは `.cross_refactoring/` の中だけに効く | 作り直せなければ担当を起動せずに止まる |

### 保存先の表

起点（列 `root`）は `repo`（今の worktree の根）・`main`（メインディレクトリ）・`state`（状態の保存先）・`config`（Claude Code の設定の保存先）・`env`（環境変数の値）の 5 つである。git の共通ディレクトリを指す起点は無い。

保存先は中身の持ち主で 4 種に分ける（列 `class`）。起点が `state`・`config`・`env` の行と、追跡する成果物の行（`issues` など）は持たない。

| 種 | `class` | 中身 | 起点 |
| --- | --- | --- | --- |
| 設定 | `settings` | 追跡する設定 | `repo`・`main` |
| 作業状態 | `shared` | 人が読む、ブランチをまたぐ作業状態 | `main`（引継ぎ文書の行 `ndf-handoff` は `repo`） |
| 機械 | `machine` | 機械だけが読む状態 | `main` |
| 使い捨て | `scratch` | worktree ごとの使い捨て | `repo` |

列は `class` のほかに次の 3 つがある。

| 列 | 意味 |
| --- | --- |
| `env` | 行を差し替える環境変数。空でない値があれば `root` と `path` より先にその位置を使う |
| `ignored_by` | git の無視を受け持つ親の行。この列を持つ行は中に `.gitignore` を置かない |
| `private` | 真のフォルダは権限を `0700` にする。真は `worktree-trash` だけ（退避した worktree には `.env` などが入りうる） |

主な行は次のとおりである。全行は表そのものを読む。

| 行の id | パス | 起点 | 中身 |
| --- | --- | --- | --- |
| `ndf` | `.ndf/` | `repo` | 追跡する設定 |
| `ndf-main` | `.ndf/` | `main` | メインディレクトリから読む設定と個人設定（`worktree.local.json`） |
| `ndf-tmp` | `.ndf/tmp/` | `repo` | テストの出力と、依存の用意が済んだ目印 `ndf-deps` |
| `ndf-notes` | `.ndf/notes/` | `main` | 承認資料・PR 本文の下書きなどの作業メモ（`<スプリントの名前>/`） |
| `ndf-parallel` | `.ndf/parallel/` | `main` | 計画の記録（`<計画>/`） |
| `backlog-state` | `.ndf/backlog/state/` | `main` | 棚卸しの状態（`NDF_UPKEEP_STATE_DIR`） |
| `ndf-var` | `.ndf/var/` | `main` | 機械の状態のディレクトリ |
| `ndf-state` | `.ndf/var/state/` | `main` | ステートマシンの DB・耐久の記録・開発ループの記録・工程の作業ファイル・バックアップ |
| `ndf-locks` | `.ndf/var/locks/` | `main` | 全 worktree が共有するロック（`main.lock`・`branch-strategy.lock`・`acceptance-<番号>.lock` など） |
| `worktree-trash` | `.ndf/var/worktree-trash/` | `main` | 退避した worktree |
| `release-record` | `.ndf/var/release-record/` | `main` | リリース記録の共有 |
| `cross-work` | `.ndf/var/work/` | `main` | cross 系の作業場所（`NDF_WORKTREE_BASE`） |
| `cross-refactoring` | `.cross_refactoring/` | `repo` | 担当の結果ファイルと進捗 |
| `testenv-evidence` | `.ndf-evidence/` | `repo` | テスト環境の証跡 |
| `worktrees` | `.worktrees/` | `main` | worktree |

`ndf-state`・`ndf-locks`・`worktree-trash`・`release-record`・`cross-work` の `ignored_by` は `ndf-var` である。worktree レジストリは一覧の行 `worktree-registry`（`.ndf/var/worktree-registry.json`）が持つ。

工程の作業ファイル（`state/progress-work/`）は、人が読むものを含むが機械の状態の中に置く。ステートマシンの事象がそのパスを指しており、`state/` の中の相対の位置を保てば移し替えが 1 つの対象で済むためである。人は `ndf places path ndf-state` でパスを受け取る。

### パスを求める

| 起点 | 求め方 |
| --- | --- |
| `repo` | `git rev-parse --show-toplevel` |
| `main` | 主 worktree の最上位（下） |
| `state`・`config` | 状態の保存先・Claude Code の設定の保存先 |
| `env` | 列 `env` の値。無ければ `precondition` |

主 worktree の最上位は次の順に求める。`git worktree list` は使わない（`--separate-git-dir` のリポジトリとサブモジュールでは、先頭が git の管理ディレクトリになる）。

1. `git rev-parse --path-format=absolute --git-dir --git-common-dir --show-toplevel` を打つ。git ディレクトリと共通ディレクトリが同じなら、今の最上位を返す
2. linked worktree では候補を 1 つ作る。共通ディレクトリの名前が `.git` ならその親、違えば共通ディレクトリで `git rev-parse --show-toplevel` が返す値（サブモジュールと、`core.worktree` を設定したリポジトリで返る）
3. 候補で手順 1 のコマンドを打ち、最上位と git ディレクトリと共通ディレクトリが合うときだけ返す

求められないのは、git の外、bare のリポジトリ、`core.worktree` を設定していない `--separate-git-dir` のリポジトリの linked worktree である。最後の場合は Git に主 worktree を知る手段が無く、停止の文が `git config core.worktree <メインディレクトリ>` を案内する。

求めた起点は同じプロセスの中で覚える。git の起動は、メインディレクトリでは 1 回、linked worktree で `main` の保存先を引くと 2 回（サブモジュールと `core.worktree` を設定したリポジトリは 3 回）である。

git を起動できない hook は、`.git` のファイルを読んで同じ定義を求める関数（`ndf.domains.hooks.strict.main_dir_of`）を使う。

### 用意して無視させる

| 行の形 | `prepare`・`prepare_file` が行うこと |
| --- | --- |
| 追跡しないフォルダで `ignored_by` が無い | フォルダを作り、`.gitignore` が無ければ `*` の 1 行を書く |
| `ignored_by` がある | 親を先に用意し、自分はフォルダだけを作る |
| 追跡するフォルダ | フォルダを作るだけ |
| `private` | 上に加えて権限を `0700` にする |
| 環境変数で差し替えた位置 | フォルダを作るだけ。利用者が指定した場所はリポジトリの外や共有の場所のことがある |
| 追跡するフォルダの中の追跡しないファイル | そのフォルダの `.gitignore` に行が無ければ足す。リンクはたどって書かない |

無視の仕組みは、フォルダの中の `*` の `.gitignore` と `.ndf/.gitignore` の行の 2 つだけである。根の `.gitignore` と `info/exclude` は書かない。根の `.gitignore` に書くと、登録より前に切ったブランチで漏れ、利用者のリポジトリに差分が出るためである。`ndf worktree create` は根の `.gitignore` に `.worktrees/` が無くても作る。

`.ndf/worktree.local.json` は利用者が書くファイルで、`ndf worktree init` と、設定のあるリポジトリの `ndf worktree create` が `.ndf/.gitignore` の行を用意する。足せなければ警告して続ける。設定の読みは hook からも呼ばれるので、読むだけにする。

### 片付ける時点

| 作るもの | 片付け |
| --- | --- |
| `.ndf/tmp/ndf-deps` と NDF が置いた `.ndf/tmp/.gitignore` | worktree を外す退避の処理が、退避せずに捨てる。ほかのファイルは退避する。追跡するファイルとリンクの先は消さない |
| `.ndf/notes/<スプリントの名前>/` | スプリントの全工程の記録を終えた後に conductor が消す（手順は `development-workflow` の `references/notes-dir.md`） |
| `.ndf/var/` の記録 | 利用者の `git clean -fdx` で消える。NDF は `-x`・`-X` を付けて打たず、README で知らせる |

依存の用意が済んだ目印は、前の位置（worktree の git ディレクトリの `ndf-deps`）だけがある worktree も「前に用意した」と扱う。前の目印は移さず、依存の用意をやり直す。

### 前のバージョンの記録を移す

移す対象は旧位置の `state/`・`worktree-registry.json`・`worktree-trash/`・`release-record/` で、対象ごとに別々に判定する。`.ndf/var/` の下の行（`ndf-var` と `ignored_by` が `ndf-var` の行）をプロセスで初めて引くときに移す。ステートマシンを開かないコマンドが先に動いても、空のレジストリを作る前に移し替えが済む。

旧位置の `state.lock` の排他を上限（`durable.lock-wait`）まで待って取り、終わるまで持つ。一時・作業用・削除用の名前に触れるのは、この排他を持つプロセスだけである。取れなければ何も消さずに止まる。

```mermaid
flowchart TD
  S[".ndf/var/ の下の行を初めて引く"] --> K["旧 state.lock の排他を取る"]
  K --> Q["残った一時と削除用の名前を消す"]
  Q --> W["state/ の外の対象は<br/>移し元を作業用の名前へ"]
  W --> C["一時の名前へコピー"]
  C --> V{"移し元と中身が同じか"}
  V -->|"違う"| X["コピーを消して止まる"]
  V -->|"同じ"| D["最終の名前へ rename"]
  D --> R["移し元を削除用の名前へ"]
  R --> E["state/ は目印を書き、<br/>削除用の名前を消す"]
```

| 移し元 | 移し先 | 行うこと |
| --- | --- | --- |
| 無い | どちらでも | 何もしない |
| ある | 無い | 移す |
| ある | あり、中身が同じ | 移し元の削除から続ける |
| ある | あり、中身が違う | どちらも変えずに `precondition` で止まり、2 つのパスと合わせる手順を示す |

- `state/` の外の 3 つは、前のバージョンが旧 `state.lock` を取らずに書くので、コピーの前に作業用の名前（`<対象>.moving`）へ切り離す。割り当て表は、前のバージョンが使う `.lock` の排他も持つ。失敗すれば、元の名前が空いていれば戻す
- 名前でファイルを除かない。`state/` の中で NDF が開いて使う SQLite の DB（`progress.sqlite` と `dbos/*.sqlite`）だけを backup API で写し、付随の `-wal`・`-shm`・`-journal` は写さない。シンボリックリンクはリンクのまま写す
- 比べ方は中身である。DB は `quick_check` と定義と全部の行、ファイルは SHA-256、リンクは指す文字列を比べる。サイズや行数だけでは、同じ長さの書き換えと行の更新を見逃す
- 移した `worktree-trash/` は `0700` にする
- 削除の途中で止まると欠けた移し元が残るので、削除用の名前（`<対象>.removing`）へ付け替えてから消す。次のプロセスは中身を比べずに削除を続ける
- 旧位置の `state/` には、前のバージョンより大きい保存の形の番号（100）と移し先（`moved_to`）を持つ `format.json` だけを残す。前のバージョンは開かずに止まり、空の保存先を作り直せない

中身が違うときは、片方を丸ごと消さない。別々の記録が入っていることがあるためである。停止の文が対象ごとの手順（両方のバックアップ、割り当て表はスロットの重複を先に解いてから行を足す、退避先とリリース記録の共有はファイルごとに合わせる）を示す。

### 旧位置の絶対パスの読み替え

前のバージョンは `state/` の下の絶対パスを記録の値に書いていた。記録とファイルは書き換えず、使うときに `relocate` で旧位置のパスを新しい位置にする。耐久の記録は DBOS の内部の pickle で、書き換えるとプランの要約が変わり途中の実行が回復されないためである。

| 読み替える値 | 通す所 |
| --- | --- |
| 耐久の記録（入力・出力・メッセージ） | 記録の serializer の読み出し |
| 承認の回答待ちのファイルと結果のバックアップ | それを読む関数 |
| `ndf plan` の引数と差し込みの値 | コマンドの入口と実行の組み立て |
| 事象と作業ファイルから取り出すパス | 取り出して開く処理 |

実行の回を識別するプランの要約と、作業場所の持ち主の名前は、状態の保存先（`ndf plan` の `--state-dir`）のパスから作る。移し替えの前から使っている保存先だけは、逆向きの `original` を通して前と同じ値を求める。見分けは `run.json` のキー `paths` で、移し替えの目印があるリポジトリで `run.json` があり `paths` が無いか `legacy` なら旧位置の形、それ以外は `current` である。

ステートマシンのキーに入るリポジトリの識別は、移し替えの前後で変えない。リモートの URL、リモートが無ければ git の共通ディレクトリの親の絶対パスである。DB の中身は書き換えない。

### `.cross_refactoring/` の作り直し

担当の起動の直前と、直しの起点のコミットを取る前（項目の実装・不安定なテストの直し・2 つの最終ゲートの直し）に作り直す。作業ファイルが担当のコミットと範囲の検査に混ざらないようにするためである。終わると中は `*` の `.gitignore` だけで、追跡するファイルは無い。ほかのファイル・ステージ済みの変更・コミットしていない編集は変えない。

| `.cross_refactoring/` の状態 | 工程 | 行うこと |
| --- | --- | --- |
| HEAD にもインデックスにも無い | どちらも | 前のファイルを消す |
| HEAD にある | コードを書く工程 | フォルダを消し、そのパスの削除だけのコミットを足す |
| HEAD に無くインデックスにある | コードを書く工程 | コミットせず、インデックスから外す |
| HEAD かインデックスにある | 読み取りの工程 | コミットせず、インデックスから外す |

手元の最終ゲートは、テストと push の対象になる HEAD を確定する所で作り直し、送るコミットが無い周では呼ばない。フォルダは退避せずに消す（追跡されていた中身は履歴に残り、結果ファイルは起動の後に回収先へ移してある）。

PR のブランチへ合わせる前には、`.cross_refactoring/` の追跡していないファイル（無視するものも含む）を 1 つずつ消す。残ると同期が上書きを拒むためである。入れ子のリポジトリは残す。

## データ・設定

### 設定を読む位置

| ファイル | 読む位置 | 一覧の宣言 |
| --- | --- | --- |
| `.ndf/worktree.json` | メインディレクトリ（ファイル全体） | 行 `worktree` の `main_keys` が `keys` の全部を持つ |
| `.ndf/worktree.local.json` | メインディレクトリ | 行 `worktree-local` の保存先が `ndf-main` |
| `.ndf/release.json` | コマンドの作業場所（`--root`） | `main_keys` を持たない |

`places.settings_path` は、行の `main_keys` が `keys` をすべて含めばメインディレクトリのファイルを、そうでなければ今の worktree のファイルを返す。読む位置はコードでなく一覧の宣言が決める。`worktree.json` は利用者のマシンで動くコマンドを持つので、レビューを経てメインディレクトリに入った値だけを使う。worktree のブランチで変えた値は、マージしてメインディレクトリを最新にするまで効かない。

### cross-refactoring の作業場所

| 条件 | 作業場所 |
| --- | --- |
| `NDF_WORKTREE_BASE` が無い | `.ndf/var/work/rf<PR>`。新しい場所が無く、前の位置 `.worktrees/.ndf/rf<PR>` に途中の状態があれば、前の位置を続けて使う |
| `NDF_WORKTREE_BASE` がある | `<値>/repo-<リポジトリのキー>/rf<PR>`。新しい場所が無く、`<値>/rf<PR>` が自分のリポジトリのものと確かめられれば、それを使う |

期限を過ぎた手元の最終ゲートのログは、前の位置に残ったものも消す。

## 外部連携

| コマンド | 入力 | 出力（結果 JSON の `outputs`） | 終了コード |
| --- | --- | --- | --- |
| `ndf places path <名前> [--prepare] [--cwd <ディレクトリ>]` | 表の id。`--prepare` で用意まで行う | `id`・`path`（絶対パス） | 0 = 返した / 2 = 表に無い名前（`invalid`）/ 3 = 求められない・用意できない・移し替えが止まった（`precondition`） |

`NDF_PROGRESS_DB` が PostgreSQL を指すときも、耐久の記録と作業ファイルは `.ndf/var/state/` に置く。移し替えは PostgreSQL の中身に触れない。

## エラー処理

| 起きること | 扱い |
| --- | --- |
| 保存先を求められない | 推測のパスを返さず `precondition` |
| 用意（作成・`.gitignore`）に失敗する | 書く前に止まる。その呼び出しで作ったフォルダは残さない |
| 移し替えの比べに通らない・排他を取れない | 移し元を残して止まる |
| 移し元と移し先の中身が違う | どちらも変えずに止まり、合わせる手順を示す |
| `.cross_refactoring/` を作り直せない | 担当を起動しない |

## セキュリティ

- `.ndf/var/worktree-trash/` は `0700` である。防げるのは同じマシンのほかの利用者の読み取りだけである
- 退避した worktree（`.env` などを含みうる）は作業ツリーの中にあり、`.gitignore` の `*` は git にしか効かない。`.ndf/` を `.dockerignore` などのビルドとデプロイの除外に入れる。NDF は利用者の除外の設定を書かない

## 運用

- バージョンの入れ替えは、そのリポジトリで動いている NDF のセッションをすべて止めてから行う。ロックの保存先が変わるため、前のバージョンと同時に動くと同じ操作を別々のロックで取る
- 前のバージョンへ戻すときは手で記録を戻す。手順は、この変更を出したバージョンの GitHub Release（[一覧](https://github.com/devbasex/ai-plugins/releases)）の「移行の手順」にある。戻した時点で動いていた工程は、その工程からやり直しになることがある
- `legacy_store`・目印・`relocate`・`original`・前の作業場所の扱いは、次がすべて成り立ってから消す（#4246）
  1. NDF を使うリポジトリで移し替えが済んでいる
  2. 移し替えの前に始まったスプリントがすべて終わっている
  3. 移し替えの前から使う状態の保存先に、終わっていない回が無い（`run.json` の `paths` が `legacy` か、`paths` が無いもの）
  4. 前の作業場所 `.worktrees/.ndf/` に途中の `rf<PR>` が残っていない
- 保存先を移した先へ worker が Write の Tool で書けるかは未確認である。確かめるまで `ndf worker write` を残す

### 検査 `places`

| 落とす形 | 例外のモジュール |
| --- | --- |
| 保存先の表の列 `root`・`path` を読む | `ndf.core.places`・`ndf.place_paths`・`ndf.checks` |
| git の共通ディレクトリか worktree ごとの git ディレクトリを求める | `ndf.adapters.git`・`ndf.core.places`・`ndf.core.legacy_store` と、リポジトリの識別を作る 2 つ |
| NDF のディレクトリで始まる、表に行の無いパスを文字列リテラルで書く | `ndf.core.places`・`ndf.place_paths`・`ndf.checks` |
| 追跡しない行のパスを、変数の後ろに自分で足す | 同上 |

あわせて表の行どうしの決まり（追跡しない行は `class` を持つ、`ignored_by` の親は追跡しない行でパスの上にある、など）を確かめる。変数に入る名前と `prepare` を通さない `mkdir` は静的に追えないので、テストで確かめる。例外の一覧は `plugins/ndf/src/ndf/checks/rules.json` にある。

## テスト観点

- 表の起点が 5 つだけで、NDF のコードと `ndf-files.json` が指す保存先がすべて表にある
- メインディレクトリ・linked worktree・サブディレクトリ・`--separate-git-dir`・サブモジュールで、`main` の保存先が同じになり、`repo` の保存先が今の worktree の下になる。求められない所では `precondition` で止まる
- 同じプロセスで保存先を続けて引いても、git の起動が増えない
- 根の `.gitignore` と `info/exclude` が空のリポジトリで、用意した保存先の中身が `git status` と `git add -A` に出ない。既にある `.gitignore` は変わらない。`.worktrees/` の `.gitignore` は worktree の中に効かない
- `.ndf/.gitignore` の行は無ければ足され、2 回用意しても増えず、既存の行が残る
- 環境変数で差し替えた位置が使われ、そこに `.gitignore` を書かない
- 新しいリポジトリでスプリントを進め worktree と cross 系の作業場所を作った後、`.git/` の下に NDF のファイルが無い
- 前のバージョンの記録を持つリポジトリで、移した後に状態が同じに読め、次の工程へ進める。途中のどこで止めても、元が残るか削除が続けられる
- 移し元と移し先の中身が違うと（サイズや行数が同じ場合も）、どちらも変えずに止まる
- 旧位置の形で承認を待つ実行が、移し替えの後に同じ回で回復し、新しい位置のパスを受け取る
- 同じロックを 2 つ同時に取れない
- `worktree.json` はどの worktree で打ってもメインディレクトリの値、`release.json` は打った作業場所の値になる
- `.cross_refactoring/` が未追跡・追跡済み・インデックスだけのどれでも、担当の起動の時点で `git ls-files .cross_refactoring` が空になる。読み取りの工程では HEAD が動かず、範囲外のファイルと変更は変わらない
- NDF のコード・hook・手順書が `git clean` に `-x`・`-X` を付けない

## 関連リンク

- Issue: [#3500](https://github.com/devbasex/ai-plugins/issues/3500)（保存先の決まり）・[#4243](https://github.com/devbasex/ai-plugins/issues/4243)（表とパスの求め方）・[#4244](https://github.com/devbasex/ai-plugins/issues/4244)（移し替えと無視）
- [保存先のコントラクト](../../plugins/ndf/docs/contracts/files.md)
- [終了コードと停止理由](../../plugins/ndf/docs/contracts/exit-codes.md)
