# cross-review: 止まったレビューを、レーンの conductor とオーガナイザーが決めた内容で先へ進める（#5204）

これまで、cross-review は番号の付いた指摘（必ず人の承認が要る操作に当たる指摘）や、延長ラウンドの使い切りで止まると判断を利用者へ戻していた。利用者が答えても、その答えをレビューへ戻す経路が無く、単位のレビューが止まり続けた。この設計では、番号の付いた指摘も修正担当へ渡し、止まったときは呼び出した AI（レーンの conductor、決められなければオーガナイザー）が指摘ごとの判断を記録し、打ち直すとその判断で指摘が閉じるか、ラウンドが 1 つ足されて回るようにする。採らなかった案は「決定の記録」に、外部の調査を省いた理由は末尾にある。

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

設計に要る今の構造は次のとおりである（パスの起点は `plugins/ndf/src/ndf/`）。

| 場所 | 今の振る舞い |
| --- | --- |
| `domains/crossreview/journal.py` の `_blocking` | 番号の付いた指摘（`redline`）は、重さによらず修正担当へ渡さず、収束も止めない |
| `domains/crossreview/finish_decide.py` の `_finish` | 番号の付いた指摘を欠けにしない。`stop_on_hold` が真なら、直していない番号の付いた指摘と、区分 `needs_user`・無い・知らない値の見送りを欠け `held_finding` にする。予備延長枠を使い切ったら欠け `no_extension_round` で止める |
| `core/route/launch_scripts.py` の `UNIT_REVIEW` | 単位のレビューの起動に `--stop-on-hold` を付ける |
| `domains/crossreview/rounds_decide.py` の `plan`・`next_slot` | 延長ラウンドの数を区分ごとに数える。予備延長枠を足す手段は、既定の区分での承認ゲートの変更要求（`--gate-rejections`）だけである |
| `progress/folding.py` の `StepProgress` | 区分の名前の世代と戻し回数は、承認ゲートの変更要求・開き直し・未了への戻しで進む。工程のやり直し（`ndf progress retry`）では進まない |
| `progress/plan/__init__.py` の `answerable_request` | `--by organizer` で記録できる回答は、レーンへ戻す `returned` だけである |
| `domains/records/mvv_decide.py` の `judged_findings`・`review_holds` | 番号の付いた指摘は、終わり方によらず MVV の記録に `redline` の行として書かれ、設計承認ゲートを省かない保留になる |
| `progress/gate/asking.py` の `material` | 承認資料の「MVV 判定」の欄に保留の件数と本文を載せる。リリース承認ゲートは保留を読まない（#4105 で扱う） |

## 文脈と制約

- 人の承認は、設計承認ゲートとリリース承認ゲートの 2 つだけで取る。承認ゲートを足さない（要求仕様の「含まない」と共通原則）
- 共通原則の「必ず人の承認が要る操作」の表（C1〜C8）は変えない
- 環境の不備による停止（`precondition`・`deps_missing`・`work_stopped`・`wait_timeout`・`infra_wait`・`mvv_record_failed`）の扱いは変えない
- cross-review は `progress/` を読まない（依存は `progress` → `ndf cross-review` の一方向。確定仕様 [cross-review-round-pools.md](../docs/specifications/cross-review-round-pools.md) の「外部連携」）
- 承認ゲートの変更要求で工程に入り直したときの区分の名前の進み方（`<工程の id>.g<世代>.r<戻し回数>`）は変えない（受け入れ条件 17）
- 後方互換は求めない（MVV の Value 4）。`--stop-on-hold` と欠けの種類 `held_finding` は残さずに消してよい
- 修正担当は PR のファイルを直してコミットするだけで、秘密の値・ruleset・本番の設定をその場で変えない（要求仕様の前提 2）

## 解き方の全体像

```mermaid
flowchart TB
  S(["cross-review が止まる<br>未解決の指摘・テストの失敗<br>MVV に反する指摘・判断の要る見送り"])
  C{"呼び出した AI が<br>指摘ごとに決める"}
  O{"オーガナイザーが<br>決める（レーンだけ）"}
  D["指摘の判断を記録<br>ndf cross-review decide"]
  A["打ち直す"]
  X(["判断で指摘が閉じる<br>直す・ラウンドなら 1 ラウンド回る"])
  S --> C
  C -- "決めた" --> D
  C -- "決められない" --> O
  O -- "決めた" --> D
  O -- "決められない" --> D
  D --> A --> X
```

- この設計では、番号の付いた指摘も通常の指摘と同じく修正担当へ渡り、直すか理由を付けて見送るかで閉じる。番号は MVV の記録と、承認資料の新しい欄「承認ゲートで見る指摘」に残る
- この設計では、cross-review は止まっても人へ戻さず、結果の欠けに「呼び出した AI が判断する指摘」を並べる。呼び出した AI は、指摘ごとに「直す」「直さない（理由）」「ラウンドを足す」を `ndf cross-review decide` で PR の状態の保存先に記録する。決められないときは「ラウンドを足す」を記録する
- この設計では、レーンの conductor は、決められない指摘を `ndf lanes consult` でオーガナイザーだけへ送る。オーガナイザーは利用者へ中継せずに選択肢を選び、`ndf lanes answer --by organizer` で記録する
- この設計では、打ち直すと cross-review が判断を読み、「直さない」の指摘を見送りで閉じる。「直す」か「ラウンドを足す」があれば、使い切った区分でも判断で足すラウンドを 1 つ回す。判断で足すラウンドは区分ごとに 2 までである。上限に達した区分の指摘は、呼び出した AI が「直さない」か「承認ゲートで見る」で閉じる。「承認ゲートで見る」で閉じた指摘は承認資料に載る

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
| PR のレビューの状態（状態ファイル。指摘の台帳とラウンドの記録） | `ndf cross-review run` | PR | 指摘・ラウンド | 終わり方・見送りの区分・区分の名前 |
| 指摘の判断の記録（状態の保存先の追記だけのファイル） | `ndf cross-review decide` | PR | 判断 1 件 | 選択肢（直す・直さない・ラウンドを足す・承認ゲートで見る）・決めた者・理由・日時 |
| 計画のリクエスト | 計画のステートマシン（`ndf lanes`） | 計画 | リクエスト・回答 | リクエストの種類・回答の語・回答した者 |

`run` は判断の記録を読むだけで書かない。`decide` は状態ファイルを読むだけで書かない。判断を指摘へ当てたことは、`run` が状態ファイルの指摘の行（当てた判断の番号）に残す。

### 不変条件

| # | 集約 | 条件 | 破れたときの扱い |
| --- | --- | --- | --- |
| I1 | PR のレビューの状態 | 番号の付いた指摘は、ほかの指摘と同じく修正担当へ渡り、直した・見送った・未解決のどれかで終わる。終わり方によらず、MVV の記録には `redline` の行として書かれる | 記録を書けなければ今と同じく `mvv_record_failed` で止まる |
| I2 | PR のレビューの状態 | 結果の欠けのうち判断で閉じられるもの（未解決の指摘・判断の要る見送り・MVV に反する指摘・テストの失敗・延長ラウンドの使い切り）は、どれも `ndf cross-review decide` で名指せる名前を持つ。結果の文に「人へ戻す」を含まない | テストで落とす |
| I3 | 指摘の判断の記録 | 追記だけで持つ。同じ指摘への判断が複数あれば、当てる前の最新の 1 件だけが効く。判断を当てた指摘は、後のラウンドで未解決へ戻ったときだけ新しい判断を受ける | 当てた判断の打ち直しは何も増やさない |
| I4 | 指摘の判断の記録 | 「ラウンドを足す」と「直す」は、区分ごとの判断で足すラウンドの上限（`cross-review.decided-rounds`）の内でだけ記録できる。「承認ゲートで見る」は上限に達した区分でだけ記録できる | `decide` が `invalid`（終了コード 2）で断り、選べる選択肢を返す |
| I5 | PR のレビューの状態 | 判断で足すラウンドは延長ラウンドとして同じ区分に記録し、区分の名前を変えない | テストで落とす |
| I6 | 計画のリクエスト | 種類 `review_decision` のリクエストは、オーガナイザーが選んだ選択肢で回答でき、利用者へ中継しない。ほかの種類への `--by organizer` の回答は、今までどおり `returned` だけである | `answer` が `Refused` で断る |
| I7 | PR のレビューの状態 | 「直さない」で閉じた指摘は、記録のコメントに決めた者・理由・日時が載る | テストで落とす |

### ドメインイベント

| # | イベント | 発生元 | 受け手 |
| --- | --- | --- | --- |
| E1 | 相手役が、番号の付いた指摘を書いた | 相手役（`run` がジャーナルへ書く） | 修正担当・MVV の記録 |
| E2 | 修正担当が、指摘を直したか理由を付けて見送った | 修正担当 | `run`（収束の判定） |
| E3 | cross-review が、判断で閉じられる欠けを残して止まった | `run` | 呼び出した AI |
| E4 | 呼び出した AI が、指摘ごとの判断を記録した | `decide` | `run`（次の起動） |
| E5 | レーンの conductor が、オーガナイザーへ判断の質問を送った | `ndf lanes consult` | オーガナイザー |
| E6 | オーガナイザーが、選んだ選択肢を回答として記録した | `ndf lanes answer --by organizer` | レーンの conductor（回答の返送） |
| E7 | 判断で足すラウンドが 1 つ回った | `run` | 相手役・修正担当 |
| E8 | 打ち直した起動が、判断を指摘へ当てて閉じた | `run` | 記録のコメント・MVV の記録 |
| E9 | 番号と操作が承認資料に載った | 承認資料を組む `progress/gate/asking.py` | 承認する人 |

## 構成要素

| 要素 | 責務 |
| --- | --- |
| 振り分け（`journal.py`） | 番号の付いた指摘を、重さに従って修正担当へ渡す。判断を当てた指摘の終わり方と、決めた者・理由・日時を指摘の行へ書く |
| 終わり方の判定（`finish_decide.py`） | 判断で閉じられる欠けを、判断の名前つきで返す。`held_finding` と `stop_on_hold` を除く。区分 `needs_decision` の見送りを欠けにし、区分 `gate` の見送りは欠けにせず件数を要約に載せる |
| 判断の検査（`decisions_decide.py`。新設） | 判断 1 件が今の状態で選べるかを決める純粋な関数（I3・I4）。当てる判断を指摘ごとに 1 件へ絞る |
| 判断の記録（`decisions.py`。新設） | 状態の保存先の判断の記録ファイルへの追記と読み出し。`ndf cross-review decide` の本体 |
| ラウンドの計画（`rounds_decide.py`） | 当てていない判断があるときの起動の扱い `DECIDED` と、判断で足すラウンド（延長ラウンド、延長の理由 `decided`）の数え方 |
| 収束ループの駆動（`drive.py`） | 起動の始めに判断を読み、指摘へ当てる。判断で足すラウンドでは、「直す」の指摘を線引きによらず修正担当へ渡す |
| 記録のコメント（`report_decide.py`）と結果の出力（`outputs.py`） | 番号と閉じた理由を指摘ごとに載せる。承認ゲートで見る指摘（番号の付いた指摘と区分 `gate` の見送り）を `outputs.gate_findings` に出す |
| 見送りの区分（`mvv_decide.py`・`review-criteria.json`・`fixer.py`） | 区分を `needs_decision`・`gate`・`decided`・`filed`・`not_applicable` にする。レビューの保留（承認ゲートを省かない保留）になる区分は `needs_decision`・`gate`・無い・知らない値 |
| 単位のレビューの起動（`launch_scripts.py`）と単位の結果（`units_invoke.py`） | `--stop-on-hold` を外す。単位ごとのレビューの `outputs.gate_findings` を単位の PR 番号つきで工程の結果へ集める |
| 計画の質問と回答（`progress/plan/__init__.py`・`progress/plan/cli.py`） | `ndf lanes consult` で種類 `review_decision` のリクエストを開く。そのリクエストへの `--by organizer` の回答に、選んだ選択肢を許す |
| 承認資料（`progress/gate/asking.py`） | 欄「承認ゲートで見る指摘」を足し、スプリントの済んだステップの結果の `outputs.gate_findings` を集めて並べる |
| 手順書と確定仕様 | 止まったときの判断の順と `ndf cross-review decide`・`ndf lanes consult` の使い方を書き、人へ戻す手順を消す |

```mermaid
flowchart TB
  subgraph progress["progress（工程と計画）"]
    U["単位のレビューの起動と単位の結果"]
    P["計画の質問と回答"]
    M["承認資料"]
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

計画の質問と回答は cross-review を呼ばない。レーンの conductor が回答を読み、`ndf cross-review decide` を打つ（図に辺を描かないのはそのためである）。図はコードの構成要素だけを描き、表の最後の行の手順書と確定仕様を含めない。

## 入出力のコントラクト

### `ndf cross-review decide`（新設）

| 項目 | 内容 |
| --- | --- |
| 入力 | `--pr`（整数・必須）・`--repo`（文字列・任意）・`--state-dir`（任意。`run` と同じ既定）・`--round-pool`（任意。`run` と同じ形。既定の区分は空）・`--finding`（文字列・必須。欠けの `name`。テストの失敗は `tests`、延長ラウンドの使い切りは `rounds`）・`--choice`（必須。`fix`・`skip`・`round`・`gate`）・`--reason`（文字列・必須）・`--by`（必須。`conductor`・`organizer`） |
| 出力（成功） | `status: ok`。`outputs.decision`（記録した判断）と `outputs.choices`（その指摘で今選べる選択肢）。同じ判断の打ち直しは何も足さずに `ok` |
| 失敗の形 | 状態の保存先が無い・指摘の名前が状態に無い → `precondition`（3）。選べない選択肢（I4・「直さない」を受けない根拠の記述の誤り・「承認ゲートで見る」を受けないテストの失敗）→ `invalid`（2）。どちらも `outputs.choices` を返す |
| 互換性 | 新設。既存の呼び出し側は無い |

選択肢と指摘の種類の組は次のとおりである。`fix` と `round` は判断で足すラウンドの上限の内でだけ、`gate` は上限に達した区分でだけ受ける（I4）。

| 欠けの種類 | `fix` | `skip` | `round` | `gate` |
| --- | --- | --- | --- | --- |
| 未解決の指摘・判断の要る見送り・MVV に反する指摘 | 受ける | 受ける | 受ける | 受ける |
| 根拠の記述の誤り（NDF が見つけた指摘） | 受ける | 受けない（見送れない） | 受ける | 受ける |
| テストの失敗（`tests`） | 受ける | 受ける（CI で確かめる） | 受ける | 受けない |
| 延長ラウンドの使い切り（`rounds`） | 受けない | 受けない | 受ける | 受けない |

上限に達した区分の `rounds` は選べる選択肢を持たない。残った指摘をそれぞれ `skip` か `gate` で閉じると、次の起動はラウンドを要さずに終わり方を決め直す。

### `ndf cross-review run` の変更

| 項目 | 内容 |
| --- | --- |
| 削る引数 | `--stop-on-hold` |
| 削る欠けの種類 | `held_finding` |
| 足す欠けの種類 | `undecided_finding`（区分 `needs_decision` の見送り） |
| 足す出力 | `outputs.gate_findings`: 承認ゲートで見る指摘の並び（`id`・`items`（番号の並び。無ければ空）・`outcome`・`reason`・`by`） |
| 変える文 | `no_extension_round`・`mvv_unresolved`・`test_failed` の要約と停止の文から「人へ戻す」を消し、`ndf cross-review decide` で判断することを書く |
| 互換性 | `--stop-on-hold` を渡す既存の呼び出しは引数の誤りで止まる。呼び出しは `launch_scripts.py` の 1 か所だけで、同じ変更で外す |

### `ndf lanes consult`（新設）と `ndf lanes answer` の変更

| 項目 | 内容 |
| --- | --- |
| `consult` の入力 | `sprint_id`（位置・必須）・`--questions`（JSON のファイル・必須。指摘ごとの問いと選択肢）・`--pr`（整数・必須） |
| `consult` の出力 | `status: ok`。`outputs.request`（開いたリクエストのキー）。同じ問いの開いたリクエストがあれば使い直す |
| `consult` の失敗 | レーンの作業が無い → `Refused`（終了コード 4）。呼び出したレーンの conductor は「決められない」として `round` を記録する（決定 8） |
| `answer` の変更 | 種類 `review_decision` のリクエストへの `--by organizer` は、問いの選択肢のどれかを `--result` に受ける。ほかの種類は今のまま |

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
    C->>O: ndf lanes consult
    alt 送れない
      C->>R: decide --choice round --by conductor
    else 届いた
      O-->>C: answer --by organizer（選んだ選択肢か round）
      C->>R: decide --by organizer
    end
  end
  C->>R: run（打ち直し）
  R-->>C: ok か、残った欠け
```

打ち直した `run` の始めの扱いは次の順に決める（上から当てる。`rounds_decide.plan` の今の表の 3 の前に置く）。

| 条件 | 扱い |
| --- | --- |
| 判定待ちのラウンドがある | 今のまま（`PENDING`） |
| 当てていない判断がある | `DECIDED`: 判断を指摘へ当てる。「直す」か「ラウンドを足す」が 1 件でもあれば、判断で足すラウンドを 1 つ回す。無ければ相手役も修正担当も起動せずに終わり方を決め直す |
| それ以外 | 今のまま |

並列開発計画の外では、cross-review を呼んだ conductor が決め、決められなければ「ラウンドを足す」を記録する（オーガナイザーへは送らない）。

## 決定の記録

### 決定 1: レビューで人の承認を待たせないため、番号の付いた指摘も修正担当へ渡し、番号は記録と承認資料に残す

- **質問**: 番号の付いた指摘を、どの範囲で修正担当へ渡すか
- **選んだ案**: すべての番号の付いた指摘を、重さに従って修正担当へ渡す（`journal._blocking` から番号の除外を外す）。線引きで直さずに残す扱い（`parked`）は今までどおり付けない。MVV の記録は終わり方によらず `redline` の行のままにし、設計承認ゲートの保留を残す。`--stop-on-hold`・`held_finding`・`finish(stop_on_hold=...)` は消す
- 採らなかった案: 指摘を直すこと自体が人の承認の要る操作になる場合だけ人の承認を待たせる（#5185 の起票者の推定 S2。後から出た利用者の方針「レビューでは止めず、承認はゲートで取る」に置き換わった）
- 採らなかった案: `--stop-on-hold` を残して既定を偽にする（呼び出しが 1 か所だけで、残すと使われない引数と分岐が残る）
- **代償**: PR が意図して足したレッドラインの操作も、修正担当が「直す」側に倒すおそれがある。修正担当は見送りの理由を書いて閉じられ、保留は承認ゲートに残る
- 根拠: Value 1「利用者が手を止めるのは、作るかを決めるときと、出してよいかを決めるときだけである」・Value 7「人を害する・秘密・利用者のデータ・戻せない操作に関わる指摘は、効率に寄与しなくても直される」（MVV バージョン 11）

### 決定 2: 修正担当が判断を求めた指摘を呼び出した AI が決めるため、見送りの区分を作り直す

- **質問**: 修正担当の見送りの区分 `needs_user`（利用者の判断が要る）を、人へ戻さない形でどう扱うか
- **選んだ案**: 区分を次の 5 つにする。承認ゲートを省かない保留になるのは `needs_decision`・`gate`・無い・知らない値である。`needs_user` の古い記録は、知らない値として保留のままになる
  - `needs_decision`: 呼び出した AI の判断が要る。欠け `undecided_finding` にして止める
  - `gate`: 変える内容が承認ゲートで人が見るものに当たる（課題の本文の写しの範囲・反映できない承認ゲートの変更要求など）。欠けにせず保留にする
  - `decided`: 指摘の判断で直さないと決めた
  - `filed`
  - `not_applicable`
- 採らなかった案: `needs_user` の名前のまま欠けにする（「利用者」の語が、利用者へ戻さない振る舞いと食い違う）
- 採らなかった案: `needs_user` をすべて `gate` にする（修正担当が決めかねた指摘が、AI の判断を通らずに承認ゲートへ積み上がる）
- **代償**: 区分の集合に値を足すので、区分ごとに分岐する既存の規則を同じ変更で直す。直す規則は次のとおりで、どれも「どこを変えるか」へ載せる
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

### 決定 4: 「ラウンドを足す」を 1 ラウンドに抑えるため、判断で足すラウンドは同じ区分の延長ラウンドとして回す

- **質問**: 判断でラウンドを足すとき、新しい区分へ移すか、同じ区分に延長ラウンドを足すか（要求仕様の「未決」の 2 行目の後半）
- **選んだ案**: 同じ区分に、延長の理由 `decided` の延長ラウンドを 1 つ足す。数は予備延長枠と別に数え、区分の名前は変えない
- 採らなかった案: 戻し回数を進めた新しい区分へ移す（#5181 の起票者の推定 S11。新しい区分は通常ラウンドから始まり、1 回の判断で通常ラウンドの数（実装は 4）まで回る。利用者の方針は「もう 1 ラウンド」である）
- 採らなかった案: 予備延長枠の大きさへ足す（予備延長枠は相手役の読み直しのための枠で、判断の上限と混ぜると、どちらの上限に当たったかを停止の文で示せない）
- **代償**: 判断で足すラウンドは最後のラウンドの扱いになり、critical の無い修正は、相手役が読み直さないまま AI の責任で完了とする（責了）
- 根拠: Value 2「費用・時間・繰り返しの上限に当たれば、手を広げずにやめるか縮める」（MVV バージョン 11）

### 決定 5: 決められないまま回り続けないため、判断で足すラウンドを区分ごとに 2 までとし、上限の後は「承認ゲートで見る」で閉じる

- **質問**: 足したラウンドの後も決められないとき、ラウンドを足し続ける上限と、上限に達したときに何をするか（要求仕様の「未決」の 1 行目）
- **選んだ案**: 上限の設定 `cross-review.decided-rounds`（`contracts/limits/` に新設。値 2）を区分ごとに数える。上限に達した区分では `round` と `fix` を断り、`skip` か `gate` を選ばせる。`gate` で閉じた指摘は区分 `gate` の見送りになり、承認ゲートを省かない保留として承認資料の「承認ゲートで見る指摘」に載る
- 採らなかった案: 上限を置かずにラウンドを足し続ける（収束しない指摘に費用を使い続ける）
- 採らなかった案: 上限に達したら利用者へ質問する（レビューの途中に承認の工程を足すことになり、利用者の方針に反する）
- **代償**: 上限に達した指摘は、レビューでは直らないまま承認ゲートへ進む。承認する人がその件数を承認資料で見る
- 根拠: Value 1「AI が決められないことは、理由と根拠を添えて人へ戻ってくる」・Value 2「役に立たない繰り返し（同じ指摘の出し直し、指摘の無いレビューの追加）に費用を使わない」（MVV バージョン 11）

### 決定 6: 判断の質問を利用者へ届けないため、レーンの conductor は `AskUserQuestion` を使わず `ndf lanes consult` でオーガナイザーへ送る

- **質問**: レーンの conductor からオーガナイザーだけへ判断を渡す経路をどう作るか。今の質問の中継（`AskUserQuestion` → hook → `ndf lanes question`）に区分を足すか、計画へ直に載せるコマンドを足すか
- **選んだ案**: `ndf lanes consult` を足し、計画に種類 `review_decision` のリクエストを開く。中身は PR・指摘ごとの問い・選択肢で、オーガナイザーはこの種類を利用者へ問わない
- 採らなかった案: `AskUserQuestion` に新しい区分を足す（`AskUserQuestion` は人へ問う道具である。区分つきの質問には読み手役の記録の検査（guard `reading-check`）が掛かる。AI どうしの問いに人向けの検査と提示の手順が付く）
- 採らなかった案: 区分 `ndf-ask:cost` を借りる（PR #5188 で使った回避。区分の意味が変わり、オーガナイザーが利用者へ問うてしまう）
- **代償**: レーンから計画へリクエストを開く入口が 2 つ（`question` と `consult`）になる
- 根拠: Value 1「ワークフロー上の課題（再起動・告知・確認）で、利用者に操作を求めない」・Value 9「1 つのモジュール・クラス・関数が 1 つの責務を持ち、名前から役割が読める」（MVV バージョン 11）

### 決定 7: オーガナイザーの判断をレーンへ届けるため、`review_decision` のリクエストにだけ選んだ選択肢の回答を許す

- **質問**: `ndf lanes answer --by organizer` で記録できる回答を、どの範囲まで広げるか
- **選んだ案**: 種類 `review_decision` のリクエストに限り、問いの選択肢のどれかを `--result` に受ける。ほかの種類は `returned` だけのまま（承認は `--by human` だけ）
- 採らなかった案: `--by organizer` にすべての回答を許す（承認ゲートとレッドラインの質問の回答まで AI が記録できるようになる）
- **代償**: 回答の検査が、リクエストの種類で分岐する
- 根拠: Value 1「任せても「必ず人の承認が要る操作」は人の手に残る」（MVV バージョン 11）

### 決定 8: オーガナイザーへ送れないときも止まらないため、送れなければ「ラウンドを足す」を記録する

- **質問**: レーンの conductor がオーガナイザーへ質問を送れないとき（レーンの作業が無い・計画が止まっている）、どうするか（要求仕様の「未決」の 3 行目）
- **選んだ案**: `ndf lanes consult` が断ったら、レーンの conductor は決められないとみなす。`--choice round --by conductor` を記録して打ち直す。送れた後の回答待ちは、今の「回答待ちの停止」（作業を保留して別の作業へ進む）のまま
- 採らなかった案: 送れるまで待つ（計画が止まっている間、レビューが進まない）
- **代償**: オーガナイザーが決めれば閉じた指摘にも、ラウンドを 1 つ使う
- 根拠: Value 3「判断の要らない手順（待ち・集計・検査・記録・整形・起動の組み立て）は仕組みが進めるので、結果が実行ごとにばらつかない」（MVV バージョン 11）

### 決定 9: 番号の付いた指摘を承認する人へ見せるため、MVV の記録の保留を残し、承認資料に「承認ゲートで見る指摘」の欄を足す

- **質問**: 番号の付いた指摘を承認資料へ載せる経路を、今の MVV の記録の行のまま使うか（要求仕様の「未決」の 4 行目）
- **選んだ案**: 設計承認ゲートの保留は、今の MVV の記録の行（`redline`・`deferred`）と MVV 判定の欄のまま使う。加えて、承認資料に欄「承認ゲートで見る指摘」を足す。欄には、スプリントの済んだステップの結果に残る cross-review の `outputs.gate_findings`（単位の経路では単位の PR 番号つき）を並べる。リリース承認ゲートでも同じ欄が出る
- 採らなかった案: リリース承認ゲートでも MVV の記録の保留を読む（読む PR の範囲を決める #4105 の課題で、この変更の範囲の外）
- 採らなかった案: MVV の記録の行だけに頼る（承認済みの MVV の無いリポジトリでは区分 `gate` の見送りが記録に書かれず、リリース承認ゲートでは保留を読まない）
- **代償**: 同じ指摘が、設計承認ゲートでは MVV 判定の欄の保留と新しい欄の両方に出る
- 根拠: Value 1「そこには、作る要否が決められた書式でそろい、一度で読み切れる量の材料が届く」（MVV バージョン 11）

### 決定 10: テストの失敗で止まり続けないため、テストの失敗にも「直さない」を許し、CI で確かめる

- **質問**: 修正担当に直させても関連するテストが失敗する（`test_failed`）とき、呼び出した AI が選べる選択肢をどうするか
- **選んだ案**: `fix`・`round`（判断で足すラウンドでテストを直させる）と `skip`（PR に関係しない失敗と判断した理由を書く）を受ける。`skip` で閉じたら結果は `ok` で、`warnings` と `decisions` にテストのコマンドと理由を載せる。マージは今までどおり CI の結果で決まる
- 採らなかった案: テストの失敗に `gate` を許す（テストの合否は、承認ゲートで承認するかを決める材料にならない）
- **代償**: 手元のテストの失敗を見送ったまま CI へ進むことがある
- 根拠: Value 13（MVV バージョン 11）

## 影響と危険

- **働く範囲**: 利用先のリポジトリでも働く。cross-review を使うすべての工程（設計・ドキュメントレビュー・実装の単位・コードレビュー）と、並列開発計画のレーンとオーガナイザー
- **プロジェクトごとに違うもの**: 判断で足すラウンドの上限は、上限の設定（`contracts/limits/cross-review.decided-rounds.json` ）が持つ。環境変数で替えられる（今の上限の設定と同じ仕組み）。リポジトリの設定は足さない
- **当たるモード**: `standard`・`legacy-refactor`・`light`・`documentation` で cross-review を通すもの。`operation` は cross-review を通さない
- **壊れうる箇所**: 承認済みの MVV があるリポジトリでは、番号の付いた指摘を修正担当が直すようになり、MVV の記録の書き込みが増える。直しても `redline` の行が残るので、設計承認ゲートを MVV 判定で省かない件数は変わらない（受け入れ条件 5）
- **同じファイルを触る別の変更**: リリース承認ゲートで保留を読む #4105 が `progress/gate/asking.py` の MVV 判定の欄を触る。この変更は同じファイルの別の関数（新しい欄）だけを足す

### 代表のリポジトリでの振る舞い

| 代表のリポジトリ | 設定の要点 | 直した後に起きること | この種類で扱えなくなること |
| --- | --- | --- | --- |
| Web サービス | テストのコマンドと CI を持ち、実装の単位のレビューを流す | 秘密・認証・データを扱う単位のレビューが番号の付いた指摘で止まらず、修正担当が直す。止まったときは conductor の判断で進み、番号は承認資料に載る | 無し |
| モバイルアプリ | 手元で実行できないテストを CI に任せる（`scope_command` を外す） | テストの失敗の判断は手元で実行したテストだけに当たる。ほかは Web サービスと同じ | 無し |
| 業務文書だけ | 設計・文書のレビューだけを流す | 文書の PR で区分 `gate` の見送り（課題の本文の写しなど）が承認資料の新しい欄に載る | 無し |

### このリポジトリだけの事情

- 無し（ブランチの運用やリリースの形に依らない、cross-review と並列開発計画の振る舞いの変更のため）

## 用語

| 用語 | 意味 | 用語集への反映 |
| --- | --- | --- |
| 指摘の判断 | cross-review が止まったときに、呼び出した AI（レーンの conductor かオーガナイザー）が、残った指摘ごとに「直す」「直さない」「ラウンドを足す」「承認ゲートで見る」のどれかを決めた記録。`ndf cross-review decide` が PR の状態の保存先へ追記し、次の起動が指摘へ当てる | 追加（`ndf-cross-review`） |
| 判断で足すラウンドの上限 | 指摘の判断でラウンドを足せる数。区分ごとに数え、予備延長枠とは別に数える。上限に達した区分では「直さない」か「承認ゲートで見る」で閉じる | 追加（`ndf-cross-review`） |
| MVV に反する指摘 | cross-review の指摘のうち、承認済みのプロジェクト MVV に反するもの（指摘の基準 5）。必ず人の承認が要る操作に当たるものも修正担当へ渡り、番号は MVV の記録と承認資料に残る | 意味の変更（`ndf-cross-review`） |
| 予備延長枠 | cross-review の 1 つの区分で延長ラウンドを回せる数。使い切った後は、呼び出した AI が指摘の判断で閉じるかラウンドを足す | 意味の変更（`ndf-cross-review`） |
| レビューの保留 | 対象の PR の cross-review の記録に残る、番号の付いた指摘と、承認ゲートで人が見る区分（`needs_decision`・`gate`・無い・知らない値）の見送り。1 件でもあれば承認ゲートを省かない | 意味の変更（`ndf-loop`） |

## テスト設計

| 受け入れ条件・不変条件 | どの振る舞いで縛るか | どう壊したら落ちるべきか |
| --- | --- | --- |
| 1・2・I1 | C1・C4 の番号の付いた指摘が修正担当へ渡る指摘に入り、直した・見送ったで閉じ、終わり方の判定が `held_finding` を返さない | 振り分けに番号の除外を戻すと落ちる |
| 3・9 | 番号の付いた指摘がある結果を工程の結果に置くと、承認資料の「承認ゲートで見る指摘」に番号と操作が出る（設計承認ゲートとリリース承認ゲートの両方） | 欄を設計承認ゲートだけにすると落ちる |
| 4・14・I7 | 記録のコメントに、番号・終わり方・閉じた理由が載る。判断で閉じた指摘には決めた者・理由・日時も載る | 番号の列か決めた者を落とすと落ちる |
| 5・I1 | 番号の付いた指摘を直した PR でも MVV の記録に `redline` の行が書かれ、保留が残る | 直した指摘に `fixed` の行を書くと落ちる |
| 6 | 区分 `needs_decision` の見送りが欠け `undecided_finding` になり、`held_finding` は出ない | 区分を保留だけにして欠けにしないと落ちる |
| 7 | 手動確認（要求仕様の「検証手段」）。手順書と確定仕様に人へ戻す手順が残らないことを読む | — |
| 8・12・I2 | 止まった結果の欠けがどれも `decide` で名指せる名前を持ち、要約と停止の文に「人へ戻す」が無い | 停止の文を今の文へ戻すと落ちる |
| 9・10・I6 | `consult` が種類 `review_decision` のリクエストを開き、`--by organizer` で選択肢の回答を記録できる。ほかの種類は `returned` 以外を断る | 種類の分岐を外し、承認の質問にも選択肢の回答を許すと落ちる |
| 11・I4・I5 | 上限の内では `round` を記録でき、打ち直すと同じ区分に延長の理由 `decided` の延長ラウンドが 1 つ回る。上限に達すると `round` を断り、`gate` を受ける | 区分の名前を変えるか、上限を数えないと落ちる |
| 13 | `fix` を記録して打ち直すと、その指摘が判断で足すラウンドで修正担当へ渡り、`fixed` で閉じる | 線引きでその指摘を残すと落ちる |
| 15 | 予備延長枠が 0 の区分で `round` を記録して打ち直すと、`no_extension_round` で止まらずにラウンドが回る | 判断で足すラウンドを予備延長枠から数えると落ちる |
| 16・I3 | 2 件のうち 1 件だけ `skip` を記録して打ち直すと、その 1 件だけが見送りで閉じ、相手役を起動せず、残る 1 件が欠けに残る | 判断の無い指摘まで閉じると落ちる |
| 17 | 承認ゲートの変更要求の後の区分の名前が `g1.r0` になる（今のテストを残す） | 判断で区分の名前を進めると落ちる |
| 18 | 判断の記録が無い状態で収束・責了した結果が、今と同じ要約・欠け・判断を返す | 判断の記録が空のときにも `DECIDED` を当てると落ちる |
| 19 | 承認ゲートの質問への `--by organizer` の回答は、今までどおり `returned` 以外を断る | I6 と同じ |
| 決定 8 | `consult` がレーンの作業の無いスプリントで断る | 断らずに計画へ書くと落ちる |
| 決定 10 | テストの失敗に `skip` を記録して打ち直すと `ok` になり、`warnings` にテストのコマンドと理由が載る | `warnings` を落とすと落ちる |

## 設計の結果

| 課題 | 扱い | 統合先 | 触るファイル |
| --- | --- | --- | --- |
| #5204 | 実装する | — | `plugins/ndf/src/ndf/domains/crossreview/finish_decide.py`、`plugins/ndf/src/ndf/domains/crossreview/journal.py`、`plugins/ndf/src/ndf/domains/crossreview/fixer.py`、`plugins/ndf/src/ndf/domains/crossreview/rounds_decide.py`、`plugins/ndf/src/ndf/domains/crossreview/drive.py`、`plugins/ndf/src/ndf/domains/crossreview/report_decide.py`、`plugins/ndf/src/ndf/domains/crossreview/outputs.py`、`plugins/ndf/src/ndf/domains/crossreview/cli.py`、`plugins/ndf/src/ndf/domains/crossreview/cli_args.py`、`plugins/ndf/src/ndf/domains/crossreview/decisions.py`（新設）、`plugins/ndf/src/ndf/domains/crossreview/decisions_decide.py`（新設）、`plugins/ndf/src/ndf/domains/records/mvv_decide.py`、`plugins/ndf/src/ndf/core/route/launch_scripts.py`、`plugins/ndf/src/ndf/progress/plan_runs.py`、`plugins/ndf/src/ndf/progress/units_invoke.py`、`plugins/ndf/src/ndf/progress/plan/__init__.py`、`plugins/ndf/src/ndf/progress/plan/cli.py`、`plugins/ndf/src/ndf/progress/gate/asking.py`、`plugins/ndf/contracts/limits/cross-review.decided-rounds.json`（新設）、`plugins/ndf/contracts/data/review-criteria.json`、`plugins/ndf/contracts/schemas/io/cross-review.args.schema.json`、`plugins/ndf/contracts/schemas/io/cross-review.result.schema.json`、`plugins/ndf/contracts/schemas/io/lanes.args.schema.json`、`plugins/ndf/contracts/schemas/io/lanes.result.schema.json`、`plugins/ndf/contracts/schemas/internal/mvv-validation.schema.json`、`plugins/ndf/docs/contracts/commands.md`、`plugins/ndf/skills/cross-review/SKILL.md`、`plugins/ndf/skills/cross-review/docs/01-state-and-review.md`、`plugins/ndf/skills/cross-review/docs/02-fix-and-rotation.md`、`plugins/ndf/skills/cross-review/docs/03-rounds-and-tests.md`、`plugins/ndf/skills/development-workflow/references/asking.md`、`plugins/ndf/skills/development-workflow/references/parallel.md`、`plugins/ndf/skills/development-workflow/references/project-mvv.md`、`plugins/ndf/skills/development-workflow/references/approval-request.md`、`docs/specifications/cross-review-bounded-rounds.md`、`docs/specifications/cross-review-round-pools.md`、`docs/specifications/cross-review-project-mvv.md`、`docs/specifications/cross-review-impact-severity.md`、`docs/specifications/cross-review-heavy-finding-verification.md`、`docs/specifications/cross-review-later-rounds-and-leftovers.md`、`docs/specifications/ndf-implement-stage-review-units.md`、`docs/specifications/ndf-review-units-file-and-design-gate.md`、`docs/specifications/ndf-mvv-gate-every-pace.md`、`docs/specifications/ndf-writing-criteria-and-reading-check.md`、`docs/specifications/ndf-rebuild-libraries.md`、`docs/glossary/glossary.json`、`docs/glossary.md`、`docs/glossary/ndf-cross-review.md`、`docs/glossary/ndf-loop.md`、`plugins/ndf/tests/domains/crossreview/test_crossreview_finish.py`、`plugins/ndf/tests/domains/crossreview/test_crossreview_journal.py`、`plugins/ndf/tests/domains/crossreview/test_crossreview_rounds.py`、`plugins/ndf/tests/domains/crossreview/test_crossreview_report.py`、`plugins/ndf/tests/domains/crossreview/test_crossreview_decide.py`（新設）、`plugins/ndf/tests/domains/records/test_mvv_review_holds.py`、`plugins/ndf/tests/progress/test_plan_answer.py`、`plugins/ndf/tests/progress/test_plan_consult.py`（新設）、`plugins/ndf/tests/progress/test_sprint_templates.py`、`plugins/ndf/tests/progress/gate/test_gate_findings_section.py`（新設） |

## 未確認のまま残ること

| 項目 | 内容 |
| --- | --- |
| 工程のやり直しで区分が進まないこと | 要求仕様の根本原因 3 は、コードを読んで推した内容である。`progress/folding.py` の `_retried` は世代も戻し回数も進めないことをコードで読んだが、PR #5158 の工程の記録では実行して確かめていない。この設計は区分を進めずに判断で足すラウンドを回すので結論は変わらない。実装の単体テスト（受け入れ条件 15）で、同じ区分のまま打ち直して回ることを確かめる |
| 判断で足すラウンドの上限 2 が足りるか | 値は利用者の方針（「もう 1 ラウンド」）に、オーガナイザーの判断の後の 1 回を足した数である。リリース後の確かめ（要求仕様の条件 15）で、上限に達して「承認ゲートで見る」で閉じた件数を見る |

## 外部の調査

省く: 判断の順序（レーンの conductor → オーガナイザー → ラウンドの追加）は利用者の方針が決め、記録の形は NDF の既存の記録（cross-review の状態の保存先・計画のリクエストと回答・上限の設定）の延長で決まる、プロジェクトの中の取り決めだけで形が決まる変更のため
