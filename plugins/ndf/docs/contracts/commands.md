# サブコマンドの引数と結果

<!-- ndf check --write-spec が生成する。手で直さない（SSOT は各節の出典） -->

`ndf <サブコマンド>` の引数と結果である。どのサブコマンドも結果 JSON（`contracts/schemas/result.schema.json`）を標準出力の最後の 1 行に出す。SSOT はサブコマンドの表（`src/ndf/cli.py` の `COMMANDS`）・各サブコマンドの引数の定義・手書きの引数の表（`contracts/domains/manual-args.json`）・結果のスキーマ。終了コードと停止理由は [終了コードと停止理由](exit-codes.md) にある

## `ndf answer`

内部（予告なく変えてよい）。[引数のスキーマ](../../contracts/schemas/io/answer.args.schema.json)・[結果のスキーマ](../../contracts/schemas/io/answer.result.schema.json)

| 呼び方 | 引数 |
| --- | --- |
| `ndf answer` | `machine_id`（string・必須・位置）: 回答するステートマシンの ID<br>`--gate`（string・必須）: 質問の id（承認ゲートの結果の metrics.gate.id）<br>`--result`（string・必須）: 回答の語（承認ゲートの結果の routes のキー）<br>`--reason`（string・必須）<br>`--by`（string・必須）: 回答した者（human・conductor・organizer か service:<主体>）<br>`--key`（string・必須）: 冪等のキー（同じキーの回答し直しは書かない）<br>`--notes`（string・任意）: 変更要求（request_changes）の指摘ファイル<br>`--head`（string・任意）: 見た PR の head の SHA<br>`--material-sha256`（string・任意）: 見た承認資料の sha256<br>`--body-sha256`（string・任意）: 見た PR の本文の sha256（#4446）<br>`--title-sha256`（string・任意）: 見た PR の題の sha256（承認の質問の文は題から作る。#4446）<br>`--presentation`（string・任意）: 利用者に示した承認資料を識別する値。提示時に承認対象の PR が特定され、routes にこの値が入っている場合は必須。提示時のコマンドから値をそのまま渡す（資料を出し直すと変わる）<br>`--drop`（array of integer・任意）: 設計承認ゲートで外す課題の番号<br>`--require-presented`（boolean・任意）: 提示した質問の routes が持つ値がそろっていなければ断る<br>`--cwd`（string・任意）: 対象のリポジトリの中の位置（既定はカレントディレクトリ） |

結果の `metrics`: `carried_row`（string か null）・`gate`（object か string）・`gate_id`（string）・`head`（string）・`machine_id`（string）・`move`（string）・`release_request`（object）・`replayed`（boolean）・`rev`（integer）・`seqs`（array of integer）・`stage`（string）・`state`（string か null）・`step`（string）。`items` の要素: `answer`（string）・`at`（string）・`base`（string か null）・`by`（string）・`gate`（string か null）・`gate_id`（string か null）・`head`（string か null）・`key`（string）・`kind`（string）・`notes`（string か null）・`pr`（integer か null）・`reason`（string か null）・`seq`（integer）・`source`（string）・`stage`（string か null）・`step`（string か null）

## `ndf ask`

公開。外の呼び手が頼ってよい呼び方は `ndf ask answer`・`ndf ask list`・`ndf ask retract`・`ndf ask show` だけで、ほかは内部（予告なく変えてよい）。[引数のスキーマ](../../contracts/schemas/io/ask.args.schema.json)・[結果のスキーマ](../../contracts/schemas/io/ask.result.schema.json)

| 呼び方 | 引数 |
| --- | --- |
| `ndf ask answer` | `id`（string・必須・位置）: 質問の ID<br>`--option`（string・任意）: 選んだ選択肢の名前<br>`--note`（string・任意）: 回答の文。どの選択肢でもない回答は、これだけを渡す<br>`--by`（string・任意）: 回答した人の名前 |
| `ndf ask list` | `--all`（boolean・任意）: 回答済みと取り下げたものも並べる |
| `ndf ask open` | `--file`（string・任意）: 質問の JSON のファイル（形は schemas/ask.schema.json の input）。省けば標準入力 |
| `ndf ask retract` | `id`（string・必須・位置）: 質問の ID<br>`--reason`（string・必須）: 取り下げる理由 |
| `ndf ask show` | `id`（string・必須・位置）: 質問の ID |
| `ndf ask wait` | `id`（string・必須・位置）: 質問の ID |

結果の `metrics`: `applied`（boolean）・`ask_user_question`（object）・`ask_version`（integer）・`delivered`（boolean）・`missing`（array of string）・`receiver`（—）・`woke_by`（—）。`items` の要素: 決まった項目を持たない

## `ndf check`

内部（予告なく変えてよい）。[引数のスキーマ](../../contracts/schemas/io/check.args.schema.json)・[結果のスキーマ](../../contracts/schemas/io/check.result.schema.json)

| 呼び方 | 引数 |
| --- | --- |
| `ndf check` | `--only`（array of string・任意）: この規則の指摘だけを違反にする（繰り返せる）<br>`--write-spec`（boolean・任意）: 規約の生成物（コントラクトのページと引数のスキーマ）を書き、減った件数へラチェットの基準を下げてから検査する<br>`--ratchet-base`（string・任意）: ラチェットの基準が、この commit の基準より上がっていないかも見る |

結果の `metrics`: `budget`（object）・`files`（integer）・`findings`（object）・`written`（integer）。`items` の要素: `detail`（string）・`line`（integer）・`path`（string）・`rule`（string）

## `ndf ci`

内部（予告なく変えてよい）。[引数のスキーマ](../../contracts/schemas/io/ci.args.schema.json)・[結果のスキーマ](../../contracts/schemas/io/ci.result.schema.json)

| 呼び方 | 引数 |
| --- | --- |
| `ndf ci answer` | `--branch`（string・必須）: PR の head のブランチ<br>`--repo`（string・任意）: <所有者>/<リポジトリ>。省けば作業場所の origin<br>`--answer-record`（string・必須）: ndf plan next --answer が書いた回答の記録<br>`--presented`（string・必須）: 承認待ちのステップが書いた承認の対象のファイル |
| `ndf ci ask` | `--branch`（string・必須）: PR の head のブランチ<br>`--repo`（string・任意）: <所有者>/<リポジトリ>。省けば作業場所の origin<br>`--presented-out`（string・必須）: 承認の対象を書くファイル（ndf ci answer が読む） |
| `ndf ci merge` | `--branch`（string・任意）: PR の head のブランチ（作業場所の HEAD を添える）。PR は --branch・--pr・--pr-head のどれかで指定する。--branch は --pr と組で渡せる（番号の PR がこのブランチのものかを確かめる）。--pr-head とは同時に使えない<br>`--pr`（integer・任意）: PR の番号。--branch か --base を添えると、まず PR がその指定に合うかを確かめる。head のブランチ名かマージ先が指定と違う PR、フォークからの PR、マージされずに閉じた PR は refused で止まる。--branch と --base を両方省くと、この確かめを省く。確かめを通った後も、省いた後も、次に PR がマージ済みかを調べる。マージ済みの場合はマージ操作を省く。--verify-merged の指定がなければ ok を返す。指定があれば、承認した HEAD とマージ先に PR が合うかを確かめ、違えば refused を返す。作業場所が無いときは、--branch を省き、--pr と --repo を渡す<br>`--pr-head`（string・任意）: PR の head のブランチ名（作業場所の HEAD は添えない）。フォークの同名ブランチの PR も候補に数え、同じリポジトリの開いた PR がちょうど 1 件のときだけ選ぶ。決められなければ `--repo <所有者>/<リポジトリ> --pr <番号>` で打ち直す。--branch・--pr と同時に使えない<br>`--match-head-commit`（string・任意）: PR の head がこの SHA（7〜40 桁の 16 進）で始まるときだけマージする。--pr か --pr-head と組で渡す<br>`--base`（string・任意）: 期待するマージ先。対象の PR のマージ先が違えばマージしない<br>`--repo`（string・任意）: <所有者>/<リポジトリ>。省けば作業場所の origin<br>`--method`（string・任意）: マージの方式（squash・merge・rebase）。ほかの値は invalid で止まる。指定した方式は、マージ先で許可されている必要がある。merge queue では、キューに設定済みの方式でマージする。--require-method を併用すると、その方式が --method と一致する場合に限ってキューへ入れる。省けば基底のブランチで許された方式の先頭<br>`--require-method`（boolean・任意）: merge queue に入れる場合も --method の方式でのマージを求める。キューに設定された方式が違う（読めない）ときは、キューへ入れずに止める。規則の無い strict の早送りでは、--method が設定の merge.commit と同じことも求める。--method と組で渡す<br>`--reviewed`（string・任意）: レビューを経たコミットの SHA。違えばマージしない。--branch を指定したときは作業場所の HEAD と比べる。開いている PR を --pr か --pr-head で選んだときは PR の HEAD と比べる。マージ済みの PR はこの確かめをせずに ok を返すので、承認時の HEAD とマージ先を確かめるには --verify-merged を使う<br>`--production-gate`（string・任意・既定 `"stop"`・値 `stop`・`defer`・`stale`）: ndf ci merge が承認を求める PR に、有効な承認の証跡が無いときの終え方。stop は承認待ちで止まる、defer はマージせずに ok を返す、stale は approval_stale で止まる。承認の証跡を探さない PR（工程の外の PR、本番へ自動で届かないマージ先、設定を読めないマージ先）は、証跡が無いことを理由に止まらない。stale を指定すると、CD が扱う PR は、古い MVV の判定が残っていないかも確かめる<br>`--approved-head`（string・任意）: 工程の承認ゲートで承認した HEAD（--approved-base と組で渡す）<br>`--approved-base`（string・任意）: 工程の承認ゲートで承認したマージ先<br>`--presented-out`（string・任意）: stop で止まるときに承認の対象を書くファイル（ndf ci answer が読む）<br>`--verify-merged`（boolean・任意）: --pr・--approved-head・--approved-base と組で渡す。指定した PR がマージ済みの場合も、HEAD とマージ先が承認時の値と同じかを確かめる。値が違えば refused で止まる<br>`--required`（array of string・任意）: マージの前に、マージする HEAD の結論を待つ必須のチェック。渡さなければ待たない<br>`--test`（array of string・任意）: --required で待つときのテストのチェックの名前<br>`--budget`（number・任意）: --required で待つ合計の秒<br>`--no-checks`（number・任意）: PR の HEAD のチェックの一覧が空のまま待つ上限の秒。過ぎたら PR を読み直し、衝突していれば衝突の停止理由で止まり、していなければ CI が始まらない停止理由で止まる。省けば作業場所のプロジェクトの設定の ci.no_checks_seconds、無ければ上限の設定 ci.no-checks<br>`--approved-config`（string・任意）: 提示が固定したマージ先の設定のバージョン（blob の oid）。今の設定と違えば、承認が要るかによらず approval_stale で止まる（#4795）<br>`--presentation`（integer・任意）: 提示のコメントの ID（--approval と組で渡す。release-steps present・answer が返す）<br>`--approval`（integer・任意）: 承認した回答の SSOT のコメントの ID。今の有効な最新の承認でなければ approval_stale で止まる（--approved-config も渡す）<br>`--requeue`（boolean・任意）: キューの待ちの期限の後に入れ直す（再投入の回数の上限と稼働状況の回復は、付けなくても同じく確かめる）<br>`--queued-at`（string・任意）: 失効した PR を外せなかった結果の next が渡す、外そうとしたキューの項目の追加時刻。今の項目の追加時刻が違えば外さずに状態を返す |
| `ndf ci watch` | `--pr`（integer・必須）<br>`--repo`（string・任意）: <所有者>/<リポジトリ>。省けば作業場所の origin<br>`--required`（array of string・任意）: 待つ必須のチェック（1 つの --required に 1 つの名前。カンマでつながない）。省けば作業場所の設定の ci.required_checks<br>`--test`（array of string・任意）: テストのチェックの名前（分割ジョブも数える）<br>`--budget`（number・必須）: 待ちの合計の秒（ランナーの割り当ての待ちは数えない）<br>`--no-checks`（number・任意）: PR の HEAD のチェックの一覧が空のまま待つ上限の秒。過ぎたら PR を読み直し、衝突していれば衝突の停止理由で止まり、していなければ CI が始まらない停止理由で止まる。省けば作業場所のプロジェクトの設定の ci.no_checks_seconds、無ければ上限の設定 ci.no-checks<br>`--after-merge`（boolean・任意）: マージの段階が落ちた後の判定<br>`--merge-failed`（array of string・任意）: マージの段階が落ちたと読んだチェックの名前<br>`--head`（string・任意）: 待つ PR の HEAD の SHA。チェック結果はこの SHA のものだけを読み、作業場所の HEAD は追わない。待ちの開始時と、必須チェックが通った時点に PR の HEAD を読み、この SHA と違えば approval_stale を返す。必須チェックが通った起動は、approval_stale を返す場合も含めて PR の取得が 1 回増える（REST の上限に当たって GraphQL で読み替えるときは、API の要求がさらに 1 回増える）<br>`--base`（string・任意）: PR の期待するマージ先。--head と組で渡す（無ければ invalid）。--head と同じ PR の取得で確かめ、マージ先が違えば approval_stale、このマージ先と衝突していれば（REST の mergeable が false。GraphQL では CONFLICTING）base_conflict を返す。HEAD とマージ先の違いは衝突より先に返す。マージされずに閉じた PR は precondition を返し、マージ済みの PR は衝突の有無を読まず待たない。必須チェックが通った時点で GitHub が衝突の有無を計算中（REST の mergeable が null。GraphQL では UNKNOWN）なら、決まるまで --budget の残りで PR を読み直し（読み直すたびに取得が 1 回増える。読み直す前に、待っている対象と残りの秒を標準エラーへ出す）、決まらなければ infra_wait を返す |

結果の `metrics`: `answer`（string）・`approved_by`（string）・`behind`（const true）・`elapsed`（number）・`failed_test_reads`（array of object）・`failed_tests`（array of string）・`gate`（const "production-merge"）・`junit_artifacts`（string）・`log_error`（string）・`merge`（string）・`presented_id`（string）・`production`（boolean）・`queued_for`（number）・`rounds`（integer）・`test_files`（array of string）・`verdict`（string）・`written`（boolean）。`items` の要素: `job`（integer）・`kind`（string）・`merge_sha`（string）・`name`（string）・`number`（integer）・`result`（string）・`test`（boolean）

## `ndf contracts`

内部（予告なく変えてよい）。[引数のスキーマ](../../contracts/schemas/io/contracts.args.schema.json)・[結果のスキーマ](../../contracts/schemas/io/contracts.result.schema.json)

| 呼び方 | 引数 |
| --- | --- |
| `ndf contracts check` | 引数を受けない |
| `ndf contracts emit` | `--tool`（string・必須）<br>`--status`（string・必須・値 `ok`・`gate`・`stopped`）<br>`--summary`（string・必須）<br>`--cause`（array of string・任意）<br>`--cause-instance`（string・任意）<br>`--retry-after`（number・任意）<br>`--route`（array of array of string・任意）: CMD は {"argv": ["ndf", ...]} の JSON。- なら何も打たない<br>`--gap`（array of array of string・任意）<br>`--item`（array of string・任意）: items の 1 要素（JSON のオブジェクト）<br>`--metrics`（string・任意）: metrics（JSON のオブジェクト）<br>`--next`（string・任意）: 次に打つコマンド（{"argv": ["ndf", ...], "ask": [...]} の JSON）<br>`--outputs`（string・任意）: 工程どうしで渡す値（JSON のオブジェクト）<br>`--run-id`（string・任意）<br>`--presentation-path`（string・任意）<br>`--code`（integer・任意）: 終了コード（省けば status と cause.kind から決める）<br>`--out`（string・任意）: 結果を 1 行で書くファイル（形が合うときだけ書く） |
| `ndf contracts fact-ids` | `table`（string・必須・位置）<br>`where`（array of string・任意・位置） |
| `ndf contracts fact-value` | `table`（string・必須・位置）<br>`id`（string・必須・位置）<br>`column`（string・必須・位置） |

結果の `metrics`: `fact_tables`（integer）。`items` の要素: `kind`（const "violation"）・`reason`（string）

## `ndf cross-review`

内部（予告なく変えてよい）。[引数のスキーマ](../../contracts/schemas/io/cross-review.args.schema.json)・[結果のスキーマ](../../contracts/schemas/io/cross-review.result.schema.json)

| 呼び方 | 引数 |
| --- | --- |
| `ndf cross-review check-worktree` | `worktree`（string・必須・位置） |
| `ndf cross-review finish` | `--summary`（string・必須）<br>`--findings`（string・任意） |
| `ndf cross-review fix-gate` | `--state-dir`（string・任意）: 状態の保存先。省くと保存先の表の行 cross-review-state（メインディレクトリの下）の <所有者>/<リポジトリ>/pr-<元の番号>/ に置き、対象のリポジトリは --repo か作業場所の origin から決める<br>`--pr`（integer・必須）<br>`--repo`（string・任意）: --state-dir を省いたときの対象のリポジトリ（<所有者>/<リポジトリ>）。作業場所の origin より優先する<br>`--findings`（string・任意） |
| `ndf cross-review head` | `--pr`（integer・必須）<br>`--repo`（string・任意） |
| `ndf cross-review lock` | `worktree`（string・必須・位置）<br>`--pr`（integer・必須）<br>`--tool`（string・任意・既定 `"cross-review"`） |
| `ndf cross-review merge-fix` | `--state-dir`（string・任意）: 状態の保存先。省くと保存先の表の行 cross-review-state（メインディレクトリの下）の <所有者>/<リポジトリ>/pr-<元の番号>/ に置き、対象のリポジトリは --repo か作業場所の origin から決める<br>`--pr`（integer・必須）<br>`--repo`（string・任意）: --state-dir を省いたときの対象のリポジトリ（<所有者>/<リポジトリ>）。作業場所の origin より優先する<br>`--file`（string・必須）<br>`--findings`（string・任意） |
| `ndf cross-review push-fix` | `worktree`（string・必須・位置）<br>`--branch`（string・必須）<br>`--commit`（string・任意） |
| `ndf cross-review release` | `worktree`（string・必須・位置）<br>`--repo-dir`（string・必須） |
| `ndf cross-review report` | `--state-dir`（string・任意）: 状態の保存先。省くと保存先の表の行 cross-review-state（メインディレクトリの下）の <所有者>/<リポジトリ>/pr-<元の番号>/ に置き、対象のリポジトリは --repo か作業場所の origin から決める<br>`--pr`（integer・必須）<br>`--repo`（string・任意）: --state-dir を省いたときの対象のリポジトリ（<所有者>/<リポジトリ>）。作業場所の origin より優先する |
| `ndf cross-review review-scope` | `worktree`（string・必須・位置）<br>`--purpose`（string・必須）<br>`--base`（string・必須）<br>`--reviewer`（array of string・任意）<br>`--state-dir`（string・任意）: 状態の保存先。省くと保存先の表の行 cross-review-state（メインディレクトリの下）の <所有者>/<リポジトリ>/pr-<元の番号>/ に置き、対象のリポジトリは --repo か作業場所の origin から決める<br>`--pr`（integer・必須）<br>`--repo`（string・任意）: --state-dir を省いたときの対象のリポジトリ（<所有者>/<リポジトリ>）。作業場所の origin より優先する |
| `ndf cross-review run` | `--pr`（integer・`--pr-base` とどちらか一方が必須）<br>`--pr-base`（string・`--pr` とどちらか一方が必須）: --pr の代わりに渡す。head が --branch（省くと作業場所のブランチ）でこのマージ先へ出した、対象のリポジトリの開いた PR を選ぶ。選べなければ相手役を起動せずに precondition で停止する<br>`--state-dir`（string・任意）: 状態の保存先。省くと保存先の表の行 cross-review-state（メインディレクトリの下）の <所有者>/<リポジトリ>/pr-<元の番号>/ に置き、対象のリポジトリは --repo か作業場所の origin から決める<br>`--base`（string・必須）<br>`--worktree`（string・任意）<br>`--branch`（string・任意）<br>`--purpose`（string・任意・既定 `"cross-review"`）<br>`--reviewer`（array of string・任意）<br>`--max-rounds`（integer・任意）<br>`--gate-rejections`（integer・任意・既定 `0`）: その PR の承認ゲートの変更要求の回数。予備延長枠（延長ラウンドの上限）に足す<br>`--round-pool`（string・任意）: ラウンドを数える区分の名前（半角英数字・`.`・`-`・`_` の 1〜64 文字）。通常ラウンドと延長ラウンドを指定した区分で数える。省略時は区分名が記録されていないラウンドを数える。判定待ちのラウンドを再開するときは、そのラウンドに記録された区分で数える。承認ゲートの変更要求の回数（--gate-rejections）は、実際に使う区分が既定の区分である場合にだけ、その予備延長枠に足す<br>`--findings`（string・任意）<br>`--reviewed-out`（string・任意）: 相手役の全員が読めた最後のラウンドの HEAD を指定ファイルに書く。前の起動が書いた出力は始めに空に戻す（書けなかった起動の後に前の値を残さない。ファイルと権限は残す）。空に戻すのは、出力の隣の記録（.<名前>.ndf-output.json。権限 0600）が指すのと同じファイルで、中身全体が記録と一致するものだけである。空のファイルはそのまま使う。中身が一部でも記録と違うファイル（途中まで書かれたファイルを含む）・同じ中身でも記録と別のファイル・記録の無い中身のあるファイル・シンボリックリンク・NDF の記録と読めない記録があるか、出力か記録を作れなければ、どの出力先も変えずに、レビューを始めずに precondition で停止する<br>`--repo`（string・任意）: 対象のリポジトリ（<所有者>/<リポジトリ>）。作業場所のリモートより優先する。保存済みの状態の対象と違えば始めずに止まる<br>`--stop-on-hold`（boolean・任意）: 人の判断を待つ指摘が残れば incomplete で終える<br>`--reviewed-pr-out`（string・任意）: --reviewed-out と併用する。対象 PR の HEAD（起動時の head か、同じ起動でその PR のブランチへ push した修正コミット）をレビューしたと確認できた場合、指定ファイルに <所有者>/<リポジトリ>#<番号> を書く。指定した実行は、起動時に対象 PR を確認できなければレビューを始めずに precondition で停止し、同じ PR を読んだ記録だけを差分の起点や収束結果の再利用に使う。前の起動が書いた出力は始めに空に戻す（書けなかった起動の後に前の値を残さない。ファイルと権限は残す）。空に戻すのは、出力の隣の記録（.<名前>.ndf-output.json。権限 0600）が指すのと同じファイルで、中身全体が記録と一致するものだけである。空のファイルはそのまま使う。中身が一部でも記録と違うファイル（途中まで書かれたファイルを含む）・同じ中身でも記録と別のファイル・記録の無い中身のあるファイル・シンボリックリンク・NDF の記録と読めない記録があるか、出力か記録を作れなければ、どの出力先も変えずに、レビューを始めずに precondition で停止する<br>`--follow-base`（boolean・任意）: --base でなく PR の今のマージ先を比較元にする。マージ先が前のラウンドと違えば、新しいマージ先との全差分を読ませる。すべての結果の outputs.reviewed に、相手役の全員が読んだ HEAD と比較元と PR（{repo, pr, head, base}）を載せ、決まらなければ null を載せる。--reviewed-pr-out と同じく、起動時に対象 PR の head がレビューするブランチの先頭と確認できないか、マージ先を取得するリモートが PR のベースリポジトリと一致すると確かめられなければ、レビューを始めずに precondition で停止する。 |
| `ndf cross-review state-file` | `--state-dir`（string・任意）: 状態の保存先。省くと保存先の表の行 cross-review-state（メインディレクトリの下）の <所有者>/<リポジトリ>/pr-<元の番号>/ に置き、対象のリポジトリは --repo か作業場所の origin から決める<br>`--pr`（integer・必須）<br>`--repo`（string・任意）: --state-dir を省いたときの対象のリポジトリ（<所有者>/<リポジトリ>）。作業場所の origin より優先する<br>`--current`（integer・任意） |
| `ndf cross-review sync` | `worktree`（string・必須・位置）<br>`--branch`（string・必須） |
| `ndf cross-review target-repo` | `--repo`（string・任意）<br>`--state-dir`（string・任意）<br>`--pr`（integer・任意） |

結果の `metrics`: `findings`（integer）・`rounds`（integer）。`items` の要素: `after`（string）・`base`（string か null）・`before`（string）・`branch`（string）・`command`（string）・`conflicts`（array of string）・`current_pr`（integer）・`disposition`（string）・`head`（string か null）・`id`（string）・`kind`（string）・`locked`（string）・`number`（integer）・`ok`（boolean）・`origin_head`（string か null）・`origin_pr`（integer）・`outcome`（string）・`passed`（boolean）・`path`（string）・`points_to`（string）・`reason`（string か null）・`rebased`（boolean）・`remote`（string）・`replayed`（integer）・`scope`（string）・`slug`（string）・`source`（string）・`suite`（string）・`unreviewed`（array of string）・`url`（string）

## `ndf delegate-run`

内部（予告なく変えてよい）。[引数のスキーマ](../../contracts/schemas/io/delegate-run.args.schema.json)・[結果のスキーマ](../../contracts/schemas/io/delegate-run.result.schema.json)

| 呼び方 | 引数 |
| --- | --- |
| `ndf delegate-run` | `--runtime`（string・必須・値 `codex`・`agy`・`kiro`）: 起動するランタイム<br>`--use`（string・任意・既定 `"delegate"`・値 `review`・`delegate`）: 用途（読むだけの委譲は review）<br>`command`（array of string・任意・位置）: `--` の後に起動コマンドを指定する。{args} は `codex exec`、`agy`、`kiro-cli chat --no-interactive` の直後に置く |

結果の `metrics`: 決まった項目を持たない。`items` の要素: 決まった項目を持たない

## `ndf document-rebuild`

内部（予告なく変えてよい）。[引数のスキーマ](../../contracts/schemas/io/document-rebuild.args.schema.json)・[結果のスキーマ](../../contracts/schemas/io/document-rebuild.result.schema.json)

| 呼び方 | 引数 |
| --- | --- |
| `ndf document-rebuild gate` | `--gate`（string・必須・値 `design`・`release`）: 承認ゲートの種類<br>`--pr`（integer・任意）: 承認する PR の番号（省けば、設計は作業場所のブランチの PR、リリースは工程の入力の pr）<br>`--material`（string・任意）: リリースの承認資料のファイル（ndf release-steps materials の出力。--gate release だけ）<br>`--reviewed`（string・任意）: 設計の再レビューが終わったら、前の `gate` が返した `outputs.review_again.commit` を渡す。この実行では設計 PR の文書を修正せず、指摘を承認資料に載せる。<br>`--no-doc-fix`（boolean・任意）: 文書を直させず、残った文として承認資料に書かせる<br>`--state-dir`（string・必須）: 起動指示・承認資料の作業用のコピー・worker の結果ファイルの保存先<br>`--out`（string・必須）: 結果 JSON を書くファイル |
| `ndf document-rebuild run` | `--base`（string・必須）: ベースブランチの名前（スプリントの PR のマージ先）<br>`--remote`（string・必須）: 起点の参照を探すリモートの名前<br>`--issue`（array of integer・必須）: 工程が扱う課題の番号（1 回以上）<br>`--kind`（array of string・必須・値 `design`・`plan`・`manuscript`）: 選ぶ文書の種類（1 回以上）<br>`--state-dir`（string・必須）: 起動指示と worker の結果ファイルの保存先<br>`--out`（string・必須）: 結果 JSON を書くファイル |

結果の `metrics`: `readers`（array of reader）・`reads`（array of object）・`targets`（array of string）。`items` の要素: `doc`（string）・`id`（string）・`text`（string）

## `ndf gws`

内部（予告なく変えてよい）。[引数のスキーマ](../../contracts/schemas/io/gws.args.schema.json)・[結果のスキーマ](../../contracts/schemas/io/gws.result.schema.json)

| 呼び方 | 引数 |
| --- | --- |
| `ndf gws check` | `--install`（boolean・任意）: 導入の同意のフラグ。gws が無ければ npm で入れる |
| `ndf gws thumbnails` | `presentation_id`（string・必須・位置）: プレゼンテーションの ID<br>`out_dir`（string・必須・位置）: 出力のディレクトリ（無ければ作る）<br>`--size`（string・任意・既定 `"LARGE"`・値 `SMALL`・`MEDIUM`・`LARGE`）: サムネイルの大きさ |

結果の `metrics`: `auth_method`（string）・`client_config_exists`（boolean）・`credential_source`（string）・`out_dir`（string）・`pages`（integer）・`size`（string）・`state`（string）。`items` の要素: `detail`（string）・`name`（string）・`objectId`（string）・`result`（string）

## `ndf hooks`

内部（予告なく変えてよい）。[引数のスキーマ](../../contracts/schemas/io/hooks.args.schema.json)・[結果のスキーマ](../../contracts/schemas/io/hooks.result.schema.json)

| 呼び方 | 引数 |
| --- | --- |
| `ndf hooks capture` | `runtime`（string・必須・位置）<br>`version`（string・必須・位置）<br>`event`（string・必須・位置） |
| `ndf hooks check-budget` | 引数を受けない |
| `ndf hooks judge-cases` | `--cases`（string・任意）: 判定の例の組のパス（省けばコントラクトの組）<br>`--rounds`（integer・任意）: 1 つの例を打つ周の数（省けば上限の設定の値） |
| `ndf hooks render` | `--check`（boolean・任意）: 書かずに、作り直した結果と違えば stopped |
| `ndf hooks stats` | `--days`（number・任意・既定 `14.0`） |

結果の `metrics`: `calls`（integer）・`cases`（integer）・`days`（number）・`max_seconds`（number）・`min_seconds`（number）・`missed`（integer）。`items` の要素: `events`（object）・`expect`（string）・`got`（array of string）・`guards`（object）・`id`（string）・`path`（string）

## `ndf issues`

内部（予告なく変えてよい）。[引数のスキーマ](../../contracts/schemas/io/issues.args.schema.json)・[結果のスキーマ](../../contracts/schemas/io/issues.result.schema.json)

| 呼び方 | 引数 |
| --- | --- |
| `ndf issues apply` | `--repo`（string・任意）: <所有者>/<名前>（省けば origin）<br>`--state-dir`（string・任意）: 状態の保存先（省けば環境変数の保存先かメインディレクトリの既定の保存先）<br>`--plan`（string・必須）<br>`--run-id`（string・任意） |
| `ndf issues candidates` | `--repo`（string・任意）: <所有者>/<名前>（省けば origin）<br>`--state-dir`（string・任意）: 状態の保存先（省けば環境変数の保存先かメインディレクトリの既定の保存先）<br>`--add`（string・任意）: 必ず候補に入れる番号（カンマ区切り。上限で切らない）<br>`--limit`（integer・任意・既定 `10`）<br>`--depth`（string・任意・既定 `"diff"`・値 `diff`・`review`）<br>`--since-ref`（string・任意）: 差分の起点（タグか SHA） |
| `ndf issues depth-limits` | `--repo`（string・任意）: <所有者>/<名前>（省けば origin）<br>`--state-dir`（string・任意）: 状態の保存先（省けば環境変数の保存先かメインディレクトリの既定の保存先）<br>`depth`（string・必須・位置・値 `review`・`overhaul`） |
| `ndf issues depth-record` | `--repo`（string・任意）: <所有者>/<名前>（省けば origin）<br>`--state-dir`（string・任意）: 状態の保存先（省けば環境変数の保存先かメインディレクトリの既定の保存先）<br>`--depth`（string・必須・値 `review`・`overhaul`）<br>`--event`（string・必須・値 `timed_out`・`ran`）<br>`--left`（string・任意） |
| `ndf issues due` | `--repo`（string・任意）: <所有者>/<名前>（省けば origin）<br>`--state-dir`（string・任意）: 状態の保存先（省けば環境変数の保存先かメインディレクトリの既定の保存先）<br>`depth`（string・必須・位置・値 `review`・`overhaul`）<br>`--manual`（boolean・任意）: 利用者が求めた |
| `ndf issues rank` | `--repo`（string・任意）: <所有者>/<名前>（省けば origin）<br>`--state-dir`（string・任意）: 状態の保存先（省けば環境変数の保存先かメインディレクトリの既定の保存先）<br>`--scores`（string・任意）: 見積の入力（{"issues": [...]}）<br>`--sizes`（string・任意）: 見積もりの記録から決めた Size（{"issues": [{"number", "size"}]}。size は尺度の値か "over"）<br>`--capacity`（integer・任意）<br>`--milestones`（string・任意）: 着手の順のマイルストーンの題（カンマ区切り）<br>`--approved`（string・任意）<br>`--depth`（string・任意・既定 `"diff"`・値 `diff`・`review`）<br>`--since-ref`（string・任意）: 差分の棚卸しの起点（タグか SHA）。見積が無く起点以前に作られた課題を見直しへ回す（diff だけ） |
| `ndf issues revert` | `--repo`（string・任意）: <所有者>/<名前>（省けば origin）<br>`--state-dir`（string・任意）: 状態の保存先（省けば環境変数の保存先かメインディレクトリの既定の保存先）<br>`--run`（string・必須） |
| `ndf issues settle` | `--repo`（string・任意）: <所有者>/<名前>（省けば origin）<br>`--state-dir`（string・任意）: 状態の保存先（省けば環境変数の保存先かメインディレクトリの既定の保存先）<br>`--file`（string・必須）: 入力（{"settle": [...]}）<br>`--base`（string・任意）: 基底のブランチ（省けば既定のブランチ）<br>`--dry-run`（boolean・任意）: 確かめるだけで閉じない |

結果の `metrics`: `already`（array of integer）・`applied`（array of integer）・`at`（string）・`backward`（array of object）・`base`（string）・`before`（string か null）・`by_route`（object）・`candidates`（integer）・`carried`（array of integer）・`carry`（integer）・`closed`（array of integer）・`create_rejected`（array of object）・`created`（array of object）・`deferred`（array of integer）・`deferred_unscored`（array of integer）・`depth`（string）・`digest`（string）・`dropped`（array of object）・`event`（string）・`excluded`（array of object）・`failed`（array of object）・`forward`（array of object）・`held`（array of integer）・`left`（array of integer）・`left_for_review`（array of integer）・`limit`（integer）・`moved`（array of integer）・`needs_approval`（array of integer）・`next_steps`（array of string）・`not_done`（array of object）・`notes`（array of string）・`open`（integer）・`order`（array of string）・`overwritten`（array of object）・`rejected_stale`（array of object）・`reparented`（array of integer）・`repo`（string）・`restored`（array of integer）・`returned`（array of integer）・`reverted`（array of integer）・`seconds`（number）・`since`（string か null）・`since_ref`（string か null）・`sized`（array of integer）・`skipped_changed`（array of integer）・`tables`（object）・`trigger`（array of string）・`unchanged`（array of integer）・`values`（object）。`items` の要素: `boundary`（object か null）・`child`（string）・`digest`（string）・`error`（string）・`evidence`（string）・`index`（integer）・`issue`（—）・`kind`（const "issue"）・`large_slot`（object か null）・`name`（string）・`number`（integer）・`order`（integer）・`over_scale`（array of integer）・`quality_slot`（object）・`reason`（string）・`result`（string）・`routes`（array of string）・`rows`（array of object）・`title`（string）・`updated_at`（string）・`verdict`（string）

## `ndf lanes`

内部（予告なく変えてよい）。[引数のスキーマ](../../contracts/schemas/io/lanes.args.schema.json)・[結果のスキーマ](../../contracts/schemas/io/lanes.result.schema.json)

| 呼び方 | 引数 |
| --- | --- |
| `ndf lanes answer` | `plan`（string・必須・位置）<br>`request`（string・必須・位置）: 開いているリクエストのキー<br>`--result`（string・必須）: 回答の語（利用者に問わずに戻すときは returned）<br>`--reason`（string・必須）<br>`--by`（string・必須・値 `human`・`organizer`）: 回答した者。承認は human だけが記録できる<br>`--gate`（string・任意）: 承認ゲートの質問の id（routes の値）<br>`--head`（string・任意）: 見た PR の head の SHA<br>`--material-sha256`（string・任意）: 見た承認資料の sha256<br>`--body-sha256`（string・任意）: 見た PR の本文の sha256（#4446）<br>`--title-sha256`（string・任意）: 見た PR の題の sha256（承認の質問の文は題から作る。#4446）<br>`--presentation`（string・任意）: 利用者に示した承認資料を識別する値。提示時に承認対象の PR が特定され、routes にこの値が入っている場合は必須。提示時のコマンドから値をそのまま渡す（資料を出し直すと変わる）<br>`--notes`（string・任意）: 変更要求（request_changes）の指摘ファイル<br>`--drop`（array of integer・任意）: 設計承認ゲートで外す課題の番号 |
| `ndf lanes answered` | `sprint_id`（string・必須・位置）<br>`--answer`（string・必須） |
| `ndf lanes decided` | `sprint_id`（string・必須・位置）<br>`--questions`（string・必須）: AskUserQuestion の questions を書いた JSON のファイル<br>`--choice`（string・必須）: 選んだ選択肢（推奨の選択肢）<br>`--reason`（string・必須） |
| `ndf lanes idle refresh` | `plan`（string・必須・位置）<br>`--milestone`（array of integer・任意）: 足して読むマイルストーンの番号 |
| `ndf lanes idle set` | `plan`（string・必須・位置）<br>`--pin`（integer・任意）: 課題の番号<br>`--exclude`（integer・任意）: 課題の番号<br>`--clear`（integer・任意）: 課題の番号<br>`--reason`（string・必須） |
| `ndf lanes idle show` | `plan`（string・必須・位置） |
| `ndf lanes init` | `plan_file`（string・必須・位置）: 並列開発計画か、単独のスプリント実行計画のファイル<br>`sprint_plan_files`（array of string・任意・位置）: 先頭に並列開発計画を渡すときは、レーンが参照するスプリント実行計画のファイルをすべて続けて渡す。先頭にスプリント実行計画を渡すときは、追加のファイルを渡さない |
| `ndf lanes keep` | `plan`（string・必須・位置）<br>`--lock-fd`（integer・任意）: 移行で引き継いだ排他のディスクリプタ（置き換わるときだけ付く）<br>`--succeed`（boolean・任意）: 前の見守りプロセスの後を継ぐ（排他が空くのを決まった秒まで待つ。start が必要なときだけ付ける） |
| `ndf lanes lane add` | `plan`（string・必須・位置）<br>`lane_file`（string・必須・位置）<br>`sprint_plan_file`（string・任意・位置）: 足すレーンが参照するスプリント実行計画のファイル<br>`--replace`（string・任意）: 作業から作った未着手の行を中止し、足すレーンへ移す（足すレーンは作業 1 つのスプリント実行計画を参照する）<br>`--request`（string・任意） |
| `ndf lanes move` | `plan`（string・必須・位置）<br>`from_lane`（string・必須・位置）<br>`row`（string・必須・位置）<br>`to_lane`（string・必須・位置）<br>`--reason`（string・必須） |
| `ndf lanes question` | `plan`（string・必須・位置）<br>`--wrapper`（string・必須）: 質問を出したレーンのラッパーの名前（NDF_RELAY_NAME）<br>`--question`（string・必須）: hook が書いた質問のファイル（question.json） |
| `ndf lanes release` | `plan`（string・必須・位置）<br>`requests`（array of string・必須・位置）<br>`--result`（string・必須・値 `released`・`rejected`）<br>`--reason`（string・必須）<br>`--version`（string・任意）<br>`--release`（string・任意） |
| `ndf lanes report` | `plan`（string・必須・位置） |
| `ndf lanes request close` | `plan`（string・必須・位置）<br>`request`（string・必須・位置）<br>`--reason`（string・必須）<br>`--level`（string・任意・`--resume-run` と一緒に指定しない・値 `major`・`minor`・`patch`）: release_ready を閉じて組み直すときに上げる桁（省けば直前の桁を保つ）<br>`--resume-run`（integer・任意・`--level` と一緒に指定しない）: 取り消された CD の実行で止まった release_stuck を閉じて再開する実行の id |
| `ndf lanes row add` | `plan`（string・必須・位置）<br>`lane`（string・必須・位置）<br>`--issues`（array of integer・必須）<br>`--index`（integer・任意）: 並びの位置（0 が先頭）<br>`--args`（array of string・任意）: 行を始めるときに ndf progress new の後ろへ並べる値。ハイフンで始まる値は --args=<値> で 1 つずつ渡し、書いた順につなぐ（例: --args=--disable --args=<工程>=<理由> --args=--carry --args=<ID>）<br>`--reason`（string・必須） |
| `ndf lanes row cancel` | `plan`（string・必須・位置）<br>`lane`（string・必須・位置）<br>`row`（string・必須・位置）: 行のキー（r1 など）<br>`--reason`（string・必須） |
| `ndf lanes row carry` | `plan`（string・必須・位置）<br>`lane`（string・必須・位置）<br>`row`（string・必須・位置）: 行のキー（r1 など）<br>`--issues`（array of integer・必須）<br>`--reason`（string・必須） |
| `ndf lanes row end` | `sprint_id`（string・必須・位置）<br>`--outcome`（string・必須・値 `completed`・`cancelled`） |
| `ndf lanes row move` | `plan`（string・必須・位置）<br>`lane`（string・必須・位置）<br>`row`（string・必須・位置）: 行のキー（r1 など）<br>`--index`（integer・必須）: 並びの位置（0 が先頭）<br>`--reason`（string・必須） |
| `ndf lanes row resumed` | `sprint_id`（string・必須・位置）<br>`--act`（string・任意）: 待機を出る手のキー（standby_left の act）<br>`--answered`（array of string・任意）: 受け取った承認のリクエストのキー（1 件ずつ繰り返す） |
| `ndf lanes row start` | `plan`（string・必須・位置）<br>`lane`（string・必須・位置）<br>`row`（string・必須・位置）: 行のキー（r1 など）<br>`--sprint`（string・必須）: スプリントのステートマシンの ID |
| `ndf lanes run` | `plan`（string・必須・位置）<br>`--instructed`（boolean・任意）: 再開の指示を書かない（start が書いてから切り離して打つ） |
| `ndf lanes seats` | 引数を受けない |
| `ndf lanes set` | `plan`（string・必須・位置）<br>`lane`（string・`--from` とどちらか一方が必須・位置）: 変えるレーン（1 本）。--from とは一緒に渡さない<br>`--touches`（array of string・任意）: レーンが触る場所。前後の順序がない 2 本のレーンで触る場所が重なると、計画の検査で変更を拒否する<br>`--after`（array of string・任意）<br>`--from`（string・`lane` とどちらか一方が必須・`--touches`・`--after` と一緒に指定しない）: 複数のレーンの変更を持つ JSON ファイル（形は parallel-plan.schema.json の $defs/lane_changes）。{"changes": [{"lane": "<レーン>", "after": [...], "touches": [...]}, ...]} の形で、各件は after か touches の少なくとも 1 つを持つ。すべてを当てた後の計画に検査を 1 回だけかけ、新しく当たればどのレーンも記録しない。レーンの位置引数・--touches・--after とは一緒に渡さない<br>`--request`（string・任意）<br>`--reason`（string・必須） |
| `ndf lanes start` | `plan_file`（string・`--resume` とどちらか一方が必須・位置）: 並列開発計画か、単独のスプリント実行計画のファイル（保存済みの計画を名前で選ぶときは、代わりに --resume を渡す）<br>`sprint_plan_files`（array of string・任意・位置）: 先頭に並列開発計画を渡すときは、レーンが参照するスプリント実行計画のファイルをすべて続けて渡す。先頭にスプリント実行計画を渡すときは、追加のファイルを渡さない<br>`--resume`（string・`plan_file` とどちらか一方が必須）: ファイルを読まずに、保存済みの計画を名前で選んで始めるか再開する。計画のファイルと一緒には渡さない<br>`--rerun`（array of string・任意）: 保存済みの計画の開始または再開が受理されると、start は実行履歴で確認できた失敗の ID を、--rerun の指定に関係なく再開の記録 plan_resumed の failed に記録する（計画を新しく作るときは記録しない）。実行履歴を読めない場合は failed を空にする。この場合、--rerun を指定すると拒否される。外部への操作（受け取りを確かめられない配信、GitHub を変えるリリース）が完了していないことを確かめ、流し直してよいと判断した失敗した実行にだけ、ID ごとに --rerun を指定して rerun にも記録する。failed に無い ID は拒否される |
| `ndf lanes status` | `plan`（string・必須・位置） |
| `ndf lanes stop` | `plan`（string・必須・位置）<br>`--now`（boolean・任意）: 区切りを待たずに中止する（未着手の行を中止にし、実行中のスプリントを中止させる）<br>`--reason`（string・必須） |
| `ndf lanes wait` | `plan`（string・必須・位置）<br>`--after`（integer・任意・既定 `0`）: 計画のステートマシンの事象の番号（前の wait の next が渡す）<br>`--known-stalls`（array of string・任意）: 知らせ済みの止まり（<レーン>/<行>）<br>`--keeper-down-known`（boolean・任意）: 見守りプロセスが居ないことを通知済みとする（前の wait の next が渡す） |

結果の `metrics`: `cap`（integer か null）・`changes`（object）・`closed_requests`（array of object）・`complete`（boolean）・`current_id`（string）・`decided`（array of object）・`designed`（integer）・`errors`（array of string）・`excluded`（array of integer）・`failed`（array of string）・`failure`（object）・`finished_lanes`（integer）・`formats`（object）・`found`（integer）・`free`（integer か null）・`how`（string）・`issue`（integer）・`items`（integer）・`keep_pid`（integer か null）・`lane_machine_id`（string）・`lanes`（integer）・`last_seq`（integer）・`launched`（array of string）・`legacy`（integer）・`listed_at`（string か null）・`machine`（object）・`merge_files_invalid`（string）・`milestones`（array of integer）・`new_stalls`（array of string）・`next_row`（object か null）・`open_requests`（array of object）・`opened`（boolean）・`outcome`（string か null）・`plan`（string）・`plan_id`（string）・`releases`（object）・`request`（string か null）・`requests`（array of string）・`result`（string）・`reused`（boolean）・`row`（string）・`running`（array of string）・`seq`（integer か null）・`sprint_id`（string）・`stalled`（integer）・`stalls`（array of string）・`state`（string）・`superseded`（boolean）・`unreadable`（array of string）・`wakeable`（array of array of string）。`items` の要素: `actor`（string）・`after`（array of string）・`at`（string）・`goal`（string）・`issue`（integer）・`item_seq`（integer）・`kept_after`（array of object）・`kind`（string）・`lane`（string）・`liveness`（object）・`machine_wait`（object）・`milestone`（string）・`milestone_order`（integer か null）・`name`（string）・`next`（object）・`order`（integer）・`path`（string）・`payload`（object か null）・`pinned`（boolean）・`reason`（string か null）・`rev`（integer か null）・`row_key`（string か null）・`rows`（array of object）・`seq`（integer）・`sprint_id`（string）・`standby`（standby_reason か null か array of object）・`state`（string か null）・`title`（string）・`touches`（array of string）

## `ndf launch-args`

内部（予告なく変えてよい）。[引数のスキーマ](../../contracts/schemas/io/launch-args.args.schema.json)・[結果のスキーマ](../../contracts/schemas/io/launch-args.result.schema.json)

| 呼び方 | 引数 |
| --- | --- |
| `ndf launch-args` | 引数を受けない |

結果の `metrics`: 決まった項目を持たない。`items` の要素: `args`（array of string）

## `ndf launch-config`

内部（予告なく変えてよい）。[引数のスキーマ](../../contracts/schemas/io/launch-config.args.schema.json)・[結果のスキーマ](../../contracts/schemas/io/launch-config.result.schema.json)

| 呼び方 | 引数 |
| --- | --- |
| `ndf launch-config approve` | `--sha256`（string・必須）: 示した承認の対象のハッシュ<br>`--request`（string・任意）: 承認のリクエストの識別子（質問で確認した場合）<br>`--candidate`（string・任意）: 反映する候補のパス |
| `ndf launch-config draft` | 引数を受けない |
| `ndf launch-config revoke` | `--sha256`（string・必須）: 取り消す承認の対象のハッシュ |
| `ndf launch-config show` | `--candidate`（string・任意）: 候補のパス（draft が返したもの）<br>`--question`（string・任意・値 `approve`）: 承認の質問を作る |

結果の `metrics`: `approved`（boolean）・`candidate`（string）・`cleanup_targets`（array of object）・`reflected`（boolean）・`request`（string）・`required`（boolean）・`sha256`（string）・`terminal`（string）。`items` の要素: `changes`（array of object）・`files`（array of object）・`input`（object）・`kind`（—）・`sha256`（string）・`steps`（object）・`unsandboxed`（array of string）

## `ndf loop`

内部（予告なく変えてよい）。[引数のスキーマ](../../contracts/schemas/io/loop.args.schema.json)・[結果のスキーマ](../../contracts/schemas/io/loop.result.schema.json)

| 呼び方 | 引数 |
| --- | --- |
| `ndf loop acceptance check` | `--cwd`（string・任意）: 対象のリポジトリの中の位置（既定はカレントディレクトリ）<br>`--issue`（array of integer・必須）: 照らす Issue（繰り返せる）<br>`--mode`（string・任意）: 工程の入力のモード。legacy-refactor なら突き合わせずに ok を返す<br>`--criteria-digest`（array of string・任意）: '<Issue>:<条件一覧のハッシュ値>'。--criteria で条件を絞る Issue に要る<br>`--criteria`（array of string・任意）: '<Issue>:<条件の番号>'。その Issue はこの条件だけを照らす<br>`--no-criteria`（boolean・任意）: 受け入れ条件を持たないレビュー単位では、記録を確認せずに ok を返す。--criteria と同時には指定できない<br>`--run`（string・必須）: 実行を指す値（12 桁の 16 進）<br>`--base`（string・任意）: 要求仕様書を読む起点のベースブランチ（既定は設定のスプリントの PR のマージ先） |
| `ndf loop acceptance new-run` | `--cwd`（string・任意）: 対象のリポジトリの中の位置（既定はカレントディレクトリ） |
| `ndf loop acceptance prune` | `--cwd`（string・任意）: 対象のリポジトリの中の位置（既定はカレントディレクトリ）<br>`--issue`（array of integer・必須）: 閉じた Issue（繰り返せる）<br>`--release`（integer・任意）: リリース記録の PR。その対応の記録のコピーと同じ表を消し、ほかはコメントへ残してから消す（--version と一緒に）<br>`--version`（string・任意）: --release のリリース記録の値<br>`--unit`（string・任意）: --release のリリースの単位の名前（単位が 2 つ以上のときだけ）<br>`--no-release`（boolean・任意）: リリース記録の無い実行（デプロイを飛ばした実行）。表をすべてコメントへ残してから消す |
| `ndf loop acceptance record` | `--cwd`（string・任意）: 対象のリポジトリの中の位置（既定はカレントディレクトリ）<br>`--issue`（integer・必須）: 要求仕様書の番号の Issue<br>`--criteria-digest`（string・必須）: 条件を確かめたときの条件一覧のハッシュ値（ndf records requirements show の値）<br>`--pre-merge`（array of string・任意）: '<条件の番号>=<手段（テスト名・実行したコマンド）>'<br>`--post-release`（array of integer・任意）: リリースの後でしか確かめられない条件の番号<br>`--run`（string・必須）: 実行を指す値（12 桁の 16 進）<br>`--base`（string・任意）: 要求仕様書を読む起点のベースブランチ（既定は設定のスプリントの PR のマージ先） |
| `ndf loop acceptance show` | `--cwd`（string・任意）: 対象のリポジトリの中の位置（既定はカレントディレクトリ）<br>`--issue`（array of integer・必須）: 読む Issue（繰り返せる）<br>`--run`（string・任意）: 実行を指す値（12 桁の 16 進）。Issue の本文の表を読む<br>`--release`（integer・任意）: リリース記録の PR。その対応の記録のコピーと本番へ入れた要求仕様書を読む（--version と一緒に）<br>`--version`（string・任意）: --release のリリース記録の値<br>`--unit`（string・任意）: --release のリリースの単位の名前（単位が 2 つ以上のときだけ）<br>`--records`（string・任意）: --release と一緒に、直前に保存した release-steps records の出力のファイル<br>`--out`（string・任意）: --release で読んだ要求仕様書の本文の出力先ディレクトリ（権限は 0600）<br>`--base`（string・任意）: 要求仕様書を読む起点のベースブランチ（既定は設定のスプリントの PR のマージ先） |
| `ndf loop answer` | `--cwd`（string・任意）: 対象のリポジトリの中の位置（既定はカレントディレクトリ）<br>`name`（string・必須・位置）<br>`--pr`（integer・必須）<br>`--answer`（string・必須・値 `approved`・`request_changes`・`rejected`）<br>`--note`（string・任意・既定 `""`）: 変更要求の理由など |
| `ndf loop check-trigger` | `--cwd`（string・任意）: 対象のリポジトリの中の位置（既定はカレントディレクトリ）<br>`--base`（string・必須）: 範囲の始め（前回の検査の位置）<br>`--head`（string・任意・既定 `"HEAD"`）: 範囲の終わり<br>`--exclude`（array of string・任意）: 数えない PR（検査・リリース）のマージのコミット<br>`--threshold`（integer・任意）: 行数の閾値（既定は .ndf/pace.json の triggers.lines） |
| `ndf loop close-plan` | `--cwd`（string・任意）: 対象のリポジトリの中の位置（既定はカレントディレクトリ）<br>`--pace`（string・必須）<br>`--route`（array of string・必須・値 `promote`・`merged-by-check`・`manual`・`none`）<br>`--mvv`（boolean・任意）: MVV の判定がある<br>`--record-pr`（integer・任意）: リリース記録の PR の番号（0 は記録なし）<br>`--retrospective-due`（boolean・任意）<br>`--machine`（string・任意）: スプリントのステートマシンの ID。文脈がまとめの PR で入ったリリース（release_bundle があり release_pr が無い）なら、記録なしで組み、まとめの PR の番号を metrics の bundle に載せる |
| `ndf loop created` | `--cwd`（string・任意）: 対象のリポジトリの中の位置（既定はカレントディレクトリ）<br>`name`（string・必須・位置）<br>`issues`（array of integer・必須・位置） |
| `ndf loop design-tests` | `--cwd`（string・任意）: 対象のリポジトリの中の位置（既定はカレントディレクトリ）<br>`--issue`（array of integer・任意）: HEAD の設計書（issues/<番号の並び>/design*.md と、移行の前の issues/issue-<番号の並び>-design*.md）を、指定した Issue 番号で探して読む。issues/7-8/design.md は 7 と 8 のどちらを指定しても対象になる<br>`--design`（array of string・任意）: 作業場所の設計文書のパス |
| `ndf loop exclude` | `--cwd`（string・任意）: 対象のリポジトリの中の位置（既定はカレントディレクトリ）<br>`name`（string・必須・位置）<br>`--session`（string・必須）: 打ったセッションの識別子<br>`--issue`（integer・必須）<br>`--reason`（string・必須） |
| `ndf loop gate` | `--cwd`（string・任意）: 対象のリポジトリの中の位置（既定はカレントディレクトリ）<br>`name`（string・必須・位置）<br>`--pr`（integer・必須） |
| `ndf loop get` | `--cwd`（string・任意）: 対象のリポジトリの中の位置（既定はカレントディレクトリ）<br>`name`（string・必須・位置）<br>`--field`（string・任意・値 `status`・`stop`・`holder`・`row`・`laps`・`current`・`rejections`・`created`） |
| `ndf loop lap` | `--cwd`（string・任意）: 対象のリポジトリの中の位置（既定はカレントディレクトリ）<br>`name`（string・必須・位置）<br>`--session`（string・必須）: 打ったセッションの識別子<br>`--failed`（boolean・任意）: 手順の失敗のマーカー<br>`--failure-key`（string・任意）<br>`--version`（array of string・任意）: この周で出したバージョン（記録に無いもの）<br>`--returned`（boolean・任意）: リリースを承認されずに人へ戻した<br>`--unreadable`（string・任意）: バージョンの記録を読めなかった理由 |
| `ndf loop released` | `--cwd`（string・任意）: 対象のリポジトリの中の位置（既定はカレントディレクトリ）<br>`name`（string・必須・位置）<br>`--version`（string・必須） |
| `ndf loop review-args` | `--cwd`（string・任意）: 対象のリポジトリの中の位置（既定はカレントディレクトリ）<br>`--purpose`（string・必須・値 `design`・`code`）: cross-review run の --purpose<br>`--pr`（integer・必須）<br>`--state-dir`（string・必須）<br>`--base`（string・必須） |
| `ndf loop select` | `--cwd`（string・任意）: 対象のリポジトリの中の位置（既定はカレントディレクトリ）<br>`name`（string・必須・位置）<br>`--session`（string・必須）: 打ったセッションの識別子<br>`--candidates`（string・必須）: 候補の行の JSON の配列のファイル<br>`--first`（array of integer・任意）: 先頭に選ぶ課題（直して出し直すと回答した課題）<br>`--size`（integer・任意・既定 `1`）: 周に入れる課題の数 |
| `ndf loop sprint` | `--cwd`（string・任意）: 対象のリポジトリの中の位置（既定はカレントディレクトリ）<br>`name`（string・必須・位置）<br>`--session`（string・必須）: 打ったセッションの識別子<br>`--mode`（string・必須）<br>`--basis`（string・必須）: モードの判定の根拠 |
| `ndf loop start` | `--cwd`（string・任意）: 対象のリポジトリの中の位置（既定はカレントディレクトリ）<br>`name`（string・必須・位置）<br>`--session`（string・必須）: 打ったセッションの識別子<br>`--row`（string・任意）: 結び付けるレーンの行のステートマシンの ID（`ndf progress new --loop` の結果）<br>`--takeover`（boolean・任意）: 同じ作業のループなら、ほかのセッションの期限内のキーも引き継ぐ（--row が要る。#4575） |
| `ndf loop stop` | `--cwd`（string・任意）: 対象のリポジトリの中の位置（既定はカレントディレクトリ）<br>`name`（string・必須・位置）<br>`--by`（string・必須・値 `human`・`organizer`）<br>`--reason`（string・任意・既定 `""`）<br>`--now`（boolean・任意）: 周の境を待たずにその場で止める |

結果の `metrics`: `answer`（string）・`bundle`（integer）・`designs`（integer）・`excluded`（integer）・`head`（string）・`lap`（integer）・`lines`（integer）・`missing`（integer）・`names`（integer）・`outcome`（string）・`pace`（string）・`record_pr`（string）・`remaining`（array of integer）・`renamed`（integer）・`skipped`（integer）・`status`（string）・`streak`（integer）・`threshold`（integer）・`unverified`（integer）・`verify`（boolean）。`items` の要素: `body`（string）・`body_path`（string）・`checks`（array of object）・`chosen`（boolean）・`commit`（string か null）・`created`（array of integer）・`criteria_digest`（string）・`current`（object か null）・`doc`（string）・`holder`（string か null）・`issue`（integer）・`kind`（string）・`laps`（array of object）・`left`（array of object）・`line`（integer）・`means`（string）・`name`（string）・`path`（string）・`pr`（integer か null）・`reason`（string か null）・`rejections`（array of object）・`removed`（array of object）・`renamed_to`（string）・`result`（string）・`review`（array of string）・`row`（string か null）・`run`（string）・`saved`（array of object）・`section`（string か null）・`skipped`（array of object）・`source`（string）・`status`（string）・`steps`（array of string）・`stop`（object か null）・`text`（string）・`threshold`（integer）・`trigger`（string）・`value`（integer）

## `ndf manifests`

内部（予告なく変えてよい）。[引数のスキーマ](../../contracts/schemas/io/manifests.args.schema.json)・[結果のスキーマ](../../contracts/schemas/io/manifests.result.schema.json)

| 呼び方 | 引数 |
| --- | --- |
| `ndf manifests render` | `--check`（boolean・任意）: 書かずに、作り直した結果と違えば stopped |

結果の `metrics`: 決まった項目を持たない。`items` の要素: `path`（string）

## `ndf materials`

内部（予告なく変えてよい）。[引数のスキーマ](../../contracts/schemas/io/materials.args.schema.json)・[結果のスキーマ](../../contracts/schemas/io/materials.result.schema.json)

| 呼び方 | 引数 |
| --- | --- |
| `ndf materials` | `--issue`（array of integer・必須）: 課題の番号（1 つ以上）<br>`--root`（string・任意・既定 `"."`）: リポジトリの作業場所（中のディレクトリでもよい）<br>`--out`（string・任意）: 判定の根拠のファイルの下書きを書く先 |

結果の `metrics`: `gaps`（integer）・`issues`（integer）・`out`（string）。`items` の要素: `files`（array of object）・`files_found`（integer）・`kind`（string か null）・`number`（integer）・`public_interface`（object）

## `ndf models`

内部（予告なく変えてよい）。[引数のスキーマ](../../contracts/schemas/io/models.args.schema.json)・[結果のスキーマ](../../contracts/schemas/io/models.result.schema.json)

| 呼び方 | 引数 |
| --- | --- |
| `ndf models pick` | `--layer`（string・必須）: 起動の層（worker・skill・judge・seat）<br>`--name`（string・必須）: 作業の名前（worker の作業の名前・Skill の名前など）<br>`--runtime`（string・任意・既定 `"claude"`）: ランタイム（claude か codex）<br>`--unit`（string・任意）: 単位の ID（省けば割り付けない）<br>`--retry`（string・任意）: 同じ失敗への 2 回目以降の起動の理由（省けば引き上げない）<br>`--args`（boolean・任意）: CLI に渡す引数を 1 行に 1 つずつ出す（省けば結果 JSON） |
| `ndf models report` | `--since`（string・必須）: 期間の最初の日（JST。YYYY-MM-DD）<br>`--until`（string・必須）: 期間の最後の日（JST。YYYY-MM-DD）<br>`--stage`（string・任意）: 工程（impl など。省けばすべて） |

結果の `metrics`: `broken_experiment_rows`（integer）・`broken_rows`（integer）・`experiment_rows`（integer）・`kept_since`（string）・`repo`（string）・`usage_rows`（integer）。`items` の要素は次の 3 つの形のどれかである。各項目の意味は結果のスキーマにある。

- pick の起動の値（1 件）: `args`（array of string）・`assign_id`（string）・`effort`（string）・`effort_source`（string）・`layer`（string）・`mode`（string）・`model_source`（string）・`name`（string）・`raised`（boolean）・`requested_model`（string）・`runtime`（string）・`stage`（string）・`unit`（string）
- report の起動の区分（工程 × 行の指定値）ごとの値（`kind` が `launch_group`）: `cost_usd`（number）・`effort`（string）・`judge_requests`（integer）・`judge_retry_rate`（number か null）・`judge_returned`（integer）・`kind`（const "launch_group"）・`launch_count`（integer）・`mismatched`（integer）・`mode`（string）・`repo`（string）・`requested_model`（string）・`requests`（integer）・`retry_rate`（number か null）・`runtime`（string）・`seconds`（number）・`stage`（string）・`steps`（integer）・`success_rate`（number か null）・`tokens`（object）・`unpriced_launches`（integer）
- report の実験のキー（リポジトリ × 工程 × ランタイム × 互換性のキー）の組ごとの値（`kind` が `arm`）: `arm`（integer）・`best`（number か null）・`cost_usd`（number か null）・`dropped`（—）・`dropped_until`（string）・`effort`（string）・`key`（string）・`kind`（const "arm"）・`leader`（const true）・`model`（string）・`modes`（object）・`note`（string）・`phase`（—）・`probability`（number か null）・`quality`（number か null）・`quality_interval`（null か array of number）・`repo`（string）・`roi`（number か null）・`roi_ratio`（number か null）・`runtime`（string）・`stage`（string）・`units`（integer）・`unpriced_models`（array of string）・`unpriced_units`（integer）・`verdict`（—）

## `ndf notify`

内部（予告なく変えてよい）。[引数のスキーマ](../../contracts/schemas/io/notify.args.schema.json)・[結果のスキーマ](../../contracts/schemas/io/notify.result.schema.json)

| 呼び方 | 引数 |
| --- | --- |
| `ndf notify send` | 引数を受けない |

結果の `metrics`: `duplicate`（integer）・`failed`（integer）・`left`（integer）・`sent`（integer）・`stale`（integer）・`unconfigured`（integer）。`items` の要素: 決まった項目を持たない

## `ndf places`

内部（予告なく変えてよい）。[引数のスキーマ](../../contracts/schemas/io/places.args.schema.json)・[結果のスキーマ](../../contracts/schemas/io/places.result.schema.json)

| 呼び方 | 引数 |
| --- | --- |
| `ndf places path` | `name`（string・必須・位置）: 保存先の名前（保存先の表 locations の id）<br>`--prepare`（boolean・任意）: フォルダを作り、追跡しないものは無視させてから返す<br>`--cwd`（string・任意・既定 `"."`）: 保存先を数え始める作業ディレクトリ |

結果の `metrics`: 決まった項目を持たない。`items` の要素: 決まった項目を持たない

## `ndf plan`

内部（予告なく変えてよい）。[引数のスキーマ](../../contracts/schemas/io/plan.args.schema.json)・[結果のスキーマ](../../contracts/schemas/io/plan.result.schema.json)

| 呼び方 | 引数 |
| --- | --- |
| `ndf plan check` | `plans`（array of string・必須・位置） |
| `ndf plan next` | `plan`（string・必須・位置）<br>`--from`（string・任意）<br>`--state-dir`（string・任意）<br>`--answer`（string・任意）<br>`--by`（string・任意）: 回答した者（human・conductor・organizer か service:<主体>）。--answer と組で渡す<br>`--waiting`（string・任意）: 回答する待ち（<ステップ>:<待ちの番号>）。返された routes が持つ。今の待ちと違えば記録しない<br>`--presented`（string・任意）: 回答する提示の識別子。返された routes が持つ。今の提示と違えば記録しない<br>`--set`（array of string・任意）<br>`--fresh`（boolean・任意）<br>`--after`（string・任意）: 止まった回の識別子。停止結果の next が持つ。前の回がこの回なら新しい回を始め、既に新しい回へ進んでいればその回を続ける |
| `ndf plan pending` | 引数を受けない |
| `ndf plan queue` | `plans`（array of string・必須・位置）<br>`--then`（array of array of string・任意）<br>`--from`（array of string・任意）<br>`--resume`（boolean・任意）<br>`--fresh`（boolean・任意）<br>`--max`（integer・任意）: 同時に流すプランの本数の上限（無ければ触るファイルの重ならない組の本数まで）<br>`--queue-dir`（string・任意） |
| `ndf plan units check` | `--issue`（array of integer・任意）: 課題の番号。省くときは、単位のファイルを位置引数で指定するか、工程の入力 NDF_STAGE_INPUT を渡す<br>`--omitted`（array of integer・任意）: 実装計画を省いた課題の番号<br>`--mode`（string・任意）: 工程のモード。legacy-refactor なら受け入れ条件を課題の本文から数え、ほかは要求仕様書から数える。省けば NDF_STAGE_INPUT の mode<br>`files`（array of string・任意・位置）: 単位のファイルを直に指す（--issue・--omitted と併せて渡さない）<br>`--docs`（boolean・任意）: 実装計画のタスクの集合と 2 つの表も突き合わせる（--design-gate では指定しなくても突き合わせる）<br>`--design-gate`（boolean・任意）: 承認ゲートの前の確かめ。NDF_STAGE_INPUT の issues に、スプリントの全課題の番号を 1 件以上の整数の配列で渡す。ほかに、絶対パスの worktree と、スプリントブランチ名の branch を渡す。設計 PR のレビュー結果から outputs.reviewed を取り出し、reviewed に渡す。既定の起動を使う場合は、ndf cross-review run に --follow-base を付けて実行する。workflow.launch.review で起動を差し替えている場合は、その起動に --follow-base を渡して得た結果を使う。実装計画を省いた課題があれば、その番号を整数の配列（例 [3702]）として plan_omitted に渡す。位置引数、--issue、--omitted は指定しない。作業場所の HEAD が reviewed.head と一致し、そのコミットの検査を通ると outputs.design_units を返す |
| `ndf plan units render` | `--issue`（array of integer・必須）: スプリントの全課題の番号（1 つ以上）<br>`--omitted`（array of integer・任意）: 実装計画を省いた課題の番号<br>`--mode`（string・任意）: 工程のモード。legacy-refactor なら受け入れ条件を課題の本文から数え、ほかは要求仕様書から数える。省けば NDF_STAGE_INPUT の mode |
| `ndf plan wait` | `plans`（array of string・必須・位置）<br>`--state-dir`（string・任意）<br>`--timeout`（number・任意・既定 `3000.0`） |

結果の `metrics`: `gates`（integer）・`merge`（string）・`models`（object）・`ok`（integer）・`pending`（integer）・`plans`（integer）・`production`（boolean）・`round`（integer）・`steps`（integer）・`stopped`（integer）・`units`（integer）・`violations`（integer）・`waited_seconds`（number）・`warnings`（integer）・`waves`（integer）。`items` の要素: `after`（array of object）・`cause`（object）・`criteria`（array of string）・`detail`（string）・`file`（string）・`gate`（boolean）・`issues`（array of integer）・`kind`（string）・`lines`（integer か null）・`merge`（integer）・`name`（string）・`number`（integer）・`order`（integer）・`path`（string）・`plans`（array of string）・`presentation_path`（string）・`production`（boolean）・`reason`（string）・`remaining`（array of object）・`repoint`（array of object）・`resplit`（array of string）・`routes`（object）・`rule`（string）・`run`（string）・`status`（string か null）・`step`（string か null）・`tasks`（array of object）・`touches`（array of string）・`unit`（string）・`units`（array of object）・`updated_at`（string か null）・`workflow`（string）

## `ndf progress`

公開。外の呼び手が頼ってよい呼び方は `ndf progress request-status` だけで、ほかは内部（予告なく変えてよい）。[引数のスキーマ](../../contracts/schemas/io/progress.args.schema.json)・[結果のスキーマ](../../contracts/schemas/io/progress.result.schema.json)

| 呼び方 | 引数 |
| --- | --- |
| `ndf progress cancel` | `machine_id`（string・必須・位置）<br>`--reason`（string・必須）<br>`--cwd`（string・任意）: 対象のリポジトリの中の位置（既定はカレントディレクトリ） |
| `ndf progress check` | `machine_id`（string・必須・位置）<br>`stage`（string・必須・位置）: 工程の名前（工程表の行名）<br>`--output`（string・必須）: 確かめる工程の出力の JSON のファイル<br>`--no-release`（boolean・任意）: リリースしない場合の出力形式を検査する。デプロイなしの記録は `finish` で確かめる<br>`--cwd`（string・任意）: 対象のリポジトリの中の位置（既定はカレントディレクトリ） |
| `ndf progress disable` | `machine_id`（string・必須・位置）<br>`stage`（string・必須・位置）: 工程の名前（工程表の行名）<br>`--reason`（string・必須）<br>`--cwd`（string・任意）: 対象のリポジトリの中の位置（既定はカレントディレクトリ） |
| `ndf progress docs-only` | `--base`（string・必須）: ベースブランチ<br>`--remote`（string・任意）: リモート名（省けば worktree の設定の remote か既定）<br>`--cwd`（string・任意）: 対象のリポジトリの中の位置（既定はカレントディレクトリ） |
| `ndf progress enable` | `machine_id`（string・必須・位置）<br>`stage`（string・必須・位置）: 工程の名前（工程表の行名）<br>`--reason`（string・必須）<br>`--cwd`（string・任意）: 対象のリポジトリの中の位置（既定はカレントディレクトリ） |
| `ndf progress finish` | `machine_id`（string・必須・位置）<br>`stage`（string・必須・位置）: 工程の名前（工程表の行名）<br>`--reason`（string・必須）<br>`--output`（string・必須）: 工程の出力の規約に合う JSON のファイル<br>`--record-pr`（integer・任意）: デプロイの工程のリリース記録を持つ PR（省けば文脈の release_pr か pr）<br>`--no-release`（boolean・任意）: デプロイの工程をリリースしないで終える（デプロイなしの記録が要る）<br>`--cwd`（string・任意）: 対象のリポジトリの中の位置（既定はカレントディレクトリ） |
| `ndf progress gathered` | `--branch`（string・任意）: スプリントブランチ（省けば worktree のブランチ）<br>`--remote`（string・任意）: リモート名（省けば worktree の設定の remote か既定）<br>`--cwd`（string・任意）: 対象のリポジトリの中の位置（既定はカレントディレクトリ） |
| `ndf progress move-requirements` | `machine_id`（string・必須・位置）: 要求の工程の出力を記録したスプリントのステートマシンの ID<br>`--to`（string・必須）: 移す先の worktree（メインディレクトリと同じ Git 管理領域に登録した worktree の根）<br>`--cwd`（string・任意）: 対象のリポジトリの中の位置（既定はカレントディレクトリ） |
| `ndf progress new` | `name`（string・必須・位置）: スプリント名<br>`--mode`（string・任意）<br>`--issues`（array of string・任意）: Issue の番号。Redmine で管理するリポジトリでは redmine#<番号> かチケットの URL でもよい<br>`--pr-title`（string・任意）: 工程が作る PR の題。Redmine で管理するリポジトリでは必須で、チケットの題をそのまま使わずに書き直して渡す<br>`--loop`（string・任意）: 開発ループの行のステートマシンを作る（工程なし。ループの名前）<br>`--pace`（string・任意・既定 `"normal"`）<br>`--disable`（array of string・任意）: <工程>=<理由><br>`--requirements`（string・任意）: 要求と受け入れ条件の出力（工程の出力の規約に合う JSON）<br>`--parent`（string・任意）: 親のステートマシン（レーンのステートマシン）の ID<br>`--carry`（string・任意）: 無効にした工程の出力のキーを、中止したこのステートマシンの文脈から写す<br>`--cwd`（string・任意）: 対象のリポジトリの中の位置（既定はカレントディレクトリ） |
| `ndf progress next` | `machine_id`（string・必須・位置）<br>`--spec-paths`（array of string・任意）: 確定仕様化に入る前に登録する、書く確定仕様のパス（glob 可）。重なりを見ないなら none<br>`--drift-reviewed`（string・任意）: 実装の待ちの間に変わったファイルを確かめて、続けると判断した理由<br>`--cwd`（string・任意）: 対象のリポジトリの中の位置（既定はカレントディレクトリ） |
| `ndf progress question` | `machine_id`（string・必須・位置）<br>`stage`（string・必須・位置）: 工程の名前（工程表の行名）<br>`--pr`（integer・任意）: 設計承認ゲートの対象の PR（文脈に design_pr が無いとき）<br>`--cwd`（string・任意）: 対象のリポジトリの中の位置（既定はカレントディレクトリ） |
| `ndf progress recover` | `machine_id`（string・必須・位置）<br>`stage`（string・必須・位置）: 工程の名前（工程表の行名）<br>`--stop`（integer・必須）: 止まった工程の失敗の事象の番号（metrics.recovery.stop）<br>`--choice`（string・必須・値 `extend`・`reopen`・`cancel`）: extend（上限を上げて再開）・reopen（前の工程に戻す）・cancel（中止）<br>`--value`（string・任意）: extend の limits.extension_rounds（省けば推奨の値）<br>`--to`（string・任意）: reopen で戻す工程<br>`--answer`（string・任意）: 回答の文（初めての回答で要る。記録済みの回答を続けるときは省ける）<br>`--by`（string・必須）: 回答した人<br>`--via`（string・必須・値 `chat`・`lane`・`ai`）: 回答を受けた経路（chat: 利用者との会話、lane: レーンの質問のリクエスト、ai: 問わずに AI が選んだ）<br>`--answer-id`（string・任意）: 質問のリクエストの ID（--via lane のとき）<br>`--cwd`（string・任意）: 対象のリポジトリの中の位置（既定はカレントディレクトリ） |
| `ndf progress request-status` | `machine_id`（string・必須・位置）: リリースのリクエストの sprint_state<br>`request_id`（string・必須・位置）: リリースのリクエストの id。ファイルでリクエストを受け取る外部オーガナイザーは、利用者にリクエストを表示する直前に `ndf progress request-status <リクエストの sprint_state> <リクエストの id> --cwd <リクエストを出したレーンのリポジトリ>` を実行する。並行開発の計画で受け取ったリクエストでは実行しない。成功して metrics.valid が true のときだけ表示する。false ならリクエストを破棄する。コマンドが失敗した場合は表示せずに再試行する<br>`--cwd`（string・任意）: 対象のリポジトリの中の位置（既定はカレントディレクトリ） |
| `ndf progress reread` | `machine_id`（string・必須・位置）<br>`--cwd`（string・任意）: 対象のリポジトリの中の位置（既定はカレントディレクトリ） |
| `ndf progress restore` | `--from`（string・必須）<br>`--cwd`（string・任意）: 対象のリポジトリの中の位置（既定はカレントディレクトリ） |
| `ndf progress resume` | `machine_id`（string・必須・位置）<br>`--unit`（string・必須）: 止まった単位（wait の結果の単位の項目の branch）<br>`--stopped-at`（number・必須）: 再開する止まりの時刻（epoch 秒。wait の結果の単位の項目の next が渡す）。単位の今の止まりと違えば再開しない<br>`--after`（number・任意）: 続けて打つ wait へ渡す時刻（epoch 秒。wait の結果の単位の項目の next が渡す）<br>`--cwd`（string・任意）: 対象のリポジトリの中の位置（既定はカレントディレクトリ） |
| `ndf progress resync` | `machine_id`（string・必須・位置）<br>`--cwd`（string・任意）: 対象のリポジトリの中の位置（既定はカレントディレクトリ） |
| `ndf progress retry` | `machine_id`（string・必須・位置）<br>`stage`（string・必須・位置）: 工程の名前（工程表の行名）<br>`--reason`（string・必須）<br>`--later`（string・任意・値 `reopen`・`keep`）: 終了した工程では必須。reopen は後ろの工程も開き直し、keep は指定した工程だけを開き直す。失敗した工程の打ち直しには指定できない<br>`--carry`（boolean・任意）: 会話で受けた設計 PR の回答のファイルを工程の状態へ読み込む（失敗した工程の打ち直しだけ）<br>`--cwd`（string・任意）: 対象のリポジトリの中の位置（既定はカレントディレクトリ） |
| `ndf progress show` | `machine_id`（string・必須・位置）<br>`--cwd`（string・任意）: 対象のリポジトリの中の位置（既定はカレントディレクトリ） |
| `ndf progress units guard` | `--issue`（array of integer・必須）: プランの課題の番号（繰り返せる）<br>`--base`（string・必須）: 単位の PR のマージ先のブランチ<br>`--branch`（string・必須）: 作業のブランチ<br>`--unit-file`（string・必須）: 担当への指示を書いたファイルのパス。指示がない場合は `--unit-file=` を指定する<br>`--criteria`（array of string・任意）: 受け付けるが使わない（受け入れ条件の確かめの引数）<br>`--run`（array of string・任意）: 受け付けるが使わない（受け入れ条件の確かめの引数。#4735）<br>`--mode`（array of string・任意）: 受け付けるが使わない（受け入れ条件の確かめの引数。#4735）<br>`--criteria-digest`（array of string・任意）: 受け付けるが使わない（受け入れ条件の確かめの引数。#4735）<br>`--no-criteria`（boolean・任意）: 受け付けるが使わない（受け入れ条件の確かめの引数）<br>`--cwd`（string・任意）: 対象のリポジトリの中の位置（既定はカレントディレクトリ） |
| `ndf progress units run` | `machine_id`（string・必須・位置）<br>`--cwd`（string・任意）: 対象のリポジトリの中の位置（既定はカレントディレクトリ） |
| `ndf progress units sync` | `machine_id`（string・任意・位置）: 省けば環境変数 NDF_MACHINE_ID<br>`--cwd`（string・任意）: 対象のリポジトリの中の位置（既定はカレントディレクトリ） |
| `ndf progress wait` | `machine_id`（string・必須・位置）<br>`--timeout`（number・任意・既定 `3000.0`）: 待つ秒数の上限<br>`--after`（number・任意）: この時刻（epoch 秒）より後に conductor へ戻した単位だけを返す（単位の止まりを返した wait の next が渡す）<br>`--cwd`（string・任意）: 対象のリポジトリの中の位置（既定はカレントディレクトリ） |

結果の `metrics`: `answer`（string）・`behavior_docs_in_diff`（integer）・`cancelled_rows`（integer）・`code_in_diff`（integer）・`current_id`（string）・`disabled`（array of string）・`docs_only_diff`（integer）・`gate`（object）・`history`（array of object）・`machine_id`（string）・`mode`（string）・`move`（string）・`moved`（integer）・`outputs`（array of string）・`recovery`（object）・`request_id`（string）・`rev`（integer）・`rows`（integer）・`run`（string）・`seq`（integer）・`seqs`（array of integer）・`stage`（string）・`state`（string か null）・`step`（string）・`valid`（boolean）。`items` の要素: `at`（string か null）・`branch`（string）・`cause`（object）・`changed`（boolean）・`elapsed`（number か null）・`error`（string）・`from`（string）・`gates`（array of string）・`kept`（string）・`key`（string）・`kind`（string）・`label`（string）・`moved`（boolean）・`new_stop`（boolean）・`next`（object）・`number`（integer）・`outputs`（array of string）・`path`（string）・`phase`（string か null）・`pr`（integer か null）・`reason`（string か null）・`restored`（string）・`retired`（string）・`round`（integer）・`set_aside`（string）・`sha256`（string）・`source`（string か null）・`stage`（string）・`state`（string か null）・`step`（string か null）

## `ndf project`

内部（予告なく変えてよい）。[引数のスキーマ](../../contracts/schemas/io/project.args.schema.json)・[結果のスキーマ](../../contracts/schemas/io/project.result.schema.json)

| 呼び方 | 引数 |
| --- | --- |
| `ndf project branch-strategy` | `verb`（string・必須・位置・値 `init`・`measure`・`write`・`remove`）: init・measure・write・remove<br>`--kind`（string・任意・値 `web-develop`・`web-trunk`・`mobile`・`docs`・`plugin`）: 代表のリポジトリの種類（init は必須。measure・write は候補の先頭にする）<br>`--answers`（string・任意）: 質問への回答（セクションの JSON Pointer → 値）<br>`--result`（string・任意）: write の基盤にする measure の結果（省けば今のセクション、無ければ測り直す）<br>`--digest`（string・任意）: 示した差分のハッシュ。合うときだけ書く<br>`--dry-run`（boolean・任意）: init で書かずに差分とハッシュだけを示す<br>`--root`（string・任意・既定 `"."`）: リポジトリの作業場所 |
| `ndf project check` | `--force`（boolean・任意）: 新しくても古いと判定する（手動の再解析）<br>`--root`（string・任意・既定 `"."`）: リポジトリの作業場所 |
| `ndf project measure` | `--out`（string・必須）: 測定の結果の保存先（リポジトリの外の一時ディレクトリ）<br>`--budget`（number・任意）: 締め切りの秒（省けば上限の設定の project.measure）<br>`--root`（string・任意・既定 `"."`）: リポジトリの作業場所 |
| `ndf project protect` | `--digest`（string・任意）: 示した差分のハッシュ。合うときだけ GitHub の設定を変える<br>`--root`（string・任意・既定 `"."`）: リポジトリの作業場所 |
| `ndf project schema` | `--out`（string・任意）: 書く先。省けば標準出力 |
| `ndf project write` | `--measure`（string・必須）: ndf project measure の測定の結果<br>`--answers`（string・任意）: 質問の項目への回答（キー → {value} か {unknown}）<br>`--dry-run`（boolean・任意）: 書かずに差分だけを出す<br>`--root`（string・任意・既定 `"."`）: リポジトリの作業場所 |

結果の `metrics`: `applied`（boolean）・`digest`（string）・`dry_run`（boolean）・`elapsed_seconds`（number）・`files`（array of string）・`inputs`（integer）・`measured`（integer）・`out`（string）・`question`（integer）・`unknown`（integer）・`unknown_items`（array of string）・`written`（integer）。`items` の要素: `analyzed`（—）・`declared`（—）・`kept_previous`（boolean）・`key`（string）・`kind`（string）・`name`（string）・`origin`（string）・`pattern`（string）・`reason`（string）・`result`（string）・`source`（string）・`text`（string）

## `ndf queue`

内部（予告なく変えてよい）。[引数のスキーマ](../../contracts/schemas/io/queue.args.schema.json)・[結果のスキーマ](../../contracts/schemas/io/queue.result.schema.json)

| 呼び方 | 引数 |
| --- | --- |
| `ndf queue` | `--concurrency`（integer・任意）: マシン全体で同時に流す ndf run の数の上限（1 以上）。回っている計画にも別の値を渡すと、流しているものを止めずに変わる。省けば前に決めた値、無ければ ndf run の工程の定義の concurrency<br>`--priority`（integer・任意）: 打った所のリポジトリの、このマシンでの優先（1 以上。小さいほど先に流す）。別の値を渡すと変わる<br>`--scope`（string・任意）: 打った所のリポジトリの、流してよい Issue の範囲（milestone:<題>・label:<名前>）。all で外す。別の値を渡すと変わる<br>`--account`（string・任意）: 判断の AI を起動する中継の登録済みアカウント。省けば起動ごとに登録簿から選ぶ<br>`--detach`（boolean・任意）: 会話と分離した tmux のセッションの中で動かし、すぐに戻る<br>`--detached`（string・任意）<br>`--status`（boolean・任意）: 何も進めず、計画の状態を出す<br>`--wait`（boolean・任意）: 人に問う・止まった・バージョンを出したなどの事象が出るか上限の秒（約 30 分）で戻り、前の待ちからの変化と次の待ち（next）を返す。背景で打ち、戻るたびに利用者へ短く報告して next を実行する<br>`--ask`（string・任意）: 人の要望を送る。次の判断で反映する<br>`--pause`（boolean・任意）: 中断する。流している ndf run は工程の境目で止まる<br>`--resume`（boolean・任意）: 中断した所から続ける<br>`--leave`（boolean・任意）: 打った所のリポジトリを計画から外す。流している ndf run は終わるまで流す<br>`--within`（number・任意）: --pause の時間の上限。過ぎたら今の工程を捨てて止める<br>`--after`（integer・任意）: --wait の、前の待ちが返した最後の事象の番号。省けば今の最後の番号 |

結果の `metrics`: `after`（integer）・`asking`（integer）・`concurrency`（integer か null）・`cycle`（integer）・`judgments`（array）・`last_seq`（integer）・`newer_version`（object か null）・`queued`（integer）・`repos`（array）・`runner`（object か null）・`running`（integer）・`sent_to`（string）・`state`（string）・`status_version`（integer）・`stopping`（integer）・`usage`（object か null）・`usd`（number）・`wishes`（array）・`woke_by`（string）。`items` の要素: `approval`（object）・`attach`（string か null）・`holder`（object）・`included_pulls`（object）・`kind`（—）・`level_reason`（object）・`lines`（integer か null）・`name`（string）・`position`（integer か null）・`pulls`（array）・`reason`（string か null）・`repo`（string）・`result`（string）・`rollback`（object）・`server`（string）・`session`（string）・`since`（string か null）・`title`（string か null）・`user_impact`（object）・`waits`（array of object）

## `ndf records`

内部（予告なく変えてよい）。[引数のスキーマ](../../contracts/schemas/io/records.args.schema.json)・[結果のスキーマ](../../contracts/schemas/io/records.result.schema.json)

| 呼び方 | 引数 |
| --- | --- |
| `ndf records cleanup-stage` | `--cwd`（string・任意）: 対象のリポジトリの中の位置（既定はカレントディレクトリ）<br>`prs`（array of integer・必須・位置） |
| `ndf records close-check` | `--cwd`（string・任意）: 対象のリポジトリの中の位置（既定はカレントディレクトリ）<br>`issue`（integer・必須・位置）<br>`--verification`（string・任意）: リリース後テストの記録（release-verification のスキーマの JSON）<br>`--records`（string・任意）: release-steps records --version の出力（結果 JSON）を保存したファイル。届け先ごとに判定する<br>`--skipped-deploy`（string・任意）: デプロイを飛ばした実行のステートマシンの ID（--verification と一緒に必須。記録の state_machine と同じ値）<br>`--require`（boolean・任意）: 記録が無ければ閉じない |
| `ndf records close-release` | `--cwd`（string・任意）: 対象のリポジトリの中の位置（既定はカレントディレクトリ）<br>`--pr`（integer・必須）: 記録の PR（リリース記録と対応の記録を持つ PR）の番号<br>`--version`（string・必須）: 閉じるリリースの値（リリース記録の version）。渡した値の記録だけから代表とテストの記録を選ぶ<br>`--release`（integer・任意）: 本番の PR の番号。渡すとその本番の PR の記録だけから選ぶ<br>`--unit`（string・任意）: リリースの単位の名前（単位が 2 つ以上のリリース）。渡すとその単位の記録だけから選ぶ<br>`--stage`（string・必須・値 `デプロイ`・`リリース後テスト`・`振り返り`）: 最終工程（閉じる条件 3 の記録の求め方が決まる）<br>`--require`（boolean・任意）: リリース後テストの記録が無ければ閉じない |
| `ndf records design check` | `--cwd`（string・任意）: 対象のリポジトリの中の位置（既定はカレントディレクトリ）<br>`files`（array of string・任意・位置）: 全行を検査するファイル（名前を問わない。--base とどちらか一方）<br>`--base`（string・任意）: マージ先のブランチ名。分岐点からの差分の設計成果物の、変えた行を検査する<br>`--remote`（string・任意）: 起点のリモート名（既定は .ndf/worktree.json の remote）<br>`--result`（string・任意）: 標準出力と同じ結果を書くファイル |
| `ndf records design mock` | `--cwd`（string・任意）: 対象のリポジトリの中の位置（既定はカレントディレクトリ）<br>`--design-gate`（boolean・任意）: 工程の入力（環境変数 NDF_STAGE_INPUT）のレビューした HEAD を読む<br>`--pr`（integer・任意）: PR の番号。PR の今の head を読む（--issue が必要）<br>`--issue`（array of integer・任意）: --pr で確かめる Issue の番号（何度でも） |
| `ndf records docs build` | `--cwd`（string・任意）: 対象のリポジトリの中の位置（既定はカレントディレクトリ）<br>`--check`（boolean・任意）: 書かずに、組み立てられるかと断片の無いモジュール・工程を見る |
| `ndf records docs html` | `--cwd`（string・任意）: 対象のリポジトリの中の位置（既定はカレントディレクトリ）<br>`src`（string・必須・位置）: 文書（.md）を置いたディレクトリ<br>`--out`（string・必須）: HTML を書くディレクトリ<br>`--include`（array of string・任意）: 変換する文書の gitignore の形のパターン（何度でも。既定は **/*.md）<br>`--title`（string・任意・既定 `"文書"`）: サイトの題<br>`--version`（string・任意・既定 `""`）: 見出しの帯に出すバージョン（コミットなど）<br>`--source-url`（string・任意・既定 `""`）: SSOT のパスと入力の外へのリンクの前に付ける URL（例 https://github.com/<所有者>/<名前>/blob/<コミット>）<br>`--mermaid`（string・任意・既定 `""`）: mermaid の図を SVG に描くコマンド（-i・-o・-I を足して打つ。省けば図の元を残す） |
| `ndf records docs split` | `--cwd`（string・任意）: 対象のリポジトリの中の位置（既定はカレントディレクトリ）<br>`documents`（array of string・必須・位置）: 分ける文書（docs/<対象>/<文書のパス>.md） |
| `ndf records glossary meanings` | `--cwd`（string・任意）: 対象のリポジトリの中の位置（既定はカレントディレクトリ） |
| `ndf records glossary render` | `--cwd`（string・任意）: 対象のリポジトリの中の位置（既定はカレントディレクトリ）<br>`--check`（boolean・任意）: 書かずに、今と違うファイルを出す |
| `ndf records gws-check` | `--cwd`（string・任意）: 対象のリポジトリの中の位置（既定はカレントディレクトリ） |
| `ndf records handoff check` | `--cwd`（string・任意）: 対象のリポジトリの中の位置（既定はカレントディレクトリ）<br>`path`（string・必須・位置）<br>`--trim`（boolean・任意）: テンプレートに無いセクションを退避先へ移してから確かめる<br>`--history`（string・任意）: 退避先（--trim のとき要る） |
| `ndf records issues answer` | `--cwd`（string・任意）: 対象のリポジトリの中の位置（既定はカレントディレクトリ）<br>`--list`（string・必須）: 一覧の識別子（propose の metrics.list）<br>`--sha256`（string・必須）: 質問に添えた一覧のファイルの SHA-256（propose の metrics.sha256）<br>`--value`（string・必須・値 `approved`・`refused`）: 人の回答<br>`--by`（string・必須）: 回答者の名前（記録に残すだけで、人の回答かの判定には使わない）<br>`--via`（string・必須・値 `chat`・`lane`）: 回答を受けた経路（chat: 利用者との会話、lane: レーンの質問のリクエスト）<br>`--answer-id`（string・任意）: レーンに届いた質問のリクエストの ID。--via lane の場合は必須で、省くと回答を記録しない |
| `ndf records issues check` | `--cwd`（string・任意）: 対象のリポジトリの中の位置（既定はカレントディレクトリ）<br>`--root`（array of string・任意）: 調べる作業場所（繰り返せる。既定は --cwd のリポジトリのルート）。何も書き換えない |
| `ndf records issues cleanup` | `--cwd`（string・任意）: 対象のリポジトリの中の位置（既定はカレントディレクトリ）<br>`--list`（string・`--machine`・`--due` と合わせてどれか 1 つが必須）: 退避するときに渡す、承認した一覧の識別子（cleanup --list <ID>）。追跡していないファイルを退避して中身を確かめる。--purge・--machine・--due とは一緒に渡さない<br>`--purge`（boolean・`--list` とどちらか一方が必須）: 完全に削除するときに渡す（cleanup --purge --machine <ID> か cleanup --purge --due）。完了か中止になったスプリントの、退避した文書を完全に削除する。--list とは一緒に渡さない<br>`--machine`（string・`--list`・`--due` と合わせてどれか 1 つが必須）: --purge と一緒に渡す（--due とどちらか一方）。--with-retries を省くと、指定したスプリントの一覧だけを扱う。付けると、削除の再試行が必要な一覧を持つほかの完了・中止済みスプリントも削除処理の対象にする<br>`--due`（boolean・`--list`・`--machine` と合わせてどれか 1 つが必須）: --purge と一緒に渡す（--machine とどちらか一方）。続きの必要な一覧をすべて扱う<br>`--report-file`（boolean・任意）: --purge と一緒にだけ渡せる。残した行と停止理由をファイルに書く（背景の起動）<br>`--lock-fd`（integer・任意）: --purge と一緒にだけ渡せる。呼び出し元が取って引き継いだ一覧の保存先のロックの記述子<br>`--with-retries`（boolean・任意）: --purge --machine と一緒にだけ渡せる。指定したスプリントに加え、削除の再試行が必要な一覧（一時的に確かめられなかった行が残る一覧）を持つほかの完了・中止済みスプリントも削除処理の対象にする。削除条件を満たす退避文書は完全に削除する（完了・中止の後の削除と同じ対象） |
| `ndf records issues migrate` | `--cwd`（string・任意）: 対象のリポジトリの中の位置（既定はカレントディレクトリ）<br>`--root`（string・任意）: 移す作業場所（既定は --cwd のリポジトリのルート）<br>`--dry-run`（boolean・任意）: 何も書かずに、移すファイルと残すファイルだけを返す<br>`--with-settings`（boolean・任意）: 用語集の設定の対象パスの旧い形の glob も新しい形にする。追跡している設定は、書き換える前の内容に対する個別の承認（操作 settings の一覧）があるか、スプリントの PR の承認ゲートで人が差分を見ると確かめられたときに書き換える。追跡していない設定は、個別の承認があるときだけ書き換える<br>`--machine`（string・任意）: 設定の差分をスプリントの PR の承認ゲートで人が見るかを確かめるスプリント（無ければ環境変数 NDF_MACHINE_ID。両方あれば同じであること） |
| `ndf records issues propose` | `--cwd`（string・任意）: 対象のリポジトリの中の位置（既定はカレントディレクトリ）<br>`--operation`（string・必須・値 `migrate`・`settings`・`cleanup`）: 一覧の操作（移行・設定の書き換え・片付け）<br>`--root`（string・任意）: 一覧を作る作業場所（既定は --cwd のリポジトリのルート）<br>`--machine`（string・任意）: 回答を記録し、完全に削除する契機にするスプリント（無ければ環境変数 NDF_MACHINE_ID）<br>`--path`（array of string・任意）: 一覧に載せる元のパス（繰り返せる。片付けでは省けない）<br>`--destination`（array of string・任意）: <元のパス>=<AI が確かめた中身を移した先>（片付け。確定仕様のパスか Issue・PR の URL）<br>`--destination-version`（array of string・任意）: <元のパス>=<確かめたときに読んだ、中身を移した先のバージョン>（片付け。commit:<SHA>,blob:<SHA> か body-sha256:<SHA-256>） |
| `ndf records issues restore` | `--cwd`（string・任意）: 対象のリポジトリの中の位置（既定はカレントディレクトリ）<br>`--list`（string・必須）: 退避した一覧の識別子（片付けの結果の restore に書いたもの）<br>`--row`（integer・必須）: 元のパスへ戻す一覧の行の番号<br>`--by`（string・必須）: 元のパスへ戻すと回答した人の名前（記録に残す）<br>`--via`（string・必須・値 `chat`・`lane`）: 戻す指示を受けた経路（chat: 利用者との会話、lane: レーンの質問のリクエスト）。answer の --via と同じ<br>`--answer-id`（string・任意）: レーンに届いた質問のリクエストの ID。--via lane の場合は必須で、省くと何も動かさない |
| `ndf records mvv answer` | `--cwd`（string・任意）: 対象のリポジトリの中の位置（既定はカレントディレクトリ）<br>`--version`（integer・任意）: 回答したときの MVV のバージョン（無ければ worktree の設定の現行のバージョン） |
| `ndf records mvv cite` | `--cwd`（string・任意）: 対象のリポジトリの中の位置（既定はカレントディレクトリ）<br>`--gate`（string・必須・値 `design`・`release`）: 資料を返す承認ゲートの区分（design なら「目指す姿の根拠」のセクションと、決定ごとの根拠の行の有無も確かめる）<br>`--base`（string・必須）: ベースブランチ（取得して承認済みの MVV を読む）<br>`files`（array of string・必須・位置）: 確かめる承認資料 |
| `ndf records mvv current` | `--cwd`（string・任意）: 対象のリポジトリの中の位置（既定はカレントディレクトリ）<br>`--base`（string・必須）: ベースブランチ<br>`--allow-mismatch`（boolean・任意）: 本文が承認の記録と合わなくても止まらず、警告を付けて状態だけを返す |
| `ndf records mvv gate` | `--cwd`（string・任意）: 対象のリポジトリの中の位置（既定はカレントディレクトリ）<br>`--gate`（string・必須・値 `design`・`release`）: 承認ゲートの区分<br>`--machine`（string・任意）: ステートマシンの ID（プランの外で打つとき。環境変数 NDF_STAGE_INPUT の代わりに文脈から入力を組み、両方は渡せない）。NDF_STAGE_INPUT は工程の入力の規約 stage-in の平らな形で、外れれば invalid、キーが足りなければ input_missing で止まる<br>`--expect-pr`（integer・任意）: 承認する PR の番号。判定に使う PR（release は入力の pr。design は入力の worktree のブランチの開いた PR で、worktree が無ければ対象のリポジトリのルートのブランチの開いた PR）と違えば、PR の中身を読まず判定もコメントもせずに not_applicable で止まる<br>`--ask-human`（boolean・任意）: 承認ゲートが人の回答を待つと決まっているときに渡す。判定は打つが省かず、PR にマージの承認の証跡を書かない<br>`--no-skip`（boolean・任意）: 承認ゲートを省かない（承認でない回答が残るとき） |
| `ndf records mvv signals` | `--cwd`（string・任意）: 対象のリポジトリの中の位置（既定はカレントディレクトリ）<br>`--base`（string・必須）: ベースブランチ |
| `ndf records preflight` | `--cwd`（string・任意）: 対象のリポジトリの中の位置（既定はカレントディレクトリ） |
| `ndf records reading add` | `--cwd`（string・任意）: 対象のリポジトリの中の位置（既定はカレントディレクトリ）<br>`--file`（string・必須）: 入力の JSON のファイル |
| `ndf records reading check` | `--cwd`（string・任意）: 対象のリポジトリの中の位置（既定はカレントディレクトリ）<br>`--gate`（string・必須・値 `design`・`release`）: 承認ゲートの種類<br>`--pr`（integer・必須）: 承認する PR の番号<br>`--material`（string・任意）: 会話のセッションのリリースで present に渡す承認資料のファイル<br>`--questions-out`（string・必須）: 作り直した承認の質問（questions）を書くファイル<br>`--head`（string・任意）: 承認資料で見た PR の HEAD（違えば止まる）<br>`--base`（string・任意）: 承認資料で見た PR のマージ先（違えば止まる）<br>`--title-sha256`（string・任意）: 承認資料で見た PR の題の sha256（違えば止まる）<br>`--body-sha256`（string・任意）: 承認資料で見た PR の本文の sha256（違えば止まる） |
| `ndf records reading prompt` | `--cwd`（string・任意）: 対象のリポジトリの中の位置（既定はカレントディレクトリ）<br>`--file`（string・必須）: 入力の JSON のファイル |
| `ndf records requirements pr-body` | `--cwd`（string・任意）: 対象のリポジトリの中の位置（既定はカレントディレクトリ）<br>`--issue`（array of integer・任意）: PR の対象の Issue の番号（繰り返せる。無ければ本文を変えない）<br>`--mode`（string・任意・既定 `""`）: 工程の入力のモード（legacy-refactor なら本文を変えない。空は要求仕様書を求める）<br>`--branch`（string・必須）: PR の head にするブランチ<br>`--remote`（string・必須）: head を照会し、リンクのリポジトリにする git のリモートの名前<br>`--out`（string・必須）: 置き換える PR の本文のファイル<br>`command`（array of string・任意・位置）: -- の後に、本文を作った後に置き換わるコマンド |
| `ndf records requirements show` | `--cwd`（string・任意）: 対象のリポジトリの中の位置（既定はカレントディレクトリ）<br>`--issue`（array of integer・必須）: 要求仕様書を読む Issue の番号（繰り返せる）<br>`--ref`（string・任意）: そのコミットかブランチのツリーだけを読む<br>`--release`（integer・任意）: リリース記録の PR。その対応の記録が指す本番へ入れた内容を読む（--version と一緒に）<br>`--version`（string・任意）: --release のリリース記録の値<br>`--unit`（string・任意）: --release のリリースの単位の名前（単位が 2 つ以上のときだけ）<br>`--base`（string・任意）: 起点のベースブランチ（既定は設定のスプリントの PR のマージ先）<br>`--out`（string・任意）: 要求仕様書の本文の出力先ディレクトリ。本文は issue-<番号>-requirements.md の名前で保存し、出力ファイルの権限を 0600 にする |
| `ndf records requirements stamp` | `--cwd`（string・任意）: 対象のリポジトリの中の位置（既定はカレントディレクトリ）<br>`--plan`（string・必須）: 条件一覧のハッシュ値の行を書く実装計画（作業場所の issues/<番号>/plan.md）<br>`--base`（string・任意）: 起点のベースブランチ（既定は設定のスプリントの PR のマージ先） |
| `ndf records spec finalize` | `--cwd`（string・任意）: 対象のリポジトリの中の位置（既定はカレントディレクトリ）<br>`--spec`（array of string・必須）: 溶かした先の確定仕様（複数可）<br>`--remove`（array of string・任意）: 消す設計（複数可）<br>`--source-of`（array of string・任意）: <語>=<ファイル> で語の SSOT を明示する<br>`--message（-m）`（string・任意）: コミットの件名。無ければコミットせずパスだけを出す |
| `ndf records usage report` | `--cwd`（string・任意）: 対象のリポジトリの中の位置（既定はカレントディレクトリ）<br>`--since`（string・必須）<br>`--until`（string・必須） |
| `ndf records usage stop` | `--cwd`（string・任意）: 対象のリポジトリの中の位置（既定はカレントディレクトリ） |

結果の `metrics`: `bytes`（integer）・`commit`（string）・`lines`（integer）・`list`（string）・`machine_id`（string）・`prompt`（string）・`revision_due`（boolean）・`seqs`（array of integer）・`sha256`（string）・`target`（object）。`items` の要素: `after`（string）・`agent_id`（string）・`at`（string）・`before`（string）・`body`（string）・`body_path`（string）・`broken_rows`（integer）・`caller`（string）・`category`（string）・`cause`（object）・`changed`（string）・`changes`（array of object）・`closable`（boolean）・`closed_issues`（integer）・`commit`（string か null）・`condition`（string）・`context`（string）・`criteria_digest`（string）・`destination`（string）・`detail`（string）・`entries`（array of object）・`error`（string）・`files`（array of string）・`gate`（—）・`index_after`（string）・`index_before`（string）・`index_changes`（array of object）・`issue`（integer）・`kind`（string）・`lines`（integer か array）・`missing`（string）・`missing_path`（string）・`moved`（string）・`mvv_version`（integer か null）・`name`（string）・`number`（integer）・`numbers`（array of integer）・`overrides`（integer）・`path`（string）・`pr`（—）・`prs`（array of object）・`question_key`（string）・`reads`（array of object）・`reason`（string）・`repo`（string）・`restore`（string）・`result`（string）・`root`（string）・`rule`（string）・`sha256`（string）・`since`（string）・`source`（string）・`state`（—）・`status`（string）・`summary`（string）・`target`（string）・`term`（string）・`text`（string）・`transcript`（string）・`unknown`（integer）・`unknown_pass`（integer）・`unknown_rows`（integer）・`until`（string）・`usage`（object か string）・`version`（integer）・`violation`（string）・`warnings`（array of string）・`word`（string）

## `ndf refactor`

内部（予告なく変えてよい）。[引数のスキーマ](../../contracts/schemas/io/refactor.args.schema.json)・[結果のスキーマ](../../contracts/schemas/io/refactor.result.schema.json)

| 呼び方 | 引数 |
| --- | --- |
| `ndf refactor collected` | `--paths`（array of string・必須）<br>`--timeout`（number・任意）<br>`--work`（string・任意・既定 `"."`） |
| `ndf refactor follow` | `--pushed`（string・必須）<br>`--branch`（string・必須）<br>`--remote`（string・必須）<br>`--work`（string・任意・既定 `"."`） |
| `ndf refactor release` | `--pr`（integer・必須）<br>`--work`（string・任意・既定 `"."`） |
| `ndf refactor run` | `--pr`（integer・`--pr-base` とどちらか一方が必須）<br>`--pr-base`（string・`--pr` とどちらか一方が必須）<br>`--branch`（string・必須）<br>`--base`（string・必須）<br>`--scope`（array of string・必須）<br>`--required`（array of string・任意）<br>`--local-test`（boolean・任意）<br>`--pushed-out`（string・任意）<br>`--ci-test`（array of string・任意）<br>`--symbols`（array of string・任意）<br>`--participants`（array of string・任意）<br>`--max-fix`（integer・任意・既定 `2`）<br>`--budget-minutes`（integer・任意）<br>`--safety-net-minutes`（number・任意）<br>`--candidates`（string・任意）<br>`--work`（string・任意・既定 `"."`） |
| `ndf refactor scope-args` | `--base`（string・必須）<br>`--tests`（array of string・任意）<br>`--scope`（array of string・任意）<br>`--work`（string・任意・既定 `"."`） |
| `ndf refactor state` | `--pr`（integer・必須）<br>`--work`（string・任意・既定 `"."`） |
| `ndf refactor tests` | `--changed`（array of string・必須）<br>`--work`（string・任意・既定 `"."`） |
| `ndf refactor touched` | `--base`（string・必須）<br>`--head`（string・任意・既定 `"HEAD"`）<br>`--scope`（array of string・必須）<br>`--symbols`（array of string・任意）<br>`--work`（string・任意・既定 `"."`） |

結果の `metrics`: `adopted`（integer）・`budget_minutes`（number）・`coding_minutes`（number）・`collected`（integer）・`deferred`（integer）・`files`（integer）・`fix_rounds`（integer）・`flaky_fixed`（integer）・`items`（integer）・`judged`（integer）・`kept`（integer）・`open`（integer）・`paths`（integer）・`plan_comment`（string）・`report`（string）・`reverted`（integer）・`safety_net_minutes`（number）・`scope_tests`（integer）・`skipped`（integer）・`swept`（integer）・`symbols`（integer）・`uncollected`（integer）・`undecided`（integer）・`unmapped`（integer）・`unreadable`（integer）・`whole_files`（integer）。`items` の要素: `by`（array of string）・`collected`（array of string）・`estimate`（object）・`feasibility`（array of object）・`files`（array of string）・`final`（object か null）・`head`（string）・`history`（array）・`id`（string）・`inherited`（array of string）・`kind`（string）・`outside_failures`（object）・`path`（string）・`paths`（array of string）・`phases`（object）・`reason`（string）・`rounds`（integer）・`start`（string）・`status`（string）・`symbol`（string）・`symbols`（object）・`tier`（string）・`title`（string）・`uncollected`（array of string）・`undecided`（array of string）・`unmapped`（array of string）・`unreadable`（array of string）・`whole_files`（array of string）

## `ndf relay`

内部（予告なく変えてよい）。[引数のスキーマ](../../contracts/schemas/io/relay.args.schema.json)・[結果のスキーマ](../../contracts/schemas/io/relay.result.schema.json)

| 呼び方 | 引数 |
| --- | --- |
| `ndf relay account add` | `name`（string・必須・位置）: アカウントの名前（英小文字・数字・- と _ の 32 字まで）<br>`--code`（string・任意）: 認可コード。- なら標準入力の 1 行（引数と記録に残さない） |
| `ndf relay account add-api-key` | `name`（string・必須・位置）: API キーの名前<br>`--account`（string・必須）: 結び付ける登録済みアカウント<br>`--key-file`（string・任意）: キーの値を 1 行目に持つファイル（省けば標準入力の 1 行）<br>`--monthly`（string・任意）: 月の額（ドル）<br>`--grant`（string・任意）: 付与の額（ドル）。渡すと、続けて管理用のサインインまで行う<br>`--granted-at`（string・任意）: 付与の日時（ISO 8601。時間帯を省けば利用者の時間帯）<br>`--expires-at`（string・任意）: 付与の有効期限（ISO 8601。時間帯を省けば利用者の時間帯）<br>`--org`（string・任意）: 組織の名前（同じ組織のキーは同じ名前にし、サインインを使い回す。省けばキーの名前）<br>`--admin-key`（boolean・任意）: ant でサインインせず、標準入力の 1 行で Admin API キーを渡す（API キーの値の次の行）<br>`--install-ant`（boolean・任意）: ant CLI が無ければ入れる（利用者の同意） |
| `ndf relay account add-bedrock` | `--profile`（string・任意）: AWS のプロファイル<br>`--region`（string・任意）: 地域（省けばプロファイルの region）<br>`--model`（string・任意）: モデルの ID<br>`--yes`（boolean・任意）: 確かめが通れば保存する（前の設定を置き換える） |
| `ndf relay account api-key-admin` | `--org`（string・任意）: 組織の名前（同じ組織のキーは同じ名前にし、サインインを使い回す。省けばキーの名前）<br>`--admin-key`（boolean・任意）: ant でサインインせず、標準入力の 1 行で Admin API キーを渡す（API キーの値の次の行）<br>`--install-ant`（boolean・任意）: ant CLI が無ければ入れる（利用者の同意）<br>`name`（string・必須・位置）: API キーの名前 |
| `ndf relay account api-key-grant` | `name`（string・必須・位置）: API キーの名前<br>`usd`（string・必須・位置）: 付与の額（ドル）<br>`granted_at`（string・必須・位置）: 付与の日時（ISO 8601。時間帯を省けば利用者の時間帯）<br>`expires_at`（string・必須・位置）: 付与の有効期限（同じ形） |
| `ndf relay account api-key-helper` | `target`（string・必須・位置）: metered か API キーの名前<br>`fingerprint`（string・任意・位置）: キーの値の SHA-256 の 16 進（metered だけ）<br>`--generation`（string・任意）: 起動のときの登録簿のキーの世代（API キーの名前だけ）<br>`--record`（string・任意）: 払い出しの記録（ラッパーが作る）<br>`--id`（string・任意）: helper の ID<br>`--pin`（string・任意）: 確かめた設定への固定のファイル（ラッパーと ndf plan が作る） |
| `ndf relay account api-key-monthly` | `name`（string・必須・位置）: API キーの名前<br>`usd`（string・必須・位置）: 月の額（ドル。0 で外す） |
| `ndf relay account api-key-use` | `mode`（string・任意・位置・値 `off`・`always`・`near-limit`）: 使い方（省けば今の値を出す）<br>`--weekly-at`（string・任意）: 閾値（百分率。1〜100） |
| `ndf relay account capacity` | `name`（string・必須・位置）: アカウントの名前<br>`five`（string・必須・位置）: 5 時間のクォータ（USD か -）<br>`seven`（string・必須・位置）: 週のクォータ（USD か -） |
| `ndf relay account check` | `target`（string・必須・位置）: metered か API キーの名前 |
| `ndf relay account clear` | 引数を受けない |
| `ndf relay account config-gate` | `--pin`（string・必須）: 確かめた設定への固定のファイル<br>`--record`（string・任意）: 払い出しの記録（ラッパーが作る）<br>`--id`（string・任意）: helper の ID |
| `ndf relay account list` | 引数を受けない |
| `ndf relay account remove` | `target`（string・必須・位置）: アカウントの名前・metered・API キーの名前 |
| `ndf relay account show` | 引数を受けない |
| `ndf relay account use` | `name`（string・必須・位置） |
| `ndf relay answer` | `name`（string・必須・位置）: 回答を渡す名前つきのラッパー<br>`--tool-use-id`（string・必須）: 開いている質問の ID（AskUserQuestion の tool_use_id）<br>`--line`（string・`--withdraw` とどちらか一方が必須）: 会話へ入力する回答の 1 行（- で始まる行は断る）<br>`--withdraw`（string・`--line` とどちらか一方が必須）: 結果が未確定（pending）の回答の要求を、その試行の ID で取り下げる<br>`--require-cache`（boolean・任意）: 会話のキャッシュが生きていると確かめられたときだけ渡す（失効か不明なら子を止めない） |
| `ndf relay cache report` | `--since`（string・任意）: この日時（ISO 8601）以後に始まった待ちと、以後の Stop の行だけを集計する |
| `ndf relay cap` | `--named`（integer・任意）: マシンの設定の上限を書く（1 以上の整数）<br>`--clear`（boolean・任意）: マシンの設定を消す（環境変数 → 上限の設定に戻る） |
| `ndf relay context calibrate` | `--days`（integer・任意・既定 `30`）: 較正に使う直近の日数 |
| `ndf relay context record` | `--verdict`（string・任意・値 `再起動`）: 再起動の行を書く（--reason と組む）<br>`--event`（string・任意・値 `引継ぎ開始`・`復元完了`）: マーカーの行を書く<br>`--reason`（string・任意・値 `容量`・`運用上限`・`費用`・`独立性`・`手動`・`カットポイント`・`待ち`）: 再起動の理由<br>`--work`（string・必須）: 作業の識別子（課題番号の並び） |
| `ndf relay context report` | `--work`（string・任意）: 集計する作業の識別子<br>`--all`（boolean・任意）: 記録にあるすべての作業を集計する<br>`--since`（string・任意）: この日（YYYY-MM-DD）以降の判定の行だけを読む<br>`--from`（string・任意）: この時刻（ISO 8601）からの呼び出しと行だけを数える<br>`--until`（string・任意）: この時刻（ISO 8601）までの呼び出しと行だけを数える |
| `ndf relay context resolve` | 引数を受けない |
| `ndf relay decide` | 引数を受けない |
| `ndf relay denials-reset` | `name`（string・必須・位置）: 拒否の通算を戻す名前つきのラッパー（レーンでは "$NDF_RELAY_NAME"） |
| `ndf relay ls` | `--activity`（boolean・任意）: 動いている行に conductor の活動（turn_done・moved・background）も載せる |
| `ndf relay mark` | `session_id`（string・必須・位置） |
| `ndf relay notice` | 引数を受けない |
| `ndf relay pending` | 引数を受けない |
| `ndf relay restart` | `name`（string・必須・位置） |
| `ndf relay run` | `--name`（string・任意）<br>`rest`（array of string・任意・位置）<br>`--prompt`（string・任意） |
| `ndf relay spawn` | `--name`（string・任意）<br>`rest`（array of string・任意・位置）<br>`--cwd`（string・任意）<br>`--role`（string・任意）<br>`--plan`（string・任意）<br>`--seat`（string・任意）<br>`--held`（array of string・任意）: 起動の許可が数えた、実行中の行を持つレーンの名前（ラッパーの生死を問わない。ハブも数える）<br>`--standby`（array of string・任意）: 起動の許可が数えた待機レーンの名前（--held の部分集合。ハブは本数から引く）<br>`--replace`（boolean・任意）: 同じ名前のラッパーを、上限を判定してから止めて置き換える<br>`--seated`（boolean・任意）: 行を始めた起動の席を使う続きの起動（本数を判定しない）<br>`--if-absent`（boolean・任意）: 置き換えの対象が動いていれば、止めも起動もせずに成功で返す（消えたラッパーの起動し直し） |
| `ndf relay stop` | `name`（string・任意・位置）: 止めるラッパーの名前<br>`--all`（boolean・任意）: 動いている名前つきのラッパーをすべて止める |

結果の `metrics`: `accounts`（integer）・`by_version`（object）・`d_median`（number か null）・`decide_from`（integer）・`estimated_avoided_cost`（number）・`estimated_avoided_rewrites`（integer）・`estimated_avoided_tokens`（number）・`hit_rate_by_age`（object）・`inside`（boolean）・`keys`（integer）・`limit`（integer）・`limit_stopped_waits`（integer）・`logs`（integer）・`orphan_results`（integer）・`partial_waits`（integer）・`preempted_wakes`（integer）・`samples`（integer）・`skipped`（integer）・`source`（string）・`stopped`（integer）・`unmatched_stopped_waits`（integer）・`unmatched_wakes`（integer）・`unpriced_waits`（integer）・`usage_skipped`（integer）・`value`（integer）・`voided_waits`（integer）・`wait_seconds`（object）・`waits`（integer）・`wake_cost_median`（number か null）・`wakes`（integer）・`withdraw`（string）・`works`（integer）。`items` の要素: `account`（string か null）・`api_key_id`（string）・`args`（array か null）・`at`（string）・`auto_compacts`（integer か string）・`background`（integer か null）・`band`（string か null）・`basis`（string か null）・`cap`（integer）・`capacity_declared`（object）・`context`（integer か null）・`cwd`（string か null）・`decide_from`（integer）・`details`（object）・`effective_limit`（integer か null）・`email`（string か null）・`error`（string か null）・`estimate`（object か null）・`event`（string）・`expires_at`（string）・`fetched_at`（string か null）・`five_hour`（number か null）・`five_hour_resets_at`（string か null）・`grant_expires_at`（string）・`grant_usd`（number）・`handoff_calls`（number か null）・`handoff_output`（number か null）・`keys`（array）・`kind`（string）・`left_usd`（number か null）・`limit`（integer）・`missing`（array）・`model`（string か null）・`monthly_usd`（number か null）・`moved`（number か null）・`name`（string）・`ok`（boolean）・`org`（string）・`org_name`（string か null）・`parts`（object）・`passed_once`（boolean）・`path`（string）・`pending`（array か null）・`percent`（number か null）・`pid`（integer か null）・`pinned`（boolean）・`plan`（string か null）・`position`（string）・`profile`（string か null）・`prompt`（string）・`provider`（string）・`quality`（object）・`reason`（string か null）・`refusal`（string）・`registered`（boolean）・`relay`（boolean）・`replaced`（boolean）・`restart_count`（integer）・`restarts`（object）・`restore_calls`（number か null）・`restore_context`（number か null）・`restores`（array）・`role`（string か null）・`run`（string）・`running`（boolean か integer）・`runtime`（string）・`samples`（object）・`seat`（string か null）・`session_id`（string か null）・`sessions`（integer）・`seven_day`（number か null）・`seven_day_resets_at`（string か null）・`source`（string）・`sources`（object）・`stage`（string か null）・`stage_calls`（object）・`stage_expiries`（object）・`stall`（string か null）・`state`（string か null）・`status`（string か null）・`summary`（string）・`text`（string）・`transcript`（string か null）・`turn_done`（boolean か null）・`unknown_parts`（object）・`updated_at`（string か null）・`url`（string）・`use`（string）・`verdict`（string か null）・`version`（string）・`weekly_at`（number）・`window`（integer か null）・`work`（string）・`workflow`（string）

## `ndf release-steps`

内部（予告なく変えてよい）。[引数のスキーマ](../../contracts/schemas/io/release-steps.args.schema.json)・[結果のスキーマ](../../contracts/schemas/io/release-steps.result.schema.json)

| 呼び方 | 引数 |
| --- | --- |
| `ndf release-steps answer` | `--root`（string・任意・既定 `"."`）: リポジトリの根<br>`--repo`（string・任意）: <所有者>/<リポジトリ>。省けば origin<br>`--pr`（integer・必須）<br>`--answer`（string・任意・値 `approved`・`rejected`）: 回答（--resume が無いときは必須）<br>`--presented`（string・任意）: 提示した HEAD の SHA（present の outputs.head。--resume が無いときは必須）<br>`--resume`（integer・任意）: 写しだけを補う元の回答のコメントの ID（answer か present の next が返す。SSOT は書かない。#4795）<br>`--material-sha256`（string・任意）: 回答した承認資料のファイル全体の SHA-256（--by user で必須。present の routes が固定する。#4446）<br>`--presentation`（integer・任意）: 回答する提示のコメントの ID（--by user で必須。present の routes が固定する。#4795）<br>`--after`（string・任意）: 回答を問うた時点の有効な最新の回答のコメントの ID か none（--by user で必須。present の routes が固定する。#4795）<br>`--judged-base`（string・任意）: MVV 判定が読んだ資料の「マージ先:」の値（--by mvv。--judged-config と一緒に。#4795）<br>`--judged-config`（string・任意）: MVV 判定が読んだ資料の「設定のバージョン:」の値（--by mvv。--judged-base と一緒に。#4795）<br>`--by`（string・必須・値 `user`・`mvv`）: 回答した担い手（利用者 user / MVV 判定 mvv。迂回は user だけを数える） |
| `ndf release-steps approval-check` | `--root`（string・任意・既定 `"."`）: リポジトリの根<br>`--repo`（string・任意）: <所有者>/<リポジトリ>。省けば origin<br>`--pr`（integer・必須）<br>`--production`（string・必須） |
| `ndf release-steps approval-state` | `--root`（string・任意・既定 `"."`）: リポジトリの根<br>`--repo`（string・任意）: <所有者>/<リポジトリ>。省けば origin<br>`--pr`（integer・必須） |
| `ndf release-steps assemble` | `--root`（string・任意・既定 `"."`）: リポジトリの根<br>`--repo`（string・任意）: <所有者>/<リポジトリ>。省けば origin<br>`--base`（string・必須）: ベースブランチ（設定 project.json の branch_strategy.branches.base）<br>`--production`（string・必須）: 本番ブランチ（設定 project.json の branch_strategy.branches.production）<br>`--channel`（string・必須・値 `production`・`dev`）<br>`--level`（string・任意・既定 `"patch"`・値 `major`・`minor`・`patch`）<br>`--plugin`（string・任意）: ブランチの名前にバージョンを使うユニット（省けばユニットの順の先頭）<br>`--units`（array of string・任意）: 集めるスプリントブランチ（release_branch の設定で必須）<br>`--pr`（integer・任意）: 既にある PR の番号（承認の対象が production_pr の設定で必須。materials では、版上げの PR の今の HEAD とマージ先で資料を作り直す）<br>`--prs`（array of string・任意）: スプリントの PR を <番号>@<HEAD の SHA> で指定する（範囲の種類が trunk の設定だけ）。本番ブランチの最新コミットを起点に、一時的な作業場所で指定順にマージし、承認用の版上げ PR を作る（本番ブランチは変えない） |
| `ndf release-steps cleanup` | `--root`（string・任意・既定 `"."`）: リポジトリの根<br>`--repo`（string・任意）: <所有者>/<リポジトリ>。省けば origin<br>`--branch`（array of string・必須） |
| `ndf release-steps config-check` | `--root`（string・任意・既定 `"."`）: リポジトリの根<br>`--repo`（string・任意）: <所有者>/<リポジトリ>。省けば origin<br>`--before`（string・必須） |
| `ndf release-steps config-snapshot` | `--root`（string・任意・既定 `"."`）: リポジトリの根<br>`--repo`（string・任意）: <所有者>/<リポジトリ>。省けば origin<br>`--out`（string・必須） |
| `ndf release-steps dispatch-merge` | `--root`（string・任意・既定 `"."`）: リポジトリの根<br>`--repo`（string・任意）: <所有者>/<リポジトリ>。省けば origin<br>`--pr`（integer・必須）<br>`--approval`（integer・必須）: 承認の SSOT のコメントの ID（present・answer の next が渡す）<br>`--deadline`（string・任意）: 待ちの期限（ISO 8601。前の dispatch-merge の next が渡す。受けたら決め直さない）<br>`--wait-run`（integer・任意）: この ID の実行の完了を待つ（起動の要求を送らない）<br>`--wait-listed`（boolean・任意）: 最新の起動の要求の実行が一覧に載るまで待つ（起動の要求を送らない）<br>`--wait-queue`（boolean・任意）: PR がマージキューを出るまで待つ（起動の要求を送らない）<br>`--recheck`（boolean・任意）: 今の状態を確かめ直す（起動の要求を送らない）<br>`--redispatch`（boolean・任意）: 実行が一覧に載らなかった起動の要求を、受け付けられなかったとして起動し直す<br>`--reopen`（boolean・任意）: 起動の上限で止まった後に、同じ承認のまま上限を 1 回だけ数え直す<br>`--after-cancel`（integer・任意）: 利用者が続けると指示した、取り消された実行の ID（その後に 1 回だけ起動する） |
| `ndf release-steps guide-head` | `--root`（string・任意・既定 `"."`）: リポジトリの根<br>`--repo`（string・任意）: <所有者>/<リポジトリ>。省けば origin<br>`--remote`（string・必須）: 版上げのブランチを取得するリモートの名前<br>`--branch`（string・必須）: 版上げのブランチ<br>`--worktree`（string・必須）: 書き足しの作業場所 |
| `ndf release-steps materials` | `--root`（string・任意・既定 `"."`）: リポジトリの根<br>`--repo`（string・任意）: <所有者>/<リポジトリ>。省けば origin<br>`--base`（string・必須）: ベースブランチ（設定 project.json の branch_strategy.branches.base）<br>`--production`（string・必須）: 本番ブランチ（設定 project.json の branch_strategy.branches.production）<br>`--channel`（string・必須・値 `production`・`dev`）<br>`--level`（string・任意・既定 `"patch"`・値 `major`・`minor`・`patch`）<br>`--plugin`（string・任意）: ブランチの名前にバージョンを使うユニット（省けばユニットの順の先頭）<br>`--units`（array of string・任意）: 集めるスプリントブランチ（release_branch の設定で必須）<br>`--pr`（integer・任意）: 既にある PR の番号（承認の対象が production_pr の設定で必須。materials では、版上げの PR の今の HEAD とマージ先で資料を作り直す）<br>`--out`（string・任意）: 承認資料を書くファイル（省けば標準出力） |
| `ndf release-steps merge` | `--root`（string・任意・既定 `"."`）: リポジトリの根<br>`--repo`（string・任意）: <所有者>/<リポジトリ>。省けば origin<br>`--pr`（integer・必須）<br>`--budget`（number・必須）: 必須のチェックを待つ秒<br>`--approval`（string・任意）: 承認の SSOT のコメントの ID（数字だけ）。この承認でだけマージし、後処理を終えたら完了の記録を書く（#4795） |
| `ndf release-steps notes` | `--root`（string・任意・既定 `"."`）: リポジトリの根<br>`--repo`（string・任意）: <所有者>/<リポジトリ>。省けば origin<br>`--pr`（integer・必須） |
| `ndf release-steps notes-check` | `--root`（string・任意・既定 `"."`）: リポジトリの根<br>`--repo`（string・任意）: <所有者>/<リポジトリ>。省けば origin<br>`--file`（string・必須）: 調べる文のファイル |
| `ndf release-steps present` | `--root`（string・任意・既定 `"."`）: リポジトリの根<br>`--repo`（string・任意）: <所有者>/<リポジトリ>。省けば origin<br>`--pr`（integer・必須）<br>`--material`（string・任意）: 承認資料のファイル（省けば PR の本文）<br>`--reask`（boolean・任意）: 回答済みでも新しく提示せず、最新の提示への回答を質問し直す（利用者が会話で回答を改めたとき。#4795） |
| `ndf release-steps publish` | `--root`（string・任意・既定 `"."`）: リポジトリの根<br>`--repo`（string・任意）: <所有者>/<リポジトリ>。省けば origin<br>`--revision`（string・必須）<br>`--since`（string・任意）: 前の push の先頭。祖先なら --revision までの first-parent のコミットを古い順にすべて公開する |
| `ndf release-steps pull-checks` | `--root`（string・任意・既定 `"."`）: リポジトリの根<br>`--repo`（string・任意）: <所有者>/<リポジトリ>。省けば origin<br>`--pr`（integer・必須） |
| `ndf release-steps record` | `--root`（string・任意・既定 `"."`）: リポジトリの根<br>`--repo`（string・任意）: <所有者>/<リポジトリ>。省けば origin<br>`--pr`（integer・必須）<br>`--production`（string・必須）<br>`--production-sha`（string・任意）: 本番へ入れたコミット（strict の squash で閉じた PR の記録に要る）<br>`--version`（string・任意）: 出したものを指す値（例 'main abc1234'。バージョンの保存先が none のリポジトリだけ）<br>`--environment`（array of string・任意）: 反映を確かめた届け先（繰り返せる。--version と一緒に）<br>`--target`（array of string・任意）: 今回の対象の届け先（push の時点に届け先の設定が無いときだけ。繰り返せる）<br>`--observed`（array of string・任意）: CD が未完了なら実環境の確認（設定の observe）で確かめる届け先（繰り返せる）<br>`--correct-targets`（boolean・任意）: 値の対象の一覧を --target の集合へ訂正する（--reason が要る）<br>`--reason`（string・任意）: 対象の一覧を訂正する理由（--correct-targets と一緒に） |
| `ndf release-steps record-acceptance` | `--root`（string・任意・既定 `"."`）: リポジトリの根<br>`--repo`（string・任意）: <所有者>/<リポジトリ>。省けば origin<br>`--pr`（integer・必須）<br>`--version`（string・必須）: リリース記録の `バージョン:` の値（出したものを指す値）<br>`--commit`（string・必須）: 本番へ入れたコミット<br>`--release-pr`（integer・任意）: 本番へ入れた PR（リリースの PR を作らない形では省く）<br>`--included`（array of integer・必須）: 本番へ入れた変更に含めた PR（`スプリント:` の行の PR。繰り返せる。記録を置いた PR がリリースの PR でなければそれも含める）<br>`--unit`（string・任意）: リリースの単位の名前（単位が 2 つ以上のときだけ）<br>`--reason`（string・任意）: 有効な対応の記録を訂正する理由（訂正の記録を追記し、元の記録は残す） |
| `ndf release-steps records` | `--root`（string・任意・既定 `"."`）: リポジトリの根<br>`--repo`（string・任意）: <所有者>/<リポジトリ>。省けば origin<br>`--pr`（integer・必須）<br>`--version`（string・任意）: 閉じるリリースの値（リリース記録の version）。渡した値の記録だけから代表とテストの記録を選ぶ<br>`--release`（integer・任意）: 本番の PR の番号。渡すとその本番の PR の記録だけから選ぶ<br>`--unit`（string・任意）: リリースの単位の名前（単位が 2 つ以上のリリース）。渡すとその単位の記録だけから選ぶ<br>`--bodies`（boolean・任意）: 代表のリリース記録の含めた PR の本文と、書き手を信用するかも返す<br>`--issues`（array of integer・任意）: テストする組（to_test）を作る課題の番号。渡すと含めた PR の本文を読まない<br>`--pr-body-only`（boolean・任意）: リリース記録を選ばず、--pr の PR の本文だけを返す（デプロイを飛ばした経路）<br>`--merged-commit`（boolean・任意）: --pr-body-only で本文を PR として読み、マージのコミットも返す<br>`--landed`（boolean・任意）: --pr を本番へマージした版上げの PR として読み、バージョン・含めた PR・そのバージョンのリリース記録を持つ PR を返す |
| `ndf release-steps sync-base` | `--root`（string・任意・既定 `"."`）: リポジトリの根<br>`--repo`（string・任意）: <所有者>/<リポジトリ>。省けば origin<br>`--main-dir`（string・必須）<br>`--base`（string・必須） |
| `ndf release-steps verification-record` | `--root`（string・任意・既定 `"."`）: リポジトリの根<br>`--repo`（string・任意）: <所有者>/<リポジトリ>。省けば origin<br>`--pr`（integer・必須）<br>`--record`（string・必須）: リリース後テストの記録の JSON（スキーマ release-verification）<br>`--records`（string・任意）: 直前に保存した release-steps records の出力のファイル。行の target に確認対象のハッシュ値を書く（対応の記録がある値で必須） |

結果の `metrics`: 決まった項目を持たない。`items` の要素: `acceptance_command`（command）・`acceptance_deferred`（const true）・`change`（string）・`chars`（integer）・`checks`（integer）・`checks_passed`（integer）・`checks_skipped`（integer）・`failed`（array of string）・`kind`（string）・`line`（integer）・`name`（string）・`notes_sha256`（string）・`number`（integer）・`path`（string）・`pulls`（array of integer）・`reason`（string）・`result`（string）・`rule`（string）・`unit`（string）・`url`（string）・`version`（string）

## `ndf route`

内部（予告なく変えてよい）。[引数のスキーマ](../../contracts/schemas/io/route.args.schema.json)・[結果のスキーマ](../../contracts/schemas/io/route.result.schema.json)

| 呼び方 | 引数 |
| --- | --- |
| `ndf route lint` | `--result`（string・必須）<br>`--log-dir`（string・必須）<br>`--causes-log`（string・必須） |
| `ndf route render` | `purpose`（string・必須・位置）<br>`--out`（string・必須）<br>`--set`（array of string・任意）<br>`--add`（array of string・任意） |
| `ndf route repeat` | `--result`（string・必須）<br>`--log`（string・必須） |
| `ndf route run` | `purpose`（string・必須・位置）<br>`--out`（string・必須）<br>`--set`（array of string・任意）<br>`--add`（array of string・任意） |
| `ndf route templates` | 引数を受けない |
| `ndf route test` | `--result`（string・任意）<br>`--failed-from`（string・任意）<br>`--causes-log`（string・任意）: テストのコマンドを渡すときに、ndf route repeat が書いた同じ原因の記録を渡す。テストが通ると記録を消す。--failed-from とは組まない<br>`command`（string・任意・位置） |

結果の `metrics`: `advisory_failed_suites`（array of string）・`exit_code`（integer）・`failed_runs`（integer）・`failed_suites`（array of string）・`failed_tests`（array of string）・`lint`（boolean）・`reused`（boolean）・`runs`（integer）・`same_cause`（integer）・`seconds`（number）・`skipped_suites`（array of string）・`streak`（integer）・`templates`（integer）・`timed_out_suites`（array of string）・`unretried_suites`（array of string）・`unrun_suites`（array of string）。`items` の要素: `advisory`（boolean）・`capped`（boolean）・`command`（string）・`exit_code`（integer）・`first_seconds`（number）・`kind`（string）・`limit`（number）・`log`（string）・`name`（string）・`params`（array of string）・`passed`（boolean）・`path`（string）・`position`（integer）・`purpose`（string）・`reason`（string）・`retried`（boolean）・`seconds`（number）・`skipped`（boolean）・`skipped_by`（string）・`suite`（string）・`timed_out`（boolean）

## `ndf run`

内部（予告なく変えてよい）。[引数のスキーマ](../../contracts/schemas/io/run.args.schema.json)・[結果のスキーマ](../../contracts/schemas/io/run.result.schema.json)

| 呼び方 | 引数 |
| --- | --- |
| `ndf run` | `issues`（array of integer・任意・位置）: Issue の番号<br>`--concurrency`（integer・任意）: 同時に進める Issue の数。省けば工程の定義の concurrency<br>`--account`（string・任意）: AI を起動する中継の登録済みアカウント。省けば起動ごとに登録簿から選ぶ<br>`--release`（string・任意・値 `patch`・`minor`・`major`）: すべての Issue が終わったら、この幅でバージョンを上げて出す。Issue を省けばリリースだけを行う<br>`--approve`（boolean・任意）: 承認を待つ Issue（Issue を省いて --release と添えれば版上げの PR）を承認して続きから進む。利用者が回答した後にだけ打つ<br>`--reject`（string・任意）: 承認を待つ Issue を却下し、理由を渡して実装からやり直す（hotfix・light は止まる）<br>`--report`（boolean・任意）: 何も進めず、記録から Issue ごとの時間と費用を集計して出す。Issue を省けば全件<br>`--status`（boolean・任意）: 何も進めず、記録から Issue ごとの進み具合を出す。流している途中に別のプロセスから打てる。Issue を省けば全件。1 件だけ渡すと工程ごとの経過と失敗した出力の末尾も出す<br>`--stop`（boolean・任意）: 別のプロセスが流している Issue の AI・検査・起動し直しを止める。同じ番号でもう一度実行すると止まった工程から続く<br>`--detach`（boolean・任意）: 会話と分離した tmux のセッションの中で動かし、すぐに戻る。tmux が必要<br>`--detached`（string・任意） |

結果の `metrics`: `breakdown_seconds`（object）・`by_version`（array of object）・`done`（integer）・`issues`（integer）・`lead_seconds_median`（number か null）・`merged`（integer）・`partial`（integer）・`relaunch`（object）・`release`（object）・`resume_seconds_median`（number か null）・`resumes`（integer）・`rework`（integer）・`rework_rate`（number か null）・`skipped_closed`（integer）・`status_version`（integer）・`stopped`（integer）・`stopped_by_user`（integer）・`stopped_usd`（number）・`usd`（number）・`usd_estimated`（number）・`usd_median`（number か null）。`items` の要素: `approval`（object）・`breakdown`（object）・`causes`（array of integer）・`children`（array of integer）・`conditions`（string か null）・`docs`（string か null）・`kind`（const "issue"）・`lead_seconds`（integer か null）・`mode`（string か null）・`name`（string）・`newer_version`（object）・`pr`（integer か null）・`reason`（string か null）・`repairs`（integer）・`result`（string）・`resume_seconds`（array of integer）・`started_at`（string か null）・`step`（string か null）・`step_progress`（array of object）・`steps`（object）・`stop`（object）・`unmet`（array of string）・`unmet_code`（boolean）・`updated_at`（string）・`usd`（number）・`usd_estimated`（number）・`version`（string か null）・`worktree`（string か null）

## `ndf samples`

内部（予告なく変えてよい）。[引数のスキーマ](../../contracts/schemas/io/samples.args.schema.json)・[結果のスキーマ](../../contracts/schemas/io/samples.result.schema.json)

| 呼び方 | 引数 |
| --- | --- |
| `ndf samples verify` | `--peer`（string・任意）: この相手の見本だけを突き合わせる |

結果の `metrics`: `calls`（object）・`samples`（integer）。`items` の要素: `detail`（string）・`kind`（string）・`peer`（string）・`sample`（string）

## `ndf self`

内部（予告なく変えてよい）。[引数のスキーマ](../../contracts/schemas/io/self.args.schema.json)・[結果のスキーマ](../../contracts/schemas/io/self.result.schema.json)

| 呼び方 | 引数 |
| --- | --- |
| `ndf self install` | `--dry-run`（boolean・任意）: 変える前の表示だけを出し、利用者の環境を変えない<br>`--no-claude-function`（boolean・任意）: ndf.sh に claude 関数を書かない |
| `ndf self status` | 引数を受けない |
| `ndf self uninstall` | `--dry-run`（boolean・任意）: 変える前の表示だけを出し、利用者の環境を変えない |

結果の `metrics`: `claude_function`（boolean）・`dry_run`（boolean）・`ndf_path`（string）。`items` の要素: `action`（—）・`path`（string）・`reason`（string）

## `ndf settings`

内部（予告なく変えてよい）。[引数のスキーマ](../../contracts/schemas/io/settings.args.schema.json)・[結果のスキーマ](../../contracts/schemas/io/settings.result.schema.json)

| 呼び方 | 引数 |
| --- | --- |
| `ndf settings migrate` | `--root`（string・必須）: リポジトリの根<br>`--apply`（string・任意）: 承認した差分のハッシュ（migrate が示した 64 桁の 16 進） |

結果の `metrics`: `digest`（string）・`files`（integer）。`items` の要素: `file`（string）・`kind`（const "settings-file"）・`old_keys`（integer）・`operations`（integer）・`patch`（array of object）・`path`（string）・`reindent`（boolean）

## `ndf statusline`

内部（予告なく変えてよい）。[引数のスキーマ](../../contracts/schemas/io/statusline.args.schema.json)・[結果のスキーマ](../../contracts/schemas/io/statusline.result.schema.json)

| 呼び方 | 引数 |
| --- | --- |
| `ndf statusline ensure` | 引数を受けない |
| `ndf statusline restore` | 引数を受けない |
| `ndf statusline set` | 引数を受けない |
| `ndf statusline status` | 引数を受けない |

結果の `metrics`: 決まった項目を持たない。`items` の要素: `action`（string）・`backup`（boolean）・`current`（object）・`message`（string）

## `ndf test-slot`

内部（予告なく変えてよい）。[引数のスキーマ](../../contracts/schemas/io/test-slot.args.schema.json)・[結果のスキーマ](../../contracts/schemas/io/test-slot.result.schema.json)

| 呼び方 | 引数 |
| --- | --- |
| `ndf test-slot report` | `--since`（string・任意・既定 `"7d"`）: 期間（既定 7d） |
| `ndf test-slot run` | `--wait-limit`（integer・任意）: スロットとメモリを待つ上限の秒（既定は設定の値）<br>`command`（array of string・任意・位置）: -- の後ろにシェルのコマンド 1 つ |

結果の `metrics`: `available_mib`（integer か null）・`gave_up`（integer）・`memory_stopped`（integer）・`oom_kill_increase`（integer）・`runs`（integer）・`waited_runs`（integer）・`waited_seconds`（number）。`items` の要素: `detail`（string）

## `ndf tickets`

内部（予告なく変えてよい）。[引数のスキーマ](../../contracts/schemas/io/tickets.args.schema.json)・[結果のスキーマ](../../contracts/schemas/io/tickets.result.schema.json)

| 呼び方 | 引数 |
| --- | --- |
| `ndf tickets create` | `--file`（string・任意）: 内容の JSON のファイル。subject（必須）・description・parent_issue_id を持つ<br>`--key`（string・任意）: 由来のキー（<元のチケット番号>-<項目の短い名前>。同じキーの起票は 1 件になる）<br>`--field`（array of string・任意）: 足す Redmine の項目（繰り返せる。例: priority_id=3。custom_fields は [{"id": 1, "value": "x"}] の JSON）<br>`--draft`（string・任意）: 前に止まった書き込みの下書きの識別子（内容と由来のキーを下書きから読む）<br>`--resend`（boolean・任意）: 結果の分からない送信で止まった 1 件を、Redmine で確かめた後に送り直す |
| `ndf tickets edit` | `number`（string・必須・位置）: チケットの番号（123・redmine#123・チケットの URL）<br>`--file`（string・必須）: show が返した description を直した本文のファイル<br>`--since`（integer・必須）: show が返した last_journal_id。後に本文の編集があれば書かずに止まる |
| `ndf tickets list` | `--state`（string・任意・既定 `"open"`・値 `open`・`closed`・`all`）: 開閉での絞り込み<br>`--parent`（string・任意）: この番号を親に持つチケットだけにする |
| `ndf tickets note` | `number`（string・必須・位置）: チケットの番号（123・redmine#123・チケットの URL）<br>`--kind`（string・任意・値 `retro`・`origin`）: 注記の種類（retro は振り返り、origin は起票の由来）<br>`--key`（string・任意）: 由来のキー（同じ種類とキーの注記は 1 件になる）<br>`--file`（string・任意）: 注記の本文のファイル<br>`--draft`（string・任意）: 前に止まった書き込みの下書きの識別子（内容と由来のキーを下書きから読む）<br>`--resend`（boolean・任意）: 結果の分からない送信で止まった 1 件を、Redmine で確かめた後に送り直す |
| `ndf tickets parent` | `number`（string・必須・位置）: 子のチケットの番号（123・redmine#123・チケットの URL）<br>`parent`（string・任意・位置）: 親のチケットの番号（123・redmine#123・チケットの URL）<br>`--none`（boolean・任意）: 親チケットを外す |
| `ndf tickets search` | `words`（string・必須・位置）: 検索する語 |
| `ndf tickets show` | `number`（string・必須・位置）: チケットの番号（123・redmine#123・チケットの URL） |
| `ndf tickets status` | `number`（string・必須・位置）: チケットの番号（123・redmine#123・チケットの URL）<br>`to`（string・必須・位置・値 `done`・`rejected`・`reopen`）: 変える先（設定の issues.redmine.statuses の名前）<br>`--key`（string・任意）: 理由の注記の由来のキー（判定した PR の番号など）<br>`--note-file`（string・任意）: 状態の変更と一緒に付ける理由の注記のファイル<br>`--field`（array of string・任意）: 足す Redmine の項目（繰り返せる。例: priority_id=3。custom_fields は [{"id": 1, "value": "x"}] の JSON）<br>`--draft`（string・任意）: 前に止まった書き込みの下書きの識別子（内容と由来のキーを下書きから読む）<br>`--resend`（boolean・任意）: 結果の分からない送信で止まった 1 件を、Redmine で確かめた後に送り直す |

結果の `metrics`: `closed`（boolean か null）・`closed_on`（string か null）・`complete`（boolean）・`created_on`（string か null）・`description`（string）・`draft`（string）・`error`（string）・`errors`（array of string）・`fields`（array of string）・`fixed_version_id`（integer か null）・`fixed_version_name`（string か null）・`ident`（string か null）・`is_closed`（boolean）・`last_journal_id`（integer）・`number`（integer か null）・`overwritten`（array か null）・`parent`（integer か null）・`priority_id`（integer か null）・`priority_name`（string か null）・`read_at`（string）・`sections`（string）・`sent`（boolean）・`skipped`（string か null）・`status_id`（integer か null）・`status_name`（string か null）・`subject`（string）・`tickets`（integer）・`tracker_id`（integer か null）・`tracker_name`（string か null）・`updated_on`（string か null）。`items` の要素: `closed`（boolean）・`closed_on`（string か null）・`created_on`（string か null）・`description`（string か null）・`fixed_version_id`（integer か null）・`fixed_version_name`（string か null）・`id`（integer）・`is_closed`（boolean）・`kind`（string か null）・`number`（integer）・`parent`（integer か null）・`priority_id`（integer か null）・`priority_name`（string か null）・`status_id`（integer か null）・`status_name`（string か null）・`subject`（string）・`text`（string）・`title`（string か null）・`tracker_id`（integer か null）・`tracker_name`（string か null）・`updated_on`（string か null）・`user_id`（integer か null）

## `ndf training`

内部（予告なく変えてよい）。[引数のスキーマ](../../contracts/schemas/io/training.args.schema.json)・[結果のスキーマ](../../contracts/schemas/io/training.result.schema.json)

| 呼び方 | 引数 |
| --- | --- |
| `ndf training check` | `--runtime`（array of string・任意・値 `claude`・`codex`）: 確かめる担当（既定は確かめる口のある担当すべて） |

結果の `metrics`: 決まった項目を持たない。`items` の要素: `checked_at`（string）・`reason`（string）・`rewrites`（array of object）・`runtime`（string）・`training`（boolean か null）

## `ndf worker`

内部（予告なく変えてよい）。[引数のスキーマ](../../contracts/schemas/io/worker.args.schema.json)・[結果のスキーマ](../../contracts/schemas/io/worker.result.schema.json)

| 呼び方 | 引数 |
| --- | --- |
| `ndf worker append` | `--report`（string・必須）<br>`--done`（boolean・任意） |
| `ndf worker attention` | `progress`（string・必須・位置） |
| `ndf worker closing-check` | `--base`（string・必須）<br>`--cwd`（string・任意・既定 `"."`）<br>`--ticket`（array of integer・任意）<br>`--title`（string・任意）<br>`--body-file`（string・任意） |
| `ndf worker collect` | `--report`（string・必須） |
| `ndf worker draft` | `--state-dir`（string・必須） |
| `ndf worker plan-edit` | `plan`（string・必須・位置）<br>`--new`（string・必須）<br>`--reason`（string・必須）<br>`--state-dir`（string・任意） |
| `ndf worker plan-edits` | `plans`（array of string・必須・位置）<br>`--state-dir`（string・任意） |
| `ndf worker prepare` | `--dir`（string・必須）<br>`--name`（string・必須） |
| `ndf worker run` | `--kind`（string・必須）<br>`--prompt-file`（string・必須）<br>`--result-file`（string・必須）<br>`--cwd`（string・必須）<br>`--state-dir`（string・必須）<br>`--sources`（string・任意）<br>`--unit`（string・任意）<br>`--mode`（string・任意）<br>`--timeout`（number・任意）<br>`--result-dir-id`（string・任意）<br>`--require-output`（array of string・任意）<br>`--require-version-number`（boolean・任意） |
| `ndf worker write` | `--path`（string・必須）: 書き込むファイル。書き込み先は、`ndf worker run` の `--result-file` に指定したファイルの親ディレクトリの配下に限る。`--state-dir` の指定は、書き込める範囲に影響しない。相対パスは、このコマンドを実行する作業ディレクトリから解決する。本文は標準入力に渡し、ファイルの全文を置き換える。このコマンドは、書き込み先のディレクトリが `ndf worker run` の開いたディレクトリと同じかを確かめる。`ndf worker run` は、開いたディレクトリのデバイス番号・inode 番号とパスを環境変数 `NDF_WORKER_RESULT_DIR` で worker へ渡す。このコマンドは自分で開いた書き込み先のディレクトリの番号をその値と比べ、違えば書かずに止まる（precondition）。環境変数は呼び出し元が変えられるので、呼び出し元が `ndf worker run` の起動した worker かどうかは検証しない。信頼できる呼び出し元だけが使う |

結果の `metrics`: `attempts`（integer）・`attention`（integer）・`edits`（integer）・`expectation_search`（object か null）・`launch`（object）・`paths`（object）・`report`（string）。`items` の要素: `action`（string）・`at`（—）・`backup`（string）・`diff`（string か null）・`kind`（string）・`path`（string）・`plan`（string か null）・`reason`（string か null）・`result_file`（string）・`session`（string か null）・`sha`（string）・`state`（string）・`subject`（string）・`text`（—）・`words`（array of string）

## `ndf worktree`

内部（予告なく変えてよい）。[引数のスキーマ](../../contracts/schemas/io/worktree.args.schema.json)・[結果のスキーマ](../../contracts/schemas/io/worktree.result.schema.json)

| 呼び方 | 引数 |
| --- | --- |
| `ndf worktree check` | `--cwd`（string・任意）: 対象のリポジトリの中の位置（既定はカレントディレクトリ） |
| `ndf worktree cleanup` | `--cwd`（string・任意）: 対象のリポジトリの中の位置（既定はカレントディレクトリ）<br>`--dry-run`（boolean・任意）: 判断だけを出し、何も消さない |
| `ndf worktree create` | `--cwd`（string・任意）: 対象のリポジトリの中の位置（既定はカレントディレクトリ）<br>`branch`（string・任意・位置）<br>`--ticket`（integer・任意）: Redmine のチケット番号（--summary と組で、作業の全体のブランチの名前を組み立てる）<br>`--summary`（string・任意）: 作業の全体のブランチの名前の要約（英小文字・数字を - でつなぐ。--ticket と組で渡す）<br>`--from`（string・任意）: worktree を切る起点（既定はブランチ戦略の設定のスプリントの起点）<br>`--state-dir`（string・任意）: スプリントの状態の保存先。渡すとブランチ戦略の設定の全体をスナップショットとして書く（スプリントの開始）<br>`--require-fetch`（boolean・任意）: ベースブランチを指定して取得し、取れなければ作らずに止める（既定は取得済みの参照で続ける） |
| `ndf worktree deps` | `--cwd`（string・任意）: 対象のリポジトリの中の位置（既定はカレントディレクトリ）<br>`worktree`（string・必須・位置）<br>`--if-unprepared`（boolean・任意）: 今の HEAD と設定で用意したマーカーがあれば何もしない |
| `ndf worktree init` | `--cwd`（string・任意）: 対象のリポジトリの中の位置（既定はカレントディレクトリ）<br>`--force`（boolean・任意）: 既にある設定を書き直す |
| `ndf worktree list` | `--cwd`（string・任意）: 対象のリポジトリの中の位置（既定はカレントディレクトリ） |
| `ndf worktree localenv` | `--cwd`（string・任意）: 対象のリポジトリの中の位置（既定はカレントディレクトリ）<br>`action`（string・必須・位置・値 `setup`・`verify`・`healthcheck`・`aim`・`mode`）<br>`worktree`（string・任意・位置） |
| `ndf worktree merged` | `--cwd`（string・任意）: 対象のリポジトリの中の位置（既定はカレントディレクトリ）<br>`prs`（array of integer・必須・位置）<br>`--snapshot`（string・任意）: スプリントの開始時のブランチ戦略のスナップショット（create --state-dir が書いたファイル） |
| `ndf worktree remove` | `--cwd`（string・任意）: 対象のリポジトリの中の位置（既定はカレントディレクトリ）<br>`--machine`（string・必須）: 作り直しを記録したステートマシンの ID<br>`--redo`（integer・必須）: `ndf progress show <ID>` の履歴にある `redo_recorded` の `payload.redo` の値<br>`--no-wait`（boolean・任意）: メインディレクトリの排他を待たず、取れなければすぐに止まる |
| `ndf worktree session` | `--cwd`（string・任意）: 対象のリポジトリの中の位置（既定はカレントディレクトリ） |
| `ndf worktree sweep` | `--cwd`（string・任意）: 対象のリポジトリの中の位置（既定はカレントディレクトリ） |
| `ndf worktree testenv` | `--cwd`（string・任意）: 対象のリポジトリの中の位置（既定はカレントディレクトリ）<br>`action`（string・必須・位置・値 `env`・`tag`・`bake`・`up`・`stop`・`down`・`test`・`compose-env`・`reap`・`reclaim`・`expose`・`unexpose`・`store-up`・`sweep`）<br>`worktree`（string・任意・位置）<br>`--profile`（string・任意）<br>`--tag`（string・任意）<br>`--kind`（string・任意）<br>`--out`（string・任意）<br>`--idle`（string・任意）<br>`--apply`（boolean・任意）: sweep で環境を実際に止める・外す（付けなければ見るだけ）<br>`--volumes`（boolean・任意）<br>`--wait-service`（array of string・任意） |
| `ndf worktree trash` | `--cwd`（string・任意）: 対象のリポジトリの中の位置（既定はカレントディレクトリ）<br>`--ref`（string・必須）: 本番に出たコミット（タグ・本番チャネル）<br>`--yes`（boolean・任意）: --only の退避先を消す。人が候補を見て承認したときだけ付ける<br>`--only`（array of string・任意） |

結果の `metrics`: `branch`（string か null）・`branch:deleted`（integer）・`branch:kept`（integer）・`branches_deleted`（integer）・`candidates`（integer）・`count`（integer）・`created`（integer）・`dirty`（integer）・`environment`（string）・`existing`（integer）・`exit`（integer）・`followed`（boolean）・`ports`（object）・`present`（boolean）・`project`（string）・`removed`（integer）・`result`（string）・`seconds`（number）・`services`（array of string）・`skipped`（boolean）・`slot`（integer）・`steps`（integer）・`tag`（string）・`url`（string）・`values`（integer）・`worktree`（string）・`worktree:kept`（integer）・`worktree:removed`（integer）・`worktrees`（integer）。`items` の要素: `base`（string）・`branch`（string か null）・`branch_deleted`（boolean）・`context`（string）・`detail`（string）・`environment`（string）・`floor_gib`（number）・`free_gib`（number）・`head`（string）・`key`（string）・`kind`（string）・`line`（string）・`local_ignored`（array of string）・`locked`（boolean）・`name`（string）・`ndf_settings`（string）・`new_branch`（boolean）・`note`（string）・`path`（string）・`ports`（object）・`production`（string）・`prunable`（boolean）・`reason`（string）・`released`（boolean）・`removed`（boolean）・`restore`（string）・`result`（string）・`sha`（string）・`slot`（integer）・`snapshot`（object）・`sprint_start`（string）・`start_ref`（string）・`value`（string）・`verdict`（string）・`worktree`（string）・`written`（boolean）
