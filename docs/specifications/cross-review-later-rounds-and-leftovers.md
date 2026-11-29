# cross-review: 2 ラウンド目以降は直した箇所を確かめて終わり、直しと関係の無い重い指摘は直さずに残す

## 概要

**実装の PR の 2 ラウンド目以降、cross-review は相手役（codex・kiro）に、前に全員が読んだラウンドの head からの差分だけを渡す。**
次のラウンドへ進める重い指摘は、`critical`・そのラウンドで変えた行への `major`・保護の対象（秘密・認証認可・利用者のデータ・戻せない操作・人の安全）の `major` などに限る。
ほかの `major` は修正担当へ渡さず、収束も止めない「直さずに残す指摘」（指摘の行の `parked`）にする。残した指摘は、起票してよい種類なら PR のリポジトリへ Issue として起票し、
ほかは PR の記録のコメントに残す。`--max-rounds` を省いたときの上限は、設計の PR が 3、ほかが 4 である。

**例: 実装の PR の 2 ラウンド目。1 ラウンド目の指摘を直したコミットの後。**

| 順 | 誰が | 何をする | 何が起きるか |
| ---: | --- | --- | --- |
| 1 | 駆動（範囲） | 1 ラウンド目の head から今の head までの差分を渡す | 1 ラウンド目に全員が読んだので、全差分は渡さない |
| 2 | 相手役 | `major` を 2 件出す。`a.py:10`（直しのコミットで書き換えた行）と `b.py:200`（どのラウンドでも変えていない行） | — |
| 3 | 判定役 | 2 件を確かめ、どちらも `holds: true`。`b.py:200` には `tracks: ["delivered"]` を付ける | どちらも重いまま |
| 4 | 駆動（線引き） | 変えた行を照らす | `a.py:10` は進み、修正担当へ渡る。`b.py:200` は `parked` になる |
| 5 | 駆動（記録） | 記録のコメントを書く | `b.py:200` は種類が `delivered` なので、`.ndf/project.json` の `issues.primary` が `github` なら Issue を起票し、結果の `items` に `disposition: issue` とその URL が載る |

`b.py:200` だけのラウンドなら、修正担当を起動せずに収束する。

この文書は、その形に**なぜしたか**（背景・決定と理由・常に成り立つ条件・境界・テスト観点）を残す。手順と表の正は次にある。

| 何を | 正本 |
| --- | --- |
| 範囲の表（全差分に戻す条件・比較基点が変わったときの絞り込み）・「読んだ PR が違う」の判定・`review-scope` | `cross-review` の [docs/01-state-and-review.md](../../plugins/ndf/skills/cross-review/docs/01-state-and-review.md) の「範囲」 |
| 線引きの表・起票する種類・起票先と `issues.primary`・起票の記録と打ち直し・見送り（`issue_skipped`） | 同じ文書の「残す指摘の線引き」 |
| 結果 JSON の `disposition`・`url`、要約の「残した指摘 N（起票 M）」、残した MVV 違反の `decisions` | `cross-review` の [docs/02-fix-and-rotation.md](../../plugins/ndf/skills/cross-review/docs/02-fix-and-rotation.md) の「終わり方」 |
| `--max-rounds` の既定 | `cross-review` の [SKILL.md](../../plugins/ndf/skills/cross-review/SKILL.md) と [contracts/limits/cross-review.max-rounds.json](../../plugins/ndf/contracts/limits/cross-review.max-rounds.json)・[cross-review.max-rounds.design.json](../../plugins/ndf/contracts/limits/cross-review.max-rounds.design.json) |
| 起票する指摘の種類の一覧 | [contracts/data/review-criteria.json](../../plugins/ndf/contracts/data/review-criteria.json) の `kinds.filed` |
| 線引きの判断・起票の文と照合 | [leftover_decide.py](../../plugins/ndf/src/ndf/domains/crossreview/leftover_decide.py) の `proceeds`・`files_issue`・`identity`・`issue_parts` |
| 起票と起票の記録 | [leftover.py](../../plugins/ndf/src/ndf/domains/crossreview/leftover.py) |
| 範囲の起点と、新しく PR の変更になったファイル | [scope_decide.py](../../plugins/ndf/src/ndf/domains/crossreview/scope_decide.py)・[round_scope.py](../../plugins/ndf/src/ndf/domains/crossreview/round_scope.py)・[changes.py](../../plugins/ndf/src/ndf/domains/crossreview/changes.py)・[local_scope.py](../../plugins/ndf/src/ndf/domains/crossreview/local_scope.py) |

## 用語

「直さずに残す指摘」「判定役」「相手役」「修正担当」の定義は用語集（[docs/glossary/ndf-cross-review.md](../glossary/ndf-cross-review.md)）が正である。
「指摘の種類」「保護の対象の指摘」「判定対象外の指摘」「確認できなかった指摘」は [cross-review-heavy-finding-verification.md](cross-review-heavy-finding-verification.md) の定義を使う。この文書では次の語も使う。

| 語 | 意味 |
| --- | --- |
| 実装の PR・設計の PR | `--purpose design` で起動したものが設計の PR で、ほか（`code`・省略時など）はすべて実装の PR である |
| 変えた行 | 前に全員が読んだラウンドの head から今の head までに足した行と書き換えた行。行を消しただけの箇所は前後の行を数える |
| 新しく PR の変更になったファイル | 比較基点が変わったときに、既読の差分にも今回渡す差分にも無い変更を持つファイル。比較先のブランチの先頭が戻った場合と、ベースブランチの取り込みで競合を解消して前の head の内容に戻した場合に生じる |
| 起票の記録 | 元の PR に置く専用のコメント。作成を試みた指摘の識別値・試みた時刻・起票できた Issue の番号を持つ |

## 背景

2 ラウンド目以降も、相手役が実装の PR の全差分を読み直すことがあった。範囲の起点を決める条件（`scope_decide.read_by_all_head`）は、
比較基点・相手役・重点・単位の指示・PR・MVV のどれかが前のラウンドと違えば全差分に戻していた。次のラウンドへ進むかは重要度だけで決まり、
指摘の行とそのラウンドで変わった行を突き合わせていなかった。そのため、直しと関係の無い細部の `major` でラウンドが伸びていた。

2026-11-24〜27 にあるマシンに残った状態ファイル（重複を除いて 280 件）では、実装の PR 211 件のうち 3 ラウンド目でも修正が要ると判定されたのが 56 件だった。
4 ラウンド目を回した 30 件のうち 10 件が、そのラウンドで収束した。

2 回目以降は前回のレビューの後のコミットだけを読む形は CodeRabbit の `review`、止める指摘を新しいコードに限る形は SonarQube の
「新しいコード」の品質ゲートと GitHub の code scanning の PR の注記に倣った。細部の指摘で止めない向きは Google の Code Review の標準に合わせた。

## 対象範囲

- **働く範囲**: `ndf cross-review run`・`ndf cross-review report`・`ndf cross-review review-scope` を打つすべてのリポジトリ
- **範囲と線引き**: 実装の PR だけに当てる。1 ラウンド目と設計の PR の範囲は変えていない
- **プロジェクトごとに違うもの**: 起票するか（`.ndf/project.json` の `issues.primary`）と、上限（`--max-rounds`）
- **対象外**:
  - 指摘の重要度の決め方（[cross-review-impact-severity.md](cross-review-impact-severity.md)・[cross-review-heavy-finding-verification.md](cross-review-heavy-finding-verification.md)）
  - 打ち直しをまたぐ上限・秒と費用の上限・`.ndf/review.json` の `limits`（#2468 で扱う。`limits` は読み込みと形の検査だけが入り、止める処理はまだ無い）
  - マシンをまたぐ起票の排他（下の「運用」）

## 仕様

### 常に成り立つ条件

| # | 条件 | 破れたときの扱い |
| --- | --- | --- |
| I1 | 直さずに残す指摘は、修正担当へ渡らず、収束とレビューの停止理由（欠けと `mvv_unresolved`）に数えない。PR のスレッドにせず、次の実行へ未解決の指摘として引き継がない。MVV に反する残した指摘だけは、MVV の記録と結果の `outputs.mvv.findings` に未解決のまま残り、`decisions` にも出る | テストが落ちる |
| I2 | 一度進むと決めた指摘は、直すか見送るまで進む | 後のラウンドで行が変わらなくても外さない |
| I3 | 直さずに残す指摘は、Issue の URL か記録のコメントのどちらかに必ずある | 起票に失敗したら記録のコメントに残し、次の公開か `ndf cross-review report` で起票し直す |
| I4 | 必ず人の承認が要る操作の指摘には `parked` を付けない。後の出し直しで承認の要る操作が指摘されれば `parked` を外す | 人の判断を待つ指摘のまま残す |
| I5 | 同じ指摘の Issue は 1 件だけ作る | 起票の記録に識別値を書いてから作成し、書けなければ作らない |
| I6 | 起票の題と本文には、指摘の本文の全文に伏せ字を当ててから切り出した文だけを載せる | テストが落ちる |
| I7 | 公開（スレッド・記録のコメント・起票）は、状態ファイルの `target_repo` があり、`--repo` と一致するときだけ行う | 何も書かずに公開を中止する。`run` は相手役を起動する前に `precondition` で止まる |

### 範囲の起点の条件

範囲の起点（前に全員が読んだラウンドの head）は、相手役と PR と比較先のブランチの名前と履歴だけで決める。比較基点・重点・単位の指示・MVV が違っても、MVV の根拠の確認が終わっていなくても、
実装の PR では前の head からの差分を渡す。全差分に戻すのは、前に全員が読んだラウンドが無いか、その head が今の head の祖先でない場合と、
そのラウンドを読んでいない相手役が今回いるか、読んだ PR が違う場合と、比較先のブランチの名前が前のラウンドと違う場合である。
比較先のブランチの名前が変わったときは、#3702 と合わせて全差分にする（前の head からの差分では、新しい比較先から入った変更を見落とすおそれがあるため）。

前回の収束結果を相手役なしで返す条件（`_reusable`）は、この変更の前の厳しい条件のままである。

比較基点が違うときは、前の head からの差分を PR が変えるファイルに絞り、新しく PR の変更になったファイルの今の差分を足して渡す。
判定は今の PR の差分の足した行・消した行・ファイルの変更の種別とモードを、既読の差分（`<前の比較基点>...<前の head>`）と今回渡す差分（`<前の head>..<今の head>`）に照らして行う。
比べるコミットが手元に無ければ全差分にする。

### 線引き

線引きは、実装の PR の 2 ラウンド目以降で、前に全員が読んだ head があり、新しく PR の変更になったファイルを足していないラウンドにだけ当てる。
変えた行を読めないラウンドも線引きしない。順序は手順書の表が正で、要点は次のとおりである。

| 指摘 | 扱い |
| --- | --- |
| 必ず人の承認が要る操作の指摘 | 線引きしない（I4） |
| NDF が作った指摘・前の実行から引き継いだ指摘・直した後に戻った指摘 | 進む |
| `critical`・変えた行への `major`・保護の対象の `major`・行が無くファイルが変わった `major`・パスも無い `major` | 進む。残した指摘の出し直しなら `parked` を外す |
| 判定役へ渡して確認できなかった `major` | 進む |
| ほかの `major`（判定対象外の指摘を含む） | 直さずに残す |
| `minor`・`nit` | 線引きの前と同じく修正へ回さず、記録のコメントに「軽い」で残る |

### 残し方

| 残し方 | 当たる指摘 |
| --- | --- |
| 起票 | 残した `major` のうち、指摘の種類に `kinds.filed`（`delivered`・`safety`・`secret`・`user_data`・`irreversible`・`approval`）のどれかがあるもの |
| 記録のコメント | ほかのすべて |

起票するのは、メインディレクトリの `.ndf/project.json` の `issues.primary` が文字列 `github` のときだけである（`leftover.primary_of`）。
未設定（ファイルが無い・`issues` が無い・`unknown`）なら起票せず、`github` を設定するよう注意を出す。ほかの値（`markdown` など）なら注意を出さずに起票しない。
起票先は PR のリポジトリ（`target_repo`）で、設定を読んだメインディレクトリのリモートと同じだと確かめられなければ起票を見送る。

起票の識別値は、元の PR 番号と、指摘の本文の全体（空白をまとめ、大文字小文字をそろえた値）をつないだ文字列の SHA-256 の先頭 12 字である。
Issue の本文の末尾に目印 `<!-- ndf:cross-review-leftover <識別値> -->` を置く。

### 決定と理由

| # | 決定 | 理由 | 採らなかった案 |
| ---: | --- | --- | --- |
| 1 | 範囲の起点の条件を、前回の収束結果を使い回す条件と分ける | 一度読んだ内容を読み直さない。使い回しまでゆるめると、重点や MVV を足した後の打ち直しが一度もレビューせずに収束を返す | 使い回しの条件もゆるめる |
| 2 | 変えた行は、前に全員が読んだ head との差分で数える。全差分に戻ったラウンドでもこの head があれば線引きする。行もパスも分からない指摘は進める | 直しと関係の無い指摘で止まらない。設計全体への重い指摘は直されずに収束させない | PR の差分の行すべてを変えた行にする（ほぼすべての指摘が進む）・行の分からない指摘を残す |
| 3 | 線引きは実装の PR だけに当てる | 設計の指摘は、変えていないセクションと変えたセクションの食い違いが中心である | 設計の PR にも当てる |
| 4 | MVV に反する `major` も、変えていない行なら直さずに残す。承認する人はリリース承認で記録のコメントと `decisions` を読む | 重複や冗長の指摘でラウンドが続かない。MVV の根拠の行の誤り（NDF が作る指摘）は常に進む | MVV に反する指摘は常に進める |
| 5 | 起票は、判定役か相手役が付けた指摘の種類が MVV の Value 6 の挙げるもの（`kinds.filed`）を含む指摘だけにする。`authz` だけの指摘は起票しない | 課題の一覧を膨らませず、必要な指摘は失わない。相手役に起票の種類を書かせると申告が増える向きに偏る | すべて起票する・分類のためだけに AI をもう 1 回起動する |
| 6 | 実装の PR の上限の既定を 4、設計の PR を 3 にする | 3 のままだと、全差分の 1 回の後に直しを確かめる回が 2 回しか残らない。実測では 4 ラウンド目を回した 30 件中 10 件がそこで収束し、4 ラウンド目の claude の費用は中央値で約 0.7 ドルだった | 3 のまま・5 以上（効き目を示す実測が無い） |
| 7 | 起票の記録を元の PR のコメントに置き、作成の前に識別値と時刻を書く | 状態の保存先が違っても同じコメントを読めるので、別の保存先で打ち直しても 2 件目を作らない。記録には Issue の URL でなく番号を書く（伏せ字が URL の所有者名を伏せると読み戻せないため） | 記録を状態ファイルだけに持つ |
| 8 | 起票の記録と Issue は、リポジトリの所有者・write 以上の権限を持つメンバーと共同作業者・実行しているアカウント・`issue_account_ids` のアカウントのものだけを使う。アカウントは login でなく ID で照らす | 公開のリポジトリで、第三者が目印を書いた Issue やコメントで起票を止められないようにする。手放された login は別のアカウントが取得できる | `author_association` だけで信用する・login で照らす |
| 9 | 伏せ字は指摘の本文の全文に先に当て、その結果から題を切り出す | 先に切り出すと、途中で切れた秘密が秘密の形に当たらず、伏せられないまま公開されうる | 切り出してから伏せる |
| 10 | 直さずに残した指摘の起票の URL は、最新の記録のコメントに加えて、より古い信頼できる記録のコメントからも引き継ぎ、状態ファイルの `issue_carried_urls` に残す | 古い状態ファイルからの公開や同時に走った実行が後から書くと、最新のコメントに URL が無いことがあり、同じ指摘の Issue を 2 件作る | 最新の記録のコメントだけから引き継ぐ |
| 11 | 起票の対象でなく照合だけをした指摘で Issue が無かったものは、`issue_checked` に本文と引き継いだ URL の組を書き、変わるまで照合し直さない。利用者が打った `report` は照合し直す | 公開のたびに同じ照会を繰り返さない。2026-11-28 の測定では、再公開 1 回あたり GitHub の呼び出し 2 回・約 0.8 秒が 0 回になった | 毎回照合する |

決定 1 の代償として、足した重点と新しい MVV の観点では前に読んだ行を見直さない。決定 2 の代償として、直しが影響する離れた行の `major` は残す側になる。
決定 4 の代償として、変えていない行の MVV 違反ではプランが `mvv_unresolved` で止まらず、人が見るのはリリース承認になる。

## データ・設定

状態ファイルの指摘の行に足した項目。無い行は今のとおり読む。

| キー | 中身 |
| --- | --- |
| `parked` | 直さずに残す指摘なら真 |
| `parked_on_line` | 残すと決めたときに照らした出し直しに行があったか。結果の `decisions` の理由に使う |
| `placed_round` | `path`・`line` を後のラウンドの出し直しの位置に置き換えたときの、そのラウンド。スレッドはこのラウンドの head に付ける |
| `off_diff` | `line` が PR の差分に載らないなら真。投稿はファイルの位置にする |
| `issue` | 起票した Issue の URL |
| `issue_error` | 起票に失敗した理由。起票できたか照合を終えたら消す |
| `issue_checked` | 照合だけの指摘に該当する Issue が無かったときの、本文と `issue_carried_urls` の組の値 |

状態ファイルの全体に足した項目。

| キー | 中身 |
| --- | --- |
| `target_repo` | head を確かめて PR を読めた起動が、ラウンドの無い状態に書く対象のリポジトリ。書き換えない |
| `issue_account_ids` | この状態ファイルで起票に使った GitHub のアカウント ID。Issue を作る前に保存する |
| `issue_record_id` | 起票の記録のコメントの番号 |
| `issue_carried_urls` | 前の実行の記録のコメントから引き継いだ、直さずに残した指摘の起票の URL |
| `issue_unrecorded` | 起票の記録へ書けなかった URL（識別値 → URL）。次の公開が書き直す |
| `issue_list_full` | Issue の一覧がページ数の上限 `github.list-pages` を超えたときの、その上限の値 |
| `issue_skipped` | 起票を見送った理由（未設定・起票先を確かめられない）。GitHub 以外の起票先を指定した場合は null |

結果 JSON（`cross-review.result.schema.json`）の `items` の `kind: finding` は、残した指摘に `disposition`（`issue` か `comment`）と `url` を持つ。
記録を書けなければ `url` は無い。

## 外部連携

起票と照合は GitHub の REST と GraphQL を使う。記録の公開 1 回で足す呼び出しは次のとおりで、起票の候補も `issue_unrecorded` も無ければどれも呼ばない。

| 呼び出し | 回数 |
| --- | --- |
| 起票の記録の読み取り | 1 回。`issue_record_id` が無いときは元の PR のコメントの一覧をページごとに読む |
| 引き継いだ URL と記録の URL が指す Issue の読み取り（GraphQL） | `github.graphql-batch` 件ずつ 1 回 |
| 起票の記録の書き込み | 作成の前に 1 回、結果を書くのに 1 回 |
| 作者の権限の読み取り | 実行のアカウントと `issue_account_ids` に無い `MEMBER`・`COLLABORATOR` の作者ごとに最大 1 回 |
| 識別値の検索・新しく作られた順の Issue の一覧 | 作成の結果が分からない候補があるときだけ。一覧は試みた時刻に達するまで、最大 `github.list-pages` ページ |
| Issue の作成 | 起票の記録に無いか、無いと確認できた候補ごとに最大 1 回 |

コメントの読み書きは、元の PR 番号の公開のロックの中で行う。PR を巻き直した後は、今の番号のロックに続けて元の番号のロックも取る。

## エラー処理

| 起きたこと | 扱い |
| --- | --- |
| 起票の記録・検索・一覧の読み取りに失敗した・Issue が無いと確認できない・検索の利用上限に当たった | 起票せず `issue_error` に理由を書き、記録のコメントに残す。次の公開か `ndf cross-review report` で打ち直す |
| 作成の後に記録へ結果を書けなかった | 打ち直しは、記録の試みた時刻以後に作られた Issue を検索と一覧で探し、2 件目を作らない |
| 一覧がページ数の上限を超えた | 確かめ終えられなかった候補を保留し、`issue_list_full` を残す。上限を上げるか、識別値の検索で見つかれば進む |
| 同じ保存先のまま `--repo` を別のリポジトリに変えた・保存済みのラウンドがあるのに `target_repo` が無い | `run` は相手役を起動する前に `precondition` で止まり、別の `--state-dir` を指定するよう案内する |

## 運用

**既知の限界。**

| 項目 | 内容 |
| --- | --- |
| 別のマシンや CI から同じ PR を同時に公開した | 公開のロックは 1 台のマシンの中だけに効くので、同じ指摘を 2 件起票しうる |
| `author_association` が当たらない bot が起票した後、別の保存先で別のアカウントが打ち直した | `issue_account_ids` は状態ファイルにしか無いので、bot の記録と Issue を信用できず、2 件起票しうる |
| 起票の記録のコメントを人が編集した | 試みた時刻がコメントの更新時刻から取られて後ろへ動き、作成済みの Issue を見落として 2 件目を作りうる。利用者はこのコメントを編集しない |
| 読んでいない相手役を足したラウンド | 範囲は全差分に戻るが線引きは当たるので、足した相手役が挙げた変えていない行の `major` は直さずに残る |
| 起票される件数とラウンド数の減り方 | 判定役の分類の偏りは動かすまで分からない。リリース後の実行の記録で数える |

起票の再試行は、対象リポジトリの worktree の中で `ndf cross-review report --state-dir <D> --pr <N>` を打つ（メインディレクトリの起票の設定を読むため）。

## テスト観点

テストは `plugins/ndf/tests/domains/crossreview/` にある。

| 観点 | 縛るテスト |
| --- | --- |
| 比較基点が変わっても前の head からの差分を渡し、新しく PR の変更になったファイルを足し、取り込んだベースブランチの PR 外の変更を読ませない。比べられなければ全差分（受け入れ条件 1） | `test_crossreview_ranges.py` の `test_issue_3780_*`、`test_crossreview_scope.py` の `test_issue_3780_1_*` |
| 2 ラウンド目に変えていない行の `major` と `minor` だけなら収束し、進む指摘は修正される（受け入れ条件 2・5） | `test_crossreview_leftover.py` の `test_issue_3780_2_only_unchanged_majors_and_minors_in_round_two_converge`・`test_issue_3780_5_round_two_findings_that_proceed_are_fixed` |
| 線引きの規則（変えた行・保護の対象・戻った指摘・確認できなかった指摘・一度進んだ指摘）（受け入れ条件 5・I2） | `test_issue_3780_5_proceeds`・`test_issue_3780_5_every_protect_kind_proceeds_on_an_unchanged_line`・`test_issue_3780_returned_and_unconfirmed_findings_proceed`・`test_a_finding_that_once_proceeded_keeps_proceeding` |
| 必ず人の承認が要る操作の指摘に `parked` が付かず、起票されない（I4） | `test_issue_3780_5_redline_*` |
| 設計の PR・比較基点の変化でファイルを足したラウンド・変えた行を読めないラウンドは線引きしない（受け入れ条件 4） | `test_issue_3780_a_design_pr_is_not_sorted`・`test_issue_3780_a_base_change_that_adds_files_is_not_sorted`・`test_issue_3780_unreadable_changed_lines_let_every_finding_proceed` |
| `--max-rounds` を省けば設計の PR は 3・ほかは 4、渡せばその値（受け入れ条件 3） | `test_crossreview_max_rounds.py` の `test_default_max_rounds_depends_on_the_purpose`・`test_passed_max_rounds_is_the_limit` |
| 残した指摘は欠けにならず、引き継がれず、URL が戻る（I1） | `test_crossreview_finish.py` の `test_issue_3780_2_parked_findings_are_not_gaps`、`test_crossreview_prior.py` の `test_issue_3780_2_a_left_finding_is_not_carried_and_its_issue_comes_back` |
| 起票する種類（`authz` だけは起票しない）・1 回だけ起票し、失敗や結果の喪失の後の打ち直しで 2 件目を作らない（I3・I5） | `test_crossreview_leftover_issues.py` の `test_issue_3780_2_files_issue`・`test_issue_3780_2_files_once_and_writes_the_url_to_the_row`・`test_issue_3780_a_lost_result_does_not_create_a_second_issue`、`test_crossreview_report.py` の `test_issue_3780_2_report_files_once_after_a_failed_creation` |
| 目印を引用しただけの Issue を使わない・別の保存先や巻き直しの後でも URL を戻す（決定 8・10） | `test_issue_3780_matches_finding_needs_the_mark_and_the_url_outside_quotes`・`test_issue_3780_names_finding_ignores_a_quoted_mark`・`test_issue_3780_a_carried_url_of_the_pr_before_a_rewind_is_used_from_another_state`・`test_issue_3780_a_filed_url_is_carried_from_an_older_record` |
| `issues.primary` が `github` でなければ起票しない・対象のリポジトリの設定が要る | `test_issue_3780_2_nothing_is_filed_unless_the_primary_is_github`・`test_issue_3780_2_filing_needs_the_settings_of_the_target_repository` |
| `target_repo` が無いか違えば何も公開しない（I7） | `test_issue_3780_2_report_writes_nothing_without_a_matching_target`・`test_issue_3780_run_stops_before_the_review_when_the_repository_differs_from_the_saved_state` |
| 結果の `items` に `disposition` と `url` が載る | `test_issue_3780_2_results_carry_how_each_finding_was_left`・`test_issue_3780_2_run_results_point_a_left_finding_at_the_record` |

題の切り出しの長さの境目をまたぐ偽の秘密で、題にも本文にも断片が残らないこと（I6・決定 9）は、`test_crossreview_leftover_issues.py` の `test_a_secret_across_the_title_cut_does_not_reach_the_issue` が縛る。
手順書の文は文言を突き合わせるテストを書かず、ドキュメントレビューで見る。

## 関連リンク

- [issue #3780](https://github.com/devbasex/ai-plugins/issues/3780) — 要求と受け入れ条件
- [Pull Request #4802](https://github.com/devbasex/ai-plugins/pull/4802) — このスプリントの実装（単位の PR #4706・#4709・#4711・#4712・#4713・#4714・#4717・#4734 を含む）
- [cross-review-heavy-finding-verification.md](cross-review-heavy-finding-verification.md) — 判定役と指摘の種類
- [cross-review-review-scope.md](cross-review-review-scope.md) — 担当へ渡すレビュー範囲と、読んだファイル数の照合
- [cross-review-project-mvv.md](cross-review-project-mvv.md) — MVV に反する指摘と `mvv_unresolved`
- CodeRabbit のレビューのコマンド: https://docs.coderabbit.ai/reference/review-commands.md
- SonarQube の Clean as You Code: https://docs.sonarsource.com/sonarqube-server/10.7/core-concepts/clean-as-you-code/overview.md
- GitHub の PR の code scanning のアラート: https://docs.github.com/en/code-security/how-tos/manage-security-alerts/manage-code-scanning-alerts/triage-alerts-in-pull-requests
- Google の Code Review の標準: https://github.com/google/eng-practices/blob/master/review/reviewer/standard.md
