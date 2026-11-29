# 待ち方

**待つ間に状態を問い合わせる呼び出しを繰り返さない。** 待ち方の規約はこの文書だけが持ち、
他の文書はコピーせずにここを指す。

## 待ちの費用

**呼び出しは 1 回ごとに、その時点の会話の文脈の全体を読み直す。** `sleep 60 && tail -5 x.log`
を 30 回繰り返すと、30 回とも文脈の全体を読む。バックグラウンドで待って通知を 1 回受けるなら、待つ時間が
長くても呼び出しは増えない。

#827 の実測では、待つ間の繰り返しの問い合わせ（ポーリング）が全体の費用の 16%（2026-09-20
以降）、NDF のリポジトリの 30 日間では 19% を占めた。

| 待ち方 | 待つ間の呼び出し | 費用 |
| --- | --- | --- |
| フォアグラウンドの `sleep` を挟んで状態を問い合わせ直す | 待つ時間 ÷ 間隔 | 回数 × その時点の文脈 |
| 出力ファイルを読み直す | 読み直した回数 | 同上 |
| `run_in_background` で起動し、完了通知を待つ | 0（通知が 1 回） | 待つ時間に依らない |
| `Monitor` で出来事を 1 つずつ受ける | 出来事の数 | 出来事の数 × 文脈 |

**待ちの後の最初の呼び出しは、キャッシュが切れていれば文脈の全体を書き直す。** バックグラウンドで待っても
呼び出しは増えないが、待ちがキャッシュの寿命（サブエージェントは既定で 5 分）を超えると、戻った
呼び出しが文脈の全体を書き込みの単価（入力の 1.25 倍）で払う。そのため収束ループを通す supervisor は
寿命 1 時間の定義で起動し、寿命 5 分の supervisor が長い文脈のまま収束ループへ入るのを hook が止める
（[context-window.md](context-window.md) の「フェーズの中のスイッチポイント」と「supervisor の定義を選ぶ」）。

## 許す待ち方

| ランタイム | 待ち方 |
| --- | --- |
| Claude Code | **条件の until ループを Bash の `run_in_background: true` で起動し、完了通知を 1 回受ける。** 出来事を 1 つずつ受けるなら `Monitor`。サブエージェントは完了通知を待つ |
| Codex / Kiro / agy | 1 回のフォアグラウンドの until ループ。600 秒を超えるなら待つコマンドをバックグラウンドで起動し、終わりを別の呼び出しで確かめる |

**1 回で足りる待ちは `Monitor` ではなく `run_in_background` にする。** `Monitor` は出来事の
たびに通知が届き、その都度文脈を読む。終わりだけを知りたい待ちでは通知が 1 回で済む
`run_in_background` のほうが安い。

## 禁じる待ち方

- **`sleep` を挟んだ呼び出しの繰り返し。** `sleep 30 && tail x.log` を何度も打つ形と、フォアグラウンドの
  `while` / `until` のループの本体で `sleep` する形
- **出力ファイルの繰り返しの読み直し。** 変わっていないファイルの同じ範囲を続けて読む形
- **サブエージェントの `tasks/*.output` を読むこと。** 会話の記録の全体で、読むと文脈を埋める。
  完了通知を待つ
- **プロセス名で待つこと（`pgrep -f` / `pkill -f`）。** 待つ側のコマンド行にも同じ文字列が入るので、
  自分に一致して終わらない。Claude Code はバックグラウンドの Bash を `bash -c … eval '…'` で包み、単引用符を
  `'"'"'` に置き換えるため、元のコマンドの文字列での一致もあてにならない。終わりはファイルで待つ

## 待つ相手ごとの手

| 待つ相手 | 手（Claude Code） |
| --- | --- |
| サブエージェント | 完了通知を待つ。途中の出力を読まない |
| バックグラウンドで動かす CLI（`codex exec` など） | CLI そのものを `run_in_background: true` で起動し、完了通知を待つ |
| 既に起動したプロセス・書き終わりを待つファイル | 終わりを待つ until ループ（例: `until [ -s out.md ]; do sleep 5; done`）を `run_in_background: true` で起動する |
| Pull Request のチェック | 今の状態は `gh pr view <番号> --json statusCheckRollup,reviewDecision,mergeable` を 1 回打って読む。待つときは下の `ndf ci watch` を `run_in_background: true` で起動する。PR の表示とチェックの照会を別々に続けて打たない |
| 新しいコメントを 1 件ずつ | `Monitor` |
| `ndf plan next` | 同じプランと状態の保存先で `ndf plan wait <プラン> [--state-dir <next に渡した保存先>]` を `run_in_background: true` で 1 回起動する（承認ゲートの結果の `next` がこの形）。止まり・承認ゲート・終わりで終わる（下のセクション） |
| `ndf plan queue` | 同じプランの並びで `ndf plan wait <プラン>...` を `run_in_background: true` で 1 回起動する。プランの止まり・承認ゲート・終わりで終わる（下のセクション） |
| Pull Request の CI とマージ | `ndf ci watch --pr <PR 番号> --required <必須のチェック> --budget <秒>` を `run_in_background: true` で 1 回起動し、通れば `ndf ci merge --branch <head のブランチ>` でマージする。マージの承認を得た後に限る。起動の前に `gh pr view <PR 番号> --json statusCheckRollup,reviewDecision,mergeable` で、直すもの（失敗したチェック・未解決のスレッド）と衝突が無いかを 1 回で確かめる。チェックの照会と `gh pr merge` を手でつながない |
| マージキューに入った Pull Request（`ndf ci merge` が `ci_pending` を返し、結果に `metrics` が無く、文が「マージキューへ入れた」と述べる） | `--required` を付けた `ndf ci merge` は、キューへ入れる前のチェック待ちでも `ci_pending` を返す。その場合は結果に `metrics.rounds` があるので、上の「Pull Request のチェック」の行で待つ。キューへ入れたときは、下の「[マージキューに入った PR](#マージキューに入った-pr)」のループを `run_in_background: true` で 1 回起動する。マージ・キューからの取り外し・待ちの上限を終了コードで分けて返す |
| 判断の要らない NDF の手順を続けて打つ（`queue` の後の `wait` など） | 1 行ずつ打たず、手順をプランのステップにして `ndf plan next <プラン>` を 1 回打つ。承認ゲートか止まる所まで続けて進め、理由と続きのコマンドを `next` に返す。長く待つ手順を含むなら `run_in_background: true` で起動する |
| キューの後に続けるプラン（リリースなど） | 手でパイプラインを組まず、`queue <実装のプラン>... --then <後続のプラン>` で渡す。後続は前のプランがすべて `完了` のときだけ流れ、1 本でも `止まった` / `承認ゲート` なら `流さなかった` と理由が結果に残る。リリースプランを `new release --prs-from-queue` で作れば、実装の PR の番号を知らずに渡せる |

### `ndf plan` の進捗ログ

**フェーズを `ndf plan next` / `queue` で回すとき、conductor は `ndf plan wait` を 1 回のバックグラウンドの待ちで待つ（下のセクション）。**
`progress.jsonl` はプランの状態ディレクトリ（`<プラン>-state/`）に置かれ、1 行が 1 つの JSON である。
書くのは `ndf plan` と worker で、LLM は使わない。

| `kind` | 書く時点 | 中身 | conductor の読み方 |
| --- | --- | --- | --- |
| `step` | ステップの切り替わりごと | `step`・`type`・`exit`・`seconds`・`cost`・`next`・`summary`・`host`（負荷とメモリの値。下の注） | 起きたときに末尾を読む。これだけでは起きない |
| `alive` | 最後の行からプランの `"report_interval"`（既定 600 秒）動きが無いとき | `step`・`elapsed`・`worker`（worker の最後の報告）・`host` | 同上 |
| `worker` | work のステップの worker が区切り（課題を読み終えた・テストを足した・実装を 1 つ終えた・コミットした）ごと | `text`（1 行の要約） | 同上 |
| `slow` | run・work・drive のステップの経過が想定時間を超え、一次の調査を流すたび | `step`・`round`・`elapsed`・`expected`・`basis`・`probe`（`name`・`class`・`action`・`summary`）・`act`・`by`（`rule` / `llm`）・`llm`・`next_check` | `step` と同じ |
| `attention` | conductor の判断が要るとき | `step`・`reason`（`止まった` / `承認ゲート` / `同じ失敗の繰り返し` / `judge のステップで stop が出そう` / `遅れ`）・`text` | **この行が足されたら起きて読む** |

- `host` は負荷とメモリの値とマシンの上の pytest の数である（`load`（1・5・15 分の load average）・`mem_available_mib`・
  `swap_total_mib`・`swap_free_mib`・`pytest`（本体の数）・`pytest_workers`（xdist の作業プロセスの数））。並列の上限を決め直す
  材料で、待ちの判断には使わない。読めない値はキーごと省く
- **conductor 向けの行は `attention` だけである。** `ndf plan` が worker の行の語（`止まった`・`承認ゲート`・
  `失敗`）と繰り返し、ステップの結果からスクリプトで分ける。`step` / `alive` / `worker` / `slow` は起動しない
  （起動するたびに conductor の文脈の全体を読み直すため）
- `queue` は `attention` の行を標準出力の 1 行 `{"tool": "supervise-queue", "event": "attention", ...}`
  で知らせる。最後の行は結果の JSON のままである
- `attention` で起きたら、その行と `progress.jsonl` の末尾だけを読み、止めるか続けるかを決める。
  続けるなら同じ待ちを起動し直す。フェーズレポートは `report.md` で読む
- **遅れの監視は `ndf plan` がステップの待ちの中で行う。** 想定は同じステップ（フェーズ, ステップの id）の直近 10 回の
  所要の中央値 × 3（下限 300 秒。履歴が 3 回未満なら 900 秒）。超えたら一次の調査を流し、決まった手
  （待ち直し・取り残しの再実行）で解けなければ Tool なしの `claude -p` が retry / fix / stop / wait を選ぶ。
  `attention`（reason `遅れ`）は、調査が手を打ったとき・判定へ回したとき・ステップを打ち切ったとき・判定の
  回数が上限に達したときだけ書く。打ち切ったステップの終了コードは 125
- フェーズレポート（`## フェーズレポート`）の `進捗ログ` の欄が、行の種類ごとの数（`遅れの調査` を含む）と、LLM へ回した
  回数・費用を持つ。手を打ったステップは `- 遅れ:` の行に並ぶ
- 待ちのコマンドは下のとおり

**`ndf plan next` の待ちも、同じプランと状態の保存先を渡した `ndf plan wait` で待つ。** until ループで `report.md` や
`progress.jsonl` を見回らない（`ndf plan` の実行は `report.md` と `kind: attention` の行を書かず、状態の保存先は
`--state-dir` を渡さなければプランのファイルの隣の `<プラン>.state` である）。

```bash
# Bash の run_in_background: true で起動する（フォアグラウンドで打たない）。--state-dir は next に渡したときだけ同じ値を渡す
ndf plan wait plan-1101.json --state-dir <next に渡した保存先>
```

- 終わり方と次にすることは次のセクションの表のとおりである

### キューの待ち（ndf plan wait）

**conductor はキューをバックグラウンドで起動し、同じプランの並びで `ndf plan wait <プラン>...` を `run_in_background: true` で
1 回起動する。** 待ちの監視（until ループ・`attention` の読み取り・上限）を手で書かない。

```bash
# どちらも Bash の run_in_background: true で起動する。queue を起動した後に wait を打つ
ndf plan queue plan-1101.json plan-1102.json --then plan-release-dev.json
ndf plan wait plan-1101.json plan-1102.json plan-release-dev.json
```

結果は 1 行の JSON で、次の手はトップレベルの `status`・`cause`・`next` で決める（`items` はプラン 1 本ごとの行で、
`items[0]` は最初のプランの分である）。
承認ゲートの回答は [approval-request.md の「回答を記録する」](approval-request.md#回答を記録する) の手順で記録する。
どの `routes` を使うかも、その手順に従う。

**回答を記録した後は、同じ `wait` で待ち直す。キューを使っていれば、承認待ちのために起動しなかった後続のプランが残っていないかも確かめる。**
回答の記録に打つ `ndf plan next` は対象のプランだけを進め、キューに残った後続のプランは起動しない。
`wait` はプランの状態を見るので、キューが後続のプランを残して終わっても、そのことでは戻らない。
キューに残ったプランは、バックグラウンドで起動した `ndf plan queue` の出力の最後の行（結果の JSON）で確かめる。

| 回答を記録した時点の状態 | 次にすること |
| --- | --- |
| キューを使っていない（`ndf plan next` だけで流している） | 同じ `wait` をバックグラウンドで打つ |
| キューの実行がまだ終わっていない（完了の通知が来ていない） | 同じ `wait` をバックグラウンドで打つ。キューの完了の通知が来たら、`wait` の完了を待たずにキューの結果の JSON（出力の最後の行）を読み、下の 4 行のどれに当たるかで決める。そのとき `wait` がまだ動いていれば、下の行の `wait` は打たない |
| キューが `status: stopped` で終わった（未起動のプランの有無によらない） | `cause` を読んで原因を直す。依存関係の検査で止まったプランがあれば、表の下の「依存先の完了を待ってからキューを再開する」の手順で依存先の完了を確かめてから再開する。原因を片付けたら、結果に `next` があればそのコマンドでキューを再開し、無ければ元の `ndf plan queue` を打ち直してから `wait` を打つ（下の「実行の結果」の表の `status: stopped` の 2 行と同じ） |
| キューが `status: gate` で終わり、`items` に `status` が `null` のプラン（流さなかったプラン）があり、同じ組にまだ回答を記録していない承認待ちのプランが残っている | まだ再開しない。同じ `wait` を打ち、その結果から次の承認ゲートを扱う。再開しても、完了（`ok`）でないプランはすべて起動し直され、後続の組は止まったままになる |
| キューが `status: gate` で終わり、`items` に `status` が `null` のプランがあり、同じ組の承認待ちのプランにすべて回答を記録した | キューの結果の `next`（`ndf plan queue … --resume`）で 1 回だけ再開してから、同じ `wait` を打つ |
| キューが `status: ok` で終わった、または `status: gate` で終わり `status` が `null` のプランが無い | 再開せず、同じ `wait` を打つ |

後続の組を承認待ちのまま止めないためには、`accepts_gate`（前の組の承認ゲートを人へ届ける役）と `needs` の両方を確かめる。
後続の組（`--then` で区切った組）のすべてのプランで `accepts_gate` が有効なら、前の組のプランが承認待ちだというだけで組全体が保留されることはない。
1 本でも `accepts_gate` が無いプランを同じ組に入れると、組全体が起動せず、承認ゲートの資料も人へ届かない。
組の判定を通った後も、キューはプランごとに `needs` を検査する。`needs` に指定したプランが承認待ちだと、依存するプランは起動せずに
`precondition`（前提の不足）で止まり、キュー全体も `status: stopped` で終わる。依存先が後で完了しても、同じキューの中で自動では起動しない。
依存先を完了させてから、下の手順でキューを再開する。
承認資料を人へ届けるプランの `needs` には、承認待ちになるプランを入れない。

#### 依存先の完了を待ってからキューを再開する

**依存関係の検査で止まったキューは、依存先のプランだけを `wait` で待ち、依存先が完了（`ok`）してから再開する。**
完了する前に再開すると、同じ検査でまた止まる。キューの結果の `items` はキューが終わった時点の記録で、依存先に回答を記録しても
`gate` のまま変わらないので、依存先の今の状態を確かめるのには使わない。この手順は、回答を記録した後の表からも、
上限に達した後の「実行の結果」の表からも使う。

1. キューの結果の `cause` と、止まったプランの `items` の行の `detail` を読み、依存関係の検査で止まったかを確かめる。
   依存関係で止まったときは、`detail` が「前提のプラン <名前>」の形で依存先を挙げる。`precondition`（前提の不足）は、
   ステップを起動できないなど、プランの中の失敗にも使われる。`detail` がこの形でなければ依存先を待たず、その原因を直す
2. 止まったプランの定義ファイルの `needs` を読み、キューに渡したプランのファイルのうちどれが依存先かを特定する。
   `items` の行に `needs` は無い
3. `detail` が「見つからない」か「結果が無い（後ろにある）」なら、依存先がキューに無いか、依存するプランより後ろにある。
   待っても直らないので、キューの構成を直し、元の `ndf plan queue` を打ち直してから `wait` を打つ。ここで手順は終わる
4. `detail` が「完了でない」なら、依存先のプランだけを `ndf plan wait <依存先のプラン>` に渡してバックグラウンドで打つ。
   キュー全体の `wait` を打ち直すと、起動しなかったプランも待つので、依存先が完了しても上限（既定 3000 秒）まで戻らない
5. 依存先の `wait` の結果が `gate` なら、依存先はいま承認ゲートで待っている。その資料を提示し、人の回答を得てから、
   この結果の `routes` で記録する。すでに回答を記録した承認ゲートの回答は送り直さない。`ndf plan next --answer` は
   打った時点で待っている承認ゲートに回答を記録するので、前の回答を送り直すと、人が見ていない資料を承認したことになる。
   回答を記録したら、手順 4 の `wait` を打ち直す。`gate` が返るたびに、そのときの承認ゲートをこの手順で扱う
6. 依存先の `wait` の結果が `ok` になり、ほかの止まりの原因も片付けたら、止まったキューの結果の `next` でキューを再開し、
   キュー全体の `wait` をバックグラウンドで打つ。依存先だけの `wait` の結果にある `next` は同じ `wait` を打ち直すコマンドで、
   キューを再開しない。これを打っても、起動しなかったプランは残ったままになる

| 終わり方 | 終了コード | トップレベルの値 | 次にすること |
| --- | --- | --- | --- |
| 渡したプランがすべて終わった | 0 | `status: ok` | 次のステージへ進む |
| どれかのプランが承認ゲートで待っている | 10 | `status: gate`・`routes`（回答ごとに打つコマンド。先頭の承認ゲートの分）・`next`（同じ待ち） | 承認ゲートの資料を提示し、人の回答を [approval-request.md の「回答を記録する」](approval-request.md#回答を記録する) の手順で記録する。その後は表の上の「回答を記録した後は」の表のとおり待ち直す |
| どれかのプランが止まった | 原因の種類（`cause.kind`）ごとの終了コード | `status: stopped`・`cause`（先頭の止まり）・`next`（同じ待ち） | `cause.kind` と `items` の各行の `cause` を読み、原因を片付けてから続きを打つ |
| 上限（`--timeout`、既定 3000 秒）に達した | 3（`cause.kind: wait_timeout`） | `status: stopped`・`next`（同じ待ち） | 待っている処理がまだ動いているかを確かめてから決める（表の下の「上限に達したとき」） |

**上限に達したときは、待っている処理が動いているかを確かめてから次の手を決める。** `wait_timeout` は、上限までに終わり・止まり・
承認ゲートのどれも確認できなかったという意味である。実行の記録がまだ無いプランも同じ結果になるので、この結果だけでは処理が起動したかは
分からない。確かめる相手は、バックグラウンドで起動した `ndf plan queue`、キューを使わないときは `ndf plan next` である。

- その Bash のバックグラウンドの実行がまだ終わっていない（完了の通知が来ていない）なら、結果の `next` の同じ `wait` を打つ
- 実行が終わっているなら、その出力の最後の行（結果の JSON）を読み、`status` で次の手を決める

| 実行の結果 | 次にすること |
| --- | --- |
| `status: ok` | 同じ `wait` を打つ（終わりをすぐに返す） |
| `status: gate`（終了コード 10） | 終了コードが 0 でなくても失敗ではない。この `gate` はキューが終わった時点の状態で、後から回答を記録しても書き換わらない。そのため、先に上の「回答を記録した後は」の表で再開が要るかを決める。承認待ちだったプランにすべて回答を記録してあり、`status` が `null` の未起動のプランが残っていれば、同じ `wait` を打ち直さずに、キューの `next` で再開してから `wait` を打つ（再開しないと、待ちの条件が変わらないまま上限まで待つ）。回答済みの承認ゲートは示し直さない。再開の条件を満たしていなければ、同じ `wait` を打ち直す。その結果の `items` で対象のプランがいま待っている承認ゲートを確かめ、その資料を提示する。人の回答は、資料を提示した時点の `wait` の結果で、対象のプランの行にある `routes` を使い、[approval-request.md の「回答を記録する」](approval-request.md#回答を記録する) の手順で記録する。上限に達した `wait` の結果とキューの結果の `routes` は使わない。`ndf plan next --answer` は、打った時点で待っている承認ゲートへ回答を記録するので、古い `routes` を使うと、前の承認ゲートへの回答が別の承認ゲートに記録される |
| `status: stopped` で `next` がある | `cause` を読んで原因を直し、`next` のコマンドで再開してから `wait` を打つ。依存関係の検査で止まったプランがあれば、上の「依存先の完了を待ってからキューを再開する」の手順で依存先の完了を確かめてから再開する。元の起動コマンドを打ち直さない（保存した止まりの結果が返り、先へ進まない） |
| `next` が無い（起動の前に失敗したときなど） | `cause` を読んで原因を直し、元の `ndf plan queue` または `ndf plan next` を打ち直してから `wait` を打つ |

`wait` について、ほかに次のことを知っておく。

- `wait` の出力は要約の 1 行と結果の JSON の 1 行だけである
- 開発ループでは `loop sprint` の `metrics.research` も `wait` と並べて背景で起動する。
  並列の上限に空きがあるときだけ調査の項目を 1 つずつ調べ、done が出たら新しい項目を始めずに終わる。結果を待たない
  （`backlog-refinement` の `references/research.md`）
- キューは始めに流すプランの一覧（`--then` を含む）と読み始める所を done の隣の `<done>.plans.json` へ書き、
  wait はそれを読む。知らせた `attention` の続きは `<done>.wait.json` に残る

### 1 スプリントの流し方

**1 スプリント（実装 → 開発版 → リリース承認ゲート→ 本番 → クリーンアップ）で conductor が打つのは、キューと `wait` と、承認ゲートで
利用者の回答を書く 1 行だけである。** プランの組み立て・待ちの監視・次のプランの起動・承認の記録のために起きない。

1. 実装のプランを並べ、開発版のリリースプランを `new release --channel dev --prs-from-queue` で作る
   （固定の PR があれば `--prs 1052` を併せて渡す）。キューは `--then` のプランを流す前に、先行のプランの
   報告の `Pull Request` の番号を changelog・approval-facts のステップの `--prs` へ入れる。
   先行の報告に Pull Request が 1 件も無ければ、リリースプランは `流さなかった` になる
2. `queue <実装のプラン>... --then <開発版のプラン>` と `wait <実装のプラン>... <開発版のプラン>` をバックグラウンドで起動する
3. `wait` が 0 で終わり、キューの結果が `gate`（開発版の facts のステップのリリース承認ゲート）なら、承認資料を添えて本番の承認（`ndf-gate:2`）を取る。
   利用者が回答したら、利用者に示した時点のキューの結果の `routes` から、回答に対応する `ndf plan next`（`--answer <回答> --by human` まで入っている）をそのまま打つ。
   引数は足さない。`--reason`・`--key` を補うのは、`ndf progress` の承認ゲートが返す `ndf answer` のときだけである
4. 承認の後、リリースのワークフローを `new release --channel prod --dev-state <開発版のプランの状態ディレクトリ> --state <状態>` で作り、
   `queue <リリースのワークフロー>` と `wait <リリースのワークフロー>` をバックグラウンドで起動する。リリースのワークフローの先頭の `approve` が、
   開発版の facts の承認したコミットと 3 の記録を照らして承認資料へ承認の記録を書く（記録が無い・facts の後に承認資料が
   書き直されていれば、書かずに承認ゲートで止まり `release` へ進まない）。状態のファイルが無いときは、`approve` の前に
   `ndf release-steps answer --pr <リリースの PR> --answer approved --presented <提示した HEAD> --material-sha256 <提示した資料の SHA-256> --by user` で承認の記録を書いておく。
   リリースのワークフローのステップの最後はクリーンアップ（`ndf release-steps cleanup`）で、リリースの PR（`release/v<バージョン>` → main）と
   スプリントの PR（`--prs`）のブランチ・worktree を片付ける。`git branch -D` が要るブランチがあれば承認ゲートで止まる
5. どこかのプランが止まったら、原因を直してから `queue --resume <パス>` と `wait <パス>` をバックグラウンドで起動する。
   止まったプランは終えたステップから続き、後続のステージも流れる。プランのファイルを写して作り直さない
6. `wait` が 0 で終わったら、引継ぎ文書を 引継ぎ文書の表への追記（M7 #3302 が `ndf` のサブコマンドに足す。新しいプラグインだけではまだ打てない） で更新し、`ndf-next` を出す

### スプリントを流すコマンド

**11.x では #3092 が `ndf progress new` へステージのプランの書き出しを足すまで、すべてのフェーズのテンプレートが無い。`ndf plan` に `new` は無いため、このセクションのコマンドはまだ打てず、各フェーズを supervisor で回す**（[agent-layers.md](agent-layers.md) の「プランで流すか supervisor で回すか」）。

**`normal` の 1 スプリント（設計 → 設計承認ゲート→ 設計 PR のマージ → 設計の結果 → スプリントブランチ → 実装 → 検査 →
開発版 → リリース承認ゲート→ 本番）で、設計承認ゲートの後に conductor が打つのはキュー 1 回と `wait` 1 回である（リリース承認ゲートの
後も同じ）。** 例はスプリント `m6`（課題 1052・1053、設計 Pull Request は 1052）で、
`sv` は `ndf plan` の略、`O=<作業ディレクトリ>/sprint-m6`、`S=<スプリントの状態>` とする。
キューと `wait` はバックグラウンドで起動し、キューはリポジトリの根から起動する。打つコマンドは `sprint.json` の
ステージの `command` と `resume` をそのまま写す。

1. プランを書き出す。ステージごとのプランと目録（`$O/sprint.json`）ができる:
   `ndf progress new m6 --mode standard --issues 1052 1053`（ステージごとのプランと目録を書き出す働きは P1b #3092 が `ndf progress` に足す。新しいプラグインだけではまだ打てない）。
   版数は渡さず、開発版のプランを流す時点に queue が決める（明示するなら `--version`）
   設計の前に別の課題を統合すると決めていれば `--absorb <課題>:<統合先>` を足す（統合した課題は設計のプランを持たない）
2. 設計: `sv queue $O/1-design-1052.json` と `sv wait $O/1-design-1052.json`
3. 設計承認ゲート: キューの結果が `gate` なら、設計 Pull Request をまとめて 1 回の承認に載せる。利用者が回答したら、設計 PR ごとに回答を打つ。
   打つコマンドは、利用者に示した時点のキューの結果の `items` から、その PR の設計のプランの行（`name` が `1-design-1052` など）を選び、
   その行の `routes` にある回答に対応する `ndf plan next`（`--answer <回答> --by human` まで入っている）である。引数は足さずにそのまま打つ。
   結果の直下の `routes` は先頭のプランの分だけなので、それを PR の数だけ打っても残りのプランは承認待ちのまま残る
4. 設計 PR のマージから開発版まで: `sv queue $O/3-design-merge-1052.json
   --then $O/4-design-results.json --then $O/5-sprint-branch.json --then $O/6-impl-1052.json $O/6-impl-1053.json
   --then $O/7-check.json --then $O/8-release.json` と、同じプランの並びで `sv wait`。マージのプランは 3 の記録を見て
   マージする（記録が無ければ承認ゲートで止まる）。設計の結果のプランがマージした設計文書の「設計の結果」の表を
   実装のプランへ写し、検査のプランがスプリントの Pull Request をベースブランチへマージし、開発版のリリースプランが続けて流れる
5. リリース承認ゲート: キューの結果が `gate`（開発版の facts のステップ）なら、`sprint.json` の `リリース承認ゲート` のステージの `gate` に沿って
   承認資料（バージョンは `$O/8-release-state/version.json` の `base`）を添えて本番の承認（`ndf-gate:2`）を取る。利用者が回答したら、利用者に示した時点のキューの結果の `items` から
   開発版のリリースプランの行を選び、その行の `routes` にある回答に対応する `ndf plan next` をそのまま打つ（3 と同じ。引数は足さない）。変更を要求されたら 6 を打たない
6. 本番: `sv queue $O/10-release-prod.json` と `sv wait $O/10-release-prod.json`。先頭の `approve` が
   5 の記録を見て承認資料へ承認の記録を書き、出す PR は検査の報告から埋まる。最後のステップがクリーンアップを行う

- どこかで止まったら（CI の古い失敗・衝突・手動確認のマーカーの待ち・承認の証跡の無さ）、原因を片付けてから止まった結果 JSON の
  `next`（元の全プランと `--then` の区切りを保った `sv queue … --resume`）と、同じプランの並びで `sv wait` を打つ。プラン 1 本だけに
  `--resume` を付けて打つと後続のステージが戻らない。止まったプランは終えたステップから続き、後続の
  ステージは前のステージがすべて完了のときだけ流れる。承認の後に別のエントリポイントから入るステップ（`merge-approved`・`promote-approved`）
  は `--from <プラン名>=<ステップ>` を足す
- ステージの番号とプランのファイル名は `new sprint` の出力（`sprint.json` の `ステージ`）が正である
- `--state` を渡さないスプリントでは、リリース承認ゲートで
  `ndf release-steps answer --pr <リリースの PR> --answer approved --presented <提示した HEAD> --material-sha256 <提示した資料の SHA-256> --by user` を打つ（`sprint.json` の承認ゲートのステージの文が示す）
- 確定仕様化・振り返り・棚卸しは `normal` のプランが持たないため、supervisor で回す（[agent-layers.md](agent-layers.md) の表のマージ・仕上げの行）
- 本番の後に続けるコマンドは [relay.md](relay.md)、`pace: fast` と `pace: auto` の並びは [pace.md](pace.md) にある

**サブエージェントは、バックグラウンドの処理を残したまま応答を終えない。** 完了通知で再開はされるが、
**親には応答を終えた時点で 1 度「終わった」と通知が届き、途中の文面が結果として渡る**
（Claude Code 2.1.280 で実測。`codex exec` をバックグラウンドで起動して応答を終えたサブエージェントは、
約 2 秒後の完了通知で再開して報告を出し直し、親には通知が 2 回届いた）。親が 1 回目を
結果と読むと、報告の無いフェーズを受け取る。supervisor と worker は待ちで応答を終えない
（[agent-layers.md](agent-layers.md) の規則）。バックグラウンドの処理を起動した後は、同じ応答の中で
他の作業を進め、通知を受けてから次の作業へ進む。他の作業が無いまま待つときの手は #656 が扱う。
親の側の手は、受け取る層ごとに次のセクションが持つ。

### 中間通知を受けたとき

**中間通知**は、バックグラウンドの処理を残したまま応答を終えたサブエージェントについて届く 1 回目の
通知である。見分けは通知の注記（「background work of its own still running」「may be
interim」）で行う。

| 受け取る層 | 手 |
| --- | --- |
| conductor | **2 回目の通知を待ってから報告を読む。** conductor は応答を終えても次の通知で起動される |
| supervisor | **応答を終える前に、自分のバックグラウンドの処理として報告コピーの待ちを起動する。** 下のコマンドを `run_in_background: true` で起動し、完了通知で再開する |

**supervisor が「2 回目の通知を待つ」で応答を終えると止まる。** supervisor が起動した worker
は supervisor のバックグラウンドの子に数えられず、worker が後で終わっても、応答を終えた supervisor は
起動されない。自分で起動したバックグラウンドの Bash の完了通知なら、supervisor は再開する。

**worker の規則 5（バックグラウンドの処理を残したまま応答を終えない）は保つ。** 規則を守る worker では
中間通知は起きない。この手は、守れなかった worker（`Monitor` やバックグラウンドの待ちを残して応答を
終えた worker）への備えである。

**supervisor は worker を起動する前に、worker ごとに `ndf worker prepare --dir <作業ディレクトリ> --name <worker の名前>`
を 1 回打つ。** このコマンドが前の完了マーカーと結果ファイルを消し、報告を空にする。結果 JSON の `status` が `ok` のときだけ、
`metrics.paths.report` を `保存先`、`metrics.paths.done` を待つパスにする。前の worker の報告や完了マーカーが
残ったパスを渡すと、コピーの待ちがその完了マーカーに即座に反応し、今の worker の報告を待たずに終わる。

**待つのは完了マーカーのファイル `<保存先>.done` である。** worker
は `ndf worker append --report "<保存先>" --done` で、報告コピーを `保存先` の末尾へ書き、続けて空のファイル `<保存先>.done` を作る
（[agent-layers.md](agent-layers.md) の起動指示の `保存先`）。

```bash
# Bash の run_in_background: true で起動する（フォアグラウンドで打たない）。最後の 3600 が上限の秒数
bash -c 'until [ -e "$1.done" ]; do [ "$SECONDS" -lt "$2" ] || exit 124; sleep 5; done' _ "<保存先>" 3600; rc=$?; echo "exit=$rc"; exit "$rc"
```

| 終了コード | supervisor の動き |
| --- | --- |
| 0（`<保存先>.done` が現れた） | `ndf worker collect --report "<保存先>"` を打ち、`status` が `ok` なら `metrics.report`（最後の `## 作業の報告` から末尾まで）を報告として読み、フェーズを進める。`ok` でなければ「報告が無いまま終わったとき」の規則で扱う |
| 124（上限の 3600 秒に達した） | [interrupt-resume.md](interrupt-resume.md) の「supervisor の worker の点検」を 1 回行う。レートリミット中断でなければ「報告が無いまま終わったとき」の規則で `SendMessage` を送る |

- **worker の 2 回目の通知は、コピーを読んだ後に届いても読み直さない。** 同じ報告である
- 中間通知でない通知（報告の見出しが無く、バックグラウンドの処理も残っていない）は、今のまま
  「報告が無いまま終わったとき」の規則で扱う
- 待つ間に問い合わせを繰り返さない。起動は 1 回で、通知も 1 回である（「許す待ち方」）

### マージキューに入った PR

**マージキューの結果は、PR の状態とキューへの所属を 1 回の照会で読むループで待つ。** `ndf ci merge` は、PR をキューへ入れると
`ci_pending` で返り、その後のマージを待たない。キューから外れても PR は `OPEN` のままなので、PR の状態（`state`）だけでは
「キューで待っている」と「キューから外れた」を区別できない。そのため、キューへの所属（`isInMergeQueue`）も同じ照会で読む。

**同じキュー投入に対して待機ループを起動し直さない。** 1 回のキュー投入の待ちは、上限の 3600 秒を 1 本のループで使い切る。
起動し直すと上限が延び、待ちの費用（時間と照会の回数）が上限を越えて増える。照会の失敗が 1 回だけなら、同じ上限の中で次の照会を待つ。
利用者が入れ直すよう指示して PR をキューへ入れ直したときは、新しいキュー投入として、上限 3600 秒の新しいループを起動する。
前のループの残り時間は引き継がない。入れ直すかを決めるのは利用者なので、上限が延びるのは利用者が選んだ分だけである。

**照会の 1 回ごとに、残りの秒数を上限として課す。** GitHub が応答しなくても、ループは上限で終わる。上限は bash だけで課す。
`timeout` コマンドは macOS の標準環境に無いため使わない。照会をバックグラウンドで動かし、見張りの処理が残りの秒数を過ぎたら照会を止める。

```bash
# Bash の run_in_background: true で起動する（フォアグラウンドで打たない）。引数は所有者・リポジトリ・PR の番号・上限の秒数（3600）
bash -c 'f=0; while :; do t=$(($4-SECONDS)); [ "$t" -gt 0 ] || exit 124; s=$(gh api graphql -f query="query(\$o:String!,\$r:String!,\$n:Int!){repository(owner:\$o,name:\$r){pullRequest(number:\$n){state isInMergeQueue}}}" -f o="$1" -f r="$2" -F n="$3" -q ".data.repository.pullRequest | \"\(.state) \(.isInMergeQueue)\"" & p=$!; (trap "kill \$z 2>/dev/null; exit 0" TERM; sleep "$t" & z=$!; wait "$z"; kill "$p" 2>/dev/null) >/dev/null 2>&1 & w=$!; wait "$p"; c=$?; kill "$w" 2>/dev/null; exit "$c"); c=$?; [ "$SECONDS" -lt "$4" ] || exit 124; if [ "$c" -ne 0 ]; then f=$((f+1)); [ "$f" -lt 2 ] || exit 2; else f=0; case "$s" in "MERGED "*) exit 0;; "OPEN true") ;; *) echo "$s"; exit 3;; esac; fi; t=$(($4-SECONDS)); [ "$t" -gt 0 ] || exit 124; sleep $((t<60?t:60)); done' _ <所有者> <リポジトリ> <PR の番号> 3600; rc=$?; echo "exit=$rc"; exit "$rc"
```

| 終了コード | PR の状態 | 待った側がすること |
| --- | --- | --- |
| 0 | マージされた | マージを待っていた操作へ進む |
| 3（出力が `OPEN false`） | キューから外れ、開いたまま残った | 外れた理由を読む（下のエンジニア向けの補足）。キューへ入れ直してよいかは、呼び出し元の手順が決める |
| 3（出力が `CLOSED false`） | マージされずに閉じられた | マージしない。PR の URL を添えて、閉じられたことを報告する |
| 2 | GitHub を 2 回続けて読めなかった | ループを起動し直さず、読めない理由と PR の URL を報告する |
| 124 | 上限の 3600 秒を過ぎた（キューで待っているか、照会が応答しなかった） | ループを起動し直さず、上限まで待ってもマージされなかったことと PR の URL を報告する |

**待つ間は、そのマージに依存する操作だけを止め、ほかの作業を進める。** ループを起動したら、同じスプリントのマージに依存しない作業、
ほかのレーン、supervisor の作業へ進む（MVV の Value 5「速く届く」）。conductor 自身が進める作業を持たないときは、マージを待っていることを
オーガナイザーへ伝える。

#### エンジニア向けの補足

外れた理由と外した人は、次の照会で読める（[RemovedFromMergeQueueEvent](https://docs.github.com/en/graphql/reference/objects#removedfrommergequeueevent) ）。`reason` には、CI の失敗・衝突・手での取り外しなどが入り、`actor` は外した人かアプリである。

```bash
gh api graphql -f query='query($o:String!,$r:String!,$n:Int!){repository(owner:$o,name:$r){pullRequest(number:$n){timelineItems(last:1,itemTypes:[REMOVED_FROM_MERGE_QUEUE_EVENT]){nodes{... on RemovedFromMergeQueueEvent{createdAt reason actor{login}}}}}}}' -f o=<所有者> -f r=<リポジトリ> -F n=<PR の番号> -q '.data.repository.pullRequest.timelineItems.nodes'
```

見張りの処理は、照会ごとに残りの秒数の `sleep` を 1 回だけ起動し、眠り終えたら照会を止める。照会が先に終わると、見張りの処理へ TERM を送り、
見張りの処理は `trap` で自分の `sleep` を止めてから終わるので、処理は残らない。`sleep` の起動は照会 1 回につき 1 回で、照会が応答しなくても増えない。
macOS の標準の bash 3.2 には `wait -n` が無いため、照会と期限のどちらが先に終わったかは、この `trap` で扱う。
締切は、照会の回数や `sleep` の回数でなく、シェルの経過秒数 `SECONDS` で判定する。照会が成功しても、結果を読む前に同じ締切を確かめ、
上限を過ぎていれば結果によらず 124 で終わる。上限の後に届いた `MERGED` で、後続の工程を始めないためである。

照会は 60 秒ごとに 1 回で、上限の 3600 秒まで待っても約 60 回である。ループはバックグラウンドで動くので、待つ間に会話の文脈を読み直す呼び出しは増えない（上の「待ちの費用」）。

## バックグラウンドの作業を止める

**バックグラウンドの作業を止めるのは `TaskStop <task id>`。** task id は起動したときの応答と完了通知にある。
`pkill -f` / `pgrep -f` で止めたり、止まったかを確かめたりしない（上の「禁じる待ち方」と同じ理由で
一致しない。確かめる側の `grep -v pgrep` は、`pgrep` を含む待ちのコマンド行ごと結果から除く）。
止まったかは完了通知（`failed` / `killed`）で確かめる。

supervisor や `ndf plan queue` のような作業が残っていると、Stop hook（`relay-marker`）は次のセグメントのマーカー（`next.json`）を
書かず、残っている件数を知らせて応答を続けさせる（変更要求）。作業を止めずに終わりを待ってから `ndf-next` を出し直す。
監視（`ndf lanes wait`・`ndf plan wait`・`ndf ci watch` だけを実行するもの）は、残っていても切り替わる（[relay-background.md](relay-background.md) の「作業と監視を見分ける」）。

## hook

**Claude Code では、禁じる待ち方を hook が止める**（guard `sleep`・`process-wait`・`script-chain`・`read-repeat`。PreToolUse の
`Bash` と `Read` で動く）。止めたときは理由の欄に代わりの待ち方が出る。guard を外すのは環境変数 `NDF_HOOK_OFF`
（guard の名前をカンマでつなぐ・`all`）だけで、上限の秒は `contracts/limits/` から読む。

| 判定 | 止める条件 | 止め方 | 上限を変える |
| --- | --- | --- | --- |
| sleep | フォアグラウンド Bash で、コマンドの位置（先頭の代入語 `X=1` と、`timeout 590` / `nohup` / `env` などのラッパーのコマンドとその引数の後ろを含む）の `sleep` が `while` / `until` のループの本体にある（秒数によらず止める）か、ループの外か `for` の中で秒数が上限を超える（秒数が変数なら超えると読む）。コメント・引用・ヒアドキュメントの本文は見ず、コマンドの位置にある `bash -c` / `sh -c` / `zsh -c` / `dash -c` / `eval` の中身は入れ子 5 つまで見る（`echo bash -c ...` のような引数の中の語は見ない） | `NDF_HOOK_OFF=sleep` | `contracts/limits/hook.sleep.json`（既定 30 秒） |
| process-wait | Bash（フォアグラウンドでも `run_in_background: true` でも）で、`-f` を付けた `pgrep` / `pkill`（`--full`・`-af` のように束ねたフラグを含む）が `while` / `until` のループの条件か本体にある。`sleep` と同じく `bash -c` 系・`eval` の中身とラッパーのコマンドの後ろも見る。終わりは完了マーカーのファイルか `Monitor` で待つよう案内する | `NDF_HOOK_OFF=process-wait` | 無し |
| 連続 Read | 同じ `file_path`・`offset`・`limit` の Read が、ファイルの大きさ・更新時刻・inode が変わらないまま上限の回数に達する | `NDF_READ_REPEAT_GUARD=0` | `NDF_READ_REPEAT_LIMIT`（既定 3） |
| スイッチポイント | 寿命 5 分の supervisor（入力の `agent_type` が `ndf:supervisor`）が `cross-review` / `cross-refactoring` の Skill を起動し、自身の記録の今の文脈が最初の呼び出しの文脈の比以上ある（やり直しても止め続ける）。PreToolUse の `Skill` で動く | `NDF_SUPERVISOR_CUT_GUARD=0` | `NDF_SUPERVISOR_CUT_RATIO`（既定 1.5） |

- **sleep が止めないもの:** `run_in_background: true` の Bash、`Monitor` の中の `sleep`、ループの本体の
  外の上限以下の `sleep`、`for` のループの中の上限以下の `sleep`、末尾の `&` でバックグラウンドになる `sleep`（`sleep 30 >/tmp/x &` のようにリダイレクトを挟んでもよい。`sleep 30 && echo x &` のようなリストや、`(sleep 30) &`・`{ sleep 30; } &`・`while ...; do sleep 1; done &` のように sleep を囲む複合コマンドの全体がバックグラウンドになる形も含む。`bash -c 'sleep 30' &`・`eval 'sleep 30' &` のように `bash -c` / `eval` の外側がバックグラウンドになる形も含む。`2>&1` / `&>` の `&` はバックグラウンドと読まない）
- **process-wait が止めないもの:** ループの外の単発の `pgrep -f` / `pkill -f`、`-f` を付けない `pgrep` / `pkill`
  （`until ! pgrep -x dockerd; do sleep 1; done &` のようにループの中でも）、`pgrep -- -f` のように `--` の後ろの語と、
  `pgrep -d f x` のようにオプションの値になった語
- **判定が失敗したときは止めない**（入力が読めない・`jq` や `python3` が無い・記録を書けない）
- 文脈の量が運用上限以上の conductor の Tool の呼び出しは、guard `context-limit` が引継ぎに要るものを除いて止める
  （[context-window.md](context-window.md) の「運用上限で hook が止める」）。サブエージェント（入力に `agent_id` がある呼び出し）は
  判定しないので、supervisor は止めない。今のランタイムには、寿命 5 分の supervisor が長い文脈のまま収束ループを始めるのを
  止める guard が無い（#4233）。収束ループは、最初から寿命 1 時間の `ndf:supervisor-waits` で起動して通す
  （同じ文書の「supervisor の定義を選ぶ」）

**hook を置くのは Claude Code だけである。**

| ランタイム | 待ち方（#829） | 会話を切る（#830） | 理由 |
| --- | --- | --- | --- |
| Claude Code | hook ＋ この規約 | hook ＋ 再開コマンド | 代わりの待ち方（`Monitor` / `run_in_background` の通知）と会話の記録の場所を持つ |
| Codex | この規約だけ | 再開コマンドだけ | バックグラウンドの起動と完了通知が無く、1 回のフォアグラウンドのループが待ち方になる |
| Kiro | この規約だけ | 再開コマンドだけ | 実行前の hook は拒否しか返せず、既存の設計も実行前の hook を置いていない |
| agy | この規約だけ | 再開コマンドだけ | 実行前の hook は案内を記録へ積む形で、拒否の仕組みを使っていない |
