# 行いの縛り（local-env）

`SKILL.md` の `restraint.sh` の行が、Skill を開いたときに出す文。ふだんは縛りの名前の下の文を、ミッションのセッション（環境変数
`NDF_MISSION_SESSION`）では `mission` の下の文を出す（無ければ、決まりが無いことを伝える 1 文）。

<!-- restraint: remove-consent -->
**`remove` の前に、消えるものを示して利用者に確かめる**（`AskUserQuestion` の `metadata.source` は `ndf-ask:irreversible`）。`status` の `storage_mb.data` の大きさと、DB に手で入れたデータも消えて戻せないことを書く。この作業の中で自分が立てた環境で、利用者がまだ触っていないなら、確かめずに消してよい。`stop` は確かめない。
<!-- mission -->
`remove` は、自分が立てた環境なら確かめずに打ってよい。利用者が入れたデータがありそうなら、消したことを報告に書く。
