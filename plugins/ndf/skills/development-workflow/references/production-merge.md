# 自動反映の本番チャネルへのマージ（リリース承認ゲート）

`SKILL.md` の「本番系へ届く操作」のうち、Pull Request のマージがリリース承認ゲートに当たる場面の細部。
**承認を求めるのは、開発の工程（`/ndf:development-workflow`）が扱う PR だけである。** `ndf ci merge` が head のブランチ名を今と過去のマージ先の設定に照らし、
工程の PR に当たらないと判定した PR は、承認を求めずにマージする（下の「工程の外の PR と、判定できないとき」）。工程の PR で、次の場合は、承認を得てからマージする。
詳しい判定は下の「マージ先ごとの判定」の表にある。

- 本番チャネル宛てで、本番に適用される自動反映の行がある
- 本番チャネル宛てで、反映の方法の設定（`release.deliveries`）が無く、`release.cd` がオブジェクト（自動で反映する）か `null`（未設定）である

## 例: project-trygroup-prd の 2 本のマージ

次の例は、`release.deliveries` に自動で反映する設定を書いた構成である。本番に適用される自動反映の行は、`release.deliveries` のうち、
`kind` が `manual` でなく、`channel` が `production` か省略か `null` の行である。`channel` を省いた行はどのチャネルにも適用されるため、本番にも適用される。
ブランチ戦略の設定（`.ndf/project.json` の `branch_strategy`）が `branches.base: develop`・`branches.production: main` を持ち、
`release.deliveries` に、stg へ自動で反映する `channel: base`・`kind: auto` の行と、prd へ自動で反映する `channel: production`・`kind: auto` の行を持つとき:

1. 実装の Pull Request（`develop` 宛て）は、`develop` が本番チャネルでないため止まらずにマージする
2. リリースの Pull Request（`develop` → `main`）は止まる。マージ先の `main` が `branches.production` に設定され、`release.deliveries` に
   `channel: production` の自動反映の行があるためである。マージのステップ（`ndf ci merge`）は承認の証跡を見つけられずに承認待ち（終了コード 10）で止まり、承認資料を書く
3. 利用者が承認したら、返された経路（`--answer approved --by human`）で回答し、証跡を書いてからマージのステップを実行し直す

**設計 Pull Request のマージ先が自動反映の本番チャネルなら、そのマージは本番への反映も起動する。** 設計承認ゲートの承認資料に
「このマージで本番へ出る」ことを書き、1 回の承認（`AskUserQuestion` の `metadata.source` は `ndf-gate:1`）で両方を通す。承認を得たら conductor が
回答を記録し（`ndf answer --by human`。記録の前に証跡を書く）、工程の `design-merge` がその証跡でマージする。1 回のマージに 2 回の承認を求めない。

## 承認する場所とマージする主体

**本番チャネルへのマージを承認する場所と、マージする主体は、ブランチ戦略の設定（`.ndf/project.json` の `branch_strategy`）で決まる。**
`ndf release-steps present`・`answer` は決めた主体を結果の `outputs.merger` で返すので、会話のセッションは設定を自分で解釈して分けない。
表の上の行ほど優先する。

| 条件 | `outputs.merger` | 承認する場所 | マージする主体と、承認の後に会話のセッションがすること |
| --- | --- | --- | --- |
| `approval.via` が `review` | `review` | GitHub のレビューの承認 | 下の「レビューで承認する設定のマージ」。回答を `answer` で書かない |
| `merge.actor` が `human` | `human` | 承認資料を示した相手のマージ | 人。回答を `answer` で書かない |
| `release.cd` があり、PR を CD の workflow が扱う。`release.cd.merge_on` が `approval_comment` | `workflow` | 会話の回答を `answer` で書く | 承認の記録のコメントで workflow がマージする。何も打たない |
| 同上で、`merge_on` が `dispatch` か、書かれていない | `workflow_dispatch` | 同上 | workflow がマージする。起動は会話のセッションが行う（下の手順 3） |
| 上のどれにも当たらない（`release.cd` が `null`、または workflow が扱わない PR） | `ndf_ci_merge` | 同上 | 会話のセッションが、結果の `next` の `ndf ci merge` を打つ |

**レビューで承認する設定のマージ**は `ndf release-steps merge` が行う。write 以上の権限を持つ人の承認のレビューが
今の HEAD を指すときだけマージする。会話のセッションは利用者にレビューの承認を求め、承認を得た後に次のように進める。
`merge.actor` が `human` なら、どちらも打たずに人のマージを待つ。マージの後は「[ベースブランチへ戻す](#ベースブランチへ戻す)」へ進む。

| 設定 | マージする主体 | 会話のセッションがすること |
| --- | --- | --- |
| `release.cd` があり、PR を workflow が扱う | workflow の `merge` | `gh workflow run <release.cd.workflow> --repo <outputs.repo> -f step=merge -f pr=<番号>` で起動し、結果を読む。止まったら理由を利用者に伝える |
| `release.cd` が `null`、または workflow が扱わない PR | 会話のセッション | `ndf release-steps merge --root . --pr <番号> --budget 3600` を背景で打つ |

workflow が扱う PR は、マージ先が本番ブランチで、`release_strategy` が `trunk` ならリリースブランチの書式の head の PR である。
バージョンを上げない本番宛ての PR は workflow が扱わないので `ndf_ci_merge` になる。

**マージの後に作るものは、`release.tag`・`release.github_release` が決める。** `tag` に書式があればタグを、`github_release` が真なら
GitHub Release を作る（CD のある場合は workflow が作り、会話の中でタグを打たない）。`tag` が `null` で `github_release` が偽なら
どちらも作らず、マージで本番へ届く先は `release.deliveries` の行である。承認の質問の文もこの設定から組まれる。
マージの前のテストは CI の必須チェックが受け持ち、リリースの手順は全体テストを流し直さない。

## 承認からマージまでの手順

会話のセッションがリリース承認を取ってマージまで進めるときは、次の順に打つ。**単発のプランを手で組まない。**
マージのコマンドは `present`・`answer` が結果の `next` に組んで返すので、**`next` をそのまま打ち、引数を足したり削ったりしない。**

1. **提示する。** `ndf document-rebuild gate --gate release --pr <番号> --material <承認資料> --state-dir <保存先> --out <結果>` で質問を組み、
   `ndf release-steps present --repo <ベースリポジトリ> --pr <番号> --material <outputs.material.path>` を打つ。
   `outputs.writer` が `answer` でなければ（上の表の `review`・`human`）、その経路で進め、以下を打たない
   （人のマージの後の「[ベースブランチへ戻す](#ベースブランチへ戻す)」は除く）

   | `present` の結果 | 進む先 |
   | --- | --- |
   | `gate`（新しく提示した） | 利用者に質問し、手順 2 |
   | `ok`・`outputs.state` が `approved`・`next` が写しを補うコマンド（`answer --resume`） | 利用者に質問せず、`next` に `--by user` を足して打つ。その結果で手順 3 |
   | `ok`・`outputs.state` が `approved`・ほかの `next` か `next` 無し | 利用者に質問せず、手順 3 |
   | `ok`・`outputs.state` が `rejected` | `next`（却下への `answer --resume`）があれば `--by user` を足して打つ。マージへは進まない |
   | `stopped` | 手順 4 |

   セッションを入れ替えた後や、回答を記録した直後に止まった後も、同じ資料でこの手順から打てば続く
2. **回答を記録する。** 利用者が会話で回答したら、`present` の `routes` から回答に当たるコマンド（`approved` か `rejected`）を選び、
   `--by user` を足して打つ。`routes` を使わずに `answer` の引数を組み立てない。**利用者の回答が無いまま打たない**
   - `outputs.merge_approval` が `failed` で `next` があれば、利用者に質問せずに `next` に `--by user` を足して打ち、写しだけを補う。
     `next` が無ければ実行し直さず、理由を利用者に伝える
3. **`answer` か `present` が `ok` で `outputs.state` が `approved` のときだけ、`outputs.merger` で分けて進める。**
   却下のときと、止まったときは、マージのコマンドを打たない

   | `outputs.merger` | 打つもの |
   | --- | --- |
   | `ndf_ci_merge` | 結果の `next`（`ndf ci merge …`）を、引数を足さず削らずに打つ。承認した HEAD とマージ先を固定し、提示への利用者の回答なら設定のバージョン・提示・回答に結び付ける。方式はマージ先の設定の `merge.commit`、待つチェックは `ci.required_checks`。CI とマージキューを長く待つので、背景（`run_in_background: true`。時間の上限は指定できる最大）で 1 回起動し、終わりの通知で結果を読む。結果は `merge.method` に合わせて扱う。`direct` と `strict` は [release-workflow.md の「`direct` と `strict` の承認の後のマージ」](../../release/references/release-workflow.md#direct-と-strict-の承認の後のマージ)に従う。`merge-queue` は「[merge queue の検査を置く](../../release/references/release-workflow.md#merge-queue-の検査を置く)」に従い、`ci_pending` は、キューへ入れる前の待ちか入れた後の期限切れかを区別して「[NDF だけで照らす経路の結果](../../release/references/release-workflow.md#ndf-だけで照らす経路の結果)」の表で扱う。`ok` で終わっても、`outputs` に載った監査の値（承認の取り消し・マージ先や設定の違い・`pending` など）を確かめ、利用者に知らせてから、マージの完了を報告する |
   | `workflow` | 何も打たない |
   | `workflow_dispatch` で `next` がある | `next`（`ndf release-steps dispatch-merge …`）を打つ。待ちは下の表 |
   | `workflow_dispatch` で `next` が無い（`merge_on` を書かない設定） | `gh workflow run <release.cd.workflow> --repo <outputs.repo> -f step=merge -f pr=<番号>` |

   | `dispatch-merge` の `outputs.dispatch` | すること |
   | --- | --- |
   | `dispatched`・`running`・`queued` | 結果の `next`（`--wait-run`・`--wait-listed`・`--wait-queue`）を背景で打つ。待ちの結果も同じ表で読む |
   | `done` | 終わる |

4. **止まったら、次の表で再開する。** 表に無い止まり方は、結果の理由を利用者に伝える

   | 止まった結果 | 再開の手順 |
   | --- | --- |
   | `ndf ci merge` が承認待ち（終了コード 10） | 同じ資料で手順 1 の `present` を実行し直し、手順 1 の表で分ける |
   | `approval_stale`（`ndf ci merge`・`dispatch-merge`）、`answer`・`present` が HEAD・マージ先・設定のバージョンの違いで止まった、CD の判定が承認待ち | 前のコマンドの引数を引き継がず、`ndf release-steps materials` で資料を作り直し（版上げの PR は [release-steps.md の「承認資料の対象のコミットを合わせる」](../../release/references/release-steps.md#承認資料の対象のコミットを合わせる)）、手順 1 から回答を取り直す |
   | `answer` が提示の書き手の違いで止まった | マージを打つ token と同じ GitHub アカウントで、同じ資料の `present` を実行し直し、手順 2 |
   | `answer` が「問うた後に別の回答が記録された」で止まった | 同じ資料で `present` を実行し直し、記録済みの回答を利用者に伝える。利用者が回答を改めるときは `present --reask` の `routes` で手順 2 |
   | `answer`（却下）・`answer --resume` が PR をマージキューから外せない | `next` があれば `--by user` を足して打つ。無ければ、PR がキューに残っていること（本番へマージされうる）と理由の文を利用者にそのまま伝え、下の `outputs.dequeue_cause` の表で分ける |
   | `ndf ci merge` が `ci_pending` | キューへ入れる前の待ちか、入れた後の期限切れかを区別し、release-workflow.md の「[NDF だけで照らす経路の結果](../../release/references/release-workflow.md#ndf-だけで照らす経路の結果)」の表に従う。入れる前の待ちでは、先に並ぶ PR がキューを出てから、`--requeue` の付かない `next` も背景で打つ |
   | `ndf ci merge` が `refused` | 理由に書かれた直し方（`merge.method` と GitHub の規則の食い違いなど）を利用者に伝える |
   | `dispatch-merge` が `stopped`（`approval_stale` 以外）で `next` がある | `next` を問わずに打つ |
   | `dispatch-merge` が `ci_pending` で `next` が無い | 自動では実行し直さず、理由の URL を利用者に伝える。後で確かめるときは、同じ `--approval` で `--recheck` を 1 回打つ |
   | `dispatch-merge` が `outputs.dispatch: cancelled` で `next` が無い | 実行の URL を利用者に伝え、起動し直さない。利用者が続けるよう指示したときだけ `--after-cancel <実行の ID>` を 1 回打つ |
   | `dispatch-merge` が起動し直しの上限で `next` が無い | 実行の URL を利用者に伝える。原因を直した後に、同じ `--approval` で `--reopen` を 1 回打つ |
   | 工程の外で起動した CD が `outputs.stale: mvv` で承認待ち | 資料を作り直して `present` から利用者の回答（`--by user`）を取る |

   却下でキューから外せず `next` が無いときは、`outputs.dequeue_cause`（失敗の種類）で分ける。理由の文の
   `answer --resume` に `--by user` を足して打つのは、次の 1 回だけである。結果に `cause.retry_after`（秒）があれば、失敗は
   GitHub の上限である。上限は稼働状況に現れないので、稼働状況は読まず、その秒が過ぎてから 1 回打つ。

   | `outputs.dequeue_cause` | すること |
   | --- | --- |
   | `transient` で `cause.retry_after` がある（上限） | 背景でその秒を待ってから 1 回打つ。その 1 回でも外せなければ、打たずに理由を利用者に伝えて終える |
   | `transient` で `cause.retry_after` が無い（通信の失敗・GitHub の 5xx・一時的な GraphQL のエラー） | `GET https://www.githubstatus.com/api/v2/components.json` の `API Requests` を読み、`operational` に戻ったと確かめてから、利用者の連絡を待たずに 1 回打つ。障害の最中なら間を空けて（`test-triage.check-wait` の間隔）読み直す。その 1 回でも外せなければ、打たずに理由を利用者に伝えて終える |
   | `permission`（401・403・権限の不足）・`other` | 打たない。token の権限など人が直す点を理由の文に添えて利用者に戻す。利用者が直したと伝えたら 1 回打つ |

### ベースブランチへ戻す

**`release_strategy` が `merge_base_branch` か `release_branch` の設定（`approval.target` が `production_pr` の設定を除く）では、
版上げをベースブランチへ戻すまでがリリースである。** `ndf ci merge` と人のマージは、戻す PR を作らない。
次の表の場合は、会話のセッションが `ndf release-steps merge --root . --pr <番号> --budget 3600` を背景で打つ。

| 場合 | 打つ時点 |
| --- | --- |
| 人がマージする（`merge.actor: human`）。`release.cd` の有無と `approval.via` を問わない | 人がマージした後。手順 1 と「レビューで承認する設定のマージ」で打たないとした場合も、このコマンドは打つ |
| `release.cd` が `null` で、`outputs.merger` が `ndf_ci_merge` | `ndf ci merge` が `ok` で終わった後 |

マージ済みの PR を渡すと、このコマンドは本番ブランチからベースブランチへ戻す PR を作ってマージする。止まったら理由を直して
同じコマンドを実行し直す。表に無い場合は打ち足さない。workflow の `merge` か、「レビューで承認する設定のマージ」で打つ
`ndf release-steps merge` が、戻すところまで行う。

GitHub の規則が無い `merge.method: strict` で `merge.commit: squash` の設定では、`ndf ci merge` は PR をマージ済みにせず閉じる。
この閉じた PR も、同じコマンドに渡す。コマンドは PR の内容が本番ブランチに入っていることを確かめ、マージ済みの PR と同じに扱う。

## マージ先ごとの判定

| マージ先 | 判定 | NDF が行うマージ |
| --- | --- | --- |
| 本番チャネルでない | 当たらない | そのまま進む |
| 本番チャネルで、`release.deliveries` に本番に適用される自動反映の行がある（`kind` が `manual` でなく、`channel` が `production`・省略・`null`） | 当たる | 承認を得るまで進めない |
| 本番チャネルで、`release.deliveries` が無く、`release.cd` がオブジェクト（自動で反映する）か `null`（未設定） | 当たる | 承認を得るまで進めない。`release.deliveries` を設定すれば次から判定できる |
| 設定を読めない・形が違うなど、判定できない（設定のファイルが無い・JSON として読めない・`branches.production` が無い・`release.deliveries` があるが配列でない・`release.deliveries` が無く `release.cd` も無いか、オブジェクトでも `null` でもない） | 当たらない。承認の要否を判定できないので、NDF が無いときと同じに扱う | 承認を求めずに進む（下の「判定できないとき」） |
| 本番チャネルで、`release.deliveries` が配列で、本番に適用される自動反映の行が無い（手で反映・リリースしない。本番以外のチャネルの行だけの場合も含む） | 当たらない | そのまま進む。本番への反映は `release` の工程で承認を取る |

表の「当たる」は、工程の PR のときである。`ndf ci merge` が工程の PR に当たらないと判定した PR は、「当たる」行でも承認を求めない（下の「工程の外の PR と、判定できないとき」）。

**`ndf ci merge` の判定は、PR のベースリポジトリのマージ先のブランチにある `branch_strategy` とマージ先で決める。** 判定の規則は
`ndf.core.production_merge` の 1 か所にあり、プランのマージのステップが打つ `ndf ci merge` と、エージェントが直接打つ
`gh pr merge` を止める hook の guard `merge-production`（`contracts/hooks/guards.json`）が同じ規則を使う。
`ndf ci merge` は GitHub から今の設定を読む（マージする PR 自身が設定を書き換えても判定を外せない）。
hook は通信しないので、worktree の設定だけを読む。人の手によるマージ（端末・GitHub の画面）は止めない。

**当たるマージは、PR に残ったマージの承認の証跡（マーカー `ndf:merge-approval`）があるときだけ `ndf ci merge` がマージする。**
証跡は承認した PR・HEAD・マージ先に結び付き、承認の後に HEAD かマージ先が変われば使わない。本番へ反映されないマージの承認は証跡を書かない（却下は書き、同じ対象への先の承認を取り消す）。
証跡を書くのは次の 3 つの経路だけで、エージェントが `gh pr comment`・`gh api` で書く操作は hook が止める。

| 回答の取り方 | 証跡を書く側 | 担い手 |
| --- | --- | --- |
| 工程の承認ゲート（設計承認ゲート・リリース承認ゲート）への `ndf answer --by human`（オーガナイザーが利用者の回答を中継したときを含む） | 回答を記録する前の `ndf answer` | `user` |
| `pace: fast` / `auto` の MVV 判定が承認ゲートを通した | MVV 判定の承認を確定する前の、工程を進める操作（判定の記録へのリンクを添える） | `mvv` |
| 単発のプランの承認待ちへの `ndf plan next <プラン> --answer <回答> --by human` | ステップ `approve-*`・`reject-*` の `ndf ci answer` | `user` |

**証跡が無いときの終え方は、プランを組んだ所で決まる**（`ndf ci merge --production-gate`）。

| プラン | 終え方 | 承認を取る所 |
| --- | --- | --- |
| 工程の Pull Request（`pr-merge`）・ドキュメントレビュー（`docs-merge`）・確定仕様化・承認ゲートの無い設計（light） | `defer`: マージせずに `ok`（`metrics.merge: deferred`）で工程を先へ進める。PR は開いたまま | デプロイのリリース承認ゲート。承認の後、テンプレート `release` の最初のステップ `release-merge` が、承認した HEAD の必須のチェック（`ci.required_checks`。無ければ待たない）を確かめて同じ PR をマージする |
| 工程の設計 PR のマージ（`design-merge`）・デプロイの `release-merge` | `stale`: 承認の後に対象が変わった・証跡が無いときは `approval_stale` で止まる | 工程の結果の `routes.retry`（工程を最初から流し直す記録）と `next`（工程を流す）のコマンドを順に打ち、同じ工程の承認ゲートが今の対象で質問し直す。設計 PR の回答を会話で受けるときは、打つ前に下の「設計 PR の回答を会話で受けたとき」に従う |
| 単発のプラン（`ndf route run` の `fix`・`close`・`merge`） | `stop`: 承認待ち（終了コード 10、`metrics.gate: production-merge`）で止まる | 結果の `routes` の `ndf plan next ... --answer approved --by human` を打つと、`approve-merge` が証跡を書いて `merge` を実行し直す |

承認ゲートを既に持つ単発のプラン（`check`・`design-merge`）は、`merge-gate`（`ndf ci ask`）への回答の後に `approve-gate` が証跡を書くので、
`merge` でもう一度止まらない。どの承認資料も、承認でマージが本番へ反映され得るときは「この承認で PR がマージされ、本番へ反映され得る」と書く。

**ベースブランチと本番チャネルが同じリポジトリでは、リリース承認ゲートはスプリントで 1 回になる。** スプリントの PR は工程の中では
マージされず、デプロイのリリース承認ゲートの承認の後にデプロイの工程がマージする。工程の順はデプロイ → クリーンアップで、
クリーンアップの時点で PR はマージ済みである。スプリントを通さない `fix`・`close` は Pull Request ごとに止まる
（1 本のマージが 1 回の本番への反映である）。

## 工程の外の PR と、判定できないとき

**承認の証跡を求めるのは、工程が扱う PR だけである。** 工程の外で人や AI が自由に作った PR は、本番へ自動で届くリポジトリでも、
`ndf ci merge` が承認を求めずにマージへ進む。承認を求めるかは、`ndf ci merge` が GitHub から読んだ値だけで決める。
手元のステートマシンの記録や PR の本文は使わない（別の端末で作った工程の PR も同じ結果にするため）。

`ndf ci merge` は、PR の head のブランチ名を、PR を開いてからマージ先が持った設定のどれかで、工程の付ける名前の決まりに照らす。
決まり（`sprint/`・`design/` の接頭辞、リリースブランチの書式、本番と別のベースブランチの名前）と履歴の読み方は、
NDF の確定仕様「自動反映の本番チャネルへのマージ」の見出し「[工程の外の PR と判定できないとき](https://github.com/devbasex/ai-plugins/blob/main/docs/specifications/ndf-production-merge-approval.md#工程の外の-pr-と判定できないとき)」の表だけに書く。
ここには写さず、見分けた結果ごとの承認の扱いだけを示す。

| `ndf ci merge` の見分け | 承認 |
| --- | --- |
| 工程の PR（どれかのバージョンの設定で決まりに合う） | 求める。証跡が無ければ、これまでどおり `--production-gate` で終える |
| 工程の外（どのバージョンの設定でも決まりに合わない） | 求めない |
| 決められない（今の設定で合わず、履歴を読めない） | 求めない |

- **省かない例外:** 工程の外で作った PR でも、head が決まりに合えば、工程の PR として承認を求める。承認を得て `ndf ci merge` でマージするか、
  ブランチ名を付け直した PR を作る。逆に、工程の PR を決まりに合わないブランチで作り直すと、工程の外として承認なしでマージへ進む。
  head の名前のほかに、工程が作った PR だと確かに見分ける値が無いためで、この迂回は防げない
- 今の設定だけで head が合えば履歴は読まない。履歴は、今の設定では合わないときだけ読む。送信の直前にも、承認を省いた PR は同じ見分けをやり直す。
  やり直しで工程の PR と分かれば、送らずに判定からやり直すよう止める（`TARGET_MOVED`）。マージキューへ足した後は見分け直さない
- `ndf ci merge` が承認を求める条件は、CI の承認の検査（`release-cd.yml` の approval-check）とは別である。ブランチ戦略が `trunk` 以外で、
  この検査を GitHub の必須チェックにしたリポジトリは、工程の外の PR にも承認の証跡を求める。このリポジトリの `trunk` は版上げの PR だけを扱う。
  必須チェックを通すには、これまでどおり承認を得て証跡を用意する。通った後は GitHub の画面からもマージできる

### 判定できないとき

**NDF が承認の要否を判定できないときは、NDF が無いときと同じに、止めず承認も求めない。** hook と `ndf ci merge` は読む値も条件も違うので、分けて読む。

| 場所 | 判定できない場合 | 扱い |
| --- | --- | --- |
| hook | worktree の設定で判定の値が `unknown`（届け先を読めない・形が違う）。設定の履歴は読まない | 止めずに元の `gh pr merge` を通す |
| hook | マージ先を明示せず、cd の先を決められない・作業ディレクトリがリポジトリでない | 止めずに通す |
| hook（例外） | マージ先（PR の URL・`-R`・`--repo`・`GH_REPO`）を明示し、作業中のリポジトリと同じだと確かめられない。別のリポジトリ・リポジトリの外から打った・ホストを決められない場合を含む | 止める。案内はマージ先のホストで分かれ、実行し直し方は下の「[hook に止められたときの実行し直し](#hook-に止められたときの実行し直し)」にある。ホストを確かめないまま `ndf ci merge --repo` で打たない。この停止は、利用者が設計承認ゲートで決めるまでの扱い |
| `ndf ci merge`（初めの判定） | 今の設定を読めない・形が違う（`unknown`） | 見分けも証跡の探索もせず、承認を求めない |
| `ndf ci merge`（初めの判定） | 読めた設定のどれにも head が合わず、履歴に読めないバージョンがあって決められない | 承認を求めない。読めたバージョンのどれかで合えば、工程の PR として承認を求める |
| `ndf ci merge`（送信の直前の判定し直し） | 設定か履歴を読めない | 読めるときと同じ順で判定し直す。送るか止まるかは、確定仕様の判定し直しの表（下の段落のリンク）だけで決める。止まったときは、下の「hook に止められたときの実行し直し」の後の、`refused` を理由で分ける箇条に従う |

送信の直前に判定し直す順と、マージを続ける条件・止める条件は、NDF の確定仕様「自動反映の本番チャネルへのマージ」の、[送信の直前の判定し直しの見出し](https://github.com/devbasex/ai-plugins/blob/main/docs/specifications/ndf-production-merge-approval.md#%E7%9B%B4%E5%89%8D%E3%81%AE%E7%85%A7%E5%90%88)にある表だけに書く。ここには写さない。

`ndf ci merge` は、今の設定を読めれば、`sprint/` などの工程の名前に合う head の PR に、履歴を読めなくても承認を求める。
初めの判定で承認なしに進むのは、今の設定を読めない PR と、読めた設定のどれにも head が合わず、読めない履歴のために工程の PR か決められない PR である。

**承認済みの対象との突き合わせに失敗した場合は、判定できない場合に当たらない。** `--approved-config` などで承認した後に設定や PR が変わり、
`approval_stale` で止まったときは、上の「判定できないとき」の扱いで承認なしに進めない。従来の停止の手順（上の「承認からマージまでの手順」の手順 4 の表）に従い、
資料を作り直して利用者に承認し直してもらう。判定できないときの扱いが変えるのは承認を求めるかだけで、承認した内容と今の PR の突き合わせは変えない
（NDF の確定仕様「自動反映の本番チャネルへのマージ」の見出し「[工程の外の PR と判定できないとき](https://github.com/devbasex/ai-plugins/blob/main/docs/specifications/ndf-production-merge-approval.md#工程の外の-pr-と判定できないとき)」）。

### hook に止められたときの実行し直し

hook が直の `gh pr merge` を止めたときは、理由の案内に従う。案内は、元の呼び出しと同じ PR を同じ条件でマージできると確かめられたときだけコマンドを示す。
工程の外の PR は、案内どおりに打てば承認を求められずにマージへ進み、工程の PR は承認の証跡を求められる。

| 元の `gh pr merge` | 案内 |
| --- | --- |
| マージ先（PR の URL・`-R`・`--repo`・`GH_REPO`）と、番号か URL の対象を書いた | `ndf ci merge --repo <所有者>/<リポジトリ> --pr <番号>` |
| マージ先を書き、対象にブランチ名を書いた | `ndf ci merge --repo <所有者>/<リポジトリ> --pr-head <ブランチ名>`。開いた PR が 1 件に決まらない・フォークの PR のときは止まるので、`--pr <番号>` で実行し直す |
| `--match-head-commit` に 40 桁の SHA を書いた | 同じ値の `--match-head-commit <SHA>` を付ける |
| マージの方式（`-m`・`-s`・`-r`）を書いた | 同じ方式の `--method <merge|squash|rebase>` を付ける |
| 方式を書いていない | `--method` で終えた書式を示す。選んだ方式を末尾に足して打つ（足さないと、`ndf ci merge` は引数の誤りで終わりマージしない） |

次の場合は、コマンドを示さず、直す箇所を案内する。案内どおりに指定し直して `gh pr merge` を実行し直すと、hook が止めて改めてコマンドを案内する。

- マージ先を書いていない（`gh pr merge 5085` など）: PR の URL か `-R <ホスト>/<所有者>/<リポジトリ>` と番号を付けて実行し直す
- マージ先を書いたが、ホストを決められない（`-R`・`GH_REPO` にホストが無く、`GH_HOST` も無い）: ホストを含む PR の URL を書くか、`-R <ホスト>/<所有者>/<リポジトリ>` にして元の対象のまま実行し直す。ホストを確かめないまま `ndf ci merge --repo` で打たない（`github.com` の同じ名前の別のリポジトリをマージし得る）
- 対象を省いた（作業中のブランチの PR）: PR の番号か URL を付けて実行し直す
- 対象かマージ先がシェルの変数・ブレース・ワイルドカードで決まる: 展開せずに書く
- `--match-head-commit` が 40 桁の SHA でない: 完全な SHA を書いて実行し直す
- 元の呼び出しが引数の誤りで何もしない（`gh pr merge` に無い指定・値の無い指定・方式や操作の指定の重複など）: ほかの項目より先に、hook が示した引数の直し方に従う
- マージに `ndf ci merge` で表せない指定（`--auto`・`--admin`・`-d`・`-t`・`-b`・`-F`・`-A` など）がある: マージするなら、その指定を外して実行し直す
- 元の呼び出しが自動マージの解除（`--disable-auto`）: マージではなく、`ndf ci merge` では解除できない。hook が案内した PR の画面で自動マージを解除する。
  `--disable-auto` を外してマージを実行し直さない。`-F`・`--body-file` を付けていたときは、hook の案内どおり、それを外して解除を実行し直す
- マージ先が `github.com` でない: `ndf ci merge` は `github.com` の PR だけを扱う。元の呼び出しに `--match-head-commit` が無ければ、
  そのホストの PR の画面で元の方式を選んでマージするか、承認を得た手順で同じ方式でマージする。その方式を選べなければ、ほかの方式ではマージしない。
  `--match-head-commit` があれば、画面のマージボタンは head を確かめないので使わない。SHA と方式を保ち、マージキューの規則に従う手順を hook の案内から選ぶ
  （merge queue が必須でないと確かめたときの REST API のマージ、必須ならキューへ入れる手順）
- PR は `github.com` にあるが、`GH_HOST` か作業ディレクトリのリモートが別のホストを指す: hook が示す引き継ぐ値（`--repo`・`--pr`・`--match-head-commit`・`--method`）で `ndf ci merge` を打つ

`--method` に `--require-method` を添えると、マージ先に規則の無い `strict` の早送りでは、その方式を設定の `merge.commit` と照らし、違えばマージせずに `refused` で止まる。
`ndf ci merge` が `refused` になったときは、理由で分ける。

- 方式の食い違いが理由: 設定の `merge.commit` を確かめ、その方式で実行し直す
- 送信の直前に判定が変わった（「送信の直前の判定で承認が要ると分かった」「マージ先が履歴を読んだ後に更新された」）か、PR の HEAD かマージ先が動いたことが理由:
  方式を変えて実行し直さない。PR と設定を読み直し、同じ `ndf ci merge` を実行し直して承認の要否からやり直す。承認が要れば承認待ち（終了コード 10）で止まるので、
  「承認からマージまでの手順」の手順 4 の表の最初の行で進める。HEAD が動いたときは、`--match-head-commit` の SHA を変える前に、足されたコミットを確かめる

## 設計 PR の回答を会話で受けたとき

工程の `design-merge` が `approval_stale` で止まった結果に `outputs.carry_path` があれば、会話で受けた回答を工程へ引き継げる。
引き継ぐと、流し直した承認ゲートは同じ質問を繰り返さない。
回答のファイルを書いた工程では、回答を使えなくなっても、MVV 判定で承認ゲートを省かずに質問する。`outputs.carry_path` が無い結果では、ファイルを書かずに `routes.retry` と `next` を打つ。
たとえば、残っている MVV 判定が今の HEAD やマージ先のものでないときは、この項目が無い。流し直しで判定を実行し直し、実行し直した判定で承認ゲートを省けなければ、承認ゲートが質問する。

次の 2 つの場合は、この引き継ぎを使わない。

- `approval_stale` で止まる前で、設計承認ゲートが回答を待っている: 利用者に示した結果の `routes` にある、回答に対応するコマンドを
  [approval-answer.md](approval-answer.md) のとおりに打つ
- 工程の外で作った設計 PR: 工程を流し直し、設計承認ゲートで回答する

引き継ぐ手順は次のとおりである。

1. 利用者へ `outputs.carry_question` の文と、`outputs.carry_material_path` の承認資料を見せる
2. 回答を受けたら、ほかの操作より先に、下の JSON を `outputs.carry_path` へ書く。親ディレクトリが無ければ作る。同じディレクトリの
   一時ファイルに書いてから名前を変え、書きかけのファイルを残さない
3. 結果の `routes.retry` をそのまま打つ（`--carry` を削らない）。続けて `next` を打つ

| キー | 値 |
| --- | --- |
| `repo`・`pr`・`base`・`head`・`question`・`material_sha256` | 結果の `metrics.carry` の同じキーの値を、そのまま写す（`pr` は整数） |
| `answer` | 利用者の回答。承認は `approved`、却下は `rejected` |
| `actor` | 回答した人の GitHub の login。token のアカウントから推定しない。分からなければ空の文字列にする（引き継がれず、承認ゲートが質問し直す） |
| `public_actor` | 環境変数 `NDF_PUBLIC_ACTOR` の値。無ければ空の文字列（PR の証跡には `非公開` と載る） |
| `route` | `human` |
| `text` | 利用者が書いた回答の原文 |
| `received_at` | 回答を受け取った時刻。ISO 8601 の日時（例: `2026-11-30T14:05:00+09:00`） |

`actor`・`public_actor`・`route`・`received_at` は改行を含めない。読み込めなかった理由は `retry` の結果の `warnings` に出る。

## 選んで集めるリリース方式のリリース

ブランチ戦略の設定の `release_strategy` が `release_branch` のスプリントは、ベースブランチを本番チャネルへ入れない。
スプリントの開始時に目録へ書いたスナップショットで、リリースのプランが次の順に組む。

1. 開発版のデプロイ（ベースブランチ）の後、承認資料の前にリリースのワークフロー（`ndf release-steps assemble`）がリリースブランチ `release/v<バージョン>` を
   `origin/<本番チャネル>` から切り、そのスプリントのブランチだけを `--no-ff` でマージして push する。衝突すれば止まり、承認資料を出さない
2. 承認資料（`ndf release-steps materials`）の範囲は前のリリースの起点（タグがあれば前の本番のタグ）からリリースブランチの先頭までで、承認したコミットはその先頭である。
   ベースブランチへ入れた検査の Pull Request は範囲に入らない
3. リリースのワークフローはリリースブランチから worktree を作り、バージョンを上げ、`release --release-strategy release_branch` が `release/v<バージョン>` → 本番チャネルの
   Pull Request を出す。CD の無い場合は、HEAD が承認したコミットに版上げのコミットだけを積んだものであるときだけマージし、承認の後に別のブランチを
   マージした HEAD は承認の外として承認ゲート（10）で止める。CD のある場合は版上げまで積んだ本番の PR の HEAD を承認に出し、HEAD と
   PR の上の承認（証跡かレビュー）が完全に一致するときだけマージする。承認の後のコミットの追加や組み直しで HEAD が動けば止まる。
   組み直すには承認資料を作り直して承認を取り直す
4. 本番チャネルへ入れ、`release.tag`・`release.github_release` が決めるタグと GitHub Release を作った後、`release/v<バージョン>-sync` に `origin/<ベースブランチ>` をマージ（版数の衝突は
   本番のバージョンを取る）、`release/v<バージョン>-sync` → ベースブランチの Pull Request で
   戻す。戻すマージで止まっても本番は出ており、結果は `stopped` で戻すマージの項目だけを失敗として出す。実行し直すと本番のマージと
   公開は済みとして飛ばし、戻すマージからやり直す

`pace: fast` はスプリントブランチを作らないため、このリリース方式と組めない（`new sprint` が計画を書かずに止まる）。まとめたリリースも
このリリース方式では組めない（`parallel.md` の「リリースの組み方」）。
