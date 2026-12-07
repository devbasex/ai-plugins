# ndf lanes row end・row resumed: レーンの行が見つからない ID を渡したら、何も書かずに失敗で返す（#4558）

これまで、`ndf lanes row end` と `ndf lanes row resumed` は、どのレーンの行にも無い ID を渡されても何も書かずに `ok` を返し、引数を取り違えた conductor が行を終えたと思い込んでいた（[要求仕様](./issue-4558-requirements.md)）。この設計では、コマンドの受け口が書く前にスプリントの ID からレーンの行を引き、見つからなければ書かずに `status: stopped`（`cause.kind: refused`、終了コード 1）で返す。工程の内部から行の終わりを書く関数は変えない。採らなかった形は決定の記録に、調べなかった理由は末尾の外部の調査にある。

この文書では、次の語をこの意味で使う。

| 語 | 意味 |
| --- | --- |
| レーン | 並列開発計画の下で、1 つの中継のラッパー（`ndf relay spawn` が起動し、conductor の会話を動かし続けるプロセス）の中の conductor（開発を進める AI）が進める開発の流れ |
| 行（レーンの行） | レーンが順に進める作業の単位。各行はスプリントか開発ループで、レーンのステートマシンに記録する。入力やファイルの 1 行のことではない |
| スプリントのステートマシンの ID | スプリント 1 つの工程と状態を持つ記録の ID（`sprint:<…>`）。行はこの ID でスプリントと結び付く |
| MVV の Value | このリポジトリの判断基準（プロジェクトの MVV。バージョン 11。本文は [.ndf/mvv.md](../.ndf/mvv.md)）の Value の番号と文。決定の記録の「根拠」で引く |

## 今の姿

要求仕様書（[issue-4558-requirements.md](./issue-4558-requirements.md)。要求の正本）が、行の名前を渡した `row end` が `ok` を返し、行が実行中のまま残った事象を示している。この文書は、見つからない ID をどこで断るかだけを書く。

```mermaid
graph TD
    CLI[ndf lanes row end] --> RE[_row_end]
    RE --> ER[lane.end_row]
    ER --> SR{sprint_row<br/>行がある?}
    SR -->|無い| N1[None]
    SR -->|ある| W[行を終えて<br/>次の行を返す]
    W --> N2[次の行 か None]
    N1 --> OK[ok を返す]
    N2 --> OK
```

- コマンドの受け口 `_row_end`・`_row_resumed`（[plan/cli.py](../plugins/ndf/src/ndf/progress/plan/cli.py)）は、行の操作の関数（[lane/__init__.py](../plugins/ndf/src/ndf/progress/lane/__init__.py) の `end_row`・`record_resumed`）を呼ぶ。返りが何であっても `ok` を返す
- `end_row` は、レーンの行が見つからないときも、行を終えて次に始める行が無いときも `None` を返す。受け口は 2 つを区別できない
- `record_resumed` は、行が見つからないときだけ `None` を返し、書いたときは事象の番号を返す
- **根本原因**: 受け口が「行が見つからない」を失敗として扱っていない。`end_row` は工程の内部（承認の回答の処理。[gate/answering.py](../plugins/ndf/src/ndf/progress/gate/answering.py)）からも呼ばれ、レーンの外のスプリントでは何も書かずに続けるのが正しい（受け入れ条件 7）。そのため、この設計では、行の操作の関数ではなく利用者が打つ受け口で断る
- 同じ形の手本: 回答を記録する `ndf lanes answered`（`_cmd_answered`）がある。`record_answer` が `None` を返したら「スプリント … を持つレーンの行が無い」で断っている。行を探す関数 `lane.sprint_row` は、スプリントの ID からレーンの行を引き、見つからなければ `None` を返す

## 文脈と制約

- 正しい ID での `row end`（行を終えて次に始める行を返す）と、既に終わった行への `row end`（何も書かずに `ok`。冪等）は変えない（受け入れ条件 5・6）
- 工程の内部から呼ぶ `end_row` の振る舞いは変えない（受け入れ条件 7）
- 断ったときは、レーンのステートマシンにも計画のステートマシンにも事象を書かない（受け入れ条件 3）
- 結果 JSON の形と終了コードは、終了コードの表（[exit-codes.md](../plugins/ndf/docs/contracts/exit-codes.md)）の `refused`（終了コード 1）に従う

## 解き方の全体像

この設計では、2 つの受け口が書く前に行を引き、見つからなければ断る。

```mermaid
graph TD
    CLI[ndf lanes row end<br/>row resumed] --> CHK{sprint_row<br/>行がある?}
    CHK -->|無い| REF[refused で断る<br/>何も書かない]
    CHK -->|ある| OP[end_row か<br/>record_resumed]
    OP --> OK[ok を返す]
```

この設計では、次のようにする。

- 2 つの受け口が共有する確かめの関数 `_lane_row_of` を足す。この関数は `lane.sprint_row` を呼び、`None` なら `model.Refused` を投げる。断りの文は、渡した ID と「スプリントのステートマシンの ID（`sprint:<…>`）を渡す」ことを含む
- `Refused` は、既存の変換（`command.stopped_refused`）で `status: stopped`・`cause.kind: refused`・終了コード 1 になる。書く前に断るので、事象は増えない
- 行の操作の関数（`end_row`・`record_resumed`）と、工程の内部からの呼び出しは変わらない

## 入出力のコントラクト

| 項目 | `ndf lanes row end` | `ndf lanes row resumed` |
| --- | --- | --- |
| 入力 | `sprint_id`（位置・必須）・`--outcome`（`completed`・`cancelled`） | `sprint_id`（位置・必須） |
| 成功 | 今と同じ（`ok`・`metrics.next_row`） | 今と同じ（`ok`・`metrics.seq`） |
| 失敗の形（追加） | どのレーンの行にも無い ID: `status: stopped`・`cause.kind: refused`・終了コード 1。`cause.detail` に渡した ID と正しい引数の形 | 同じ |
| 互換性 | 誤った ID で `ok` を受けていた呼び出し側だけが変わる。正しい ID の呼び出し側は変わらない | 同じ |

引数の表（[commands.md](../plugins/ndf/docs/contracts/commands.md)）は引数の定義から作られ、引数は変わらないので作り直す必要はない。

## 決定の記録

### 決定 1: 工程の内部の呼び出しを変えずに誤った ID を断るため、コマンドの受け口で行を引いてから書く

- 質問: 行が見つからない ID を、行の操作の関数と受け口のどちらで断るか
- 選んだ案: 受け口（`_row_end`・`_row_resumed`）が、書く前に `lane.sprint_row` で行を引き、見つからなければ `model.Refused` を投げる。2 つの受け口は 1 つの確かめの関数を共有する
- 理由: `end_row` はレーンの外のスプリントでも呼ばれ、何も書かずに続けることが正しい。行の操作の関数で断ると、その呼び出し側に例外の扱いを足すことになる。受け口で断れば、利用者が打つコマンドだけが変わる
- `row resumed` でも先に行を引く理由: `record_resumed` は行が見つからないときだけ `None` を返すので、返りを見て断ることもできる。それでも先に引くのは、2 つの受け口が同じ確かめの関数を同じ位置（書く前）で使い、断りの文と「書く前に断る」振る舞いを 1 か所にそろえるためである。`row resumed` だけを返りで断ると、2 つの受け口で断り方が分かれる。すると、断りの文と「事象を書かない」ことを確かめる箇所が 2 つになる
- 採らなかった案: `row resumed` だけ `record_resumed` の返りの `None` で断る（受け口ごとに断り方が分かれ、断りの文を 2 か所に持つ）
- 採らなかった案: `end_row` に「行が無い」と「次の行が無い」を分ける返りを足す（返りの型が変わり、工程の内部の呼び出しも直すことになる）
- 採らなかった案: 受け口で `end_row` の返りの `None` を見て断る（`None` は次に始める行が無いときにも返るため、正しい ID の最後の行の終わりまで断ってしまう）
- 代償: 受け口が行を 1 回多く読む（`end_row` も中で同じ行を読む）。同じトランザクションの中の読み取りで、書き込みの排他は増えない
- 根拠: Value 7・Value 11（MVV バージョン 11）。Value 7「不具合が根本原因から直される」の「不具合は、現象が出た場所ではなく根本原因の場所で直され」に当たる。根本原因は「行が見つからない」を成功として返す受け口にあるので、受け口で断る。Value 11「重複と冗長が無い」の「同じ規則・定数・処理は 1 か所にまとまり」に当たる。2 つの受け口の確かめを 1 つの関数にする

### 決定 2: 取り違えた引数を実行し直せるよう、断りの文に正しい引数の形を書く

- 質問: 断るときの結果に何を載せるか
- 選んだ案: `cause.detail` を「スプリント <渡した ID> を持つレーンの行が無い。スプリントのステートマシンの ID（`sprint:<…>`。`ndf lanes status` の行の `sprint_id`）を渡す」の形にする
- 理由: 2026-11-26 の事象では、行の名前を渡していた。渡した値と、正しい値をどこで読めるかが分かれば、conductor はその場で実行し直せる
- 採らなかった案: `ndf lanes answered` と同じ「スプリント … を持つレーンの行が無い」だけにする（正しい値の読み方が分からず、同じ取り違えを繰り返す）
- 代償: 断りの文が長くなる
- 根拠: Value 1（MVV バージョン 11）。Value 1「人の判断を、読み切れる量の大事な所だけにする」の「ワークフロー上の課題（再起動・告知・確認）で、利用者に操作を求めない」に当たる。断りの文から conductor が自分で正しい ID を読んで実行し直せれば、オーガナイザーや利用者が止まりの知らせを受けて手で直す操作が必要なくなる

## 影響と危険

- **働く範囲**: 並列開発計画を使う、利用先のどのリポジトリでも働く（NDF のコマンドの返りが変わる）
- **プロジェクトごとに違うもの**: 無い
- **当たるモード**: 並列開発計画のレーンで動く、すべてのモード
- 手順書が `row end` の失敗を想定しているか: レーンの conductor の手順（[parallel.md](../plugins/ndf/skills/development-workflow/references/parallel.md)）は、`row end` に `sprint_id` を渡す形だけを書いている。失敗の扱いは他のコマンドの `stopped` と同じで、手順書を変えずに済む
- 同じファイルを触る別の変更: #5055 の設計が同じ [plan/cli.py](../plugins/ndf/src/ndf/progress/plan/cli.py) の、レーンに行を足すコマンドの受け口と引数の定義を変える。同じファイルでも、変える関数は重ならない

## テスト設計

| 受け入れ条件 | どの振る舞いで縛るか | どう壊したら落ちるべきか |
| --- | --- | --- |
| 1 | どのレーンの行にも無い ID の `row end` が、`status: stopped` と終了コード 1 を返す | 受け口の確かめを外す・`ok` を返す |
| 2 | 条件 1 の `cause.detail` が渡した ID と「スプリントのステートマシンの ID」を含む | 断りの文から ID か正しい形の案内を落とす |
| 3 | 条件 1 の前後で、レーンと計画のステートマシンの事象の数が変わらない | 確かめより先に書く |
| 4 | どのレーンの行にも無い ID の `row resumed` が、条件 1〜3 と同じ返りと事象 0 件になる | `row resumed` の受け口にだけ確かめを付けない |
| 4 の前提 | ステートマシンはあるがレーンの子でないスプリントの ID も、条件 1 と同じく断る（要求仕様の前提 1） | ステートマシンの有無だけで判定する |
| 5 | 実行中の行のスプリントの ID の `row end` が `ok` と次の行（無ければ `null`）を返し、行が終わる | `end_row` の返りの `None` で断る |
| 6 | 既に終わった行のスプリントの ID の `row end` が、何も書かずに `ok` を返す | 終わった行を見つからないと扱う |
| 7 | 承認の回答の処理がレーンの外のスプリントで行の終わりを書こうとしても、例外にならず何も書かない | `end_row` の中で断る |

## どこを変えるか

詳細設計はこのセクションに畳む。新設する関数 1（`_lane_row_of`）・シグネチャを変える関数 0 のため。

| ファイル | 変える中身 | 決定 |
| --- | --- | --- |
| `plugins/ndf/src/ndf/progress/plan/cli.py` | `_lane_row_of(conn: sa.Connection, sprint_id: str) -> None` を新設する。入力は受け口が開いた接続と、渡されたスプリントの ID。返りは無い（行があれば何もせずに戻る）。異常系: `lane.sprint_row` が `None` を返したら（ステートマシンが無い ID・行の名前・レーンの子でないスプリントの ID）、何も書かずに `model.Refused` を投げる。文は「スプリント <渡した ID> を持つレーンの行が無い。スプリントのステートマシンの ID（`sprint:<…>`。`ndf lanes status` の行の `sprint_id`）を渡す」。DB を読めない失敗は捕まえずに上げ、今と同じ既存の変換に任せる | 1、2 |
| `plugins/ndf/src/ndf/progress/plan/cli.py` | `_row_end`: これまでは、どの ID でも `lane.end_row` を呼んで `ok` を返していた。この設計では、先頭で `_lane_row_of(conn, a.sprint_id)` を呼び、行があるときだけ今と同じく `end_row` を呼んで `ok` と `next_row` を返す。行が無ければ `Refused` が上がり、`command.stopped_refused` が `status: stopped`・`cause.kind: refused`・終了コード 1 にする。既に終わった行も `sprint_row` が見つけるので、今と同じく何も書かずに `ok` を返す | 1 |
| `plugins/ndf/src/ndf/progress/plan/cli.py` | `_row_resumed`: これまでは、行が無くても `seq` を `null` にして `ok` を返していた。この設計では、`_row_end` と同じく先頭で `_lane_row_of` を呼び、行が無ければ書く前に断る。行があるときの返り（`ok`・`seq`）は今と同じ | 1 |
| `plugins/ndf/tests/progress/test_lane.py` | テスト設計の 5〜7（正しい ID の行の終わり、終わった行への冪等な `row end`、承認の回答の処理がレーンの外のスプリントで例外にならないこと） | — |
| `plugins/ndf/tests/progress/test_plan.py` | テスト設計の 1〜4 と 4 の前提（見つからない ID・行の名前・レーンの子でないスプリントの ID で、`row end` と `row resumed` が `refused` を返し、レーンと計画のステートマシンの事象の数が変わらない） | — |

`_lane_row_of` に返りを持たせないのは、2 つの受け口がどちらも行の値を使わず、確かめだけに呼ぶためである。行の値は `end_row`・`record_resumed` が中で読み直す（決定 1 の代償）。

## 設計の結果

| 課題 | 扱い | 統合先 | 触るファイル |
| --- | --- | --- | --- |
| #4558 | 実装する | — | `plugins/ndf/src/ndf/progress/plan/cli.py::_row_end`、`plugins/ndf/src/ndf/progress/plan/cli.py::_row_resumed`、`plugins/ndf/src/ndf/progress/plan/cli.py::_lane_row_of`、`plugins/ndf/tests/progress/test_lane.py`、`plugins/ndf/tests/progress/test_plan.py` |

## 外部の調査

省く: 既存の形の延長（`ndf lanes answered` が行の見つからない ID を断る形と、既存の `refused` の返りを、行を終える・続けるコマンドにも使う）で、外部の判断を必要としない。
