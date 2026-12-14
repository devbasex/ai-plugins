---
covers:
  - "plugins/ndf/src/ndf/domains/release/**"
  - "plugins/ndf/src/ndf/core/release_*.py"
  - "plugins/ndf/src/ndf/core/production_*.py"
  - "plugins/ndf/skills/release/**"
  - "plugins/ndf/skills/release-verification/**"
  - "plugins/ndf/skills/deploy/**"
  - "plugins/ndf/skills/cherry-pick-pr/**"
  - "plugins/ndf/tests/domains/release/**"
  - "plugins/ndf/tests/core/test_release_config*.py"
  - "plugins/ndf/tests/skills/test_release_workflows.py"
  - ".ndf/release.json"
  - "scripts/benchmark-repos.json"
  - "scripts/check-benchmark-repos.py"
  - "scripts/tests/test_check_benchmark_repos.py"
  - "scripts/token-usage-snapshot.py"
  - "scripts/tests/test_token_usage_snapshot.py"
---

# バージョンのリリース

マージした変更を、バージョンの番号・変更点・タグ・GitHub Release のそろった形で利用者へ届ける。利用者が決めるのはバージョン種別（patch・minor・major）だけで、バージョンを上げる Pull Request の作成からタグまでは、NDF と CD（リポジトリの GitHub Actions）が分けて受け持つ。

## 2 つの入り口

| 入り口 | 使う場面 | 受け持つ所 |
| --- | --- | --- |
| `ndf run --release <幅>` | `ndf run` で開発するリポジトリ。人の承認を待つのは、[本番へのマージの承認](approval.md#本番へのマージの承認) が必要なリポジトリの、版上げの PR だけ | 流れは [自動開発](run.md#リリース) の `domains/run/release.py`、部品はここ |
| `ndf release-steps <段階>` | 11 系の工程。承認ゲートを通してから出す | すべてここ。会話の工程（`legacy-workflow.md`）と CD の workflow が段階ごとに打つ |

どちらも、バージョンを上げる PR を本番ブランチへマージし、そのマージを受けた CD がタグと GitHub Release を作る、という形は同じである。タグを NDF の手元で打たないのは、公開したタグの作成を CD の 1 か所に寄せ、ruleset で更新と削除を禁じられるようにするためである。

## 処理の流れ

```mermaid
sequenceDiagram
    participant N as ndf（run --release か release-steps）
    participant G as GitHub
    participant CD as Release CD（release-steps publish）
    N->>N: 前のバージョンの後に入った PR を集める
    N->>N: バージョンを書き、変更点を組む
    N->>G: release/v<バージョン> の PR（本文とコミットに変更点）
    N->>G: 必須のチェックを待ってマージ
    G->>CD: 本番ブランチへの push
    CD->>CD: 入ったコミットのバージョンを読む
    CD->>G: 足りないタグと GitHub Release を作る
    N->>G: 本番ブランチと開発のブランチが別なら、本番ブランチを開発のブランチへ戻す
```

戻す理由と、`ndf run --release` での戻し方は [自動開発](run.md#本番ブランチを開発のブランチへ戻す) にある。

## モジュールの構成

`domains/release/` は 50 本ほどのモジュールからなる。判断だけのものは名前が `_decide` で終わる。

| まとまり | 主なモジュール | 責務 |
| --- | --- | --- |
| バージョン | `version_store`・`version_decide`・`plugins` | バージョンの保存先の読み書き、次のバージョンの計算、2 つのバージョンの間のバージョン種別の見分け |
| 名前と形 | `names_decide`・`forms_decide`・`route_decide` | タグとブランチの名前の書式、リリースの形、PR の起点とマージ先 |
| 材料 | `gather`・`included_decide`・`since_decide`・`changes_decide` | 前のバージョンの後に入った PR と差分を Git と GitHub から集める |
| 変更点 | `notes_decide`・`notes`・`placement` | 含む PR の本文から変更点のブロックを組み、読み戻して照らす |
| 組み立て | `assemble`・`workspace`・`trusted_steps`・`ndf_settings` | 一時の作業場所でバージョンを書き、`.ndf/release.json` の手順を流し、PR を作る |
| 公開 | `tagging` | 本番へ入ったコミットのバージョンで、足りないタグと GitHub Release を作る |
| 承認とマージ | `trail`・`approval_decide`・`land*`・`dispatch*`・`merge_rejudge`・`core/release_approval`・`core/release_config` | 11 系の承認の証跡、証跡の後のマージ |
| 記録 | `record*`・`acceptance_*`・`delivery_confirm`・`core/release_record`・`core/production_*` | 含めた PR へのリリース記録、リリース後テストの対応の記録 |
| 入り口 | `cli`・`cli_args` | `ndf release-steps` の引数と結果 |

`ndf run --release` が使うのは、バージョン・名前と形・材料・変更点・組み立ての一部（`ndf_settings`）だけである。承認と記録のまとまりは 11 系の工程のためにあり、置き換えたら消す。

### バージョンの保存先

バージョンをどこに持つかは `.ndf/project.json` の `branch_strategy.release.version_store` で決まり、`version_store.load` がアダプターを選ぶ。種類は `plugin`（マーケットプレイスの各プラグインの定義）・`json`・`pubspec`・`tag`（ファイルに持たずタグから読む）・`none` である。ほかのモジュールは種類の名前で分岐せず、アダプターの口だけを呼ぶ。言語やパッケージの形が増えても、アダプターを 1 つ足せば済むようにするためである。`none` は番号を残さないので、`ndf run --release` は版上げのコミットの題から数える（[バージョンを持たない設定の番号](run.md#バージョンを持たない設定の番号)）。

### 設定の手順と PR を入れて組むとき

`.ndf/release.json` の組み立ての段階（`production`・`dev`）の手順は、バージョンを書いた後に流す。手順が書いてよいのは、保存先のアダプターが書いたファイルと、手順が `writes` に申告したパスだけで、その外が変われば組み立てを止める。申告せずに書いたファイルを、バージョンを上げる PR に紛れ込ませないためである。

まだマージしていない PR を入れて組むとき（`--prs`）は、入れた PR のファイルを承認の前に実行しない。手順は本番ブランチの先頭のコミットを取り出した別の作業場所で流し（`trusted_steps`）、そこで手順が変えた差分だけを、PR を入れた作業場所へ 3-way で当てる。差分には手順の `writes` に加え、保存先が書いたファイルも含める。手順がマニフェストの説明文などを書き換えることが多く、外すとその書き換えが消えるためである。差分を PR の変更と合わせられなければ、PR を先にマージするよう伝えて止まる。

### 変更点

変更点は、含む PR の本文から組む。バージョンを上げる PR の本文と、バージョンを上げるコミットの行 `Ndf-Notes`（変更点の SHA-256）の両方に同じブロックから書く。CD は本文のブロックを GitHub Release の本文にし、コミットの値と違えば公開しない。PR の本文が後から書き換えられても、照らせば気づける。理由は [設計書](../design.md#変更点は-pull-request-の本文から作る) にある。

### 設定の手順（`.ndf/release.json`）

リポジトリごとに必要な作業は、`.ndf/release.json` の `steps` に段階を付けて書く。段階は `production`（本番の組み立て）・`dev`（開発版の組み立て）・`verify`（リリース後のテスト）・`report`（版上げの PR に載せる報告）の 4 つである。どれも GitHub の認証の値と git の設定の上書き（`GIT_CONFIG_*`）を消した環境で流す。リリースの書き込みのトークンを、承認の前の手順に渡さないためである。ほかの資格情報（Redmine のキーなど）は、[子へ親の環境を受け継がせる規則](external-services.md#秘密の受け渡し)のとおり、そのまま渡る。

`report` は `ndf run --release` が、バージョンを書いて送った後の一時の作業場所で流し、標準出力を版上げの PR の本文の変更点の後に載せる。ほかの段階と違い、失敗してもリリースを止めず、失敗したことを本文に載せる。報告は人が読んで判断する材料であり、リリースの可否を決めるものではないからである。送った後に流すので、手順が書いたファイルはコミットに入らない。

同じファイルの `debt` は、`ndf run --release` が出した後に負債を測る範囲と上限である。測り方と起票は [自動開発](run-refactoring.md#負債を測る) にある。ai-plugins は `plugins/ndf/src` だけを測り、検査の上限を並べた `ratchet.json` のような `.json` のデータを `exclude` で外す。コードではないデータの増減を負債と数えないためである。

`queue` は、`ndf queue` が判断を回す起点の値（[判断を回す起点](queue.md#判断を回す起点)）、同じ失敗で流すのをやめる回数（[同じ失敗が続いたとき](queue.md#同じ失敗が続いたとき)）、自動の PATCH の最短の間隔（[自動の PATCH の間隔](queue.md#自動の-patch-の間隔)）、だれが作成した Issue を流してよいか（[作成者で絞る](queue.md#作成者で絞る)）である。

ai-plugins は `report` に、ベンチマークのリポジトリ（[開発指針](../../development-guideline.md#ndf-を使うリポジトリベンチマーク)）との照合を置いている。`scripts/check-benchmark-repos.py` が、一覧（`scripts/benchmark-repos.json`）の各リポジトリの NDF の設定と文書を浅く取り、設定がスキーマに通るかと、文書が指す Skill・サブコマンドが NDF にあるかを表にする。食い違いと読めなかったリポジトリは載せるだけで、終了コードは 0 にする。機能を消す変更がベンチマークを壊していないかを、リリースのたびに人が見られるようにするためで、止める判断は人に残す。

ai-plugins は正式版を出すときに、版ごとのトークン消費と所要時間の記録を `scripts/token-usage-snapshot.py` で残す。記録は `docs/metrics/ndf-token-usage/records.jsonl` へ 1 行足し（同じ版で走らせ直せば同じ行を書き直す）、最新の記録の表を `latest.md` へ書き直す。手元の会話の記録は 90 日で消えるので、版の差を後から比べられるようにコミットしておく。リリースごとにファイルを 1 組ずつ足すと、件数が増え続けてリンク検査の時間を押し上げるため、追記型の 1 本にまとめ、何回出してもファイル数が変わらない形にしている。次の記録の表は前の記録の最後の版から始めるので、読むのは前の 1 行だけで足りる。エージェントが `latest.md` に書き足した読み取りは、次に書き直す前にその記録の行へ移し、消さない。`records.jsonl` は `.ndf/project.json` の `docs.files` に入れ、記録だけの変更を文書だけの変更として扱わせる。記録の形と読み取りの手引きは `docs/metrics/ndf-token-usage/README.md` にある。

### 公開（CD）

`release-steps publish` は、1 回の push で本番へ入った first-parent のコミットを古い順に見る。各コミットの設定で、タグの書式・GitHub Release の有無・バージョンの保存先を決め、バージョンが変わったコミットだけを公開する。

## 異常系

| 起きたこと | 扱い |
| --- | --- |
| 同じ名前のタグが別のコミットを指している | 動かさずに止まる（`refused`）。出したタグは利用者が戻る目印のため |
| Claude Code と Codex の定義のバージョンが食い違う | タグを作らずに止まる |
| 本文の変更点とコミットの値が違う・PR が見つからない | そのコミットの公開だけを止める。前のコミットで作ったものは残り、もう一度実行すると残りを作る |
| 前のバージョンの後に PR が無い | バージョンを作らない（`not_applicable`） |
| 上げるバージョンが無く、まだマージしていないスプリントの PR だけをまとめて入れる PR（まとめの PR）になる | PR を作らずに止まり、スプリントの PR を先にマージするよう伝える。まとめの PR が版数を変えないことは、本番へ進むコミットで確かめられない（[テスト・CI・マージ](ci.md#マージ)）。作ってから断ると承認の手間が無駄になるので、組み立ての時に止める |
| 設定が無い・形が違う・扱わない形 | `precondition` で止まる |
| GitHub の書き込みの制限 | `infra_wait` で止まり、待つ秒を返す |

`release-steps` は例外の種類を停止理由の種類に写す表を 1 つ持ち、呼ぶ側は文でなく種類で次の手を決める。

## 手順（Skill）

| Skill | 受け持つこと |
| --- | --- |
| `release` | リリースの形ごと（プラグイン・サービス・モバイル・文書・スライドなど）の届け方と、CD の置き方。AI が会話の中で読む |
| `release-verification` | 出したバージョンを利用者の環境で確かめる |
| `deploy` | 機能ブランチを `qa/*` などの環境ブランチへ出す PR を作る |
| `cherry-pick-pr` | マージした直しを別の環境ブランチへ cherry-pick の PR で入れる |

`deploy` と `cherry-pick-pr` は、利用者が名前で呼んだときだけ動く。環境ブランチへの書き込みを、会話の流れで AI が選ばないようにするためである。

### サービスのデプロイ後の確認

サービスでは、`release-verification` が受け入れ条件を確かめる前に、反映した系が動いているかを機械で確かめる。通らなければ受け入れ条件を確かめずに不合格にする。動いていない系で条件を確かめても、結果に意味が無いためである。型（スクリプトのテンプレートと手で確かめる順）は `release-verification` の `references/post-deploy-checks.md` が 1 か所で持ち、リポジトリは写して確かめる URL やコマンドを書き換える。

- **見るのはヘルス・スモーク・稼働版とコミットの一致・デプロイの workflow の成否。** キューとワーカーを持つアプリでは、Web とワーカーのイメージが同じコミットか、キューの滞留、失敗したジョブと DLQ の件数も見る。Web だけを見ると、古いイメージのまま残ったワーカーを見落とすためである
- **確かめた対象が 0 件なら失敗にする。** 項目を空にしたテンプレートが通ると、何も確かめずに合格と記録されるためである
- **基盤に依らない形にする。** 応答は `curl`、workflow は `gh`、イメージと件数はリポジトリが書くコマンドの出力で比べ、ECS・Kubernetes・SQS などの違いはコマンドの中に閉じる
- 進め方 `auto`・`fast` では、`.ndf/pace.json` の `<進め方>.verify` に写したスクリプトを書いて呼ぶ。終了コードが 0 でなければ導入の確認は通らない

### IaC の反映

IaC（AWS CDK・Terraform など）の反映は、人手の作業として工程の外へ出さず、`release.deliveries` の 1 行（`kind: manual`・`paths` で IaC のディレクトリを指す）として扱う。IaC を変えたリリースだけがその行を対象にし、デプロイの確かめが結果を読むコマンド（反映後に差分が残っていないかを見る）で反映を確かめる。コードは増やさず、既存の配る対象の仕組みに載せる。型と順序の手順は `release` Skill の `references/iac-deploy.md` にある。

- **差分を取る・見せる・承認した差分だけを反映する、を分ける。** `cdk deploy`・`terraform apply` を直に打つと、承認した差分と反映する差分が同じだという保証が無い。IaC の反映は削除や置き換えでデータを失い、前のリビジョンへ戻しても消えたものは戻らない。そのため承認資料に差分（失うおそれのある変更を先頭に）を載せ、差分から作った確認の値が一致したときだけリポジトリのスクリプトが反映する
- **アプリと IaC が別のリポジトリなら、足すのは IaC が先・使うのはアプリが後・消すのは IaC で最後。** 前のステップがすべての環境に届いてから次を反映する。足す IaC と使うアプリは 1 回の承認にまとめ、消す IaC は動いているアプリを壊さないよう次のリリースで別に承認を得る
- **読み取りだけの資格情報で確かめる。** 確かめのコマンドへ反映の資格情報を渡さない

### サービスの DB の移行

サービスのリリースが DB のスキーマかデータを変えるときの規則は、`release` の `references/db-migration.md` が 1 か所で持つ。`design` のデータの構造の「移行」の欄と、サービスの形の「取り消し」は、そこを指すだけにする。[`ndf run` の AI](run-skills.md) も移行を書くときとレビューするときに読むので、会話の承認の手順は入れず、サービスの形の文書（`form-service.md`）に置く。

- **移行は、新しいイメージを使ったデプロイの前の一回きりのタスクで流す。** 成功してからアプリを切り替え、失敗したら切り替えずに止める。前のバージョンが動き続け、利用者へ届かないためである。ビルドの中では流さない。イメージを作っただけで本番の DB が変わり、ビルドの再実行のたびに流れ、ビルドの実行環境に本番への書き込みの権限を渡すことになるからである
- **足す移行（拡張）と消す移行（縮小）を別のリリースに分ける。** 新旧のアプリが混ざる間も、前のバージョンへ戻した後も、今のスキーマで動くようにするためである。拡張の失敗は前進で直し、縮小は流す前にバックアップを取る
- **本番へ出したスキーマの削除・改名・型変更は、流す前に人の承認を得る。** バックアップからの復元でしか戻せないためである。会話で進めるリリースでは、プロジェクト MVV の「必ず人の承認が要る操作」へ足しておくと、承認ゲートの MVV 判定がレッドラインとして扱い、`pace: fast` でも止まる

## 本番へのデプロイの見届け

`ndf run` がマージしただけで完了にすると、CD が落ちて変更が届いていないことに誰も気付かない。そのため、本番ブランチへ入れた後に、ブランチ戦略の設定にあるデプロイの結果を待ち、通るまで完了にしない。例えば次の設定では、Issue の PR を main へマージした push で動いた `deploy.yml` が成功するまで待ち、失敗なら Issue を開いたまま理由を返して止まる。

```json
"deliveries": [{"target": "本番（ECS）", "kind": "auto", "trigger": "main へのマージ", "versioned": false, "result": {"workflow": "deploy.yml"}}]
```

- 見届けるのは、本番ブランチへ入れる所の 2 つである。開発のブランチが本番ブランチなら、Issue の PR のマージの後（[工程](run.md#工程) の `deploy`）。版上げの PR を出す設定なら、その PR のマージの後（[リリース](run.md#リリース)）
- 待つのは `release.deliveries` のうち、本番ブランチで自動に動き、結果の読み方（`result` の `workflow` か `command`）を持つ行である。`deliveries` が無ければ `release.cd.workflow` を待つ。手で届ける行と、読み方の無い行は、結果を読めないので待たない
- バージョンを持つ行（`versioned`）は版上げの PR で届くので、Issue の PR のマージでは待たない。GitHub Release を作る CD は、リリースが Release のできたことで確かめるので、重ねて待たない
- `paths` を持つ行は、変えたファイルが当たるときだけ待つ。当たらない変更では CD が動かず、待っても終わらないためである
- 実行は、PR を本番ブランチへ入れた push の先頭のコミットで探す。マージキューは複数の PR を 1 回の push で入れ、CD は先頭のコミットで 1 回だけ動くので、PR のマージのコミットで探すと見つからないためである
- 結果の読み方・待ちの上限（`result.timeout_seconds`、無ければ 1800 秒）・対象の決め方は、バージョンの無いリリース記録と同じ関数を使う。成功のほかの結論（取り消しを含む）と、上限までに終わらないものは、通らなかったとして止まる
- もう一度実行すると待ちから続ける。落ちた workflow は、GitHub で実行し直して通せば先へ進む

## 決めたことと理由

- **リリースは記録のファイルを持たない。** バージョンのブランチの名前、PR の状態、GitHub Release の有無から続きを決められる。写しを持つと実物とずれる
- **前のバージョンの後に PR が無ければバージョンを作らない。** 同じコマンドをもう一度実行しても、中身の無いバージョンが増えない
- **リポジトリの違いは設定の値で受ける。** 保存先・タグの書式・形・CD の有無を `branch_strategy.release` に書き、コードに固有の名前を書かない
- **`ndf run --release` は 11 系の承認と記録のまとまりを呼ばない。** 開発のブランチと本番ブランチが別なら、フェーズによらず [本番へのマージの承認](approval.md#本番へのマージの承認) を待つ。同じなら、承認が必要なリポジトリでだけ待つ
