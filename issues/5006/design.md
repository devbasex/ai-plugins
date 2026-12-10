# 並列開発計画: レーンの Pull Request の衝突と遅れを、工程が止まる前にオーガナイザーへ知らせる（#5006）

これまで、レーンの Pull Request がベースブランチと衝突しても、レーンの conductor がマージを試すか工程が `base_conflict` で止まるまで、オーガナイザーには見えなかった。この設計では、計画の耐久ワークフローが 60 秒ごとの読み直しで、Pull Request を開いている実行中のレーンの衝突の状態と遅れのコミット数を、GitHub からリポジトリごとに 1 回の問い合わせでまとめて読む。衝突か閾値（既定は 200 コミット。プロジェクトの設定で変えられる）以上の遅れを新しい種類のリクエスト（`base_behind`）で知らせ、解けたら閉じる。`ndf lanes status` は、開いているこの知らせから同じ値をレーンの項目に出し、GitHub を自分では読まない。読む方法と閾値の決め方と採らなかった案は「決定の記録」に、GitHub と類似の製品の調査は末尾の「外部の調査」にある。

## 今の姿

何が起きたか・目的・受け入れ条件は要求仕様書（[issue-5006-requirements.md](./issue-5006-requirements.md)。要求の正）にある。この文書は「どう解くか」と「なぜその解き方か」だけを書く。

変えるのは、計画の耐久ワークフローの読み直しと判断、`ndf lanes status` の 3 か所である。太枠が変える箇所、点線が足す箇所である。今は、読み直しも `ndf lanes status` も GitHub を読まない。この設計では、GitHub を読むのは読み直しだけにする。`ndf lanes status` は GitHub を読まず、計画のステートマシンに開いている知らせを読んで、ベースブランチとの関係を出すようにする。

```mermaid
graph TD
    O["読み直し<br/>run.py の observe"]:::chg --> V["計画とレーンの<br/>ステートマシン"]
    O --> P["生死の判定<br/>liveness"]
    O -.-> G["GitHub の<br/>Pull Request の状態"]
    O --> D["判断<br/>run_decide.decide"]:::chg
    D --> R["リクエストを開く・閉じる<br/>計画のステートマシン"]
    S["ndf lanes status"]:::chg --> V
    classDef chg stroke-width:3px
```

設計に要る今の構造は次のとおりである。

| 点 | 今の構造 | 根拠 |
| --- | --- | --- |
| 読み直しの材料 | 計画とレーンのステートマシン（DB）と、ラッパーの一覧・スプリントの待ち（サブコマンド）。GitHub は読まない | [plugins/ndf/src/ndf/progress/plan/run.py](../plugins/ndf/src/ndf/progress/plan/run.py) の `observe`・`snapshot_of` |
| 知らせの種類 | 起動できなかった（`launch_failed`）・止まった（`lane_stalled`）・止められなかった（`halt_failed`）・レーンへ回答を返送できない（`delivery_failed`）・一覧の作り直しが済んでいない（`relist_pending`）の 5 つ。要求仕様書の受け入れ条件 10 が退行しないことを求めるのは、はじめの 3 つである | [plugins/ndf/src/ndf/progress/plan/run_acts.py](../plugins/ndf/src/ndf/progress/plan/run_acts.py) の定数、`run.py` の `NOTICE_FIELDS` |
| 知らせの開閉の型 | 止まりの知らせは、知らせのキーごとに 1 回だけ開き（`noticed`）、判定を読めた読み直しでそのキーが消えたら閉じる（`Withdraw`） | `run_decide.py` の `_notice_stalls`・`_withdrawable` |
| レーンの Pull Request の番号 | スプリントのステートマシンの文脈の `pr`（工程「Pull Request」が出力に書く） | [plugins/ndf/src/ndf/progress/run_view.py](../plugins/ndf/src/ndf/progress/run_view.py) の `last_pr` |
| GitHub の読み取り | GraphQL のエイリアスで複数の Pull Request を 1 回のクエリにまとめて読む部品がある | [plugins/ndf/src/ndf/adapters/github.py](../plugins/ndf/src/ndf/adapters/github.py) の `GitHub.aliased`・`GitHub.pulls` |

受け入れ条件 10 の前提として、要求仕様書が設計の工程で打つよう求めた既存のテストを確かめた。2026-12-01 に `uv run --frozen --project . --all-extras pytest plugins/ndf/tests/progress -q -n 4 -k "stall or launch"` で 318 件が通った。

## 文脈と制約

- ベースブランチのマージと衝突の解決はしない。レーンのブランチと Pull Request に何も書き込まない（受け入れ条件 8、要求仕様書の「境界」の表の「行わない」の行）
- GitHub への問い合わせは、1 回の読み直しで Pull Request を開いた実行中のレーン 1 本につき 1 回以内にし、読み直しの間隔（60 秒）を延ばさない（非機能の条件）。リポジトリごとにまとめるので、問い合わせの回数は Pull Request を開いたレーンのあるリポジトリの数になる
- `ndf lanes status` は GitHub を読まない。打つたびに GitHub の利用量と待ち時間を増やさないためである（決定 5）
- 問い合わせの失敗と GitHub の判定がまだ出ていないこと（`UNKNOWN`）で、計画の進行（起動・止まりの判定）を止めない（受け入れ条件 7）
- 層の規則で `progress` は `domains` を読まない。GitHub は既存の `adapters/github.py` を通して読む
- 判断（`run_decide`）は純粋な関数のまま保つ。GitHub の読み取りは読み直しの耐久ステップの中で行い、結果をスナップショットに載せる
- 既存の 5 種類の知らせの条件は、どれも変えない。受け入れ条件 10 が求めるのは起動できなかった・止まった・止められなかったの 3 種類で、退行の確かめは要求仕様書が指定した `-k "stall or launch"` のテストで行う。`delivery_failed` と `relist_pending` は受け入れ条件の外なので、退行は既存の `plugins/ndf/tests/progress` の全体のテスト（CI）で確かめ、この設計の受け入れ条件の確かめには含めない

## 解き方の全体像

この設計では、読み直しのたびに次の流れでベースブランチとの関係を読み、知らせる。

```mermaid
graph TD
    A["実行中のレーンの<br/>Pull Request の番号を<br/>スプリントの文脈から集める"] --> B["GitHub へ<br/>リポジトリごとに 1 回の<br/>GraphQL で<br/>まとめて読む"]
    B --> C["レーンごとに<br/>衝突・遅れ・該当なし・<br/>読めないを決める"]
    C --> D["知らせを開く<br/>解けたものを閉じる"]
    D --> E["ndf lanes status が<br/>開いている知らせから<br/>レーンの項目の base を出す"]
```

この設計では、次のように判定して知らせる。

- Pull Request が開いていて GitHub の判定が `CONFLICTING` なら「衝突」とする。衝突でなく、遅れが閾値以上なら「遅れ」とする。閾値は、計画のリポジトリのプロジェクトの設定（`.ndf/project.json` の `workflow.base_behind_commits`）があればその値とする。無ければ NDF の上限値の表（`contracts/limits/parallel-run.base-behind.json`）の既定の 200 コミットである（決定 3）。衝突していて遅れも閾値以上なら、衝突の知らせを 1 件だけ開き、本文に遅れのコミット数を添える（要求仕様書の受け入れ条件 5）
- 衝突か遅れのレーンには、知らせのキー `base:<レーン>/<Pull Request の番号>/<衝突か遅れ>` でリクエストを 1 回だけ開く。キーが消えた読み直しで閉じる
- 問い合わせが失敗した回と、判定が `UNKNOWN` のレーンでは、開きも閉じもしない
- `ndf lanes status` は、開いている `base_behind` の知らせを読み、そのレーンの項目にだけ `base`（番号・状態・遅れのコミット数）を載せる。GitHub は読まない。衝突か遅れかの状態は知らせのキーに入っているので、状態が変われば次の読み直しで知らせが閉じて開き直り、表示は最大 60 秒の遅れで追いつく。遅れのコミット数は知らせを開いた時点の値で、知らせが開いている間は更新しない（決定 5）

## ドメインモデル

### コンテキスト

| コンテキスト | 何の語が 1 つの意味に決まるか |
| --- | --- |
| 並列開発計画（`ndf-parallel`） | レーン・リクエスト・オーガナイザー・ベースブランチの遅れの知らせ |

今の `adapters/github.py` は、Pull Request の `state` と `mergeable` を読む部品を持つが、ベースブランチからの遅れのコミット数（`behindBy`）は読まない。この設計では、`adapters/github.py` に関数を足し、GitHub の値（`state`・`mergeable`・`behindBy`）を型の決まった値に詰めて返すようにする。計画の側の語（衝突・遅れ・該当なし・読めない）へ直すのは、新設するベースブランチの遅れの判定（`progress/plan/base_watch.py`）である。この 2 つで外部の系の語を計画の中へ持ち込まない（腐敗防止層）。

### 集約

| 集約 | オーナー（書き換えてよいもの） | 根 | エンティティ | 値オブジェクト |
| --- | --- | --- | --- | --- |
| 計画のステートマシン | 計画の耐久ワークフロー（`run.py` の耐久ステップと `run_decide`） | 計画 | リクエスト | ベースブランチとの関係（Pull Request の番号・衝突か遅れか・遅れのコミット数） |

スプリントのステートマシンは ID で参照し、文脈の `pr` を読むだけで書かない。

### 不変条件

| # | 集約 | 条件 | 破れたときの扱い |
| --- | --- | --- | --- |
| I1 | 計画のステートマシン | 同じ知らせのキー（レーン・Pull Request・衝突か遅れか）のベースブランチの遅れの知らせは、同時に 1 件だけ開いている | 開いている知らせのキーと知らせると決めたキー（`noticed`）にあれば開かない |
| I2 | 計画のステートマシン | 問い合わせが失敗した読み直しと、判定が `UNKNOWN` のレーンでは、ベースブランチの遅れの知らせを開きも閉じもしない | そのレーンのリポジトリの問い合わせが失敗したか、そのレーンが読めない側にあれば、開く指示（`Report`）も閉じる指示（`Withdraw`）も作らない |
| I3 | 計画のステートマシン | 読めた読み直しで知らせのキーが無くなった知らせ（解けた・レーンが実行中のスプリントを終えて実行中でなくなった・Pull Request がマージされたか閉じられた）は閉じる | 閉じる指示（`Withdraw`）を作る |

### ドメインイベント

| # | イベント | 発生元 | 受け手 |
| --- | --- | --- | --- |
| E2 | 計画を進める処理が、実行中のレーンの Pull Request の状態を読んだ | 読み直しの耐久ステップ（`run.observe`） | 判断（`run_decide.decide`） |
| E3 | 衝突か閾値以上の遅れを見つけ、知らせを開いた | 判断（`run_decide.decide`） | オーガナイザー（`ndf lanes wait` が `request_opened` として返す）・`ndf lanes status`（開いた知らせから `base` を出す） |
| E6 | 衝突か遅れが解け、知らせを閉じた | 判断（`run_decide.decide`） | オーガナイザー（`ndf lanes status` と開いたリクエストの一覧から消える） |

## 構成要素

| 要素 | 責務 |
| --- | --- |
| GitHub のアダプタ（`adapters/github.py`・`adapters/github_pulls.py`） | `github.py` に、Pull Request の番号の並びを受け、状態・衝突の状態（`mergeable`）・ベースブランチからの遅れのコミット数を、エイリアスをまとめた 1 回の GraphQL（100 件ごと）で読む関数を足す。失敗は `GitHubError`。1 つのアダプタは 1 つのリポジトリに結び付くので、呼び手はリポジトリごとに呼ぶ。`github_pulls.py` には、番号ごとのエイリアスの選択の文字列（`compare` を含む）と、返りを詰める型を足す。既存の `PULL_FIELDS` と `Pull` は変えない |
| ベースブランチの遅れの判定（`progress/plan/base_watch.py`。新設） | (1) 実行中のレーンから Pull Request の番号を集め、レーンのリポジトリ（`PlanView.lane_repo`。`repo` を定義しないレーンは計画のリポジトリ）ごとに分ける。番号はスプリントの文脈の `pr` で、番号の無いレーンは除く (2) 読んだ値と閾値から、レーンごとに衝突・遅れ・該当なし・読めないを決める（純粋な関数） (3) 知らせのキーを作る (4) 閾値を計画のリポジトリのプロジェクトの設定から 1 つ読み、無ければ上限値の表の既定を使う。別のリポジトリのレーンにも同じ値を当てる |
| 読み直し（`progress/plan/run.py`） | 計画の DB を読む間に番号を集め、接続を閉じてから、リポジトリごとに GitHub を読み、スナップショットへ載せる。あるリポジトリを読めなかったときは、そのリポジトリのレーンだけを読めない側に入れる。開いているベースブランチの遅れの知らせもスナップショットへ載せる |
| 判断（`progress/plan/run_decide.py`） | 新しい種類 `base_behind` の知らせを 1 回だけ開き、読めた読み直しでキーが消えたら閉じる |
| 計画の状態（`progress/plan/status_view.py` の `status_of` と `progress/plan/cli.py`） | `ndf lanes status` のレーンの項目に `base` を載せる。値は、計画のステートマシンに開いている `base_behind` の知らせ（`PlanView.open_requests`）の本文の `pr`・`state`・`behind` から作る。GitHub は読まない |
| 閾値（`contracts/limits/parallel-run.base-behind.json`。新設） | 遅れとみなすコミット数の既定 200 の 1 か所 |
| プロジェクトの設定（`.ndf/project.json` の `workflow.base_behind_commits`） | 遅れとみなすコミット数を、プロジェクトごとに上書きする（1 以上の整数。省ける）。計画のリポジトリの設定だけを読み、計画のすべてのレーンに当てる。形は `contracts/schemas/project-workflow.schema.json` で検査する |

## 入出力のコントラクト

| 項目 | 変わる規約 |
| --- | --- |
| `ndf lanes wait` | `items` に、`payload.body.kind` が `base_behind` の `request_opened` が増える。`body` は `lane`・`kind`・`base_key`（知らせのキー）・`detail`（例: 「レーン lplace の Pull Request #4998 がベースブランチ main と衝突している（遅れ 312 コミット）。レーンの conductor にベースブランチのマージを促す」）・`pr`（integer）・`state`（`conflicting` か `behind`）・`behind`（integer か null。知らせを開いた時点の遅れで、後から更新しない）。知らせのキーの欄は、ほかの知らせ（`launch`・`stall` など種類の名前の欄）と違い `base_key` とする。`ndf lanes status` の `base`（object）と同じ名前で形が違う値を作らないためである。今の種類とキーは変わらない |
| `ndf lanes status` | `items` のレーンの要素に `base`（object・任意）が増える。形は `{"pr": integer, "state": "conflicting" か "behind", "behind": integer か null}`。開いている `base_behind` の知らせがあるレーンにだけ載り、衝突も遅れも無いレーンと Pull Request の無いレーンには載らない。`state` は最大 60 秒古い。`behind` は知らせを開いた時点の遅れのコミット数で、知らせが開いている間は更新しない（遅れが 200 から 400 へ増えても 200 のまま出る）。知らせが閉じると消える。GitHub を読めない間は知らせを開きも閉じもしない（決定 4）ので、開いている知らせの値をそのまま出す。今のキーは変わらない |
| 失敗の形 | GitHub を読めなくても、どちらのコマンドも失敗にしない（終了コードも変えない）。`ndf lanes status` は GitHub を読まないので、GitHub の失敗の影響を受けない |
| 互換性 | 足すだけで、今の読み手（オーガナイザー・スクリプト）は読み方を変えなくてよい |
| 置く場所と検査 | `plugins/ndf/contracts/schemas/io/lanes.result.schema.json` の `items` の要素に `base` を足し、`ndf check --write-spec` で `plugins/ndf/docs/contracts/commands.md` を作り直す。CI の規約の検査が生成の食い違いを落とす |

オーガナイザーが読む手順（[parallel.md](../plugins/ndf/skills/development-workflow/references/parallel.md) の `ndf lanes wait` の知らせの表）に `base_behind` の行を足す。その行には、レーンの conductor へベースブランチのマージを促すことと、マージの後に耐久ワークフローが閉じることを書く。

## 処理の流れ

```mermaid
sequenceDiagram
    participant W as 耐久ワークフロー
    participant DB as ステートマシン
    participant GH as GitHub
    participant D as 判断
    W->>DB: 計画・レーン・スプリントの文脈を読む
    W->>W: 接続を閉じる
    W->>GH: 番号の並びをリポジトリごとに 1 回の GraphQL で読む
    GH-->>W: 状態・衝突の状態・遅れ<br/>（失敗なら読めない）
    W->>D: スナップショット（関係・読めないレーン・開いた知らせ）
    D->>DB: 新しいキーを開く・消えたキーを閉じる
```

図の「GitHub」は、GitHub のアダプタを通した読み取りである。ベースブランチの遅れの判定（番号を集める・衝突か遅れかを決める）は、耐久ワークフローの中に含めた。閾値（判定が読む値）は、この図に含めない。`ndf lanes status` は GitHub も判定も呼ばず、ステートマシンに開いている知らせを読むだけなので、この流れに加わらない。

- 番号が 1 つも無い読み直しでは GitHub を読まない
- GitHub の読み取りは止まりの判定（生死の材料の読み取り）の後に置き、失敗しても止まりの判定の結果をスナップショットに残す

## 非機能の実現方式

| 大項目 | 要求の条件 | 実現方式 | 確かめ方 |
| --- | --- | --- | --- |
| 性能・拡張性 | 1 回の読み直しで GitHub へ問い合わせるのは、Pull Request を開いている実行中のレーン 1 本につき 1 回以内にする。計画の読み直しの間隔（60 秒）を延ばさない | 同じリポジトリのレーンの番号を GraphQL のエイリアスで 1 回のクエリ（100 件ごと。`github.graphql-batch`）にまとめる。問い合わせはリポジトリごとに 1 回で、レーンの数より増えない。`ndf lanes status` は GitHub を読まない。遅れはベースブランチの `compare(headRef: "refs/pull/<番号>/head")` で同じクエリの中で読む。番号が無ければ読まない。待ちを足さない | 同じリポジトリの 3 本のレーンの写しを作るテストで、GitHub のテストダブルの呼び出しが 1 回で、番号が 3 つ渡ることを見る。2 つのリポジトリに分かれたレーンでは呼び出しが 2 回になることを見る |

## 決定の記録

### 決定 1: 問い合わせをリポジトリごとに 1 回に収めるため、衝突の状態と遅れを 1 つの GraphQL のクエリで読む

- **質問**: Pull Request の衝突の状態と、ベースブランチからの遅れのコミット数を、どの API でどうまとめて読むか
- **選んだ案**: リポジトリごとに、GraphQL で `pullRequest(number: N) { state mergeable baseRefName baseRef { compare(headRef: "refs/pull/N/head") { behindBy } } }` を番号ごとのエイリアスで 1 回のクエリにまとめる。`refs/pull/N/head` を使うので、head のブランチ名を先に知らなくてよい
- 採らなかった案: REST の `GET /pulls/{番号}` と `GET /compare/{base}...{head}` をレーンごとに打つ（1 本につき 2 回になり、非機能の条件を超える）
- 採らなかった案: 遅れを `mergeStateStatus` の `BEHIND` だけで見る（コミット数が分からず、閾値を当てられない。ブランチの保護で「最新であること」を求めないリポジトリでは `BEHIND` にならない）
- 採らなかった案: 手元の git でベースブランチとの差を数える（耐久ワークフローはレーンの worktree の外で動き、fetch が要る。衝突の有無は GitHub の判定を使うと要求仕様書の前提 2 が決めている）
- **代償**: GraphQL の 1 クエリが失敗すると、その読み直しではそのリポジトリのどのレーンも読めない。次の読み直しで読み直すので、最大 60 秒遅れる
- 作り方: GitHub の API（GraphQL）を、既存の GitHub のアダプタ（`adapters/github.py`）から呼ぶ。新しいライブラリやサービスは足さない
- 参照した仕様: STD1 / STD2 / STD3（末尾の「外部の調査」の表の行。どれも GitHub の API の仕様で、ライブラリの候補ではない）
- 根拠: Value 2「利用者が払う費用（LLM の token・API の利用料・CI の時間・マシンの資源）が小さい」・Value 9「外部のシステムとの接続はインタフェースの裏にあり、テストで差し替えられる」（MVV バージョン 11）。STD1・STD2

### 決定 2: 同じ状態で知らせを重ねず、解けたら自動で閉じるため、止まりの知らせと同じ開閉の型に新しい種類を 1 つ足す

- **質問**: 衝突と遅れを、既存のどの知らせの形で伝え、いつ閉じるか
- **選んだ案**: 新しい種類 `base_behind` を 1 つ足し、衝突と遅れは中身の `state` で分ける。知らせのキーにレーン・番号・状態を入れ、止まりの知らせと同じく 1 回だけ開き、読めた読み直しでキーが消えたら閉じる。遅れから衝突へ変わったら、遅れの知らせを閉じて衝突の知らせを開く
- 採らなかった案: 衝突と遅れを別の種類にする（オーガナイザーがすることは同じ「レーンにマージを促す」で、手順の表の行と開閉の処理が 2 つずつになる）
- 採らなかった案: 止まりの知らせ（`lane_stalled`）に混ぜる（止まりではなく動いているレーンへの知らせで、止まりの判定の結果と開閉の条件が違う）
- 採らなかった案: オーガナイザーが閉じるまで開いたままにする（解けた後も開いた知らせが残り、本当に対応の要る知らせと見分けにくくなる。受け入れ条件 6）
- **代償**: 遅れの知らせは、ベースブランチのマージで閾値を下回るまで開いたままになる。閾値をまたいで行き来すると開閉が繰り返されうる
- 根拠: Value 3「同じ操作を打ち直しても、結果は 1 回打ったときと変わらない」・Value 11「同じ規則・定数・処理は 1 か所にまとまり、ほかはそこを参照する」（MVV バージョン 11）

### 決定 3: ai-plugins の main で約 8 時間分の遅れで知らせる 200 コミットを既定にし、プロジェクトの設定で変えられるようにする

- **質問**: 遅れとみなすコミット数をいくつにし、どこに置くか
- **選んだ案**: 既定を 200 コミットとし、NDF の上限値の表（`contracts/limits/parallel-run.base-behind.json` の `commits`）の 1 か所に置く。計画のリポジトリのプロジェクトの設定（`.ndf/project.json` の `workflow.base_behind_commits`）があれば、既定より先に当てる。計画と別のリポジトリ（サブリポジトリ）のレーンにも、計画のリポジトリから読んだ同じ値を当てる。NDF のプロジェクトの設定は主リポジトリの `.ndf/` にだけ置き、サブリポジトリには置き場が無い。また、耐久ワークフローはサブリポジトリの作業ディレクトリの外で動くので、その中のファイルを読めないためである。上限値の表の既定をプロジェクトの設定で上書きする形は、`workflow.review_units` と同じである
- 既定の 200 の決め方: このリポジトリの main は 2026-11-18〜12-01 の 14 日で 8,097 コミット（1 日に約 578）増えた。200 コミットは、その増え方で約 8 時間分で、Pull Request を開いてから半日ほどで知らせの対象になる
- 採らなかった案: 10 コミット（類似の製品の例 PRD1 の値。このリポジトリの増え方では、ほぼすべての Pull Request が 1 時間以内に知らせの対象になる）
- 採らなかった案: 上限値の表だけに置き、プロジェクトの設定で受けない（コミットの増え方はリポジトリごとに大きく違う。コミットの少ないリポジトリでは 200 コミットの遅れに達するまで数週間かかり、遅れの知らせが事実上届かない。速く伸びるリポジトリでは、知らせが短い間隔で開き続ける）
- 採らなかった案: 閾値をコミット数でなく時間（ベースブランチから分かれてからの時間など）にする（遅れの大きさは時間よりも入ってきた変更の量で決まり、衝突の起きやすさに近いのはコミット数である。PRD1 もコミット数で判定している）
- **代償**: 設定を書かない利用先では、ai-plugins の増え方で決めた 200 が当たる。主リポジトリとサブリポジトリでコミットの増え方が大きく違っても、閾値は 1 つしか持てない。コミットの少ないリポジトリでは、設定で値を下げるまで遅れの知らせがほとんど出ない。衝突の知らせは閾値に依らないので、衝突は見落とさない
- 根拠: Value 4「テストのコマンド・起点のブランチ・配布の手段・言語・ランタイム・課題の置き場が違っても、設定か引数を渡せば同じ工程が使える」「ai-plugins の流儀を、使う側のプロジェクトに持ち込まない」・Value 11「同じ規則・定数・処理は 1 か所にまとまり、ほかはそこを参照する」（MVV バージョン 11）。PRD1

### 決定 4: 計画の進行を止めないため、問い合わせの失敗と `UNKNOWN` を「読めない」として、開きも閉じもしない

- **質問**: GitHub を読めない回と、GitHub が衝突の有無を計算中の回を、どう扱うか
- **選んだ案**: 問い合わせが失敗した回は、そのリポジトリのレーンをすべて読めない側に入れ、それらのレーンの知らせを開閉しない。判定が `UNKNOWN` のレーンは、そのレーンだけを読めない側に入れて開閉しない。どちらも例外を上げず、起動と止まりの判定は続ける
- 採らなかった案: 読めない回に開いている知らせを閉じる（GitHub の一時的な失敗のたびに知らせが閉じて開き直り、オーガナイザーへ同じ知らせが何度も届く）
- 採らなかった案: `UNKNOWN` を衝突とみなす（要求仕様書の前提 2 が衝突とみなさないと決めている）
- **代償**: GitHub が長く読めない間は、解けた知らせも閉じずに残る
- 根拠: Value 3「同じ操作を打ち直しても、結果は 1 回打ったときと変わらない」・Value 5「人の承認・ほかのレーン・背景の作業・CI を待つ間も待つだけで止まらない」（MVV バージョン 11）

### 決定 5: `ndf lanes status` を打つたびに GitHub の利用量と待ち時間を増やさないため、開いている知らせから `base` を出す

- **質問**: `ndf lanes status` の `base` を、GitHub を読んで作るか、耐久ワークフローが残した値から作るか
- **選んだ案**: 計画のステートマシンに開いている `base_behind` の知らせの本文（`pr`・`state`・`behind`）から作る。GitHub は読まない
- 採らなかった案: `ndf lanes status` から、読み直しと同じ判定を呼んで GitHub を読む（打つたびに GraphQL が 1 回増え、GitHub の往復の分だけ待ち時間が延びる。オーガナイザーが繰り返し打つと、計画の外で利用量が増える。知らせと一覧で判定の時点がずれ、知らせが閉じていないのに一覧から消えることが起きる）
- 採らなかった案: 読み直しのスナップショットを別の置き場に書き、`ndf lanes status` がそれを読む（開いている知らせと同じ事実を 2 か所に持つことになる）
- 採らなかった案: 読み直しのたびに、開いている知らせの本文の `behind` を今の値へ書き換える（開いているリクエストの本文を書き換える処理を、構成要素と判断に新しく足すことになる。オーガナイザーがすることは遅れの数によらず「レーンにマージを促す」で同じなので、今の数を追う必要が無い）
- **代償**: `ndf lanes status` の `base` の `state` は最後の読み直しの時点の値で、最大 60 秒古い。`behind` は知らせを開いた時点の値のままで、知らせが開いている間に遅れが増えても更新されない。今の遅れの数を知りたいときは GitHub の Pull Request の画面で見る。要求仕様書の受け入れ条件 2・6 は「次の読み直し」の時点で一覧に出る・消えることを求め、受け入れ条件 3 は遅れのコミット数が載ることを求めている。どちらも、今の遅れの数を追い続けることまでは求めていないので、この形で満たす
- 根拠: Value 2「利用者が払う費用（LLM の token・API の利用料・CI の時間・マシンの資源）が小さい」・Value 8「データ構造は正規化を既定にし、同じ事実を 2 か所に持たない」（MVV バージョン 11）

## 影響と危険

- **働く範囲**: 利用先のリポジトリでも働く。並列開発計画を GitHub のリポジトリで流すすべての利用先で、計画の耐久ワークフローと `ndf lanes status` に効く。GitHub の token を読めない環境では、毎回「読めない」になり、知らせは出ない
- **プロジェクトごとに違うもの**: ベースブランチの名前は Pull Request の `baseRefName` から読む。遅れの閾値は、プロジェクトの設定（`.ndf/project.json` の `workflow.base_behind_commits`）で変えられ、無ければ NDF の上限値の表の既定 200 を使う（決定 3）。引数は足さない
- **当たるモード**: モードに依らない。並列開発計画のレーンで、スプリントの文脈に `pr` があるときだけ働く
- **壊れうる箇所と扱い**:
  - GraphQL の利用量が、計画を流す間、1 分にリポジトリの数だけ増える。計画が 1 つのリポジトリなら、GitHub の GraphQL の上限（1 時間に 5,000 ポイント）に対し、1 時間に 60 回程度である。`ndf lanes status` は GitHub を読まないので、打つ回数によって利用量も待ち時間も増えない（決定 5）
  - 計画と別のリポジトリ（サブリポジトリ）のレーンも、そのリポジトリへの問い合わせで衝突と遅れを知らせる。そのリポジトリを GitHub の token で読めないときは、そのリポジトリのレーンだけが毎回「読めない」になり、知らせは出ない
  - 読み直しの耐久ステップに GitHub の読み取りが入る。失敗は例外にせず、スナップショットの読めないレーンへ畳むので、耐久ワークフローの回復と再開には影響しない（決定 4）
  - スナップショット（`Snapshot`）に項目を足す。前のバージョンが書いたスナップショットには無いので、空で補って読む（既存の項目と同じ扱い）
  - **移行**: 要らない。確かめた根拠は次の 4 つである
    - リクエストの種類は、リクエストの中身（JSON）の `kind` の値で、表の制約やスキーマの列挙で縛られていない（2026-12-01 に `plugins/ndf/src` と `plugins/ndf/contracts` を `lane_stalled`・`relist_pending` で探し、種類を列挙するスキーマが無いことを確かめた）。新しい種類 `base_behind` は、既存の計画のステートマシンにそのまま書ける
    - 耐久ワークフローのスナップショットは、上の行のとおり、足した項目が無い古い記録を空で補って読む。古い記録では `base_judged` が偽になり、開きも閉じもしない
    - `ndf lanes status` の結果のスキーマと、プロジェクトの設定のスキーマには、任意のキーを足すだけで、今の値はそのまま通る
    - 閾値の既定は新設の上限値の表に置き、今の利用先の `.ndf/project.json` を書き換えなくてよい
  - 同じファイル `run.py`・`run_decide.py`・`status_view.py` は、同じスプリントのほかの 2 件のどちらも触らない。ただし `commands.md` は、#5009 も作り直す。どちらも `ndf check --write-spec` の生成なので、後にマージする側が生成し直せば食い違いは残らない
    - #4635（ https://github.com/devbasex/ai-plugins/issues/4635 ）: 計画の監視が、自分のバックグラウンドの作業を待つ supervisor を終わったと読む不具合の修正
    - #5009（ https://github.com/devbasex/ai-plugins/issues/5009 ）: `ndf progress show` の工程の一覧に失敗の原因を載せる変更

### 代表のリポジトリでの振る舞い

| 代表のリポジトリ | 設定の要点 | 直した後に起きること | この種類で扱えなくなること |
| --- | --- | --- | --- |
| Web サービス | 並列開発計画を GitHub のリポジトリで流す | レーンの Pull Request の衝突と 200 コミット以上の遅れが、オーガナイザーへ知らされる | 無し |
| モバイルアプリ | 同上 | 同上 | 無し |
| 業務文書だけ | 同上。コミットが少なければ、遅れの閾値をプロジェクトの設定で下げる | 衝突の知らせと、設定した閾値での遅れの知らせが出る。設定しなければ、遅れの知らせはほとんど出ない | 無し |

### このリポジトリだけの事情

- 遅れの閾値の既定 200 は、ai-plugins の main の増え方（1 日に約 578 コミット）から決めた値である。ほかのリポジトリでは、プロジェクトの設定で変える（決定 3）

## 用語

| 用語 | 意味 | 用語集への反映 |
| --- | --- | --- |
| ベースブランチの遅れの知らせ | 並列開発計画の実行中のレーンの Pull Request が、ベースブランチと衝突しているか、閾値以上のコミット数遅れていることを、計画の耐久ワークフローがオーガナイザーへ伝えるリクエスト。解けたら同じ耐久ワークフローが閉じる | 追加（`ndf-parallel`。コードは `base_behind`） |
| 遅れ（ベースブランチからの） | ベースブランチにあって Pull Request の head に無いコミットの数（GitHub の比較の `behindBy`） | 追加（`ndf-parallel`） |

## テスト設計

GitHub の読み取りは、テストダブル（番号の並びを受けて決めた値か失敗を返す関数）で置き換える。

| 受け入れ条件・不変条件 | どの振る舞いで縛るか | どう壊したら落ちるべきか |
| --- | --- | --- |
| 1 | 衝突（`CONFLICTING`）の Pull Request を持つ実行中のレーンのスナップショットから、判断が `base_behind` の知らせ（レーン・番号・`conflicting`）を開く指示（`Report`）を返す | 衝突の状態を読まずに遅れだけで決めると落ちる |
| 2 | 条件 1 の知らせが開いた計画で、`status_of` のそのレーンの項目に `base` が番号と `conflicting` で載り、GitHub のテストダブルは呼ばれない | `base` を載せないか、`status_of` から GitHub を読むと落ちる |
| 3 | 衝突でなく遅れが 200 の Pull Request で、知らせと `base` が `behind` と遅れ 200 で出る。計画のリポジトリの設定で閾値を 50 にすると、遅れ 50 で出て、別のリポジトリのレーンにも 50 が当たる。開いた後に遅れが 400 へ増えても、知らせは開き直さず `base` の `behind` は 200 のまま | 遅れの数を載せないか、比べ方を「より大きい」にするか、設定を読まないか、レーンごとに別の設定を読むか、開いた知らせの本文を書き換えると落ちる |
| 4 | 遅れが 199 のとき、知らせも `base` も出ない | 閾値の比べ方を「以上」から外すと落ちる |
| 5・I1 | 同じスナップショットで読み直しを 2 回回しても、開く指示は 1 回だけである | 知らせると決めたキーを覚えないと落ちる |
| 6・I3 | 衝突の知らせが開いた後、読めた読み直しで衝突でなくなると閉じる指示（`Withdraw`）を返し、`base` も消える。実行中のスプリントを終えて実行中でなくなったレーンと、閉じた Pull Request の知らせも閉じる | キーが消えても閉じないと落ちる |
| 7・I2 | 問い合わせが失敗した回は開く指示（`Report`）も閉じる指示（`Withdraw`）も返さず、起動と止まりの知らせは同じ回にこれまでどおり出る。`UNKNOWN` のレーンも開閉しない | 失敗で例外を上げるか、読めない回に閉じると落ちる |
| 8 | GitHub のテストダブルに渡るのは読み取りだけで、アダプタの書き込みの関数を呼ばない | 読み直しの中で書き込みの関数を呼ぶと落ちる |
| 9 | スプリントの文脈に `pr` が無いレーンは番号の並びに入らず、知らせも `base` も出ず、例外にならない | `pr` の無いレーンで番号を引こうとすると落ちる |
| 10 | 既存の `pytest plugins/ndf/tests/progress -k "stall or launch"` の 318 件がそのまま通る | 既存の知らせの開閉を変えると落ちる |
| 非機能 | 同じリポジトリの 3 本のレーンで GitHub のテストダブルの呼び出しが 1 回で、番号が 3 つ渡る。計画と別のリポジトリのレーンを 1 本足すと呼び出しが 2 回になり、そのレーンの衝突も知らせる。アダプタはクエリのエイリアスを番号ごとに組み、1 回の GraphQL を送る | レーンごとに呼ぶか、別のリポジトリのレーンを計画のリポジトリで読むと落ちる |

詳細設計は [issue-5006-design-detail.md](./issue-5006-design-detail.md) にある（新設する関数 13・シグネチャを変える関数 0）。

## 設計の結果

| 課題 | 扱い | 統合先 | 触るファイル |
| --- | --- | --- | --- |
| #5006 | 実装する | — | `plugins/ndf/src/ndf/adapters/github.py`、`plugins/ndf/src/ndf/adapters/github_pulls.py`、`plugins/ndf/src/ndf/progress/plan/base_watch.py`（新設）、`plugins/ndf/src/ndf/progress/plan/run.py`、`plugins/ndf/src/ndf/progress/plan/run_decide.py`、`plugins/ndf/src/ndf/progress/plan/run_acts.py`、`plugins/ndf/src/ndf/progress/plan/run_snapshot.py`、`plugins/ndf/src/ndf/progress/plan/status_view.py`、`plugins/ndf/src/ndf/progress/plan/cli.py`、`plugins/ndf/contracts/limits/parallel-run.base-behind.json`（新設）、`plugins/ndf/contracts/schemas/project-workflow.schema.json`、`plugins/ndf/contracts/schemas/io/lanes.result.schema.json`、`plugins/ndf/docs/contracts/commands.md`、`plugins/ndf/skills/development-workflow/references/parallel.md`、`plugins/ndf/tests/progress/test_plan_run_base.py`（新設）、`plugins/ndf/tests/adapters/test_github_base_status.py`（新設） |

## 外部の調査

| 種類 | 調べるか | 理由 |
| --- | --- | --- |
| 標準・仕様 | 調べる | Pull Request の衝突の状態とブランチの比較は GitHub の API の仕様が決める |
| 主要な製品 | 調べる | Pull Request の遅れと衝突を扱う製品が、閾値と知らせをどう決めているかを比べる |
| ライブラリとサービス | 調べない | GitHub の読み取りは既存のアダプタ（`adapters/github.py`。エイリアスをまとめる GraphQL の部品を持つ）で足り、新しい依存を足さない |

### 標準・仕様

| # | 標準・仕様 | 何を定めているか | 設計への反映 | 出典 |
| --- | --- | --- | --- | --- |
| STD1 | GitHub GraphQL API の `PullRequest.mergeable`（`MergeableState`） | 値は `MERGEABLE`・`CONFLICTING`・`UNKNOWN`。`UNKNOWN` は GitHub が計算を終えていない状態 | 決定 1・決定 4。`CONFLICTING` だけを衝突とする | https://docs.github.com/en/graphql/reference/pulls （2026-12-01） |
| STD2 | GitHub GraphQL API の `Ref.compare(headRef:)` | ref どうしの比較で `aheadBy`・`behindBy`・`status` を返す。`headRef` に `refs/pull/<番号>/head` を渡せる | 決定 1。`baseRef.compare(headRef: "refs/pull/N/head").behindBy` が遅れ | `gh api graphql` で #5071 を読み、REST の `compare/main...<head>` の `ahead_by`・`behind_by` と一致することを確かめた（2026-12-01） |
| STD3 | GitHub GraphQL API の `PullRequest.mergeStateStatus` | `BEHIND`・`BLOCKED`・`CLEAN`・`DIRTY` など。遅れのコミット数は持たない | 決定 1 で遅れの判定に使わない理由 | https://docs.github.com/en/graphql/reference/pulls （2026-12-01） |

### 主要な製品

| # | 製品 | どう解いているか | 設計への反映 | 出典 |
| --- | --- | --- | --- | --- |
| PRD1 | Mergify | 規則の条件 `#commits-behind>=10` のように、遅れのコミット数で rebase や更新を起動する。衝突の Pull Request は rebase しない | 遅れをコミット数の閾値で判定する形を採る（決定 3）。閾値の値はこのリポジトリの実測で決める | https://docs.mergify.com/workflow/rebase （2026-12-01） |
| PRD2 | Renovate | `rebaseWhen` が `behind-base-branch` ならベースブランチより遅れた Pull Request を作り直し、既定では衝突したものを作り直す | 自動のマージは要求仕様書の「行わない」に当たるので採らず、知らせるだけにする | https://docs.renovatebot.com/updating-rebasing/ （2026-12-01） |
| PRD3 | GitHub（ブランチを最新に保つ） | Pull Request の画面でベースブランチの取り込みを促し、ブランチの保護でマージ前に最新であることを求められる | 衝突と遅れを知らせ、取り込みはレーンの conductor の仕事のままにする | https://docs.github.com/en/pull-requests/how-tos/create-pull-requests/keeping-your-pull-request-in-sync-with-the-base-branch （2026-12-01） |

### 確かめられなかったこと

| 対象 | 試した手段 | 結果と理由 |
| --- | --- | --- |
| `Ref.compare` の公式の文書の記述 | 検索の語「GitHub GraphQL PullRequest mergeable MergeableState UNKNOWN Ref compare behindBy」 | 検索の結果に `Ref.compare` の頁が出なかった。振る舞いは `gh api graphql` で実際に確かめた（STD2） |

調べた量: 候補 6 件・取得の試み 7 回。
