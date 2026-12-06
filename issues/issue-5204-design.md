# cross-review: 止まったレビューを、レーンの conductor とオーガナイザーが決めた内容で先へ進める（#5204）

これまで、cross-review は番号の付いた指摘（必ず人の承認が要る操作に当たる指摘）や延長ラウンドの使い切りで止まると、判断を利用者へ戻していた。利用者が答えても、その答えをレビューへ戻す経路が無く、単位のレビューが止まり続けた。この設計では、番号の付いた指摘も修正担当へ渡す。止まったときは、呼び出した AI（レーンの conductor、決められなければオーガナイザー）が指摘ごとの判断を記録する。打ち直すと、その判断で指摘が閉じるか、ラウンドが 1 つ足されて回る。判断で足すラウンドが上限に達したラウンドの区分では、決められない指摘を承認資料に載せて閉じる（テストの失敗は理由を付けて見送る）。そのため、どの経路でも止まり続けない。ただし、秘密の漏えいなど実害を確かめた不具合は、承認資料に載せて閉じる扱いにしない。直るまでレビューを完了にせず、別の上限まで直させる。それでも直らなければ、完了にしないまま承認ゲートへ進める。この設計では、実害の残る単位はスプリントのブランチへ取り込まない。スプリントの PR に実害が残るときは、リリース承認ゲートが本番への配布の承認を受け付けない。差し戻しの後のレビューで、実害が直ったか、実害が無かったと相手役の全員が今の head で確かめるまで、配布を止める。PR #5198 が足す、延長ラウンドを使い切って止まった工程の続け方を利用者へ問う経路（要求仕様の H7）も、同じ判断の順（レーンの conductor → オーガナイザー → ラウンドを 1 つ足す）へ置き換え、AI が利用者の設定を書き換える選択肢（`extend`）を無くす（決定 11）。この部分は #5198 が `main` へマージされた後に実装する（決定 12）。採らなかった案は「決定の記録」に、外部の調査を省いた理由は末尾にある。

省いた文書: スプリント実行計画（課題のまとまり 1）

## 今の姿

何が起きたか・目的・受け入れ条件は要求仕様書（[issue-5204-requirements.md](./issue-5204-requirements.md)。要求の正）にある。この文書は「どう解くか」と「なぜその解き方か」だけを書く。

要求仕様の 2 つの報告（#5185 と #5181）は、根本原因が同じなので 1 本の要求仕様書にまとめてある。共通の原因は、cross-review が止まったときの判断を「人」が行う前提で作られ、AI が決めた内容をレビューへ戻す入口を持たないことである。

これまで、cross-review の止まり方は次の図の 6 か所で人へ戻っていた（図の H1〜H6 は要求仕様の「今の姿」の表の番号）。

```mermaid
flowchart TB
  R["ラウンド<br>相手役のレビュー → 修正担当の修正 → 関連するテスト"]
  J{"指摘の振り分け"}
  F["修正担当が直すか<br>理由を付けて見送る"]
  K["番号の付いた指摘（H1）<br>修正担当へ渡さない"]
  E{"終わり方の判定"}
  H(["人へ戻す<br>H1・H2: held_finding<br>H3: no_extension_round<br>H4: max_rounds<br>H5: test_failed<br>H6: mvv_unresolved"])
  OK(["次の工程へ"])
  R --> J
  J -- "通常の指摘" --> F --> E
  J -- "C・P の番号" --> K --> E
  E -- "欠けが 0 件" --> OK
  E -- "欠けが残る" --> H
```

この文書で「区分」は 3 つの別のものを指すので、次の呼び名で書き分ける。

| 呼び名 | 何か | 例 |
| --- | --- | --- |
| ラウンドの区分 | cross-review が通常ラウンド・延長ラウンド・判断で足すラウンドを数える単位。`--round-pool` に渡す名前で分かれ、渡さない起動は既定の区分（空の名前）で数える | `implement.g0.r0` |
| 見送りの区分 | 修正担当が指摘を見送ったときに付ける理由の種類（結果の `defer`） | `needs_decision`・`gate` |
| 質問の分類 | レーンの質問（`AskUserQuestion`）に付く分類の接頭辞 | `ndf-ask:redline:C1` |

上限を数えるのは、どれもラウンドの区分ごとである。見送りの区分ごとには数えない。

この文書の MVV は、プロジェクトの使命と価値の宣言で、利用者が承認するものである。NDF は、PR が承認済みの MVV に従うと判定すると、承認ゲートを自動で省ける（MVV 判定）。cross-review の指摘は「MVV の記録」に行として書かれ、承認ゲートを省かない保留の行が 1 件でもあれば、承認ゲートは MVV 判定で省かれない。

設計に要る今の構造は次のとおりである（パスの起点は `plugins/ndf/src/ndf/`）。

| 場所 | 今の振る舞い |
| --- | --- |
| `domains/crossreview/journal.py` の `_blocking` | 番号の付いた指摘（`redline`）は、重さによらず修正担当へ渡さず、収束も止めない |
| `domains/crossreview/finish_decide.py` の `_finish` | 番号の付いた指摘を欠けにしない。`stop_on_hold` が真なら、直していない番号の付いた指摘と、見送りの区分 `needs_user` の見送り・見送りの区分の無い見送り・知らない区分の値の見送りを欠け `held_finding` にする。予備延長枠を使い切ったら欠け `no_extension_round` で止める |
| `core/route/launch_scripts.py` の `UNIT_REVIEW` | 単位のレビューの起動に `--stop-on-hold` を付ける |
| `domains/crossreview/rounds_decide.py` の `plan`・`next_slot` | 延長ラウンドの数をラウンドの区分ごとに数える。予備延長枠を足す手段は、既定のラウンドの区分での承認ゲートの変更要求（`--gate-rejections`）だけである。`plan` は起動の扱いを、判定待ちのラウンド（`PENDING`）・最初の起動（`FIRST`）・変更要求の後の掛け直し（`REJECTED`）・前回の結果の再利用（`REUSE`）・最後のラウンドから決める扱い（`RERUN`・`RESUME`）の順に決める |
| `progress/folding.py` の `StepProgress` | ラウンドの区分の名前の世代と戻し回数は、承認ゲートの変更要求・開き直し・未了への戻しで進む。工程のやり直し（`ndf progress retry`）では進まない |
| `progress/plan/__init__.py` の `answerable_request` | `--by organizer` で記録できる回答は、レーンへ戻す `returned` だけである |
| `domains/records/mvv_decide.py` の `judged_findings`・`review_holds` | 番号の付いた指摘は、終わり方によらず MVV の記録に `redline` の行として書かれ、設計承認ゲートを省かない保留になる |
| `progress/gate/asking.py` の `material` | 承認資料の「MVV 判定」の欄に保留の件数と本文を載せる。リリース承認ゲートは保留を読まない（#4105 で扱う） |

#5198 がマージされると、次の構造も入る（この文書を書いた 2026-12-04 の時点では `main` に無く、PR #5198 の head で読んだ）。

| 場所 | #5198 のマージ後の振る舞い |
| --- | --- |
| `progress/run_failed.py` の `recovery_target`・`recovery_of` | 設計 PR のドキュメントレビューのテンプレートが `no_extension_round` で止まると、結果に `metrics.recovery` を載せる。選択肢は `extend`（元の clone の `.ndf/review.json` の `limits.extension_rounds` を書き換えて打ち直す。推奨）・`reopen`（前の工程に戻す。戻せる工程ごと）・`cancel`（スプリントを中止する）で、`ask_source` に質問の分類 `ndf-ask:redline:C7` を入れる。未解決の指摘も未完了の検査も無ければ `sign_off` を真にする |
| `progress/recover.py` の `run_recover`・`_checked_answer`・`_apply` | `ndf progress recover <ID> <工程> --stop --choice --by --via chat\|lane` の本体。回答を事象 `recovery_answered` に記録し、`extend` なら設定を書き換え、工程を動かす。`--by` は自由な文字列で、`--via lane` なら `--answer-id` に質問のリクエストの ID を受ける |
| `contracts/review_gaps.py` | 延長枠切れの欠けの名前を `extension_rounds>=<続けるのに要る値>` にし、最後の修正を相手役が読んでいない欠け `unreviewed_fix`（名前 `last_round`）を足す。この文書の欠けの名前 `rounds` は、#5198 のマージ後はこの名前を指す（決定 12） |
| `skills/progress-tracking/SKILL.md` の節「延長ラウンドを使い切って止まった工程の続け方」・`skills/development-workflow/references/approval-answer.md` の `stopped` の行 | `metrics.recovery` があれば、`AskUserQuestion` で利用者に問い、回答を `recover` で適用する手順。レーンでは hook の guard `ask-forward` が質問をオーガナイザーへのリクエストへ写す |

## 文脈と制約

- 人の承認は、設計承認ゲートとリリース承認ゲートの 2 つだけで取る。承認ゲートを足さない（要求仕様の「含まない」と共通原則）
- 共通原則の「必ず人の承認が要る操作」の表（C1〜C8）は変えない
- 環境の不備による停止（`precondition`・`deps_missing`・`work_stopped`・`wait_timeout`・`infra_wait`・`mvv_record_failed`）の扱いは変えない
- cross-review は `progress/` を読まない（依存は `progress` → `ndf cross-review` の一方向。確定仕様 [cross-review-round-pools.md](../docs/specifications/cross-review-round-pools.md) の「外部連携」）
- 承認ゲートの変更要求で工程に入り直したときのラウンドの区分の名前の進み方（`<工程の id>.g<世代>.r<戻し回数>`）は変えない（受け入れ条件 17）
- 後方互換は求めない（MVV の Value 4「普及のフェーズに入るまで、後方互換は求めない」）。`--stop-on-hold` と欠けの種類 `held_finding` は残さずに消してよい
- 修正担当は PR のファイルを直してコミットするだけで、秘密の値・ruleset・本番の設定をその場で変えない（要求仕様の前提 2）
- この設計では、番号の付いた指摘も修正担当へ渡るので、承認より前に、認証・利用者のデータなどを扱うコードの修正と、その関連するテストが走るようになる。レビューの中の確かめで AI が実環境へ向けて打つ操作は、次のとおり今から増やさない
  - `ndf cross-review run` が走らせる関連するテストは、今と同じ経路である。マージ先の設定（`test.suites`）のコマンドを手元の作業場所で起動し、テストへ渡す環境変数は既定の一覧とマージ先の `test.env_allow` で絞る（`round_tests.py`）。この設計は、走らせるテストの範囲も、実行の仕方も、渡す環境変数も変えない
  - そのため、関連するテストが実環境へ接続できるかは、利用者が `test.env_allow` に何を許したかで決まり、今の実行側はそれを確かめない。承認の前に走らせてよいテストを実行側で確かめ、確かめられないテストを承認資料へ渡す仕組みは、番号の付いた指摘に限らずすべての指摘の修正に関わるので、この設計の範囲の外として https://github.com/devbasex/ai-plugins/issues/5288 で扱う
  - 修正担当は、移行・データの修正・検証のコマンドを実環境や利用者のデータへ向けて打たない（今の指示のとおり、テストも自分では打たない）
  - 実環境で保護対象（共通原則の C1〜C4・C7 の対象）を操作しないと確かめられない指摘は、レビューの中で確かめない。修正担当は見送りの区分 `gate` で閉じ、承認資料に載せる。人が承認ゲートで、その操作と対象を承認の範囲に含めるかを決める
- AI は利用者の設定（`.ndf/`）を承認なしに書き換えない（共通原則の C7）。#5198 の `extend` は元の clone の `.ndf/review.json` を PR を通さずに書き換えるので、承認ゲートでも人が見ない
- H7 の経路の書き換えは #5198 のマージを前提にする。#5198 は利用者がリリースを承認済みで、この設計の実装の前に `main` へ入る（決定 12）

## 解き方の全体像

```mermaid
flowchart TB
  S(["cross-review が止まる<br>未解決の指摘・テストの失敗<br>MVV に反する指摘・判断の要る見送り"])
  C{"呼び出した AI が<br>指摘ごとに決める"}
  O{"オーガナイザーが<br>決める（レーンだけ）"}
  L{"判断で足すラウンドの<br>上限に達したか"}
  D["指摘の判断を記録<br>ndf cross-review decide"]
  A["打ち直す"]
  X(["判断で指摘が閉じる<br>直す・ラウンドなら 1 ラウンド回る"])
  S --> C
  C -- "決めた" --> D
  C -- "決められない" --> O
  O -- "決めた" --> D
  O -- "決められない・送れない" --> L
  L -- "上限の内" --> R1["ラウンドを足す"] --> D
  L -- "上限に達した" --> G["上限に達したときの既定の選択<br>（承認ゲートで見る・テストは直さない）"] --> D
  D --> A --> X
```

- この設計では、番号の付いた指摘も通常の指摘と同じく修正担当へ渡り、直すか理由を付けて見送るかで閉じる。番号は MVV の記録と、承認資料の新しい欄「承認ゲートで見る指摘」に残る
- この設計では、cross-review は止まっても人へ戻さず、結果の欠けに「呼び出した AI が判断する指摘」を並べる。呼び出した AI は、指摘ごとに「直す」「直さない（理由）」「ラウンドを足す」「承認ゲートで見る」のどれかを `ndf cross-review decide` で PR の状態の保存先に記録する
- この設計では、レーンの conductor は、決められない指摘を `ndf lanes consult open` でオーガナイザーだけへ送り、`consult wait` で回答を待って `consult apply` で適用する。オーガナイザーは利用者へ中継せずに選択肢を選び、`ndf lanes answer --by organizer` で記録する
- この設計では、決められないときに記録する選択を、ラウンドの区分の状態で 1 つに決める。決められないときとは、オーガナイザーも決められない・送れない・並列開発計画の外のときである
  - 判断で足すラウンドの上限の内なら「ラウンドを足す」を記録する
  - 上限に達したラウンドの区分では、次の「上限に達したときの既定の選択」を記録する
  - critical の指摘は、直すラウンドと読み直すラウンドの 2 つが要る。そのため、判断で足すラウンドの残りが 2 未満なら上限に達したとみなす

| 残った欠けの種類 | 上限に達したときの既定の選択 | 理由 |
| --- | --- | --- |
| 未解決の指摘・判断の要る見送り・MVV に反する指摘・根拠の行の誤り | `gate`（承認ゲートで見る） | 直らないまま進むことを、承認する人が承認資料で見る |
| 実害を確かめた指摘（判断に `--harm` を付けたもの） | `fix`（判断で足すラウンドの上限は当てず、実害を直すラウンドの上限まで） | 秘密・利用者のデータなどへの実害は、効率によらず直す（決定 5） |
| テストの失敗（`tests`） | `skip`（直さない。理由に「判断で足すラウンドの上限に達した」と書く） | テストは `gate` を受けない（決定 10）。見送ったテストも承認資料に載る |
| 延長ラウンドの使い切り（`rounds`） | 記録しない | ほかの欠けを閉じれば、次の起動はラウンドを要さずに終わり方を決め直す |

- この設計では、#5198 の延長ラウンドを使い切って止まった工程の続け方（`metrics.recovery`）も、利用者へ問わずに同じ順で決める。選択肢は「ラウンドを足して続ける（`round`）」「前の工程に戻す（`reopen`）」「スプリントを中止する（`cancel`。オーガナイザーだけ）」で、決められなければ `round` を選ぶ（打ち直してもレビューまで戻らない停止では、最も後ろの戻し先への `reopen`）。`round` は、止まったレビューの欠けへ `ndf cross-review decide` で判断を記録してから工程を打ち直すことである。利用者の設定を書き換える `extend` は無くす（決定 11）
- この設計では、打ち直すと cross-review が判断を読み、「直さない」の指摘を見送りで閉じる。「直す」か「ラウンドを足す」があれば、使い切ったラウンドの区分でも判断で足すラウンドを 1 つ回す。判断で足すラウンドはラウンドの区分ごとに 2 までである。「承認ゲートで見る」で閉じた指摘は承認資料に載る

## ドメインモデル

### コンテキスト

| コンテキスト | 何の語が 1 つの意味に決まるか |
| --- | --- |
| NDF の cross-review（`ndf-cross-review`） | 指摘・指摘の判断・延長ラウンド・判断で足すラウンド・見送りの区分 |
| NDF の並列開発計画（`ndf-parallel`） | リクエスト・回答・レーン・オーガナイザー |

並列開発計画が顧客、cross-review が供給者の関係（顧客 / 供給者）とする。cross-review は判断を受ける入口（`ndf cross-review decide`）を提供する。並列開発計画の側（レーンの conductor）は、オーガナイザーの回答をその入口の値へ翻訳して打つ。cross-review は計画のリクエストを読まない。

### 集約

| 集約 | オーナー（書き換えてよいもの） | 根 | エンティティ | 値オブジェクト |
| --- | --- | --- | --- | --- |
| PR のレビューの状態（状態ファイル。指摘の台帳とラウンドの記録） | `ndf cross-review run` | PR | 指摘・ラウンド | 終わり方・見送りの区分・ラウンドの区分の名前 |
| 指摘の判断の記録（状態の保存先の追記だけのファイル） | `ndf cross-review decide` | PR | 判断 1 件 | 選択肢（直す・直さない・ラウンドを足す・承認ゲートで見る）・決めた者・理由・日時 |
| 計画のリクエスト | 計画のステートマシン（`ndf lanes`） | 計画 | リクエスト・回答 | リクエストの種類・回答の語・回答した者 |

`run` は判断の記録を読むだけで書かない。`decide` は状態ファイルを読むだけで書かない。判断を指摘へ当てたことは、`run` が状態ファイルの指摘の行（当てた判断の番号）に残す。

判断の記録の 1 行は、指摘の名前・発生回・選択肢・理由・決めた者・実害の確認（`--harm`）・日時・ラウンドの区分を持つ。「未解決へ戻った」とは、判断を当てた後のラウンドで、相手役が同じ指摘（指摘のキー `oscillation.finding_key` が同じもの）を未解決として出し直したことを指す。

発生回とは、その欠けを開いたラウンドの番号である。`run` は欠けごとに `occurrence` として結果に出し、指摘が未解決へ戻るたびに新しい発生回になる。判断は発生回ごとに当てるので、前の発生回への判断の打ち直しが、未解決へ戻った後の新しい欠けに当たることは無い。

### 不変条件

| # | 集約 | 条件 | 破れたときの扱い |
| --- | --- | --- | --- |
| I1 | PR のレビューの状態 | 番号の付いた指摘は、ほかの指摘と同じく修正担当へ渡り、直した・見送った・未解決のどれかで終わる。終わり方によらず、MVV の記録には `redline` の行として書かれる | 記録を書けなければ今と同じく `mvv_record_failed` で止まる |
| I2 | PR のレビューの状態 | 結果の欠けのうち判断で閉じられるもの（未解決の指摘・判断の要る見送り・MVV に反する指摘・テストの失敗・延長ラウンドの使い切り）は、どれも `ndf cross-review decide` で名指せる名前を持つ。結果の文に「人へ戻す」を含まない | テストで落とす |
| I3 | 指摘の判断の記録 | 追記だけで持つ。判断は指摘の名前と発生回の組に当て、同じ組への判断が複数あれば、当てる前の最新の 1 件だけが効く。判断を当てた指摘は、後のラウンドで未解決へ戻り新しい発生回になったときだけ、その発生回への新しい判断を受ける | 当てた判断と同じ選択肢・理由・決めた者の打ち直しは、何も足さずに `ok` を返す。当てた後の発生回への中身の違う判断と、今の発生回でない発生回への判断は `invalid`（終了コード 2）で断り、追記しない（`decide` の「判断の打ち直しと当てた後の判断」） |
| I4 | 指摘の判断の記録 | 「ラウンドを足す」と「直す」は、ラウンドの区分ごとの判断で足すラウンドの上限（`cross-review.decided-rounds`）の内でだけ記録できる。「承認ゲートで見る」は上限に達したラウンドの区分でだけ記録できる。上限に達したラウンドの区分でも、`rounds` を除くどの欠けの種類にも選べる選択肢が 1 つ以上残る（`tests` は `skip`、ほかは `gate`）。例外として、critical の指摘は判断で足すラウンドの残りが 2 未満で上限に達したとみなし、実害を確かめた指摘（`--harm`）は実害を直すラウンドの上限（`cross-review.harm-rounds`）の内で `fix` だけを受ける（`decide` の組の表の注と「実害を確かめた指摘」） | `decide` が `invalid`（終了コード 2）で断り、選べる選択肢を返す |
| I5 | PR のレビューの状態 | 判断で足すラウンドと実害を直すラウンドは延長ラウンドとして同じラウンドの区分に記録し、ラウンドの区分の名前を変えない。延長ラウンドは延長の理由で 3 種類に分け、種類ごとに別の上限で数える（「延長ラウンドの 3 種類」） | テストで落とす |
| I6 | 計画のリクエスト | 種類 `review_decision` のリクエストは、オーガナイザーが選んだ選択肢で回答でき、利用者へ中継しない。ほかの種類への `--by organizer` の回答は、今までどおり `returned` だけである | `answer` が `Refused` で断る |
| I7 | PR のレビューの状態 | 「直さない」で閉じた指摘は、記録のコメントに決めた者・理由・日時が載る | テストで落とす |
| I8 | PR のレビューの状態 | 判断を指摘へ当てた記録と、その判断で回す判断で足すラウンド（判定待ちのラウンドの行）は、状態ファイルへの 1 回の書き込みで一緒に書く。どちらか片方だけが残る状態を作らない | 書き込みの途中で止まっても、状態ファイルは前の内容のまま残る（今の `store` の置き換えの書き込み）。書いた後で止まったら、打ち直しは判定待ちのラウンドとして同じラウンドを再開する（`PENDING`）ので、ラウンドを失わず、二重にも数えない |

### ドメインイベント

| # | イベント | 発生元 | 受け手 |
| --- | --- | --- | --- |
| E1 | 相手役が、番号の付いた指摘を書いた | 相手役（`run` がジャーナルへ書く） | 修正担当・MVV の記録 |
| E2 | 修正担当が、指摘を直したか理由を付けて見送った | 修正担当 | `run`（収束の判定） |
| E3 | cross-review が、判断で閉じられる欠けを残して止まった | `run` | 呼び出した AI |
| E4 | 呼び出した AI が、指摘ごとの判断を記録した | `decide` | `run`（次の起動） |
| E5 | レーンの conductor が、オーガナイザーへ判断の質問を送った | `ndf lanes consult open` | オーガナイザー |
| E6 | オーガナイザーが、選んだ選択肢を回答として記録した | `ndf lanes answer --by organizer` | レーンの conductor（回答の返送） |
| E7 | 判断で足すラウンドが 1 つ回った | `run` | 相手役・修正担当 |
| E8 | 打ち直した起動が、判断を指摘へ当てて閉じた | `run` | 記録のコメント・MVV の記録 |
| E9 | 番号と操作が承認資料に載った | 承認資料を組む `progress/gate/asking.py` | 承認する人 |

## 構成要素

| 要素 | 責務 |
| --- | --- |
| 振り分け（`journal.py`） | 番号の付いた指摘を、重さに従って修正担当へ渡す。判断を当てた指摘の終わり方と、決めた者・理由・日時を指摘の行へ書く |
| 終わり方の判定（`finish_decide.py`） | 判断で閉じられる欠けを、判断の名前つきで返す。`held_finding` と `stop_on_hold` を除く。見送りの区分 `needs_decision` の見送りを欠けにし、見送りの区分 `gate` の見送りは欠けにせず件数を要約に載せる |
| 判断の検査（`decisions_decide.py`。新設） | 判断 1 件が今の状態で選べるかを決める純粋な関数（I3・I4）。当てる判断を指摘ごとに 1 件へ絞る。当てた後の欠けを計算し直し、判断で足すラウンドを回すかを決める |
| 判断の記録（`decisions.py`。新設） | 状態の保存先の判断の記録ファイルへの追記と読み出し。`ndf cross-review decide` の本体 |
| ラウンドの計画（`rounds_decide.py`） | 当てていない判断があるときの起動の扱い `DECIDED` と、判断で足すラウンド（延長ラウンド、延長の理由 `decided`）の数え方。延長の理由 `decided` の延長ラウンドは判断で足すラウンドの上限で数え、ほかの延長ラウンドは予備延長枠で数える |
| 収束ループの駆動（`drive.py`） | 起動の始めに判断を読み、指摘へ当てる（I8）。判断で足すラウンドでは、「直す」の指摘を線引きによらず修正担当へ渡す。線引きとは、実装の PR の 2 ラウンド目以降で、前のラウンドから変えていない行への major などの指摘を、そのラウンドでは直さずに残す扱い（`leftover_decide.proceeds`。残した指摘は `parked`。#3780）である |
| 記録のコメントと結果 JSON の `outputs`（どちらも `report_decide.py`） | 番号と閉じた理由を指摘ごとに載せる。承認ゲートで見る指摘（番号の付いた指摘・見送りの区分 `gate` の見送り・`skip` で見送ったテストの失敗）を、判定したリポジトリ・PR・head つきで `outputs.gate_findings` に出す。見送りの区分 `needs_decision` の見送りは載せない（呼び出した AI の判断で `decided` か `gate` に変わる前の状態のため） |
| 見送りの区分（`mvv_decide.py`・`review-criteria.json`・`fixer.py`） | 見送りの区分を `needs_decision`・`gate`・`decided`・`filed`・`not_applicable` にする。レビューの保留（承認ゲートを省かない保留）は決定 2 のとおりに数える |
| 単位のレビューの起動（`launch_scripts.py`）と単位の結果（`units_invoke.py`） | `--stop-on-hold` を外す。単位ごとのレビューの `outputs.gate_findings` を工程の結果へ集める（各項目は判定した PR と head を持つ） |
| 計画の質問と回答（`progress/plan/__init__.py`・`progress/plan/cli.py`） | `ndf lanes consult open` で、指摘 1 件ごとに種類 `review_decision` のリクエストを開き、`wait`・`apply`・`list`・`close` で回答を待って適用する。そのリクエストへの `--by organizer` の回答に、選んだ選択肢を許す |
| 承認ゲートを省くかの検査（`progress/gate/checks.py`） | リリース承認ゲートの検査に、承認対象に入る（取り込まれずに閉じた単位の PR のものを除く）`outputs.gate_findings` の種類 `redline`・`tests` の項目と、種類 `harm`・`settled` の未解決の項目が 1 件でもあれば省かない検査を足す（決定 9・決定 10・決定 11）。省かない理由は種類別の件数だけで、本文と理由は承認資料にだけ載る |
| 承認資料（`progress/gate/asking.py`） | 欄「承認ゲートで見る指摘」を足し、スプリントの済んだステップの結果の `outputs.gate_findings` を集めて並べる。PR ごとに最後の head と照らして有効な項目（取り込まれた単位の PR の項目を含む）と、今の head では確かめていない項目を本文に並べ、保存先の閲覧範囲を限れないときは件数と参照先だけを載せる |
| 工程の続け方（`progress/run_failed.py`・`progress/recover.py`。#5198 のマージ後） | `metrics.recovery` から質問の分類（`ask_source`）と `extend` を消し、選択肢を `round`・`reopen`・`cancel` にする。`ndf progress recover` は、呼び出した AI（`--by conductor`・`organizer`）の判断を `--via self`・`lane` で受け、`cancel` はオーガナイザーの回答だけで受ける（決定 11） |
| 手順書と確定仕様 | 止まったときの判断の順と `ndf cross-review decide`・`ndf lanes consult` の使い方を書き、人へ戻す手順を消す。#5198 の工程の続け方の手順（progress-tracking と development-workflow の `approval-answer.md`）も同じ順へ書き換える |

```mermaid
flowchart TB
  subgraph progress["progress（工程と計画）"]
    U["単位のレビューの起動と単位の結果"]
    P["計画の質問と回答"]
    M["承認資料"]
    RC["工程の続け方<br>（#5198 のマージ後）"]
  end
  subgraph crossreview["domains/crossreview"]
    DR["収束ループの駆動"]
    JN["振り分け"]
    FN["終わり方の判定"]
    RD["ラウンドの計画"]
    DC["判断の記録"]
    DD["判断の検査"]
    RP["記録のコメントと結果の出力"]
  end
  MV["見送りの区分<br>records/mvv_decide"]
  U -- "起動" --> DR
  DR --> JN
  DR --> RD
  DR --> FN
  DR --> RP
  DR -- "読む" --> DC
  DC --> DD
  JN --> MV
  M -- "outputs.gate_findings を読む" --> U
```

工程の続け方は cross-review を呼ばない。`round` を選んだときに `ndf cross-review decide` を打つのは、レーンの conductor の手順である（計画の質問と回答と同じく、辺を描かない）。

計画の質問と回答は cross-review を呼ばない。レーンの conductor が回答を読み、`ndf cross-review decide` を打つ（図に辺を描かないのはそのためである）。図はコードの構成要素だけを描き、表の最後の行の手順書と確定仕様を含めない。

## 入出力のコントラクト

### `ndf cross-review decide`（新設）

| 項目 | 内容 |
| --- | --- |
| 入力 | `--pr`（整数・必須）・`--repo`（文字列・任意）・`--state-dir`（任意。`run` と同じ既定）・`--round-pool`（任意。判断を数えるラウンドの区分で、止まった `run` に渡したのと同じ値を渡す。既定は既定の区分（空の名前））・`--finding`（文字列・必須。欠けの `name`）・`--occurrence`（整数・必須。欠けの `occurrence`。発生回）・`--harm`（任意。守る対象に実害が出ると確かめた指摘に付ける。決定 5）・`--choice`（必須。`fix`・`skip`・`round`・`gate`）・`--reason`（文字列・必須）・`--by`（必須。`conductor`・`organizer`） |
| 出力（成功） | `status: ok`。`outputs.decision`（記録した判断）と `outputs.choices`（その指摘で今選べる選択肢） |
| 失敗の形 | 下の表のとおり。どれも `outputs.choices` を返す |
| 互換性 | 新設。既存の呼び出し側は無い |

`--finding` に渡す名前は、止まった `run` の結果の欠けの `name` である。

| 止まり方 | 欠けの種類 | `--finding` に渡す名前 |
| --- | --- | --- |
| 未解決の指摘が残る（最後のラウンドで critical が残る `max_rounds` を含む） | `unresolved_finding` | 指摘の id（`r2-3` など） |
| 修正担当が判断を求めて見送った | `undecided_finding` | 指摘の id |
| MVV に反する指摘・根拠の行の誤りが残る（`mvv_unresolved`） | `mvv_unresolved` | 指摘の id。根拠の行を確かめられなかったときは `citation_check`、PR に届いていないコミットの誤りは `unsent_citations` |
| 関連するテストの失敗（`test_failed`） | `test_failed` | `tests` |
| 予備延長枠の使い切り（`no_extension_round`） | `no_extension_round` | `rounds`（#5198 のマージ後は `extension_rounds>=<続けるのに要る値>`。決定 12） |
| 最後の修正を相手役がまだ読んでいない（#5198 のマージ後。`no_extension_round` と一緒に出る） | `unreviewed_fix` | `last_round`（`rounds` と同じく `round` だけを受ける。決定 12） |

根拠の行の誤りとは、PR が足した MVV の根拠の行（指示と結果での呼び名は「根拠の記述」）について、書いた MVV のバージョンが承認済みの今のバージョンでない、または引用した項目がそのバージョンに無いという誤りである。`run` が機械で確かめて作る指摘（`by_ndf`）で、用語集の「根拠の行の確かめ」の誤りと同じものを指す。

選択肢と欠けの種類の組は次のとおりである。`fix` と `round` は判断で足すラウンドの上限の内でだけ、`gate` は上限に達したラウンドの区分でだけ受ける（I4）。例外は 2 つある。critical の指摘は、判断で足すラウンドの残りが 2 未満で上限に達したとみなす（表の後の注）。実害を確かめた指摘（`--harm`）は、判断で足すラウンドとは別の枠で `fix` だけを受ける（「実害を確かめた指摘」）。

| 欠けの種類 | `fix` | `skip` | `round` | `gate` |
| --- | --- | --- | --- | --- |
| 未解決の指摘・判断の要る見送り・MVV に反する指摘 | 受ける | 受ける（番号の付いた指摘は下の注のとおり） | 受ける | 受ける |
| 根拠の行の誤り | 受ける | 受けない（見送れない） | 受ける | 受ける（下の注のとおり） |
| テストの失敗（`tests`） | 受ける | 受ける（決定 10） | 受ける | 受けない |
| 延長ラウンドの使い切り（`rounds`） | 受けない | 受けない | 受ける | 受けない |

- 番号の付いた指摘（必ず人の承認が要る操作に当たる指摘）への `skip` は、見送りの区分 `decided` ではなく `gate` で閉じ、承認資料に載せる。選んでよいのは、指摘の前提が違うと分かったときと、PR が意図して足した承認対象の操作を指したときだけである。これは手順書の決まりで、`decide` は理由の中身を検査しない（閉じた指摘は承認資料に載るので、承認する人が確かめる）
- critical の指摘を `fix` で直すには、修正担当が直すラウンドと、直した後を相手役が読むラウンドの 2 つが要る（今の `rounds_decide.pre_fix` は、読み直す枠の残らない最後のラウンドでは critical を修正担当へ渡さずに止める）。そこで critical の指摘では、判断で足すラウンドの残りが 2 未満のときを「上限に達した」とみなす。この判定は `fix` だけでなく、`round`・`gate` の受け付けと、決められないときの既定の選択のすべてに当てる
  - 残りが 2 以上: `fix` と `round` を受け、`fix` は直すラウンドと読み直すラウンドの 2 つをその残りから使う
  - 残りが 1 以下: `fix` と `round` を断り、`skip` か `gate`（指摘の種類が受けるもの）だけを受ける。決められないときは、`decide` が返した `outputs.choices` に従って `gate` を記録する
  - 判断で足すラウンドの `pre_fix` は、予備延長枠の残りではなく、判断で足すラウンドの残りで判定する。実害を確かめた指摘は、下の「実害を確かめた指摘」の枠で判定する
- 根拠の行の誤りへの `gate` は、誤りを直さないまま承認ゲートへ進める選択である。承認資料の「承認ゲートで見る指摘」に「根拠の行の確かめを通っていない」と載り、MVV の記録の保留も残るので、設計承認ゲートは MVV 判定で省かれない。結果は `ok` だが、`warnings` に誤りの中身を載せ、確かめを通ったとは書かない
- 上限に達したラウンドの区分の `rounds` は選べる選択肢を持たない。残った指摘をそれぞれ「上限に達したときの既定の選択」（解き方の全体像の表）かほかの選べる選択肢で閉じると、次の起動はラウンドを要さずに終わり方を決め直す

#### 実害を確かめた指摘

秘密の漏えい・利用者のデータの誤った削除など、守る対象に実害が出ると確かめた不具合は、直って相手役が直ったと確かめるまで、レビューを完了にしない。呼び出した AI は、その判断に `--harm` を付ける。

- **実害の記録**: `--harm` を付けた判断を当てると、`run` は状態ファイルに実害の記録（名前 `harm-<番号>`。元の指摘の id・本文・確かめた理由を持つ）を作る。実害の記録は、元の指摘の文面や id、指摘のキー（`oscillation.finding_key`）が後のラウンドで変わっても消えない
- **閉じ方**: 実害の記録を閉じるのは、相手役がその記録を名前で名指して直ったと確かめたときだけである。実害の記録があるラウンドでは、相手役への指示に記録の名前と本文を載せ、記録ごとに「直った」か「直っていない」を答えさせる。「直った」には、今の head で実害が無いと確かめた場合（実害の確認の前提が違った場合）を含める。閉じるのは、相手役の全員が「直った」と答えたときである。これは、今の「未解決の指摘を相手役に確かめ直させ、相手役の全員の回答で閉じる」規則（#4850）と同じである。同じ実害を相手役が別の文で出し直しても、記録は閉じない
- **選べる選択肢**: 実害の記録は `fix` だけを受け、`skip`・`round`・`gate` を断る。一度付けた実害の確認は取り消せない。後の判断で `--harm` を外しても、実害の記録は残る
- **数え方**: 実害の記録を直すラウンドと読み直すラウンドは、延長の理由 `harm` の延長ラウンドとして、判断で足すラウンドとも予備延長枠とも別に数える（「延長ラウンドの 3 種類」）。上限は上限の設定 `cross-review.harm-rounds`（`contracts/limits/` に新設。値 4。直すラウンドと読み直すラウンドの組 2 回分）で、ラウンドの区分ごとに数える
- **上限に達したとき**: 実害の記録が閉じないまま `harm` の枠を使い切ったら、結果は欠け `harm_unfixed`（名前は実害の記録の名前）を持つ `incomplete` で止まる。`decide` はこの欠けにどの選択肢も受けない。ほかに選べる判断の残る欠けが無ければ、停止理由は `review_settled` になり、工程は `incomplete` と同じ行き先（欠けは承認資料の「未確認の点」になる）で承認ゲートへ進む（決定 11）。レビューを完了とは記録しない。実害の記録は `outputs.gate_findings` に種類 `harm` で載り、レビューの保留にもなるので、承認ゲートは自動で省かれない。実害の確認が誤りだったとき（指摘の前提が違った・修正担当が直せない）も、費用は上限の 4 ラウンドで止まり、承認する人がその理由を承認資料で見る
- **配布を止める条件**: 実害の記録が直ったと確かめられていない版は、本番へ配布しない。承認ゲートで人に見せるだけでは、実害を残した版が通常の承認で利用者へ届きうるためである（Value 7）。下の「実害が残るときの配布の止め方」で止める

#### 実害が残るときの配布の止め方

この設計では、実害が直ったと確かめていない変更を本番へ届けないため、単位のマージとリリース承認ゲートの 2 か所で止める。単位では、実害の残る単位をスプリントのブランチへ取り込まない。リリース承認ゲートでは、承認対象の PR（スプリントの PR）に実害が残る間、承認の回答（`ndf answer` の承認）を断る。

- **単位を取り込まない**: 単位の作業の結果の `outputs.gate_findings` に、未解決の実害の記録（種類 `harm` で `resolved` が偽）があれば、マージせずに単位を止める。止まった単位は、ほかの単位の停止と同じく、呼び出した AI が打ち直す
  - 取り込んだ単位は、マージした時点で未解決の実害の記録が無かったことになる。そのため、リリース承認ゲートは単位の PR の実害の記録で承認を断らない
  - 単位の記録を後から読めなかったとき（種類 `unreadable`）も、承認を断る理由にしない。実害の有無はマージの時点で確かめ済みだからである。承認資料とリリース承認ゲートを省かない理由には、今の設計のまま載る（決定 9）
- **断る条件**: 承認対象の PR の項目に、次のどちらかの実害の記録が 1 件でもある
  - 未解決の記録（`resolved` が偽）
  - 直った記録でも、直ったと確かめた head（項目の `head`）が今の head と違う記録。直した後に修正を戻されても、確かめ直さなければ気づけないためである
- **断っている間に受ける回答**: 差し戻し（変更要求）は受け付ける。差し戻しの後の修正と cross-review で、相手役の全員が今の head でその記録を名指して「直った」と確かめると、断る理由から外れる
- **直った記録の確かめ直し**: 実害の記録は、閉じた後も、PR の head が直ったと確かめた head と違うラウンドでは、相手役への確かめ直しに名前で載せる。全員が今の head で「直った」と答えれば、項目の `head` を今の head に進める。1 人でも「直っていない」と答えれば、未解決に戻す
- **記録の示し方**: 項目は、PR と実害の記録の名前の組（`<repo>#<pr>:harm-<番号>`）で示す。実害の記録の名前は PR ごとの番号なので、PR と組にして見分ける。同じ組の項目が複数の工程の結果にあれば、後の工程の項目だけを使う
- **実害の確認が誤りだったとき**: 相手役が「直った」と答える条件に、今の head で実害が無いと確かめた場合（実害の確認の前提が違った場合）を含める。誤りの訂正も、人や呼び出した AI の申告ではなく、相手役の全員の確認で行うためである
- **人による取り消しを置かない理由**: 承認の回答の `--by` は自己申告の文字列で、人が打ったことを確かめる仕組みが無い。人だけに取り消しを許しても、AI が `--by human` を名乗れば実害を残した版を通せる。そこで、取り消しの経路そのものを置かない
- **設計承認ゲート**: 断らない。設計の承認は配布を伴わず、実害の記録は実装の後のリリース承認ゲートでも残るからである

#### 延長ラウンドの 3 種類

延長ラウンドは、延長の理由で 3 種類に分け、どれもラウンドの区分ごとに別に数える。ある種類の枠を使い切っても、ほかの種類の枠は減らない。

| 種類 | 延長の理由 | 上限 | 使い切ったときの欠け |
| --- | --- | --- | --- |
| 予備延長枠で回す延長ラウンド | `rerun`・`rejected`・`resume`・`critical` | 予備延長枠（`cross-review.extension-rounds` に承認ゲートの変更要求の回数を足した数） | `no_extension_round`（名前 `rounds`） |
| 判断で足すラウンド | `decided` | `cross-review.decided-rounds`（値 2） | 無し（上限に達したら `skip` か `gate` で閉じる） |
| 実害を直すラウンド | `harm` | `cross-review.harm-rounds`（値 4） | `harm_unfixed`（名前 `harm-<番号>`） |

critical の指摘を `fix` で直すときの「残り 2 以上」は、判断で足すラウンドの残りで数える。実害の記録の修正と読み直しは、`harm` の残りで数える。`no_extension_round` は、予備延長枠で回す延長ラウンドが要るのに残らないときだけ出し、ほかの 2 種類の残りでは出さない。

#### 判断の打ち直しと当てた後の判断

判断は、指摘の名前と発生回の組で受ける。打ち直しかどうかも、この組で見分ける。表の「同じ判断」とは、選択肢・理由・決めた者・実害の確認（`--harm` の有無）がすべて同じ判断を指す。実害の確認だけを足した判断は同じ判断ではない。当てる前なら最新の判断として追記し、当てた後でも実害の記録を作るために受ける（実害の確認は取り消せないので、後の判断で外しても効かない）。

| 送った判断 | 終了コード | 追記 | 出力 |
| --- | --- | --- | --- |
| 今の発生回の、当てる前の指摘への判断 | `ok`（0） | する（同じ組の前の判断より後ろに足し、最新の 1 件が効く） | `outputs.decision`・`outputs.choices` |
| 今の発生回の、当てる前の指摘への、最新の判断と同じ判断 | `ok`（0） | しない | 最新の判断を `outputs.decision` に返す |
| 当てた発生回への、当てた判断と同じ判断（前の回答の打ち直し） | `ok`（0） | しない | 当てた判断を `outputs.decision` に返す |
| 当てた発生回への、当てた `fix` に実害の確認だけを足した判断で、実害を直すラウンドの残りが 2 以上 | `ok`（0） | する（実害の記録を作る） | `outputs.decision`・`outputs.choices`（`fix` だけ） |
| 当てた発生回への、ほかに中身の違う判断（当てた `skip` などへ実害の確認を足した判断と、実害を直すラウンドの残りが 2 未満で実害の確認を足した判断を含む） | `invalid`（2） | しない | `outputs.applied`（当てた判断）・`outputs.choices` は空 |
| 未解決へ戻った指摘の、今の発生回への判断 | `ok`（0） | する（新しい発生回の判断として当てる対象になる） | `outputs.decision`・`outputs.choices` |
| 今の発生回でも当てた発生回でもない、古い発生回への判断 | `invalid`（2） | しない | `outputs.occurrence`（今の発生回）・`outputs.choices` は空 |

#### ほかの失敗の形

| 条件 | 終了コード |
| --- | --- |
| 状態の保存先が無い・指摘の名前が状態に無い（最後の結果の欠けにも、判断を当てた指摘にも無い） | `precondition`（3） |
| 選べない選択肢（I4・上の組の表で「受けない」の組） | `invalid`（2） |

### `ndf cross-review run` の変更

| 項目 | 内容 |
| --- | --- |
| 削る引数 | `--stop-on-hold` |
| 削る欠けの種類 | `held_finding` |
| 足す欠けの種類 | `undecided_finding`（見送りの区分 `needs_decision` の見送り） |
| 欠けに足す項目 | `occurrence`（発生回。その欠けを開いたラウンドの番号）。判断を受ける欠けのすべてに付ける |
| 足す停止理由 | `review_settled`（`contracts/causes/review_settled.json`。終了コードは `incomplete` と同じ）。`incomplete` で終わる結果のうち、残った欠けのどれにも `decide` が選択肢を返さないもの（判断で足すラウンドも使い切った後に `rounds`・`last_round` だけが残る）に付ける。停止理由の表に `same_as: "incomplete"`（新設の項目。`contracts/schemas/causes.schema.json` に足し、表を読む `contracts/causes.py` の `CauseRow` にも欄を足す）を書き、プランの `on_cause` にこの種類の行き先が無ければ `incomplete` の行き先を使う（`contracts/routing._destination`）。そのため、今 `incomplete` を先へ送るテンプレートは書き換えずに同じ行き先へ送る。設計 PR のドキュメントレビューのテンプレート（`design-pr-review.json`）の `review-fixed` だけは `incomplete` の行き先を持たないので、`on_cause` に `"review_settled": "design-check"` を足す。`incomplete` のままの停止（選べる判断が残る停止）は、今のまま工程の続け方の停止になる |
| 足す出力 | `outputs.gate_findings`: 承認ゲートで見る指摘の並び。1 件は `repo`・`pr`・`head`（判定した PR の head）・`id`・`kind`（`redline`・`gate`・`tests`・`harm`・`settled`。`settled` は `review_settled` で終えたときに残った欠けで、名前と理由を載せる。MVV の記録にも見送りの区分 `gate` の行（名前 `settled`）を書き、設計承認ゲートを MVV 判定で省かない）・`items`（番号の並び。無ければ空）・`text`（指摘の本文。承認対象の操作を述べた文）・`outcome`・`reason`・`by` を持つ |
| 変える文 | `no_extension_round`・`max_rounds`・`mvv_unresolved`・`test_failed` の要約と停止の文から「人へ戻す」を消し、`ndf cross-review decide` で判断することと、名指す名前（上の表）を書く。予備延長枠の残らない最後のラウンドで critical が残ったときの停止の文（`drive.CRITICAL_LEFT`）も同じに変える |
| 互換性 | `--stop-on-hold` を渡す既存の呼び出しは引数の誤りで止まる。呼び出しは `launch_scripts.py` の 1 か所だけで、同じ変更で外す |

### 判断で足すラウンドの上限の値の読み方

上限は、上限の設定 `contracts/limits/cross-review.decided-rounds.json` の `count`（整数。値 2）だけから読む。実害を直すラウンドの上限も同じく `contracts/limits/cross-review.harm-rounds.json` の `count`（整数。値 4）だけから読む。予備延長枠の `cross-review.extension-rounds` と同じく、環境変数でもリポジトリの設定でも替えない（今の `cross-review.extension-rounds` も環境変数を読まない）。`decide` と、工程から打ち直した `run` は、同じインストールの `ndf.contracts.limits.value("cross-review.decided-rounds", "count")`（実害を直すラウンドは `"cross-review.harm-rounds"`）を読むので、同じ値になる。

### `ndf lanes consult`（新設）と `ndf lanes answer` の変更

`consult` は、決められない指摘 1 件ごとにリクエストを 1 つ開く。今の回答の記録はリクエストごとに 1 回だけなので、1 件の回答の `--result` と `--reason` が、そのまま 1 件の判断の選択肢と理由になる。

`consult` は 5 つのサブコマンド（`open`・`wait`・`apply`・`list`・`close`）を持ち、`consult` の直下には位置引数を置かない。開く操作も `consult open` として分けるのは、今の引数の規約の生成（`checks/spec_render.py`）が、子を持つコマンドを引数の枝にせず、親の引数を子へ引き継ぐためである。サブコマンドごとに引数を持たせれば、規約を同じコマンドの木から作れる。

| サブコマンド | 位置引数 | オプション | 出力 |
| --- | --- | --- | --- |
| `open` | `sprint_id` | 共通: `--group`（文字列・必須。同じ停止の相談に付ける同じ値。単位のレビューの停止は `ndf progress wait` が返した停止の ID、工程の続け方の停止は `<工程>:<停止の番号>`）・`--question`（文字列・必須）・`--choices`（必須。カンマでつなぐ）・`--resume`（JSON の文字列。引数の並びの並び。指摘の形だけ。相談をすべて適用した後に打つ再開のコマンド）。指摘の形: `--repo`（必須）・`--pr`（必須）・`--round-pool`・`--finding`（必須）・`--occurrence`（必須）。工程の続け方の形: `--stage`（必須）・`--stop`（必須）。2 つの形は同時に受けない | `outputs.request`（キー） |
| `wait` | `sprint_id` | `--requests`（必須。キーをカンマでつなぐ） | `outputs.state`（下の「待ちの終わり方」の表の値）・`outputs.answered`・`outputs.unanswered` |
| `apply` | `sprint_id`・`request` | 無し | `outputs.outcome`（`applied`・`stale`・`undecided`・`withdrawn`・`unanswered`）・`outputs.children`（子のコマンドの結果の並び）・`outputs.continue`（続けて打つコマンドの並び。下の「適用の後の続き方」） |
| `list` | `sprint_id` | `--group`（任意。渡せばその組だけ） | `outputs.requests`: 開いたものと閉じたものの両方。各項目は `key`・`group`・`target`・`state`（`open`・`answered`・閉じたときの `outcome`）・`resume` |
| `close` | `sprint_id`・`request` | `--reason`（文字列・必須） | `outputs.outcome`（`unanswered`） |

| 項目 | 内容 |
| --- | --- |
| `open` の使い直し | 同じスプリント（`sprint_state`）・リポジトリ（大文字と小文字を区別しない）・PR・ラウンドの区分・指摘・発生回の開いたリクエストがあれば使い直す。どれか 1 つでも違えば別のリクエストを開く。並列開発計画は複数のリポジトリを扱うので、別のリポジトリの同じ番号の PR や、別のスプリントの同じ指摘の名前（`tests` など）のリクエストを使い直すと、回答が別のレーンの作業へ返るためである。工程の続け方の形は、同じスプリント・工程・停止で使い直す |
| `open` の失敗 | 下の「断る条件」の表で `Refused`（終了コード 4）。呼び出したレーンの conductor は「決められない」として、解き方の全体像の規則で選んだ選択（上限の内は `round`、上限に達したら既定の選択）を記録する（決定 8） |
| `answer` の変更 | 種類 `review_decision` のリクエストへの `--by organizer` は、リクエストの `choices` のどれかか `undecided`（オーガナイザーも決められない）を `--result` に受け、`--reason` を判断の理由にする。ほかの種類は今のまま。`review_decision` の回答は承認の記録を書かない（下の「レビューの判断を承認の記録から切り離す」） |
| レーンへ戻る形 | 回答は今の返送に乗せず、相談を開いたレーンの conductor が `wait` で待ち、`apply` で適用する（下の「相談したレーンの conductor が回答を待って適用する」） |
| 秘密を伏せる | `open` の `--question` と、`answer` が `review_decision` に記録する `--reason` は、計画へ書く前に `adapters/run_log.redact` で伏せる。計画の事象の理由・本文・`ndf lanes status` の表示・`apply` が子へ渡す理由は、どれも伏せた後の値である |

`open` が受けるのは、次の 2 つがそろったときだけである。

- スプリント ID が並列開発計画のレーンのスプリントの作業に当たり（`lane.sprint_row`）、その作業の状態が `running`（実行中）である
- その作業を持つ計画の状態が `running`（実行中）である

| 断る条件 | 状態 |
| --- | --- |
| レーンの作業が無い | スプリント ID がどのレーンのスプリントの作業にも当たらない（並列開発計画の外のスプリント） |
| スプリントの作業が動いていない | スプリントの作業の状態が `pending`（未着手）・`completed`（完了）・`cancelled`（中止） |
| 計画が止まっている | 計画の状態が `paused`（停止）・`pending`（未着手）・`completed`（完了）・`cancelled`（中止） |

工程の続け方の形（決定 11）の `--choices` は、停止の `metrics.recovery.choices` にある選択肢だけを、`round`（停止に載っているときだけ）・`reopen:<戻し先>`（戻し先ごと）・`cancel` の形でカンマでつないだものである。この形の `open` は、`round` を適用するための材料を自分で読む。スプリントのステートマシンの `--stage`・`--stop` の停止の記録から `metrics.recovery.review`（`repo`・`pr`・`round_pool`・`gaps`）を読み、`gaps` のうち整数の `occurrence` を持たない欠けを除いて、本文の `review` に書く。`metrics.recovery.review` に `repo` と `pr` を足すのは、`round_pool` と同じく工程の作業場所の `values.json` の起動の並びから読める値だからである（「`ndf progress recover` の変更と `metrics.recovery`」）。

#### レビューの判断を承認の記録から切り離す

`review_decision` のリクエストへのオーガナイザーの回答から、人の名前で承認の記録（`ndf answer --by human` か `ndf release-steps answer`）を書く経路を作らない。今の `ndf lanes answer` は、回答が `returned` 以外なら、リクエストの本文の `source`（質問の分類）が承認ゲートの接頭辞かを `gate_question` で調べ、当たれば `_evidence_argv` が `ndf answer --by human` を組んで打つ。`review_decision` に承認ゲートの分類が混ざると、オーガナイザーの回答が人の承認として記録されてしまう。そこで、種類と選択肢をリクエストを開く側で決め、回答の側でも種類で経路を分ける。

| 場所 | 決まり |
| --- | --- |
| `open` の本文 | 種類 `review_decision` を `open` が書き、呼び出し側から受けない。本文に `source` を持たせない |
| `open` の `--choices` | 指摘の形は `fix`・`skip`・`round`・`gate`、工程の続け方の形は `round`・`reopen:<戻し先>`・`cancel` の中の値だけを受ける。外の値・重複・空の並びは `invalid`（終了コード 2）で断り、計画へ書かない |
| `answer` の受け付け | `review_decision` のリクエストへの回答は、承認の記録へ渡る引数（`--gate`・`--notes`・`--drop` と、承認の材料の引数 `merge_approval.seen_argv` の値）を 1 つでも持てば `Refused` で断る。この検査は、回答が記録済みかによらず、記録済みの回答と同じ結果をもう一度送ったときでも、`_evidence_argv` を呼ぶかを決める前に行う（今の `_record_request_answer` は、記録済みのリクエストでは `_evidence_argv` を呼ばないため）。種類が `review_decision` で本文に `source` を持つリクエスト（`open` の外で書かれたもの）への回答も、選択肢によらず断る |
| `answer` の記録 | `_evidence_argv` は、本文の種類が `review_decision` なら `gate_question` を調べる前に「打つコマンドは無い」を返す。そのため `review_decision` の回答から `ndf answer` も `ndf release-steps answer` も打たない |

#### 相談したレーンの conductor が回答を待って適用する

この設計では、`review_decision` の回答を、今の回答の返送（耐久ワークフローがレーンの conductor を起動し直して回答を伝える仕組み）に乗せない。相談を開いたレーンの conductor が自分で回答を待ち、リクエストを 1 件ずつ適用して閉じる。

これまでの返送は、回答をレーンの作業に載せ（`row_answered`）、受け取ったかを作業の最新の回答の番号と再開の番号で判定していた。`review_decision` は 1 つの停止から指摘ごとに複数のリクエストを開くので、この返送に乗せると次の問題が起きる。

- 作業ごとの番号では、どのリクエストを適用したかを判定できない。返していない回答まで受け取ったとして閉じうる
- 1 件目の回答で作業が回答待ちの続きになり、2 件目の回答の前にレーンが起動し直される
- 回答を返すたびにレーンの起動し直しが必要になる

| 項目 | 決まり |
| --- | --- |
| 回答の記録 | `answer_request` は、`review_decision` の回答を計画（`request_answered`）にだけ書き、レーンの作業へ `row_answered` を書かない。作業は回答待ちの続き（`awaiting_next`）にならない。今の返送の対象を選ぶ `deliver.pending` は、種類 `review_decision` を除く。そのため、耐久ワークフローは `review_decision` のためにレーンを起動し直さない |
| 相談を開く順 | conductor は、1 つの停止について、決められない項目の相談を同じ `--group` ですべて開いてから待つ。組は停止ごとに分けるので、別の単位の停止への回答を待たずに、回答のそろった停止から適用できる |
| 待つ | `wait` を背景で起動し、終わった知らせで続ける。計画を読むだけで書かない。待つ間、conductor はほかの単位の作業を進めてよい。終わり方は下の「待ちの終わり方」の表のとおり |
| 適用する | 回答済みのリクエストごとに `apply` を打つ。結果ごとの扱いは下の「適用の結果」の表のとおり |
| 工程を進める | 組のリクエストがすべて `applied` で閉じたら、`apply` の `outputs.continue` のコマンドを打つ（下の「適用の後の続き方」） |
| 中断からの再開 | 記録を増やさずに、計画と工程の記録から続きを決める。再開の手順で、止まったままの停止（`ndf progress show` の停止）ごとに次を行う。(1) 停止の欠けから決められない項目を数え直し、`open` をもう一度打つ（同じ組は使い直すので、開き終える前に止まっていても欠けた相談だけが開く）。(2) `list --group` で組を見て、回答済みで開いたものは `apply`、未回答のものがあれば `wait` を起動し直す。(3) 組がすべて `applied` なら、組の `resume` か `apply` の `outputs.continue` を打つ。工程を再開済みかは、`ndf progress show` にその停止が残っているかで判定する。残っていなければ、その組は済んでいる |

待ちの終わり方は次のとおりである。今の `model.check_event` は中止と完了の計画への追記を断るので、計画が終わったときは何も書かずに終える。

| `outputs.state` | 条件 | conductor がすること |
| --- | --- | --- |
| `answered` | 渡したキーがすべて回答済み | それぞれに `apply` を打つ |
| `closed` | どれかがオーガナイザーに取り下げられた（`withdrawn`） | 回答済みのものは `apply`、未回答のものは `close` で閉じ、決められないときの選択（決定 8）を `--by conductor` で記録する |
| `plan_ended` | 計画が `cancelled`・`completed` | 計画へ何も書かず、この停止の処理を終える。レーンの作業は計画の終わり方の今の扱いで終わる |
| `waiting` | 1 回の待ちの上限（オーガナイザーの待ちと同じ `parallel-wait.poll` の `seconds`）に達した | 相談全体の上限の内なら、`wait` を起動し直す |
| `expired` | 組のうち最も古い相談を開いてから、相談全体の上限（`lanes.consult-total`。新設。6,000 秒。1 回の待ちの上限の 2 回分）に達した | 未回答のものを `close` で閉じ、決定 8 の選択を `--by conductor` で記録する。回答済みのものは `apply` する |

計画が `paused`（停止）の間は待ち続ける。`paused` は動いている作業を最後まで流す状態で、オーガナイザーは回答を記録できるからである。

適用の結果は次のとおりである。閉じる操作（`apply`・`close`・オーガナイザーの `ndf lanes request close`）と回答の記録は、どれもリクエストごとの排他（`store.run_lock` の `<計画>/request/<キー>`）の中で、閉じているか・回答があるかを読み直してから書く。閉じる事象は今の `request_closed` で、書き手は今の `ndf lanes question` と同じ `workflow` にし、本文に `outcome` と閉じた者（`conductor`・`organizer`）を書く。

| 状態 | `apply` の扱い | `outputs.outcome` |
| --- | --- | --- |
| 開いていて未回答 | 何もせず `Refused` | — |
| 開いていて回答が `undecided` | `outcome: undecided` で閉じる。conductor は決定 8 の選択を `--by conductor` で記録する | `undecided` |
| 開いていて回答済み・子のコマンドがすべて `ok` | `outcome: applied` で閉じる | `applied` |
| 子のコマンドが `invalid`（2）か `precondition`（3） | 同じ引数でもう一度打っても通らない失敗（古い発生回・枠切れで選べない選択肢・指摘が状態に無い）とみなし、`outcome: stale` で閉じる。conductor は今の停止を読み直し、同じ欠けが新しい発生回で残っていれば、自分で決めるか新しい相談を開く。欠けが無くなっていれば何もしない | `stale` |
| 子のコマンドがほかの失敗（ロック待ちの超過など） | 閉じずに子の結果を返す。同じ `apply` をもう一度打てる | — |
| 閉じている | 子を打たずに、閉じたときの `outcome` を返す。`applied` のときだけ `status: ok`。ほかは `stopped` で、conductor はそれぞれの行の扱いに従う | 閉じたときの値 |

`close` は未回答のリクエストだけを閉じ（`outcome: unanswered`）、回答済みは断る。オーガナイザーの `ndf lanes request close` は、`review_decision` では未回答のものだけを閉じ（`outcome: withdrawn`）、回答済みで適用していないものは断る。こうして、記録した回答が適用されないまま閉じることを防ぐ。

`apply` は、子のコマンドの引数の並びの並び（`list[list[str]]`）を組み、上から順にシェルを通さずに打つ。どれかが `ok` でなければ、そこで止めて上の表で扱う。自由な文字の値（理由・指摘の名前・ラウンドの区分）は `--reason=<値>` のように `=` でつないだ 1 要素にする。`argparse` は、独立した要素として渡した `-修正` のような `-` で始まる値をオプションと読み、`expected one argument` で断るためである。引用符・改行・`$(...)`・`;` を含んでも割れず、別のコマンドとしても実行されない。

| 回答 | 子のコマンドの並び | `outputs.continue` |
| --- | --- | --- |
| 指摘の形の `fix`・`skip`・`round`・`gate` | `ndf cross-review decide --repo=<repo> --pr=<pr> --round-pool=<区分> --finding=<指摘> --occurrence=<発生回> --choice=<回答> --reason=<理由> --by organizer` | 組の `resume`（単位のレビューの停止で工程が動いている間は `ndf progress wait` が返した `ndf progress resume`。工程が失敗したときは `ndf progress retry <ID> <工程> --reason=<理由>` → `ndf progress next <ID>`） |
| 工程の続け方の `round` | 本文の `review.gaps` の欠けごとに、まず `--choice=round` の `decide`。`invalid` で返った欠けは、`outputs.choices` に `gate` があれば `gate`、無くて `skip` があれば `skip` でもう一度打ち、選択肢が空なら何も記録しない（決定 11） | `ndf progress retry <ID> <工程> --reason=<理由>` → `ndf progress next <ID>` |
| 工程の続け方の `reopen:<戻し先>` | `ndf progress recover <ID> <工程> --stop=<停止> --choice=reopen --to=<戻し先> --reason=<理由> --by organizer --via lane --answer-id=<キー>` | `recover` の結果が返す続き（今の `recover._recovered` の `next`）。止まった工程へ `retry` を打たない |
| 工程の続け方の `cancel` | 同じ形の `--choice=cancel` の `recover` の後に、今の中止の手順（`lane.launch.cancel_commands`）と同じ `ndf lanes row end <ID> --outcome cancelled` | 無し |

`reopen:<戻し先>` の回答は、`--choice=reopen --to=<戻し先>` に変換する。`cancel` の回答には `--choice=cancel` を使う。どちらも `<ID>`・`<工程>`・`--stop=<停止>`・`--reason=<回答の理由>`・`--by organizer --via lane --answer-id=<キー>` を `ndf progress recover` に渡す。`recover` は、`--answer-id` のリクエストを、スプリントの作業を持つ計画（`lane.sprint_row` が返す計画）の中だけで探す。リクエストのキーは計画ごとに `r1` から振るので、計画をまたいで探すと別の計画の同じキーを読むためである。

工程の続け方の形の `apply` は、#5198 のマージ後の工程の続け方の作業で足す。それまでの `apply` は、工程の続け方の形を `invalid`（終了コード 2）で断る。

### `ndf progress recover` の変更と `metrics.recovery`（#5198 のマージ後）

| 項目 | #5198 の形 | この設計の後 |
| --- | --- | --- |
| `--choice` | `extend`・`reopen`・`cancel` | `reopen`・`cancel`。`round` は `recover` で打たない（止まったレビューの欠けへ `ndf cross-review decide` を打ち、`ndf progress retry` で打ち直す） |
| `--value` | `extend` の `limits.extension_rounds` | 削る |
| `--by` | 自由な文字列（回答した人） | `conductor`・`organizer`（`ndf cross-review decide` の `--by` と同じ値の並び） |
| `--via` | `chat`（利用者との会話）・`lane`（レーンの質問のリクエスト） | `self`（呼び出した AI が自分で決めた）・`lane`（オーガナイザーの回答のリクエスト。`--answer-id` が要る）。`--by organizer` と `--via lane` は必ず組で使い、`--by conductor` は `--via self` とだけ組む |
| `--via lane` の回答の照合 | 照らさない（`--answer-id` を記録するだけ） | 工程を動かす前に、`--answer-id` のリクエストを計画の記録から読み、下の「回答の照合」の項目をすべて満たすときだけ受ける。`--by` と `--via` は自己申告の文字列なので、照合できない回答は `invalid`（終了コード 2）にし、何も書かない |
| `--answer` | 回答の文 | `--reason`（決めた理由）へ改名する。記録済みの判断を続けるときだけ省ける |
| `cancel` の受け付け | どの回答でも受ける | `--by organizer --via lane` で、回答の照合を通ったときだけ受ける。ほかは `invalid`（終了コード 2） |
| 事象 `recovery_answered` | 回答・回答者・経路を記録する | 名前と形を変えずに、決めた者・経路・理由を記録する。工程を動かす事象の理由の文（`run_failed.recovery_reason`）も同じ形のまま `by=`・`via=` に新しい値が入る |
| `metrics.recovery.ask_source` | 選択肢を組めれば `ndf-ask:redline:C7`、組めなければ空 | 削る |
| `metrics.recovery.choices` | `extend`（推奨）・`reopen`（戻し先ごと）・`cancel`。`extend` を組めない停止では空 | 打ち直すとレビューまで戻る停止では `round`（推奨。1 番目）・`reopen`（戻し先ごと）・`cancel`。戻らない停止では `reopen`（最も後ろの戻し先が推奨）・`cancel`。`required` を読めない停止でも組み、空にしない（決定 11）。各項目に、選べる者（`deciders`。`round`・`reopen` は `conductor`・`organizer`、`cancel` は `organizer`）を足す。`round` の項目の `command` は `ndf progress retry <ID> <工程>` で、その前に打つ `decide` は `metrics.recovery.review` から組む（手順書） |
| `metrics.recovery.review`（新設） | — | `round` の前に打つ `decide` の材料。`round_pool`（止まったレビューの起動に渡した `--round-pool` の値。工程の作業場所の `values.json` の起動の並びから読む）・`repo` と `pr`（同じ起動の並びの `--repo`・`--pr`）と、`gaps`（止まったレビューの欠けの `kind`・`name`・`occurrence`）を持つ。`round` を載せない停止では出さない |
| 停止の事象の欠け | `kind`・`name`・`reason`・`severity` だけを写す（`run_failed._well_formed_gaps`） | 整数の `occurrence`（1 以上）も写す。停止の事象に書くときと、`ndf progress show`・`metrics.recovery` で読むときの両方が、同じ関数を通る |
| `metrics.recovery.findings`・`sign_off` | 未解決の指摘（重要度別）・決まっていない変更要求・未完了の検査を数え、どれも無ければ責了にできる | この設計が足す欠け（判断の要る見送り `undecided_finding`・実害の残る指摘 `harm_unfixed`）も数える。どちらかが 1 件でもあれば `sign_off` は偽になる |
| `metrics.recovery.pending` | 記録済みの回答の続きのコマンド | 新しい形の記録には今のまま組む。旧い形の記録（下の行）には、下の表のとおり組む |
| `metrics.recovery.recommended`・`settings_writable` | `extend` の推奨の値・設定を書けるか | 削る。`required`（続けるのに要る `limits.extension_rounds`）と `explanation` は、利用者が自分で設定を上げるときの材料として残す |
| 互換性 | — | `--choice extend`・`--value`・`--via chat`・`--answer` は引数の誤りで止まる。呼び出しは手順書と `metrics.recovery` の `command` だけで、同じ変更で直す。#5198 の形で記録した回答（旧い形の記録）は、下の表のとおり扱う |

回答の照合は、`--via lane` の `recover` が、`--answer-id` のリクエストを計画の記録から読んで、次の項目をすべて確かめることである。1 つでも満たさなければ `invalid` にし、事象を書かない。

| 照らす項目 | 満たす条件 |
| --- | --- |
| 回答の存在 | `--answer-id` のリクエストが計画にあり、回答が記録されている |
| 種類と対象 | 種類が `review_decision` で、本文の `target` が `recovery` |
| 停止の一致 | 本文のスプリント（`sprint_state`）・工程（`stage`）・停止（`stop`）が、`recover` の状態機械の ID・工程・`--stop` と同じ |
| 回答者 | 回答を記録したのがオーガナイザー（`--by organizer` の回答） |
| 選んだ選択肢 | 回答の `result` が `--choice` と同じ。`reopen` は `reopen:<戻し先>` の戻し先が `--to` と同じ |

旧い形の記録とは、#5198 の形の `recovery_answered`（`choice` が `extend`、`via` が `chat`、`value` か `answer` のキーを持つ、`by` が `conductor`・`organizer` でない、のどれか）である。利用者が回答した後に中断し、NDF を更新したスプリントに残る。旧い形の記録は、利用者の回答として次のとおり続け、`metrics.recovery.pending` に新しい形のコマンドだけを載せる。

| 旧い形の記録の状態 | 扱い |
| --- | --- |
| 工程が動いた後（`reopen`・`cancel`・`extend` の打ち直しが済んだ） | 何もしない。済んだ操作を打ち直さない |
| `reopen` か `cancel` で、工程を動かす前に止まった | `pending` に、記録した選択肢と戻し先で工程を動かすコマンド（`ndf progress retry <ID> <戻し先> --later reopen` か `ndf progress cancel <ID>`。理由の文は記録した決めた者と経路から組む）を載せる。利用者の回答なので、回答の照合を求めない |
| `extend` で、設定の書き換えが済んだ（`recovery_applied` がある） | `pending` に、止まった工程の `ndf progress retry` を載せる。設定を書き換え直さない |
| `extend` で、設定を書き換える前に止まった | 設定を書き換えない。利用者は続けることを選んだので、`round` と同じ手順（`metrics.recovery.review` から `decide` を打ち、`retry` → `next`）で進める。`pending` には `round` の `command` を載せる |

旧い形の記録は、新しい `recover` の打ち直しの比べ方（記録済みの判断と引数が同じか）に使わない。工程を動かすコマンドは、旧い形の記録のうち済んでいない操作だけを打つ。

## 処理の流れ

```mermaid
sequenceDiagram
  participant C as レーンの conductor
  participant R as ndf cross-review
  participant O as オーガナイザー
  C->>R: run（工程の打ち直し）
  R-->>C: stopped・欠けに判断で閉じられる指摘
  alt 決められる
    C->>R: decide --by conductor
  else 決められない
    C->>O: ndf lanes consult open（指摘 1 件ごと）
    alt 送れない（Refused）
      Note over C: 上限の内なら round（critical は残り 2 以上）<br>上限に達したら既定の選択（gate・テストは skip）
      C->>R: decide --by conductor
    else 届いた
      O-->>C: answer --by organizer（選んだ選択肢と理由）
      Note over O: 決められなければ<br>上限の内は round、上限に達したら既定の選択を選ぶ
      C->>R: decide --by organizer
    end
  end
  C->>R: run（打ち直し）
  R-->>C: ok か、残った欠け
```

打ち直した `run` の始めの扱いは、次の順に上から当てて決める。`DECIDED` は、今の `rounds_decide.plan` の判定待ちのラウンド（`PENDING`）の判定の次、最初の起動（`FIRST`）・変更要求の後の掛け直し（`REJECTED`）・前回の結果の再利用（`REUSE`）の判定の前に置く。

| 条件 | 扱い |
| --- | --- |
| 判定待ちのラウンドがある | 今のまま（`PENDING`）。I8 で判断を当てた記録と一緒に書いた判断で足すラウンドも、ここで同じラウンドとして再開する |
| 当てていない判断がある | `DECIDED`（下の手順） |
| 前回の結果の欠けが `rounds` だけで、判断を当てた後に未解決の指摘も critical も残らない | `DECIDED` の 4 と同じく、判断の追記が無くても相手役を起動せずに終わり方を決め直す |
| それ以外 | 今のまま |

`DECIDED` は次の順に進む。

1. 判断を指摘へ当て、当てた後の欠けを計算し直す
2. 回すかを決める。ラウンドを回すのは、`fix` を当てた指摘があるか、まだ閉じていない指摘への `round` があるときだけである。`rounds`（予備延長枠の使い切り）への `round` しか残らず、ほかの欠けがすべて閉じたときは回さない（その `round` は当てた記録だけを残し、判断で足すラウンドの数に入れない）
3. 回すときは、当てた記録と、回すラウンド（判定待ちのラウンドの行）を、状態ファイルへ 1 回の書き込みで書いてから、相手役と修正担当を起動する（I8）。ラウンドの延長の理由は、実害の記録を直すなら `harm`、それ以外は `decided` である。critical の指摘か実害の記録を直したラウンドの後には、読み直すラウンドを同じ理由で続けて回す
4. 回さないときは、当てた記録だけを書き、相手役も修正担当も起動せずに終わり方を決め直す。予備延長枠切れの欠け `no_extension_round` は、延長ラウンドで直すものが残るとき（未解決の指摘か critical が残るとき）だけ出す。決め直した後にどちらも残らなければ出さない。これは「延長ラウンドの残りが無いが未解決が 0 件なら責了で進める」今の規則（ https://github.com/devbasex/ai-plugins/pull/5199 ）と同じ考え方である
5. ラウンドを回さずに `ok` で終えたときは、レビュー済み PR の証跡（`--reviewed-pr-out` に書く PR と head）を次の条件で前回のラウンドから引き継ぐ。今の `reviewed_pr.read_by_all_this_run` は、今回の起動のラウンドが 0 件だと head を返さないので、この経路だけの読み方を足す

    | 照らすもの | 引き継げる条件 |
    | --- | --- |
    | リポジトリと PR | 判断を当てた状態の PR と、今の `--pr`・`--repo` が同じ |
    | head | 相手役の全員が読んだ最後のラウンドの head（責了なら責了としたコミット）が、今の PR の head と同じ |
    | 比較元 | そのラウンドの比較元（ベース）が、今の比較元と同じ |
    | ラウンドの区分 | そのラウンドのラウンドの区分が、今の `--round-pool` と同じ |

    すべてそろえば、そのラウンドの head を証跡として返す。head か比較元が変わっていれば（判断の後に PR へコミットが足された・ベースが動いた）、ラウンドを回さずには終えない。判断で足すラウンドの枠から延長ラウンド（延長の理由 `decided`）を 1 つ回して読み直し、読んだ head を証跡にする。予備延長枠からは使わない。この経路は予備延長枠を使い切った後に入ることが多く、予備延長枠で数えると同じ `no_extension_round` に戻って止まり続けるためである。判断で足すラウンドの残りも 0 なら（この場合、受けられる判断は `skip` と `gate` だけである）、欠け `no_extension_round` の `incomplete` で終える。`decide` はこの欠けに選択肢を返さないので、ほかに選べる判断の残る欠けが無ければ停止理由を `review_settled` にする。工程は `incomplete` と同じ行き先で承認ゲートへ進み、`design-pr-review` の `review-fixed` でも止まらない（決定 11）

並列開発計画の外では、cross-review を呼んだ conductor が決める。決められなければ、解き方の全体像の規則（上限の内は `round`、上限に達したら既定の選択）で記録する。オーガナイザーへは送らない。

#5198 の工程の続け方の停止（`ndf progress next` の結果に `metrics.recovery` がある）は、次の順に進む。

```mermaid
sequenceDiagram
  participant C as レーンの conductor
  participant P as ndf progress
  participant R as ndf cross-review
  participant O as オーガナイザー
  P-->>C: stopped・metrics.recovery
  opt sign_off が真
    Note over C: CI の成功と、読まれていない差分を確かめる
    alt 問題が無い
      Note over C: 責了で finish（ここで終わる）
    else 問題がある
      Note over C: 下の判断へ進む
    end
  end
  alt 決められる（choices にある round か reopen）
    C->>P: reopen なら recover --by conductor --via self
  else 決められない
    C->>O: ndf lanes consult open --stage --stop（停止の choices だけを示す）
    alt 送れない（Refused）・計画の外
      Note over C: 停止の既定の選択<br>（round。round が無ければ最も後ろの reopen）
    else 届いた
      O-->>C: answer --by organizer（示した choices のどれか）
      Note over O: 決められなければ停止の既定の選択
      C->>P: reopen・cancel なら recover --by organizer --via lane<br>（recover が計画の回答と照らす）
    end
  end
  Note over C,R: round なら、止まったレビューの欠けごとに<br>上の規則で decide を記録してから retry
  C->>R: decide（欠けごと）
  C->>P: retry → next
```

`round` は、止まったレビューの結果の欠けごとに `ndf cross-review decide` を記録してから、`ndf progress retry` → `ndf progress next` で打ち直すことである。欠けの名前・発生回とラウンドの区分は、停止の `metrics.recovery.review`（`round_pool`・`gaps`。「`ndf progress recover` の変更と `metrics.recovery`」）から読む。欠けごとの選び方は上の規則と同じで、判断で足すラウンドの上限に達していれば既定の選択（`gate`・テストは `skip`）を記録する。`decide` が選択肢を返さない欠けには何も記録せず、打ち直した `run` は `review_settled` で終わって工程が先へ進む（決定 11）。そのため、工程の続け方の停止でも、利用者へ戻さずに止まり続けない。

## 決定の記録

### 決定 1: レビューで人の承認を待たせないため、番号の付いた指摘も修正担当へ渡し、番号は記録と承認資料に残す

- **質問**: 番号の付いた指摘を、どの範囲で修正担当へ渡すか
- **選んだ案**: すべての番号の付いた指摘を、重さに従って修正担当へ渡す（`journal._blocking` から番号の除外を外す）。線引きで直さずに残す扱い（`parked`）は今までどおり付けない。MVV の記録は終わり方によらず `redline` の行のままにし、設計承認ゲートの保留を残す。`--stop-on-hold`・`held_finding`・`finish(stop_on_hold=...)` は消す
- 採らなかった案: 指摘を直すこと自体が人の承認の要る操作になる場合だけ人の承認を待たせる（#5185 の起票者の推定 S2。後から出た利用者の方針「レビューでは止めず、承認はゲートで取る」に置き換わった）
- 採らなかった案: `--stop-on-hold` を残して既定を偽にする（呼び出しが 1 か所だけで、残すと使われない引数と分岐が残る）
- 番号の付いた指摘を直さないと決めたとき（修正担当の見送りか、呼び出した AI の `skip`）は、見送りの区分 `gate` で閉じ、承認資料に載せる。`decided` で黙って閉じない。直さないと決めてよいのは、指摘の前提が違うと分かったときと、PR が意図して足した承認対象の操作を指したときだけである。守る対象に実害が出ると確かめた不具合は、判断に `--harm` を付けて、直るまで完了にしない（`decide` の組の表の注・決定 5）
- **代償**: PR が意図して足したレッドラインの操作も、修正担当が「直す」側に倒すおそれがある。修正担当は見送りの理由を書いて閉じられ、保留は承認ゲートに残る
- 根拠: Value 1「利用者が手を止めるのは、作るかを決めるときと、出してよいかを決めるときだけである」・Value 7「人を害する・秘密・利用者のデータ・戻せない操作に関わる指摘は、効率に寄与しなくても直される」（MVV バージョン 11）

### 決定 2: 修正担当が判断を求めた指摘を呼び出した AI が決めるため、見送りの区分を作り直す

- **質問**: 修正担当の見送りの区分 `needs_user`（利用者の判断が要る）を、人へ戻さない形でどう扱うか
- **選んだ案**: 見送りの区分を次の 5 つにする。`filed` と `not_applicable` は今の値と意味のままで、ほかの 3 つが変わる
  - `needs_decision`（新設。`needs_user` を置き換える）: 修正担当が決めかね、呼び出した AI の判断が要る。欠け `undecided_finding` にして止める。呼び出した AI の判断で `decided` か `gate` に変わる
  - `gate`（新設）: 変える内容が承認ゲートで人が見るものに当たる（PR の本文のうち課題の本文からコピーした範囲を変える指摘・この PR では反映できない承認ゲートの変更要求など）。欠けにせず、承認資料の「承認ゲートで見る指摘」に載せる
  - `decided`（新設）: 指摘の判断で直さないと決めた
  - `filed`（今のまま）: 範囲外として起票し、番号を見送りの理由に書いた
  - `not_applicable`（今のまま）: 指摘の前提が違う・基準に当たらない・意図どおり
- レビューの保留（承認ゲートを MVV 判定で自動で省かないための保留）に数えるのは、次の 2 種類である。どちらも、同じ指摘の最新の MVV の記録の行で数える
  - 承認資料に載せて人が見るもの: 番号の付いた指摘と、見送りの区分が `gate` の見送り・見送りの区分の無い見送り・知らない区分の値の見送り。`skip` で見送ったテストの失敗も、見送りの区分 `gate` の行として数える（決定 10）。`needs_user` の古い記録は、知らない値として保留のままになる
  - 呼び出した AI の判断を待つもの: 見送りの区分 `needs_decision` の見送り。判断を当てた起動が MVV の記録に `decided` か `gate` の行を足すまでの間だけ保留になる。人が見るものではないので、承認資料の「承認ゲートで見る指摘」には載せない
- 採らなかった案: `needs_user` の名前のまま欠けにする（「利用者」の語が、利用者へ戻さない振る舞いと食い違う）
- 採らなかった案: `needs_user` をすべて `gate` にする（修正担当が決めかねた指摘が、AI の判断を通らずに承認ゲートへ積み上がる）
- **代償**: 見送りの区分の集合に値を足すので、見送りの区分ごとに分岐する既存の規則を同じ変更で直す。直す規則は次のとおりで、どれも「設計の結果」の表の「触るファイル」に載せた
  - `review-criteria.json` の `defer`
  - `fixer.py` の指示
  - `plan_runs.CHANGE_REQUEST`
  - 文書の書き方の基準の「課題の本文から写した範囲」の扱い（確定仕様 [ndf-writing-criteria-and-reading-check.md](../docs/specifications/ndf-writing-criteria-and-reading-check.md) ）
  - `mvv_decide._SETTLED_DEFERS`
- 根拠: Value 1「利用者が手を止めるのは、作るかを決めるときと、出してよいかを決めるときだけである」・Value 14「語は業界に流通している語で 1 語 1 意味にそろい」（MVV バージョン 11）

### 決定 3: 決めた内容をレビューへ渡すため、PR の状態の保存先に追記だけの判断の記録を置き、`ndf cross-review decide` で書く

- **質問**: 指摘の判断を、打ち直しの引数で渡すか、計画の質問と回答の記録を工程が読むか、cross-review の状態に置くか（要求仕様の「未決」の 2 行目の前半）
- **選んだ案**: cross-review の状態の保存先に、判断の記録ファイルを追記だけで置く。書くのは `ndf cross-review decide` だけで、`run` は起動の始めに読んで当てる。工程の打ち直し（`ndf progress retry` → `ndf progress next`）は引数を変えずにそのまま判断を拾う
- 採らなかった案: 打ち直しの引数で渡す（工程のプランが引数を組み直す必要があり、単位の経路では単位ごとに引数が違う。打ち直しの形が経路ごとに増える）
- 採らなかった案: 計画の質問と回答の記録を工程が読む（cross-review が `progress/` を読む向きの依存ができる。並列開発計画の外で呼んだときに記録の置き場が無い）
- **代償**: 状態の保存先は PR が閉じた後に消えるので、判断の記録も消える。後から読める記録は、PR の記録のコメントに載る決めた者・理由・日時である
- 根拠: Value 3「版上げ・再起動・セッションの入れ替えをまたいでも、進行中の作業と人の回答は失われず、止まった所から続く」・Value 9「下の層は上の層を読まず、依存の輪が無い」（MVV バージョン 11）

### 決定 4: 「ラウンドを足す」を 1 ラウンドに抑えるため、判断で足すラウンドは同じラウンドの区分の延長ラウンドとして回す

- **質問**: 判断でラウンドを足すとき、新しいラウンドの区分へ移すか、同じラウンドの区分に延長ラウンドを足すか（要求仕様の「未決」の 2 行目の後半）
- **選んだ案**: 同じラウンドの区分に、延長の理由 `decided` の延長ラウンドを 1 つ足す。延長ラウンドは延長の理由で 3 種類に分けて数える。`decided`（判断で足すラウンド）は判断で足すラウンドの上限まで、`harm`（実害を直すラウンド）は実害を直すラウンドの上限まで、ほかの理由のものは予備延長枠の大きさまでで、どれもラウンドの区分ごとに数える（「延長ラウンドの 3 種類」）。予備延長枠を使い切ったラウンドの区分でも、判断で足すラウンドは回る。ラウンドの区分の名前は変えない
- 採らなかった案: 戻し回数を進めた新しいラウンドの区分へ移す（#5181 の起票者の推定 S11。新しいラウンドの区分は通常ラウンドから始まり、1 回の判断で通常ラウンドの数（実装は 4）まで回る。利用者の方針は「もう 1 ラウンド」である）
- 採らなかった案: 予備延長枠の大きさへ足す（予備延長枠は相手役の読み直しのための枠で、判断の上限と混ぜると、どちらの上限に当たったかを停止の文で示せない）
- **代償**: 判断で足すラウンドは最後のラウンドの扱いになる。critical の指摘と実害を確かめた指摘は、直した後に相手役が必ず読み直す。critical の修正と読み直しは判断で足すラウンド（`decided`）から、実害を確かめた指摘の修正と読み直しは実害を直すラウンド（`harm`）から使う。それ以外の修正（critical でなく、実害も確かめていないもの）は、相手役が読み直さないまま AI の責任で完了とする（責了）。指摘の重さが major でも、実害を確かめていれば責了にしない
- 根拠: Value 2「費用・時間・繰り返しの上限に当たれば、手を広げずにやめるか縮める」（MVV バージョン 11）

### 決定 5: 決められないまま回り続けないため、判断で足すラウンドをラウンドの区分ごとに 2 までとし、上限の後は「承認ゲートで見る」で閉じる

- **質問**: 足したラウンドの後も決められないとき、ラウンドを足し続ける上限と、上限に達したときに何をするか（要求仕様の「未決」の 1 行目）
- **選んだ案**: 上限の設定 `cross-review.decided-rounds`（`contracts/limits/` に新設。値 2）をラウンドの区分ごとに数える
  - 上限に達したラウンドの区分では `round` と `fix` を断り、`skip` か `gate` を選ばせる
  - 決められないとき（オーガナイザーも決められない・`consult` が断られた）は、解き方の全体像の「上限に達したときの既定の選択」を記録する。テストの失敗は `skip`、ほかの指摘は `gate` である
  - 実害を確かめた指摘（`--harm`）には、判断で足すラウンドの上限を当てない。実害を直すラウンドの上限（`cross-review.harm-rounds`。値 4）の内で、相手役が直ったと確かめるまで `fix` だけを受ける。その上限でも直らなければ、完了にしないまま `incomplete` で承認ゲートへ進む。単位ならスプリントのブランチへ取り込まず、スプリントの PR ならリリース承認ゲートは、相手役の全員が今の head で実害の記録を閉じるまで、承認を断る（「実害を確かめた指摘」「実害が残るときの配布の止め方」）
  - `gate` で閉じた指摘は、見送りの区分 `gate` の見送りになる。承認ゲートを省かない保留として、承認資料の「承認ゲートで見る指摘」に載る
- 採らなかった案: 上限を置かずにラウンドを足し続ける（収束しない指摘に費用を使い続ける）
- 採らなかった案: 上限に達したら利用者へ質問する（レビューの途中に承認の工程を足すことになり、利用者の方針に反する）
- 採らなかった案: 実害を確かめた指摘も、上限の後は `gate` で閉じる（実害のある不具合を直さないまま、レビューを終えたことになる）
- 採らなかった案: 実害を確かめた指摘には上限を置かず、費用と時間の上限まで回す（実害の確認が誤りだったとき、直せない指摘に費用を使い続ける）
- 採らなかった案: 理由を付ければ実害の確認を取り消せるようにする（確かめた実害を、後の判断 1 つで直さずに閉じられる）
- 採らなかった案: 上限の後は承認資料に載せるだけで、通常の承認を受け付ける（実害を残した版が、通常の承認で利用者へ届きうる）
- 採らなかった案: 取り込んだ単位の実害の記録を、リリース承認ゲートで読んで断る（単位の PR はマージ済みで、その記録を閉じるレビューの経路が無い。記録を読めない単位も、実害の有無を確かめられずに断り続ける）
- 採らなかった案: 承認する人だけが、理由を付けて実害の確認を取り消せるようにする（`--by` は自己申告なので、AI が人を名乗れば実害を残した版を通せる。理由の記入だけでは、誤りの訂正か配布を急ぐためかを見分けられない）
- **代償**: 上限に達した指摘は、レビューでは直らないまま承認ゲートへ進む。承認する人がその件数を承認資料で見る。実害を確かめた指摘は、直るまで最大 4 ラウンドを足して回る。それでも直らなければ、工程は `incomplete` のまま承認ゲートへ進み、相手役の全員が今の head で実害の記録を閉じるまで、本番への配布は止まる（単位なら取り込まれない）
- 根拠: Value 1「AI が決められないことは、理由と根拠を添えて人へ戻ってくる」・Value 2「役に立たない繰り返し（同じ指摘の出し直し、指摘の無いレビューの追加）に費用を使わない」・Value 7「人を害する・秘密・利用者のデータ・戻せない操作に関わる指摘は、効率に寄与しなくても直される」（MVV バージョン 11）。この設計では、Value 1 の「人へ戻す」場所は、レビューの途中ではなく承認ゲートの承認資料である

### 決定 6: 判断の質問を利用者へ届けないため、レーンの conductor は `AskUserQuestion` を使わず `ndf lanes consult` でオーガナイザーへ送る

- **質問**: レーンの conductor からオーガナイザーだけへ判断を渡す経路をどう作るか。今の質問の中継（`AskUserQuestion` → hook → `ndf lanes question`）に質問の分類を足すか、計画へ直に載せるコマンドを足すか
- **選んだ案**: `ndf lanes consult` を足し、`open` で計画に種類 `review_decision` のリクエストを開く。中身は PR・指摘ごとの問い・選択肢で、オーガナイザーはこの種類を利用者へ問わない
- 採らなかった案: `AskUserQuestion` に新しい質問の分類を足す（`AskUserQuestion` は人へ問う道具である。分類の付いた質問には読み手役の記録の検査（guard `reading-check`）が掛かる。AI どうしの問いに人向けの検査と提示の手順が付く）
- 採らなかった案: 質問の分類 `ndf-ask:cost` を借りる（PR #5188 で使った回避。分類の意味が変わり、オーガナイザーが利用者へ問うてしまう）
- **代償**: レーンから計画へリクエストを開く入口が 2 つ（`question` と `consult open`）になる。レーンの conductor は、相談の回答を背景の待ち（`consult wait`）で待ち、レーンの起動し直しは使わない。処理の回数は、設計から数えると次のとおりである。費用（トークン・秒）は測っていないので、良くなったとも悪くなったとも書かない。リリース後に測る（「未確認のまま残ること」）
  - 増える処理（止まり 1 件あたり）: `consult open` の CLI の起動が相談の件数だけ。`consult wait` の CLI の起動が 1 回以上（1 回の待ちの上限 3,000 秒ごとに 1 回、相談全体の上限 6,000 秒までで最大 2 回）。待つ間の計画の読み取りが 5 秒ごと（DB の読み取りで、AI のトークンは使わない）。回答 1 件ごとに `consult apply` の CLI の起動が 1 回（その子の `ndf cross-review decide` の起動は、これまで conductor が直に打っていたのと同じ 1 回）
  - 無くなる処理（止まり 1 件あたり）: 利用者への質問 1 件ごとの、`AskUserQuestion` の提示と、分類の付いた質問への読み手役の確かめ（guard `reading-check`）。利用者が答えるまでの待ち（数時間に及ぶことがある）
  - 変わらない処理: レーンの起動し直しの回数（これまでの利用者への質問は、開いた質問の画面へ回答を入力するので起動し直しが無く、この設計の待ちも起動し直しを使わない）
- 採らなかった案: 回答を今の返送（耐久ワークフローがレーンの conductor を起動し直して回答を伝える仕組み）で返す（回答ごとか止まりごとに起動し直しが 1 回増える。今の返送は受け取ったかをレーンの作業ごとの番号で判定するので、指摘ごとのリクエストの適用を確かめられない。束ね方・起動の抑止・再開の続き方を返送の側に新しく作る必要がある）
- 採らなかった案: レーンの conductor が質問の画面を開いたまま回答を待ち、画面へ返す（`AskUserQuestion` を使う案と同じく人向けの検査と提示が付く。待つ間にほかの作業へ進めない）
- 根拠: Value 1「ワークフロー上の課題（再起動・告知・確認）で、利用者に操作を求めない」・Value 9「1 つのモジュール・クラス・関数が 1 つの責務を持ち、名前から役割が読める」（MVV バージョン 11）

### 決定 7: オーガナイザーの判断をレーンへ届けるため、`review_decision` のリクエストにだけ選んだ選択肢の回答を許す

- **質問**: `ndf lanes answer --by organizer` で記録できる回答を、どの範囲まで広げるか
- **選んだ案**: 種類 `review_decision` のリクエストに限り、問いの選択肢のどれかを `--result` に受ける。ほかの種類は `returned` だけのまま（承認は `--by human` だけ）。`review_decision` の回答は承認の記録を書く経路（`_evidence_argv`）に入れず、承認ゲートの分類や引数との混在を断る（「レビューの判断を承認の記録から切り離す」）
- 採らなかった案: `--by organizer` にすべての回答を許す（承認ゲートとレッドラインの質問の回答まで AI が記録できるようになる）
- **代償**: 回答の検査が、リクエストの種類で分岐する
- 根拠: Value 1「任せても「必ず人の承認が要る操作」は人の手に残る」（MVV バージョン 11）

### 決定 8: オーガナイザーへ送れないときも止まらないため、送れなければ「決められない」ときの選択を記録する

- **質問**: レーンの conductor がオーガナイザーへ質問を送れないとき（`ndf lanes consult open` の断る条件の表の、レーンの作業が無い・スプリントの作業が動いていない・計画が止まっている）、どうするか（要求仕様の「未決」の 3 行目）
- **選んだ案**: `ndf lanes consult open` が断ったら、レーンの conductor は決められないとみなす。解き方の全体像の規則で選ぶ。判断で足すラウンドの上限の内なら `--choice round --by conductor` を記録する（critical の指摘は残りが 2 以上のとき）。上限に達したラウンドの区分（critical の指摘は残りが 2 未満）なら、既定の選択（テストの失敗は `skip`、ほかは `gate`）を `--by conductor` で記録する。どちらも記録した後に打ち直す。送れた後の回答待ちは、今の「回答待ちの停止」（作業を保留して別の作業へ進む）のまま
- 採らなかった案: 送れるまで待つ（計画が止まっている間、レビューが進まない）
- 採らなかった案: 上限に達したラウンドの区分でも `round` を記録する（I4 で `decide` が断るので、レーンが閉じ方を持たないまま止まる）
- **代償**: オーガナイザーへ届けば判断だけで閉じられた指摘にも、ラウンドを 1 つ使う。上限に達したラウンドの区分では、オーガナイザーが見れば直せた指摘も承認資料へ回る
- 根拠: Value 3「判断の要らない手順（待ち・集計・検査・記録・整形・起動の組み立て）は仕組みが進めるので、結果が実行ごとにばらつかない」（MVV バージョン 11）

### 決定 9: 番号の付いた指摘を承認する人へ見せるため、MVV の記録の保留を残し、承認資料に「承認ゲートで見る指摘」の欄を足す

- **質問**: 番号の付いた指摘を承認資料へ載せる経路を、今の MVV の記録の行のまま使うか（要求仕様の「未決」の 4 行目）
- **選んだ案**: 設計承認ゲートの保留は、今の MVV の記録の行（`redline`・`deferred`）と MVV 判定の欄のまま使う。加えて、承認資料に欄「承認ゲートで見る指摘」を足す。欄には、スプリントの済んだステップの結果に残る cross-review の `outputs.gate_findings` を並べる。リリース承認ゲートでも同じ欄が出る。欄の載せ方は次のとおりである
  - 項目ごとに、PR・番号・指摘の本文（承認対象の操作を述べた文）・閉じ方・理由・決めた者を載せる
  - 項目は、PR ごとに「その PR の最後の head」と照らして、今も有効か、差し替えで無効になったかを分ける。単位の PR は、スプリントのブランチへ自動でマージされる。リリース承認の対象は、別の PR（スプリントの PR）である。そのため、承認対象の PR の head とだけ照らすと、取り込まれた単位の PR の項目がすべて外れてしまう

    | 項目の PR | 照らす head | 有効なとき |
    | --- | --- | --- |
    | 承認対象の PR（質問の PR） | 資料を作る時点の head | 項目の `head` が一致する |
    | 単位の PR | マージ済みならマージした時点の head、開いていれば今の head | 項目の `head` が一致し、その単位の PR が承認対象のブランチへ取り込まれている（マージ済み）か、承認対象そのものである |

  - 有効な項目は、PR・番号・操作の本文・閉じ方・理由・決めた者を本文に並べる。取り込まれた単位の PR の項目も同じで、承認する人が操作の中身を読める
  - 承認対象の PR か取り込まれた単位の PR で、項目の `head` が照らす head と違う項目（判定の後に head を差し替えた PR の判定や、判定した head を確かめられない項目）は、外さずに「今の head では確かめていない判定」として本文と理由を載せる。判断を当ててからラウンドを回さずに終えた起動の見送りも、承認する人が読めるようにするためである
  - 取り込まれずに閉じた単位の PR の判定だけを「古い判定」として件数で載せる
  - 単位の記録のファイルが、呼んだ OS の利用者の持ち物でないか、グループやほかの利用者が書き込める権限だったとき、または壊れていて読めなかったときは、項目を推測で作らず、単位の名前と読めなかった理由を「今の head では確かめていない判定」に載せる。リリース承認ゲートを省かない理由にも数える
  - 項目の `head` は、起動全体のレビュー済みの head ではなく、その指摘を判定したラウンドで相手役の全員が読んだ head である。後のラウンドで相手役がその指摘を出し直すか確かめ直したときだけ新しくなる
  - 保存先の閲覧範囲を限れないとき（`material` の `private` が偽）は、MVV 判定の欄と同じく、件数と全文の参照先だけを載せ、指摘の本文と理由を載せない
  - 同じ指摘（PR と指摘の id が同じもの）が MVV 判定の欄の保留にもあるときは、新しい欄に本文を載せ、MVV 判定の欄にはその件数と「承認ゲートで見る指摘」の欄への参照だけを載せる。保留の件数と、承認ゲートを省かない働きは変えない
- 採らなかった案: リリース承認ゲートでも MVV の記録の保留を読む（読む PR の範囲を決める #4105 の課題で、この変更の範囲の外）
- 採らなかった案: MVV の記録の行だけに頼る（承認済みの MVV の無いリポジトリでは見送りの区分 `gate` の見送りが記録に書かれず、リリース承認ゲートでは保留を読まない）
- **代償**: 承認資料を組む処理が、MVV 判定の欄と新しい欄で同じ指摘を照らす。照らす鍵（PR と指摘の id）を MVV の記録の行と `outputs.gate_findings` の両方に持たせる
- 根拠: Value 1「そこには、作る要否が決められた書式でそろい、一度で読み切れる量の材料が届く」（MVV バージョン 11）

### 決定 10: テストの失敗で止まり続けないため、テストの失敗にも「直さない」を許し、確かめていないことを承認資料に残す

- **質問**: 修正担当に直させても関連するテストが失敗する（`test_failed`）とき、呼び出した AI が選べる選択肢をどうするか
- **選んだ案**: `fix`・`round`（判断で足すラウンドでテストを直させる）と `skip`（直さない理由を書く）を受ける。`skip` で閉じたときの結果は次のとおりで、手元のテストが通ったとは記録しない
  - `skip` が閉じるのは欠け `tests` だけである。残った欠けで終わり方を決め直し、ほかの欠けも停止の条件も無いときだけ結果の `status` を `ok` にする。ほかの欠けが残れば、その欠けで今までどおり止まる（受け入れ条件 16）
  - テストの状態は `failed` のまま残す
  - 結果 JSON の `decisions` に、テストのコマンドと理由を載せる。`warnings` には、見送ったテストの件数と、内容は承認資料の欄「承認ゲートで見る指摘」にあることだけを述べる固定の文を載せる。`warnings` は記録のコメントの「注意」にそのまま載るためである
  - 記録のコメントの指摘の表では、行 `tests` の「指摘」と「見送った理由」の欄に固定の文（関連するテストの失敗を見送ったこと）だけを載せ、テストの名前・コマンド・理由を写さない。記録のコメントは PR の読者すべてが読め、承認資料と違って閲覧範囲で載せ方を変えられないので、テストの名前・コマンド・理由は承認資料の欄だけで読める（下のリリース承認ゲートの省かない理由と同じ扱い）
  - `outputs.gate_findings` に種類 `tests` の項目として、失敗したテストの名前・コマンド・理由を載せ、承認する人が承認資料で見る
  - MVV の記録に、見送りの区分 `gate` の行（名前 `tests`）を書く。レビューの保留になるので、設計承認ゲートは MVV 判定で省かれない（決定 2）
  - ただし、単位の実装のレビューは設計承認の後に走るので、そこで書いた保留は設計承認ゲートの判定に使われない。また、リリース承認ゲートを省くかの判定（`progress/gate/checks.py` の `may_skip`）はレビューの保留を読まない（読むようにする変更は #4105 の範囲）。そこで、リリース承認ゲートの検査（`CHECKS_BY_GATE` の `release`）に 1 つ足す。スプリントの済んだステップの結果の `outputs.gate_findings` のうち、決定 9 の規則で有効な項目と今の head では確かめていない項目のうち、種類 `redline`（番号の付いた指摘。決定 9）・`tests`・`harm`（未解決のもの。直った記録は数えない）・`unreadable`（単位の記録を読めなかった。決定 9）・`settled`（判断の残らないまま `review_settled` で終えた。決定 11。後の起動で欠けが解けて閉じた記録は数えない）のものを数え、1 件でもあればリリース承認ゲートを省かない
  - `redline` を数えるのは、設計承認の後の実装で単位の PR に足された認証・認可の変更（共通原則の C2）などを、リリース承認ゲートで必ず人が承認するためである。単位の PR の番号付きの指摘は設計承認ゲートの判定に使われないので、リリース承認ゲートを省けるようにする変更（#4105）が入った後も、この検査が人の承認を残す
  - 省かない理由には、種類別の件数だけを載せる。省かない理由は PR のコメントにそのまま載り、承認資料と違って閲覧範囲を限れない。テストの名前・見送った理由・読めなかった理由には非公開の環境や利用者のデータの情報が入りうるので、閲覧範囲で載せ方を変える承認資料の欄「承認ゲートで見る指摘」だけに載せる
  - 理由には、次のどれに当たるかを書く（手順書で決める）。必須の CI が同じテストを実行する・差分と関係の無い既知の失敗（ベースのブランチでも落ちる）・どちらでもない（CI が無い、または CI がそのテストを実行しない）
  - 必須の CI が同じテストを実行するリポジトリでは、マージは今までどおり CI の結果で決まる。そうでないリポジトリでは、確かめていないことが承認資料に残り、承認する人が見る
- 採らなかった案: テストの失敗に `gate` を許す（`skip` でも承認資料に載るので、選択肢を 2 つに分ける意味が無い）
- 採らなかった案: `skip` の結果を、手元のテストが通ったのと同じ `ok` だけにする（CI が無いリポジトリで、確かめていないテストが済んだと記録される）
- **代償**: 手元のテストの失敗を直さないまま承認ゲートへ進むことがある
- 根拠: Value 13「出した後は実際に使って受け入れ条件が確かめられ、確かめていないものは済んだと記録されない」（MVV バージョン 11）

### 決定 11: #5198 の工程の続け方を利用者へ問わないため、レーンの conductor → オーガナイザー → ラウンドの追加の順で決め、設定を書き換える `extend` を無くす

- **質問**: #5198 が足す、延長ラウンドを使い切って止まった工程の続け方の質問（要求仕様の H7）を、誰の判断に置き換え、決められないときに何をするか。`recover` の `--by`・`--via` と、`metrics.recovery` の `ask_source` をどう扱うか
- **選んだ案**: `metrics.recovery` を、利用者への質問の材料から、呼び出した AI の判断の材料に変える
  - `ask_source` を消し、`AskUserQuestion` を出さない。progress-tracking の「問う手順」（読み手役の確かめ・`ask-forward` での中継・回答の値の聞き直し・`.ndf` の置き換えの C7 の承認の質問）を消す
  - 選択肢を `round`（続ける）・`reopen`（前の工程に戻す）・`cancel`（スプリントを中止する）にする。`round` は、止まったレビューの欠けへ `ndf cross-review decide` で判断を記録し、`ndf progress retry` → `next` で打ち直すことである。判断で足すラウンドの上限の内なら欠けへ `round` を、上限に達していれば既定の選択（`gate`・テストは `skip`）を記録する。`decide` が選択肢を返さない欠け（判断で足すラウンドも使い切った後の `rounds`・`last_round`）には何も記録しない
  - この設計では、続けるのに要る値（`required`）を読めない停止でも `metrics.recovery.choices` を組み、空にしない。#5198 が選択肢を空にしたのは、`extend` の値を組めなかったためである。`round` は `required` を使わない
  - 停止が示す選択肢は、打ち直しがレビューのステップを通るかで 2 通りになる。どちらの場合も、相談で示す選択肢と、決められないときの既定の選択は、停止が示した `metrics.recovery.choices` から作る

    | 停止 | `metrics.recovery.choices` | 決められないときの既定の選択 |
    | --- | --- | --- |
    | 打ち直すとレビューまで戻る（`passes_review` と `launch_by_default` が真） | `round`・`reopen`（戻し先ごと）・`cancel` | `round` |
    | 打ち直してもレビューまで戻らない（どちらかが偽） | `reopen`（戻し先ごと）・`cancel` | 最も後ろの戻し先への `reopen` |

  - 判断の順は次のとおりで、決定 6〜8 と同じ形にそろえる
    1. `sign_off` が真なら、#5198 の責了の手順のとおり、CI が通ったことと、相手役がまだ読んでいない差分に問題が無いことを確かめる。どちらも問題が無ければ、問わずに責了で工程を終える。CI が失敗中か未完了、または読んでいない差分に問題が見つかれば、2 へ進む（要求仕様の受け入れ条件 24）
    2. レーンの conductor（並列開発計画の外では呼んだ conductor）が、停止の `metrics.recovery.choices` にある `round` か `reopen` を決める。`reopen` は `recover --by conductor --via self` で記録する
    3. 決められなければ、レーンの conductor は `ndf lanes consult open` の工程の続け方の形でオーガナイザーへ送る。`--choices` には、停止の `metrics.recovery.choices` の選択肢だけを並べる（`round` は停止に載っているときだけ）。オーガナイザーは利用者へ中継せずにその中から選び、`ndf lanes answer --by organizer` で記録する。`reopen`・`cancel` は、レーンの conductor が `recover --by organizer --via lane --answer-id <リクエスト>` で適用する。`recover` は、そのリクエストの回答を計画の記録から読んで照らしてから工程を動かす（「`ndf progress recover` の変更」）
    4. オーガナイザーも決められない・送れない（`consult` が `Refused`）・計画の外のときは、上の表の既定の選択を選ぶ。どちらも利用者を待たない
  - 判断で足すラウンドも使い切り、残った欠けのどれにも `decide` が選択肢を返さないときは、cross-review の `run` は停止理由 `review_settled`（新設）で終わる。工程は、この停止理由を `incomplete` と同じ行き先へ送る。設計 PR のドキュメントレビューのテンプレートの `review-fixed` は、`review_settled` を設計の検査（`design-check`）へ送る。そのため、選べる判断の無いまま同じ停止へ戻らない。残った欠けは、承認資料の「承認ゲートで見る指摘」に種類 `settled` の項目として載り、確かめを通ったとは記録しない（「`ndf cross-review run` の変更」）
  - `cancel` は、オーガナイザーの回答をレーンで受けたときだけ `recover` が受ける。並列開発計画の外ではどの AI も選ばない
  - `recover` の `--by` を `conductor`・`organizer` に、`--via` を `self`・`lane` に絞り、`--answer` を `--reason` に改名する。決めた者と理由は、今の事象 `recovery_answered` と工程を動かす事象の理由の文に残る
- 採らなかった案: `extend` を残し、オーガナイザーに選ばせる（`extend` は元の clone の `.ndf/review.json` を書き換える。共通原則の C7 に当たり、PR を通らない手元の書き換えなので、承認ゲートでも人が見ない。判断で足すラウンドで、設定を変えずに同じく続けられる）
- 採らなかった案: `extend` を残し、選んだときだけ C7 の承認を利用者へ問う（レビューの途中に承認を足すことになり、利用者の方針と共通原則の「承認ゲートを足さない」に反する）
- 採らなかった案: `recover` を消し、`routes` の `retry --later reopen` と `cancel` を使わせる（戻し先を停止の選択肢と照らす検査と、中断からの再開（Value 3）と、停止と決めた者を結ぶ記録を失う）
- 採らなかった案: レーンの conductor にも `cancel` を許す（中止したスプリントは `retry --later reopen` でも開き直せず、計画のほかのレーンの順序にも関わる。計画を統括するオーガナイザーの判断にする）
- 採らなかった案: `review-fixed` の `incomplete` をすべて設計の検査へ送る（選べる判断の残る停止まで先へ進み、AI が判断して直せた指摘が承認ゲートへ回る）
- 採らなかった案: 選べる判断の残らない停止でも `round` を示し続ける（`decide` が何も記録できず、打ち直すと同じ停止へ戻る）
- 採らなかった案: 工程の続け方を、指摘ごとの `consult` に分けて送る（`reopen` と `cancel` は工程への判断で、指摘ごとに答えると回答どうしが食い違いうる）
- **代償**: AI が延長ラウンドの上限そのものを上げる経路は無くなる。上限を上げたい利用者は、#5198 の手順書のとおり `.ndf/review.json` の `limits` を自分で書く。AI が続けられるのは判断で足すラウンド（ラウンドの区分ごとに 2）までで、その後は「承認ゲートで見る」で閉じる
- 根拠: Value 1「利用者が手を止めるのは、作るかを決めるときと、出してよいかを決めるときだけである」・Value 1「任せても「必ず人の承認が要る操作」は人の手に残る」・Value 13「確かめていないものは済んだと記録されない」（MVV バージョン 11）。共通原則の C7

### 決定 12: H7 の書き換え先を確かにするため、#5198 のマージの後に実装し、欠けの名前は #5198 の名前に合わせる

- **質問**: まだ `main` に無い #5198 の経路を、どの順序で書き換えるか。#5198 が変える欠けの名前と、この設計の名前をどう合わせるか
- **選んだ案**: 実装の単位を流す前に、#5198 が `main` へマージされたことを確かめ、スプリントのブランチへ `main` を取り込む。H7 の書き換えは、取り込んだ後の単位「工程の続け方」（実装計画）でだけ行う。ほかの単位も、#5198 が触る同じファイル（`finish_decide.py`・`rounds_decide.py`・`drive.py`・`cli.py`・cross-review の手順書）を、取り込んだ後の形から変える
  - 延長枠切れの欠けの名前は、#5198 の `extension_rounds>=<続けるのに要る値>`（`contracts/review_gaps.required_name`）をそのまま使う。この文書と詳細設計書の `rounds` はこの名前を指し、`decide` の `--finding` には結果の欠けの `name` をそのまま渡す。`decisions_decide` は欠けを種類（`no_extension_round`）で比べるので、名前の形に依らない
  - #5198 が足す欠け `unreviewed_fix`（名前 `last_round`。最後の修正を相手役がまだ読んでいない）は、`no_extension_round` と同じく `round` だけを受ける。上限に達したラウンドの区分では選択肢を持たない。残った欠けのどれにも選択肢が無ければ、`run` は停止理由 `review_settled` で終わり、工程は `incomplete` と同じ行き先（`design-pr-review` の `review-fixed` では設計の検査）へ進む。#5198 の `review-fixed` は `incomplete` の行き先を持たず工程が止まるので、テンプレートにこの行き先を足す（決定 11）
  - 行数の見積（実装計画の Task 1 の `drive.py` 984 行など）は、取り込んだ後に測り直す
- 採らなかった案: #5198 のマージを待たずに、#5198 のブランチの上で実装する（#5198 の差分が #5204 の PR に混ざり、レビューと取り込みの順序が崩れる）
- 採らなかった案: 欠けの名前を `rounds` に戻す（#5198 の工程の層が名前から続けるのに要る値を読むので、読む側を壊す）
- **代償**: #5198 のマージまで、H7 の単位を流せない。ほかの単位は #5198 と同じファイルを触るので、取り込みで衝突を解くことがある
- 根拠: Value 9「下の層は上の層を読まず、依存の輪が無い」（MVV バージョン 11）。欠けの語を両方の層が読む `contracts/review_gaps.py` の 1 か所に置く #5198 の形を崩さない

## 影響と危険

- **働く範囲**: 利用先のリポジトリでも働く。cross-review を使うすべての工程（設計・ドキュメントレビュー・実装の単位・コードレビュー）と、並列開発計画のレーンとオーガナイザー
- **プロジェクトごとに違うもの**: 無し。判断で足すラウンドの上限と実害を直すラウンドの上限は、予備延長枠と同じく NDF 全体で 1 つの値で、上限の設定（`contracts/limits/cross-review.decided-rounds.json` と `contracts/limits/cross-review.harm-rounds.json` ）だけが持つ。環境変数もリポジトリの設定も足さない（「判断で足すラウンドの上限の値の読み方」）
- **当たるモード**: `standard`・`legacy-refactor`・`light`・`documentation` で cross-review を通すもの。`operation` は cross-review を通さない
- **壊れうる箇所**: 承認済みの MVV があるリポジトリでは、番号の付いた指摘を修正担当が直すようになり、MVV の記録の書き込みが増える。直しても `redline` の行が残るので、設計承認ゲートを MVV 判定で省かない件数は変わらない（受け入れ条件 5）
- **同じファイルを触る別の変更**: リリース承認ゲートで保留を読む #4105 が `progress/gate/asking.py` の MVV 判定の欄を触る。この変更は同じファイルの別の関数（新しい欄）だけを足す
- **同じファイルを触る別の変更（#5198）**: #5198 が `finish_decide.py`・`rounds_decide.py`・`drive.py`・`domains/crossreview/cli.py`・`progress/plan_runs.py`・`progress/gate/asking.py`・cross-review の手順書と、H7 の `progress/run_failed.py`・`progress/recover.py` を触る。#5198 のマージの後に `main` を取り込んでから実装する（決定 12）

### 代表のリポジトリでの振る舞い

| 代表のリポジトリ | 設定の要点 | 直した後に起きること | この種類で扱えなくなること |
| --- | --- | --- | --- |
| Web サービス | テストのコマンドと CI を持ち、実装の単位のレビューを流す | 秘密・認証・データを扱う単位のレビューが番号の付いた指摘で止まらず、修正担当が直す。止まったときは conductor の判断で進み、番号は承認資料に載る | 無し |
| モバイルアプリ | 手元で実行できないテストを CI に任せる（`scope_command` を外す） | テストの失敗の判断は手元で実行したテストだけに当たる。ほかは Web サービスと同じ | 無し |
| 業務文書だけ | 設計・文書のレビューだけを流す | 文書の PR で見送りの区分 `gate` の見送り（課題の本文の写しなど）が承認資料の新しい欄に載る | 無し |

### このリポジトリだけの事情

- 無し（ブランチの運用やリリースの形に依らない、cross-review と並列開発計画の振る舞いの変更のため）

## 用語

| 用語 | 意味 | 用語集への反映 |
| --- | --- | --- |
| 指摘の判断 | cross-review が止まったときに、呼び出した AI（レーンの conductor かオーガナイザー）が、残った指摘ごとに「直す」「直さない」「ラウンドを足す」「承認ゲートで見る」のどれかを決めた記録。指摘の名前と発生回（その欠けを開いたラウンドの番号）の組に当てる。`ndf cross-review decide` が PR の状態の保存先へ追記し、次の起動が指摘へ当てる | 追加（`ndf-cross-review`） |
| 判断で足すラウンドの上限 | 指摘の判断でラウンドを足せる数。ラウンドの区分（`--round-pool`）ごとに数え、予備延長枠とは別に数える。上限に達したラウンドの区分では「直さない」か「承認ゲートで見る」で閉じ、決められなければテストの失敗は「直さない」、ほかは「承認ゲートで見る」を記録する。critical の指摘は残りが 2 未満で上限に達したとみなす。実害を確かめた指摘にはこの上限を当てず、実害を直すラウンドの上限で数える | 追加（`ndf-cross-review`） |
| 実害を直すラウンドの上限 | 実害を確かめた指摘（判断に `--harm` を付けたもの）を直すラウンドと読み直すラウンドを足せる数（値 4）。ラウンドの区分ごとに、判断で足すラウンドとも予備延長枠とも別に数える。使い切っても実害の記録が閉じなければ、レビューを完了にせず `incomplete` で止める | 追加（`ndf-cross-review`） |
| MVV に反する指摘 | cross-review の指摘のうち、承認済みのプロジェクト MVV に反するもの（指摘の基準 5）。必ず人の承認が要る操作に当たるものも修正担当へ渡り、番号は MVV の記録と承認資料に残る | 意味の変更（`ndf-cross-review`） |
| 予備延長枠 | cross-review の 1 つのラウンドの区分で、判断で足すラウンドと実害を直すラウンドを除く延長ラウンドを回せる数。使い切った後は、呼び出した AI が指摘の判断で閉じるか、判断で足すラウンドの上限の内でラウンドを足す | 意味の変更（`ndf-cross-review`） |
| 延長ラウンド | 通常ラウンドの後に 1 つずつ足すラウンド。延長の理由で 3 種類に分け、`decided`（判断で足すラウンド）は判断で足すラウンドの上限まで、`harm`（実害を直すラウンド）は実害を直すラウンドの上限まで、ほかの理由のものは予備延長枠の大きさまで、ラウンドの区分ごとに別に数える | 意味の変更（`ndf-cross-review`） |
| 根拠の行の確かめ | 誤りは直るまで残り、見送れない。判断で足すラウンドの上限に達した後だけ、「承認ゲートで見る」で、確かめを通っていないことを承認資料に載せて先へ進める | 意味の変更（`ndf-cross-review`） |
| レビューの保留 | 対象の PR の cross-review の記録に残り、1 件でもあれば承認ゲートを MVV 判定で省かないもの。承認資料に載せて人が見るもの（番号の付いた指摘と、見送りの区分が `gate` の見送り・見送りの区分の無い見送り・知らない区分の値の見送り）と、呼び出した AI の判断を待つもの（見送りの区分 `needs_decision` の見送り。判断で `decided` か `gate` に変わるまでの間だけ）の 2 種類がある | 意味の変更（`ndf-loop`） |

## テスト設計

1 列目の数字は要求仕様の受け入れ条件の番号、`I<番号>` はこの文書の不変条件、「決定 <番号>」はこの文書の決定の記録である。

| 受け入れ条件・不変条件・決定 | どの振る舞いで縛るか | どう壊したら落ちるべきか |
| --- | --- | --- |
| 1・2・I1 | C1・C4 の番号の付いた指摘が修正担当へ渡る指摘に入り、直した・見送ったで閉じ、終わり方の判定が `held_finding` を返さない | 振り分けに番号の除外を戻すと落ちる |
| 受け入れ条件 3・決定 9 | 番号の付いた指摘がある結果を工程の結果に置くと、承認資料の「承認ゲートで見る指摘」に番号と操作の本文が出る（設計承認ゲートとリリース承認ゲートの両方） | 欄を設計承認ゲートだけにすると落ちる |
| 決定 9 | スプリントのブランチへマージ済みの単位の PR の、最後の head の項目は、リリース承認ゲートの資料の本文に番号・操作・理由が並ぶ。同じ PR の head を差し替える前の項目は「今の head では確かめていない判定」に本文と理由つきで並び、取り込まれずに閉じた単位の PR の項目は本文に並ばず「古い判定」の件数に入る。`private` が偽なら件数と参照先だけが載り、理由の文が載らない。MVV 判定の欄の保留と同じ指摘は、新しい欄に 1 回だけ本文が出る | head を照らさない・取り込まれた単位の PR の項目を件数だけにする・`private` を見ない・重ねて載せると落ちる |
| 4・14・I7 | 記録のコメントに、番号・終わり方・閉じた理由が載る。判断で閉じた指摘には決めた者・理由・日時も載る | 番号の列か決めた者を落とすと落ちる |
| 5・I1 | 番号の付いた指摘を直した PR でも MVV の記録に `redline` の行が書かれ、保留が残る | 直した指摘に `fixed` の行を書くと落ちる |
| 6 | 見送りの区分 `needs_decision` の見送りが欠け `undecided_finding` になり、`held_finding` は出ない。`outputs.gate_findings` には載らない | 見送りの区分を保留だけにして欠けにしない・承認資料の欄に載せると落ちる |
| 7 | 手動確認（要求仕様の「検証手段」）。手順書と確定仕様に人へ戻す手順が残らないことを読む | — |
| 8・12・I2 | 止まった結果の欠けがどれも `decide` で名指せる名前を持ち、要約と停止の文に「人へ戻す」が無い（`max_rounds` と `drive.CRITICAL_LEFT` を含む） | 停止の文を今の文へ戻すと落ちる |
| 9・I6 | `consult` が種類 `review_decision` のリクエストを開き、そのリクエストはオーガナイザーが利用者へ中継するリクエストの並びに入らない | `review_decision` を利用者へ中継する並びに入れると落ちる |
| 10・I6 | `review_decision` のリクエストへ `--by organizer` で選択肢と理由の回答を記録でき、その回答が元のレーンの作業へ返り、リクエストの `finding` と回答の `result`・`reason` を読める。ほかの種類は `returned` 以外を断る | 種類の分岐を外し、承認の質問にも選択肢の回答を許す・回答を返さないと落ちる |
| 11・I4・I5 | 上限の内では `round` を記録でき、打ち直すと同じラウンドの区分に延長の理由 `decided` の延長ラウンドが 1 つ回る。上限に達すると `round` と `fix` を断り、`tests` には `skip`、ほかには `gate` を受ける | ラウンドの区分の名前を変える・上限を数えない・上限の後に選べる選択肢を無くすと落ちる |
| 13 | `fix` を記録して打ち直すと、その指摘が判断で足すラウンドで修正担当へ渡り、`fixed` で閉じる | 線引きでその指摘を残すと落ちる |
| 15 | 予備延長枠が 0 のラウンドの区分で `round` を記録して打ち直すと、`no_extension_round` で止まらずにラウンドが回る | 判断で足すラウンドを予備延長枠から数えると落ちる |
| 16・I3 | 2 件のうち 1 件だけ `skip` を記録して打ち直すと、その 1 件だけが見送りで閉じ、相手役を起動せず、残る 1 件が欠けに残る | 判断の無い指摘まで閉じると落ちる |
| I3 | 当てた判断と同じ判断の打ち直しは `ok` で追記しない。当てた後で未解決へ戻る前の指摘への別の判断は `invalid` で、`outputs.applied` を返し追記しない。未解決へ戻った指摘への判断は追記する | 別の判断に `ok` を返す・追記すると落ちる |
| I8 | 判断を当てた記録と判断で足すラウンドを書いた直後に止めた状態から打ち直すと、同じラウンドを `PENDING` で再開し、判断で足すラウンドの数が 1 のまま | 当てた記録だけを先に書くと落ちる |
| 処理の流れの `DECIDED` の 2 | 未解決の指摘をすべて `skip` で閉じ、`rounds` への `round` も記録して打ち直すと、相手役を起動せずに終わり方を決め直し、判断で足すラウンドを数えない | `rounds` への `round` だけでラウンドを回すと落ちる |
| 17 | 承認ゲートの変更要求の後のラウンドの区分の名前が `g1.r0` になる（今のテストを残す） | 判断でラウンドの区分の名前を進めると落ちる |
| 処理の流れの `DECIDED` の 4 | 予備延長枠を使い切って止まった結果の残りの指摘をすべて `skip` か `gate` で閉じて打ち直すと、`no_extension_round` を出さずに `ok` になる。判断の追記なしに打ち直しても、`rounds` だけの欠けで同じ停止を返さない | `no_extension_round` を指摘と別に出し続けると落ちる |
| 処理の流れの `DECIDED` の 5 | 単位の PR の最後の指摘を `skip` で閉じてラウンドを回さずに終えると、`--reviewed-pr-out` に前回の全員が読んだラウンドの head が書かれる。PR の head か比較元が変わっていれば、判断で足すラウンドを 1 つ回して読み直す。予備延長枠を使い切った後でも `no_extension_round` に戻らない | 証跡を書かない・head が変わったのに古い head を書くと落ちる |
| 決定 5・「実害を確かめた指摘」 | `--harm` を付けた指摘は判断で足すラウンドの上限に達した後も `fix` を受け、`skip`・`round`・`gate` を断る。実害の記録は、相手役が別の文や別の id で同じ実害を出し直しても閉じず、相手役の全員が記録の名前を名指して「直った」と答えたときだけ閉じる。`harm` の枠（4）を使い切ると `harm_unfixed` の `incomplete` になり、`decide` はどの選択肢も受けない | 上限の後に `gate` を受ける・指摘のキーの変化で記録を閉じる・`harm` の枠を判断で足すラウンドか予備延長枠から数えると落ちる |
| 「判断の打ち直しと当てた後の判断」 | 通常の `fix` を記録した後に、同じ `fix` に `--harm` だけを足した判断を送ると、追記されて実害の記録ができる。後で `--harm` を外した判断を送っても実害の記録は残る | `--harm` の有無を見ずに打ち直しとして捨てると落ちる |
| 「延長ラウンドの 3 種類」・決定 4 | 予備延長枠を使い切ったラウンドの区分でも、判断で足すラウンドと実害を直すラウンドは回る。重さ major の実害の記録を直したラウンドの後には、責了にせず読み直すラウンドが `harm` で回る | 3 種類を 1 つの枠で数える・major の実害の修正を責了で閉じると落ちる |
| `decide` の組の表の注 | 判断で足すラウンドの残りが 1 のとき、critical の指摘への `fix` と `round` を断り、`outputs.choices` に `skip`・`gate` を返す。残りが 2 なら `fix` を受け、直すラウンドと読み直すラウンドの 2 つを回し、修正担当が起動される | 予備延長枠の残りで `pre_fix` を判定し、修正担当を起動せずに枠だけ使うと落ちる |
| I3 | 前の発生回への回答の打ち直しは、未解決へ戻った後の新しい発生回に当たらない（当てた発生回なら `ok` で追記せず、そうでなければ `invalid`） | 発生回を見ずに最新の判断を当てると落ちる |
| 18 | 判断の記録が無い状態で収束・責了した結果が、今と同じ要約・欠け・判断を返す | 判断の記録が空のときにも `DECIDED` を当てると落ちる |
| 19 | 承認ゲートの質問（質問の分類が承認ゲートの接頭辞のレーンの質問）を `ndf lanes question` で開くと、種類は `lane_question` のまま、オーガナイザーが利用者へ中継するリクエストの並びに入る。そのリクエストへの `--by organizer` の回答は、今までどおり `returned` 以外を断る | 承認ゲートの質問を `review_decision` と同じに扱い、中継の並びから外すと落ちる |
| 決定 7 | `review_decision` のリクエストへの `--by organizer` の回答（`gate` などの選択肢）では、`ndf answer` も `ndf release-steps answer` も打たれない（`_sub_result` が呼ばれない）。`--gate`・`--notes`・`--drop` か承認の材料の引数を添えた回答は、初めての回答でも、記録済みの回答と同じ結果をもう一度送ったときでも `Refused` で、本文に `source` を持つ `review_decision` への回答は `Refused` で、何も記録しない。`consult` は選択肢の語の外の `--choices` を `invalid` で断る | `review_decision` の回答を `gate_question` の判定に通す・承認ゲートの引数を受ける・呼び出し側の選択肢をそのまま保存すると落ちる |
| 決定 6・決定 7（待ちと適用） | 同じ番号の PR を持つ 2 つのリポジトリと、同じ指摘の名前（`tests`）を持つ 2 つのスプリントから `consult open` すると、別々のリクエストが開く。`review_decision` に回答しても、レーンの作業に `row_answered` が書かれず、返送の対象（`deliver.pending`）に入らない。`consult wait` は、1 件だけ回答済みの間は返らず、すべて回答済みで `answered`、計画の中止で `plan_ended`、`paused` では待ち続け、相談全体の上限で `expired` を返す。`consult apply` の閉じる事象が、計画のステートマシンへ実際に追記できる（書き手の検査 `model.check_writer` を通る）。`-修正` で始まる理由と、引用符・改行・`$(...)` を含む理由が、`decide` の本物の引数の解析器を通る。子が `invalid` なら `stale` で閉じ、ロック待ちの超過なら閉じない。`undecided` の回答は子を打たずに閉じる。`stale`・`withdrawn` で閉じたリクエストへの `apply` は `ok` を返さない。回答済みのリクエストへの `close` とオーガナイザーの `request close` は断られる。開き終える前・最後の `apply` の後・工程を進める前のそれぞれで止めて再開の手順を流すと、欠けた相談だけが開き、済んだ適用はもう一度打たれず、工程の停止が残っていれば続きのコマンドが打たれる。質問と理由の秘密に見える値は、計画の事象と `ndf lanes status` の両方で伏せてある | 使い直すキーから `sprint_state` かリポジトリを落とす・`review_decision` の回答で `row_answered` を書く・書き手 `conductor` で閉じる・理由を独立した要素で渡す・恒久的な失敗で開いたまま残す・閉じた理由を見ずに `ok` を返す・秘密を伏せずに計画へ書くと落ちる |
| 決定 8 | `consult` が、断る条件の表のそれぞれ（スプリントの作業に当たらない・スプリントの作業が `pending`・`completed`・`cancelled`・計画が `paused`・`pending`・`completed`・`cancelled`）で `Refused` を返し、計画へ書かない。スプリントの作業と計画がどちらも `running` なら開く | 状態を見ずにスプリントの作業の有無だけで開くと落ちる |
| 決定 1・`decide` の組の表 | 番号の付いた指摘への `skip` は見送りの区分 `gate` で閉じ、`outputs.gate_findings` に載る | 番号の付いた指摘の `skip` を `decided` にすると落ちる |
| 決定 10（リリース承認ゲート） | 取り込まれた単位の PR の結果に、有効な種類 `tests` か `redline`（C2 の番号の付いた指摘など）の項目が 1 件あると、MVV 判定が従うと出ても `may_skip` はリリース承認ゲートを省かず、理由に種類別の件数だけが載る（テストの名前・見送った理由は載らない）。取り込まれずに閉じた単位の PR の項目（古い判定）なら省く判定を変えない。今の head では確かめていない `tests` の項目は省かない理由に入る | `release` の検査を足さない・無効な項目でも省かないと落ちる |
| 決定 10 | テストの失敗だけが残る結果で `tests` に `skip` を記録して打ち直すと `ok` になり、テストの状態は `failed` のまま、`decisions` にテストのコマンドと理由が載り、`warnings` と記録のコメントには件数と固定の文だけが載ってテストの名前・コマンド・理由が載らず、`outputs.gate_findings` に種類 `tests` でテストの名前と理由が載り、MVV の記録に保留の行が書かれる。判断していない指摘の欠けも残る結果では、`tests` だけが閉じ、結果は残る欠けで止まる | `warnings`・承認資料の項目・保留の行を落とす・テストを通ったと書く・`skip` で全体を `ok` にすると落ちる |
| 20・決定 11 | #5198 の延長枠切れの停止の記録（設計 PR のドキュメントレビュー・未解決の指摘が残る）から組んだ `metrics.recovery` が、`ask_source` を持たず、`choices` の 1 番目が `round`、`extend` を含まない。`round` の `command` が `ndf progress retry`。`required` を読めない停止でも `choices` が空にならない。工程が出す停止の記録（`ndf progress show` の `gaps` と `metrics.recovery.review`）だけから `decide` の `--finding`・`--occurrence`・`--round-pool` を組んで打つと受け付けられ、`retry` → `next` でレビューが再開する。`undecided_finding` か `harm_unfixed` が残る停止では `sign_off` が偽 | `ask_source` を残す・`extend` を残す・`round` を推奨にしない・停止の事象で `occurrence` を落とす・`round_pool` を載せない・新しい欠けを数えないと落ちる |
| 21・決定 11 | `consult` の工程の続け方の形（`--stage`・`--stop`）が `review_decision` のリクエストを `target: recovery` で開き、利用者へ中継する並びに入らない。`--by organizer` の `reopen:<戻し先>`・`cancel` の回答を受け、選択肢の外を断る。指摘の形の引数と同時に渡すと断る。レビューまで戻る停止とレビューまで戻らない停止のそれぞれで、手順書が組む `--choices` が停止の `metrics.recovery.choices` と同じで、戻らない停止への `round` の回答は断る | 工程の続け方の質問を中継の並びに入れる・指摘の形と混ぜて受ける・戻らない停止で `round` を示すと落ちる |
| 22・決定 11 | 判断で足すラウンドの上限の内と、上限に達したラウンドの区分の両方で、延長枠切れで止まった工程の欠けへ決定 8 の規則で `decide` を記録して `retry` → `next` を打つと、工程が先へ進み、元の clone の `.ndf/review.json` のバイト列が変わらない。判断で足すラウンドも使い切り、`decide` が選択肢を返さない欠けだけが残ると、`run` は `review_settled` で終わり、`design-pr-review` の `review-fixed` から設計の検査へ進み、`outputs.gate_findings` に種類 `settled` の項目が載る。レビューまで戻らない停止の既定の選択は、最も後ろの戻し先への `reopen` | 判断で足すラウンドを回さない・設定を書き換える・`review_settled` を工程の停止にする・`settled` を承認資料に載せないと落ちる |
| 23・決定 11 | `recover` が `--choice extend`・`--value`・`--via chat`・`--answer` を引数の誤りで断る。`--choice cancel` は `--by organizer --via lane --answer-id` のときだけ受け、`--by conductor` や `--via self` では `invalid` で、事象を書かない。`--by` が `conductor`・`organizer` のほかなら断る。`--via lane` の `reopen`・`cancel` は、計画に無い回答 ID・種類か `target` の違うリクエスト・別のスプリントか工程か停止への回答・オーガナイザーでない回答・別の選択肢か別の戻し先の回答を `invalid` で断り、事象を書かない | `extend` を受ける・レーンの conductor の `cancel` を受ける・回答 ID を計画と照らさないと落ちる |
| 24・決定 11 | `sign_off` が真の `metrics.recovery` は今と同じく `sign_off` を返し、`pending` の続きのコマンドも今と同じ形で組める（#5198 の今のテストを残す）。手順書の確かめは手動確認（`sign_off` が真でも CI の成功と読まれていない差分を確かめ、問題があれば判断の順の 2 へ進む）。#5198 の形の記録（`extend`・`--via chat`・`answer` のキー）を残した停止では、`pending` が今のパーサーで受かるコマンドだけを組み、済んだ操作を打ち直さず、設定を書き換える前の `extend` では設定を書き換えない | `sign_off` の判定を変える・旧い形の記録から廃止した引数を組む・済んだ移動を打ち直すと落ちる |
| 決定 12 | 延長枠切れの欠け（名前 `extension_rounds>=<値>`）と `unreviewed_fix`（名前 `last_round`）へ、結果の名前のまま `decide --choice round` を記録でき、上限に達したラウンドの区分では選択肢を返さない | 名前を `rounds` だと決めて比べる・`last_round` を断ると落ちる |
| 単位のレビューの起動 | 単位のレビューの起動が `--stop-on-hold` を持たず、PR の指定（`--pr`）と結果の返却（`--reviewed-pr-out`）を今までどおり持つ（`tests/route/test_templates.py` の今のテストを直す） | 起動から `--pr` か `--reviewed-pr-out` を落とすと落ちる |

## 設計の結果

ファイルと関数の粒度の設計は、詳細設計書 [issue-5204-design-detail.md](./issue-5204-design-detail.md) にある（新設する関数が 2 つ以上あり、既存の関数のシグネチャも変えるので、別ファイルにした）。

| 課題 | 扱い | 統合先 | 触るファイル |
| --- | --- | --- | --- |
| #5204 | 実装する | — | `plugins/ndf/src/ndf/domains/crossreview/finish_decide.py`、`plugins/ndf/src/ndf/domains/crossreview/journal.py`、`plugins/ndf/src/ndf/domains/crossreview/fixer.py`、`plugins/ndf/src/ndf/domains/crossreview/rounds_decide.py`、`plugins/ndf/src/ndf/domains/crossreview/drive.py`、`plugins/ndf/src/ndf/domains/crossreview/report_decide.py`、`plugins/ndf/src/ndf/domains/crossreview/cli.py`、`plugins/ndf/src/ndf/domains/crossreview/cli_args.py`、`plugins/ndf/src/ndf/domains/crossreview/decisions.py`（新設）、`plugins/ndf/src/ndf/domains/crossreview/decisions_decide.py`（新設）、`plugins/ndf/src/ndf/domains/records/mvv_decide.py`、`plugins/ndf/src/ndf/core/route/launch_scripts.py`、`plugins/ndf/src/ndf/progress/plan_runs.py`、`plugins/ndf/src/ndf/progress/units_invoke.py`、`plugins/ndf/src/ndf/progress/plan/__init__.py`、`plugins/ndf/src/ndf/progress/plan/cli.py`、`plugins/ndf/src/ndf/progress/plan/deliver.py`、`plugins/ndf/src/ndf/progress/gate/asking.py`、`plugins/ndf/src/ndf/progress/gate/checks.py`、`plugins/ndf/src/ndf/progress/stage_inputs.py`、`plugins/ndf/src/ndf/domains/records/mvv_gate.py`、`plugins/ndf/src/ndf/progress/run_failed.py`（#5198 のマージ後）、`plugins/ndf/src/ndf/contracts/review_gaps.py`（#5198 のマージ後）、`plugins/ndf/src/ndf/progress/recover.py`（#5198 のマージ後）、`plugins/ndf/contracts/schemas/io/progress.args.schema.json`（#5198 のマージ後）、`plugins/ndf/contracts/schemas/io/progress.result.schema.json`（#5198 のマージ後）、`plugins/ndf/skills/progress-tracking/SKILL.md`（#5198 のマージ後）、`plugins/ndf/skills/development-workflow/references/approval-answer.md`（#5198 のマージ後）、`plugins/ndf/tests/progress/test_recover.py`（#5198 のマージ後）、`plugins/ndf/contracts/causes/review_settled.json`（新設）、`plugins/ndf/contracts/schemas/causes.schema.json`、`plugins/ndf/src/ndf/contracts/causes.py`、`plugins/ndf/src/ndf/contracts/routing.py`、`plugins/ndf/contracts/templates/design-pr-review.json`、`plugins/ndf/contracts/limits/cross-review.decided-rounds.json`（新設）、`plugins/ndf/contracts/limits/cross-review.harm-rounds.json`（新設）、`plugins/ndf/contracts/limits/lanes.consult-total.json`（新設）、`plugins/ndf/contracts/data/review-criteria.json`、`plugins/ndf/contracts/schemas/io/cross-review.args.schema.json`、`plugins/ndf/contracts/schemas/io/cross-review.result.schema.json`、`plugins/ndf/contracts/schemas/io/lanes.args.schema.json`、`plugins/ndf/contracts/schemas/io/lanes.result.schema.json`、`plugins/ndf/contracts/schemas/internal/mvv-validation.schema.json`、`plugins/ndf/docs/contracts/commands.md`、`plugins/ndf/skills/cross-review/SKILL.md`、`plugins/ndf/skills/cross-review/docs/01-state-and-review.md`、`plugins/ndf/skills/cross-review/docs/02-fix-and-rotation.md`、`plugins/ndf/skills/cross-review/docs/03-rounds-and-tests.md`、`plugins/ndf/skills/development-workflow/references/asking.md`、`plugins/ndf/skills/development-workflow/references/parallel.md`、`plugins/ndf/skills/development-workflow/references/project-mvv.md`、`plugins/ndf/skills/development-workflow/references/approval-request.md`、`docs/specifications/cross-review-bounded-rounds.md`、`docs/specifications/cross-review-round-pools.md`、`docs/specifications/cross-review-project-mvv.md`、`docs/specifications/cross-review-impact-severity.md`、`docs/specifications/cross-review-heavy-finding-verification.md`、`docs/specifications/cross-review-later-rounds-and-leftovers.md`、`docs/specifications/ndf-implement-stage-review-units.md`、`docs/specifications/ndf-review-units-file-and-design-gate.md`、`docs/specifications/ndf-mvv-gate-every-pace.md`、`docs/specifications/ndf-writing-criteria-and-reading-check.md`、`docs/specifications/ndf-rebuild-libraries.md`、`docs/glossary/glossary.json`、`docs/glossary.md`、`docs/glossary/ndf-cross-review.md`、`docs/glossary/ndf-loop.md`、`plugins/ndf/tests/domains/crossreview/test_crossreview_finish.py`、`plugins/ndf/tests/domains/crossreview/test_crossreview_journal.py`、`plugins/ndf/tests/domains/crossreview/test_crossreview_rounds.py`、`plugins/ndf/tests/domains/crossreview/test_crossreview_report.py`、`plugins/ndf/tests/domains/crossreview/test_crossreview_decide.py`（新設）、`plugins/ndf/tests/domains/records/test_mvv_review_holds.py`、`plugins/ndf/tests/progress/test_plan_answer.py`、`plugins/ndf/tests/progress/test_plan_consult.py`（新設）、`plugins/ndf/tests/progress/test_sprint_templates.py`、`plugins/ndf/tests/route/test_templates.py`、`plugins/ndf/tests/progress/gate/test_gate_findings_section.py`（新設）、`plugins/ndf/tests/progress/gate/test_gate_checks.py` |

## 未確認のまま残ること

| 項目 | 内容 |
| --- | --- |
| 工程のやり直しで区分が進まないこと | 要求仕様の根本原因 3 は、コードを読んで推した内容である。`progress/folding.py` の `_retried` は世代も戻し回数も進めないことをコードで読んだが、PR #5158 の工程の記録では実行して確かめていない。この設計はラウンドの区分を進めずに判断で足すラウンドを回すので結論は変わらない。実装の単体テスト（受け入れ条件 15）で、同じ区分のまま打ち直して回ることを確かめる |
| 実害を直すラウンドの上限 4 が足りるか | 値は、直すラウンドと読み直すラウンドの組を 2 回試せる数である。実害の確認が誤りだったときの費用を抑えるために上限を置いた。リリース後に、`harm_unfixed` で止まった件数と、そのうち実害の確認が誤りだった件数を見る |
| 判断で足すラウンドの上限 2 が足りるか | 値は利用者の方針（「もう 1 ラウンド」）に、オーガナイザーの判断の後の 1 回を足した数である。リリース後の確かめ（要求仕様の「リリース後の確認の計画」の、上限に達して閉じた指摘の件数の行。受け入れ条件 15 の行ではない）で、上限に達して「承認ゲートで見る」で閉じた件数を見る |
| 相談の費用と相談全体の上限 6,000 秒 | 決定 6 の処理の回数は設計から数えたもので、トークンと秒は測っていない。上限 6,000 秒は 1 回の待ちの上限（3,000 秒）の 2 回分として置いた値で、オーガナイザーの回答にかかる時間を測っていない。リリース後に、相談 1 件あたりの回答までの秒・`consult wait` の起動の回数・`expired` で閉じた件数を見る |

## 外部の調査

省く: 判断の順序（レーンの conductor → オーガナイザー → ラウンドの追加）は利用者の方針が決め、記録の形は NDF の既存の記録（cross-review の状態の保存先・計画のリクエストと回答・上限の設定）の延長で決まる、プロジェクトの中の取り決めだけで形が決まる変更のため
