---
name: worktree
description: "Prepare a git worktree under .worktrees/ and clean up after a merge with ndf worktree sweep. Use when development work starts or a PR was merged（worktreeを用意・worktreeで作業・メインディレクトリの変更を移す・マージ後のクリーンアップ・ブランチを整理）."
allowed-tools:
  - Bash
  - Read
  - Edit
---

# worktree で開発する

開発の変更は、git の worktree の中で行い、リポジトリを clone したディレクトリには加えない。
並行して複数の作業を進めても、互いの変更が同じ作業ディレクトリで混ざらない状態を保つ。

## 用語

| 用語 | この文書での意味 |
| --- | --- |
| メインディレクトリ | リポジトリを clone したディレクトリ。`git rev-parse --git-common-dir` の親にあたる |
| worktree | `git worktree add` で作った作業用ディレクトリ。ここでは `.worktrees/` 配下に置くものを指す |
| 開発 worktree | 人が変更を加えて Pull Request にするもの。ブランチを持つ |
| レビュー worktree | `cross-review` と `cross-refactoring` が一時的に使うもの。NDF の作業場所（既定はメインディレクトリの `.ndf/var/work/`）に置く |

この Skill が扱うのは開発 worktree だけである。レビュー worktree は
それぞれの Skill が作って捨てるため、置く場所もクリーンアップの主体も異なる。

## メインディレクトリを編集してよい場合

原則の対象は開発の変更である。次のパスはメインディレクトリで編集してよい。

| パス | 扱う内容 |
| --- | --- |
| `issues/` | 計画と仕様の草案 |
| `docs/` | リポジトリ知識 |
| `.claude/` `.codex/` `.kiro/` `.agents/` | 各ランタイムの設定 |
| `.serena/` | コードインテリジェンスの設定と索引 |
| `.ndf/` | この仕組みの設定ファイル |
| `.gitignore` | git の無視の設定 |

リポジトリ側で `.ndf/worktree.json` の `guard.allow_paths` を書けば、この一覧を差し替えられる。

メインディレクトリの編集は拒否しない。編集の直前に案内が出て、セッション開始時に残った変更が
提示される。案内が出ても操作は成立するため、意図した編集であればそのまま続けてよい。

## 0. 設定ファイルを用意する

**この Skill を起動したら、まずこれを実行する。**

```bash
command -v ndf >/dev/null 2>&1 || { echo "ndf が PATH に無い: プラグインを有効にするか、bin/ndf へのシンボリックリンクを PATH に置く" >&2; exit 3; }
ndf worktree init   # 終了コードを見る（0 作った・既にある / 1 読めない設定）
```

`ndf` の有無の確かめ方は [scripts-lookup.md](../development-workflow/references/scripts-lookup.md) にある。

worktree 運用の仕組みは、リポジトリ側に `.ndf/worktree.json` があるときだけ動く。
無ければ hook もコマンドも何も出力せず終了コード 0 で終わる。**このコマンドがその
設定を作る。**

**終了コードが 0 でなければ先へ進まない。** `init` の結果の `summary` をそのまま利用者に示し、手順 1 へ
進まずに止まる。設定が読めない（JSON として壊れている・`version` が未対応）ときは、`refused`（1）で止まり、
`summary` に読めないファイルと理由が出る。**設定を直す・消す・`init --force` で作り直す
のは利用者が決める。** エージェントは設定を書き換えない。

- 読める設定が既にあれば**上書きしない**。書き加えた内容は消えない。読めない設定では
  1 で終わる（「既にあります」とは報告しない）
- 作った直後から、メインディレクトリの編集時の案内と逸脱検知が動く。メインディレクトリの
  ブランチは既定では動かさない（追従させるなら `follow_branch: true` を足す。「メイン
  ディレクトリのブランチ」）
- **作った設定ファイルはコミットする。** リポジトリの設定であり、他の開発者にも同じ
  運用が要る

**導入の状態は `ndf worktree check` で見る。** ファイルを作らない。結果の `items` の `ndf_settings` が設定の状態
（`present` あり / `absent` なし / `not_readable` 読めない）を、`base`・`production`・`sprint_start` がブランチ戦略の設定から読んだ
ブランチを出す。設定が読めないか、ブランチ戦略の設定（`.ndf/project.json` の `branch_strategy`）が無いときは `precondition`（3）で止まる。
稼働中の worktree は `ndf worktree list` が並べる。

ローカル環境での動作検証やテスト実行の分離を使うときは `localenv` / `testenv` を足す。
書き方は [references/ndf-settings.md](references/ndf-settings.md) にある。

**機械ごとに違う値は共有設定へ書かない。** ポートの帯・持ち込み物・追従の有無は、
コミットしない `.ndf/worktree.local.json` へ書く（`init` が `.ndf/.gitignore` で追跡から
外す）。上書きできる項目と重ね合わせの規則は
[references/ndf-settings.md](references/ndf-settings.md) の「機械ごとに違う値は個人設定へ
書く」にある。

## 1. 現在地を確かめる

worktree の中では `git rev-parse --show-toplevel` が worktree 自身を返す。メインディレクトリを
指すには共通の git ディレクトリの親を使う。

```bash
main_dir=$(dirname "$(cd "$(git rev-parse --git-common-dir)" && pwd -P)")   # メインディレクトリの絶対パス
[ "$(git rev-parse --path-format=absolute --git-dir)" != "$(git rev-parse --path-format=absolute --git-common-dir)" ] \
  && echo "worktreeの中" || echo "メインディレクトリ"
```

`$main_dir` はシェルの変数で、Bash の呼び出しをまたぐと消える。**以降の手順の `$main_dir` は、ここで出た絶対パスをそのまま書く。**

**`ndf` のコマンドは 1 回の Bash の呼び出しで 1 つだけ打つ。** 2 つ以上をつなぐと hook が止める。以降のブロックに並ぶ `ndf` の行は 1 行ずつ打つ。

**既に worktree の中にいるなら、ここで終わる。** 入れ子の worktree は作らない。

## 2. worktree を用意する

### 2-1. `superpowers:using-git-worktrees` があれば委譲する

外部 Skill が導入されているときは、作成の手順をそちらへ渡す。置く場所の既定は
どちらも `.worktrees/` で一致するため、結果は変わらない。

導入の有無は、利用できる Skill の一覧に `superpowers:using-git-worktrees` が
含まれるかで判定する。含まれていなければ 2-2 へ進む。含まれていれば、次の順に行う。

1. `.worktrees/` を用意する（外部 Skill は NDF を通らずに作るため、先に無視させる）

   ```bash
   ndf places path worktrees --prepare --cwd "$main_dir"
   ```

2. その Skill を起動して作成を任せる
3. 戻ってきたら、外部 Skill が作った worktree の実際のパスを受け取る。受け取れなければ `git -C "$main_dir" worktree list` で
   作ったブランチの行から読む。以降の `<ブランチ名>` の worktree のパスには、この値を使う
4. そのパスで依存の用意（[依存の用意](#依存の用意)）を打つ

   ```bash
   ndf worktree deps "<作られた worktree のパス>"
   ```

5. 2-4（要求仕様書を移す）を行う。メインディレクトリに残った変更があれば、続けて手順 3 で移す
6. 2-5（Issue の文書を確かめる）を行う。外部 Skill は NDF を通らずに worktree を作るので、2-4 と 2-5 を飛ばすと旧い形の文書が
   残り、後の工程が文書を見失う

### 2-2. `.worktrees/` の無視は NDF が済ませる

`.worktrees/` は、NDF が用意するときに中へ `*` だけの `.gitignore` を置いて無視させる。**根の `.gitignore` への
登録は要らない。** NDF は根の `.gitignore` を書かず、前に利用者が書いた行も消さない。用意は `ndf worktree create` が
行うので、そのまま手順 2-3 へ進む。

### 2-3. 作成して移る

置く場所はブランチ名をそのまま使う。`feature/foo` は `.worktrees/feature/foo` になり、
ブランチ名から場所が一意に決まる。

```bash
branch="feature/<name>"
ndf worktree --cwd "$main_dir" create "$branch"           # 結果の items[0].path が worktree のパス
ndf worktree --cwd "$main_dir" deps "$main_dir/.worktrees/$branch"
cd "$main_dir/.worktrees/$branch"
```

ブランチが既にあれば、`create` はそのブランチを checkout した worktree を作る（新しいブランチを切らない）。

**スプリントの中では、課題の worktree をスプリントブランチから切る。** スプリント
ブランチ（作業の全体のブランチ）そのものはスプリントの起点（ブランチ戦略の設定の `sprint.start` が指すブランチ）から切り、
課題の worktree は `--from` にスプリントブランチを渡す。設定は変えない。
先に作業の全体のブランチを作る（コマンドと名前の形は [課題管理ツールごとの事情の「10 作業の全体のブランチ」](../development-workflow/references/issue-trackers.md#10-作業の全体のブランチ)）。続けて課題の worktree を作る。

```bash
# 課題の worktree。起点はスプリントブランチ
ndf worktree create feat/issue-<番号>-<名前> --from <作業の全体のブランチ>
```

`create` は `origin` を 1 回取得してから作り、結果の `items` に worktree のパス（`path`）と
起点（`base`・`start_ref`）を出す。保存先が既にある・起点が origin にも
ローカルにも無いときは作らずに止まる。依存の用意は行わないため、続けて `ndf worktree deps <worktree>` を打つ
（[依存の用意](#依存の用意)）。

**既定ブランチと開発の起点は別物である。** 既定ブランチに正式版を置き、開発の本流を
別のブランチ（ベースブランチ）に置くリポジトリでは、既定ブランチから分岐すると開発中の
変更が正式版から枝分かれする。起点はブランチ戦略の設定（[references/ndf-settings.md](references/ndf-settings.md)
の「ブランチ名とブランチ戦略」）から取り、設定が無ければ理由を出して止まる。既定ブランチへは落ちない。

設定した名前が origin にもローカルにも無いときは、`create` が名前を挙げて止まる。
既定ブランチへは落ちない。`create` は作る前に `git fetch origin` を打つため、起点を移した直後の作業
ディレクトリでも、取得していないだけのブランチを「無い」とは読まない。

Claude Code の worktree 作成ツールは新規作成先が固定されているため、`.worktrees/` を
使う場合は `ndf worktree create` で作成してからパスを指定して入る。既存の worktree へ
入る場合はパス指定が通る（`git worktree list` に載っていることが条件）。

## 2-4. 要求仕様書を移す

要求仕様書をメインディレクトリの `issues/<番号>/requirements.md` に先に書いていれば、worktree の同じパスへ移してコミットする。
追跡していないファイルなので、worktree に同じ中身ができたことを確かめてから元を消す。対象の番号の要求仕様書だけを移す。

## 2-5. Issue の文書を確かめる

要求仕様書を移し、手順 3 が必要なら済ませた後に打つ。

```bash
ndf records issues check --root "$main_dir" --root "$main_dir/.worktrees/<ブランチ名>"   # 閉じた Issue の文書と旧い形の残りを調べる（何も書かない）
```

**`check` の `stopped` は検査の結果で、作業場所の用意は続けてよい。** `items` の `category` ごとに次のように扱う。

| `category`（`cause.kind`） | すること |
| --- | --- |
| `old_layout`・`old_reference`（`check_failed`） | 残っていることを利用者に知らせる |
| `stale_docs`（名前の番号の Issue がすべて閉じた。`check_failed`） | [閉じた Issue の文書の片付け](references/issue-docs.md)の確かめをして片付ける |
| `unreadable`（`github`） | だれも片付けない。読めなかった番号を報告する。文書が残っていないとは読まない |

工程の結果（`report`・`warnings`）は進捗の保存先に残る。追跡していないファイルのパスと中身の移し先は載せず、種類ごとの件数・
Issue の番号・追跡しているファイルのパスと、一覧を出し直すコマンド（`ndf records issues check --root <作業場所>...`）だけを
載せる。パスと移し先は、利用者への質問にだけ書く。

## 3. メインディレクトリに残った変更を移す

セッション開始時に未コミットの変更が提示されたときの手順である。**メインディレクトリで
コミットしない。** worktree を用意するときは、2-4 の後・2-5 の前に行う（[2-5](#2-5-issue-の文書を確かめる) の冒頭の理由）。

**移送は利用者のデータを移す操作なので、移すファイルを 1 つずつ示して人の承認を受けてから worktree へ書き込む。**
まず読み取りだけの手順 1 を打ち、出力の行を移送元（メインディレクトリ）・移送先（worktree のパス）と一緒に示して聞く。
承認されたパスだけを移す。承認されなかったパスと、手順 1 の後に現れたパスは移さず、移すなら先に承認を受け直す。
何も承認されなければ手順 2 へ進まず、変更はメインディレクトリに残す。

```bash
# 1. 移す対象を確かめる（読み取りだけ。ここで止まり、承認を受ける）
git -C "$main_dir" status --short
```

承認を待つ間は、この手順の回答に関わらない作業（Issue と文書を読む、依存の用意の完了を待つなど）を進め、移送の承認を
待っていることを呼び出し元へ伝える。2-5 の `migrate` と `check` は、移送を終えるか、移さないと決まってから打つ。
どちらも移送で動くファイルを対象に含むので、先に打つと結果が変わる。

承認を受けたら、承認した worktree のパスと、承認された追跡対象のパス（手順 1 の `??` 以外の行）を値にして次を打つ。

```bash
# 承認した移送先と、承認された追跡対象のパス
target="$main_dir/.worktrees/<ブランチ名>"
approved=(<承認されたパス> ...)

if [ "${#approved[@]}" -gt 0 ]; then
  # 2. 承認されたパスの差分だけを取り出す（`git add` 済みの変更も含める）
  git -C "$main_dir" diff HEAD -- "${approved[@]}" > /tmp/ndf-stray.patch

  # 3. worktree へ当てる（差分が無ければパッチは空になる）
  if [ -s /tmp/ndf-stray.patch ]; then
    git -C "$target" apply /tmp/ndf-stray.patch
  fi
fi

# 4. worktree 側に変更が載ったことを確かめる
git -C "$target" status --short
```

手順 2 で `git diff` ではなく `git diff HEAD` を使う。引数なしの `git diff` は working tree と
ステージの差しか出さないため、変更がすべてステージ済みの場合は何も出力しない。手順 3 で
中身の有無を見るのは、パッチが空だと `git apply` が入力なしとして失敗するためである。
`approved` が空のときに手順 2・3 を飛ばすのは、パスを渡さない `git diff HEAD --` がすべての変更を出し、承認していない
変更まで移すためである。`approved` が空なら手順 5 も打たない。

追跡されていないファイルは差分に含まれない。手順 5 より前に、手順 1 の `??` 行のうち承認されたものだけを worktree へ
複製する。要求仕様書のように Issue の文書（`issues/<番号>/…`）なら、worktree の同じパスへ複製する。
**複製する前に、worktree の同じパスにファイルがあるかを確かめる。** 2-4 で移した要求仕様書のように先にファイルがあれば、
上書きせずに両方を残し、衝突したパスを人へ知らせる。メインディレクトリ側の未追跡ファイルを削除するのは、複製を確かめ、
消すファイルを示して人の承認を受けた後だけにする。承認されなければ残す。

**次の手順 5 はメインディレクトリの変更を捨てる、戻せない操作である。** 手順 4 の出力を見て、承認されたパスの変更が
worktree 側に載っていることを確かめる。そのうえで、手順 5 で消える変更（`approved` のパス）を示して人の承認を受けてから
実行する。**手順 5 を手順 2〜4 とまとめて実行しない。** 手順 3 が失敗していた場合と、承認されなかった場合は手順 5 を打たず、
メインディレクトリの変更を残す。確かめずに進むと変更が失われる。

```bash
# 5. 移したパスだけをメインディレクトリで HEAD の内容へ戻す（手順 4 を確認し、人の承認を受けた後に実行する）
approved=(<手順 2 で渡したのと同じパス> ...)   # 別の実行になるので値を入れ直す
git -C "$main_dir" restore --source=HEAD --staged --worktree -- "${approved[@]}"
```

`git reset --hard HEAD` ではなく、パスを指定した `git restore --source=HEAD --staged --worktree` を使う。前者は承認されず
移さなかった変更まで捨てるためである。後者はステージと working tree の両方を戻し、HEAD に無いステージ済みの新規ファイルは
消す。

移送の後、両側の状態を確認する。メインディレクトリから移したパスの変更が消え、worktree に差分が
載っていることを `git status --short` で見る。

## 4. worktree を一覧する

```bash
ndf worktree list   # 開発 worktree（`.worktrees/` 配下）だけを並べる
```

`git -C "$main_dir" worktree list` に出て `.worktrees/` 配下に無いものは、レビュー用の一時的な worktree である。この Skill の
対象ではない。

Pull Request がマージされた後の削除は手順 5 の `ndf worktree sweep` が行う。

## 5. マージの後に片付ける

**消すのはスクリプト（`ndf worktree sweep`）だけで、この Skill は消す手順を持たない。** `ndf run` は始めに毎回同じ片付けを
行うので、手で打つのは `ndf run` を使わずにマージしたときだけでよい。

```bash
ndf worktree --cwd "$main_dir" sweep
```

何を・いつ消すかは `ndf worktree sweep` が決める（決まりの SSOT は `docs/development-guideline.md` の片付けの決まり）。

| 対象 | 消す時点 |
| --- | --- |
| head のブランチの PR がマージされた worktree とローカルブランチ | すぐ |
| head のブランチの PR がマージされずに閉じた worktree とローカルブランチ・リモートのブランチ | 閉じて 14 日たったら（リモートは GitHub の Restore branch で戻せる） |
| 外した worktree の追跡していないファイル | 退避先（`.ndf/var/worktree-trash/`）へ移す。作り直せる生成物（`.venv`・`node_modules`・キャッシュ）は捨てる |
| 退避先 | 退避元のブランチがリリースに入ったら |

**未コミットの変更か、どこにも push していないコミットがある worktree とブランチは消さない。** 結果の `warnings` に載るので、
報告へそのまま写し、コミットして push するか捨てるかを利用者に任せる。`git branch -D`・`git worktree remove --force`・
`git push --delete` を手で打たない。

出力は 1 行の JSON（`status` と終了コードの区分は [exit-codes.md](../../docs/contracts/exit-codes.md)）。

| 終了コード | 次にすること |
| --- | --- |
| 0 | `items` と `warnings` を報告へ載せる |
| 3 / 75 | 前提が無い（設定・認証）か、一時的な失敗。`summary` を報告して止まる（75 は時間をおいてもう一度打つ） |

- `items[]` の `kind` は `worktree` / `branch` / `remote_branch` / `trash`、`result` は `removed`（worktree・退避先を外した）/
  `deleted`（ブランチを消した。`restore` が戻し方）/ `kept`（消さずに残した。`reason` に理由）を取る
- 外した worktree の行の `reason` に、退避先のパスと捨てた生成物が載る
- **報告に載らない削除を作らない。** 消したもの（ブランチは `restore`、worktree は退避先のパスを添える）と残したもの（`warnings`）を
  戻し方つきで報告する

### 作業中のブランチへベースブランチをマージする

PR のマージの有無に関わらず、作業中のブランチへ最新のベースブランチ（ブランチ戦略の設定の `branches.base`。既定ブランチとは限らない）を
マージするときの手順である。

1. `git branch --show-current` がベースブランチ自身なら `git pull` だけを打って終わる
2. 未コミットの変更があれば `git stash` で退避する
3. `git fetch origin <ベースブランチ>` → `git merge origin/<ベースブランチ> --no-edit`
4. 衝突したら `git diff --name-only --diff-filter=U` で一覧を出して解消し、解消の内容（ファイルと採った側）を報告に書く
5. 退避していれば `git stash pop` で戻す。`git push` で反映し、マージしたコミット数と変更ファイル数を報告する

## メインディレクトリのブランチ

**セッション開始 hook は、既定ではメインディレクトリの HEAD を動かさない。** 並列に動く
エージェントのどれが開始・再開しても、他の担当が読んでいるメインディレクトリの内容が
入れ替わらないためである。

稼働中の worktree の内容をメインディレクトリでも見たいときは、設定に `follow_branch: true` を
書く（[references/ndf-settings.md](references/ndf-settings.md)）。このときメインディレクトリの
ブランチは、稼働中の開発用 worktree へセッション開始時に追従する。同じブランチを 2 つの
作業ディレクトリへ checkout できないため、追従は detached HEAD で行う。detached HEAD では
コミットしてもブランチが動かないため、メインディレクトリで加えた変更が worktree のブランチへ
混ざることもない。

| 稼働中の開発用 worktree | メインディレクトリ（`follow_branch: true` のとき） |
| --- | --- |
| 1 つ | そのブランチが指すコミットを detached HEAD で開く |
| 0 個または複数 | ベースブランチに合わせる（設定が無ければ既定ブランチ） |

メインディレクトリに未コミットの変更があるときは追従せず、変更がある事実だけを伝える。

## `EnterWorktree` との付き合い方

**NDF の手順は `EnterWorktree` と Agent の `isolation: "worktree"` を使わない。** 隔離したセッションでは、
Claude Code 本体が Bash を走らせる直前に「git がメインディレクトリを触らない」と示せないコマンドを拒む
（`Refusing to run it`）。判定は権限モードに関係なく働き、バージョンで変わる。

| 状況 | どこで何を打つか |
| --- | --- |
| NDF の手順で worktree に入る | `ndf worktree create` の後に `cd <worktree>` する（手順 2-3） |
| 隔離の中でコマンドが拒まれた（`git -C <メインディレクトリ>` など） | `ExitWorktree` で隔離を外し、`cd <worktree>` してから同じコマンドを打つ |

2.1.283 で確かめた。`git -C <メインディレクトリ>` は拒まれ、`ExitWorktree` の後は拒まれた行がそのまま通った。

## 依存の用意

worktree は追跡されているファイルしか持たないため、`vendor/`・`node_modules/`・`.env` が無く、pre-commit や
テストが落ちる。設定（`.ndf/worktree.json`）の `deps` に用意の仕方を書くと、NDF が worktree を作るとき
（3 層の run と queue・cross-review・cross-refactoring・落ちたテストの見分け）と、`ndf worktree deps` を打ったときに
メインディレクトリから依存物を用意する。書き方は [references/ndf-settings.md](references/ndf-settings.md) の `deps` にある。

```json
{ "version": 1, "deps": { "copy_from_main": ["vendor"], "copy_as_real": [".env"] } }
```

結果の `summary` に `依存の用意: 済み（2 件・1 秒）` が出れば用意できている。失敗すると、どの手順が失敗したかと
出力の末尾を `summary` に出して 0 以外で終わる。**worktree は消さない。** 直してから手で打ち直す。

```bash
ndf worktree deps "$WT"                  # マーカーを見ずにやり直す
ndf worktree deps "$WT" --if-unprepared  # 用意が済んでいなければ用意する
```

用意が済むと worktree ごとの git の管理ディレクトリにマーカー（`ndf-deps`）を書く。マーカーは用意した時の HEAD と設定の
中身を持つ。使い回す worktree は、HEAD も設定も変わっていなければやり直さない（別の commit へ同期した後はやり直す）。
このやり直しでは、既にある `copy_from_main` / `copy_as_real` の複製先はメインディレクトリと食い違っていてもそのまま使い、
無い複製先の複製と `run` だけを走らせる（`run` が入れ替えた依存物や、メインディレクトリ側の更新で止めない）。
コミットしていない lock ファイルの変更などで用意し直すときは、`--if-unprepared` を付けずに打つ。

**`copy_from_main` に置くのは、worktree の中でその場で書き換えないパスだけにする。** ハードリンクで複製するため、
その場で書き換えるとメインディレクトリの同じファイルも変わる。書き換えるもの（`.env`・自動読み込みの生成物）は
`copy_as_real` に置く。symlink は張らない（PHP の `__DIR__` などがメインディレクトリを指し、メインディレクトリの
コードでテストが走る）。

## ローカル環境での動作検証

画面を触って動作を確かめるサービス一式を持つリポジトリでは、worktree を作っただけでは
動かない。worktree は追跡されているファイルしか持たないため、依存物も環境ファイルも
無い。手順は [references/local-environment.md](references/local-environment.md) にある。

```bash
WT="$main_dir/.worktrees/<ブランチ名>"
ndf worktree localenv setup "$WT"         # 設定と依存物を持ち込む
ndf worktree localenv mode "$WT"          # metrics.result が share（相乗り）か isolate（分離）
ndf worktree localenv aim "$WT"           # ローカル環境が指すコードを向ける
ndf worktree localenv verify "$WT"; echo $?  # 0 一致 / 1 不一致 / 3 未起動
```

**対象の worktree を引数で渡す。** 省略すると現在地が対象になるため、メインディレクトリから
実行するとメインディレクトリを検証してしまう。

**検証の直前に `verify` を通す。** ローカル環境に載っているコードが対象と違っていても、失敗と
しては現れない。別のコードを検証したことに気づけないまま進む。

リポジトリごとの差は `.ndf/worktree.json` が持つ。書き方は
[references/ndf-settings.md](references/ndf-settings.md) にある。**この設定が無い
リポジトリでは、これらのコマンドは `summary` に適用外と出して終了コード 0 で終わる。**

## テスト実行の分離

同じ保存先を使うテストは、同時に走らせると互いのデータを壊す。worktree ごとにテスト環境を
立てて分ける。手順は [references/test-execution.md](references/test-execution.md) にある。

```bash
ndf worktree testenv env "$WT"                   # 環境名・スロット・ポートを採番し worktree レジストリへ記録
ndf worktree testenv tag "$WT"                   # 基準のタグ（metrics.tag）
ndf worktree testenv bake --tag "<タグ>"         # 基準を作る（内容が同じなら焼き直さない）
ndf worktree testenv up "$WT" --profile core     # 起動する
ndf worktree testenv test "$WT" --kind stateful  # テストが落ちれば test_failed（1）。終了コードは metrics.exit
ndf worktree testenv down "$WT"                  # 破棄し、割り当てを解放する。ボリュームも消す（消すのは既定で、戻せない）
```

**`testenv test` は止まっているテスト環境を起動しない。** 種類の設定に `service` があれば、そのコンテナが worktree を
見ているかを先に確かめ、届かなければテストを走らせずに `precondition`（3）で止まる。先に `up "$WT"` で起動してから打ち直す。
`ndf worktree sweep` は worktree を外す前に破棄する。
手で worktree を消すときは先に `down "$WT"` を打つ。worktree が消えた割り当ては、クリーンアップとスロットの枯渇のときに
NDF が回収する（`reclaim`）。
ボリュームを残すのは `.ndf/worktree.json` の `testenv.discard_volumes` に `false` を定義したときだけで、設定より優先して
消すときは `--volumes` を付ける。データを残して止めるのは `stop "$WT"` である。起動方・破棄の担い手・回収の結果の読み方・
残ったボリュームの消し方も `references/test-execution.md` にある。

worktree レジストリはメインディレクトリの `.ndf/var/worktree-registry.json` に置く。開発 worktree の
中に置くと、削除した時点で割り当ての記録が消える。**解放しても行は消さず、解放の時刻を
書き込む。**

## 関連

- `/ndf:pr` — worktree からの Pull Request 作成
