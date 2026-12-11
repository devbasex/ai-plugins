# 設計 PR: スプリントブランチと別のブランチから出し、承認のマージでスプリントブランチが消えないようにする（#4912）

元の Issue: https://github.com/devbasex/ai-plugins/issues/4912

## 何が起きたか

これまで、`standard` のモードのスプリントでは、設計承認ゲートで承認された設計 PR を NDF が `main` へマージし、続けて承認した文書をスプリントブランチへ反映していた。2026-11-30 から 2026-12-07 までの間、設計 PR の head がスプリントブランチそのものだったため、マージの後にリポジトリの設定（マージした PR の head のブランチを自動で消す）でスプリントブランチが消え、反映のステップが「送り先のブランチを読めない」で止まった。報告とコメントにあるだけで 10 回起き、2026-12-07 だけで 6 回起きた。

| 日時（JST） | NDF | スプリント | 設計 PR |
| --- | --- | --- | --- |
| 2026-11-30 06:36 | 11.0.54 | #4850 | https://github.com/devbasex/ai-plugins/pull/4855 |
| 2026-11-30 | 11.0.61 | #4883 | https://github.com/devbasex/ai-plugins/pull/4975 |
| 2026-12-01 | 11.0.63 | #3692 | https://github.com/devbasex/ai-plugins/pull/5036 |
| 2026-12-03 05:33 | 11.2.1 | #5007 | https://github.com/devbasex/ai-plugins/pull/5074 |
| 2026-12-07 08:47 | 11.3.1 | #5298 #5299 | https://github.com/devbasex/ai-plugins/pull/5306 |
| 2026-12-07 08:51 | 11.3.1 | #4685 | https://github.com/devbasex/ai-plugins/pull/5305 |
| 2026-12-07 09:35 | 11.3.1 | #4285 #5304 | https://github.com/devbasex/ai-plugins/pull/5308 |
| 2026-12-07 11:32 | 11.3.3 | #4634 #4716 #5335 | https://github.com/devbasex/ai-plugins/pull/5336 |
| 2026-12-07 14:11 | 11.3.3 | #4754 #5121 #4721 #5108 | https://github.com/devbasex/ai-plugins/pull/5346 |
| 2026-12-07 19:57 | 11.3.3 | #4261 #4558 #5055 #5350 | https://github.com/devbasex/ai-plugins/pull/5355 |

困ったのは conductor である。どの回も、マージコミットからスプリントブランチをリモートに作り直して push し、`ndf progress retry` で工程をやり直した。

## 種類

不具合。開発の手順書は、設計 PR の head のブランチ名を `design/` で始めると決めている。この要求では、設計のプランの動きを手順書の決まりに合わせる。

## 今の姿

開発の手順書 `development-workflow` は、工程「ドキュメントレビュー」の設計 PR について次のように決めている（`plugins/ndf/skills/development-workflow/SKILL.md` の工程表の「ドキュメントレビュー」の行と、`plugins/ndf/skills/development-workflow/references/stage-notes.md`）。

- 設計 PR の head のブランチ名は `design/` で始める。この接頭辞の付いた PR は、設計承認ゲートの回答を得るまでマージしない
- `standard`・`legacy-refactor` の設計 PR は、承認の後に承認した HEAD をマージし、承認した文書をスプリントブランチへ反映する（ステップ `design-merge-approved` → `design-sync`）

一方で、設計の作業のプラン（テンプレート `design`）は、作業場所の今のブランチ（`{{branch}}`）を push して PR を作る。`standard` の作業場所はスプリントブランチの worktree なので、設計 PR の head はスプリントブランチになる。このリポジトリは、マージした PR の head のブランチを自動で消す設定である（`gh api repos/devbasex/ai-plugins --jq .delete_branch_on_merge` → `true`、2026-12-07 に確かめた）。

**根本原因は、設計 PR を作るときに、手順書が決めた `design/` のブランチを使わず、スプリントブランチを head にしていることである。** マージで head のブランチが消えるので、反映の送り先のスプリントブランチが無くなる。

## 事象

2026-11-30 06:36 JST の #4850 では、承認の後に `design-merge-approved` が設計 PR #4855 を `main` へマージし、リモートのスプリントブランチ `sprint/4850-cross-review-bounded-rounds` が消えた。続く反映で工程「ドキュメントレビュー」が次のメッセージで失敗した。

```text
工程 ドキュメントレビュー が失敗した: 送り先の sprint/4850-cross-review-bounded-rounds を読めない: fatal: couldn't find remote ref refs/heads/sprint/4850-cross-review-bounded-rounds
```

2026-12-07 の再発でも、ステップ `design-sync` が同じ `couldn't find remote ref` で失敗した。

## 期待する結果

設計 PR の head は `design/` で始まるブランチで、スプリントブランチとは別である。承認のマージで消えるのは設計 PR のブランチだけで、スプリントブランチは残り、承認した文書の反映が止まらない。

## 再現手順

`standard` か `legacy-refactor` のモードで、スプリントブランチの worktree から工程「設計」と「ドキュメントレビュー」を流し、設計承認ゲートで承認する。マージした PR の head のブランチを自動で消す設定のリポジトリでは、毎回起きる。2 つのモードは、工程「設計」から「ドキュメントレビュー」までで同じプランを流すので、同じ形で起きる。

## 環境

NDF 11.0.54〜11.3.3、Claude Code、Linux。リポジトリの設定 `delete_branch_on_merge` は `true`。コードの確かめは 2026-12-07 の main（NDF 11.3.5、7c143e01e）で行った。

## なぜ困るか

`standard`・`legacy-refactor` のスプリントは、設計承認ゲートの承認の後、承認した文書をスプリントブランチへ反映するステップ `design-sync` で必ず止まる。conductor が毎回スプリントブランチを作り直して流し直さない限り、実装へ進まない。2026-12-07 には 1 日で 6 回の回避が必要だった。人のいない実行では、承認の後に止まったまま進まない。スプリントの PR（ベースブランチへ出す 1 本）も同じブランチを head にするので、設計 PR とスプリントの PR の区別も付かない。

## 目的

- 設計承認ゲートの承認の後に、人の手を借りずに実装へ進めるようにすることです
- 設計 PR とスプリントの PR が別のブランチから出るようにし、手順書の決まり（設計 PR は `design/` で始める）とプランの動きを一致させることです（設計承認ゲートの回答を得るまでマージしない、という見分けを、ブランチ名で付けられるため）

## 対象範囲

含む:
- `standard`・`legacy-refactor` の設計 PR の head のブランチ
- 承認のマージの後に、承認した文書をスプリントブランチへ反映する流れが止まらないこと

含まない:
- リポジトリの設定（マージした PR の head のブランチを自動で消す）を変えること。利用者のリポジトリごとに違う設定で、NDF はどちらの設定でも動く必要があるため
- `light`・`operation`・`documentation` の設計 PR（スプリントブランチへの反映のステップを持たず、報告された現象が起きていないため）
- スプリントの PR（実装の PR）のブランチの決め方

## 受け入れ条件

- [ ] 1. `standard`・`legacy-refactor` のどちらのモードでも、工程が作る設計 PR の head のブランチ名は `design/` で始まり、スプリントブランチの名前と違う
- [ ] 2. 設計承認ゲートで承認し、`design-merge-approved` が設計 PR をマージした後も、リモートのスプリントブランチが残る
- [ ] 3. 受け入れ条件 2 の後のステップ `design-sync` が、承認した文書をスプリントブランチへ反映して成功する
- [ ] 4. マージした PR の head のブランチを自動で消す設定のリポジトリでも、受け入れ条件 2 と 3 が成り立つ
- [ ] 5. 設計承認ゲートの承認は、これまでどおり、承認したときの設計 PR の head のコミットに結び付く。承認の後に設計 PR へ push すると、これまでどおり承認待ちへ戻る

## 影響

| 対象 | 影響 |
| --- | --- |
| 公開インタフェース | 変わらない（コマンドの引数と返りは変えない。設計 PR の head のブランチ名だけが変わる） |
| 重さ | 従来、自動削除を有効にしたリポジトリでは、設計 PR をマージするとスプリントブランチが削除され、承認した文書の反映が止まっていた。回避として、マージコミットからスプリントブランチをリモートに作り直して push し、`ndf progress retry` でやり直していた |
| データ | 変わらない |
| 既存の振る舞い | 次の 2 つのブランチが変わる。(1) 設計 PR を作るときのブランチ。(2) 設計 PR の head を読む処理が読むブランチ。例は、承認の記録、MVV 判定、承認の前の確認（承認ゲートの前に、AI が設計の文書を読み直して確かめる処理）である。変える処理の全体は設計書の「設計の結果」で決める |

## ドメインイベント

| # | イベント | 引き金 | 失敗したとき | 順序の前提 |
| --- | --- | --- | --- | --- |
| E1 | 設計 PR を作った | 工程「設計」の PR を作るステップ | PR を作れなければ工程が失敗する | — |
| E2 | 設計を承認した | 承認する人が設計承認ゲートで回答した | 変更を求めたら、設計を直して承認ゲートへ戻る | E1 |
| E3 | 設計 PR をマージした | ステップ `design-merge-approved` | 承認の後に head が動いていれば、マージせず承認待ちへ戻る（受け入れ条件 5） | E2 |
| E4 | マージした PR の head のブランチが消えた | リポジトリの自動削除の設定 | 消えるのがスプリントブランチだと E5 が失敗する（今の不具合） | E3 |
| E5 | 承認した文書をスプリントブランチへ反映した | ステップ `design-sync` | 反映先を読めなければ工程が止まる（受け入れ条件 2・3） | E3 |

## 検証手段

| 項目 | 手段 |
| --- | --- |
| テスト | `uv run --frozen --project . --all-extras pytest plugins/ndf/tests/progress -q -n 4` |
| 静的解析・型検査 | `bash scripts/check-lint.sh` |
| 手動確認 | この変更の後に設計承認ゲートを通る `standard` と `legacy-refactor` のそれぞれ最初のスプリントで、conductor が次の 2 つを見る。(1) 設計 PR の head が `design/` で始まる。(2) 承認のマージの後に `design-sync` が人の手を借りずに成功する。`legacy-refactor` のスプリントが無い間は、テストが 2 つのモードの両方で設計のプランを組んで確かめる |

## リリース後の確認の計画

| 条件 | 確かめる NDF のバージョン | 確かめる時点 |
| --- | --- | --- |
| 1. 設計 PR の head が `design/` で始まる | 配ったバージョン | このリリースの後の、`standard` と `legacy-refactor` のそれぞれ最初のスプリント |
| 3. 承認のマージの後に `design-sync` が成功する | 配ったバージョン | このリリースの後の、`standard` と `legacy-refactor` のそれぞれ最初のスプリント |

## 未決

| 項目 | 誰が決めるか | 期限 |
| --- | --- | --- |
| すでに設計 PR をスプリントブランチから出し、承認待ちのスプリントの扱い（作り直すか、今の回避で進めるか） | 設計の担当 | 設計承認ゲートまで |

## 起票者の推定

| # | 条件 | 推した出所 | この要求での扱い |
| --- | --- | --- | --- |
| S1 | 原因は、設計のプランが設計 PR の head に `design/<名前>` でなくスプリントブランチを使ったこと | Issue の本文「原因の見立て」 | 採る。2026-12-07 にテンプレート `design` が作業場所のブランチを push して PR を作ることを確かめた |
| S2 | スプリントの PR も同じブランチを head にすることになる | Issue の本文「原因の見立て」 | 「なぜ困るか」に書く。スプリントの PR のブランチの決め方は含まない |
| S3 | 同じ内容の Issue に #4873 がある | Issue のコメント（2026-11-30） | 関連として扱う。#4873（ https://github.com/devbasex/ai-plugins/issues/4873 ）は 2026-12-06 に重複として閉じられたので、この要求仕様書は #4912 で書く |

## この文書で使う語

| 語 | 意味 |
| --- | --- |
| conductor | スプリントの工程を進める進行役の AI。工程が止まったときに理由を読んで次の手を決める |
| プラン | 工程の中で順に流す手順の並び。手順ごとにコマンドか worker の作業を起動する |
| モード | スプリントの進め方の種類（`standard`・`legacy-refactor`・`light`・`operation`・`documentation`）。どの工程と承認ゲートを通るかがモードで決まる |
| MVV・MVV 判定 | このリポジトリの判断の基準（プロジェクト MVV。[.ndf/mvv.md](../../.ndf/mvv.md)）と、設計がその基準に合うかを AI が判定した結果。判定は承認資料の「MVV 判定」の欄に載る |

## リクエスト（原文）

Issue の本文とコメントを、要約せずに引用する。どれも AI が起票や再発の記録として書いた文で、利用者の指示の原文ではない。

<details><summary>#4912 の本文</summary>

> ## 何が起きたか
>
> 計画 p9 のレーン lrounds（#4850、`standard`・`pace: normal`）で、設計 PR https://github.com/devbasex/ai-plugins/pull/4855 の head がスプリントブランチそのもの（`sprint/4850-cross-review-bounded-rounds`）だった。development-workflow の決まりでは、設計 PR の head のブランチ名は `design/` で始める。
>
> 2026-11-30 06:36 JST に設計承認ゲートの承認の後、`design-merge-approved` が PR を `main` へマージした。そのときリモートのスプリントブランチが消えた（マージ後のブランチの削除）。続くステップは「承認した文書をスプリントブランチへ反映する」で、ここで工程「ドキュメントレビュー」が止まった。
>
> ```text
> 工程 ドキュメントレビュー が失敗した: 送り先の sprint/4850-cross-review-bounded-rounds を読めない: fatal: couldn't find remote ref refs/heads/sprint/4850-cross-review-bounded-rounds
> ```
>
> conductor がスプリントブランチを `main` のマージコミット `8d79fbe9` から作り直して push し、流し直した。
>
> ## 原因の見立て
>
> - 設計のプランが、設計 PR の head に `design/<名前>` ではなくスプリントブランチを使った
> - マージで head のブランチが消えるので、スプリントブランチが無くなる
> - スプリントの PR（ベースブランチ宛て 1 本）も、同じブランチを head にすることになる
>
> ## 影響
>
> - 設計承認ゲートの承認の後に必ず止まる
> - 設計の文書だけが先に `main` へ入る。実装より先に設計 PR をマージする決まりの範囲ではあるが、スプリントブランチと設計 PR のブランチが分かれていない
>
> 見つけた場所: NDF 11.0.54、工程「ドキュメントレビュー」のステップ `design-merge-approved` の後
>
>
> ## 再発（2026-12-07 08:47 JST、NDF 11.3.1、#5298 #5299 のスプリント）
>
> - 計画 p9 のレーン lorder のステートマシン `sprint:2cea9b46d998:p9-lorder-r1-0d360cb90ba0` で同じ形で止まった。設計 PR #5306 https://github.com/devbasex/ai-plugins/pull/5306 の head が `sprint/5298-5299-lane-parallel-order` で、マージ（`80668bb5`）でブランチが消えた
> - 工程「ドキュメントレビュー」が `送り先の sprint/5298-5299-lane-parallel-order を読めない: fatal: couldn't find remote ref refs/heads/sprint/5298-5299-lane-parallel-order` で失敗した
> - 回避: マージコミット `80668bb5`（親が承認した head `e6a231fc`）でスプリントブランチをリモートに作り直し、`ndf progress retry` で工程をやり直した
>
>
>
> ## 再発（2026-12-07 08:51 JST、NDF 11.3.1、#4685 のスプリント）
>
> - 計画 p9 のレーン lrowid のステートマシン `sprint:2cea9b46d998:p9-lrowid-r1-6640a3799fd2` で同じ形で止まった。設計 PR #5305 https://github.com/devbasex/ai-plugins/pull/5305 の head が `sprint/4685-plan-missing-sprint-id` で、マージ（`f4f430a6`）でブランチが消えた
> - 工程「ドキュメントレビュー」が `送り先の sprint/4685-plan-missing-sprint-id を読めない: fatal: couldn't find remote ref refs/heads/sprint/4685-plan-missing-sprint-id` で失敗した
> - 回避: マージコミット `f4f430a6`（親が承認した head `d084ab9a5`）でスプリントブランチをリモートに作り直し、`ndf progress retry` で工程をやり直した
>
>
> ## 再発（2026-12-07 09:35 JST、NDF 11.3.1、#4285・#5304 のスプリント）
>
> - 計画 p9 のレーン lcrinput のステートマシン `sprint:2cea9b46d998:p9-lcrinput-r2-a4ffcccd3ec3` で同じ形で止まった。設計 PR #5308 https://github.com/devbasex/ai-plugins/pull/5308 の head が `sprint/p9-lcrinput-r2` で、マージ（`03b59261`）でブランチが消えた
> - 回避: マージコミット `03b59261`（親が承認した head `0980a778f`）でスプリントブランチをリモートに作り直し、`ndf progress retry` で工程をやり直した
>
>
> ## 再発（2026-12-07 11:32 JST、NDF 11.3.3、#4634・#4716・#5335 のスプリント）
>
> - 計画 p9 のレーン lrefstep のステートマシン `sprint:2cea9b46d998:p9-lrefstep-r2-74fde5c29226`。設計 PR #5336 https://github.com/devbasex/ai-plugins/pull/5336 の head が `sprint/p9-lrefstep-r2` で、承認のマージ（`9511f7935`）で消え、ステップ `design-sync` が `couldn't find remote ref refs/heads/sprint/p9-lrefstep-r2` で失敗した
> - 回避: worktree のブランチをマージ後の `main` へ早送りし、`git push origin HEAD:refs/heads/sprint/p9-lrefstep-r2` で作り直して `ndf progress retry` した
>
>
>
> ## 再発（2026-12-07 14:11 JST、NDF 11.3.3、#4754・#5121・#4721・#5108 のスプリント）
>
> - 計画 p9 のレーン lrevfix のステートマシン `sprint:2cea9b46d998:p9-lrevfix-r1-b9dda8209b88`。設計 PR #5346 https://github.com/devbasex/ai-plugins/pull/5346 の head が `sprint/4721-4754-5108-5121-5239-cross-review-rounds` で、承認のマージ（`dd6313cf1`）で消え、`couldn't find remote ref` で失敗した
> - 回避: worktree のブランチをマージ後の `main` へ早送りし、`git push origin HEAD:refs/heads/sprint/4721-4754-5108-5121-5239-cross-review-rounds` で作り直して `ndf progress retry` した
>
>
>
> ## 再発（2026-12-07 19:57 JST、NDF 11.3.3、#4261・#4558・#5055・#5350 のスプリント）
>
> - 計画 p9 のレーン llanefix のステートマシン `sprint:2cea9b46d998:p9-llanefix-r2-75eeec88af11`。設計 PR #5355 https://github.com/devbasex/ai-plugins/pull/5355 の head が `sprint/4261-4558-5055-5350-lane-fixes` で、承認のマージ（`b9da28c1c`、親が承認した head `fe38e4970`）で消え、`couldn't find remote ref` で失敗した
> - 回避: worktree のブランチをマージ後の `main` へ早送りし、`git push origin HEAD:refs/heads/sprint/4261-4558-5055-5350-lane-fixes` で作り直して `ndf progress retry` した

（書き手: 起票者、日付: 2026-11-30。本文の後ろの「続き」「再発」の見出しは、起票の後に起票者が書き足したもの）

#4912 のコメント:

> 由来: PR #4975（計画 p9 レーン lnolink、#4883）。NDF 11.0.61 でも再発した。マージコミットからスプリントブランチを作り直して push し、`ndf progress retry` で回避した。同じ内容の課題に #4873 がある。

（書き手: 起票者、日付: 2026-11-30）

#4912 のコメント:

> ## 再発（2026-12-01、NDF 11.0.63、#3692 のスプリント）
>
> 設計 PR #5036 の head がスプリントブランチ `sprint/3692-e2e-verification` そのもので、マージの自動削除でブランチが消え、直後の反映が `送り先の sprint/3692-e2e-verification を読めない` で失敗した。
>
> 回避: マージコミット `e06d435a` からブランチを作り直して push し、`ndf progress retry` で打ち直した。

（書き手: 起票者、日付: 2026-12-01）

#4912 のコメント:

> 再発: PR #5074（計画 p9 レーン lprepush2、#5007、NDF 11.2.1）。設計 PR の head がスプリントブランチ `sprint/5007-static-check-before-push` そのもので、承認のマージ（2026-12-03 05:33 JST）の自動削除で消え、`units_sync._tip` が `couldn't find remote ref` で止まった。回避: マージコミット `3a1f3f95` からブランチを作り直して push し、`ndf progress retry` で打ち直した。

（書き手: 起票者、日付: 2026-12-03）

</details>
