# 並列開発計画: 待機を出る手の予約・返送とキャッシュの確かめ・予約の引き継ぎ

## 概要

**待機レーンが待ちを終えて次のフェーズを始めるとき、耐久ワークフローは空きを予約してから、開いた質問への返送か続きの起動を 1 回だけ打つ。** 返送は、会話のキャッシュが生きているとラッパーが確かめたときだけ入力する。失効か不明なら、同じ予約のまま新しい会話の続きの起動で再開する。

例: 上限 6 のマシンで、計画 p9 のレーン B が設計承認ゲートの回答を待つ待機レーンである。オーガナイザーが `ndf lanes answer` で回答を記録すると、次の周で耐久ワークフローが B の待機を出る手を作る。起動の許可が待機レーンを除いた稼働中の数を 5 と数えれば通し、起動の排他の中で `standby_left` を書く。B の会話の最後の応答から 1 時間の寿命の内なら、`ndf relay answer --require-cache` で開いた質問へ回答を入力し、B は同じ会話で `ndf lanes row resumed --act <手のキー> --answered <リクエストのキー>` を打って設計の次へ進む。寿命を過ぎていれば、ラッパーは子を止めずに `cache-expired` を返し、耐久ワークフローは同じ予約のまま続きの起動を打つ。

待機レーンの判定・稼働中の数の数え方・起動の許可は [ndf-parallel-machine-plan-limit.md](ndf-parallel-machine-plan-limit.md) が持つ。この文書は、待機を出る手が許可を通った後の記録と打ち方を持つ。回答の記録と、待機レーンでない行への返送は [ndf-parallel-unattended-progress.md](ndf-parallel-unattended-progress.md) が持つ。

## 用語

「待機レーン」「稼働中のレーン」「フェーズ」「フェーズの待ち」「起動の許可」「起動の排他」の定義は用語集（[docs/glossary.md](../glossary.md)）の「NDF の並列開発計画（`ndf-parallel`）」が正である。この文書では次の語も使う。

| 語 | 意味 |
| --- | --- |
| 待機を出る手 | 待機レーンに対する、待ちの解けた後の起動し直し・回答の後の起動・開いた質問への返送・すべての待ちが解けた消えたレーンの起動し直し |
| 予約 | 待機を出る手が起動の排他の中で書く計画の事象 `standby_left`。予約から受領までは、そのレーンを稼働中と数える |
| 手のキー（`act`） | 待機を出る手を見分けるキー。回答の事象の番号か待ちの事象の番号を含み、同じ回答から作る手は同じキーになる |
| 受領 | レーンかラッパーが、覆った待ちのキーを受け取った記録（下の「受領と照合」） |
| 試行の ID（`attempt`） | `ndf relay answer` が回答の要求ごとに作る ID。要求と結果の両方に載る |

## 背景

承認を待つだけのレーンを同時実行の上限に数えないため（#5151）、待機レーンの claude は止めずに残す。止めないので、キャッシュが生きている間に届いた回答は開いた質問へそのまま渡せ、会話の文脈をキャッシュの読み出しの値段で使い回せる。一方で、待機を出るレーンは上限に戻るので、待機を出る手をすべて起動の許可に掛ける必要がある。

決めたことと理由は次のとおりである。

| 決めたこと | 理由 |
| --- | --- |
| 待機を出る手を起動の許可に掛け、排他の中で予約（`standby_left`）を書いてから打つ | 返送は起動を伴わないので、ハブの判定だけでは上限に掛からない。排他の中で記録を書けば、次に数える許可は書いた後の状態を読み、同じ空きを 2 回使わない |
| レーンのすべての待ちが解けたときだけ待機を出る手を作り、1 回の予約で解けた待ちのキーをすべて覆う | 同じレーンへ 2 回起動せず、片方の待ちだけが残って動いているレーンが待機と数えられることも無い |
| 返送の直前に、ラッパーがキャッシュの寿命を確かめる | 回答の記録から返送までは、上限の待ちで空きうる。記録の時刻で決めると、待つ間に失効した会話へ返す |
| 失効か不明なら、新しい会話の続きの起動で再開する | 失効した会話へ返すと、最初の応答で文脈の全体を入力の 2 倍の値段でキャッシュへ書き直す。新しい会話はスプリントの記録と引継ぎの文書から小さく始め直す |
| 寿命は会話の記録だけで決め、ラッパーの状態の `ttl` で補わない | `ttl` を書くキャッシュの起床の hook は既定では働かず、状態が無いか古いことがある。会話の記録だけで決めれば、同じ記録から同じ結果になる |
| 回答が複数ある予約は、返送を使わず続きの起動 1 回にまとめる | 1 件ずつ返すと、最初の返送で conductor が動き出した後に、残りの回答のための起動し直しが動いている会話を置き換える |
| 受領は、予約とキーを名指しする記録だけで数える | 予約より前の記録や任意の応答で照合すると、前の承認の再開の記録で今回の未送信の回答まで届いたとされ、人の回答が失われる |
| 通常の `ndf relay spawn`・`restart` も、`ndf lanes seats` を読む前から結果を受けるまで起動の排他を取る | 通常の起動が B を待機と読んだ後、ハブが処理するまでに計画が最後の空きを B に予約すると、ハブは古い `standby` から B を引いて通常の起動も通し、上限を超える |

承認の回答から conductor の再開までは、上限が埋まっていると延びる。手で打つ `ndf relay spawn`・`restart` は、計画の起動が排他を持つ間（起動 1 回の間）待つ。

## 対象範囲

- 待機を出る手の予約・試行・放す記録（`standby_left`・`standby_tried`・`standby_returned`）
- 開いた質問への返送のキャッシュの確かめ（`ndf relay answer --require-cache`）・試行の ID・取り下げ（`--withdraw`）
- 回答が複数ある予約の続きの起動の入力と、`ndf lanes row resumed` の `--act`・`--answered`
- 予約の後に途切れた耐久ワークフローの引き継ぎと受領の照合
- 予約に覆われた承認のリクエストを閉じる条件
- 通常の `ndf relay spawn`・`restart` の頼む側が取る起動の排他

待機レーンの判定（`waits.standby_of`）・稼働中の数・残りうる claude の数の上限（`machine-total`）・ハブが `standby` を引く判定は含まない（[ndf-parallel-machine-plan-limit.md](ndf-parallel-machine-plan-limit.md)）。キャッシュの起床は含まない（[ndf-relay-cache-rewake.md](ndf-relay-cache-rewake.md)）。

## 仕様

### 構成要素と責務

| 要素 | 責務 |
| --- | --- |
| `plugins/ndf/src/ndf/progress/plan/run_decide.py` | 待機を出る手を、行を始める手と割り当てより先に並べる。成功の記録が無い予約を「予約中」と読み、許可に掛け直さない引き継ぎの手にする |
| `plugins/ndf/src/ndf/progress/plan/run.py`・`run_leave.py` | 待機を出る手を `machine.admitted` に掛け、通った排他の中で予約を書いてから打つ（`run_leave.leave_standby`）。返送と続きの起動・受領の照合・予約を放す処理 |
| `plugins/ndf/src/ndf/progress/lane/machine.py` | `admitted`（許可）と `recounted`（同じ予約の実行し直しで、許可を通さず排他の中でハブへ渡す `held`・`standby` だけを数え直す） |
| `plugins/ndf/src/ndf/progress/lane/waits.py` | `covering`（待ちを覆う最後の予約を返す）と `standby_of` |
| `plugins/ndf/src/ndf/progress/plan/deliver.py` | 待機を出る手の入力を組み、`row resumed` に `--act`・`--answered` を載せる。`close_delivered` が予約に覆われた承認のリクエストを閉じる条件を持つ |
| `plugins/ndf/src/ndf/domains/relay/cli.py` | `ndf relay answer` の `--require-cache`・`--withdraw`、ラッパーの対応の確かめ（`answer_features`）、通常の `spawn`・`restart` の起動の排他（`_under_admit_lock`） |
| `plugins/ndf/src/ndf/domains/relay/signals.py`・`signals_attempts.py` | 回答の要求（`answer.json`）と、試行ごとの記録（`answer-attempts/<試行の ID>.json`）・取り下げの目印（`answer-withdrawals/<試行の ID>`）の読み書き。どれも質問のファイルの排他（`STOP_LOCK`）の中で書く |
| `plugins/ndf/src/ndf/domains/relay/wrapper_answer.py` | 子を止める直前に質問の ID・会話・キャッシュの寿命を確かめ、結果を試行の ID つきで書く |
| `plugins/ndf/src/ndf/domains/relay/keep_cache.py` | `reusable_cache`（会話の記録の末尾から、今の時刻でキャッシュが生きているかを返す） |
| `plugins/ndf/src/ndf/core/durable_locks.py` | 起動の排他（`admit_lock`・`admit_lock_path`）。計画と中継の両方が同じものを取る |

### 常に成り立つ条件

| 条件 | 破れたときの扱い |
| --- | --- |
| 待機を出る手は、レーンのすべての待ちが解けたときだけ作る。解けていない待ちが 1 つでも残れば、返送を含めて打たない | テストが落とす |
| 予約は、起動の許可が通った後、同じ起動の排他（`admit.lock`）の中で書く。書けなければ打たず、次の周で判定し直す | テストが落とす |
| 1 回の回答と 1 回の待ちの解消に対して、待機を出る手の起動か返送は 1 回だけである。同じキーの `standby_left` が続いても畳み込みは 1 回と読む | テストが落とす |
| 受領したキーは再送しない。受領していないキーだけを `standby_returned` で待機へ戻す | テストが落とす |
| 予約が打った返送か起動が処理中の間は、実行し直さない。予約は残り、レーンは稼働中と数える（多い側に倒れる） | テストが落とす |
| 続きの起動が成功しただけでは受領に数えない | テストが落とす |
| ラッパーは、キャッシュが失効か不明なら子を止めず、質問を閉じない | テストが落とす |
| 旧いラッパー（`answer_features` に対応の項目が無い）には、`--require-cache` と `--withdraw` の要求を書かず、消しもしない | `unsupported` で返る |

### 待機を出る手の流れ

```mermaid
sequenceDiagram
  participant O as オーガナイザー
  participant P as 計画のステートマシン
  participant D as 判断 run_decide
  participant R as 起動の手 run.py
  participant M as 起動の許可 admitted
  participant W as レーンのラッパー
  participant H as リレーハブ
  O->>P: ndf lanes answer（request_answered）
  D->>P: 読み直し（レーンは待機。すべての待ちが解けた）
  D->>R: 待機を出る手を、行を始める手より先に打つ
  R->>M: admit.lock を取り、待機レーンを除いて数える
  alt 稼働中の数 + 1 > 上限
    M-->>R: 起動の待ち machine-lanes
    R-->>D: 待ち（この周は行を始める手と割り当てを打たない）
  else 収まる
    M->>R: 通す
    R->>P: standby_left（レーン, 手のキー, 解けた待ちのキーすべて, ラッパーと子の pid）
    alt 覆ったキーが承認 1 件だけで、開いた質問がある
      R->>W: ndf relay answer --require-cache（排他の外。ハブを通らない）
      W-->>R: entered / cache_expired / not_entered / pending / unsupported
    end
    opt 渡せなかった・覆ったキーが 2 件以上・待ちの解けた後
      R->>P: standby_tried（outcome: launching）
      R->>H: ndf relay spawn --replace --seat <席> --seated（覆った回答をすべて入力に載せる）
      H-->>R: 結果
    end
    R->>P: 返送が entered なら answer_delivered
    opt 失敗が今の回数を使い切った
      R->>P: standby_returned（受領していないキーだけ）
    end
  end
```

- 続きの起動だけの手は、予約を書いた排他の中でそのまま起動する。開いた質問へ返送する手は、排他の中では予約だけを書いて排他を放し、返送と、その結果・取り下げの結果の待ちは排他の外で行う。返送の結果を待つ間、ほかの計画の起動を止めないためである。返送の後に続きの起動が必要なら、起動の許可を取り直さず、排他を取り直して `machine.recounted` で数え直してから打つ
- 続きの起動がハブに席で断られた（`no-seat`）ときの席を外した実行し直しは、`machine.admitted` を呼び直さず、外側の許可が数えた `held`・`standby` をそのまま渡す。許可を呼び直すと、自分が持つ排他を待って期限まで止まるためである
- 予約の `child` には、予約を書いた時点のラッパーの pid と子の `child_pid` を残す。待機レーンの子は承認を待つ間も止めずに残るので、予約より前からいる子と、予約の後に起動した子を見分けるためである

### 返送とキャッシュの確かめ

キャッシュを確かめるのは、回答を記録した時刻でも `ndf relay answer` が要求を書く時刻でもなく、ラッパーが子を止めて回答を入力する直前である。ラッパーは質問の排他を取れなければ要求を残して次の見回りまで保留するので、CLI だけで確かめると、保留の間に失効した会話へ返しうる。

1. `ndf relay answer --require-cache` は、要求を書く前にラッパーの状態（`wrapper.json`）の `answer_features` を読む。`require_cache` が無いか読めなければ、要求を書かずに `unsupported` を返す。旧いラッパーは要求を受けるとキャッシュを確かめずに子を止めるためである
2. CLI は試行ごとに新しい試行の ID を作り、要求に `attempt` と `require_cache: true` を載せる。前の試行の結果が `entered` 以外（`failed`・`cache-expired`）なら、同じ排他の中で消す
3. ラッパーは質問の排他（`STOP_LOCK`）の中で、要求が取り下げられていないこと、質問の ID（`tool_use_id`）が開いている質問と同じこと、子の会話が質問を開いた会話と同じことを確かめてから、その時点の時刻でキャッシュの寿命を判定する。保留して次の見回りで処理するときも、止める直前にもう一度判定する
4. 失効か不明なら、子を止めず、質問を閉じず、要求を消して結果 `cache-expired` を書く。生きていれば、同じ排他の中で `answer.json` を消してから子を止め、同じ会話を回答の 1 行で続ける
5. CLI は自分の `attempt` を持つ結果だけを今回の結果として読み、ほかの結果は待つ間も無視する。`cache-expired` の直後に利用者が通常の `ndf relay answer` で同じ質問へ回答しても、CLI は新しい回答の結果を待つ

寿命は会話の記録（`transcript`）の末尾の最後の応答を起点に、次の表で決める（`keep_cache.reusable_cache`）。余白は上限の設定 `cache.wake` の `seconds`（600 秒）である。キャッシュは読まれるたびに寿命が延びるので、最後の応答がキャッシュを読んだだけでも、起点はその応答の時刻になる。

| 最後の応答 | 寿命 | 扱い |
| --- | --- | --- |
| 1 時間の書き込みが正 | 1 時間 | 今が「起点 + 3,600 秒 − 余白」より前なら返す |
| 5 分の書き込みだけが正 | 5 分 | 余白を引くと残らないので失効とみなす |
| 書き込みが両方 0 で、読み出しが正 | 同じ会話の記録を末尾から遡り、書き込みが正の直近の応答の寿命を使う | 1 時間なら同じ秒の内で返す。5 分なら失効とみなす |
| 書き込みが両方 0 で、遡れる範囲に書き込みが正の応答が無い | 確かめられない | 失効とみなす |
| 書き込みも読み出しも 0 | 確かめられない | 失効とみなす |
| 記録の形が違う・記録を読めない・会話の ID が無い | 確かめられない | 失効とみなす |

起動の手が受ける結果と、次にすることは次のとおりである。

| `ndf relay answer` の結果 | 意味 | 起動の手がすること |
| --- | --- | --- |
| 成功 | 続けた子が 1 行を受けた（`entered`） | そのキーに `answer_delivered`（経路は画面）を書く |
| `cache_expired` | 失効か不明で、子を止めず質問も開いたまま | 同じ予約のまま続きの起動を打つ |
| `unsupported` | 旧いラッパーで、要求を書いていない | 同じ予約のまま続きの起動を打つ |
| `no_question`・`not_entered` | 質問が開いていない・ラッパーが入力できなかったと書いた（確定して入らない） | 同じ予約のまま続きの起動を打つ |
| `pending` | 待ち時間の内に結果が無く、ラッパーが後から入力しうる。結果の `cause.instance` に試行の ID が載る | `standby_tried`（`outcome: pending` と試行の ID）を書き、`ndf relay answer --withdraw <試行の ID>` で取り下げてから次を決める（下の表） |

取り下げはラッパーと同じ排他（`STOP_LOCK`）の中で行う。ラッパーは子を止めると決めたら、同じ排他の中で `answer.json` を消してから止める。そのため、遅れて動いたラッパーと続きの起動が同じ回答を 2 回入れることは無い。取り下げの結果は `metrics.withdraw` に載る。

| `metrics.withdraw` | 意味 | 起動の手がすること |
| --- | --- | --- |
| `withdrawn` | 要求を消した。ラッパーはこの試行を入れない | 同じ予約のまま続きの起動を打つ |
| `taken` | ラッパーが既に要求を取った | 予約を残して待ち（`in-flight`）、次の周でその試行の結果を確かめる（下の「受領と照合」） |
| `settled` | 結果が既に書かれている | 同上 |

取り下げの排他を取れないか記録できないときは、CLI は `transient`（要求は消していない）で返る。起動の手は、結果を読めないときも含めて取り下げたと確かめられないので、`taken` と同じく予約を残して次の周で確かめ直す。取り下げに対応しない旧いラッパーには `unsupported` を返し、要求に触れない（入力されたかは未確定のまま）。後から入った回答の会話を続きの起動で置き換えないよう、続きの起動へ進むのは `withdrawn` のときだけである。

### 回答が複数ある予約

予約が承認のキーを 2 件以上持つか、フェーズの待ちと承認を合わせて持つときは、開いた質問への返送を使わず、続きの起動を 1 回だけ打つ。入力は次の順に組む。

1. 覆ったリクエストの回答の部分だけを、計画の並びの順に並べる
2. 末尾で 1 回だけ、行の再開（`ndf lanes row resumed`）と工程の続行を指示する

`row resumed` には、予約の手のキーを `--act <手のキー>` で 1 回渡し、入力に載せた承認ごとに `--answered <リクエストのキー>` を 1 組ずつ渡す（承認が 2 件なら `--answered A --answered B`。1 つの `--answered` の後に値を並べる形は受けない）。行の事象 `row_resumed` は `act` と `answered`（配列）を中身に持つ。回答が 1 件の返送と続きの起動でも、同じ 2 つを渡す。工程の続行の指示が 1 つだけなので、conductor はすべての回答を読んでから工程を進める。

### 受領と照合

予約を書いた後に耐久ワークフローが途切れたとき（落ちた・版上げで起動し直した）は、次の耐久ワークフローが予約を引き継ぐ。覆ったキーに受領の記録が無い `standby_left` は「予約中」と読み、その手を許可に掛け直さず、同じ予約のまま周ごとに次の順で決める。

1. 承認のキーに予約より後の `answer_delivered` があれば、そのキーは受領である。予約との前後は事象の番号で比べ、予約より前の記録は数えない
2. 記録が無いキーは、予約とキーを名指しする受領の記録で照合する
   - レーンの受領: `act` が予約と一致する `row_resumed` があれば、`answered` に載った承認のキーと、予約が覆ったフェーズの待ちのキーを受領とする
   - ラッパーの受領: 開いた質問への返送で、そのリクエストの質問の ID の回答の結果が `entered` なら、そのキーを受領とする。conductor が `row resumed` を打つ前に途切れた場合を拾うためである
3. 受領としたキーのうち承認のキーにだけ、経路 `reconcile` の `answer_delivered` を補って書く
4. 受領の記録が無くても、予約が打った返送か起動が処理中なら、実行し直さずに結果が確定するまで待つ。処理中かは次の表で判定する

   | 処理中の要求 | 照合するもの | 結果が確定したとき |
   | --- | --- | --- |
   | 開いた質問への返送 | 生きているラッパーに、覆った承認の質問の ID を持つ回答の要求が残っているか、その ID の回答を入力した子の確認待ち（ラッパーの `answering`）がある | その試行の結果が `entered`・`failed`・`cache-expired` のどれかで書かれた |
   | リレーハブへの続きの起動 | リレーハブに、そのレーンの名前の未処理の要求がある | ハブの結果が書かれた |
   | 起動した子の受領待ち | ラッパーに、予約の `child` と pid の違う子が生きている | 予約の `act` を持つ `row_resumed` が書かれた（受領）か、子が `row_resumed` を書かずに終わった（失敗） |

5. 覆ったキーのどれも受領していなければ、同じ予約のまま打つ
   - 予約の後に `standby_tried` が無ければ、まだ打っていない予約なので、失敗に数えずに初めての試行を打つ
   - 最後の `standby_tried` が `launching` で、受領が無く処理中でもなければ、その試行を失敗に 1 回数えてから実行し直す。同じ試行は照合を何周繰り返しても 1 回だけ数える
   - 最後の `standby_tried` が `pending` で、その試行の結果が後から入らないと確定していれば、返送を実行し直さず、続きの起動だけを打つ
   - 実行し直しは許可を通さず、枠も取り直さない。同じ起動の排他を取り、`machine.recounted` で `held`・`standby` だけを数え直して打つ。返送の直前のキャッシュの確かめも、実行し直しのたびに行う
6. 一部のキーだけが受領されていれば、実行し直さず、受領していないキーだけを `standby_returned`（`partial`）で待機へ戻す

### 予約を放す

`standby_returned` は、載せたキーを覆われていない状態へ戻す。戻したキーは稼働中の数から外れ、次の周で待機を出る手の候補に戻り、もう一度許可を通して新しい `standby_left` を書く。キーごとに最後の記録が効く。

| `cause` | 書くとき |
| --- | --- |
| `partial` | 覆ったキーの一部だけが受領された。受領していないキーを戻す |
| `spent` | 起動の失敗が今の回数（`parallel-run.launch` の `attempts`）を使い切ったか、返送の失敗が今の回数（`deliver_attempts`）を使い切り回答の後の起動でも渡せなかったか、`final` の失敗。`launch_failed`・`delivery_failed` のリクエストで知らせる |
| `new_wait` | 予約の後に、覆われていない待ちが開いた |
| `vanished` | 画面への返送で `answer_delivered` を書いた後、予約の `act` を持つ `row_resumed` が無いままラッパーが消えた。`row_resumed` の無いキーを戻す |

- `spent` で戻したキーを覆い直す手は、尽きた手と同じキーになり、失敗の知らせが閉じられるまで出ない。`partial` で戻したキーは、知らせを待たずに新しいキーの手で送る
- `vanished` で戻した後の手は、`vanished` の `standby_returned` の番号を含めて前の手とキーを分ける。開いた質問はもう無いので、経路は返送でなく続きの起動にする
- 回答は計画に記録されたまま残るので、戻したキーの承認は承認の待ちとして残り、次の待機を出る手で同じ回答を送り直せる

### 承認のリクエストを閉じる条件

予約に覆われた承認のリクエストは、予約の行に、予約の `act` を持ち `answered` にそのリクエストのキーを含む `row_resumed` があるときだけ閉じる（`deliver.close_delivered`）。予約より後の `answer_delivered` が無ければ、経路 `reconcile` で補ってから閉じる。含まないリクエストは閉じずに残す。予約に覆われていないリクエスト（区分 `ndf-ask:` の質問など）は、行全体の `answered_seq` と `resumed_seq` の比べ方のまま閉じる。

### 通常の起動の排他

通常の `ndf relay spawn`（`--replace` なし）と `restart` の頼む側（`relay/cli.py` の `_under_admit_lock`）は、`ndf lanes seats` を読む前から、ハブの結果を受けるまで起動の排他（`<状態の保存先>/parallel/admit.lock`）を取る。取れない間は、要求をまだ送っていないので頼む側が待ち続け、利用者に実行し直しを求めない。待つ上限は `relay.hub-wait`（環境変数 `NDF_RELAY_HUB_WAIT`）で、越えたときだけ原因 `admit_busy` で止まる。何も送っていないので、もう一度実行してよい。続きの起動（`--seated`）・置き換えの起動・`stop`・`ls` はこの排他を取らない。

## データ・設定

### 計画の事象（`plugins/ndf/contracts/workflow/progress.json`）

書き手はどれも耐久ワークフローである。

| 事象 | 中身 |
| --- | --- |
| `standby_left` | `lane`・`row`・`act`・`covers`（`[{"reason": "phase" \| "approval", "key"}]`。1 件以上）・`child`（`{"pid", "child_pid"}` か null。任意） |
| `standby_tried` | `lane`・`row`・`act`・`outcome`（`launching`：続きの起動をリレーハブへ頼む直前、`pending`：返送の結果が待ち時間の内に確定せず取り下げられなかった）・`attempt`（`pending` の試行の ID。任意） |
| `standby_returned` | `standby_left` と同じ形に `cause`（`partial`・`spent`・`new_wait`・`vanished`）を足したもの。`covers` は戻すキーだけ |

`covers` の `key` は、フェーズの待ちなら `row_held` の事象の番号、承認の待ちならリクエストのキーである。

### 行の事象 `row_resumed`

`ndf lanes row resumed <スプリント> [--act <手のキー>] [--answered <リクエストのキー>]...` が書く。`act`（文字列）と `answered`（配列）は待機を出る手の入力だけが渡し、渡さない呼び方の意味は変えない。

### ラッパーのファイル（ラッパーの状態の保存先の下）

| ファイル | 中身 |
| --- | --- |
| `answer.json` | `tool_use_id`・`line`・`attempt`・`require_cache`・`at` |
| `answer-result.json` | `tool_use_id`・`result`（`entered`・`failed`・`cache-expired`）・`detail`・`attempt`・`at` |
| `answer-attempts/<試行の ID>.json` | 試行ごとの状態（`withdrawn`・`taken`・結果）。試行の ID は `[A-Za-z0-9_-]` の 1〜64 文字 |
| `answer-withdrawals/<試行の ID>` | 取り下げた試行の目印。試行の記録をすべて読まずに見つけるために置く |
| `wrapper.json` の `answer_features` | ラッパーが回答の要求について対応する項目（`attempt`・`require_cache`・`withdraw`）。無いラッパーは旧いバージョン |

### 上限の設定（`plugins/ndf/contracts/limits/`）

| 名前 | 値 | 意味 |
| --- | --- | --- |
| `cache.wake` | `seconds` 600 | キャッシュの寿命から引く余白。返送の直前の判定にも使う |
| `relay.hub-wait` | `seconds` | 通常の `spawn`・`restart` の頼む側が起動の排他を待つ上限（ハブの結果を待つ上限と同じ） |
| `relay.lanes-ask` | `answer_seconds` | 回答の結果と取り下げを待つ上限 |

## 外部連携

### `ndf relay answer`

| 打ち方 | 振る舞い |
| --- | --- |
| `ndf relay answer <名前> --tool-use-id <ID> --line <1 行> [--require-cache]` | 開いている質問へ回答の 1 行を渡す。`--require-cache` はキャッシュが生きていると確かめられたときだけ渡す |
| `ndf relay answer <名前> --tool-use-id <ID> --withdraw <試行の ID>` | 結果が未確定（`pending`）の要求を、その試行の ID で取り下げる |

`--line` と `--withdraw` はどちらか一方が必須である。引数と終了コードの一覧は `plugins/ndf/docs/contracts/commands.md`・`exit-codes.md` にある。

## エラー処理

| 失敗 | 扱い |
| --- | --- |
| 予約を書けない | 打たず、次の周で判定し直す |
| 返送が `cache_expired`・`unsupported`・`no_question`・`not_entered` | 同じ予約のまま続きの起動を打つ |
| 返送が `pending` で、取り下げが `withdrawn` 以外か結果を読めない | 予約を残して待ち、次の周でその試行の結果を確かめる |
| 続きの起動がハブに席で断られた（`no-seat`） | 外側の許可の `held`・`standby` を渡して、席を外した置き換えの起動を同じ予約で打つ |
| 起動や返送の失敗が今の回数を使い切った | 受領していないキーを `standby_returned`（`spent`）で戻し、`launch_failed`・`delivery_failed` で知らせる |
| 通常の `spawn`・`restart` が `relay.hub-wait` の秒の間に起動の排他を取れない | `admit_busy`（終了コード 1）。要求を送っていない |

## 運用

- 待機を出る手が待っているかは、`ndf lanes status` のレーンの行の `standby` と `machine_wait` で読む（手順は `development-workflow` の `references/parallel-checks.md` が正）
- 手で打つ `ndf relay spawn`・`restart` は、計画の起動と重なると起動 1 回の間待つ

### 既知の限界

| 項目 | 内容 |
| --- | --- |
| ハブの結果の待ち時間を過ぎた起動 | 待機を出る手の実行し直しは時間切れを続きの起動の失敗と同じに扱うので、ハブが要求を処理し始めて子がまだ一覧に載らない間は、実行し直しの起動と重なって二重の起動になりうる。詳細は [ndf-parallel-machine-plan-limit.md](ndf-parallel-machine-plan-limit.md) の「既知の限界」。確定は https://github.com/devbasex/ai-plugins/issues/4103 で扱う |
| 待機レーンの claude のメモリ | 応答を終えて長く待つ claude が 1 本 0.3〜0.5 GB に収まるかは測っていない。待機レーンがある間の `ps` の RSS で分かる |
| 失効の後の再開の費用 | 失効した会話へ返す書き直しと、新しい会話の続きの起動で読み直す量の差は測っていない。両方の再開の最初の応答の `usage` を比べて分かる |
| 読んだだけの応答の会話 | 最後の応答がキャッシュを読んだだけで、遡れる範囲に書き込みの記録が無い会話は、キャッシュが実際には有効でも新しい会話で再開する |

## テスト観点

- 回答を記録した時点ではキャッシュが有効で、上限の待ちの後に枠が空いた時点で失効していれば、返送せず同じ予約で続きの起動を打つこと。ラッパーが要求を保留し、次の見回りまでに失効したときも、子を止めず質問を閉じずに `cache-expired` を返すこと
- 寿命が 1 時間なら余白を引いた秒の内だけ返し、5 分・記録を読めないときは失効とみなすこと。読んだだけの応答は遡った直近の書き込みの寿命で判定し、起点は最後の応答の時刻であること。遡れる範囲に書き込みが無いときと読み出しも 0 のときは、状態に `ttl` があっても失効とみなすこと
- `cache-expired` の直後に同じ質問へ通常の `ndf relay answer` を打つと、CLI は前の結果を読まず、新しい試行の結果を待つこと
- 旧いラッパーへの `--require-cache`・`--withdraw` が要求を書かずも消さずに `unsupported` を返すこと
- 承認 2 件の回答がそろったレーンと、フェーズの待ちと承認の回答がそろったレーンが、どちらも 1 回の許可で `standby_left` を 1 件書き、続きの起動を 1 回だけ打つこと。受領したリクエストごとに `answer_delivered` が書かれ、起動の成功だけでは書かれないこと
- `--act K --answered A --answered B` を受けて `row_resumed` の `answered` が `[A, B]` になること
- 承認 2 件を覆った予約で、予約の `act` を持つ `row_resumed` の `answered` が 1 件だけなら、載ったリクエストだけを閉じ、残りを `partial` で待機へ戻すこと。同じ行の前の `row_resumed`（`act` が違う）では閉じないこと
- `standby_left` の直後に耐久ワークフローが途切れると、次の耐久ワークフローが許可を通さずに同じ予約で打つこと。開いた質問へ入力した直後に途切れたときは、結果が `entered` のキーにだけ `answer_delivered` を補い、実行し直さないこと。返送や起動が処理中の間は実行し直さないこと
- 予約より前の `answer_delivered` を受領に数えないこと
- 画面へ渡した後に `row_resumed` が無いままラッパーが消えると、`vanished` で戻し、別のキーの続きの起動の手が許可と予約を通って回復すること。回復の試行が尽きると `spent` で戻り、`launch_failed` で知らせること
- 起動の失敗が回数を使い切ると、受領していないキーが `spent` で戻り、レーンが待機に戻って稼働中の数から外れること
- 待機を出る手の続きの起動が `no-seat` で断られると、`machine.admitted` を呼び直さず、外側の `held`・`standby` を渡して席を外した起動を打つこと
- 計画の許可が排他を持って `standby_left` を書く間に通常の `spawn` を頼むと、頼む側は排他を待ち、放された後に `ndf lanes seats` を読むので最後の空きを断られること。`relay.hub-wait` を越えたときだけ `admit_busy` を返すこと
- どのテストも事象の数・回数・状態で判定し、時計は注入し、時間で区切らないこと

主なテストは `plugins/ndf/tests/progress/` の `test_plan_run_leave_*.py`・`test_plan_run_deliver.py`・`test_plan_deliver.py`・`test_lane_reserved_entry.py` と、`plugins/ndf/tests/domains/relay/` の `test_relay_answer_*.py`・`test_keep_cache.py`・`test_relay_cli_seats.py` にある。

## 関連リンク

- [ndf-parallel-machine-plan-limit.md](ndf-parallel-machine-plan-limit.md) — 待機レーンの判定と稼働中の数え方・起動の許可
- [ndf-parallel-unattended-progress.md](ndf-parallel-unattended-progress.md) — 回答の記録と返送
- [ndf-relay-cache-rewake.md](ndf-relay-cache-rewake.md) — キャッシュの寿命の決め方と起床
- [ndf-parallel-plan-phases-and-idle-list.md](ndf-parallel-plan-phases-and-idle-list.md) — フェーズと空いた時間にやることの一覧
- Issue #5151（ https://github.com/devbasex/ai-plugins/issues/5151 ）
