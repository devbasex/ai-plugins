# #4050 #4088 の設計: ドメインモデル・入出力のコントラクト・処理の流れ・テスト設計

設計文書（[issue-4050-4088-design.md](./issue-4050-4088-design.md)）のうち、ドメインモデル・構成要素・データ構造・入出力のコントラクト・処理の流れ・テスト設計・外部の調査をこの文書に分けた。決定の番号は設計文書の「決定の記録」を指す。パスは `plugins/ndf/` からの相対で書く。

この文書を読む前に、次の 3 つを押さえておく。

| 知りたいこと | ある場所 |
| --- | --- |
| フェーズ・フェーズの待ち・空いた時間にやることの一覧・割り当てなど、この設計の語 | 設計文書の「用語」 |
| 計画・レーン・行・ラッパー・耐久ワークフロー・スロットと席など、並列の計画の今の語と、前提にする今の不変条件（I13 触る場所の検査・I19 課題の重なり） | 詳細設計（[issue-4050-4088-design-detail.md](./issue-4050-4088-design-detail.md) ）の「読む前に: 用語と、前提にする不変条件」 |
| 「テスト設計」の受け入れ条件の番号（「#4050 の 1」など） | 要求仕様のコピー（[issue-4050-requirements.md](./issue-4050-requirements.md) ・[issue-4088-requirements.md](./issue-4088-requirements.md) ）の番号 |

**この文書の本文は、この設計に沿って実装した後の姿を書く。** 変える前の振る舞いを指すときは「今の」「今のとおり」と書く。

## ドメインモデル

### コンテキスト

| コンテキスト | 何の語が 1 つの意味に決まるか |
| --- | --- |
| 並列の計画（`ndf lanes`） | レーン・行・`touches`・`after`・フェーズの待ち・空いた時間にやることの一覧・割り当て |
| スプリントの進行（`ndf progress`） | 工程・フェーズ・承認ゲート |

関係: スプリントの進行が上流、並列の計画が下流（顧客と供給者）。スプリントの進行は工程の区切りを `Env` のインターフェースで知らせるだけで、計画の語を持たない。並列の計画が、その知らせを自分の語（フェーズの待ち）へ訳す。

### 集約

| 集約 | オーナー（書き換えてよいもの） | 根 | エンティティ | 値オブジェクト |
| --- | --- | --- | --- | --- |
| 計画 | オーガナイザー（レーンの追加・`touches`・`after`・一覧の作り直しと調整）・耐久ワークフロー（一覧からのレーンの追加・完了・知らせ）・レーンの conductor（フェーズの待ちの知らせ） | 計画のステートマシン | レーンの定義・一覧の項目 | `touches`・`after`・リクエスト・優先順位 |
| レーン | レーンの conductor（行・始まり・フェーズへの出入り・待ち・再開のマーカー）・耐久ワークフロー（終わり）・オーガナイザー（回答） | レーンのステートマシン | 行 | フェーズの待ち（待つ先・待ち始めた基のコミット・時刻） |

### 不変条件

番号は設計文書の決定と同じく、他の文書から参照されているので変えない。I3・I8・I11 は #4091 へ分けた。

| # | 集約 | 条件 | 破れたときの扱い |
| --- | --- | --- | --- |
| I1 | レーン | 実装の待ちの行は、`after` をすべて満たし、`touches` が確定する（一覧から割り当てたレーンは空でない）まで実装のフェーズの工程を始めない | `next` が工程を始めずに待ちを返す |
| I2 | レーン | 1 つの行の、同じフェーズ（候補の全部が待つときは同じフェーズの並び）を同じ登録（確定仕様化の `paths`）で待つ `row_held` は、最後の `row_held` の後に `row_entered` も `row_resumed` も無い間は書き足さない。待つ間に `--spec-paths` で登録を直したときだけ、新しい登録の待ちとして 1 件書く | 2 件目を書かずに今の待ちを返す |
| I3 | 計画 | 範囲外（#4091。決定 15）。この設計では、待ちの行もラッパーが動いたまま稼働中に数える | — |
| I4 | 計画 | 開発ループの行と、`after` を持たないレーンの行は、実装の手前で待たない | 今の振る舞いをテストで縛る |
| I5 | 計画 | 触る場所の検査（I13）と課題の重なり（I19）の規則は変えない。スプリントの行では、レーン全体を指す `after` の辺を「実装の開始（`row_entered`（`implement`））」の前後で引く。「辺」は I13 の検査が前後の鎖として読むグラフの、行から行への向きである。起点（`after` が指すレーンか行）の末尾から辺を引く先は、設計中の行（未着手の行と、`row_started` に `gated` を持ちまだ実装の開始を記録していない実行中の行）だけである。ほかの行へは、起点の終わった行からだけ引く（決定 14） | 書き込みを断る（今のとおり） |
| I6 | 計画 | 一覧の項目は、計画のどの行（終わった行を含む）にも無い課題だけである。割り当てたレーンの追加と一覧から外すことは同じトランザクションで行う | 読むときに計画の行の課題を除く |
| I7 | 計画 | 1 回の読み直しで割り当てるのは高々 1 本で、計画の行で始められるもの（始める行・起動し直し）と終わったレーンを止める手があればそちらを先にする（決定 26）。一覧が空でないうちは計画を完了にしない。一覧を使う計画は、最後の行の終わりの後に取得を始めた作り直し（`idle_listed` の `ended_seq` が最後の `lane_row_ended` 以上）が済むまで完了にしない。済まないまま決まった時間（上限の設定 `contracts/limits/parallel-run.relist.json` の `seconds`、既定 600）を越えたら、耐久ワークフローが知らせ `relist_pending` を 1 回出す（下の「データ構造」の知らせの行）。作り直しは取得の世代（取得を始めたときに読んだ計画の最後の事象の番号と時刻）を記録し、排他の中で最後の `idle_listed` より古い世代の取得結果は書かない | 割り当てを打たない・完了を打たない |
| I8 | 計画 | 範囲外（#4091。決定 15）。承認ゲートの回答を待つ行は、今のとおりラッパーが動いたまま稼働中に数える | — |
| I9 | レーン | 実装の開始の記録（`row_entered`（`implement`））は 1 行に高々 1 件で、`after` と `touches` の検査と同じ計画の排他の中で書く。記録の後に実装の工程を始める | 検査を通らなければ書かず、待ちを書く |
| I10 | 計画 | 1 回の読み直しで 1 行に打つ続きの手（回答の後の next・待ちの起動し直し・中止）は高々 1 つである。回答の後の next と待ちの起動し直しが同じ行で両方当たれば回答の後の next だけを打つ。続きの手はどれも、行を始めた起動の席のまま上限の判定を通さずに起動する（決定 15） | 手を 1 つに絞る |
| I11 | 計画 | 範囲外（#4091。決定 15）。この設計の続きの手の失敗は、今のとおり手のキーで数えて決まった回数で打ち切る | — |
| I14 | 計画 | 行がフェーズにいる（占有する）のは、最後の `row_entered` のフェーズにいて、その後に `row_held` を持たない実行中の行だけである。占有を数えるのは `registered_paths`（確定仕様化）の重なりだけである | `Env.hold` が計画の排他の中で占有を数え、重なれば `row_held` を書いて工程を始めない |
| I15 | 計画 | 確定仕様化にいる同じリポジトリの 2 本の行の登録（`paths`）は、`rules.touch_hit` で重ならない。登録の無い行はそのフェーズに入らない | 重なれば `row_held`、登録が無ければ登録を求める結果を返して工程を始めない |
| I16 | レーン | 行は、フェーズの最初の工程を始める前に、そのフェーズの `row_entered` を 1 件だけ書く。フェーズを持たない工程（クリーンアップ）は書かない。フェーズの表に無い値の工程の定義と、`requires` が輪を作る表は読み込みで断る | `definition.py` の読み込みの検査と `Env.hold` の書き込みで断る |
| I17 | レーン | 行の中で動く工程は高々 1 つである。工程はフェーズの順序（`requires`）を満たすまで始めない。承認ゲートの回答を待つ間は別の工程を始めない | `decide` が動いている工程と回答の待ちを先に返し、`requires` を満たさない工程を候補にしない |
| I18 | 計画 | 一覧の事象（`idle_listed`・`idle_adjusted`）の書き手はオーガナイザーだけである。CLI の書き手は `caller_actor` が環境変数のマーカーから決め、`organizer` に決め打ちしない（決定 23） | 事象の定義（`actors`）が断る。CLI は `refused` を返す |
| I20 | 計画 | `refresh` は、最後の `idle_listed` の後に計画のステートマシンに調整（`idle_adjusted`）のほかの事象が無く、その取得の始まりから決まった秒を越えていないときだけ前の一覧を使い回し、GitHub と基のブランチを読まず、`idle_listed` も書かない。どちらかに当たれば作り直す（決定 24） | 使い回しの判定を作り直しの最初に置き、テストで呼び出しの回数を縛る |

### ドメインイベント

| # | イベント | 発生元 | 受け手 |
| --- | --- | --- | --- |
| E1 | スプリントの行を始めた（`after` を見ない） | 耐久ワークフロー | レーン |
| E2 | 設計のフェーズを終えた | スプリントの進行 | （計画へは写らない） |
| E3 | 実装の待ちに入った（レーンの `row_held`・計画の `lane_held`） | スプリントの進行（`Env.hold` → 計画とレーン） | 耐久ワークフロー・オーガナイザー（`wait`）・`ndf lanes status` |
| E4 | （範囲外（#4091））ラッパーを止めた | — | — |
| E5 | `after` の先の行が終わった（レーンの `row_ended` と、同じトランザクションの計画の `lane_row_ended`） | 耐久ワークフロー・conductor | 耐久ワークフロー・オーガナイザー（`wait`） |
| E6 | conductor を既存の席のまま起動し直した（`row_resumed`。起動の試行のマーカーで、待ちは解かない） | 耐久ワークフロー・conductor | レーン |
| E7 | 実装の開始を確定した（`row_entered`（`implement`）。変わったファイルを持つ） | スプリントの進行（`Env.hold` → レーン） | レーン・耐久ワークフロー |
| E7a | 変わったファイルを conductor が読んで続けると判断した（`row_drift_reviewed`） | conductor（`ndf progress next --drift-reviewed`） | レーン |
| E7b | 実装の工程を始めた | スプリントの進行 | conductor |
| E8 | 行を中止し同じ課題の行を足した（設計の直し） | conductor | レーン |
| E9 | オーガナイザーが待ちの知らせを受けた | `ndf lanes wait` | オーガナイザー |
| E10 | 一覧を作り直した（`idle_listed`）・使い回した（事象なし）・調整した（`idle_adjusted`） | オーガナイザー（`ndf lanes idle`） | 耐久ワークフロー |
| E11 | 一覧の先頭を新しいレーンとして足した（`lane_added`、書き手 `workflow`） | 耐久ワークフロー | 計画・レーン |
| E12 | 設計承認の回答を届ける前にレーンの `touches`・`after` を設計に合わせた（`lane_changed`） | オーガナイザー | 計画 |
| E13 | フェーズに入った（`row_entered`。`phase` と、確定仕様化なら `paths`、実装なら変わったファイルを持つ） | スプリントの進行（`Env.hold` → レーン） | レーン・耐久ワークフロー・`ndf lanes status` |
| E14 | 確定仕様化のパスの登録を求めた（`next` の結果 `register`。記録は書かない） | スプリントの進行 | conductor |
| E15 | 確定仕様化の待ちに入った（`row_held` の `phase` が `spec` か、`spec` を含む並び） | スプリントの進行（`Env.hold_all` → レーン） | 耐久ワークフロー・オーガナイザー（`wait`） |

## 構成要素

| 要素 | 責務 |
| --- | --- |
| フェーズの表（`contracts/workflow/phases.json`、新設）と読み込み（`definition.py`・`stages.py`） | 7 つのフェーズの排他の規則（`exclusion`）・順序（`requires`）・文脈の依存（`context`）・担い手（`carrier`）を持ち、工程の定義の `phase` を確かめる。`StageDef.phase` は `Optional`（クリーンアップは無い） |
| 工程を選ぶ判定（`run.decide`） | 動いている工程 → 承認ゲートの回答の待ち → 順序を満たした未着手の工程（排他が許す最初のもの）→ フェーズの待ち、の順に 1 手を決める（決定 17） |
| フェーズの排他の判定（`rules.phase_wait`、新設） | 規則 → 判定の関数の表を引き、行がそのフェーズに入れないときの待つ先（`after_touches` は `implementation_wait`、`registered_paths` は登録の重なる行。ほかの規則は空）を返す（決定 16） |
| 実装の待ちの判定（`rules.implementation_wait`、新設） | 行のレーンの `after` のうち満たしていない値と、一覧から割り当てたレーンの未確定の `touches` のマーカーを返す |
| フェーズに入る記録（`lane.enter_phase`・`lane.hold_phases`、新設） | 計画の排他の中で `phase_wait` を確かめ、空なら `row_entered` を書き、そうでなければ書かずに待ちの候補を返す。候補の全部が待つときだけ `hold_phases` が排他の中で確かめ直して `row_held` と `lane_held` を 1 回で書く。実装のフェーズの枝は、変わったファイルと確認の要否を持つ |
| 行を始める判定（`rules.next_row`・`wakeable_lanes`） | スプリントの行は `after` を見ずに始める。ただし、`after` の起点のレーンにまだ始まっていない行が残るスプリントの行は、マシン全体の空きが 2 以上のときだけ始める（待つ行は席を返さないので、起点のためにスロットを 1 つ残す。決定 15 の代償）。開発ループの行は今のとおり `after` を見る |
| 順序のグラフ（`rules._order_graph`） | スプリントの行のレーン全体を指す `after` の辺を、行ごとに、行の開始でなくその行の実装の開始の記録で切り替える |
| 行の終わりの知らせ（`lane.end_row`） | `row_ended` と同じトランザクションで計画に `lane_row_ended` を書く |
| 工程を始める箇所（`run._start`・`Env.hold`・`Env.hold_all`・`Env.peek`） | 行がまだ入っていないフェーズの工程を始める手前で `Env.hold` を呼ぶ。候補の全部が待つときだけ `Env.hold_all` で待ちを書き、待ちの結果を返す（`work` の続けての流しも止める）。確認が要る記録（`row_entered`（`implement`）の `review`）があり判断の記録が無ければ、工程を始めずに確認の結果を返す。CLI の `ndf progress wait` も `Env` を受け取り、`Env.peek` で行を DB だけで読む |
| レーンへのつなぎ（`answering.lane_env`） | `Env.hold` に `lane.enter_phase`（実装の枝は変わったファイルの算出を含み、取得とリモートの解決は Git が要ると決まったときだけ呼ぶ）、`hold_all` に `lane.hold_phases`、`peek` に行を DB だけで読む関数をつなぐ |
| 生死の判定（`liveness`） | 待ちの行を記録だけで `held` と判定し（スプリントもラッパーも読まない）、止まった行として知らせない |
| 起動の手（`run_decide._launches`・`_after_observe`） | 待つ先が空になった待ちの行のレーンの conductor を、既存の席のまま起動し直す手を足す。1 行に続きの手を 1 つに絞る（I10）。全行が終わったときも、終わったレーンを止める手を割り当て・作り直しの待ち・完了より先に見る（決定 26） |
| 割り当ての手（`run_decide`・`plan.run` の `assign_idle`、新設） | 計画の行で始められるものが無く空きがある読み直しで、計画の排他の中で確かめ直した一覧の先頭を新しいレーンとして足し、一覧から外す。失敗した課題を観測をまたいで覚えて飛ばす |
| 耐久ワークフローの起動（`plan.run` の `run`・`detach`） | 起動の最初に自分のプロセスの環境へ `NDF_LANES_RUN=<計画>` を置く（決定 23） |
| 一覧（`plan/idle.py`、新設。`ndf lanes idle refresh / set / show`） | 項目の出所と優先順位の規則で一覧を作り直し、計画に変化が無く決まった秒を越えていなければ使い回す（I20）。調整（先頭へ出す・外す）を記録し、空きの数と一緒に読む。GitHub は作り直しでだけ、まとめて読む |
| 書き手の判別（`plan/cli.py` の `caller_actor`、新設） | 環境変数のマーカー（`NDF_RELAY_PLAN`・`NDF_LANES_RUN`・`launch_records.unattended`）から書き手を決める（決定 23） |
| 設計ブランチの番号（`model.design_branch_issues`、新設）と設計文書の番号（`ndf.core.issue_docs.design_issues`、既存） | 設計ブランチの head から課題の番号を取り出す関数を新設する。設計文書のパスから課題の番号を取り出すのは既存の `issue_docs.design_issues` で、同じ規則を別の関数に持たない（決定 27） |
| 待ちの知らせ（`wait_decide.NOTICE_KINDS`） | `lane_held`・`lane_row_ended` を知らせに足す |
| 作り直しの待ちの知らせ（`run_decide._after_observe`・`idle.relist_pending`・`plan.run` の `NOTICE_FIELDS`） | 一覧を使う計画で、最後の行の終わりの後の作り直しが決まった時間を越えても済まないとき、知らせ `relist_pending` を 1 回だけ書く（I7） |
| 状態の表示（`plan._lane_items`） | レーンの `touches` と、行のフェーズと待ちを出す |
| オーガナイザーの手順（`references/parallel.md`） | #4050 が提供する振る舞いだけを書く（決定 25） |

構成要素の関係（矢印は呼び出しか読み取りの向き）:

```mermaid
flowchart TD
  subgraph K["コントラクト"]
    PT["フェーズの表 phases.json<br>と読み込み"]
    LM["使い回しの秒・作り直しの待ちの秒<br>parallel-run.idle-reuse・relist"]
  end
  subgraph SP["スプリントの進行（ndf progress）"]
    DC["decide"]
    ST["_start・Env.hold・hold_all・peek"]
    LE["answering.lane_env"]
  end
  subgraph LN["レーン（ndf lanes の記録）"]
    PW["phase_wait・implementation_wait"]
    EP["enter_phase・hold_phases"]
    NR["next_row・wakeable_lanes・_order_graph<br>end_row・liveness"]
  end
  subgraph PL["計画（耐久ワークフローと CLI）"]
    LA["_launches・_after_observe<br>assign_idle"]
    RN["run・detach（NDF_LANES_RUN）"]
    ID["plan/idle.py・caller_actor<br>design_branch_issues"]
    NT["NOTICE_KINDS・_lane_items"]
  end
  DOC["手順書 parallel.md"]
  PT --> DC
  DC --> ST --> LE --> EP --> PW
  LA --> NR
  LA --> PW
  LA --> ID
  RN --> LA
  ID --> LM
  NT --> PW
  DOC -. "使い方を書く" .-> ID
```

## データ構造

**変えるのは次の 4 つで、行の状態は増やさない（待つ行は `running` のまま）。**

- フェーズの表を 1 つと上限の設定を 2 つ新設する
- 事象を 7 つ足す（レーンの `row_held`・`row_entered`・`row_drift_reviewed`、計画の `lane_held`・`lane_row_ended`・`idle_listed`・`idle_adjusted`）
- 1 つの書き手を広げる（`lane_added` に `workflow`）
- 1 つの中身を足す（`row_started` の `gated`）

事象は `contracts/workflow/progress.json` の `events` の行で定める。

| 事象 | ステートマシン | 書き手 | 中身 | 畳み込み |
| --- | --- | --- | --- | --- |
| `row_held`（新設） | レーン（`scope: row`・`from: [running]`、状態を変えない） | conductor | `phase`（待つフェーズ。候補の全部が待つときは待つフェーズの並び）・`waiting`（実装なら満たしていない `after` の値と未確定の `touches` のマーカー）・`stage`（始めなかった工程）。実装の待ちだけが `base`（基のブランチ）・`ref`（読んだ追跡参照 `<リモート>/<基のブランチ>`）・`base_sha`（行の最初の実装の待ちは書く直前に取得した `ref` のコミット。2 回目以降は最初の値を写す）を、確定仕様化の待ちだけが `paths`（登録したパス）を持つ | 行の `held_seq`・`held_at`・`held`（最後の `row_held`）と `hold_base`（最初の `implement` の `row_held` の `ref`・`base_sha`。上書きしない）。最後の `row_held` が最後の `row_entered` より新しい実行中の行を待ちの行（`holding`）と読む。表示と知らせの待つ先は、読むときの最新の計画で `rules.phase_wait` を求め直す |
| `row_entered`（新設） | レーン（同上） | conductor | `phase`（入ったフェーズ）・`stage`（始める工程）。`implement` だけが `drift`（待った行だけ。変わったファイルの並び。読めなければ null）・`base_sha`（待った行だけ）・`review`（確認が要るか。待った行で `drift` が空でないか null なら真）を、`spec` だけが `paths` を持つ | 行の `phase`（最後の `row_entered` のフェーズ）・`entered`（フェーズ → 番号）・`implementing_seq`・`drift`・`review`・`spec_paths`。1 行の 1 フェーズに 1 件（I9・I16）。`implement` の記録が I13 のグラフの「実装の開始」 |
| `row_drift_reviewed`（新設） | レーン（`scope: row`） | conductor | `reason`（続けると判断した理由） | 行の `drift_reviewed`。`review` が真の行は、これが無いと実装の工程を始めない |
| `lane_held`（新設） | 計画（`scope: row`。行のキーはレーンの名前） | conductor | `lane`・`row`・`phase`・`waiting`・`held_seq`（レーンの事象の番号） | 畳み込まない。`ndf lanes wait` の知らせ |
| `lane_row_ended`（新設） | 計画（`scope: row`） | `row_ended` と同じ（conductor・workflow） | `lane`・`row`・`outcome` | 畳み込まない。`ndf lanes wait` の知らせ（一覧を作り直す時点の 1 つ） |
| `idle_listed`（新設） | 計画（`scope: table`、状態を変えない） | organizer | `items`（`issue`・`title`・`milestone`・`milestone_order` の並び。優先順位の順）・`milestones`・`listed_at`・`ended_seq`（取得を始める前に読んだ計画の最後の `lane_row_ended` の番号）・`fetch_seq`（同じときに読んだ計画の最後の事象の番号）・`fetched_at`（取得を始めた時刻） | 最後の `idle_listed` が今の一覧の出所。作り直すたびに書き、使い回したときは書かない（I20）。（`fetch_seq`, `fetched_at`）が最後の `idle_listed` より古い作り直しは書かない（I7） |
| `idle_adjusted`（新設） | 計画（`scope: table`） | organizer | `pin`（先頭へ出す課題）か `exclude`（外す課題）か `clear`（その課題の調整を消す）と、理由 | 課題ごとの最後の調整。作り直しでも消えない |
| `lane_added`（書き手を広げる） | 計画 | organizer・**workflow** | 今の中身に `idle`（割り当てた一覧の課題の番号）を足す | 今のとおり。`idle` を持つレーンは一覧から割り当てたレーン |
| `row_started`（中身を足す） | レーン | conductor（今のとおり） | 今の中身に `gated: true`（フェーズの待ちを持つバージョンで始めた行）を足す | 行の `gated`。無い実行中の行は更新の前に始めた行で、I13 のグラフでは実装を始めた行と同じく扱う（安全側。決定 14） |
| フェーズの表（新設。`contracts/workflow/phases.json`。事象ではない） | コントラクト | — | フェーズごとに `id`（`design`・`implement`・`release`・`spec`・`verify`・`retrospective`・`backlog`）・`name`（表示名）・`shared`（触る共有のものの 1 文）・`exclusion`（`none`・`after_touches`・`registered_paths`・`organizer_batch`）・`context`（`none`・`weak`・`medium`・`strong`）・`carrier`（`lane`・`organizer`）・`requires`（同じ行の中で先に終わっている必要があるフェーズの並び）。並びが表示の順 | `definition.py` が読み込み、工程の定義の `phase` がこの `id` のどれかか、無い（クリーンアップ）ことを確かめる。`ndf.schema.json` の `phase` の `enum` はこの表の `id` に合わせ、`required` から外す |
| 使い回しの秒（新設。`contracts/limits/parallel-run.idle-reuse.json`） | 上限の設定 | — | `seconds`（既定 1800）・`read_by`（`ndf.progress.plan.idle`） | `refresh` が使い回しの判定で読む（I20） |
| 作り直しの待ちの秒（新設。`contracts/limits/parallel-run.relist.json`） | 上限の設定 | — | `seconds`（既定 600。回答の後の next を止まりとみなす秒 `parallel-run.answer-next` と同じ長さで、オーガナイザーの手が遅れていると読む猶予）・`read_by`（`ndf.progress.plan.run`） | 耐久ワークフローの写し（`snapshot_of`）が、最後の `lane_row_ended` の時刻からこの秒を越えたかを求める（I7） |
| 知らせ `relist_pending`（新しい事象ではない。計画の今の事象 `request_opened` の中身） | 計画 | workflow（耐久ワークフロー。今の `launch_failed`・`halt_failed` の知らせと同じ書き手） | `kind: relist_pending`・`relist`（`relist:<最後の lane_row_ended の番号>`）・`detail`（最後に終わった行と、打つコマンド `ndf lanes idle refresh <計画>`） | オーガナイザーへは、今の `request_opened` の知らせとして `ndf lanes wait` が返す。オーガナイザーは作り直してから、作り直しを待たないと決めたときは作り直さずに `ndf lanes request close` で閉じる。閉じると `idle.relist_pending` が偽になる |

**その時点で有効な一覧は、最後の `idle_listed` の項目から、計画のどれかの行の課題と `exclude` の課題を除き、`pin` の課題を `pin` を書いた順で先頭へ出したものである**（I6）。割り当ては `lane_added` で項目の課題を計画の行に入れるので、一覧から外す事象を別に持たない。

**優先順位**（`idle_listed` を書くときの並び）: (1) マイルストーンの連番（名前の先頭の 2 桁）の昇順。連番の無いマイルストーンは後ろで、名前の昇順 (2) 課題の番号の昇順。`pin` は読むときに (1) より前へ出す。

## 入出力のコントラクト

**`ndf progress next` の結果**（実装の待ちのとき）:

```json
{"tool": "progress", "status": "ok", "summary": "工程 実装 の手前で実装の待ちに入った（after: lracct）。応答を終える（耐久ワークフローが起動し直す）",
 "metrics": {"machine_id": "sprint:…", "held": {"phase": ["implement"], "waiting": {"implement": ["lracct"]}, "stage": ["実装"], "base_sha": "8a657025c…", "seq": 41}}}
```

- `next` を持たない（続けて打つコマンドが無い）。打ち直すと、待ちを書き足さずに同じ形を返す（I2）
- `ndf progress work` がフェーズの境（行がまだ入っていないフェーズの最初の工程）に着いたときも、同じ形で止まる。`ndf progress wait` と `ndf progress next` の手の組み立ては、次の工程がフェーズの境で、行が待ちの行なら、同じ形（`next` 無し）を返す
- 待ちが解けて `drift` が空でないとき（読めず null のときも）、`next` は `row_entered`（`implement`）に `review: true` を書いて工程を始めずに確認の結果を返す。打ち直しても、起動し直されても、記録の `review` から同じ結果を返す

```json
{"tool": "progress", "status": "ok", "summary": "実装の待ちが解けた。待つ間に touches に当たるファイルが 2 件変わった。設計の前提を確かめてから続ける",
 "metrics": {"machine_id": "sprint:…", "drift": ["plugins/ndf/src/ndf/progress/lane/rules.py", "…"]},
 "next": {"command": "ndf progress next sprint:… --drift-reviewed <理由>"}}
```

- 続けないと判断したら、conductor は `next` を打たず、行を中止して同じ課題の行を `--carry` で足す（決定 6）
- 工程を始めたときは、今の結果の `metrics` に `drift`（レーンの `touches` に当たり、`base_sha` から今の `<リモート>/<基のブランチ>` までに変わったファイルの並び。無ければ空）を載せる。待たなかった行は `drift` を持たない

**`ndf progress next` の結果**（確定仕様化のパスの登録の求めと、確定仕様化の待ち）:

```json
{"tool": "progress", "status": "ok", "summary": "工程 確定仕様化 の前に、書く確定仕様のパスを登録する",
 "metrics": {"machine_id": "sprint:…", "register": {"phase": "spec", "stage": "確定仕様化"}},
 "next": {"command": "ndf progress next sprint:… --spec-paths <パス>...", "ask": ["spec-paths"]}}
```

```json
{"tool": "progress", "status": "ok", "summary": "工程 確定仕様化 の手前で確定仕様化の待ちに入った（登録の重なる行: lctx/r1）。応答を終える（耐久ワークフローが起動し直す）",
 "metrics": {"machine_id": "sprint:…", "held": {"phase": ["spec"], "waiting": {"spec": ["lctx/r1"]}, "stage": ["確定仕様化"], "paths": ["docs/specifications/a.md"], "seq": 57}}}
```

- 候補の全部が待つときは `phase` がフェーズの並び、`waiting` がフェーズごとの待つ先になる。確定仕様化が待つ間に検証が順序を満たしていれば、待ちを返さずに検証を始める
- `--spec-paths`（新設。`ndf progress next` の引数）は、確定仕様化に入る行が書く確定仕様のパスか glob を 1 つ以上受ける。確定仕様にすることが無い行は `--spec-paths none` で空の登録にし、重なりを見ずに入る。登録は書いた `row_entered` か `row_held` に残り、打ち直しや起動し直しの後も登録し直さない
- 計画の外のスプリントでは登録を求めない（`Env.hold` が何もしない）

**`ndf lanes status` の結果**: レーンの項目に `touches` を足す。行の項目に、今のフェーズ（`phase`）と、待ちの行だけ `held`（`phase`・`waiting`・`stage`・`since`）を足す。生死の判定に種類 `held` を足す。`metrics` に `idle`（今の一覧の件数と先頭の課題）を足す。

**`ndf lanes wait` の結果**: 知らせ（`items`）に 2 つの種類を足す。`kind: lane_held` の中身は `lane`・`row`・`phase`・`waiting`、`kind: lane_row_ended` の中身は `lane`・`row`・`outcome` である。どちらも計画のステートマシンの事象なので、今の `--after` の番号の系列のまま読める。

**`ndf lanes idle`**（新設）:

| サブコマンド | 引数 | すること | 書き手 |
| --- | --- | --- | --- |
| `refresh` | `<計画> [--milestone <番号>]...` | 使い回せるなら前の一覧を返す（I20）。使い回せなければ、計画の行の課題のマイルストーン（`--milestone` で足す）の開いた Issue のうち、計画の行に無く設計の無いものを優先順位で並べ、`idle_listed` を書く。GitHub を読むだけ | organizer（`caller_actor` で確かめる） |
| `set` | `<計画> (--pin <課題> \| --exclude <課題> \| --clear <課題>) --reason <理由>` | `idle_adjusted` を書く | organizer（同上） |
| `show` | `<計画>` | 今の一覧と空きを返す。GitHub を読まない | （読むだけ） |

```json
{"tool": "lanes", "status": "ok", "summary": "一覧 3 件（先頭 #4052）・空き 2。計画に変化が無いので前の一覧を使った",
 "items": [{"order": 1, "issue": 4052, "title": "…", "milestone": "63 並列の計画・開発ループ・中継の機能", "pinned": false}],
 "metrics": {"listed_at": "2026-11-22T05:30:00Z", "reused": true, "free": 2, "lanes": 4, "cap": 6, "excluded": [4061]}}
```

| 項目 | 決まり |
| --- | --- |
| 基のブランチの参照 | `<リモート>/<基のブランチ>`。リモートは `Git.remote()`（`.ndf/worktree.json` の `remote`、無ければ既定）、基のブランチはブランチ戦略の設定から読む。`origin` を決め打ちしない。読む直前に `Git.fetch_branch`（宛てる参照を明示した refspec `+refs/heads/<基のブランチ>:refs/remotes/<リモート>/<基のブランチ>`）で 1 回取得する |
| 設計の有無 | 「無い」は、基のブランチの参照の `issues/` に、その課題の番号を持つ設計文書が無く、その課題の番号を持つ設計ブランチの開いた Pull Request も無いこと |
| 設計文書の番号 | 既存の `ndf.core.issue_docs.design_issues` の規則に従う（決定 27）。パスが `issues/issue-<番号の並び>-design<スラッシュを含まない任意の文字>.md` の形なら、番号の並び（`issue-` の直後から `-` で区切って続く数字だけの語）のすべて。`issue-4050-4088-design.md` は #4050 と #4088 の設計である。`-design-detail.md`・`-design-model.md` も数え、`issue-4050-design-detail.md` は #4050 の設計である。`issue-` と `-design` の間に数字でない語を挟む名前（`issue-4050-x-design.md`）と、`issues/` の外のパスは数えない |
| 設計ブランチの番号 | head が設計ブランチの接頭辞（`contracts/workflow/progress.json` の `branch_prefixes.design`。今は `design/`）で始まり、残りから `issue-` を 1 つ外した後の、先頭から `-` で区切って続く数字だけの語のすべて（最初の数字でない語で止まる）。`design/issue-2489`・`design/4050-parallel-design-ahead`・`design/4049-4050-x` のどれも当たる |
| Issue の一覧 | マイルストーンの Issue の一覧が Pull Request を含んで返っても、項目に入れない |
| 読み取りの回数 | 1 回の作り直しの呼び出しは、(1) 計画の行の課題（重複を除く）の所属のマイルストーンをまとめて引く回数 + (2) マイルストーンごとの開いた Issue の一覧のページ数 + (3) 開いた Pull Request の一覧のページ数で、計画の行の数にも時間切れの回数にも比例しない。使い回したときは 0 回（決定 24） |
| `free` | マシン全体の上限 − 稼働中の数（`machine.count` と同じ数え方。0 未満は 0） |
| 書き手の確かめ | `refresh`・`set` は `caller_actor(os.environ)` で書き手を決める。(1) `NDF_RELAY_PLAN` があれば `conductor`、(2) `NDF_LANES_RUN` があれば `workflow`、(3) `launch_records.unattended` が真なら `conductor`、(4) どれも無ければ `organizer`。(1)〜(3) は事象の `actors` で断られ、`refused`・終了コード 1 を返す（決定 23） |
| 失敗 | `refresh` が GitHub を読めない・基のブランチを取得できないときは `stopped`・`work_stopped` で、前の一覧を残す（`idle_listed` を書かない）。読むマイルストーンが 1 つも無ければ `stopped`・`precondition` で、`--milestone` を付ければ作れる。上限を読めなければ `free` を null にして `warnings` に理由 |

**割り当てで足すレーン**:

| 欄 | 値 |
| --- | --- |
| 名前 | `i<課題の番号>`（同じ名前があれば `i<番号>-<n>`） |
| `input` | `{"kind": "sprint", "issues": [<番号>]}` |
| `touches` | 空 |
| `after` | 同じリポジトリの終わっていないレーンのすべて |
| `repo` | 計画のリポジトリ |
| `idle` | 課題の番号 |

`after` と名前は、割り当ての書き込みが取った計画の排他の中で読んだ最新の計画から組む。`idle` を持ち `touches` が空のレーンは、`touches` が未確定として実装を始めない（I1）。

## 処理の流れ

### 実装の手前の待ちと、待つ間のスロット

```mermaid
sequenceDiagram
  participant WF as 耐久ワークフロー
  participant C as レーン B の conductor
  participant P as ndf progress next と<br>ステートマシン
  participant O as オーガナイザー
  WF->>C: 行 r1 を始める（after: A を見ない）
  C->>P: next（設計のフェーズ）
  P-->>C: 設計承認ゲート → 設計 PR のマージ
  C->>P: next（最初の implement の工程の手前）
  P->>P: fetch してから <リモート>/<基> を読む（計画の排他の外）
  P->>P: 計画の排他の中で implementation_wait → [A]、row_held と lane_held
  P-->>C: held（応答を終える。ラッパーは動いたまま）
  P-->>O: wait が lane_held を返す
  O->>P: ndf lanes idle refresh（計画に事象が載ったので作り直す）
  WF->>P: 読み直し: 空きが 1 以上なら一覧の先頭 #N を lane_added（workflow）
  WF->>WF: 次の読み直し: レーン iN の行を始める（上限の判定を通す）
  Note over WF,P: A の行が終わる（row_ended と lane_row_ended）
  WF->>C: B の implementation_wait が空 → 既存の席のまま起動し直す（next → row resumed）
  C->>P: next
  P->>P: fetch・rev-parse・diff で変わったパスを読み、排他の中で drift と review で row_entered
  P-->>C: drift が空でなければ確認の結果（工程を始めない）
  C->>P: next --drift-reviewed <理由>
  P-->>C: 工程 実装 を始めた（drift: 変わったファイル）
```

1. 行を始める判定は、スプリントの行なら `after` を見ない。`row start` の書き込みの検査（I13）は通すが、スプリントの行のレーン全体を指す `after` の辺は、行ごとに、行の開始でなくその行の実装の開始で切り替える（I5）。A と B が同じファイルを触り `B.after=[A]` で両方が未着手のとき、B を先に設計へ起動しても、B が実装を始めるまで A の末尾から B の行への辺が残るので、起動は通る
2. `next`（`ndf progress work` の続けての流しも同じ）は未着手の工程を始める前に、その工程のフェーズにこの行がまだ入っていなければ `Env.hold` を呼ぶ
3. `Env.hold` は、まず DB だけで `phase_wait` を求め、Git を読むかを決める。今の待ちがあり待つ先が残る行は、Git を読まずに今の待ちを返す。待ったことが無く待つ先も無い行は、Git を読まずに計画の排他の中で確かめ直して `row_entered` を書く。Git を読むのは、新しい実装の待ちを書く行（`base_sha` が要る）と、実装の待ちが解けた行（変わったファイルが要る）だけである。その行は、計画の排他の外で `Git.fetch_branch`・`rev-parse` を打ち、解けた行は `git diff --name-only` も打つ。その後、計画の排他の中で最新の計画とレーンを読み直して、待ちか入るかを書く。排他の中で Git を読まない。排他の中の判定が排他の外の判定と違い、要る Git を読んでいなかったときは、書かずに排他を抜けて 1 回だけ初めからやり直す
4. 耐久ワークフローの読み直しの手の順は、終わったレーンのラッパーを止める手 → 行を始める手 → 回答の後の next と待ちの起動し直し（1 行に 1 つ。I10） → `/goal` の入れ直し → 中止 → 割り当て → 計画の完了、である。待ちの起動し直しの条件は `phase_wait` が空であることで、読み直しのたびに最新の計画から求める。起動は今の続きの起動（`seated=True`）で、上限の判定を通さない（決定 15）。起動が決まった回数続けて失敗したら、打ち直さずに `launch_failed` と同じ形で知らせる
5. 全行が終わったとき（`snap.complete`）も、終わったレーンを止める手を、割り当て・作り直しの待ち・完了のどれよりも先に見る。止める手には、止める手が尽きた知らせ `halt_failed` と、止め直しの待ちを含む。止めた後の読み直しでスロットが空き、割り当てが打たれる（決定 26）
6. 割り当ては、それより前の手が 1 つも無く、空きが 1 以上で、計画が `running` のときだけ打つ。計画の排他を取った後に最新の計画を読み、一覧の先頭が観測した課題と同じことを確かめてから、その状態から `after` を組んで 1 つの `lane_added` で書く。違えば書かずに「観測が古い」と返し、失敗に数えずに読み直しへ戻る。計画の決まりで断られたら項目を残し、その課題を観測をまたいで覚えて飛ばし、同じ課題で 1 回だけ知らせる
7. オーガナイザーは、次の 4 つの時点で `ndf lanes idle refresh` を打つ。計画を始めたとき・`lane_row_ended` を受けたとき・`lane_held` を受けたとき・`wait` が知らせ無しで待つ時間の上限で返ったとき。最後の 2 つの時点では、計画に事象が載っていれば作り直し、載っていなければ決まった秒の間は使い回す（決定 24）。設計承認の回答を届ける前に、オーガナイザーはそのレーンの `touches` を設計の結果の触るファイルに置き換え、`after` を重なるレーンだけに絞る。打つのは `ndf lanes set <計画> <レーン> --touches <場所>... --after <重なるレーン>... --reason <理由>` である。重なるレーンが無ければ、`--after` を値無しで渡して空にする

### リリースの後（順序と排他）

同じリポジトリの 2 本のレーン A・B が、同じ時期に実装をマージした例。

```mermaid
sequenceDiagram
  participant A as レーン A の conductor
  participant B as レーン B の conductor
  participant P as ndf progress next（Env.hold）
  participant WF as 耐久ワークフローと<br>オーガナイザー
  A->>P: next（クリーンアップ → デプロイ）
  P-->>A: リリース承認ゲートの質問とリリースのリクエスト（応答を終える）
  B->>P: next（クリーンアップ → デプロイ）
  P-->>B: 同上（どちらも待たない）
  WF->>WF: オーガナイザーが 2 本のリクエストを 1 本のリリースにまとめ、ndf lanes release で両方を閉じる
  WF->>A: 回答の後の next（既存の席のまま）
  A->>P: next → 確定仕様化の登録を求める → --spec-paths docs/specifications/a.md
  P-->>A: row_entered（spec）。確定仕様化を始める
  WF->>B: 回答の後の next
  B->>P: next → --spec-paths docs/specifications/a.md
  P-->>B: spec は A と重なる。検証が順序を満たすので row_entered（verify）で検証を始める
  B->>P: 検証の後の next → 振り返りは検証の後なので始める
  B->>P: 振り返りの後の next → 残るのは spec と棚卸し（spec の後）。spec が重なる → row_held（応答を終える）
  A->>P: 確定仕様化の後の next → row_entered（verify）（A は spec を出た）
  WF->>B: phase_wait が空 → 既存の席のまま起動し直す
  B->>P: next → row_entered（spec）→ 確定仕様化 → 棚卸し
```

- B は確定仕様化が A と重なる間も、順序の上でその後ろに無い検証と振り返りを止めない。棚卸しは振り返りと確定仕様化の両方を終えた後にだけ候補に入る
- 承認ゲートの回答を待つ間は、今のとおり別の工程を始めない（決定 17・決定 21）

## テスト設計

| 受け入れ条件・不変条件 | どの振る舞いで縛るか | どう壊したら落ちるべきか |
| --- | --- | --- |
| #4050 の 1 | `after: [A]` の B のスプリントの行が、A の行が実行中で `touches` が重なっても `wakeable_lanes` に入り、耐久ワークフローが始めて設計のフェーズを流す。A と B が両方とも未着手のときに B を先に始めても `row start` が I13 で断られない。上限 1・計画の並び B、A では A を先に始め、B は A の行が始まった後に始める。B の先頭の行が実装を始めた後に A へ未着手の行を足し、B の 2 行目を設計へ起動しても断られない | スプリントの行でも `after` を見るように戻すと落ちる。グラフの切り替えを行の開始のままにすると、B を先に始める順で落ちる。切り替えを先頭の行だけで決めると 2 行目で落ちる。空きで絞らずに B を先に始めると、上限 1 で A が始まらずに落ちる |
| #4050 の 2・I1・I2 | `next` が最初の `implement` の工程（`standard`・`legacy-refactor`・`light` は実装、`operation`・`documentation` は計画）を始めず `held` を返し、`row_held` が 1 件。打ち直しても 1 件のまま。`ndf progress work` が境まで進むと止まり、`ndf progress wait` が `held` を `next` 無しで返す。一覧から割り当てたレーンは、`after` を満たしても `touches` が空なら待つ | 工程の名前で区切ると `light` と `operation` で落ちる。打ち直しのたびに書くと 2 件目で落ちる。未確定の `touches` を見ないと落ちる |
| #4050 の 4・I9・I10 | 待つ先が空になった読み直しで、起動し直しの手が既存の席のまま（上限の判定を通さず、上限 1 をその行自身が使っていても）1 回だけ打たれる。空になる前は打たれない。`lanes set` で `touches` だけを合わせた後の読み直しで打たれる。起動が `attempts` 回続けて失敗するとオーガナイザーへ 1 回知らせ、打ち直さない。依存を確かめた後、`row_entered`（`implement`）を書く前に `lanes set` で満たしていない `after` を足すと、実装を始めず待ちになる。回答の後の next と待ちの起動し直しが同じ行で当たると手が 1 つ | 上限の判定を通すと上限 1 のテストで永久に待って落ちる。同じ待ちで 2 回打つと落ちる。`row_resumed` で待ちを解くと中断のテストで落ちる。確かめと記録を別のトランザクションにすると割り込みのテストで落ちる |
| #4050 の 5 | 待ちの間に `touches` に当たるファイルを基のブランチへ足した後の `next` の `drift` にそのファイルが載り、当たらないファイルは載らない。待たなかった行は `drift` を持たない。`drift` が空でないとき最初の `next` は工程を始めず、`--drift-reviewed` の後にだけ始める。待ち始める前に追跡参照が古くても、待ち始める前に入った変更は載らない。リモート名が `origin` でない作業場所でも同じ | `base_sha` を見ずに全差分を出すと落ちる。取得せずに `rev-parse` すると古い参照のテストで落ちる。`origin` を決め打ちすると別名のリモートで落ちる |
| #4050 の 6・I4 | `after` の無いレーン・満たしたレーン・計画の外のスプリントで、工程の順と `next` の結果が今と同じ（工程の並びの変更を除く） | 待ちの判定が `after` の有無に依らず書くと落ちる |
| #4050 の 7・I4 | 開発ループの行は `after` を満たすまで `wakeable_lanes` に入らない | 開発ループの行も始めると落ちる |
| #4050 の 8 | `ndf lanes status` のレーンに `touches`、待ちの行に `held`（待つ先・工程・時刻）が載る。`row_resumed` の後も `held` は残り、`row_entered`（`implement`）の後に消える | `row_held` の有無だけで決めると実装を始めた後の行で落ちる。`row_resumed` で消すと起動し直しの後に落ちた行で落ちる |
| #4050 の 9 | 差し替えた GitHub で、`refresh` が計画の行に無く設計の無い開いた Issue だけを、先頭へ出した項目 → 連番 → 番号の順で並べ、外した項目を作り直しでも外したまま。まとめた設計文書（`issue-4049-4050-design.md`）の課題、詳細設計だけを持つ（`issue-4050-design-detail.md`）課題、設計ブランチの開いた PR の課題、一覧に混じった PR を除く。書き込みの呼び出しが 0 回 | 計画の行の課題を除かないと落ちる。設計 PR の開いた課題を残すと落ちる。設計文書の番号を `-design.md` だけで数えると、詳細設計だけを持つ課題で落ちる。並びを番号だけにすると連番の違う 2 件で落ちる |
| #4050 の 10・I6・I18 | `show` が先頭へ出した項目を先に出し、割り当てで計画に入った課題を除き、`free` が上限 − 稼働中の数。conductor・workflow の書き手で `idle_listed`・`idle_adjusted` を書くと断られる | 書き手を見ないと落ちる |
| #4088 の 4・I18 | 書き手のマーカーごとに CLI の `ndf lanes idle set`・`refresh` を打つ。`NDF_RELAY_PLAN`・`NDF_LANES_RUN`・`NDF_AI_CHILD`・`NDF_FACTORY_RUN`・`NDF_ORGANIZER_DIR` のどれかがある環境では `refused`、どれも無い環境では通る。`ndf lanes run` が起動した子のプロセスが `NDF_LANES_RUN` を受け継ぐ | `NDF_RELAY_PLAN` だけを見ると `NDF_LANES_RUN` の環境で落ちる。`ndf lanes run` がマーカーを置かないと子のプロセスのテストで落ちる。CLI が書き手を `organizer` に決め打ちすると落ちる |
| #4050 の 11 | 実装の待ちに入ると `wait` が `lane_held` を 1 回返し、同じ番号の後の `wait` では返さない。行が終わると `wait` が `lane_row_ended` を返す | `NOTICE_KINDS` に足さないと落ちる。行の終わりで計画へ書かないと落ちる |
| #4050 の 12・I7 | 空き 1 以上・一覧が空でない・始める行が無い読み直しで、先頭の課題のレーンが 1 本足され（`touches` 空・`after` は同じリポジトリの終わっていないレーンのすべて）、一覧から外れる。空き 0・一覧が空・`paused`・中止・始める行がある読み直しでは足さない。足したレーンは次の読み直しで設計から始まる。観測の後に `idle set --pin` か `plan pause` が入ると、割り当ては書かずに読み直しへ戻る。断られた課題は知らせが 1 回・打ち直しが 0 回で、次の読み直しで一覧の次の項目が割り当てられる | 割り当てを始める行より先にすると落ちる。1 回で 2 本足すと落ちる。`after` を空にすると I13 の検査で落ちる。観測のスナップショットから足すと割り込みのテストで落ちる |
| #4088 の 3・I7 | 上限 1 で最後の行を終えたラッパーが動いていて一覧に次の課題があるスナップショットで、耐久ワークフローが先にそのラッパーを止め、止めた後の読み直しで割り当てを打つ。最後の行の後、作り直しが済むまで計画を完了しない | 割り当ての分岐を先に見ると空き 0 で眠り続けて落ちる。作り直しの前の空のスナップショットで閉じると落ちる |
| #4088 の 5・I20 | 差し替えた GitHub と時計で、計画に事象の無いまま `refresh` を続けて 5 回打つと、GitHub の読み取りと基のブランチの取得は最初の 1 回分だけで、2 回目以降は `metrics.reused` が真で `idle_listed` を書かない。時計を決まった秒より先へ進めた次の `refresh` は作り直す。計画に事象（`lane_row_ended` など）が載った後の `refresh` は秒によらず作り直す。1 回の作り直しの読み取りが、計画の行の課題の所属をまとめて引く回数 + マイルストーンごとのページ数 + PR の一覧のページ数に収まる | 使い回しの判定を外すと 5 回分の読み取りで落ちる。秒だけで判定すると事象の後のテストで落ちる。行ごとに GitHub を読むと回数で落ちる |
| #4050 の 17・I16 | 工程の定義の `phase` が 7 つの値のどれかで、クリーンアップだけが `phase` を持たない。フェーズの表に無い値の工程の定義と、`requires` が輪を作る表は読み込みで断られる。全モードでクリーンアップがマージの直後（本番の承認を取るリポジトリではデプロイの直後。2026-11-30 に #4409 の決定 6 と合わせて直した）にある。確定仕様化をデプロイの後ろへ移すことは、2026-11-30 に #4881 へ分けた | 値を表と確かめないと未知の値のテストで落ちる。クリーンアップに `phase` を残すと落ちる |
| #4050 の 19・I14・I15 | 確定仕様化に着いた行の最初の `next` が記録を書かずに登録を求める結果を返す。`docs/specifications/a.md` を登録した A と `b.md` の B は同時に入る。`a.md` を登録した C は A が確定仕様化を出るまで待ち、待つ間に順序の許す検証を流す。`--spec-paths none` は重なりを見ずに入る。計画の外のスプリントは登録を求められない | 登録を見ずにリポジトリで 1 本にすると B のテストで落ちる。glob を比べないと `docs/specifications/*.md` の登録で落ちる。待つ行が確定仕様化を占めると C の後ろの行が輪で止まって落ちる |
| #4050 の 21 | リリース承認ゲートに同じリポジトリの 2 本の行が着くと、どちらも待たずにリリースのリクエストを書き、オーガナイザーの 1 回の `ndf lanes release` で両方が閉じる（今のまとめたリリースのテストが通る）。フェーズの表の `context`・`carrier` が本文の「コンテキストの依存と担い手」の表と同じ | リリースの手前で行を待たせると 2 本目のリクエストが書かれず落ちる |
| I5・I13 | 別の場所を触る A・B が両方とも実装を始めた後に、B の `touches` を A と重なる値にして `after: [A]` を足すと断られ、A の行が終わった後なら通る。実装の前に中止した C を経由する組と、`gated` を持たない更新の前の実行中の行の組も断られる。今の I13・I19 のテストが通る（現状固定のテストのうち後続のスプリントの行が `running` の組は、後続の行に `row_entered`（`implement`）を持たせた入力へ書き直す） | 実行中の行を起点に採ると落ちる。`row_entered`（`implement`）の有無だけで設計中と読むと更新をまたぐ組で落ちる |
| I17 | 行の中で動く工程は高々 1 つで、`requires` を満たさない工程は候補にならない。振り返りは検証の前に始まらず、棚卸しは振り返りと確定仕様化の両方の後にだけ始まる。`light` の棚卸しは確定仕様化を持たなくても始まる。承認ゲートの回答を待つ間は別の工程を始めない | 持たないフェーズを未完と読むと `light` で落ちる。回答の待ちの間に候補を流すと落ちる |
| #4050 の 13・14、#4088 の 6・7 | 手順書と要求の文言はテストで縛らない（AGENTS.md の DON'T）。ドキュメントレビューで、手順書の変更が #4050 の提供する振る舞いだけを書くか（決定 25）、受け入れ条件 4 と事象 E6 が 1 通りか（決定 15）を読み合わせる | — |
| #4050 の 15 | 入れた後の計画の記録から待った時間を数え、課題へ書く（リリース後の手動確認） | — |
| #4050 の 3・16・18・20、#4088 の 1・2、I3・I8・I11 | 範囲外（#4050 の 3・16 と #4088 の 1・2 と I3・I8・I11 は #4091、18 は #4211、20 は #4210）。この設計ではテストを書かない | — |

## 外部の調査

| 種類 | 調べるか | 理由 |
| --- | --- | --- |
| 標準・仕様 | 調べる | 一覧の作り直しの読み取りを減らす方法として、GitHub の REST API の条件付きリクエストの決まりを確かめる（決定 24） |
| 主要な製品 | 調べる | CI の主要な製品が、ステージの前後とジョブの依存、共有の資源の排他をどう分けているかを比べる |
| ライブラリとサービス | 調べる | 計画の耐久ワークフローが使う DBOS のキューで、条件を待つ起動と同時実行の制御が足りるかを確かめる |

### 標準・仕様

| # | 標準・仕様 | 何を定めているか | 設計への反映 | 出典 |
| --- | --- | --- | --- | --- |
| STD1 | GitHub REST API の条件付きリクエスト | 応答の `etag` を次の呼び出しの `if-none-match` に渡し、変わっていなければ `304 Not Modified` が返る。304 は認証した呼び出しなら主要なレート制限に数えない。ポーリングは必要な頻度だけ、決まった間隔で行う | 決定 24 の比べた候補。304 でも呼び出しの回数は減らないので採らず、計画に変化が無い間は呼び出さない形にした | https://docs.github.com/en/rest/using-the-rest-api/best-practices-for-using-the-rest-api （2026-11-29） |

### 主要な製品

| # | 製品 | どう解いているか | 設計への反映 | 出典 |
| --- | --- | --- | --- | --- |
| PRD1 | GitLab CI の `needs` | ジョブが依存するジョブだけを名指し、前のステージのすべてのジョブを待たずに始まる（「Jobs start as soon as their dependencies finish without waiting for pipeline stages to complete」）。ステージの並びと依存の図を分ける | 決定 1・決定 7・決定 8・決定 17。待つ範囲を、行全体ではなく依存する部分（実装のフェーズ）だけにする | https://docs.gitlab.com/ci/yaml/needs/ （2026-11-22） |
| PRD2 | GitHub Actions の `concurrency` | 同じグループのジョブかワークフローは同時に 1 つだけ動き、後から来たものは保留で待つ（「there can be at most one running job or workflow in a concurrency group at any time」） | 決定 7・決定 16 の比べた候補。リリースは今の「まとめたリリース」で 1 本ずつ流す共有の資源のままにする | https://docs.github.com/en/actions/how-tos/write-workflows/choose-when-workflows-run/control-workflow-concurrency （2026-11-22） |

### ライブラリとサービス

| # | 候補 | バージョン | ライセンス | 最後のリリースの日付 | 終了のアナウンス | 要件を満たすか | 出典 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| LIB1 | DBOS Transact（Python）のキュー | 3.4.0（`plugins/ndf/pyproject.toml`） | MIT | 確かめられなかった | 無し | 一部。キューは同時実行の数と起動の速さを絞れるが、任意の条件（`after` を満たす・空きがある）を待つ起動と、優先順位の付いた一覧は持たない。待ちと割り当ては今の耐久ワークフローの読み直しで判定し、DBOS は今のまま読み直しの耐久性だけに使う | https://docs.dbos.dev/python/tutorials/queue-tutorial （2026-11-22） |

### 確かめられなかったこと

| 対象 | 試した手段 | 結果と理由 |
| --- | --- | --- |
| DBOS の最後のリリースの日付 | 試していない | 依存のバージョンは既に固定しており、この設計は DBOS の使い方を変えないため、取得を省いた |

調べた量: 候補 4 件・取得の試み 4 回。
