次の Issue の作業の途中で、変更の性質（影響と仕様の変化）を差分から判定し直してください。ファイルは変えずに、読むだけにしてください。

- 作業場所: {worktree}
- 今のモード: {mode}（{reason}）
- 今の時点: {label}
- 差分: 下の「差分」に載せた（ここまでに直した文書とコード）。Bash は使えない。ファイルの中身は Read・Grep・Glob で読む
- Issue と差分を材料に、下の表ごとに上から順に見て、最初に当たった値を採る。迷ったら今の値（影響は {impact_now}、仕様の変化は {spec_change_now}）を採る

影響（impact。誤っていたとき、害はどれだけ大きく、戻しにくいか）:

{impact}

仕様の変化（spec_change。人が知っておくべき仕様がどれだけ変わるか）:

{spec_change}

返すもの: impact と spec_change は選んだ値、reason はどの条件に当たったかを Issue と同じ言語で 1 文。

# Issue #{number}: {title}

{body}

# 差分

```diff
{diff}
```
