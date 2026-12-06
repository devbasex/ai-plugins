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

## merge queue の検査を置く

`merge.method` が `merge-queue` で、会話のセッションの `ndf ci merge` が本番へのマージをキューへ入れるリポジトリは、
テンプレート [ndf-release-queue-check.yml](../assets/workflows/ndf-release-queue-check.yml) を置く。キューの検査が、
承認の時点と同じ設定のバージョンでマージされるかを照らす。`--approved-config` を受けた `ndf ci merge` は、次の 4 つがそろわなければ
キューへ入れずに `refused` で止まる。

- マージ先のルールセットの `workflows` の規則（マージ前にワークフローの成功を必須にする）で、このファイルをコミットの SHA で
  固定する。規則が指す定義は、ふつうの起動の対象にならない場所（組織の別のリポジトリなど）へ置く
- 同じルールセットの必須のチェックに `ndf-release-config` を入れ、発行元を GitHub Actions にする
- merge queue のグループの方式を `ALLGREEN` にする
- テンプレートの `NDF_TAG` を、動かす NDF のタグに書き換える

**次の順番は、`merge.method` が `merge-queue` で、承認した PR を `ndf ci merge --approved-config` でキューへ入れる設定のリポジトリに当たる。**
CD の workflow がマージする設定や、人がマージする設定（`merge.actor: human`）は、このセクションの対象外である。

**置く順番は、ファイルを置く PR のマージが先で、ルールセットの変更が後である。** 必須のチェック `ndf-release-config` を先に足すと、
まだ無いチェックをすべての PR が待って止まる。次の順に進める。

1. テンプレートを `.github/workflows/` へ置く PR を出す。**同じ PR で、ワークフローのジョブとルールセットの必須のチェックの
   差を見張る仕組み（リポジトリの CI に置いたもの）にも、`ndf-release-config` を設定する。** 設定が無いと、新しいジョブを
   「必須に載っていない」と判定して、この PR の CI が落ちる（ルールセットへ足すまでの「追加待ち」の設定へ入れる。
   足した後は成功のまま残る）。見張る仕組みを持たないリポジトリは、この手順を飛ばす
2. この PR をマージする。`ndf ci merge` はまだ `refused` で止まるので、承認済みの PR と同じに GitHub 上で人がマージする
3. ルールセットへ `workflows` の規則と必須のチェックを足す（ルールセットの変更は利用者が行う。変更前の設定はバックアップする）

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
