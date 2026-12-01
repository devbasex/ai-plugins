# レーンの見張りが、サブエージェントの完了を待っている conductor を「止まった」と誤って知らせる

元の Issue: https://github.com/devbasex/ai-plugins/issues/4635

## 何が起きたか

2026-11-27 14 時台（JST）、複数のレーンを同時に流す計画 p9 の 1 本（レーン lrounds）で、計画の見張り（`ndf lanes wait`）が「レーン lrounds が止まった」という知らせ（止まりのリクエスト request-141）を開いた。使っていた NDF は 11.0.45 だった。

実際には、そのレーンは止まっていなかった。レーンを動かす AI（conductor）は、バックグラウンドで起動したサブエージェント（supervisor）の完了を待っていた。画面の下端には `Waiting for 1 background agent to finish` と `waiting on 1 subagent` が出ていた。それでも見張りは「conductor が応答を終えてから 10 分、バックグラウンドの作業が無いまま動いていない」と判定していた。オーガナイザー（計画全体を見張る AI）が画面を読むまで、誤った知らせは開いたままだった。

この要求では、サブエージェントの完了を待っている間を止まりと判定しないようにすることを目指す。

## 種類

不具合（見張りの判定の約束では、走っているバックグラウンドの作業があれば止まりにしない。サブエージェントもその作業に数える約束になっている）

## 今の姿

これまで、計画の見張りは、レーンごとに「動いているか・正常に待っているか・止まったか」を 60 秒ごとに判定してきた。conductor が応答を終え、走っているバックグラウンドの作業が 0 件のまま 10 分を過ぎると、「何もしていない conductor」（`idle_conductor`）として止まりの知らせを開く。

判定の約束は、次の 2 か所にある。

- 判定の規則: [plugins/ndf/src/ndf/progress/lane/liveness.py](../plugins/ndf/src/ndf/progress/lane/liveness.py) の冒頭の規則 6（バックグラウンドの作業が無いまま閾値を過ぎたときだけ止まりにする）
- バックグラウンドの作業の数え方: [plugins/ndf/src/ndf/domains/relay/observe.py](../plugins/ndf/src/ndf/domains/relay/observe.py) の `conductor_activity`（シェルだけでなくサブエージェントも数え、確かめられない作業は走っているとみなす）

起票の本文は「見張りはシェルの作業だけを数え、サブエージェントを数えていない」と推していたが、調べた結果は違った。11.0.45 の時点で、既にサブエージェントを数える作りだった（`git show ndf--v11.0.45:plugins/ndf/src/ndf/domains/relay/observe.py` に `_others`・`_ended_subagent` がある）。

数えているのに 0 件になった原因として、最も筋の通るものは次のとおりである。これまで、サブエージェントの会話の記録の最後が「応答を終えた」形なら、見張りはそのサブエージェントを終わったものとして数から外してきた。ところが、supervisor のサブエージェントも、自分がバックグラウンドで起動した作業の完了を待つ間は、応答を終えて通知を待っていた。このため、待っているだけの supervisor が「終わった」と読まれていた。

ただし、2026-11-27 のレーン lrounds の会話の記録は手元で見つからず、この原因が当日に起きたことは確かめていない（未確認: 当日の supervisor の記録の最後が「応答を終えた」形だったか。もう 1 つの候補は、応答の終わりの hook が渡すバックグラウンドの作業の一覧に、そのサブエージェントが載っていなかったこと）。

### エンジニア向けの補足

- 終わったサブエージェントの見分け方は `_ended_subagent` で、サブエージェントの記録の最後の `assistant` の `stop_reason` が終わりを示し、未回答の `tool_use` が無ければ終わりとみなす
- この振る舞いは既存のテスト `test_4036_a_finished_subagent_is_left_out_and_moves_the_time`（[plugins/ndf/tests/domains/relay/test_relay_observe.py](../plugins/ndf/tests/domains/relay/test_relay_observe.py)）が固定している。2026-12-01 に `pytest plugins/ndf/tests/domains/relay/test_relay_observe.py plugins/ndf/tests/progress/test_plan_run_stall.py -k "4036 or subagent"` で 42 件が通ることを確かめた
- 閾値の 10 分は [plugins/ndf/contracts/limits/parallel-run.idle.json](../plugins/ndf/contracts/limits/parallel-run.idle.json) の 600 秒

## 事象

`ndf lanes status` が、サブエージェントを待っているレーンについて次の判定を返した（2026-11-27、レーン lrounds）。

```text
"liveness": {"kind": "idle_conductor", "reason": "conductor が応答を終えてから 10 分、バックグラウンドの作業が無いまま動いていない", "stall": true, "background": 0}
```

同じ時刻の conductor の画面の下端は `Waiting for 1 background agent to finish`・`waiting on 1 subagent` だった。`ndf lanes wait` は止まりのリクエスト request-141 を開いた。

## 期待する結果

conductor がバックグラウンドのサブエージェントの完了を待っている間は、止まりと判定せず、止まりの知らせも開かない。

## 再現手順

1. 計画のレーンで、conductor が supervisor をバックグラウンドのサブエージェントとして起動し、応答を終えて完了の通知を待つ
2. supervisor が、自分のバックグラウンドの作業（テストの待ちなど）を起動し、応答を終えて通知を待つ
3. そのまま 10 分を過ぎてから `ndf lanes status <計画>` を打つ

当日の記録が無いため、この手順での再現はまだ試していない。発生は 2026-11-27 の 1 回で、supervisor のフェーズは 10 分を超えるのがふつうである。

## 環境

- NDF 11.0.45（ラッパー経由の conductor）
- ランタイム: Claude Code
- OS: Linux（devbase のコンテナ）

## なぜ困るか

- supervisor のフェーズは 10 分を超えるのがふつうなので、フェーズごとに誤った止まりの知らせが出うる
- 誤った知らせは、オーガナイザーが画面を読んで誤りと分かるまで開いたままになり、本当に止まったレーンの知らせと見分けにくくなる

## 目的

- conductor がサブエージェントの完了を待っている間を、見張りが「止まった」と知らせないようにすることです
- 本当に止まったレーン（サブエージェントも終わり、何もしていない conductor）は、これまでどおり知らせ続けることです

## 対象範囲

含む:
- サブエージェントの完了を待っている conductor の、見張りの判定（`ndf lanes status` と `ndf lanes wait`）
- サブエージェントが自分のバックグラウンドの作業を待って応答を終えている場合

含まない:
- 止まりと判定するまでの時間（10 分）の変更
- 判定に迷ったときに、見張りが conductor の画面を読んで確かめる仕組み（「起票者の推定」の S2）
- シェルのバックグラウンドの作業の数え方の変更

## 受け入れ条件

- [ ] 1. 前提: conductor が応答を終え、バックグラウンドのサブエージェントを 1 つ待っている。そのサブエージェントは応答を終え、自分のバックグラウンドの作業の完了を待っている
      操作: 10 分を過ぎてから `ndf lanes status <計画>` を打つ
      結果: そのレーンの判定は止まり（`idle_conductor`）にならず、`background` は 1 以上になる
- [ ] 2. 条件 1 の状態で見張り（`ndf lanes wait`）が回っても、そのレーンの止まりのリクエストは開かない
- [ ] 3. サブエージェントが作業を終えて conductor へ結果を返し、走っているバックグラウンドの作業が 0 件のまま 10 分を過ぎたら、これまでと同じく止まり（`idle_conductor`）と判定する（退行しない）
      前提の確認: `pytest plugins/ndf/tests/progress/test_plan_run_stall.py -k subagent` の `test_a_conductor_idle_after_its_subagent_finished_is_a_stall` が通る（2026-12-01、NDF 11.0.61 のコード）
- [ ] 4. サブエージェントの記録が読めないときは、これまでと同じくそのサブエージェントを走っているものとして数え、止まりと判定しない（退行しない）
      前提の確認: `test_4036_a_subagent_that_cannot_be_read_or_runs_is_counted` が通る（2026-12-01）
- [ ] 5. 条件 1 の状態を再現するテストがあり、直す前のコードでは落ちる

## 影響

| 対象 | 影響 |
| --- | --- |
| 公開インタフェース | 変わらない（`ndf lanes status` と `ndf lanes wait` の出力の形は同じで、判定の結果だけが正しくなる） |
| 重さ | オーガナイザーが誤った止まりの知らせを受け、画面を読んで確かめる手間が出る。計画の進行そのものは止まらない。回避は、知らせを受けたら conductor の画面を読み、待っていればリクエストを閉じること |
| データ | 変わらない |
| 既存の振る舞い | サブエージェントを待つ conductor の判定が、止まり（`idle_conductor`）から動いている（`alive`）に変わる |

## ドメインイベント

| # | イベント | 引き金 | 失敗したとき | 順序の前提 |
| --- | --- | --- | --- | --- |
| E1 | conductor がサブエージェントをバックグラウンドで起動した | conductor のフェーズの開始 | 起動できなければ conductor が応答の中で失敗を扱う（この要求の外） | — |
| E2 | conductor が応答を終え、通知を待ち始めた | E1 の後の応答の終わり | — | E1 |
| E3 | サブエージェントが自分のバックグラウンドの作業を起動し、応答を終えて待ち始めた | サブエージェントの手順 | — | E1 |
| E4 | 見張りが conductor の活動を読み直した | 60 秒ごとの見回り | 記録が読めなければ走っているとみなす（受け入れ条件 4） | E2 |
| E5 | サブエージェントが作業を終え、conductor へ結果を返した | サブエージェントの作業の終わり | — | E3 |
| E6 | 見張りが止まりの知らせを開いた | E5 の後、作業 0 件のまま 10 分 | — | E5（E5 の前に E6 が起きるのがこの不具合） |

## 検証手段

| 項目 | 手段 |
| --- | --- |
| テスト | `uv run --frozen --project . --all-extras pytest plugins/ndf/tests/domains/relay/test_relay_observe.py plugins/ndf/tests/progress/test_plan_run_stall.py plugins/ndf/tests/progress/test_lane_liveness.py -q` |
| 静的解析・型検査 | リポジトリの CI の既定の検査 |
| 手動確認 | リリースの後、計画のレーンで supervisor のフェーズが 10 分を超えたとき、`ndf lanes status` の判定が `idle_conductor` にならず、止まりのリクエストが開かないことを、オーガナイザーが見る |

## リリース後の確認の計画

| 条件 | 経路を動かすバージョン | 確かめる時点 |
| --- | --- | --- |
| 2. サブエージェントを待つ間は止まりのリクエストが開かない | 配ったバージョン | このリリースの後 |

## 未決

| 項目 | 誰が決めるか | 期限 |
| --- | --- | --- |
| 2026-11-27 に background が 0 件になった原因が、「今の姿」の 2 つの候補のどちらか（両方か） | 設計の担当（根本原因として設計書に書く） | 設計承認ゲートまで |

## 起票者の推定

| # | 条件 | 推した出所 | この要求での扱い |
| --- | --- | --- | --- |
| S1 | 見張りはシェルの作業だけを数え、サブエージェントの待ちを数えていない（直し方は `background` にサブエージェントを数えること） | 元の Issue の「何が起きたか」と「期待する結果」の 1 つ目 | 採らない（11.0.45 で既に数えていた。「今の姿」）。止まりと判定しないことは受け入れ条件 1・2 |
| S2 | 判定できないときは、止まりのリクエストを開く前に、ラッパーの画面か記録でサブエージェントの有無を確かめる | 元の Issue の「期待する結果」の 2 つ目 | 含まない（画面を読む方法は解き方で、設計が決める。記録が読めないときに止まりにしないことは受け入れ条件 4） |
| S3 | supervisor のフェーズは 10 分を超えるのがふつうで、フェーズごとに誤った知らせが出うる | 元の Issue の「影響」 | 「なぜ困るか」の根拠 |

## リクエスト（原文）

<details>
<summary>元の Issue の本文</summary>

> ## 何が起きたか
>
> 計画 p9 のレーン lrounds で、`ndf lanes wait` が止まりのリクエスト（request-141、「レーン lrounds が止まった」）を開いた（2026-11-27 14:1x JST、NDF 11.0.45 のラッパー）。
>
> `ndf lanes status` の判定は次のとおりだった。
>
> ```text
> "liveness": {"kind": "idle_conductor", "reason": "conductor が応答を終えてから 10 分、バックグラウンドの作業が無いまま動いていない", "stall": true, "background": 0}
> ```
>
> 実際には止まっていなかった。conductor は `Agent` で起動した supervisor（`ndf:supervisor-waits`）の完了を待っていて、画面の下端は `Waiting for 1 background agent to finish`・`waiting on 1 subagent` を示していた。見張りは、バックグラウンドのシェルの作業だけを数え、サブエージェントの待ちを数えていない。
>
> ## 期待する結果
>
> - conductor がサブエージェントの完了を待っている間は、止まりと判定しない（`background` にサブエージェントを数える）
> - 判定できないときは、止まりのリクエストを開く前に、ラッパーの画面か記録でサブエージェントの有無を確かめる
>
> ## 影響
>
> オーガナイザーが画面を読んで誤判定と分かるまで、止まりのリクエストが開いたままになる。supervisor のフェーズは 10 分を超えるのがふつうなので、フェーズごとに誤った知らせが出うる。
>
> 見つけた場所: 計画 p9 のオーガナイザー

</details>

（書き手: 起票者（計画 p9 のオーガナイザーの AI）、日付: 2026-11-27。書き手が利用者でないため、利用者の指示の原文として扱わない）
