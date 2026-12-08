# リリースを利用者のリポジトリから起動する

NDF（ndf-next）の workflow を置くリポジトリでは、リリースの書く操作（リリースブランチの組み立て・マージ・タグ）を利用者の
リポジトリの GitHub Actions の workflow が行う。会話のセッションは承認資料を組んで見せ、回答を書き、設定によっては
workflow を起動する。タグと GitHub Release を作るかは `release.tag`・`release.github_release` が決める。

## 例: Web サービスのリポジトリで 1.2.3 を出す

ベースブランチ `dev` で開発し本番ブランチ `prod` へ出す Web サービスのリポジトリ（`package.json` の `version` が 1.2.2）を例にする。
設定 `.ndf/project.json` の `branch_strategy` は `branches` が `{"base": "dev", "production": "prod"}` で、`release` は次のとおりとする。

```json
{
  "form": "service",
  "version_store": {"kind": "json", "path": "package.json", "pointer": "/version"},
  "tag": "v{version}",
  "github_release": true,
  "cd": {"workflow": "ndf-release.yml"}
}
```

1. テンプレート [ndf-release.yml](../assets/workflows/ndf-release.yml) を `.github/workflows/ndf-release.yml` へ写し、
   `NDF_TAG`・本番ブランチの名前・`YOUR_RELEASE_TOKEN` を書き換える（下の「テンプレートの置き方」）
2. 会話のセッションで承認資料を組む: `ndf release-steps materials --base dev --production prod --channel production --out materials.md`
3. Actions の画面か `gh workflow run ndf-release.yml -f step=assemble` で組み立てる。`release/v1.2.3` のブランチと `prod` 宛ての
   リリースの PR ができ、`package.json` の `version` が 1.2.3 になる
4. 承認の後にマージする。起動のしかたは `release.cd.merge_on` で決まる（下の表）。この例は書いていないので、
   `gh workflow run ndf-release.yml -f step=merge -f pr=<リリースの PR の番号>` を打つ
5. `prod` への push でテンプレートが `publish` を流す。この例は `tag` が `v{version}`・`github_release` が真なので、
   タグ `v1.2.3` と GitHub Release を作る（`tag` が `null` ならどちらも作らない）

| `release.cd.merge_on` | 承認の後の起動 |
| --- | --- |
| `approval_comment` | 承認の証跡のコメントで workflow が起動する形。会話のセッションは何も打たない。workflow に `issue_comment` で起動する定義を持つリポジトリだけが書く |
| `dispatch` | 会話のセッションが `answer` の結果の `next`（`ndf release-steps dispatch-merge`）を打つ。テンプレートの `approval` の入力で、その承認だけをマージする |
| 書かない | 会話のセッションが `gh workflow run <workflow> -f step=merge -f pr=<番号>` を打つ（更新の前のテンプレートでも動く） |

**写し済みのテンプレートを `dispatch` へ移すときは、次の順に行う。** 逆にすると、1 が済むまで `dispatch-merge` の起動が拒まれる。

1. `.github/workflows/ndf-release.yml` を今のテンプレートで置き換える（`approval`・`dispatch` の入力、`run-name`、ジョブの
   `actions: read`、`NDF_TAG`）
2. `.ndf/project.json` の `release.cd` に `merge_on: dispatch` を書く

### 入力 prs が無い写し

**`prs` の入力が無い写しは、既存の workflow に入力 `prs` を追加し、`prs` を受けるバージョンの NDF を呼ぶように書き換える。**
組み立てを起動するときに `prs` にスプリントの PR を指定すると、workflow がその値を `ndf release-steps assemble --prs` に渡す。
`prs` が無い写しでは、本番ブランチへまだ入っていないスプリントの PR をマージしてリリースを組み立てられない。
書き換えは次のとおり行う。

1. 写しの `workflow_dispatch` に入力 `prs` を、ジョブの `with` に `prs` を足す（今のテンプレートと同じ定義）
2. `uses:` の `@` の後と `with.ndf_ref` の両方を、再利用可能なワークフローが `prs` を受けるバージョンの NDF の同じタグに書き換える。
   古いタグのまま `with.prs` を足すと、呼び出し先に無い入力を渡すことになる。GitHub Actions はその workflow を無効と判定し、
   組み立て・マージ・公開のどれも動かなくなる
3. ファイル全体をテンプレートで置き換える場合は、写しに書いてあった本番ブランチの名前（`on.push.branches`）と秘密の名前を
   引き継ぐ（「テンプレートの置き方」の表）

### 入力 dispatch が無い写し

**入力 `dispatch` が無い写しは、その workflow に入力 `dispatch` と `run-name` の 2 か所だけを足す。** 起動の条件（`on:`）、
ジョブ、`.ndf/project.json` の `release.cd.merge_on` は変えない。まとめたリリースでは、承認の後に NDF がマージの CD を起動する。
NDF は起動ごとに識別子を入力 `dispatch` で渡し、実行の名前（`run-name`）に載った PR の番号と識別子で、その起動の実行を見分ける。
入力が無い写しでは実行を見分けられないので、NDF は承認を求める前にリリースを止め、この手順を案内する。

足す先は、`.ndf/project.json` の `release.cd.workflow` が指す本番ブランチの workflow である。

1. `on.workflow_dispatch.inputs` に次の入力を足す。値は実行の名前にだけ使い、ジョブへは渡さない

   ```yaml
         dispatch:
           description: NDF が起動ごとに渡す識別子（実行の名前にだけ使う）
           required: false
           default: ""
   ```

2. ファイルの先頭の階層に `run-name` を置く。`step` が `merge` の実行の名前を、次の形にする。写しに入力 `approval` が無ければ、
   `approval={1}` を `approval=` に変え、`inputs.approval` を引数から消して番号を詰める。それ以外の実行の名前は `||` の後ろの値に
   なるので、写しの元の名前を残すときはそこへ書く

   ```yaml
   run-name: ${{ inputs.step == 'merge' && format('ndf merge pr={0} approval={1} dispatch={2}', inputs.pr, inputs.approval, inputs.dispatch) || 'ndf release' }}
   ```

3. 本番へ入っていない PR をまとめるリリースで、写しに入力 `prs` も無い場合は、上の「入力 prs が無い写し」の手順で `prs` も足す。
   止まっているリリースの知らせには、足りない入力がすべて載っている
4. 必要な変更をすべて本番ブランチへ入れてから、止まっているリリースの知らせを閉じる。`dispatch` だけを足す場合、`uses:` の参照の
   NDF のタグは上げなくてよい（入力 `dispatch` は再利用可能なワークフローへ渡さない）

## テンプレートの置き方

テンプレートは、NDF のリポジトリにある再利用可能なワークフロー（`.github/workflows/ndf-release-reusable.yml`）を `uses:` で
呼ぶだけの短いファイルである。ジョブの中身を写さないため、NDF のバージョンを上げるときは参照を書き換えるだけでよい。
設定 `.ndf/worktree.json` の `remote` が `origin` でなければ、再利用可能なワークフローが取り出したリポジトリのリモートをその名前に変える。

| 書き換える所 | 値 |
| --- | --- |
| `NDF_TAG`（`uses:` の `@` の後と `ndf_ref`） | 動かす NDF のタグ。2 か所に同じ値を書く。ブランチの名前でなくタグで固定する |
| `on.push.branches` の値 | 本番ブランチの名前（`branch_strategy.branches.production`）。`publish` はこのブランチに入ったコミットだけを公開する |
| `YOUR_RELEASE_TOKEN` | リリースのトークンを入れた秘密の名前（「秘密の名前の決め方」） |

テンプレートの入力（`workflow_dispatch`）:

| 入力 | 使うステップ | 意味 |
| --- | --- | --- |
| `step` | すべて | `assemble`・`merge`・`publish` |
| `channel`・`level` | `assemble` | チャネル（`production`・`dev`）と上げる幅（`patch`・`minor`・`major`） |
| `units` | `assemble` | `release_branch` の設定で集めるスプリントブランチ（空白か改行の区切り） |
| `prs` | `assemble` | 本番ブランチの最新コミットを起点に、一時の作業場所へマージするスプリントの PR（`<番号>@<HEAD の SHA>` を空白か改行で区切る）。本番ブランチそのものは変えず、組み立てでは承認用のリリースの PR を作る。空ならマージせずに組む。使える構成は表の後の段落にある |
| `pr` | `merge` | マージするリリースの PR の番号 |
| `approval` | `merge` | この承認でだけマージする承認のコメントの ID（`dispatch-merge` が渡す） |
| `dispatch` | `merge` | 起動の記録のコメントの ID（実行の名前にだけ使う。`dispatch-merge` が渡す） |

**`prs` を使えるのは、本番ブランチの先頭を起点に版上げの PR を作る構成（組み立ての範囲の種類 `trunk`）だけである。**
ほかの構成では、`prs` に PR が 1 つでもあると、マージ済みの PR だけでも組み立てが止まる。構成ごとに、`prs` の代わりに
することは次の表のとおりである。

| 構成 | `prs` の扱いと、組み立ての指定 |
| --- | --- |
| 承認の対象が本番の PR（`approval.target: production_pr`） | スプリントの PR そのものを本番へ入れる承認に回す。版上げの PR を作らないので `assemble` は実行しない |
| ベースブランチから組む（`release_strategy: merge_base_branch`） | 対象のスプリントの PR をベースブランチへマージしてから、`prs` を空欄にして組む |
| スプリントブランチを集めて組む（`release_strategy: release_branch`） | `prs` を空欄にし、`units` に対象のスプリントブランチを指定して組む |
| 上のどれでもなく（範囲の種類 `trunk`）、マージコミットを作る設定（`branch_strategy.merge.commit: merge`） | 未マージのスプリントの PR を `prs` に指定できる |
| 上のどれでもなく（範囲の種類 `trunk`）、squash か rebase の設定 | 未マージの PR を指定しない。リリースの PR をマージしても各スプリントの PR の HEAD が本番ブランチの履歴に残らず、元の PR がマージ済みにならない（[GitHub の間接マージ](https://docs.github.com/en/pull-requests/reference/pull-request-merges#indirect-merges)）。各スプリントの PR を先にマージしてから組む |

## 要る権限

テンプレートの `permissions` は workflow の既定を `contents: read` にし、ジョブに要るものだけを足す。再利用可能なワークフローの
各ジョブは、その中でさらに絞る。

| ステップ | 権限 |
| --- | --- |
| `assemble` | `contents: write`（リリースブランチを送る）・`pull-requests: write`（リリースの PR）・`checks: read`・`statuses: read` |
| `merge` | `contents: write`・`pull-requests: write`・`checks: read`・`statuses: write`（承認の判定を書く）・`actions: read`（前の実行の記録を読む） |
| `publish` | `contents: write`（`release.tag`・`release.github_release` が決めるタグと GitHub Release）・`pull-requests: read`（版上げの PR の本文の変更点と、保存先 `tag` で公開するバージョンを読む） |

`release_token` を渡さず `github.token` で `assemble` を流すときは、リポジトリの Settings → Actions → General の
Workflow permissions で **Allow GitHub Actions to create and approve pull requests** を有効にする。既定（個人のリポジトリ。
組織のリポジトリは組織の設定を受け継ぐ）では `pull-requests: write` があっても PR を作れず、リリースブランチだけが残る。

トークンを秘密で渡すときは、そのトークンにも同じ権限（Fine-grained token なら Contents・Pull requests・Commit statuses の
書き込みと Checks の読み取り）を付ける。

## 秘密の名前の決め方

再利用可能なワークフローは秘密を `release_token` の 1 つで受け、名前を決め打たない。呼び出し側のテンプレートで、
自分のリポジトリの秘密を割り当てる。

```yaml
    secrets:
      release_token: ${{ secrets.ACME_RELEASE_TOKEN }}
```

- 名前はリポジトリの決まりで決めてよい（組織の秘密を使うなら組織の名前の規則に合わせる）
- 渡すトークンは、リポジトリに write 以上の権限を持つ利用者に紐づくもの（その利用者の Fine-grained token など）にする。
  `assemble` と `merge` を同じ `release_token` で通すため、`merge` が本番ブランチへ入れる前に確かめる書き手（write 以上の
  権限を持つ利用者）に当たらない GitHub App のインストールトークンは使えない
- 渡さないと、`assemble`・`publish` は `github.token` で動く。`github.token` が作ったリリースの PR の CI は承認待ちで止まり、
  実行の記録に警告が出る。リポジトリに書き込み権限のある人が、PR の画面の **Approve workflows to run** で起動する
- タグの push や GitHub Release の作成で別のワークフロー（デプロイ・ストアへの提出など）を起動する構成では、`publish` にも
  `release_token` を渡す。`github.token` が作ったタグと GitHub Release のイベントは、新しいワークフローの実行を作らない
  （`workflow_dispatch` と `repository_dispatch` を除く。[GitHub の説明](https://docs.github.com/en/actions/concepts/security/github_token#when-github_token-triggers-workflow-runs)）。
  渡さないと、タグと Release だけが作られて後のデプロイが起動しない
- `merge` は秘密が無いと本番ブランチへ入れる前に止まる。`github.token` が書いたリリース記録は、読む側が信用しないためである
- `assemble` が流す `.ndf/release.json` の手順へは、このトークンを渡さない（環境から消し、作業場所の `.git/config` にも残さない）

## `direct` と `strict` の承認の後のマージ

このセクションは、`merge.method` が `direct` か `strict` で、承認した本番ブランチ宛ての PR を会話のセッションの
`ndf ci merge --approved-config` がマージする設定（`outputs.merger` が `ndf_ci_merge`）に当たる。`merge-queue` は
下の「merge queue の検査を置く」を読む。

**`release-steps answer` が返した `ndf ci merge` を、引数を変えずに実行する。** 本番ブランチにブランチ保護かルールセットがあっても、
NDF が通常のマージの要求を送る。GitHub の画面での手のマージ、保護の解除、管理者の迂回は使わない。保護もルールセットも無い
`strict` は早送りで入れ、下の値は返らない。

NDF は送る直前に、承認した条件と本番ブランチの保護（必須チェック・必須レビュー・下書きとマージの状態）を確かめ、満たしたと
確かめられなければ送らない。最後の確かめからマージの確定までに起きた変更は、送る前には防げない。

マージの後に NDF が突き合わせるのは、マージ先、設定、承認の取り消し、`strict` での本番ブランチの先頭の 4 つだけである。違いは下の
「マージの後に知らせる値」の `outputs` に載るので、利用者へ知らせる。必須チェック、必須レビュー、保護の規則が最後の確かめの後に
変わっても、マージの後の突き合わせでは検出しない。`outputs` に違いが無くても、これらをマージの確定の時点で満たしていたとは報告しない。

### 送らずに止まったとき

どの場合も、結果の理由の文を利用者へ伝える。

| 結果 | 主な場面 | 次にすること |
| --- | --- | --- |
| `approval_stale` | 承認の後に HEAD・マージ先・設定・回答・マージする主体が変わった。`strict` で本番ブランチが進んだ。確かめる間に PR かマージ先が動いた | 資料を作り直して承認を取り直す。`strict` で PR が本番ブランチの最新を含まなければ、先に PR のブランチを最新化する |
| 承認待ち（終了コード 10） | 数える承認が無い | `release-steps present` から承認を取る |
| `refused` | `merge.method` と GitHub の規則が食い違う。PR が最新を含まない。NDF が満たしたと確かめられない規則やレビューの条件がある。マージ先に merge queue がある | 理由の文の直し方に従う。同じコマンドを実行し直すだけでは進まない。PR か設定を変えたら承認を取り直す |
| `not_ci` | 必須チェックが失敗・実行中・未報告・期限切れ。承認が足りない・変更の要求がある。下書き | 満たしてから同じコマンドを実行する |
| `base_conflict` | マージ先と競合している | 競合を解き、承認を取り直す |
| `unknown` | GitHub が計算中。規則や PR の値を読めない。送信の記録を書けない | 時間を置いて同じコマンドを実行する。同じ理由が続けば、理由の原因を直す |

### マージの後に知らせる値

**`ok` の `outputs` に次のキーが載ったら、値と意味を利用者へ知らせる。** 違いの無い項目は載らない。マージは済んでいる。
取り消し（revert）は本番を変える操作なので、利用者の指示なしに行わない。

| `outputs` のキー | 意味 |
| --- | --- |
| `base_drift` | マージされた先が承認したマージ先と違う（`drift`）か、確かめられない（`unknown`） |
| `config_drift` | マージ直前の設定が承認時と違う（`drift`）か、確かめられない（`unknown`） |
| `approval_revoked` | マージより前に承認が取り消されていた（`true`）か、確かめられない（`unknown`） |
| `stale_base` | `strict` で、マージ直前の本番ブランチの最新を PR が含んでいなかった（`true`）か、確かめられない（`unknown`） |
| `later_confirmed` | 最初の記録の後に違いが確かめられた（たとえば承認の取り消し）。上の 4 つの違いと同じく知らせる |
| `check_unsaved` | この実行の記録を PR に書けなかった（GitHub が拒んだ場合と、NDF が記録を送らなかった場合がある。どちらかは応答で確かめられたときだけ書く）。`later_confirmed` の違いを知らせたうえで、その違いは記録に保存されておらず、実行し直しても返らないことがあると知らせる |
| `check_save_unconfirmed` | この実行の記録を保存できたかを確かめられなかった。`later_confirmed` の違いを知らせたうえでそのことを知らせる。保存されなかったとは書かない |
| `record_edited` | 監査の記録が編集されたので、最初に返した結果と違う場合がある |
| `later_unconfirmed` | 後から保存された監査の記録の一部を確かめられず、後から確かめた違い（`later_confirmed`）とマージの主体の確認が欠けている場合がある |

`pending` の応答に `check_unsaved` か `check_save_unconfirmed` があり `later_confirmed` が無いときは、この実行がマージした事実の記録を
保存できなかった（確かめられなかった）ことを知らせる。

### 値が `pending` のとき

マージは済んだが、監査の結果は未確定である。未確定であることを知らせ、`provisional` の値は未確定の値として示す。**実行し直す前に
`pending_cause` を見る。** 監査の記録を書けなかった（`write_failed`）ときは、原因が残る間は実行し直しても同じ結果になるので、
実行し直さない。`write_failed` には、GitHub が書き込みを拒んだ場合と、公開範囲の検査や秘密の値の検査のために NDF が記録を
送らなかった場合の両方が含まれる。

| `pending_cause` | 実行し直すか | 知らせること |
| --- | --- | --- |
| `write_failed` | 実行し直さずに報告を終える。利用者が原因を取り除いたと伝えたら、同じコマンドを 1 回実行する | 監査の記録を PR に保存できなかった。GitHub が拒んだとは書かない。応答の理由の文で GitHub の拒否と、その理由（権限・PR のロック・API の利用上限など）を確認できたときだけ、それを書き、対応を案内する。確認できなければ、誰が拒んだかも原因も推測して書かない。原因を取り除いて同じコマンドを実行すると、記録を保存して確認できれば確定した値が返る |
| `save_unconfirmed` | 同じコマンドを実行し直す | 記録を保存できたかを確かめられなかった。保存されているかもしれないので、保存できなかったとは書かず、書き込み権限の確認も案内しない。実行し直すと PR の記録を探し、同じ承認とマージのコミットの、実行アカウントが書いた未編集の記録があれば確定した値を返す。無ければ再び `pending` になることがある |
| `unverified` | 時間を置いて同じコマンドを実行し直す | PR の監査の記録が編集されていないことを確かめられなかった。書き込み権限の案内はしない。実行し直すと、確定した値が返ることがある |
| 無し | 同じコマンドを実行し直す | 原因や直し方を推測して書かない |

**実行し直すのは 1 回の報告につき 2 回までとする。** 2 回目も `pending` なら、それ以上実行せずに未確定のまま報告を終える。実行し直した
結果の `pending_cause` が `write_failed` に変わったら、その時点で実行し直すのをやめる。報告を終えるときは、監査が未確定である
ことと `provisional` の値に加えて、最後の応答の `pending_cause` の行の「知らせること」を知らせる。

確定した値として扱ってよいのは、`pending` でない応答だけである。実行し直した結果は、PR の記録を見つけるか、判定し直した値を記録に
保存できたときに確定した値を返す。記録の書き込みに失敗した場合や画面の操作でマージされた場合は、保存された記録が無いことがある。
そのときに実行し直すと、その時点の情報で判定し直す（NDF の送信の記録も無い PR は、突き合わせずに `ok` を返す）。記録のコメントを
消すと実行し直した結果が変わりうるが、削除は検知できない。

## merge queue の検査を置く

このセクションは、`merge.method` が `merge-queue` で、承認した PR を会話のセッションの `ndf ci merge --approved-config` が
キューへ入れる設定のリポジトリに当たる。CD の workflow がマージする設定と、人がマージする設定（`merge.actor: human`）は対象外である。

**検査の構成が無くても、承認した PR は NDF のコマンドだけで出せる。** 構成を整える作業を先に済ませる必要はない。構成を持てない
リポジトリがあるためである（`workflows` の規則は組織のルールセットに置く規則で、組織のルールセットを持てないリポジトリには足せない）。
`release-steps answer` が返した `ndf ci merge` を打つと、NDF が次の 3 つの条件を読んで経路を選ぶ。

| # | 条件 |
| --- | --- |
| 1 | merge queue のグループの方式が `ALLGREEN` |
| 2 | 必須のチェック `ndf-release-config` の発行元が GitHub Actions |
| 3 | ルールセットの `workflows` の規則（マージ前にワークフローの成功を必須にする）が、検査のテンプレートのコピーをコミットの SHA で固定する |

| 条件 | 経路 | 承認と設定のバージョンを照らすもの |
| --- | --- | --- |
| すべてそろう | キューの検査を使う | キューの中の `ndf-release-config` がマージの直前に照らす。`ndf ci merge` も PR がキューを出るまで読み直す |
| 1 つでも欠ける | NDF だけで照らす（結果の `outputs.queue_check` が `self`） | `ndf ci merge` が、キューへ入れる前・入れた後・待つ間に照らす |

この設定で `--approved-config` を受けた `ndf ci merge` が `refused` で止まるのは、`--presentation` と `--approval` がそろわないとき、
マージ先の規則か設定を読めないとき、merge queue が無いときなどである。条件が欠けても、それを理由には止まらない。

### NDF だけで照らす経路の結果

先に並ぶ PR が `.ndf/project.json` を変えうる間は、入れずに待つ。待つ上限は `ci_budget`（既定 3,600 秒）で長くなりうるので、
`ndf ci merge` は背景で起動して完了の通知を受ける。

| 結果 | 次にすること |
| --- | --- |
| `ci_pending`（キューへ入れる前に待つ上限に当たった） | PR はキューの外で、承認は有効のまま。先に並ぶ PR がキューを出てから、`next` のコマンドを打つ |
| `ci_pending`（キューへ入れた後、検査が待つ上限までに終わらなかった）で、`next` に `--requeue` 付きのコマンドがある | PR の項目はもうキューに無く、再投入の回数が残っている。取り外しの結果（`outputs.dequeue`）が `removed` なら NDF が外し、`not_queued` なら外す時点ですでにキューに無かった。`next` のコマンドを打って入れ直す |
| 同じ期限切れで、`outputs.dequeue` が `merged` | 外す前に PR がマージされた。PR はもうキューに無い。マージの結果を確かめ、利用者に知らせる |
| 同じ期限切れで、`outputs.dequeue` が `superseded` | キューの項目は別の承認に結び付いているので、NDF は外していない。今の承認と、キューに PR が残っているかを確かめる |
| 同じ期限切れで、`outputs.dequeue` が `failed` か、`outputs.dequeue` が無い（承認と結び付いた項目が無いので、NDF は外す要求を送っていない） | PR はキューに残り得て、承認を確かめないままマージされ得る。キューの画面で PR の状態を確かめ、外すなら GitHub で外す |
| `ci_pending` で `next` が無く、理由が先行 PR を避けた入れ直しの上限（NDF が自分の PR を 3 回外した） | 先に並ぶ PR がキューを出てから、同じコマンドを打つ |
| `ci_pending` で `next` が無く、理由が再投入の上限（NDF 以外の理由で外れた PR の入れ直しと、検査の期限切れでキューから無くなった PR の入れ直しの両方を数える） | 外れた理由を確かめて、承認を取り直す |
| `approval_stale`（承認の後に設定が変わった・承認が取り消された） | 承認を取り直す |
| `transient`（GitHub の読み書きの失敗） | `next` のコマンドを打つ（無ければ結果の文の理由を直す）。PR がキューに残っているかは結果の文にある |

マージの後の読み取りで次の値が返ったら、利用者に知らせる。先頭へ入れる指定（`jump`）で入った PR や、確認の直後に入ってすぐ
マージされた PR などは、NDF の読み直しでは止められないためである。

| `outputs` のキー | 意味 |
| --- | --- |
| `config_drift` | マージ直前の設定が承認時と違う（`drift`）か、確かめられない（`unknown`） |
| `approval_revoked` | マージより前に承認が取り消されていた（`true`）か、確かめられない（`unknown`） |
| `entry_unbound` | マージされた項目に承認の結び付けが無い |

### 構成を整える（`ndf ci queue-setup`）

整えると、キューの中の検査がマージの直前にも照らすようになる。引数の無い読み取りは何も書かないので、まずこれを打つ
（`--repo`・`--base` を省くと、今のリポジトリと、設定の本番ブランチを読む）。

```bash
ndf ci queue-setup
```

| 読み取りの結果 | すること |
| --- | --- |
| `outputs.changes` に変更がある | 下の「許可を取って適用する」 |
| 変更が 0 件で、`outputs.missing` に `state` が `pending` の項目がある | 項目の `fix` の準備をして読み直す |
| 変更が 0 件で、`blocked` の項目に、変更 B のための `--org` で読み直す案内（`code` が `2・3`）があり、組織のルールセットを使える | この後に示す、`--org` で組織を指定する読み取りのコマンドで読み直す。初回の引数なしの読み取りは `--org` を付けていないので、組織のルールセットを使えるリポジトリでもこの項目が出る |
| 上のどれにも当たらない（`blocked` の項目だけがあるか、`missing` が空） | 何もしない。利用者に許可を求めない。構成が欠けていれば NDF だけで照らす経路で出す |

| 変更 | 書き換えるルールセット | 内容 |
| --- | --- | --- |
| A | リポジトリのルールセット | merge queue のグループの方式を `ALLGREEN` にする（条件 1） |
| B | 組織のルールセット | `workflows` の規則と、必須のチェック `ndf-release-config` を足す（条件 2・3） |

`queue-setup` はルールセットと merge queue を作らない。**A を先に、B を後に適用する。** `ALLGREEN` でないキューに B の必須の
チェックを足すと、先の項目の検査が成功していなくても、まとめてマージされ得るためである。許可は A と B で別に取る。

B は、本番ブランチに当たる組織のルールセットがあるときに、次の引数を付けて読む。

```bash
ndf ci queue-setup --org <組織名> --workflow-repo <固定先の所有者>/<固定先のリポジトリ> \
  --workflow-path .github/workflows/ndf-release-queue-check.yml
```

#### B の準備

組織のルールセットが固定するコピーは、対象のリポジトリではなく、組織の別のリポジトリ（固定先）に置く。対象のリポジトリの
`.github/workflows/` にも同じコピーがあると、同じ名前のチェックが 2 か所から出て、マージが止まり得るためである。
次の順に準備する。欠けている条件と直し方は、読み取りの `outputs.missing` にも出る。

**準備の中の次の 3 つの操作はレッドラインに当たるので、行う前に人の承認を得る。** `AskUserQuestion` の `metadata.source` に
次の区分を付けて質問し、承認の回答を得てから行う（区分の決まりは `development-workflow` の `references/asking.md`）。
後段の変更 B の許可はルールセットを書き換える許可なので、これらの操作には使えない。

| 操作 | 当たる共通原則 | 区分 | 質問で示すもの |
| --- | --- | --- | --- |
| 固定先へコピーを置く PR を出す（手順 1） | C5（他のリポジトリへ公開する） | `ndf-ask:redline:C5` | 固定先のリポジトリとその公開範囲、公開するファイル（`.github/workflows/ndf-release-queue-check.yml`）と置き換えたタグ |
| 公開でない固定先の Actions のアクセス設定を、組織内の共有にする（手順 1） | C2（認証・認可を変える） | `ndf-ask:redline:C2` | 固定先と、共有の範囲（共有した後にワークフローを使える組織内のリポジトリ）と、共有される中身（今回置くコピーに加え、固定先に既にある再利用できるワークフローとアクション。設定は固定先のリポジトリ全体に効く）と、共有先のリポジトリで固定先へのアクセス権を持たない外部コラボレーターも、それを使った実行のログを読めること |
| 必須のチェック `ndf-release-config` を外す（手順 2） | C2（認証・認可を変える） | `ndf-ask:redline:C2` | 外すチェックの名前、対象のルールセット（リポジトリか組織かと、その ID）、影響するブランチ |

1. **人の承認（上の表の C5）を得てから、固定先へコピーを置く PR を出して、`ndf ci merge` で入れる。** テンプレート
   [ndf-release-queue-check.yml](../assets/workflows/ndf-release-queue-check.yml) の `NDF_TAG` を、コメントの行も含めてすべて
   NDF のリリースタグ（`ndf--v<バージョン>`。`queue-setup` を打つ NDF と同じバージョン）に置き換える。ほかは変えない
   （テンプレートとの違いがあると B を適用できない）。
   固定先の作業場所で次を打つ

   ```bash
   mkdir -p .github/workflows
   sed 's/NDF_TAG/ndf--v<バージョン>/g' <NDF のプラグインのディレクトリ>/skills/release/assets/workflows/ndf-release-queue-check.yml \
     > .github/workflows/ndf-release-queue-check.yml
   ```

   ```bash
   ndf ci merge --pr <番号> --repo <固定先の所有者>/<固定先のリポジトリ>
   ```

   固定先は、ファイル名を `ndf-release-queue-check.yml` のままにし、組織のルールセットが当たらないリポジトリにする。
   固定先の公開範囲は、組織のルールセットが当たるすべてのリポジトリが実行できるものを選ぶ。公開でない固定先は、対象と同じ組織に
   置き、人の承認（上の表の C2）を得てから、Actions のアクセス設定を組織内の共有にする

   | 対象のリポジトリの公開範囲 | 使える固定先 |
   | --- | --- |
   | 公開（`public`） | 公開の固定先だけ |
   | 社内（`internal`） | 公開の固定先か、組織内で共有した社内の固定先 |
   | 非公開（`private`） | 公開の固定先か、組織内で共有した社内または非公開の固定先 |
2. **組織のルールセットが当たるリポジトリに残るコピーを、消す PR を `ndf ci merge` で入れる。** そのコピーが出す
   `ndf-release-config` を必須にしているルールセットがあると、消す PR は必須のチェックが出ずに進めない。`queue-setup` はこの必須の
   設定を外さないので、PR を出す前に、人の承認（上の表の C2）を得てから利用者が外す（変更前の設定はバックアップする）
3. **承認済みで開いている PR を、先に `ndf ci merge` で出す。** 組織のルールセットのワークフローは、適用の時点で開いている PR では
   起動しないためである
4. 読み直して、変更 B が出ることを確かめる

ワークフローのジョブと必須のチェックの差を CI で見張るリポジトリは、`ndf-release-config` をリポジトリの外が出すチェックとして
扱う設定にする。

B の適用の後は、適用より前から開いている PR にチェックが出ていない。承認を求める前に、その PR の HEAD を更新する
（ベースブランチをマージするか、空のコミットを足す）。

#### 許可を取って適用する

ルールセットは認可の設定なので、利用者が会話で許可した変更だけを適用する。各コマンドの結果の `next` が、対象の引数を付けた
次のコマンドを返す。許可は PR か Issue のコメントに残すので、`--on` にその番号を渡す。

1. 提示のコメントを書く

   ```bash
   ndf ci queue-setup --permit --present --change <変更の識別子> --on <PR か Issue の番号> \
     --repo <所有者>/<リポジトリ> --base <本番ブランチ> --ruleset <ルールセットの ID>
   ```

   変更 B では、組織と固定先も指定する。`--ruleset` には組織のルールセットの ID を渡す

   ```bash
   ndf ci queue-setup --permit --present --change <変更の識別子> --on <PR か Issue の番号> \
     --repo <所有者>/<リポジトリ> --base <本番ブランチ> --org <組織名> --ruleset <組織のルールセットの ID> \
     --workflow-repo <固定先の所有者>/<固定先のリポジトリ> --workflow-path .github/workflows/ndf-release-queue-check.yml
   ```

2. 利用者に、提示の URL（`outputs.presentation.url`）と、変更が当たるリポジトリとブランチの一覧
   （`outputs.presentation.reach.branches`）を示し、次の承認の文だけを返してもらう。リポジトリのルールセットの対象は
   `repo <所有者>/<リポジトリ> <ID>`、組織のルールセットの対象は `org <組織名> <ID>` と書く（名前は小文字）

   ```text
   <アカウント> は提示 <提示のハッシュ> の変更 <変更の識別子>（対象 repo <所有者>/<リポジトリ> <ルールセットの ID>）を許可する
   ```

3. 利用者の回答を記録する。回答が無いのに打たない

   ```bash
   ndf ci queue-setup --permit --answer --on <提示の URL> --change <変更の識別子> --presentation <提示のハッシュ> \
     --by <アカウント> --quote '<利用者が返した文>' --answered-at <回答の日時（時差付きの ISO 8601）> \
     --repo <所有者>/<リポジトリ> --base <本番ブランチ> --ruleset <ルールセットの ID>
   ```

4. 適用する（3 の `next`）

   ```bash
   ndf ci queue-setup --apply --on <提示の URL> --change <変更の識別子> \
     --repo <所有者>/<リポジトリ> --base <本番ブランチ> --ruleset <ルールセットの ID>
   ```

変更 B は、手順 1 の 2 つ目の例で提示する。手順 3・4 は、手順 1・3 の結果の `next` が変更 B の対象の引数を付けて返すので、それを打つ。承認者と、許可のコメントを書くアカウントは、
A ならリポジトリの管理者、B なら組織のオーナーに限る。トークンの権限が足りなければ、`--apply` はルールセットを変えずに要る権限を
示して止まる。変更前のルールセットの JSON は、手元の `.ndf/var/queue-setup/` に残る（コメントには載せない）。止まったら結果の文に
従う。`transient` は同じ `--apply` を打ち直せる。

## 会話のセッションとの分け方

| 場 | 持つサブコマンド |
| --- | --- |
| 会話のセッション | `materials`（承認資料を組む）・`present`（承認資料を見せる）・`answer`（回答を書く）・`notes`（変更点を組み直す）・`dispatch-merge`（`merge_on: dispatch` の設定） |
| workflow | `assemble`・`merge`（と `record`）・`publish` |

## ほかの CI から呼ぶ

GitHub Actions 以外の CI のテンプレートは無い。同じ並びのサブコマンドを、NDF の `bin/ndf` で順に呼ぶ。

```bash
ndf release-steps assemble --root . --channel production --level patch --base dev --production prod
ndf release-steps merge --root . --pr <リリースの PR の番号> --budget 3600
ndf release-steps record --root . --pr <リリースの PR の番号> --production prod --production-sha <本番へ入れたコミット>
ndf release-steps publish --root . --revision <本番ブランチへ入ったコミット>   # release.tag が null の設定では打たない
```

`release_branch` の設定では `assemble` と `materials` に `--units <スプリントブランチ>...` を、承認の対象が `production_pr` の設定では
`materials` に `--pr <本番の PR の番号>` を渡す。引数と停止理由は [release-steps.md](release-steps.md) の
「設定したリリースの形で組むサブコマンド」にある。
