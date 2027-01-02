# サブコマンドの引数と結果

<!-- ndf check --write-spec が生成する。手で直さない（SSOT は各節の出典） -->

`ndf <サブコマンド>` の引数と結果である。どのサブコマンドも結果 JSON（`contracts/schemas/result.schema.json`）を標準出力の最後の 1 行に出す。SSOT はサブコマンドの表（`src/ndf/cli.py` の `COMMANDS`）・各サブコマンドの引数の定義・手書きの引数の表（`contracts/domains/manual-args.json`）・結果のスキーマ。終了コードと停止理由は [終了コードと停止理由](exit-codes.md) にある

## `ndf ask`

公開。外の呼び手が頼ってよい呼び方は `ndf ask answer`・`ndf ask list`・`ndf ask retract`・`ndf ask show` だけで、ほかは内部（予告なく変えてよい）。[引数のスキーマ](../../contracts/schemas/io/ask.args.schema.json)・[結果のスキーマ](../../contracts/schemas/io/ask.result.schema.json)
結果の `metrics`: `applied`（boolean）・`ask_user_question`（object）・`ask_version`（integer）・`delivered`（boolean）・`first_read`（object）・`guardian`（integer）・`held`（integer）・`link_lines`（array of string）・`material_text`（string）・`missing`（array of string）・`notices`（array of wording）・`receiver`（—）・`woke_by`（—）。`items` の要素: 決まった項目を持たない

| 呼び方 | 引数 |
| --- | --- |
| `ndf ask answer` | `id`（string・必須・位置）: 質問の ID か、その始めの 8 文字以上<br>`--option`（string・任意）: 選んだ選択肢の名前<br>`--note`（string・任意）: 回答の文。どの選択肢でもない回答は、これだけを渡す<br>`--by`（string・任意）: 回答した人の名前<br>`--guardian`（boolean・任意）: 見守る人の回答として渡す。見守る人宛ての質問は、これが無い回答を受けない（#7510）<br>`--step`（integer・任意）: 検証リクエストの「期待と違う」で、違った手順の番号<br>`--later`（boolean・任意）: 検証リクエストの「できない」の理由を「後で」にする<br>`--substitution`（string・任意）: 検証リクエストで、必要な環境の代わりに別の環境で確かめたことを 1 文で添える（Issue の結果に残す）<br>`--revision`（integer・任意）: 読んだ中身が何回目の直しの後か（質問の revision の値。直す前は 0）。省けば、直した質問では不明と残る |
| `ndf ask forward` | `id`（string・必須・位置）: 質問の ID か、その始めの 8 文字以上<br>`--file`（string・任意）: 形を直した質問の JSON（形は ask.schema.json の input。source と選択肢の名前は変えない）。省けば標準入力<br>`--language`（string・必須）: 人へ出す文の言語（利用者の言語。ja など） |
| `ndf ask list` | `--all`（boolean・任意）: 回答済みと取り下げたものも並べる<br>`--intake`（boolean・任意）: オーガナイザーの受け付けで、捌くのを待つ質問を並べる（フロントには出ていない）<br>`--guardian`（boolean・任意）: 子どものセッションの見守る人宛ての質問だけを並べる。省けば並べず、待っている数を metrics.guardian に出す（#7510）<br>`--kind`（string・任意・値 `learn`）: この種類だけを並べる。learn は学ぶ問い（省けば学ぶ問いは並べない）<br>`--short`（boolean・任意）: 質問ごとに、Issue・区分・推す案・出した時刻・結果だけを並べる。全文は show で読む（#7658） |
| `ndf ask open` | `--file`（string・任意）: 質問の JSON のファイル（形は schemas/ask.schema.json の input）。省けば標準入力<br>`--language`（string・必須）: 人へ出す文の言語（利用者の言語。ja など） |
| `ndf ask retract` | `id`（string・必須・位置）: 質問の ID か、その始めの 8 文字以上<br>`--reason`（string・必須）: 取り下げる理由 |
| `ndf ask revise` | `id`（string・必須・位置）: 質問の ID か、その始めの 8 文字以上<br>`--reason`（string・必須）: 直す理由（直した経緯に残す）<br>`--language`（string・必須）: 人へ出す文の言語（利用者の言語。ja など）<br>`--file`（string・任意）: 変える項目だけの JSON（形は ask.schema.json の input か verification_input の項目）。省けば標準入力 |
| `ndf ask show` | `id`（string・必須・位置）: 質問の ID か、その始めの 8 文字以上 |
| `ndf ask wait` | `id`（string・必須・位置）: 質問の ID か、その始めの 8 文字以上 |

## `ndf beginner`

内部（予告なく変えてよい）。[引数のスキーマ](../../contracts/schemas/io/beginner.args.schema.json)・[結果のスキーマ](../../contracts/schemas/io/beginner.result.schema.json)
結果の `metrics`: `chars`（string）・`count`（integer）・`kana`（integer）・`long_sentences`（integer）・`outside`（integer）・`ruby`（integer）・`sources`（array of object）・`stage`（string）・`text`（string）・`unreadable`（integer）・`variants`（object）・`words`（integer）。`items` の要素: `char`（string）・`column`（integer）・`kind`（const "outside-kanji"）・`line`（integer）

| 呼び方 | 引数 |
| --- | --- |
| `ndf beginner check` | `--stage`（string・必須・値 `grade2`・`grade3`・`grade4`・`grade5`・`grade6`・`starter`・`familiar`）: 段階（設定 beginner.stage の値）<br>`--file`（string・任意）: 調べる文のファイル（UTF-8）。省けば標準入力 |
| `ndf beginner kanji` | `--stage`（string・必須・値 `grade2`・`grade3`・`grade4`・`grade5`・`grade6`・`starter`・`familiar`）: 段階（設定 beginner.stage の値） |
| `ndf beginner render` | `--stage`（string・必須・値 `grade2`・`grade3`・`grade4`・`grade5`・`grade6`・`starter`・`familiar`）: 段階（設定 beginner.stage の値）<br>`--file`（string・任意）: 直す文のファイル（UTF-8）。省けば標準入力 |

## `ndf check`

内部（予告なく変えてよい）。[引数のスキーマ](../../contracts/schemas/io/check.args.schema.json)・[結果のスキーマ](../../contracts/schemas/io/check.result.schema.json)
結果の `metrics`: `budget`（object）・`files`（integer）・`findings`（object）・`written`（integer）。`items` の要素: `detail`（string）・`line`（integer）・`path`（string）・`rule`（string）

| 呼び方 | 引数 |
| --- | --- |
| `ndf check` | `--only`（array of string・任意）: この規則の指摘だけを違反にする（繰り返せる）<br>`--write-spec`（boolean・任意）: 規約の生成物（コントラクトのページと引数のスキーマ）を書き、減った件数へラチェットの基準を下げてから検査する<br>`--ratchet-base`（string・任意）: ラチェットの基準が、この commit の基準より上がっていないかも見る |

## `ndf ci`

内部（予告なく変えてよい）。[引数のスキーマ](../../contracts/schemas/io/ci.args.schema.json)・[結果のスキーマ](../../contracts/schemas/io/ci.result.schema.json)
結果の `metrics`: `answer`（string）・`approved_by`（string）・`behind`（const true）・`elapsed`（number）・`failed_test_reads`（array of object）・`failed_tests`（array of string）・`gate`（const "production-merge"）・`junit_artifacts`（string）・`log_error`（string）・`merge`（string）・`presented_id`（string）・`production`（boolean）・`queued_for`（number）・`rounds`（integer）・`test_files`（array of string）・`verdict`（string）・`written`（boolean）。`items` の要素: `job`（integer）・`kind`（string）・`merge_sha`（string）・`name`（string）・`number`（integer）・`result`（string）・`test`（boolean）

| 呼び方 | 引数 |
| --- | --- |
| `ndf ci merge` | `--branch`（string・任意）: PR の head のブランチ（作業場所の HEAD を添える）。PR は --branch・--pr・--pr-head のどれかで指定する。--branch は --pr と組で渡せる（番号の PR がこのブランチのものかを確かめる）。--pr-head とは同時に使えない<br>`--pr`（integer・任意）: PR の番号。--branch か --base を添えると、まず PR がその指定に合うかを確かめる。head のブランチ名かマージ先が指定と違う PR、フォークからの PR、マージされずに閉じた PR は refused で止まる。--branch と --base を両方省くと、この確かめを省く。確かめを通った後も、省いた後も、次に PR がマージ済みかを調べる。マージ済みの場合はマージ操作を省いて ok を返す。作業場所が無いときは、--branch を省き、--pr と --repo を渡す<br>`--pr-head`（string・任意）: PR の head のブランチ名（作業場所の HEAD は添えない）。フォークの同名ブランチの PR も候補に数え、同じリポジトリの開いた PR がちょうど 1 件のときだけ選ぶ。決められなければ `--repo <所有者>/<リポジトリ> --pr <番号>` で打ち直す。--branch・--pr と同時に使えない<br>`--match-head-commit`（string・任意）: PR の head がこの SHA（7〜40 桁の 16 進）で始まるときだけマージする。--pr か --pr-head と組で渡す<br>`--base`（string・任意）: 期待するマージ先。対象の PR のマージ先が違えばマージしない<br>`--repo`（string・任意）: <所有者>/<リポジトリ>。省けば作業場所の origin<br>`--method`（string・任意）: マージの方式（squash・merge・rebase）。ほかの値は invalid で止まる。指定した方式は、マージ先で許可されている必要がある。merge queue では、キューに設定済みの方式でマージする。--require-method を併用すると、その方式が --method と一致する場合に限ってキューへ入れる。省けば基底のブランチで許された方式の先頭<br>`--require-method`（boolean・任意）: merge queue に入れる場合も --method の方式でのマージを求める。キューに設定された方式が違う（読めない）ときは、キューへ入れずに止める。規則の無い strict の早送りでは、--method が設定の merge.commit と同じことも求める。--method と組で渡す<br>`--reviewed`（string・任意）: レビューを経たコミットの SHA。違えばマージしない。--branch を指定したときは作業場所の HEAD と比べる。開いている PR を --pr か --pr-head で選んだときは PR の HEAD と比べる。マージ済みの PR はこの確かめをせずに ok を返す<br>`--required`（array of string・任意）: マージの前に、マージする HEAD の結論を待つ必須のチェック。渡さなければ待たない<br>`--test`（array of string・任意）: --required で待つときのテストのチェックの名前<br>`--budget`（number・任意）: --required で待つ合計の秒<br>`--no-checks`（number・任意）: PR の HEAD のチェックの一覧が空のまま待つ上限の秒。過ぎたら PR を読み直し、衝突していれば衝突の停止理由で止まり、していなければ CI が始まらない停止理由で止まる。省けば作業場所のプロジェクトの設定の ci.no_checks_seconds、無ければ上限の設定 ci.no-checks |
| `ndf ci watch` | `--pr`（integer・必須）<br>`--repo`（string・任意）: <所有者>/<リポジトリ>。省けば作業場所の origin<br>`--required`（array of string・任意）: 待つ必須のチェック（1 つの --required に 1 つの名前。カンマでつながない）。省けば作業場所の設定の ci.required_checks<br>`--test`（array of string・任意）: テストのチェックの名前（分割ジョブも数える）<br>`--budget`（number・必須）: 待ちの合計の秒（ランナーの割り当ての待ちは数えない）<br>`--no-checks`（number・任意）: PR の HEAD のチェックの一覧が空のまま待つ上限の秒。過ぎたら PR を読み直し、衝突していれば衝突の停止理由で止まり、していなければ CI が始まらない停止理由で止まる。省けば作業場所のプロジェクトの設定の ci.no_checks_seconds、無ければ上限の設定 ci.no-checks<br>`--after-merge`（boolean・任意）: マージの段階が落ちた後の判定<br>`--merge-failed`（array of string・任意）: マージの段階が落ちたと読んだチェックの名前<br>`--head`（string・任意）: 待つ PR の HEAD の SHA。チェック結果はこの SHA のものだけを読み、作業場所の HEAD は追わない。待ちの開始時と、必須チェックが通った時点に PR の HEAD を読み、この SHA と違えば approval_stale を返す。必須チェックが通った起動は、approval_stale を返す場合も含めて PR の取得が 1 回増える（REST の上限に当たって GraphQL で読み替えるときは、API の要求がさらに 1 回増える）<br>`--base`（string・任意）: PR の期待するマージ先。--head と組で渡す（無ければ invalid）。--head と同じ PR の取得で確かめ、マージ先が違えば approval_stale、このマージ先と衝突していれば（REST の mergeable が false。GraphQL では CONFLICTING）base_conflict を返す。HEAD とマージ先の違いは衝突より先に返す。マージされずに閉じた PR は precondition を返し、マージ済みの PR は衝突の有無を読まず待たない。必須チェックが通った時点で GitHub が衝突の有無を計算中（REST の mergeable が null。GraphQL では UNKNOWN）なら、決まるまで --budget の残りで PR を読み直し（読み直すたびに取得が 1 回増える。読み直す前に、待っている対象と残りの秒を標準エラーへ出す）、決まらなければ infra_wait を返す |

## `ndf contracts`

内部（予告なく変えてよい）。[引数のスキーマ](../../contracts/schemas/io/contracts.args.schema.json)・[結果のスキーマ](../../contracts/schemas/io/contracts.result.schema.json)
結果の `metrics`: `fact_tables`（integer）。`items` の要素: `kind`（const "violation"）・`reason`（string）

| 呼び方 | 引数 |
| --- | --- |
| `ndf contracts check` | 引数を受けない |
| `ndf contracts emit` | `--tool`（string・必須）<br>`--status`（string・必須・値 `ok`・`gate`・`stopped`）<br>`--summary`（string・必須）<br>`--cause`（array of string・任意）<br>`--cause-instance`（string・任意）<br>`--retry-after`（number・任意）<br>`--route`（array of array of string・任意）: CMD は {"argv": ["ndf", ...]} の JSON。- なら何も打たない<br>`--gap`（array of array of string・任意）<br>`--item`（array of string・任意）: items の 1 要素（JSON のオブジェクト）<br>`--metrics`（string・任意）: metrics（JSON のオブジェクト）<br>`--next`（string・任意）: 次に打つコマンド（{"argv": ["ndf", ...], "ask": [...]} の JSON）<br>`--outputs`（string・任意）: 工程どうしで渡す値（JSON のオブジェクト）<br>`--run-id`（string・任意）<br>`--presentation-path`（string・任意）<br>`--code`（integer・任意）: 終了コード（省けば status と cause.kind から決める）<br>`--out`（string・任意）: 結果を 1 行で書くファイル（形が合うときだけ書く） |
| `ndf contracts fact-ids` | `table`（string・必須・位置）<br>`where`（array of string・任意・位置） |
| `ndf contracts fact-value` | `table`（string・必須・位置）<br>`id`（string・必須・位置）<br>`column`（string・必須・位置） |

## `ndf cross-review`

内部（予告なく変えてよい）。[引数のスキーマ](../../contracts/schemas/io/cross-review.args.schema.json)・[結果のスキーマ](../../contracts/schemas/io/cross-review.result.schema.json)
結果の `metrics`: `findings`（integer）・`rounds`（integer）・`tokens`（object）・`usd`（number）・`usd_metered`（number）。`items` の要素: `action`（string）・`body`（string）・`id`（string）・`line`（integer か null）・`path`（string）・`reason`（string）・`seats`（array of string）・`severity`（string）

| 呼び方 | 引数 |
| --- | --- |
| `ndf cross-review run` | `--pr`（integer・必須）: レビューする PR の番号（今のリポジトリの PR）<br>`--reviewer`（array of string・任意）: 相手役のランタイム（省けばランタイムの表の既定の席）<br>`--max-rounds`（integer・任意）: ラウンドの上限（省けば上限の設定 cross-review.max-rounds） |

## `ndf delegate-run`

内部（予告なく変えてよい）。[引数のスキーマ](../../contracts/schemas/io/delegate-run.args.schema.json)・[結果のスキーマ](../../contracts/schemas/io/delegate-run.result.schema.json)
結果の `metrics`: 決まった項目を持たない。`items` の要素: 決まった項目を持たない

| 呼び方 | 引数 |
| --- | --- |
| `ndf delegate-run` | `--runtime`（string・必須・値 `codex`・`agy`・`kiro`）: 起動するランタイム<br>`--use`（string・任意・既定 `"delegate"`・値 `review`・`delegate`）: 用途（読むだけの委譲は review）<br>`command`（array of string・任意・位置）: `--` の後に起動コマンドを指定する。{args} は `codex exec`、`agy`、`kiro-cli chat --no-interactive` の直後に置く |

## `ndf discover`

内部（予告なく変えてよい）。[引数のスキーマ](../../contracts/schemas/io/discover.args.schema.json)・[結果のスキーマ](../../contracts/schemas/io/discover.result.schema.json)
結果の `metrics`: `discover`（object）・`proposals`（object）。`items` の要素: 決まった項目を持たない

| 呼び方 | 引数 |
| --- | --- |
| `ndf discover` | `--aspect`（string・任意・値 `design`・`bug`・`nonfunctional`・`development`・`vision`）: 調べる観点を 1 つに絞る（既定は 4 つ全部）。vision は Vision に近づく提案を作る（features.vision_proposals が On のときだけ）<br>`--place`（string・任意）: 調べる場所（詳細設計書の名前かディレクトリ）を絞る（既定は観点ごとに前回からの差分の最も大きい場所）<br>`--plan`（boolean・任意）: ndf supervisor が呼ぶ（順に回す観点を 1 つだけ調べる） |

## `ndf document-rebuild`

内部（予告なく変えてよい）。[引数のスキーマ](../../contracts/schemas/io/document-rebuild.args.schema.json)・[結果のスキーマ](../../contracts/schemas/io/document-rebuild.result.schema.json)
結果の `metrics`: `readers`（array of reader）・`reads`（array of object）・`targets`（array of string）。`items` の要素: `doc`（string）・`id`（string）・`text`（string）

| 呼び方 | 引数 |
| --- | --- |
| `ndf document-rebuild run` | `--base`（string・必須）: ベースブランチの名前（スプリントの PR のマージ先）<br>`--remote`（string・必須）: 起点の参照を探すリモートの名前<br>`--issue`（array of integer・必須）: 工程が扱う課題の番号（1 回以上）<br>`--kind`（array of string・必須・値 `design`・`plan`・`manuscript`）: 選ぶ文書の種類（1 回以上）<br>`--state-dir`（string・必須）: 起動指示と worker の結果ファイルの保存先<br>`--out`（string・必須）: 結果 JSON を書くファイル |

## `ndf gws`

内部（予告なく変えてよい）。[引数のスキーマ](../../contracts/schemas/io/gws.args.schema.json)・[結果のスキーマ](../../contracts/schemas/io/gws.result.schema.json)
結果の `metrics`: `auth_method`（string）・`client_config_exists`（boolean）・`credential_source`（string）・`out_dir`（string）・`pages`（integer）・`size`（string）・`state`（string）。`items` の要素: `detail`（string）・`name`（string）・`objectId`（string）・`result`（string）

| 呼び方 | 引数 |
| --- | --- |
| `ndf gws check` | `--install`（boolean・任意）: 導入の同意のフラグ。gws が無ければ npm で入れる |
| `ndf gws thumbnails` | `presentation_id`（string・必須・位置）: プレゼンテーションの ID<br>`out_dir`（string・必須・位置）: 出力のディレクトリ（無ければ作る）<br>`--size`（string・任意・既定 `"LARGE"`・値 `SMALL`・`MEDIUM`・`LARGE`）: サムネイルの大きさ |

## `ndf hooks`

内部（予告なく変えてよい）。[引数のスキーマ](../../contracts/schemas/io/hooks.args.schema.json)・[結果のスキーマ](../../contracts/schemas/io/hooks.result.schema.json)
結果の `metrics`: `calls`（integer）・`cases`（integer）・`days`（number）・`max_seconds`（number）・`min_seconds`（number）・`missed`（integer）。`items` の要素: `events`（object）・`expect`（string）・`got`（array of string）・`guards`（object）・`id`（string）・`path`（string）

| 呼び方 | 引数 |
| --- | --- |
| `ndf hooks capture` | `runtime`（string・必須・位置）<br>`version`（string・必須・位置）<br>`event`（string・必須・位置） |
| `ndf hooks check-budget` | 引数を受けない |
| `ndf hooks judge-cases` | `--cases`（string・任意）: 判定の例の組のパス（省けばコントラクトの組）<br>`--rounds`（integer・任意）: 1 つの例を打つ周の数（省けば上限の設定の値） |
| `ndf hooks render` | `--check`（boolean・任意）: 書かずに、作り直した結果と違えば stopped |
| `ndf hooks stats` | `--days`（number・任意・既定 `14.0`） |

## `ndf issues`

内部（予告なく変えてよい）。[引数のスキーマ](../../contracts/schemas/io/issues.args.schema.json)・[結果のスキーマ](../../contracts/schemas/io/issues.result.schema.json)
結果の `metrics`: `already`（array of integer）・`applied`（array of integer）・`at`（string）・`backward`（array of object）・`base`（string）・`before`（string か null）・`blocked`（integer）・`by_route`（object）・`candidates`（integer）・`carried`（array of integer）・`carry`（integer）・`closed`（array of integer）・`complete`（boolean）・`create_rejected`（array of object）・`created`（array of object）・`deferred`（array of integer）・`deferred_unscored`（array of integer）・`depth`（string）・`digest`（string）・`dropped`（array of object）・`event`（string）・`excluded`（array of object）・`failed`（array of object）・`forward`（array of object）・`held`（array of integer）・`human`（integer）・`in_scope`（array of integer）・`left`（array of integer）・`left_for_review`（array of integer）・`limit`（integer）・`moved`（array of integer）・`names`（integer）・`needs_approval`（array of integer）・`next_from`（integer か null）・`next_steps`（array of string）・`not_done`（array of object）・`notes`（array of string）・`open`（integer）・`order`（array of string）・`overwritten`（array of object）・`rejected_stale`（array of object）・`reparented`（array of integer）・`repo`（string）・`restored`（array of integer）・`returned`（array of integer）・`reverted`（array of integer）・`seconds`（number）・`since`（string か null）・`since_ref`（string か null）・`sized`（array of integer）・`skipped_changed`（array of integer）・`tables`（object）・`trigger`（array of string）・`unchanged`（array of integer）・`undetectable`（array of object）・`values`（object）。`items` の要素: `at`（string）・`author`（string か null）・`body`（string）・`boundary`（object か null）・`child`（string）・`children`（array of integer）・`closed_at`（string か null）・`column`（integer）・`comments`（string）・`created_at`（string）・`digest`（string）・`error`（string）・`evidence`（string）・`files`（array of string）・`handling`（string）・`index`（integer）・`issue`（—）・`kind`（string）・`labels`（array of string）・`large_slot`（object か null）・`length`（integer）・`line`（integer）・`milestone`（string か null）・`name`（string）・`number`（integer）・`order`（integer）・`over_scale`（array of integer）・`parent`（integer か null）・`pulls`（array of integer）・`quality_slot`（object）・`reason`（string）・`result`（string）・`routes`（array of string）・`rows`（array of object）・`state`（string）・`title`（string）・`updated_at`（string）・`verdict`（string）

| 呼び方 | 引数 |
| --- | --- |
| `ndf issues apply` | `--repo`（string・任意）: <所有者>/<名前>（省けば origin）<br>`--state-dir`（string・任意）: 状態の保存先（省けば環境変数の保存先かメインディレクトリの既定の保存先）<br>`--plan`（string・必須）<br>`--run-id`（string・任意）<br>`--all-assignees`（boolean・任意）: ほかの人の担当の Issue も扱う（省けば本人の担当と担当者のいない Issue だけ） |
| `ndf issues candidates` | `--repo`（string・任意）: <所有者>/<名前>（省けば origin）<br>`--state-dir`（string・任意）: 状態の保存先（省けば環境変数の保存先かメインディレクトリの既定の保存先）<br>`--add`（string・任意）: 必ず候補に入れる番号（カンマ区切り。上限で切らない）<br>`--limit`（integer・任意・既定 `10`）<br>`--depth`（string・任意・既定 `"diff"`・値 `diff`・`review`）<br>`--since-ref`（string・任意）: 差分の起点（タグか SHA）<br>`--all-assignees`（boolean・任意）: ほかの人の担当の Issue も扱う（省けば本人の担当と担当者のいない Issue だけ） |
| `ndf issues depth-limits` | `--repo`（string・任意）: <所有者>/<名前>（省けば origin）<br>`--state-dir`（string・任意）: 状態の保存先（省けば環境変数の保存先かメインディレクトリの既定の保存先）<br>`depth`（string・必須・位置・値 `review`・`overhaul`） |
| `ndf issues depth-record` | `--repo`（string・任意）: <所有者>/<名前>（省けば origin）<br>`--state-dir`（string・任意）: 状態の保存先（省けば環境変数の保存先かメインディレクトリの既定の保存先）<br>`--depth`（string・必須・値 `review`・`overhaul`）<br>`--event`（string・必須・値 `timed_out`・`ran`）<br>`--left`（string・任意） |
| `ndf issues due` | `--repo`（string・任意）: <所有者>/<名前>（省けば origin）<br>`--state-dir`（string・任意）: 状態の保存先（省けば環境変数の保存先かメインディレクトリの既定の保存先）<br>`depth`（string・必須・位置・値 `review`・`overhaul`）<br>`--manual`（boolean・任意）: 利用者が求めた |
| `ndf issues handoff-check` | `--file`（string・必須）: 調べる文のファイル（UTF-8）<br>`--names`（string・任意）: 内輪の名前（リポジトリ・フォルダ・プロジェクト）の一覧のファイル。1 行に 1 つ |
| `ndf issues rank` | `--repo`（string・任意）: <所有者>/<名前>（省けば origin）<br>`--state-dir`（string・任意）: 状態の保存先（省けば環境変数の保存先かメインディレクトリの既定の保存先）<br>`--scores`（string・任意）: 見積の入力（{"issues": [...]}）<br>`--sizes`（string・任意）: 見積もりの記録から決めた Size（{"issues": [{"number", "size"}]}。size は尺度の値か "over"）<br>`--capacity`（integer・任意）<br>`--milestones`（string・任意）: 着手の順のマイルストーンの題（カンマ区切り）<br>`--approved`（string・任意）<br>`--depth`（string・任意・既定 `"diff"`・値 `diff`・`review`）<br>`--since-ref`（string・任意）: 差分の棚卸しの起点（タグか SHA）。見積が無く起点以前に作られた課題を見直しへ回す（diff だけ）<br>`--all-assignees`（boolean・任意）: ほかの人の担当の Issue も扱う（省けば本人の担当と担当者のいない Issue だけ） |
| `ndf issues read` | `--repo`（string・任意）: <所有者>/<名前>（省けば origin）<br>`--state-dir`（string・任意）: 状態の保存先（省けば環境変数の保存先かメインディレクトリの既定の保存先）<br>`--from`（integer・任意・既定 `0`）: 開いた Issue の続きを読み始める番号（前の結果の metrics.next_from）<br>`--issue`（integer・任意）: Issue 1 件と、渡せるコメント・親子と実装の PR の番号<br>`--search`（string・任意）: 探す語（閉じた Issue も探す。題と状態だけを返す）<br>`--pull`（integer・任意）: PR の状態と変えたファイル<br>`--log`（string・任意）: コミットの履歴（ref か範囲 a..b）<br>`--path`（string・任意）: --log を絞るパス<br>`--all-assignees`（boolean・任意）: ほかの人の担当の Issue も扱う（省けば本人の担当と担当者のいない Issue だけ） |
| `ndf issues revert` | `--repo`（string・任意）: <所有者>/<名前>（省けば origin）<br>`--state-dir`（string・任意）: 状態の保存先（省けば環境変数の保存先かメインディレクトリの既定の保存先）<br>`--run`（string・必須） |
| `ndf issues settle` | `--repo`（string・任意）: <所有者>/<名前>（省けば origin）<br>`--state-dir`（string・任意）: 状態の保存先（省けば環境変数の保存先かメインディレクトリの既定の保存先）<br>`--file`（string・必須）: 入力（{"settle": [...]}）<br>`--base`（string・任意）: 基底のブランチ（省けば既定のブランチ）<br>`--dry-run`（boolean・任意）: 確かめるだけで閉じない |

## `ndf launch-args`

内部（予告なく変えてよい）。[引数のスキーマ](../../contracts/schemas/io/launch-args.args.schema.json)・[結果のスキーマ](../../contracts/schemas/io/launch-args.result.schema.json)
結果の `metrics`: 決まった項目を持たない。`items` の要素: `args`（array of string）

| 呼び方 | 引数 |
| --- | --- |
| `ndf launch-args` | 引数を受けない |

## `ndf local-env`

内部（予告なく変えてよい）。[引数のスキーマ](../../contracts/schemas/io/local-env.args.schema.json)・[結果のスキーマ](../../contracts/schemas/io/local-env.result.schema.json)
結果の `metrics`: `code_at`（string か null）・`memory_mb`（object か null）・`name`（string）・`reason`（string か null）・`state`（string）・`storage_mb`（object か null）・`urls`（object）。`items` の要素: 決まった項目を持たない

| 呼び方 | 引数 |
| --- | --- |
| `ndf local-env open` | 引数を受けない |
| `ndf local-env remove` | 引数を受けない |
| `ndf local-env status` | 引数を受けない |
| `ndf local-env stop` | 引数を受けない |
| `ndf local-env up` | 引数を受けない |

## `ndf manifests`

内部（予告なく変えてよい）。[引数のスキーマ](../../contracts/schemas/io/manifests.args.schema.json)・[結果のスキーマ](../../contracts/schemas/io/manifests.result.schema.json)
結果の `metrics`: 決まった項目を持たない。`items` の要素: `path`（string）

| 呼び方 | 引数 |
| --- | --- |
| `ndf manifests render` | `--check`（boolean・任意）: 書かずに、作り直した結果と違えば stopped |

## `ndf models`

内部（予告なく変えてよい）。[引数のスキーマ](../../contracts/schemas/io/models.args.schema.json)・[結果のスキーマ](../../contracts/schemas/io/models.result.schema.json)
結果の `metrics`: `broken_rows`（integer）・`repo`（string）・`usage_rows`（integer）。`items` の要素は次の 2 つの形のどれかである。各項目の意味は結果のスキーマにある。
- pick の起動の値（1 件）: `args`（array of string）・`effort`（string）・`effort_source`（string）・`layer`（string）・`mode`（string）・`model_source`（string）・`name`（string）・`raised`（boolean）・`requested_model`（string）・`runtime`（string）・`stage`（string）
- report の起動の区分（工程 × 行の指定値）ごとの値（`kind` が `launch_group`）: `cost_usd`（number）・`effort`（string）・`kind`（const "launch_group"）・`launch_count`（integer）・`mismatched`（integer）・`mode`（string）・`repo`（string）・`requested_model`（string）・`requests`（integer）・`retry_rate`（number か null）・`runtime`（string）・`seconds`（number）・`stage`（string）・`steps`（integer）・`success_rate`（number か null）・`tokens`（object）・`unpriced_launches`（integer）

| 呼び方 | 引数 |
| --- | --- |
| `ndf models pick` | `--layer`（string・必須）: 起動の層（worker・skill・seat）<br>`--name`（string・必須）: 作業の名前（worker の作業の名前・Skill の名前など）<br>`--runtime`（string・任意・既定 `"claude"`）: ランタイム（claude か codex）<br>`--retry`（string・任意）: 同じ失敗への 2 回目以降の起動の理由（省けば引き上げない）<br>`--args`（boolean・任意）: CLI に渡す引数を 1 行に 1 つずつ出す（省けば結果 JSON） |
| `ndf models report` | `--since`（string・必須）: 期間の最初の日（JST。YYYY-MM-DD）<br>`--until`（string・必須）: 期間の最後の日（JST。YYYY-MM-DD）<br>`--stage`（string・任意）: 工程（impl など。省けばすべて） |

## `ndf notify`

内部（予告なく変えてよい）。[引数のスキーマ](../../contracts/schemas/io/notify.args.schema.json)・[結果のスキーマ](../../contracts/schemas/io/notify.result.schema.json)
結果の `metrics`: `duplicate`（integer）・`failed`（integer）・`left`（integer）・`sent`（integer）・`stale`（integer）・`unconfigured`（integer）。`items` の要素: 決まった項目を持たない

| 呼び方 | 引数 |
| --- | --- |
| `ndf notify send` | 引数を受けない |

## `ndf places`

内部（予告なく変えてよい）。[引数のスキーマ](../../contracts/schemas/io/places.args.schema.json)・[結果のスキーマ](../../contracts/schemas/io/places.result.schema.json)
結果の `metrics`: 決まった項目を持たない。`items` の要素: 決まった項目を持たない

| 呼び方 | 引数 |
| --- | --- |
| `ndf places path` | `name`（string・必須・位置）: 保存先の名前（保存先の表 locations の id）<br>`--prepare`（boolean・任意）: フォルダを作り、追跡しないものは無視させてから返す<br>`--cwd`（string・任意・既定 `"."`）: 保存先を数え始める作業ディレクトリ |

## `ndf project`

内部（予告なく変えてよい）。[引数のスキーマ](../../contracts/schemas/io/project.args.schema.json)・[結果のスキーマ](../../contracts/schemas/io/project.result.schema.json)
結果の `metrics`: `applied`（boolean）・`digest`（string）・`dry_run`（boolean）・`elapsed_seconds`（number）・`files`（array of string）・`inputs`（integer）・`measured`（integer）・`out`（string）・`question`（integer）・`unknown`（integer）・`unknown_items`（array of string）・`written`（integer）。`items` の要素: `analyzed`（—）・`cause`（object）・`changes`（array of object）・`declared`（—）・`facts`（array of object）・`kept_previous`（boolean）・`key`（string）・`kind`（string）・`merged_by`（—）・`name`（string）・`origin`（string）・`pattern`（string）・`question`（object）・`reason`（string）・`recommended`（object）・`result`（string）・`skill`（string）・`source`（string）・`text`（string）・`unwritten`（string）・`verdict`（—）・`waiting`（string）・`waits_for`（—）・`written`（string）

| 呼び方 | 引数 |
| --- | --- |
| `ndf project approval` | `--root`（string・任意・既定 `"."`）: リポジトリの作業場所 |
| `ndf project branch-strategy` | `verb`（string・必須・位置・値 `init`・`measure`・`write`・`remove`）: init・measure・write・remove<br>`--kind`（string・任意・値 `web-develop`・`web-trunk`・`mobile`・`docs`・`plugin`）: 代表のリポジトリの種類（init は必須。measure・write は候補の先頭にする）<br>`--answers`（string・任意）: 質問への回答（セクションの JSON Pointer → 値）<br>`--result`（string・任意）: write の基盤にする measure の結果（省けば今のセクション、無ければ測り直す）<br>`--digest`（string・任意）: 示した差分のハッシュ。合うときだけ書く<br>`--choice`（string・任意）: 人が差分を選んだ質問（区分 ndf-ask:setting）か、書く値を載せた設計の承認の質問の ID。AI の中から書くときに必要<br>`--dry-run`（boolean・任意）: init で書かずに差分とハッシュだけを示す<br>`--root`（string・任意・既定 `"."`）: リポジトリの作業場所 |
| `ndf project check` | `--force`（boolean・任意）: 新しくても古いと判定する（手動の再解析）<br>`--root`（string・任意・既定 `"."`）: リポジトリの作業場所 |
| `ndf project measure` | `--out`（string・必須）: 測定の結果の保存先（リポジトリの外の一時ディレクトリ）<br>`--budget`（number・任意）: 締め切りの秒（省けば上限の設定の project.measure）<br>`--root`（string・任意・既定 `"."`）: リポジトリの作業場所 |
| `ndf project phase` | `--setup`（boolean・任意）: 判定が new（新しいかほとんど空）のときだけ、既定のブランチへ段階の initial を書く<br>`--root`（string・任意・既定 `"."`）: リポジトリの作業場所 |
| `ndf project protect` | `--digest`（string・任意）: 示した差分のハッシュ。合うときだけ GitHub の設定を変える<br>`--root`（string・任意・既定 `"."`）: リポジトリの作業場所 |
| `ndf project schema` | `--out`（string・任意）: 書く先。省けば標準出力 |
| `ndf project write` | `--measure`（string・必須）: ndf project measure の測定の結果<br>`--answers`（string・任意）: 質問の項目への回答（キー → {value} か {unknown}）<br>`--dry-run`（boolean・任意）: 書かずに差分だけを出す<br>`--root`（string・任意・既定 `"."`）: リポジトリの作業場所 |

## `ndf records`

内部（予告なく変えてよい）。[引数のスキーマ](../../contracts/schemas/io/records.args.schema.json)・[結果のスキーマ](../../contracts/schemas/io/records.result.schema.json)
結果の `metrics`: `bytes`（integer）・`commit`（string）・`drawn`（integer）・`lines`（integer）・`prompt`（string）・`reused`（integer）・`revision_due`（boolean）・`target`（object）。`items` の要素: `agent_id`（string）・`at`（string）・`broken_rows`（integer）・`caller`（string）・`category`（string）・`changed`（string）・`closed_issues`（integer）・`command`（string）・`context`（string）・`duplicate_of`（string）・`entries`（array of object）・`error`（string）・`files`（array of string）・`gate`（—）・`invalid_fields`（array of object）・`issues`（array か null）・`kind`（string）・`lines`（integer か array）・`missing`（string）・`missing_parts`（array of string）・`missing_path`（string）・`moved`（string）・`mvv_version`（integer か null）・`name`（string）・`numbers`（array of integer）・`overrides`（integer）・`path`（string）・`points`（integer）・`pr`（—）・`prs`（array of object）・`purpose`（string か null）・`question_key`（string）・`reads`（array of object）・`reason`（string）・`refused`（integer）・`repo`（string）・`request_count`（integer）・`root`（string）・`rule`（string）・`sections`（object）・`since`（string）・`state`（—）・`status`（string か null）・`term`（string）・`text`（string）・`theme_decisions`（array of object）・`theme_id`（string か null）・`title`（string か null）・`transcript`（string）・`unknown`（integer）・`unknown_pass`（integer）・`unknown_rows`（integer）・`unknown_sections`（array of object）・`unmeasured`（integer）・`until`（string）・`usage`（object か string）・`version`（integer）・`violation`（string）・`word`（string）・`wrapper`（string か null）・`written_at`（string か null）

| 呼び方 | 引数 |
| --- | --- |
| `ndf records design check` | `--cwd`（string・任意）: 対象のリポジトリの中の位置（既定はカレントディレクトリ）<br>`files`（array of string・任意・位置）: 全行を検査するファイル（名前を問わない。--base とどちらか一方）<br>`--base`（string・任意）: マージ先のブランチ名。分岐点からの差分の設計成果物の、変えた行を検査する<br>`--remote`（string・任意）: 起点のリモート名（既定は .ndf/worktree.json の remote）<br>`--result`（string・任意）: 標準出力と同じ結果を書くファイル |
| `ndf records docs build` | `--cwd`（string・任意）: 対象のリポジトリの中の位置（既定はカレントディレクトリ）<br>`--check`（boolean・任意）: 書かずに、組み立てられるかと断片の無いモジュール・工程を見る |
| `ndf records docs guard` | `--cwd`（string・任意）: 対象のリポジトリの中の位置（既定はカレントディレクトリ）<br>`--base`（string・必須）: PR のマージ先の ref（<リモート>/<マージ先のブランチ>）<br>`--head`（string・必須）: PR のブランチの名前（版上げの PR・戻す PR を見分ける） |
| `ndf records docs html` | `--cwd`（string・任意）: 対象のリポジトリの中の位置（既定はカレントディレクトリ）<br>`src`（string・必須・位置）: 文書（.md）を置いたディレクトリ<br>`--out`（string・必須）: HTML を書くディレクトリ<br>`--include`（array of string・任意）: 変換する文書の gitignore の形のパターン（何度でも。既定は **/*.md）<br>`--title`（string・任意・既定 `"文書"`）: サイトの題<br>`--version`（string・任意・既定 `""`）: 見出しの帯に出すバージョン（コミットなど）<br>`--source-url`（string・任意・既定 `""`）: SSOT のパスと入力の外へのリンクの前に付ける URL（例 https://github.com/<所有者>/<名前>/blob/<コミット>）<br>`--mermaid`（string・任意・既定 `""`）: mermaid の図を SVG に描くコマンド（-i・-o・-I を足して打つ。省けば図の元を残す）<br>`--mermaid-store`（string・任意）: 描いた SVG の保存先。図の元・図の id・描くコマンド（package.json で分かるバージョンを含む）が同じ図は描かずに使い回す（省けば毎回描く）。コマンドに渡す設定ファイルの中身は見ないので、中身を変えたら保存先を変える |
| `ndf records docs split` | `--cwd`（string・任意）: 対象のリポジトリの中の位置（既定はカレントディレクトリ）<br>`documents`（array of string・必須・位置）: 分ける文書（docs/<対象>/<文書のパス>.md） |
| `ndf records glossary meanings` | `--cwd`（string・任意）: 対象のリポジトリの中の位置（既定はカレントディレクトリ） |
| `ndf records glossary render` | `--cwd`（string・任意）: 対象のリポジトリの中の位置（既定はカレントディレクトリ）<br>`--check`（boolean・任意）: 書かずに、今と違うファイルを出す |
| `ndf records glossary sources` | `--cwd`（string・任意）: 対象のリポジトリの中の位置（既定はカレントディレクトリ） |
| `ndf records gws-check` | `--cwd`（string・任意）: 対象のリポジトリの中の位置（既定はカレントディレクトリ） |
| `ndf records handoff check` | `--cwd`（string・任意）: 対象のリポジトリの中の位置（既定はカレントディレクトリ）<br>`path`（string・必須・位置）<br>`--trim`（boolean・任意）: テンプレートに無いセクションを退避先へ移してから確かめる<br>`--history`（string・任意）: 退避先（--trim のとき要る） |
| `ndf records handoff list` | `--cwd`（string・任意）: 対象のリポジトリの中の位置（既定はカレントディレクトリ） |
| `ndf records issues check` | `--cwd`（string・任意）: 対象のリポジトリの中の位置（既定はカレントディレクトリ）<br>`--root`（array of string・任意）: 調べる作業場所（繰り返せる。既定は --cwd のリポジトリのルート）。何も書き換えない |
| `ndf records mvv current` | `--cwd`（string・任意）: 対象のリポジトリの中の位置（既定はカレントディレクトリ）<br>`--base`（string・必須）: ベースブランチ<br>`--allow-mismatch`（boolean・任意）: 本文が承認の記録と合わなくても止まらず、警告を付けて状態だけを返す |
| `ndf records reading prompt` | `--cwd`（string・任意）: 対象のリポジトリの中の位置（既定はカレントディレクトリ）<br>`--file`（string・必須）: 入力の JSON のファイル |
| `ndf records spec finalize` | `--cwd`（string・任意）: 対象のリポジトリの中の位置（既定はカレントディレクトリ）<br>`--spec`（array of string・必須）: 溶かした先の確定仕様（複数可）<br>`--remove`（array of string・任意）: 消す設計（複数可）<br>`--source-of`（array of string・任意）: <語>=<ファイル> で語の SSOT を明示する<br>`--message（-m）`（string・任意）: コミットの件名。無ければコミットせずパスだけを出す |
| `ndf records theme check` | `--cwd`（string・任意）: 対象のリポジトリの中の位置（既定はカレントディレクトリ）<br>`paths`（array of string・必須・位置）: theme.md かその上のディレクトリ（下の theme.md をすべて読む） |
| `ndf records usage graphql` | `--cwd`（string・任意）: 対象のリポジトリの中の位置（既定はカレントディレクトリ）<br>`--hours`（integer・任意・既定 `24`）: 今からさかのぼって数える時間（既定は 24） |
| `ndf records usage report` | `--cwd`（string・任意）: 対象のリポジトリの中の位置（既定はカレントディレクトリ）<br>`--since`（string・必須）<br>`--until`（string・必須） |
| `ndf records usage stop` | `--cwd`（string・任意）: 対象のリポジトリの中の位置（既定はカレントディレクトリ） |

## `ndf refactor`

内部（予告なく変えてよい）。[引数のスキーマ](../../contracts/schemas/io/refactor.args.schema.json)・[結果のスキーマ](../../contracts/schemas/io/refactor.result.schema.json)
結果の `metrics`: `proposals`（integer）・`tokens`（object）・`usd`（number）・`usd_metered`（number）。`items` の要素: `id`（string）・`reason`（string）・`status`（string）

| 呼び方 | 引数 |
| --- | --- |
| `ndf refactor run` | `--base`（string・任意）: 起点とマージ先のブランチ（省けばリモートの既定ブランチ）<br>`--scope`（array of string・任意）: 提案の対象のパス（省けばリポジトリ全体）<br>`--reviewer`（array of string・任意）: 提案する相手役のランタイム（省けばランタイムの表の既定の席） |

## `ndf relay`

内部（予告なく変えてよい）。[引数のスキーマ](../../contracts/schemas/io/relay.args.schema.json)・[結果のスキーマ](../../contracts/schemas/io/relay.result.schema.json)
結果の `metrics`: `accounts`（integer）・`by_version`（object）・`d_median`（number か null）・`decide_from`（integer）・`estimated_avoided_cost`（number）・`estimated_avoided_rewrites`（integer）・`estimated_avoided_tokens`（number）・`hit_rate_by_age`（object）・`inside`（boolean）・`keys`（integer）・`limit`（integer）・`limit_stopped_waits`（integer）・`logs`（integer）・`orphan_results`（integer）・`partial_waits`（integer）・`preempted_wakes`（integer）・`samples`（integer）・`skipped`（integer）・`source`（string）・`stopped`（integer）・`unmatched_stopped_waits`（integer）・`unmatched_wakes`（integer）・`unpriced_waits`（integer）・`usage_skipped`（integer）・`value`（integer）・`voided_waits`（integer）・`wait_seconds`（object）・`waits`（integer）・`wake_cost_median`（number か null）・`wakes`（integer）・`withdraw`（string）・`works`（integer）。`items` の要素: `account`（string か null）・`api_key_id`（string）・`args`（array か null）・`at`（string）・`auto_compacts`（integer か string）・`background`（integer か null）・`band`（string か null）・`basis`（string か null）・`cap`（integer）・`capacity_declared`（object）・`context`（integer か null）・`cwd`（string か null）・`decide_from`（integer）・`details`（object）・`done`（boolean）・`effective_limit`（integer か null）・`email`（string か null）・`error`（string か null）・`estimate`（object か null）・`event`（string）・`expires_at`（string）・`fetched_at`（string か null）・`five_hour`（number か null）・`five_hour_resets_at`（string か null）・`grant_expires_at`（string）・`grant_usd`（number）・`handoff`（string か null）・`handoff_calls`（number か null）・`handoff_output`（number か null）・`keys`（array）・`kind`（string）・`left_usd`（number か null）・`limit`（integer）・`login_expires_at`（string か null）・`missing`（array）・`model`（string か null）・`monthly_usd`（number か null）・`moved`（number か null）・`name`（string）・`ok`（boolean）・`org`（string）・`org_name`（string か null）・`parts`（object）・`passed_once`（boolean）・`path`（string）・`pending`（array か null）・`percent`（number か null）・`pid`（integer か null）・`pinned`（boolean）・`plan`（string か null）・`position`（string）・`profile`（string か null）・`prompt`（string）・`provider`（string）・`quality`（object）・`reason`（string か null）・`refusal`（string）・`registered`（boolean）・`relay`（boolean）・`replaced`（boolean）・`restart_count`（integer）・`restarts`（object）・`restore_calls`（number か null）・`restore_context`（number か null）・`restores`（array）・`role`（string か null）・`run`（string）・`running`（boolean か integer）・`runtime`（string）・`samples`（object）・`seat`（string か null）・`session_id`（string か null）・`sessions`（integer）・`seven_day`（number か null）・`seven_day_resets_at`（string か null）・`since`（string か null）・`source`（string）・`sources`（object）・`stage`（string か null）・`stage_calls`（object）・`stage_expiries`（object）・`stall`（string か null）・`state`（string か null）・`status`（string か null）・`summary`（string）・`text`（string）・`training`（boolean か null）・`training_reason`（string）・`transcript`（string か null）・`turn_done`（boolean か null）・`unknown_parts`（object）・`until`（string か null）・`updated_at`（string か null）・`url`（string）・`use`（string）・`verdict`（string か null）・`version`（string）・`weekly_at`（number）・`window`（integer か null）・`work`（string）・`workflow`（string）

| 呼び方 | 引数 |
| --- | --- |
| `ndf relay account add` | `name`（string・必須・位置）: アカウントの名前（英小文字・数字・- と _ の 32 字まで）<br>`--code`（string・任意）: 認可コード。- なら標準入力の 1 行（引数と記録に残さない） |
| `ndf relay account add-api-key` | `name`（string・必須・位置）: API キーの名前<br>`--account`（string・必須）: 結び付ける登録済みアカウント<br>`--key-file`（string・任意）: キーの値を 1 行目に持つファイル（省けば標準入力の 1 行）<br>`--monthly`（string・任意）: 月の額（ドル）<br>`--grant`（string・任意）: 付与の額（ドル）。渡すと、続けて管理用のサインインまで行う<br>`--granted-at`（string・任意）: 付与の日時（ISO 8601。時間帯を省けば利用者の時間帯）<br>`--expires-at`（string・任意）: 付与の有効期限（ISO 8601。時間帯を省けば利用者の時間帯）<br>`--org`（string・任意）: 組織の名前（同じ組織のキーは同じ名前にし、サインインを使い回す。省けばキーの名前）<br>`--admin-key`（boolean・任意）: ant でサインインせず、標準入力の 1 行で Admin API キーを渡す（API キーの値の次の行）<br>`--install-ant`（boolean・任意）: ant CLI が無ければ入れる（利用者の同意） |
| `ndf relay account add-bedrock` | `--profile`（string・任意）: AWS のプロファイル<br>`--region`（string・任意）: 地域（省けばプロファイルの region）<br>`--model`（string・任意）: モデルの ID<br>`--yes`（boolean・任意）: 確かめが通れば保存する（前の設定を置き換える） |
| `ndf relay account api-key-admin` | `--org`（string・任意）: 組織の名前（同じ組織のキーは同じ名前にし、サインインを使い回す。省けばキーの名前）<br>`--admin-key`（boolean・任意）: ant でサインインせず、標準入力の 1 行で Admin API キーを渡す（API キーの値の次の行）<br>`--install-ant`（boolean・任意）: ant CLI が無ければ入れる（利用者の同意）<br>`name`（string・必須・位置）: API キーの名前 |
| `ndf relay account api-key-grant` | `name`（string・必須・位置）: API キーの名前<br>`usd`（string・必須・位置）: 付与の額（ドル）<br>`granted_at`（string・必須・位置）: 付与の日時（ISO 8601。時間帯を省けば利用者の時間帯）<br>`expires_at`（string・必須・位置）: 付与の有効期限（同じ形） |
| `ndf relay account api-key-helper` | `target`（string・必須・位置）: metered か API キーの名前<br>`fingerprint`（string・任意・位置）: キーの値の SHA-256 の 16 進（metered だけ）<br>`--generation`（string・任意）: 起動のときの登録簿のキーの世代（API キーの名前だけ）<br>`--record`（string・任意）: 払い出しの記録（ラッパーが作る）<br>`--id`（string・任意）: helper の ID<br>`--pin`（string・任意）: 確かめた設定への固定のファイル（ラッパーと、NDF が起動する claude -p の確かめが作る） |
| `ndf relay account api-key-monthly` | `name`（string・必須・位置）: API キーの名前<br>`usd`（string・必須・位置）: 月の額（ドル。0 で外す） |
| `ndf relay account api-key-use` | `mode`（string・任意・位置・値 `off`・`always`・`near-limit`）: 使い方（省けば今の値を出す）<br>`--weekly-at`（string・任意）: 閾値（百分率。1〜100） |
| `ndf relay account capacity` | `name`（string・必須・位置）: アカウントの名前<br>`five`（string・必須・位置）: 5 時間のクォータ（USD か -）<br>`seven`（string・必須・位置）: 週のクォータ（USD か -） |
| `ndf relay account check` | `target`（string・必須・位置）: metered か API キーの名前 |
| `ndf relay account clear` | 引数を受けない |
| `ndf relay account config-gate` | `--pin`（string・必須）: 確かめた設定への固定のファイル<br>`--record`（string・任意）: 払い出しの記録（ラッパーが作る）<br>`--id`（string・任意）: helper の ID |
| `ndf relay account list` | 引数を受けない |
| `ndf relay account remove` | `target`（string・必須・位置）: アカウントの名前・metered・API キーの名前 |
| `ndf relay account show` | 引数を受けない |
| `ndf relay account to-file` | `name`（string・必須・位置）: アカウントの名前<br>`--yes`（boolean・任意）: 守りが Keychain より弱くなることを了承して移す（省けば説明を出して止まる） |
| `ndf relay account use` | `name`（string・必須・位置） |
| `ndf relay answer` | `name`（string・必須・位置）: 回答を渡す名前つきのラッパー<br>`--tool-use-id`（string・必須）: 開いている質問の ID（AskUserQuestion の tool_use_id）<br>`--line`（string・`--withdraw` とどちらか一方が必須）: 会話へ入力する回答の 1 行（- で始まる行は断る）<br>`--withdraw`（string・`--line` とどちらか一方が必須）: 結果が未確定（pending）の回答の要求を、その試行の ID で取り下げる<br>`--require-cache`（boolean・任意）: 会話のキャッシュが生きていると確かめられたときだけ渡す（失効か不明なら子を止めない） |
| `ndf relay cache report` | `--since`（string・任意）: この日時（ISO 8601）以後に始まった待ちと、以後の Stop の行だけを集計する |
| `ndf relay cap` | `--named`（integer・任意）: 所有PC の設定 relay.max_named に上限を書く（1 以上の整数）<br>`--clear`（boolean・任意）: この環境の設定 relay.max_named を消す（ほかのスコープか上限の設定に戻る） |
| `ndf relay context calibrate` | `--days`（integer・任意・既定 `30`）: 較正に使う直近の日数 |
| `ndf relay context extension` | `name`（string・必須・位置）: 名前つきのラッパー<br>`--answer`（string・任意・値 `extend`・`decline`）: 人の回答（extend は延長する・decline は延長しない） |
| `ndf relay context record` | `--verdict`（string・任意・値 `再起動`）: 再起動の行を書く（--reason と組む）<br>`--event`（string・任意・値 `引継ぎ開始`・`復元完了`）: マーカーの行を書く<br>`--reason`（string・任意・値 `容量`・`運用上限`・`費用`・`独立性`・`手動`・`カットポイント`・`待ち`）: 再起動の理由<br>`--work`（string・必須）: 作業の識別子（課題番号の並び） |
| `ndf relay context report` | `--work`（string・任意）: 集計する作業の識別子<br>`--all`（boolean・任意）: 記録にあるすべての作業を集計する<br>`--since`（string・任意）: この日（YYYY-MM-DD）以降の判定の行だけを読む<br>`--from`（string・任意）: この時刻（ISO 8601）からの呼び出しと行だけを数える<br>`--until`（string・任意）: この時刻（ISO 8601）までの呼び出しと行だけを数える |
| `ndf relay context resolve` | 引数を受けない |
| `ndf relay decide` | 引数を受けない |
| `ndf relay handoff` | `name`（string・任意・位置）: 頼む名前つきのラッパー<br>`--all`（boolean・任意）: 動いているすべての名前つきのラッパーへ頼む<br>`--progress`（boolean・任意）: 待っている間の進みを会話ごとに読む（頼まない）<br>`--switch`（boolean・任意）: 引継ぎの後に会話を新しいものへ切り替える（--hold と一緒に、名前を渡して付ける）<br>`--hold`（boolean・任意）: 切り替えた新しい会話を、人の入力まで動かさずに待たせる（--switch と一緒に付ける）<br>`--wait`（number・任意）: 会話ごとに待つ上限の秒（--progress のほかは必須） |
| `ndf relay ls` | `--activity`（boolean・任意）: 動いている行に conductor の活動（turn_done・moved・background）も載せる |
| `ndf relay mark` | `session_id`（string・必須・位置） |
| `ndf relay notice` | 引数を受けない |
| `ndf relay restart` | `name`（string・必須・位置） |
| `ndf relay run` | `--name`（string・任意）<br>`rest`（array of string・任意・位置）<br>`--prompt`（string・任意） |
| `ndf relay spawn` | `--name`（string・任意）<br>`rest`（array of string・任意・位置）<br>`--cwd`（string・任意）<br>`--role`（string・任意）<br>`--seat`（string・任意）<br>`--held`（array of string・任意）: 起動の許可が数えた、実行中の行を持つレーンの名前（ラッパーの生死を問わない。ハブも数える）<br>`--standby`（array of string・任意）: 起動の許可が数えた待機レーンの名前（--held の部分集合。ハブは本数から引く）<br>`--replace`（boolean・任意）: 同じ名前のラッパーを、上限を判定してから止めて置き換える<br>`--seated`（boolean・任意）: 行を始めた起動の席を使う続きの起動（本数を判定しない）<br>`--if-absent`（boolean・任意）: 置き換えの対象が動いていれば、止めも起動もせずに成功で返す（消えたラッパーの起動し直し） |
| `ndf relay stop` | `name`（string・任意・位置）: 止めるラッパーの名前<br>`--all`（boolean・任意）: 動いている名前つきのラッパーをすべて止める |

## `ndf release-steps`

内部（予告なく変えてよい）。[引数のスキーマ](../../contracts/schemas/io/release-steps.args.schema.json)・[結果のスキーマ](../../contracts/schemas/io/release-steps.result.schema.json)
結果の `metrics`: 決まった項目を持たない。`items` の要素: `acceptance_command`（command）・`acceptance_deferred`（const true）・`change`（string）・`chars`（integer）・`checks`（integer）・`checks_passed`（integer）・`checks_skipped`（integer）・`failed`（array of string）・`kind`（string）・`line`（integer）・`name`（string）・`notes_sha256`（string）・`number`（integer）・`path`（string）・`pulls`（array of integer）・`reason`（string）・`result`（string）・`rule`（string）・`unit`（string）・`url`（string）・`version`（string）

| 呼び方 | 引数 |
| --- | --- |
| `ndf release-steps assemble` | `--root`（string・任意・既定 `"."`）: リポジトリの根<br>`--repo`（string・任意）: <所有者>/<リポジトリ>。省けば origin<br>`--base`（string・必須）: ベースブランチ（設定 project.json の branch_strategy.branches.base）<br>`--production`（string・必須）: 本番ブランチ（設定 project.json の branch_strategy.branches.production）<br>`--channel`（string・必須・値 `production`・`dev`）<br>`--level`（string・任意・既定 `"patch"`・値 `major`・`minor`・`patch`）<br>`--plugin`（string・任意）: ブランチの名前にバージョンを使うユニット（省けばユニットの順の先頭）<br>`--units`（array of string・任意）: 集めるスプリントブランチ（release_branch の設定で必須）<br>`--pr`（integer・任意）: 既にある PR の番号（承認の対象が production_pr の設定で必須。materials では、版上げの PR の今の HEAD とマージ先で資料を作り直す）<br>`--prs`（array of string・任意）: スプリントの PR を <番号>@<HEAD の SHA> で指定する（範囲の種類が trunk の設定だけ）。本番ブランチの最新コミットを起点に、一時的な作業場所で指定順にマージし、承認用の版上げ PR を作る（本番ブランチは変えない） |
| `ndf release-steps cleanup` | `--root`（string・任意・既定 `"."`）: リポジトリの根<br>`--repo`（string・任意）: <所有者>/<リポジトリ>。省けば origin<br>`--branch`（array of string・必須） |
| `ndf release-steps config-check` | `--root`（string・任意・既定 `"."`）: リポジトリの根<br>`--repo`（string・任意）: <所有者>/<リポジトリ>。省けば origin<br>`--before`（string・必須） |
| `ndf release-steps config-snapshot` | `--root`（string・任意・既定 `"."`）: リポジトリの根<br>`--repo`（string・任意）: <所有者>/<リポジトリ>。省けば origin<br>`--out`（string・必須） |
| `ndf release-steps materials` | `--root`（string・任意・既定 `"."`）: リポジトリの根<br>`--repo`（string・任意）: <所有者>/<リポジトリ>。省けば origin<br>`--base`（string・必須）: ベースブランチ（設定 project.json の branch_strategy.branches.base）<br>`--production`（string・必須）: 本番ブランチ（設定 project.json の branch_strategy.branches.production）<br>`--channel`（string・必須・値 `production`・`dev`）<br>`--level`（string・任意・既定 `"patch"`・値 `major`・`minor`・`patch`）<br>`--plugin`（string・任意）: ブランチの名前にバージョンを使うユニット（省けばユニットの順の先頭）<br>`--units`（array of string・任意）: 集めるスプリントブランチ（release_branch の設定で必須）<br>`--pr`（integer・任意）: 既にある PR の番号（承認の対象が production_pr の設定で必須。materials では、版上げの PR の今の HEAD とマージ先で資料を作り直す）<br>`--out`（string・任意）: 本文を書くファイル（省けば標準出力） |
| `ndf release-steps notes` | `--root`（string・任意・既定 `"."`）: リポジトリの根<br>`--repo`（string・任意）: <所有者>/<リポジトリ>。省けば origin<br>`--pr`（integer・必須） |
| `ndf release-steps notes-check` | `--root`（string・任意・既定 `"."`）: リポジトリの根<br>`--repo`（string・任意）: <所有者>/<リポジトリ>。省けば origin<br>`--file`（string・必須）: 調べる文のファイル |
| `ndf release-steps publish` | `--root`（string・任意・既定 `"."`）: リポジトリの根<br>`--repo`（string・任意）: <所有者>/<リポジトリ>。省けば origin<br>`--revision`（string・必須）<br>`--since`（string・任意）: 前の push の先頭。祖先なら --revision までの first-parent のコミットを古い順にすべて公開する |
| `ndf release-steps pull-checks` | `--root`（string・任意・既定 `"."`）: リポジトリの根<br>`--repo`（string・任意）: <所有者>/<リポジトリ>。省けば origin<br>`--pr`（integer・必須） |
| `ndf release-steps record` | `--root`（string・任意・既定 `"."`）: リポジトリの根<br>`--repo`（string・任意）: <所有者>/<リポジトリ>。省けば origin<br>`--pr`（integer・必須）<br>`--production`（string・必須）<br>`--production-sha`（string・任意）: 本番へ入れたコミット（strict の squash で閉じた PR の記録に要る）<br>`--version`（string・任意）: 出したものを指す値（例 'main abc1234'。バージョンの保存先が none のリポジトリだけ）<br>`--environment`（array of string・任意）: 反映を確かめた届け先（繰り返せる。--version と一緒に）<br>`--target`（array of string・任意）: 今回の対象の届け先（push の時点に届け先の設定が無いときだけ。繰り返せる）<br>`--observed`（array of string・任意）: CD が未完了なら実環境の確認（設定の observe）で確かめる届け先（繰り返せる）<br>`--correct-targets`（boolean・任意）: 値の対象の一覧を --target の集合へ訂正する（--reason が要る）<br>`--reason`（string・任意）: 対象の一覧を訂正する理由（--correct-targets と一緒に） |
| `ndf release-steps record-acceptance` | `--root`（string・任意・既定 `"."`）: リポジトリの根<br>`--repo`（string・任意）: <所有者>/<リポジトリ>。省けば origin<br>`--pr`（integer・必須）<br>`--version`（string・必須）: リリース記録の `バージョン:` の値（出したものを指す値）<br>`--commit`（string・必須）: 本番へ入れたコミット<br>`--release-pr`（integer・任意）: 本番へ入れた PR（リリースの PR を作らない形では省く）<br>`--included`（array of integer・必須）: 本番へ入れた変更に含めた PR（`スプリント:` の行の PR。繰り返せる。記録を置いた PR がリリースの PR でなければそれも含める）<br>`--unit`（string・任意）: リリースの単位の名前（単位が 2 つ以上のときだけ）<br>`--reason`（string・任意）: 有効な対応の記録を訂正する理由（訂正の記録を追記し、元の記録は残す） |
| `ndf release-steps records` | `--root`（string・任意・既定 `"."`）: リポジトリの根<br>`--repo`（string・任意）: <所有者>/<リポジトリ>。省けば origin<br>`--pr`（integer・必須）<br>`--version`（string・任意）: 閉じるリリースの値（リリース記録の version）。渡した値の記録だけから代表とテストの記録を選ぶ<br>`--release`（integer・任意）: 本番の PR の番号。渡すとその本番の PR の記録だけから選ぶ<br>`--unit`（string・任意）: リリースの単位の名前（単位が 2 つ以上のリリース）。渡すとその単位の記録だけから選ぶ<br>`--bodies`（boolean・任意）: 代表のリリース記録の含めた PR の本文と、書き手を信用するかも返す<br>`--issues`（array of integer・任意）: テストする組（to_test）を作る課題の番号。渡すと含めた PR の本文を読まない<br>`--pr-body-only`（boolean・任意）: リリース記録を選ばず、--pr の PR の本文だけを返す（デプロイを飛ばした経路）<br>`--merged-commit`（boolean・任意）: --pr-body-only で本文を PR として読み、マージのコミットも返す<br>`--landed`（boolean・任意）: --pr を本番へマージした版上げの PR として読み、バージョン・含めた PR・そのバージョンのリリース記録を持つ PR を返す |
| `ndf release-steps sync-base` | `--root`（string・任意・既定 `"."`）: リポジトリの根<br>`--repo`（string・任意）: <所有者>/<リポジトリ>。省けば origin<br>`--main-dir`（string・必須）<br>`--base`（string・必須） |
| `ndf release-steps verification-record` | `--root`（string・任意・既定 `"."`）: リポジトリの根<br>`--repo`（string・任意）: <所有者>/<リポジトリ>。省けば origin<br>`--pr`（integer・必須）<br>`--record`（string・必須）: リリース後テストの記録の JSON（スキーマ release-verification）<br>`--records`（string・任意）: 直前に保存した release-steps records の出力のファイル。行の target に確認対象のハッシュ値を書く（対応の記録がある値で必須） |

## `ndf repo-split`

内部（予告なく変えてよい）。[引数のスキーマ](../../contracts/schemas/io/repo-split.args.schema.json)・[結果のスキーマ](../../contracts/schemas/io/repo-split.result.schema.json)
結果の `metrics`: `files_only`（boolean）・`fix_in`（string）・`furthest`（integer か null）・`gaps`（array of integer）・`next`（string）・`paths`（array of string）・`stage`（integer か null）・`target`（string か null）・`wrote`（boolean）。`items` の要素: `by`（string）・`condition`（string）・`detail`（string）・`result`（string）・`text`（string）

| 呼び方 | 引数 |
| --- | --- |
| `ndf repo-split done` | `number`（string・必須・位置）: 進みを残す、移す元の親の Issue の番号<br>`--condition`（string・任意）: 条件の番号（例: 4a）<br>`--skip`（integer・任意）: 飛ばす段の番号<br>`--evidence`（string・任意）: 満たした証拠の URL か 1 行（秘密の値は書かない）<br>`--reason`（string・任意）: 段を飛ばす理由 |
| `ndf repo-split start` | `number`（string・必須・位置）: 進みを残す、移す元の親の Issue の番号<br>`--target`（string・任意）: 移す先のリポジトリ<br>`--path`（array of string・必須）: 移すパス（移す元の根から。繰り返せる）<br>`--files-only`（boolean・任意）: 履歴を移さず、今のファイルだけを移すと残す（人が範囲の承認で決めた後に渡す） |
| `ndf repo-split status` | `number`（string・任意・位置）: 進みを残す、移す元の親の Issue の番号<br>`--target`（string・任意）: 移す先のリポジトリ<br>`--path`（array of string・任意）: 移すパス（移す元の根から。繰り返せる） |
| `ndf repo-split undo` | `number`（string・必須・位置）: 進みを残す、移す元の親の Issue の番号<br>`--condition`（string・必須）: 条件の番号（例: 4a）<br>`--reason`（string・必須）: 外す理由 |

## `ndf run`

内部（予告なく変えてよい）。[引数のスキーマ](../../contracts/schemas/io/run.args.schema.json)・[結果のスキーマ](../../contracts/schemas/io/run.result.schema.json)
結果の `metrics`: `breakdown_seconds`（object）・`by_arm`（array of object）・`by_feature`（array of object）・`by_step`（array of object）・`by_version`（array of object）・`by_version_step`（array of object）・`by_week`（array of object）・`discovered`（array of object）・`done`（integer）・`issues`（integer）・`lead_seconds_median`（number か null）・`merged`（integer）・`partial`（integer）・`pr_to_merge_seconds_median`（number か null）・`relaunch`（object）・`release`（object）・`repo`（string か null）・`resume_seconds_median`（number か null）・`resumes`（integer）・`reverted`（integer か null）・`reverted_rate`（number か null）・`rework`（integer）・`rework_rate`（number か null）・`skipped_closed`（integer）・`status_version`（integer）・`stopped`（integer）・`stopped_by_user`（integer）・`stopped_usd`（number）・`tokens`（object）・`usd`（number）・`usd_estimated`（number）・`usd_median`（number か null）・`usd_metered`（number）・`used`（string）。`items` の要素: `approval`（object）・`arm`（string か null）・`ask`（object）・`base_moves`（array of object）・`breakdown`（object）・`calls`（integer）・`capped`（boolean）・`causes`（array of integer）・`children`（array of integer）・`ci_reruns`（array of object）・`conditions`（string か null）・`docs`（string か null）・`docs_repairs`（integer）・`fallbacks`（integer）・`features`（object）・`halted_by`（object か null）・`kind`（—）・`last_answer`（string）・`lead_seconds`（integer か null）・`merge_phase`（—）・`merged`（boolean）・`mode`（string か null）・`name`（string）・`newer_version`（object）・`out_of_scope`（array of object）・`position`（integer）・`pr`（integer か null）・`pr_to_merge_seconds`（integer か null）・`reason`（string か null）・`repairs`（integer）・`restarted`（object）・`result`（string）・`resume_seconds`（array of integer）・`reverted_by`（array か null）・`route`（object）・`slot`（—）・`started_at`（string か null）・`step`（string か null）・`step_progress`（array of object）・`step_usage`（array of object）・`steps`（object）・`stop`（object）・`talks`（array of object）・`tokens`（object）・`unmet`（array of string）・`unmet_code`（boolean）・`unwritten`（array of object）・`updated_at`（string）・`usd`（number）・`usd_estimated`（number）・`usd_metered`（number）・`used`（string）・`version`（string か null）・`waiting`（object）・`week`（string か null）・`worktree`（string か null）・`wrong`（integer）

| 呼び方 | 引数 |
| --- | --- |
| `ndf run` | `issues`（array of string・任意・位置）: Issue の番号。Redmine のチケットは #R番号・redmine#番号・R#番号 でもよい<br>`--concurrency`（integer・任意）: 同時に進める Issue の数。省けば工程の定義の concurrency<br>`--account`（string・任意）: AI を起動する中継の登録済みアカウント。省けば起動ごとに登録簿から選ぶ<br>`--release`（string・任意・値 `patch`・`minor`・`major`）: すべての Issue が終わったら、この幅でバージョンを上げて出す。Issue を省けばリリースだけを行う<br>`--commit`（string・任意）: --release で出すコミット（版上げの PR を作らない形だけ）。省けば、必須のチェックがすべて通った最も新しいコミットを選ぶ<br>`--hotfix`（array of integer・任意）: --release patch で急ぎの直しとして stable へ出す、本番ブランチに入った PR の番号（stable と dev のチャンネルを持つ形だけ）。前の stable に、この PR の変更だけを写して出す<br>`--approve`（boolean・任意）: 承認を待つ Issue（Issue を省いて --release と添えれば版上げの PR）を承認して続きから進む。利用者が回答した後にだけ打つ<br>`--reject`（string・任意）: 承認を待つ Issue を却下し、理由を渡して実装からやり直す（hotfix・light は止まる）。止まった Issue なら承認を待っていなくても実装からやり直す<br>`--by`（string・任意）: --approve・--reject に回答した人の名前。実行の記録と結果に出す<br>`--report`（boolean・任意）: 何も進めず、記録から Issue ごとの時間と費用を集計して出す。Issue を省けば全件<br>`--status`（boolean・任意）: 何も進めず、記録から Issue ごとの進み具合を出す。流している途中に別のプロセスから打てる。Issue を省けば全件。1 件だけ渡すと工程ごとの経過と失敗した出力の末尾も出す<br>`--stop`（boolean・任意）: 別のプロセスが流している Issue の AI・検査・起動し直しを止める。同じ番号でもう一度実行すると止まった工程から続く<br>`--now`（boolean・任意）: --stop を工程の境目を待たずに行う（緊急停止）。ndf run のプロセスと子を止め、同じ番号でもう一度実行すると止めた工程の頭からやり直す<br>`--reason`（string・任意）: --stop で止める理由。止まりの記録に残す。待っている Issue を #番号 で挙げると、すべて閉じたときに ndf supervisor が流し直しをオーガナイザーに頼む<br>`--fix`（string・任意）: 起票せずに即時修正する。直しをコミットしたブランチを push して PR を出し、PR の番号で検査・CI・マージ・片付けまで進める<br>`--body-file`（string・任意）: --fix の PR の本文（経緯: 何が起きたか・原因・確かめたこと）<br>`--title`（string・任意）: --fix の PR の題。省けばブランチの最後のコミットの題<br>`--pull`（boolean・任意）: 人か bot が出した開いている PR（番号を Issue の代わりに渡す）を、即時修正と同じ検査・CI・承認・マージ・片付けで流す。題と本文は変えない<br>`--to-issue`（string・任意）: 即時修正の条件を外れた PR（番号を 1 つ渡す）を、経緯と直しのコミットを引き継いで Issue へ切り替える<br>`--restart`（boolean・任意）: 止まった実行の開いた PR を閉じ、作業場所とブランチを消し、記録を新しく始めて最初の工程から流す。動いている実行と PR がマージ済みの実行には断る<br>`--rebuild`（boolean・任意）: 壊れて退避した実行の記録を、次の ndf run が GitHub の今の状態から作り直せるようにする。ndf run と ndf supervisor をすべて止めてから打つ<br>`--detach`（boolean・任意）: 会話と分離した tmux のセッションの中で動かし、すぐに戻る。tmux が必要<br>`--detached`（string・任意）<br>`--record-approval`（string・任意） |

## `ndf safety`

内部（予告なく変えてよい）。[引数のスキーマ](../../contracts/schemas/io/safety.args.schema.json)・[結果のスキーマ](../../contracts/schemas/io/safety.result.schema.json)
結果の `metrics`: `enabled`（boolean）・`files`（integer）・`monthly_cost_usd`（number）・`phase`（—）・`verdict`（—）。`items` の要素: 決まった項目を持たない

| 呼び方 | 引数 |
| --- | --- |
| `ndf safety check build` | `--plan`（string・必須）: 設計の表の JSON（形は contracts/schemas/safety-plan.schema.json）<br>`--source`（string・必須）: 調べるコードのファイルかディレクトリ<br>`--root`（string・任意・既定 `"."`）: フラグを読むリポジトリの中の位置（既定は今の位置） |
| `ndf safety check design` | `--plan`（string・必須）: 設計の表の JSON（形は contracts/schemas/safety-plan.schema.json）<br>`--root`（string・任意・既定 `"."`）: フラグを読むリポジトリの中の位置（既定は今の位置） |
| `ndf safety check request` | `--file`（string・必須）: リクエストの文のファイル<br>`--root`（string・任意・既定 `"."`）: フラグを読むリポジトリの中の位置（既定は今の位置） |

## `ndf samples`

内部（予告なく変えてよい）。[引数のスキーマ](../../contracts/schemas/io/samples.args.schema.json)・[結果のスキーマ](../../contracts/schemas/io/samples.result.schema.json)
結果の `metrics`: `calls`（object）・`samples`（integer）。`items` の要素: `detail`（string）・`kind`（string）・`peer`（string）・`sample`（string）

| 呼び方 | 引数 |
| --- | --- |
| `ndf samples verify` | `--peer`（string・任意）: この相手の見本だけを突き合わせる |

## `ndf self`

内部（予告なく変えてよい）。[引数のスキーマ](../../contracts/schemas/io/self.args.schema.json)・[結果のスキーマ](../../contracts/schemas/io/self.result.schema.json)
結果の `metrics`: `claude_function`（boolean）・`dry_run`（boolean）・`ndf_path`（string）。`items` の要素: `action`（—）・`path`（string）・`reason`（string）

| 呼び方 | 引数 |
| --- | --- |
| `ndf self install` | `--dry-run`（boolean・任意）: 変える前の表示だけを出し、利用者の環境を変えない<br>`--no-claude-function`（boolean・任意）: ndf.sh に claude 関数を書かない |
| `ndf self status` | 引数を受けない |
| `ndf self uninstall` | `--dry-run`（boolean・任意）: 変える前の表示だけを出し、利用者の環境を変えない |

## `ndf settings`

内部（予告なく変えてよい）。[引数のスキーマ](../../contracts/schemas/io/settings.args.schema.json)・[結果のスキーマ](../../contracts/schemas/io/settings.result.schema.json)
結果の `metrics`: `copied`（object）・`decided`（integer）・`digest`（string）・`files`（integer）・`format`（integer）・`ndf_version`（string か null）・`not_needed`（integer）・`open`（integer）・`revision`（string か null）・`revisions`（object）・`setup`（—）・`total`（integer）・`undecided`（integer）。`items` の要素は次の 10 つの形のどれかである。各項目の意味は結果のスキーマにある。
- : 決まった項目を持たない
- : 決まった項目を持たない
- : 決まった項目を持たない
- : 決まった項目を持たない
- : 決まった項目を持たない
- : 決まった項目を持たない
- : 決まった項目を持たない
- : 決まった項目を持たない
- : 決まった項目を持たない
- : 決まった項目を持たない

| 呼び方 | 引数 |
| --- | --- |
| `ndf settings decide` | `key`（string・任意・位置）: 決めたキーの名前。--reason と一緒に渡す<br>`--reason`（string・任意）: その値にした根拠<br>`--file`（string・任意）: 決定をまとめて渡す JSON のファイル（decisions に key・reason・premises・facts）。1 つでも記録できなければ、どれも書かない<br>`--choice`（string・任意）: 人が今の値を選んだ質問の ID。AI の会話の中から、人が決めるキーと、変えるには人に聞く値を記録するときに必要。使用済みでもよい<br>`--facts`（string・任意）: 決めるときに見たリポジトリの事実の JSON（例: {"release": "some"}）。decisions の食い違いの facts を写す。前提に残り、事実が変わるまで同じ食い違いを出さない。今の事実と違えば断る<br>`--by`（string・任意）: 決めた者として記録に残す名前。省けば、人なら OS の利用者の名前、AI の会話の中なら AI<br>`--root`（string・任意・既定 `"."`）: リポジトリの根。省けば今の場所 |
| `ndf settings decisions` | `name`（string・任意・位置）: キーの名前（例: queue.concurrency）か、区分（最初の . の前。例: queue）。このキーだけを返す。数は絞る前のもの<br>`--state`（string・任意・値 `decided`・`undecided`・`not_needed`）: この状態のキーだけを返す。数は絞る前のもの<br>`--scope`（string・任意・既定 `"repo"`・値 `repo`・`pc`）: repo はリポジトリの設定、pc は PC と個人の設定<br>`--root`（string・任意・既定 `"."`）: リポジトリの根。省けば今の場所 |
| `ndf settings get` | `key`（string・必須・位置）: キーの名前（例: worktree.disk.free_floor_gib）<br>`--root`（string・任意・既定 `"."`）: リポジトリの根。省けば今の場所。リポジトリの外なら、リポジトリと個人設定の無い結果を返す |
| `ndf settings list` | `--scope`（string・任意・値 `default`・`user`・`pc`・`repo`・`local`・`launch`）: このスコープに書いてある値だけを返す<br>`--root`（string・任意・既定 `"."`）: リポジトリの根。省けば今の場所。リポジトリの外なら、リポジトリと個人設定の無い結果を返す |
| `ndf settings migrate` | `--root`（string・必須）: リポジトリの根<br>`--apply`（string・任意）: 承認した差分のハッシュ（migrate が示した 64 桁の 16 進） |
| `ndf settings move-sub-repository` | `--main`（string・必須）: メインリポジトリの場所<br>`--by`（string・任意）: 書いた人として記録に残す名前。省けば OS の利用者の名前<br>`--root`（string・任意・既定 `"."`）: サブリポジトリの根。省けば今の場所 |
| `ndf settings receive` | `--scope`（string・必須・値 `user`・`pc`）: 置き換えるコピーのスコープ<br>`--by`（string・任意）: 書いた人として記録に残す名前。省けば OS の利用者の名前 |
| `ndf settings schema` | `name`（string・任意・位置）: キーの名前（例: queue.concurrency）か、区分（最初の . の前。例: queue）。省けば全部のキーを返す |
| `ndf settings set` | `key`（string・必須・位置）: キーの名前（例: worktree.follow_branch）<br>`value`（string・必須・位置）: 値。文字列のキーならそのまま、ほかは JSON として読む<br>`more`（array of string・任意・位置）: 続けて書く、同じファイルのキーと値の組（<キー> <値> ...）。1 つでも書けなければ、どれも書かない<br>`--scope`（string・必須・値 `pc`・`repo`・`local`・`container`）: 書くスコープ<br>`--if-revision`（string・任意）: list が返したファイルの中身のハッシュ（SHA-256）。読んだ後にファイルが変わっていれば書かずに断る<br>`--by`（string・任意）: 書いた人として記録に残す名前。省けば OS の利用者の名前<br>`--reason`（string・任意）: その値にした理由。渡すと、値の変更と、その理由を根拠にした決定を一度に残す<br>`--choice`（string・任意）: 人が値を選んだ質問（区分 ndf-ask:setting）か、書く値を載せた設計の承認の質問の ID。AI の会話の中から、人が決めるキーと、変えるには人に聞く値を書くか消すときに必要。決定も残る<br>`--root`（string・任意・既定 `"."`）: リポジトリの根。省けば今の場所。リポジトリの外なら、リポジトリと個人設定の無い結果を返す |
| `ndf settings setup` | `answer`（string・必須・位置・値 `yes`・`no`）: yes は行う、no は行わない<br>`--reason`（string・任意）: そう決めた理由。質問への回答に人の文があれば、その文を残す<br>`--choice`（string・任意）: 人が回答した質問（区分 ndf-ask:setting）の ID。AI の会話の中では必ず渡す<br>`--root`（string・任意・既定 `"."`）: リポジトリの根。省けば今の場所 |
| `ndf settings unset` | `key`（string・必須・位置）: キーの名前（例: worktree.follow_branch）<br>`--scope`（string・必須・値 `user`・`pc`・`repo`・`local`・`container`）: 書くスコープ<br>`--if-revision`（string・任意）: list が返したファイルの中身のハッシュ（SHA-256）。読んだ後にファイルが変わっていれば書かずに断る<br>`--by`（string・任意）: 書いた人として記録に残す名前。省けば OS の利用者の名前<br>`--reason`（string・任意）: その値にした理由。渡すと、値の変更と、その理由を根拠にした決定を一度に残す<br>`--choice`（string・任意）: 人が値を選んだ質問（区分 ndf-ask:setting）か、書く値を載せた設計の承認の質問の ID。AI の会話の中から、人が決めるキーと、変えるには人に聞く値を書くか消すときに必要。決定も残る<br>`--root`（string・任意・既定 `"."`）: リポジトリの根。省けば今の場所。リポジトリの外なら、リポジトリと個人設定の無い結果を返す |
| `ndf settings upgrades` | `--root`（string・任意・既定 `"."`）: リポジトリの根。省けば今の場所<br>`--apply`（string・任意）: 示された内容のハッシュ。旧いキーを書き換え、済みと当てはまらない項目をまとめて記録する<br>`--done`（string・任意）: 手順で対応した項目の ID。済んだかを確かめてから記録する<br>`--decline`（string・任意）: 行わないと決めた項目の ID。--reason の理由とともに記録する<br>`--reason`（string・任意）: --decline の理由 |

## `ndf statusline`

内部（予告なく変えてよい）。[引数のスキーマ](../../contracts/schemas/io/statusline.args.schema.json)・[結果のスキーマ](../../contracts/schemas/io/statusline.result.schema.json)
結果の `metrics`: 決まった項目を持たない。`items` の要素: `action`（string）・`backup`（boolean）・`current`（object）・`message`（string）

| 呼び方 | 引数 |
| --- | --- |
| `ndf statusline ensure` | 引数を受けない |
| `ndf statusline restore` | 引数を受けない |
| `ndf statusline set` | 引数を受けない |
| `ndf statusline status` | 引数を受けない |

## `ndf supervisor`

公開。[引数のスキーマ](../../contracts/schemas/io/supervisor.args.schema.json)・[結果のスキーマ](../../contracts/schemas/io/supervisor.result.schema.json)
結果の `metrics`: `acceptance_tests`（array of object）・`after`（integer）・`asking`（integer）・`assigned`（array of integer）・`by_kind`（array of object）・`ci_waiting`（integer）・`cleared`（array of integer）・`comparisons`（array of object）・`concurrency`（integer か null）・`cycle`（integer）・`days`（integer）・`decisions_fault`（string か null）・`dependency_look`（object）・`doc_patrol`（object）・`excepted`（array of integer）・`export`（string）・`forced`（boolean）・`given`（array of integer）・`health`（object）・`health_advice`（object）・`held`（array of integer）・`ignored`（array of integer）・`intake`（integer）・`issues`（array of object）・`judge_compare`（object か null）・`judgments`（array）・`judgments_to_grade`（integer）・`kept`（array of integer）・`last_seq`（integer）・`launch_wait`（object か null）・`loops`（array of string）・`newer_version`（object か null）・`pulls`（array of object）・`queue`（array of integer）・`queued`（integer）・`rebuild`（object）・`received`（array of integer）・`records`（array of object）・`repos`（array）・`runner`（object か null）・`running`（integer）・`running_by`（object）・`sent_to`（string）・`state`（string）・`status_version`（integer）・`stocktake`（object）・`stopping`（integer）・`taken_back`（array of integer）・`talks`（array of object）・`tokens`（object）・`told`（object）・`unheld`（array of integer）・`unpushed`（array of integer）・`usage`（object か null）・`usd`（number）・`usd_metered`（number）・`used`（string）・`verify_slots`（integer）・`verify_waiting`（integer）・`verifying`（integer）・`window`（object か null）・`wishes`（array）・`woke_by`（string）。`items` の要素: `approval`（object）・`arrivals`（array of object）・`asks`（array of string）・`assigned`（array of integer）・`attach`（string か null）・`audience`（—）・`behind`（integer）・`brief`（array of object）・`closed`（integer）・`count`（integer）・`days`（integer）・`environment`（string）・`failed`（integer）・`files`（array of string）・`fixed`（integer）・`headline`（string）・`holder`（object）・`human_rows`（array of object）・`included_pulls`（object）・`kind`（—）・`last_error`（string か null）・`level_reason`（object）・`lines`（integer か null）・`merge_phase`（—）・`name`（string）・`not_resumed`（integer）・`operation`（object）・`pending`（array）・`position`（integer か null）・`positions`（array of object）・`pr`（integer か null）・`pulls`（array）・`reason`（string か null）・`refused_answer`（string）・`repo`（string）・`result`（string）・`rollback`（object）・`seconds`（number か null）・`seconds_median`（number か null）・`server`（string）・`session`（string）・`since`（string か null）・`slot`（—）・`start_position`（integer か null）・`started_at`（string か null）・`step`（—）・`title`（string か null）・`tokens`（object）・`transfer`（object）・`triaged`（array of object）・`usd`（number）・`usd_metered`（number）・`used`（string）・`user_impact`（object）・`verifies`（array of integer）・`version`（string か null）・`waits`（array of object）

| 呼び方 | 引数 |
| --- | --- |
| `ndf supervisor` | `--concurrency`（integer・任意）: この環境で同時に流す ndf run の数の上限（1 以上）。所有PC の設定の queue.concurrency に書く。回っている計画にも別の値を渡すと、流しているものを止めずに変わる。省けば設定の値、無ければ ndf run の工程の定義の concurrency<br>`--priority`（integer・任意）: 打った所のリポジトリの優先（1 以上。小さいほど先に流す）。その clone の個人設定の queue.priority に書く。別の値を渡すと変わる<br>`--scope`（string・任意）: 打った所のリポジトリの、流してよい Issue の範囲（milestone:<題>・label:<名前>）。その clone の個人設定の queue.scope に書く。all で外す。別の値を渡すと変わる。AI の会話の中で値を変えるときは、人に選んでもらってから ndf settings set で書く<br>`--account`（string・任意）: 判断の AI を起動する中継の登録済みアカウント。省けば起動ごとに登録簿から選ぶ<br>`--detach`（boolean・任意）: 会話と分離した tmux のセッションの中で動かし、すぐに戻る<br>`--detached`（string・任意）<br>`--status`（boolean・任意）: 何も進めず、計画の状態を出す<br>`--wait`（boolean・任意）: 急ぐ事象（人に問う・止まった・バージョンを出したなど）が出るか、急がない事象をためたまま、まとめる間隔（約 30 分）を過ぎると戻り、前の待ちからの変化と次の待ち（next）を返す。知らせるものが無い間は戻らない。背景で打ち、戻るたびに利用者へ短く報告して next を実行する<br>`--after`（integer・任意）: --wait の、前の待ちが返した最後の事象の番号。省けば今の最後の番号<br>`--ask`（string・任意）: 人の要望を送る。流す・順を変えるだけの決まった形の文（例「#1 を #2 より先に流す。理由: …」）は AI を呼ばずにすぐ、ほかは次の判断で反映する。#番号 を挙げて流すと頼んだ開いた Issue はキューに入れる。閉じた・無い番号なら送らずに断る。計画にあるほかのリポジトリの Issue は owner/repo#番号 で挙げる<br>`--source`（string・任意・値 `person`・`organizer`）: --ask の要望が、人の指示を伝えたもの（person）か、オーガナイザー自身の判断（organizer）か。person のときだけ、挙げた Issue のテーマの残りをまとめて前へ上げる。省けば organizer と同じに扱う（承認の質問への回答は、AI の会話の外で打てば person と同じ）。どちらでも要望の中身は反映する。organizer の順の頼みは、人が決めた順を崩すなら断る。--order に付けると、その並び順をだれが決めたかを示す（省けば、AI の会話の中なら organizer、ほかは person）<br>`--report`（boolean・任意）: 何も進めず、計画の履歴と ndf run の記録から、バージョンと処理の種類ごとの回数・失敗・所要・使用量を集計して出す<br>`--days`（integer・任意）: --report の、今から遡って数える日数（1 以上）。省けば履歴を残す日数<br>`--judge-export`（boolean・任意）: 判断の比べ方（設定 queue.judge_talk の compare）で回答が違う判断を、形の名前を伏せて採点のために書き出す<br>`--judge-grade`（string・任意）: 書き出した回答に付けた記号ごとの点（contracts/workflow/queue/judge-grades.schema.json の形）を受け、形ごとの集計を出す<br>`--judge-compare-run`（string・任意）<br>`--order`（string・任意）: 打った所のリポジトリの待機中の並び順を、Issue の番号の並び（例 "1576 1542 1601"）で決める。判断の AI を通さずに計画へ書き、結果に当てはめた後の並びを返す。今のキューに無い番号は無視する<br>`--approve`（string・任意）: 承認を待つ Issue の番号か release（版上げの PR）を承認する。--head と一緒に渡す。判断の AI を通さずに記録し、すぐにマージへ進める<br>`--reject`（string・任意）: 承認を待つ Issue の番号か release を却下する。--head・--reason と一緒に渡す<br>`--head`（string・任意）: --approve・--reject の、回答する承認の材料の先頭のコミット（approval.head。7 文字以上の前方一致）<br>`--by`（string・任意）: --approve・--reject に回答した人の名前。計画と実行の記録と報告に出す<br>`--guardian`（boolean・任意）: --approve を見守る人の承認として渡す。子どものセッションのリリースは、これが無い承認を受けない（#7510）<br>`--reason`（string・任意）: --reject の理由。release で一部の Issue だけ直すなら「#<番号>: <直す所>」を 1 件ずつ改行で並べる（直しの Issue を起票し、閉じるまで出さない）<br>`--pause`（boolean・任意）: 中断する。流している ndf run は工程の境目で止まる<br>`--resume`（boolean・任意）: 中断した所から続ける<br>`--stop`（boolean・任意）: 止める。流している ndf run を工程の境目で止めてから、スーパーバイザーと --detach の繰り返しを終わらせる。次の ndf supervisor（--detach）で続きから回る<br>`--leave`（boolean・任意）: 打った所のリポジトリを計画から外す。流している ndf run は終わるまで流す<br>`--take-ready`（boolean・任意）: 担当者のいない Issue のうち、着手の条件が揃っていて流せるものを本人に付ける<br>`--skip`（string・任意）: --take-ready で付けない Issue の番号（棚卸しで人の判断待ちにしたもの。例 "12 34"）<br>`--pulls`（boolean・任意）: 対応する Issue の無い開いている PR（本人の担当と担当者のいないもの）を、扱いを決める材料と一緒に出す。何も変えない<br>`--settle-pulls`（string・任意）: 決めた PR の扱いのファイル（contracts/workflow/queue/stocktake-pulls.schema.json の形）を反映する。進める PR は本人に付けて計画へ渡し、ここではマージしない<br>`--all-assignees`（boolean・任意）: --pulls・--settle-pulls で、ほかの人の担当の PR と、書き込み権限の無い人の PR も扱う<br>`--rebuild`（boolean・任意）: 壊れて退避した計画の記録を、人が決めたことだけを引き継いで、次の ndf supervisor が作り直せるようにする。ndf run と ndf supervisor をすべて止めてから打つ<br>`--export`（string・任意）: ndf run と計画の記録のうち、続きのある実行と済んだ Issue の最後の記録だけを 1 ファイル（SQLite）へ書き出す。元の記録は変えない。対象は打った所と計画のリポジトリ。スーパーバイザーと ndf run を止めてから打つ<br>`--import`（string・任意）: --export で書いたファイルの記録を、書き出したときと同じパスのリポジトリと状態の保存先へ置く。既に記録があれば上書きせずに断る<br>`--repo`（array of string・任意）: --export で、計画に無いリポジトリの記録も書き出す（繰り返して渡せる）<br>`--step-done`（integer・任意）: 運用の Issue の手順（--steps の番号）に、済みと結果（--result の 1 行）を付ける。AI の手順を終えたときに打つ<br>`--later`（integer・任意）: 渡された運用の Issue を後回しにし、キューの最後へ戻す。失敗にも止まりにも数えない<br>`--done`（integer・任意）: 運用の Issue を閉じる。済んでいない受け入れ条件か手順があれば、閉じずに残りを返す<br>`--steps`（string・任意）: --step-done の、済んだ手順の番号（1 から。例 "1 2"）<br>`--result`（string・任意）: --step-done の、本文に残す結果の 1 行。秘密の値と個人の情報は書かない<br>`--hold`（array of string・任意）: 打った所のリポジトリの Issue（all なら、打ったときに計画に出ているものすべて）を保留する。判断の AI を通さず、コマンドが戻った後に新しい実行を始めない。流している ndf run は工程の境目で止まり、作業場所・ブランチ・PR・記録は残る。--unhold まで外れない<br>`--unhold`（array of string・任意）: 保留を外す（all ならすべて）。始めていた Issue は止まった工程の続きから進み、始めていない Issue はキューの候補に戻る<br>`--clear-queue`（boolean・任意）: 打った所のリポジトリの待っている Issue を、判断の AI を通さずにキューから外す。流している Issue には触れず、Issue を閉じず、ラベルも変えない。外した Issue は、次の判断でまたキューに入ることがある。入れたくなければ ndf supervisor --hold <番号> で保留する<br>`--except`（string・任意・値 `merge`）: --hold で、マージの工程（と、マージの後の工程）にいる Issue を保留せず、そのまま進める<br>`--out-of-scope`（boolean・任意）: --clear-queue で、流してよい範囲（--scope など）の外の Issue だけを外す。人が名指しで頼んだ Issue も外す<br>`--transfer`（array of string・任意）: 打った所のリポジトリの Issue を、別のセッションの計画へ渡す。計画は止めない。流している ndf run は工程の境目で止まり、すべて止まったらロックとラベルを外して、先頭の番号の本文に渡した内容を書く。--take-back まで、このマシンでは流さない<br>`--receive`（string・任意）: 渡された Issue を受け取る。番号は渡した先頭の Issue。受け持ちをこの計画へ移してから、本文に受け取りを書く<br>`--take-back`（array of string・任意）: 渡した Issue を取り戻し、止まった工程の続きから流す<br>`--note`（string・任意）: --transfer で、受け取る側へ伝えること（順序の約束など）。Issue の本文に残るので、承認の許可・秘密の値・業務の内容は書かない<br>`--receiver-gone`（boolean・任意）: --take-back で、受け取ったセッションがもう無いときに、受け取り済みの Issue も取り戻す<br>`--draft-ask`（string・任意）: 受け付けにある、人だけが回答する承認の質問の資料を、材料を集めて 1 回の AI の呼び出しに書かせ、検査して人へ出す。承認はしない。もう必要でない質問なら、AI を呼ばずに取り下げる<br>`--language`（string・任意）: --draft-ask の、人へ出す文の言語（利用者の言語。ja など）<br>`--stocktake`（boolean・任意）<br>`--debt`（boolean・任意）<br>`--health`（boolean・任意）<br>`--health-advice`（boolean・任意）<br>`--doc-patrol`（boolean・任意）<br>`--dependencies`（boolean・任意）<br>`--setting-patrol`（boolean・任意）<br>`--reflect-answers`（boolean・任意）<br>`--within`（number・任意）: --pause・--stop の時間の上限。過ぎたら工程の境目を待たずに ndf run のプロセスと子を止める（緊急停止） |

## `ndf test-slot`

内部（予告なく変えてよい）。[引数のスキーマ](../../contracts/schemas/io/test-slot.args.schema.json)・[結果のスキーマ](../../contracts/schemas/io/test-slot.result.schema.json)
結果の `metrics`: `available_mib`（integer か null）・`full_ratio`（number）・`gave_up`（integer）・`kinds`（array of object）・`light_runs`（integer）・`memory_stopped`（integer）・`oom_kill_increase`（integer）・`runs`（integer）・`suites`（array of object）・`waited_runs`（integer）・`waited_seconds`（number）・`waiting_ratio`（number）。`items` の要素: `detail`（string）

| 呼び方 | 引数 |
| --- | --- |
| `ndf test-slot report` | `--since`（string・任意・既定 `"7d"`）: 期間（既定 7d） |
| `ndf test-slot run` | `--wait-limit`（integer・任意）: スロットとメモリを待つ上限の秒（既定は設定の値）<br>`--light`（boolean・任意）: 軽いテストとして数える（AI の Bash の hook が、軽いテストとほかのコマンドをつないだものに付ける）<br>`command`（array of string・任意・位置）: -- の後ろにシェルのコマンド 1 つ |

## `ndf tickets`

内部（予告なく変えてよい）。[引数のスキーマ](../../contracts/schemas/io/tickets.args.schema.json)・[結果のスキーマ](../../contracts/schemas/io/tickets.result.schema.json)
結果の `metrics`: `ask_user_question`（object）・`closed`（boolean か null）・`closed_on`（string か null）・`complete`（boolean）・`created_on`（string か null）・`description`（string）・`draft`（string）・`error`（string）・`errors`（array of string）・`fields`（array of string）・`fixed_version_id`（integer か null）・`fixed_version_name`（string か null）・`ident`（string か null）・`is_closed`（boolean）・`last_journal_id`（integer）・`number`（integer か null）・`overwritten`（array か null）・`parent`（integer か null）・`priority_id`（integer か null）・`priority_name`（string か null）・`question`（string）・`read_at`（string）・`scan`（object）・`sections`（string）・`sent`（boolean）・`skipped`（string か null）・`status_id`（integer か null）・`status_name`（string か null）・`subject`（string）・`tickets`（integer）・`tracker_id`（integer か null）・`tracker_name`（string か null）・`updated_on`（string か null）。`items` の要素: `closed`（boolean）・`closed_on`（string か null）・`created_on`（string か null）・`description`（string か null）・`fixed_version_id`（integer か null）・`fixed_version_name`（string か null）・`id`（integer）・`is_closed`（boolean）・`kind`（string か null）・`number`（integer）・`parent`（integer か null）・`priority_id`（integer か null）・`priority_name`（string か null）・`status_id`（integer か null）・`status_name`（string か null）・`subject`（string）・`text`（string）・`title`（string か null）・`tracker_id`（integer か null）・`tracker_name`（string か null）・`updated_on`（string か null）・`user_id`（integer か null）

| 呼び方 | 引数 |
| --- | --- |
| `ndf tickets create` | `--file`（string・任意）: 内容の JSON のファイル。subject（必須）・description・parent_issue_id を持つ<br>`--key`（string・任意）: 由来のキー（<元のチケット番号>-<項目の短い名前>。同じキーの起票は 1 件になる）<br>`--field`（array of string・任意）: 足す Redmine の項目（繰り返せる。例: priority_id=3。custom_fields は [{"id": 1, "value": "x"}] の JSON）<br>`--draft`（string・任意）: 前に止まった書き込みの下書きの識別子（内容と由来のキーを下書きから読む）<br>`--resend`（boolean・任意）: 結果の分からない送信で止まった 1 件を、Redmine で確かめた後に送り直す |
| `ndf tickets edit` | `number`（string・必須・位置）: チケットの番号（123・#R123・redmine#123・R#123・チケットの URL）<br>`--file`（string・必須）: show が返した description を直した本文のファイル<br>`--since`（integer・必須）: show が返した last_journal_id。後に本文の編集があれば書かずに止まる |
| `ndf tickets list` | `--state`（string・任意・既定 `"open"`・値 `open`・`closed`・`all`）: 開閉での絞り込み<br>`--parent`（string・任意）: この番号を親に持つチケットだけにする |
| `ndf tickets note` | `number`（string・必須・位置）: チケットの番号（123・#R123・redmine#123・R#123・チケットの URL）<br>`--kind`（string・任意・値 `retro`・`origin`）: 注記の種類（retro は振り返り、origin は起票の由来）<br>`--key`（string・任意）: 由来のキー（同じ種類とキーの注記は 1 件になる）<br>`--file`（string・任意）: 注記の本文のファイル<br>`--draft`（string・任意）: 前に止まった書き込みの下書きの識別子（内容と由来のキーを下書きから読む）<br>`--resend`（boolean・任意）: 結果の分からない送信で止まった 1 件を、Redmine で確かめた後に送り直す |
| `ndf tickets parent` | `number`（string・必須・位置）: 子のチケットの番号（123・#R123・redmine#123・R#123・チケットの URL）<br>`parent`（string・任意・位置）: 親のチケットの番号（123・#R123・redmine#123・R#123・チケットの URL）<br>`--none`（boolean・任意）: 親チケットを外す |
| `ndf tickets scan` | `--write`（boolean・任意）: 決めた条件を設定に書く。候補が割れたら質問を 1 回出す。人が書いた条件は変えない<br>`--replace`（boolean・任意）: 人が書いた条件も書き換える（人が求めたときだけ。--write を兼ねる）<br>`--pick`（string・任意）: 候補の名前（質問への回答か、報告の options の name）で選ぶ |
| `ndf tickets search` | `words`（string・必須・位置）: 検索する語 |
| `ndf tickets show` | `number`（string・必須・位置）: チケットの番号（123・#R123・redmine#123・R#123・チケットの URL） |
| `ndf tickets status` | `number`（string・必須・位置）: チケットの番号（123・#R123・redmine#123・R#123・チケットの URL）<br>`to`（string・必須・位置・値 `done`・`rejected`・`reopen`）: 変える先（設定の issues.redmine.statuses の名前）<br>`--key`（string・任意）: 理由の注記の由来のキー（判定した PR の番号など）<br>`--note-file`（string・任意）: 状態の変更と一緒に付ける理由の注記のファイル<br>`--field`（array of string・任意）: 足す Redmine の項目（繰り返せる。例: priority_id=3。custom_fields は [{"id": 1, "value": "x"}] の JSON）<br>`--draft`（string・任意）: 前に止まった書き込みの下書きの識別子（内容と由来のキーを下書きから読む）<br>`--resend`（boolean・任意）: 結果の分からない送信で止まった 1 件を、Redmine で確かめた後に送り直す |

## `ndf training`

内部（予告なく変えてよい）。[引数のスキーマ](../../contracts/schemas/io/training.args.schema.json)・[結果のスキーマ](../../contracts/schemas/io/training.result.schema.json)
結果の `metrics`: 決まった項目を持たない。`items` の要素: `checked_at`（string）・`reason`（string）・`rewrites`（array of object）・`runtime`（string）・`training`（boolean か null）

| 呼び方 | 引数 |
| --- | --- |
| `ndf training check` | `--runtime`（array of string・任意・値 `claude`・`codex`）: 確かめる担当（既定は確かめる口のある担当すべて） |

## `ndf verify`

内部（予告なく変えてよい）。[引数のスキーマ](../../contracts/schemas/io/verify.args.schema.json)・[結果のスキーマ](../../contracts/schemas/io/verify.result.schema.json)
結果の `metrics`: `verify`（object）。`items` の要素: 決まった項目を持たない

| 呼び方 | 引数 |
| --- | --- |
| `ndf verify` | `issue`（string・任意・位置）: 確かめの Issue の番号（ndf supervisor が環境ごとに起票する。Redmine のチケットは #R番号・redmine#番号・R#番号 でもよい）<br>`--usage`（boolean・任意）: 確かめに行く前に、このマシンの利用の記録で済んだマージ後の確認の行を 1 回拾う（#6675） |

## `ndf worker`

内部（予告なく変えてよい）。[引数のスキーマ](../../contracts/schemas/io/worker.args.schema.json)・[結果のスキーマ](../../contracts/schemas/io/worker.result.schema.json)
結果の `metrics`: `attempts`（integer）・`attention`（integer）・`edits`（integer）・`expectation_search`（object か null）・`launch`（object）・`paths`（object）・`report`（string）。`items` の要素: `action`（string）・`at`（—）・`backup`（string）・`diff`（string か null）・`kind`（string）・`path`（string）・`plan`（string か null）・`reason`（string か null）・`result_file`（string）・`session`（string か null）・`sha`（string）・`state`（string）・`subject`（string）・`text`（—）・`words`（array of string）

| 呼び方 | 引数 |
| --- | --- |
| `ndf worker append` | `--report`（string・必須）<br>`--done`（boolean・任意） |
| `ndf worker closing-check` | `--base`（string・必須）<br>`--cwd`（string・任意・既定 `"."`）<br>`--ticket`（array of integer・任意）<br>`--title`（string・任意）<br>`--body-file`（string・任意） |
| `ndf worker collect` | `--report`（string・必須） |
| `ndf worker draft` | `--state-dir`（string・必須） |
| `ndf worker prepare` | `--dir`（string・必須）<br>`--name`（string・必須） |
| `ndf worker run` | `--kind`（string・必須）<br>`--prompt-file`（string・必須）<br>`--result-file`（string・必須）<br>`--cwd`（string・必須）<br>`--state-dir`（string・必須）<br>`--sources`（string・任意）<br>`--mode`（string・任意）<br>`--timeout`（number・任意）<br>`--result-dir-id`（string・任意）<br>`--require-output`（array of string・任意）<br>`--require-version-number`（boolean・任意） |
| `ndf worker write` | `--path`（string・必須）: 書き込むファイル。書き込み先は、`ndf worker run` の `--result-file` に指定したファイルの親ディレクトリの配下に限る。`--state-dir` の指定は、書き込める範囲に影響しない。相対パスは、このコマンドを実行する作業ディレクトリから解決する。本文は標準入力に渡し、ファイルの全文を置き換える。このコマンドは、書き込み先のディレクトリが `ndf worker run` の開いたディレクトリと同じかを確かめる。`ndf worker run` は、開いたディレクトリのデバイス番号・inode 番号とパスを環境変数 `NDF_WORKER_RESULT_DIR` で worker へ渡す。このコマンドは自分で開いた書き込み先のディレクトリの番号をその値と比べ、違えば書かずに止まる（precondition）。環境変数は呼び出し元が変えられるので、呼び出し元が `ndf worker run` の起動した worker かどうかは検証しない。信頼できる呼び出し元だけが使う |

## `ndf worktree`

内部（予告なく変えてよい）。[引数のスキーマ](../../contracts/schemas/io/worktree.args.schema.json)・[結果のスキーマ](../../contracts/schemas/io/worktree.result.schema.json)
結果の `metrics`: `branch`（string か null）・`branch:deleted`（integer）・`branch:kept`（integer）・`branches_deleted`（integer）・`candidates`（integer）・`count`（integer）・`created`（integer）・`dirty`（integer）・`environment`（string）・`existing`（integer）・`exit`（integer）・`followed`（boolean）・`ports`（object）・`present`（boolean）・`project`（string）・`removed`（integer）・`result`（string）・`seconds`（number）・`services`（array of string）・`skipped`（boolean）・`slot`（integer）・`steps`（integer）・`tag`（string）・`url`（string）・`values`（integer）・`worktree`（string）・`worktree:kept`（integer）・`worktree:removed`（integer）・`worktrees`（integer）。`items` の要素: `base`（string）・`branch`（string か null）・`branch_deleted`（boolean）・`context`（string）・`detail`（string）・`environment`（string）・`floor_gib`（number）・`free_gib`（number）・`head`（string）・`key`（string）・`kind`（string）・`line`（string）・`local_ignored`（array of string）・`locked`（boolean）・`name`（string）・`ndf_settings`（string）・`new_branch`（boolean）・`note`（string）・`path`（string）・`ports`（object）・`production`（string）・`prunable`（boolean）・`reason`（string）・`released`（boolean）・`removed`（boolean）・`restore`（string）・`result`（string）・`sha`（string）・`slot`（integer）・`snapshot`（object）・`sprint_start`（string）・`start_ref`（string）・`value`（string）・`verdict`（string）・`worktree`（string）・`written`（boolean）

| 呼び方 | 引数 |
| --- | --- |
| `ndf worktree check` | `--cwd`（string・任意）: 対象のリポジトリの中の位置（既定はカレントディレクトリ） |
| `ndf worktree cleanup` | `--cwd`（string・任意）: 対象のリポジトリの中の位置（既定はカレントディレクトリ）<br>`--dry-run`（boolean・任意）: 判断だけを出し、何も消さない |
| `ndf worktree create` | `--cwd`（string・任意）: 対象のリポジトリの中の位置（既定はカレントディレクトリ）<br>`branch`（string・任意・位置）<br>`--ticket`（integer・任意）: Redmine のチケット番号（--summary と組で、作業の全体のブランチの名前を組み立てる）<br>`--summary`（string・任意）: 作業の全体のブランチの名前の要約（英小文字・数字を - でつなぐ。--ticket と組で渡す）<br>`--from`（string・任意）: worktree を切る起点（既定はブランチ戦略の設定のスプリントの起点）<br>`--state-dir`（string・任意）: スプリントの状態の保存先。渡すとブランチ戦略の設定の全体をスナップショットとして書く（スプリントの開始）<br>`--require-fetch`（boolean・任意）: ベースブランチを指定して取得し、取れなければ作らずに止める（既定は取得済みの参照で続ける） |
| `ndf worktree deps` | `--cwd`（string・任意）: 対象のリポジトリの中の位置（既定はカレントディレクトリ）<br>`worktree`（string・必須・位置）<br>`--if-unprepared`（boolean・任意）: 今の HEAD と設定で用意したマーカーがあれば何もしない |
| `ndf worktree init` | `--cwd`（string・任意）: 対象のリポジトリの中の位置（既定はカレントディレクトリ）<br>`--force`（boolean・任意）: 既にある設定を書き直す |
| `ndf worktree list` | `--cwd`（string・任意）: 対象のリポジトリの中の位置（既定はカレントディレクトリ） |
| `ndf worktree localenv` | `--cwd`（string・任意）: 対象のリポジトリの中の位置（既定はカレントディレクトリ）<br>`action`（string・必須・位置・値 `setup`・`verify`・`healthcheck`・`aim`・`mode`）<br>`worktree`（string・任意・位置） |
| `ndf worktree merged` | `--cwd`（string・任意）: 対象のリポジトリの中の位置（既定はカレントディレクトリ）<br>`prs`（array of integer・任意・位置）<br>`--snapshot`（string・任意）: スプリントの開始時のブランチ戦略のスナップショット（create --state-dir が書いたファイル） |
| `ndf worktree session` | `--cwd`（string・任意）: 対象のリポジトリの中の位置（既定はカレントディレクトリ） |
| `ndf worktree sweep` | `--cwd`（string・任意）: 対象のリポジトリの中の位置（既定はカレントディレクトリ） |
| `ndf worktree testenv` | `--cwd`（string・任意）: 対象のリポジトリの中の位置（既定はカレントディレクトリ）<br>`action`（string・必須・位置・値 `env`・`tag`・`bake`・`up`・`stop`・`down`・`test`・`compose-env`・`reap`・`reclaim`・`expose`・`unexpose`・`store-up`・`sweep`）<br>`worktree`（string・任意・位置）<br>`--profile`（string・任意）<br>`--tag`（string・任意）<br>`--kind`（string・任意）<br>`--out`（string・任意）<br>`--idle`（string・任意）<br>`--apply`（boolean・任意）: sweep で環境を実際に止める・外す（付けなければ見るだけ）<br>`--volumes`（boolean・任意）<br>`--wait-service`（array of string・任意） |
| `ndf worktree trash` | `--cwd`（string・任意）: 対象のリポジトリの中の位置（既定はカレントディレクトリ）<br>`--ref`（string・必須）: 本番に出たコミット（タグ・本番チャネル）<br>`--yes`（boolean・任意）: --only の退避先を消す。人が候補を見て承認したときだけ付ける<br>`--only`（array of string・任意） |
