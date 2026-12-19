---
covers:
  - "plugins/ndf/src/ndf/ci_*.py"
  - "plugins/ndf/src/ndf/slot_pool.py"
  - "plugins/ndf/src/ndf/testing/**"
  - "plugins/ndf/src/ndf/adapters/ci.py"
  - "plugins/ndf/src/ndf/core/merge_*.py"
  - "plugins/ndf/skills/pr/**"
  - "plugins/ndf/skills/quality-gates/**"
  - "plugins/ndf/tests/adapters/test_ci*.py"
  - "plugins/ndf/tests/adapters/test_issue_reproductions.py"
  - "plugins/ndf/tests/support/merge_hub.py"
  - "plugins/ndf/tests/support/failed_hub.py"
  - "scripts/check-repo-secrets.py"
  - "scripts/repo-secrets-allow.json"
  - "scripts/tests/test_check_repo_secrets.py"
  - "plugins/ndf/tests/testing/**"
  - "plugins/ndf/tests/slot_pool/**"
  - "scripts/pytest_shard.py"
  - "scripts/pytest-shard-seconds.json"
  - "scripts/required-checks-allow.json"
  - "scripts/tests/test_ci_heavy_skip.py"
  - ".github/workflows/pytest.yml"
  - ".github/workflows/lint.yml"
  - "experimental/ndf/required_check_seconds.py"
  - "plugins/ndf/tests/conftest.py"
  - "scripts/check-required-checks.py"
  - "scripts/ci-heavy-skip.py"
---

# テスト・CI・マージ

リポジトリが設定に書いた検査とテストを使い、PR の必須のチェックが通るのを待ってマージする。落ちたときは、何が落ちたかを種類で返す。同じマシンでテストと AI を同時に起動しすぎて、メモリを使い切らないようにもする。

## モジュールの構成

| まとまり | 場所 | 責務 |
| --- | --- | --- |
| 何で確かめるか | `testing/means.py`・`testing/declared.py`・`testing/scoped.py`・`testing/related.py` | 設定の `test.suites` と必須のチェックから、手元で流すもの・CI に任せるものを決める。触ったファイルのテストだけを流すコマンドを組む |
| CI を読む | `adapters/ci.py`・`testing/ci_logs.py`・`testing/junit.py` | PR の HEAD のチェックを読み、落ちたものを種類に分ける。落ちたテストをジョブのログと JUnit の XML から読む |
| マージ | `ci_cli.py`・`ci_plan.py`・`core/merge_method.py` | `ndf ci watch`・`ndf ci merge`。マージの方式を GitHub の規則と照らして送る |
| 同時に動かす数 | `slot_pool.py`・`testing/slots.py`・`testing/machine.py`・`testing/weight.py`・`testing/limits.py`・`testing/command.py`・`testing/records.py`・`testing/bash_gate.py`・`testing/wait_marks.py` | 重い処理（テストと AI の起動）をスロットに収める。`ndf test-slot`。`ndf run` の AI が打つテストを包む Bash の前の hook と、待った時間のマーカー |
| テストの部品 | `testing/isolation.py`・`testing/waits.py`・`testing/behavior.py`・`testing/testenv.py` | NDF 自身のテストが本物の状態の保存先へ書かないこと、時間を待たないことを確かめる部品 |

`ndf run` が使うのは、上の「何で確かめるか」「CI を読む」と、GitHub の読み書きの部品だけである。`ndf ci watch`・`ndf ci merge` は、会話の中で PR を待ってマージする Skill のためにある。

## 何で確かめるか

`testing/means.py` の `decide` が、設定（`.ndf/project.json`）だけから手段を決める。上の行から当てる。

| 必須のチェック（`ci.required_checks`） | `test.ci.only` | 手元で打てるテスト | 手段 |
| --- | --- | --- | --- |
| 1 件以上 | 問わない | 問わない | CI の必須のチェックを待つ |
| 0 件 | 真 | 問わない | CI に任せる |
| 0 件 | 偽か無し | 1 件以上 | 手元でテストを流す |
| 0 件 | 偽か無し | 0 件 | 確かめる手段が無い |

静的解析（`kind: lint`）は CI があっても手元で流す。速く、落ちたときの直しが AI に任せやすいためである。テストの全体は CI に任せられるなら手元で流さない。手元のテストは時間とメモリを使い、CI と同じことを 2 度するだけになる。

NDF はテストのコマンドを決め打ちしない。言語とテストの方法を問わないために、コマンドは設定から読み、NDF はその終了コードと出力だけを見る。

## CI を読む

`adapters/ci.py` はチェックの一覧を GitHub の API から読み、文ではなく種類で返す。

| 読んだ結果 | 種類 | 次の手 |
| --- | --- | --- |
| 落ちたテストのチェック | `test_failed` | 落ちたテストを直す |
| テスト以外の落ちたチェック | `check_failed` | 検査の指摘を直す |
| 終わっていない | `ci_pending` | 待つ |
| ランナーの割り当てを待ち続けている | `infra_wait` | 実行環境を待つ。コードは直さない |
| CI の実行がすべて終わっても、必須のチェックが現れない | `precondition` | 設定か workflow を直す |
| 一覧が空で PR が衝突している | `base_conflict` | マージ先をマージする |

テストか、検査か、実行環境の待ちかを分けるのは、次にすることが違うためである。テストのチェックの見分けは設定の suite の名前で行い、ログの読み方は suite の `runner` で選ぶ。

同じ名前のチェックは最新の実行 1 件へ畳む。再実行で通ったチェックは通ったとして読むためである。ただし同じ名前に結論が `skipped` でない実行があれば、`skipped` の実行は畳む対象から外す。PR の本文の編集などで後から起きた実行が `skipped` を返すと、最新だけを見ると先の失敗が隠れ、落ちた変更をマージへ進めてしまう。

必須のチェックの名前には、分割ジョブ（`<名前> (k/n)`）も当たる。ただし必須の名前に分割ジョブだけが当たっている間は、その必須のチェックをまだ「現れた」と数えず、実行中（`ci_pending`）として待つ。分割ジョブの後に名前どおりの集約ジョブを置くワークフローでは、集約ジョブのチェックが分割ジョブの終わるまで作られない。分割ジョブが通っただけで現れたと数えると、集約ジョブが落ちる前にマージへ進んでしまう。

必須の名前に何も当たらないときも、コミットのワークフローの実行（check suite）が終わっていない間は `ci_pending` として待つ。分割ジョブ `e2e-shard (1)` の先に必須のチェック `e2e` を置くワークフローのように、`needs` の先のジョブは前のジョブが終わるまで作られず、名前からは関係を読めない。一覧のチェックがすべて終わったことだけで「現れない」と決めると、正しく動いている CI を設定の誤りとして止めてしまう。

待ちを解く目安は、どちらも check suite が終わったかである。

| 当たっているもの | suite を読むとき | suite が終わっていれば |
| --- | --- | --- |
| 分割ジョブだけ | 分割ジョブがすべて終わったとき。見るのは分割ジョブの属する suite | 集約ジョブはもう現れないので、分割ジョブの結果で判断する |
| 何も無い | 一覧のチェックがすべて終わったとき。見るのはコミットのすべての suite | 一覧を読み直し、それでも無ければ `precondition` にする。一覧と suite を読む間に現れたチェックを落とさないためである |

- suite の一覧は 1 回の要求で読み、suite ごとに要求を重ねない。読む時点を上の表に限るのは、待つ間に毎回 API を余分に打たないためである
- 分割ジョブの suite を読めないとき（チェックに suite の id が無い、読んだ suite の一覧の 1 ページ目に載らない）は、一覧のチェックがすべて終わるまで待つ
- GitHub Actions でない App の、チェックが 1 つも無い suite は待つ対象に入れない。GitHub はチェックを登録しない App にも suite を作り、それは終わらないためである

`ndf ci watch` が待つ必須のチェックは `--required` で 1 つずつ渡す。省けば作業場所の設定の `ci.required_checks` を使う。必須のチェックの正本は設定にあり、呼ぶ側が名前を写すと設定と食い違うためである。省いたのに設定から読めないときは、待たずに `invalid` で止まる。カンマでつないだ名前も `invalid` で断り、分けた渡し方を添える。カンマを含むチェックは現れないので、受けると上限まで待ち続けるためである。

待つ間隔は、結果が変わらない間は伸ばし、変われば最初へ戻す。ランナーの割り当ての待ちは待ちの予算に数えず、別の上限で数える。混んだ実行環境のせいで、コードの失敗と同じ扱いにしないためである。

## ai-plugins 自身の CI

必須のチェック `pytest` は、Pull Request と merge queue の両方でマージの待ち時間を決める。そのため、検査の中身を減らさずに短くする。

```mermaid
flowchart LR
    S["pytest-scope<br/>テストを省けるか"] --> T["pytest (1/6)〜(6/6)<br/>根と NDF のテスト"]
    S --> D["pytest (文書)<br/>文書だけの変更のとき"]
    T --> A["pytest<br/>集約ジョブ"]
    D --> A
```

- **テストはファイル単位でシャードに分ける。** 割り当ては `scripts/pytest_shard.py` が、実測秒の表 `scripts/pytest-shard-seconds.json` で重さを均して決める。最も遅いシャードが全体の待ちを決めるためである。表が古くても割り当ては成り立ち、偏りが戻るだけなので、テストを消したり偏ってきたりしたときに作り直す
- **シャードの中は、ランナーの論理 CPU の数だけ並列に流す（`-n logical`）。** `-n auto` は `psutil` があると物理コアの数を使い、GitHub のランナーでは CPU の半分が空く
- **シャードをまたぐ確かめは集約ジョブの中で行う。** NDF のサブコマンドに、成功の出力を確かめたテストが 1 件も無いものがあれば落とす。1 つのシャードでは全体が分からないので、各シャードは確かめた名前を書き出すだけにし、集約ジョブが合わせて見る。別のジョブにすると、ランナーの起動をもう 1 回待つことになる。テストを省いた変更では記録が無いので行わない
- **必須のチェックには集約ジョブの名前だけを登録する。** シャードなどの必須にしないジョブは、`scripts/required-checks-allow.json` に理由と組で挙げる

どのチェックが遅いかは `experimental/ndf/required_check_seconds.py` で測る。必須のチェックごとに、ワークフローの開始から終わるまでの時間とジョブだけの時間の中央値を、Pull Request と merge queue に分けて出す。前のジョブとランナーの待ちはジョブだけの時間に出ないので、マージの待ちを縮める所は「終わるまで」の時間で選ぶ。

## マージ

マージは必須のチェックと merge queue に従い、管理者の迂回を使わない。理由は [設計書](../design.md#必須のチェックと-merge-queue-に従う) にある。`core/merge_method.py` は設定の `merge.method`（`direct`・`strict`・`merge-queue`）を GitHub の規則と照らし、規則が受けない方式なら要求を送る前に止める。

`ndf ci merge` は承認の記録を求めない。本番へ届く PR でも、工程の外の PR でも、必須のチェックとマージの方式の確かめを通ればマージする。マージと本番へのリリースの承認は `ndf run` の承認の工程が持ち、GitHub の上の承認とマージに従う（[自動開発の承認](approval.md#github-の上の承認とマージに従う)）。会話のマージで承認を別に確かめると、同じ承認を 2 か所で決めることになり、食い違ったときにどちらが正しいか決まらないためである。

`ndf run` のマージの流れ（遅れたらマージ先をマージする、merge queue から外れたら直させる）は [自動開発](run.md#直す流れ) にある。

## 同時に動かす数

テスト 1 本と AI の起動 1 つを、それぞれ重み（GiB）として数え、マシンの容量に収める。テストのスロットと AI の起動は同じ保存先（`slot_pool.py`）を数える。片方だけを数えると、もう片方の分でメモリが尽きる。

- オーナーごとにカーネルのロックを 1 つ持つ。プロセスが消えるとロックが解けるので、生死の判定が必要ない
- 空きを数えて取る判定は 1 つの排他の中で行い、2 つの起動が同じ空きを取らない
- 使えるメモリが下限を割ったら待つか止める。メモリの値は cgroup の上限で絞る
- 重みと待ちの上限は `contracts/limits/` の値で、コードに書かない
- **テストは AI の CLI の分で待たず、ほかのテストの分だけで待つ。** AI の CLI（`claude -p`）の起動はテストの分を数えて取るが、テストは CLI の持つ分を数えない。CLI の分も数えると、CLI の中で動くテストが自分の CLI やほかの CLI を待ち合って止まり、`test_slots.max_runs` が 1 なら CLI が 1 本でも動く間は検査の工程のテストが流れないためである。メモリの下限の見張りは CLI の分も含めて効くので、メモリは尽きない
- **AI が打つテストは Bash の前の hook で包む。** `ndf run` が AI に渡す hook（`testing/bash_gate.py`）は、設定の `test.suites` でテストと判定したコマンドを `ndf test-slot run` に包み、Bash の時間の上限を最大まで上げる。スロットを待つ間に Bash の上限で切られないためである。`docker compose run … <runner>` のようにコンテナの中で打つコマンドも、外で打つのと同じに判定する。並列の指定の無い範囲テストは、`.ndf/resources.json` の `test_slots.scoped` を true にしたときだけ包む。範囲テストまで 1 本ずつにすると待ちが長くなるので、包むかはリポジトリが選ぶ
- **テストを CI に寄せる設定では、AI の全体テストを流さない。** `test.ci.only` が true のリポジトリで AI が全体テストを打つと、hook は流さずに、範囲テストへ絞るよう理由を返す。全体テストは 1 本が長く、同じマシンのほかの Issue のテストがすべて待つためである
- **待った時間はマーカーで呼び手へ渡す。** 呼び手が環境変数 `NDF_TEST_SLOT_WAITS` でマーカーの保存先を渡すと、スロットを待つ実行（`ndf test-slot run` と `ndf run` の検査の工程）は、待ち始めにマーカーを置いて待ち終わりを書き足す。待つ間はマーカーの隣のロックを持つので、待つプロセスが落ちればロックが解け、読み手はその待ちを数えない。テストは AI の別のプロセスで動くので、呼び手は待ちを直接には測れないためである

## 手順（Skill）

| Skill | 受け持つこと |
| --- | --- |
| `pr` | 会話の中でコミット・push・PR の作成と更新を行う。push と PR の作成の前に、push の先・マージ先・ファイルを利用者へ示す |
| `quality-gates` | 完了を、打ったコマンドと結果で示す決まり。完了の定義は変更の性質ごとに分け、`ndf run` の Issue ではモードがどの定義に当たるかを決める（[理由](skills-development.md#決めたことと理由)）。証跡の残し方は `references/evidence.md` に分け、[`ndf run` のコードを書く AI](run-skills.md) にも読ませる。PR の本文のテストの計画を実行し、結果を PR のコメントに残す手順は `references/pr-test-plan.md` が持つ |

## 異常系

| 起きたこと | 扱い |
| --- | --- |
| CI が上限の時間に終わらない | 待っているチェックの名前を添えて止まる |
| CI の実行がすべて終わっても、必須のチェックが現れない | 現れないチェックの名前を添え、上の「終わらない」とは別の止まりにする。`ndf run` は [止まりの記録](run.md#停止理由を種類で読む) に種類で残す |
| マージの方式が GitHub の規則と合わない | マージを送らずに止まる |
| スロットが空かない・メモリが下限を割った | 決めた時間まで待ち、超えたら起動せずに止まる |
| スロットの設定を読めない・`ndf` を打てない・hook が落ちる | AI のテストは包まずに流し、検査の工程のコマンドはスロットを取らずに流す。スロットの仕組みの故障で開発を止めないためである |
| マーカーを置けない・書けない | 警告を 1 行残し、テストは止めない |
| マシンの値が読めない | 測れなかったとして扱い、止めない |
| GitHub の書き込みの制限 | `infra_wait` で、待つ秒を添えて返す |

## 決めたことと理由

- **CI を最後の検査として残し、飛ばさない。** 手元の検査と AI のレビューを減らした分、CI が通らない変更を `main` に入れない
- **結果は種類で返す。** 呼ぶ側が文を読んで判断すると、同じ失敗でも呼ぶたびに違う手を選ぶ
- **テストと AI を同じ数え方で絞る。** 同時に進める Issue の数を増やしても、OOM で全部が落ちない
- **全体テストは、配る単位ごとの 1 つの環境で、本番と同じパッケージを入れて流す。** 根のテストは根の `pyproject.toml` と `uv.lock` の環境（`uv run --frozen --project . --all-extras`）で、NDF のテストはプラグインの根の環境（`uv run --frozen --project plugins/ndf`）で流し、根の pytest は `plugins/ndf` を収集しない。テストはスクリプトを同じプロセスで import するので、環境に無いパッケージがあると落ちるためである。呼ぶ側のテストを uv の環境で流し直す案は、テストが二重に流れるので採らない
