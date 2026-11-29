## 何が起きたか

2026-11-28 に、NDF 11.0.52 を使う利用先のリポジトリ（ai-plugins ではない。`main` へのマージがそのまま本番へのデプロイ（リリース）になり、タグも GitHub Release も作らない）で、スプリントの Pull Request をリリース承認ゲート（本番へ届く操作の前に人の承認を求める点。`ndf-gate:2`）で承認し、`main` へマージした。このとき、リリースの手順の 2 か所がそのリポジトリの設定を読まず、ai-plugins のリリースの形（版を上げ、タグと GitHub Release を作る）を前提に動いた。

1. 承認の質問が「タグと GitHub Release を作って公開してよいですか」と問うた。そのリポジトリの設定は `tag: null`・`github_release: false` で、承認して起きるのは `main` へのマージ（そのままデプロイ）だけである。質問は 1 字も変えずに出す決まりのため、承認資料の冒頭に「この文は当たらない」と注記して出すしかなかった。承認する人は、実際には起きない操作を承認する形になった
2. 利用者の承認を記録した（`ndf release-steps answer --by user`）が、マージのコマンド（`ndf ci merge`）がその承認を見つけられず、承認待ち（終了コード 10）で止まった。続けるために、単発のプラン（1 回だけ流す手順の定義。`ndf route run merge`）を手で組み、利用者の回答を `ndf plan next --answer approved --by human` で中継してマージした。同じスプリントの設計 Pull Request のマージ（`ndf-gate:1`）でも、同じ回避を使った

どちらも、版を上げ、タグと GitHub Release を作り、リリースの Pull Request を通す ai-plugins の流れでは表に出なかった。`release.tag`・`release.github_release`・`release.deliveries` が違うリポジトリでだけ当たった。

## 種類

不具合（質問は「承認して起きる操作」を問う、記録した承認はマージの判定に数えられる、という約束を、これまで満たしていなかった。約束の根拠は「今の姿」に示す）

## 今の姿

これまで、承認の質問と承認の記録は次のように作られていた。

- **質問の文**: 質問を組む関数 `gate_questions`（[reading.py](https://github.com/devbasex/ai-plugins/blob/main/plugins/ndf/src/ndf/domains/records/reading.py)）が、設定のリリースの形（`release.form`）をキーにして、表（[release-forms.json](https://github.com/devbasex/ai-plugins/blob/main/plugins/ndf/contracts/domains/release-forms.json)）の列 `approve`（「承認の質問で問う操作」）を質問の文に入れた。`package-plugin` の行は「タグと GitHub Release を作って公開」で固定されていた。タグの有無（`release.tag`）・GitHub Release の有無（`release.github_release`）・届け先（`release.deliveries`）は読まなかった。2026-11-29 に NDF 11.0.52 の `gate_questions('release', 7, '題', 'package-plugin')` を実行し、設定に関わらず「…を承認し、タグと GitHub Release を作って公開してよいですか」が返ることを確かめた
- **タグ・GitHub Release を作るかどうか**: 実際に作る側（`release-steps publish`）は、設定が `tag: null` なら「タグと GitHub Release を作らない」と止まった。設定を読んだのは作る側だけで、問う側は読まなかった
- **承認の記録**: `ndf release-steps answer` は、リリースの Pull Request の承認の証跡（承認したことを PR のコメントに残した記録。マーカー `ndf:release-approval`）を書いた。`ndf ci merge` が読んだのは、別のマーカー `ndf:merge-approval` の証跡だけだった。2 つを分けたのは、CD の workflow が `ndf:merge-approval` をリリースの承認として数えないようにするためだった（[ndf-production-merge-approval.md](https://github.com/devbasex/ai-plugins/blob/main/docs/specifications/ndf-production-merge-approval.md)）。リリースの手順書は、マージを NDF に任せる設定（`merge.actor: ndf`）では、会話のセッション（利用者と対話している AI のセッション）が `ndf ci merge` を打たず、CD の workflow の中の `release-steps merge` が証跡を読んでマージすると書いていた（[release の SKILL.md](https://github.com/devbasex/ai-plugins/blob/main/plugins/ndf/skills/release/SKILL.md) の「リリースの場合」）。利用先のリポジトリは `cd: null` で、この workflow が無かった。起票者が記録した設定は `branch_strategy.release` だけで、利用先の `merge.actor` の値は記録に無い
- **手順書**: 承認の質問・承認資料・マージの手順を書いた文書（`release`・`development-workflow` の `approval-request.md`・`production-merge.md`）には、ai-plugins の形（版を上げ、タグと GitHub Release を作る）を前提にした記述があった

## 事象

利用先のリポジトリの `.ndf/project.json` の `branch_strategy.release`（起票者が記録した値）。

```json
{
  "form": "package-plugin",
  "version_store": {"kind": "none"},
  "tag": null,
  "github_release": false,
  "cd": null,
  "deliveries": [
    {"target": "main ブランチ（install.sh が取得）", "kind": "auto", "trigger": "main へのマージ", "branch": "main", "channel": "production", "versioned": true},
    {"target": "GitHub Pages のインストーラ", "kind": "auto", "trigger": "pages.yml", "branch": "main", "channel": "production", "versioned": false}
  ]
}
```

1. `ndf document-rebuild gate --gate release --pr <番号>` が記録した質問は「リリースの Pull Request #<番号> … を承認し、タグと GitHub Release を作って公開してよいですか」、選択肢の説明は「タグと GitHub Release を作って公開します」だった。読み手役（承認資料を読んで確かめる AI）はこの食い違いを「残った文」に挙げたが、質問は変えずに出す決まりのため、承認資料の冒頭に注記して出した
2. `ndf release-steps present` → `ndf release-steps answer --by user` で承認を記録すると、「#<番号> の回答が証跡に届いた」と返った。しかし `ndf ci merge --approved-head … --approved-base main` は承認の証跡（`ndf:merge-approval`）を見つけられず、終了コード 10 で止まった

## 期待する結果

この修正により、リリース承認ゲートの質問と選択肢の説明は、設定が行うと決めた操作だけを問う。また、承認を 1 回記録すれば、手でプランを組まずにマージまで進める。

## 再現手順

1. 利用先のリポジトリと同じ設定（上の JSON）で、`main` 宛ての Pull Request を用意する
2. `ndf document-rebuild gate --gate release --pr <番号> ...` で質問を記録し、質問の文を読む（事象 1。この仕様では、質問の文を、このコマンドではなく関数 `gate_questions('release', 7, '題', 'package-plugin')` を直接呼んで再現した）
3. `ndf release-steps present` → `ndf release-steps answer --by user` で承認を記録する
4. `ndf ci merge --pr <番号> --approved-head <head> --approved-base main` を打つ（事象 2。この手順は起票者の記録で、この仕様を書いた時点では再現していない）

## 環境

NDF 11.0.52（Claude Code）。`main` へのマージがそのままデプロイになるリポジトリ（設定は事象の JSON）。

## なぜ困るか

- これまで、承認する人は、実際には起きない操作（タグと GitHub Release の作成）を承認する形になっていた。質問を変えない決まりがあるため、AI は注記を足して補うしかなく、承認資料が読みにくくなった
- これまで、承認を記録してもマージが止まり、AI が単発のプランを手で組んで回答を中継する回避が毎回要った。手順書に書かれた手順ではなく、組み方を誤ると承認の記録とマージの対象がずれるおそれもあった

## 目的

承認する人が、実際に起きる操作を読んで承認でき、承認した後は手順書のとおりにマージまで進められるようにすることである。ai-plugins の形に合わない利用先のリポジトリで、承認の質問と承認の記録が設定の値に合うようにする。

## 対象範囲

含む:
- 承認の質問の文と選択肢の説明のうち、タグ・GitHub Release に触れる部分を、設定（`release.tag`・`release.github_release`・`release.deliveries`）から決めること
- 本番チャネルが `main` で、`deliveries` に自動の行（`kind: auto`・`branch: main`）があり、`cd` が `null` のリポジトリで、承認を 1 回記録すればマージまで進めるようにすること。手段は未決の 1 行目の 2 案（`release-steps answer` の記録を `ndf ci merge` が読む形か、承認からマージまでを 1 つの手順にして手順書 `production-merge.md` に書く形）のどちらでもよい
- 設計 Pull Request のマージ（`ndf-gate:1`）が同じ設定で同じ回避を要した件（原因は未決の 3 行目）
- 手順書のうち、ai-plugins の形を前提にした記述を、設定の値で場合分けすること

含まない:
- 承認ゲートの数と置く場所を変えること（承認ゲートは設計とリリースの 2 回のまま）
- 承認の記録なしに、または `--admin` の迂回でマージする経路を足すこと
- マージの後のデプロイの結果を読む処理（`cd-result`・リリース記録）
- ai-plugins の中で、版を上げない `main` 宛ての PR にタグと GitHub Release の作成を問う問題（#4621 の 1 つ目の症状）。この誤った質問を、承認資料を読んで確かめる AI（読み手役）が指摘し、質問を出せずに止まる場合も、この変更の対象から外す
- #4472（`ci.required_checks` が空のリポジトリで `ndf ci watch` が止まる）

## 前提

- 前提 1: 対象のリポジトリは、起票元と同じ設定（`tag: null`・`github_release: false`・`cd: null`、`deliveries` に `kind: auto`・`branch: main` の行がある）で、本番チャネルは `main` である
- 前提 2: 承認の証跡として数えるのは、マージを打つ token と同じ GitHub アカウントが書いたものだけである（今の決まり。[ndf-production-merge-approval.md](https://github.com/devbasex/ai-plugins/blob/main/docs/specifications/ndf-production-merge-approval.md) の「常に成り立つ条件」）。この変更で変えない

## 受け入れ条件

- [ ] 1. 設定が `tag: null` かつ `github_release: false` のリポジトリで、リリース承認ゲートの質問の文と「承認する」の説明に、「タグ」「GitHub Release」の語が出ない
- [ ] 2. 条件 1 の設定で、質問の文は、マージ先のブランチ名と、マージで本番へ届く先（`deliveries` の `target`）を含む
- [ ] 3. 設定が `tag` の書式を持ち `github_release: true` のリポジトリ（ai-plugins 自身）では、質問の文と選択肢の説明が今と同じく「タグと GitHub Release を作って公開」を含む
- [ ] 4. リリースの形が設定に無い・表に無い・`release-steps` が扱わない形のときは、今と同じく質問を作らずに止まる（`FormMissing`）
      前提の確認: `gate_questions('release', 7, 't', None / 'nosuch' / 'desktop')` を 2026-11-29 に実行し、3 つとも `FormMissing` で止まることを確かめた（NDF 11.0.52）
- [ ] 5. 前提 1 の設定で、利用者の承認を記録した後、手順書（`production-merge.md`）が書く手順のとおりに打つだけで、PR が `main` へマージされる。承認待ち（終了コード 10）で止まらず、その手順にプランを手で組む操作は含まれない
- [ ] 6. 条件 5 の手順は、設計 Pull Request のマージの承認（`ndf-gate:1`）にも同じ形で使える
- [ ] 7. 承認の記録が無いとき、承認の後に HEAD が動いたとき、承認が「承認しない」のときは、条件 5 の手順でもマージしない（承認待ちの終了コード 10 か、承認の取り直しを求める `approval_stale` で止まる）
- [ ] 8. 前提 1 の設定で `ndf release-steps answer` を打ったとき、記録した承認がその後のマージの判定に数えられるか、「この設定ではマージの承認に別の手順を使う」と断って終わる。「届いた」と返しながらマージが止まる状態にならない
- [ ] 9. `ndf:merge-approval` の証跡を、CD の workflow がリリースの承認として数えない（今の決まりのまま。退行しない）
- [ ] 10. 手順書（`release` の SKILL.md と references・`development-workflow` の `approval-request.md` と `production-merge.md`）のうち、タグ・GitHub Release の作成を無条件の手順として書いた箇所は、設定（`release.tag`・`release.github_release`）が決める場合の説明だと読める書き方になっている

## 非機能の条件

| 大項目 | 条件 |
| --- | --- |
| セキュリティ | 条件 7 を満たし、承認の記録のない PR を本番チャネルへマージする経路を足さない。承認の証跡を数える書き手の条件（前提 2）を緩めない |

## 影響

| 対象 | 影響 |
| --- | --- |
| 公開インタフェース | 変わる。質問の文と選択肢の説明は、設定の `tag` が `null` のリポジトリで変わる（それ以外は変わらない。条件 3）。条件 1 は `tag: null` かつ `github_release: false` の場合だけを定める。`tag: null` で `github_release: true` の組み合わせをどう問うかは、設計で決める。承認を記録してからマージするまでの手順は変わる（どの手段で満たすかは設計で決める。未決の 1 行目）。互換の扱いも設計で決める |
| 重さ | これまで、利用先のリポジトリで、リリース承認ゲートと設計承認ゲートのたびに手作業の回避（単発のプランを組んで回答を中継する）が要り、承認が止まる・別の対象を承認するおそれがあった。回避の手段はあった |
| データ | リリースの形の表（`release-forms.json`）の列 `approve` の持ち方が変わり得る（設計で決める） |
| 既存の振る舞い | リリース承認ゲートの質問の文、承認の記録とマージの判定、手順書の記述 |

## ドメインイベント

| # | イベント | 引き金 | 失敗したとき | 順序の前提 |
| --- | --- | --- | --- | --- |
| E1 | 承認資料を提示した | マージの前のリリース承認ゲート | 資料が組めない（読み手役の確かめが済まない）。止まる | — |
| E2 | 承認の質問を記録した | E1 の後 | リリースの形が無い・読めない。`FormMissing` で止まる（条件 4） | E1 |
| E3 | 利用者が承認した | 質問への回答 | 「変更を求める」を選ぶと、直して E1 へ戻る | E2 |
| E4 | 承認を記録した | E3 の回答 | 回答の時点で HEAD が動いていれば記録を断る（条件 7） | E3 |
| E5 | マージの判定が承認を数えた | マージのコマンドの実行 | 数えられず承認待ち（10）で止まる。今回の失敗（条件 5・8） | E4 |
| E6 | PR を `main` へマージした | E5 の後 | 必須のチェックが落ちる・キューが外れる。この変更の範囲外 | E5 |
| E7 | `deliveries` の自動の行の届け先へデプロイされた | E6 の後 | デプロイの失敗。含まない（マージの後の結果は今のまま） | E6 |

## 検証手段

| 項目 | 手段 |
| --- | --- |
| 起動 | 前提 1 の設定を置いた試験用リポジトリ（またはテストの中の設定の差し替え）で、`ndf document-rebuild gate --gate release --pr <番号> ...`・`ndf release-steps present`・`ndf release-steps answer --by user`・手順書の手順を打つ |
| テスト | `uv run --frozen --project . --all-extras pytest plugins/ndf/tests/domains/records plugins/ndf/tests/domains/release plugins/ndf/tests/domains/docrebuild -q -n 4`（範囲テスト）。条件 1〜4 は設定の値ごとに質問の文を、条件 5〜9 は承認の記録とマージの判定を確かめる |
| 静的解析・型検査 | `ndf check`（手順書の参照切れ）・`python3 scripts/check-skill-frontmatter.py` |
| 手動確認（マージ前） | 条件 10 を、実装 PR の差分で、タグ・GitHub Release に触れる手順書の行が設定の値で場合分けされているか、レビューする人が読んで確かめる（`.md` の文言を固定するテストは書かない） |
| 手動確認 | 利用先のリポジトリで、次のリリース承認ゲートの質問を承認する人が読み、実際に起きる操作と合っているかを見る（リリース後テストで確かめる） |

## リリース後の確認の計画

| 条件 | 経路を動かすバージョン | 確かめる時点 |
| --- | --- | --- |
| 2. 質問の文がマージ先のブランチ名と届く先を含む（利用先のリポジトリの実際の設定で） | 配ったバージョン | このリリースの後 |
| 5. 承認の記録の後、手順書のとおりにマージまで進む（利用先のリポジトリで） | 配ったバージョン | このリリースの後 |

## 前提とする取り決め

| 項目 | 参照先 / 決めたこと |
| --- | --- |
| プロジェクト構造 | 変更は `plugins/ndf/` の中（コード・コントラクトの表・手順書）に置く。タグ・GitHub Release を作る ai-plugins の運用の決まりは、そのリポジトリの設定の値で持ち、NDF の既定の振る舞いへ入れない（`AGENTS.md`） |
| コーディング規約 | `AGENTS.md` の「外部コマンドを呼ぶコードは、書く前に実行して挙動を確かめる」に従う |
| テスト戦略 | 質問の文と承認の判定は関数のテストで担保する。`.md` の文言を固定するテストは書かない（`AGENTS.md`） |

## 境界

| 区分 | 内容 |
| --- | --- |
| 常に行う | 範囲テストの実行。設定の値を読んで質問の文を決めること |
| 確認してから行う | 質問の文と承認を記録するコマンドの返りの変更（公開インタフェース）。`ndf:release-approval` と `ndf:merge-approval` の扱いの変更（CD の検査に影響する） |
| 行わない | 承認ゲートの数や置く場所の変更。承認なしで通す経路・`--admin` 迂回の追加。リクエスト範囲外のリファクタリング |

## 未決

| 項目 | 誰が決めるか | 期限 |
| --- | --- | --- |
| 条件 5・8 を、`release-steps answer` の記録を `ndf ci merge` が読む形で満たすか、承認からマージまでを 1 つの手順にして手順書に書く形で満たすか | 設計者（設計書の決定の記録） | 設計承認ゲートの前 |
| #4621 の 2 つ目の症状（版を上げない `main` 宛て PR で、`release-steps answer` の記録がマージの判定に届かない）を同じ変更で直すか。1 つ目の症状（タグと GitHub Release を問う質問）は対象外 | 設計者（設計書の決定 6） | 設計承認ゲートの前 |
| 設計 Pull Request のマージ（`ndf-gate:1`）が止まった原因。起票者の記録だけで、この仕様を書いた時点では再現していない | 設計者 | 設計承認ゲートの前 |

## 起票者の推定

| # | 条件 | 推した出所 | この要求での扱い |
| --- | --- | --- | --- |
| S1 | 質問の文と選択肢を `branch_strategy.release` から組み、`tag` が無く `github_release` が偽なら、「`main` へマージし、`deliveries` の届き先へデプロイしてよいか」を問う | 起票時の本文「期待すること」の 1 つ目 | 受け入れ条件 1・2・3 |
| S2 | リリース承認ゲートの回答の記録を `ndf ci merge` の承認の証跡として使えるようにする。または、会話のセッションの承認からマージまでを 1 つの手順にして `production-merge.md` に書く | 本文「期待すること」の 2 つ目 | 受け入れ条件 5・7・8。手段は 2 案のどちらでも満たせる形で書いた（未決の 1 行目） |
| S3 | 対象は、本番チャネルが既定ブランチで、`deliveries` が `main` へのマージで自動で届くリポジトリに限る | 本文「期待すること」の 2 つ目の前置き | 前提 1・対象範囲の含む |
| S4 | 手順書に ai-plugins の形を前提にした記述があれば、設定の値で場合分けする | 本文「期待すること」の 3 つ目 | 受け入れ条件 10 |
| S5 | 設計 Pull Request のマージ（`ndf-gate:1`）も、同じ手順でマージできるようにする | 本文「何が起きたか」の 2 つ目（同じ回避を使った） | 受け入れ条件 6（原因は未決の 3 行目） |

## リクエスト（原文）

<details>
<summary>起票時の本文（起票者が起票時に書いたもの。書き手: 起票者、日付: 2026-11-29）</summary>

> ## 何が起きたか
>
> NDF 11.0.52 で、利用先のリポジトリ（ai-plugins ではない。`main` へのマージがそのまま配布になり、タグも GitHub Release も作らない）のスプリントの PR を、リリース承認ゲート（ndf-gate:2）で承認して `main` へマージした（2026-11-28）。リリースの手順のうち 2 か所が、そのリポジトリの設定を読まず、ai-plugins のリリースの形（版を上げ、タグと GitHub Release を作る）を前提に動いた。
>
> そのリポジトリの `.ndf/project.json` の `branch_strategy.release`:
>
> ```json
> {
>   "form": "package-plugin",
>   "version_store": {"kind": "none"},
>   "tag": null,
>   "github_release": false,
>   "cd": null,
>   "deliveries": [
>     {"target": "main ブランチ（install.sh が取得）", "kind": "auto", "trigger": "main へのマージ", "branch": "main", "channel": "production", "versioned": true},
>     {"target": "GitHub Pages のインストーラ", "kind": "auto", "trigger": "pages.yml", "branch": "main", "channel": "production", "versioned": false}
>   ]
> }
> ```
>
> 1. **質問の文が設定と食い違う。** `ndf document-rebuild gate --gate release --pr <番号>` が記録した質問は「リリースの Pull Request #<番号> … を承認し、タグと GitHub Release を作って公開してよいですか」で、選択肢の説明も「タグと GitHub Release を作って公開します」だった。設定は `tag: null`・`github_release: false` で、承認して起きるのは `main` へのマージ（＝配布）だけである。読み手役はこの食い違いを「残った文」に挙げたが、質問は 1 字も変えずに出す決まりのため、承認資料の冒頭に「この文は当たらない」と注記して出すしかなかった。承認する人が、実際に起きないことを承認する形になる
> 2. **`release` の手順の承認の記録を、マージが読まない。** `release-steps present` → `release-steps answer --by user` で利用者の承認を記録した（`#<番号> の回答が証跡に届いた` と返った）。しかし `ndf ci merge --approved-head … --approved-base main` は承認の証跡（`ndf:merge-approval`）を見つけられず、承認待ち（終了コード 10）で止まった。続けるため、単発のプラン（`ndf route run merge`）を組んで同じ PR・head・マージ先の提示を出させ、利用者の回答を `ndf plan next --answer approved --by human` で中継してマージした。同じスプリントの設計 PR のマージ（ndf-gate:1）も、同じ回避を使った
>
> どちらも、タグと GitHub Release を作り、リリースの PR を通して出す ai-plugins の流れでは表に出ない。`release.tag`・`release.github_release`・`release.deliveries` が違うリポジトリでだけ当たる。
>
> ## 期待すること
>
> - 承認の質問の文と選択肢は、`branch_strategy.release` から組む。`tag` が無く `github_release` が偽なら、タグと GitHub Release に触れず、「`main` へマージし、`deliveries` の届き先へ配布してよいか」を問う
> - 本番チャネルが既定ブランチで、`deliveries` が `main` へのマージで自動で届くリポジトリでは、リリース承認ゲートの回答の記録（`release-steps answer`）を、そのまま `ndf ci merge` のマージの承認の証跡として使えるようにする。または、会話のセッションで取った承認からマージまでの手順を 1 つにし、development-workflow の references/production-merge.md に書く
> - 手順の文書（`release` の Skill・approval-request.md）に、ai-plugins の形を前提にした記述があれば、設定の値で場合を分ける
>
> ## 関係
>
> - #4621（ai-plugins の中の、版を上げない `main` 宛ての PR での同じ 2 つの症状）。この起票は、利用先のリポジトリの設定を読まない側から見たもの。直すときは一緒に扱ってよい
> - #4472（`ci.required_checks` が空のリポジトリで、プランや `document-rebuild gate` の `ndf ci watch` が止まる。同じ利用先で当たった）

</details>
