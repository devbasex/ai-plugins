# リリース承認ゲート: 設定が決めた操作だけを問い、承認を 1 回記録すればマージまで進める

リリース承認ゲート（本番へ届く操作の前に人の承認を求める点）の質問と承認資料を、リポジトリの設定が実際に行う操作から組むこと、会話のセッションが記録した承認で `ndf ci merge` か CD の workflow がマージまで進むことの、決定と理由・常に成り立つ条件・入出力の契約を残す（ https://github.com/devbasex/ai-plugins/issues/4795 、実装は https://github.com/devbasex/ai-plugins/pull/4848 ）。

**手順（どのコマンドをどの順に打つか）は Skill の記述を正とする。ここに書き写さない。**

| 何の正か | 置き場 |
| --- | --- |
| 承認からマージまでの手順と、止まったときの再開の表 | [`development-workflow` の references/production-merge.md](../../plugins/ndf/skills/development-workflow/references/production-merge.md) |
| 承認の質問と承認資料の出し方 | [`development-workflow` の references/approval-request.md](../../plugins/ndf/skills/development-workflow/references/approval-request.md) |
| `release-steps` のサブコマンドと CD の workflow の導入 | [`release` の references/release-steps.md](../../plugins/ndf/skills/release/references/release-steps.md)・[references/release-workflow.md](../../plugins/ndf/skills/release/references/release-workflow.md) |
| 引数の一覧 | `ndf release-steps <サブコマンド> --help`・`ndf ci merge --help` |

## 概要

承認の質問・選択肢の説明・承認資料の「届き方」の行は、設定 `branch_strategy.release` の `tag`・`github_release`・届け先（`deliveries`）と、PR の実際のマージ先から組む。利用者の回答は `ndf release-steps answer` が PR のコメントに 1 回記録し、その回答から、マージを担う側（`ndf ci merge` か CD の workflow）が数える証跡を作る。

例: `main` へのマージがそのまま本番へのデプロイになり、タグも GitHub Release も作らない利用先（`tag: null`・`github_release: false`・`cd: null`、`deliveries` に `main` への自動の行が 2 つ）。

| | 以前（NDF 11.0.52） | 今 |
| --- | --- | --- |
| 質問の文 | 「…を承認し、タグと GitHub Release を作って公開してよいですか」（設定によらない固定の文） | 「…を承認し、main へマージ（届く先: main ブランチ（install.sh が取得）・GitHub Pages のインストーラ）してよいですか」 |
| `release-steps answer --by user` の後 | `ndf ci merge` が承認の証跡を見つけられず、承認待ち（終了コード 10）で止まった。単発のプランを手で組んで回答を中継していた | `answer` が回答の正本から `ndf:merge-approval` の写しを作り、`next` に返す `ndf ci merge` を打てばマージまで進む |

ai-plugins 自身（`tag` の書式あり・`github_release: true`）の質問は、これまでどおり「タグと GitHub Release を作って公開」を含む。

| 構成要素（`plugins/ndf/`） | 責務 |
| --- | --- |
| `contracts/domains/release-forms.json` | リリースの形ごとの表。`service` の行だけが自動の反映の語（`approve`）を、`package-plugin` の行だけが利用者の取得経路（`pickup`）を持つ |
| `contracts/domains/release-forms-legacy.json` | NDF 11.0.52 までの資料の届き方の文と、その文が承認者へ示した操作の対応 |
| `src/ndf/domains/release/forms_decide.py` | 設定と PR のマージ先から、承認で起きる操作の文（`operation`）と資料の届き方の行（`reach_line`）を返す純粋な関数 |
| `src/ndf/domains/records/reading.py`・`domains/docrebuild/` | 質問と選択肢の説明を組む（`gate_questions`）。読み手役を起動する前に資料の行を照らす |
| `src/ndf/core/release_config.py` | マージ先と PR の HEAD の `.ndf/project.json` を 1 回の GraphQL で並べて読む（`read_pair`） |
| `src/ndf/domains/release/route_decide.py` | マージする主体を決める（`merger_of`） |
| `src/ndf/core/release_approval.py` | 提示・回答の正本・起動の記録の行の形と、有効な最新の回答を決める規則 |
| `src/ndf/core/merge_approval.py` | マージの承認の証跡（写しを含む）の書き込みと数え方、キューの結び付けと外す記録 |
| `src/ndf/domains/release/trail.py`・`approval_decide.py`・`cli.py` | `release-steps present`・`answer`・`approval-check`・`merge` |
| `src/ndf/ci_cli.py`・`ci_plan.py`・`ci_queue.py`・`core/merge_method.py` | `ndf ci merge` の照合・マージの送り方・キューの待ちと再投入、`ndf ci queue-check` |
| `src/ndf/domains/release/dispatch.py`・`dispatch_decide.py`・`done_read.py` | `release-steps dispatch-merge`（CD の workflow の起動と待ち）と後処理の完了の記録の読み取り |
| `src/ndf/domains/release/land.py` | CD の workflow の中の `release-steps merge` |
| `src/ndf/adapters/github_actions.py`・`github_queue.py`・`github_rules.py` | workflow の起動と実行の読み取り、キューへの追加と外す変更、規則の一覧の読み取り |
| `src/ndf/progress/carry.py`・`progress/gate/carrying.py` | 会話で受けた設計 PR の回答の控えと、流し直した承認ゲートでの引き継ぎ |
| `skills/release/assets/workflows/ndf-release.yml`・`ndf-release-queue-check.yml`、`.github/workflows/ndf-release-reusable.yml` | CD の workflow のテンプレート、merge queue の検査のテンプレート、共通の workflow |

```mermaid
graph TD
    S[マージ先と PR の HEAD の設定<br/>read_pair で 1 回に読む] --> F[承認で起きる操作<br/>forms_decide.operation]
    F --> Q[質問と選択肢の説明]
    F --> R[承認資料の届き方]
    P[release-steps present] -->|マージ先・本番へ反映されるか・<br/>設定のバージョン・マージする主体を固定| C[提示のコメント]
    A[release-steps answer --by user] --> T1[ndf:release-approval<br/>回答の正本]
    T1 -->|主体が ndf_ci_merge で<br/>本番へ反映されるときだけ| T2[ndf:merge-approval<br/>正本から作る写し]
    T2 --> M[ndf ci merge]
    T1 --> W[CD の workflow<br/>approval-check・release-steps merge]
    T1 -.->|写しの元の回答が有効かを照らす| M
```

## 用語

この文書だけで使う語は次のとおりである。プロジェクト全体の語は用語集 [docs/glossary.md](../glossary.md) の `ndf-release` にある。

| 語 | 意味 |
| --- | --- |
| 会話のセッション | 利用者と対話している Claude Code などのセッション。工程のプラン（`ndf plan`）を通さずに `ndf` のコマンドを打つ |
| 提示 | `release-steps present` が承認資料を PR のコメントに載せること。提示ごとの ID はそのコメントの ID |
| 回答の正本 | `release-steps answer` が書く `ndf:release-approval` のコメント。利用者の回答の記録はこれ 1 件だけである |
| 写し | 回答の正本から作る `ndf:merge-approval` のコメント。`ndf ci merge` が数える。元の回答のコメントの ID を「元の回答:」の行に持つ |
| マージする主体 | PR をマージする側。`review`・`human`・`workflow`・`workflow_dispatch`・`ndf_ci_merge` の 5 つの値で表す |
| 設定のバージョン | マージ先の `.ndf/project.json` の blob の oid。届け先やタグの設定が変わったことを見分ける |
| MVV 判定 | 承認ゲートの前に、AI が変更をプロジェクトの判断基準（MVV）に照らす処理。`pace: fast`・`auto` で承認を確定する |
| 工程の承認ゲート | 開発の工程（`ndf plan` が流すプラン）の中の承認の待ち。回答は `ndf plan next --answer <回答> --by human` で記録する |

## 背景

2026-11-28 に、NDF 11.0.52 を使う利用先（`main` へのマージがそのまま本番へのデプロイで、タグも GitHub Release も作らない）で、リリース承認ゲートの 2 か所が設定を読まずに ai-plugins の形（版を上げ、タグと GitHub Release を作る）を前提に動いた（ https://github.com/devbasex/ai-plugins/issues/4795 ）。

1. 質問を組む `gate_questions` は設定のリリースの形（`form`）だけを読み、形の表の固定の文を入れた。承認する人は、実際には起きないタグと GitHub Release の作成を承認する形になった
2. `release-steps answer` は `ndf:release-approval` の証跡だけを書き、`ndf ci merge` が読むのは `ndf:merge-approval` だけだった。2 つを分けたのは、CD の workflow が `ndf:merge-approval` をリリースの承認に数えないためである（[ndf-production-merge-approval.md](ndf-production-merge-approval.md)）。`cd: null` の利用先には workflow が無く、承認を記録してもマージが止まった

主な決定と理由（採らなかった案は理由だけを添える）:

- **質問・選択肢の説明・資料の届き方は、同じ関数が設定の値から決める。** 読み手役の AI に質問を直させる案は、質問を 1 字も変えずに受け渡す決まりに反する。組み合わせごとに表へ行を足す案は、届け先と本番のブランチ名が設定ごとに違う値なので行では持てない
- **利用者の回答の正本は `ndf:release-approval` の 1 件とし、`ndf ci merge` がマージするときだけ、`answer` が正本から `ndf:merge-approval` の写しを作る。** `ndf ci merge` が正本を直接数える案は、正本がマージ先と「本番へ反映されるか」を持たないため採らない。2 つを独立した正本として書く案は、片方だけ書けたときに 2 つの判定が分かれる。手順書だけで 1 つの手順にする案は、会話の承認をマージの側へ渡す口が無いため回避が残る
- **写しを書くかの規則（反映されない承認は書かず、却下は書く）は、`merge_approval.write_answer_row` の 1 か所に置き、`release-steps answer` と `ndf ci answer` が共有する。** PR の種類（設計 PR・リリースの PR）では分けない
- **写しには設定のバージョンとマージする主体を書かず、元の提示のコメントから読む。** `ndf ci merge` は同じコメントの一覧で提示を既に読んでおり、写しに重ねても同じ事実を 2 か所に持つだけになる
- **設計 PR のマージの承認（`ndf-gate:1`）は工程の承認ゲートの経路のまま扱い、`release-steps` を使わない。** 工程の承認資料は `present` が求める行を持たず、所有者だけが読める判定の記述を載せる経路があるので、資料の全文を PR に載せる `present` は使わない。会話だけで回答した場合は控えのファイルで工程へ引き継ぐ（「設計 PR の回答の控え」）
- **手順書の分岐は設定の値（`release.tag`・`release.github_release`）と `present` の `outputs.merger` で決め、リポジトリの名前では分けない。** ai-plugins の運用を利用先へ持ち込まないためである
- **範囲:** https://github.com/devbasex/ai-plugins/issues/4621 の 2 つ目の症状（版を上げない `main` 宛ての PR で `answer` の記録がマージに届かない）は同じ仕組みで直る。1 つ目の症状（その PR にタグと GitHub Release を問う）は、PR が版を上げるかで決まるので直さない。 https://github.com/devbasex/ai-plugins/issues/4472 （`ci.required_checks` が空だと `ndf ci watch` が止まる）も扱わない

## 対象範囲

- 質問・資料・提示・回答・マージの規則は、NDF を使うすべてのリポジトリで働く。リリース承認ゲートを持つモードに当たる
- 承認ゲートの数と置く場所（設計とリリースの 2 回）は変えない。承認の記録なしにマージする経路と `--admin` の迂回は足さない
- マージの後のデプロイの結果を読む処理（CD の結果・リリース記録）は変えない
- `release-steps publish` は変えない。`tag` が `null` なら `github_release` によらずタグも GitHub Release も作らない

## 仕様

### 集約と常に成り立つ条件

| 集約 | 持ち主 | 根 | 値オブジェクト |
| --- | --- | --- | --- |
| リリースの承認の証跡 | `domains/release/trail.py` | 提示のコメントと回答の正本（`ndf:release-approval`） | HEAD・資料の SHA-256・提示が固定したマージ先・本番へ反映されるか・設定のバージョン・マージする主体・回答した提示の ID・前の回答の ID |
| マージの承認の証跡 | `core/merge_approval.py` | 回答のコメント（`ndf:merge-approval`） | 承認の対象（リポジトリ・PR・マージ先・HEAD）・本番へ反映されるか・元の回答の ID（写しのときだけ） |

`release-steps answer` は 1 つの処理で 2 つの集約へ続けて書く。2 つ目は 1 つ目から作る写しなので、正本は 1 つのままである。写しが欠けても `ndf ci merge` は承認待ちで止まるだけで、誤って承認と数えない。

常に成り立つ条件:

| # | 条件 | 破れたときの扱い |
| --- | --- | --- |
| I1 | `ndf ci merge` は、承認の対象（PR・マージ先・HEAD）が今と違う承認を数えない。写しは、元の回答が「今の HEAD への最新の提示への有効な最新の回答」で、承認で、元の提示が固定した設定のバージョンとマージする主体がマージの時点と同じときだけ数える。却下は、写しと正本のどちらにあっても、同じ対象への、元の回答の投稿より前の承認を取り消す | 承認待ち（終了コード 10）か `approval_stale` で止まる |
| I2 | 回答が指した提示の 4 行（マージ先・本番へ反映されるか・設定のバージョン・マージする主体）が、回答の時点（`--resume` を含む）とマージの直前（`ndf ci merge`・CD の workflow）で 1 つでも違えば、承認として扱わない。資料のマージ先と設定のバージョンが提示の時点と違えば提示しない。MVV 判定の回答は提示を指さないので、正本自身の 3 行（マージ先・設定のバージョン・マージする主体）で照らす | 回答の時点は `TrailError` で止まり、資料の作り直しを求める。マージの直前は承認待ちで止まる |
| I3 | 利用者の回答の正本は 1 件で、写しの記録の識別子は `release-approval:<元の回答のコメントの ID>` である。写しの書き込みに失敗しても正本は消さない | `answer --resume` が写しだけを補う |
| I4 | 写しを書くのは、マージする主体が `ndf_ci_merge` で、マージが本番へ反映されるときだけである（却下は反映されるかによらず書く）。反映されるかは `production_merge.reaches_production` で、マージ先の設定と PR の HEAD の設定の両方で判定し、どちらかが反映されるとすれば反映されるとする。設定を読めない（`unknown`）・本番の設定が無い（`unset`）ときも反映されるとする | 写しを書かずに `not_required` を返す |
| I5 | CD の workflow は `ndf:merge-approval` をリリースの承認に数えず、`ndf ci merge` は `ndf:release-approval` を承認に数えない。`ndf ci merge` が正本を読むのは、写しを数えないと決めるためと、デプロイの工程で古い MVV 判定を見つけて止まるためだけである | 数えた側の検査が通らない |

### 質問の文・選択肢の説明・資料の届き方

文型は「リリースの Pull Request #{n}（{題}）を承認し、{操作}してよいですか」、選択肢「承認する」の説明は「リリースの Pull Request を承認し、{操作}します」である。{操作} は `forms_decide.operation` が次の表で決める。表の上の行ほど優先する。

| 条件 | {操作} |
| --- | --- |
| PR のマージ先が設定の本番のブランチと違う | 「{マージ先} へマージ」だけ。タグ・届け先・手動の届け先を付けない（そのマージでは起きないため） |
| 本番のブランチ宛て | 下の 3 つの部分を順に並べ、無い部分は飛ばす |

1. **マージと自動の反映**: 本番の自動の届け先が無ければ「{マージ先} へマージ」。あれば「{マージ先} へマージ（届く先: {自動の行の `target` を `・` で並べたもの}）」。`tag` が値を持ち、形の行が `approve` を持つ（`service`）ときだけ「{マージ先} へマージして{approve}（届く先: …）」とする
2. **タグの作成**: `tag` が値を持つときだけ。`github_release` が真なら「タグと GitHub Release を作成」、偽なら「タグを作成」。`package-plugin` では「タグと GitHub Release を作って公開」「タグを作って公開」
3. **手動の届け先**: 本番の手動の行（`kind: manual`）があるときだけ「マージの後に手動でリリース（届け先: {手動の行の `target` を `・` で並べたもの}）」

- つなぎ方は、1 の直後に「し、」、2 の直後に「、」を挟む（2 は後ろに 3 が続くとき「作成し」「公開し」で終える）。どの部分も後ろに「する」を付けられる語で終え、文型に入れても崩れないようにする
- 本番の自動の届け先は、`deliveries` があればその本番の自動の行である。`deliveries` が無く `cd` が値を持てば、`target` を「CD のワークフロー {`cd.workflow`} が反映する環境」とした 1 行とみなす。`production_merge.judge` がこの設定を `automatic` と判定するので、質問だけが届け先を無いと扱わないためである
- `tag` が `null` で `github_release` が真の設定は GitHub Release を問わない。`release-steps publish` がこの組み合わせで GitHub Release を作らないためである
- 手動の届け先の文は、形によらず設定の手動の行から組む。形の表の固定の文（ストアへの提出など）は使わない。手動の行が無い構成や提出先がストアでない構成で、予定していない提出を承認させないためである
- {マージ先} は PR の実際のマージ先（`base_ref`）で、設定の本番のブランチ名で置き換えない
- 形が設定に無い・表に無い・`release-steps` が扱わない形（`desktop` など）のときは、質問も資料も作らずに `FormMissing` で止まる

例:

| 設定 | {操作} |
| --- | --- |
| ai-plugins（`package-plugin`・タグあり・`github_release: true`・自動の行 1 つ） | main へマージ（届く先: ndf プラグイン（Claude Code・Codex））し、タグと GitHub Release を作って公開 |
| `service`・タグあり・`github_release: true`・自動と手動の行 | main へマージして環境へ反映（届く先: 本番環境）し、タグと GitHub Release を作成し、マージの後に手動でリリース（届け先: 社内ポータル） |
| `mobile`・`tag: null`・手動の行 `App Store` | main へマージし、マージの後に手動でリリース（届け先: App Store） |

資料の届き方の行は「- 届き方: {形の表示名}: {操作}。{pickup}」で、`pickup` を持たない形では「- 届き方: {形の表示名}: {操作}」で終える。

### 設定の取得元

資料・質問・提示・回答・マージの分岐は、どれも `release_config.read_pair` の 1 回の GraphQL で読んだ `.ndf/project.json` を使い、手元（メインディレクトリ・作業場所）の設定を読まない。マージ先の設定は `refs/heads/{マージ先}`、HEAD の設定は `{HEAD の SHA}:.ndf/project.json` で、同じ要求に並べて読む。

| 値 | 取得元 | 理由 |
| --- | --- | --- |
| マージを許す規則（ブランチ戦略・承認の方式・マージする主体・`merge.method`・`merge.commit`・必須のチェック） | マージ先の設定 | PR の変更で、自分のマージを許す規則を差し替えられないようにする |
| 本番へ反映されるか（承認が要るか・写しが要るか） | マージ先と PR の HEAD の両方。どちらかが真なら真 | PR が足す自動の届け先への反映にも承認を求める。論理和なので PR の変更で承認を要らなくできない |
| 資料と提示の「設定のバージョン:」 | マージ先の設定の blob の oid | 本文と同じ応答から取り、2 つの値が別の版を指さないようにする |
| マージ後に起きる操作（{操作}・届き方の行） | PR の HEAD の設定 | マージ後の公開と届け先の処理が使う設定と同じにする |

- 2 つのリリースの設定（`form`・`tag`・`github_release`・`deliveries`・`cd`）が違う PR では、資料に「- 配布の設定の変更: この PR はマージ後の操作を変える（変更前: …。変更後: …）」の行を足す。さらに PR の HEAD がマージ先の先端を含まなければ、資料を組まずに `TrailError` で止まる（マージした後の設定が決まらないため）。含むかは、GitHub にある HEAD では比較の API で、PR を作る前の手元のコミットでは `git merge-base --is-ancestor` で確かめる
- GitHub にまだ無いコミット（PR を作る前の `materials` と、push の前の `assemble` の版上げのコミット）は照会で読めない。この 2 つでは、手元で 1 度 SHA に固定したコミットの `.ndf/` を `git cat-file --batch` で読む。作業場所の未コミットの変更は使わない
- `materials --pr <番号>` は、その PR の今の HEAD とマージ先を `read_pair` で読み、変更一覧・含む PR・版数計画も照会で確かめた HEAD までを集計する。HEAD のコミットはリモートの `refs/pull/<番号>/head` から取得し、照会の SHA と違えば資料を作らずに止まる
- `assemble` は、集計範囲の終点を取り出した今回専用の一時の git worktree で版上げ PR を組み、打った作業場所のブランチもファイルも変えない。片付けは今回作ったものに限る（`worktree remove` でそのパスだけ外し、リリースブランチは読んだ値と比べて `update-ref -d` で消す。`worktree prune` は打たない）。版上げのコミットが `.ndf/` を変えたときは push の前にその設定を検査し、push と PR の作成の後に PR 本文の行を `read_pair` で読む。この読み取りが失敗したら PR 番号を返して止まり、再開は `materials --pr` で行う

### 承認資料の行と提示

承認資料（`materials_decide.render`）は、HEAD の行に並べて「マージ先:」と「設定のバージョン:」の行を書く（`release_approval.material_lines`）。値は資料と質問を組むときに読んだ `base_ref` とマージ先の oid である。

- `ndf document-rebuild gate --gate release` は、読み手役を起動する前に資料の HEAD・「マージ先:」・「設定のバージョン:」を、質問を組むために読んだ照会の応答と照らし、違えば読み手役を起動せずに `stopped` で止まる。設計ゲートの資料はこの行を持たないので照らさない
- `release-steps present` も同じ 2 行を提示の時点の値と照らし、違えば提示せずに `TrailError` で止まる。版上げ PR でも、`present` には `gate` が出した最終の資料（`outputs.material.path`）を `--material` で渡す。PR の本文を読ませると、利用者が読んだ資料と記録した SHA-256 が食い違う
- 工程の承認ゲートの資料（`- 見る head:` の行を持つ）は `present` が `TrailError` で拒む。設計 PR には `release-steps` の正本も写しも作られない

提示のコメントは、HEAD と資料の SHA-256 に加えて次の 4 行を持つ。

| 行 | 値 |
| --- | --- |
| マージ先: | PR の `base_ref` |
| 本番へ反映される: | I4 の判定（マージ先と HEAD の設定の論理和） |
| 設定のバージョン: | マージ先の設定の oid |
| マージする主体: | 「マージする主体」の表の値（`workflow`・`workflow_dispatch`・`ndf_ci_merge`） |

- `present` が提示を省くのは、最新の提示の HEAD・資料の SHA-256・4 行がどれも今と同じで、その提示への回答が既にあるときだけである。主体が `ndf_ci_merge` なら、提示と回答の両方を token と同じアカウントが書き（`same_writer`）、編集されていないことも条件に入る
- `present --reask` は、提示を省く条件を満たしていても、最新の提示への `GATE` を返す。利用者が会話で回答を改めたときに使う
- `present` は、`--repo` かメインディレクトリの設定のリモートから解決したベースリポジトリと PR 番号を固定し、返すすべてのコマンドに `--repo <ベースリポジトリ> --pr <番号>` を入れ、`outputs.repo` でも返す。`origin` がフォークの作業場所で、フォークの同じ番号の PR を指さないためである

### マージする主体

`route_decide.merger_of` が、マージ先の設定と PR から次の表で決める。表の上の行ほど優先する。

| 条件 | 値 | `present` の回答の経路 | 写し |
| --- | --- | --- | --- |
| `approval.via` が `review` | `review` | 返さない | 書かない |
| `merge.actor` が `human` | `human` | 返さない | 書かない |
| `release.cd` があり、PR を CD の workflow が扱う（`cd_handles`。`release-steps approval-check` と同じ規則） | `merge_on` が `approval_comment` なら `workflow`、ほかは `workflow_dispatch` | 返す | 書かない |
| 上のどれでもない（`release.cd` が `null`、または workflow が扱わない PR） | `ndf_ci_merge` | 返す | 本番へ反映されるときだけ書く（I4） |

`release.cd.merge_on` は CD の workflow の `release-steps merge` を起動するしかたで、既定を持たない。

| `merge_on` | 起動のしかた | 承認の後に会話のセッションが打つもの |
| --- | --- | --- |
| `approval_comment` | 承認の証跡のコメントで workflow が起動してマージする | 何も打たない |
| `dispatch` | 会話のセッションが承認の記録の後に workflow を起動する | `answer` の `next` の `ndf release-steps dispatch-merge` |
| 書かない | 従来のテンプレート。承認の後に `step=merge` を手で起動する | `next` は無い。`gh workflow run <cd.workflow> --repo <outputs.repo> -f step=merge -f pr=<番号>` を自分で打つ |

既定を置かないのは、コピー済みの workflow が `approval` の入力を宣言しているかを、NDF が宣言の外から知れないためである。宣言に無い入力を送ると GitHub は起動の要求を拒む。

### `release-steps answer`

`answer` は回答した者（`--by`）で最初に分かれる。

**MVV 判定（`--by mvv`）**: 提示を照らさず、写しも作らない（`outputs.merge_approval` はいつも `not_required`。マージの承認の証跡は MVV 判定の記録のコメントが書く）。判定が読んだ資料の HEAD・マージ先・設定のバージョンを `--presented`・`--judged-base`・`--judged-config` で受け、`read_pair` で読んだ今の値と照らす。1 つでも違えば正本を書かずに `JudgmentStale`（`approval_stale`）で止まり、工程の結果に `routes.retry` が返る。一致したときだけ、その 3 つとマージする主体を正本の 3 行に書く。回答の時点の値を書くと、判定していない届け先に判定が結び付くためである。

**利用者（`--by user`）**: 次の順に照らしてから書く。

1. `--presentation` の提示が今の HEAD への最新の提示で、HEAD と資料の SHA-256 が提示と同じ
2. 提示の 4 行が回答の時点で読み直した値と同じ（I2）
3. 主体が `ndf_ci_merge` なら、token の利用者のアカウント ID を読め、そのアカウントが提示を書いていて、提示が編集されていない。満たさなければ、どちらの証跡も投稿する前に `TrailError` で止まる

照らした後は、`--after`（回答を問うた時点の有効な最新の回答の ID か `none`。`present` の `routes` が入れる）で振る舞いを決める。

| 場合 | 正本 | 写し |
| --- | --- | --- |
| 新しい回答（有効な最新の回答が `--after` の回答と同じ） | 投稿し、投稿の後の読み直しで自分が有効な最新の回答かを確かめる | 主体が `ndf_ci_merge` で、自分が有効なら作る |
| 同じ回答の打ち直し（有効な最新の回答が `--after` を前の回答に持ち、同じ値・同じ書き手で編集されていない） | 投稿しない | 無ければ作る（`already` なら作らない） |
| それ以外（問うた後に別の回答が記録された） | 投稿しない。`TrailError` で止まり、`present` を打ち直すことを返す | 書かない |

**有効な最新の回答の規則**: GitHub のコメントの投稿には条件付きの書き込みが無いので、照合と投稿を一体にできない。そこで、投稿した後の記録から、どの回答が有効かを次の規則で決める。正本は「前の回答:」の行に受けた `--after` を持つ。規則は `release_approval` の 1 つの関数に置き、`answer`・`present`・`answer --resume`・`ndf ci merge`・CD の判定（`approval_decide.judge`）が同じ関数を使う。

1. 「前の回答:」が `none` の回答の集まりから始める
2. 集まりの中に子（その回答の ID を「前の回答:」に持つ回答）を持つものがあれば、最も早い子より後に投稿された集まりの回答を除く。利用者が読んで続けた後に届いた投稿で、その続きを切らないためである
3. 残った回答の値がすべて同じなら投稿の順で最も早いものを、承認と却下が混じれば最も早い却下を有効とする。誤ってマージする側へ倒さないためである
4. 有効とした回答を前の回答に持つ集まりへ進み、2 と 3 を繰り返す。進む先が無ければ、最後に有効とした回答が有効な最新の回答である
5. 有効とした回答以外は、どの判定でも承認にも却下にも数えない

「前の回答:」の行を持たない古い形の回答は、投稿の順で直前の回答を前の回答とみなす。

**写しだけを補う打ち直し（`answer --resume <元の回答の ID>`）**: 正本は投稿しない。元の回答が有効な最新の回答で、元の提示とともに token と同じアカウントが書き、提示の 4 行が今と同じときだけ写しを作る。写しの対象と本番へ反映されるかは、打ち直しの時点ではなく元の提示の値から取る。写しを補う自動の打ち直しは承認 1 件につき 1 回で、`--resume` は失敗しても `next` を返さない。

**却下とマージキュー**: 却下の記録だけでは、merge queue に入った PR は止まらない。却下の `answer` は、正本の投稿の後、写しの投稿より先に `hub.dequeue` で PR をキューから外す。2 つは互いの失敗で飛ばさない。

- キューにあるかは GraphQL の `isInMergeQueue` で決め、REST の PR の値（`Pull.from_rest` の `queued` は常に偽）は使わない。却下の投稿の前の照会の値も使わない。照会の後にキューへ追加された PR を見落とすためである
- `outputs.dequeue` は `removed`・`not_queued`・`failed`・`merged`・`superseded`・`entry_changed` のどれかである。判別できない応答は `failed` に倒す。`merged` なら、マージコミットを理由に書いて `TrailError` で止まる（戻せない）
- 外せなかったときは `outputs.dequeue_cause`（`transient`・`permission`・`other`）を返し、`next` に却下への `answer --resume` を返す。`--resume` は、却下が今も有効で、その後の承認（主体が workflow なら CD が数える正本も）が無いときだけ外し、後の承認があれば `superseded` で残す
- 外す側は、外す意図の記録（`ndf:merge-queue-dequeue`）を外す照会の前に、外した結果の記録（`ndf:merge-queue-dequeue-result`。実際に外れた項目の追加時刻を含む）を応答の後に書く。照会と外す変更の間にはほかの要求を挟まない。古いコマンドの後始末と `--resume` は、確かめた項目の追加時刻を `hub.dequeue` に渡し、項目が入れ替わっていれば外さずに `entry_changed` を返す
- 却下とキューへの追加が重なったときは、外す側（却下の投稿の後に読む）と追加する側（`ndf ci merge` が追加の後にコメントを読み直す）の両方が相手の状態を読み直す。どちらかの読み直しがキューの完了より先なら外れる

`answer` の結果:

| 場合 | 種別 | `outputs.merge_approval` | `next` |
| --- | --- | --- | --- |
| 承認を記録した | `OK`（`state: approved`） | `written`・`already`・`not_required` | 主体が `ndf_ci_merge` なら `ndf ci merge`、`workflow_dispatch` で `merge_on: dispatch` なら `dispatch-merge` |
| 却下を記録した | `OK`（`state: rejected`） | 同上 | 無し |
| 正本を書き、写しの投稿に失敗した | `stopped`（`TrailError`） | `failed` | 写しを補う `answer --resume` |
| 却下を書き、キューから外せなかった | `stopped`（`TrailError`） | 写しの結果 | 却下への `answer --resume`（`--resume` 自身の失敗では無し） |
| 正本を書く前に止まった | `stopped`（`TrailError`・`approval_stale`） | — | 無し |

`present` と `answer` が返す `ndf ci merge` は次の形で、会話のセッションは引数を組み立てない。`--method` はマージ先の設定の `merge.commit`（`--require-method` を添える）、`--required` は `ci.required_checks`（空なら `--required` も `--budget` も付けない）、`--budget` は `contracts/templates/params.json` の `ci_budget` の既定から組む。

```text
ndf ci merge --repo <R> --pr <N> --approved-head <提示した HEAD> --approved-base <提示したマージ先> \
  --approved-config <提示した設定のバージョン> --presentation <提示の ID> --approval <承認した正本の ID> \
  --method <merge.commit> --require-method [--required <名前> ... --budget <秒>]
```

### `ndf ci merge` の照合とマージの送り方

写し（「元の回答:」の行を持つ証跡）は I1 の条件で数える。元の回答の行を持たない証跡（工程の承認ゲート・MVV 判定・`ndf ci answer`）を承認に数える条件は変えず、却下による取り消しだけを当てる。前後は元の回答（正本）の投稿の順で比べる。写しは後から補えるので、写しの投稿の順で比べると、先にした却下が後の承認を取り消すためである。書き手は `same_writer`（アカウント ID の一致）で見て、権限の照会を増やさない。

提示に結び付いたマージ（`--approval` を持つ。`--approved-config` も必須）は、承認が要るかによらず、`_approved_by` の前に次を照らす（`ci_plan.bound_check`）。照合は初めの判定と、マージの直前の `_Rejudge`（コメントの一覧を毎回読み直す）の両方で行う。

| 照らすもの | 違えば |
| --- | --- |
| マージ先の設定の oid と `--approved-config` | `approval_stale`。承認が要らない判定に変わっていても止まる（届け先が自動から手動へ変わった後に、古いコマンドで通さないため） |
| `--approval` が `--presentation` への有効な最新の回答で承認か、`--presentation` が今の HEAD への最新の提示か | `approval_stale`（承認を却下へ変えた後に、別のセッションに残った古いコマンドで通さないため） |
| 今の設定と PR から決め直した主体が `ndf_ci_merge` か | `approval_stale` |

止まる前に PR がキューにあれば、外すかを決める。キューの項目が結び付いた承認（下の結び付けのコメントで決める）が今の有効な承認で、古いコマンドの `--approval` と別なら外さずに `outputs.dequeue: superseded` を返す。それ以外は外す。

本番のブランチ宛ての PR では、マージ先の設定の `merge.method` を GitHub の規則と照らし、マージの要求を送る前に送り方を決める（`ci_plan.method_check`。`land.py` と共有する）。規則の事実（キューの有無・キューのマージの方式・最新のマージの要否）は、規則の一覧（`GET /rules/branches/<本番>`）だけを読む `github_rules.method_facts_of` から得る。最新のマージの要否は、従来のブランチ保護の `requiresStrictStatusChecks`（`read_pair` の同じ GraphQL に載せる）と論理和で合成する。

| `merge.method` | 確かめ | 送り方 | `--approved-config` を受けたとき |
| --- | --- | --- | --- |
| `direct` | 本番のブランチに merge queue が無い | `--method` の方式でマージ | 送る直前に保護を確かめて送る（承認に結び付いた通常のマージ）。規則が最新化を求めれば `refused` |
| `strict`（規則がある） | 最新のマージが求められ、head が本番の HEAD を含む（比較の GET 1 回） | `--method` の方式でマージ | 送る直前に保護と本番の先頭を確かめて送る（承認に結び付いた通常のマージ） |
| `strict`（規則が無い） | head が本番の HEAD を含む | 早送り（`merge_method.fast_forward`。提示が固定した本番のブランチを、照合した HEAD から進んでいないときだけ動かす） | 同じ |
| `merge-queue` | merge queue があり、キューの方式が `merge.commit` と同じ | REST のマージを送らず、キューへの追加（`enqueuePullRequest`）だけを送る（`github_queue.enqueue_only`） | 下の「照らせる構成」ならキューの検査でも照らし、でなければ NDF だけで照らす経路で入れる（[ndf-ci-merge-queue-self-check.md](ndf-ci-merge-queue-self-check.md)） |

**承認に結び付いた通常のマージ**（`--presentation`・`--approval`・`--approved-config` がそろった `direct` と規則のある `strict`）の、送る前に確かめる条件、事前に防げない変更、マージの後に `outputs` で返す差分（`base_drift`・`config_drift`・`approval_revoked`・`stale_base`）と判定できない項目、PR の記録と再実行、利用先の workflow の実行の増分は、[ndf-release-approval-plain-merge.md](ndf-release-approval-plain-merge.md) が正である（ https://github.com/devbasex/ai-plugins/issues/4990 ）。**防げるのは送る直前の照会までで、その後の変更は防げない。** `--approved-config` だけの呼び出しは、この 2 つでは `refused` になる。

`--approved-config` を受けた `merge-queue` のマージは、キューへ追加した後も終わらず、PR がキューを出るまで待って照らし続ける（`ci_queue.merge_bound`・`await_queue`）。

- 待つ間は方針 `test-triage.check-wait` の間隔で、マージ先の oid と PR の `merged`・`isInMergeQueue`・`mergeQueueEntry { enqueuedAt }` を 1 回の GraphQL で読む。oid が変われば `approval_stale` で止まり、外す条件に当たれば外す
- 待つ上限は `ci_budget`（`--budget` を渡したらその値）で、キューへ追加した時刻から数える。打ち直しても延びない。期限に当たったら、このコマンドが結び付けた項目だけを外し、`stopped`（`ci_pending`）で終える。外せて再投入の枠が残っていれば、`next` に `--requeue` を足した `ndf ci merge` を返す
- 再投入（`--requeue` の有無によらない）は、同じ照合が通り、GitHub の稼働状況の `Actions` が `operational` で（github.com のときだけ見る）、同じ `--approval` の追加の記録が最初の 1 回と上限（`release.dispatch-retry.json` の `requeue`。1）の和より少ないときだけ行う
- 追加の要求の直前に、追加の記録（`ndf:merge-queue-enqueue`。`--approval` の ID と「順番:」）を書く。応答を失った追加も数えるためである。同じ承認と順番の記録が重なれば、コメントの ID が最も小さい 1 件だけを有効とし、有効でない側は追加を送らない
- 照合を通した後（追加したとき、または既にキューにあったとき）に、結び付けのコメント（`ndf:merge-queue-entry`）を 1 件書く。中身は `--approval`・`--presentation`・`--approved-config` と、GitHub が受理した追加の応答の `enqueuedAt` である。項目が結び付いた承認は、今の項目の追加時刻を持つ最も新しい結び付けが指す承認とする。新しい承認が記録されただけでは、古い承認で入った項目を残す理由にならない
- 自分が結び付けた項目が消えて PR が未マージのとき、結果の記録が `removed` で実際に外れた項目の追加時刻が自分の項目と同じで、根拠の回答が自分と別なら、ほかのコマンドが外したとみなし、自分の承認が今も有効なときだけ 1 回入れ直す

**照らせる構成**（`merge_method.queue_checkable`）: キューでマージを確定するのは必須のチェックなので、最後の読み取りからキューの完了までの間に設定が変わっても止められるよう、キューの検査で設定のバージョンと承認を照らせる構成かを、次の 3 つを規則の一覧から確かめて判定する。3 つがそろえばキューの検査で照らす経路（`outputs.queue_check` が `checked`）で入れる。1 つでも満たさないか確かめられなければ、止まらずに NDF だけで照らす経路（`self`）で入れる。その経路と、構成を整える `ndf ci queue-setup` は [ndf-ci-merge-queue-self-check.md](ndf-ci-merge-queue-self-check.md) が正である。

1. merge queue の `grouping_strategy` が `ALLGREEN`。`HEADGREEN` ではグループの末尾の検査だけで先の PR もマージされる
2. 必須のチェック `ndf-release-config` の `integration_id` が GitHub Actions のアプリ（github.com では `15368`、GHES は `GET /apps/github-actions` で読む）。名前だけでは別の連携の成功でも満たされる
3. `workflows` の規則が、テンプレート（`ndf-release-queue-check.yml`）の置き場とコミットの SHA を固定し、その SHA のファイルが配った版と同じ起動の条件（`pull_request` と `merge_group`）・ジョブ名・`ndf ci queue-check` の手順を持つ。グループのコミットの定義で動くと、先に並んだ PR が検査を書き換えられるためである

`ndf ci queue-check`（`merge_group` のときだけ照らす。`pull_request` では NDF を導入せずに成功で終える）は、グループのブランチ名（`gh-readonly-queue/<マージ先>/pr-<番号>-<HEAD>`）から PR を特定し、項目の承認を次の順で決める。

1. 今の項目の追加時刻を持つ結び付けのコメントがあれば、最も新しいものが指す承認
2. 無く、追加時刻より前の上限（`binding_seconds`。120 秒）以内に有効な追加の記録があれば、結び付けが現れるまで読み直して待つ
3. 1 も 2 も当たらず、最新の提示が `ndf_ci_merge` を固定していれば失敗
4. それ以外は照らさない経路の項目として通す

決まった承認について、今の有効な承認と同じ回答か、グループのブランチ名のマージ先が提示のマージ先と同じか、グループのコミットと `merge_group.base_sha` の `.ndf/project.json` の oid が承認した組み合わせと同じかを確かめ、どれか違えば失敗で終える。この構成では、キューへ追加した後の却下もマージの前に効く。

### CD の workflow の判定

`release-steps approval-check` と、`release-steps merge` がマージの直前に打つ `land.approval_state` は、どちらも `approval_decide.judge` で、承認が固定した値と判定の時点の値を照らす。判定の時点の値は、マージ先を `base_ref`、設定のバージョンをマージ先の oid、マージする主体をその本文から決めた値とする。

| 最新の回答 | 照らす値を読む場所 | 承認と数える条件 |
| --- | --- | --- |
| 利用者の回答 | 回答した提示 | その提示が今の HEAD への最新の提示で、3 つの値が同じ。主体は固定した値と決め直した値がどちらも `workflow` か `workflow_dispatch` で、互いに同じ |
| MVV 判定の回答 | 正本自身の 3 行 | 3 つの値が同じ。3 行を持たない古い判定は数えない |
| 古い形の回答 | 「更新の前に提示・回答したリリース」の規則で結び付けた提示 | その節の確かめが通る |

- 数えなかったときは、承認待ちで止まり、`outputs.stale`（`user`・`mvv`）でどちらの判定が古いかを返す。CD は自分が工程の中か外かを判断しない。工程の中では `release-merge`（`ndf ci merge --production-gate stale`）が同じ関数で照らして `approval_stale` を工程へ記録し、`routes.retry` で MVV 判定を取り直す。工程の外では会話のセッションが利用者の回答を取り直す
- `Lander` は起動時の `Strategy` ではなく、判定で読んだマージ先の設定から本番のブランチ・承認の方式・`merge.commit`・`merge.method` を決める。提示の後にマージ先を本番以外へ変えた PR は、非本番のマージの経路へ渡さず承認待ちで止まる
- 本番の PR は `merge.method: merge-queue` ならキューへの追加だけで入れる。ベースへ戻す PR（`Lander._sync`）は本番の `merge.method` を使い回さず、ベースブランチ自身の規則の一覧で経路を決め、キューがあればキューの `mergeMethod` を渡す
- 戻す PR の作成とマージが並んだ実行と重なって断られたときは、PR を 1 回読み直し、マージ済みなら成功とし、head が動いていれば 1 度だけチェックを待ち直してマージし直す（`Lander._sync_again`）
- `release-steps merge --approval <ID>` は、その ID の正本が `judge` で今有効な承認と数えられたときだけ進む。`merge_on: dispatch` で `--approval` が無ければ `invalid` で止まる（最新の別の承認でマージしないため）。`merge_on` を書かない設定で `--approval` が無ければ、これまでどおり最新の有効な承認で判定する

### `release-steps dispatch-merge`

`merge_on: dispatch` の設定で、会話のセッションが承認の記録の後に CD の workflow を起動し、完了まで受け取るサブコマンドである。`gh workflow run` を返さないのは、結果 JSON のコマンドの先頭が `ndf` に限られ、起動の前の承認の有効性と重複の判定が `gh` に無いためである。

- 起動の要求は `POST /repos/{repo}/actions/workflows/{cd.workflow}/dispatches` で、本文は `{"ref": <既定のブランチ>, "inputs": {"step": "merge", "pr", "approval", "dispatch"}, "return_run_details": true}`、見出しは `X-GitHub-Api-Version: 2022-11-28` である。既定のブランチと PR の `merged`・`isInMergeQueue`・`headRefOid` は設定の照会と同じ要求で読む
- テンプレートの実行の名前は `ndf merge pr=<番号> approval=<正本の ID> dispatch=<意図の記録の ID>` で、`^ndf merge pr=<番号> approval=<ID> dispatch=[0-9]+$` に合う実行だけを同じ承認の実行とする。一覧は `event=workflow_dispatch`・`created>=<正本の投稿時刻>`・`per_page=100` で最後のページまで読む
- PR が未マージなら、表で起動を決める前に `judge` で `--approval` が今も有効かを見て、無効なら起動せずに `approval_stale`（`outputs.stale`）で止まる

振る舞いは次の表で決める（上の行ほど優先する）。

| PR の状態 | 同じ承認の実行 | 振る舞い | `outputs.dispatch` |
| --- | --- | --- | --- |
| どれでも | 未完了の実行がある | 起動しない（`in_progress` を優先し、無ければ最も遅く作られた未完了の実行を返す） | `running` |
| マージ済み | 同じ承認の後処理の完了の記録がある | 起動しない | `done` |
| マージ済み | 完了の記録が無い | 起動する（`Lander._resume_merged` が戻す PR と記録を補う）。通算の期限では抑えない | `dispatched` |
| 未マージ・キューにある | 完了した実行だけか、無い | 起動せず、`next` に `--wait-queue` | `queued` |
| 未マージ・キューに無い | 完了した実行だけか、無い | 起動する | `dispatched` |

**後処理の完了の記録**（`ndf:release-merge-done`）: PR がマージ済みというだけでも、成功で終わった実行があるだけでも `done` にしない。キューへの追加だけで成功する実行は、戻す PR と記録を済ませていないためである。`--approval` を受けた `release-steps merge` は、本番の PR のマージ・リリースの記録・ベースへ戻す PR のマージをすべて終えた後に 1 件書き、共通の workflow がそのコメントの ID を名前に持つ成果物 `ndf-release-merge-done-<ID>` を上げる。`approval_decide.merge_done_candidates`・`merge_done`（入出力を持たない関数）が、PR の番号・マージした HEAD・承認の ID が同じで、記録の実行が同じ workflow（`path` の `@` の前が `.github/workflows/<cd.workflow>`）・既定のブランチ・有効な起動の意図の記録から起動され、成功で終わり、その成果物を上げているときだけ数える。手で書いたコメントは成果物が無いので数えない。

**起動の要求の記録**: 起動の要求の直前に意図の記録（`ndf:merge-dispatch`。承認の ID・枠・再開・順番）を、応答の後に応答の記録（`ndf:merge-dispatch-result`。状態コードと `200` なら実行の ID）を書く。実行が一覧に載る前でも、送ったかと受け付けられたかを引き継げるようにするためである。

| 最新の意図の記録の状態 | 扱い |
| --- | --- |
| 意図の記録が無いか、応答が `4xx`（確実な拒否） | 受け付けられた要求は無い。表のとおり起動する |
| 応答が `200` で実行の ID がある | 起動せず、`next` にその ID の `--wait-run` |
| 応答が `204`、応答が無い、`5xx` | 起動せず、`next` に `--wait-listed`（載るまでの上限 `listed_seconds`。300 秒） |

- 載るまでの上限に当たったら、github.com では稼働状況（`https://www.githubstatus.com/api/v2/components.json` の `Actions`）を読む。`operational` 以外なら起動せずに読み直しを続け、戻っても載らないか障害の情報が無ければ `stopped` と `next` に `--redispatch` を返す
- **上限**: 意図の記録を、本番へ入れるための枠（`枠: merge`）と後処理の枠（`枠: post`）に分けて数え、どちらも最初の 1 回と `retry`（1）の和に達したら起動せずに `stopped` で `next` を返さない。枠は状態を読んだ時点で決めて記録に書き、時刻は比べない。PR が未マージの間は、今の再開の区間の最初の意図の記録の投稿時刻から `ci_budget` を過ぎても起動しない
- **確定**: 意図の記録を書いた後に一覧を読み直し、承認・枠・再開・順番の組が同じ記録のうちコメントの ID が最も小さい 1 件だけを有効とする（`approval_decide.dispatch_slots`）。並んだ 2 つのセッションが残り 1 回の枠を両方使わないためである
- **再開（`--reopen`）**: 上限で止まった後、原因を直してから 1 回打つ。承認が今も有効（PR が未マージのとき）で、直前が上限の停止で、再開の記録（`ndf:merge-dispatch-reopen`）が `reopen`（1）未満のときだけ、再開の記録を書いて枠と期限を数え直す。承認は取り直さない
- **待ち**: `--wait-run <ID>`・`--wait-listed`・`--wait-queue` は起動の要求を送らない。間隔は `adapters/ci.poll`（`ndf ci watch` と同じ方針 `test-triage.check-wait`）で、期限は `--deadline` で受け渡して延ばさない。`--recheck` は今の状態を確かめ直すだけで起動しない
- **取り消し**: 待っている実行が `cancelled` で終わったら、同じ承認の後の実行か有効な意図の記録（`4xx` の記録を除く）を置き換え先として探す。無ければジョブの注記を読み、人の取り消し（`The run was canceled by @…`）か主体を確かめられないときは `stopped`（`outputs.dispatch: cancelled`）で起動し直さない。時間の上限かランナーの停止の注記なら失敗と同じに扱う。利用者が続けるよう指示したときだけ `--after-cancel <実行の ID>` で 1 回起動する

共通の workflow（`ndf-release-reusable.yml`）の扱い:

- `inputs.approval` は `env:` で渡してシェルでは引用して使い、`^[0-9]+$` を満たさなければ `release-steps merge` を打たずに失敗で終える。`release-steps merge` も `--approval` を整数として受ける
- `concurrency` の `group` は、`merge` で `approval` があれば `ndf-merge-<リポジトリ>-<PR>-<approval>`、無ければ `ndf-merge-<リポジトリ>-<PR>` とし、`cancel-in-progress` は偽にする。別の PR や別の承認の待機中の実行を取り消さないためである。テンプレートには `concurrency` を置かない
- `merge` のジョブとテンプレートの呼び出すジョブの `permissions` に `actions: read` を入れる（実行と成果物を読むため。呼ばれる側だけでは GitHub が検証の時点で拒む）

### 更新の前に提示・回答したリリース

NDF 11.0.52 までの提示と回答は 4 行・「回答した提示:」・資料の 2 行を持たない。人の回答を失わないよう、資料に示した内容を今の設定で確かめられたときだけ引き継ぎ、確かめられなければ新しい形の資料で問い直す。

- 「回答した提示:」が無い回答は、その回答より前に投稿された最も新しい提示で、HEAD と資料の SHA-256 が同じものへの回答とみなす
- 古い資料の届き方の節を `release-forms-legacy.json` で読み、(1) 形の文が表の行と 1 字も違わず一致して今の形と同じ、(2) 示した操作（タグと GitHub Release を作るか）が今の `tag`・`github_release` と同じ、(3) 届け先の行の集まりが今の設定の PR の HEAD 側から組んだものと同じ、(4) 提示の後にマージ先が変わっていない（タイムラインに `BaseRefChangedEvent` が無い）、のすべてを満たすときだけ引き継ぐ。マージ先と HEAD のリリースの設定が違う PR は引き継がない
- 設定のバージョンは、マージ先で `.ndf/project.json` を最後に変えたコミットに結び付く同じマージ先宛ての PR の `mergedAt` が提示より前だと証明できるときだけ、今の値を固定した値とみなす。コミットの日付と別のブランチ宛ての PR の `mergedAt` は、マージ先へ入った時刻を表さないので使わない
- 主体が `ndf_ci_merge` なら、古い提示と回答をどちらも今の token と同じアカウントが書いたときだけ引き継ぐ
- 3 行を持たない MVV 判定の正本は引き継がない（判定した時点の設定を確かめられない）
- 古い形の却下は、却下の投稿の時刻の PR のマージ先をタイムラインから求め、同じ対象へのそれより前の承認を取り消す。タイムラインを読めなければ、同じ HEAD への前の承認をすべて取り消す
- タイムラインの照会は、判定する記録が古い形のときだけ 1 回打つ

### 設計 PR の回答の控え

設計 PR は工程の承認ゲートで回答し、工程の `ndf ci merge` のステップがマージする。会話だけで承認し、工程の `ndf ci merge` が `approval_stale` で止まったときは、回答を控えのファイルで工程へ引き継ぎ、利用者に問い直さない。

- 控えの場所は、ステートマシンの保存先 `Store.root` の下の `carry/<工程の実行の ID の SHA-256 の頭>.json` で、スクリプトが決める（`progress/carry.path`）。`approval_stale` の結果は `outputs.carry_path` と、今の対象で組んだ質問の文と承認資料（`carry_question`・`carry_material_path`・`carry_material_sha256`）を返す。会話のセッションは利用者の回答を受けたら、他の操作より先に一時ファイルから名前を変える形で書く
- 控えは回答の値と、照らす 6 つの値（リポジトリ・PR 番号・マージ先・HEAD・質問の文・資料の全文の SHA-256）と、回答を受けた事情（回答者の login と公開用の識別子、経路 `human`、回答の原文、受け取った時刻）を持つ。1 つでも欠けるか、1 行の値に改行がある控えは引き継がない
- `approval_stale` の結果の `routes.retry` はいつも `--carry` を含む（`run.stale_routes`）。`ndf progress retry … --reason approval_stale --carry` は、控えがあれば流し直しの記録と同じトランザクションで工程の状態へ取り込み、確定した後にファイルを消す。無ければ取り込まずに流し直す
- 流し直しでは、承認ゲートとその前の読み手役のステップを未了に戻す（`progress/folding.py`）。設計 PR を作るステップは流し直さない。承認資料には `- 質問の id:` の行を載せない（id は結果の `metrics.gate.id` が持つ）。流し直すたびに資料の SHA-256 が変わり、控えが必ず食い違うためである
- 流し直した承認ゲートは、6 つの値がすべてそろうときだけ控えの回答で `ndf plan next --answer <値> --by human` と同じ書き込みを行い、回答を待たずに進む（`gate/carrying.carried_answer`）。1 つでも違えば控えを消して質問と資料を出し直す
- 控えのファイルがあった流し直しの後は、MVV 判定が承認ゲートを省けるものでも人の回答を待つ（`ndf records mvv gate --ask-human`。省けても証跡を書かない）
- 引き継いだ回答の記録には、回答者（会話のセッションの申告である旨を添える）と取り込んだ主体（照会の `viewer` の login と数値の ID）を別の項目で残す。PR の証跡には、公開用の識別子（環境変数 `NDF_PUBLIC_ACTOR`。無ければ `非公開`）・経路・受け取った時刻・控えの SHA-256 だけを書き、回答の原文と login・ID は書かない

### 処理の流れ（`ndf_ci_merge` の場合）

```mermaid
sequenceDiagram
    participant U as 会話のセッション
    participant P as PR のコメント
    participant C as ndf ci merge
    U->>P: release-steps present（資料の 2 行を照らし、4 行を固定した提示）
    U->>P: 利用者の回答の後に release-steps answer --presentation --after --by user
    P-->>U: 4 行と提示の書き手を照らし、正本 ndf:release-approval
    U->>P: 本番へ反映されるなら写し ndf:merge-approval
    U->>C: 承認のときだけ next の ndf ci merge
    C->>P: 写しの元の回答が有効な最新の回答か・提示の設定のバージョンと主体が今と同じか
    C->>C: merge.method と GitHub の規則の照合
    C-->>U: 承認ありならマージ（merge-queue はキューの完了まで待つ）、無ければ 10 で止まる
```

## データ・設定

| 置き場 | 中身 |
| --- | --- |
| `.ndf/project.json` の `branch_strategy.release.cd.merge_on` | `approval_comment`・`dispatch`。既定を持たない（`contracts/schemas/ndf-settings/project.schema.json`） |
| `contracts/domains/release-forms.json` | 列 `label`・`supported`・`why`・`approve`（`service` だけ）・`pickup`（`package-plugin` だけ）。以前の列 `reach` は無い |
| `contracts/domains/release-forms-legacy.json` | 以前の `reach` の 5 つの文と、示した操作と届け先の条件 |
| `contracts/limits/release.dispatch-retry.json` | `requeue`（1）・`binding_seconds`（120）・`retry`（1）・`reopen`（1）・`listed_seconds`（300） |
| `contracts/limits/github.actions-status.json` | 稼働状況を読む 1 回の往復の上限（10 秒） |
| `contracts/schemas/result.schema.json` の `outputs` | `merger`・`repo`・`merge_approval`・`dequeue`・`dequeue_cause`・`stale`・`dispatch`・`run_id`・`run_url`・`carry_path`・`carry_question`・`carry_material_path`・`carry_material_sha256`（承認に結び付いた通常のマージの値は [ndf-release-approval-plain-merge.md](ndf-release-approval-plain-merge.md)） |

PR のコメントのマーカー（`<!-- ndf:… -->`）:

| マーカー | 書く者 | 中身 |
| --- | --- | --- |
| `release-approval` | `release-steps present`・`answer` | 提示（HEAD・資料の SHA-256・4 行）と回答の正本（回答した提示・前の回答。MVV 判定は 3 行） |
| `merge-approval` | `answer`（写し）・工程の承認ゲート・MVV 判定・`ndf ci answer` | マージの承認の証跡。写しは「元の回答:」を持つ |
| `merge-queue-enqueue` | `ndf ci merge` | キューへの追加の要求の直前の記録（承認の ID・順番） |
| `merge-queue-entry` | `ndf ci merge` | キュー項目と照合を済ませた承認の結び付け |
| `merge-queue-dequeue`・`merge-queue-dequeue-result` | `answer`（却下）・`ndf ci merge`（古いコマンドの後始末） | キューから外す意図と、外した結果 |
| `merge-dispatch`・`merge-dispatch-result`・`merge-dispatch-reopen` | `dispatch-merge` | 起動の意図・起動の応答・上限の後の再開 |
| `release-merge-done` | CD の workflow の `release-steps merge` | 後処理の完了の記録 |

どのマーカーも、token と同じアカウントが書き、編集されていないコメントだけを数える（後処理の完了の記録は書き手でなく実行と成果物の結び付きで確かめる）。

## 外部連携

| 相手 | 使う所 |
| --- | --- |
| GitHub GraphQL | `read_pair`（マージ先と HEAD の設定・既定のブランチ・キューの状態・従来の保護の最新化の要否）、`enqueuePullRequest`・`dequeuePullRequest`、PR のタイムライン（古い形の記録だけ） |
| GitHub REST | 規則の一覧、比較、PR のコメント、workflow の起動・実行の一覧と詳細・成果物・ジョブ・check run の注記、`GET /apps/github-actions`（GHES） |
| GitHub の公開の稼働状況（`https://www.githubstatus.com/api/v2/components.json`） | 載るまでの上限の後と、キューの再投入の前。github.com の宛先のときだけ読み、読めなければ障害の情報が無いとみなす |
| GitHub Actions | CD の workflow（テンプレート `ndf-release.yml` と共通の `ndf-release-reusable.yml`）、キューの検査（`ndf-release-queue-check.yml`） |

## エラー処理

| 停止理由 | 起きる場面 |
| --- | --- |
| `approval_stale` | `ndf ci merge`・`dispatch-merge` で、承認の後に HEAD・マージ先・設定のバージョン・有効な回答・主体が変わった。`answer --by mvv` で判定の後に対象が変わった（`JudgmentStale`） |
| `refused`（`TrailError`） | `present`・`answer` の照合が通らない（資料の行・提示の 4 行・書き手・問うた後の別の回答）、写しかキューから外す処理の失敗。`ndf ci merge` で `merge.method` と GitHub の規則が食い違う・NDF が満たしたと確かめられない規則がある。承認に結び付いた通常のマージの停止の種類は [ndf-release-approval-plain-merge.md](ndf-release-approval-plain-merge.md) |
| 承認待ち（終了コード 10） | 数える承認が無い。CD の判定が承認と数えない（`outputs.stale`） |
| `stopped`（`ci_pending`） | キューの待ちや workflow の待ちが通算の期限に当たった |
| `stopped`（ほか） | `dispatch-merge` の起動し直しの上限、人が取り消した実行（`outputs.dispatch: cancelled`） |
| `invalid` | `--approval` だけで `--approved-config` が無い、`merge_on: dispatch` で `release-steps merge` に `--approval` が無い、`--approval` が整数でない |
| `FormMissing` | リリースの形が設定に無い・表に無い・扱わない形 |

止まった後の再開の手順は `production-merge.md` の表が正である。

## セキュリティ

- 防ぐのは、うっかりした操作と、権限の無い人の書き込みである。承認者になりすます AI は脅威に数えない（ https://github.com/devbasex/ai-plugins/issues/2773 ）
- **会話の AI が本番へのマージを起動できる経路（C2: 認証・認可を変える操作）**: `--by user` は呼び出し側の申告で、`answer` は利用者が実際に回答したかを確かめられない。これを止めるのは手順書の「利用者が会話で回答した後にだけ打つ」だけである。工程の承認ゲートの `--by human` と同じ確かめ方で、弱くも強くもない。設計承認ゲートでこの経路を受け入れた。受け入れない利用先は `approval.via: review` か `merge.actor: human` を使い、写しを作らない
- 権限の無い人の書き込みは、数える証跡の条件（token と同じアカウント・編集されていない）で防ぐ
- `workflow_dispatch` の入力は書き込み権限を持つ人なら任意の文字列で送れるので、`run:` の中へ式で展開しない
- キューの検査の定義は、ルールセットの `workflows` の規則で固定した SHA で動かす。規則を変えられるのはルールセットを編集できる管理者だけで、管理者の操作は承認者が確かめた範囲の外として扱わない
- この設計が保証しないこと: 承認に結び付いた通常のマージで、最後の照会からマージの確定までの変更（[ndf-release-approval-plain-merge.md](ndf-release-approval-plain-merge.md) の「事前に防げない変更」）。照らせる構成でないキューで、外す側か追加する側の読み直しより先にキューがマージを終えた後の却下は効かない。NDF だけで照らす経路で止められない場合（R1〜R4）とマージ後の知らせ方は [ndf-ci-merge-queue-self-check.md](ndf-ci-merge-queue-self-check.md) にある
- 会話の回答の原文と実在のアカウントの login・ID は PR のコメントに書かない

## 運用

- **従来のテンプレートからの移行**: コピー済みの CD の workflow には `approval` の入力が無い。`merge_on: dispatch` へ移るときは、(1) テンプレートで置き換え（`approval`・`dispatch` の入力・`run-name`・呼び出すジョブの `actions: read`）、`uses:` の参照を承認ごとの `concurrency` を持つ NDF のタグへ上げる、(2) `.ndf/project.json` に `merge_on: dispatch` を書く、の順に行う。逆にすると (1) までの間 `dispatch-merge` が拒まれる
- **ai-plugins の `merge_on`**: ai-plugins の設定には `merge_on` をまだ書いていない。リリースの前の NDF の設定のスキーマは `merge_on` を知らず、読んだ時点で止まるためである。書き足すのは https://github.com/devbasex/ai-plugins/issues/4914 で行う。それまでの ai-plugins の版上げ PR は、主体が `workflow_dispatch` で `next` を返さない（従来どおり）
- **merge queue を使う利用先**: 構成を整えなくても、`ndf ci merge` は NDF だけで照らす経路でキューへ入れる。キューの検査でも照らすには、`ndf ci queue-setup` で、グループの方式を `ALLGREEN` にし、組織のルールセットの `workflows` の規則で固定先のテンプレートの SHA を固定し、必須のチェック `ndf-release-config` の発行元を GitHub Actions にする（[ndf-ci-merge-queue-self-check.md](ndf-ci-merge-queue-self-check.md)）。merge queue を使わない利用先には workflow を持ち込まない
- **未確認のまま残ること**:
  - ルールセットの `workflows` の規則が固定した SHA で `merge_group` の検査を動かすこと、個人のアカウントのリポジトリで使えること、この規則だけでキューのマージを止められるか（止められるなら必須のチェックと `pull_request` の起動は要らない）は、公式の文書でしか確かめていない。検証用のリポジトリでの確認は行っていない
  - 人の取り消し・ジョブの時間の上限・ランナーの停止で GitHub が付ける注記の文言は公開の契約ではなく、実物を確かめていない。どの形にも合わない注記は人が止めた場合と同じに扱うので、人が止めたマージを起動し直すことはない
  - 単発のプランを手で組む以前の回避と比べた、呼び出しの回数・所要時間・LLM の token の大小は計測していない

## テスト観点

- 設定（`tag`・`github_release`・届け先・マージ先・形）の組み合わせごとに、質問・選択肢の説明・資料の届き方が「並べる順」のとおりに組まれ、`tag: null` ではタグと GitHub Release を問わず、ai-plugins の設定では「タグと GitHub Release を作って公開」と取得経路を含むこと。形が無い・扱わない形で `FormMissing` になること
- 手元・マージ先・PR の HEAD の設定を互いに違えたとき、届き方と {操作} が HEAD の設定から、「設定のバージョン:」が同じ応答のマージ先の oid から組まれること。PR が配布の設定を変えるとき変更前と変更後の行が載り、HEAD が先端を含まなければ止まること
- 資料を作った後に設定かマージ先が変わると、`gate --gate release` が読み手役を起動せず、`present` が提示しないこと
- 主体が `ndf_ci_merge` で `answer --by user` の後に `ndf ci merge` が承認と数え、写しの失敗から `--resume` で補えること。主体ごとの `present`・`answer` の結果が `result.schema.json` を満たすこと
- 提示し直し・却下・設定の変更・主体の変更・書き手の違い・マージ先の変更の後に、`ndf ci merge` と CD の判定が古い承認を数えないこと。同じ `--after` の承認と却下が 3 つの順で重なっても、最後は却下が有効になること
- 承認を却下へ変えた後の古い `ndf ci merge` と、提示の後に届け先が手動だけに変わった古いコマンドが `approval_stale` で止まり、キューにあれば外し、新しい承認でキューに入った項目は残すこと
- `merge.method` ごとに、GitHub の規則と食い違えばマージを送らずに止まり、`merge-queue` では通常のマージを 1 回も送らないこと。承認に結び付いた `direct` と規則がある `strict` の観点は [ndf-release-approval-plain-merge.md](ndf-release-approval-plain-merge.md) にある
- キューで待つ間に設定が変わると外れて `approval_stale` になり、期限で外して `--requeue` を返し、再投入の上限を超えないこと。`ndf ci queue-check` が結び付けの記録で照らし、照らす経路の記録を確かめられない項目を失敗にすること
- `dispatch-merge` が同じ承認で起動を重ねず、後処理の完了の記録だけで `done` を返し、起動の記録・上限・確定・再開・待ち・取り消しの各表のとおりに返すこと
- 古い形の提示への承認が、標準の古い資料で設定が変わっていなければ引き継がれ、`tag`・届け先・マージを許す規則のどれかが変わると問い直しになること
- 設計 PR で、`approval_stale` の後に控えを書いて `routes.retry` を打つと、6 つの値がそろえば問い直さずに回答が記録されること。そろわなければ出し直すこと
- 手順書の場合分け（受け入れ条件 10）は、`.md` の文言を固定するテストを書かず、レビューで確かめた
- 主なテストは `plugins/ndf/tests/` の `domains/release/test_release_forms.py`・`test_release_materials.py`・`test_trail.py`・`test_trail_legacy.py`・`test_dispatch.py`、`domains/records/test_reading_docs.py`、`adapters/test_ci_cli_target.py`・`test_ci_cli_target_queue_wait.py`・`test_ci_cli_target_changed.py`・`test_ci_cli_queue_check.py`、`skills/test_release_workflows.py`、`progress/test_gate_answering.py`・`test_run.py`

## 関連リンク

- [自動反映の本番チャネルへのマージ](ndf-production-merge-approval.md)（`ndf:merge-approval` と `ndf ci merge` の判定の値）
- [リリース承認をリリースの PR へ残す](ndf-release-approval-on-pr.md)（`ndf:release-approval` と CD の判定）
- [CD を前提にしたリリース](ndf-release-via-cd.md)
- [承認ゲートの前の読み手役の確かめ](ndf-reading-check-before-approval-gate.md)
