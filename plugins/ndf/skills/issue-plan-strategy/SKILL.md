---
name: issue-plan-strategy
description: "Turn an issue into a plan, write the sprint plan for several issues, and run them through a release branch and multiple PRs. Use when designing or executing a plan, or when several issues are handed over at once（issueのplanを作って・planを実行・multi-PRで進めて・スプリント実行計画を作って・複数の課題をまとめて進めて）."
argument-hint: "[issue-path-or-url] (例: issues/i16.md, https://github.com/org/repo/issues/123)"
allowed-tools:
  - Bash
  - Read
  - Write
  - Edit
  - Glob
  - Grep
---

# issue → plan → multi-PR ワークフロー

1 つの issue から plan を作る際、推奨される PR が複数に分かれることは日常的に発生する。本 skill はその際の **release ブランチ + 個別 PR ブランチ + Draft PR 先行作成 + git worktree 並行開発 + レビュー運用** の標準フローを規定する。

本 skill は **plan の作成フェーズと plan の実行(実装)フェーズの両方** をカバーする。同じワークフローが「設計を起動する段階」と「設計に従って実装する段階」を貫通することで、作成者と実装者(あるいは将来の自分)が同じ手順を共有できる。

## 発動条件

| トリガ | 例 | 入る Step |
|---|---|---|
| スラッシュコマンド (引数あり) | `/ndf:issue-plan-strategy issues/foo.md`、`/ndf:issue-plan-strategy https://github.com/org/repo/issues/123` | Step 0 から |
| スラッシュコマンド (引数なし) | `/ndf:issue-plan-strategy` (現在ブランチで作業中の issue/plan を解析) | Step 0 から |
| 自動発動 (作成系) | 「この issue の plan を作って」「設計書を起動して」「PLAN42 の設計を起動して」 | Step 1〜2 |
| 自動発動 (実行系) | 「この plan を実装して」「PLAN42 を実行して」「multi-PR で進めて」「release branch を切って実装開始」 | Step 0 → 既存 plan を読み → Step 3 以降 |

引数で渡された issue / plan は **ファイルパス / URL / 番号** いずれでも受け付ける:

- ファイルパス (`issues/PLANxx_*.md`): 直接 Read
- チケットの URL / チケットを指す書き方（[課題管理ツールごとの事情の「2 チケットを指す書き方」](../development-workflow/references/issue-trackers.md#2-チケットを指す書き方)）/ 番号: チケットの題と本文を読む（コマンドは [課題管理ツールごとの事情の「3 チケットを読む」](../development-workflow/references/issue-trackers.md#3-チケットを読む)）
- それ以外の文字列: そのまま issue 本文として扱う

## スプリント実行計画

**複数の課題のまとまりを渡されたら、最初のスプリントを始める前にスプリント実行計画を書く。** 作業（課題のまとまり 1 つを
流すスプリント 1 つ）ごとの課題・触る場所・依存を JSON に並べ、`ndf lanes start <スプリント実行計画>` で始める。
作業はレーンの行に展開され、耐久ワークフローが 1 つずつ起動する。**課題のまとまりが 1 つなら書かない**（課題 1 件を
複数の Pull Request に分けるときも、`ndf progress new` で始める）。

同時に流せる作業は別のスプリント実行計画にして並列開発計画の別のレーンから指すこと・置く場所（メインディレクトリの
`.ndf/parallel/<計画名>/`、コミットしない）・始め方・見直し方・閉じ方・Markdown の表から移す手順は
[references/sprint-plan.md](references/sprint-plan.md) が持つ。

**並行の可否そのものはこの Skill が決めない。** 依存と本数の必須ルール・変更重複の目安（別のセクション / 足すだけ /
書き換え）は
[parallel-work.md](../development-workflow/references/parallel-work.md) にある。

## 並列開発計画

1 つのリポジトリで複数の開発ループかスプリントを tmux のレーンとして同時に進めるときは、並列開発計画を 1 度書く。
レーンごとの名前・最初の入力（`input`・`rows` か、スプリント実行計画を指す `sprint_plan`）・触る場所・依存を JSON の
ファイル 1 つに置き、計画とレーンのステートマシンを作る（`ndf lanes init <並列開発計画> [<スプリント実行計画>...]`）。
2 つの計画は同じ JSON の形で、共通の項目の書き方が同じである。形と検査は [references/parallel-plan.md](references/parallel-plan.md) にある。

## Step 0: 作成フェーズか実行フェーズか判定

最初に **既に plan ファイルが存在するか** で判定する。skill 内で `Glob` を使うのが第一選択 (例: `Glob('issues/*PLAN42*')`)。shell で確認する場合は:

```bash
# Issue の番号がある plan は issues/<番号の並び>/plan.md (123 は実値に置換)。
# issues/ の直下で、名前が番号を - でつないだだけのディレクトリのうち、123 と完全に一致する番号を含むものだけを拾う
# (issues/1234/ や issues/9123/、番号で始まらない補助ディレクトリは拾わない)
find issues -mindepth 2 -maxdepth 2 -name plan.md | grep -E '^issues/([0-9]+-)*123(-[0-9]+)*/plan\.md$'
# 番号を持たない plan は issues/ の直下 (PLAN42 / feature-name 部分は実値に置換)
find issues/ -maxdepth 1 -iname '*PLAN42*' -o -iname '*feature-name*'
```

| 状況 | 進むフェーズ |
|---|---|
| plan ファイルがない / issue しかない | **作成フェーズ** (Step 1〜2 へ) |
| plan ファイルがあり、release branch がない | **実行フェーズ・初期化** (Step 3 へ) |
| release branch も Draft PR も既にある | **実行フェーズ・継続** (Step 5 以降。worktree / 並行開発 / レビュー / merge を進める) |

実行フェーズで入った場合、既存 plan の **「PR 分割計画」セクション**を必ず Read してから Step 3 以降の自動化判断に使う。

## 全体フロー

```
            ┌─ 作成フェーズ ──────────────────────────────────────┐
issue 取得 ─┤                                                    │
            │  plan 作成 (必要なら plan モード) ─ 単一PR? ─ YES ─▶ implementation-plan + /ndf:pr で完了
            │                                          │
            │                                          NO
            └──────────────────────────────────────────┼──────────┘
                                                       ▼
            ┌─ 実行フェーズ ──────────────────────────────────────┐
既存 plan ─▶│  Step 3: release branch 作成 + Draft release PR     │
            │  Step 4: 個別 PR ブランチ作成 + 各 Draft PR (release base)
            │  Step 5: git worktree で並行開発 (依存関係を考慮)    │
            │  Step 6: 個別 PR ごとに /ndf:cross-review (原則必須) │
            │           → /ndf:fix → merge into release           │
            │  Step 7: release ブランチで結合テスト相当のレビュー │
            │  Step 8: release PR body 最終化 → Ready & merge      │
            └─────────────────────────────────────────────────────┘
```

QA / staging 等の検証環境向けには、個別 PR or release PR 単位で `/ndf:cherry-pick-pr` を別途実行する (Step 9)。

実行フェーズに途中から入った場合は、対応する Step の途中再開で構わない。各 Step の冒頭で **既に存在するブランチ / PR / worktree を `git branch -a` / `gh pr list` / `git worktree list` で確認**してから作業に入る。

## Step 1: issue 取得と plan 作成 (作成フェーズ専用)

> 実行フェーズで入った場合はこの Step をスキップし、既存 plan を Read して Step 3 へ進む。

1. 引数を解釈して issue 本文を取得する
2. `issues/` 配下に plan ファイルが既に存在するか `Glob` で確認する
3. なければ `/ndf:implementation-plan` の **プランフォーマット**に従って plan ファイルを作成する
   - Issue の番号があれば `issues/<番号>/plan.md`、無ければ英数のファイル名 (例: `issues/PLAN42_multi-pr-refactor.md`)
   - 内容に「複数 PR に分割する根拠」「PR 単位と依存関係」を必ず含める
4. 設計判断が重い場合は **Claude Code の plan モード** (ExitPlanMode を用いる読み取り専用フェーズ) に切り替えて十分検討してから実装へ進む

plan の構造は `/ndf:implementation-plan` を参照。本 skill では multi-PR を前提に **以下のセクションを追加**する:

```markdown
## PR 分割計画

| PR # | branch 名 | 概要 | 触るファイルとセクション | 設計の依存 | 実装の依存 |
|---|---|---|---|---|---|
| 1 | feature/PLAN42-schema | スキーマ追加 | `db/schema.sql`「注文」 | なし | なし |
| 2 | feature/PLAN42-api    | API 実装    | `api/orders.py` | PR1:収束 | PR1:マージ |
| 3 | feature/PLAN42-ui     | UI 実装     | `ui/orders.tsx` | PR1:収束 | なし |

release branch: `release/PLAN42`
base branch: <ベースブランチ>
```

**依存は工程の対で書く。** 「B の設計が A の決定を読む」（`A:収束`）と「B の実装が A の実装を
前提にする」（`A:マージ`）は別の依存で、**後者は B の設計を止めない**。NDF のスプリントでは、PR の単位と順序は
実装計画のレビューの単位の表が持ち、スプリント実行計画には書かない（[references/sprint-plan.md](references/sprint-plan.md) の
「書く時点と、書かないとき」）。

## Step 2: 単一 PR で足りるか判定

plan を書いた結果が以下のいずれかなら **release ブランチを作らず**、`/ndf:implementation-plan` + `/ndf:pr` の通常フローに切り替える:

- 変更ファイルが 1〜2 個で結合度が低い
- 1 PR で安全に review 可能 (差分 ~500 行以内が目安)
- 依存関係のある複数タスクが存在しない

複数 PR が妥当な場合 (スキーマ + API + UI、機能追加 + マイグレーション、複数モジュール横断 等) のみ Step 3 に進む。

## Step 3: release ブランチ + Draft PR 先行作成 (実行フェーズの開始点)

> 実行フェーズで自動発動した場合の最初の自動化対象。既に `release/<PLAN-ID>` ブランチや Draft PR が存在する場合は作成をスキップし、Step 4 へ進む。

### release ブランチ作成

```bash
git fetch origin <default-branch>
git checkout -b release/<PLAN-ID> origin/<default-branch>
git push -u origin release/<PLAN-ID>
```

release ブランチは統合先であり作業場所にならないため、メインディレクトリで作ってよい。
**実装を載せる個別 PR ブランチは Step 5 のworktree で開く** (`/ndf:worktree`)。

### レビュアー視点の原則 (release PR body の大前提)

個別 PR は AI による収束レビュー (`/ndf:cross-review` 等) で merge される。**人間のレビュアーが見るのは release PR だけ**であり、個別 PR の存在をレビュアーに意識させてはならない。したがって:

- release PR の body は **self-contained 必須**: 「何のために」(背景・解決したい課題) と「何を」(release ブランチ全体としての変更内容) を、**個別 PR を一切参照せずに**理解できる粒度で書く
- 個別 PR リンクの列挙を body の本文にしない。開発中の進捗管理に使う場合は `<details>` 折りたたみ内の補足情報に格下げする
- `/ndf:cross-review` の light rotation と同じ原則を適用する: 現状の差分・実装を反映し、内部用語 (PLAN-ID 運用、round、rotated 等) をレビュアー向け本文に漏らさない

### release → default の Draft PR を先行作成

```bash
gh pr create \
  --base <default-branch> \
  --head release/<PLAN-ID> \
  --draft \
  --title "release: <PLAN-ID> <概要>" \
  --body "$(cat <<'EOF'
## Summary
- (背景) なぜこの変更が必要か / 解決したい課題
- (変更内容) release ブランチ全体として何をするか
- plan: issues/<PLAN-ID>_xxx.md

## Test plan (結合観点のみ)
- [ ] 個別 PR では検出できない結合テスト項目

<details>
<summary>開発用: 個別 PR 進捗 (レビュー対象外)</summary>

- [ ] #<TBD> PR1: ...
- [ ] #<TBD> PR2: ...
- [ ] #<TBD> PR3: ...

</details>

<!-- I want to review in Japanese. -->
EOF
)"
```

Draft 作成時点では実装が進んでいないため body は plan ベースの暫定でよいが、Ready for review 前に **実装の最終形を反映した body へ最終化**する (Step 8 参照)。

release PR を **先に作る理由**: PR 番号が確定し、個別 PR の説明から参照できるため。

## Step 4: 個別 PR ブランチ + Draft PR 先行作成

> 既存ブランチは `git branch -a | grep "feature/<PLAN-ID>-"` で確認し、未作成のものだけ作る。Draft PR の存在は `gh pr list --base release/<PLAN-ID> --state all` で確認。

各 PR について **同じパターンで先に Draft PR まで作る**:

```bash
# release ブランチを base に個別ブランチを切る
git fetch origin release/<PLAN-ID>
git checkout -b feature/<PLAN-ID>-<scope> origin/release/<PLAN-ID>

# 空コミットで push して Draft PR を作る (base=release と HEAD が同一だと
# gh pr create が "No commits between ..." で失敗するため、差分ゼロのまま PR
# 作成のトリガにする目的で `--allow-empty` を使う)
git commit --allow-empty -m "chore: <PLAN-ID>-<scope> Draft PR 作成"
git push -u origin feature/<PLAN-ID>-<scope>

gh pr create \
  --base release/<PLAN-ID> \
  --head feature/<PLAN-ID>-<scope> \
  --draft \
  --title "feat: <PLAN-ID>-<scope> <概要>" \
  --body "$(cat <<'EOF'
## Summary
- plan: issues/<PLAN-ID>_xxx.md
- release PR: #<release-pr-number>
- 担当範囲: <scope>

## Test plan
- [ ] ...

<!-- I want to review in Japanese. -->
EOF
)"
```

完了後 release PR の本文を `gh pr edit` で更新し、`<details>` 内の開発用チェックリストに個別 PR 番号を埋める (body 本文には書かない)。

## Step 5: git worktree で並行開発

並行可能 (依存なし or mock で先行可) な PR は **git worktree** で同時に開く。置く場所は
`<メインディレクトリ>/.worktrees/<ブランチ名>` で、ブランチ名がそのままパスになる
(`/ndf:worktree`)。

```bash
# メインディレクトリ (default branch のまま) で
main_dir=$(dirname "$(cd "$(git rev-parse --git-common-dir)" && pwd -P)")
ndf places path worktrees --prepare --cwd "$main_dir"   # .worktrees/ を用意して git に無視させる
git worktree add "$main_dir/.worktrees/feature/<PLAN-ID>-schema" feature/<PLAN-ID>-schema
git worktree add "$main_dir/.worktrees/feature/<PLAN-ID>-ui"     feature/<PLAN-ID>-ui

# それぞれの worktree で別ターミナル / 別エージェントを起動
```

`git worktree add` を直接打つ前に、上の `ndf places path worktrees --prepare` で `.worktrees/` を用意する
(中の `*` の `.gitignore` が無視させる。根の `.gitignore` の登録は要らない。手順は `/ndf:worktree`)。

ガイドライン:

- **依存は工程の対で見る。** PR2 の実装が PR1 のマージを待つ場合でも、PR2 の**設計は待たない**
- **同じファイルを触っても、変更重複が「別のセクション」か「足すだけ」なら並行してよい。** 同じセクションを
  書き換える・移す・消す組だけ、後の PR の実装を先の PR のマージまで待つ（区分は
  [parallel-work.md](../development-workflow/references/parallel-work.md) の「変更重複の目安」）
- **競合は後からマージする側が解き、解いた後の head でレビューを収束させてからマージする**
- 終わった worktree は `git worktree remove <path>` で片付ける。マージ後のクリーンアップは
  `/ndf:merged` が扱う
- Claude Code から並行開発を指示する場合も、worktree は `ndf worktree create <ブランチ>` で作り、そのパスを渡す。
  Agent tool の `isolation: "worktree"` は使わない（隔離の中では NDF のスクリプトが拒まれることがあり、
  依存の用意も走らない）

## Step 6: 個別 PR のレビュー

**個別 PR は原則 `/ndf:cross-review <PR番号>` を必須**とする。codex + agy の両者が
`APPROVE` に収束したことを確認してから Draft を解除し、release ブランチへ merge する。
個別 PR で重大バグを取りこぼすと、release PR 側の cross-review がまとめて検出する形に
なり、本 skill が禁止する「release PR で個別 PR 範囲の指摘を解決する」状態に陥る。

| 用途 | コマンド | 位置づけ |
|---|---|---|
| PR 作成前のセルフレビュー | `/ndf:pr-review --branch` | push / PR 化の前に行う。cross-review の代替にはしない |
| 個別 PR の収束レビュー (原則必須) | `/ndf:cross-review <PR番号>` | codex + agy 両方の APPROVE 収束を確認する本線 |
| GitHub 上の例外的な単発確認 | `/ndf:pr-review <PR番号>` | ごく軽微な差分の単発確認に限定。cross-review の代替にはしない |
| 指摘の修正 | `/ndf:fix <PR番号>` | cross-review ループ内・後で自動起動される |

- Claude Code の `code-reviewer` などの単発レビュアーや `/ndf:pr-review` の単発レビューを
  **cross-review の代替にしない**。単発レビューは片側 AI の一発判定にとどまり、収束ループを
  回さないため取りこぼしが残る。
- 個別 PR が cross-review で APPROVE → Draft 解除 → release ブランチへ merge (squash 推奨)。

## Step 7: release ブランチのレビュー (結合テスト相当のみ)

release ブランチへの merge が一通り進んだ段階で:

- **個別 PR で見た観点を再レビューしない**
- **結合テスト相当**の観点のみレビューする:
  - PR 間の API / 型 / スキーマ整合
  - 設定値の重複・矛盾
  - migration の順序依存
  - E2E シナリオ (`/playwright-kit:playwright-planning` の活用。別プラグイン)
- ここで **新たに** 個別 PR 範囲のバグが見つかった場合は、**release PR にコメントせず**、該当の個別 PR (既に merge 済みなら修正差分を載せた新しい修正 PR を release 配下に作成) 側に指摘を書き込み、修正ループを回す。この場合レビュー対象は **修正差分** であり新規 PR でレビューできる（元の差分がそもそも cross-review 未実施だったケースは扱いが異なるため Step 8 のフォールバック参照）
- release PR には integration 観点の指摘のみ残す

## Step 8: release PR body の最終化と release → default の merge

### body の最終化 (Ready for review の前に必須)

個別 PR が全て merge されたら、**Draft 解除の前に** release PR の body を実装の最終形を反映した self-contained な内容へ更新する:

```bash
# release ブランチ全体の差分を確認して body を書き直す
git fetch origin
git diff origin/<default-branch>...origin/release/<PLAN-ID> --stat
gh pr edit <release-pr-number> --title "..." --body "..."
```

最終化のチェック観点 (Step 3 のレビュアー視点の原則を満たすこと):

- [ ] **全個別 PR が `/ndf:cross-review` で APPROVE 収束済み** (Step 6 の前提。未実施の PR が残っていないこと)
- [ ] 「何のために」「何を」が個別 PR や plan ファイルを辿らずに理解できる
- [ ] 実装中の方針変更・スコープ増減が body に反映されている
- [ ] 個別 PR への参照が本文に残っていない (`<details>` 内の開発用情報は残してよい)
- [ ] 内部用語 (round、rotated 等) が漏れていない

> **cross-review を省略した個別 PR が残っている場合のフォールバック**: Ready for review の前に
> 未 cross-review の個別 PR を特定し、その **状態に応じて** 対応する:
>
> - **個別 PR がまだ open**: その個別 PR に対して `/ndf:cross-review <個別PR番号>` を回して APPROVE
>   収束させてから release へ merge する。**release PR に対して直接は回さない** — ループ内の
>   `/ndf:fix` が release PR を修正・Resolve してしまい、「個別 PR 範囲の指摘は個別 PR 側で解決する」
>   原則 (Step 7) が崩れるため。
> - **個別 PR が既に release へ merge 済み** (元の差分が release ブランチにマージされ、新規 PR には
>   乗らない): release PR に対して `/ndf:cross-review <release-pr-number>` を回し、**release PR 全体を
>   改めてレビューする**（当該差分もその中に含まれる。個別差分だけを抽出しての再レビューにはならず、
>   release PR 全体が対象になるぶん手戻りが大きい）。この場合ループ内の `/ndf:fix` は release ブランチを
>   直接修正する **追認的な対応** になる（個別 PR 単位のレビューは既に取り返せないため）。
>
> いずれも後追い対応で手戻りが増えるので、原則は Step 6 で各個別 PR を cross-review 済みにしておくこと。

### Draft 解除と merge

release PR が APPROVE されたら:

```bash
# Draft 解除
gh pr ready <release-pr-number>
# merge: 個別 PR が既に squash 済みで release ブランチに並んでいるため、
# main 側でも個別 PR 単位の commit を追跡できる `--merge` (merge commit 保持)
# が既定として推奨。プロジェクト規約で線形履歴必須なら `--rebase`、
# それ以外で commit 数を 1 本にしたい場合のみ `--squash`。
gh pr merge <release-pr-number> --merge --delete-branch
```

merge 後は plan ファイル末尾に「完了サマリ」(マージ済み PR 番号 / 検証結果) を追記してクローズ化する。

## Step 9: 検証環境 (qa/staging 等) への適用

QA / staging 検証は **個別 PR 単位** or **release ブランチ単位** のどちらでも OK。
`/ndf:cherry-pick-pr` は Claude Code 内の slash command なので、shell ではなく
Claude Code セッション上で実行する点に注意。

個別 PR 単位で qa に反映する場合:

```text
# (Claude Code 内で実行する slash command)
/ndf:cherry-pick-pr qa/staging
```

release ブランチごと qa に反映する場合 (まとまった検証が必要な場合):

```bash
# 1. shell で release ブランチに切り替え
git checkout release/<PLAN-ID>
```

```text
# 2. (Claude Code 内で実行する slash command)
/ndf:cherry-pick-pr qa/staging
```

詳細は `/ndf:cherry-pick-pr` を参照。`feature → main` 系 PR を汚染しないため、検証ブランチ向けは必ず短命ブランチ経由で扱う。

## アンチパターン

| ❌ やってはいけないこと | 理由 |
|---|---|
| release ブランチを作らず巨大な 1 PR で出す | レビュー困難・revert 困難・並行開発不可 |
| 個別 PR の base を default にする | release で統合する意味が失われ、partial merge が default を汚染する |
| 個別 PR Draft 作成を実装後に回す | PR 番号が未確定でクロス参照や CI 待機の段取りが組めない |
| 個別 PR を cross-review せず、Claude Code の code-reviewer 等の単発レビューだけで release へ merge する | 片側 AI の一発判定で収束ループを回さないため重大バグを取りこぼし、release PR 側でまとめて検出され手戻りが増える (Step 6) |
| release PR で個別 PR 範囲の指摘を解決しようとする | 該当 PR が既に閉じている場合、コミット意図がずれる |
| release PR の body を個別 PR リンクの列挙だけにする | レビュアーは release PR 単体で変更を把握できず、個別 PR や plan を辿ることになる。body は self-contained 必須 (Step 3 / Step 8) |
| body 最終化せずに Ready for review にする | Draft 作成時の plan ベースの暫定 body のままだと実装の最終形と乖離する |
| 検証ブランチを feature/release に merge する | `feature → main` PR への汚染 (詳細: `/ndf:cherry-pick-pr`) |

## 関連 skill

- `/ndf:implementation-plan` — plan ファイルのフォーマット (本 skill が依存)
- `/ndf:development-workflow` — 並行の必須ルールと変更重複の目安（`references/parallel-work.md`）
- `/ndf:backlog-refinement` — マイルストーンの説明へ書く課題グループ（スプリント実行計画の作業の初期値）
- `/ndf:pr` — 通常の PR 作成 / 更新
- `/ndf:cherry-pick-pr` — 検証ブランチへの cherry-pick PR とブランチ汚染を避ける原則
- `/ndf:pr-review` / `/ndf:cross-review` — レビュー（`--branch` で PR 前のセルフレビュー）
- `/ndf:fix` — コメントの分類・修正・返信・Resolve
- `/playwright-kit:playwright-planning` — release ブランチでの E2E 結合テスト（別プラグイン）

ボードを使うリポジトリでは、**1 つの issue に対してボードのアイテムを 1 つ**持つ。複数の
Pull Request を出しても、アイテムは分けない。Pull Request はボードの `Linked pull requests` に
並ぶため、対応付けを新しく作らずに済む。進行は最も進んでいない Pull Request の工程に合わせる
（詳細は [references/projects-tracking.md](../development-workflow/references/projects-tracking.md)）。

