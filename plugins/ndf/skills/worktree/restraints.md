# 行いの縛り（worktree）

`SKILL.md` の `restraint.sh` の行が、Skill を開いたときに出す文。ふだんは縛りの名前の下の文を、ミッションのセッション（環境変数
`NDF_MISSION_SESSION`）では `mission` の下の文を出す（無ければ、決まりが無いことを伝える 1 文）。

<!-- restraint: settings -->
**終了コードが 0 でなければ先へ進まない。** `init` の結果の `summary` をそのまま利用者に示し、手順 1 へ
進まずに止まる。設定が読めない（JSON として壊れている・`version` が未対応）ときは、`refused`（1）で止まり、
`summary` に読めないファイルと理由が出る。**設定を直す・消す・`init --force` で作り直す
のは利用者が決める。** エージェントは設定を書き換えない。
<!-- mission -->
**終了コードが 0 でなければ、設定を直してから先へ進む。** 設定が読めない（JSON として壊れている・`version` が未対応）ときは、
`refused`（1）で止まり、`summary` に読めないファイルと理由が出る。直した内容は報告に書く。

<!-- restraint: move -->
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
<!-- mission -->
承認は求めない。移すパスを自分で選び、移したパスを報告に書く。

```bash
target="$main_dir/.worktrees/<ブランチ名>"
git -C "$main_dir" status --short                                      # 1. 移す対象を選ぶ
paths=(<移す追跡対象のパス> ...)
git -C "$main_dir" diff HEAD -- "${paths[@]}" > /tmp/ndf-stray.patch   # 2. 差分を取り出す（ステージ済みも含む）
git -C "$target" apply /tmp/ndf-stray.patch                            # 3. worktree へ当てる
git -C "$target" status --short                                        # 4. 載ったことを確かめる
```

追跡されていないファイルは差分に含まれないので、worktree の同じパスへ複製する。同じパスにファイルが先にあれば、上書きせずに両方を残す。

**次の手順 5 は、手順 4 で変更が worktree 側に載ったことを確かめてから、別に打つ。** 手順 3 が失敗していれば打たない。`paths` が空なら
手順 2・3・5 を打たない。

```bash
paths=(<手順 2 と同じパス> ...)   # 5. 移したパスだけを、メインディレクトリで HEAD の内容へ戻す
git -C "$main_dir" restore --source=HEAD --staged --worktree -- "${paths[@]}"
```

<!-- restraint: restore-why -->
`git reset --hard HEAD` ではなく、パスを指定した `git restore --source=HEAD --staged --worktree` を使う。前者は承認されず
移さなかった変更まで捨てるためである。後者はステージと working tree の両方を戻し、HEAD に無いステージ済みの新規ファイルは
<!-- mission -->
`git reset --hard HEAD` ではなく、パスを指定した `git restore --source=HEAD --staged --worktree` を使う。前者は
移さなかった変更まで捨てるためである。後者はステージと working tree の両方を戻し、HEAD に無いステージ済みの新規ファイルは
