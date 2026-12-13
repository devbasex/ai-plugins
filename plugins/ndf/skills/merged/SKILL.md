---
name: merged
description: "Run ndf worktree sweep to clean up branches, worktrees and evacuated files left after merged or closed PRs, then report what it kept. Use when a PR was merged（マージ後のクリーンアップ・ブランチを整理・worktreeを削除）."
argument-hint: "[PR番号]"
allowed-tools:
  - Bash
  - Read
---

# マージ後クリーンアップコマンド

PR マージ後の後始末を行う。**消すのはスクリプト（`ndf worktree sweep`）だけで、この Skill は消す手順を持たない。**
`ndf run` は始めに毎回同じ片付けを行うので、この Skill を打つのは `ndf run` を使わずにマージしたときだけでよい。

## 用途の切り分け（最初に判定する）

| リクエストの意図 | 実行するセクション |
|---|---|
| PR マージ後のクリーンアップ・マージ済みブランチの整理 | 「クリーンアップの手順」 |
| 作業中ブランチへ最新のベースブランチをマージする | 「ベースブランチのマージ」のみ（クリーンアップの手順は実行しない） |

「ベースブランチのマージ」は **単独で実行可能** で、PR のマージ状態に依存しない。

## 片付けの決まり

何を・いつ消すかは `ndf worktree sweep` が決める（決まりの SSOT は `docs/development-guideline.md` の片付けの決まりのセクション）。

| 対象 | 消す時点 |
| --- | --- |
| head のブランチの PR がマージされた worktree とローカルブランチ | すぐ |
| head のブランチの PR がマージされずに閉じた worktree とローカルブランチ・リモートのブランチ | 閉じて 14 日たったら（リモートは GitHub の Restore branch で戻せる） |
| 外した worktree の追跡していないファイル | 退避先（`.ndf/var/worktree-trash/`）へ移す。作り直せる生成物（`.venv`・`node_modules`・キャッシュ）は捨てる |
| 退避先 | 退避元のブランチがリリースに入ったら |

**未コミットの変更か、どこにも push していないコミットがある worktree とブランチは消さない。** 結果の `warnings` に載るので、
報告へそのまま写し、コミットして push するか捨てるかを利用者に任せる。この Skill の側で `git branch -D`・`git worktree remove --force`・
`git push --delete` を打たない。

## ベースブランチを決める

**マージする先も、マージ済みかを見る先も、開発の起点である。** 既定ブランチとは限らない。
以降の手順はこの値を使う。

```bash
# 起点はブランチ戦略の設定（`.ndf/project.json` の `branch_strategy.branches.base`）。設定が無い・読めないときは、
# 作成のコマンドを出して止まる。既定ブランチへ落とさない
dev_base=$(jq -er '.branch_strategy.branches.base | strings' .ndf/project.json 2>/dev/null) ||
  { echo "ブランチ戦略の設定を読めない。ndf project branch-strategy init で作る" >&2; exit 1; }
# 名前の実在を確かめる。取得済みの参照に無ければ origin へ問い合わせる（取得していないだけの場合を「無い」と読まないため）。
# `git ls-remote` のパターンは参照名の末尾に一致するので、返った行の参照名そのものを検証する
dev_base_found=0
if git show-ref --verify --quiet "refs/remotes/origin/$dev_base" ||
   git show-ref --verify --quiet "refs/heads/$dev_base"; then
  dev_base_found=1
else
  dev_base_listing=$(GIT_TERMINAL_PROMPT=0 git ls-remote --heads origin \
    "refs/heads/$dev_base" 2>/dev/null)
  while IFS= read -r line; do
    case "$line" in *$'\t'"refs/heads/$dev_base") dev_base_found=1; break ;; esac
  done <<<"$dev_base_listing"
fi
[ "$dev_base_found" -eq 1 ] || {
  printf 'NOTE: ブランチ戦略の設定の branches.base が指す %s は origin にもローカルにもありません\n' "$dev_base" >&2
  exit 1
}
```

## クリーンアップの手順

```bash
ndf worktree --cwd <メインディレクトリ> sweep
```

出力は 1 行の JSON（`status` と終了コードの区分は [exit-codes.md](../../docs/contracts/exit-codes.md)、形は
[result.schema.json](../../contracts/schemas/result.schema.json)）。終了コードを見て次を決める。

| 終了コード | 次にすること |
| --- | --- |
| 0 | `items` と `warnings` を作業完了報告へ載せる。続けて「スプリント課題を報告する」→ 作業完了報告 |
| 3 / 75 | 前提が無い（設定・認証）か、一時的な失敗。`summary` を報告して止まる（75 は時間をおいてもう一度実行する） |

- `items[]` の `kind` は `worktree` / `branch` / `remote_branch` / `trash`、`result` は `removed`（worktree・退避先を外した）/ `deleted`（ブランチを消した。`restore` が戻し方）/ `kept`（消さずに残した。`reason` に理由）を取る
- 外した worktree の行の `reason` に、退避先のパスと捨てた生成物が載る

### マージから行うとき

**マージの承認を得た後に限り、** CI の待ちからクリーンアップまでを続けて行える。承認ゲート
（`development-workflow` の Pull Request のマージの承認。`AskUserQuestion` の `metadata.source` は設計 Pull Request なら `ndf-gate:1`、
本番チャネルへのマージなら `ndf-gate:2`）はこのコマンドの前に置き、これらの
コマンドを承認の代わりにしない。

`ndf` のコマンドは 1 回の Bash の呼び出しで 1 つずつ打つ（2 つ以上をつなぐと hook が止める）。

```bash
# 1. CI の必須のチェックの結論が出るまで待つ（リポジトリの中で打つ）。必須のチェックは
#    .ndf/project.json の ci.required_checks の名前を 1 つずつ --required で渡す
ndf ci watch --pr <PR番号> --required <チェック名> [--required <チェック名>]... --budget 3600
# 2. マージする（PR の worktree の中で打つ。作業場所の HEAD が PR の head と違えば断る）
ndf ci merge --branch <PR の head のブランチ> [--method merge|squash|rebase]
# 3. クリーンアップ（上の「クリーンアップの手順」）
ndf worktree --cwd <メインディレクトリ> sweep
```

- **マージ先が自動反映の本番チャネル（判定を決められないマージ先を含む）なら、`ndf-gate:2` の承認を得るまで手順 2 を打たない。**
  条件は `development-workflow` の「本番系へ届く操作」
- `ndf ci watch` が `test_failed`・`check_failed`（1）で止まったら、マージせずに `items[].name`（落ちたチェック）を報告する。
  上限の時間を過ぎた（`ci_pending`）ら、同じコマンドで打ち直す
- `ndf ci merge` は PR の本文に決めていない「マージの前に決める」残リスクの行（`- [ ]`）が残れば `refused`（1）で止まる。
  基底がマージキューを持てば PR をキューへ入れて `ci_pending`（1）で返す。キューがマージするまで
  `gh pr view <PR番号> --json state -q .state` が `MERGED` になるのを待ってから手順 3 へ進む
- **管理者の迂回（`gh pr merge --admin`）は使わない。** 必須のチェックやレビューが足りなければ GitHub が拒み、`not_ci`（1）で止まる
- 待ちが遅れたときは `gh pr checks <PR番号>` と `gh run view <run> --json jobs` で見る。実行が `completed` なのにチェックが
  pending のまま残るジョブは、`gh run rerun <run> --job <job>` で **1 度だけ**再実行する。再実行したジョブが再び残れば止まって報告する。
  ランナーを待っている（`queued`）・実行中のジョブは待つ

## スプリント課題を報告する

**この Skill は課題を閉じない。** スプリント課題が閉じるのは、スプリントの最終工程を
通った時点である（手順は `progress-tracking` の「スプリントを閉じる」が持つ）。**マージした
時点で閉じると、リリースで問題が出ても課題の一覧に出ない。**

クリーンアップで行うのは、**スプリント課題のうち OPEN のものをメモして報告へ載せること**だけである。

```bash
# 本文から closing keywords と参照（Refs）の指し先の候補を取り出す（当たりが無ければ grep が 1 で終わる）
gh pr view <PR番号> --json body -q .body | grep -oiE '(close[sd]?|fix(e[sd])?|resolve[sd]?|refs?):? *(https://github\.com/[^ ]+/issues/[0-9]+|([A-Za-z0-9_.-]+(/[A-Za-z0-9_.-]+)?)?#[0-9]+)'
```

- 候補のうち、[課題管理ツールごとの事情の「2 チケットを指す書き方」](../development-workflow/references/issue-trackers.md#2-チケットを指す書き方)の「マージした Pull Request の本文から拾う参照」の行の形だけを指し先にする。
  1 つも無ければ何もしない
- 指し先のチケットを 1 件ずつ読み、閉じていないものだけを報告へ載せる（状態を読むコマンドは [課題管理ツールごとの事情の「6 状態と閉じる」](../development-workflow/references/issue-trackers.md#6-状態と閉じる)の
  「閉じたことを確かめる」の行）
- 指し先が別のリポジトリの課題（`<所有者>/<リポジトリ>#<番号>` か課題の URL）のときは、その `<所有者>/<リポジトリ>` を `--repo` で、番号を引数で渡す
- 既定ブランチへマージしたリポジトリでは GitHub が先に閉じている。その場合はこの一覧が
  空になるだけで、扱いは変わらない

## ベースブランチのマージ

作業中のブランチへ最新のベースブランチをマージする場合はこちらを使う。PR のマージ有無は前提条件にしない。

1. **ブランチ確認**: `git branch --show-current`。ベースブランチ自身なら `git pull` のみ実行して終了
2. **worktree の確認**: 未コミット変更があれば `git stash` で退避
3. **最新取得**: `git fetch origin "$dev_base"`
4. **マージ実行**: `git merge "origin/$dev_base" --no-edit`
   - コンフリクト時は `git diff --name-only --diff-filter=U` で一覧を表示し、AI が解消して作業を続け、解消の内容（ファイルと採った側）を報告に書く
5. **後処理**: stash していれば `git stash pop`。コンフリクトがなければ `git push` で反映し、マージ済みコミット数と変更ファイル数を報告

## 通過工程を報告に載せる

**記憶から書かない。** 工程を通ったかどうかは会話の中にしか残らず、セッションが変わると
引き継がれない。ステートマシンの出力をそのまま完了報告へ貼る。

```bash
ndf progress show <ステートマシンの ID>   # ID は ndf progress new の結果にある
```

- 記録が無ければ 1 行だけ返る。**すべての工程を欠落として並べない**
- 記録の無い必須の工程があれば、その名前と、記録するコマンドが出力に載る
- 実施済みであれば記録してから先へ進む。実施していなければ、その工程へ戻る
- 通過記録の読み方と、記録が無いときの扱いは
  [references/stage-completeness.md](../development-workflow/references/stage-completeness.md) にある

## 作業完了報告（必須）

**`ndf worktree sweep` の結果を戻し方つきで残す。** 報告に載らない削除を作らない。

| 項目 | 形 |
| --- | --- |
| 消したもの | `items` のうち `result` が `removed`・`deleted` の行。ブランチは `restore`（`git branch <名前> <ハッシュ>`・Restore branch）を、worktree は退避先のパスを添える |
| 残したもの | `warnings` の行（未コミットの変更・push していないコミットなど）。コミットして push するか捨てるかを利用者に任せる |
| スプリント課題 | このマージの Pull Request の本文の参照（「スプリント課題を報告する」で拾ったもの）が指す課題のうち OPEN のもの。「閉じるのはスプリントの最終工程（`progress-tracking` の「スプリントを閉じる」）」と添える |
| スプリントの最後か | 最後 / 残りあり / **判断できない** |

あわせて次も載せる。

- 実行サマリー（PR タイトル、マージコミット、現在のブランチ）
- **通過工程の報告**（前節の `ndf progress show` の結果の工程の並びをそのまま貼る）
- ベースブランチの状態
- 復元していない stash が残っている場合はその旨と `git stash list` の該当エントリ
- PR URL

**スプリントの最後かを判断できなくても、運用者の回答を待たない。** 判断できないことを報告へ
書いて終わる。この Skill はバージョンを上げないため、ここで待っても得るものが無い。スプリントの範囲の
確認は `release` の開始条件（スプリントのすべての Pull Request がマージされている）が持つ。

## 次の工程

**クリーンアップが済んでも、変更は利用者へ届いていない。** マージはマージであり、利用者へ届けるのはリリースである。

スプリント（1 度にマージする Pull Request の集合）の最後のマージを行った場合は、続けて
`/ndf:release` でバージョンを上げる。まだ残りがある場合は、最後のマージを行う側へ渡す。単独の変更では
スプリントが 1 件になるため、このクリーンアップの直後がリリースの時期にあたる。

**スプリントの範囲が分からないときは、判断できないと報告して終わる。** どの Pull Request まで
含むかは、この Skill が読み取れる情報の外にあることがある。**ここで待たない。** バージョンを上げるのは
`release` であり、確認が要るのはリリースを始める時点である。待つと、リリースをしないクリーンアップでも止まる。

この Skill はバージョンを上げない。担い手と時期は `release` が持つ。

**このマージに人手の承認が要ったかどうかは、届く先が本番系かどうかで決まる。** 開発版や
検証環境のチャネルへ入れるマージは取り消せるため、承認を求めない。**本番系へ届く操作
だけが承認ゲートである**（設計 Pull Request のマージは、どのチャネルでも承認が要る別の承認ゲートである）。

**本番系へ届く操作は 3 つの形を取る。** リリース（`release`）、運用モードの実行
（`operation` の実装）、自動反映の本番チャネルへの Pull Request のマージである。リリースの規則は `/ndf:release` が持ち、
最後のものは承認ゲート（`ndf-gate:2`）を得るまで `ndf ci merge` を打たないことで止める（上の「マージから行うとき」）。
どのブランチが本番チャネルかはブランチ戦略の設定の `branches.production` が決める（設定が無ければ止まる）。

## 関連

- `/ndf:release` — この工程の後に行うリリース（バージョンを上げて公開する）
- `/ndf:cherry-pick-pr` — 環境ブランチへの cherry-pick PR 作成と、複数ブランチへ同じ修正を適用する原則
