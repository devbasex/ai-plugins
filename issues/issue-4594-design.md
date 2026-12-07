# 実装の工程: ユニットの PR が Draft のままでも、レビューと CI が済めば人の手当てなしでスプリントブランチへマージされる（#4594）

これまで、実装の工程はユニットの PR が Draft かを確かめずに `ndf ci merge` を打っていたため、Draft の PR は GitHub に断られ、停止理由 `not_ci` で止まっていた。この設計では、実装の工程がユニットの PR をマージするときに、`ndf ci merge` へ新しい引数 `--ready` を渡す。`ndf ci merge` は、もともと読んでいる PR を使い、head のブランチ・マージ先・レビューした HEAD が呼び手の指定と同じだと確かめた後で、PR が Draft なら Draft を外す。Draft を外した後に GitHub がマージを断ったら、必須のチェックを読み分け、走り直して進行中のチェックだけを待ってから 1 回だけ送り直す。外せなければマージを打たずに、Draft のままであることを書いて止まる。あわせて、手順書の「Draft の PR を出す（`pr-draft`）」の記述を、実装のプランの今の振る舞いに合わせる。採らなかった案は「決定の記録」に、調べた GitHub の API は末尾の「外部の調査」にある。

この文書で使う語:

- **ユニット**: 実装の工程が、スプリントの作業を分けた単位。ユニットごとにブランチと PR を作り、レビューと CI を通してからスプリントブランチへマージする
- **実装のプラン**: `ndf progress` がユニットごとに組んで流す、決まったステップの並び（実装・PR の作成・CI の待ち・レビューなど）
- **CI の待ち**: 実装のプランのステップ `ci`。`ndf ci watch` で、PR の必須のチェックが終わるまで待ち、通ったか落ちたかを読む

## 今の姿

何が起きたか・目的・受け入れ条件は要求仕様書（[issue-4594-requirements.md](./issue-4594-requirements.md)。要求の正）にある。この文書は「どう解くか」と「なぜその解き方か」だけを書く。

ユニットのマージは、次の 2 つがそろったときだけ行う（`plugins/ndf/src/ndf/progress/units_flow.py` の `resume_of` が `merge` を返す条件）。

- ユニットの実装のプラン（CI の待ち `ci` とレビューを含む）が成功した
- レビューした HEAD が作業場所の HEAD と同じである

この 2 つは手元の記録と作業場所だけで決まり、GitHub の PR は読まない。PR は、マージを打つ `ndf ci merge` が読む。

マージは `units_invoke.py` の `merge_unit` が、`ndf ci merge --pr <番号> --branch <ユニットのブランチ> --base <スプリントブランチ> --reviewed=<レビューした HEAD>` を子プロセスで打つ。`ndf ci merge` は PR を 1 回読み、マージを送る前に次を確かめる（`plugins/ndf/src/ndf/ci_cli.py` の `_numbered_target`・`_foreign`・`_held_mismatch`）。違えば要求を送らずに停止理由 `refused` で止まる。

- PR の head のブランチが `--branch`、マージ先が `--base` と同じである
- PR の HEAD が `--reviewed` と同じである

```mermaid
graph TD
    A["ユニットの実装のプラン<br/>（CI の待ちとレビューが成功）"] --> B["merge_unit"]
    B --> C["ndf ci merge --pr N --reviewed=…<br/>PR を読み、ブランチ・マージ先・HEAD を照らす<br/>★ 変える所"]
    C -->|Draft の PR| D["GitHub が断る（HTTP 405）<br/>→ not_ci で止まる"]
    C -->|Draft でない PR| E["スプリントブランチへマージ"]
```

**根本原因**: ユニットの PR が Draft のままマージに着くと、それを外す処理がどこにも無い。PR を読む型（`plugins/ndf/src/ndf/adapters/github_pulls.py` の `Pull`）も Draft かどうかを持たない。マージを断られた後の分類（`plugins/ndf/src/ndf/adapters/github_merge.py` の `_REFUSAL_KINDS`）は、Draft を `not_ci` にまとめる。

**手順書との食い違い**: `plugins/ndf/skills/development-workflow/SKILL.md` の「テストを CI に寄せる」の 4 は、実装のプランが Draft の PR を出す（`pr-draft`）と書く。今の実装のプランのステップは `pr`（`gh pr create` を Draft の指定なしで打つ）である。`pr-draft` はどのテンプレートにも無い（`git grep -n "pr-draft" plugins/ndf/contracts` が 0 件。2026-12-07 に確かめた）。

## 文脈と制約

- Draft を外すのは、レビューの収束と CI の通過を確かめた後だけである（受け入れ条件 2）
- Draft を外す前に、GitHub から読んだ PR がレビューした対象（head のブランチ・マージ先・HEAD）と同じであることを確かめる。違えば Draft を変えない
- Draft でないユニットの PR の流れは今と同じにする（受け入れ条件 3）。GitHub の API の呼び出しも増やさない
- `ndf ci merge` には引数 `--ready` を 1 つ足す。今の引数の意味と、`ndf ci merge`・`ndf progress` の結果 JSON の形は変えない（要求仕様書の「影響」の「公開インタフェース」の行は、この設計で変わる）
- スプリントの PR の Draft の扱い（工程「Pull Request」が外す）と、`issue-plan-strategy` の手順は扱わない
- GitHub の REST API の「PR の更新」は Draft を外す項目を持たないので、GraphQL の mutation で外す（外部の調査 STD1・STD2）

## 解き方の全体像

この設計では、`merge_unit` が `ndf ci merge` に `--ready` を添え、`ndf ci merge` が照らし合わせの後に Draft を外す。

```mermaid
graph TD
    A["merge_unit（プランとレビューが成功した後）"] --> B["ndf ci merge --ready …<br/>PR を読む（今と同じ 1 回）"]
    B --> C{"ブランチ・マージ先・HEAD が<br/>呼び手の指定と同じか"}
    C -->|違う| R["Draft を変えずに refused で止まる（今と同じ）"]
    C -->|同じ・Draft でない| M["マージを送る（今と同じ）"]
    C -->|同じ・Draft| D["Draft を外す（GraphQL の mutation）"]
    D -->|GitHub が断った| E["マージを送らずに precondition で止まる<br/>説明: PR #N は Draft のまま"]
    D -->|応答を受け取れない| I["マージを送らずに infra_wait で止まる<br/>（打ち直しで PR を読み直す）"]
    D -->|"外せた・応答の HEAD と<br/>マージ先が照らした値と違う"| R2["マージを送らずに refused で止まる<br/>説明: Draft は外れている"]
    D -->|外せた・同じ| M
    M -->|"直接のマージを断られた<br/>（Draft を外した回だけ）"| W["必須のチェックを読み分け<br/>進行中なら待って 1 回だけ送り直す"]
```

この設計では、次のようにする。

- Draft かどうかは、PR を読む型 `Pull` に足す値（REST の `draft`・GraphQL の `isDraft`）で見る。`ndf ci merge` がもともと読む PR の値を使うので、読み取りは増えない
- Draft を外す操作は、GitHub の adapter（`plugins/ndf/src/ndf/adapters/github.py`）の 1 つの関数にする。この関数は書き込みの制御（`write_gate`）を通す
- `--ready` を渡すのは `merge_unit` だけである。リリースの PR など、ほかの呼び手のマージの振る舞いは変わらない
- `--ready` は、照らし合わせに使う `--pr`・`--branch`・`--base`・`--reviewed` がすべてそろうときだけ受け付ける
- 手順書の「テストを CI に寄せる」の 4 には、次の 2 つを書く
  - 実装のプランは、実装の後に Draft でない PR を出す（ステップ `pr`）
  - Draft の PR でも、ユニットのマージの前に工程が Draft を外す

## 決定の記録

### 決定 1: Draft を外す時点をレビューと CI の後に限り、外す前にレビューした対象と照らすため、`merge_unit` が渡す `--ready` を受けた `ndf ci merge` が照らし合わせの後に外す

- 質問: ユニットの PR の Draft を、どこで、何を確かめてから外すか
- 選んだ案: `merge_unit` が `ndf ci merge` に `--ready` を渡す。`ndf ci merge` は、読んだ PR の head のブランチ・マージ先・HEAD を `--branch`・`--base`・`--reviewed` と照らし、すべて同じで PR が Draft のときだけ Draft を外してからマージを送る。照らして違えば、Draft を変えずに今と同じ `refused` で止まる。`--ready` は `--pr`・`--branch`・`--base`・`--reviewed` がすべてそろうときだけ受け付け、どれかが無ければ、PR を読む前に `invalid` で止まる。Draft を外す mutation は、照らし合わせの直後に、ほかの読み取りを挟まずに送る。mutation の応答で PR の HEAD（`headRefOid`）とマージ先（`baseRefName`）を受け取り、照らした値と違えば、マージを送らずに `refused` で止まる。説明には、Draft を外した後に HEAD かマージ先が変わっていたことと、PR がもう Draft でないことを書く
- 理由:
  - `merge_unit` に着くのは、ユニットの実装のプラン（CI の待ちを含む）とレビューが成功し、レビューした HEAD が作業場所の HEAD と同じときだけである。ここで外せば、レビューの途中や CI が落ちているときに外すことが無い（受け入れ条件 2）
  - ただし `resume_of` は GitHub の PR を読まないので、判定の後に PR へ別のコミットが push されていても気づかない。`ndf ci merge` が読む PR で HEAD とマージ先を照らしてから外せば、レビューしていない変更を含む PR を「レビューの準備ができた」状態にしない。照らし合わせは今のマージの前の確かめ（`_foreign`・`_held_mismatch`）をそのまま使う
  - `ndf ci merge` はもともと PR を 1 回読む。その値で Draft かを見るので、Draft でない PR のマージでは GitHub の API の呼び出しが増えない。Draft の PR でだけ、外す mutation が 1 回増える
  - 今の `_foreign`・`_held_mismatch` は、対応する引数が無いと照らし合わせを省く。`--ready` に 4 つの引数をそろえることを求めれば、PR の番号だけを渡した呼び出しで、照らさずに Draft を外すことが無い
  - 照らした後から mutation が届くまでの間に push があっても、mutation の応答の HEAD とマージ先で気づける。気づいたらマージを送らず、PR の今の状態（Draft でない・HEAD が変わった）を結果に書く。mutation の後からマージを送る直前までに動いた場合は、今の送る直前の確かめ（`github_queue.send_guard`）がマージを止める
- 設計上の制約: GitHub の mutation `markPullRequestReadyForReview` は、HEAD やマージ先を条件に取らない（STD1）。そのため、照らし合わせと Draft の解除を GitHub の側で不可分にはできない。照らした直後から mutation が届くまでの短い間に push されると、レビューしていない変更を含む PR が Draft でない状態になり、`ready_for_review` で動くワークフローやレビューの依頼が起きうる。この場合もマージは送らず、Draft が外れたことを結果に書いて止まる
- 照らして違ったときの打ち直し: `merge_unit` は今と同じく `refused` を単位の停止にする。打ち直すと、`resume_of` の今の表のとおり、成功した回は push の前の静的解析から流し直す。この設計は打ち直しの表を変えない
- 採らなかった案: `merge_unit` が `ndf ci merge` を打つ前に PR を別に読み、Draft なら外す（Draft でないユニットの PR でも、マージのたびに PR を読む API の呼び出しが 1 回増える。照らし合わせを `ndf ci merge` と別に作ることになる）
- 採らなかった案: `ndf ci merge` が、送る直前に Draft の PR を一律に Draft でなくする（リリースの PR や `merged` の手順など、ユニット以外のすべてのマージの振る舞いが変わる。人が「まだマージしない」という意思表示として Draft にした PR まで外す）
- 採らなかった案: 実装のプランの最後に Draft を外すステップを足す（プランを流し直すときにもステップが走り、マージへ進まない回でも Draft が外れる。マージだけを実行し直す回ではプランが流れないので外れない）
- 代償: `ndf ci merge` の引数が 1 つ増える。上の設計上の制約のとおり、照らした直後の短い間に push された PR は、マージされずに Draft でない状態で残る
- 根拠: Value 3・Value 9・Value 2（MVV バージョン 11）。Value 3「同じ手順は毎回同じ結果になる」は、判断の要らない手順は仕組みが進めると定める。Draft を外すのはレビューと CI の後なら判断の要らない手順なので、工程に組み込む。Value 9「責務の分かれた設計で作られる」は 1 つの関数が 1 つの責務を持つと定める。マージの前の照らし合わせを `ndf ci merge` の 1 か所に保つため、Draft を外す判断もそこに置く。Value 2「安く使える」は利用者の API の利用料を小さくすると定めるので、Draft でない PR の読み取りを増やさない

### 決定 2: Draft を外したために走り直した必須のチェックで工程を止めないため、直接のマージを断られたら必須のチェックを読み分け、進行中なら工程へ待ちとして返す

- 質問: Draft を外すと、GitHub は PR のイベント `ready_for_review` を出す。このイベントで動くワークフローがあると、必須のチェックがもう 1 度走る。そのとき `ndf ci merge` のマージはどうなり、工程はどうするか
- マージの方式ごとに起きること:

| マージ先の規則 | `ndf ci merge` が送るもの | GitHub の応答 | この設計での動作 |
| --- | --- | --- | --- |
| マージキューがある | キューへの追加 | キューに入れ、必須のチェックが済むまで保留する | 今と同じく `merge_queue_pending` を返す。`merge_unit` は `Queued` で返し、工程は時刻を置いてマージだけを打ち直す |
| キューが無く、走り直した必須のチェックがある | REST のマージ | チェックが済むまで HTTP 405 で断る（拒否。断った後に読み直した `mergeStateStatus` は `blocked`。読み直す前にチェックが通れば `clean` など） | 下の「選んだ案」の表のとおり読み分ける |
| 必須のチェックが無い | REST のマージ | 待たずにマージする | マージされる。同じ HEAD の CI は、実装のプランの CI の待ちで通っている |

- 選んだ案: Draft を外した後の REST のマージを断られたら、`ndf ci merge` は下の表で読み分ける。読み分けに使うのは 2 つで、断られた後に読み直した PR（今も `refusal_kind` のために読んでいる）と、その HEAD の必須のチェックである
  - 必須かどうかは、GitHub の GraphQL のチェックの `isRequired(pullRequestNumber:)` で読む（STD3）。NDF の設定から必須のチェックの名前を求めないので、`merge_unit` が渡す引数は増えない
  - `ndf ci merge` は待ちの間ずっと戻らないループを持たない。待って解ける場面では、待ちの結果（停止理由 `checks_pending`、次に確かめる秒 `retry_after`）を返してすぐ終わる。待ちとして返すのは、`ndf ci merge` が長く戻らないと、実装の工程がほかのユニットの起動やマージを止めてしまうためである
  - 送り直しは 1 回の `ndf ci merge` の中で 1 回だけで、送り直しも断られたら今の分類（`refusal_kind`）で止まる

| 読み直した PR と必須のチェック | 動作 |
| --- | --- |
| HEAD かマージ先が送ったときと違う | 今と同じ `refused` で止まる |
| `mergeStateStatus` が `clean`・`has_hooks`・`unstable`（GitHub がマージできると示す状態。断った後の読み直しまでにチェックが通った） | 待たずに 1 回だけ送り直す（今の `refusal_kind` は `unknown` を返す場面） |
| `mergeStateStatus` が `unknown`（GitHub が判定中） | 待ちとして返す（`checks_pending`） |
| `mergeStateStatus` が `dirty`・`behind` など、上の行と下の `blocked` の行に無い状態 | 今の分類（`refusal_kind`）のまま返す。`dirty` は `base_conflict`、`behind` は今と同じく `merge_unit` がユニットを始め直すかを決める |
| `blocked` で、落ちた必須のチェックがある | 待たずに、`--required` の待ちが落ちを見つけたときと同じ `check_failed` で止まり、落ちたチェックの名前を説明に書く |
| `blocked` で、進行中か待ちの必須のチェックがある | 待ちとして返す（`checks_pending`） |
| `blocked` で、必須のチェックがすべて通っていて、そのどれも Draft を外した時刻より前に始まっている | 走り直すチェックの登録を待つ。登録の猶予（下の「登録を待つ根拠」）の内なら待ちとして返す（`checks_pending`）。猶予を過ぎたら `not_ci` で止まり、説明に「Draft を外した後に必須のチェックが走り直さず、マージ先の規則が断った」と書く |
| `blocked` で、必須のチェックがすべて通っていて、Draft を外した時刻より後に始まったものがある | 走り直しは済んでいるので、待っても解けない理由（必須のレビューなど）である。待たずに `not_ci` で止まり、説明に「必須のチェックは通っているがマージ先の規則が断った」と書く |

- 工程の側の待ち: `merge_unit` は `checks_pending` を受けると、マージキューの待ちと同じく、ユニットを待ちの一覧（`units_queue.Board`）に載せて返す。工程はほかのユニットの起動とマージを続け、`retry_after` の時刻に `ndf ci merge --ready` を打ち直す。待ちの一覧には、マージキューの待ちと区別できる種類と期限を持たせる。マージキューの待ちの次の手を決める `units_queue.action` は、キューに無い開いた PR を「キューから外れた」と読むので、この待ちには使わない
- 打ち直しの間の記録: `ndf ci merge` は、Draft を外したときに結果へその時刻を載せる。`merge_unit` はそれをユニットの回の保存先（`ready.json`）に書き、打ち直しでは `--ready-at=<時刻>` を添える。打ち直しの `ndf ci merge` は、PR がもう Draft でなくても、この時刻から上の表で読み分ける。期限は Draft を外した時刻に `ci_budget` の既定の秒を足した時刻で、期限を過ぎたら `not_ci` で止まり、説明に「Draft を外した後の必須のチェックを待った」と書く
- 登録を待つ根拠: GitHub の GraphQL のチェックの読み取りは、まだ登録されていない実行を返さない。そのため、走り直しの登録が遅れている間と、レビューなど別の規則で断られた状態は、同じ「すべて通っている」に見える。区別には、必須のチェックの実行が始まった時刻と Draft を外した時刻を比べる。すべてが Draft を外す前に始まっていれば、走り直しがまだ登録されていない場面がありうるので、猶予の間だけ待つ。猶予は、チェックが登録されるのを待つ今の上限 `ci.no_checks_seconds`（一覧が空のまま待つ上限）と同じ値にする。`ready_for_review` で動くワークフローを持たないリポジトリでは、猶予の分だけ止まるのが遅れる
- 理由: Draft を外した直後の拒否の多くは、外したことで走り直したチェックの待ちである。これを拒否として扱うと、レビュー済みのユニットが最後のマージで人の手当てを待ち、受け入れ条件 1 を満たせない。一方、`mergeStateStatus` の `blocked` だけでは、チェックの実行中・確定した失敗・レビューの不足を区別できない。必須のチェックを読み分ければ、待って解ける場面だけを待ち、解けない場面はすぐに理由を返せる。読み分けるのは Draft を外した後（この回か、`--ready-at` を受けた打ち直し）だけなので、Draft でない PR の今の振る舞い（`blocked` は `not_ci`）は変わらない
- 採らなかった案: `ndf ci merge` の中で、進行中のチェックが終わるまで読み直しを繰り返して待つ（待つ間、実装の工程はほかのユニットの起動とマージへ戻れない）
- 採らなかった案: 送る前に、必須のチェックの名前を渡して結論を待つ（`--required`）。Draft を外した直後は、走り直すチェックの実行がまだ作られていないことがある。その間は前の成功を読んでマージを送り、同じく断られる。さらに、`merge_unit` が必須のチェックの名前を設定から求めて渡す処理が増える
- 採らなかった案: `blocked` の拒否をそのまま `not_ci` で返し、工程の打ち直しに任せる（人の手当てか打ち直しを待つことになり、受け入れ条件 1 に合わない）
- 採らなかった案: `mergeStateStatus` が `blocked` でなくなるまで待つ（チェックの失敗やレビューの不足のように待っても解けない場面でも、上限の秒まで待ち、その間 PR を読み直し続ける）
- 代償: Draft を外した後の拒否では、必須のチェックを読む GraphQL の呼び出しが増え、待ちの間は打ち直しのたびに `ndf ci merge` の起動と読み取りが増える。`ndf ci merge` に引数 `--ready-at` が増え、待ちの一覧に種類が 1 つ増える。走り直すワークフローを持たないリポジトリで別の規則に断られた場面では、登録の猶予の分だけ止まるのが遅れる
- 根拠: Value 3・Value 5・Value 1（MVV バージョン 11）。Value 3「同じ手順は毎回同じ結果になる」は、待ちのような判断の要らない手順は仕組みが進めると定める。走り直したチェックの待ちは判断が要らないので、人に戻さず工程が待つ。Value 5「速く届く」は、CI を待つ間も待つだけで止まらず、並べられる作業を進めると定める。待ちを工程へ返し、ほかのユニットを止めない。Value 1「人の判断を、読み切れる量の大事な所だけにする」は、ワークフロー上の課題で利用者に操作を求めないと定める

### 決定 3: 止まった理由を結果から読めるようにするため、Draft を外せなければマージを打たずに `precondition` で止まる

- 質問: Draft を外せなかったとき（権限が無いなど）に、どう止まるか
- 選んだ案: GitHub が要求を断ったか、応答を受け取れなかったかで分ける
  - GitHub が断った（応答に誤りが返った。権限が無いなど）: マージを送らず、停止理由 `precondition` で止まる。説明に「PR #N は Draft のまま」と、外せなかった理由（GitHub の応答）を書く
  - 応答を受け取れなかった（通信の切断・時間切れ・GitHub の 5xx。adapter の誤りの `unreached` など）: GitHub の側では Draft が外れていることがあるので、「Draft のまま」とは書かない。マージを送らず、停止理由 `infra_wait` で止まり、説明に「Draft を外す要求の結果を確かめられなかった」と書く。`infra_wait` は工程がマージだけを打ち直す停止理由（`units_flow.WAIT_KINDS`）なので、打ち直しの `ndf ci merge` が PR を読み直し、そのときの Draft の状態から決定 1 の流れをやり直す
- 理由: 外せないままマージを打つと、GitHub に断られて `not_ci` で止まり、Draft が原因だと結果から読めない（要求の「なぜ困るか」）。`precondition` は、前提がそろわないために進めない止まりの種類で、受けた側は説明を読んで Draft を外せば実行し直せる。応答を受け取れなかったときに「Draft のまま」と書くと、外れた PR を Draft だと誤って知らせる。PR を読み直す打ち直しに任せれば、結果を推測せずに今の状態で決められる
- 採らなかった案: 外せなくてもマージを送り、断られた結果をそのまま返す（受け入れ条件 4 の「マージを試さずに止まる」に合わない）
- 代償: 権限の無い作業者では、Draft のユニットの PR は今と同じく人の手当てで止まる（止まる理由が読めるようになるだけである）
- 根拠: Value 1（MVV バージョン 11）。Value 1 は「AI が決められないことは、理由と根拠を添えて人へ戻ってくる」と定める。権限の無い Draft は仕組みでは外せないので、理由を添えて人へ戻す

### 決定 4: GitHub への書き込みを 1 か所で制御するため、Draft を外す操作を adapter の GraphQL の mutation で行う

- 質問: Draft を外す操作を、GitHub の CLI（`gh pr ready`）で行うか、NDF の GitHub の adapter から API で行うか
- 選んだ案: adapter（`plugins/ndf/src/ndf/adapters/github.py`）に、GraphQL の mutation `markPullRequestReadyForReview` を送る関数を 1 つ足す
- 理由: NDF の GitHub への書き込みは、adapter の書き込みの制御（`write_gate`）と API の上限の扱いを通る。adapter から送れば、失敗の理由も GitHub の応答として受け取れ、決定 3 の説明に書ける。REST の PR の更新は Draft を変えられない（STD2）
- 採らなかった案: `gh pr ready <番号>` を子プロセスで打つ（LIB1。書き込みの制御と API の上限の扱いを通らず、失敗の理由を終了コードと標準エラーから読むことになる）
- 代償: adapter に PR の node ID を読む処理と mutation の文が 1 つずつ増える
- 作り方: 自前で作る（adapter に mutation を送る関数を足す）・標準に倣う（GitHub の GraphQL API が定める mutation `markPullRequestReadyForReview` と `isDraft` をそのまま使う。STD1）。ライブラリやサービスの候補（`gh pr ready`。LIB1）は比べて採らなかった
- 比べた候補: STD1 / STD2 / STD3 / LIB1
- 根拠: Value 9（MVV バージョン 11）。Value 9 は、外部のシステムとの接続をインタフェースの裏に置き、テストで差し替えられるようにすると定める。GitHub への書き込みを adapter の 1 か所に保つ。STD1

### 決定 5: 手順書と実装を 1 つの事実にそろえるため、手順書から `pr-draft` を消し、今のステップ `pr` の振る舞いを書く

- 質問: 手順書の「Draft の PR を出す（`pr-draft`）」を、実装に合わせるか、実装を手順書に合わせるか
- 選んだ案: 手順書を実装に合わせる。実装のプランは実装の後に Draft でない PR を出し（ステップ `pr`）、Draft の PR でもユニットのマージの前に工程が外すと書く
- 理由: 今のプランは Draft で PR を作らない。要求仕様書の「今の姿」は、Draft の記録のある PR のうち最も新しく作られた PR #4782 の作成時刻（2026-11-28 14:31 UTC。GitHub の API で確かめた）で区切って数えた。その時刻より後にスプリントブランチ宛てに作られた PR 188 件に、Draft の記録のあるものは 0 件である。Draft で作る方針の見直しは要求の対象範囲の外である
- 採らなかった案: 実装のプランに Draft で PR を作るステップを戻す（Draft の方針の見直しは要求の「含まない」にあり、この Issue で決めない）
- 代償: 無し（手順書の記述だけを変える）
- 根拠: Value 14（MVV バージョン 11）。Value 14「判断の理由が残り、語がそろっている」は、語が 1 語 1 意味にそろうことを求める。テンプレートに無いステップ名を手順書に残さない

## 影響と危険

- **働く範囲**: 利用先のリポジトリでも働く。実装の工程でユニットの PR をマージするすべてのリポジトリに効く
- **プロジェクトごとに違うもの**: 無い（設定を足さない。`--ready` は `merge_unit` が常に渡す）
- **当たるモード**: ユニットに分けて実装する工程を通るモード（`standard`・`legacy-refactor`）
- **公開インタフェース**: `ndf ci merge` に `--ready` が増える。渡さない呼び出しの振る舞いは変わらない。結果 JSON の形は変わらない
- **壊れうる箇所**: Draft を外すと、`ready_for_review` で動くワークフローがあるリポジトリでは、マージの前に CI がもう 1 度走る。その待ちは決定 2 のとおり扱う。待つ間はユニットのマージが上限の秒まで延びる
- **残る食い違い**: 確定仕様 `docs/specifications/ndf-ci-only-tests.md` も `pr-draft` を書く。ただし、その節は 10 系の実装（`supervise_lib`）の並び全体を書いている。この Issue の対象範囲（`development-workflow` の手順書）の外である。確定仕様の書き直しは別の Issue にする
- **同じファイルを触る別の変更**: 同じスプリントの #4604（CI の待ちが衝突を返す）と #5041（CI の待ちが読む必須のチェックの並び）も `ci_cli.py` を変える。#4604 が変えるのは `ci_plan.py` の待ちの結果を組む関数、#5041 が変えるのは `ndf ci watch` の `_watch_parser`・`HeadReader`・`_watch` で、この設計が変える `ndf ci merge` の関数（`_add_merge_options`・`_numbered_target` の後の確かめ・`_merge`）とは重ならない。`units_invoke.py`・`github_pulls.py`・`github.py`・`github_merge.py`・`development-workflow/SKILL.md` は、ほかの Issue が変えない

### 代表のリポジトリでの振る舞い

| 代表のリポジトリ | 設定の要点 | 直した後に起きること | この種類で扱えなくなること |
| --- | --- | --- | --- |
| Web サービス（ユニットに分けて実装する） | GitHub の PR でユニットをマージする | Draft のユニットの PR も、工程が Draft を外してマージまで進む | 無し |
| モバイルアプリ（PR を Draft で出す運用がある） | 人が Draft で PR を作ることがある | ユニットの PR は、レビューと CI の後に工程が Draft を外す。ユニット以外の PR は変わらない | 無し |
| 業務文書だけ（ユニットに分けないことが多い） | ユニットの PR を持たないことがある | ユニットの PR が無ければ通らないので、変わらない | 無し |

### このリポジトリだけの事情

- 無し（設定の値を足さず、ai-plugins の運用で決めた値に依らない）

## テスト設計

| 受け入れ条件・不変条件 | どの振る舞いで縛るか | どう壊したら落ちるべきか |
| --- | --- | --- |
| 1 | Draft のユニットの PR で `merge_unit` を呼ぶと、`ndf ci merge` に `--ready` が渡る。`--ready` を受けた `ndf ci merge` は、Draft を外す操作の後にマージを送り、マージした結果を返す | `--ready` を渡さないか、Draft を外す処理を消すと、外す操作が呼ばれず落ちる |
| 1（走り直したチェック） | Draft を外した後の REST のマージが断られ、読み直した PR が `blocked` で必須のチェックが進行中のとき、そのチェックが通るまで待ってから 1 回だけ送り直し、マージした結果を返す。上限まで終わらなければ `not_ci` で止まり、説明に Draft を外した後の待ちが書かれる | 断られたら待たずに `not_ci` を返すと落ちる。何度も送り直すと送った回数で落ちる |
| 1（読み直しまでに通った） | Draft を外した後の REST のマージが断られ、読み直した PR が `clean`（HEAD とマージ先は同じ）のとき、待たずに 1 回だけ送り直してマージした結果を返す | 送り直しを `blocked` のときに限ると `unknown` で止まり落ちる |
| 1（落ちた必須のチェック） | 読み直した PR が `blocked` で、必須のチェック（`isRequired` が真）に落ちたものがあるとき、待たずに `check_failed` で止まり、説明にそのチェックの名前が入る | `blocked` でなくなるまで待つように壊すと、待った時間と読み直しの回数で落ちる |
| 1（待っても解けない） | 読み直した PR が `blocked` で、必須のチェックがすべて通っているとき、1 回だけ読み直した後に `not_ci` で止まる | 上限まで待つように壊すと、読み直しの回数で落ちる |
| 1（キュー） | Draft を外した後にキューの待ちになると、今と同じく `merge_queue_pending` を返す | 待ち直しの経路に入れると落ちる |
| 2 | Draft を外す操作は、`ndf ci merge` が head のブランチ・マージ先・HEAD を照らして同じだったときだけ呼ばれる。PR の HEAD が `--reviewed` と違う、またはマージ先が `--base` と違う PR では、外す操作を呼ばずに `refused` を返す | 照らし合わせより前に外す操作を移すと、HEAD の違う PR でも呼ばれて落ちる |
| 2（引数のそろい） | `--ready` に `--pr`・`--branch`・`--base`・`--reviewed` のどれかが無いと、PR を読む前に `invalid` で止まり、外す操作を呼ばない | 足りない引数の照らし合わせを省いて外すと落ちる |
| 2（mutation の後の変化） | mutation の応答の HEAD かマージ先が照らした値と違うと、マージを送らずに `refused` で止まり、説明に Draft が外れたことが入る | 応答を照らさずにマージを送ると落ちる |
| 2（呼び手） | `--ready` を渡すのは `merge_unit` だけで、`merge_unit` はプランが成功しレビューした HEAD が今の HEAD と同じとき（`resume_of` が `merge` を返す条件）にだけ呼ばれる | プランのステップで外すように移すと、プランが止まった回にも呼ばれて落ちる |
| 3 | Draft でない PR では、`--ready` があっても外す操作を呼ばず、PR を読む呼び出しは今と同じ 1 回で、今と同じ引数でマージを送る。`blocked` で断られたら待たずに今と同じ `not_ci` を返す | Draft でない PR にも外す操作を呼ぶか、PR を別に読むと落ちる |
| 3（ほかの呼び手） | `--ready` を渡さない `ndf ci merge` は、Draft の PR でも外す操作を呼ばない | `--ready` なしで外すと落ちる |
| 4 | GitHub が Draft を外す要求を断ると、マージを送らずに停止理由 `precondition` で止まり、説明に「Draft のまま」と PR の番号が入る | 失敗を無視してマージを送ると落ちる |
| 4（応答の無い失敗） | Draft を外す要求の応答を受け取れない（`unreached`）と、マージを送らずに `infra_wait` で止まり、説明に「Draft のまま」と書かない | 応答の無い失敗も `precondition` の「Draft のまま」にすると落ちる |
| `Pull` の読み方 | REST の `draft` と GraphQL の `isDraft` から、Draft かどうかを読む | どちらかの読み方を消すと、その経路で Draft を読めず落ちる |

受け入れ条件 5（手順書の記述）は `.md` の文言なので、テストで縛らない（文言を照合するテストは書かない決まり）。設計 PR と実装 PR のレビューで、手順書に `pr-draft` が無く、記述がステップ `pr` の振る舞いと合うことを読んで確かめる。

## 設計の結果

| 課題 | 扱い | 統合先 | 触るファイル |
| --- | --- | --- | --- |
| #4594 | 実装する | — | `plugins/ndf/src/ndf/progress/units_invoke.py::merge_unit`、`plugins/ndf/src/ndf/ci_cli.py::_add_merge_options`、`plugins/ndf/src/ndf/ci_cli.py::_merge`、`plugins/ndf/src/ndf/adapters/github_pulls.py::Pull`、`plugins/ndf/src/ndf/adapters/github.py`、`plugins/ndf/src/ndf/adapters/github_merge.py`、`plugins/ndf/skills/development-workflow/SKILL.md`、`plugins/ndf/tests/progress/test_units_invoke_draft.py`（新設）、`plugins/ndf/tests/adapters/test_ci_cli_merge_ready.py`（新設）、`plugins/ndf/tests/adapters/test_github_mark_ready.py`（新設） |

## 外部の調査

| 種類 | 調べるか | 理由 |
| --- | --- | --- |
| 標準・仕様 | 調べる | Draft を外す手段と、Draft かどうかを読む値が GitHub の API にどう定められているかを確かめる |
| 主要な製品 | 調べない | マージの前に Draft を外すかは NDF の工程の決まりで、GitHub の API の外に比べる製品の機能が無い（検索はしていない） |
| ライブラリとサービス | 調べる | NDF がすでに使う GitHub の CLI（`gh`）と、adapter の GraphQL のどちらで外すかを決める |

### 標準・仕様

| # | 標準・仕様 | 何を定めているか | 設計への反映 | 出典 |
| --- | --- | --- | --- | --- |
| STD1 | GitHub GraphQL API の mutation `markPullRequestReadyForReview` と `PullRequest.isDraft` | PR を「レビューの準備ができた」（Draft でない）状態にする。`mergeStateStatus` の `DRAFT` は非推奨で、Draft かは `isDraft` で読む | Draft を外す操作にこの mutation を使い、Draft かは `isDraft` で読む | https://docs.github.com/en/graphql/reference/pulls （2026-12-07 取得） |
| STD2 | GitHub REST API の「Get a pull request」「Update a pull request」 | PR の応答は `draft`（真偽値）を持つ。PR の更新の引数は `title`・`body`・`state`・`base`・`maintainer_can_modify` で、Draft を変える引数を持たない | REST で読んだ PR は `draft` で Draft かを読む。外す操作は REST ではなく STD1 の mutation で行う | https://docs.github.com/en/rest/pulls/pulls （2026-12-07 取得） |
| STD3 | GitHub GraphQL API の `CheckRun.isRequired`・`StatusContext.isRequired`（引数 `pullRequestNumber`）と、mutation `markPullRequestReadyForReview` が返す `PullRequest` の `headRefOid`・`baseRefName` | チェックがその PR のマージに必須かを返す。mutation は更新した PR を返す | 決定 2 で必須のチェックを読み分け、決定 1 で mutation の応答の HEAD とマージ先を照らす | GitHub GraphQL API のスキーマの照会（`gh api graphql` の `__type`。2026-12-07 に、`isRequired` の引数と `PullRequest` の 3 つの項目があることを確かめた） |

### ライブラリとサービス

| # | 候補 | バージョン | ライセンス | 最後のリリースの日付 | 終了のアナウンス | 要件を満たすか | 出典 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| LIB1 | GitHub CLI の `gh pr ready` | 手元に入っているバージョン（`gh pr ready --help` で確かめた） | MIT | 確かめていない | 確かめていない | 外すことはできる。ただし adapter の書き込みの制御（`write_gate`）と API の上限の扱いを通らず、子プロセスの終了コードから失敗の理由を読むことになる | `gh pr ready --help`（2026-12-07 実行） |

### 確かめられなかったこと

| 対象 | 試した手段 | 結果と理由 |
| --- | --- | --- |
| LIB1 の最後のリリースの日付・終了のアナウンス | 試していない | 採らない候補で、決定の材料にならないため取得しなかった |
| 既に Draft でない PR に mutation を送ったときの応答 | 試していない | 公開のリポジトリへ書き込みを送ることになるため、設計の時点では送らない。この設計は Draft のときだけ送るので、応答の形に依らない |
| 走り直した必須のチェックが進行中のときに、REST のマージが HTTP 405 で断られること（決定 2 の表の 2 行目） | GitHub の文書は読み直していない。今の `ndf ci merge` が、断られた後に読み直した `mergeStateStatus` の `blocked` を `not_ci` に分けていること（`github_merge.py` の `_REFUSAL_KINDS`）から、断られる形を前提にした | 公開のリポジトリで必須のチェックを走らせ直してマージを送ることになるため、設計の時点では試さない。保留された場合（マージが通った場合）も、決定 2 の経路に入らずマージされるだけなので、受け入れ条件 1 は満たす |

調べた量: 候補 3 件・取得の試み 5 回。
