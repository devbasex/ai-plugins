# メインディレクトリに残った変更を移す

セッション開始時に、メインディレクトリに未コミットの変更が提示されたときに、それを worktree へ移す手順である。
いつ行うか、何を承認するかは [SKILL.md の 3](../SKILL.md#3-メインディレクトリに残った変更を移す) にある。ここでは打つコマンドと、
その理由を書く。`$main_dir` はメインディレクトリのパスである。

## 1. 調べる

次を 1 回の Bash の呼び出しで打つ。`files` には、`??` の行のうち移す追跡していないファイルのパスを書く
（無ければ空にする）。何も書き込まない。

```bash
target="$main_dir/.worktrees/<ブランチ名>"
files=(<移す追跡していないファイルのパス>)

# 1-1. 移す対象。追跡していないファイルはディレクトリでまとめずに出す
git -C "$main_dir" status --short --untracked-files=all

# 1-2. 指紋。ステージ済みの差分・working tree の差分・移すファイルの中身から作る
{ git -C "$main_dir" diff --cached --binary; echo; git -C "$main_dir" diff --binary; echo
  ((${#files[@]})) && (cd "$main_dir" && sha256sum -- "${files[@]}"); } | sha256sum | cut -c1-16

# 1-3. 移送先に同じパスが既にある追跡していないファイル
for f in "${files[@]}"; do
  if [ -e "$target/$f" ] || [ -L "$target/$f" ]; then
    cmp -s -- "$main_dir/$f" "$target/$f" && echo "移送先に同じ中身: $f" || echo "移送先に別の中身: $f"
  fi
done

# 1-4. 捨てるときに HEAD のファイルを戻すと消える、追跡していない内容（ふさいでいるパス）
{ git -C "$main_dir" diff --cached --name-only --no-renames --diff-filter=D -z HEAD
  git -C "$main_dir" diff --name-only --no-renames --diff-filter=D -z; } |
while IFS= read -r -d '' p; do
  { [ -e "$main_dir/$p" ] || [ -L "$main_dir/$p" ]; } && printf 'ふさいでいる: %s\n' "$p"
  while [ "$p" != "${p%/*}" ]; do
    p=${p%/*}
    { [ -L "$main_dir/$p" ] || { [ -e "$main_dir/$p" ] && [ ! -d "$main_dir/$p" ]; }; } && printf 'ふさいでいる: %s\n' "$p"
  done
done | sort -u
```

1-2 の指紋は、質問の後に利用者がメインディレクトリを編集したことを 3 で見つけるために記録する。利用者には見せなくてよい。

1-3 で「別の中身」と出たファイルは移さない。`files` から外し、元と先の両方を残す。上書きすると、移送先にだけあった
内容が戻せなくなるためである。「同じ中身」のファイルは、既に移した扱いにする。

1-4 は、追跡しているファイルを削除したパス（またはその親のパス）を、追跡していないファイルやディレクトリがふさいでいる箇所を
出す。`git reset --hard HEAD` は、HEAD のファイルを戻すときにそれらを消す。ふさいでいるパスがすべて `files` にある
通常のファイルでなければ、捨てる選択肢を出さない。承認を受けていない内容をリセットで消さないためである。

## 2. 承認を受ける

次を示して、AskUserQuestion で聞く。選択肢は「移して、確かめた後に元を捨てる」「移すだけにし、元は残す」「移さない」の
3 つとする。1-4 で捨てられないと分かったときは、1 つ目を出さず、その理由を書く。

1. 移送元: メインディレクトリのパスと、1-1 の行。ステージ済み・working tree それぞれの差分の対象ファイル
2. 移送先: worktree のパスと、追跡していないファイルを複製する先のパス。1-3 で移さないファイルとその理由
3. 捨てるもの: メインディレクトリで元に戻す変更と、消す追跡していないファイルのパス（`files` のパス）
4. 捨てる条件: 移した変更が移送先にあると確かめられ（3-4）、メインディレクトリの変更が質問のときから変わっていないときだけ
   捨てる。変わっていたら捨てずに聞き直す

**回答を待つ間は、移す変更に関わらない作業を進める。** 2-5 の Issue の文書の移行は移した後でないと打てない
（[2-5](../SKILL.md#2-5-issue-の文書を確かめる) の冒頭の理由）。進められる作業が無ければ、進行を管理する担当（conductor や
オーガナイザー）に回答を待っていることを伝える。

「移さない」が選ばれたら、worktree には何も書かずに作業を進める。

## 3. 移して確かめ、承認されていれば捨てる

承認を受けたら、次を 1 回の Bash の呼び出しで打つ。`files` は 1 と同じ値、`fp_q` は 1-2 の指紋、`discard` は
1 つ目の選択肢なら `yes`、2 つ目なら `no` を書く。

```bash
target="$main_dir/.worktrees/<ブランチ名>"
files=(<1 と同じパス>); fp_q=<1-2 の指紋>; discard=<yes|no>
(
fail() { echo "中止: $*"; exit 1; }
fp() { { git -C "$main_dir" diff --cached --binary; echo; git -C "$main_dir" diff --binary; echo
  ((${#files[@]})) && (cd "$main_dir" && sha256sum -- "${files[@]}"); } | sha256sum | cut -c1-16; }
staged() { git -C "$main_dir" diff --cached --binary; }
unstaged() { git -C "$main_dir" diff --binary; }
blocking() {   # 1-4 と同じ
  { git -C "$main_dir" diff --cached --name-only --no-renames --diff-filter=D -z HEAD
    git -C "$main_dir" diff --name-only --no-renames --diff-filter=D -z; } |
  while IFS= read -r -d '' p; do
    { [ -e "$main_dir/$p" ] || [ -L "$main_dir/$p" ]; } && printf '%s\n' "$p"
    while [ "$p" != "${p%/*}" ]; do
      p=${p%/*}
      { [ -L "$main_dir/$p" ] || { [ -e "$main_dir/$p" ] && [ ! -d "$main_dir/$p" ]; }; } && printf '%s\n' "$p"
    done
  done | sort -u
}

[ "$(fp)" = "$fp_q" ] || fail "質問の後にメインディレクトリの変更が変わった"

# 3-1. ステージ済みの差分を、worktree のインデックスと working tree へ当てる。当て済みなら飛ばす
if ! git -C "$main_dir" diff --cached --quiet; then
  staged | git -C "$target" apply --cached --check -R 2>/dev/null \
    || staged | git -C "$target" apply --index || fail "ステージ済みの差分を当てられない"
fi

# 3-2. working tree の差分を、worktree の working tree だけへ当てる。当て済みなら飛ばす
if ! git -C "$main_dir" diff --quiet; then
  unstaged | git -C "$target" apply --check -R 2>/dev/null \
    || unstaged | git -C "$target" apply || fail "working tree の差分を当てられない"
fi

# 3-3. 追跡していないファイルを複製する。移送先にあるものは上書きしない
for f in "${files[@]}"; do
  if [ -e "$target/$f" ] || [ -L "$target/$f" ]; then
    cmp -s -- "$main_dir/$f" "$target/$f" || fail "移送先に別の中身のファイルがある: $f"
  else
    mkdir -p -- "$(dirname -- "$target/$f")" && cp -p -- "$main_dir/$f" "$target/$f" || fail "複製できない: $f"
  fi
done

# 3-4. 移した変更が移送先にあるかを確かめる
git -C "$main_dir" diff --cached --quiet || staged | git -C "$target" apply --cached --check -R \
  || fail "ステージ済みの変更が worktree のインデックスに無い"
git -C "$main_dir" diff --quiet || unstaged | git -C "$target" apply --check -R \
  || fail "working tree の変更が worktree の working tree に無い"
for f in "${files[@]}"; do cmp -s -- "$main_dir/$f" "$target/$f" || fail "中身が違う: $f"; done
echo "移送: 確かめた"

[ "$discard" = yes ] || exit 0

# 3-5. 捨てる直前に確かめ直す。ふさいでいるパスがすべて files にある通常のファイルか、指紋が質問のときと同じか
while IFS= read -r b; do
  printf '%s\n' "${files[@]}" | grep -qxF -- "$b" && [ -f "$main_dir/$b" ] && [ ! -L "$main_dir/$b" ] \
    || fail "承認を受けていない内容をリセットが消す: $b"
done < <(blocking)
[ "$(fp)" = "$fp_q" ] || fail "捨てる前にメインディレクトリの変更が変わった"

# 3-6. メインディレクトリ側を元へ戻し、承認を受けた追跡していないファイルだけを消す
git -C "$main_dir" reset --hard HEAD
for f in "${files[@]}"; do rm -f -- "$main_dir/$f"; done
echo "元の変更: 捨てた"
)
```

3-1・3-2 は、差分を逆向きに当てられるか（`apply --check -R`）で当て済みかを見る。当て済みなら飛ばすので、途中で止まった後に
原因を解消し、同じブロックをもう一度実行すれば続きから進む。差分の有無を先に見るのは、差分が無いと `git apply` が入力なしとして
失敗するためである。

3-4 は、両側の `git diff` の出力全体を比べない。出力には blob の ID や前後の行も入るため、スプリントブランチで同じファイルの
別の箇所が変わっていると、正しく移せても一致しない。代わりに、移した差分を移送先で逆向きに当てられるかを、インデックスと
working tree のそれぞれで見る。

差分はファイルに書かず、パイプで渡す。一時ファイルに書くと、`umask 022` の環境では同じマシンの別のユーザーが、差分に含まれる
未公開の変更や認証情報を読めるためである。ステージ済みの内容と working tree の内容を別々に移すのは、`git diff HEAD` で
1 つにまとめると、ステージした後に working tree だけを書き換えたファイルが、移送先に後の内容しか残らないためである。

`git checkout -- .` ではなく `git reset --hard HEAD` を使うのは、前者が `git add` 済みの変更を戻さないためである。

**`中止:` が出たら、メインディレクトリの変更はそのまま残っている。** 出た理由と worktree の状態を利用者に報告する。
「変わった」で止まったときは、1 からやり直して聞き直す。ほかの理由で止まったときは、原因を解消して 3 をもう一度実行する。

移した後、両側の状態を `git status --short` で確かめる。捨てたときはメインディレクトリが元へ戻り、worktree に変更が
載っていることを見る。
