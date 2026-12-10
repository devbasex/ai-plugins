# ndf lanes row end・row resumed: レーンの行が見つからない ID を渡したら、何も書かずに断る

この文書は、`ndf lanes row end` と `ndf lanes row resumed` が、どのレーンの行にも無い ID を受けたときの振る舞いを決める。どちらのコマンドも何も書かずに `status: stopped`（`cause.kind: refused`、終了コード 1）で返し、断りの文に正しい引数の形を書く。工程の内部から行の終わりを書く `end_row` の返りと振る舞いは変えない。この文書は、その仕様・常に成り立つ条件と、そう決めた理由を残す（#4558）。

| 何を読むか | 正本 |
| --- | --- |
| レーンの conductor が `row end` を打つ手順 | `plugins/ndf/skills/development-workflow/references/parallel.md` |
| コマンドの引数の表 | `plugins/ndf/docs/contracts/commands.md` |
| 停止理由と終了コード | `plugins/ndf/docs/contracts/exit-codes.md` |

## 概要

**例: conductor が、スプリントのステートマシンの ID ではなく、行の名前を `row end` に渡した。**

| 順 | 起きること |
| ---: | --- |
| 1 | conductor が `ndf lanes row end p9-le2e-r1` を打つ |
| 2 | 受け口が `lane.sprint_row` で行を探し、見つからない |
| 3 | 何も書かずに `status: stopped`・`cause.kind: refused`・終了コード 1 で返る。`cause.detail` は「スプリント p9-le2e-r1 を持つレーンの行が無い。スプリントのステートマシンの ID（`sprint:<…>`。`ndf lanes status` の行の `sprint_id`）を渡す」 |
| 4 | conductor は `ndf lanes status` から正しい ID を読み、打ち直す |

以前は手順 3 で `ok` が返り、conductor は行を終えたと思い込み、行は実行中のまま残っていた。

### 構成要素と責務

| 要素 | 責務 |
| --- | --- |
| `_row_end`（[plan/cli.py](../../plugins/ndf/src/ndf/progress/plan/cli.py)） | `row end` の受け口。`sprint_row` で行を 1 度だけ探し、無ければ断る。あれば `end_found_row` に渡す |
| `_row_resumed`（同） | `row resumed` の受け口。`record_resumed` の返りが `None` なら断る |
| `no_lane_row(sprint_id)`（[lane/__init__.py](../../plugins/ndf/src/ndf/progress/lane/__init__.py)） | 2 つの受け口が共有する断りの例外（`model.Refused`）と文を作る |
| `end_found_row(conn, found, sprint_id, outcome, actor)`（同） | 探し当てた行を終える。実行中の行なら終わりと計画への知らせを書き、次に始める行（無ければ `None`）を返す。既に終わった行なら書かずに同じ結果を返す。スプリントの終わりをレーンの行へ写す唯一の関数 |
| `end_row`（同） | 工程の内部（承認の回答の処理）が呼ぶ。`sprint_row` が `None` なら `None`、あれば `end_found_row` の返りを返す |

## 用語

| 語 | 意味 |
| --- | --- |
| 行（レーンの行） | レーンが順に進める作業の単位。スプリントか開発ループで、レーンのステートマシンに記録する |
| スプリントのステートマシンの ID | スプリント 1 つの工程と状態を持つ記録の ID（`sprint:<…>`）。行はこの ID でスプリントと結び付く |

## 背景

`end_row` は、行が見つからないときも、行を終えて次に始める行が無いときも `None` を返し、受け口は 2 つを区別できずに `ok` を返していた。

- **行の操作の関数ではなく、利用者が打つ受け口で断る。** `end_row` は承認の回答の処理からも呼ばれ、レーンの外のスプリントでは何も書かずに続けるのが正しい。根本原因は「行が見つからない」を成功として返す受け口にある（MVV の Value 7）
- **行の探索はコマンド 1 回につき 1 度だけにする。** 受け口で行を確かめてから今の `end_row` を呼ぶと、同じ行をもう一度探し、計画の DB の読み取りが増える。そのため、探し当てた行を受け取る `end_found_row` を切り出した。`end_row` の返りの型を変える案は、工程の内部の呼び出しと既存のテストまで直すことになるので採らなかった。`end_row` の `None` で断る案は、最後の行の正しい終わりまで断るので採らなかった
- **断りの文に正しい引数の形を書く。** 渡した値と、正しい値をどこで読めるかが分かれば、conductor がその場で打ち直せ、オーガナイザーや利用者の手が要らない（MVV の Value 1）

## 対象範囲

| 含む | 含まない |
| --- | --- |
| `ndf lanes row end`・`ndf lanes row resumed` の受け口 | 承認の回答の処理（`gate/answering.py`）が呼ぶ `end_row` の振る舞い |
| 断りの文と結果 JSON の形 | 引数の定義（変わらない） |

## 仕様

| 項目 | `ndf lanes row end` | `ndf lanes row resumed` |
| --- | --- | --- |
| 入力 | `sprint_id`（位置・必須）・`--outcome`（`completed`・`cancelled`） | `sprint_id`（位置・必須） |
| 成功 | `ok`・`metrics.next_row`（次に始める行。無ければ `null`） | `ok`・`metrics.seq` |
| 既に終わった行 | 何も書かずに `ok`（冪等） | — |
| どのレーンの行にも無い ID | `status: stopped`・`cause.kind: refused`・終了コード 1。`cause.detail` に渡した ID と正しい引数の形 | 同じ |

「どのレーンの行にも無い ID」には、ステートマシンが無い ID・行の名前・ステートマシンはあるがレーンの子でないスプリントの ID が当たる。断りは `model.Refused` を投げ、既存の変換（`command.stopped_refused`）が結果 JSON と終了コードにする。DB を読めない失敗は捕まえずに上げ、既存の変換に任せる。

```mermaid
graph TD
    E[ndf lanes row end] --> SR{sprint_row<br/>行がある?}
    SR -->|無い| REF[refused で断る<br/>何も書かない]
    SR -->|ある| EL[end_found_row]
    EL --> OK1[ok と次の行<br/>無ければ null]
    R[ndf lanes row resumed] --> RR{record_resumed<br/>の返り}
    RR -->|None| REF
    RR -->|事象の番号| OK2[ok と seq]
    G[承認の回答の処理] --> ER[end_row]
    ER --> SR2{sprint_row}
    SR2 -->|無い| N[None を返し<br/>何も書かずに続ける]
    SR2 -->|ある| EL
```

### 常に成り立つ条件

- 断ったときは、レーンのステートマシンにも計画のステートマシンにも事象を書かない
- どちらの受け口も、行をコマンド 1 回につき 1 度だけ探す
- 正しい ID での `row end`（行を終えて次の行を返す）と、既に終わった行への `row end`（何も書かずに `ok`）の振る舞いは変わらない
- 工程の内部から呼ぶ `end_row` は、レーンの外のスプリントでは例外を出さず、何も書かずに `None` を返す

## エラー処理

断りは上の表のとおり。手順書（`parallel.md`）は `row end` に `sprint_id` を渡す形だけを書いており、失敗の扱いはほかのコマンドの `stopped` と同じである。

## 運用

並列開発計画を使う利用先のどのリポジトリでも働く。誤った ID で `ok` を受けていた呼び出し側だけが変わる。

## テスト観点

| 観点 | テスト |
| --- | --- |
| どのレーンの行にも無い ID の `row end` が `stopped` と終了コード 1 を返し、`cause.detail` が渡した ID と「スプリントのステートマシンの ID」を含み、前後で事象の数が変わらない | `plugins/ndf/tests/progress/test_plan.py` |
| `row resumed` も同じ返りと事象 0 件になる | `test_plan.py` |
| ステートマシンはあるがレーンの子でないスプリントの ID も断る | `test_plan.py` |
| 実行中の行の `row end` が `ok` と次の行を返す。最後の行では `next_row: null` を返す。終わった行を CLI から打ち直すと何も書かずに `ok` | `test_plan.py`・`plugins/ndf/tests/progress/test_lane.py` |
| 承認の回答の処理が、レーンの外のスプリントを完了まで進めても例外にならず、レーンの事象を書かない | `plugins/ndf/tests/progress/gate/test_gate_answer.py` |

## 関連リンク

- Issue: https://github.com/devbasex/ai-plugins/issues/4558
- Pull Request: https://github.com/devbasex/ai-plugins/pull/5531
