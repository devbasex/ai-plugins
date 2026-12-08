# メインディレクトリに残った変更を移す

セッション開始時に、メインディレクトリに未コミットの変更が提示されたときに、それを worktree へ移す手順である。
いつ行うか、何を承認するかは [SKILL.md の 3](../SKILL.md#3-メインディレクトリに残った変更を移す) にある。ここでは打つコマンドと、
その理由を書く。`$main_dir` はメインディレクトリのパス、`<ブランチ名>` は移送先の worktree のブランチである。

移す変更は `git stash push --include-untracked` で 1 つのコミットとして保存し、専用の ref から worktree へ `git stash apply --index`
で当てる。Git に任せるのは、次の扱いを手書きのコマンドで正しくそろえられないためである。

| 扱い | Git がすること |
| --- | --- |
| シンボリックリンク | リンク文字列だけを保存し、参照先を開かない。移送先にもリンクとして作る |
| 実行権限 | 保存し、移送先にも付ける |
| ステージ済みと未ステージ | 別々に保存し、`--index` で移送先のインデックスと working tree へそれぞれ戻す |
| 移送先で変わったファイル | 保存したときの HEAD を基点に 3-way マージで当てる。同じ形の別の箇所へずれて当てない。当てられなければ衝突として止まる |
| 削除した追跡ファイルの場所をふさぐ追跡していない内容 | 追跡していないファイルとして一緒に保存し、失わない |
| 承認の後に加わった変更 | 保存する時点の内容をすべて保存する。消えずに一緒に移る |

`.gitignore` で無視されているファイルは移さず、メインディレクトリに残す。

## 1. 調べる

次を 1 回の Bash の呼び出しで打つ。何も書き込まない。

```bash
target="$main_dir/.worktrees/<ブランチ名>"
git -C "$main_dir" status --short --untracked-files=all          # 移す対象
git -C "$target" status --short --untracked-files=all            # 移送先の変更。空でなければ移さない
git -C "$main_dir" rev-parse -q --verify "refs/ndf/moved/<ブランチ名>"  # 出力があれば前の移送が残っている（4 へ）
```

移送先に変更があるときは移さない。移送先の変更と移す変更が混ざると、止まったときにどれが移した分かを分けられないためである。
移送先の変更を利用者に知らせ、メインディレクトリの変更はそのまま残す。

## 2. 承認を受ける

`AskUserQuestion` で、区分 `ndf-ask:redline:C3`（利用者のデータを変える・移す）を付けて聞く。区分の付け方と、並列開発計画の
レーンや人のいない実行での扱いは [asking.md](../../development-workflow/references/asking.md) に従う。承認の回答を受け取ってから
3 を打つ。

質問には次を書く。選択肢は「移す」「移さない」の 2 つとする。

1. 移送元: メインディレクトリのパスと、1 の 1 行目の出力
2. 移送先: worktree のパスと、そこに変更が無いこと
3. 移した後: メインディレクトリは HEAD の状態に戻る。移した内容は ref `refs/ndf/moved/<ブランチ名>` に残り、worktree で
   コミットするまではメインディレクトリへ戻せる
4. 移さないもの: `.gitignore` で無視されているファイル

**回答を待つ間は、移す変更に関わらない作業を進める。** 2-5 の Issue の文書の移行は移した後でないと打てない
（[2-5](../SKILL.md#2-5-issue-の文書を確かめる) の冒頭の理由）。進められる作業が無ければ、進行を管理する担当（conductor や
オーガナイザー）に回答を待っていることを伝える。

「移さない」が選ばれたら、worktree には何も書かずに作業を進める。

## 3. 移す

承認を受けたら、次を 1 回の Bash の呼び出しで打つ。

```bash
target="$main_dir/.worktrees/<ブランチ名>"
ref="refs/ndf/moved/<ブランチ名>"; tag="ndf-move-<ブランチ名>-$(date +%s)"
(
fail() { echo "中止: $*"; exit 1; }
[ -n "$(git -C "$main_dir" status --porcelain)" ] || { echo "移す変更が無い"; exit 0; }
! git -C "$main_dir" rev-parse -q --verify "$ref" >/dev/null || fail "前の移送が残っている: $ref"
[ -z "$(git -C "$target" status --porcelain --untracked-files=all)" ] || fail "移送先に変更がある"

# 3-1. 変更を保存し、メインディレクトリを HEAD の状態へ戻す
git -C "$main_dir" stash push --include-untracked -m "$tag" || fail "保存できない。メインディレクトリの変更はそのまま"

# 3-2. 保存したものを専用の ref へ移す。stash の一覧はほかのセッションと共有で、取り出されることがあるため
sha=$(git -C "$main_dir" stash list --format='%H %gs' | awk -v t="$tag" 'index($0, t) {print $1; exit}')
[ -n "$sha" ] || fail "保存した stash が見つからない: $tag"
git -C "$main_dir" update-ref "$ref" "$sha" || fail "ref を作れない。保存した内容は stash の $tag にある"
n=$(git -C "$main_dir" stash list --format='%gd %gs' | awk -v t="$tag" 'index($0, t) {print $1; exit}')
git -C "$main_dir" stash drop -q "$n" || echo "注意: stash の $tag を消せなかった。中身は $ref と同じ"

# 3-3. 移送先へ当てる
git -C "$target" stash apply --index "$ref" || fail "移送先へ当てられない。保存した内容は $ref にある"
echo "移送: 済み"
)
```

`中止:` で止まったときと、打つ前に止まっていた移送を見つけたときは、4 の表で状態を見分けて続きから進める。
3-3 が出す移送先の状態を見て、1 で示した対象が載っていることを確かめる。承認の後に変わったファイルがあれば、利用者に知らせる。

## 4. 止まったとき・片付け

状態は、ref の有無・stash の一覧・両側の `git status --short` で見分ける。

| 状態 | 見分け方 | すること |
| --- | --- | --- |
| 保存の前に止まった | ref が無く、`git stash list` に `ndf-move-<ブランチ名>-` が無い。メインディレクトリに変更が残っている | 原因を解消し、1 からやり直す |
| ref を作る前に止まった | ref が無く、`git stash list` に `ndf-move-<ブランチ名>-` がある | その stash の `%H` で `git -C "$main_dir" update-ref <ref> <sha>` を打ち、その stash を消して、3-3 の 1 行を打つ |
| 当てる前に止まった | ref があり、移送先に変更が無い | 3-3 の 1 行（`git -C "$target" stash apply --index "$ref"`）を打つ |
| 当てる途中で止まった（衝突など） | ref があり、3-3 が `中止:` を出した。移送先の `git status --short` に衝突のファイル（`UU` など）がある | 移送先の状態と衝突したファイルを利用者に報告する。ref は消さない |
| 移し終えた | ref があり、3-3 が `移送: 済み` を出した。移送先に衝突が無く、対象が載っている | 移送先で変更をコミットした後に、ref を消す（`git -C "$main_dir" update-ref -d "$ref"`） |

メインディレクトリへ戻すときは、`git -C "$main_dir" stash apply --index "$ref"` を打つ。メインディレクトリが保存したときの HEAD の
ままなら、衝突せずに元の状態へ戻る。ref を消すのは、移した変更が移送先のコミットに入ってからにする。それまでは ref が、
移した変更の唯一の保存先になることがあるためである。
