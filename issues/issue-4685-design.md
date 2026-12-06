# レーンの行: そのレーンのスプリントを指す ID だけで始まり、書けない終わりを断り、誤った ID で残った行を CLI で直せる（#4685）

これまで、並列開発計画のレーンの行はそのレーンのスプリントを指さない ID でも実行中になり、終わりの記録は何も書かずに成功を返し、残った行は CLI で閉じも直しもできなかった。この設計では、行を実行中にする時点で ID を確かめて誤りを断り、ID から行を探すコマンドは行が無ければ `stopped` を返すようにする。また、誤った ID で実行中のまま残った行を、既存の `ndf lanes row cancel` で中止にするか、新しく足す `ndf lanes row reattach` で正しいスプリントへ付け直せるようにする。採らなかった案は「決定の記録」に、他の製品の解き方は末尾の「外部の調査」にある。

## 今の姿

何が起きたか・目的・受け入れ条件は要求仕様書（[issue-4685-requirements.md](./issue-4685-requirements.md)。要求の正本）にある。この文書は「どう解くか」と「なぜその解き方か」だけを書く。

これまでの行の記録の流れと、誤りが通る箇所（赤）は次のとおりである。

```mermaid
graph TD
    N["ndf progress new<br/>スプリントを作る"] --> S["ndf lanes row start<br/>--sprint に ID を渡す"]
    S -->|"ID を確かめずに記録"| R["行: 実行中<br/>sprint_id = 渡した値"]
    R --> E["ndf lanes row end ID"]
    E -->|"行が見つからなくても ok"| X["何も書かない"]
    R --> C["ndf lanes row cancel"]
    C -->|"未着手の行しか中止できない"| Y["断られる"]
    R --> O["耐久ワークフローの観測・再開"]
    O -->|"スプリントを読めない"| Z["持ち越し続ける"]
    style S fill:#fdd
    style E fill:#fdd
    style C fill:#fdd
```

これまでの構造のうち、設計に関わる部分は次のとおりである（11.3.1 のコード）。

- 行を実行中にする関数 `ndf.progress.lane.start_row` は、引数の ID を `row_started` の payload の `sprint_id` へそのまま入れる。ID の実在も、そのレーンの子かも確かめない
- ID から行を探す関数 `sprint_row` は、スプリントのステートマシンの親がレーンで、そのレーンの行の `sprint_id` が一致するものを返し、無ければ `None` を返す。`end_row`・`record_resumed`・承認ゲートの各処理がこの関数で行を探す
- `end_row` は、行が無いときと、行を終えたが次に始める行が無いときの両方で `None` を返す。CLI の `_row_end` はこの 2 つを区別せずに `ok` を返す。`_row_resumed` も `record_resumed` の `None` を区別しない
- `end_row` が行の無いスプリントで `None` を返すのは正しい振る舞いである。並列開発計画の外のスプリントが完了するときにも、承認ゲートの処理（`ndf.progress.gate.answering`）から呼ばれるためである
- 行の事象の決まり（[progress.json](../plugins/ndf/contracts/workflow/progress.json) の `events`）では、`row_cancelled` の `from` は `pending` だけである。実行中の行を終える事象は `row_ended`（書き手は `workflow` と `conductor`）だけである
- `ndf lanes row` のサブコマンドは、オーガナイザーが打っても書き手を `conductor` として事象を書く（[plan/cli.py](../plugins/ndf/src/ndf/progress/plan/cli.py) の `_row_change`）

不具合の根本原因は、行に記録する ID を確かめる場所が無いことである。ID を誤った行は、終わり・観測・再開のすべてで行を探せずに失敗する。

## 文脈と制約

- 正しい ID を渡したときの `row start`・`row end`・`row resumed` の振る舞いは変えない（受け入れ条件 5）
- 並列開発計画の外のスプリントの完了は、行が無くても止めない。`end_row` が `None` を返す約束は承認ゲートの処理が使うので保つ（受け入れ条件 6）
- レーンのステートマシンへ事象を書くのは `checked_write` だけで、計画の決まり（I12a・I13・I18・I19・I21）を通す
- 事象は追記だけで持つ。誤った ID を書き換えず、付け直しも事象として残す（MVV Value 8）
- 既に誤った ID で記録された行は、自動の移行をせず、オーガナイザーが今回足すコマンドで直す（要求仕様の「含まない」）
- 普及のフェーズの前なので、誤った入力で `ok` を返していた振る舞いの互換は保たない（MVV Value 4）

## 解き方の全体像

この設計では、行の記録を次の形にする。

```mermaid
graph TD
    N["ndf progress new"] --> S["ndf lanes row start --sprint ID"]
    S --> V{"そのレーンの子の<br/>スプリントか"}
    V -->|"いいえ"| SS["stopped<br/>行は未着手のまま"]
    V -->|"はい"| R["行: 実行中"]
    R --> E["ndf lanes row end / resumed"]
    E -->|"行が無い"| ES["stopped・何も書かない"]
    E -->|"行がある"| OK["今と同じ"]
    OLD["誤った ID で残った行<br/>（この変更の前の記録）"] --> C["ndf lanes row cancel"]
    OLD --> A["ndf lanes row reattach --sprint ID"]
    C --> CE["行: 中止"]
    A --> AR["行の ID を付け直す<br/>スプリントが終わっていれば行も終える"]
```

- この設計では、`row start` は ID がそのレーンの子のスプリントを指すかを確かめ、指さなければ断る。名前を渡したときは、断る文に正しい ID を載せる。誤りを行の記録の入口で止めれば、終わり・観測・再開の失敗が後から起きないためである
- この設計では、`row end` と `row resumed` は、ID から行を探せなければ `stopped` を返し、何も書かないようにする。conductor がその場で誤りに気づけるようにするためである
- この設計では、誤った ID で実行中のまま残った行を、オーガナイザーが `row cancel` で中止にするか、`row reattach` でそのレーンの子のスプリントへ付け直せるようにする。付け直した後は、観測と再開が普段どおりにそのスプリントを読む
- この設計の 2 つの直し方は、記録された ID がそのレーンのスプリントを指している行（正しく動いている行）には効かないようにする

## ドメインモデル

### コンテキスト

| コンテキスト | 何の語が 1 つの意味に決まるか |
| --- | --- |
| 並列開発計画（`progress.lane`） | 計画・レーン・行と、行が指すスプリントのステートマシン |

### 集約

| 集約 | オーナー（書き換えてよいもの） | 根 | エンティティ | 値オブジェクト |
| --- | --- | --- | --- | --- |
| レーンのステートマシン | `ndf.progress.lane` の関数（`checked_write` を通す） | レーン | 行 | 行のキー・スプリントの ID・終わり方 |

スプリントのステートマシンは別の集約で、行は ID だけで参照する。この変更では、行を書く前にスプリントのステートマシンを読むだけで、書き換えない。

### 不変条件

| # | 集約 | 条件 | 破れたときの扱い |
| --- | --- | --- | --- |
| I1 | レーンのステートマシン | 実行中にした行・付け直した行の `sprint_id` は、実在する `sprint` の階層のステートマシンで、その親がそのレーンのステートマシンである | 書く前に断り、`stopped` を返す。事象を書かない |
| I2 | レーンのステートマシン | 1 つのスプリントの ID を指す行は、計画の中で多くとも 1 つである | 書く前に断り、`stopped` を返す |
| I3 | レーンのステートマシン | `row cancel`・`row reattach` は、記録された ID が I1 を満たす実行中の行を書き換えない | 断り、`stopped` を返す。事象を書かない |

### ドメインイベント

要求仕様の番号を引き継ぐ。

| # | イベント | 発生元 | 受け手 |
| --- | --- | --- | --- |
| E2 | conductor が行を実行中にした（`row_started`。I1・I2 を確かめた後だけ書く） | `start_row` | 耐久ワークフローの観測と再開の判定 |
| E3 | 回答の後に conductor が再開を記録した（`row_resumed`） | `record_resumed` | 再開の判定 |
| E4 | スプリントが完了か中止し、行が同じ終わり方になった（`row_ended` と計画の `lane_row_ended`） | `end_row` | 計画（次の行・空いた時間の一覧） |
| E6 | オーガナイザーが誤った ID で残った行を中止にした（`row_ended`、state `cancelled`、理由つき。計画へ `lane_row_ended`） | `cancel_row` | 計画（稼働中のレーンの数・次の行） |
| E7 | オーガナイザーが誤った ID で残った行を正しいスプリントへ付け直した（新しい事象 `row_reattached`） | 新しい関数 `reattach_row` | 観測・再開の判定。付け直し先が終わっていれば同じ処理の中で E4 |

## 機能一覧

| # | 機能 | 誰が使うか |
| --- | --- | --- |
| F1 | そのレーンのスプリントを指さない ID で行を実行中にしようとすると断られる | レーンの conductor |
| F2 | 行を探せない ID で行を終える・再開を記録しようとすると断られる | レーンの conductor |
| F3 | 誤った ID で実行中のまま残った行を中止にする | オーガナイザー |
| F4 | 誤った ID で実行中のまま残った行を、そのレーンのスプリントへ付け直す | オーガナイザー |

## 構成要素

| 要素 | 責務 |
| --- | --- |
| `ndf.progress.lane` の ID の確かめ（新設） | スプリントの ID が I1・I2 を満たすかを読み、満たさない理由を返す。`start_row`・`cancel_row`・`reattach_row` が使う（決定 1・決定 4） |
| `start_row`（変更） | 書く前に ID を確かめ、満たさなければ断る。名前を渡されたときは正しい ID を断る文に載せる（決定 1） |
| `cancel_row`（変更） | 未着手の行はこれまでどおり `row_cancelled`。実行中の行のうち、記録された ID が I1 を満たさないものは `row_ended`（`cancelled`）と計画の `lane_row_ended` を書く（決定 3） |
| `reattach_row`（新設） | 実行中の行のうち、記録された ID が I1 を満たさないものへ、`row_reattached` を書く。付け直し先のスプリントが終わっていれば、同じトランザクションで行も同じ終わり方にする（決定 3・決定 5） |
| CLI の `row end`・`row resumed`（変更） | ID から行を探せなければ `model.Refused` を投げて `stopped` を返す（決定 2） |
| CLI の `row reattach`（新設） | 引数 `plan`・`lane`・`row`・`--sprint`・`--reason` を受けて `reattach_row` を呼ぶ |
| 事象の決まり `progress.json`（変更） | `row_reattached` を足す |
| 行の畳み込み `fold.py`（変更） | `row_reattached` で行の `sprint_id` を置き換える |
| 生成物 `commands.md`・`lanes.args.schema.json` | `ndf check --write-spec` で作り直す（受け入れ条件 10） |
| オーガナイザーの手順 `parallel.md`（変更） | 誤った ID で残った行の見つけ方と、`row cancel`・`row reattach` の使い分けを書く |

```mermaid
graph LR
    subgraph CLI["plan/cli.py"]
        RS["row start"]
        RE["row end / resumed"]
        RC["row cancel"]
        RA["row reattach（新設）"]
    end
    subgraph LANE["progress/lane"]
        CHK["ID の確かめ（新設）"]
        ST["start_row"]
        SR["sprint_row"]
        CA["cancel_row"]
        RT["reattach_row（新設）"]
        EN["行を終える処理（end_row と共有）"]
        CW["checked_write"]
    end
    RS --> ST --> CHK
    RE --> SR
    RC --> CA --> CHK
    RA --> RT --> CHK
    CA --> EN
    RT --> EN
    ST --> CW
    EN --> CW
    RT --> CW
```

図はコードの呼び出しだけを描く。事象の決まり（`progress.json`）・畳み込み（`fold.py`）は、`checked_write` と読み出しの裏で使われるので図に含めない。生成物と手順書も、呼び出しに加わらないので図に含めない。

## 入出力のコントラクト

コマンドの約束は、生成物の [commands.md](../plugins/ndf/docs/contracts/commands.md) と引数のスキーマ（`contracts/schemas/io/lanes.args.schema.json`）が持つ。どちらも `ndf check --write-spec` が CLI の引数の定義から作るので、手で書かない。

| 名前 | 入力 | 出力（成功） | 失敗の形 | 互換性 |
| --- | --- | --- | --- | --- |
| `ndf lanes row start` | 変えない（`plan`・`lane`・`row`・`--sprint`） | 変えない | `--sprint` が I1・I2 を満たさなければ `stopped`（`cause.kind` は `model.Refused` で断るときと同じ）。名前を渡したときは、summary に正しい ID を載せる | 誤った ID で `ok` を返していた呼び出しが `stopped` になる |
| `ndf lanes row end` | 変えない（`sprint_id`・`--outcome`） | 変えない（`next_row`） | 行を探せなければ `stopped`。summary に、行を書かなかったことと、スプリントのステートマシンの ID（`sprint:<キー>:<名前>`）を渡すことを書く | 同上 |
| `ndf lanes row resumed` | 変えない（`sprint_id`） | 変えない（`seq`） | 行を探せなければ `stopped` | 同上 |
| `ndf lanes row cancel` | 変えない（`plan`・`lane`・`row`・`--reason`） | 変えない（`row`）。実行中の行を中止にしたときは `next_row` も返す | 実行中の行のうち、記録された ID が I1 を満たすものは `stopped`（summary に、スプリントを中止するコマンドを書く）。終わった行はこれまでどおり断る | 実行中の行で断られていた呼び出しの一部が `ok` になる |
| `ndf lanes row reattach`（新設） | `plan`・`lane`・`row`（位置・必須）、`--sprint`（必須。付け直し先のスプリントのステートマシンの ID）、`--reason`（必須） | `row`・`sprint_id`。行を終えたときは `outcome` と `next_row` | 行が実行中でない、記録された ID が I1 を満たす、付け直し先が I1・I2 を満たさない、のどれかなら `stopped` | 新設 |

## 処理の流れ

`row reattach` の流れは次のとおりである。`row cancel` で実行中の行を中止にする流れも、ほぼ同じである。違いは、付け直し先を読まず、`row_reattached` を書かずに `row_ended` と `lane_row_ended` を書く点だけである。

```mermaid
sequenceDiagram
    participant O as オーガナイザー
    participant CLI as row reattach
    participant L as reattach_row
    participant DB as 進行の記録
    O->>CLI: plan lane row --sprint ID --reason
    CLI->>L: 呼ぶ
    L->>DB: 行と記録された ID を読む
    alt 行が実行中でない／記録された ID が I1 を満たす
        L-->>CLI: Refused
        CLI-->>O: stopped（何も書かない）
    end
    L->>DB: 付け直し先のスプリントを読む
    alt 付け直し先が I1・I2 を満たさない
        L-->>CLI: Refused
        CLI-->>O: stopped（何も書かない）
    end
    L->>DB: row_reattached を書く（checked_write）
    opt 付け直し先のスプリントが完了か中止
        L->>DB: row_ended と lane_row_ended を書く
    end
    L-->>CLI: 結果
    CLI-->>O: ok
```

行の状態の移り方は次のとおりである。ラベルに「足す」と書いた 2 本の辺を、この設計で足す。

```mermaid
stateDiagram-v2
    [*] --> 未着手: row_added
    未着手 --> 実行中: row start（I1・I2 を満たす ID だけ）
    未着手 --> 中止: row cancel
    実行中 --> 完了: row end / スプリントの完了
    実行中 --> 中止: row end --outcome cancelled
    実行中 --> 中止: row cancel（記録された ID が I1 を満たさない行だけ。足す）
    実行中 --> 実行中: row reattach（同上。足す）
    完了 --> [*]
    中止 --> [*]
```

付け直した後、スプリントが終わっていれば、行は同じ処理の中で「完了」か「中止」へ進む。

## 決定の記録

### 決定 1: 誤りを行の記録の入口で止めるため、`row start` は名前を ID へ解決せずに断る

- 質問: `row start` にスプリントの名前（接頭辞の無い形）が渡されたとき、ID へ解決して記録するか、断るか（要求仕様の受け入れ条件 2 の未決）
- 選んだ案: 断る。渡した値から `model.machine_id("sprint", <計画のリポジトリ>, <渡した値>)` で ID を組み立てる。その ID がそのレーンの子のスプリントを指せば、「渡すべき ID」として断る文に載せる。確かめは `start_row`（ドメインの関数）の中に置き、CLI の外から呼んでも同じく断る
- 理由: conductor は `row start` に渡した値を、続けて打つ `ndf progress next` と `row end` にも使う。解決して記録しても、その 2 つは名前のままでは同じく失敗する。断れば、conductor は正しい ID をその場で受け取り、後の 2 つにも正しい ID を使う。入力の形が 1 つに保たれ、約束（`--sprint` はスプリントのステートマシンの ID）も変わらない
- 採らなかった案: 名前を ID へ解決して記録する（`row start` だけが通り、`progress next`・`row end` で同じ誤りが形を変えて再発する。受け付ける入力の形が 2 つになる）
- 採らなかった案: CLI の引数の検査だけで断る（接頭辞の形だけを見ると、別のレーンのスプリントの ID を通す。受け入れ条件 1 を満たさない）
- 代償: conductor が名前を渡すと 1 回失敗し、打ち直しが要る
- 根拠: Value 7「不具合は、現象が出た場所ではなく根本原因の場所で直され、形を変えて戻ってこない」・Value 3（MVV バージョン 11）

### 決定 2: 並列開発計画の外のスプリントの完了を止めないため、`end_row` は変えずに CLI で行の有無を確かめる

- 質問: `row end` が「行が無い」と「次の行が無い」を区別するために、`end_row` の返り値を変えるか、CLI で先に行を探すか
- 選んだ案: `end_row` と `record_resumed` の返り値の約束は変えない。CLI の `row end`・`row resumed` は、書く前に同じトランザクションで `sprint_row` を呼び、`None` なら `model.Refused` を投げる。2 つのコマンドは同じ確かめの関数を使い、断る文に「スプリントのステートマシンの ID（`sprint:<キー>:<名前>`）を渡す」と書く
- 理由: `end_row` が行の無いスプリントで `None` を返す約束は、承認ゲートの処理（並列開発計画の外のスプリントの完了）が使っている。CLI で先に探す形は、承認ゲートの処理が既に使っている（`answering` の `sprint_row(...) is not None`）。返り値を変えると、呼び手すべての読み方が変わる
- 採らなかった案: `end_row` の返り値を、行の有無と次の行を持つ型に変える（呼び手が 2 か所あり、変更が承認ゲートの処理へ広がる。CLI だけの問題を直すために共有の関数の約束を変える）
- 採らなかった案: `end_row` で行が無ければ例外を投げる（並列開発計画の外のスプリントの完了が止まる。受け入れ条件 6 を満たさない）
- 代償: `row end` は同じスプリントの行を 2 回探す（同じトランザクションの中の読み取りで、書き込みは増えない）
- 根拠: Value 9・Value 11（MVV バージョン 11）

### 決定 3: オーガナイザーが最初に試すコマンドで直せるよう、閉じる手段は `row cancel` の拡張にし、付け直しだけを新しいコマンドにする

- 質問: 誤った ID で残った行を閉じる手段と付け直す手段を、既存のコマンドの拡張にするか、新しいコマンドにするか（要求仕様の未決）
- 選んだ案: 閉じる手段は `ndf lanes row cancel` を広げる。実行中の行で記録された ID が I1 を満たさないものは、`row_ended`（state `cancelled`、理由つき）と計画の `lane_row_ended` を書く。書く処理は `end_row` と共有する。付け直しは新しいサブコマンド `ndf lanes row reattach <計画> <レーン> <行> --sprint <ID> --reason <理由>` にする
- 理由: 起票者は残った行を閉じようとして、まず `row cancel` を打った（要求仕様の「事象」）。行を中止にするという意味は、未着手でも実行中でも同じである。付け直しは行の終わりでなく、既存のどのコマンドの意味にも入らないので、別の名前にする。中止の事象は既存の `row_ended` を使い、行を終える記録の形を増やさない
- 採らなかった案: 閉じると付け直すを 1 つの新しいコマンド `row repair` にまとめ、`--cancel` と `--sprint` を排他で持たせる（中止の手段が `row cancel` と 2 つに分かれ、オーガナイザーがどちらを打つかを覚える必要がある）
- 採らなかった案: `row_cancelled` の `from` に `running` を足す（行を終える事象が 2 種類になり、終わりを知らせる `lane_row_ended` を書く経路も 2 つになる）
- 代償: `row cancel` は行の状態によって書く事象が変わる。実行中の行では `next_row` も返す
- 根拠: Value 3・Value 11（MVV バージョン 11）。PRD2

### 決定 4: 動いている作業の記録を壊さないため、閉じる・付け直す手段は記録された ID が正しい行を断る

- 質問: `row cancel`（実行中の行）と `row reattach` を、どの行に効かせるか
- 選んだ案: 記録された ID が I1 を満たさない実行中の行だけに効かせる。満たす行は断り、断る文に「スプリントを中止するなら `ndf progress cancel` → `ndf lanes row end --outcome cancelled`」と書く。確かめは `row start` と同じ関数で行う
- 理由: 記録された ID が正しい行は、スプリントの記録と行が対になって動いている。行だけを中止や付け直しにすると、スプリントは動いたまま行だけが終わり、記録が食い違う。正しい行の止め方は既にある（`parallel.md` の中止の手順）
- 採らなかった案: 実行中の行すべてに効かせる（動いている作業の行を誤って閉じると、スプリントの記録と行が食い違い、戻す手段が無い）
- 代償: スプリントの記録は読めるが別の理由で止まった行は、この 2 つのコマンドで直せない（要求仕様の「含まない」の 3 つ目で、別の Issue が扱う）
- 根拠: Value 3（MVV バージョン 11）

### 決定 5: 付け直しの経緯を追えるよう、新しい事象 `row_reattached` を足し、書き手は `conductor` にする

- 質問: 付け直しを、既存の事象（`row_started` を書き直すなど）で記録するか、新しい事象を足すか。書き手を誰にするか
- 選んだ案: レーンの階層に事象 `row_reattached` を足す。`from` は `running` で、状態を変えない。payload は付け直し先の `sprint_id` と前の値 `previous_sprint_id` で、理由を必須にする。書き手は、ほかの `ndf lanes row` のサブコマンドと同じく `conductor` にする。付け直し先のスプリントが既に終わっていれば、同じトランザクションで `row_ended`（スプリントと同じ終わり方）と `lane_row_ended` を書く
- 理由: 事象は追記だけで持ち、前の ID と付け直した理由を記録に残す。`row_started` を 2 回書くと、開始の時刻と開始の番号が付け直しの時点に変わり、行の待ちや触る場所の判定が付け直しを開始と読む。書き手を `conductor` にすると、`row_ended` と `lane_row_ended` の書き手の決まりを変えずに済み、ほかの `row` のサブコマンドとそろう
- 採らなかった案: `row_started` をもう 1 回書く（開始の番号と時刻が変わり、`started_seq` を読む判定が付け直しを新しい開始と読む。`from` が `pending` だけなので決まりも変わる）
- 採らなかった案: 書き手を `organizer` にする（`row_ended`・`lane_row_ended` の書き手に `organizer` を足す必要があり、ほかの `row` のサブコマンドと書き手が分かれる）
- 代償: 事象の種類が 1 つ増え、畳み込み（`fold.py`）に 1 つ分岐が増える
- 作り方: 自前で作る・標準に倣う
- 比べた候補: STD1 / PRD1 / PRD2
- 根拠: Value 8「履歴を残す事実は追記だけで持ち、今の値は最新の記録から引く」（MVV バージョン 11）。STD1

## 影響と危険

- **働く範囲**: 並列開発計画を使う利用先のリポジトリでも働く（NDF の CLI と進行の記録の変更）
- **プロジェクトごとに違うもの**: 無い。設定も引数の既定も変えない
- **当たるモード**: 並列開発計画のレーンで流すすべてのモード（スプリントの行と開発ループの行の両方。開発ループの行も `sprint` の階層のステートマシンを持つ）

壊れうる箇所と扱いは次のとおりである。

| 壊れうる箇所 | 扱い |
| --- | --- |
| conductor が名前を `--sprint` に渡していた起動は、`row start` で止まる | 断る文に正しい ID を載せ、conductor がその場で打ち直せるようにする（決定 1）。起動の手順（`launch.py` の `start_commands`）は変えない |
| 正しい ID の `row end` を 2 回打つ冪等の振る舞い | 2 回目も行は探せる（終わった行も `sprint_row` が返す）ので `ok` のまま。受け入れ条件 5 のテストで縛る |
| `row cancel` で実行中の行を閉じたとき、本来その行が指すはずだったスプリントが動いたまま残る（lgate のように作業の途中の場合） | 作業を続けるなら `row reattach` を使うと手順書（`parallel.md`）に書く。`row cancel` はスプリントを中止しない |
| 事象の書き手の決まり | `row_reattached` を足すだけで、既存の事象の書き手は変えない（決定 5） |
| 同じファイルを触る別の変更 | `plan/cli.py` と `lane/__init__.py` は並列開発計画の多くの変更が触る。実装の前にベースブランチを取り込み直す |

## テスト設計

| 受け入れ条件・不変条件 | どの振る舞いで縛るか | どう壊したら落ちるべきか |
| --- | --- | --- |
| 1・I1 | 実在しない ID と、別のレーンの子のスプリントの ID で `row start` を打つと `stopped` になり、行は未着手のまま、レーンの事象は増えない | 親のレーンの比べを外す・実在の確かめを外す |
| 2 | 名前を渡すと `stopped` になり、summary に正しい ID が載る。行には何も記録されない | 名前を解決して記録するように変える・正しい ID を文から落とす |
| I2 | 同じ計画の別の行が既に指すスプリントの ID で `row start`・`row reattach` を打つと `stopped` になる | 重なりの確かめを外す |
| 3 | 行を指さない ID で `row end` を打つと `stopped` になり、何も書かない。summary に「行を書かなかった」と ID の形が載る | 行の有無の確かめを外して `ok` に戻す |
| 4 | 行を指さない ID で `row resumed` を打つと `stopped` になり、何も書かない | 同上 |
| 5 | 正しい ID で `row start` → `row end` を打つと行が完了し、次の行を返す。`row end` を 2 回打っても `ok` で、`row_ended` は 1 件だけ残る（既存のテスト `test_sprint_end_completes_the_row_and_returns_the_next_row_of_the_same_lane` を含む） | 2 回目を断るように変える・冪等を外す |
| 6 | 並列開発計画の外のスプリントの完了が止まらない（既存のテスト `test_sprint_outside_a_lane_has_no_row_to_end`） | `end_row` で行が無いときに例外を投げる |
| 7 | 誤った ID で実行中の行に `row cancel` を打つと、行が中止になり理由が残り、計画に `lane_row_ended` が書かれ、`ndf lanes status` でそのレーンが稼働中に数えられない | 実行中の行で `row_ended` を書かない・`lane_row_ended` を書かない |
| 8 | 誤った ID で実行中の行に `row reattach` を打つと、行の `sprint_id` が付け直し先になる。付け直し先が完了していれば行も完了、中止していれば行も中止になる。動いていれば行は実行中のままで、触る場所の観測がその行を「読めない」としない | 畳み込みで `sprint_id` を置き換えない・付け直し先の終わりを行へ写さない |
| 9・I3 | 記録された ID が正しい実行中の行に `row cancel`・`row reattach` を打つと `stopped` になり、事象が増えない | 記録された ID の確かめを外す |
| 10 | `ndf check` の生成物の検査が通る（`commands.md` と引数のスキーマが `row reattach` を載せる） | 生成物を作り直さない |

## 設計の結果

| 課題 | 扱い | 統合先 | 触るファイル |
| --- | --- | --- | --- |
| #4685 | 実装する | — | `plugins/ndf/src/ndf/progress/lane/__init__.py`、`plugins/ndf/src/ndf/progress/lane/fold.py`、`plugins/ndf/src/ndf/progress/plan/cli.py`、`plugins/ndf/contracts/workflow/progress.json`、`plugins/ndf/contracts/schemas/io/lanes.args.schema.json`、`plugins/ndf/docs/contracts/commands.md`、`plugins/ndf/skills/development-workflow/references/parallel.md`、`plugins/ndf/tests/progress/test_lane.py`、`plugins/ndf/tests/progress/test_plan.py` |

## 未確認のまま残ること

| 項目 | 内容 |
| --- | --- |
| 実際の計画に残っている誤った ID の行の数 | 手元の計画 p9 の lgate のほかに残っているかは、リリースの後にオーガナイザーが `ndf lanes status` で確かめる（要求仕様の「リリース後の確認の計画」） |

## 外部の調査

| 種類 | 調べるか | 理由 |
| --- | --- | --- |
| 標準・仕様 | 調べる | 追記だけの記録で、誤った記録を直す形に定まった考え方がある |
| 主要な製品 | 調べる | ワークフローの実行基盤が、止まった実行を運用者にどう直させるかを比べる |
| ライブラリとサービス | 調べない | 進行の記録は NDF の既存のステートマシン（`ndf.progress`）が持ち、この変更はその事象と確かめを足すだけで、新しい依存を足す対象が無い |

### 標準・仕様

| # | 標準・仕様 | 何を定めているか | 設計への反映 | 出典 |
| --- | --- | --- | --- | --- |
| STD1 | Compensating Transaction パターン（Azure Architecture Center） | 複数の手順からなる処理で、済んだ手順を書き換えずに、打ち消す操作を後から足して整合を戻す | 誤った `sprint_id` を書き換えず、付け直しを新しい事象 `row_reattached` として足す（決定 5） | https://learn.microsoft.com/azure/architecture/patterns/compensating-transaction （2026-12-06） |

### 主要な製品

| # | 製品 | どう解いているか | 設計への反映 | 出典 |
| --- | --- | --- | --- | --- |
| PRD1 | Temporal | 止まった実行は `temporal workflow reset`（理由を必須にして記録の途中の点から作り直す）か `terminate` で直す。通常は `cancel` を勧め、止まって `cancel` できないときだけ `terminate` を使う | 直す操作に理由を必須にする。通常の中止（`progress cancel` → `row end`）と、記録が壊れた行だけに効く直し方を分ける（決定 4・決定 5） | https://docs.temporal.io/cli/command-reference/workflow （2026-12-06） |
| PRD2 | Apache Airflow | 運用者がタスクの実行の状態を直接「成功」「失敗」に付け直せる（`TaskInstance.set_state`・mark success）。打ち直しは `clear` で行う | 運用者（オーガナイザー）が行の状態を CLI で直せる手段を持たせ、中止の意味は既存の `row cancel` に寄せる（決定 3） | https://airflow.apache.org/docs/apache-airflow/3.0.1/_api/airflow/models/taskinstance/index.html （2026-12-06） |

調べた量: 候補 3 件・取得の試み 3 回。
