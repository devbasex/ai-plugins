# ndf lanes row end・row resumed: レーンの行が見つからない ID を渡したら、何も書かずに失敗で返す（#4558）

これまで、`ndf lanes row end` と `ndf lanes row resumed` は、どのレーンの行にも無い ID を渡されても何も書かずに `ok` を返し、引数を取り違えた conductor が行を終えたと思い込んでいた（[要求仕様](requirements.md)）。この設計では、`row end` の受け口が行を探す関数（`sprint_row`）で行を 1 度だけ探し、見つからなければ断る。`row resumed` の受け口は、`record_resumed` が行の無いときだけ返す `None` を見て断る。どちらも何も書かずに `status: stopped`（`cause.kind: refused`、終了コード 1）で返す。行を探すのはコマンド 1 回につき 1 度だけである。工程の内部から行の終わりを書く `end_row` の返りと振る舞いは変えない。採らなかった形は決定の記録に、調べなかった理由は末尾の外部の調査にある。

この文書では、次の語をこの意味で使う。

| 語 | 意味 |
| --- | --- |
| レーン | 並列開発計画の下で、1 つの中継のラッパー（`ndf relay spawn` が起動し、conductor の会話を動かし続けるプロセス）の中の conductor（開発を進める AI）が進める開発の流れ |
| 行（レーンの行） | レーンが順に進める作業の単位。各行はスプリントか開発ループで、レーンのステートマシンに記録する。入力やファイルの 1 行のことではない |
| スプリントのステートマシンの ID | スプリント 1 つの工程と状態を持つ記録の ID（`sprint:<…>`）。行はこの ID でスプリントと結び付く |
| MVV の Value | このリポジトリの判断基準（プロジェクトの MVV。バージョン 11。本文は [.ndf/mvv.md](../../.ndf/mvv.md)）の Value の番号と文。決定の記録の「根拠」で引く |

## 今の姿

要求仕様書（[issue-4558-requirements.md](requirements.md)。要求の正本）が、行の名前を渡した `row end` が `ok` を返し、行が実行中のまま残った事象を示している。この文書は、見つからない ID をどこで断るかだけを書く。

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

- コマンドの受け口 `_row_end`・`_row_resumed`（[plan/cli.py](../../plugins/ndf/src/ndf/progress/plan/cli.py)）は、行の操作の関数（[lane/__init__.py](../../plugins/ndf/src/ndf/progress/lane/__init__.py) の `end_row`・`record_resumed`）を呼ぶ。返りが何であっても `ok` を返す
- `end_row` は、レーンの行が見つからないときも、行を終えて次に始める行が無いときも `None` を返す。受け口は 2 つを区別できない
- `record_resumed` は、行が見つからないときだけ `None` を返し、書いたときは事象の番号を返す
- **根本原因**: 受け口が「行が見つからない」を失敗として扱っていない。`end_row` は工程の内部（承認の回答の処理。[gate/answering.py](../../plugins/ndf/src/ndf/progress/gate/answering.py)）からも呼ばれ、レーンの外のスプリントでは何も書かずに続けるのが正しい（受け入れ条件 7）。そのため、この設計では、行の操作の関数ではなく利用者が打つ受け口で断る
- 同じ形の手本: 回答を記録する `ndf lanes answered`（`_cmd_answered`）がある。`record_answer` が `None` を返したら「スプリント … を持つレーンの行が無い」で断っている。行を探す関数 `lane.sprint_row` は、スプリントの ID からレーンの行を引き、見つからなければ `None` を返す

## 文脈と制約

- 正しい ID での `row end`（行を終えて次に始める行を返す）と、既に終わった行への `row end`（何も書かずに `ok`。冪等）は変えない（受け入れ条件 5・6）
- 工程の内部から呼ぶ `end_row` の振る舞いは変えない（受け入れ条件 7）
- 断ったときは、レーンのステートマシンにも計画のステートマシンにも事象を書かない（受け入れ条件 3）
- 結果 JSON の形と終了コードは、終了コードの表（[exit-codes.md](../../plugins/ndf/docs/contracts/exit-codes.md)）の `refused`（終了コード 1）に従う

## 解き方の全体像

この設計では、行をコマンド 1 回につき 1 度だけ引き、「行が無い」をその結果から断る。

```mermaid
graph TD
    E[ndf lanes row end] --> SR{sprint_row<br/>行がある?}
    SR -->|無い| REF[refused で断る<br/>何も書かない]
    SR -->|ある| EL[end_found_row<br/>引いた行を終える]
    EL --> OK1[ok と次の行<br/>無ければ null]
    R[ndf lanes row resumed] --> RR{record_resumed<br/>の返り}
    RR -->|None 行が無い<br/>何も書いていない| REF
    RR -->|事象の番号| OK2[ok と seq]
    G[承認の回答の処理] --> ER[end_row<br/>今のまま]
    ER --> SR2{sprint_row}
    SR2 -->|無い| N[None を返し<br/>何も書かずに続ける]
    SR2 -->|ある| EL
```

この設計では、次のようにする。

- `end_row` の中の「引いた行を終える」部分を `lane.end_found_row(conn, found, sprint_id, outcome, actor)` として切り出す。`end_row` は `sprint_row` で行を引き、無ければ `None`、あれば `end_found_row` を呼ぶ。`end_row` の返りと振る舞いは変わらない
- `row end` の受け口は、`sprint_row` で行を 1 度だけ引く。無ければ断り、あれば引いた行を `end_found_row` に渡す。そのため「行が無い」と「行を終えたが次に始める行が無い」（`next_row` が `null`）を区別でき、行を引き直さない
- `row resumed` の受け口は、今と同じく `record_resumed` を 1 回呼ぶ。`record_resumed` は行が無いときだけ、何も書かずに `None` を返すので、受け口はその返りを見て断る
- 断りの例外は、2 つの受け口が共有する関数 `_no_lane_row(sprint_id)` が作る。断りの文は、渡した ID と「スプリントのステートマシンの ID（`sprint:<…>`）を渡す」ことを含む
- `Refused` は、既存の変換（`command.stopped_refused`）で `status: stopped`・`cause.kind: refused`・終了コード 1 になる。どちらの受け口も、行が無いときは何も書いていないので、事象は増えない
- 工程の内部（承認の回答の処理）は今と同じく `end_row` を呼び、行が無ければ `None` を受けて何も書かずに続ける

## 入出力のコントラクト

| 項目 | `ndf lanes row end` | `ndf lanes row resumed` |
| --- | --- | --- |
| 入力 | `sprint_id`（位置・必須）・`--outcome`（`completed`・`cancelled`） | `sprint_id`（位置・必須） |
| 成功 | 今と同じ（`ok`・`metrics.next_row`） | 今と同じ（`ok`・`metrics.seq`） |
| 失敗の形（追加） | どのレーンの行にも無い ID: `status: stopped`・`cause.kind: refused`・終了コード 1。`cause.detail` に渡した ID と正しい引数の形 | 同じ |
| 互換性 | 誤った ID で `ok` を受けていた呼び出し側だけが変わる。正しい ID の呼び出し側は変わらない | 同じ |

引数の表（[commands.md](../../plugins/ndf/docs/contracts/commands.md)）は引数の定義から作られ、引数は変わらないので作り直す必要はない。

## 決定の記録

### 決定 1: 行を 1 度だけ引き、工程の内部の呼び出しを変えずに誤った ID を断るため、「行が無い」を行の操作の返りで区別し、コマンドの受け口で断る

- 質問: 行が見つからない ID を、行の操作の関数と受け口のどちらで断るか。断るために行を引き直さずに済むには、何を受け口へ返すか
- 選んだ案: 受け口で断る。`row end` の受け口は `sprint_row` で引いた行を、切り出した `end_found_row` へ渡す。`row resumed` の受け口は `record_resumed` の返りの `None` を見る。断りの例外は 2 つの受け口が共有する `_no_lane_row` が作る
- 理由: `end_row` はレーンの外のスプリントでも呼ばれ、何も書かずに続けることが正しい。行の操作の関数で断ると、その呼び出し側に例外の扱いを足すことになる。受け口で断れば、利用者が打つコマンドだけが変わる。`end_row` の返りは「行が無い」と「次に始める行が無い」がどちらも `None` なので、`row end` の受け口だけは、引いた行を渡せる関数を切り出して区別する。`record_resumed` の返りは今も 2 つを区別できるので、そのまま使う。どちらの受け口も行を 1 度だけ引き、今より読み取りは増えない
- 採らなかった案: 受け口が書く前に `sprint_row` で行を確かめ、続けて今の `end_row`・`record_resumed` を呼ぶ（行の操作の中で同じ行をもう一度引くので、正しい ID で打つたびに行の検索が 1 回増える。行の検索は、スプリントとレーンのステートマシン・計画・レーンの事象を読むので、計画の DB の読み取りがその分増える）
- 採らなかった案: `end_row` の返りを「行が無い」と「次の行」を分ける型に変える（返りの型が変わり、工程の内部の呼び出しと、`end_row` の返りを確かめる既存のテストも直すことになる）
- 採らなかった案: 受け口で `end_row` の返りの `None` を見て断る（`None` は次に始める行が無いときにも返るため、正しい ID の最後の行の終わりまで断ってしまう）
- 代償: 行の操作のモジュールの公開の関数が 1 つ増える（`end_found_row`）。2 つの受け口で「行が無い」の見分け方が違う（`row end` は引いた行、`row resumed` は返り）が、断りの文と例外は `_no_lane_row` の 1 か所に置く
- 根拠: Value 7・Value 11（MVV バージョン 11）。Value 7「不具合が根本原因から直される」の「不具合は、現象が出た場所ではなく根本原因の場所で直され」に当たる。根本原因は「行が見つからない」を成功として返す受け口にあるので、受け口で断る。Value 11「重複と冗長が無い」の「同じ規則・定数・処理は 1 か所にまとまり」に当たる。断りの文を 1 つの関数に置き、行の検索を重ねない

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
- 手順書が `row end` の失敗を想定しているか: レーンの conductor の手順（[parallel.md](../../plugins/ndf/skills/development-workflow/references/parallel.md)）は、`row end` に `sprint_id` を渡す形だけを書いている。失敗の扱いは他のコマンドの `stopped` と同じで、手順書を変えずに済む
- 同じファイルを触る別の変更: #5055 の設計が同じ [plan/cli.py](../../plugins/ndf/src/ndf/progress/plan/cli.py) の、レーンに行を足すコマンドの受け口と引数の定義を変える。同じファイルでも、変える関数は重ならない

## テスト設計

| 受け入れ条件 | どの振る舞いで縛るか | どう壊したら落ちるべきか |
| --- | --- | --- |
| 1 | どのレーンの行にも無い ID の `row end` が、`status: stopped` と終了コード 1 を返す | 受け口の確かめを外す・`ok` を返す |
| 2 | 条件 1 の `cause.detail` が渡した ID と「スプリントのステートマシンの ID」を含む | 断りの文から ID か正しい形の案内を落とす |
| 3 | 条件 1 の前後で、レーンと計画のステートマシンの事象の数が変わらない | 確かめより先に書く |
| 4 | どのレーンの行にも無い ID の `row resumed` が、条件 1〜3 と同じ返りと事象 0 件になる | `row resumed` の受け口にだけ確かめを付けない |
| 4 の前提 | ステートマシンはあるがレーンの子でないスプリントの ID も、条件 1 と同じく断る（要求仕様の前提 1） | ステートマシンの有無だけで判定する |
| 5 | 実行中の行のスプリントの ID の `row end` が `ok` と次の行（無ければ `null`）を返し、行が終わる。既存の `plugins/ndf/tests/progress/test_plan.py::test_cli_row_start_resumed_end_by_sprint`（CLI の成功と次の行）と `plugins/ndf/tests/progress/test_lane.py::test_sprint_end_completes_the_row_and_returns_the_next_row_of_the_same_lane`（行の終わりと次の行）が、後続の行（`r2`）がある行（`r1`）を終えたときの `ok` と次の行を確かめている。最後の行を終えたときの `ok` と `next_row: null` は、どちらの既存テストも確かめていない。そのため、既存の `test_cli_row_start_resumed_end_by_sprint` を、最後の行 `r2` を始めて `row end` で終えるところまで進め、`ok` と `next_row: null` を確かめる | `end_row` の返りの `None` で断る・`_row_end` が「次に始める行が無い」を「行が無い」と扱って断る・`end_found_row` が次の行を返さない |
| 6 | 既に終わった行のスプリントの ID の `row end` を CLI から打ち直すと、何も書かずに `ok` を返す。内部での打ち直しは既存の `test_sprint_end_completes_the_row_and_returns_the_next_row_of_the_same_lane` が確かめている。CLI からの打ち直しを、既存の `test_cli_row_start_resumed_end_by_sprint` の後ろに足して確かめる | 終わった行を見つからないと扱う |
| 7 | 承認の回答の処理（`gate.lane_env` を付けた工程。`lane_env` は [gate/answering.py](../../plugins/ndf/src/ndf/progress/gate/answering.py) の関数で、工程の外との接点（`run.Env`）に、スプリントの完了と同じトランザクションでレーンの行を終える口 `ended` を付ける。承認の回答の処理はこの `Env` で工程を進める）が、レーンの外のスプリントを完了まで進めても、例外にならず、レーンの事象を書かない。`end_row` を直接呼ぶ既存の `plugins/ndf/tests/progress/test_lane.py::test_sprint_outside_a_lane_has_no_row_to_end` では、承認の回答の処理を通した振る舞いを確かめられないため足す | `end_row` の中で断る・`end_found_row` を経路に挟んで断る |

## どこを変えるか

詳細設計はこのセクションに畳む。新設する関数 2（`end_found_row`・`_no_lane_row`）・シグネチャを変える関数 0 のため。

| ファイル | 変える中身 | 決定 |
| --- | --- | --- |
| `plugins/ndf/src/ndf/progress/lane/__init__.py` | `end_found_row(conn: sa.Connection, found: tuple[str, str, LaneRow], sprint_id: str, outcome: str, actor: str) -> Optional[dict[str, Any]]` を新設する。入力は `sprint_row` が返した（計画の ID, レーン, 行）と、今の `end_row` と同じ引数。中身は今の `end_row` の `found` の後ろの部分をそのまま移したもので、実行中の行なら終わりと計画への知らせを書き、次に始める行（無ければ `None`）を返す。既に終わった行なら書かずに同じ結果を返す。`end_row` は `sprint_row` が `None` なら `None`、あれば `end_found_row` の返りを返す。`end_row` のシグネチャと返りは変えない。`end_row` の説明（docstring）は、今「スプリントの終わりをレーンのステートマシンの行へ写す唯一の関数」と書いている。行へ写す処理を持つ関数が 1 つだけである性質は保ち、その関数が `end_found_row` になったと分かるように説明を直す | 1 |
| `plugins/ndf/src/ndf/progress/plan/cli.py` | `_no_lane_row(sprint_id: str) -> model.Refused` を新設する。入力は渡されたスプリントの ID。返りは投げる例外で、文は「スプリント <渡した ID> を持つレーンの行が無い。スプリントのステートマシンの ID（`sprint:<…>`。`ndf lanes status` の行の `sprint_id`）を渡す」 | 1、2 |
| `plugins/ndf/src/ndf/progress/plan/cli.py` | `_row_end`: これまでは、どの ID でも `lane.end_row` を呼んで `ok` を返していた。この設計では、`lane.sprint_row(conn, a.sprint_id)` で行を 1 度だけ引き、`None`（ステートマシンが無い ID・行の名前・レーンの子でないスプリントの ID）なら何も書かずに `raise _no_lane_row(a.sprint_id)` で断る。行があれば `lane.end_found_row` に渡し、今と同じく `ok` と `next_row`（無ければ `null`）を返す。既に終わった行も `sprint_row` が見つけるので、今と同じく何も書かずに `ok` を返す。`Refused` は `command.stopped_refused` が `status: stopped`・`cause.kind: refused`・終了コード 1 にする。DB を読めない失敗は捕まえずに上げ、今と同じ既存の変換に任せる | 1 |
| `plugins/ndf/src/ndf/progress/plan/cli.py` | `_row_resumed`: これまでは、行が無くても `seq` を `null` にして `ok` を返していた。この設計では、`lane.record_resumed` の返りが `None`（行が無く、何も書いていない）なら `raise _no_lane_row(a.sprint_id)` で断る。行があるときの返り（`ok`・`seq`）は今と同じ | 1 |
| `plugins/ndf/tests/progress/test_plan.py` | テスト設計の 1〜4 と 4 の前提。既存の `test_cli_row_by_sprint_does_not_read_the_plan`（不明な ID に `ok` を期待する、今の振る舞いを固定したテスト）を、新しい断りの確かめに置き換える。テスト設計の 5 の最後の行の終わり（`r2` を始めて終え、`ok` と `next_row: null`）と、6 の CLI からの打ち直しは、既存の `test_cli_row_start_resumed_end_by_sprint` の後ろに足す | — |
| `plugins/ndf/tests/progress/gate/test_gate_answer.py` | テスト設計の 7（`gate.lane_env` を付けた工程が、レーンの外のスプリントを完了まで進めても、例外にならずレーンの事象を書かない） | — |

テスト設計の 5 のうち、後続の行がある行の終わりは既存のテストが確かめているので、`test_lane.py` は変えない。

## 設計の結果

| 課題 | 扱い | 統合先 | 触るファイル |
| --- | --- | --- | --- |
| #4558 | 実装する | — | `plugins/ndf/src/ndf/progress/lane/__init__.py::end_row`、`plugins/ndf/src/ndf/progress/lane/__init__.py::end_found_row`、`plugins/ndf/src/ndf/progress/plan/cli.py::_row_end`、`plugins/ndf/src/ndf/progress/plan/cli.py::_row_resumed`、`plugins/ndf/src/ndf/progress/plan/cli.py::_no_lane_row`、`plugins/ndf/tests/progress/test_plan.py`、`plugins/ndf/tests/progress/gate/test_gate_answer.py` |

## 外部の調査

省く: 既存の形の延長（`ndf lanes answered` が行の見つからない ID を断る形と、既存の `refused` の返りを、行を終える・続けるコマンドにも使う）で、外部の判断を必要としない。
