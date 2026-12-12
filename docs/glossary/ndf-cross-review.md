# 用語集: NDF の cross-review（`ndf-cross-review`）

この文書は `docs/glossary/glossary.json` から作る。手で直さない。索引は `docs/glossary.md` にある。

Pull Request のレビューを CLI へ委譲し、指摘の修正と検証を定めた回数と終了条件で行う機能の用語。指摘・反証・総評・修正担当・責了

| 語 | 識別子 | 意味 | 廃止した語 | 廃止した識別子 | SSOT |
| --- | --- | --- | --- | --- | --- |
| 指摘ファイル | — | レビューする者（`cross-review` の担当・`pr-review` の LLM か外部 AI）が書く、指摘の全件と総評のファイル | 指摘のファイル | — | `plugins/ndf/skills/development-workflow/references/glossary.md` |
| 判定役 | — | cross-review で、止める重さになった指摘について「主な流れで起きる」と「防御が無い」が事実かを確かめる読むだけの AI | — | — | `plugins/ndf/skills/cross-review/docs/01-state-and-review.md` |
| 直さずに残す指摘 | — | cross-review で、修正担当へ渡さず、次のラウンドを始める理由にも数えない指摘。Issue か PR の記録のコメントに残す | — | — | `plugins/ndf/skills/cross-review/docs/01-state-and-review.md` |
| 指摘 | `finding` | 担当が出した 1 件の主張（review_findings[] の 1 要素） | — | — | `docs/specifications/cross-review-evidence-based.md` |
| 反証条件 | — | 何が成り立てばその指摘を棄却できるか（falsification） | — | — | `docs/specifications/cross-review-evidence-based.md` |
| 検証手順 | — | 指摘を実行できる形で確かめる手順（suggested_check） | — | — | `docs/specifications/cross-review-evidence-based.md` |
| 反証 | — | 提案者以外の担当が、各指摘へ返す 1 つの値 | — | — | `docs/specifications/cross-review-evidence-based.md` |
| 指摘区分 | — | 1 件の指摘を分ける 6 つの分類（classification） | — | — | `docs/specifications/cross-review-evidence-based.md` |
| 集約方式 | — | 効果の測定で指摘を採る規則。single / majority / proposed / oracle の 4 つ | — | — | `docs/specifications/cross-review-evidence-based.md` |
| 代表指摘 | — | 統合した組で判定が読む 1 件。統合された側は merged_into を持つ | — | — | `docs/specifications/cross-review-evidence-based.md` |
| 新しい指摘 | — | 直前のラウンドの指摘と一致しない、そのラウンドの指摘。収束ループはこれが 0 件になるまで回す | — | — | `docs/specifications/cross-review-round-inputs.md` |
| 修正担当 | — | 指摘を直してコミットするサブエージェント（/ndf:fix を実行する） | 修正の担当 | — | `docs/specifications/cross-review-writes-to-conductor.md` |
| 投稿キュー | `post_queue` | 送る前に投稿を積み、上限か一時的な失敗で送れなければ残す仕組み（lib/post_queue.py。一時的な失敗は #1843）。スプリント 2c の後、項目は耐久の記録に置く | 投稿の待ち行列 | — | `docs/specifications/cross-review-writes-to-conductor.md` |
| 重複投稿 | — | 送ろうとした投稿と同じものとして、すでに Pull Request にある投稿 | 先客 | — | `docs/specifications/cross-review-writes-to-conductor.md` |
| 総評 | — | レビュー本体に書く文章（body）。差分の行に付けるコメントとは別に置く | — | — | `docs/specifications/cross-review-writes-to-conductor.md` |
| 総評だけの指摘 | — | 差分の行に付くスレッドを持たず、総評にだけ書かれた指摘（review_findings[] の posted_to が body のもの）。差分の外を指す指摘と、HTTP 422 で総評へ移した指摘がこれになる | — | — | `docs/specifications/cross-review-body-findings.md` |
| 決着 | — | 指摘が直した・見送った・却下したのどれかに振り分けられ、マージ（修正のラウンドの merge-fix か最終スイープの verify-sweep）が記録したこと。スレッドの指摘ではスレッドの解決も含む | — | — | `docs/specifications/cross-review-body-findings.md` |
| 決着の記録 | — | 状態ファイルの body_settlements[] の 1 要素。総評だけの指摘 1 件の振り分け（fixed / deferred / waived / separate_pr / rejected）と、記録したラウンドと経路（修正のラウンドの merge-fix か最終スイープの verify-sweep か）を持ち、追記だけで書き換えない | — | — | `docs/specifications/cross-review-body-findings.md` |
| 根拠の行の確かめ | — | Pull Request が足した MVV の根拠の行（指示と結果での呼び名は「根拠の記述」）について、書いたバージョンが承認済みの今のバージョンか、項目がそのバージョンにあるかを、ndf cross-review run が機械で確かめること。根拠の行の誤りには、指摘の判断「直さない」（skip）を選べない。判断で足すラウンドを使い切った場合は「承認ゲートで見る」（gate）を選べる。その場合は、確かめが済んでいないことを承認資料に残し、設計承認は人が行う | — | — | `plugins/ndf/skills/cross-review/SKILL.md` |
| MVV に反する指摘 | — | cross-review の指摘のうち、承認済みのプロジェクト MVV に反するもの（指摘の基準 5）。修正担当へ渡すかは「残す指摘の線引き」に従う（実装 PR の 2 ラウンド目以降は、変えた行を指さない major を修正担当へ渡さず記録に残すことがある）。必ず人の承認が必要な操作に当たるものも同じで、番号は MVV の記録と承認資料に残る。番号は 2 種類ある。P<番号> は承認済みのプロジェクト MVV の表の行で、MVV に反するかと同じく、承認済みの MVV があるときだけ判定する。C<番号> は NDF の共通原則の表の行で、プロジェクトの MVV には依らない。今は、相手役に番号の付け方を示すのが承認済みの MVV があるときだけなので、MVV の無いリポジトリでは C<番号> も付かない。その場合も、指摘の基準 2 が秘密・認証認可などの問題を指摘し、承認ゲートは MVV 判定で省かれないので、C<番号> の操作は人が承認ゲートで承認する。修正担当へ渡した指摘は、直すか理由を添えて見送るまで収束を止める | — | — | `plugins/ndf/skills/cross-review/docs/01-state-and-review.md` |
| コメントのスナップショット | — | cross-review が取る既存コメントの一覧。2 ラウンド目以降は取り直す | 既存コメントのスナップショット | — | `plugins/ndf/skills/development-workflow/references/glossary.md` |
| drive の状態 | `drive_state` | 収束ループの drive.py が Pull Request ごとに持つ状態ファイル（drive-pr<N>.json / drive-rf<ID>.json）。stage と init_vars を持つ。スプリント 2c の Q3・Q4 で耐久の記録へ移して廃止する | — | — | `docs/specifications/ndf-rebuild.md` |
| 指摘の基準 | — | 指摘として出してよいものを決める番号つきの条件。既定は 1 利用者が普通に使う経路の誤動作・2 レッドラインに触れるもの（外せない基準）・3 レビューの重点（設定があるときだけ）・4 実装を違えさせる設計の食い違い。レビューのプロファイルは 2・3 以外の番号を差し替える。当たるものが major 以上になる | — | — | `docs/specifications/cross-review-review-profile.md` |
| レビューの重点 | — | プロジェクトが .ndf/review.json で定義した、指摘の基準 3 に使う観点。設定が無ければ基準 3 は無い | — | — | `docs/specifications/ndf-repo-assumptions-check.md` |
| 見送りの返信 | — | 修正担当が minor / nit の指摘を直さずに閉じるときに書く返信。テンプレート（既定か、レビューのプロファイルの reply）の {inner} に見送りの種類の名前を入れて組む。既定のテンプレートは直す条件（使って困る場面が出たら直す）を定型文で書く | — | — | `docs/specifications/cross-review-review-profile.md` |
| 見送りの種類 | — | 見送りの返信の括弧に書く、指摘の基準に当たらない理由の分類（waive_kind）。既定は 5 分類で、レビューのプロファイルの waive_kinds が差し替える | — | — | `docs/specifications/cross-review-review-profile.md` |
| レビューのプロファイル | `review_profile` | プロジェクトが .ndf/review.json に書く、指摘の基準・書かないもの・見送りの種類・見送りの返信・自動レビュー観点の差し替えの組。version 2 では profile に 1 つ、version 3 では profiles に名前つきで複数を書き、PR ごとに 1 つが効く。書いたキーだけが既定を差し替える。version 3 の最上位の criteria・not_written は、どのプロファイルを選んでも（選ばなかったときは既定の組にも）足す。文中では「プロファイル」と略す | — | — | `docs/specifications/cross-review-review-profile.md` |
| プロファイルの選択 | — | PR の変更ファイルのパスから、その PR に効かせるレビューのプロファイルを 1 つ決めること。設定の profiles の先頭から見て、変更ファイルのどれかに paths が当たる最初のものを選び、paths を持たないものはどの PR にも当たる。選んだ名前を init の出力・レビューの状態ファイル・report の要約に残す | — | — | `docs/specifications/cross-review-review-profile.md` |
| 自動レビュー観点 | — | cross-review が変更ファイルの分類（自動カテゴリ）から選び、レビューの両スロットへ渡す観点の文。--focus と --extra-instructions-file の観点はこの後ろに足す | — | — | `docs/specifications/cross-review-review-profile.md` |
| 外せない基準 | — | 指摘の基準 2（秘密・認証認可・利用者のデータ・戻せない操作）。レビューのプロファイルがあっても消せず、番号 2 のまま出る | — | — | `docs/specifications/cross-review-review-profile.md` |
| 最終スイープ | — | 収束ループを抜けた後に /ndf:fix を通し、open thread を 0 にする工程 | — | — | `docs/specifications/cross-review-evidence-based.md` |
| 結果を変える引数 | `result_args` | cross-review・cross-refactoring の drive が `init` へ渡す引数のうち、保存先・出力だけを変えるものを除いた残り。完了の記録に残し、再実行で今回と比べる | — | — | `docs/specifications/cross-drive-rerun-pause-and-denials.md` |
| レビューの状態ファイル | — | cross-review が <worktree>/.cross_review/cross-review-pr<PR>-state.json に置く、ラウンドの履歴（rounds）と終わり方（final）の記録 | — | — | `docs/specifications/cross-review-reopen-and-hook-deadline.md` |
| 修正の記録 | — | 修正の工程が作る戻り値ファイル（fix-pr<PR>-result.json）を merge-fix がレビューの状態ファイルへ読み込んだもの。ホストが自分で直したときは state.py record-fix が同じ形で作る。修正必須のラウンドの次のラウンドを始める条件 | — | — | `docs/specifications/cross-review-reopen-and-hook-deadline.md` |
| ラウンドを足す | — | 終わった後に同じコマンドを実行し直し、延長ラウンドを 1 つ回すこと | — | — | `plugins/ndf/skills/cross-review/docs/03-rounds-and-tests.md` |
| 最終ステータス | `review_status` | cross-review の収束の終わり方を表す 1 語（approved / unverified / final の値 / unknown）。loop_drive.review_status が状態ファイルから決める | — | — | — |
| 回答ファイル | — | 駆動が止まりで示す items[0].result_file。止まりへの回答を書き、同じコマンドの再実行が読む。担当 CLI の結果ファイルとは別 | — | — | — |
| 席 | — | cross-review の 1 ラウンドの 2 つのレビュー担当のスロット。席の名前は相手役の名前で、claude の読むだけの起動で埋めた 2 つ目の席は claude-2 と呼ぶ | — | — | `docs/specifications/cross-assignee-reassignment-on-no-result.md` |
| 未解決のスレッド | — | Pull Request のレビュースレッドのうち、解決済みのマーカーが付いていないもの。`gh_parts.py pr-info --with threads` が返す | — | — | `docs/specifications/pr-review-steps-script.md` |
| 本来の判定 | `intent` | レビューの指摘から決めた event（APPROVE / REQUEST_CHANGES / COMMENT）。自分の Pull Request へ COMMENT で送っても結果に残し、収束や報告はこちらを読む | — | — | `docs/specifications/pr-review-steps-script.md` |
| レビューの文脈ファイル | — | `pr-review-steps.py collect` が書く、レビューの対象・差分の在りか・未解決のスレッド（位置と最初のコメントの本文）・指摘ファイルの書き方をまとめたファイル。外部 AI へのプロンプトはこれに観点と委譲の決まりを足して組む | — | — | `docs/specifications/pr-review-steps-script.md` |
| 仕様適合 | — | レビューの 1 つ目の観点。受け入れ条件・不変条件・対象範囲・テストが仕様を表すかを見る。満たさない指摘は指摘ファイルで `stage` の値 `spec` を持つ | — | — | `docs/specifications/pr-review-steps-script.md` |
| 一時的な失敗 | — | 送り直せば届く見込みのある投稿の失敗（HTTP 500・502・503・504、`(HTTP nnn)` の無い本文なしの応答、ネットワークの失敗）。上限とは別に見分け、投稿キューに残して後で流す（#1843） | — | — | — |
| 投稿待ち | — | 担当の結果は記録へ読み込んであり、投稿だけが投稿キューに残っている状態。結果なし（NO_RESULT）とは別である（#1843） | — | — | — |
| レビュー範囲 | — | そのラウンドで担当が見る差分。base と head の SHA の組と、その間の変更ファイル | — | — | `docs/specifications/cross-review-review-scope.md` |
| 読んだファイル数 | — | 担当が結果ファイルの read_files に書く、レビュー範囲のうち差分を読んだファイルの数。担当の自己申告 | — | — | `docs/specifications/cross-review-review-scope.md` |
| 範囲の検証 | — | 判定で、通した担当の読んだファイル数をレビュー範囲のファイル数と突き合わせ、半分に満たない・測れない担当の「通した」を収束に数えないこと | — | — | `docs/specifications/cross-review-review-scope.md` |
| 責了 | `signed_off` | cross-review の終わり方の 1 つ。最後のラウンドで修正が入り（修正が必須の major・CI の失敗・テストの失敗のどれかを直した）、修正の前の判定に critical が無いとき、修正担当が直して自己レビューを残し、関連するテストの失敗も中断も無ければ終える（手元で実行しなかったテストは CI で確かめる）。指摘が 0 件でも、CI かテストの失敗を直したラウンドは責了になる。レビュー済みと同じに扱う | — | — | `plugins/ndf/skills/cross-review/docs/03-rounds-and-tests.md` |
| 通常ラウンド | `normal` | cross-review のラウンドのうち、最初の起動から番号の順に回すもの。1 つの区分の中で --max-rounds まで回し、途中で止まった後の再開では残りを続けて回す。--max-rounds を省いたときの数は、プロジェクトの設定（`.ndf/review.json` の `limits.design_rounds`・`limits.code_rounds`）があればその値、無ければ既定（設計の PR は 5、ほかは 10）である。区分を渡さない起動は、区分名が記録されていないラウンドだけを数える | — | — | `plugins/ndf/skills/cross-review/docs/03-rounds-and-tests.md` |
| 延長ラウンド | `extension` | cross-review のラウンドのうち、通常ラウンドの後に 1 つずつ足すもの。終わった後の掛け直し、承認ゲートで変更を求められた後の掛け直し、通常ラウンドの残りが無い再開、延長ラウンドの途中で止まった後の再開、最後のラウンドで critical を直した後、指摘の判断を当てた後に再レビューが必要な場合（「直す」の指摘があるか、閉じていない指摘に「ラウンドを足す」がある場合と、判断の後に PR の head か比較元が変わった場合）に足す。予備延長枠の使い切りに「ラウンドを足す」（round）を記録しても、前回のレビュー結果を使える場合はラウンドを足さない。相手役は、通常ラウンドと同じ範囲の規則で、前に読まれたコミットからの差分を読む。回せる数はラウンドの区分ごとに 3 種類に分けて数える。指摘の判断で足したもの（延長の理由 decided。判断で足すラウンド）は判断で足すラウンドの上限まで、実害を確かめた指摘を直して読み直すもの（延長の理由 harm。実害を直すラウンド）は実害を直すラウンドの上限まで、ほかの理由のものは予備延長枠の大きさまでである | — | — | `plugins/ndf/skills/cross-review/docs/03-rounds-and-tests.md` |
| 関連するテスト | — | ラウンドで変わったファイルから機械が選んだ、手元で実行するテストのファイル | — | — | `plugins/ndf/skills/cross-review/docs/03-rounds-and-tests.md` |
| 予備延長枠 | `cross-review.extension-rounds` | cross-review の 1 つのラウンドの区分で、判断で足すラウンド（延長の理由 decided）と実害を直すラウンド（延長の理由 harm）を除く延長ラウンドを回せる数。基本の大きさ（既定は 15。プロジェクトの設定 `limits.extension_rounds` で変えられる）に、その PR の承認ゲートの変更要求の回数を足した数である（足すのは、既定の区分で数えるときだけ）。区分の中で数え、再開でも掛け直しでも戻らない。使い切った後は、呼び出した AI が指摘の判断で閉じるか、判断で足すラウンドの上限の内でラウンドを足す | — | — | `plugins/ndf/skills/cross-review/docs/03-rounds-and-tests.md` |
| ラウンドの区分 | `--round-pool` | cross-review が通常ラウンドと延長ラウンドを数える区切り。--round-pool で渡す名前で分け、渡さない起動は、区分名が記録されていないラウンドだけを数える。判定待ちのラウンドは、記録されている区分で再開する。工程の進行が工程から打つときは <工程の id>.g<世代>.r<戻し回数> を渡すので、工程が入り直す（変更要求・開き直し・読み手役の戻し）たびに新しい区分になり、通常ラウンドから数える。ラウンドの記録の pool に残り、pool を持たない記録は既定の区分に数える | — | — | `plugins/ndf/skills/cross-review/docs/03-rounds-and-tests.md` |
| 指摘の判断 | `ndf cross-review decide` | cross-review が止まったときに、呼び出した AI（レーンの conductor かオーガナイザー）が、停止結果に載る項目ごとに、ndf cross-review decide が返す選択肢（「直す」「直さない」「ラウンドを足す」「承認ゲートで見る」のうち、その項目で今選べるもの）から決めた記録。項目には、指摘のほか、テストの失敗（tests）や延長枠の使い切り（延長枠切れの欠けの名前と、最後の修正の未レビューの last_round）もある。停止結果に載る項目の名前と発生回（その欠けを開いたラウンドの番号）を指定して記録し、その組に当てる。PR の状態の保存先へ追記し、次の起動が指摘へ当てる | — | — | — |
| 判断で足すラウンドの上限 | `cross-review.decided-rounds` | 指摘の判断でラウンドを足せる数。ラウンドの区分（--round-pool）ごとに数え、予備延長枠とは別に数える。上限に達したラウンドの区分では、選択肢が残る項目は decide が返した選択肢で閉じる（決められなければ、テストの失敗は「直さない」、指摘は「承認ゲートで見る」を記録する）。延長枠切れと最後の修正の未レビューは、上限に達すると選択肢が無いため、判断を記録せず終了判定へ進む。critical の指摘は残りが 2 未満で上限に達したとみなす。実害を確かめた指摘にはこの上限を当てず、実害を直すラウンドの上限で数える | — | — | — |
| 実害を直すラウンドの上限 | `cross-review.harm-rounds` | cross-review で、実害を確かめた指摘（指摘の判断に --harm を付けたもの）を直すラウンドと、直った後を相手役が読み直すラウンドを足せる数。ラウンドの区分ごとに、判断で足すラウンドとも予備延長枠とも別に数える。実害の記録は、相手役の全員が、PR の現在の head でその記録を名指しし、実害が解消したか実害が無かったと確認した場合に閉じる。使い切っても閉じなければ、レビューを完了にせず incomplete で止める | — | — | — |
| 設計の不足 | `design_gap` | cross-review の修正担当が、承認済みの設計どおりでは直せない指摘をコードを変えずに返すときの見送りの区分。当たる設計の決定と足りない点を添える。レビューを止めない。conductor は、同じバージョンで直す不足を今の Issue の設計書に記録し、次のバージョンへ回す不足を別の Issue として起票して、設計をやり直す | — | — | — |
| 脅威の範囲 | `threat_scope` | プロジェクトがレビューで防ぐと決めた相手の範囲。.ndf/review.json の threat_scope に書き、相手役と修正担当へ渡す | — | — | — |
| PR の範囲 | — | cross-review を起動する者が --scope-file で渡す、その PR が担当する変更の範囲の文。相手役と修正担当へ渡す | — | — | — |
| 修正の入力 | — | 修正担当と、指摘の直しを頼まれた worker へ渡す、設計文書のパス・PR の範囲・脅威の範囲・直してよい範囲の一式。ndf cross-review brief が書く | — | — | — |
| ラウンドの静的解析 | — | cross-review がラウンドの修正の後に、設定の静的解析の suite を実行し、違反を同じラウンドで修正担当に直させること | — | — | — |
| 設計へ戻る | `design_return` | ユニットの PR で設計に関わる指摘（設計の不足か、保護の種類の付いた指摘）が新しく出たラウンドが 2 つ続き、止める条件に当たったときに、cross-review がレビューを止め、conductor が設計書への追記を設計の PR として通してから実装を再開すること。保護の種類だけによる最初の 2 ラウンドでは止めない | — | — | — |
| 何が起きるか | `effect` | cross-review の指摘の 3 つの軸の 1 つ。戻せない損失・安全の低下（loss）、誤った結果・食い違い・誤らせる文（wrong）、表現だけ（wording）のどれか | — | — | — |
| どこで起きるか | `where` | cross-review の指摘の 3 つの軸の 1 つ。主な流れ（main）、稀な場合・特定の環境（rare）、起きない（never）のどれか | — | — | — |
| すでにある防御 | `defenses` | cross-review の指摘の 3 つの軸の 1 つ。同じ経路に効く、すでにある防御の数（defenses）。0 が「無し」 | — | — | — |
| 主な流れ | — | 利用者が普通に使う経路。cross-review の指摘の基準 1 と同じ範囲 | — | — | — |
| 対象の種類 | `target` | cross-review の指摘が指すファイルの種類（コード・設計書・手順書）。指摘ごとにパスで決まり、マージを止めてよい条件を変える | — | — | — |
| 論点 | `topic` | cross-review で後へ回した指摘を、似た問題ごとにまとめる分け方。重さの表の一覧から相手役が選び、論点ごとに開いている Issue 1 件へ寄せる | — | — | — |
