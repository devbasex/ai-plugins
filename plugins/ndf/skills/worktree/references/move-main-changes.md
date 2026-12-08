# メインディレクトリに残った変更を移す

セッション開始時に、メインディレクトリに未コミットの変更が提示されたときに、それを worktree へ移す手順である。
いつ行うか、何を承認するかは [SKILL.md の 3](../SKILL.md#3-メインディレクトリに残った変更を移す) にある。ここでは打つコマンドと、
その理由を書く。

移す変更は `git stash push --include-untracked` で 1 つのコミットとして保存し、専用の ref から `git stash apply --index` で
worktree へ当てる。Git に任せるのは、次の扱いを手書きのコマンドで正しくそろえられないためである。

| 扱い | どうなるか |
| --- | --- |
| シンボリックリンク | Git はリンク文字列だけを保存し、参照先を開かない。移送先にもリンクとして作る |
| 実行権限 | 保存し、移送先にも付ける |
| ステージ済みと未ステージ | 別々に保存し、`--index` で移送先のインデックスと working tree へそれぞれ戻す |
| 移送先で変わったファイル | 保存したときの HEAD を基点に 3-way マージで当てる。同じ形の別の箇所へずれて当てない。当てられなければ衝突として止まる |
| 削除した追跡ファイルの場所をふさぐ、追跡していないファイル | 一緒に保存し、失わない |
| 削除した追跡ファイルの場所をふさぐ、`.gitignore` で無視されているファイル | 保存されず、保存の後の `reset --hard` で消える。見つけたら移さない |
| 秘密の候補（名前で見分ける） | 既定では移さず、メインディレクトリに残す。含めるときは C1 として聞く |
| 承認の後に加わった変更 | 保存の前と後で、承認のときの指紋と比べる。違えば保存したものをメインディレクトリへ戻し、聞き直す |

`.gitignore` で無視されているファイルは移さず、メインディレクトリに残す。

## 共通の定義

1・3・4 の Bash の呼び出しは、先頭に次の定義をそのまま書いてから打つ。`<ブランチ名>` は移送先の worktree のブランチ、
`spec` の `':!<パス>'` は移さない秘密の候補のパスである（1 で決める。無ければ `spec=(.)`）。

```bash
set -o pipefail
main_dir="<メインディレクトリ>"; br="<ブランチ名>"; target="$main_dir/.worktrees/$br"
ref="refs/ndf/moved/$br"; done_ref="refs/ndf/moved-applied/$br"
spec=(. ':!<移さない秘密の候補のパス>')
fail() { echo "中止: $*"; exit 1; }
cd "$main_dir" || fail "メインディレクトリを開けない"

# 移す対象の指紋。ステージ済み・未ステージの差分と、移す追跡していないファイルの種類と blob の ID から作る。
# リンクはリンク文字列から ID を作り、参照先を開かない
fp_main() {
  local u r=() ids p m i=0
  git diff --cached --binary --no-ext-diff --no-color -- "${spec[@]}" || return 1
  git diff --binary --no-ext-diff --no-color -- "${spec[@]}" || return 1
  mapfile -d '' u < <(git ls-files -z -o --exclude-standard -- "${spec[@]}"); wait $! || return 1
  for p in "${u[@]}"; do [ -L "$p" ] || r+=("$p"); done
  if ((${#r[@]})); then mapfile -t ids < <(printf '%s\n' "${r[@]}" | git hash-object --stdin-paths); wait $! || return 1; fi
  for p in "${u[@]}"; do
    if [ -L "$p" ]; then printf '120000 blob %s\t%s\0' "$(readlink -n -- "$p" | git hash-object --stdin)" "$p"
    else if [ -x "$p" ]; then m=100755; else m=100644; fi; printf '%s blob %s\t%s\0' "$m" "${ids[$i]}" "$p"; i=$((i+1)); fi
  done | sort -z
}
# 保存したコミット（$1）から、fp_main と同じ形の指紋を作る
fp_saved() {
  git diff --binary --no-ext-diff --no-color "$1^1" "$1^2" || return 1
  git diff --binary --no-ext-diff --no-color "$1^2" "$1" || return 1
  if git rev-parse -q --verify "$1^3" >/dev/null; then git ls-tree -r -z "$1^3" | sort -z; fi
}
fp() { "$@" | sha256sum | cut -c1-16; }

# 削除した追跡ファイルの場所（またはその親）を、無視されているファイルがふさいでいたらパスを出す
blocked_ignored() {
  local d p q out
  mapfile -d '' d < <(git diff --cached --name-only --no-renames --diff-filter=D -z HEAD && git diff --name-only --no-renames --diff-filter=D -z)
  wait $! || return 1
  for p in "${d[@]}"; do
    q=$p
    while :; do
      if [ -L "$q" ] || { [ -e "$q" ] && { [ "$q" = "$p" ] || [ ! -d "$q" ]; }; }; then
        out=$(git ls-files -o -i --exclude-standard -- "$q") || return 1
        [ -z "$out" ] || printf '%s\n' "$q"
      fi
      [ "$q" = "${q%/*}" ] && break; q=${q%/*}
    done
  done
}

# 移送先の確かめ。ブランチが $br で、追跡ファイルの変更が無く、移すファイルと同じパスに追跡していないものが無いこと。
# 追跡しているものは 3-way マージが扱う
target_check() {
  local p q rc a
  [ "$(git -C "$target" symbolic-ref -q --short HEAD)" = "$br" ] || { echo "移送先のブランチが $br でない"; return 1; }
  git -C "$target" diff --quiet HEAD; rc=$?
  [ "$rc" -eq 0 ] || { [ "$rc" -eq 1 ] && echo "移送先に追跡ファイルの変更がある"; return 1; }
  mapfile -d '' a < <(git ls-files -z -o --exclude-standard -- "${spec[@]}" && git diff --cached --name-only --diff-filter=A -z -- "${spec[@]}")
  wait $! || return 1
  for p in "${a[@]}"; do
    q=$p
    while :; do
      if { [ -L "$target/$q" ] || { [ -e "$target/$q" ] && { [ "$q" = "$p" ] || [ ! -d "$target/$q" ]; }; }; } \
        && ! git -C "$target" ls-files --error-unmatch -- "$q" >/dev/null 2>&1; then
        echo "移送先に、追跡していない同じパスがある: $q"; return 1
      fi
      [ "$q" = "${q%/*}" ] && break; q=${q%/*}
    done
  done
}
```

移送先に許す変更は、追跡していないファイルだけである。2-4 で移した要求仕様書がこれに当たる。移すファイルと同じパスが
移送先にあると、Git は当てる途中で止まり、一部だけを書き戻すことがある。そのため、保存より前に止める。

## 1. 調べる

先に、移す対象の名前を見て、秘密の候補を決める。`.env`・`*.pem`・`*.key`・`id_*`・名前に `credential`・`secret`・`token` を
含むファイルなどが当たる。中身は開かない。候補は `spec` に `':!<パス>'` で足す。

次を、共通の定義の後に続けて 1 回の Bash の呼び出しで打つ。何も書き込まない。

```bash
git status --short --untracked-files=all                 # 移す対象と、秘密の候補
blocked_ignored || fail "調べられない"                    # 出力があれば移さない
target_check || fail "移送先を確かめられない"             # 中止なら移さない
! git rev-parse -q --verify "$ref" >/dev/null || fail "前の移送が残っている（4 へ）"
fp fp_main || fail "指紋を作れない"                       # 3 で使う指紋
```

`blocked_ignored` が何かを出したとき、`target_check` が中止したときは移さない。理由と該当するパスを利用者に知らせ、
メインディレクトリの変更はそのまま残す。最後の行の出力（16 文字）が指紋である。3 で使う。

## 2. 承認を受ける

`AskUserQuestion` で聞く。秘密の候補があれば区分 `ndf-ask:redline:C1`（秘密に触れる）、無ければ `ndf-ask:redline:C3`
（利用者のデータを変える・移す）を付ける。区分の付け方と、並列開発計画のレーンや人のいない実行での扱いは
[asking.md](../../development-workflow/references/asking.md) に従う。承認の回答を受け取ってから 3 を打つ。

質問には次を書く。秘密の候補は、パスだけを書き、中身を書かない。

1. 移送元: メインディレクトリのパスと、1 の 1 行目の出力（秘密の候補を除いたもの）
2. 移送先: worktree のパスとブランチ
3. 移した後: 移した変更はメインディレクトリから消え、ref `refs/ndf/moved/<ブランチ名>` と Git の stash の一覧に残る。
   worktree でコミットするまでは、メインディレクトリへ戻せる
4. 移さないもの: 秘密の候補のパスと、`.gitignore` で無視されているファイル。どちらもメインディレクトリに残る
5. 承認の後にメインディレクトリが変わったら、移さずに聞き直す

選択肢は「秘密の候補を除いて移す」「移さない」とする。秘密の候補があるときは「秘密の候補も含めて移す」を足す。
これが選ばれたら、`spec` を `(.)` にして 1 の最後の行をもう一度実行し、新しい指紋で 3 を打つ。

**回答を待つ間は、移す変更に関わらない作業を進める。** 2-5 の Issue の文書の移行は移した後でないと打てない
（[2-5](../SKILL.md#2-5-issue-の文書を確かめる) の冒頭の理由）。進められる作業が無ければ、進行を管理する担当（conductor や
オーガナイザー）に回答を待っていることを伝える。

「移さない」が選ばれたら、worktree には何も書かずに作業を進める。

## 3. 移す

承認を受けたら、共通の定義の後に次を続けて、1 回の Bash の呼び出しで打つ。`fp_q` は 1 の指紋である。

```bash
fp_q=<1 の指紋>; tag="ndf-move-$br-$fp_q"
! git rev-parse -q --verify "$ref" >/dev/null || fail "前の移送が残っている（4 へ）"
target_check || fail "移送先を確かめられない。何も変えていない"
b=$(blocked_ignored) || fail "調べられない。何も変えていない"
[ -z "$b" ] || fail "無視されているファイルが削除した場所をふさいでいる。何も変えていない: $b"
[ "$(fp fp_main)" = "$fp_q" ] || fail "承認の後にメインディレクトリが変わった。何も変えていない（1 から聞き直す）"

# 3-1. 保存し、メインディレクトリを HEAD の状態へ戻す
git stash push --include-untracked -m "$tag" -- "${spec[@]}" || fail "保存できない。git stash list で $tag を探して 4 へ"
sha=$(git stash list --format='%H %gs' | awk -v t="$tag" 'index($0, t) {print $1; exit}')
[ -n "$sha" ] || fail "保存した stash が見つからない: $tag（4 へ）"
git update-ref "$ref" "$sha" || fail "ref を作れない。保存した内容は stash の $tag にある（4 へ）"

# 3-2. 保存したものが承認の対象と同じかを、指紋で比べる。違えばメインディレクトリへ戻す
if [ "$(fp fp_saved "$sha")" != "$fp_q" ]; then
  git stash apply --index "$sha" && git update-ref -d "$ref" \
    && fail "保存の直前に変わった。メインディレクトリへ戻した（1 から聞き直す）"
  fail "保存の直前に変わり、メインディレクトリへ戻せない。保存した内容は $ref にある（4 へ）"
fi

# 3-3. 移送先へ当て、当てたことを ref に記録する
git -C "$target" stash apply --index "$sha" || fail "移送先へ当てられない。保存した内容は $ref にある（4 へ）"
git update-ref "$done_ref" "$sha" || fail "当てたが記録できない。原因を解消して git update-ref \"$done_ref\" $sha を打つ"
echo "移送: 済み"; git -C "$target" status --short
```

stash の一覧の項目は消さない。一覧はほかのセッションと共有で、位置（`stash@{n}`）は並行する `stash push` や `drop` で
ずれる。位置で消すと、ほかのセッションの項目を消すことがある。項目のメッセージは `ndf-move-<ブランチ名>-<指紋>` で、
4 で状態を見分けるのにも使う。

## 4. 止まったとき・取り消し・片付け

**状態は、2 つの ref と stash の一覧から見分ける。** 端末の出力やセッションの記憶には頼らない。共通の定義の後に次を打つ。

```bash
git rev-parse -q --verify "$ref"; git rev-parse -q --verify "$done_ref"
git stash list --format='%H %gs' | grep -F "ndf-move-$br-"
git status --short; git -C "$target" status --short
```

| 状態 | 見分け方 | すること |
| --- | --- | --- |
| 保存の前に止まった | ref が無く、1 で見た変更がメインディレクトリに残っている | メインディレクトリの変更はそのまま残っている。原因を解消し、1 からやり直す |
| ref を作る前に止まった | ref が無く、1 で見た変更がメインディレクトリから消えている | stash の一覧の `ndf-move-<ブランチ名>-` の項目を、新しい順に日時（`git stash list --format='%H %ci %gs'`）つきで利用者に示し、どれがこの移送かを確かめる。項目は前の移送の分も残っているためである。確かめた項目の `%H` を `sha` に、メッセージの末尾を `fp_q` にして、`git update-ref "$ref" "$sha"` を打ち、3 の 3-2 から続ける |
| 当てる前に止まった | ref があり、`done_ref` が無い。移送先の `git diff --quiet HEAD` が 0 で、`git ls-tree -r --name-only "$ref^3"` のパスが移送先に無い（`$ref^3` は追跡していないファイルを保存したときだけある） | `sha=$(git rev-parse "$ref")` として 3 の 3-3 から続ける |
| 当てる途中で止まった | ref があり、`done_ref` が無い。上の行に当たらない | 下の「移送先から取り除く」で戻すか、衝突（`UU` など）を解いて `git update-ref "$done_ref" "$ref"` を打つ。どちらにするかは、移送先の状態を示して利用者に聞く |
| 当てた後に止まった・移し終えた | ref と `done_ref` が同じコミットを指す | 移送先で変更をコミットしたら、下の「片付け」をする |

### 移送先から取り除く

当てる途中で止まったときに、移送先からこの移送が書いたものだけを取り除く。取り除く前に、対象のパスを示して利用者の
承認を受ける（`ndf-ask:redline:C4`）。止まった後に利用者が同じパスを編集していれば、その編集も消えるためである。

```bash
sha=$(git rev-parse "$ref") || fail "ref が無い"
mapfile -d '' t < <(git diff --name-only --no-renames -z "$sha^1" "$sha^2" && git diff --name-only --no-renames -z "$sha^1" "$sha")
wait $! || fail "対象を出せない"
for p in "${t[@]}"; do
  if git -C "$target" cat-file -e "HEAD:$p" 2>/dev/null; then git -C "$target" restore --source=HEAD --staged --worktree -- "$p" || fail "戻せない: $p"
  else git -C "$target" rm -q --cached --ignore-unmatch -- "$p" && rm -f -- "$target/$p" || fail "消せない: $p"; fi
done
# 追跡していないファイルは、種類・権限・中身が保存したものと同じときだけ消す。違えば残して知らせる
if git rev-parse -q --verify "$sha^3" >/dev/null; then
  while IFS= read -r -d '' e; do
    m=${e%% *}; id=${e#* blob }; id=${id%%$'\t'*}; p=${e#*$'\t'}
    if [ -L "$target/$p" ]; then now="120000 $(readlink -n -- "$target/$p" | git hash-object --stdin)"
    elif [ -f "$target/$p" ]; then
      if [ -x "$target/$p" ]; then now=100755; else now=100644; fi
      now="$now $(git -C "$target" hash-object -- "$p")"
    else continue; fi
    if [ "$now" = "$m $id" ]; then rm -f -- "$target/$p" || fail "消せない: $p"; else echo "残した（中身が違う）: $p"; fi
  done < <(git ls-tree -r -z "$sha^3")
fi
echo "移送先から取り除いた"
```

取り除いた後は、移送先は「当てる前に止まった」の状態になる。続けるなら 3 の 3-3 から、やめるなら下の「メインディレクトリへ戻す」へ進む。

### メインディレクトリへ戻す

保存したものをメインディレクトリへ戻すのは、次の 3 つがすべて成り立つときだけである。どれかが成り立たなければ戻さず、
メインディレクトリの状態を利用者に知らせる。移した後の利用者の編集に、保存したものを一部だけ重ねないためである。

1. メインディレクトリの HEAD が、保存したときの HEAD（`$ref^1`）と同じ
2. メインディレクトリの `git status --porcelain` が、移さなかった秘密の候補のほかに何も出さない
3. 保存した追跡していないファイル（`git ls-tree -r --name-only "$ref^3"`）のパスが、メインディレクトリに無い

成り立てば `git stash apply --index "$ref"` を打ち、`git update-ref -d "$ref"` で ref を消す。

### 片付け

移送先で変更をコミットした後に、2 つの ref を消す。`git update-ref -d "$done_ref" && git update-ref -d "$ref"`。
stash の一覧の項目は消さない（3 の最後の段落の理由）。
