# 中継のテスト: 上限の取り直しの順序をテストが決め、何回打っても同じ結果にする実装計画（#5241）

受け入れ条件のハッシュ値: #5241=6d7dd2f77f21

## 関連リンク

- 要求仕様: [issue-5241-requirements.md](./issue-5241-requirements.md)
  - 課題: https://github.com/devbasex/ai-plugins/issues/5241
  - 受け入れ条件は `5241:<番号>` で指す。番号は要求仕様書の受け入れ条件の番号である
- 設計書: [issue-5241-design.md](./issue-5241-design.md)
- 詳細設計書: [issue-5241-design-detail.md](./issue-5241-design-detail.md)
- モード: `standard`（スプリントの課題が 4 件あり、取得の部品 `Fetcher` のシグネチャを変えるため）

## 修正対象

詳細設計書の「モジュールマップ」と、構成要素ごとの関数の仕様から転記する。

| ファイル | 変える中身 |
| --- | --- |
| `plugins/ndf/src/ndf/domains/relay/wrapper_fetch.py` | `start_thread` と `Fetcher._run_one`・`Fetcher.run_pending` を新設する。`Fetcher.__init__` に走らせ方 `start`（既定は `start_thread`）を足し、`put`・`_work`・`close` を変える。型の別名 `Start`・`Job` を置く |
| `plugins/ndf/tests/support/relay_children.py` | `FakeWall`・`no_start`・`FetchingChild` を新設し、`run_wrapper` に `manual_fetch` を足す |
| `plugins/ndf/tests/domains/relay/test_relay_wrapper_guard.py` | `_refetched` と対象の 4 つのテストを、スレッドと `threading.Event` を使わない形にする。読む順のテストを新設する |
| `plugins/ndf/tests/domains/relay/test_wrapper_fetch.py` | `_Host` を `start` の差し替えで書き直し、`put` のテストを新設する |
| `plugins/ndf/pyproject.toml`・`plugins/ndf/uv.lock` | NDF の開発用の依存（`[dependency-groups]` の `dev`）に pytest-repeat を足す（要求の検証手段の 100 回の繰り返し）。NDF のテストは `plugins/ndf` の環境で流れ、根の `pyproject.toml` はその環境に入らない |

見込みの行数は追加と削除の和である。工程が書く `issues/issue-*` と、再生成で作るロックファイル `plugins/ndf/uv.lock` は数えない。数えるコマンドは次のとおりである。

```bash
git diff --shortstat <ベース>...HEAD -- . ':(exclude)issues/issue-*' ':(exclude)plugins/ndf/uv.lock'
```

## タスク分解

分け方と順番の理由: 種類は不具合なので、最初に落ち方を再現する手段を置く。落ちるのはスレッドの前後が OS に左右されるときだけで、今のコードでは毎回落ちる再現のテストを書けない。そのため、要求の検証手段の 100 回の繰り返しを打てるようにすることを最初のタスクにし、今のテストが繰り返しの中で落ちうることを確かめる。次に、本番の部品 `Fetcher` に走らせ方を差し替えるインターフェースを作る（詳細設計の依存の向きで、テストの補助がこのインターフェースを使うため）。続いて補助を足し、最後に対象のテストを補助の上へ書き換える。どのタスクも、終えた時点で中継のテストがすべて通る。

### Task 1: 100 回の繰り返しを打てるようにし、今の落ち方を再現する

- **対象ファイル:** `plugins/ndf/pyproject.toml`・`plugins/ndf/uv.lock`
- **変更内容:** NDF の開発用の依存（`[dependency-groups]` の `dev`）に pytest-repeat を足し、`plugins/ndf/uv.lock` を作り直す
- **満たす受け入れ条件:** 無し（条件 4 の確かめの手段を用意する）
- **進め方:** テスト駆動にしない（依存の追加だけで、振る舞いを持たない）。足した後、今の形で落ちうるかを確かめるため、書き換える対象の 4 つのテストを 100 回ずつ、1 回の pytest の起動で打って記録する。4 つは、上限の行を取り直しで確かめる 2 つ（条件 1・2）と、取得の完了を待たずに見回りが続くテスト、取り直した使用率が 100% の間は従量課金の接続に留まるテストである。コマンドは次のとおりで、条件 4 の確かめ（要求仕様書の検証手段の「テスト（繰り返し）」。条件 1・2 の 2 つだけを指定する）とは対象が違う: `cd plugins/ndf && uv run --frozen --project . pytest -q --count 100 tests/domains/relay/test_relay_wrapper_guard.py::test_4404_a_limit_line_confirmed_by_the_refetch_switches tests/domains/relay/test_relay_wrapper_guard.py::test_4404_a_limit_line_refuted_by_the_refetch_keeps_the_account tests/domains/relay/test_relay_wrapper_guard.py::test_d4_a_fetch_that_waits_does_not_stop_the_patrol_or_the_relay tests/domains/relay/test_relay_wrapper_guard.py::test_d8_d11_a_fetch_that_returns_100_keeps_the_patrol_on_metered`。落ちなかったときも、その回数と結果を記録して次へ進む

### Task 2: 取得の部品に走らせ方のインターフェースと溜まった仕事を流すメソッドを足す

- **対象ファイル:** `plugins/ndf/src/ndf/domains/relay/wrapper_fetch.py`・`plugins/ndf/tests/domains/relay/test_wrapper_fetch.py`
- **変更内容:** 詳細設計の「取得の部品」の関数の仕様のとおり（設計書の決定 1・3）。`_Host` は `Fetcher(fetch, start=…)` で起動を止め、`run_jobs` は `run_pending` を呼ぶ
- **満たす受け入れ条件:** 5241:5・5241:6
- **進め方:** `_work` を切り出す前に、今の振る舞いを固定するテストを置く → 失敗するテスト → 通す最小の実装 → 整理。
  - **振る舞いを固定するテスト（変更前に書き、今のコードで通ることを確かめてからコミットする）:** `_work` の切り出しと `close` の待ち方の変更で壊れうる振る舞いのうち、既存のテストが確かめていない 2 つを固定する。どちらも `test_wrapper_fetch.py` に置き、スレッドを起動せず、本物の時間も待たない
    - 取得の関数が例外を投げても、その例外がアカウント名と組で返りのキューに入り、後に溜まった取得も流れる。偽の取得は 1 つ目のアカウントで例外を投げ、2 つ目のアカウントでは使用率を返す。2 つを `put` して溜まった仕事を流し、`results()` が `[(1 つ目の名前, 投げた例外), (2 つ目の名前, 使用率)]` を返すことを確かめる。既存の `test_failed_fetches_are_written_as_one_row_and_the_name_becomes_free` は返りのキューへ例外を直接入れるので、この振る舞いを確かめていない
    - `close` は取得の門（`FetchGate`）を閉じてから、起動済みのスレッドを `accounts.fetch_wait()` の秒を上限に待つ。偽のスレッドには、起動しない `threading.Thread` の子クラスで `join` を差し替えたものを使い、`join` の中では、門の状態を変えない `gate.may_get()` の戻り値と、渡された上限を記録するだけにする。`close()` が返った後に、記録した `may_get()` が偽（`join` の時点で門が閉じていた）であることと、上限が `accounts.fetch_wait()` の値であることを確かめる。`join` の中で `gate.begin_refresh()` を使ってはならない。門が開いている間に呼ぶと更新の予約が 1 つ残り、その後の `FetchGate.close()` が予約の解除を待ち続ける。そのため、`close` が門を閉じる前に `join` を呼ぶ誤りでは、テストが失敗を返さずに止まる。`may_get()` なら、順序を誤っても `close()` は返り、アサーションで失敗する。`threading.Thread` の子クラスにするのは、変更後の `close` が `thread` が `threading.Thread` のときだけ待つためで、変更の前後で同じテストが通る。既存の `test_r1_7_the_fetch_thread_is_closed_when_the_loop_raises` は取得のスレッドを起動する前に止めるので、待つ側を確かめていない
  - **検証結果の記録:** 例外の包み方の 2 つは、別々の根拠で確かめて別々に記録する。`accounts.LOCK_BUSY` を `accounts.Busy` へ変えることは、既存の保留のテスト（`test_c8_…` の 4 つ）が変更後も通ることで確かめる。取得の関数が投げた例外を返りのキューへ渡すことは、上の例外のテスト（取得の関数が実際に例外を投げる）が変更後も通ることで確かめる。保留のテストが通ったことを、例外を渡す処理の根拠にしない
  - **失敗するテスト**は次の 4 つである
  - `put` が `start` へ `_work` を 1 回だけ渡し取得を呼ばずに返る
  - `run_pending` が溜まった仕事を流して数を返す
  - `close` の後は何も流さない
  - `start` が `None` を返した `Fetcher` の `close` が待たずに返る

### Task 3: ラッパーのテストの補助に偽の壁時計と取得を流す偽の子を足す

- **対象ファイル:** `plugins/ndf/tests/support/relay_children.py`
- **変更内容:** 詳細設計の「ラッパーのテストの補助」の関数の仕様のとおり（決定 2）
- **満たす受け入れ条件:** 5241:3
- **進め方:** 失敗するテスト → 通す最小の実装 → 整理。補助のテストは `test_relay_wrapper_guard.py` に置く（補助だけのテストのファイルは今無いため）。失敗するテストは次の 3 つである
  - `FakeWall` の `advance` と `now`
  - `manual_fetch` で返る `w.fetcher.thread` が `None`
  - `fetch` を渡さずに `manual_fetch` を真にすると落ちる

### Task 4: 上限の取り直しのテストを、流す時点をテストが決める形にする

- **対象ファイル:** `plugins/ndf/tests/domains/relay/test_relay_wrapper_guard.py`
- **変更内容:** 詳細設計の「対象のテスト」の関数の仕様のとおり。`_refetched`・2 つの `test_4404_…`・`test_d8_d11_…`・`test_d4_…` を書き換える。読む順のテスト `test_4404_the_limit_check_reads_the_refetch_in_either_order` を新設する
- **満たす受け入れ条件:** 5241:1・5241:2・5241:3・5241:4・5241:5・5241:6
- **進め方:** 読む順のテストを先に書く。`_limit_by_api` の中の 2 つの読み取りの順を逆にした実装で落ちることを確かめてから戻す → 4 つのテストを書き換える → 整理。最後に条件 1・2 のテストを、要求仕様書の検証手段の「テスト（繰り返し）」のコマンド（条件 1・2 の 2 つをノード ID で指定する）で 100 回ずつ打ち、100 回とも通ることを確かめる。条件 3 は、レビューする人がテストと補助を読んで確かめる。確かめるのは、スレッド・`threading.Event` の待ち・sleep・`time.time()` が無いことである

## レビューの単位

分け方の理由: 課題 1 つを 1 つの単位にする。見込みの差分は `plugins/ndf/uv.lock` を除いて 330 行で、目安の 400 行に収まる。`relay_children.py` は #2588 の単位も触る。こちらが触るのは `run_wrapper` と新しい補助で、#2588 は `make_settings` である。名前が交わらないので依存を置かず並列に流す。

| 単位 | 含むタスク | 満たす受け入れ条件 | 見込みの差分の行数 | 実行順 | 先に要る単位 | マージの順 | 実際の行数 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 取り直しの順序をテストが決める | Task 1・2・3・4 | 5241:1・5241:2・5241:3・5241:4・5241:5・5241:6 | 332 | 1 | 無し | 4 |  |

## 並列と直列

| 実行順 | この実行順の単位 | 並列に流れる単位（依存が無く、触るファイルが重ならない） | 直列に残す依存と理由 |
| --- | --- | --- | --- |
| 1 | 取り直しの順序をテストが決める | 取り直しの順序をテストが決める: 切り替えの閾値を 80% にする（#2588）、uv.lock ごとの環境で起動する（#4006）、走っているプロセスのロック（#4006）、使われなくなった環境の片付け（#4006）、来歴の記録とロックのファイル（#5160）、保存先の見分けと用意（#5160） | 無し |

## リファクタリングの時機

| 時機 | 対象 | 理由 |
| --- | --- | --- |
| 実装の前（準備のリファクタリング） | しない | 触るコードのファイルは `wrapper_fetch.py`（171 行）、`relay_children.py`（312 行）、`test_relay_wrapper_guard.py`（520 行・テスト 20 件）、`test_wrapper_fetch.py`（114 行・テスト 4 件）。同じファイルを触るタスクは最大で 4 つのうち 2 つ（`test_relay_wrapper_guard.py`）。どれも 600 行を下回り、`Fetcher` のインターフェースの追加は今の `_work` の中身を `_run_one` へ切り出すだけで済む |
| 実装の中 | 各タスクで行う | `tdd-cycle` のリファクタリングのステップ |
| スプリントの終わり（cross-refactoring） | `plugins/ndf/tests/support/relay_children.py` | #2588 の単位（`make_settings`）と #5241 の単位（`run_wrapper`・`FakeWall`・`FetchingChild`）が同じ補助のファイルを触る。単位をまたいで、ラッパーのテストの設定と時計の組み立てに重複が出ていないかを見る |

## リスクと対処

| リスク | 対処 |
| --- | --- |
| 取り直しを流す回（`run_at`）を誤ると、取り直しが流れないまま偽の子が終わる | テストは毎回同じ形で落ちる（設計書の「影響と危険」）。落ちたら回を直す。補助の側では検出しない |
| Task 1 の繰り返しで今のテストが 1 回も落ちず、再現を確かめられない | 回数と結果を記録して進む。直した後の確かめは、読む順のテスト（2 つの読み取りの順を逆にすると毎回落ちる）で行う |

## 完了の定義

- [ ] 受け入れ条件（5241:1〜5241:6）をすべて満たし、条件ごとに確かめ方と結果が対応している
- [ ] 条件 1・2 のテストを `pytest --count 100` で打ち、100 回とも通った結果を PR に書いた
- [ ] 中継のテスト（`plugins/ndf/tests/domains/relay`）がすべて通る
