# 並列開発計画: DB が混んでも待ちと耐久ワークフローが止まらず、失敗の記録から NDF のコマンドで続けられる（#5550）

これまで、読むだけのコマンドもステートマシンの DB の書き込みの排他を取って混雑を生み、耐久ワークフローは 1 回の混雑（`StoreBusy`）で失敗（`ERROR`）を記録すると、起動し直すたびに同じ例外を返して計画を止めていた。この設計では、読むだけのコマンドを既存の排他を取らない読み取り（`store.read_within`）へ移し、計画の耐久ステップのうち繰り返しても結果が変わらないものを、`StoreBusy` に限ってステップの中でリトライさせる。失敗が記録されたら DBOS の `fork_workflow` で失敗したステップから次の番号の ID へ流し直し、混雑による失敗は見守りプロセスが自動で、コードの例外はオーガナイザーが原因を直した後に 1 回打つ `ndf lanes start --resume` で続ける。採らなかった案は「決定の記録」に、DBOS と主要な製品の調べは末尾の「外部の調査」にある。

省いた文書: スプリント実行計画（Issue のまとまり 1）

## 今の姿

何が起きたか・目的・受け入れ条件は要求仕様書（[requirements.md](./requirements.md)）にある。この文書は「どう解くか」と「なぜその解き方か」だけを書く。

要求仕様書は 2 つの根本原因を 1 本で扱う。混雑（根本原因 1）が `StoreBusy` を生み、その `StoreBusy` が失敗の記録（根本原因 2）として残って計画を止める、という 1 つの出来事の前半と後半だからである。下の図の太枠が、この設計で変える箇所である。

```mermaid
graph TD
    O["オーガナイザー・レーン<br/>ndf lanes wait / status<br/>ndf progress wait"]:::chg
    K["見守りプロセス<br/>ndf lanes keep"]:::chg
    R["耐久ワークフローの起動<br/>ndf lanes run（advance）"]:::chg
    S["計画の耐久ステップ<br/>launch_lane など 15 個"]:::chg
    DB[("ステートマシンの DB<br/>progress.sqlite")]
    REC[("耐久ワークフローの記録<br/>dbos/＜キー＞.sqlite")]
    O -->|"読むだけでも BEGIN IMMEDIATE"| DB
    K -->|"子を起動し、落ちたら起動し直す"| R
    R -->|"ERROR なら記録した例外を返すだけ"| REC
    R --> S
    S -->|"BEGIN IMMEDIATE・30 秒で StoreBusy"| DB
    classDef chg stroke-width:3px
```

設計に必要な今の構造は次のとおりである（2026-12-10 の main、NDF 11.3.12）。

| 箇所 | これまでの振る舞い | 確かめた手段 |
| --- | --- | --- |
| DB を開くとき（`store.open_store`） | 表のバージョンを読むだけの `_read_version` が、SQLAlchemy の暗黙のトランザクションで `BEGIN IMMEDIATE` を打っていた。どのコマンドも、開くだけで書き込みの排他の列に並んでいた | SQLite の実行の記録（`set_trace_callback`）で、`open_store` と `transaction` がそれぞれ `BEGIN IMMEDIATE` を 1 回打つことを確かめた（2026-12-10） |
| 読むだけのコマンド | `ndf lanes wait`（`plan/cli.py` の `_cmd_wait`）・`ndf lanes status`（`_cmd_status`）・その後の見守りプロセスの確かめ（`_ensure_keeper`）と、`ndf progress wait`（`progress/run.py` の `wait`・`run_view.peek_phase`）が、`store.transaction`（`BEGIN IMMEDIATE`）で読んでいた | コードを読んだ |
| 排他を取らない読み取り（`store.read_within`） | 既にあった。実行オプション `READ_ONLY` を付けた接続で `BEGIN` を打ち、渡された期限（`deadline`）に届けば `StoreBusy` を投げる。`progress/recover.py`（期限は `progress.recover-read` の 2 秒）と `lane/machine.py` が使っていた | コードを読んだ |
| 外へ副作用を持つ耐久ステップ | `launch_lane` は DB を読み終えてから、レーンの AI セッションを動かすプロセス（ラッパー）を起動していた。起動の後は DB へ書かず、ファイル `run.log` へ 1 行書くだけだった。`deliver` は回答をレーンへ送った後に、別のトランザクションで送った記録（`answer_delivered`）を書いていた。リリースの 4 ステップは、git・GitHub の操作と DB の書き込みを交互に行っていた | コードを読んだ |
| 計画のリクエストと知らせ | 計画のステートマシンは、人やオーガナイザーへの知らせと質問を「リクエスト」として持っていた。イベント `request_opened` で開き、`request_closed` で閉じる。見守りプロセスの知らせ `run_down` もリクエストの 1 つで、`ndf lanes start` が閉じていた。計画が動いている間に `start` を打っても、イベントは知らせを閉じるものしか書かなかった | `plan/__init__.py` の `start` と `gave_up_down` を読んだ |
| 待ちの中の混雑 | 待ちの途中の読み直しが `StoreBusy` を受けると、待ちごと終了コード 75 で終わっていた | コードを読んだ |
| 計画の耐久ステップ | `durable.step` はリトライの設定を持たず、1 回の `StoreBusy` で耐久ワークフロー全体が `ERROR` で終わっていた | コードを読んだ |
| 起動の側（`plan/run.py` の `advance`） | 記録が `ERROR` のときも `durable.result` を呼び、記録した例外を返すだけだった。冒頭の計画の読みも `BEGIN IMMEDIATE` だった | コードを読んだ |
| DBOS の再開（`resume_workflow`） | 状態が `SUCCESS`・`ERROR` の記録を書き換えない。#5159 で記録が変わらなかったのはこのためである | DBOS 3.4.0 の `_sys_db.resume_workflows` の条件（`status.notin_([SUCCESS, ERROR])`）を読んだ |
| 見守りプロセスの知らせ（`run_down`） | 中身は `kind`・`gave_up`・`reason`・`log` の 4 つで、`reason` は「終了コード 75（要約）」の文だけだった。混雑と失敗の記録を見分けられなかった | `plan/keep.py` の `_hand_give_up` を読んだ |

## 文脈と制約

- 計画の状態を変えるコマンドは、これまでどおり書き込みの排他（`BEGIN IMMEDIATE`）の中で読み書きする（要求の前提 2）。`ndf progress next`・`ndf lanes answer` などが当たる
- ステートマシンの DB は SQLite（WAL）のまま使う。PostgreSQL の URL で動く経路の振る舞いも変えない
- これまでどおり、DBOS を import するのは `core/durable.py` だけにし、`core` の層は `progress` の層の型（`StoreBusy`）を import しない
- 耐久ワークフローの記録の表（DBOS の内部の表）を NDF が直接書き換えない。DBOS のバージョンで表が変わるためである（3.4.0 で結果が `workflow_output` の表へ移った）
- DBOS のバージョンは、2026-12-10 の main で次のとおりである。プラグインは 3.4.0（`plugins/ndf/pyproject.toml`）、リポジトリの根のテスト環境は 3.1.0（`pyproject.toml`）。この設計はバージョンを変えない。どちらにも `fork_workflow`・`list_workflow_steps`・ステップの `should_retry` がある
- 公開インタフェースは項目を足すだけにし、読むだけのコマンドの引数と結果の形は変えない
- DB の混雑は、時間で区切った負荷試験で確かめない（ https://github.com/devbasex/ai-plugins/issues/3436 ）。排他を持つ接続と、決まった回数の `StoreBusy` をテストの中で作る

## 解き方の全体像

```mermaid
graph TD
    O["読むだけのコマンド"] -->|"BEGIN（排他を取らない）<br/>混雑は待ちの中で読み直す"| DB[("ステートマシンの DB")]
    S["計画の耐久ステップ"] -->|"StoreBusy に限り<br/>ステップの中でリトライ"| DB
    R["advance"] -->|"ERROR を見たら"| J{"記録の例外"}
    J -->|"一時的な失敗"| F["失敗したステップから<br/>次の番号の ID へ fork"]
    J -->|"コードの例外・ERROR の後に<br/>start が打たれた"| F
    J -->|"コードの例外・start がまだ"| N["workflow_failed で終わる<br/>→ 見守りプロセスがすぐ知らせる"]
```

この設計では、実装を終えた後に次の姿になる。

- 読むだけのコマンドと DB を開くときの表のバージョンの読みが、書き込みの排他を取らない読み取り（`BEGIN`）になる。書き込む処理が排他を取り合う相手は、状態を変える処理だけになる
- 待ちのコマンドは、待ちの上限の秒の中で受けた `StoreBusy` を、次の読み直しで吸収する
- 計画の耐久ステップのうち、繰り返しても結果が変わらないものは、`StoreBusy` を受けると DBOS のステップのリトライで同じステップを流し直す。回答の返送は、送った後の書き込みの混雑を例外にせず、別の DB だけのステップで書き直すことで、リトライしても送り直さない形にする。確かめられないリリースのステップにはリトライを付けない。コードの例外はリトライしない
- `ndf lanes start` は、計画が動いている間に打っても、打ったことを計画のイベントに残す。コードの例外の記録は、その記録より後に `start` が打たれていれば流し直す
- `advance` は失敗の記録を見ると、記録を書き換えずに、失敗したステップから次の番号の ID の実行を作る（DBOS の `fork_workflow`）。前に済んだステップは流れ直さない
- 見守りプロセスの知らせ（`run_down`）は、原因（混雑・失敗の記録・そのほか）と、失敗の記録ならステップ・例外・続けるコマンドを載せる

## ドメインモデル

### コンテキスト

| コンテキスト | 何の語が 1 つの意味に決まるか |
| --- | --- |
| 並列開発計画（`ndf-parallel`） | 計画・レーン・見守りプロセス・知らせ（`run_down`）・一時的な失敗 |
| 耐久ワークフロー（`ndf-durable`） | 耐久ワークフロー・耐久ステップ・ステートマシンの DB・実行の記録 |

関係は顧客 / 供給者である。耐久ワークフローの層（`core/durable.py`）が供給者で、並列開発計画の求め（止まりの種類を指定したリトライ・失敗の記録の読み・失敗したステップからの流し直し）を受けて関数を足す。並列開発計画は DBOS の型を直接読まない。

止まりの種類とは、NDF が止まりの原因に付ける名前（`store_busy` など）である。コマンドの結果 JSON では `cause.kind` に入り、NDF の例外では属性 `kind` に入る。種類ごとの終了コードと戻し先は、`plugins/ndf/contracts/causes/` の表（種類ごとに 1 ファイル）にある。

### 集約

| 集約 | オーナー（書き換えてよいもの） | 根 | エンティティ | 値オブジェクト |
| --- | --- | --- | --- | --- |
| 耐久ワークフローの実行の記録 | DBOS（NDF は `core/durable.py` を通して作る・読むだけで、行を書き換えない） | 実行（ワークフローの ID） | 耐久ステップの記録（`function_id`） | 記録した結果・記録した例外 |
| 計画のステートマシン | 計画のコマンドと耐久ワークフローと見守りプロセスが、決まった書き込み元（`actor`）としてイベントを追記する。この設計で変えるのは 2 つである。知らせ `run_down` の中身（書き込み元は見守りプロセス、閉じるのは `start` を打ったオーガナイザー）と、`start` を打ったことを残すイベント `plan_resumed`（書き込み元はオーガナイザー）である | 計画 | リクエスト | 知らせの中身（原因・失敗の要約・続けるコマンド） |

### 不変条件

| # | 集約 | 条件 | 破れたときの扱い |
| --- | --- | --- | --- |
| I1 | 耐久ワークフローの実行の記録 | 終わった実行（`SUCCESS`・`ERROR`）の記録は書き換えない。続けるときは新しい ID の実行を作る | `core/durable.py` は記録を書き換える関数を持たない。書き換えが起きればテストが元の記録の状態で落とす |
| I2 | 耐久ワークフローの実行の記録 | 1 つの失敗の記録から作る続きの実行は 1 本だけである | 次の番号の ID の実行が既にあれば fork せず、その実行を待つ |
| I3 | 耐久ワークフローの実行の記録 | 続きの実行では、失敗したステップより前に済んだステップは流れない | fork の起点を、失敗したステップの `function_id` にする（前のステップは記録をそのまま使う） |
| I4 | 計画のステートマシン | 一時的でない失敗（コードの例外）の記録は、その記録より後にオーガナイザーが `ndf lanes start` を打つ（イベント `plan_resumed` が残る）まで流し直さない | `advance` は止まりの種類 `workflow_failed` で終わり、見守りプロセスが知らせを開く |
| I5 | 計画のステートマシン | 計画の状態を変える書き込みは、書き込みの排他の中で読み書きする | 状態を変えるコマンドの経路は `store.transaction` のまま変えない |
| I6 | 耐久ワークフローの実行の記録 | `StoreBusy` のリトライを付けた耐久ステップは、外の操作（レーンの起動・回答の送信）を終えた後に、`StoreBusy` をステップの外へ出さない。外の操作の後の書き込みが混雑したら、結果として返し、次の DB だけの耐久ステップで書き直す | リトライを付けるステップを決定 3 の表に限る。外の操作の後に `StoreBusy` を起こしたテストで、外の操作が 1 回だけ呼ばれることを見る |

### ドメインイベント

要求仕様の番号を引き継ぐ。

| # | イベント | 発生元 | 受け手 |
| --- | --- | --- | --- |
| E1 | 読むだけのコマンドが状態を読んだ | オーガナイザー・レーンが打つ読むだけのコマンド | 打った本人（結果 JSON） |
| E2 | 待ちの読み直しが `store_busy` を受けた | 待ちのコマンド（`ndf lanes wait`・`ndf progress wait`） | 同じ待ちの次の読み直し |
| E3 | 耐久ステップが `StoreBusy` を受けた | 計画の耐久ステップ | DBOS のステップのリトライ |
| E4 | 耐久ワークフローが `ERROR` で記録された | DBOS（リトライの上限を超えた・コードの例外） | 次に起動した `advance` |
| E5 | 見守りプロセスが耐久ワークフローを起動し直した | 見守りプロセス | `advance` |
| E6 | 見守りプロセスが起動し直しをやめ、知らせを書いた | 見守りプロセス | オーガナイザー（`ndf lanes wait` の知らせ） |
| E7 | 失敗したステップが再び流れ、計画が続いた | `advance`（fork） | DBOS（次の番号の ID の実行） |
| E8 | オーガナイザーが `start` を打ち、再開を求めたことが残った（`plan_resumed`） | `ndf lanes start`（`--resume` を含む） | 次に起動した `advance`（コードの例外の記録を流し直してよいかの判定） |

## 構成要素

| 要素 | 責務 |
| --- | --- |
| DB を開く処理（`progress/store.py`） | 表のバージョンの読み（`_read_version`）に実行オプション `READ_ONLY` を付け、排他を取らない読み取りにする。読むだけの処理の入口として `read(store, body)` を足す。SQLite なら既存の `read_within` を、PostgreSQL なら今の `transaction` を呼ぶだけで、読み取りの実装は新しく作らない（決定 1） |
| 計画のコマンド（`progress/plan/cli.py`） | `wait`・`status` と、その後の見守りプロセスの確かめの読みを `read_within` へ移す。止まりの種類 `workflow_failed` を結果へ変える（決定 1・6） |
| 計画の始め方（`progress/plan/__init__.py`） | `start` が、計画が動いている間に打たれても、イベント `plan_resumed` を書く（決定 5） |
| 計画のイベントの種類の表（`contracts/workflow/progress.json`） | `plan_resumed`（書き込み元はオーガナイザー）を足す（決定 5） |
| 計画の待ち（`progress/plan/wait.py`） | 待ちの上限の秒の中で受けた `StoreBusy` を吸収し、次の読み直しで続ける（決定 2） |
| ステートマシンの待ち（`progress/run.py`・`progress/run_view.py`） | `ndf progress wait` の読みを `read_within` へ移し、上限の秒の中の `StoreBusy` を吸収する（決定 1・2） |
| 耐久の層（`core/durable.py`） | 止まりの種類を指定してリトライする耐久ステップの付け方、実行の失敗の読み（失敗したステップの `function_id`・名前・例外）、次の ID への fork を持つ（決定 3・4） |
| 計画の耐久ワークフロー（`progress/plan/run.py`・`progress/plan/run_assemble.py`） | 決定 3 の表の 12 個の耐久ステップを `StoreBusy` でリトライする付け方にする。`deliver` は送った後の書き込みの `StoreBusy` を結果として返し、そのときだけ新しい DB だけのステップ `record_delivery` で書き直す。`advance` が失敗の記録を見分けて fork するか `workflow_failed` で終わる。今回の実行がリトライを使い切った例外も同じ判定で結果へ変える。冒頭の読みを `read_within` にする（決定 1・3・4・5） |
| 見守りプロセス（`progress/plan/keep.py`・`progress/plan/keep_decide.py`） | 子の結果の止まりの種類と失敗の要約を読み、知らせ `run_down` に原因と続けるコマンドを足す。失敗の記録ではすぐ起動し直しをやめる（決定 6・7） |
| 止まりの種類の表（`contracts/causes/workflow_failed.json`） | 「耐久ワークフローの記録がコードの例外で終わっている」を新しい種類として持つ（決定 6） |
| リトライの値（`contracts/limits/cause.store-busy.json`） | 値（3 回・30 秒・2 倍・頭打ち 120 秒）は変えない。読み手の一覧 `read_by` に、耐久ステップのリトライで読む `ndf.core.durable` を足す（決定 3） |
| オーガナイザーの手順書（`skills/development-workflow/references/parallel.md`） | 知らせ `run_down` の表の行に、原因ごとの対応を書く（決定 6） |

構成要素どうしの関係は「解き方の全体像」の図と「処理の流れ」の図にある。止まりの種類の表・リトライの値・オーガナイザーの手順書は、コードと人が読む設定と文書で、呼び出しの順序を持たないので図に含めない。

## 入出力のコントラクト

この設計が触れる約束は次の 4 つである。どれも結果 JSON の項目と DB のリクエスト・イベントの中身で、仕様記述のファイルは持たない。

| 名前 | 入力 | 出力（成功 / 失敗） | 失敗の形 | 互換性 |
| --- | --- | --- | --- | --- |
| 知らせ `run_down`（計画のリクエストの中身） | 見守りプロセスが起動し直しをやめたとき | 今の `kind`・`gave_up`・`reason`・`log` に、`cause`（`store_busy` / `workflow_failed` / `other`）を足す。`cause` が `workflow_failed` なら `workflow`（失敗した実行の ID）・`step`（ステップの名前）・`error`（下の「失敗の要約に載せてよいもの」）・`command`（`ndf lanes start --resume <計画>`）も足す | — | 項目を足すだけ。今の項目の意味は変えない。古い知らせ（`cause` が無い）は「そのほか」として読む |
| `ndf lanes run <計画>` の結果 | 記録か今回の実行が、コードの例外の `ERROR` で終わり、その記録より後に `start` が打たれていない | 止まり（`status: stopped`）、`cause.kind: workflow_failed`、`metrics.failure` に `workflow`・`step`・`error`・`failed_at`（失敗の記録の時刻。見守りプロセスが `plan_resumed` と比べる。決定 7） | 終了コード 1（止まりの種類の表の `failed`）。これまでは記録した例外の型で決まっていた（`StoreBusy` なら 75） | 呼ぶのは見守りプロセスだけである |
| 同上 | 今回の実行（新しく始めた実行か fork した実行）で、リトライを使い切った例外が一時的な失敗だけだった | 止まり、`cause.kind: store_busy`（終了コード 75）。汎用の例外として返さない | — | 見守りプロセスは、これまでどおり間隔を広げて起動し直し、上限に達したら `cause: store_busy` の知らせを開く |
| 計画のイベント `plan_resumed` | `ndf lanes start` が既存の計画を始めるか再開する | 計画のイベントを 1 件追記する（中身は無く、時刻だけを使う） | — | イベントの種類を足すだけ |
| 読むだけのコマンド（`ndf lanes wait`・`ndf lanes status`・`ndf progress wait`） | 変えない | 変えない | 待ちの上限の秒を過ぎた後の読みが `StoreBusy` なら、これまでどおり `store_busy`（終了コード 75） | 変わらない |

### 失敗の要約に載せてよいもの

知らせ `run_down` と結果 JSON の `metrics.failure` は、計画の DB に残り、オーガナイザーとほかのレーンが読む。例外の本文には、コマンドの出力に含まれていた資格情報（トークン・URL のパスワード）や利用者のデータが入りうる。そのため、`error` には次の 2 つだけを載せ、例外の本文（`str(exc)`）は載せない。

| 項目 | 載せる値 |
| --- | --- |
| `error.type` | 例外のクラスの名前（例 `AttributeError`・`StoreBusy`） |
| `error.summary` | 例外が NDF の止まりの種類（属性 `kind`）を持てば、`contracts/causes/` のその種類の要約（固定の文）。持たなければ「例外の本文は記録 `log` にある」の固定の文 |

例外の本文は、これまでどおり子の出力として、計画の記録の保存先の `run.log`（知らせの `log` が指すファイル）にだけ残る。`step` はステップの関数名、`workflow` は実行の ID で、どちらも NDF が決めた値である。

`error` だけを絞っても、本文は別の経路で知らせに入りうる。これまで、見守りプロセスは子の結果 JSON の `summary` を読み（`keep._read_outcome`）、「終了コード 75（`summary`）」の形で知らせの `reason` とリクエストの理由へ写していた。そこで、`advance` が `workflow_failed` と `store_busy` の結果を返すときは、結果 JSON の `summary` も次の決まった文だけから作る。結果 JSON のほかの項目にも例外の本文を入れない。

| 結果 | `summary` |
| --- | --- |
| `workflow_failed` | 「耐久ワークフローの記録がコードの例外で終わっている」の固定の文に、ステップの名前と `error.type` を足した文 |
| `store_busy`（今回の実行がリトライを使い切った・前の記録を読む前の読みが混雑した） | `contracts/causes/store_busy.json` の要約（固定の文） |

見守りプロセスは、これまでどおり `summary` を `reason` へ写す。`summary` が決まった文だけになるので、知らせとリクエストの理由にも本文は入らない。

## 処理の流れ

この設計で、見守りプロセスが耐久ワークフローを起動したときの `advance` の流れを示す。`k` は実行の ID の番号（`workflow_id(plan, k)`）を指す。

```mermaid
sequenceDiagram
    participant K as 見守りプロセス
    participant A as advance（子）
    participant D as 耐久の層・DBOS
    K->>A: ndf lanes run <計画>
    A->>D: 実行 k の状態
    alt 記録が無い
        A->>D: 実行 k を始め、終わりまで待つ
    else ERROR・実行 k+1 が既にある
        A->>A: k を 1 つ進めて読み直す（I2）
    else ERROR・一時的な失敗か、ERROR の後に start が打たれた
        A->>D: 失敗したステップから k+1 へ fork
        D-->>A: 実行 k+1 の結果（前のステップは流れない）
    else ERROR・コードの例外で、ERROR の後に start が無い
        A-->>K: workflow_failed（ステップ・例外の型）
        K->>K: すぐ起動し直しをやめ、run_down を開く
    end
    A-->>K: 計画の終わりの語・止まり
    K->>K: 混雑の止まりは間隔を広げて起動し直す（5 回で run_down）
```

この設計では、次の 2 つの条件がそろうものを「一時的な失敗」とする。

1. 失敗したステップが、決定 3 の表でリトライを付けたステップである
2. 記録した例外が `StoreBusy` であるか、リトライの上限超え（`DBOSMaxStepRetriesExceeded`）が持つ例外の並びがすべて `StoreBusy` である

11.3.x が残した `launch_lane`・`order_overlap` の `StoreBusy` の記録も、この判定で一時的な失敗になる。混雑が解けていれば、最初の起動し直しで続く。リトライを付けないリリースのステップが `StoreBusy` で終わった記録は、一時的な失敗に数えず、コードの例外と同じく人へ戻す（決定 3）。

`deliver` だけは、記録した例外の形も見る。一時的な失敗に数えるのは、例外が `DBOSMaxStepRetriesExceeded` のときだけである。例外がそのままの `StoreBusy` なら、一時的な失敗に数えず人へ戻す。理由は次のとおりである。

- この設計の版の `deliver` はリトライを付けるので、混雑で終わった記録は必ず `DBOSMaxStepRetriesExceeded` になる。外へ出る `StoreBusy` は送る前の読みのものだけなので、まだ送っていない
- 11.3.x までの `deliver` はリトライを持たないので、そのままの `StoreBusy` が記録に残る。その `StoreBusy` が送る前の読みのものか、送った後の `answer_delivered` の書き込みのものかは、記録からは分からない。送った後のものを流し直すと、回答を送り直し、質問が閉じていれば動いているレーンを起動し直す

人へ戻した `deliver` の記録は、次の手順で続ける。知らせ `run_down` には、`step` に `deliver` と、対象のリクエストを載せ、`command` にこの手順を載せる。

1. オーガナイザーは、レーンが回答を受け取ったかを確かめる。確かめる材料は、`ndf lanes status` のレーンの状態（回答の後に作業が進んでいるか）と、レーンの画面である
2. 受け取っていれば、既存の `ndf lanes request close <計画> <リクエスト> --reason <理由>` でリクエストを閉じる。流し直した `deliver` は、閉じたリクエストを見て何も送らずに終わる（今の `deliver` の `stale` の扱い）
3. `ndf lanes start --resume <計画>` を打つ。`plan_resumed` が残るので、次の起動で fork される

`advance` は、同じ判定を 2 か所で使う。1 つは前の実行の記録を読むときである。もう 1 つは、今回の実行（新しく始めた実行か fork した実行）が例外で終わったときである。今回の実行が一時的な失敗で終わったら、`advance` は止まりの種類 `store_busy`（終了コード 75）の結果を返して子を終える。見守りプロセスは、これまでどおり間隔を広げて起動し直す。次の子は、その記録を一時的な失敗として fork する。起動し直しの上限（5 回）に達したら、見守りプロセスは `cause: store_busy` の知らせを開く。今回の実行がコードの例外で終わったら、記録を読んだときと同じく `workflow_failed` を返す。

この設計では、実行のステップの記録のうち `function_id` が最も大きいものを、失敗したステップとして扱う。DBOS は最初の失敗で実行を終えるためである。最後のステップに例外が無い（ステップの外で例外が起きた）ときは、最後の `function_id` の次から fork する。

## 非機能の実現方式

| 大項目 | 要求の条件 | 実現方式 | 確かめ方 |
| --- | --- | --- | --- |
| 可用性 | DB の一時的な混雑だけでは、並列開発計画の耐久ワークフローが `ERROR` で終わらない（条件 6）。`ERROR` で終わっても、混雑が原因なら人の操作なしに続く（条件 7） | 繰り返しても結果が変わらない計画の耐久ステップに、`StoreBusy` に限るリトライを付ける。リトライの上限を超えた記録は、`advance` が一時的な失敗として fork する | 1 回目に `StoreBusy`・2 回目に通るステップで実行が `SUCCESS` になること、上限を超えた記録から次の起動で計画が進むことをテストで見る |
| 性能・拡張性 | 読むだけのコマンドが何本同時に動いても、書き込みの排他を取り合う相手に数えられない（条件 1〜3） | 表のバージョンの読みと読むだけのコマンドの読みを `BEGIN`（排他を取らない読み取り）にする | 別の接続が `BEGIN IMMEDIATE` を持ったまま、3 つのコマンドが結果を返すことをテストで見る |
| 運用・保守性 | 止まった知らせを読めば、混雑か記録された失敗かを見分けられ、続けるコマンドが分かる（条件 10・11） | 知らせ `run_down` に原因 `cause` と、失敗の記録ならステップ・例外・続けるコマンドを足す | 子の結果ごとに、開いた知らせの中身をテストで見る。リリースの後、次の計画の知らせで原因が実際と合うかを見る |

## 決定の記録

### 決定 1: 読むだけの処理が書き込みの排他の列に並ばないよう、表のバージョンの読みに `READ_ONLY` を付け、3 つのコマンド・見守りプロセスの確かめ・`advance` の冒頭の 5 つの読みを既存の `read_within` へ移す

- 質問: 読むだけの処理を、どの形で排他を取らない読み取りにするか
- 選んだ案: 表のバージョンの読み（`_read_version`）は、接続に実行オプション `READ_ONLY` を付けて読む。これで `BEGIN` で始まり、排他を取らない。読むだけのトランザクションは新しく作らず、既存の `store.read_within` を共用する。移すのは SQLite のときだけで、PostgreSQL のときは今の `store.transaction` のまま読む。この使い分けは、`store.py` に足す 1 つの関数（`read(store, body)`）が持ち、5 つの経路はその関数だけを呼ぶ。新しい読み取りの実装は作らない。DB は今と同じ `open_store` で開く

| 移す読み | SQLite のとき | PostgreSQL のとき |
| --- | --- | --- |
| `ndf lanes wait` の読み直し（`_cmd_wait`） | `read_within(store, body, deadline)`。期限は、読むたびに今の時刻に `progress.busy-timeout`（30 秒）を足した時刻。決定 2 の吸収は、待ちの上限の秒で区切る | `store.transaction` のまま（変えない） |
| `ndf lanes status`（`_cmd_status`） | 同上 | 同上 |
| その後の見守りプロセスの確かめ（`_ensure_keeper`） | 同上 | 同上 |
| `ndf progress wait` の読み直し（`progress/run.py` の `wait`・`run_view.peek_phase`） | 同上 | 同上 |
| `advance` の冒頭の計画の読み（`plan/run.py`） | 同上 | 同上 |

PostgreSQL で `transaction` のまま読むのは、振る舞いを変えないためである。PostgreSQL の `transaction` は `BEGIN IMMEDIATE` を打たず、もともと書き込みの排他を取らない（`BEGIN IMMEDIATE` は SQLite の Engine にだけ付けている）。一方、`read_within` は PostgreSQL では期限付きのスレッド（`store_deadline.run`）で動き、接続の時間切れと取り消し（SQLSTATE `57014`）を `StoreBusy` に変える。`transaction` では、同じ失敗は `StoreUnreachable`（DB へ繋げない）として返っていた。PostgreSQL の経路まで `read_within` へ移すと、接続の失敗が混雑（終了コード 75）として返り、待ちのコマンドが読み直しを続けてしまう。

- 理由: 開くだけで `BEGIN IMMEDIATE` を打つ箇所を直さないと、読むだけのコマンドも列に並び続ける。`read_within` は既に `READ_ONLY` で `BEGIN` を打ち、期限と閲覧範囲（`PRIVATE_KEY`）を接続へ置いている。同じ実装を使えば、期限と混雑の扱いが呼び出し元で分かれない。期限は、これまで書き込みの排他を待っていた上限（`progress.busy-timeout`、30 秒）と同じにする。そのため、混雑した DB で読みが諦めるまでの秒はこれまでと変わらない。`read_within` は呼び出しごとに接続を取るので、後で書くコマンドも同じ `Store` の `transaction` で書ける。`ndf progress wait` が Redmine のチケットを書き戻すのがこの例である。保存先の用意と移行も、これまでどおり `open_store` が行う
- 採らなかった案: 読むだけのトランザクションの実装を `store.transaction` と並べて新しく作る（`read_within` と同じ読み取りが 2 つになり、期限と接続の扱いが分かれる）
- 採らなかった案: PostgreSQL も含めて 5 つの経路をすべて `read_within` へ移す（PostgreSQL では接続の失敗が `StoreBusy` に変わり、これまで `StoreUnreachable` で返っていた失敗が混雑として返る。「文脈と制約」の「PostgreSQL の経路の振る舞いを変えない」に反する）
- 採らなかった案: 5 つの経路のそれぞれで SQLite か PostgreSQL かを分ける（同じ分岐が 5 か所に並ぶ）
- 採らなかった案: 期限に `progress.recover-read`（2 秒）を使う（`recover` が「待たずに記録だけを読んで返す」ための値で、30 秒待っていた読みを 2 秒で諦めさせることになる）
- 採らなかった案: 読むだけのコマンドを `open_existing(read_only=True)` で開く（保存先が用意されていないと断るので、初めて打つ `status` が止まる。後で書くコマンドは DB を 2 回開くことになる）
- 採らなかった案: 読みを `BEGIN IMMEDIATE` のまま、排他を持つ時間を縮める（持つ時間が短くても列には並ぶので、30 秒の上限で打ち切られることは残る）
- 代償: 読むだけのトランザクションは、別の接続が書き込み中の変更を見ず、確定した状態を読む。待ちでは、書き込みの直後の変更が次の読み直しまで見えない
- 作り方: 標準に倣う
- 比べた候補: STD1 / STD2
- 根拠: Value 7「不具合は、現象が出た場所ではなく根本原因の場所で直され、形を変えて戻ってこない」・Value 11「同じ規則・定数・処理は 1 か所にまとまり、ほかはそこを参照する」（MVV バージョン 11）。STD1・STD2

### 決定 2: 待ちが一時的な混雑で打ち切られないよう、待ちの上限の秒の中の `store_busy` は次の読み直しで吸収する

- 質問: 待ちの途中の読み直しが `StoreBusy` を受けたとき、待ちを続ける範囲をどう決めるか
- 選んだ案: `ndf lanes wait` と `ndf progress wait` は、待ちの上限の秒より前に受けた `StoreBusy` を「この回は読めなかった」として扱う。読み直しの間隔の後に読み直す。上限の秒を過ぎた後の読みが `StoreBusy` なら、これまでどおり `store_busy` で終わる
- 理由: 待ちは既に上限の秒と読み直しの間隔を持つので、混雑の吸収もその範囲に収まる。上限を過ぎても読めない混雑は一時的ではないので、呼んだ側へ返す
- 採らなかった案: 上限の秒にかかわらず、読めるまで読み直す（続く混雑でも待ちが終わらず、オーガナイザーが止まりに気づけない）
- 採らなかった案: `store_busy` を実行し直す方針（`cause.store-busy` の 3 回・30 秒）を待ちの中でも使う（待ちが自分の上限の秒を超えて伸びる）
- 代償: `--timeout 0` の `ndf progress wait` は上限の秒が 0 なので吸収しない。混雑を避ける役目は、排他を取らない読み取り（決定 1）が持つ
- 根拠: Value 1「ワークフロー上の課題（再起動・告知・確認）で、利用者に操作を求めない」（MVV バージョン 11）

### 決定 3: 一時的な失敗で耐久ワークフローを `ERROR` で終えないよう、繰り返しても結果が変わらない計画の耐久ステップに限って、DBOS のステップのリトライを `StoreBusy` に限って付け、回数と間隔は `cause.store-busy` の値を使う

- 質問: 耐久ステップの中の `StoreBusy` を、どのステップで、何回リトライするか
- 選んだ案: 耐久の層に「止まりの種類を指定してリトライする耐久ステップ」の付け方を足す。この付け方は DBOS の `retries_allowed` と `should_retry` へ渡す。`should_retry` は例外の `kind` が `store_busy` のときだけ真にする。回数・最初の間隔・倍率は `contracts/limits/cause.store-busy.json`（3 回・30 秒・2 倍）から、DBOS を起動してステップを登録するとき（`durable._load`）に読む。この付け方にするのは、下の表で「付ける」としたステップだけである
- 理由: DBOS のステップのリトライは、リトライの間も記録を残さず、上限を超えたときだけ失敗を記録する。`should_retry` で例外を選べるので、コードの例外は 1 回で失敗として残る（要求の前提 1）。`store_busy` を実行し直す回数と間隔は既に 1 か所にあるので、別の値を置かない。リトライはステップを頭から流し直すので、外の操作の後に `StoreBusy` を受けうるステップに付けると、外の操作を繰り返す。そこで、外の操作の後に DB へ書かない形（I6）にしたステップにだけ付ける

ステップごとの扱いは次のとおりである。「外の操作」は、計画のステートマシンの DB の外へ残る操作を指す。

| ステップ | 外の操作 | `StoreBusy` が起きうる時点 | リトライ | 繰り返しても結果が変わらない理由 |
| --- | --- | --- | --- | --- |
| `report`・`withdraw`・`release_touches`・`order_overlap`・`lift_order`・`complete`・`assign_idle` | 無い（DB へ書くだけ） | 書き込みのトランザクションの中 | 付ける | `StoreBusy` を受けたトランザクションは何も残さない。どれも書く前に排他の中で読み直し、書いた後なら書かない作りである |
| `observe`・`observe_touches` | 読むだけ（ラッパーの一覧・git・GitHub の読み） | DB の読み | 付ける | 外の状態を変えない |
| `launch_lane` | レーンの起動。`launch.replace` が、レーンの AI セッションを動かすプロセス（ラッパー）を同じ名前で置き換えて起動する。前のセッションが動いていれば止まる | 起動の前の DB の読みだけ。起動の後は DB へ書かず、ファイル `run.log` へ 1 行書くだけである | 付ける | `StoreBusy` を受けたときは、まだ起動していない |
| `deliver` | 回答の返送。オーガナイザーや人がリクエストに記録した回答を、レーンの質問画面へ `ndf relay answer` で入力する。入力できなければ、回答を最初の入力にしてレーンを起動し直す | これまでは送る前の読みと、送った後の記録（`answer_delivered`）の書き込みの 2 か所だった。この設計では、送った後の書き込みが `StoreBusy` を受けたら、`deliver` の中で受け止めて「送ったが記録できなかった」（`unrecorded`）を結果として返す。外へ出す `StoreBusy` は送る前の読みのものだけになる | 付ける | `StoreBusy` が外へ出るときは、まだ送っていない。送った後は例外で終わらずに結果を返すので、その結果が記録に残り、リトライでも fork でも `deliver` は流れ直さない。11.3.x までの版が残した `deliver` の `StoreBusy` の記録は送った後のものかもしれないので、自動では流し直さない（「処理の流れ」） |
| `record_delivery`（新設） | 無い（`answer_delivered` を書くだけ） | 書き込みのトランザクションの中 | 付ける | `record_delivered` は同じ経路の記録が既にあれば書かない。`deliver` の結果が `unrecorded` のときだけ呼ぶ |
| `assemble_release`・`settle_release`・`give_up_assembly`・`give_up_settlement` | git・GitHub の操作（ブランチ・PR・workflow の起動など） | 外の操作の後の DB の書き込み（例: workflow を起動した記録 `release_dispatched`） | 付けない | 外の操作の後に繰り返して結果が同じかを、この設計では確かめられない。`StoreBusy` で終わった記録は一時的な失敗に数えず、`workflow_failed` で人へ戻す |

各操作と DB の書き込みの順は、`deliver` では次のとおりになる。

1. `deliver`: 計画を読む（読むだけ。ここで `StoreBusy` ならリトライ）
2. `deliver`: 質問画面へ入力するか、レーンを起動し直す（外の操作）
3. `deliver`: `answer_delivered` を書く。書けたら送った経路を返す。`StoreBusy` を受けたら、送った経路と `unrecorded` を返す（どちらも DBOS がステップの結果として記録する）
4. `record_delivery`: 3 が `unrecorded` のときだけ呼び、`answer_delivered` を書く（ここで `StoreBusy` ならこのステップだけをリトライし、上限を超えれば一時的な失敗として fork する。fork は 3 の記録をコピーするので送り直さない）

`record_delivery` を `unrecorded` のときだけ呼ぶのは、手の並びを変えないためである。11.3.x の記録には `unrecorded` の結果が無いので、その記録を fork して前のステップを記録から読み直しても、`record_delivery` は呼ばれず、記録の並びと合う。

- 採らなかった案: 15 個すべての耐久ステップにリトライを付ける（`deliver` が送った後の書き込みで `StoreBusy` を受けると、リトライで回答を送り直す。質問が閉じていれば、受け取り済みのレーンを起動し直す）
- 採らなかった案: `deliver` の中で、送った後の書き込みだけを tenacity で包む（上限を超えたときにステップごと失敗し、fork で送り直すことは残る）
- 採らなかった案: 各ステップの中で tenacity を使って書き込みを包む（同じ包みを 12 か所に置くことになり、DBOS の仕組みと二重になる）
- 採らなかった案: すべての例外をリトライする（コードの例外も 3 回流れ、同じ例外で終わるまで計画が止まる時間だけが延びる）
- 代償: 混雑が続くと 1 つのステップが最長で約 3 分（30 秒の待ち 3 回と、30 秒・60 秒の間隔）計画のループを止める。`cause.store-busy` は間隔の頭打ち（`max_interval`、120 秒）を持つが、DBOS のリトライは頭打ちを持たない。そのため、回数を 5 回以上に上げると頭打ちが効かない。リリースの 4 ステップは混雑で人へ戻ることが残る。`deliver` が送った後の書き込みは、`busy_timeout`（30 秒）の待ちを 1 回だけ使い、混雑が続けば `record_delivery` のリトライへ回る
- 作り方: ライブラリやサービスを使う
- 比べた候補: LIB1 / LIB4 / PRD1 / PRD2
- 根拠: Value 12「広く利用され、メンテナンスが活発で実績のある、著名かつ最新のものがあればそれが使われ、独自実装はできるだけ避けられる」・Value 11「同じ規則・定数・処理は 1 か所にまとまり、ほかはそこを参照する」・Value 3「同じ操作を打ち直しても、結果は 1 回打ったときと変わらない」（MVV バージョン 11）。LIB1・PRD1・PRD2

### 決定 4: 失敗の記録から続けるため、記録を書き換えずに、失敗したステップから次の番号の ID へ fork する

- 質問: `ERROR` で終わった実行から、どうやって失敗したステップから流し直すか
- 選んだ案: 耐久の層に 2 つの関数を足す。実行の失敗を読む関数（失敗したステップの `function_id`・名前・例外）と、次の ID へ fork する関数（DBOS の `fork_workflow` を `SetWorkflowID` と組で呼ぶ）である。`advance` は、実行 `k` が `ERROR` で、続けてよい失敗（決定 5）なら、失敗したステップを起点に実行 `k+1` を作って待つ。実行 `k+1` が既にあれば fork しない（I2）
- 理由: fork は DBOS の公開の関数で、起点より前のステップの記録を新しい実行へコピーし、流れ直させない（I3）。DBOS 3.1.0 と 3.4.0 の両方で、失敗したステップからの fork で前のステップが流れず、元の記録が `ERROR` のまま残ることを確かめた（2026-12-10）。ID の番号を進める形は、`advance` が中止や区切りの後に使っている形と同じである
- 採らなかった案: 手で戻したときと同じく、失敗の行と結果の行を消して状態を `PENDING` に戻す（DBOS の内部の表を書き換える。表が変わる DBOS のバージョンで壊れる。3.4.0 の `workflow_output` が例である）
- 採らなかった案: `resume_workflow` を呼ぶ（`ERROR` の記録を変えない。DBOS 3.4.0 の条件で確かめた）
- 採らなかった案: 次の番号の ID で計画の耐久ワークフローを最初から始める（済んだステップがすべてもう一度流れ、レーンを起動し直す。受け入れ条件 9 を満たさない）
- 代償: fork のたびに、前のステップの記録が新しい実行へコピーされる（p9 では約 4 万 7 千行）。記録のファイルは計画が終わって `retired/` へ移るまで大きくなる
- 作り方: ライブラリやサービスを使う
- 比べた候補: LIB2 / LIB3 / PRD1 / PRD2
- 根拠: Value 3「版上げ・再起動・セッションの入れ替えをまたいでも、進行中の作業と人の回答は失われず、止まった所から続く」（MVV バージョン 11）。LIB2・PRD1・PRD2

### 決定 5: 同じ例外で起動し直しを繰り返さず、直した後は 1 回の操作で続くよう、コードの例外の記録は、その記録より後にオーガナイザーが `start` を打ったときだけ fork する

- 質問: 一時的でない失敗（コードの例外）の記録から、いつ流し直すか。その合図をどこから読むか
- 選んだ案: `ndf lanes start`（`--resume` を含む）は、既存の計画を始めるか再開するたびに、計画のイベント `plan_resumed` を 1 件書く。計画が動いている間に打っても書く。これまでどおり、起動し直しをやめた知らせ `run_down` も閉じる。`advance` は、記録の例外が一時的な失敗なら fork する。コードの例外なら、記録が `ERROR` になった時刻（DBOS の記録の `updated_at`）より後の `plan_resumed` があるときだけ fork する。無ければ止まりの種類 `workflow_failed` で終わる
- 理由: オーガナイザーが原因を直した後に打つコマンドは `ndf lanes start --resume` である。そのコマンドを打ったこと自体を合図にすれば、知らせがまだ無くても、1 回打てば続く。知らせが無いのは、例えば見守りプロセスが止まっていて誰も `ERROR` を見ていない場合や、11.3.x が残した記録に今の版の知らせが無い場合である。見守りプロセスが動いている間に `start` を打っても、次の起動し直しで同じ合図を読める。時刻で比べるので、前の `ERROR` のための `start` が、後の別の `ERROR` を流し直す合図にはならない
- 採らなかった案: コードの例外も自動で fork する（直していない例外で fork と失敗が繰り返され、そのたびに記録のコピーが増える。要求の起票者の推定 S5）
- 採らなかった案: その失敗を載せた知らせ `run_down` が閉じたことを合図にする（知らせがまだ無いときに `start --resume` を打つと、その起動が初めて `ERROR` を見つけて知らせを開くので、もう 1 回 `start` を打つ必要がある。受け入れ条件 8 の「1 回打てば続く」を満たさない。知らせの `workflow` の値と fork の判定も結び付く）
- 採らなかった案: `start` から見守りプロセスへ「失敗から続ける」引数を渡し、最初の子にだけ付ける（見守りプロセスが既に動いていると `start` は新しく起動しないので、合図が届かない）
- 代償: 計画のイベントの種類が 1 つ増え、`start` を打つたびにイベントが 1 件増える。`advance` は DBOS の記録の時刻と計画のイベントの時刻を比べるので、`start` と耐久ワークフローが同じホストの時計で動くことを前提にする（見守りプロセスと耐久ワークフローは、`start` を打ったコンテナで動く）
- 根拠: Value 1「AI が決められないことは、理由と根拠を添えて人へ戻ってくる」・Value 8「履歴を残す事実は追記だけで持ち、今の値は最新の記録から引く」（MVV バージョン 11）

### 決定 6: 混雑と失敗の記録を知らせだけで見分けられるよう、新しい止まりの種類 `workflow_failed` を足し、知らせ `run_down` に原因と続けるコマンドを足す

- 質問: 見守りプロセスが、子が落ちた原因をどこから読み、知らせにどう書くか
- 選んだ案: `advance` がコードの例外の記録で終わるときは、止まりの種類 `workflow_failed`（`contracts/causes/workflow_failed.json`。終了コードは `failed`、戻し先は `human`）と `metrics.failure`（`workflow`・`step`・`error`）を返す。見守りプロセスは子の結果 JSON の `cause.kind` と `metrics.failure` を読む。知らせには `cause`（`store_busy` / `workflow_failed` / `other`）を書く。`workflow_failed` なら `workflow`・`step`・`error`・`command` も書く。オーガナイザーの手順書の `run_down` の行に、原因ごとの対応を書く
- 理由: 結果 JSON の止まりの種類は既に機械が読む値なので、要約の文を読み分けるより確かである。既存の種類（`work_stopped` は worker の欠け、`unknown` は決められない例外）は「記録されたコードの例外」の意味を持たない
- 採らなかった案: 知らせの `reason` の文に原因を書き足すだけにする（オーガナイザーの AI が文を読み分けることになり、文を変えると判定が変わる）
- 採らなかった案: 既存の種類 `unknown` を使う（ほかの例外の止まりと見分けられない）
- 代償: 止まりの種類の表が 1 つ増える
- 根拠: Value 14「語は業界に流通している語で 1 語 1 意味にそろい、番号ではなく中身の分かる語で書かれる」・Value 3「判断の要らない手順（待ち・集計・検査・記録・整形・起動の組み立て）は仕組みが進めるので、結果が実行ごとにばらつかない」（MVV バージョン 11）

### 決定 7: 同じ記録を返すだけの起動し直しをしないよう、`workflow_failed` で落ちた子は 1 回目で起動し直しをやめる

- 質問: コードの例外の記録で落ちた子を、これまでどおり 5 回起動し直すか
- 選んだ案: 見守りプロセスの判断（`keep_decide`）は、子の止まりの種類が `workflow_failed` なら、失敗の回数を数えずにすぐ起動し直しをやめ、知らせを開く。混雑（`store_busy`）とそのほかの止まりは、これまでどおり間隔を広げて 5 回まで起動し直す
- 理由: オーガナイザーが `start` を打つまで、`advance` は同じ記録から同じ止まりを返す（決定 5）。起動し直しても結果は変わらず、知らせが約 75 秒（5・10・20・40 秒の間隔）遅れるだけである

起動し直しをやめる処理と、オーガナイザーの `start` は、どちらの順で起きてもよいようにする。これまで、`start` は見守りプロセスが動いていれば新しく起動しなかった（`_detach_keep` の `keep.alive`）。そのため、見守りプロセスが諦めると決めた後、終わるまでの間に `start` が入ると、`plan_resumed` が残っても次の子を誰も起動しない。この設計では、見守りプロセスは次の順で諦める。

1. 子の結果の `metrics.failure` から、失敗の記録の時刻（`failed_at`。DBOS の記録の `updated_at`）を読む
2. 知らせ `run_down` を開くトランザクションの中で、`failed_at` より後の `plan_resumed` を読む。あれば知らせを開かず、すぐ次の子を起動する（諦めない）
3. 無ければ知らせを開いてコミットし、見守りプロセスの排他（`keep.lock`）を放す
4. 排他を放した後に、`failed_at` より後の `plan_resumed` をもう一度読む。あれば、`start` と同じく見守りプロセスを切り離して起動し（`keep.detach`）、自分は終わる

`start` は `plan_resumed` をコミットしてから `keep.alive` を確かめる。次の 2 つのどちらかになるので、`start` が 1 回で済む。

- `start` が見守りプロセスを「動いている」と見た場合: 見守りプロセスが排他を放すのは、それより後である。そのため、4 の読み直しが `plan_resumed` を見つけ、新しい見守りプロセスを起動する
- `start` が「動いていない」と見た場合: `start` が見守りプロセスを起動する

両方が起動しても、見守りプロセスの排他で 1 本だけが残る（今の `keep.run` が取る `keep.lock` の排他）。

- 採らなかった案: これまでどおり 5 回起動し直す（結果の変わらない起動で DB を開き、知らせを遅らせる）
- 採らなかった案: 諦めた見守りプロセスを終わらせず、`plan_resumed` を待って DB を読み続ける（計画ごとに、止まった後も動き続けるプロセスが残り、読みが続く）
- 代償: 見守りプロセスの判断に、止まりの種類による分岐が 1 つ増える。諦めるときに `plan_resumed` を 2 回読む
- 根拠: Value 2「役に立たない繰り返し（同じ指摘の出し直し、指摘の無いレビューの追加）に費用を使わない」（MVV バージョン 11）

### 決定 8: 範囲を根本原因の 2 つに絞るため、`ndf progress next` の排他の中で読む範囲は縮めない

- 質問: `ndf progress next` が書き込みの排他を 1 回に約 10 秒持つこと（要求の未決 1）を、この設計で直すか
- 選んだ案: 直さない。リリースの後、次の大きな計画の知らせ `run_down` の原因を見る。`store_busy` なら、`ndf progress next` の排他の中で何を読んでいるかを測ってから別の Issue で直す
- 理由: `ndf progress next` は状態を変えるコマンドで、排他の中で読むことは要求の前提 2 が残す。読むだけのコマンドが列から外れれば、同じ 10 秒でも待つ相手が減る。何を読んでいるかを測らないまま縮める範囲は決められない
- 採らなかった案: この設計で排他の中の読みを縮める（測っていない範囲を変えることになり、状態を変える処理の順序を壊す危険を測らずに持ち込む）
- 代償: 状態を変えるコマンドどうしの混雑は残る。それでも耐久ステップは決定 3 のリトライで吸収し、失敗の記録は決定 4 で続く
- 根拠: Value 13「効果は実測（費用・秒・件数）で示され、測らずに良くなったとは言われない」（MVV バージョン 11）

### 決定 9: 持ち主の一部しか示せない値を出さないため、混雑の元のプロセスを `store_busy` の結果に載せない

- 質問: どのプロセスが DB を混ませたかを、`store_busy` の結果か記録で読めるようにするか（要求の未決 2）
- 選んだ案: 載せない
- 理由: SQLite の書き込みの排他の持ち主は、同じホストの `/proc/locks` からしか見えない。報告の混雑には別のコンテナの計画も加わっており、載せても持ち主の一部しか示せない。調べ違いで時間を失ったのは、混雑と失敗の記録を見分けられなかったためで、それは決定 6 で見分けられる
- 採らなかった案: `/proc/locks` の持ち主を `store_busy` の結果に足す（別のコンテナの持ち主は空になり、空の値が「持ち主がいない」と読まれる）
- 代償: 混雑が続いたときの持ち主は、これまでどおり手で `/proc/locks` を見る
- 根拠: Value 7「不具合は、現象が出た場所ではなく根本原因の場所で直され、形を変えて戻ってこない」（MVV バージョン 11）

## 影響と危険

- **働く範囲**: NDF を導入したすべてのリポジトリで働く。当たるのは次のものである
  - 並列開発計画（`ndf lanes`）の耐久ワークフローと見守りプロセス
  - `ndf lanes wait`・`ndf lanes status`
  - すべてのスプリントの `ndf progress wait`
  - DB を開くすべてのコマンド（表のバージョンの読み）
- **プロジェクトごとに違うもの**: 無い。リトライの回数と間隔は NDF の契約の表（`contracts/limits/cause.store-busy.json`）が持ち、設定も引数も足さない
- **当たるモード**: すべてのモード。並列開発計画を使わないスプリントには、`ndf progress wait` と DB を開く処理の変更だけが当たる

壊れうる箇所と扱い:

| 箇所 | 起きうること | 扱い |
| --- | --- | --- |
| 耐久ステップのリトライ | 外の操作の後に `StoreBusy` が外へ出るステップへリトライを付けると、レーンの起動や回答の送信を繰り返す。同じ名前でラッパーを置き換える `launch.replace` は重複を防がず、動いているレーンのセッションを止めて起動し直す | 決定 3 の表のとおり、`StoreBusy` が外の操作の前にしか外へ出ないステップにだけ付ける。`deliver` は送った後の混雑を結果として返し、`record_delivery` で書き直す。リリースの 4 ステップには付けない。プロセスが落ちた後の DBOS の回復で外の操作を繰り返しうることは、これまでと変わらない |
| 計画のイベント `plan_resumed` | `start` を打つたびにイベントが 1 件増える | 1 回の `start` で 1 件だけで、計画の読みに比べて小さい。時刻の比べ方は決定 5 の代償にある |
| fork による記録のコピー | 前のステップの記録が実行ごとにコピーされ、記録のファイルが大きくなる | 計画が終わると `retired/` へ移り、保存の日数で消える。コピーにかかる時間は「未確認のまま残ること」 |
| バージョンの混在 | 11.3.x のプロセスが動いている間は、そのプロセスが `BEGIN IMMEDIATE` で読み続ける | 見守りプロセスは導入済みのバージョンへ移る（今の仕組み）。古いバージョンのプロセスが終わるまでの混雑は、決定 3 のリトライで吸収する |
| 読むだけのトランザクションの見え方 | 書き込み中の変更は次の読み直しまで見えない | 状態を変える処理は書き込みの排他の中で読み直す（I5）。待ちは次の読み直しで見る |
| 同じファイルを触る別の変更 | 順番待ちのレーンのスロットを返す変更（ https://github.com/devbasex/ai-plugins/issues/4091 ）が `plan/run.py` と見守りプロセスを触りうる | 実装の順序は、この設計の「設計の結果」に挙げた触るファイルで付ける。書きかけの文書は無い |

### 代表のリポジトリでの振る舞い

| 代表のリポジトリ | 設定の要点 | 直した後に起きること | この種類で扱えなくなること |
| --- | --- | --- | --- |
| Web サービス | 並列開発計画でレーンを複数動かす | 読むだけのコマンドが混雑を生まず、混雑と失敗の記録で計画が止まらない | 無し |
| モバイルアプリ | Web サービスと同じく並列開発計画を使いうる | Web サービスと同じ | 無し |
| 業務文書だけ | 並列開発計画を使わないこともある | `ndf progress wait` と DB を開く処理が排他を取らずに読む | 無し |

### このリポジトリだけの事情

- 無し（使う値はすべて NDF の契約の表にあり、ai-plugins の運用で決めた値を使わない）

## 用語

| 用語 | 意味 | 用語集への反映 |
| --- | --- | --- |
| 一時的な失敗 | 並列開発計画の耐久ワークフローで、時間が経てば解ける失敗。ステートマシンの DB の混雑による `StoreBusy`（`database is locked` で待ちの上限を超えたもの）だけを指し、コードの例外は含めない。耐久ワークフローの記録では、リトライを付けたステップの `StoreBusy` だけを数える（「処理の流れ」） | 追加（`ndf-parallel`） |
| 計画のリクエスト | 計画のステートマシンが持つ、人やオーガナイザーへの知らせと質問の 1 件。イベント `request_opened` で開き（未対応）、`request_closed` で閉じる（対応済み）。`ndf lanes wait` が開いたリクエストを知らせる | 無し（既存の語） |
| 知らせ `run_down` | 見守りプロセスが開く計画のリクエストの 1 種類。中身の `gave_up` が真のものは、起動し直しをやめた知らせで、`ndf lanes start` だけが閉じる | 無し（既存の語） |
| 止まりの種類 | NDF が止まりの原因に付ける名前。結果 JSON の `cause.kind` と例外の属性 `kind` に入り、種類ごとの終了コードと戻し先は `plugins/ndf/contracts/causes/` の表にある | 無し（既存の語） |
| 外の操作 | 耐久ステップが行う、ステートマシンの DB の外へ残る操作。レーンの起動、回答の送信、git・GitHub の操作を指す | 無し（この設計の中だけで使う） |

## テスト設計

| 受け入れ条件・不変条件 | どの振る舞いで縛るか | どう壊したら落ちるべきか |
| --- | --- | --- |
| 1 | 別の接続が `BEGIN IMMEDIATE` を持ったまま、待つ先が解けている `ndf lanes wait` が `store_busy` にならずに結果を返す | `_read_version` か `_cmd_wait` の読みを `BEGIN IMMEDIATE` に戻す |
| 2 | 同じ前提で `ndf lanes status` が結果を返す | `_cmd_status` か `_ensure_keeper` の読みを `store.transaction` に戻す |
| 3 | 同じ前提で `ndf progress wait <スプリント> --timeout 0` が結果を返す | `progress/run.py` の読みか `peek_phase` を `store.transaction` に戻す |
| 4 | `ndf lanes wait` の読み直しが 1 回 `StoreBusy` を受けても終わらず、次の読み直しで待つ先が解けたときに通常の結果を返す | 待ちの中で `StoreBusy` を受けたら例外を外へ出す |
| 5 | `ndf progress wait` の読み直しが 1 回 `StoreBusy` を受けても終わらず、通常の結果を返す | 同上を `ndf progress wait` で壊す |
| 6 | 1 回目に `StoreBusy`・2 回目に通る計画の耐久ステップで、実行が `ERROR` にならず次のステップへ進む | リトライを外す・`should_retry` をすべて偽にする |
| 7 | リトライの上限を超えて `ERROR` で記録された実行から、次の起動で fork され、計画が先へ進む。記録した例外を返し直さない | 一時的な失敗の判定から `DBOSMaxStepRetriesExceeded` の展開を外す・fork を `result` に戻す |
| 7（今回の実行） | 新しく始めた実行と fork した実行のそれぞれで、リトライを使い切った `StoreBusy` だけの例外が出たら、`ndf lanes run` は `cause.kind: store_busy`（終了コード 75）を返す。見守りプロセスが起動し直しの上限に達したら、知らせの `cause` が `store_busy` になる | 今回の実行の例外を判定に通さず、汎用の例外として返す |
| 8 | コードの例外の記録の後に `start` を打つと（`plan_resumed` が残ると）、次の起動で fork され、計画が先へ進む。`start` が無い間は `workflow_failed` で終わる。次の 2 つの場合も、`start` を 1 回打てば進む。(1) 知らせ `run_down` がまだ開いていない。(2) 11.3.x の形の記録（`cause` の無い知らせ） | `plan_resumed` の時刻の比べ方を外す（常に fork・常に止まる）・知らせが閉じたことを合図にする |
| 8（時刻） | `ERROR` の記録より前の `plan_resumed` だけがあるときは、fork しない | 時刻を比べず、`plan_resumed` の有無だけで決める |
| I6 | `deliver` で、送った後の書き込みに `StoreBusy` を起こすと、送る関数は 1 回だけ呼ばれ、`record_delivery` が `answer_delivered` を書く。`launch_lane` で、起動の前の読みに 1 回 `StoreBusy` を起こすと、起動の関数は 1 回だけ呼ばれる | `deliver` の中で送った後の `StoreBusy` を外へ出す |
| `deliver` の旧版の記録 | 失敗したステップが `deliver` で、記録した例外がそのままの `StoreBusy`（11.3.x の形）なら、fork せず `workflow_failed` で終わり、知らせに対象のリクエストと続ける手順が載る。リクエストを閉じてから `start` を打つと、fork した `deliver` は何も送らない。`DBOSMaxStepRetriesExceeded` の形なら、人の操作なしに fork する | `deliver` の例外の形を見ずに一時的な失敗に数える |
| 決定 3 の表 | リリースの 4 ステップで `StoreBusy` が出ると、リトライせず、記録は一時的な失敗に数えられず `workflow_failed` になる | リリースのステップにリトライを付ける |
| 失敗の要約 | 例外の本文に作り物の資格情報（`ghp_` で始まる文字列・URL のパスワード）と利用者のデータの文字列を入れて、コードの例外と、リトライを使い切った `StoreBusy` のそれぞれで落とす。`ndf lanes run` の結果 JSON の全体（`summary` を含む）、知らせ `run_down` の全体（`reason` を含む）、リクエストの理由のどこにもその文字列が無く、`error.type` と決まった文だけが載る | `error` か結果 JSON の `summary` に `str(exc)` を載せる |
| 9・I3 | fork した実行で、失敗したステップより前に済んだステップが流れない | fork の起点を 1（先頭）にする |
| 10 | 子の止まりが `store_busy` なら知らせの `cause` が `store_busy`、`workflow_failed` なら `workflow_failed`、そのほかは `other` | `cause` を子の結果から読まずに固定する |
| 11 | `workflow_failed` の知らせに、ステップの名前・例外の要約・`ndf lanes start --resume <計画>` が載る | 項目のどれかを落とす |
| 決定 1（PostgreSQL） | PostgreSQL の URL の `Store` では、`read(store, body)` が `transaction` を通る。接続の時間切れを（接続の関数を差し替えて）起こしたとき、`ndf lanes status` と `ndf lanes wait` の結果がこれまでどおり止まりの種類 `store_unreachable` になり、`store_busy`（終了コード 75）にならない。待ちも読み直しを続けない | `read` を PostgreSQL でも `read_within` へ向ける |
| 12・I5 | 状態を変えるコマンドは `BEGIN IMMEDIATE` で始まる。書き込みの排他を持つ接続がある間も、読むだけのトランザクションは確定した行を読む | `store.transaction` を `BEGIN` にする |
| I1 | fork の後も元の実行の記録は `ERROR` のまま残る | fork の代わりに元の記録の状態を書き換える |
| I2 | 実行 `k+1` が既にあれば、実行 `k` の `ERROR` から fork しない | 実行 `k+1` の有無を見ずに fork する |
| I4 | コードの例外の記録の後に `start` が無い間、見守りプロセスは 1 回目で起動し直しをやめ、`advance` は fork しない | 見守りプロセスが `workflow_failed` でも 5 回起動し直す |
| 決定 7（順序） | 偽の子が `workflow_failed` を返した後の 3 つの時点で `plan_resumed` を書く。(1) 知らせを開く前: 知らせを開かずに次の子を起動する。(2) 知らせを開いた後で排他を放す前（`start` は見守りプロセスを動いていると見る）: 排他を放した後の読み直しで、見守りプロセスを起動し直す。(3) 排他を放した後: `start` が見守りプロセスを起動する。どの時点でも、`start` は 1 回で、計画が先へ進む。見守りプロセスは子のプロセスを起動せず、関数を差し替えて確かめる | 排他を放した後の読み直しを外す・知らせを開くトランザクションで読まない |

リトライを動かすテスト（条件 6・7 と I6）は、本物の時間を待たない。リトライの値は、DBOS を起動してステップを登録するとき（`durable._load`）に `cause.store-busy` から読むので、テストは読む関数を差し替えて、最初の間隔 0 秒・回数 3 回の値を渡してから DBOS を起動する。DB の `StoreBusy` も、要求仕様書の検証手段のとおり、接続か関数を差し替えて起こし、30 秒の `busy_timeout` を待たない。

## 設計の結果

| 課題 | 扱い | 統合先 | 触るファイル |
| --- | --- | --- | --- |
| #5550 | 実装する | — | `plugins/ndf/src/ndf/progress/store.py`、`plugins/ndf/src/ndf/progress/plan/cli.py`、`plugins/ndf/src/ndf/progress/plan/__init__.py`、`plugins/ndf/contracts/workflow/progress.json`、`plugins/ndf/src/ndf/progress/plan/wait.py`、`plugins/ndf/src/ndf/progress/run.py`、`plugins/ndf/src/ndf/progress/run_view.py`、`plugins/ndf/src/ndf/core/durable.py`、`plugins/ndf/src/ndf/progress/plan/run.py`、`plugins/ndf/src/ndf/progress/plan/run_assemble.py`、`plugins/ndf/src/ndf/progress/plan/keep.py`、`plugins/ndf/src/ndf/progress/plan/keep_decide.py`、`plugins/ndf/contracts/causes/workflow_failed.json`、`plugins/ndf/contracts/limits/cause.store-busy.json`、`plugins/ndf/skills/development-workflow/references/parallel.md`、`plugins/ndf/tests/progress/test_store_sqlite.py`、`plugins/ndf/tests/progress/test_plan_wait.py`、`plugins/ndf/tests/progress/test_wait_units.py`、`plugins/ndf/tests/core/test_durable.py`、`plugins/ndf/tests/progress/test_plan_run_failed.py`（新設）、`plugins/ndf/tests/progress/test_plan_keep.py` |

## 未確認のまま残ること

| 項目 | 内容 |
| --- | --- |
| `ndf progress next` の排他による混雑の残り | 読むだけのコマンドを列から外した後も、状態を変えるコマンドどうしで `store_busy` が起きるかは分からない。リリースの後、次の大きな計画で、知らせ `run_down` の原因が `store_busy` になるかで分かる（決定 8） |
| fork が記録をコピーする時間 | 前のステップの記録が約 4 万 7 千行あるときに fork が何秒かかるかは測っていない。リリースの後、最初の fork のときに `run.log` の起動から計画の進みまでの時刻で分かる |

## 外部の調査

| 種類 | 調べるか | 理由 |
| --- | --- | --- |
| 標準・仕様 | 調べる | SQLite のトランザクションの始め方と WAL の読み手・書き手の関係が、排他を取らない読み取りの根拠になる |
| 主要な製品 | 調べる | 耐久ワークフローの製品が、ステップの一時的な失敗のリトライと、失敗した実行の途中からの再実行をどう解いているかを比べる |
| ライブラリとサービス | 調べる | 既に使っている DBOS のリトライと fork・再開の関数、既に依存している tenacity のどれで解くかを決める |

### 標準・仕様

| # | 標準・仕様 | 何を定めているか | 設計への反映 | 出典 |
| --- | --- | --- | --- | --- |
| STD1 | SQLite のトランザクション（`BEGIN DEFERRED`・`IMMEDIATE`） | `DEFERRED` は最初の読みで読み取りのトランザクションを始め、書き込みの排他を取らない。`IMMEDIATE` は始めに書き込みを始める | 読むだけの読みを `BEGIN`（`DEFERRED`）で始める（決定 1） | https://www.sqlite.org/lang_transaction.html （2026-12-10） |
| STD2 | SQLite の WAL | 読み手は書き手を妨げず、書き手は読み手を妨げない。まれに読みでも `SQLITE_BUSY` を返すので、アプリはそれに備える | 読むだけにしても `StoreBusy` は起こりうるので、待ちの中で吸収する（決定 1・2） | https://www.sqlite.org/wal.html （2026-12-10） |

### 主要な製品

| # | 製品 | どう解いているか | 設計への反映 | 出典 |
| --- | --- | --- | --- | --- |
| PRD1 | Temporal | アクティビティごとのリトライの方針（最初の間隔・倍率・リトライしない例外の型）を持つ。失敗した実行は Reset で、指定した点までの履歴をコピーした新しい実行として続ける | リトライする例外を選ぶ（決定 3）。元の記録を書き換えず、新しい実行へコピーして続ける（決定 4） | https://docs.temporal.io/encyclopedia/retry-policies ・ https://docs.temporal.io/workflow-execution/event#reset （2026-12-10） |
| PRD2 | AWS Step Functions | 状態ごとの `Retry`（`ErrorEquals` で例外を選ぶ）を持つ。成功しなかった実行は redrive で、失敗した状態から同じ定義で再実行する | 例外を選ぶリトライと、失敗した箇所からの再実行の 2 つに分ける（決定 3・4） | https://docs.aws.amazon.com/step-functions/latest/dg/concepts-error-handling.html ・ https://docs.aws.amazon.com/step-functions/latest/dg/redrive-executions.html （2026-12-10） |

### ライブラリとサービス

| # | 候補 | バージョン | ライセンス | 最後のリリースの日付 | 終了のアナウンス | 要件を満たすか | 出典 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| LIB1 | DBOS のステップのリトライ（`retries_allowed`・`should_retry`） | 3.4.0（最新は 3.7.0） | MIT | 2026-11-24（3.7.0） | 無し | 満たす。`should_retry` が偽なら例外をすぐ投げ、上限を超えたら `DBOSMaxStepRetriesExceeded` を記録する（3.1.0・3.4.0 で動かして確かめた） | https://docs.dbos.dev/python/reference/decorators ・ https://pypi.org/pypi/dbos/json （2026-12-10） |
| LIB2 | DBOS の `fork_workflow` | 3.4.0 | MIT | 同上 | 無し | 満たす。起点より前のステップを流さず、`SetWorkflowID` で新しい ID を決められる（3.1.0・3.4.0 で動かして確かめた） | https://docs.dbos.dev/python/reference/contexts （2026-12-10） |
| LIB3 | DBOS の `resume_workflow` | 3.4.0 | MIT | 同上 | 無し | 満たさない。取り消された実行と回復の上限を超えた実行が対象で、`ERROR` の記録を変えない | https://docs.dbos.dev/python/reference/contexts （2026-12-10）、DBOS 3.4.0 の `_sys_db.resume_workflows` |
| LIB4 | tenacity | 9.2.1 | Apache-2.0 | 2026-10-07 | 無し | 満たすが、ステップごとに包むことになり、DBOS のリトライと二重になる | https://pypi.org/pypi/tenacity/json （2026-12-10） |

調べた量: 候補 8 件・取得の試み 11 回。
