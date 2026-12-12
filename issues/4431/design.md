# 設計承認ゲートの変更要求: 指摘が直す担当へ届き、直さないまま同じ設計で承認ゲートへ戻らないようにする（#4431）

これまで、設計承認ゲートで変更を求めても指摘が直す担当の AI に届かず、設計書が直らないまま同じ head で承認ゲートへ戻っていた（[要求仕様](requirements.md)）。この設計では、指摘ファイルのパスを文書を直す worker（設計の worker と設計の検査の直し）の起動指示の入力として渡して編集の前に読むよう指示し、cross-review の直す担当へは今と同じ `findings.json` で渡す。この設計では、担当が指摘ごとに直したか見送ったかを「変更要求の処理の記録」として結果に残し、承認ゲートは、直した記録と head の変化がそろうか、すべての指摘を理由付きで見送ったときだけ質問し、ほかは質問を出さずに工程を止める。採らなかった形は決定の記録に、外部の調査は末尾にある。

## 今の姿

要求仕様書（[issue-4431-requirements.md](requirements.md)。要求の正本）が、4 つのスプリントで指摘が届かなかった事象と、2 つの根本原因を示している。この文書は、指摘を直す担当へ届ける形と、届かなかったときに承認ゲートの前で止める形だけを書く。

```mermaid
graph TD
    A[変更要求を記録する] --> B[世代を上げて工程を初めから流す]
    B --> C{工程}
    C -->|工程「設計」| D[設計の worker<br/>指摘が届かない]
    C -->|工程「ドキュメントレビュー」| E[cross-review<br/>findings.json で届く]
    E --> F[設計の検査の直し<br/>指摘が届かない]
    D --> G[承認ゲートで質問する]
    F --> G
```

- 指摘の本文は工程の実行（`StageRun.notes`）に保たれ、次の 3 つの経路で渡る

| 経路 | 場所 |
| --- | --- |
| 環境変数 `NDF_STAGE_NOTES` | 無し（読む処理が無い） |
| Skill を直接呼ぶ工程の質問の末尾 | [skill_invoke.py](../../plugins/ndf/src/ndf/progress/skill_invoke.py) |
| 設計 PR のレビューの `findings.json` | [plan_runs.py](../../plugins/ndf/src/ndf/progress/plan_runs.py) の `write_findings` |

- プランの worker の起動指示は、作業の定義の入力と `values.json` の値だけから組まれる。指摘はどちらにも入らない。組む処理は次の 2 つである
  - [gate/entry.py](../../plugins/ndf/src/ndf/progress/gate/entry.py) の `work_prompt`
  - [worker_kinds.py](../../plugins/ndf/src/ndf/contracts/worker_kinds.py) の `kind_values`
- 承認ゲートの待ちは、先の承認が無ければそのまま質問を返す。変更要求の後に head が動いたかは見ない。処理は [run_approval.py](../../plugins/ndf/src/ndf/progress/run_approval.py) の `prior_approval` にある
- 2026-12-07 の main（NDF 11.3.5）では、工程「設計」の承認ゲート（ステップ `design-gate`）を通るのは `documentation` のモードだけである。定義は [design.json](../../plugins/ndf/contracts/workflow/stages/design.json) の `modes` にある。`light`・`operation` の工程「設計」には承認ゲートが無く、変更要求が起きない。工程「ドキュメントレビュー」の承認ゲートは `standard`・`legacy-refactor` が通る

## 文脈と制約

- `ndf answer` と `ndf progress next` の引数と返りは変えない（要求仕様の「影響」）
- 指摘の無い起動（初回と、変更要求の無い世代での `ndf progress retry`）の起動指示は変えない（受け入れ条件 4）。変更要求のある世代で止めた工程の `retry` は、決定 3 のとおり指摘ファイルを入力に受ける
- リリース承認ゲートの変更要求は扱わない（要求仕様の「対象範囲」）
- 承認ゲートの数と置く場所は変えない（承認の工程を足さない）
- worker が読む値は作業の定義の `inputs`・`optional_inputs` を通して渡し、起動指示のテンプレートは変えない。値の名前を作業の定義の 1 か所に置くためである

## 解き方の全体像

この設計では、変更要求のある世代でプランを組むたびに、指摘を `change-request.md` として書く。書く場所は、各ステップがプランを実行するときの保存先である。`values.json`・`findings.json`・プランの JSON と同じディレクトリになる。その場所は、今ある [run.py](../../plugins/ndf/src/ndf/progress/run.py) の `step_dir` が `<作業の保存先>/<工程の id>/<ステップの id>-g<世代>` として決める。この設計では、そのパスを工程の入力 `change_request` として `values.json` に載せる。あわせて、文書を直す worker の作業の定義の `optional_inputs` に `change_request` を持たせ、起動指示の「入力」の欄に指摘ファイルのパスが載るようにする。入力 `change_request` に値があるときだけ、「入力」の欄のその行の直後に、編集の前に開いて読むよう指示する文が加わる（作業の定義の新しい項目 `when_input`。決定 1）。作業の説明（`summary`）は変えない。cross-review の直す担当には、今と同じ `findings.json` で渡す。

この設計では、指摘を受けた担当は、指摘を 1 件ずつに分け、それぞれ直したか見送ったかを結果の `outputs.change_request` に残すようにする。承認ゲートの待ちは、質問を返す前に、この世代のステップの結果からその記録を読むようにする。直した指摘があれば、PR の head が変更要求のときから動いているときだけ質問する。直した指摘があって head が動いていなければ、見送った指摘があっても止める。すべての指摘を理由付きで見送ったときは、head によらず質問する。質問するときは、見送った指摘ごとの理由を添える。記録が無いか形が違えば、質問を出さずに工程を止める。

```mermaid
graph TD
    A[変更要求を記録する] --> B[プランを組む]
    B --> C[change-request.md を書き<br/>入力 change_request に載せる]
    C --> D[設計の worker と検査の直しが<br/>編集の前に指摘を読む]
    C --> E[cross-review へ<br/>findings.json で渡す]
    D --> R[結果の outputs.change_request に<br/>直した・見送ったを書く]
    E --> R
    R --> F{直した記録と head の変化<br/>またはすべて理由のある見送り}
    F -->|ある| G[承認ゲートで質問する]
    F -->|無い| H[質問を出さずに工程を止める]
```

## 決定の記録

### 決定 1: worker が指摘を確実に読むよう、指摘ファイルのパスを起動指示の入力として渡す

- 質問: プランで流す worker へ、指摘をどの経路で渡すか
- 選んだ案: 次の 3 つを行う。
  - 各ステップがプランを実行するときの保存先へ、指摘を `change-request.md` として書く。保存先は `values.json` と同じディレクトリである（上の「解き方の全体像」）。そのパスを工程の入力 `change_request` として `values.json` の `inputs` に載せる。指摘の無い起動では値を載せない。`optional_inputs` は空の値を起動指示に出さないので、起動指示は変わらない
  - 作業 `design` と `design-check-fix` の `optional_inputs` に `change_request` を足す。作業の定義は [kinds.json](../../plugins/ndf/contracts/worker/kinds.json) にある
  - 同じ 2 つの作業の定義に、入力に値があるときだけ効く項目 `when_input` を足す。形は `{"change_request": {"note": "<指示の文>", "outputs": {"change_request": <決定 3 の記録の形の見本>}}}` である。`outputs` は出力の名前から値の見本への表で、見本は起動指示の結果の見本にそのまま載る（worker が記録の形を起動指示だけで分かるようにするため）。入力 `change_request` に値があるときだけ、起動指示を組む処理（[gate/entry.py](../../plugins/ndf/src/ndf/progress/gate/entry.py)）が次の 2 つを足す
    - 「入力」の欄の `change_request` の行の直後に、`note` の文を足す
    - `outputs` の名前を結果の契約に足す。起動指示の「結果ファイルに必ず入れる outputs」の行（`_outputs_of`）と、`ndf worker run` へ渡す `--require-output`（`work_argv`）の両方である
  - `note` の文は次のとおりである。「この入力は、承認する人が設計承認ゲートで書いた変更要求の指摘ファイルである。文書を編集する前に開いて読む。指摘を 1 件ずつに分け、それぞれ直すか見送るかを決め、結果の `outputs.change_request` に、下の見本の形で 1 件ずつ記録する。見送りには理由を必ず書く。ファイルを読めなければ、文書を編集せずに `cause` を `precondition` にして止まる」
  - 作業の説明（`summary`。起動指示の「作業」の行になる）は変えない
- 理由: 起動指示の「入力」の欄は、作業の定義の入力から自動で組まれる。作業の定義に名前を 1 つ足すだけで、テンプレートを変えずに指摘が起動指示に載る。パスが載るだけでは、worker がファイルを開かずに編集を始めるおそれが残る。そのため、読むことと結果へ記録することを指示する。読んだかどうかは、決定 3 の記録の有無で承認ゲートの前に確かめる。指示と出力の契約を入力の有無で足すのは、`summary` と出力の契約が毎回の起動指示に載るためである。指摘の無い初回と、変更要求の無い世代での `ndf progress retry` の起動指示は、`when_input` が何も足さないので変わらない（受け入れ条件 4）。出力の契約に足すのは、作業の定義の `outputs` に無い値を `worker_outcome.require_outputs` が工程へ渡さないためである。契約に足さないと、worker が書いた記録が承認ゲートの待ちに届かない。本文でなくパスにするのは、指摘が長いときも起動指示の大きさが変わらないためである
- 採らなかった案: 起動指示のテンプレート（`contracts/worker/prompt.md`）に指摘の欄を足す（指摘を受けない作業の起動指示にも欄が増える。受け入れ条件 4 の「変わらない」を満たすには、欄を消す分岐が必要になる）
- 採らなかった案: 作業の説明（`summary`）に読む指示を足す（`summary` は指摘の無い起動にも毎回載るので、受け入れ条件 4 を満たさない）
- 採らなかった案: 作業の定義の `outputs` に `change_request` を常に足す（指摘の無い初回の起動でも記録が必須になり、必須の出力が欠けているとして止まる）
- 採らなかった案: 指摘の本文を値として起動指示に直に載せる（指摘は利用者が書く長い文で、起動指示の 1 行の入力の欄に収まらない。改行を含む値は `_shown` の表示で崩れる）
- 代償: worker は起動指示からファイルを 1 回読む手間が増える。作業の定義の項目が 1 つ増える
- 根拠: Value 3「判断の要らない手順（待ち・集計・検査・記録・整形・起動の組み立て）は仕組みが進めるので、結果が実行ごとにばらつかない」（MVV バージョン 11）

### 決定 2: 読む処理の無い経路を残さないよう、環境変数 `NDF_STAGE_NOTES` をやめる

- 質問: 決定 1 の経路を足した後、環境変数 `NDF_STAGE_NOTES` を残すか
- 選んだ案: `StageRun.env` が環境変数を足す処理と、定数 `NOTES_ENV` を消す
- 理由: NDF のコード・Skill・テンプレートで、この環境変数が現れるのは定義と代入の 2 か所だけである。読む処理は無い（`grep -rn NDF_STAGE_NOTES plugins/ndf` の結果。要求仕様の「今の姿」）。残すと、指摘が渡っているように読めて、同じ取り違えが再び起きる
- 採らなかった案: 互換のために残す（読む側が無く、普及のフェーズに入るまで後方互換は求めない）
- 代償: 無し。読む側が無いことを検索で確かめた
- 根拠: Value 11「同じ規則・定数・処理は 1 か所にまとまり、ほかはそこを参照する」・Value 4「普及のフェーズに入るまで、後方互換は求めない」（MVV バージョン 11）

### 決定 3: 反映しないまま承認する人へ同じ設計を見せないよう、指摘を受けた担当の処理の記録を承認ゲートの待ちで確かめて止める

- 質問: 指摘が届いても直されなかったとき（2026-12-02 の #5120 のように、レビューが終わり切らずに先へ進んだときを含む）、何を根拠に、どこで止めるか
- 選んだ案: 指摘を受けた担当が、指摘をどう扱ったかを「変更要求の処理の記録」として結果に残す。設計承認ゲートの待ち（`prior_approval`）は、質問を返す前にこの記録を読んで判定する。

  記録の形は、結果の `outputs.change_request` に置く、指摘ごとの項目の配列である。

  ```json
  {"items": [
    {"finding": "<指摘の短い引用か要約>", "outcome": "fixed"},
    {"finding": "<指摘の短い引用か要約>", "outcome": "deferred", "reason": "<見送りの理由>"}
  ]}
  ```

  `reason` は `deferred` の項目に必ず書く。記録は、指摘ファイルの全体について今の状態を書く。前の担当が直した指摘も `fixed` として載せる（プランの結果では後の担当の記録が勝つため）。書き手と経路は次のとおりである。

  | 書き手 | 書く場所 | 工程の記録に残る経路 |
  | --- | --- | --- |
  | 文書を直す worker（`design`・`design-check-fix`） | 作業の結果ファイルの `outputs.change_request`。決定 1 の `when_input` で、指摘があるときだけ結果の契約に入る | `ndf worker run` が契約の値として確かめて工程へ渡す。プランの結果は、ステップの `outputs` を後のステップの値が勝つ形で重ねる。そのため、工程のステップの結果の `outputs.change_request` に、最後に書いた担当の記録が残る |
  | cross-review の直す担当（変更要求の指摘（id は工程と世代ごとに作る。規則は[詳細設計](design-detail.md)の「cross-review の処理の記録」の `request_id`）） | 直す担当の処理結果（直したか、区分 `needs_user` の見送りと理由）。一部だけ直して残りを見送ったときは、見送りの結果に 2 つの欄を足す。直した指摘を書く `fixed_part` と、見送った指摘を書く `deferred_part` である（この設計で足す。変更要求の指摘のときだけ読み、`fixed_part` があれば `deferred_part` も必須にする） | cross-review は指摘ファイルの全体を 1 つの指摘 id として扱い、担当の結果の欄から項目を次のように作る。直したときは `finding` を「変更要求の指摘の全体」とする `fixed` の 1 項目。見送っただけのときは `finding` を「変更要求の指摘の全体」、`reason` を担当の理由とする `deferred` の 1 項目。一部だけ直したときは、`finding` を `fixed_part` とする `fixed` の項目と、`finding` を `deferred_part`、`reason` を担当の理由とする `deferred` の項目の 2 項目。レビューの起動が、その処理結果を自分の結果の `outputs.change_request` に同じ形で出す。出す箇所が今のコードに無ければ足す（下の「未確認のまま残ること」） |

  承認ゲートの待ちは、同じ工程の今の世代（この変更要求で上がった世代）のステップの結果だけを読む。前の世代の記録は使わない。判定は次のとおりである。

  | 記録 | PR の head | 扱い |
  | --- | --- | --- |
  | すべて `fixed` | 変更要求のイベントの `seen.head` と違う | 質問する。承認資料に、直した指摘の一覧を載せる |
  | `fixed` と `deferred` が混ざる | `seen.head` と違う | 質問する。承認資料に直した指摘の一覧を載せ、質問の文と承認資料に、見送った指摘ごとの理由を載せる |
  | すべて `deferred` | 見ない | 質問する。質問の文と承認資料に、見送った指摘ごとの理由を載せる |
  | `fixed` を 1 つ以上含む | `seen.head` と同じ | 質問を出さずに止める |
  | 次のどれか: 記録が無い／項目が空／`outcome` の無い項目がある／`reason` も伏せたフラグ（`withheld`）も無い `deferred` の項目がある | 見ない | 質問を出さずに止める |

  承認する人の指摘はファイルの自由な文で、NDF は指摘の数を機械で数えられない。そのため、承認ゲートの待ちが機械で確かめるのは、記録の各項目の形だけである。指摘に漏れが無いかは、承認資料の一覧（直した指摘と見送った指摘の全部）を承認する人が自分の指摘と見比べて確かめる。

  次の欄は、どれも担当が書く自由な文である。変更要求に含まれる秘密の値や、非公開のリポジトリへの参照を引用しうる。

  - 指摘の引用か要約（`finding`）
  - 見送りの理由（`reason`）
  - cross-review の担当が書く `fixed_part`・`deferred_part`

  そのため、この設計では、これらの欄が NDF の記録に初めて保存される箇所で、次の 2 種類を伏せる。

  | 伏せるもの | 範囲 |
  | --- | --- |
  | 秘密 | 秘密の環境変数の値と、トークンの形の文字列 |
  | 非公開のリポジトリへの参照 | 公開の Issue や PR へ書くときに伏せるものと、公開と確かめられないパス・URL・リポジトリの完全名（`<所有者>/<リポジトリ>`） |

  2 種類は別々の処理に順に通さず、伏せる前の文の上で両方の範囲を求めて 1 回で置き換える。使う関数・置き換えの契約・その理由は、[詳細設計](design-detail.md)の「処理の記録の形の確かめと秘匿」にだけ書く。

  初めて保存される箇所は次の 2 つである。

  - 文書を直す worker の記録: `ndf worker run` が結果ファイルの `outputs.change_request` を工程の結果へ渡す前
  - cross-review の担当の記録: cross-review が直す担当の結果を読み、自分の状態・PR のコメント・結果の `outputs.change_request` へ書く前。`fixed_part` と `deferred_part` は、項目へ変換する前の値に通す

  記録の形の確かめは、秘匿処理より前に、担当が書いたままの値で行う。`outcome` があるか、`deferred` の項目に空でない `reason` があるかを確かめ、外れた項目は秘匿処理に通さず、本文も保存しない。記録の値を結果から外し、記録の欠けとして結果に残す（詳細設計の「処理の記録の形の確かめと秘匿」）。承認ゲートの待ちは、これを「記録が無い」として止める。形の確かめを通った項目だけを秘匿処理に通す。

  リポジトリの公開範囲の照会に失敗したときは、その照会が必要だった項目の本文を保存しない。保存する項目の形は次のとおりである。

  ```json
  {"finding": null, "outcome": "deferred", "reason": null, "withheld": true}
  ```

  `withheld` は、形の確かめを通った後に照会に失敗して本文を伏せた項目だけに付ける。承認ゲートの待ちは、`withheld` の付いた `deferred` の項目を「理由がある」と扱い、判定表の「すべて `deferred`」か「混ざる」の行で質問する。承認資料と質問の文には、その項目について「指摘と見送りの理由を伏せた（公開範囲を確かめられなかった）」と載せる。`fixed` の項目に `withheld` が付いたときも、ほかの `fixed` の項目と同じく、判定表のとおり head を `seen.head` と比べる。承認ゲートの待ちは保存済みの伏せた値を読むので、質問の文と承認資料には生の値が届かない。

  止めるときは工程を失敗にし、停止の理由の値を `incomplete` にする。停止の理由の文には「変更要求の指摘が反映されていない（処理の記録が無いか形が違う、または直したとされたが head が変更要求を受けたときと同じ <SHA>）」と載せる。止まった後は、conductor が停止の理由を読み、`ndf progress retry` で工程を打ち直す。これまでの打ち直しは、失敗したステップ（承認ゲートの待ち）だけを流し直していた（詳細設計の「承認ゲートの待ちの判定と停止」で確かめた）。そのため、この設計では、止めるときに流し直しの起点を失敗のイベントに載せ、打ち直しが同じ世代のまま、指摘を受ける担当のステップから流れるようにする（`run.py`・`folding.py` を変える）。そうすれば、担当が同じ指摘ファイルを入力に受けて記録を書き直す。`documentation` の工程「設計」では、設計の worker が見送りを記録すれば質問へ進む
- 理由: head の変化だけで通すと、変更要求と関係の無いコミットでも通る。別のレビュー指摘の直しや組み直しでも head は動く。#3959 では、作業が cross-review の指摘だけを直し、利用者が指定した B を残したまま承認ゲートへ戻った（要求仕様の「リクエスト（原文）」）。指摘を受けた担当自身の記録を読めば、変更要求を処理したかを直接確かめられる。承認ゲートの直前で見るので、指摘が届かない、直す担当が起動しない、直しても push されない、のどの原因でも止まる（要求仕様の起票者の推定 S3）。記録を cross-review の結果だけに置かないのは、`documentation` の工程「設計」では、プラン `design` の cross-review が変更要求を受け取らないためである。そのレビューが `--findings` で受け取る足すべき内容（レビューの中で扱わせる追加の項目）は、組み直しの結果（`rebuild.json`）である。作業の結果に記録を置けば、cross-review の経路と同じ形で見送りを残せる。`incomplete` は作業が終わり切らなかったことを表す既存の語で、新しい語を足さずに済む
- 採らなかった案: head が変更要求のときから動いたかだけで通す（変更要求と関係の無いコミットで head が動くと、指摘が残ったまま再び承認を求める）
- 採らなかった案: 受け入れ条件 3 を、同じ head での再提示を防ぐことだけに限る（#3959 の形、つまり別の直しで head が動いて指摘が残る形を止められない）
- 採らなかった案: cross-review が、変更要求の指摘を直すか見送るまで収束しないようにする（次の 2 つの経路を止められない。レビューが `incomplete` で終わって先へ進む経路と、工程「設計」の worker が直さない経路である）
- 採らなかった案: 止めずに、承認資料へ「指摘が反映されていない」と載せて質問する（承認する人が反映されたかを自分で探すことになり、目的の 2 つ目に反する）
- 代償: 指摘が PR の題や本文だけを直すものだと、文書のコミットが無く head が動かない。今の担当のうち、PR の題と本文を書き換えるものは無い。そのため担当はその指摘を `deferred` にし、理由に「PR の題・本文の変更で、文書を直す担当の範囲の外」と書く。承認ゲートはその理由を添えて質問するので、承認する人が題や本文の扱いを決める。題や本文の指摘とほかの指摘が混ざるときは、ほかの指摘の直しで head が動き、表の「混ざる」の行で質問する。cross-review の直す担当が一部だけを直したときは、`fixed_part` から `fixed` の項目が、`deferred_part` から `deferred` の項目ができる。そのため「混ざる」の行で head の変化も確かめる。直したと書いたのに push が届かなければ、head が `seen.head` と同じなので止まる。担当が記録を書き忘れたときは、直していても止まる。停止の理由の文から記録が無いことが分かり、止まった工程の扱いは今の `incomplete` の停止と同じである
- 根拠: Value 1「利用者が手を止めるのは、作るかを決めるときと、出してよいかを決めるときだけである」・Value 7「不具合は、現象が出た場所ではなく根本原因の場所で直され、形を変えて戻ってこない」（MVV バージョン 11）

### 決定 4: 指摘を受ける担当を文書を直す作業に限り、組み直しと読み手役へは渡さない

- 質問: 変更要求の後に動くどの作業へ指摘を渡すか
- 選んだ案: 次の 3 つに渡す。設計の worker（`design`）、設計の検査の直し（`design-check-fix`）、cross-review の直す担当（`findings.json`。今のまま）である。組み直し（`rebuild`。文書の章立てと文を整える作業で、内容は変えない）、CI の直し（`ci-fix`）、push の直し（`fix-push`）、承認の前の確認の読み手役には渡さない
- 理由: 指摘は設計の中身を直す依頼で、受け取って意味があるのは設計の文書を書き換える担当である。CI と push の直しは落ちた原因だけを直す作業で、指摘を渡すと範囲の外の書き換えが起きる。組み直しは直す作業でないため、要求仕様も渡すことを条件にしていない（起票者の推定 S1）
- 採らなかった案: 変更要求の世代のすべての作業へ渡す（CI の直しが設計の中身まで書き換え、範囲の外の差分が増える）
- 代償: 組み直しが、指摘で決めた内容を書き換えることは防げない。書き換えが起きうるのは、変更要求の世代で組み直しが動く工程「設計」（`documentation` のモード）だけで、cross-review はその書き換えを戻さない。モードごとの扱いは次のとおりである（2026-12-07 の main のコードで確かめた）
  - `documentation` の工程「設計」: テンプレート `design` は、設計の worker（`design`）の後に組み直し（`rebuild`）を流し、その後の cross-review（`review`・`review-fixed`）へは `--findings {state_dir}/rebuild.json` で組み直しの結果だけを渡す（[design.json](../../plugins/ndf/contracts/templates/design.json)）。変更要求の指摘は渡らないので、cross-review は組み直しが指摘で決めた内容を書き換えたかを見分けない。cross-review は渡された足すべき内容を、直したか見送ったかを決めた後は未決に戻さない（[crossreview/journal.py](../../plugins/ndf/src/ndf/domains/crossreview/journal.py) の `pending`）。書き換えは、承認ゲートで承認する人が設計 PR の差分を読んで見つける
  - `standard`・`legacy-refactor` の工程「ドキュメントレビュー」: 変更要求の世代で流れるステップ（`design-pr-review`・`units-check`・`docs-ci`・`design-mvv`・`design-reading`・`design-gate`・`design-merge-approved`・`design-sync`）に組み直しは無い（[document-review.json](../../plugins/ndf/contracts/workflow/stages/document-review.json)）。組み直しは前の工程「ドキュメント再構成」にだけあるので、指摘を直した後に組み直しが書き換えることは起きない
- 根拠: Value 9「1 つのモジュール・クラス・関数が 1 つの責務を持ち、名前から役割が読める」（MVV バージョン 11）

### 決定 5: 工程「設計」でも同じ仕組みが働くよう、モードでなく工程の実行の指摘の有無で渡す

- 質問: 受け入れ条件 1 は `light` の工程「設計」を挙げるが、今の定義では `light` の工程「設計」に承認ゲートが無い。どのモードを対象に作るか
- 選んだ案: 指摘を渡す処理を、モードで分けず、工程の実行が指摘（`StageRun.notes`）を持つかだけで決める。工程「設計」で承認ゲートを持つモード（今は `documentation`）でも、工程「ドキュメントレビュー」でも、同じ処理が働く。受け入れ条件 1 のテストは、工程「設計」の承認ゲートを持つモードで変更要求を記録して確かめる
- 理由: 指摘の有無は工程の実行が既に持つ値で、モードの表を持たずに済む。後から `light` の工程「設計」に承認ゲートが戻っても、変更なしで働く
- 採らなかった案: `light` の工程「設計」に承認ゲートを足す（承認ゲートの数と置く場所は `development-workflow` が持ち、この設計では変えない）
- 代償: 受け入れ条件 1 の「`light` のモードで」は、工程「設計」の承認ゲートを持つモード（`documentation`）で確かめる形に読み替える。この設計では、指摘を渡す処理がモードを見ないため、確かめるモードを変えても受け入れ条件 1 が縛る振る舞いは同じだと判断した。`light` の工程「設計」で変更要求を記録する経路は今は無いので、そのモードのテストは書けない
- 根拠: Value 4「テストのコマンド・起点のブランチ・配布の手段・言語・ランタイム・課題の置き場が違っても、設定か引数を渡せば同じ工程が使える」（MVV バージョン 11）

## 影響と危険

- **働く範囲**: 利用先のリポジトリでも働く（NDF の工程の動き）
- **プロジェクトごとに違うもの**: 無し。設定も引数も足さない
- **当たるモード**: 設計承認ゲートを持つモード（`standard`・`legacy-refactor`・`documentation`）

壊れうる箇所と扱い:

- 承認ゲートの待ちで止める判定が誤ると、正しく直した設計でも質問が出なくなる。判定は、今の世代の処理の記録と head の比較だけで決める（決定 3 の表）。テスト設計の受け入れ条件 3 の行で、質問する向きと止める向きの両方を縛る
- 同じスプリントの #4912（[issue-4912-design.md](../4912/design.md)）は設計 PR の head のブランチを変える。この設計の head の比較は PR の head の SHA を見るので、ブランチ名が変わっても影響しない
- 同じスプリントの #4987（[issue-4987-design.md](../4987/design.md)）は、テンプレート `design-pr-review` のステップの順を変える。この設計はそのテンプレートを変えない。足すのは作業の定義と保存先のファイルだけなので、衝突しない
- `values.json` の `inputs` に値が 1 つ増える。`values.json` を読む側は名前で値を引くので、知らない名前は読み飛ばす

## テスト設計

| 受け入れ条件 | どの振る舞いで縛るか | どう壊したら落ちるべきか |
| --- | --- | --- |
| 1 | 工程「設計」の承認ゲートで変更要求を記録したステートマシンで、設計の worker の起動指示を組むと、入力の欄に `change_request` と指摘ファイルのパスがあり、そのファイルが `values.json` と同じ保存先にあって中身が指摘の本文と同じ。入力の欄の `change_request` の行の直後に、編集の前に読み、指摘ごとに `outputs.change_request` へ記録し、読めなければ編集せずに止まる指示がある。結果の契約（起動指示の outputs の行と `--require-output`）に `change_request` がある。実際の worker の結果ファイルに書いた記録が、`ndf worker run` と工程を通って承認ゲートの待ちまで届く | 指摘ファイルを書かない・入力に載せない・作業の定義の `optional_inputs` か `when_input` から外す・結果の契約に足さないと落ちる |
| 2 | 工程「ドキュメントレビュー」で変更要求を記録した後、設計の検査の直しの起動指示に指摘ファイルのパスと読む指示があり、cross-review へ渡す `findings.json` に指摘の項目がある | どちらかの経路で指摘を渡さないように壊すと落ちる |
| 3 | 変更要求の後に承認ゲートへ着いたときの、決定 3 の表の 5 つの行。すべて `fixed` で head が動いていれば質問する。`fixed` と `deferred` が混ざり head が動いていれば、見送った指摘ごとの理由を載せて質問する。すべて `deferred` なら head によらず理由を載せて質問する。`fixed` を含み head が `seen.head` と同じとき、記録が無いか形が違うときは、質問を返さずに工程が `incomplete` で失敗し、理由に head の SHA が載る。前の世代の結果にだけ記録があるときも止まる。`documentation` の工程「設計」で、設計の worker の結果の `deferred` で質問へ進むことも確かめる | 記録を読まない・head の比較を外す・混ざる記録で見送りの理由を落とす・前の世代の記録を読む・比べる head を前の世代の承認のものにすると落ちる |
| 決定 3 の秘匿処理 | `finding`・`reason`・`fixed_part`・`deferred_part` のそれぞれに、秘密の形の値（トークンの形の文字列）と非公開のリポジトリへの参照を含めたとき、工程の結果・cross-review の状態と PR のコメント・質問の文・承認資料のどれにも生の値が載らない。公開範囲の照会に失敗したときは、本文を保存せず、`withheld` の付いた項目が残り、承認ゲートはその `deferred` の項目を理由ありとして質問へ進み、承認資料に伏せたことが載る。`reason` が空の `deferred` は、照会の前の形の確かめで止まる | どの欄でも、初めて保存される箇所で、秘密と非公開のリポジトリへの参照のどちらかを伏せないと落ちる |
| 決定 3 の cross-review の一部の直し | cross-review の直す担当が変更要求の指摘（id は `request_id` の形）を `fixed_part` と `deferred_part` 付きで見送ったとき、レビューの結果の `outputs.change_request` が、`finding` に直した指摘を持つ `fixed` の項目と、`finding` に見送った指摘・`reason` に理由を持つ `deferred` の項目の 2 項目になる。`fixed_part` があり `deferred_part` が無い結果は形の誤りとして止まる。head が `seen.head` と同じなら止まり、違えば見送りの理由を載せて質問する | `fixed_part` を読まずに 1 項目の `deferred` にすると、head が同じでも質問して落ちる |
| 4 | 指摘の無い初回の起動と、変更要求の無い世代での `ndf progress retry` の起動で、設計の worker と設計の検査の直しの起動指示と `ndf worker run` の引数が、変更の前と同じ文字列になる | 指摘が無いときも `change_request` を空で載せる・`note` の文か `--require-output change_request` を足す・`summary` に指示を足すと落ちる |
| 5 | 受け入れ条件 1 と 2 の行が、変更要求を記録したステートマシンから工程の作業を組む形で確かめている | — |

詳細設計: [issue-4431-design-detail.md](design-detail.md) 。新設する関数が 2 つ以上あり、`work_argv`・`_outputs_of` のシグネチャを変えるので別ファイルにした。

## 設計の結果

| 課題 | 扱い | 統合先 | 触るファイル |
| --- | --- | --- | --- |
| #4431 | 実装する | — | `plugins/ndf/src/ndf/progress/plan_runs.py`、`plugins/ndf/src/ndf/progress/invoke.py`、`plugins/ndf/src/ndf/progress/run_approval.py`、`plugins/ndf/src/ndf/progress/run.py`、`plugins/ndf/src/ndf/progress/folding.py`、`plugins/ndf/src/ndf/progress/gate/asking.py`、`plugins/ndf/src/ndf/domains/crossreview/cli.py`、`plugins/ndf/src/ndf/domains/crossreview/fixer.py`、`plugins/ndf/src/ndf/domains/crossreview/journal.py`、`plugins/ndf/src/ndf/progress/gate/entry.py`、`plugins/ndf/src/ndf/core/change_request.py`、`plugins/ndf/src/ndf/core/worker_outcome.py`、`plugins/ndf/src/ndf/core/worker.py`、`plugins/ndf/src/ndf/contracts/worker_kinds.py`、`plugins/ndf/contracts/worker/kinds.json`、`plugins/ndf/tests/progress/test_change_request_notes.py` |

触るファイルごとの目的は次のとおりである。

| ファイル | 何のために触るか |
| --- | --- |
| `plan_runs.py` | `change-request.md` を書く処理と、入力 `change_request` を組む処理を、`findings.json` を書く `write_findings` の隣に置く。環境変数を足す処理と定数 `NOTES_ENV` を消す（決定 2） |
| `invoke.py` | プランを書く `plan_path` から、`findings.json` と同じ保存先へ `change-request.md` を書く処理を呼ぶ（決定 1） |
| `run_approval.py` | 承認ゲートの待ち `prior_approval` で、今の世代の処理の記録と head を確かめて止める。保存済みの伏せた記録から、質問の文と承認資料へ見送りの理由を載せる（決定 3） |
| `crossreview/cli.py` | cross-review の結果の `outputs` に、今回の変更要求の指摘（id は `request_id` の形）の処理結果を `change_request` として出す（決定 3。詳細設計で今の出力を確かめてから決める） |
| `gate/entry.py` | 入力に値があるときだけ、`when_input` の `note` の文を「入力」の欄に足し、`outputs` の名前を結果の契約（`_outputs_of`・`work_argv`）に足す（決定 1） |
| `worker_outcome.py` | 結果ファイルの `outputs.change_request` を工程の結果へ渡す前に、`finding` と `reason` に秘匿処理を通す。照会に失敗した項目は本文を保存しない（決定 3） |
| `worker_kinds.py` | 作業の定義の新しい項目 `when_input` を読んで確かめる（決定 1） |
| `kinds.json` | `design`・`design-check-fix` の `optional_inputs` に `change_request` を、`when_input` に指摘を読む指示と記録の契約を足す（決定 1・3） |
| `run.py`・`folding.py` | 止めた工程を `retry` で打ち直したとき、指摘を受ける担当のステップから同じ世代で流し直す。変更要求の `seen.head` を残す（決定 3。詳細設計の「承認ゲートの待ちの判定と停止」） |
| `gate/asking.py` | 質問の文と承認資料に、直した指摘の一覧と見送った指摘ごとの理由を載せる（決定 3） |
| `crossreview/fixer.py`・`crossreview/journal.py` | 直す担当の結果の形に `fixed_part`・`deferred_part` を足し、初めて保存する箇所で秘匿処理を通す（決定 3） |
| `core/change_request.py`（新設） | 処理の記録の形の確かめと秘匿の順序を、worker・cross-review・承認ゲートの 3 か所で共有する（決定 3） |
| `core/worker.py` | `ndf worker run` が、作業場所のリモートのリポジトリを公開範囲の照会先にして秘匿処理を組み、`worker_outcome` へ渡す（決定 3） |

## 未確認のまま残ること

| 項目 | 内容 |
| --- | --- |
| cross-review の処理結果の出所 | cross-review の直す担当が変更要求の指摘を直したか見送ったかが、今のレビューの起動の結果のどこに載るかを確かめていない。直す担当の結果の形に `fixed_part` と `deferred_part` を足す場所と、cross-review が担当の結果を初めて保存する箇所も、同じく詳細設計で決める。後者の候補は、結果の JSON の検査と、直す担当への指示（`findings.json` の文）の 2 つである。詳細設計で cross-review の結果 JSON を読み、`outputs.change_request` に出す箇所を決める。工程「設計」の worker の経路は作業の結果ファイルに書くので、この確かめに依らない |
| 止まった後の打ち直し | 承認ゲートの待ちで止めた工程を `ndf progress retry` で打ち直したとき、同じ世代のままこの世代のプランを初めから流すか（待ちのステップだけを打ち直さないか）を、コードで確かめていない。詳細設計で確かめ、待ちのステップだけを打ち直すなら、指摘を受ける担当のステップから流し直す形にする |
| 2026-12-02 の再発の原因 | レビューのラウンドを使い切った後で直す担当が起動しなかったかは、記録から確かめていない（要求仕様の「今の姿」）。決定 3 は原因によらず止めるので、原因が分からなくても受け入れ条件 3 は満たせる |

## この文書で使う語

この文書では、次の語をこの意味で使う。

| 語 | 意味 |
| --- | --- |
| 変更要求 | 設計承認ゲートへの「変更を求める」回答（`ndf answer --result request_changes --notes <指摘ファイル>`）。回答はイベント `answered` に、指摘の本文（`notes`）と回答者が見た対象（`seen`。PR と head）を持って記録される |
| 指摘 | 変更要求に添えた指摘ファイルの本文 |
| 世代 | 承認ゲートを持つ工程の流し直しの回数。変更要求で 1 つ上がり、工程のステップを初めから流し直す（[folding.py](../../plugins/ndf/src/ndf/progress/folding.py) の `_answered`） |
| 設計の検査 | 設計書が決まりどおりに書かれているかを機械で確かめるコマンド（`ndf records design check`）。たとえば、設計書の「人へ残す判断」の行に番号があるかを確かめる |
| 設計の検査の直し | 設計の検査が指摘を出したときに、その指摘に沿って設計書を直し、コミットする worker の作業（作業の定義 `design-check-fix`） |
| 文書を直す worker | プランのステップが `ndf answer work` で起動する worker のうち、設計の文書を直す作業。作業の定義（[kinds.json](../../plugins/ndf/contracts/worker/kinds.json)）の `design` と `design-check-fix` |
| 起動指示 | `ndf answer work` が作業の定義と `values.json` から組み、worker に渡す本文（`<作業名>.prompt.md`）。作業の定義の `inputs` と `optional_inputs` の値が「入力」の欄に 1 行ずつ載る |
| 見送り | 指摘を受けた担当が、指摘を直さずに理由を添えて終えること。cross-review では、変更要求の指摘は区分 `needs_user` の見送りだけが認められる（[plan_runs.py](../../plugins/ndf/src/ndf/progress/plan_runs.py) の `CHANGE_REQUEST`） |
| 変更要求の処理の記録 | 指摘を受けた担当が結果の `outputs.change_request` に残す、指摘ごとの直したか見送ったかと見送りの理由の配列（決定 3） |
| 読み手役 | 承認の前の確認（ステップ `design-reading`）で、設計の文書を読み手の立場で読み、通じない文を指摘する AI |
| conductor | スプリントの工程を `ndf progress next` などで進める、進行役の AI。止まった工程の理由を読んで次の手を決める |
| プラン | 工程のステップが流す手順の並び（[contracts/templates](../../plugins/ndf/contracts/templates) のテンプレートに値を差し込んで組む）。ステップごとにコマンドか worker の作業を起動する |
| cross-review | 複数の AI にレビューさせ、指摘を修正担当の AI に直させる仕組み（`ndf cross-review run`）。レビューする AI を相手役、指摘を直す AI を直す担当と呼ぶ |
| モード | スプリントの進め方の種類（`standard`・`legacy-refactor`・`light`・`operation`・`documentation`）。どの工程とステップを通るかがモードで決まる（工程の定義の `modes`） |
| MVV・Value <番号> | このリポジトリのプロジェクト MVV（[.ndf/mvv.md](../../.ndf/mvv.md)。Mission・Vision・Value をまとめた判断の基準）の「Value」の節の <番号> 番目の項目。1 つの項目は複数の箇条を持ち、根拠にはその中の該当する箇条を引く |

## 外部の調査

| 種類 | 調べるか | 理由 |
| --- | --- | --- |
| 標準・仕様 | 調べない | 承認ゲートの指摘の受け渡しは NDF の中の取り決めで、外部の標準が形を決めない |
| 主要な製品 | 調べる | 変更要求の後に再レビューを求める仕組みを、主要なコードレビューの製品がどう持つかを比べる |
| ライブラリとサービス | 調べない | 既存のプランの値と作業の定義に名前を 1 つ足す変更で、使えるライブラリが入る余地が無い |

### 主要な製品

| # | 製品 | どう解いているか | 設計への反映 | 出典 |
| --- | --- | --- | --- | --- |
| PRD1 | GitHub のプルリクエストのレビュー | 「Request changes」のレビューは、PR を必須にした保護ルールの下では、同じレビュアーが承認し直すまでマージを止める。承認は、差分を変える push で古いものとして外せる（dismiss stale reviews） | 変更要求の後は、結果（head の変化か、理由の記録）を見てから次の承認へ進める形を採る（決定 3） | https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-protected-branches/about-protected-branches （2026-12-07、Web 検索の要約で確かめた） |

調べた量: 候補 1 件・取得の試み 1 回。
