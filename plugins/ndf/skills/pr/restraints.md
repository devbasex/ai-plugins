# 行いの縛り（pr）

`SKILL.md` の `restraint.sh` の行が、Skill を開いたときに出す文。ふだんは縛りの名前の下の文を、ミッションのセッション（環境変数
`NDF_MISSION_SESSION`）では `mission` の下の文を出す（無ければ、決まりが無いことを伝える 1 文）。

<!-- restraint: default-branch -->
**制約**: デフォルトブランチ(main, masterなど)で直接コミット禁止

<!-- restraint: consent -->
## push / PR 作成前の同意取得（必須）

push と PR 作成は取り消しに追加の操作が要る書き込みである。自然文のリクエストでも起動するため、この手順で守る。

**手順 3（push）と手順 4（PR 作成）の直前に、手順 1 で確かめた次の内容を提示する。**

- push 先のブランチ名と、PR の宛て先ブランチ
- コミット対象のファイル一覧と変更量（`git status --short` と `git diff --stat`）
- 使用するコミットメッセージ
- 既存 PR の有無（新規作成なのか、既存 PR の更新なのか）

同意の扱い:

- リクエストが push と PR 作成まで明示的に含む（`/ndf:pr` の明示起動、「コミットしてPRを作って」等）なら、
  リクエストを同意とみなす。提示は行い、結果報告に含める
- 作業の流れで暗黙に起動したとき、push 先が fork・他のリポジトリなら、提示したうえで**明示的な同意を得てから push する**
  （`AskUserQuestion` の `metadata.source` は `ndf-ask:redline:C5`）。同意が無ければ commit までで止める
- 暗黙に起動して push 先が開発対象と同じリポジトリなら、問わずに AI が決め、決めたことと理由を結果報告に書く
<!-- mission -->
## 他のリポジトリへ push するとき

開発対象リポジトリへの push と PR 作成は、同意を求めずに行う。push 先が fork・他のリポジトリなら、リクエストが push を明示して
いない限り、push 先・ファイルの一覧・メッセージを提示し、明示的な同意（`AskUserQuestion` の `metadata.source` は `ndf-ask:redline:C5`）を
得てから push する。

<!-- restraint: branch -->
- 今のブランチがベースブランチ（ブランチ戦略の設定の `branches.base`）か既定ブランチ: `/ndf:worktree` で worktree を用意し、
  そこへ移ってから打ち直す（入れ子の worktree は作らない）
- 宛て先が既定ブランチでも設定のブランチでもない検証ブランチ（`qa/*` 等）: 警告を出して
  `ndf-policies` の [references/cherry-pick.md](../ndf-policies/references/cherry-pick.md) の手順へ誘導し、利用者が明示的に継続を指示したときだけ進める
<!-- mission -->
- 今のブランチがベースブランチか既定ブランチでも、そのまま続けてよい（ブランチを分けるなら `/ndf:worktree`）
- 宛て先が検証ブランチ（`qa/*` 等）なら、一部のコミットだけを届ける手順が `ndf-policies` の [references/cherry-pick.md](../ndf-policies/references/cherry-pick.md) にある

<!-- restraint: push-consent -->
### 3. 同意の確認と push

「push / PR 作成前の同意取得」に従って提示し、同意を確認してから打つ。
<!-- mission -->
### 3. push
