# development-workflow: Redmine でチケットを管理するリポジトリでも、GitHub の Issue を作らずに工程を通せる（#5418）

元の Issue: https://github.com/devbasex/ai-plugins/issues/5418

## 何が起きたか

利用先のリポジトリ volareinc/carmo-system-console では、2026-07-27 にタスク管理を Redmine へ移した（利用先の手順書 `.claude/skills/contract-rank-prediction/SKILL.md:76` の「タスク管理は 2026-07-27 に Redmine へ移行済み」）。利用先では移行の後、チケット番号からブランチ名を付け（形は `feature/<チケット番号>-<要約>`。例: `feature/123-sample-feature`）、Redmine への書き込みは人が文面を確認してから行っていた（利用先の `.claude/skills/redmine/SKILL.md:36`）。これは利用先の既存の運用で、この Issue で変えるものではない。

これまでの NDF の工程（`/ndf:development-workflow`）は、作業の対象を GitHub の Issue の番号（`#N`）でしか受け取れなかった。進捗記録・完了したときのクローズ・範囲外の起票も、GitHub の Issue に対して行っていた。そのため、この利用先で NDF を使うには、Redmine のチケットごとに GitHub の Issue を作って同じ内容を写し、2 か所で管理するしかなかった（[#2724](https://github.com/devbasex/ai-plugins/issues/2724) の「他のリポジトリでの記録」に、利用先では NDF の進捗を GitHub の Issue に持っていたと記録がある）。

## 種類

機能追加（設定の `issues.primary` は既に置けるが、その値で Issue の読み書きを分けるという約束は今の手順書とコマンドのコントラクトに無く、新たに足すため）

## 今の姿

`.ndf/project.json` の `issues` は、どこで Issue を管理するか（`primary`）と、ほかに使う管理先（`others`）を書く設定である。設定のスキーマ（`plugins/ndf/contracts/schemas/ndf-settings/project.schema.json` の `Issues`）は `primary` と `others` の 2 つの項目だけを許し、ほかの項目を置くと設定が読めない（`additionalProperties: false`）。

今の NDF で `issues.primary` を読むのは、cross-review が残った指摘を GitHub に起票するかを決める箇所（`plugins/ndf/src/ndf/domains/crossreview/leftover.py`）だけである。値が `github` のときだけ起票し、未設定のときは起票せずに設定を求める注意を出す。工程のほかの操作は、値によらず GitHub の Issue を相手にする。

| 操作 | 今の振る舞い | 決めている場所 |
| --- | --- | --- |
| Issue の題と本文を読む | GitHub の REST API で読む | `plugins/ndf/src/ndf/adapters/github.py` の `issue_body`・`issue_text` |
| 工程を始める | 対象を GitHub の Issue の番号で受ける | `plugins/ndf/skills/development-workflow/SKILL.md` |
| 進捗記録 | Issue の本文の `## 進行` のセクションを書き換える | `plugins/ndf/src/ndf/progress/records.py` |
| 完了したときのクローズ | GitHub の Issue をクローズする | `ndf records close-check`（`plugins/ndf/src/ndf/domains/records/close_decide.py`） |
| 範囲外の起票 | GitHub の Issue を作る | `plugins/ndf/skills/out-of-scope/SKILL.md` |
| 棚卸し | `gh issue list` で GitHub の Issue を読む | `plugins/ndf/skills/backlog-refinement/SKILL.md` |
| ブランチ名 | 種別・Issue の番号・要約から付ける（このリポジトリの例: `sprint/5151-stage-unit-lanes`） | 工程の手順書 |

NDF の共通原則は、GitHub の Issue 以外の外部のチケット管理（Redmine など）へ書き込むことを、必ず人の承認が必要な操作（C8）に定めている（`plugins/ndf/contracts/data/ndf-common-principles.md:38`）。

## 何を足すか・変えるか

この Issue により、`issues.primary` が `redmine` のリポジトリでは、工程の各操作を次のように変える。`github` のリポジトリと未設定のリポジトリの振る舞いは変えない。

| 操作 | 今 | 足した後（`issues.primary: redmine` のとき） |
| --- | --- | --- |
| チケットの題と本文を読む | GitHub の Issue から読む | Redmine の REST API（`/issues/<番号>.json`）から読む |
| 工程を始める | `#<番号>` だけを受ける | Redmine のチケットを指す書き方（例: `redmine#<番号>`）も受ける |
| 進捗記録 | Issue の本文に書く | リポジトリの手元（`.ndf/` の下）に書く。Redmine には書かない |
| 完了したときのクローズ | GitHub の Issue をクローズする | Redmine のチケットの状態は変えない。クローズしてよいという判定と、人が Redmine に反映する内容を出して止まる |
| 範囲外の起票 | GitHub の Issue を作る | 起票する文面を出して止まり、人の承認を待つ |
| 棚卸し | GitHub の Issue を読む | 対応していない理由を出して止まる |
| ブランチ名 | GitHub の Issue の番号から付ける | Redmine のチケット番号から `feature/<番号>-<要約>` の形で付けられる |
| Redmine への接続 | 設定が無い | Redmine の URL を `.ndf/project.json` に、API キーを環境変数（例: `REDMINE_API_KEY`）に置く |

## 今の利用者への影響と互換

- `issues.primary` が `github` か未設定のリポジトリ（このリポジトリを含む）では、振る舞いは変わらない
- `issues.primary` に `redmine` と `github` 以外の値（`markdown` など）を書いたリポジトリ（nyle-dx・volareinc/carmo-screening）でも、振る舞いは変わらない（「起票者の推定」の S9）
- 設定のスキーマに Redmine の URL の項目が増える。今ある設定はそのまま読める

## なぜ困るか

Redmine でチケットを管理する利用先では、NDF の工程を 1 つ通すたびに、人がチケットの内容を GitHub の Issue へ写す手間がかかる。写した後は、要求の変更や完了の状態を 2 か所でそろえ続ける必要があり、片方が古くなりうる。利用先では、Redmine の 21 件のチケットが実態と合わない「未着手 0%」のまま残っていたことが記録されている（[#2724](https://github.com/devbasex/ai-plugins/issues/2724) の「他のリポジトリでの記録」。記録が確かめたのは状態の不一致だけである）。この 21 件が 2 か所で管理したことによる更新漏れかどうかは、確かめていない。そのため、この Issue でこの 21 件と同じ食い違いが防げるとは言えない。

この手間を避けて NDF を使わなければ、要求から本番のリリースまでを NDF が進めるという仕組みを、その利用先は受けられない。Issue やチケットをどこで管理していても設定か引数を渡せば同じ工程が使える、というプロジェクト MVV の Value 4 にも届かない。

## 目的

- Redmine でチケットを管理するリポジトリでも、設定に `issues.primary: redmine` を書けば、GitHub の Issue を作らずに `/ndf:development-workflow` の工程を最後まで通せるようにすることです（チケットを 2 か所で管理する手間と、食い違いをなくすため）
- Redmine への書き込みは、人が文面を確かめた後に人が行うままにすることです（利用先の運用と、NDF の共通原則の C8 を守るため）

## 対象範囲

含む:
- `issues.primary` の値を読んで、「何を足すか・変えるか」の表の各操作を分ける
- Redmine のチケットの題と本文を REST API で読む（読み取りだけ）
- 工程を Redmine のチケットを指す書き方で始める
- 進捗記録をリポジトリの手元に書く
- 完了の判定と範囲外の起票で、Redmine へ反映する内容を出して止まる
- Redmine のチケット番号からブランチ名を付ける
- Redmine の URL の設定項目と、API キーを環境変数から読むこと

含まない:
- NDF が Redmine へ書き込む機能（注記・状態の変更・起票）（1 回のスプリントで終えるため、書き込みはすべて「出して止まる」にする。必要になった時点で別の Issue にする）
- 棚卸し（`backlog-refinement`）を Redmine で動かすこと（Redmine にはラベル・マイルストーンに当たるものが無く、[#479](https://github.com/devbasex/ai-plugins/issues/479) で写せないと分かった概念が多いため）
- `issues.primary` が `markdown` など、`github` と `redmine` 以外の値のときの新しい振る舞い（利用先の要望が無く、今の振る舞いを保つため）
- 上流リポジトリ（ai-plugins）への起票（`out-of-scope` の上流リポジトリへの起票は GitHub の Issue のまま変えない）
- Redmine のカスタムフィールド（`GitHub PR` など）への書き込み（書き込みを含まないため）

## 前提

- 前提 1: 利用先の Redmine では REST API が有効になっており、API キーで検索の API（`GET /search.json` など）が応答を返した（[#479](https://github.com/devbasex/ai-plugins/issues/479) の調査で確かめた）。接続先の URL は公開しないため、ここには書かない（設定の例は `https://redmine.example.test` のような作り物の値を使う）
  - 確かめていないこと: チケット 1 件の取得（`GET /issues/<番号>.json`）で題（`subject`）と本文（`description`）が読めるか。検索の API が返ったことからは分からないため、リリース後に実在のチケット 1 件で確かめる（「リリース後の確認の計画」の 1）
- 前提 2: ブランチ名の `<要約>` は英小文字・数字・ハイフンで作り、作り方（チケットの題から作るか、人が渡すか）は設計で決める
- 前提 3: Pull Request・レビュー・マージ・リリースは、`issues.primary` が `redmine` でも GitHub のまま行う（#479 で、差し替えるのは Issue の管理先だけと整理した）

## 受け入れ条件

- [ ] 1. `issues.primary: redmine` と Redmine の URL を設定したリポジトリで `redmine#<番号>` を指して工程を始めると、Redmine の `/issues/<番号>.json` から読んだ題と本文が、要求の工程の入力になる
- [ ] 2. 1 のリポジトリで工程を要求から完了の判定まで通しても、GitHub の Issue が 1 件も作られず、GitHub の Issue の本文も書き換わらない
- [ ] 3. 1 のリポジトリでは、進捗記録が `.ndf/` の下のファイルに書かれ、工程全体を通して Redmine へ書き込む HTTP リクエスト（POST・PUT・PATCH・DELETE）が 0 件である
- [ ] 4. 1 のリポジトリで完了の判定をすると、Redmine のチケットの状態は変わらず、「クローズしてよい」という判定と、人が Redmine に反映する送り先の URL と本文がそのまま出て、工程はそこで止まる
- ~~[ ] 5. 1 のリポジトリで範囲外の起票が必要になると、起票先と題・本文がそのまま出て工程は止まり、Redmine にも GitHub の Issue にも起票されない~~ → 次の 5 へ変更（2026-12-08、レビューの指摘で「対象範囲」の上流リポジトリの扱いとそろえた）
- [ ] 5. 1 のリポジトリで起票が必要になったときの扱いは、起票の種類ごとに次の表のとおりになる

      | 起票の種類 | 書き込み先 | 工程 |
      | --- | --- | --- |
      | 開発しているリポジトリへの範囲外の起票（`out-of-scope`） | NDF は書き込まない。起票先と題・本文がそのまま出る。Redmine にも GitHub の Issue にも起票されない | 起票の結果を必要とする作業だけが、人が起票するまで止まる |
      | 上流リポジトリ（ai-plugins）への起票（`out-of-scope`） | 従来どおり GitHub の Issue（「含まない」のとおり変えない） | 従来どおり |
      | レビュー（cross-review）が直さずに残した指摘の起票の候補 | NDF は書き込まない。起票先と題・本文がレビューの記録に残る | 止まらない |
- [ ] 6. 1 のリポジトリで棚卸し（`backlog-refinement`）を始めると、`issues.primary` が `github` でないという理由が出て止まり、`gh issue list` は実行されない
- ~~[ ] 7. 1 のリポジトリで工程が作るブランチの名前が、`feature/<Redmine のチケット番号>-<要約>` の形になる~~ → 次の 7 へ変更（2026-12-08、レビューの指摘で、工程が作るほかのブランチの扱いを明記した）
- [ ] 7. 1 のリポジトリで工程が作業の全体に作るブランチ（従来の `sprint/<番号>-<要約>` に当たるもの）の名前が、`feature/<Redmine のチケット番号>-<要約>` の形になる。作業を分けて並べて進めるときの単位ごとのブランチ・設計のやり直しのブランチ・リリースのブランチの名前の形は、設計書の決定 9 の表のとおりにする
- [ ] 8. Redmine の API キーは環境変数からだけ読み、キーの値がログ・結果の JSON・進捗記録のファイル・コミットのどれにも現れない（テストでは目立つ値をキーに入れ、出力を検索して確かめる）
- [ ] 9. API キーの環境変数が無いとき・認証に失敗したとき（401）・チケットが無いとき（404）・Redmine が応答しないとき（タイムアウト）は、それぞれ原因（環境変数の名前・HTTP の状態・チケット番号）が分かる停止理由を出して止まり、停止理由にキーの値を含めない
- [ ] 10. `issues.primary` が `github` のリポジトリと未設定のリポジトリの振る舞いが変わらないことを、既存のテストがすべて通ることで示す（退行しない）
      前提の確認: `uv run --frozen --project . --all-extras pytest tests/domains/crossreview/test_crossreview_report.py -q -k 'primary or issue'`（`plugins/ndf` で実行）→ 32 件が通る（11.3.5、2026-12-08）
- [ ] 11. `issues.primary` に `markdown` など `github` と `redmine` 以外の値を書いたリポジトリの振る舞いが変わらない（退行しない）
- [ ] 12. Redmine の REST API への接続はテストで差し替えており、テストは実際の Redmine のサーバーに接続しない
- [ ] 13. 1 のリポジトリで工程が書く Pull Request の本文とコミットメッセージに、Redmine のチケット番号を GitHub の closing keywords（`Closes` などの語の後ろに `#` と番号を続ける形）で書かない（GitHub が同じ番号の別の Issue や Pull Request をクローズしたりリンクしたりしないため）

## 非機能の条件

| 大項目 | 条件 |
| --- | --- |
| セキュリティ | Redmine の API キーは環境変数からだけ読み、設定ファイル・ログ・結果の JSON・コミットに書かない（受け入れ条件 8・9）。Redmine への書き込みは NDF からは行わない（受け入れ条件 3） |

## 影響

| 対象 | 影響 |
| --- | --- |
| 公開インタフェース | 変わる。設定のスキーマに Redmine の URL の項目が増え、工程の始め方に Redmine のチケットを指す書き方が増える。どちらも足すだけで、今の設定と始め方はそのまま使える |
| データ | `issues.primary` が `redmine` のときだけ、進捗記録の書き先がリポジトリの手元のファイルになる。今あるデータの移行は無い |
| 既存の振る舞い | `issues.primary` が `github`・未設定・そのほかの値のリポジトリでは変わらない |

## ドメインイベント

| # | イベント | 引き金 | 失敗したとき | 順序の前提 |
| --- | --- | --- | --- | --- |
| E1 | 利用者が Redmine のチケットを指して工程を始めた | 利用者が `/ndf:development-workflow redmine#<番号>` を実行する | 書き方が読めない: 正しい書き方を示して止まる | — |
| E2 | NDF が、設定から Issue の管理先が Redmine だと読んだ | E1 | Redmine の URL が無い: 設定の項目名を示して止まる | E1 |
| E3 | NDF が Redmine からチケットの題と本文を読んだ | E2 | キーが無い・401・404・タイムアウト: 受け入れ条件 9 | E2 |
| E4 | 工程がチケット番号からブランチを作った | 要求の工程の後の作業場所の用意 | 要約が作れない: 前提 2（設計で決める） | E3 |
| E5 | 工程が進捗記録をリポジトリの手元に書いた | 工程のステップの区切りごと | 書けない: 停止理由を出して止まる | E3 |
| E6 | 工程が範囲外の起票の文面を出して止まった | 工程が範囲外の問題を見つける | — （書き込みをしないので失敗の経路は無い） | E3 |
| E7 | 工程が完了を判定し、Redmine に反映する内容を出して止まった | 完了の判定 | — （書き込みをしないので失敗の経路は無い） | E5 |
| E8 | 人が Redmine のチケットへ内容を反映した | 人が E6・E7 の出力を読む | NDF の外の操作のため扱わない（含まない） | E6 か E7 |

## 検証手段

| 項目 | 手段 |
| --- | --- |
| テスト | `plugins/ndf` で `uv run --frozen --project . --all-extras pytest <変更した範囲のテスト> -q`。Redmine の応答は差し替える（受け入れ条件 12） |
| 静的解析・型検査 | `ndf check` と、設定のスキーマを変えたときのスキーマの検査（設計で決める） |
| 手動確認 | 利用者が volareinc/carmo-system-console で `issues.primary: redmine` を設定し、実在のチケット 1 件で工程を要求から完了の判定まで通して、GitHub の Issue が作られず、Redmine のチケットが書き換わっていないことを見る（リリース後に確かめる） |

## リリース後の確認の計画

| 条件 | 経路を動かすバージョン | 確かめる時点 |
| --- | --- | --- |
| 1. 実在のチケット 1 件を `GET /issues/<番号>.json` で取得し、題と本文が読める（前提 1 の確かめていないこと） | 配ったバージョン | このリリースの後 |
| 2. 実在のチケットで工程を通しても GitHub の Issue が作られない | 配ったバージョン | このリリースの後 |
| 3. 工程全体で Redmine への書き込みが 0 件 | 配ったバージョン | このリリースの後 |

## 未決

| 項目 | 誰が決めるか | 期限 |
| --- | --- | --- |
| ブランチ名の `<要約>` の作り方（チケットの題から作るか、人が渡すか） | 設計者（設計承認ゲートで利用者が確かめる） | 設計承認ゲートまで |
| 進捗記録を置くファイルの場所と形 | 設計者 | 設計承認ゲートまで |
| Redmine の URL を置く設定項目の名前 | 設計者 | 設計承認ゲートまで |

## 起票者の推定

| # | 条件 | 推した出所 | この要求での扱い |
| --- | --- | --- | --- |
| S1 | この Issue は #479 の再検討の条件（GitHub 以外でチケットを管理する利用先が NDF を導入し、工程が止まったとき）に当たる | Issue の本文の「目的」 | 前提として扱わない。#2724 の 2026-11-07 の記録では、利用先で工程が止まった記録は見つかっていない。この要求の理由は、工程が止まったことではなく、2 か所で管理する手間とする（「なぜ困るか」） |
| S2 | 工程の始め方は `redmine#<番号>` の形にする | Issue の本文の「対象範囲」の表（「例:」として） | 受け入れ条件 1（形は例として扱い、設計で確定する） |
| S3 | 進捗記録は `.ndf/` の下に置く | Issue の本文の「対象範囲」の表 | 受け入れ条件 3（場所の詳細は未決） |
| S4 | 完了の判定では Redmine の状態を変えず、反映する内容を出して止まる | Issue の本文の「対象範囲」の表 | 受け入れ条件 4 |
| S5 | 範囲外の起票は文面を出して人の承認を待つ | Issue の本文の「対象範囲」の表 | 受け入れ条件 5 |
| S6 | 棚卸しは範囲外で、`primary` が `github` でないときは理由を出して止まる | Issue の本文の「対象範囲」の表 | 受け入れ条件 6・含まない |
| S7 | ブランチ名は `feature/<番号>-<要約>` | Issue の本文の「対象範囲」の表と、利用先の規約 | 受け入れ条件 7 |
| S8 | Redmine の URL は `.ndf/project.json`、API キーは環境変数（例: `REDMINE_API_KEY`）から読む | Issue の本文の「対象範囲」の表 | 受け入れ条件 8・9（環境変数の名前は例として扱う。利用先の手順書も `REDMINE_API_KEY` を使う） |
| S9 | `markdown` などの値はこの Issue では扱わず、理由を出して止まる | Issue の本文の「直し方の案」 | 採らない。nyle-dx と volareinc/carmo-screening は既に `issues.primary: markdown` を書いており、止めると今は動いている工程がそのリポジトリで動かなくなる。今の振る舞いを保つ（受け入れ条件 11） |
| S10 | Issue を読み書きする操作を `adapters/` に寄せ、`github` と `redmine` の 2 つの実装を選ぶ | Issue の本文の「直し方の案」 | 採らない（解き方であり、設計で決める） |
| S11 | 進捗記録の保存先を保存先の表（`contracts/domains/locations.json`）に足す | Issue の本文の「直し方の案」 | 採らない（解き方であり、設計で決める） |
| S12 | Redmine へ実際に書く機能は、必要と分かってから別の Issue にする | Issue の本文の「直し方の案」 | 含まない |

## リクエスト（原文）

この Issue の本文は、Issue を書いた AI が起票の記録として書いた文である。利用者の指示の原文は Issue に引用されていない。

<details>
<summary>Issue の題と本文（原文）</summary>

```text
題: Redmine をチケットの正本にするリポジトリで development-workflow を通す（issues.primary: redmine）

## 目的

チケットの正本を Redmine に置くリポジトリでも、`/ndf:development-workflow` の工程を GitHub Issues の写しを作らずに通せるようにする。

利用先のリポジトリ（volareinc/carmo-system-console）では、2026-07-27 からチケットの正本が Redmine にある。ブランチ名は `feature/{Redmine のチケット番号}-{要約}` の規約で、Redmine への書き込み（注記・状態の変更・起票）は人の文面承認を経てから行う運用である。NDF の工程は課題を GitHub Issues の `#N` として受け取り、進行の記録・閉じる処理・範囲外の起票を GitHub Issues に対して行う。そのため、この利用先で NDF を使うには、Redmine のチケットごとに GitHub Issue の写しを作り、二重に管理するしかない。

これは #479 の再検討の条件（「GitHub 以外の課題追跡を使う利用先が NDF を導入し、工程が止まったとき」）に当たる。#2724（`issues.primary` の宣言で課題の読み書きを分ける）の利用先として、Redmine の場合を具体化する。

## 対象範囲

| 操作 | 今（11 系） | この課題で決めること |
| --- | --- | --- |
| 課題の本文を読む | `adapters/github.py` の `issue_body`・`issue_text` | `issues.primary: redmine` のとき、Redmine の REST API（`/issues/<番号>.json`）から題名と本文を読む |
| 工程の入口 | `/ndf:development-workflow #<番号>` | Redmine のチケットを指す書き方（例: `redmine#<番号>`）を受ける |
| 進行の記録 | `ndf progress` が課題の本文の `## 進行` を書く | Redmine には書かず、ローカル（`.ndf/` の下）に持つ。Redmine への注記は C8 に当たるので、自動では書かない |
| 閉じる処理 | `ndf records close-check` が GitHub Issue を閉じる | Redmine の状態は変えない。閉じてよいという判定と、人が反映すべき内容を出して止まる |
| 範囲外の起票 | `out-of-scope` が GitHub Issue を作る | 起票する文面を出して、人の承認を待つ（C8） |
| 棚卸し | `backlog-refinement` が `gh issue list` を読む | この課題の範囲外。`primary` が `github` でないときは理由を出して止まる |
| ブランチ名 | 課題番号から決まる | Redmine のチケット番号から `feature/<番号>-<要約>` を作れる |
| 接続の設定 | 無い | URL は `.ndf/project.json`、API キーは環境変数（例: `REDMINE_API_KEY`）から読む。キーを出力に出さない |

## 受け入れ条件

- [ ] `.ndf/project.json` の `issues.primary` の値を読んで、上の表の各操作が分岐する（#2724 の受け入れ条件を Redmine の場合で満たす）
- [ ] `issues.primary: redmine` のリポジトリで、`/ndf:development-workflow` が Redmine のチケットを受けて、本文の読み込みから完了判定まで GitHub Issue を作らずに通る
- [ ] Redmine への書き込みは、承認を経ないかぎり 1 件も行わない（C8）。書き込みが要るところでは、送り先と本文をそのまま出して止まる
- [ ] API キーは環境変数からだけ読み、ログ・結果の JSON・コミットに出ない
- [ ] `issues.primary` が `github` のリポジトリ（未設定を含む）の振る舞いが変わらないことを、既存のテストが通ることで示す
- [ ] Redmine の REST API への接続はテストで差し替え、実際のサーバーには繋がない

## 影響: ランタイム

Claude Code・Codex（どちらも `plugins/ndf/` の同じ実装を使う）

## 直し方の案

- 課題を読み書きする操作を `adapters/` に寄せ、`github` と `redmine` の 2 つの実装を `issues.primary` で選ぶ。`markdown` などの値は今回は扱わず、理由を出して止まる
- 進行の記録の置き場は、`issues.primary` が `github` でないときにローカルへ回す。置き場を保存先の表（`contracts/domains/locations.json`）に足す
- `project.schema.json` の `Issues` に Redmine の URL の欄を足す（`additionalProperties: false` なので、スキーマの変更が要る）
- 1 スプリントに収まるよう、読み取りと分岐を先に入れ、書き込みはすべて「出して止まる」にする。Redmine へ実際に書く機能は、要るとわかってから別の課題にする

Refs #2724 #479 #2239
```

</details>

（書き手: 起票者、日付: 2026-12-08）
