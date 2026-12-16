---
name: merged
description: "After a PR was merged, fast-forward the main directory to the base branch, then clean up worktrees and branches with ndf worktree merged and ndf worktree sweep. Run only when the user explicitly types it（マージ後の片付け・/ndf:merged）."
argument-hint: "[PR番号...]"
disable-model-invocation: true
allowed-tools:
  - Bash
  - Read
---

# マージ後の片付け

人が `/ndf:merged` と打ったときのエントリポイント。片付けもメインディレクトリのマージもスクリプトが行い、この Skill は手順を持たない。

```bash
ndf worktree --cwd "$main_dir" merged [PR番号...]   # メインディレクトリへベースブランチを fast-forward でマージし、指定の PR の worktree とブランチ・テスト環境を片付ける
ndf worktree --cwd "$main_dir" sweep                # マージ済み・閉じた PR の残りをまとめて片付ける
```

- PR 番号は省いてよい。省いたときもメインディレクトリのマージとテスト環境の見回りは行う
- `merged` の結果で `kind` が `main_dir` の行が `kept`（未コミットの変更が塞いだ・fetch の失敗）か `stopped`（fast-forward できない）なら、`reason` をそのまま報告する
- `sweep` の結果の `items` と `warnings`（未コミットの変更・push していないコミットで残したもの）の読み方は [worktree の Skill](../worktree/SKILL.md) の「5. マージの後に片付ける」に従い、報告へそのまま写す
- 作業中のブランチへベースブランチをマージしたいときは、同じ Skill の「作業中のブランチへベースブランチをマージする」に従う
