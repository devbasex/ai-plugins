# 行いの縛り（issue-discovery）

`SKILL.md` の `restraint.sh` の行が、Skill を開いたときに出す文。ふだんは縛りの名前の下の文を、ミッションのセッション（環境変数
`NDF_MISSION_SESSION`）では `mission` の下の文を出す（無ければ、決まりが無いことを伝える 1 文）。

<!-- restraint: explicit-only -->
**利用者が明示的に指示したときだけ実行する。** 起票は他者が読む新しい内容を外へ出す操作なので、`/ndf:issue-discovery` を打ったことを実行の指示とする。
