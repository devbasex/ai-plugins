# プランのステップの打ち切り: 上限で打ち切ったら、ステップが起動した worker の claude -p も止まる（#5004）

元の Issue: https://github.com/devbasex/ai-plugins/issues/5004

## 何が起きたか

2026-11-30 の夜、並列開発の 1 つのレーンで、工程「実装」の作業「設定の項目の削除と移行」が、ステップの上限の 3600 秒で打ち切られた。打ち切りの後も、そのステップが起動した worker（作業をする AI。`claude -p` のプロセス）が生き残り、同じ作業場所で作業を続けた。

| 時刻（JST、2026-11-30） | 観測 |
| --- | --- |
| 21:59:49 | worker の `claude -p`（PID 3960349）が起動した |
| 22:59:47 ごろ | ステップ `work`（`ndf answer work`）が上限で打ち切られ（`interrupted`「3600 秒で打ち切った」）、工程「実装」が失敗になった |
| 22:59:50 | 打ち切られたはずの `claude -p` の子として、`ndf check` が起動した |
| 23:00:23 | `claude -p` は親を失い（PPID 1）、自分のセッションで動いていた（SID が自分の PID） |

conductor は、すぐにやり直すと 2 つの worker が同じ作業場所へ書くことになるため、残った worker が終わるのを手で待ってからやり直した。

## 種類

不具合（プランのステップは、上限を超えたら起動したプロセスを止めて `interrupted` で返すと約束している。起動した worker が止まらずに動き続けるのは、その約束に反するため）

## 今の姿

**プランのステップは、子を自分のプロセスの組で起動し、上限を超えたらその組を止めて `interrupted` で返す。** 処理は `plugins/ndf/src/ndf/core/plan/steps.py` の `run` にある。上限を超えると `process_group.stop_group` で組に SIGTERM を送り、猶予の後に SIGKILL を送る。やり直すときは、前の回の子の記録（`steps/<ステップ>.pid.json`）の組が残っていれば止めてから打つ（同じファイルの `ensure_previous_stopped`）。

**worker の `claude -p` は、ステップの組とは別のセッションで起動する。コードを読む限り、これが根本原因である（再現のテストでは確かめていない）。** 作業のステップ（`ndf answer work`）は、worker を `plugins/ndf/src/ndf/adapters/claude.py` の起動の処理で起動する。起動の選び方（`LaunchOptions`）の `new_group` は既定で真で、`claude -p` を新しいセッション（`start_new_session=True`）で起動する。worker の起動（`plugins/ndf/src/ndf/core/worker_outcome.py` の 182〜183 行目）は既定のまま使う。そのため、ステップの打ち切りが送る SIGTERM と SIGKILL は、ステップの組（`ndf answer work`）にだけ届き、別のセッションの `claude -p` には届かない。

- `ndf answer work` は SIGTERM を受けても `claude -p` を止めない。SIGTERM を受けたときの処理を置いているのは、hook・中継・プロセスの組の扱いなどのファイルだけで、作業のステップの経路には無い（2026-12-07 に `signal.SIGTERM` と `signal.signal(` をソースで探した結果）
- やり直しの前に前の子を止める処理も、記録にあるステップの組だけを止める。親を失った `claude -p` は記録に無いので、やり直しでも止まらない

起票者の推定（コードを読んだだけの見立て）を、2026-12-07 に 11.3.5 の main のコードで読み直し、同じ形が残っていることを確かめた。

## 事象

#5004 の報告（ https://github.com/devbasex/ai-plugins/issues/5004 ）。

コマンドの出力そのものは報告に残っていない。報告に書かれた観測は次のとおりである。

| 見たもの | 観測 |
| --- | --- |
| `ndf progress wait` | ステップ `work` が `interrupted`（「3600 秒で打ち切った」）で止まり、工程「実装」が失敗になった |
| `ps -o pid,ppid,sid,etime,args` | 打ち切りの後も、worker の `claude -p`（PID 3960349）が PPID 1・SID 3960349 で動いている |
| 打ち切りの 3 秒後 | その `claude -p` の子として `ndf check` が起動した |

## 期待する結果

打ち切りを報告した時点で、そのステップが起動した `claude -p` とその子は止まっている。

## 再現手順

1. 工程「実装」で、worker の作業がステップの上限を超える作業を流す
2. `ndf progress wait` が `interrupted`（`3600 秒で打ち切った`）を返す
3. `ps -o pid,ppid,sid,etime,args` で、その作業の `claude -p` を見る。PPID 1 で動いている

## 環境

NDF 11.0.61、Claude Code、Linux 7.0。今のコード（11.3.5 の main）も同じ起動の形である

## なぜ困るか

**打ち切った worker が動き続けると、やり直した worker と同じ作業場所へ書き、変更が混ざる。** 打ち切りの後にすぐやり直すと、どちらの worker がどの変更を書いたか分からなくなる。2026-11-30 は conductor が残った worker の終わりを手で待ってからやり直したが、待つ時間はレーンが進まない。

- 止まったはずの worker が、利用者のアカウントの token を使い続ける
- 打ち切りの結果を受けた conductor は、worker が止まったと読む。実際には動いているので、`ps` で調べない限り、混ざる危険に気づけない

## 目的

- ステップを上限で打ち切ったら、そのステップが起動したプロセスがすべて止まり、conductor が打ち切りの結果を受けてすぐにやり直せるようにする（MVV の Value 3「同じ手順は毎回同じ結果になる」。残った worker が書き足すと、やり直しの結果がそのたびに変わるため）
- 止まったはずの worker に token を使わせない

## 対象範囲

含む:
- プランのステップを上限で打ち切ったときに、そのステップが起動した worker の `claude -p` とその子を止めること
- やり直しの前に、前の回の打ち切りで残った worker を止めること

含まない:
- 上限の秒の長さ（作業が上限を超える理由は、作業の分け方の問題であるため）
- ステップの子が結果を書かずに消えたときの親の待ち（ https://github.com/devbasex/ai-plugins/issues/5164 で扱う）
- プランの外で起動した `claude`（hook の判定の子・中継など。ステップの打ち切りと関係しないため）

## 受け入れ条件

- [ ] 1. 前提: プランのステップが、自分とは別のセッションで動く子（`claude -p` の代わりの短いコマンド）を起動し、その子がさらに子を持つ。操作: ステップを上限で打ち切る。結果: `interrupted` の結果が返った時点で、その子と孫のプロセスが 1 つも残っていない
- [ ] 2. 作業のステップ（`ndf answer work`）が SIGTERM を受けると、起動した worker の `claude -p` とその子を止めてから終わる
- [ ] 3. 打ち切りの後に親が落ちるなどして worker が残っていた場合でも、同じステップをやり直す前に、前の回の worker が止まっている（2 つの worker が同じ作業場所で同時に動かない）
- [ ] 4. 打ち切りが止めるのは、そのステップが起動したプロセスだけで、ほかのステップやほかのレーンの `claude -p` は動き続ける
- [ ] 5. 上限の前に終わったステップは、今と同じく結果を読んで次へ進む（退行しない）

## 影響

| 対象 | 影響 |
| --- | --- |
| 公開インタフェース | 変わらない（打ち切りの結果は今と同じ `interrupted`） |
| 重さ | 打ち切りのたびに、残った worker が同じ作業場所へ書き続け、token も使い続ける。すぐやり直すと 2 つの worker の変更が混ざる。回避の手段は、`ps` で残った `claude -p` を探して止めるか、終わるのを待ってからやり直すこと |
| データ | 変わらない |
| 既存の振る舞い | ステップの打ち切りとやり直しの前に止める範囲が、ステップの組から、ステップが起動した worker まで広がる |

## 用語

| 用語 | 意味 |
| --- | --- |
| worker | 1 つの作業（調査・修正・検証・集計）を行うサブエージェント |
| プラン | 工程の手順をステップの列として持つ JSON |
| ステップ | プランの `steps` の 1 要素 |

## ドメインイベント

| # | イベント | 引き金 | 失敗したとき | 順序の前提 |
| --- | --- | --- | --- | --- |
| E1 | ステップが `ndf answer work` を起動した | プランの次のステップ | 起動できなければ precondition で止まる | — |
| E2 | `ndf answer work` が worker の `claude -p` を別のセッションで起動した | E1 | — | E1 |
| E3 | ステップが上限を超え、親がステップの組を止めた | 上限の秒 | 組の外の worker が残る（2026-11-30 の事象。受け入れ条件 1・2） | E2 |
| E4 | 親が `interrupted` を返した | E3 | — | E3 |
| E5 | conductor が同じステップをやり直した | `ndf progress retry` → `next` | 前の worker が残っていて 2 つが同時に動く（受け入れ条件 3） | E4 |

## 検証手段

| 項目 | 手段 |
| --- | --- |
| テスト | `uv run --frozen --project . --all-extras pytest plugins/ndf/tests/core/plan plugins/ndf/tests/process_group plugins/ndf/tests/core/test_worker_outcome.py -q -n 4`（`claude` の代わりに、別のセッションで子を持つ短いコマンドを起動する。上限は短い値にして実際の待ちを入れない） |
| 静的解析・型検査 | `bash scripts/check-lint.sh` |
| 手動確認 | リリース後に、上限を短くしたプランで worker のステップを打ち切り、`ps -o pid,ppid,sid,args` にその worker の `claude -p` が残らないことを conductor が見る |

## 起票者の推定

| # | 条件 | 推した出所 | この要求での扱い |
| --- | --- | --- | --- |
| S1 | 原因は、打ち切りがステップのプロセスの組だけを止め、別の組で起動した `claude` に届かないこと | #5004 の「起票者の推定」（`core/plan/steps.py` の `_launch` と `adapters/claude.py` の `new_group` を読んだ結果） | 今の姿の根本原因として採る（2026-12-07 にコードを読み直して同じ形を確かめた。再現のテストは設計の工程で書く） |
| S2 | やり直しの前に、残った worker も止める | #5004 の「再現手順」の後ろの「2 つの worker が同じ作業場所へ書く」 | 受け入れ条件 3 |

## リクエスト（原文）

開発の工程を進めていた AI が、見つけた不具合を範囲外として起票したものである。利用者の指示の原文は含まない。

<details>
<summary>#5004 の題・本文・コメント（ https://github.com/devbasex/ai-plugins/issues/5004 ）</summary>

題:

> プランのステップの打ち切り: 上限で interrupted にした後も worker の claude -p が残り、同じ作業場所で作業を続ける

本文:

> ## 事象
>
> プランの 1 ステップ `work`（`ndf answer work`）が上限の 3600 秒で `interrupted`（「3600 秒で打ち切った」）になった後も、その worker の `claude -p` が生き残り、同じ作業場所で作業を続けた。
>
> | 時刻（UTC、2026-11-30） | 観測 |
> | --- | --- |
> | 12:59:49 | worker の `claude -p`（PID 3960349）が起動 |
> | 約 13:59:47 | ステップが打ち切られ、工程「実装」が失敗になる |
> | 13:59:50 | その `claude -p` の子として `ndf check` が起動する |
> | 14:00:23 | `claude -p` は PPID 1 で生きている（SID は自分の PID） |
>
> ## 期待する結果
>
> 打ち切りを報告した時点で、そのステップが起動した `claude -p` とその子は止まっている。
>
> ## 再現手順
>
> 1. 工程「実装」で、worker の作業がステップの上限を超える単位を流す
> 2. `ndf progress wait` が `interrupted`（`3600 秒で打ち切った`）を返す
> 3. `ps -o pid,ppid,sid,etime,args` で、その単位の `claude -p` を見る
>
> 流し直し（`ndf progress retry` → `next`）をすぐ打つと、2 つの worker が同じ作業場所へ書く。今回は残った worker の終了を手で待ってから流し直した。
>
> ## 環境
>
> NDF 11.0.61、Claude Code、Linux 7.0
>
> ## 影響
>
> 打ち切られた単位を流し直す conductor が影響を受ける。作業場所の変更が混ざり、止まったはずの worker の token も消費され続ける。
>
> ## 起票者の推定
>
> - 原因は、打ち切りがステップのプロセスの組だけを止め、別の組で起動した `claude` に届かないこと（推した出所: `core/plan/steps.py` の `_launch` は `start_new_session=True` で起動し `process_group.stop_group` で止める。`adapters/claude.py` の `new_group` は既定で真。コードを読んだだけで、再現テストでは確かめていない）
>
> ## 由来
>
> issue #4882
>
> 計画 p9 のレーン lnolog で、工程「実装」の単位「設定の項目の削除と移行」が打ち切られたときに見つけた。#4882 の受け入れ条件（CHANGELOG をやめて GitHub Release で届ける）に含まれないため範囲外とした。根拠: Value 3「同じ手順は毎回同じ結果になる」・Value 7「不具合が根本原因から直される」（MVV バージョン 11）。

（書き手: 起票者、日付: 2026-11-30 23:01 JST）

</details>
