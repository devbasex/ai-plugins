# コマンドの見本: `ndf run`

`ndf run` に Issue の番号を渡したときに、利用者の端末に何が出るかを示す。Issue の番号・PR の番号・費用・パスは例である。中の動きは [自動開発の詳細設計書](../detail/run.md) にある。

```text
ndf run <Issue の番号>... [--concurrency <数>] [--release <patch|minor|major>] [--approve | --reject <理由>]
ndf run --report [<Issue の番号>...]
ndf run --status [<Issue の番号>...]
ndf run --stop <Issue の番号>...
```

出力は 2 つに分かれる。

| 出る先 | 中身 |
| --- | --- |
| 標準エラー | 途中の進み。1 行に 1 つ、`#<番号>` を頭に付けて出る。複数の Issue は同時に進むので、行が混ざる |
| 標準出力 | 最後の結果。端末なら表、パイプやファイルへの書き出しなら 1 行の JSON |

JSON にしたいときは `ndf --output-format=json run 101` のように、サブコマンドの前に書く。

## 1. 2 つの Issue が最後まで進む

```console
$ ndf run 101 102
片付け: 4 件（消さずに知らせるものは結果の warnings）
#101 モード light: 振る舞いを変えない局所の変更に当たる
#102 モード light: docs/ の文書だけの変更に当たる
#101 作業場所を作る
#102 作業場所を作る
#101 AI がコードを書く
#102 AI がコードを書く
#102 AI が文書の一式を実物に合わせる
#102 検査を流す
#101 AI が文書の一式を実物に合わせる
#101 検査を流す
#101 検査が 1 件落ちた → AI が失敗を直す（1/3 回目）
#102 AI が差分をレビューする
#102 PR を出す
#102 PR #211 を出した
#102 CI を待ってマージする
#101 検査を流す
#101 AI が差分をレビューする
#101 レビューで直すべき指摘が 1 件ある → AI が失敗を直す（2/3 回目）
#101 検査を流す
#101 AI が差分をレビューする
#101 PR を出す
#101 PR #210 を出した
#101 CI を待ってマージする
#102 本番へのデプロイの結果を待つ
#102 Issue を閉じて片付ける
#102 終わった: PR #211 をマージした
#101 本番へのデプロイの結果を待つ
#101 Issue を閉じて片付ける
#101 終わった: PR #210 をマージした
2 件の Issue をマージした

kind   name  result  pr   usd     docs
-----  ----  ------  ---  ------  ------------------------
issue  #101  done    210  0.9412  docs/app/detail/login.md
issue  #102  done    211  0.893   文書だけの変更

計数: done=2, stopped=0, skipped_closed=0, usd=1.8342, partial=0
警告: branch fix/typo を残した: どこにも push していないコミットが 2 件ある
```

- 最初の行は、始めに毎回行う片付けである。マージした PR と、マージせずに閉じて 14 日たった PR のブランチ・作業場所、リリースに入った退避先を消す。実行中の `ndf run` のものは残す（[作業場所の片付け](../detail/worktree.md#片付けのスクリプトndf-worktree-sweep)）。片付けが失敗しても Issue は進み、失敗は警告に載る
- `警告` は、消さずに残したものである。コミットして push するか捨てるかは利用者が決める。残したものが無ければ出ない

- `モード` の行は、始めに AI が選んだモードと理由である。初期開発でないリポジトリ（フェーズの設定が無いものを含む）で出る。初期開発のリポジトリは選ばずに `prototype` で進めるので、この行は出ない。選んだモードは JSON の `items` の `mode` と PR の本文の `Mode:` にも載る
- `#101` は検査に 1 度落ち、AI が直した後に検査からやり直している。レビューで直すべき指摘が出たときも、同じく直して検査からやり直す。直すのは 1 つの Issue につき 3 回までである
- `AI が差分をレビューする` は `light`・`standard`・`strict` で出る。`light` は 1 回、`standard`・`strict` は 2 回までレビューする。レビューの回数・直した回数と、どの回の指摘も（回の番号付き）は PR の本文の `Review:` に載る
- `docs` は、工程 `docs` で直した文書か、直さなかった理由である。`#102` は文書だけを変えたので、書き直す文書が無い
- AI が受け入れ条件の一部を満たせなかった Issue は、マージしても閉じず、`result` が `partial` になる。満たしていない条件は JSON の `items` の `unmet` と PR の本文に載り、要約の行に `（うち 1 件は満たしていない受け入れ条件が残り、Issue を開いたまま残した。残りは items の unmet）` が付く。計数の `done` は `partial` を含み、別に `partial=1` が出る
- 残りが確かめだけの Issue をもう一度流すと、どのマシンでも AI を起動せず、同じ `partial` で終わる。別のマシンで初めて流したときは、進み具合に `PR #<番号> がマージ済みで、残りは確かめだけなので流さない` が出る。続きを流すのはどんなときかは [残りの続きを流す](../detail/run.md#残りの続きを流す) にある
- 始める前に Issue が閉じていれば流さず、`result` が `skipped_closed` になる。要約の行に `（ほかに 1 件は Issue が閉じているので流していない）` が付き、計数の `skipped_closed` に数える（`done` には含めない）。理由は [マシン間の Issue のロック](../detail/run.md#マシン間の-issue-のロック) にある
- `usd` は AI の費用（USD）である

## 2. 途中で止まり、同じコマンドで続きから進む

`#103` の検査が、3 回直しても通らなかった場合である。止まるのは `#103` だけで、`#101` は最後まで進む。

```console
$ ndf run 101 103
片付け: 0 件（消さずに知らせるものは結果の warnings）
#101 作業場所を作る
#103 作業場所を作る
#101 AI がコードを書く
#103 AI がコードを書く
#103 検査を流す
#103 検査が 1 件落ちた → AI が失敗を直す（1/3 回目）
#103 検査を流す
#103 検査が 1 件落ちた → AI が失敗を直す（2/3 回目）
  （#101 の行は略す）
#103 検査を流す
#103 検査が 1 件落ちた → AI が失敗を直す（3/3 回目）
#103 検査を流す
#103 止まった（check）: 3 回直しても通らない: 検査が 1 件落ちた
#101 終わった: PR #210 をマージした
2 件のうち 1 件が止まった。理由を直して同じコマンドをもう一度実行すると続きから進む

kind   name  result   pr   usd     docs                      step   reason                                   worktree
-----  ----  -------  ---  ------  ------------------------  -----  ---------------------------------------  --------------------------------
issue  #101  done     210  0.9412  docs/app/detail/login.md  -      -                                        -
issue  #103  stopped  -    2.6107  -                         check  3 回直しても通らない: 検査が 1 件落ちた  /home/dev/app/.worktrees/run/103

計数: done=1, stopped=1, skipped_closed=0, usd=3.5519

停止理由: incomplete
  2 件のうち 1 件が止まった。理由を直して同じコマンドをもう一度実行すると続きから進む
```

止まった Issue の行は、止まった工程（`step`）・理由（`reason`）・途中のコードがある作業場所（`worktree`）を持つ。JSON では、止まった Issue が `gaps` にも並び、`cause.kind` が `incomplete` になる。

マージの後に本番へのデプロイが落ちたときは、`step` が `deploy` になり、Issue は開いたまま残る。理由に、マージした PR と、通らなかった届け先・workflow・コミットが出る。GitHub で workflow を実行し直して通してから同じコマンドを打つと、デプロイの確かめから進む。設定に待つデプロイが無ければ、この工程は何もせずに次へ進む（[本番へのデプロイの見届け](../detail/release.md#本番へのデプロイの見届け)）。

利用者は作業場所で原因を見て、Issue の本文か環境を直す。その後、同じコマンドを打つ。

```console
$ ndf run 101 103
片付け: 0 件（消さずに知らせるものは結果の warnings）
#101 は終わっている
#103 検査を流す
#103 AI が文書の一式を実物に合わせる
#103 PR を出す
#103 PR #212 を出した
#103 CI を待ってマージする
#103 本番へのデプロイの結果を待つ
#103 Issue を閉じて片付ける
#103 終わった: PR #212 をマージした
2 件の Issue をマージした

kind   name  result  pr   usd     docs
-----  ----  ------  ---  ------  -------------------------
issue  #101  done    210  0.9412  docs/app/detail/login.md
issue  #103  done    212  3.1875  docs/app/detail/export.md

計数: done=2, stopped=0, skipped_closed=0, usd=4.1287, partial=0
```

- 終わった `#101` は何もせず、前の結果をそのまま返す
- `#103` は、止まった工程 `check` から始まる。作業場所を作り直さず、AI にコードを書かせ直さない
- 直す回数の上限は、実行し直すたびに 0 から数える。費用と、`--report` で出す直した回数は前の実行の分を含む

## 3. 本番へのマージの承認で止まり、回答して続きから進む

承認が必要なリポジトリ（承認の明示の設定を先に見て、無いときだけフェーズで決める）では、本番へマージする前に 1 回だけ、人の承認を待って止まる。`standard`・`strict` のモードでは、テスト・実装・設計・レビューが済んだ実物がそろってから止まる。

```console
$ ndf --output-format=json run 106
片付け: 0 件（消さずに知らせるものは結果の warnings）
#106 モード standard: 機能の追加に当たる
#106 作業場所を作る
#106 AI がテストを先に書く
#106 AI がコードを書く
#106 AI が実装の後にモードを切り替えるか決める
#106 モード standard のまま進む: どの条件にも当たらない
#106 AI が実物から設計と仕様の変化の説明を書く
#106 検査を流す
#106 AI が設計と差分をまとめてレビューする
#106 AI がデプロイの前にモードを切り替えるか決める
#106 モード standard のまま進む: どの条件にも当たらない
#106 PR を出す
#106 PR #216 を出した
#106 検証ブランチへ出してデプロイを待つ
#106 本番へのマージの承認を待つ
#106 止まった（approve_merge）: 本番へのマージの承認を待っている。利用者が回答した後にだけ --approve（却下なら --reject <理由>）を添えると、同じコマンドで続きから進む
```

結果の `status` は `stopped`、`cause.kind` は `incomplete` で、終了コードは 6 である。止まった Issue の `items` の要素は次の形になる（JSON を読みやすく折り返し、一部を省いた）。

```json
{"kind": "issue", "name": "#106", "result": "waiting", "pr": 216, "usd": 1.9120, "mode": "standard",
 "step": "approve_merge", "reason": "本番へのマージの承認を待っている", "worktree": "/home/dev/app/.worktrees/run/106",
 "approval": {"what": "本番へのマージ", "pulls": ["https://github.com/example/app/pull/216"],
  "diff": "https://github.com/example/app/pull/216/files",
  "design": {"state": "known", "summary": "CSV の書き出しを非同期にした。捨てた案: … 前提: … 危険: …", "files": ["docs/app/design.md"]},
  "behavior_change": {"state": "known", "before": "1 万件の書き出しは画面が固まる", "after": "すぐに受け付け、できたら知らせる"},
  "verification": {"test_commit": {"state": "known", "commit": "3f2a…", "files": ["tests/test_export.py"]}}}}
```

- `approval` は、何を承認するか（`what`）と読む材料である。実物の差分（`diff`）・設計（`design`）・仕様の変化の説明（`behavior_change`）を 1 回で読む
- 影響する範囲（`impact`）・確認結果（`verification`）・未確認のこと（`unverified`）・元に戻す方法（`rollback`）・変更の量（`change_size`）・未検証の危険（`risks`）なども持つ。例: `"unverified": {"state": "none", "detail": "確かめていないことは無い"}`、`"rollback": {"state": "unavailable", "reason": "AI の回答に無い"}`
- 回答しないまま同じコマンドを打っても、同じ所で止まる

承認するなら `--approve` を添えて打つ。マージの工程から続く。

```console
$ ndf run 106 --approve
片付け: 0 件（消さずに知らせるものは結果の warnings）
#106 本番へのマージを承認した
#106 本番へのマージの承認を待つ
#106 CI を待ってマージする
  （以降は 1. と同じ）
```

却下するなら `--reject <理由>` を添える。AI は理由を受け取って実装を直し、設計とレビューもやり直して、もう一度承認を待って止まる（`hotfix`・`light` は作り直さずに止まる）。

```console
$ ndf run 106 --reject "書き出しの上限件数を決めていない"
片付け: 0 件（消さずに知らせるものは結果の warnings）
#106 本番へのマージを却下した
#106 本番へのマージの承認を待つ
#106 却下された: 書き出しの上限件数を決めていない → AI がコードを書く
#106 AI がコードを書く
  （以降は上と同じく、本番へのマージの承認で止まる）
```

承認を待っていない Issue を 1 つでも渡すと、どの Issue にも回答を書かず、引数の誤りで終わる。

人が GitHub でマージする設定（`merge.actor: human`）のリポジトリでは、承認を求めず、マージの工程で止まる。

```console
#106 止まった（merge）: GitHub で人が https://github.com/example/app/pull/216 をマージするのを待っている（NDF はマージしない）。済んだ後に、同じコマンドで続きから進む
```

`items` の `approval` には、上と同じ材料に、何を待つか（`on_github`）が加わる。`--approve`・`--reject` は受けず、引数の誤りで終わる。マージした後に `ndf run 106` を打つと、続きから進む。レビューで承認する設定（`approval.via: review`）では、同じ形で承認の工程（`approve_merge`）で止まり、PR の先頭がレビューで承認されるのを待つ。

## 4. `--release major` でバージョンを出す

すべての Issue がマージされた後に、バージョンを上げる PR を作り、CI を待ってマージし、CD がタグと GitHub Release を作り、設定のデプロイが通るまで待つ。バージョンを上げる工程は標準エラーに行を出さない。

```console
$ ndf --output-format=json run 104 --release major
片付け: 0 件（消さずに知らせるものは結果の warnings）
#104 作業場所を作る
#104 AI がコードを書く
#104 検査を流す
#104 AI が文書の一式を実物に合わせる
#104 PR を出す
#104 PR #213 を出した
#104 CI を待ってマージする
#104 本番へのデプロイの結果を待つ
#104 Issue を閉じて片付ける
#104 終わった: PR #213 をマージした
{"tool": "run", "status": "ok", "summary": "1 件の Issue をマージした", "items": [{"kind": "issue", "name": "#104", "result": "done", "pr": 213, "usd": 0.7021, "docs": "docs/app/detail/login.md, docs/app/design.md"}], "metrics": {"done": 1, "stopped": 0, "usd": 0.7021, "release": {"version": "2.0.0", "pr": "https://github.com/example/app/pull/214", "release": "https://github.com/example/app/releases/tag/v2.0.0", "debt": {"net_lines": 412, "complex": 6, "duplicates": 37, "hot": [["src/app/login.py", 4]], "unmeasured": [], "exceeded": ["複雑度 15 超の関数が +2 個（上限 0 個）", "コードの行数が +412 行（上限 300 行）", "1 個のファイルを 3 本より多い PR が触った"], "issue": "https://github.com/example/app/issues/215"}}}}
```

`metrics.release` が、出したバージョン・バージョンを上げた PR・GitHub Release の URL を持つ。`debt` は前のバージョンから測った負債で、上限を超えたので `exceeded` に理由が並び、リファクタリングの Issue（`issue`）を起票した。超えなければ `exceeded` は空で、`issue` は空文字である。`unmeasured` は測れなかった指標と理由で、あっても止まらない。端末の表では URL が途中で切れるので、URL を使うときは JSON で受ける。

Issue の番号を省くと、リリースだけを行う。

```console
$ ndf --output-format=json run --release patch
片付け: 0 件（消さずに知らせるものは結果の warnings）
{"tool": "run", "status": "ok", "summary": "リリースした", "items": [], "metrics": {"done": 0, "stopped": 0, "usd": 0, "release": {"version": "2.0.0", "pr": "https://github.com/example/app/pull/214", "release": "https://github.com/example/app/releases/tag/v2.0.0"}}}
```

この例は、前のリリースの後にマージされた PR が無い場合である。新しいバージョンを作らず、今のバージョンの情報を返す。

リリースの途中で止まったとき（CI が通らない、CD が失敗したなど）は、`status` が `stopped`、`cause.kind` が `unknown` になり、終了コードは 1 である。原因を直して同じコマンドを打つと、GitHub の状態から続きの位置を決める。開いている PR があれば CI の待ちから、マージ済みなら CD の待ちから進み、同じバージョンを 2 度作らない。本番ブランチを開発のブランチへ戻せずに止まったときは、理由に戻す PR の URL が出て、次の実行が始めに戻してから進む。同じ Issue の番号で実行し直しても、出したバージョンを出し直さない。

## 5. `--report` で時間と費用を集計する

工程を進めず、記録だけを読んで Issue ごとの時間と費用を出す。番号を省くと記録のある全件である。

```console
$ ndf run --report
3 件の Issue の時間の内訳と費用と手戻り率を集計した

Issue  結果     PR   着手からマージ  費用（USD）  直した回数  止まりから再開     原因の PR  工程ごと（分）                                                               時間の内訳（分）                                       バージョン
-----  -------  ---  --------------  -----------  ----------  -----------------  ---------  ---------------------------------------------------------------------------  -----------------------------------------------------  ----------
#101   done     210  48.6 分         0.9412       2           -                  -          prepare=0.4 build=12.1 docs=4.0 check=4.8 fix=9.9 review=3.0 pr=0.3 merge=15.2 close=0.2  ai=29.0 check=4.8 ci=6.1 queue=9.1 stopped=0.1 other=0.5  3.4.0
#103   done     212  1530.2 分       3.1875       3           1440.0 分 29.5 分  #198       prepare=0.4 build=10.9 docs=3.8 check=8.5 fix=22.3 review=1.8 pr=0.3 merge=12.6 close=0.2  ai=38.8 check=8.5 ci=4.0 queue=8.6 stopped=1469.4 other=0.9  3.4.0
#105   stopped  215  -               0.7021       0           -                  -          prepare=0.3 build=9.4 docs=3.5 check=2.1 review=1.6 pr=0.3                    ai=14.5 check=2.1 stopped=0.2 other=0.6                3.5.0

計数: issues=3, merged=2, lead_seconds_median=47364.0, usd_median=2.0644, rework=1, rework_rate=0.5, resumes=2, resume_seconds_median=44085.0, usd=4.8308, stopped=1, stopped_usd=0.7021, usd_estimated=0.35, breakdown_seconds={...}, by_version=[{version=3.4.0, issues=2, ...}, {version=3.5.0, issues=1, ...}]
```

- 着手からマージまでは、最初の工程の始まりから `merge` が通った時までである。人が止めて置いた時間も含むので、`#103` は長い。時間の内訳を見ると、その大半が止まり（`stopped`）で、承認の回答の待ちなら `human` に分かれる
- `merge` の時間は、CI の待ち（`ci`）とマージされるまでの merge queue の待ち（`queue`）に分かれる
- `#105` は止めた記録なので、着手からマージまでが空になる。止めた工程のそこまでの費用も `usd` に入り、`stopped_usd` に数える。費用を読めずに見込みで数えた分は `usd_estimated` に出る
- 中央値は、マージまで通った Issue（ここでは `#101` と `#103`）だけで計算する
- 止まりから再開までは、止まってから同じ番号でもう一度実行されるまでの時間で、再開のたびに 1 つ並ぶ。`resume_seconds_median` は、その全部の中央値である。承認待ちと、まだ再開していない止まりは数えない
- 手戻り率（`rework_rate`）は、マージまで通った Issue のうち、PR の本文に `Caused-by: #<番号>` の行で原因の PR を書いたもの（ここでは PR 198 の手戻りを直した `#103`）の割合である。書かれていない PR は手戻りに数えないだけで、工程は止めない
- `by_version` は、最後の工程を行った NDF のバージョンごとに同じ計数を出す。バージョンを記録していない前の記録は `version` が空になる

`--release` で作るバージョンを上げる PR の本文にも、そのリリースに入った Issue の着手からマージまでの時間と費用の中央値が `## ndf run の実測` として載る。

## 6. `--status` で進み具合を読む

工程を進めず、AI も呼ばずに、記録だけを読んで Issue ごとの今の状態を出す。`ndf run` が流れている途中に、別の端末やプロセスから打てる。番号を省くと記録のある全件である。

```console
$ ndf run --status
4 件の Issue の進み具合を出した

Issue  状態     工程            理由                                    PR   費用（USD）  最後に変わった時刻
-----  -------  --------------  --------------------------------------  ---  -----------  -------------------------
#101   done     -               -                                       210  0.9412       2026-12-13T02:41:07+00:00
#103   running  merge           -                                       212  1.2050       2026-12-13T03:05:44+00:00
#106   waiting  approve_merge   本番へのマージの承認を待っている        216  1.9120       2026-12-13T02:58:19+00:00
#107   lost     check           -                                       -    0.4410       2026-12-13T01:12:30+00:00

計数: status_version=1, issues=4
```

- `#106` のように人の答えを待っているものは `waiting` で、JSON では `items[].approval` に何を承認するかと読む材料が入る
- `#107` は記録が進行中のまま、進めていたプロセスが無い（落ちた・Ctrl+C で止めた）ので `lost` になる。同じ番号で `ndf run 107` を打ち直すと続きから進む
- 終了コードはいつも 0 である
- Issue を 1 件だけ指すと（`ndf run --status 107`）、表に `工程ごと` の列（`prepare=done build=done check=failed …`）が増え、JSON の `items[].step_progress` に工程ごとの状態・始まり・秒・やり直した回数と、失敗した工程の出力の末尾が入る（[詳細設計書](../detail/run-status.md#1-件の工程ごとの経過)）
- `--detach` で動かしている Issue には、JSON の `items[].tmux` につなぐコマンド（例 `tmux -L ndf-run-app-1 attach -t =ndf-run-app-1`）が入る
- ログインが無い・利用上限などで止まった Issue には、JSON の `items[].stop` に停止理由の種類と値（例 `{"kind": "usage_limit", "resets_at": "2026-12-13T15:00+09:00", ...}`）が入る。始める前に止まって記録の無い Issue も、`stopped` の行で出る（種類の一覧は [詳細設計書](../detail/run.md#停止理由を種類で読む)）

## 7. `--detach` で会話と分離して動かす

会話が止まっても進み続けるように、tmux のセッションの中で動かしてすぐに戻る。進み具合は `--status`、画面は返したコマンドでつないで見る。

```console
$ ndf run 101 102 --detach
tmux のセッション ndf-run-app-1 で ndf run を動かし始めた。進み具合は ndf run --status、画面は tmux -L ndf-run-app-1 attach -t =ndf-run-app-1
```

- tmux が無ければ起動せず、入れ方を添えて依存の欠け（終了コード 69）で終わる
- 同じ Issue を動かしているセッションがあれば、新しく起動せずに止まる
- セッションの中の `ndf run` は、ログインしていない・別の設定のディレクトリを見ているときは、どの Issue も始めずに止まる。異常で終われば決めた回数まで同じ引数で起動し直す。どちらで止まっても、セッションが閉じた後に `--status` で理由を読める
- 流している途中に NDF を新しいバージョンへ上げると、セッションの中の `ndf run` は次の工程を始める前に止まり、新しいバージョンの `bin/ndf` で同じ引数のまま起動し直して続きから進む。この起動し直しは回数に数えない

## 8. `--stop` で流している Issue を止める

`ndf run 101 102 --detach` を流している途中に、#101 だけを止める。AI と検査が動き続けて費用が増えないよう、その Issue の子のプロセスもすぐ止める。別の端末やプロセスから打つ。

```console
$ ndf run --stop 101 105
2 件のうち 1 件を止めた

kind   name  result           reason                                           children
-----  ----  ---------------  -----------------------------------------------  --------
issue  #101  stopped_by_user  人が ndf run --stop で止めた。同じ番号でもう一…  48211
issue  #105  not_running      動いていない（状態: done）ので何もしていない     -

計数: issues=2, stopped_by_user=1
```

- `children` は止めた子（AI と検査のコマンド）のプロセスの組の番号である
- `#102` は同じセッションのまま最後まで進む。`--status` では `#101` が `stopped_by_user` と出て、失敗で止まった `stopped`・落ちた `lost` と見分けられる
- 後で `ndf run 101` を打つと、止まった工程から続く
- 流している側が決めた秒のうちに止まりを記録しなければ `requested` を返し、次の工程の境目で止まる
- 止めて Issue が残らなくなった `--detach` のセッションは閉じる
- 別のホストで動いている Issue は止められず、`refused` を返して前提が無い（終了コード 3）で終わる。ほかは終了コード 0 である

## 終了コード

| 終わり方 | `status` | `cause.kind` | 終了コード |
| --- | --- | --- | --- |
| すべての Issue が終わり、リリースも済んだ | `ok` | - | 0 |
| 止まった Issue か、承認を待つ Issue がある | `stopped` | `incomplete` | 6 |
| リリースに失敗した | `stopped` | `unknown` | 1 |
| NDF の導入に新しいバージョンがあり、次の工程を始めずに終えた（`metrics.relaunch` に新しい `bin/ndf`） | `stopped` | `relaunch` | 76 |
