---
name: worktree
description: "Prepare a git worktree under .worktrees/ and move stray changes out of the cloned directory. Use when development work starts（worktreeを用意・worktreeで作業・メインディレクトリの変更を移す）."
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
ブランチ（`sprint/<名前>`）そのものはスプリントの起点（ブランチ戦略の設定の `sprint.start` が指すブランチ）から切り、
課題の worktree は `--from` にスプリントブランチを渡す。設定は変えない。

```bash
# スプリントブランチ。起点はスプリントの起点
ndf worktree create sprint/<名前>
# 課題の worktree。起点はスプリントブランチ
ndf worktree create feat/issue-<番号>-<名前> --from sprint/<名前>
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

**要求の工程が書いた要求仕様書（メインディレクトリの `issues/<番号>/requirements.md`）は、作業場所の用意が worktree の同じパスへ移す。**
要求の工程は作業場所より前に走るのでメインディレクトリに書き、工程の記録にパスと内容の SHA-256 を残している。
ステートマシンで回す作業では、worktree を作った後に次を 1 回打つ（工程を流すプランは自分で打つ）。

```bash
ndf progress move-requirements <ステートマシンの ID> --to "$main_dir/.worktrees/<ブランチ名>"
```

記録との突き合わせ・書き込み・片付けを 1 つのコマンドで行い、記録と内容が違えば元の名前へ戻して `precondition` で止まる。
止まったら内容を読み、よければ `ndf progress finish` で記録し直し、よくなければ要求仕様書を直してから記録し直して打ち直す。
打ち直しは止まった所から続く。移すのは対象の番号の要求仕様書だけで、ステートマシンを使わない作業は突き合わせる記録が無いので、
下の手順 3 で移す。

このスプリントの要求仕様書がメインディレクトリに旧い形（`issues/issue-<番号>-requirements.md`）で残っていれば、移送の前に
[旧い形の文書の移行](../restart/SKILL.md#旧い形の文書の移行)で移す。移せないか、承認されなければ、要求仕様書を移送できないので
工程を止め、ファイルと理由を示して人へ戻す。ほかの Issue の旧い形のファイルが残っていても、工程は止めない。

## 2-5. Issue の文書を確かめる

**メインディレクトリに残った変更を移すとき（手順 3）は、2-5 より前に済ませる。** 2-5 の `migrate` は旧い形のパスの文書を
新しいパスへ移してコミットする。その後に手順 3 のパッチを当てると、パッチの指す旧い形のパスが無く、`git apply` が失敗する。
先にパッチを当てておけば、`migrate` が変更を含んだ working tree のファイルごと新しいパスへ移す。移すのに承認が必要なものは、下の表のとおり聞く。

要求仕様書を移し、手順 3 が必要なら済ませた後に、次の順で打つ。

```bash
wt="$main_dir/.worktrees/<ブランチ名>"
ndf records issues migrate --root "$wt" --dry-run                    # 移すファイルと残すファイルを見る（何も書かない）
ndf records issues migrate --root "$wt"                              # dry-run の結果で打つ（下の表。移行はコミットになる）
ndf records issues check --root "$main_dir" --root "$wt"             # 閉じた Issue の文書と旧い形の残りを調べる（何も書かない）
```

2 行目の `migrate` は、dry-run の結果で打ち方を変える。用語集の設定だけが旧い配置を指していても、`moved` は空になり、
`left` に `with_settings` が出る。この場合に `migrate` を打たないと、用語集の検査は新しい配置の文書を対象にしない。

| dry-run の結果 | 2 行目 |
| --- | --- |
| `left` のどれかの `reason` が `with_settings` | `--with-settings` を付けて打つ（`ndf records issues migrate --root "$wt" --with-settings`） |
| `left` のどれかの `reason` が `settings_unapproved` | [旧い形の文書の移行](../restart/SKILL.md#旧い形の文書の移行)の「人に聞いて移す」を `--operation settings` で行い、承認されたら `--with-settings` を付けて打つ |
| 上のどちらでもなく、`moved` の行がある | そのまま打つ |
| どれにも当たらない | 打たない |

**`check` の `stopped` は検査の結果で、工程の失敗ではない。** 作業場所の用意が止まるのは、このスプリント自身の要求仕様書を
移せないときだけである。`items` の `category` ごとに次のように扱う。

| `category`（`cause.kind`） | 作業場所の用意 | すること |
| --- | --- | --- |
| `legacy_layout`・`legacy_reference`（`migrate` の後も残ったもの。`check_failed`） | 続ける | 人の承認を待つものは [旧い形の文書の移行](../restart/SKILL.md#旧い形の文書の移行)で聞く。移せないものは知らせるだけにする |
| `stale_docs`（名前の番号の Issue がすべて閉じた。`check_failed`） | 続ける | [閉じた Issue の文書の片付け](references/issue-docs.md)の確かめをして片付ける |
| `unreadable`（`github`） | 続ける | だれも片付けない。読めなかった番号を報告する。文書が残っていないとは読まない |

工程の結果（`report`・`warnings`）は進捗の保存先に残る。追跡していないファイルのパスと中身の移し先は載せず、種類ごとの件数・
Issue の番号・追跡しているファイルのパスと、一覧を出し直すコマンド（`ndf records issues check --root <作業場所>...`）だけを
載せる。パスと移し先は、利用者への質問にだけ書く。

## 3. メインディレクトリに残った変更を移す

セッション開始時に未コミットの変更が提示されたときの手順である。**変更を worktree へ移して比較し、メインディレクトリの
変更を捨てるのは、利用者が承認してからにする。** 捨てた変更は戻せないためである。worktree を用意するときは、2-4 の後・
2-5 の前に行う（[2-5](#2-5-issue-の文書を確かめる) の冒頭の理由）。**メインディレクトリでコミットしない。**

### 移して比較する

ステージ済みの内容と working tree の内容は、別々に移す。`git diff HEAD` で 1 つにまとめると、ステージした後に working tree だけを
書き換えたファイルは、移送先に後の内容しか残らない。差分はファイルに書かず、パイプで渡す。一時ファイルに書くと、
`umask 022` の環境では同じマシンの別のユーザーが、差分に含まれる未公開の変更や認証情報を読めるためである。

次の 1〜4 は 1 回の Bash の呼び出しで打つ（`$main_dir` と `target` は 1 で出た値をそのまま書く）。

```bash
target="$main_dir/.worktrees/<ブランチ名>"

# 1. 移す対象を確かめる
git -C "$main_dir" status --short

# 2. ステージ済みの内容（HEAD との差分）を、worktree のインデックスと working tree へ当てる
git -C "$main_dir" diff --cached --quiet || git -C "$main_dir" diff --cached --binary | git -C "$target" apply --index

# 3. working tree の内容（インデックスとの差分）を、worktree の working tree だけへ当てる
git -C "$main_dir" diff --quiet || git -C "$main_dir" diff --binary | git -C "$target" apply

# 4. 両側の 2 つの差分が同じかを比較する
cmp -s <(git -C "$main_dir" diff --cached --binary) <(git -C "$target" diff --cached --binary) \
  && cmp -s <(git -C "$main_dir" diff --binary) <(git -C "$target" diff --binary) \
  && echo "比較: 一致" || echo "比較: 不一致"
```

2・3 で差分の有無を先に見るのは、差分が無いと `git apply` が入力なしとして失敗するためである。

追跡していないファイルは差分に含まれない。1 の `??` の行のうち必要なものを worktree の同じパスへ複製し、
`cmp` で中身が同じかを確かめる。

**2・3 が失敗した、4 が「不一致」だった、複製したファイルの中身が違った場合は、メインディレクトリの変更をそのまま残す。**
worktree の状態と食い違いを利用者に報告して止まる。

### 承認を受けてから元の変更を捨てる

比較が一致したら、次の内容を示して、メインディレクトリの変更を捨ててよいかを利用者に聞く。

1. 捨てる変更: 1 の `git status --short` の行と、ステージ済み・working tree それぞれの差分の対象ファイル
2. 移した先: worktree のパスと、4 の比較の結果。追跡していないファイルは、複製した先のパスと `cmp` の結果
3. 削除するもの: メインディレクトリから消す、追跡していないファイルのパス

**明示的な承認を受けるまで、メインディレクトリの変更を残す。** 承認されなければ、変更は残したまま worktree で作業を進める。
承認を受けたら、次を打つ。

```bash
# 5. メインディレクトリ側を元へ戻す（承認を受けた後にだけ打つ）
git -C "$main_dir" reset --hard HEAD
```

`git checkout -- .` ではなく `git reset --hard HEAD` を使うのは、前者が `git add` 済みの変更を戻さないためである。
追跡していないファイルは、承認を受けた 3 のパスだけを消す。

移送の後、両側の状態を `git status --short` で確認する。メインディレクトリが元へ戻り、worktree に変更が載っていることを見る。

## 4. worktree を一覧する

```bash
ndf worktree list   # 開発 worktree（`.worktrees/` 配下）だけを並べる
```

`git -C "$main_dir" worktree list` に出て `.worktrees/` 配下に無いものは、レビュー用の一時的な worktree である。この Skill の
対象ではない。

Pull Request がマージされた後の削除は `/ndf:merged` が行う。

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
`/ndf:merged` のクリーンアップは worktree を外す前に破棄する。
手で worktree を消すときは先に `down "$WT"` を打つ。worktree が消えた割り当ては、クリーンアップとスロットの枯渇のときに
NDF が回収する（`reclaim`）。
ボリュームを残すのは `.ndf/worktree.json` の `testenv.discard_volumes` に `false` を定義したときだけで、設定より優先して
消すときは `--volumes` を付ける。データを残して止めるのは `stop "$WT"` である。起動方・破棄の担い手・回収の結果の読み方・
残ったボリュームの消し方も `references/test-execution.md` にある。

worktree レジストリはメインディレクトリの `.ndf/var/worktree-registry.json` に置く。開発 worktree の
中に置くと、削除した時点で割り当ての記録が消える。**解放しても行は消さず、解放の時刻を
書き込む。**

## 関連

- `/ndf:merged` — マージ後の worktree とブランチの削除
- `/ndf:pr` — worktree からの Pull Request 作成
- `/ndf:issue-plan-strategy` — 複数 Pull Request での並行開発
