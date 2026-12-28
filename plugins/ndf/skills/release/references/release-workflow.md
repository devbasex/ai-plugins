# リリースを利用者のリポジトリから起動する

NDF（ndf-next）の workflow を置くリポジトリでは、リリースの書く操作（リリースブランチの組み立て・タグ）を利用者の
リポジトリの GitHub Actions の workflow が行う。リリースの PR の承認は GitHub のレビューか `ndf run` の承認の工程で受け、
マージは GitHub の画面か `ndf ci merge` で行う（workflow はマージしない。#5775）。タグと GitHub Release を作るかは
`release.tag`・`release.github_release` が決める。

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
4. リリースの PR の承認を受けてから、GitHub の画面か `ndf ci merge --pr <リリースの PR の番号>` でマージする
5. `prod` への push でテンプレートが `publish` を流す。この例は `tag` が `v{version}`・`github_release` が真なので、
   タグ `v1.2.3` と GitHub Release を作る（`tag` が `null` ならどちらも作らない）

### 入力 prs が無い写し

**`prs` の入力が無い写しは、既存の workflow に入力 `prs` を追加し、`prs` を受けるバージョンの NDF を呼ぶように書き換える。**
組み立てを起動するときに `prs` にスプリントの PR を指定すると、workflow がその値を `ndf release-steps assemble --prs` に渡す。
`prs` が無い写しでは、本番ブランチへまだ入っていないスプリントの PR をマージしてリリースを組み立てられない。
書き換えは次のとおり行う。

1. 写しの `workflow_dispatch` に入力 `prs` を、ジョブの `with` に `prs` を足す（今のテンプレートと同じ定義）
2. `uses:` の `@` の後と `with.ndf_ref` の両方を、再利用可能なワークフローが `prs` を受けるバージョンの NDF の同じタグに書き換える。
   古いタグのまま `with.prs` を足すと、呼び出し先に無い入力を渡すことになる。GitHub Actions はその workflow を無効と判定し、
   組み立て・公開のどちらも動かなくなる
3. ファイル全体をテンプレートで置き換える場合は、写しに書いてあった本番ブランチの名前（`on.push.branches`）と秘密の名前を
   引き継ぐ（「テンプレートの置き方」の表）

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
| `step` | すべて | `assemble`・`publish` |
| `channel`・`level` | `assemble` | チャネル（`production`・`dev`）と上げる幅（`patch`・`minor`・`major`） |
| `units` | `assemble` | `release_branch` の設定で集めるスプリントブランチ（空白か改行の区切り） |
| `prs` | `assemble` | 本番ブランチの最新コミットを起点に、一時の作業場所へマージするスプリントの PR（`<番号>@<HEAD の SHA>` を空白か改行で区切る）。本番ブランチそのものは変えず、組み立てでは承認用のリリースの PR を作る。空ならマージせずに組む。使える構成は表の後の段落にある |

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
- 渡すトークンは、リポジトリに write 以上の権限を持つ利用者に紐づくもの（その利用者の Fine-grained token など）にする
- 渡さないと、`assemble`・`publish` は `github.token` で動く。`github.token` が作ったリリースの PR の CI は承認待ちで止まり、
  実行の記録に警告が出る。リポジトリに書き込み権限のある人が、PR の画面の **Approve workflows to run** で起動する
- タグの push や GitHub Release の作成で別のワークフロー（デプロイ・ストアへの提出など）を起動する構成では、`publish` にも
  `release_token` を渡す。`github.token` が作ったタグと GitHub Release のイベントは、新しいワークフローの実行を作らない
  （`workflow_dispatch` と `repository_dispatch` を除く。[GitHub の説明](https://docs.github.com/en/actions/concepts/security/github_token#when-github_token-triggers-workflow-runs)）。
  渡さないと、タグと Release だけが作られて後のデプロイが起動しない
- `assemble` が流す `.ndf/release.json` の手順へは、このトークンを渡さない（環境から消し、作業場所の `.git/config` にも残さない）

## 会話のセッションとの分け方

| 場 | 持つサブコマンド |
| --- | --- |
| 会話のセッション | `materials`（リリースの PR の本文を組む）・`notes`（変更点を組み直す）・`record`（マージの後のリリース記録） |
| workflow | `assemble`・`publish` |

## 版上げの Pull Request を作らない形で、出すコミットの CI を待つ

版番号のファイルを持たず、バージョンが日付と時刻の `trunk` のリポジトリは、必須のチェックがすべて通ったコミットを
`ndf run --release` で出す。本番ブランチへの push で CI を流さないなどで結果がまだ無いときに、CI を起動して待つよう、
`branch_strategy.release` に `ci` を書ける。

```json
"ci": {
  "workflow": "ci.yml",
  "checks": ["leak-check-push"]
}
```

| キー | 意味 | 省いたとき |
| --- | --- | --- |
| `workflow` | 起動するワークフローのファイル名（`.github/workflows/` の下の名前）。`workflow_dispatch` を持ち、必須の入力の無いものにする | CI を起動しない |
| `checks` | 必須のチェックに加えて、成功するまで出さないチェックの名前。`--commit` で渡したコミットにも効く | 必須のチェックだけを見る |

- どちらか 1 つは書く。ほかのリリースの形に `ci` を書くと、設定の検査が落ちる（R14）
- 起動するのは、すべてのチェックが通ったコミットが無く、最も新しいコミットに失敗も動いているチェックも無くて、結果が足りないときだけである。
  同じコミットでは 1 回だけ起動し、同じコマンドを実行し直すと、起動した CI の続きを待つ
- 待つ上限は、起動した時点から 60 分である。CI が落ちるか上限を過ぎると、チェックの名前か CI の実行の URL を出して止まる
- 起動には、`ndf run` が使う GitHub の認証に、Actions の書き込みの権限が必要になる

## stable と dev の 2 つのリリースチャンネルで出す

本番ブランチの変更を dev（`X.Y.Z-dev.N`）へすぐ反映し、落ち着いたものだけを stable（`X.Y.Z`）として出すリポジトリは、
`branch_strategy.release` の `version_form` を `channels` にして `stable` を書く。`trunk` で、`version_store.kind` が `none`、
`approval.target` が `release_pr`、タグと GitHub Release を作る形だけに書ける（R15）。

```json
"version_form": "channels",
"stable": {
  "severe_label": "重い不具合",
  "days": 7,
  "first_version": "1.0.0"
}
```

| キー | 意味 | 省いたとき |
| --- | --- | --- |
| `severe_label` | 重い不具合の Issue に付けるラベル。付いた Issue が開いている間は stable を出さない | 省けない |
| `days` | 本番ブランチに入ってから stable の候補になるまでの日数 | 7 |
| `first_version` | stable のタグがまだ無いときに出す番号 | 初めの stable を出さずに止まる |

- `ndf run --release patch` は、日数がたち、重い不具合が無く、必須のチェックの通った最も新しいコミットを選び、必ず承認で止まる
- `ndf run --release patch --hotfix <PR の番号>...` は、本番ブランチに入った直しだけを前の stable に足し、日数を待たずに承認を求める。
  必須のチェックは飛ばさない。急ぎの直しのブランチで CI が流れないリポジトリは、上の `ci` の `workflow` を書く

## ほかの CI から呼ぶ

GitHub Actions 以外の CI のテンプレートは無い。同じ並びのサブコマンドを、NDF の `bin/ndf` で順に呼ぶ。

```bash
ndf release-steps assemble --root . --channel production --level patch --base dev --production prod
ndf ci merge --pr <リリースの PR の番号> --required <必須のチェック>   # リリースの PR の承認を受けてから
ndf release-steps record --root . --pr <リリースの PR の番号> --production prod --production-sha <本番へ入れたコミット>
ndf release-steps publish --root . --revision <本番ブランチへ入ったコミット>   # release.tag が null の設定では打たない
```

`release_branch` の設定では `assemble` と `materials` に `--units <スプリントブランチ>...` を、承認の対象が `production_pr` の設定では
`materials` に `--pr <本番の PR の番号>` を渡す。引数と停止理由は [release-steps.md](release-steps.md) の
「設定したリリースの形で組むサブコマンド」にある。
