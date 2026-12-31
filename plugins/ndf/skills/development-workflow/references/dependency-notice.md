# サブリポジトリの更新の知らせを置く

サブリポジトリが更新されたことを、サブリポジトリの側からメインリポジトリへ GitHub の上で知らせる。置くかは任意である。

- **`ndf supervisor` は、まだこの知らせを読まない。** 今置いても、知らせが Actions の実行の一覧に残るだけである
- 計画に入っているサブリポジトリは、知らせが無くても周ごとの取得で更新に気づける。トークンを増やさないため、そこには置かない
- 知らせが伝えるのは「見る時期が来た」ことだけである。新しいバージョンと変更の中身は `ndf supervisor` が自分で読みに行くので、知らせに書かない

## 置き方

例: サブリポジトリ `acme/ui-parts` の更新を、メインリポジトリ `acme/shop` へ知らせる。

1. メインリポジトリの既定ブランチの `.github/workflows/ndf-dependency-notice.yml` に、テンプレート
   [ndf-dependency-notice.yml](../assets/workflows/ndf-dependency-notice.yml) を写す。ファイルの名前と中身は変えない
2. 知らせに使うトークンを作る（下の「トークン」）
3. サブリポジトリの Settings → Secrets and variables → Actions で、トークンを秘密 `NDF_DEPENDENCY_TOKEN` に入れる
4. サブリポジトリの `.github/workflows/ndf-dependency-notify.yml` に、テンプレート
   [ndf-dependency-notify.yml](../assets/workflows/ndf-dependency-notify.yml) を写し、次の 2 つを書き換える

| 書き換える所 | 値 | 例 |
| --- | --- | --- |
| `on.push.branches` の値 | サブリポジトリのベースブランチの名前 | `trunk` |
| `OWNER/MAIN_REPOSITORY` | 知らせる先のメインリポジトリ | `acme/shop` |

5. サブリポジトリのベースブランチへ push し、メインリポジトリの Actions に `ndf-dependency: acme/ui-parts` という名前の実行ができれば届いている

- サブリポジトリのワークフローが `github.token` で公開したリリースでは、知らせのワークフローが始まらない（GitHub の決まり）
- トークンの期限が切れると、サブリポジトリの知らせのワークフローが失敗する。メインリポジトリの動きは変わらない

## トークン

知らせは `workflow_dispatch` で送る。Fine-grained personal access token を、サブリポジトリごとに 1 つ、次の形で作る。

| 項目 | 値 |
| --- | --- |
| Repository access | Only select repositories で、メインリポジトリ 1 つだけ |
| Repository permissions | Actions の Read and write だけ（Metadata の読み取りは自動で付く）。Contents は付けない |
| Expiration | 必ず付ける。90 日以内を勧める |

`repository_dispatch` を使わないのは、Contents の書き込みの権限が必要で、漏れるとメインリポジトリのコードを書き換えられるからである。

**サブリポジトリに書き込める人は、ワークフローを書き換えてこの秘密を読める。** 次の「漏れたとき」にできることを任せられる人だけが
書き込めるサブリポジトリに置く。

## 漏れたとき

漏れたトークンでは、期限が切れるまで、メインリポジトリで次のことができる。コードの書き換えはできない。

- `workflow_dispatch` を持つワークフローを、好きな入力で起動する。リリースやデプロイを手で起動できるワークフローがあれば、それも含む
- 実行を取り消す・やり直す・消す、フォークの PR の実行を許す、ワークフローを止める
- 実行のログと成果物を読む

偽の知らせだけなら、`ndf supervisor` が更新を見に行く回数が増えるだけで、判断の中身は変わらない。リリースやデプロイのワークフローは、
承認が必要な Environment を通す形にしておくと、起動されても承認の前で止まる。

漏れたか、その疑いがあるときは、次の順に行う。

1. トークンを作った人が、GitHub の Settings → Developer settings → Personal access tokens → Fine-grained tokens で、そのトークンを消す
2. メインリポジトリの Actions で、漏れた後の実行に身に覚えの無いもの（特にリリースとデプロイ）が無いか、止められたワークフローが無いかを見る
3. ログと成果物に秘密の値があれば、その値も作り直す
4. サブリポジトリのワークフローの変更とログを見て、漏れた所をふさぐ
5. 新しいトークンを作り、サブリポジトリの秘密 `NDF_DEPENDENCY_TOKEN` を入れ替える
