# ndf progress の待ちの結果: 工程が incomplete で止まっても、欠けと次の手を結果 JSON で受け取れる（#5393）

元の Issue: https://github.com/devbasex/ai-plugins/issues/5393

## 何が起きたか

2026-11-24 から 2026-11-29 にかけて、AI が開発の工程を進める中で、同じ止まり方が少なくとも 4 回起きた。工程が「確かめの記録や材料に欠けがある」という停止理由（`incomplete`）で止まったとき、スプリントを進める AI（conductor）が待ちのコマンド（`ndf progress wait`・`ndf progress next`）を打つと、コマンドは結果 JSON を返さなかった。代わりに「結果の形の誤り」を出し、終了コード 2 で終わった。

| 日時（JST） | NDF のバージョン | 止まった工程とステップ | 報告 |
| --- | --- | --- | --- |
| 2026-11-24 | 11.0.26 | 工程「Pull Request」と、worker が「できなかった」と書いた工程（再現手順で必ず起きた） | 待ちと次の手の結果が壊れる報告（ https://github.com/devbasex/ai-plugins/issues/4336 ） |
| 2026-11-27 07:38〜07:48 | 11.0.43 | 工程「設計」の読み手役のステップ（2 つのスプリントで計 3 回） | 読み手役の止まりの報告（ https://github.com/devbasex/ai-plugins/issues/4592 ）と #4336 のコメント |
| 2026-11-27 | 11.0.4x | 実装のプランの受け入れ条件の確かめのステップ | #4592 のコメント |
| 2026-11-29 22:30 | 11.0.54 | 工程「設計」の文書を組み直すステップ | #4336 のコメント |

conductor は、停止理由と次の手（やり直す・終える・取り消す）を待ちの結果から受け取れなかった。そのたびに、履歴を見るコマンド（`ndf progress show`）の記録や、worker の会話の記録を読んで状態を確かめ、手でやり直した。

同じ形の報告（ https://github.com/devbasex/ai-plugins/issues/4857 ）は、2026-12-01 のコミット 5da3ab4b8 で直され、v11.2.1（2026-12-02）で出た。この要求仕様書は、2 つの Issue が求めたことのうち、その直しで満たしたことを今のバージョンで確かめ、まだ確かめていない経路（利用者が打つ `ndf progress wait`・`next`・`show` のコマンドの結果と、実装のプランの受け入れ条件の確かめ）を同じ約束に揃えるためのものである。

## 種類

不具合（結果 JSON のコントラクトは、停止理由が `incomplete` のときに欠けの一覧を必須と既に約束しており、その約束に戻すため）

## 今の姿

**結果 JSON のコントラクトは、停止理由が `incomplete` なら欠け（`gaps`）を 1 件以上持つことを求める。** コントラクトは `plugins/ndf/contracts/schemas/result.schema.json` の `allOf/2` にある。欠けは「出すはずだったのに出せなかった材料・記録」を、種類・名前・理由で書いたものである。conductor は欠けを読んで、何が足りずに止まったかを知る。

**11.2.0 までは、工程の失敗の記録が欠けを持たなかった。これが根本原因である。** ステップの結果には欠けがあった。しかし、工程を失敗にする記録（イベント）は停止理由と説明だけを持っていた。待ちのコマンドはこの記録から結果を組み直すので、`incomplete` なのに欠けの無い結果になり、形の検査で落ちた（#4336 の「原因」と #4857 の「原因の見立て」）。停止理由が `incomplete` 以外の失敗は欠けを求められないので、同じ経路でも壊れなかった。

**11.2.1 からは、失敗の記録に欠けを載せ、待ちの結果へ返している。** 確かめた今のコード（11.3.5 の main）は次のとおりである。

- 工程を失敗にする記録に、ステップが返した欠けを載せる（`plugins/ndf/src/ndf/progress/run.py` の `_failed_with` と `_step_draft`）。この記録は `ndf progress show` の履歴にも出る
- 待ちの結果を作るとき、欠けがあればそれを返し、無ければ止まったステップの名前と理由から欠けを 1 件補う（`plugins/ndf/src/ndf/progress/run_failed.py` の `failed_gaps`）。欠けを持たない古い記録も同じ規則で補う
- プランの停止結果も、最後のステップの欠けを引き継ぎ、無ければ 1 件補う（`plugins/ndf/src/ndf/core/plan/runner.py` の `_stop_gaps`）。これは今の振る舞いの説明で、2026-11-23 のコミットから入っている（11.2.1 の直しより前から）
- 2026-12-07 に `pytest plugins/ndf/tests/progress/test_incomplete_report.py plugins/ndf/tests/core/plan/test_steps.py` を流し、29 件が通った
- ただし、`test_incomplete_report.py` のテストは、結果を組む内部の関数（`run._step_draft` と `run._failed_report`）を直に呼ぶ。`ndf progress wait`・`next`・`show` のコマンドを打って、その終了コードと標準出力を見たテストは無い。コマンドの経路で欠けが失われないかは、まだ確かめていない（受け入れ条件 1〜5・7 の注記）

**実装のプランの受け入れ条件の確かめのステップで止まったときの形の誤り（#4592 のコメント）が、今のバージョンで起きないかは確かめていない。**（未確認: 手元の使い捨てのリポジトリで再現しようとしたが、確かめのコマンド `ndf loop acceptance check` は取得元のリポジトリと Issue を読むため、ブランチ戦略と取得元の無いリポジトリでは precondition で止まり、`incomplete` の経路まで届かなかった。）確かめのコマンドを単独で打つと欠けを正しく返すことは、コメントの書き手が確かめている。

## イベント

11.0.26 で #4336 の再現手順を打ったとき（ https://github.com/devbasex/ai-plugins/issues/4336 ）。

```text
$ ndf progress wait <ID>
結果の形の誤り: (最上位): 'gaps' is a required property
（終了コード 2・標準出力は空）
```

11.0.43 で工程「設計」の読み手役のステップが止まったとき（ https://github.com/devbasex/ai-plugins/issues/4592 ）。

```text
結果の形の誤り: allOf/2/then/required（required）: 'gaps' is a required property
{"tool": "ndf", "status": "stopped", "summary": "結果 JSON の形が違う（1 件）・...", "cause": {"kind": "invalid", ...}}
```

どちらも、工程の行には `failed`（例: `ステップ pr が incomplete で止まった（欠け: Refs #3877, Refs #3908, Refs #4036）`）が正しく書かれていた。壊れていたのは、conductor が受け取る側の出力だけだった。

## 期待する結果

工程が `incomplete` で止まると、`ndf progress wait`・`ndf progress next` は停止理由 `incomplete` の結果 JSON を返し、欠けの一覧と次の手（やり直す・終える・取り消す）が読める。欠けの中身は `ndf progress show` の履歴にも残る。

## 再現手順

#4336 に書かれた手順（11.0.26 で必ず再現した）。

1. 使い捨てのリポジトリと状態の保存先で `ndf progress new <名前> --mode standard --issues 3877 3908 4036` を打つ
2. 作業の結果ファイルに `ndf contracts emit --tool worker --status stopped --cause work_stopped "<理由>"` を書く worker で、`ndf progress next` を打つ。ここで worker は、工程のステップとして `ndf progress next` が起動する、作業を 1 つ行って作業の結果ファイルを書く AI である（プランのステップではない）
3. `ndf progress wait <ID>` を打つ。終了コード 2 で、標準出力は空、標準エラーに形の誤りの 1 行が出る。もう一度 `ndf progress next <ID>` を打っても同じになる

## 環境

- 起きたバージョン: NDF 11.0.26・11.0.43・11.0.54（Claude Code、Linux）。11.0.24 の同じ関数も同じ形だった
- 直したバージョン: 11.2.1（#4857）
- 確かめたバージョン: 11.3.5 の main（コミット 7c143e01e）。テストでだけ確かめ、手順 1〜3 は打っていない

## なぜ困るか

**conductor が停止理由と次の手を読めないと、工程が人の手を待つ。** NDF は、止まった工程を AI が自分で読んで続けることを前提に組まれている。待ちの結果が壊れると、conductor は「誤りで止まった」としか分からず、何が欠けているか、やり直してよいかを決められない。

- 工程のプランの worker は 11.0.26 から実際に起動するようになり、`incomplete` の止まりは普通に起きる。そのたびに、conductor は履歴や会話の記録を手で読んでやり直していた
- 並列開発計画は、各レーンが動いているかを `ndf progress wait --timeout 0` の結果 JSON で見分ける。JSON が無いと見分けが `unknown` になり、何もしていない conductor や止まったレーンを知らせられない（#4336 の「影響」）

## 目的

- 工程が `incomplete` で止まっても、conductor が待ちの結果だけで、停止理由・欠けの中身・次の手を受け取り、人の手を待たずに続けられるようにする（#4336 が根拠に挙げた MVV バージョン 11 の考え。停止理由と次の手を AI が読めないと、工程が人の手を待つ）
- 工程の止まり方がどの経路（工程のステップ・プランのステップ）を通っても、同じ形の結果になるようにする（経路ごとに形が違うと、同じ止まりの報告が経路を変えて繰り返されるため）

## 対象範囲

含む:
- 停止理由 `incomplete` で止まった工程の、`ndf progress wait`・`ndf progress next` の結果と、`ndf progress show` の履歴
- 欠けを持たない古い失敗の記録（11.2.0 までに書かれた記録）を読んだときの結果
- 実装のプランの受け入れ条件の確かめのステップが `incomplete` で止まったときの、プランの停止結果と工程の待ちの結果

含まない:
- 停止理由が `incomplete` 以外の結果の形（結果 JSON のコントラクトが欠けを求めず、報告も無いため）
- 読み手役や受け入れ条件の確かめが、なぜ `incomplete` で止まったか（止まること自体は正しい振る舞いで、止まった後の結果の形だけを扱うため）
- 結果 JSON のコントラクト（`result.schema.json`）の変更（コントラクトは正しく、それに合わない結果を直すため）

## 受け入れ条件

- [ ] 1. 工程のステップが停止理由 `incomplete` と欠け 2 件を返して止まると、`ndf progress wait` は停止理由 `incomplete` の結果 JSON を 1 行返し、その結果は結果 JSON のコントラクトの検査を通り、欠けの一覧にその 2 件が載る
      この条件はまだ確かめていない（2026-12-08 のレビューで変更。2026-12-07 の時点では、下のテストで確かめたとして「新しく実装するものは無い」と書いていた）。今のテスト（`plugins/ndf/tests/progress/test_incomplete_report.py` の `test_incomplete_with_gaps_carries_them`）は、2026-12-07 に 11.3.5 の main で通った。ただし、このテストは結果を組む内部の関数を直に呼び、欠けは 1 件で、`ndf progress wait` のコマンドの標準出力も見ていない。確かめたのは、内部の関数が組んだ結果がコントラクトの検査を通り、欠け 1 件を運ぶことだけである。この要求の作業で、欠け 2 件で止まった工程に `ndf progress wait` を打ち、標準出力の 1 行を検査するテストを足して確かめる
- [ ] 2. 1 と同じ止まりで `ndf progress next` も同じ結果を返し、次の手にやり直す（`retry`）・終える（`finish`）・取り消す（`cancel`）の 3 つが載る
      この条件はまだ確かめていない。コードを読む限り 11.2.1 の直しで満たしているが、`next` のコマンドを通して縛るテストが無い。この要求の作業でテストを足して確かめる
- [ ] 3. 欠けを書かずに `incomplete` で止まったステップ（worker が「できなかった」と書いた場合を含む）でも、待ちと次の手の結果はコントラクトの検査を通り、欠けの一覧に止まったステップの名前と理由の欠けが 1 件載る
      この条件はまだ確かめていない（2026-12-08 のレビューで変更。2026-12-07 の時点では、下のテストで確かめたとして「新しく実装するものは無い」と書いていた）。今のテスト（`plugins/ndf/tests/progress/test_incomplete_report.py` の `test_incomplete_without_gaps_gets_one_gap_for_the_stopped_step`）は、2026-12-07 に 11.3.5 の main で通った。ただし、このテストは結果を組む内部の関数を直に呼ぶだけで、`ndf progress wait`・`next` のコマンドの結果を見ていない。確かめたのは、内部の関数が組んだ結果がコントラクトの検査を通り、止まったステップの名前と理由の欠け 1 件を持つことだけである。この要求の作業で、`wait` と `next` のコマンドの結果を検査するテストを足して確かめる
- [ ] 4. `ndf progress show` の履歴の、工程を失敗にした記録に、ステップが返した欠けが載る
      この条件はまだ確かめていない。コードを読む限り 11.2.1 の直しで満たしているが、`show` の履歴を縛るテストが無い。この要求の作業でテストを足して確かめる
- [ ] 5. 欠けを持たない古い失敗の記録を読んでも、`ndf progress wait`・`next`・`show` は終了コード 2 で終わらず、3 と同じ 1 件の欠けを補った結果を返す
      この条件はまだ確かめていない（2026-12-08 のレビューで変更。2026-12-07 の時点では、下のテストで確かめたとして「新しく実装するものは無い」と書いていた）。今のテスト（`plugins/ndf/tests/progress/test_incomplete_report.py` の `test_an_old_event_without_gaps_is_filled_the_same_way`）は、2026-12-07 に 11.3.5 の main で通った。ただし、このテストは結果を組む内部の関数に古い記録の中身を直に渡すだけで、`ndf progress wait`・`next`・`show` のコマンドの終了コードと結果を見ていない。確かめたのは、内部の関数が欠け 1 件を補うことだけである。また、`ndf progress show` はこれまで、保存した記録をそのまま履歴に出していて、補った欠けを返していなかった（2026-12-08 のレビューで判明）。この要求の作業で、`show` の履歴の工程を失敗にした記録にも、補った欠けを載せる。そのうえで、欠けを持たない古い失敗の記録を置いた工程に 3 つのコマンドを打ち、終了コードと結果を検査するテストを足して確かめる
- [ ] 6. 実装のプランの受け入れ条件の確かめのステップ（`ndf loop acceptance check`）が、確認の記録の無い条件があるために `incomplete` で止まると、プランの停止結果と工程の `ndf progress wait` の結果の両方がコントラクトの検査を通り、欠けの一覧に記録の無い条件が 1 件ずつ載る
      この条件はまだ確かめていない（「今の姿」の未確認）。この要求の作業でテストを足して確かめる
- [ ] 7. 停止理由が `incomplete` でない失敗（例: `mvv_unresolved`）の結果には、欠けの一覧が載らない（退行しない）
      この条件はまだ確かめていない（2026-12-08 のレビューで変更。2026-12-07 の時点では、下のテストで確かめたとして「新しく実装するものは無い」と書いていた）。今のテスト（`plugins/ndf/tests/progress/test_incomplete_report.py` の `test_other_kinds_do_not_get_gaps`）は、2026-12-07 に 11.3.5 の main で通った。ただし、このテストは結果を組む内部の関数を直に呼ぶだけで、コマンドの結果を見ていない。確かめたのは、内部の関数が `incomplete` 以外の結果に欠けを足さないことだけである。この要求の作業で、`incomplete` 以外で止まった工程に `ndf progress wait` を打ち、結果に欠けの一覧が無いことを検査するテストを足して確かめる

## 影響

| 対象 | 影響 |
| --- | --- |
| 公開インタフェース | 変わらない（結果 JSON のコントラクトは今の形のまま。それに合う結果を返す） |
| 深刻度（これまで） | 11.2.0 までは、`incomplete` で止まるたびに conductor が理由と次の手を読めず、履歴と会話の記録を手で読んでやり直す必要があった。並列開発計画では、レーンが動いているかを見分けられなかった。回避の手段は `ndf progress show` を読んで `ndf progress retry` を打つこと |
| データ | 工程の失敗の記録に欠けの一覧が載る（11.2.1 から。記録の形の変更と移行は無い） |
| 既存の振る舞い | 停止理由 `incomplete` で止まった工程とプランの結果は、11.2.1 で変わった。この要求の作業では、`ndf progress show` の履歴の、工程を失敗にした記録に、欠けの一覧が載るようになる（受け入れ条件 4・5。古い記録には補った欠けが載る）。ほかに新しく変わりうるのは、コマンドを通したテストか受け入れ条件 6 のテストが落ちた経路の結果だけである。テストが通れば、ほかは何も変わらない。テストが落ちたときは、欠けが途中で失われている経路を直すので、その経路で止まったときの結果に欠けが載るようになる（今はその結果が形の誤りになる） |

## 用語

| 用語 | 意味 |
| --- | --- |
| conductor | スプリント（まとめて進める Issue の組）を、設計・実装・レビューなどの工程の順に進める AI。待ちのコマンドの結果を読んで、次に何をするかを選ぶ |
| レーン | 同じマシンで並べて進める作業の単位。レーンごとに conductor が 1 つ動く |
| MVV | このリポジトリで AI と人が判断するときの基準（Mission・Vision・Value）。「Value <番号>」は Value の項目の番号である |
| devbase | NDF の開発に使っているコンテナの開発環境。`/work` の下がコンテナの再起動の後も残る |
| 欠け | 結果 JSON の `gaps` の 1 件。出すはずだったのに出せなかった材料・記録を、種類・名前・理由で書く |
| 停止理由 | 結果 JSON の `cause`。止まった原因の種類と説明 |
| 結果 JSON | NDF のコマンドが返す 1 行の JSON。`status` と終了コードで読む |
| 工程 | `ndf progress` が順に進める開発の段階（設計・実装・Pull Request・コードレビューなど） |
| 工程のステップ | プランを持たない工程（ステップの列を持つプランの JSON を流さず、スクリプト・Skill・worker を直に流す工程。工程「Pull Request」など）の、その工程そのものの処理。受け入れ条件 1・2 の「工程のステップ」はこの意味で、プランのステップとは別である |
| プラン | 工程の手順をステップの列として持つ JSON |
| ステップ | プランの `steps` の 1 要素 |

## ドメインイベント

| # | イベント | 引き金 | 失敗したとき | 順序の前提 |
| --- | --- | --- | --- | --- |
| E1 | ステップが `incomplete` と欠けを返した | ステップのコマンドか worker の結果 | 欠けを書かずに返した（受け入れ条件 3 で補う） | — |
| E2 | プランが止まり、停止結果を書いた | E1 | 停止結果がコントラクトに合わない（受け入れ条件 6） | E1 |
| E3 | 工程を失敗にする記録を書いた | 工程の進行が E2 の停止結果を読んだ | 欠けを写さない（11.2.0 までの根本原因。受け入れ条件 4） | E2 |
| E4 | conductor が待ちの結果を受け取った | conductor が `ndf progress wait`・`next` を打った | 結果がコントラクトの検査で落ち、終了コード 2 になる（受け入れ条件 1・2・5） | E3 |
| E5 | conductor が次の手を選んだ | E4 の結果の次の手 | — | E4 |

## 検証手段

| 項目 | 手段 |
| --- | --- |
| テスト | `uv run --frozen --project . --all-extras pytest plugins/ndf/tests/progress/test_incomplete_report.py plugins/ndf/tests/core/plan -q -n 4` |
| 静的解析・型検査 | `bash scripts/check-lint.sh` |
| 手動確認 | リリース後に、使い捨てのリポジトリと状態の保存先で「再現手順」の 1〜3 を打ち、`ndf progress wait` が停止理由 `incomplete` の結果 JSON を返し、欠けの一覧が載ることを conductor が見る |

## 起票者の推定

| # | 条件 | 推した出所 | この要求での扱い |
| --- | --- | --- | --- |
| S1 | 直す場所は `run.py` の 2 か所で足りる | #4336 の「起票者の推定」（11.0.26 のコードを読んだ結果） | 採らない（直す場所は設計が決める。#4857 の直しは `run.py` と `run_failed.py` に分けて入った） |
| S2 | 欠けの中身を `ndf progress show` の履歴にも残す | #4592 の「求めること」 | 受け入れ条件 4 |
| S3 | 欠けの無い古い記録は、ステップの名前と説明から 1 件補う | #4336 の「直し方の案」の 2 | 受け入れ条件 5 |
| S4 | 実装のプランの受け入れ条件の確かめのステップでも同じ形になる | #4592 のコメント | 受け入れ条件 6 |

## リクエスト（原文）

2 つの Issue は、どちらも開発の工程を進めていた AI が、見つけた不具合を範囲外として起票したものである。利用者の指示の原文は含まない。

<details>
<summary>#4336 の題・本文・コメント（ https://github.com/devbasex/ai-plugins/issues/4336 ）</summary>

題:

> ndf progress: 工程が incomplete で止まると wait・next が gaps の無い結果で「結果の形の誤り」になり、結果 JSON を返さない

本文:

> ## 現象
>
> `ndf progress` の工程が停止理由 `incomplete` で失敗すると、その後の `ndf progress wait`・`ndf progress next` が結果 JSON を 1 行も返さず、終了コード 2 と次の 1 行だけで終わる。
>
> ```text
> 結果の形の誤り: (最上位): 'gaps' is a required property
> ```
>
> 工程の行には `failed`（例: `ステップ pr が incomplete で止まった（欠け: Refs #3877, Refs #3908, Refs #4036）`）が正しく書かれている。conductor が受け取る側の出力だけが壊れる。
>
> ## 期待する結果
>
> `ndf progress wait`・`next` が `stopped`（`incomplete`）の結果 JSON を返し、`gaps` にプランの停止結果の欠けが載る。`routes`（`retry`・`finish`・`cancel`）も読める。
>
> ## 再現手順
>
> 1. 使い捨てのリポジトリと状態ディレクトリで `ndf progress new <名前> --mode standard --issues 3877 3908 4036` を打つ
> 2. 作業の結果ファイルに `ndf contracts emit --tool worker --status stopped --cause work_stopped "<理由>"` を書く worker（できなかったときの手順書どおりの形）で、`ndf progress next` を打つ
> 3. `ndf progress wait <ID>` を打つ。終了コード 2・標準出力は空・標準エラーに上の 1 行が出る。もう一度 `ndf progress next <ID>` を打っても同じになる
>
> 必ず再現した（2 通り: worker が「できなかった」と書いたとき、工程「Pull Request」の PR の本文に `Refs` が欠けたとき）。
>
> ## 環境
>
> NDF 11.0.26（取得元の main から隔離した設定ディレクトリへ導入）、Claude Code の無い Linux の端末で確かめた。`ndf--v11.0.24` の同じ関数も同じ形なので、11.0.26 で入った不具合ではない。
>
> ## 影響
>
> - 工程のプランの worker は 11.0.26（#3908）で初めて実際に起動するようになり、`incomplete` で止まる工程が普通に起きる。そのたびに conductor は理由と次の手（`routes`）を読めない
> - 並列の計画の生死の判定は `ndf progress wait --timeout 0` の結果 JSON を読む。JSON が無いと判定が `unknown` になり、何もしていない conductor（#4036 の `idle_conductor`）も止まり（`ended`）も知らせない
>
> ## 原因
>
> `plugins/ndf/src/ndf/progress/run.py` の `_failed_report` が `result.stopped(TOOL, kind, …)` に `gaps` を渡さない。結果のスキーマ（`plugins/ndf/contracts/schemas/result.schema.json`）は、`cause.kind` が `incomplete` なら `gaps` が必須と決めている。欠けは `_step_draft` が `failed` の記録を作る時点の `res.report["gaps"]` にあるが、記録の payload に残していない。
>
> ## 直し方の案
>
> 1. `_step_draft` の停止の分岐で、`res.report` の `gaps` を `failed` の payload に残す
> 2. `_failed_report` が `incomplete` のとき、payload の `gaps` を結果へ載せる。`gaps` の無い古い記録は、ステップの名前と `detail` から 1 件を補う（`core/plan/runner.py` の `_stop_gaps` と同じ形）
> 3. `incomplete` の工程の `wait`・`next` の出力が結果のスキーマに合うテストを足す
>
> ## 起票者の推定
>
> - 直す場所は `run.py` の 2 か所で足りる（推した出所: 11.0.26 のコードを読んだ結果）
>
> ## 由来
>
> PR #4325（スプリント p9-lsplit-r2、#3877 #3908 #4036）のリリース後テストで見つけた。#3908 の受け入れ条件（差し込みが決まること・始める前に止まること・取り場所を示すこと）に入らないため範囲外とした。根拠: MVV バージョン 11（止まった理由と次の手を AI が読めないと、工程が人の手を待つ）。

（書き手: 起票者、日付: 2026-11-24 08:05 JST）

コメント 1:

> 由来: issue #2912（PR #4583 の設計の工程）。2026-11-27 07:38 JST に design-reading が incomplete（欠け 2 件）で止まり、NDF 11.0.43 の ndf progress next / wait が同じ「'gaps' is a required property」で exit 2 になった。ndf progress retry で続行した。

（書き手: 起票者、日付: 2026-11-27 07:39 JST）

コメント 2:

> 再発（2026-11-29 22:30 JST、NDF 11.0.54）: スプリント `sprint:2cea9b46d998:p9-lphase-r2-db4502bb5341` の工程「設計」のステップ rebuild が incomplete（gaps 2 件）で止まり、`ndf progress wait` が「allOf/2/then/required: 'gaps' is a required property」で終了コード 2 になった。プランの結果（state-dir の results/run-*.json）には gaps がある。工程の失敗の記録（progress show の history）は正しく書かれていたので、conductor は show で状態を読んで続けた。

（書き手: 起票者、日付: 2026-11-29 22:32 JST）

</details>

<details>
<summary>#4592 の題・本文・コメント（ https://github.com/devbasex/ai-plugins/issues/4592 ）</summary>

題:

> 読み手役が incomplete で止まると ndf progress wait が gaps の無い結果を返し、形の誤りになる

本文:

> ## 起きたこと
>
> 工程「設計」の読み手役のステップ（`design-reading`）が `incomplete`（確かめの記録か直したものに欠けがある）で止まると、`ndf progress wait` が結果 JSON の契約を満たさない形で返す。
>
> ```
> 結果の形の誤り: allOf/2/then/required（required）: 'gaps' is a required property
> {"tool": "ndf", "status": "stopped", "summary": "結果 JSON の形が違う（1 件）・...", "cause": {"kind": "invalid", ...}}
> ```
>
> 終了コードは 2 で、欠けの中身（どの確かめの記録が無いか）が conductor に届かない。conductor は `ndf progress show` の履歴（`cause.detail` の「欠けが N 件ある」）までしか読めず、中身は読み手役の worker の会話記録を読まないと分からなかった。
>
> - 起きた場所: 計画 p9 のレーン lflow、#4580 のスプリント（`sprint:2cea9b46d998:p9-lflow-r1-be9bb2c08289`）。2026-11-27 07:39 JST と 07:48 JST の 2 回
> - NDF 11.0.43
>
> ## 求めること
>
> - `incomplete` で止まった工程を待ちが返すとき、`gaps` を結果に載せる（契約どおりの形にする）
> - 欠けの中身を `ndf progress show` の履歴の `payload` にも残す
>
> ## 範囲外とした理由
>
> #4580（開発の流れを設定で規定する）の設計工程の途中で見つけた。直す対象は `ndf progress wait` と読み手役の結果の受け渡しで、#4580 の受け入れ条件に含まれない。

（書き手: 起票者、日付: 2026-11-27 07:49 JST）

コメント 1:

> 同じ種類をプランの経路でも観測した（#1959 の単位 A3・A4、計画 p9 のレーン lmodel）。実装のプランの `acceptance` のステップが、受け入れ条件の記録が無いときに `incomplete` で返らず「結果 JSON の形が違う（'gaps' is a required property）」で止まる。`ndf loop acceptance check` を単独で打つと `gaps` を正しく返す。

（書き手: 起票者、日付: 2026-11-27 10:55 JST）

</details>
