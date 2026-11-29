# cross-review: 重い指摘が実際に起きるかを判定役が確かめ、成り立たないと分かった指摘だけを軽くする

## 概要

**cross-review は、相手役（codex・kiro）がそのラウンドで新しく出した `critical`・`major` を、読むだけの別の claude（判定役）に 1 回だけまとめて確かめさせる。**
判定役が差分と実装を読んで「起きる条件・経路・結果のどれかが成り立たない」と答えた指摘だけを `minor` へ下げる。
下げた指摘は修正担当へ渡らず、ラウンドの収束を止めない。資料が足りず判断できない指摘、回答が得られなかった指摘、
保護の対象（秘密・認証認可・利用者のデータ・戻せない操作・人の安全）の指摘、MVV に反する指摘、必ず人の承認が要る操作の指摘は下げない。

**例: 2 ラウンド目に、相手役が 1 文（`impact`）つきの `major` を 2 件出したラウンド。**

| 順 | 誰が | 何をする | 何が起きるか |
| ---: | --- | --- | --- |
| 1 | 相手役 | `r2-1`・`r2-2` を `major`・`impact` つき・`protect: []` で返す | どちらも 1 文があるので、登録の時点では `major` のまま |
| 2 | 駆動（`verify_decide.select`） | 判定役へ渡す指摘を選ぶ | 2 件とも渡す。判定役を 1 回だけ起動する |
| 3 | 判定役 | `r2-1` は `holds: true` と条件・経路・結果を、`r2-2` は `holds: false` と理由を返す | — |
| 4 | 駆動（`journal`） | 回答を行の `check` に書き、下げるかを決める | `r2-1` は `major` のまま修正担当へ。`r2-2` は `minor` になり、行に `check.lowered: true` と元の重要度が残る |
| 5 | 駆動（記録のコメント） | 未解決の行を表にする | `r2-2` の重要度の欄に元の重要度、理由の欄に定型文「判定役の確認で成り立たないと分かった」が出る。判定役が書いた理由は出さない |

`r2-2` だけのラウンドなら、修正担当を起動せずに収束する。

この文書は、その形に**なぜしたか**（背景・決定と理由・常に成り立つ条件・境界・テスト観点）を残す。手順と表の正は次にある。

| 何を | 正本 |
| --- | --- |
| 1 ラウンドの中の順序（判定役を起動する位置・判定待ちのラウンドの保存）、判定役へ渡す資料と出力の保存先、重要度が決まる 2 段階、下げない指摘の表、下げた扱いを抜ける出し直し | `cross-review` の [docs/01-state-and-review.md](../../plugins/ndf/skills/cross-review/docs/01-state-and-review.md) の「1 ラウンド」「指摘の基準」「重要度が決まる 2 段階」「状態ファイル」 |
| 判定役への指示の文・相手役の `protect` の指示の文・指摘の種類の一覧 | [contracts/data/review-criteria.json](../../plugins/ndf/contracts/data/review-criteria.json) の `verify`・`protect`・`kinds` |
| 渡す指摘の選び方・指示の組み立て・回答の読み方・下げるかの判断 | [verify_decide.py](../../plugins/ndf/src/ndf/domains/crossreview/verify_decide.py) の `select`・`instruction`・`read`・`lowers` |
| 判定役の起動と、否定の回答を採る前の読み取りの確かめ | [verify.py](../../plugins/ndf/src/ndf/domains/crossreview/verify.py) の `ask` |
| 保護の種類の足し方・下げた扱いを抜ける出し直しの規則 | [raised_decide.py](../../plugins/ndf/src/ndf/domains/crossreview/raised_decide.py)、[criteria_decide.py](../../plugins/ndf/src/ndf/domains/crossreview/criteria_decide.py) の `protect_kinds`・`track_kinds`・`protect_of`・`is_lowered` |
| 登録の時点の重要度（1 文の無い重い指摘を `minor` にする決まり） | [cross-review-impact-severity.md](cross-review-impact-severity.md) |

## 用語

「判定役」「相手役」「修正担当」「ジャーナル」の定義は用語集（[docs/glossary/ndf-cross-review.md](../glossary/ndf-cross-review.md)）が正である。この文書では次の語も使う。

| 語 | 意味 |
| --- | --- |
| 保護の種類 | `secret`・`authz`・`user_data`・`irreversible`・`safety` の 5 つ。秘密・認証認可・利用者のデータ・戻せない操作・人の安全に当たる |
| 指摘の種類 | 行の `protect` と、判定役の回答の `tracks` を合わせたもの。保護の種類に加えて `delivered`（利用者に届いた不具合）・`approval`（承認資料の正しさ）がある。#3780 の起票の判断もこの定義を使う |
| 保護の対象の指摘 | 指摘の種類に保護の種類を 1 つでも含む指摘 |
| 判定対象外の指摘 | 判定役へ渡さないと決めた指摘 |
| 確認できなかった指摘 | 判定役へ渡したのに有効な回答が無かった指摘（起動の失敗・読めない回答・不正な回答・`holds` が null） |

## 背景

#4014 で、相手役に `critical`・`major` ごとの 1 文（`impact`）を書かせ、1 文の無い重い指摘を下げる決まりを入れた。
しかし #4014 の後の集計では、相手役は重い指摘 851 件のすべてに 1 文を書いた。求められた欄は必ず埋まるので、1 文の有無で下げる決まりは一度も働かなかった。
根本原因は、下げる条件の材料を、指摘を書いた本人が出していたことにある。

そこで、指摘を書いた AI とは別の判定役に確かめさせる。指摘を挙げる役と確かめる役を分ける形は、Claude Code の Code Review
（複数のエージェントが挙げた指摘を、確認の手順がコードと突き合わせて除く）に倣った。違いは、誤った指摘を除かずに `minor` として記録に残すことである。

## 対象範囲

- **働く範囲**: `ndf cross-review run` を打つすべてのリポジトリとモード。設計の PR の指摘にも当たる。プロジェクトごとの設定と引数は無い
- **相手役の出力の変更**: 指摘の JSON に `protect` を 1 つ足しただけである。ほかの出力の形とコマンドの引数は変えていない
- **対象外**:
  - 登録の時点の重要度の決まり（[cross-review-impact-severity.md](cross-review-impact-severity.md)）
  - 中断で残った一時ディレクトリの回収と、保存した判定役の記録の片付け（下の「運用」）
  - 見送り済みの指摘との突き合わせ（`same_as`）と、見送りの理由が成り立たなくなったかの判断（`skip_broken`）。#2468 で扱う

## 仕様

### 常に成り立つ条件

| # | 条件 | 破れたときの扱い |
| --- | --- | --- |
| I1 | 判定役の確認で下げた行（`check.lowered` が真）の重要度は `minor` で、同じ内容の出し直しでは戻らない。例外は 3 つある。出し直しが保護の種類を示した場合（I4）、MVV の項目か必ず人の承認が要る操作を挙げた場合、行と違う内容（本文・`impact`・パス・見出し）の重い報告だった場合である | 出し直しで重い方を残す処理を、この行には当てない |
| I2 | 確認の結果が無い行の重要度は、判定役を置かない場合と同じである | 警告に載せる |
| I3 | 下げた行は、相手役が付けた元の重要度を持つ | テストが落ちる |
| I4 | 相手役か判定役が一度でも示した保護の種類は、行の `protect` に残り続ける。直した後の再発でも、次の実行への引き継ぎでも消えない。この行は判定役の確認を理由に下げない | 下げた後の出し直しで `protect` が付けば、重要度を元の値（最低 `major`）へ戻し、`check.lowered` を偽にする |
| I5 | 判定役の起動は 1 ラウンドに最大 1 回で、渡す指摘が無いラウンドでは起動しない | テストが落ちる |
| I6 | 公開する記録のコメントと警告には、判定役が書いた文（`condition`・`path`・`result`・`reason`・`tracks`・渡していない番号）を写さない | テストが落ちる |

### 重要度が決まる 2 段階

| 段階 | 決まり |
| --- | --- |
| 指摘を登録するとき | 1 文の無い `critical`・`major` を `minor` にする（`criteria_decide.effective_severity`。#4014 のまま） |
| 判定役が確かめた後 | 成り立たないと分かった指摘を `minor` にする。ただし、下の「下げない指摘」は下げない |

### 判定役へ渡す指摘と、下げない指摘

対象は、このラウンドで新しく出たか、直した後に戻った `critical`・`major` である。上の行から当てる。

| 指摘 | 判定役へ渡すか | `holds` が偽のときの重要度 |
| --- | --- | --- |
| 必ず人の承認が要る操作の指摘（`redline`）か、NDF が機械で作った指摘（`by: ndf`） | 渡さない | 変えない |
| 直した指摘が戻り、そのラウンドのどの出し直しにも `impact` が無い | 渡さない | 変えない |
| そのラウンドに、行と本文・`impact`・位置のどれかが違う重い報告がある | 渡さない | 変えない |
| そのラウンドの報告のどれかが `protect` を挙げた | 渡さない | 変えない |
| MVV に反する指摘（`mvv`）か、行が `protect` を持つ指摘 | ほかに渡す指摘があるとき、または呼び手が回答の指摘の種類を使うとき（#3780 の線引きで残る側の MVV の指摘があるとき）だけ渡す | 変えない |
| ほかの指摘 | 渡す | 回答の `tracks` に保護の種類か、表に無い値があれば変えない。`delivered`・`approval` だけか空なら `minor` |

MVV に反する指摘と必ず人の承認が要る操作の指摘を下げないことは、判定役の回答でなく、ジャーナルが行の `mvv`・`redline`・`by` を見て守る。

### 回答の読み方

判定役は最後の行に `{"verdicts": [{"id", "holds", "condition", "path", "result", "reason", "tracks"}]}` を 1 行の JSON で返す。

| 回答 | 扱い |
| --- | --- |
| `holds` が真で、`condition`・`path`・`result` がすべて空でない | 有効。起きると示せた |
| `holds` が偽で、`reason` が空でなく、`tracks` が配列 | 有効。成り立たないと分かった |
| `holds` が null | 判断できない。`check` を書かず、重要度を保ち、警告を出す。`tracks` は使う |
| 上のどれにも当たらない・同じ番号の回答が複数ある | 不正な回答。`check` を書かず、重要度を保ち、警告を出す。`tracks` にある保護の種類だけは行の `protect` に足す |
| 判定役の起動が失敗した・JSON を読めない・差分の読み取りを拒否された | どの指摘も下げず、警告に載せる。起動し直さない |
| 実装など資料でないファイルの読み取りを拒否された | `holds` が偽の回答をすべて採らない。`holds` が真の回答と `tracks` は使う |

**否定の回答は、指摘の一覧と差分の全部の行を `Read` で読んだ記録があるときだけ採る。** 判定役の出力は 1 歩ごとの行（stream-json）で受け、
読み取りの範囲を確かめる。`Read` は 1 回で約 25,000 トークンまでしか返さないため、大きいファイルは返った行の範囲を合わせて確かめる。

### 決定と理由

| # | 決定 | 理由 | 採らなかった案 |
| ---: | --- | --- | --- |
| 1 | 別の判定役を 1 ラウンドに 1 回起動し、成り立たないと分かった指摘を `minor` にする | 書いた本人の自己申告は、欄を増やしても必ず埋まる | 相手役に条件・経路・結果を分けて書かせる（同じく埋まる）・実装の引用を機械で照らす（引用が正しくても起きるかは分からない）・修正担当に任せる（起動した時点で費用とラウンドが増える） |
| 2 | 相手役の `protect` と判定役の `tracks` のどちらかが保護の種類を示せば下げない | 見落としの害が大きい指摘を、1 回の回答の誤りで失わない。MVV の Value 7 は、人を害する・秘密・利用者のデータ・戻せない操作の指摘を効率に寄与しなくても直すと定める | 判定役の分類だけで決める（`holds` と分類の誤りが同じ回答で起きると失う）・相手役の申告だけで決める（申告し忘れを拾えない）・`delivered`・`approval` も下げない（分類だけで修正へ回り続ける） |
| 3 | 確認できなかった指摘は下げず、起動し直さない | 利用上限や一時の失敗で、重い指摘がすべて修正されずに収束しないようにする | `minor` にする |
| 4 | 否定の回答には、指摘の一覧と差分の全部の行の読み取りを求める | 読んでいない箇所に発生条件があると、重い指摘が下がる | 指摘が指すファイルの差分だけを読ませる（呼び出し元など別のファイルの変更を読まずに否定しうる）・先頭の一部で足りるとする |
| 5 | 記録のコメントには元の重要度と定型の理由だけを出し、判定役が書いた理由は状態ファイルの `check.reason` に残す | 判定役の理由は未公開の情報を含みうる。伏せ字の対象は秘密の環境変数の値と既知の形式だけで、公開した情報は取り消せない | `check.reason` を表に出す |
| 6 | 判定役の標準出力と標準エラーは起動ごとに違う名前で新しく作り、前からあるファイルを置き換えない。起動ごとのディレクトリは一時ディレクトリにして、起動の関数の中で閉じる | 置き換えると、同じラウンドを起動し直したときに前の起動の記録が残らない。残ったものの回収には NDF が作ったと確かめる仕組みが要り、確かめが足りないと利用者のファイルを消しうる | 同じ名前で置き換える・残ったディレクトリを回収する |
| 7 | 行と違う内容の重い出し直しは、下げた扱いを解除して元の重要度へ戻す。そのラウンドに違う内容の報告か `protect` の報告がある指摘は判定役に渡さない | 指摘の照合キーは本文の先頭だけで決まり、同じキーで別の経路の不具合がありうる。行が持つ本文と位置は 1 件なので、その否定でほかの報告まで下げないため | 下げたままにする |
| 8 | 判定役を起動するラウンドは、起動の直前に相手役の結果を判定待ちのラウンド（`pending_review`）として保存する | 判定役の完了を待つ間に中断しても、打ち直しがレビューからやり直さないようにする | 判定の後にだけ保存する |

伏せ字は秘密を守る境界ではない。レビュー担当には差分を伏せ字なしで渡し、判定役も作業場所のファイルを伏せ字なしで読む（2026-11-28 に利用者が承認）。

## データ・設定

状態ファイル（`cross-review-pr<元の番号>-state.json`）の指摘の行（`findings[]`）に足した項目。無い行は今のとおり読む。

| キー | 型 | 中身 |
| --- | --- | --- |
| `protect` | 文字列の並び | 一度でも示された保護の種類。足した値は外さない |
| `check.holds` | 真偽値 | 有効な回答の `holds` |
| `check.condition`・`check.path`・`check.result` | 文字列 | 誰が何をするときに・どの記述とコードを通って・何が起きるか |
| `check.reason` | 文字列 | 成り立たないと判断した理由。公開しない |
| `check.tracks` | 文字列の並び | 判定役が付けた指摘の種類 |
| `check.lowered` | 真偽値 | この確認で重要度を下げたか。下げた件数はこの値で数え、`holds` では見分けない（`holds` が偽でも下げない行があるため） |
| `check.unlowered` | 真偽値 | 出し直しで下げた扱いを抜けたか（抜けた行だけ） |

- 直した指摘が戻ったときは `check` を外してもう一度確かめる。`protect` は外さない
- 記録のコメントに埋める未解決の指摘の一覧は `protect` を持ち、次の実行はこの値を引き継ぐ
- 判定役の出力は、状態の保存先に `round<n>-verify-<起動ごとの接尾辞>` で始まる名前で、実行者だけが読めるファイルとして残る。結果の行には起動の費用（`total_cost_usd`）も残る

## 運用

**既知の限界。**

| 項目 | 内容 |
| --- | --- |
| 判定役が正しい指摘を下げることがある | 保護の対象・MVV・承認の要る操作の指摘は下げない。ほかは、下げた行の元の重要度と理由を状態ファイルで読み直す |
| 相手役が `protect` を広く書く | 確認で下がらない指摘が増え、効き目が小さくなる |
| 判断できない回答の指摘の種類 | `holds` が null の回答は `check` を書かないので、その回答だけが示した `delivered`・`approval` は行に残らない |
| 本文の先頭が同じ複数の報告 | 1 つの行にまとまり、先の本文と位置だけが残る。必ず人の承認が要る操作の指摘に重なった別の不具合は、修正担当へ渡らない |
| 残った一時ディレクトリと判定役の記録 | 強制終了などで残った一時ディレクトリは OS の一時領域の掃除に任せる。判定役の記録は起動のたびに増え、状態の保存先と一緒に残る |
| Ctrl+C の伝わり方 | 判定役はメインスレッドで監視するので、割り込みでプロセスグループを停止する。相手役は別スレッドで監視するので、この停止は働かない |

**リリース後の確かめ（受け入れ条件 2）。** 10 回以上の実行の状態ファイルから、下げた行（`check.lowered` が真）を数え、全件を読んで実は重かったものを挙げる。
行の `protect` だけを理由に下げなかった件数と、判定役の起動の回数・費用・秒も併せて [#4363](https://github.com/devbasex/ai-plugins/issues/4363) に書く。
判定役にかかった費用が、下げたことで省けた修正担当と次のラウンドの費用を上回れば、渡す条件を絞るか、この仕組みをやめるかを #4363 で決め直す。

## テスト観点

テストは `plugins/ndf/tests/domains/crossreview/` にある。

| 観点 | 縛るテスト |
| --- | --- |
| 成り立たないと答えた `major` は `minor` になり、修正担当を起動せずに収束する。元の重要度が行に残る（受け入れ条件 1・3） | `test_crossreview_verify.py` の `test_issue_4363_3_run_converges_without_the_fixer_when_the_major_does_not_hold`、`test_crossreview_journal_checks.py` の `test_issue_4363_3_finding_that_does_not_hold_is_lowered_and_not_handed` |
| 示せたと答えた `major` は重要度が変わらず、修正担当へ渡る（受け入れ条件 4） | `test_issue_4363_4_run_hands_the_major_that_holds_to_the_fixer`、`test_issue_4363_4_finding_that_holds_keeps_its_severity` |
| MVV に反する指摘・承認の要る操作の指摘・保護の対象の指摘は下がらない（受け入れ条件 5・決定 2・I4） | `test_issue_4363_5_marked_finding_is_not_lowered_by_the_check`、`test_issue_4363_tracks_of_the_judge_stay_as_protect_kinds`、`test_issue_4363_lowers_nothing_else` |
| 渡す指摘の選び方と、渡す指摘が無いラウンドで起動しないこと（I5） | `test_issue_4363_select_passes_ordinary_findings_and_never_redline_or_ndf`、`test_issue_4363_select_passes_registered_findings_alone_only_for_their_tracks`、`test_issue_4363_run_does_not_launch_the_judge_without_a_finding_to_ask` |
| 回答の読み方（有効・null・不正・重複・表に無い種類・1 つの文字列の保護の種類） | `test_issue_4363_read_*` |
| 失敗と確認できなかった指摘で重要度が変わらず警告が載る（I2・決定 3） | `test_issue_4363_run_keeps_the_major_and_warns_when_the_judge_fails`、`test_issue_4363_unconfirmed_finding_keeps_its_severity`、`test_issue_4363_ask_failure_gives_no_answer_and_one_warning` |
| 否定の回答は全部の行を読んだ後だけ採る（決定 4） | `test_issue_4363_ask_takes_a_negative_answer_only_after_every_line_was_read`、`test_issue_4363_ask_does_not_take_a_negative_answer_without_reading_the_materials`、`test_issue_4363_ask_does_not_take_a_negative_answer_when_reading_the_implementation_is_denied` |
| 出し直しの扱い（同じ内容は下げたまま・違う内容と `protect` と MVV で抜ける・順によらない）（I1・決定 7） | `test_crossreview_journal_checks.py` の `test_issue_4363_lowered_finding_*`・`test_issue_4363_finding_with_a_different_or_protected_report_is_not_asked`・`test_issue_4363_revived_finding_is_checked_again_and_keeps_protect` |
| 記録のコメントに元の重要度と定型の理由だけが出る（I3・I6・決定 5） | `test_crossreview_report.py` の `test_issue_4363_a_lowered_finding_shows_the_raised_severity_and_only_the_fixed_reason`、`test_issue_4363_read_keeps_the_judges_free_text_out_of_the_public_comment` |
| 判定役の記録を起動ごとに残し、置き換えない。中断でも保存する（決定 6） | `test_issue_4363_ask_keeps_the_records_of_every_launch_and_replaces_nothing`、`test_issue_4363_ask_saves_the_output_when_the_launch_is_interrupted`、`test_issue_4363_recordable_output_keeps_only_the_result_and_the_tool_calls` |
| 判定待ちのラウンドから、相手役を起動し直さずに続ける（決定 8） | `test_issue_4363_run_resumes_from_the_judge_without_launching_the_reviewers_again`、`test_issue_4363_run_resumes_by_launching_only_the_seat_without_a_result` |

手順書の文は文言を突き合わせるテストを書かず、ドキュメントレビューで見る。受け入れ条件 2（下げすぎていないか）はリリース後の確かめで見る。

## 関連リンク

- [issue #4363](https://github.com/devbasex/ai-plugins/issues/4363) — 要求と受け入れ条件
- [Pull Request #4802](https://github.com/devbasex/ai-plugins/pull/4802) — このスプリントの実装（単位の PR #4647・#4648・#4649・#4650・#4665 を含む）
- [cross-review-impact-severity.md](cross-review-impact-severity.md) — 登録の時点の重要度（1 文の無い重い指摘を下げる）
- [cross-review-later-rounds-and-leftovers.md](cross-review-later-rounds-and-leftovers.md) — 2 ラウンド目以降の範囲と、直さずに残す指摘（判定役の指摘の種類を使う）
- [cross-review-project-mvv.md](cross-review-project-mvv.md) — MVV に反する指摘の重要度の固定と、人の承認を待つ指摘
- Claude Code の Code Review: https://code.claude.com/docs/en/code-review.md
- Conventional Comments: https://conventionalcomments.org/
