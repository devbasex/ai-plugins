# 並列開発計画: レーンの Pull Request の衝突と遅れを、工程が止まる前にオーガナイザーへ知らせる（#5006）

これまで、レーンの Pull Request がベースブランチと衝突しても、レーンの conductor がマージを試すか工程が `base_conflict` で止まるまで、オーガナイザーには見えなかった。この設計では、計画の耐久ワークフローが 60 秒ごとの読み直しで、Pull Request を開いている実行中のレーンの衝突の状態と遅れのコミット数を GitHub から 1 回の問い合わせでまとめて読み、衝突か 200 コミット以上の遅れを新しい種類のリクエスト（`base_behind`）で知らせ、解けたら閉じる。`ndf lanes status` のレーンの項目にも同じ値を出す。読む方法と閾値の決め方と採らなかった案は「決定の記録」に、GitHub と類似の製品の調査は末尾の「外部の調査」にある。

## 今の姿

何が起きたか・目的・受け入れ条件は要求仕様書（[issue-5006-requirements.md](./issue-5006-requirements.md)。要求の正）にある。この文書は「どう解くか」と「なぜその解き方か」だけを書く。

変えるのは、計画の耐久ワークフローの読み直しと判断、`ndf lanes status` の 3 か所である。太枠が変える箇所、点線が足す箇所である。

```mermaid
graph TD
    O["読み直し<br/>run.py の observe"]:::chg --> V["計画とレーンの<br/>ステートマシン"]
    O --> P["生死の判定<br/>liveness"]
    O -.-> G["GitHub の<br/>Pull Request の状態"]
    O --> D["判断<br/>run_decide.decide"]:::chg
    D --> R["リクエストを開く・閉じる<br/>計画のステートマシン"]
    S["ndf lanes status"]:::chg --> V
    S -.-> G
    classDef chg stroke-width:3px
```

設計に要る今の構造は次のとおりである。

| 点 | 今の構造 | 根拠 |
| --- | --- | --- |
| 読み直しの材料 | 計画とレーンのステートマシン（DB）と、ラッパーの一覧・スプリントの待ち（サブコマンド）。GitHub は読まない | [plugins/ndf/src/ndf/progress/plan/run.py](../plugins/ndf/src/ndf/progress/plan/run.py) の `observe`・`snapshot_of` |
| 知らせの種類 | 起動できなかった（`launch_failed`）・止まった（`lane_stalled`）・止められなかった（`halt_failed`）・一覧の作り直しが済んでいない（`relist_pending`）の 4 つ | [plugins/ndf/src/ndf/progress/plan/run_decide.py](../plugins/ndf/src/ndf/progress/plan/run_decide.py) の 207〜209 行目、`run.py` の `NOTICE_FIELDS` |
| 知らせの開閉の型 | 止まりの知らせは、知らせのキーごとに 1 回だけ開き（`noticed`）、判定を読めた読み直しでそのキーが消えたら閉じる（`Withdraw`） | `run_decide.py` の `_notice_stalls`・`_withdrawable` |
| レーンの Pull Request の番号 | スプリントのステートマシンの文脈の `pr`（工程「Pull Request」が出力に書く） | [plugins/ndf/src/ndf/progress/run_view.py](../plugins/ndf/src/ndf/progress/run_view.py) の `last_pr` |
| GitHub の読み取り | GraphQL のエイリアスで複数の Pull Request を 1 回のクエリにまとめて読む部品がある | [plugins/ndf/src/ndf/adapters/github.py](../plugins/ndf/src/ndf/adapters/github.py) の `GitHub.aliased`・`GitHub.pulls` |

受け入れ条件 10 の前提として、要求仕様書が設計の工程で打つよう求めた既存のテストを確かめた。2026-12-01 に `uv run --frozen --project . --all-extras pytest plugins/ndf/tests/progress -q -n 4 -k "stall or launch"` で 318 件が通った。

## 文脈と制約

- ベースブランチのマージと衝突の解決はしない。レーンのブランチと Pull Request に何も書き込まない（受け入れ条件 8、要求仕様書の「境界」の行わない）
- GitHub への問い合わせは、1 回の読み直しで Pull Request を開いた実行中のレーン 1 本につき 1 回以内にし、読み直しの間隔（60 秒）を延ばさない（非機能の条件）
- 問い合わせの失敗と GitHub の判定がまだ出ていないこと（`UNKNOWN`）で、計画の進行（起動・止まりの判定）を止めない（受け入れ条件 7）
- 層の規則で `progress` は `domains` を読まない。GitHub は既存の `adapters/github.py` を通して読む
- 判断（`run_decide`）は純粋な関数のまま保つ。GitHub の読み取りは読み直しの耐久ステップの中で行い、結果をスナップショットに載せる
- 既存の 4 種類の知らせの条件は変えない（受け入れ条件 10）

## 解き方の全体像

この設計では、読み直しのたびに次の流れでベースブランチとの関係を読み、知らせる。

```mermaid
graph TD
    A["実行中のレーンの<br/>Pull Request の番号を<br/>スプリントの文脈から集める"] --> B["GitHub へ 1 回の<br/>GraphQL で<br/>まとめて読む"]
    B --> C["レーンごとに<br/>衝突・遅れ・該当なし・<br/>読めないを決める"]
    C --> D["知らせを開く<br/>解けたものを閉じる"]
    C --> E["ndf lanes status の<br/>レーンの項目の base"]
```

この設計では、次のように判定して知らせる。

- この設計では、Pull Request が開いていて GitHub の判定が `CONFLICTING` なら「衝突」とする。衝突でなく、遅れが閾値（`contracts/limits/parallel-run.base-behind.json` の 200 コミット）以上なら「遅れ」とする
- 衝突か遅れのレーンには、知らせのキー `base:<レーン>/<Pull Request の番号>/<衝突か遅れ>` でリクエストを 1 回だけ開く。キーが消えた読み直しで閉じる
- 問い合わせが失敗した回と、判定が `UNKNOWN` のレーンでは、開きも閉じもしない
- `ndf lanes status` は、衝突か遅れのレーンの項目にだけ `base`（番号・状態・遅れのコミット数）を載せる

## ドメインモデル

### コンテキスト

| コンテキスト | 何の語が 1 つの意味に決まるか |
| --- | --- |
| 並列開発計画（`ndf-parallel`） | レーン・リクエスト・オーガナイザー・ベースブランチの遅れの知らせ |

GitHub の Pull Request の状態は、外部の系の値を `adapters/github.py` が読み、計画の側の語（衝突・遅れ）へ直して渡す（腐敗防止層）。

### 集約

| 集約 | オーナー（書き換えてよいもの） | 根 | エンティティ | 値オブジェクト |
| --- | --- | --- | --- | --- |
| 計画のステートマシン | 計画の耐久ワークフロー（`run.py` の耐久ステップと `run_decide`） | 計画 | リクエスト | ベースブランチとの関係（Pull Request の番号・衝突か遅れか・遅れのコミット数） |

スプリントのステートマシンは ID で参照し、文脈の `pr` を読むだけで書かない。

### 不変条件

| # | 集約 | 条件 | 破れたときの扱い |
| --- | --- | --- | --- |
| I1 | 計画のステートマシン | 同じ知らせのキー（レーン・Pull Request・衝突か遅れか）のベースブランチの遅れの知らせは、同時に 1 件だけ開いている | 開いている知らせのキーと知らせると決めたキー（`noticed`）にあれば開かない |
| I2 | 計画のステートマシン | 問い合わせが失敗した読み直しと、判定が `UNKNOWN` のレーンでは、ベースブランチの遅れの知らせを開きも閉じもしない | スナップショットの「読めたか」が偽か、そのレーンが読めない側にあれば、開く指示（`Report`）も閉じる指示（`Withdraw`）も作らない |
| I3 | 計画のステートマシン | 読めた読み直しで知らせのキーが無くなった知らせ（解けた・レーンの行が終わった・Pull Request を閉じた）は閉じる | 閉じる指示（`Withdraw`）を作る |

### ドメインイベント

| # | イベント | 発生元 | 受け手 |
| --- | --- | --- | --- |
| E2 | 計画を進める処理が、実行中のレーンの Pull Request の状態を読んだ | 読み直しの耐久ステップ（`run.observe`） | 判断（`run_decide.decide`）・`ndf lanes status` |
| E3 | 衝突か閾値以上の遅れを見つけ、知らせを開いた | 判断（`run_decide.decide`） | オーガナイザー（`ndf lanes wait` が `request_opened` として返す） |
| E6 | 衝突か遅れが解け、知らせを閉じた | 判断（`run_decide.decide`） | オーガナイザー（`ndf lanes status` と開いたリクエストの一覧から消える） |

## 構成要素

| 要素 | 責務 |
| --- | --- |
| GitHub のアダプタ（`adapters/github.py`） | Pull Request の番号の並びを受け、状態・衝突の状態（`mergeable`）・ベースブランチからの遅れのコミット数を、エイリアスをまとめた 1 回の GraphQL（100 件ごと）で読む。失敗は `GitHubError` |
| ベースブランチの遅れの判定（`progress/plan/base_watch.py`。新設） | (1) 実行中のレーンから Pull Request の番号を集める（スプリントの文脈の `pr`。計画と別のリポジトリのレーンと番号の無いレーンは除く） (2) 読んだ値と閾値から、レーンごとに衝突・遅れ・該当なし・読めないを決める（純粋な関数） (3) 知らせのキーを作る |
| 読み直し（`progress/plan/run.py`） | 計画の DB を読む間に番号を集め、接続を閉じてから GitHub を読み、スナップショットへ載せる。開いているベースブランチの遅れの知らせもスナップショットへ載せる |
| 判断（`progress/plan/run_decide.py`） | 新しい種類 `base_behind` の知らせを 1 回だけ開き、読めた読み直しでキーが消えたら閉じる |
| 計画の状態（`progress/plan/__init__.py` の `status_of` と `progress/plan/cli.py`） | `ndf lanes status` のレーンの項目に `base` を載せる |
| 閾値（`contracts/limits/parallel-run.base-behind.json`。新設） | 遅れとみなすコミット数 200 の 1 か所 |

## 入出力のコントラクト

| 項目 | 変わる規約 |
| --- | --- |
| `ndf lanes wait` | `items` に、`payload.body.kind` が `base_behind` の `request_opened` が増える。`body` は `lane`・`kind`・`base`（知らせのキー）・`detail`（例: 「レーン lplace の Pull Request #4998 がベースブランチ main と衝突している（遅れ 312 コミット）。レーンの conductor にベースブランチのマージを促す」）・`pr`（integer）・`state`（`conflicting` か `behind`）・`behind`（integer か null）。今の種類とキーは変わらない |
| `ndf lanes status` | `items` のレーンの要素に `base`（object・任意）が増える。形は `{"pr": integer, "state": "conflicting" か "behind", "behind": integer か null}`。衝突か遅れのレーンにだけ載り、該当なし・読めない・Pull Request の無いレーンには載らない。今のキーは変わらない |
| 失敗の形 | GitHub を読めなくても、どちらのコマンドも失敗にしない（終了コードも変えない）。`ndf lanes status` は `base` を載せないだけである |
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
    W->>GH: 番号の並びを 1 回の GraphQL で読む
    GH-->>W: 状態・衝突の状態・遅れ<br/>（失敗なら読めない）
    W->>D: スナップショット（関係・読めたか・開いた知らせ）
    D->>DB: 新しいキーを開く・消えたキーを閉じる
```

図の「GitHub」は、GitHub のアダプタを通した読み取りである。ベースブランチの遅れの判定（番号を集める・衝突か遅れかを決める）は、耐久ワークフローの中に含めた。閾値（判定が読む値）と `ndf lanes status`（同じ判定を読み直しの外で呼ぶ。「解き方の全体像」の図）は、この図に含めない。

- 番号が 1 つも無い読み直しでは GitHub を読まない
- GitHub の読み取りは止まりの判定（生死の材料の読み取り）の後に置き、失敗しても止まりの判定の結果をスナップショットに残す

## 非機能の実現方式

| 大項目 | 要求の条件 | 実現方式 | 確かめ方 |
| --- | --- | --- | --- |
| 性能・拡張性 | 1 回の読み直しで GitHub へ問い合わせるのは、Pull Request を開いている実行中のレーン 1 本につき 1 回以内にする。計画の読み直しの間隔（60 秒）を延ばさない | すべてのレーンの番号を GraphQL のエイリアスで 1 回のクエリ（100 件ごと。`github.graphql-batch`）にまとめる。遅れはベースブランチの `compare(headRef: "refs/pull/<番号>/head")` で同じクエリの中で読む。番号が無ければ読まない。待ちを足さない | 3 本のレーンの写しを作るテストで、GitHub のテストダブルの呼び出しが 1 回で、番号が 3 つ渡ることを見る |

## 決定の記録

### 決定 1: 問い合わせを 1 回に収めるため、衝突の状態と遅れを 1 つの GraphQL のクエリで読む

- **質問**: Pull Request の衝突の状態と、ベースブランチからの遅れのコミット数を、どの API でどうまとめて読むか
- **選んだ案**: GraphQL で `pullRequest(number: N) { state mergeable baseRefName baseRef { compare(headRef: "refs/pull/N/head") { behindBy } } }` を番号ごとのエイリアスで 1 回のクエリにまとめる。`refs/pull/N/head` を使うので、head のブランチ名を先に知らなくてよい
- 採らなかった案: REST の `GET /pulls/{番号}` と `GET /compare/{base}...{head}` をレーンごとに打つ（1 本につき 2 回になり、非機能の条件を超える）
- 採らなかった案: 遅れを `mergeStateStatus` の `BEHIND` だけで見る（コミット数が分からず、閾値を当てられない。ブランチの保護で「最新であること」を求めないリポジトリでは `BEHIND` にならない）
- 採らなかった案: 手元の git でベースブランチとの差を数える（耐久ワークフローはレーンの worktree の外で動き、fetch が要る。衝突の有無は GitHub の判定を使うと要求仕様書の前提 2 が決めている）
- **代償**: GraphQL の 1 クエリが失敗すると、その読み直しではどのレーンも読めない。次の読み直しで読み直すので、最大 60 秒遅れる
- 作り方: ライブラリやサービスを使う
- 比べた候補: STD1 / STD2 / STD3
- 根拠: Value 2「利用者が払う費用（LLM の token・API の利用料・CI の時間・マシンの資源）が小さい」・Value 9「外部のシステムとの接続はインタフェースの裏にあり、テストで差し替えられる」（MVV バージョン 11）。STD1・STD2

### 決定 2: 同じ状態で知らせを重ねず、解けたら自動で閉じるため、止まりの知らせと同じ開閉の型に新しい種類を 1 つ足す

- **質問**: 衝突と遅れを、既存のどの知らせの形で伝え、いつ閉じるか
- **選んだ案**: 新しい種類 `base_behind` を 1 つ足し、衝突と遅れは中身の `state` で分ける。知らせのキーにレーン・番号・状態を入れ、止まりの知らせと同じく 1 回だけ開き、読めた読み直しでキーが消えたら閉じる。遅れから衝突へ変わったら、遅れの知らせを閉じて衝突の知らせを開く
- 採らなかった案: 衝突と遅れを別の種類にする（オーガナイザーがすることは同じ「レーンにマージを促す」で、手順の表の行と開閉の処理が 2 つずつになる）
- 採らなかった案: 止まりの知らせ（`lane_stalled`）に混ぜる（止まりではなく動いているレーンへの知らせで、止まりの判定の結果と開閉の条件が違う）
- 採らなかった案: オーガナイザーが閉じるまで開いたままにする（解けた後も開いた知らせが残り、本当に対応の要る知らせと見分けにくくなる。受け入れ条件 6）
- **代償**: 遅れの知らせは、ベースブランチのマージで閾値を下回るまで開いたままになる。閾値をまたいで行き来すると開閉が繰り返されうる
- 根拠: Value 3「同じ操作を打ち直しても、結果は 1 回打ったときと変わらない」・Value 11「同じ規則・定数・処理は 1 か所にまとまり、ほかはそこを参照する」（MVV バージョン 11）

### 決定 3: 遅れの知らせが半日に 1 回ほどの頻度になるよう、閾値を 200 コミットにし、NDF の上限値の表の 1 か所に置く

- **質問**: 遅れとみなすコミット数をいくつにし、どこに置くか
- **選んだ案**: 200 コミット。`contracts/limits/parallel-run.base-behind.json` の `commits` に置き、`ndf.progress.plan.base_watch` が読む。プロジェクトの設定では受けない
- 採らなかった案: 10 コミット（類似の製品の例 PRD1 の値。このリポジトリの main は 2026-11-18〜12-01 の 14 日で 8,097 コミット（1 日に約 578）増えており、ほぼすべての Pull Request が 1 時間以内に知らせの対象になる）
- 採らなかった案: プロジェクトの設定（`.ndf/`）で受ける（値を変えたい利用先がまだ無い。上限値の表の 1 か所を直せば変えられる）
- **代償**: 200 コミットは ai-plugins の main の増え方（14 日の平均で約 8 時間分）で決めた値で、コミットの少ないリポジトリでは遅れの知らせがほとんど出ない。衝突の知らせは閾値に依らないので、衝突は見落とさない
- 根拠: Value 3「判断の要らない手順（待ち・集計・検査・記録・整形・起動の組み立て）は仕組みが進める」・Value 9「まだ要らない仕組みは先回りして作らず、後から足せる土台に留める」（MVV バージョン 11）。PRD1

### 決定 4: 計画の進行を止めないため、問い合わせの失敗と `UNKNOWN` を「読めない」として、開きも閉じもしない

- **質問**: GitHub を読めない回と、GitHub が衝突の有無を計算中の回を、どう扱うか
- **選んだ案**: 問い合わせが失敗した回はスナップショットの「読めたか」を偽にし、どのレーンの知らせも開閉しない。判定が `UNKNOWN` のレーンは、そのレーンだけを読めない側に入れて開閉しない。どちらも例外を上げず、起動と止まりの判定は続ける
- 採らなかった案: 読めない回に開いている知らせを閉じる（GitHub の一時的な失敗のたびに知らせが閉じて開き直り、オーガナイザーへ同じ知らせが何度も届く）
- 採らなかった案: `UNKNOWN` を衝突とみなす（要求仕様書の前提 2 が衝突とみなさないと決めている）
- **代償**: GitHub が長く読めない間は、解けた知らせも閉じずに残る
- 根拠: Value 3「同じ操作を打ち直しても、結果は 1 回打ったときと変わらない」・Value 5「人の承認・ほかのレーン・背景の作業・CI を待つ間も待つだけで止まらない」（MVV バージョン 11）

## 影響と危険

- **働く範囲**: 利用先のリポジトリでも働く。並列開発計画を GitHub のリポジトリで流すすべての利用先で、計画の耐久ワークフローと `ndf lanes status` に効く。GitHub の token を読めない環境では、毎回「読めない」になり、知らせは出ない
- **プロジェクトごとに違うもの**: ベースブランチの名前は Pull Request の `baseRefName` から読み、設定と引数を足さない。閾値は NDF の上限値の表の 1 か所（決定 3）
- **当たるモード**: モードに依らない。並列開発計画のレーンで、スプリントの文脈に `pr` があるときだけ働く
- **壊れうる箇所と扱い**:
  - GraphQL の利用量が、計画を流す間 1 分に 1 回増える。GitHub の GraphQL の上限（1 時間に 5,000 ポイント）に対し、1 時間に 60 回程度である
  - 読み直しの耐久ステップに GitHub の読み取りが入る。失敗は例外にせずスナップショットの「読めたか」へ畳むので、耐久ワークフローの回復と再開には影響しない（決定 4）
  - スナップショット（`Snapshot`）に項目を足す。前のバージョンが書いたスナップショットには無いので、空で補って読む（既存の項目と同じ扱い）
  - 同じファイル `run.py`・`run_decide.py`・`plan/__init__.py` を、同じスプリントの #4635・#5009 は触らない

### 代表のリポジトリでの振る舞い

| 代表のリポジトリ | 設定の要点 | 直した後に起きること | この種類で扱えなくなること |
| --- | --- | --- | --- |
| Web サービス | 並列開発計画を GitHub のリポジトリで流す | レーンの Pull Request の衝突と 200 コミット以上の遅れが、オーガナイザーへ知らされる | 無し |
| モバイルアプリ | 同上 | 同上 | 無し |
| 業務文書だけ | 同上。コミットの少ないリポジトリでは遅れの知らせはほとんど出ない | 衝突の知らせだけが出ることが多い | 無し |

### このリポジトリだけの事情

- 無し（閾値の 200 は ai-plugins の main の増え方を材料に決めたが、置く場所は NDF の上限値の表で、ai-plugins の運用の値ではない。決定 3）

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
| 2 | 条件 1 の状態で `status_of` のそのレーンの項目に `base` が番号と `conflicting` で載る | `base` を載せないと落ちる |
| 3 | 衝突でなく遅れが 200 の Pull Request で、知らせと `base` が `behind` と遅れ 200 で出る | 遅れの数を載せないか、比べ方を「より大きい」にすると落ちる |
| 4 | 遅れが 199 のとき、知らせも `base` も出ない | 閾値の比べ方を「以上」から外すと落ちる |
| 5・I1 | 同じスナップショットで読み直しを 2 回回しても、開く指示は 1 回だけである | 知らせると決めたキーを覚えないと落ちる |
| 6・I3 | 衝突の知らせが開いた後、読めた読み直しで衝突でなくなると閉じる指示（`Withdraw`）を返し、`base` も消える。行が終わったレーン・閉じた Pull Request の知らせも閉じる | キーが消えても閉じないと落ちる |
| 7・I2 | 問い合わせが失敗した回は開く指示（`Report`）も閉じる指示（`Withdraw`）も返さず、起動と止まりの知らせは同じ回にこれまでどおり出る。`UNKNOWN` のレーンも開閉しない | 失敗で例外を上げるか、読めない回に閉じると落ちる |
| 8 | GitHub のテストダブルに渡るのは読み取りだけで、アダプタの書き込みの関数を呼ばない | 読み直しの中で書き込みの関数を呼ぶと落ちる |
| 9 | スプリントの文脈に `pr` が無いレーンは番号の並びに入らず、知らせも `base` も出ず、例外にならない | `pr` の無いレーンで番号を引こうとすると落ちる |
| 10 | 既存の `pytest plugins/ndf/tests/progress -k "stall or launch"` の 318 件がそのまま通る | 既存の知らせの開閉を変えると落ちる |
| 非機能 | 3 本のレーンで GitHub のテストダブルの呼び出しが 1 回で、番号が 3 つ渡る。アダプタはクエリのエイリアスを番号ごとに組み、1 回の GraphQL を送る | レーンごとに呼ぶと落ちる |

## 設計の結果

| 課題 | 扱い | 統合先 | 触るファイル |
| --- | --- | --- | --- |
| #5006 | 実装する | — | `plugins/ndf/src/ndf/adapters/github.py`、`plugins/ndf/src/ndf/adapters/github_pulls.py`、`plugins/ndf/src/ndf/progress/plan/base_watch.py`（新設）、`plugins/ndf/src/ndf/progress/plan/run.py`、`plugins/ndf/src/ndf/progress/plan/run_decide.py`、`plugins/ndf/src/ndf/progress/plan/__init__.py`、`plugins/ndf/src/ndf/progress/plan/cli.py`、`plugins/ndf/contracts/limits/parallel-run.base-behind.json`（新設）、`plugins/ndf/contracts/schemas/io/lanes.result.schema.json`、`plugins/ndf/docs/contracts/commands.md`、`plugins/ndf/skills/development-workflow/references/parallel.md`、`plugins/ndf/tests/progress/test_plan_run_base.py`（新設）、`plugins/ndf/tests/adapters/test_github_base_status.py`（新設） |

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
