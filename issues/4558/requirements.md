# ndf lanes row end: レーンの行が見つからない ID を渡したら失敗で返す（#4558）

元の Issue: https://github.com/devbasex/ai-plugins/issues/4558

## 何が起きたか

2026-11-26、並列開発計画 p9 のレーン lz2-ci で、レーンの conductor（レーンの開発を進める AI）が行 r4 のスプリントを終え、`ndf lanes row end --outcome completed p9-lz2-ci-r4` を打った。渡したのはレーンの行の名前で、コマンドが求めるスプリントのステートマシンの ID（`sprint:2cea9b46d998:p9-lz2-ci-r4-1bc7ddb9a95e`）ではなかった。

コマンドは成功（`ok`）と「スプリント p9-lz2-ci-r4 の行を完了にした」を返したが、何も書いていなかった。conductor は行を終えたと報告し、Claude Code の `/goal` コマンドで付けた終わりの条件を満たした扱いになり、行 r4 は実行中のまま残った。約 11 分後に「レーンが止まった」（`lane_stalled`）がオーガナイザー（計画全体を見て承認や回答を扱う AI）へ届くまで、誰も気づかなかった。

## 種類

不具合（コマンドの結果 JSON の約束では `ok` は成功を表す（[exit-codes.md](../../plugins/ndf/docs/contracts/exit-codes.md)）。`row end` の `ok` は、指定した行への操作が成功したことを示す。既に完了している行の再実行は成功とする（受け入れ条件 6）。行を特定できない場合は失敗を返すべきだが、今は `ok` を返しており、約束に反するため）

## 今の姿

`ndf lanes row end` は、スプリントを終えたレーンの conductor が、そのスプリントを持つレーンの行を完了か中止にするコマンドである。引数はスプリントのステートマシンの ID 1 つで、形は [commands.md](../../plugins/ndf/docs/contracts/commands.md) の `ndf lanes row end` の行が決めている。行を終えると、レーンのステートマシンに行の終わりを書き、計画へ「行が終わった」（`lane_row_ended`）を知らせ、次に始める行を返す。

**根本原因**: 行を終える処理は、対象の行が見つからない場合と、処理に成功して次の行が無い場合に、同じ値を返している。コマンドの受け口はこの 2 つを区別せず、どちらも成功として返している。

エンジニア向けの補足: 行を終える処理は `ndf.progress.lane.end_row`、受け口は `plugins/ndf/src/ndf/progress/plan/cli.py` の `_row_end`、同じ値は `None` である。`end_row` は行を更新する処理で、照会には使えない。スプリントの ID から行を探すだけの処理は `ndf.progress.lane.sprint_row` である。

同じ形は、回答の後の続きを記録する `ndf lanes row resumed` にもある。2026-12-07 に、存在しない ID で 2 つのコマンドを打って確かめた（NDF 11.3.3）。

```
$ ndf lanes row end --outcome completed p9-not-a-sprint-id
{"tool": "lanes", "status": "ok", "summary": "スプリント p9-not-a-sprint-id の行を完了にした", "items": [], "metrics": {"next_row": null}}
$ ndf lanes row resumed p9-not-a-sprint-id
{"tool": "lanes", "status": "ok", "summary": "スプリント p9-not-a-sprint-id の回答の後の next を記録した", "items": [], "metrics": {"seq": null}}
```

## 事象

`ndf lanes row end --outcome completed p9-lz2-ci-r4` が次を返し、終了コードは 0 だった。レーンのステートマシンには何も書かれず、`ndf lanes status` の行 r4 は実行中のままだった。

```
{"tool":"lanes","status":"ok","summary":"スプリント p9-lz2-ci-r4 の行を完了にした","items":[],"metrics":{"next_row":null}}
```

## 期待する結果

レーンの行が見つからない ID を渡したら失敗（`stopped`）で返り、何も書かなかったことと、渡すべき引数の形（スプリントのステートマシンの ID）が分かる。

## 再現手順

1. 並列開発計画のレーンの行を実行中にする
2. `ndf lanes row end --outcome completed <存在しない ID>` を打つ
3. 結果は `ok` で、`ndf lanes status` の行は実行中のまま

行が実行中でなくても、手順 2 だけで同じ結果になる（上の「今の姿」の確認）。

## 環境

NDF 11.0.39（Claude Code、Linux）で発生。NDF 11.3.3（Claude Code、Linux）で同じ形を確かめた。

## なぜ困るか

conductor は `ok` を見て行を終えたと判断し、`/goal` の条件を満たした扱いで止まる。行は実行中のまま残るので、同時実行数のスロットが空かず、起動待ちのレーンが始まらない。オーガナイザーが気づくのは「レーンが止まった」の知らせが届いてからで、この例では約 11 分、計画全体の進みが止まった。引数を取り違えるたびに同じことが起き、誤りに気づく手がかりが結果に何も残らない。

## 目的

- レーンの conductor が引数を取り違えたとき、その場で失敗と分かり、正しい ID で実行し直せるようにすることです（行が実行中のまま残って計画が止まる時間をなくすため）

## 対象範囲

含む:
- `ndf lanes row end` に、レーンの行が見つからない ID を渡したときの返し方
- `ndf lanes row resumed` に、レーンの行が見つからない ID を渡したときの返し方（同じ原因で同じ誤りが起きるため）

含まない:
- 計画の名前・レーン・行のキーで行を指す `ndf lanes row start`・`add`・`move`・`cancel`・`carry`（行が見つからなければ今も断っており、この Issue の形に当たらない）
- 行の名前を受けて ID に読み替える機能（引数の形を広げる変更で、この Issue の期待する結果は「失敗と分かる」ことに限るため）
- 工程の内部（承認の回答の処理。承認ゲートへの回答を受けて工程を進める処理）から行の終わりを書く呼び出しの振る舞い（レーンの外のスプリント（並列開発計画のレーンに属さずに動かしたスプリント）では何も書かないのが正しく、利用者が打つコマンドではないため）

## 前提

- 前提 1: 「レーンの行が見つからない」は、渡された ID のスプリントのステートマシンが無い場合と、ステートマシンはあってもどのレーンの行にも結び付いていない場合の両方を指す

## 受け入れ条件

- [ ] 1. `ndf lanes row end --outcome completed <どのレーンの行にも無い ID>` は、`status` が `stopped` の結果 JSON と 0 でない終了コードを返す
- [ ] 2. 条件 1 の結果の `summary` か `cause.detail` に、渡した ID と「スプリントのステートマシンの ID を渡す」ことが書かれている
- [ ] 3. 条件 1 の後、レーンのステートマシンと計画のステートマシンに事象が 1 件も増えていない
- [ ] 4. `ndf lanes row resumed <どのレーンの行にも無い ID>` は、条件 1〜3 と同じく `stopped`・渡した ID と正しい形の案内・事象 0 件で返る
- [ ] 5. 実行中の行のスプリントの ID を渡した `ndf lanes row end` は、今と同じく `ok` を返し、行を終えて次に始める行（無ければ `null`）を返す（退行しない）
- [ ] 6. 既に終わった行のスプリントの ID を渡した `ndf lanes row end` は、今と同じく何も書かずに `ok` を返す（冪等。退行しない）
- [ ] 7. 承認の回答の処理がレーンの外のスプリントで行の終わりを書こうとしたとき、今と同じく何も書かずに続く（退行しない）

## 影響

| 対象 | 影響 |
| --- | --- |
| 公開インタフェース | 変わる。`ndf lanes row end`・`ndf lanes row resumed` が、行の見つからない ID で `ok` の代わりに `stopped` を返す。正しい ID での返りは変わらない |
| 重さ | これまで、引数を取り違えた conductor が行を終えたと思い込み、行が実行中のまま残った。同時実行数のスロットが空かず、起動待ちのレーンが「レーンが止まった」の知らせまで始まらなかった。これまでの回避は、オーガナイザーが知らせを受けて正しい ID で実行し直すことだった。この変更の後は、取り違えた ID をコマンドが `stopped` で断るので、conductor がその場で正しい ID で打ち直せる |
| データ | 変わらない |
| 既存の振る舞い | 正しい ID での行の終わり・冪等な再実行・工程の内部からの呼び出しは変わらない |

## 用語

| 用語 | 意味 |
| --- | --- |
| レーン | 並列開発計画の下で、1 つの中継のラッパー（conductor の会話を動かし続けるプロセス）の中の conductor が進める開発の流れ。順に進める作業の単位を行と呼び、各行はスプリントか開発ループである |
| スプリントのステートマシン | スプリント 1 つの工程と状態を持つ記録。ID（`sprint:<…>`）で指す |
| レーンのステートマシン・計画のステートマシン | レーンの行の始まりと終わり、計画全体の進みを持つ記録。どちらも起きたこと（事象。行の終わりや計画への知らせ）を 1 件ずつ足して記録する。受け入れ条件 3 の「事象が増えていない」は、この記録に 1 件も足されていないことを指す |
| 承認の回答の処理 | 承認ゲートへの回答を受けて工程を進める NDF の処理。スプリントを完了まで進めると、行の終わりも書く |
| レーンの外のスプリント | 並列開発計画のレーンに属さずに動かしたスプリント。結び付くレーンの行が無い |
| 結果 JSON | NDF のコマンドが返す 1 行の JSON。`status` が `ok`・`gate`・`stopped` のどれか |
| オーガナイザー | 並列開発計画を見て、レーンの承認待ちを受けて回答を返す conductor の役割 |

## ドメインイベント

| # | イベント | 引き金 | 失敗したとき | 順序の前提 |
| --- | --- | --- | --- | --- |
| E1 | スプリントの最後の工程が終わった | conductor の `ndf progress next` | — | — |
| E2 | conductor が `ndf lanes row end` を打った | E1 の後の手順 | ID を取り違えると E3 が起きない。条件 1〜3 で失敗として返す | E1 |
| E3 | レーンの行が完了になり、計画へ行の終わりが知らされた | E2 | — | E2 |
| E4 | 次の行が起動された | 耐久ワークフローが E3 を読む | E3 が無いと起動されず、止まりの知らせまで待つ | E3 |

## 検証手段

| 項目 | 手段 |
| --- | --- |
| テスト | `uv run --frozen --project . --all-extras pytest plugins/ndf/tests/progress/test_plan.py::test_cli_row_end_and_resumed_refuse_an_id_without_a_lane_row plugins/ndf/tests/progress/test_plan.py::test_cli_row_start_resumed_end_by_sprint plugins/ndf/tests/progress/gate/test_gate_answer.py::test_the_sprint_completion_outside_a_lane_ends_no_lane_row -q -n 4`（条件 1〜7。条件 1〜4 は `test_cli_row_end_and_resumed_refuse_an_id_without_a_lane_row`、条件 5・6 は `test_cli_row_start_resumed_end_by_sprint`、条件 7 は `test_the_sprint_completion_outside_a_lane_ends_no_lane_row` が確かめる。テストの名前は実装計画の Task 1・2 で決めた。2026-12-07 に、条件 5・6 を足す `test_cli_row_start_resumed_end_by_sprint` と条件 7 のテストが `-k "row_end or row_resumed"` で選ばれないため、`-k` をやめて 2 つのファイルを丸ごと選ぶ形に改めた。同じ日に、丸ごと選ぶと条件と関係の無い既存のテスト関数まで 80 件選ばれるため、条件 1〜7 を確かめる 3 つのテストを `ファイル::テスト名` で指定する形に改めた） |
| 静的解析・型検査 | `bash scripts/check-lint.sh` |

## 起票者の推定

| # | 条件 | 推した出所 | この要求での扱い |
| --- | --- | --- | --- |
| S1 | 失敗の返し方を `stopped` にする（`start`・`resumed` の扱いは確かめていない） | 同じ CLI のほかのサブコマンドの返し方 | 受け入れ条件 1・4。`resumed` は同じ形を確かめたので含む。`start` は行を見つけられなければ今も断っているので含まない |

## リクエスト（原文）

> ## 事象
>
> `ndf lanes row end --outcome completed p9-lz2-ci-r4`（レーンの行の名前を渡した。引数はスプリントのステートマシンの ID `sprint:2cea9b46d998:p9-lz2-ci-r4-1bc7ddb9a95e`）が、`{"tool":"lanes","status":"ok","summary":"スプリント p9-lz2-ci-r4 の行を完了にした","items":[],"metrics":{"next_row":null}}` を返した。何も書かれず、レーン lz2-ci の行 r4 は実行中のまま残り、約 11 分後に「レーンが止まった」（`lane_stalled`）がオーガナイザーへ届いた。
>
> ## 期待する結果
>
> 該当する行が無い ID を渡したら、失敗（`stopped`）で返り、何も書かなかったことと正しい引数の形が分かる。

（書き手: 起票者、日付: 2026-11-26）
