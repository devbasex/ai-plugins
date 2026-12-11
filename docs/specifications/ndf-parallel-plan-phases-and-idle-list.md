# 並列の計画のフェーズ: スプリントの行を 7 つのフェーズに分け、実装の手前で待たせ、空いたスロットへ別の Issue の設計を流す

## 概要

**並列の計画のスプリントの行は、工程を 7 つのフェーズ（設計・実装・リリース・確定仕様化・検証・振り返り・棚卸し）に分けて流れる。フェーズごとに、ほかのレーンの行と同時に入ってよいかの規則（排他）と、同じ行の中の順序がある。** レーンの `after` は実装のフェーズを始める条件になった。そのため、`issues/` しか触らない設計は、実装が重なる後ろのレーンでもすぐに始まる。実装の手前で待つ間に空いたマシンのスロットへは、耐久ワークフローが「空いた時間にやることの一覧」の先頭の Issue を新しいレーンとして足し、その設計を流す。

例: レーン B（`after: [A]`）のスプリントの行は、A の行が実行中でも始まり、要求から設計承認ゲートまでを流す。最初の実装の工程の手前で `ndf progress next` が待ちを返し、conductor は応答を終える。オーガナイザーには `ndf lanes wait` が知らせ `lane_held` を返す。空きが 1 以上あれば、耐久ワークフローは一覧の先頭の #N をレーン `iN` として計画へ足す。A の行が終わると、耐久ワークフローが B の conductor を同じ席のまま起動し直す。`next` は、待つ間に基のブランチで変わったファイルのうち B の `touches` に当たるものを示し、conductor が確かめてから実装を始める。

並列の計画の全体は [ndf-parallel-organizer.md](ndf-parallel-organizer.md) が、レーン数の上限と起動の許可は [ndf-parallel-machine-plan-limit.md](ndf-parallel-machine-plan-limit.md) が、オーガナイザーの手順は [`parallel.md`](../../plugins/ndf/skills/development-workflow/references/parallel.md) の「7 つのフェーズ」「空いた時間にやること」が正である。

## 用語

この文書の語（フェーズ・フェーズの排他・フェーズの順序・フェーズの待ち・担い手・設計のフェーズ・実装のフェーズ・実装の待ち・空いた時間にやることの一覧・割り当て）の定義は、用語集（[docs/glossary.md](../glossary.md)）の「NDF の並列の計画（`ndf-parallel`）」が正である。この文書はその SSOT を持つ。計画・レーン・行・ラッパー・耐久ワークフロー・スロットと席・回答の後の next も同じ用語集にある。

この文書では、次の語を次の意味で使う。

| 語 | 意味 |
| --- | --- |
| 占有 | 行があるフェーズにいること。最後の `row_entered` がそのフェーズで、その後に `row_held` を持たない実行中の行がそのフェーズを占める |
| 待ちの行 | 最後の `row_held` の後に、待ったどのフェーズにも入っていない実行中の行（`LaneRow.holding`） |
| 登録 | 確定仕様化に入る前に行が書く、書く確定仕様のパスか glob（`--spec-paths`） |
| 変わったファイル（`drift`） | 実装の待ちの間に基のブランチで変わったファイルのうち、行の触る場所（設計の記録、無ければレーンの `touches`）に当たるもの |
| 作り直し | `ndf lanes idle refresh` が GitHub と基のブランチを読んで一覧を書き直すこと。読まずに前の一覧を返すことを使い回しと呼ぶ |
| I13 | 触る場所の検査。前後の鎖（行の並びと `after`）の無い同じリポジトリの別のレーンの行どうしで、`touches` が重なる書き込みを断る |
| I19 | 同じ課題を 2 つの終わっていないレーンに置く書き込みを断る規則 |

パスは、ことわりが無ければ `plugins/ndf/` からの相対である。

## 背景

11.0.58 までは、並列の計画がスプリントの行を要求からリリースの後の棚卸しまで 1 かたまりで扱っていた（[#4050](https://github.com/devbasex/ai-plugins/issues/4050)）。レーンの `after` は行を始める条件だったので、`issues/` しか触らない設計まで、実装が重なるだけで後ろへ回った。待つ間のスロットは遊び、空いた時間にやることはオーガナイザーが引継ぎ文書に手で書いていた。その設計の約束の欠け（停止と割り当ての順・一覧の書き手・作り直しの頻度・起動し直しの数え方・手順書の範囲）は [#4088](https://github.com/devbasex/ai-plugins/issues/4088) が挙げた。判断の基準は利用者の全体の設計方針（[#4069](https://github.com/devbasex/ai-plugins/issues/4069) の原文。決められた範囲の資源を使い切り、処理待ちを作らない）である。

設計の主な判断と理由は次のとおりである。番号は他の文書から参照される決定の番号である。

| 判断 | 理由 |
| --- | --- |
| 単位を 7 つのフェーズにし、計画の設定の形は変えない（決定 1） | 触る共有のものが違う工程どうしを待たせない。工程ごとやフェーズごとの `touches`・`after` を足すと、空のまま置く設定が全計画に増える |
| 待ちの判定は `ndf progress next` の `Env` のインターフェースに置く（決定 2） | 計画はスプリントの工程を見られない。耐久ワークフローの 60 秒の読み直しでは、その間に実装の工程が始まる |
| 待ちは行の新しい状態でなく事象 `row_held` で表し、解けたことは `row_entered` で読む（決定 3） | I13・I19・`after_met`・行の終わり・中止の判定が「実行中」を前提に書かれている。`row_resumed` で解くと、記録の後に conductor が落ちた行が起動し直しの候補から外れる |
| 待ちを解く条件は今の `after` のまま（先の行の完了か中止）（決定 5） | 先のレーンのリリース承認で変更要求が返ると、同じファイルを直し直す。マージを待つには新しい事象が要る |
| 待つ間の変化は示すだけで、直すかは conductor が決める（決定 6） | `touches` はディレクトリの単位で広く、自動でやり直すと人の承認が増える |
| 一覧は計画のステートマシンに持ち、並びは決まった規則で作る（決定 7） | 割り当ての書き込みと同じトランザクションに入れる（I6）。LLM や棚卸しの順位で並べると、作り直しのたびに揺れる |
| 割り当ては耐久ワークフローが行い、実装の重なりは保守的な `after` で守る（決定 8） | オーガナイザーが質問に答えている間もスロットを遊ばせない。耐久ワークフローは LLM を呼ばないので、`touches` を見込めない |
| 開発ループの行は `after` を行を始める条件のままにする（決定 10） | ループは棚卸しで次のスプリントを選ぶので、課題と `after` の対応を行の開始の時点で引けない |
| I13 の辺は実装の開始で切り替える（決定 14） | 行の開始で切り替えると、実装を始めた 2 本の後から `after` と重なる `touches` を足したときに重なりを見逃す |
| 待つ行は席を返さず、待ちを出る起動し直しだけを上限の判定に通す（決定 15。#5151 で改めた） | 席を返す仕組みは cross-review のたびに重い穴が出たので [#4091](https://github.com/devbasex/ai-plugins/issues/4091) へ分けた。待つ行は待機レーンとして上限の数から外すので（[ndf-parallel-machine-plan-limit.md](ndf-parallel-machine-plan-limit.md) の「待機レーンの判定と数え方」）、起動し直しが自分の席を数えて永久に待つことは無い。一方、待機を出る手を通さないと、待機レーンが一斉に戻って上限を超える |
| 排他の規則は 4 種類に絞り、フェーズの表にデータで持つ（決定 16） | 入る・待つの形はどのフェーズも同じで、フェーズごとに事象を分けると占有の数え方と表示が増える |
| 順序は排他と別に `requires` で持つ（決定 17） | 確定仕様化が登録の重なりで待つ間も、順序の上で後ろに無い検証を止めない |
| 確定仕様化は入る前に書くパスを登録させる（決定 18） | 確定仕様のファイルが重ならなければ並行で進める。マージの衝突で見ると、後からの検出になる |
| クリーンアップはフェーズを持たず、マージの直後に置く。確定仕様化の位置は変えない（決定 19） | 本番の承認を取るリポジトリでは、スプリントの PR はデプロイでマージする（デプロイの `release-merge`。[ndf-production-merge-approval.md](ndf-production-merge-approval.md)）。確定仕様化をデプロイの後ろへ移すことは [#4881](https://github.com/devbasex/ai-plugins/issues/4881) へ分けた |
| 文脈の依存と担い手は値だけを持ち、切り離す仕組みは作らない（決定 20・21） | 承認の待ちを越える流し方（[#4210](https://github.com/devbasex/ai-plugins/issues/4210)）と、検証と棚卸しの委譲（[#4211](https://github.com/devbasex/ai-plugins/issues/4211)）は、穴が続いたので分け、どちらも「やらない」として閉じた |
| 工程「計画」の境は工程の定義の `phase` に従う（決定 22） | 共有の定義 `plan.json` を `design` へ変えると、`operation`・`documentation` の計画が `after` を待たずに流れる |
| 一覧の書き手は環境変数のマーカーから「オーガナイザーでない」ものを先に見て決める（決定 23） | 耐久ワークフローはオーガナイザーの環境のまま起動するので、マーカーを持たないと耐久ワークフローの経路からオーガナイザーとして書ける |
| 作り直しは、計画に変化が無く決まった秒を越えていなければ使い回す（決定 24） | `wait` の時間切れのたびに GitHub を読むと、二次レート制限（[#4016](https://github.com/devbasex/ai-plugins/issues/4016)）に近づく。条件付きリクエストでは呼び出しの回数が減らない |
| 全行が終わった後も、終わったレーンを止める手を割り当てより先に打つ（決定 26） | 上限 1 で最後の行を終えたラッパーが動いたままだと、空きが 0 のまま眠り続ける |
| 設計文書の番号は既存の `issue_docs.design_issues` で読む（決定 27） | 同じ規則を 2 か所に持つと、課題に設計があるかの答えがコマンドごとに食い違う |

## 対象範囲

含む:

- 7 つのフェーズの表（排他・順序・文脈の依存・担い手）と、工程の定義の `phase`
- フェーズの境での入る・待つの判定と記録（`ndf progress next`・`work`・`wait`）
- 実装の待ち・待つ間に変わったファイルの確認・確定仕様化の登録と待ち
- 待ちの行の表示・知らせ・生死の判定・起動し直し
- 空いた時間にやることの一覧（`ndf lanes idle`）と、耐久ワークフローの割り当て
- スプリントの行の開始の判定と、I13 のグラフの辺の切り替え

含まない:

- 待つ行のラッパーを止めて席を返し、取り直すこと（#4091。中継を別のプラグインへ分ける設計 [#4171](https://github.com/devbasex/ai-plugins/issues/4171) まで保留）
- 承認ゲートの回答を待つ間に後ろの工程を流すこと（#4210）、検証と棚卸しの委譲（#4211）、背景の作業の待ちの知らせ（[#4070](https://github.com/devbasex/ai-plugins/issues/4070)）。どれも閉じた
- 文脈の再利用・待機・キャッシュを保つ処理（[#4071](https://github.com/devbasex/ai-plugins/issues/4071)）
- 確定仕様化をデプロイの後ろへ移すこと（#4881）

## 仕様

### 構成要素と責務

| 要素 | 責務 |
| --- | --- |
| フェーズの表（`contracts/workflow/phases.json`）と読み込み（`progress/definition.py` の `load_phases`、`progress/stages.py` の `PhaseDef`） | 7 つのフェーズの排他（`exclusion`）・順序（`requires`）・文脈の依存（`context`）・担い手（`carrier`）を持つ。`requires` の先と輪を読み込みで確かめる |
| 工程の候補（`progress/run_view.py` の `phase_candidates`・`phase_offered`・`phase_done`・`stage_ready`） | 順序を満たした未着手の工程を定義の並びの順に候補にする |
| フェーズの境（`run_view.py` の `choose_phase`・`peek_phase`・`phase_report`・`drift_report`） | 候補を前から見て、行がまだ入っていないフェーズの最初の工程なら `Env.hold` で確かめる。全候補が待てば `Env.hold_all` で待ちを 1 回書く |
| `Env` の欄（`progress/run.py` の `hold`・`hold_all`・`peek`・`review_drift`） | スプリントの進行がレーンを import せずに計画とつながる唯一の接点。既定は何もしない（計画の外のスプリント） |
| レーンへのつなぎ（`progress/gate/answering.py` の `lane_env`） | `Env` の欄を、レーンの関数（`enter_phase`・`hold_phases`・`peek_hold`・`review_drift`）につなぐ |
| フェーズの排他の判定（`progress/lane/rules.py` の `phase_wait`・`held_waits`・`implementation_wait`・`spec_overlaps`・`occupants`・`phase_of`） | 排他の規則から判定を引き、待つ先を返す |
| フェーズへの出入りの記録（`progress/lane/__init__.py` の `enter_phase`・`begin_implementation`・`hold_phases`・`peek_hold`・`review_drift`・`changed_since`・`touched_changes`） | 計画の排他の中で確かめて `row_entered` を書くか、待ちの候補を返す。全候補が待つときだけ `row_held` と `lane_held` を書く |
| 行の開始とグラフ（`rules.py` の `next_row`・`wakeable_lanes`・`_order_graph`） | スプリントの行は `after` を見ずに始める。I13 のグラフの辺を実装の開始で切り替える |
| 生死の判定（`progress/lane/liveness.py`） | 待ちの行を記録だけで `held` と判定し、止まりとして知らせない |
| 起動の手と割り当て（`progress/plan/run.py`・`run_decide.py`） | 待ちの解けた行を同じ席のまま起動し直す。空きのある読み直しで一覧の先頭をレーンとして足す |
| 一覧（`progress/plan/idle.py`、CLI は `progress/plan/cli.py` の `_cmd_idle`・`caller_actor`） | 一覧の作り直し・使い回し・調整・表示。書き手を環境変数のマーカーから決める |
| 知らせ（`progress/plan/wait_decide.py` の `NOTICE_KINDS`） | `lane_held`・`lane_row_ended` をオーガナイザーへの知らせにする |

依存の向き: スプリントの進行（`run.py`・`run_view.py`）は `Env` のインターフェースだけを持ち、`lane` を import しない。`gate/answering.py` が両者をつなぐ。

### 集約

| 集約 | 書き換えてよいもの | 持つもの |
| --- | --- | --- |
| 計画 | オーガナイザー（レーンの追加・`touches`・`after`・一覧の作り直しと調整）・耐久ワークフロー（一覧からのレーンの追加・完了・知らせ）・レーンの conductor（フェーズの待ちの知らせ） | レーンの定義・一覧の項目・リクエスト |
| レーン | レーンの conductor（行の始まり・フェーズへの出入り・待ち・再開のマーカー）・耐久ワークフロー（行の終わり）・オーガナイザー（回答） | 行と、行のフェーズの待ち（待つ先・待ち始めた基のコミット・時刻） |

スプリントの進行が上流、並列の計画が下流である。スプリントの進行は工程の区切りを `Env` で知らせるだけで、計画の語を持たない。

### 常に成り立つ条件

| # | 条件 |
| --- | --- |
| I1 | 実装の待ちの行は、レーンの `after` をすべて満たすまで実装のフェーズの工程を始めない |
| I2 | 1 つの行の、同じフェーズの並びを同じ登録で待つ `row_held` は、待ちが解けるまで書き足さない。待つ間に `--spec-paths` で登録を直したときだけ、新しい登録の待ちとして 1 件書く |
| I4 | 開発ループの行と、`after` を持たないレーンの行は、実装の手前で待たない |
| I5 | I13 と I19 の規則は変えない。スプリントの行のレーン全体を指す `after` の辺は、起点の末尾から設計中の行（未着手の行と、`gated` を持ちまだ実装の開始を記録していない実行中の行）へだけ引く。ほかの行へは、起点の終わった行からだけ引く |
| I6 | 一覧の項目は、計画のどの行（終わった行を含む）にも無い課題だけである。割り当てたレーンの追加と一覧から外すことは同じトランザクションで行う |
| I7 | 1 回の読み直しで割り当てるのは高々 1 本で、計画の行で始められるものと終わったレーンを止める手が先である。一覧が空でないうちと、最後の行の終わりの後に取得を始めた作り直しが済むまでは、計画を完了にしない |
| I9 | 実装の開始の記録（`row_entered`（`implement`））は 1 行に高々 1 件で、`after` の検査と同じ計画の排他の中で書く |
| I10 | 1 回の読み直しで 1 行に打つ続きの手（回答の後の next・待ちの起動し直し・中止）は高々 1 つである。続きの手は行を始めた起動の席のまま起動する。待機レーン（フェーズの待ちか承認ゲートの回答待ちを持つレーン）の回答の後の next と待ちの起動し直しは待機を出る手で、起動の許可（待機レーンを除いた稼働中の数に 1 を足して上限以内）を通り、通ったら待機を出た記録（`standby_left`）を書いてから打つ。待機レーンでない行の続きの手（承認ゲートでない質問への回答の後の next など）と中止は、待機の予約を書かない（`run_decide._launches`）。登録簿に席があれば上限の判定を通さず、席が無ければ席を書き直す起動として上限の判定を通る（[ndf-parallel-machine-plan-limit.md](ndf-parallel-machine-plan-limit.md) の「待機を出る手」） |
| I14 | フェーズを占めるのは、最後の `row_entered` のフェーズにいて、その後に `row_held` を持たない実行中の行だけである。待ちの行はどのフェーズも占めない |
| I15 | 確定仕様化にいる同じリポジトリの 2 本の行の登録は `touch_hit` で重ならない。登録の無い行は確定仕様化に入らない |
| I16 | 行は、フェーズの最初の工程を始める前に、そのフェーズの `row_entered` を 1 件だけ書く。フェーズを持たない工程（クリーンアップ）は書かない。表に無い `phase` の工程の定義と、`requires` が輪を作る表は読み込みで断る |
| I17 | 行の中で動く工程は高々 1 つで、`requires` を満たすまで始めない。承認ゲートの回答を待つ間は別の工程を始めない |
| I18 | 一覧の事象（`idle_listed`・`idle_adjusted`）の書き手はオーガナイザーだけである |
| I20 | `refresh` は、最後の `idle_listed` の後に調整のほかの事象が無く、渡されたマイルストーンを前の一覧ですべて読んでおり、取得の始まりから決まった秒を越えていないときだけ前の一覧を使い回す。そのときは GitHub と基のブランチを読まず、`idle_listed` も書かない |

番号は設計の記録の番号のまま残している。I3・I8・I11 は #4091 へ分けた。

### 7 つのフェーズと排他

| フェーズ（`id`） | 工程 | 触る共有のもの | 排他（`exclusion`） | 待ちが解ける時点 |
| --- | --- | --- | --- | --- |
| 設計（`design`） | 要求と受け入れ条件・作業場所の用意・設計・詳細設計・素材の収集・計画（`standard`・`legacy-refactor`）・ドキュメント再構成・ドキュメントレビュー | その課題の文書と設計 Pull Request | `none`（同じ課題を 2 つのレーンに置くことは I19 が断る） | 待たない |
| 実装（`implement`） | 計画（`operation`・`documentation`）・実装・リファクタリング・コードレビュー・完了判定・Pull Request | コード（`touches`）・テストのスロット | `after_touches`（レーンの `after` を満たす） | `after` をすべて満たした後の読み直し |
| リリース（`release`） | デプロイ（リリース承認ゲート） | リポジトリのバージョン | `organizer_batch`（行は待たず、オーガナイザーが届いたリリースのリクエストを 1 本にまとめる） | 待たない |
| 確定仕様化（`spec`） | 確定仕様化 | 確定仕様の該当ファイル | `registered_paths`（登録が、同じリポジトリで確定仕様化を占めるほかの行の登録と重なれば待つ） | 重なる行が確定仕様化を出た後の読み直し |
| 検証（`verify`） | 体裁レビュー・リリース後テスト | 利用者の環境に入ったバージョン・本物のアカウント | `none` | 待たない |
| 振り返り（`retrospective`） | 振り返り | Issue・Pull Request のコメントと新しい起票 | `none` | 待たない |
| 棚卸し（`backlog`） | 棚卸し | Issue の本文・マイルストーン・着手の順位 | `none` | 待たない |

- クリーンアップはフェーズを持たない（工程の定義に `phase` が無い）。工程の並び（`contracts/workflow/modes/*.json`）は変えておらず、どのモードでもデプロイの直後にある。そこがマージの直後に当たる
- 工程「計画」の定義は 2 つある。`standard`・`legacy-refactor` は `plan-design.json`（`design`）、`operation`・`documentation` は `plan.json`（`implement`）を使う。実装のフェーズの境は工程の名前でなく「行がまだ入っていない `implement` の工程のうち最初のもの」なので、`standard` では工程「実装」、`operation`・`documentation` では工程「計画」の手前になる
- 計画の外のスプリント（`--parent` 無し）は `Env.hold` が何もしないので、どのフェーズにも待たずに入る
- 検証の「環境ごとに 1 本」と棚卸しの「リポジトリで 1 本ずつ」は機械で守らない（決定 21）

### フェーズの順序と、工程の候補

| フェーズ | `requires`（先に終わっている必要があるフェーズ） |
| --- | --- |
| 設計 | なし |
| 実装 | 設計 |
| リリース | 実装 |
| 確定仕様化 | 実装 |
| 検証 | リリース |
| 振り返り | 検証 |
| 棚卸し | 振り返り・確定仕様化 |

「フェーズが終わった」は、そのフェーズの工程がすべて終わった（完了・無効・中止）ことである。モードに工程の無いフェーズ（`legacy-refactor`・`light` の確定仕様化、`light` の検証と振り返り）は終わったとみなす。

`ndf progress next` が次の 1 手を決める順は次のとおりである。

1. 失敗した工程か動いている工程（承認ゲートの回答の待ちを含む）があり、その工程が依存する前の工程がすべて終わっていれば、それを返す
2. 無ければ、未着手の工程を定義の並びの順に見て、フェーズの `requires` がすべて終わり、同じフェーズの前の工程が終わっているものを候補にする
3. フェーズを持たない工程（クリーンアップ）は、前の工程がすべて終わっているときだけ単独で候補にし、そこで候補を止める。デプロイのマージと確定仕様化が入力に取る worktree とブランチを片付けるので、前の工程が待つ間に始めると戻せない
4. 候補を前から順に見て、フェーズの境の工程は `Env.hold` で確かめ、入れる最初の工程を始める

そのため、確定仕様化が登録の重なりで待つ間は、順序の許す検証を先に流す。検証が動いている間は検証が返り、確定仕様化は候補に戻らない。

フェーズの表を持たない旧形式のスナップショット（#4050 の前に作ったスプリント）は、移行せず今の並びのまま流す。定義の並びで最初の終わっていない工程を返し、`Env.hold` を呼ばない。工程の `phase` に残る `close` も、旧形式では定義の誤りにしない。

### フェーズの境の判定と記録

フェーズの境は、候補の工程が `phase` を持ち、行がそのフェーズの工程をまだ 1 つも始めていないときである（`at_phase_border`）。同じフェーズの 2 つ目以降の工程とクリーンアップでは `Env.hold` を呼ばない。

```mermaid
flowchart TD
  N["ndf progress next / work"] --> C{"候補はフェーズの境か"}
  C -- "いいえ" --> S["工程を始める"]
  C -- "はい" --> H["Env.hold（lane.enter_phase）"]
  H -- "計画の外（None）・enter" --> S
  H -- "review" --> R["drift の確認を返す（工程を始めない）"]
  H -- "register" --> G["次の候補へ。全候補の後で登録の求めを返す"]
  H -- "held（書かない）" --> X["次の候補へ"]
  X -- "全候補が held" --> A["Env.hold_all（lane.hold_phases）<br>row_held と lane_held を 1 回で書く"]
  A -- "確かめ直すと空いた（retry）" --> H2["その工程の Env.hold を 1 回だけ呼び直す"]
  A --> W["待ちを返す（next を持たない）"]
```

`Env.hold` の結果ごとの扱い:

| 結果 | 意味 | 扱い |
| --- | --- | --- |
| None | 計画の外のスプリント | 工程をそのまま始める |
| `enter` | `row_entered` を書いた | 工程を始める。実装で待った行は `metrics.drift` に変わったファイルを載せる（空も載せる。待たなかった行は載せない） |
| `review` | 実装の開始を記録し、変わったファイルが空でないか読めない | 工程を始めず、ほかの候補へも進まずに確認の結果を返す |
| `register` | 確定仕様化の登録が無い | 待ちを書かずに次の候補を見て、全候補が入れなければ登録の求めを返す |
| `held` | 待つ先がある（まだ書いていない） | 次の候補を見る。全候補が待てば `Env.hold_all` で待ちを書く |
| `ended` | 行が終わっている（取得の間に中止された行を含む） | `stopped`・`precondition` |
| `failed` | 基のブランチを取得できない | `stopped`・`work_stopped` |

`none`・`organizer_batch` のフェーズも、計画の排他を取って `row_entered` を書く（表示と占有の終わりのため）。`hold_phases` は排他の中で待つ先を求め直し、空いた候補があれば `retry` を返す。今すぐ入れる行がいったん応答を終え、次の読み直しで起動し直される遠回りを避けるためである。

`ndf progress work` の続けての流しも、境で工程を始めない結果に着けば止まる。`ndf progress wait` と、`next` の手の組み立ては `Env.peek`（`peek_hold`）で DB だけを読み、待ちの行なら同じ待ちの形（`next` 無し）を、確認待ちなら確認の形を返す。

### 実装の待ちと、待つ間に変わったファイル

`begin_implementation` は、Git を読むのを要る場合だけに絞り、Git の読み取りを計画の排他の外に置く。

1. 排他の外で行とレーンを DB から読み、`implementation_wait`（レーンの `after` のうち満たしていない値と、触る場所の待ち）を求める
2. 待ちの行で待つ先が残るなら、Git を読まずに今の待ちを返す。待ったことが無く待つ先も無いなら、Git を読まずに 3 へ進む（`after` が空の行も、すべて満たした行も、`Git.remote()` を含めて Git を 1 回も打たない）
3. 新しく待つ行と、待ちが解けた行だけが、排他の外で `Git.fetch_branch`（宛先を明示した refspec `+refs/heads/<基>:refs/remotes/<リモート>/<基>`）と `rev-parse` を打つ。解けた行は、最初の実装の待ちの `base_sha` から今のコミットまでの差分（`changed_since`）も読む
4. 計画の排他（`lock_plan`）を取って最新の計画とレーンを読み直し、行が実行中かを確かめて、`implementation_wait` を求め直す。排他の中では Git を読まない
5. 待つ先があれば書かずに待ちの候補（`HoldItem`。`ref`・`base_sha` 付き）を返す。待つ先が無ければ `row_entered`（`implement`）を `checked_write` で書く。解けた行は、最新の `touches` に当たる変わったファイル（`touched_changes`）を `drift` に、`drift` が空でないか null なら `review: true` を載せる
6. 排他の外の判定と中の判定が違い、要る Git を読んでいなかったときは、書かずに 1 回だけ初めからやり直す。2 回目も同じなら `stopped`・`precondition` で止まる

基のブランチはブランチ戦略の設定から、リモートは `.ndf/worktree.json` の `remote`（`Git.remote()`）から読み、`origin` を決め打ちしない（`lane.base_ref_of`）。

`review` が真の行は、conductor が `ndf progress next <ID> --drift-reviewed <理由>` で判断を記録する（`row_drift_reviewed`）までは実装の工程を始めない。実行し直しても起動し直されても、記録の `review` から同じ確認の結果を返す。前提が変わったと conductor が判断したら、行を中止して同じ課題の行を `--carry` で足し、設計のフェーズから流し直す（設計承認ゲートを通し直す）。

計画の排他を取るほかの書き込み（`lanes set`・`lane add`・`row add`・割り当て）は、`row_entered`（`implement`）の前に入れば待ちを生み、後に入れば実装を始めた行を含むグラフで I13 の検査を受ける。

### 確定仕様化の登録と待ち

確定仕様化の境に着いた行の最初の `next` は、記録を書かずに登録を求める結果を返す。conductor は設計文書から書く確定仕様のパスを決め、`ndf progress next <ID> --spec-paths <パス>...` で登録する（`plan-to-spec` の手順の最初の読む作業）。確定仕様にすることが無い行は `--spec-paths none` で重なりを見ずに入る。

- 重なりは、同じリポジトリの別のレーンで確定仕様化を占める行の登録と `touch_hit` で比べる（glob と具体のパスも重なる）。開発ループの行は数えない
- 登録は `row_entered` か `row_held` に残り、待ちから起動し直した `next`（`--spec-paths` 無し）は保存済みの登録で入る
- 待つ間に `--spec-paths` で登録を直すと、新しい登録の `row_held` を 1 件書き、以後はその登録で待つ先を求める
- `--spec-paths` を確定仕様化の境でない `next` に付けると、`stopped`・`precondition` で断る
- 計画の外のスプリントは登録を求められない
- 登録の外のファイルを書いても機械では断らない。登録の外の重なりは、基のブランチのマージキューで衝突として現れる

確定仕様化を終えた行は、次のフェーズの `row_entered` か行の終わりで占有を外れる。

### 行の開始と、触る場所の検査のグラフ

- `next_row` は、スプリントの行では `after` を見ない（`waiting_after` は常に空）。開発ループの行は今のとおり `after` を満たすまで始めない
- `wakeable_lanes` は、始めてよいレーンを `after` の起点が先に来る順（`after` の辺の深さの順。同じ深さは計画の並び）で返す。待つ行は席を返さないので、`after` の起点に未着手の行が残るレーンは、マシン全体の空きが 2 以上の読み直しでだけ返す。例: 上限 1・計画の並び B、A・`B.after=[A]` では A を先に始め、B は空きが 2 になった読み直しか A の行が始まった後に始める。空きを数えない呼び手（`ndf lanes status`）は絞らない
- `start_row` は `row_started` の中身に `gated: true` を書く。フェーズの待ちを持つバージョンで始めた行を、更新の前に始めた実行中の行と見分けるためである
- `_order_graph` は、スプリントの行のレーン全体を指す `after` の辺を、起点の末尾から設計中の行（`LaneRow.design_phase`）へだけ引く。実装を始めた行・終わった行・`gated` を持たない実行中の行へは、起点の終わった行からだけ引く。更新の前の行を実装中と読むのは安全側で、辺が減るぶん I13 は断る側へ倒れる。開発ループの行のレーンは、最初の未着手の行へだけ起点の末尾から、始まった行と終わった行へは起点の終わった行から引く

### 待ちの行の表示・知らせ・生死・起動し直し

待ちの行の判定は `LaneRow.holding` の 1 か所にあり、待つ先は `rules.held_waits`（待ったフェーズごとに、保存した登録のまま最新の計画で `phase_wait` を求め直した値）で読む。次の 4 つの経路は、どれもこの 2 つを読む。

| 経路 | 振る舞い |
| --- | --- |
| `ndf lanes status` | レーンの項目に `touches` を、行に今のフェーズを、待ちの行に `held`（フェーズ・待つ先・工程・待ち始めた時刻）を出す。`held` は `row_resumed` では消えず、待ったフェーズの `row_entered` の後に消える |
| `ndf lanes wait` | 知らせの種類 `lane_held`（`lane`・`row`・`phase`・`waiting`）と `lane_row_ended`（`lane`・`row`・`outcome`）を返す。どちらも計画の事象なので、今の `--after` の番号の系列で読める |
| 生死の判定（`liveness.judge`） | 待ちの行を記録だけで `held`（止まりでない）と判定し、スプリントもラッパーも読まない |
| 起動し直し（`plan/run.py` の `snapshot_of` と `run_decide._launches`） | 待機レーンの行は、フェーズの待ちと承認の待ちがすべて解けたときだけ起動し直す。1 つでも待ちが残れば起動しない。`snapshot_of` は待ったフェーズのどれかの待つ先が空になり、回答の後の next を待っていない行を写しの `released` に載せるが、待機レーンの行はこの `released` からは起動せず、待ちがすべて解けた行を写しの `standby`（待機を出る手）に載せる（`_leave_targets`）。耐久ワークフローはその行の conductor を、回答の後の next と同じ続きの起動（`seated=True`）で 1 回だけ起動し直す。この起動し直しは起動の許可を通す。上限に空きが無ければ、待機レーンのまま起動の待ちになり、次の周で実行し直す。同じ行に回答の後の next があれば、そちらだけを打つ（I10）。決まった回数（`parallel-run.launch` の `attempts`）続けて失敗したら、実行し直さずに `launch_failed` で知らせる |

`end_row` は、`row_ended` と同じトランザクションで計画に `lane_row_ended` を書く。待つ間もラッパーは動いたまま残るが、待機レーンとしてマシン全体の稼働中の数に数えない（#5151。詳細は [ndf-parallel-machine-plan-limit.md](ndf-parallel-machine-plan-limit.md)）。

### 空いた時間にやることの一覧

**項目**は、計画の行の課題のマイルストーン（`--milestone` で足せる）にある開いた Issue のうち、計画のどの行にも無く、設計の無いものである。「設計の無い」は次の 2 つのどちらにも当たらないことである。

- 基のブランチの `issues/` に、その課題の番号を持つ設計文書がある（`git ls-tree --name-only <ref> issues/` を 1 回読み、各パスに `ndf.core.issue_docs.design_issues` を当てる。`issue-4049-4050-design.md` は両方の課題、`-design-detail.md`・`-design-model.md` も数え、`issue-4050-x-design.md` と `issues/` の外は数えない）
- その課題の番号を持つ設計ブランチの開いた Pull Request がある（head が設計ブランチの接頭辞で始まり、`issue-` を 1 つ外した後の先頭から続く数字の語。`progress/model.py` の `design_branch_issues`）

マイルストーンの Issue の一覧に混じった Pull Request は項目に入れない。

**並び**は、マイルストーンの連番（名前の先頭の 2 桁と空白）の昇順、連番の無いものは後ろで名前の昇順、同じマイルストーンの中は課題の番号の昇順である（`idle.prioritized`）。

**今の一覧**は、最後の `idle_listed` の項目から、計画のどれかの行の課題と `exclude` の課題を除き、`pin` の課題を `pin` を書いた順で先頭へ出したものである（`idle.current`）。項目ごとの世代は、最後の `idle_listed` の番号と、その課題の最後の `idle_adjusted` の番号の大きいほうである。

`ndf lanes idle` の 3 つのサブコマンド:

| サブコマンド | 引数 | すること |
| --- | --- | --- |
| `refresh` | `<計画> [--milestone <番号>]...` | 使い回せれば前の一覧を返す（`metrics.reused` が真）。使い回せなければ作り直して `idle_listed` を書く。GitHub は読むだけで書かない |
| `set` | `<計画> (--pin \| --exclude \| --clear) <課題> --reason <理由>` | `idle_adjusted` を書く。作り直しでも消えない |
| `show` | `<計画>` | 今の一覧と空き（`free`・`lanes`・`cap`）・`listed_at`・`excluded` を返す。GitHub を読まない |

**作り直し**（`idle.relist`）:

1. 使い回しの判定（I20）を最初に行う。当たれば、git と gh を起動しない（認証が無くても止まらない）
2. 取得を始める前に、計画の最後の `lane_row_ended` の番号（`ended_seq`）・最後の事象の番号（`fetch_seq`）・時刻（`fetched_at`）を読む。（`fetch_seq`, `fetched_at`）を取得の世代と呼ぶ
3. 読み取りは束ねて行い、計画の行の数にも時間切れの回数にも比例させない。(1) 計画の行の課題の所属のマイルストーンを `GitHub.nodes` の 1 束で引く (2) マイルストーンごとの開いた Issue を `GitHub.pages` で読む (3) 開いた Pull Request を `GitHub.pages` で 1 系列読む。基のブランチは読む前に `Git.fetch_branch` で 1 回取得する
4. 書き込みは計画の排他の中で、計画が `running` か `paused` のときだけ行う。最後の `idle_listed` の取得の世代より古い作り直しは書かずに `metrics.superseded: true` を返す。行の終わりの前に始めた取得が、後に始めた取得の一覧を置き換えないためである
5. 作り直したときは、項目が前回と同じでも必ず書く

オーガナイザーは、計画を始めたとき・`lane_row_ended` を受けたとき・`lane_held` を受けたとき・`wait` が知らせ無しで返ったときに `refresh` を打つ。行の終わりと待ちの知らせは計画に事象を書くので、必ず作り直しになる。

**書き手**（`cli.caller_actor`）は次の順で決める。(1)〜(3) は事象の書き手の定義（`actors`）で断られ、`refused` を返す。

| 順 | 呼び出し元の環境 | 書き手 |
| --- | --- | --- |
| 1 | `NDF_RELAY_PLAN` がある（計画のレーンの中継の子） | `conductor` |
| 2 | `NDF_LANES_RUN` がある（耐久ワークフローとその子のプロセス） | `workflow` |
| 3 | `launch_records.unattended` が真（`NDF_AI_CHILD`・`NDF_FACTORY_RUN`・`NDF_ORGANIZER_DIR` のどれか） | `conductor` |
| 4 | どれも無い（人が始めたオーガナイザーの会話と、その会話が起動したサブエージェント） | `organizer` |

`ndf lanes run` は起動の最初に自分のプロセスの環境へ `NDF_LANES_RUN=<計画>` を置く。切り離して起動しても直接打っても、耐久ワークフローが起動する子のプロセスはマーカーを受け継ぐ。中継が起動する対話のセッションへは渡さない（`env.json` の `child: drop`）。中継から起動したオーガナイザーのセッションを `workflow` と扱わないためである。

### 割り当て

耐久ワークフローは、次のすべてを満たす読み直しで、一覧のうち飛ばさない最初の課題を新しいレーンとして足す（`run_decide._assignable` → 耐久ステップ `plan/run.py` の `assign_idle`）。

- 計画の行で始められるもの（始める行・起動し直し）を含め、ほかの手が 1 つも無い
- 計画が `running` で、マシン全体の空きが 1 以上
- 前に一覧から割り当てたレーンが、まだ行を始めていない状態で残っていない。足したレーンも空きが 2 未満のあいだは `wakeable_lanes` で絞られるので、待たずに足し続けると一覧の課題が未着手のレーンとして積み上がる

足すレーン:

| 欄 | 値 |
| --- | --- |
| 名前 | `i<課題の番号>`（同じ名前があれば `i<番号>-<n>`） |
| 入力 | その課題のスプリントの行 1 つ |
| `touches` | 空（`touches_from_design: true` を付ける） |
| `after` | 同じリポジトリの終わっていないレーンのすべて |
| `lane_added` の書き手と中身 | `workflow`。中身の `idle` に課題の番号 |

`assign_idle` は 1 つのトランザクションで、計画の排他を取り、最新の計画を読み直す。計画が `running` でない・一覧の先頭が観測した課題でない・一覧の事象が観測より新しいときは、書かずに `stale` を返し、失敗に数えずに読み直しへ戻る（観測の後の `idle set --pin`・`plan pause` を拾う）。計画の決まりで断られた課題は、（課題, 項目の世代）で覚えて同じ課題を実行し直さず、1 回だけ知らせる。一覧を作り直すかその課題の調整を書いて項目の世代が進むと、候補へ戻す（`still_skipped`・`not_skipped`）。割り当てそのものはスロットを使わず、足したレーンの行の開始が上限の判定を通る。

足したレーンの設計はすぐ流れ、実装のフェーズは同じリポジトリの先のレーンがすべて終わるまで待つ。足すレーンには `touches_from_design` を付け、触る場所は設計の記録が決める。オーガナイザーは設計承認の回答を届ける前に `after` を空にする（[parallel.md](../../plugins/ndf/skills/development-workflow/references/parallel.md) の「質問に回答する」、[ndf-parallel-touches-observation.md](ndf-parallel-touches-observation.md)）。

### 全行が終わった後の手

全行が終わったとき（写しの `complete`）、耐久ワークフローは次の順で手を決める（`run_decide._after_observe`・`_after_all_ended`）。

1. 終わったレーンのラッパーを止める手（止める手が尽きた知らせ `halt_failed` と、止め直しの待ちを含む）
2. 最後の行の終わりの後の作り直しが、作り直しの待ちの秒を越えても済んでいなければ、知らせ `relist_pending` を 1 回だけ打つ
3. 一覧に飛ばさない課題が残れば、割り当てるか眠る（完了にしない）
4. 一覧が空でも、作り直しが済んでいなければ眠る
5. どれでもなければ計画を完了にする

`complete_plan` は計画の排他の中で読み直し、今の条件（全行の終わり・回答していないリクエストが無い）に加えて、一覧に飛ばさない課題が無く、作り直しの待ち（`idle.relist_pending`）が偽のときだけ `plan_completed` を書く。`idle_listed` を持たない計画は今のとおり閉じる。

作り直しの待ちは、計画が `idle_listed` を持ち、最後の `lane_row_ended` の番号が最後の `idle_listed` の `ended_seq` より大きく、知らせ `relist:<その番号>` が閉じていないときに真である。オーガナイザーは `refresh` を打ってから知らせを閉じる。作り直しを待たないと決めたときは、作り直さずに `ndf lanes request close` で閉じる。

### 文脈の依存と担い手

| フェーズ | `context` | `carrier` | 流し方 |
| --- | --- | --- | --- |
| 設計 | `none` | `lane` | 待つ間の別の Issue の設計は、待つレーンの会話へ混ぜず、割り当てで足す別のレーンで流す |
| 実装 | `strong` | `lane` | 設計と同じレーンの conductor |
| リリース | `weak` | `organizer` | まとめたリリース（行はリリースのリクエストを書いて回答を待ち、オーガナイザーが 1 本にまとめる） |
| 確定仕様化 | `medium` | `lane` | 同じレーンの conductor |
| 検証 | `weak` | `organizer` | レーンの conductor が流す |
| 振り返り | `strong` | `lane` | 同じレーンの conductor |
| 棚卸し | `weak` | `organizer` | レーンの conductor が流す |

`context`・`carrier` は記録の値で、コードはこの値で分岐しない。値どおりに流れるのはリリースだけで、検証と棚卸しの `organizer` は「レーンから切り離してよい」という性質の記録である。待ちの後の再開は、続きの起動（同じ名前のラッパーを置き換えて新しい会話で始める）で動き、同じ会話の続きでは再開しない。

## データ・設定

| 置き場 | 中身 |
| --- | --- |
| `contracts/workflow/phases.json` | フェーズごとの `id`・`name`・`shared`・`exclusion`（`none`・`after_touches`・`registered_paths`・`organizer_batch`）・`requires`・`context`（`none`・`weak`・`medium`・`strong`）・`carrier`（`lane`・`organizer`）。並びが表示の順 |
| `contracts/workflow/ndf.schema.json` | 工程の定義の `phase` の `enum` は `phases.json` の `id` で、`required` に入れない |
| `contracts/workflow/stages/*.json` | `phase` の値。`cleanup.json` は `phase` を持たない。`plan-to-spec` は `spec`、`layout-review`・`release-verification` は `verify`、`retrospective` は `retrospective`、`backlog` は `backlog` |
| スプリントのスナップショット（`Snapshot.phases`） | `ndf progress new` が作るときの `phases.json` の写し。無いスナップショットは旧形式 |
| `contracts/limits/parallel-run.idle-reuse.json` | 一覧を使い回す秒（`seconds`、1800） |
| `contracts/limits/parallel-run.relist.json` | 最後の行の終わりから知らせ `relist_pending` を出すまでの秒（`seconds`、600。回答の後の next を止まりとみなす `parallel-run.answer-next` と同じ長さ） |
| `contracts/domains/env.json` | `NDF_LANES_RUN`（`area: organizer`・`child: drop`・`key: lanes-run`）。`docs/contracts/env.md` は `ndf check --write-spec` で作る |

事象（`contracts/workflow/progress.json`）:

| 事象 | ステートマシン | 書き手 | 中身 |
| --- | --- | --- | --- |
| `row_held` | レーン（`scope: row`・`from: [running]`。状態を変えない） | conductor | `phase`（待つフェーズの並び）・`waiting`（フェーズごとの待つ先）・`stage`（始めなかった工程の並び）。確定仕様化を含むときは `paths`、実装のときは `base`・`ref`・`base_sha`（行の最初の実装の待ちの値を以後も写す） |
| `row_entered` | レーン（同上） | conductor | `phase`・`stage`。実装は待った行だけ `drift`（読めなければ null）・`base_sha`、すべての行で `review`。確定仕様化は `paths` |
| `row_drift_reviewed` | レーン（同上） | conductor | 続けると判断した理由 |
| `row_started` | レーン | conductor | 今の中身に `gated: true` |
| `lane_held` | 計画（`scope: row`。畳み込まない） | conductor | `lane`・`row`・`phase`・`waiting`・`held_seq` |
| `lane_row_ended` | 計画（同上） | workflow・conductor | `lane`・`row`・`outcome` |
| `idle_listed` | 計画（`scope: table`） | organizer | `items`（`issue`・`title`・`milestone`・`milestone_order`。優先順位の順）・`milestones`・`listed_at`・`ended_seq`・`fetch_seq`・`fetched_at` |
| `idle_adjusted` | 計画（`scope: table`。理由が要る） | organizer | `issue`・`how`（`pin`・`exclude`・`clear`） |
| `lane_added` | 計画 | organizer・workflow | 割り当てで足したレーンは `idle`（課題の番号） |

知らせ `relist_pending` は新しい事象でなく、計画の今の事象 `request_opened` の中身である（書き手は workflow、項目 `relist` に `relist:<最後の lane_row_ended の番号>`、`detail` に最後に終わった行と打つコマンド `ndf lanes idle refresh <計画>`）。`ndf lanes wait` は `request_opened` として返す。

`LaneRow` の畳み込み（`progress/lane/fold.py`・`types.py`）は、`row_held` から `held_seq`・`held_at`・`held`・`held_phase`・`held_paths` と最初の実装の待ちの基（`hold_base`。上書きしない）を、`row_entered` から `phase`・`entered`（フェーズ → 番号）・`entered_seq`・`drift`・`review`・`spec_paths` を、`row_drift_reviewed` から `drift_reviewed` を、`row_started` から `gated` を持つ。計画の一覧の事象は `fold_idle`（`IdleFold`）が畳み込む。

## 外部連携

`ndf progress next` の結果（コマンドの契約は [`docs/contracts/commands.md`](../../plugins/ndf/docs/contracts/commands.md)）:

| 形 | `metrics` | `next` |
| --- | --- | --- |
| 待ち | `held`（`phase`・`waiting`・`stage`、確定仕様化は `paths`） | 持たない。実行し直すと、待ちを書き足さずに同じ形を返す |
| 登録の求め | `register`（`phase`・`stage`） | `--spec-paths` を問う `next` |
| 確認 | `drift`（変わったファイルの並び。読めなければ null） | `--drift-reviewed` を問う `next` |
| 工程を始めた | 実装で待った行だけ `drift` | 今のとおり |

`ndf progress next` の引数に `--spec-paths <パス>...`（`none` で空の登録）と `--drift-reviewed <理由>` がある。`ndf lanes status` は、レーンの `touches`、行のフェーズと `held`、生死の種類 `held`、`metrics.idle` を返す。`ndf lanes idle` の結果の `items` は `order`・`issue`・`title`・`milestone`・`milestone_order`・`item_seq`・`pinned` を持つ。

GitHub の読み取りは作り直しのときだけで、使い回しの間は 0 回である。1 回の作り直しの呼び出しは「所属のマイルストーンの束 + マイルストーンごとのページ数の和 + Pull Request の一覧のページ数」に収まる。

## エラー処理

| 起きたこと | 扱い |
| --- | --- |
| `phases.json` の `requires` が輪を作るか表に無い `id` を指す、または新しいスナップショットの工程の `phase` が表に無い | 定義の読み込みで断り、`ndf progress new` が始まらない |
| 実装の境で基のブランチを取得できない（ネットワーク・認証・リモート名の誤り） | 待ちも開始も書かずに `stopped`・`work_stopped`。古い参照で `base_sha` を書かない |
| 待つ間の差分を読めない（`base_sha` が取得した履歴に無い） | `drift` を null、`review` を真で記録し、確認の結果を返す |
| 取得の間に行が中止された・終わった | 書かずに `stopped`・`precondition`。工程を起動しない |
| 開始の書き込みが I13 などで断られる | `stopped`・`precondition` と断った理由。直して実行し直せる |
| `--spec-paths` が確定仕様化の境でない `next` に付いた | `stopped`・`precondition` |
| `refresh` で GitHub を読めない・基のブランチを取得できない | `stopped`・`work_stopped`。前の一覧を残す。次の作り直しの時点か知らせ `relist_pending` で実行し直す |
| `refresh` で読むマイルストーンが 1 つも無い | `stopped`・`precondition`。`--milestone` を付ければ作れる |
| `refresh` で計画が閉じている | 書かずに `stopped`・`precondition` |
| 使い回しの秒を読めない | 使い回さずに作り直し、`warnings` に理由 |
| 書き手がオーガナイザーでない | `refused`・終了コード 1 |
| `show` でマシンの上限を読めない | `free` を null にし、`warnings` に理由 |

## セキュリティ

書き手の制限が守るのは、うっかりの書き込みだけである。AI が本人になりすますことは脅威に含めない。オーガナイザーの会話が Agent の Tool で起動したサブエージェントはマーカーを持たず、`organizer` として書ける。`refresh` の結果と記録に GitHub の token を出さず、取得の失敗の文は URL を伏せる。

## 運用

- **待つ行の claude は残る。** 待つ行は待機レーンとして稼働中の数から外れ、空いた分で別のスプリントの設計や一覧からの割り当てが流れる（#5151）。claude を止めて数から外す形は #4091・#4982 が扱う
- **割り当てで足したレーンは、先のレーンがすべて終わるまで実装を待つ。** オーガナイザーが設計承認の回答の前に `touches`・`after` を合わせれば、重なるレーンだけを待つ
- **GitHub の側の変化は、計画に変化が無い間は最大で使い回しの秒だけ遅れて一覧に入る。** 急ぐときは `idle set` など計画に事象を書く操作の後に `refresh` を打つ
- **確定仕様化はデプロイの前に流れる。** 本番の承認を取るリポジトリでは、確定仕様化の待ちがリリースを後ろへずらしうる（#4881 まで）
- **旧形式の行は排他を持たない。** 更新の前に作ったスプリントは実装の待ちも確定仕様化の占有も持たず、重なりは後からマージする側の Pull Request の衝突として現れる

### 既知の限界

| 項目 | 内容 |
| --- | --- |
| `touches` が未確定のレーンの待ち | 一覧から割り当てたレーンは、設計の記録が書かれ、重なりを比べ終えるまで実装を待つ（`touches_design`・`touches_compare`）。設計を読めなかったレーンは `touches` が空のまま、重なりを比べずに実装へ進む（[ndf-parallel-touches-observation.md](ndf-parallel-touches-observation.md)） |
| `operation`・`documentation` の工程「計画」 | 実装のフェーズに残り、#4050 の本文の表（計画は設計のフェーズ）と食い違う（決定 22） |
| 未測定の値 | 待つ行がスロットを埋める頻度・待った時間の短縮の量（#4050 の受け入れ条件 15）・確定仕様化の登録の外の書き込みの頻度・使い回しの秒（1800 秒）の妥当さは、入れた後の計画の記録（`run.log`・`ndf lanes status`・`gh api rate_limit`）で確かめる |

## テスト観点

- スプリントの行は、`after` の先が実行中で `touches` が重なっても設計を流し、最初の `implement` の工程（`standard`・`legacy-refactor`・`light` は実装、`operation`・`documentation` は計画）の手前で待つ。待ちの `row_held` は実行し直しても 1 件のまま
- `after` の無いレーン・満たしたレーン・計画の外のスプリントでは、工程の順と `next` の結果が変わらない。開発ループの行は `after` を満たすまで始まらない
- 上限 1・計画の並び B、A・`B.after=[A]` では A を先に始める。A・B が両方とも未着手のときに B を先に始めても、`row start` が I13 で断られない
- 別の場所を触る A・B が両方とも実装を始めた後に、`after: [A]` と重なる `touches` を足すと断られ、A の行が終わった後なら通る。実装の前に中止した行を経由する組と、`gated` を持たない実行中の行の組も断られる
- 待つ先が空になった読み直しで、待ちの行の起動し直しが同じ席のまま、起動の許可を通って 1 回だけ打たれる。空きが無ければ待機レーンのまま起動の待ちになる。空になる前は打たれない。回答の後の next と同じ行で当たると手は 1 つ
- 待ちの間に `touches` に当たるファイルを基のブランチへ入れると、解けた `next` の `drift` に載り、当たらないファイルは載らない。`drift` が空でないか読めないとき、`--drift-reviewed` の前は工程を起動しない。リモート名が `origin` でない作業場所でも同じ。`after` が空かすべて満たした行は Git を 1 回も打たない
- 確定仕様化に着いた行の最初の `next` は記録を書かずに登録を求める。別のファイルを登録した 2 本は同時に入り、同じファイルの 3 本目は待ち、待つ間に順序の許す検証を流す。`--spec-paths none` は重なりを見ない。glob と具体のパスは重なる
- 振り返りは検証の前に、棚卸しは振り返りと確定仕様化の両方の前に始まらない。`light` の棚卸しは確定仕様化を持たなくても始まる。承認ゲートの回答を待つ間は別の工程を始めない
- リリース承認ゲートに同じリポジトリの 2 本が着いても待たず、1 回の `ndf lanes release` で両方が閉じる
- 旧形式のスナップショットのスプリントは、今の並びのまま最後まで進み、`Env.hold` が 0 回呼ばれる
- `ndf lanes status` は待ちの行だけに `held` を出し、`row_resumed` の後も残し、`row_entered` の後に消す。生死の判定は待ちの行を止まりとして知らせない。`wait` は `lane_held` と `lane_row_ended` を 1 回ずつ返す
- `refresh` は計画の行の課題・設計文書のある課題（まとめた設計文書・詳細設計だけの課題を含む）・設計ブランチの開いた PR の課題・一覧に混じった PR を除き、連番 → 番号の順に並べる。書き込みの呼び出しは 0 回で、読み取りの回数は計画の行の数に比例しない
- 計画に事象の無いまま `refresh` を 5 回打つと、GitHub と基のブランチの読み取りは最初の 1 回分だけになる。秒を越えた後か、計画に事象が載った後は作り直す。行の終わりの前に始めた作り直しは、後に始めた作り直しの一覧を置き換えない
- `NDF_RELAY_PLAN`・`NDF_LANES_RUN`・`NDF_AI_CHILD`・`NDF_FACTORY_RUN`・`NDF_ORGANIZER_DIR` のどれかがある環境で打った `idle set`・`refresh` は断られ、どれも無い環境では通る。`ndf lanes run` が起動した子のプロセスは `NDF_LANES_RUN` を受け継ぐ
- 空きが 1 以上・一覧が空でない・ほかの手が無い読み直しで 1 本だけ足し、足したレーンが始まるまで次を足さない。観測の後に `idle set --pin` か `plan pause` が入ると書かずに読み直す。断られた課題は 1 回だけ知らせ、次の項目を割り当てる
- 上限 1 で最後の行を終えたラッパーが動いていて一覧に課題が残るとき、先にラッパーを止め、その後の読み直しで割り当てる。最後の行の後、作り直しが済むまで計画を完了にしない。作り直しの待ちが秒を越えると `relist_pending` を 1 回だけ開く
- フェーズの表の値（`id`・`requires`・`exclusion`・`context`・`carrier`）が上の表と同じで、クリーンアップだけが `phase` を持たない

## 関連リンク

- [#4050](https://github.com/devbasex/ai-plugins/issues/4050)・[#4088](https://github.com/devbasex/ai-plugins/issues/4088)・実装の Pull Request [#4911](https://github.com/devbasex/ai-plugins/pull/4911)
- 範囲の外へ分けた課題: [#4091](https://github.com/devbasex/ai-plugins/issues/4091)・[#4881](https://github.com/devbasex/ai-plugins/issues/4881)・[#4071](https://github.com/devbasex/ai-plugins/issues/4071)
- [ndf-parallel-organizer.md](ndf-parallel-organizer.md)・[ndf-parallel-machine-plan-limit.md](ndf-parallel-machine-plan-limit.md)・[ndf-sprint-plan-and-parallel-plan.md](ndf-sprint-plan-and-parallel-plan.md)・[ndf-parallel-resume-lost-lanes.md](ndf-parallel-resume-lost-lanes.md)
- 手順: [`parallel.md`](../../plugins/ndf/skills/development-workflow/references/parallel.md)・[`parallel-checks.md`](../../plugins/ndf/skills/development-workflow/references/parallel-checks.md)・[`parallel-plan.md`](../../plugins/ndf/skills/issue-plan-strategy/references/parallel-plan.md)
