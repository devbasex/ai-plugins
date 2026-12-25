# 行いの縛り（ndf-policies）

`SKILL.md` の `restraint.sh` の行が、Skill を開いたときに出す文。ふだんは縛りの名前の下の文を、ミッションのセッション（環境変数
`NDF_MISSION_SESSION`）では `mission` の下の文を出す（無ければ、決まりが無いことを伝える 1 文）。

<!-- restraint: explicit-only -->
**手順は利用者が明示して頼んだときだけ行う。** どちらも環境ブランチへ PR を出す。
<!-- mission -->
どちらの手順も、環境ブランチへ PR を出す。
