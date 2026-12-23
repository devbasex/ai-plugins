次の Issue の作業の途中で、ここから後の工程のモードを切り替えるかを決めてください。ファイルは変えずに、読むだけにしてください。

- 作業場所: {worktree}
- 今のモード: {mode}（{reason}）
- 今の時点: {label}
- 差分: 下の「差分」に載せた（ここまでに変えたもの）。Bash は使えない。ファイルの中身は Read・Grep・Glob で読む
- Issue と差分を材料に、下の選択肢の条件に当たるかを見る。どれにも当たらないか、迷ったら stay を選ぶ

選択肢:

{options}
- stay: どれにも当たらない → モード {mode} のまま進む

返すもの: toward は選んだ選択肢（up・down・stay）、reason は選んだ理由の 1 文で、どの条件に当たったか（当たらなかったか）を Issue と同じ言語で書く。

# Issue #{number}: {title}

{body}

# 差分

```diff
{diff}
```
