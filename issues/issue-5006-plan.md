# #5006: レーンの Pull Request の衝突と遅れを、工程が止まる前にオーガナイザーへ知らせる

受け入れ条件のハッシュ値: #5006=4217bde1b568

## 関連リンク

- 要求仕様: [issue-5006-requirements.md](./issue-5006-requirements.md)（課題 https://github.com/devbasex/ai-plugins/issues/5006 ）。受け入れ条件は `5006:<番号>` で指す。番号は要求仕様書の受け入れ条件の番号である
- 設計書: [issue-5006-design.md](./issue-5006-design.md)。詳細設計書は [issue-5006-design-detail.md](./issue-5006-design-detail.md)。関数の仕様・異常系・単体テストの観点は詳細設計書にある
- モード: `standard`（新しい種類の知らせと `ndf lanes status` の項目を足し、プロジェクトの設定の項目も足すため）

## 修正対象

詳細設計書の「地図」から引き写す。設計書の「設計の結果」にある `plugins/ndf/src/ndf/progress/plan/cli.py` は、詳細設計書の地図のとおり変えない（`_cmd_status` は `status_of` の返りをそのまま出す）。

| ファイル | 変える中身 |
| --- | --- |
| `plugins/ndf/src/ndf/adapters/github_pulls.py` | `base_status_selection`・`BaseStatus`（`from_graphql`）を新設する |
| `plugins/ndf/src/ndf/adapters/github.py` | `GitHub.base_statuses` を新設する |
| `plugins/ndf/src/ndf/progress/plan/base_watch.py`（新設） | `Target`・`Relation`・`Watched` と、`targets`・`threshold`・`github_reader`・`read_statuses`・`classify`・`watch` |
| `plugins/ndf/src/ndf/progress/plan/run_acts.py` | 定数 `BASE_BEHIND`・`BASE_FIELD` を新設する |
| `plugins/ndf/src/ndf/progress/plan/run_snapshot.py` | `Snapshot` に項目を足し、`with_base` を新設する |
| `plugins/ndf/src/ndf/progress/plan/run.py` | `observe`・`withdraw_report` の責務を変える。定数 `NOTICE_FIELDS`・`NOTICE_REASONS`・`WITHDRAW_REASONS` |
| `plugins/ndf/src/ndf/progress/plan/run_decide.py` | `_notice_bases`・`_base_withdrawable` を新設し、`_withdrawable`・`_after_withdraw`・`decide` の責務を変える |
| `plugins/ndf/src/ndf/progress/plan/status_view.py` | `_base_items` を新設し、`status_of` がレーンの項目に `base` を載せる |
| `plugins/ndf/contracts/limits/parallel-run.base-behind.json`（新設） | 遅れとみなすコミット数の既定 200 |
| `plugins/ndf/contracts/schemas/project-workflow.schema.json` | `workflow.base_behind_commits`（1 以上の整数・省ける） |
| `plugins/ndf/contracts/schemas/io/lanes.result.schema.json` | `items` の要素に `base`（object・任意） |
| `plugins/ndf/docs/contracts/commands.md` | `ndf check --write-spec` で作り直す。手で書かない |
| `plugins/ndf/skills/development-workflow/references/parallel.md` | `ndf lanes wait` の知らせの表に `base_behind` の行を足す |
| `plugins/ndf/tests/adapters/test_github_base_status.py`（新設） | アダプタのクエリの組み方と返りの詰め方 |
| `plugins/ndf/tests/progress/test_plan_run_base.py`（新設） | 判定・開閉・`ndf lanes status` の `base`・問い合わせの回数 |

見込みの行数は追加と削除の和である。工程が書く `issues/issue-*` と、`ndf check --write-spec` で作り直す `commands.md` は数えない（`git diff --shortstat <ベース>...HEAD -- . ':(exclude)issues/issue-*' ':(exclude)plugins/ndf/docs/contracts/commands.md'`）。

## タスク分解

### Task 1: 今の知らせと `ndf lanes status` の項目を固定する退行テスト
- **対象ファイル:** `plugins/ndf/tests/progress/test_plan_run_base.py`
- **変更内容:** Pull Request の無いレーンと、Pull Request はあるが衝突も遅れも無いレーンを持つ計画で、判断が起動と止まりの知らせだけを返し、`ndf lanes status` のレーンの項目が今のキーだけを持つことを縛るテストを足す
- **満たす受け入れ条件:** 無し（以後のタスクで、今の 3 種類の知らせと項目が変わらないことを確かめるためのもの。5006:10 は既存の `pytest plugins/ndf/tests/progress -k "stall or launch"` の 318 件で確かめる）
- **進め方:** 今の振る舞いで通るテストを書いてコミットする

### Task 2: 番号の並びの衝突の状態と遅れを 1 回の GraphQL で読む
- **対象ファイル:** `plugins/ndf/src/ndf/adapters/github_pulls.py`・`plugins/ndf/src/ndf/adapters/github.py`・`plugins/ndf/tests/adapters/test_github_base_status.py`
- **変更内容:** `base_status_selection`・`BaseStatus.from_graphql`・`GitHub.base_statuses`（詳細設計書の「GitHub のアダプタ」、設計書の決定 1・4）。書き込みの関数は呼ばない
- **満たす受け入れ条件:** 5006:8
- **進め方:** 失敗するテスト（番号 3 つで送信が 1 回でエイリアスが 3 つ・番号 0 個で送信しない・`UNKNOWN` は `mergeable` が None・`baseRef` が null なら `behind` が None・送信の失敗は `GitHubError`）→ 通す最小実装 → 整理

### Task 3: 実行中のレーンの衝突と遅れを判定する
- **対象ファイル:** `plugins/ndf/src/ndf/progress/plan/base_watch.py`・`plugins/ndf/src/ndf/progress/plan/run_acts.py`・`plugins/ndf/contracts/limits/parallel-run.base-behind.json`・`plugins/ndf/contracts/schemas/project-workflow.schema.json`・`plugins/ndf/tests/progress/test_plan_run_base.py`
- **変更内容:** `base_watch` の型と関数、知らせの種類の定数 `BASE_BEHIND`・`BASE_FIELD`、閾値の既定 200 と、プロジェクトの設定 `workflow.base_behind_commits`（詳細設計書の「ベースブランチの遅れの判定」、設計書の決定 3・4）
- **満たす受け入れ条件:** 5006:4・5006:9
- **進め方:** 失敗するテスト（衝突は `conflicting`・遅れ 200 は `behind`・199 は該当なし・設定の 50 で遅れ 50 は `behind`・`pr` の無いレーンは対象外・同じリポジトリの 3 本で読み取りが 1 回・2 つのリポジトリで 2 回・片方のリポジトリの失敗はそのリポジトリのレーンだけを読めない側へ）→ 通す最小実装 → 整理

### Task 4: 読み直しで読み、ベースブランチの遅れの知らせを開き閉じる
- **対象ファイル:** `plugins/ndf/src/ndf/progress/plan/run_snapshot.py`・`plugins/ndf/src/ndf/progress/plan/run.py`・`plugins/ndf/src/ndf/progress/plan/run_decide.py`・`plugins/ndf/tests/progress/test_plan_run_base.py`
- **変更内容:** `Snapshot` の項目と `with_base`、`observe` が DB の接続を閉じてから GitHub を読み写しへ載せる、`withdraw_report` と閉じる理由、`_notice_bases`・`_base_withdrawable`・`_withdrawable`・`_after_withdraw`・`decide`（詳細設計書の「読み直し」と「判断」、設計書の決定 2・4）
- **満たす受け入れ条件:** 5006:1・5006:3・5006:5・5006:6・5006:7・5006:10
- **進め方:** 失敗するテスト（衝突で `base_behind` を 1 回だけ開く・遅れが 400 へ増えても開き直さない・解けたら、実行中でなくなったら、Pull Request が閉じたら閉じる・遅れから衝突へ変わると閉じてから開く・問い合わせの失敗と `UNKNOWN` の回は開きも閉じもせず起動と止まりの知らせは同じ回に出る・同じリポジトリの 3 本で GitHub の呼び出しが 1 回）→ 通す最小実装 → 整理。既存の `-k "stall or launch"` の 318 件と Task 1 のテストが通ることを確かめる

### Task 5: `ndf lanes status` に開いている知らせから `base` を出す
- **対象ファイル:** `plugins/ndf/src/ndf/progress/plan/status_view.py`・`plugins/ndf/contracts/schemas/io/lanes.result.schema.json`・`plugins/ndf/docs/contracts/commands.md`・`plugins/ndf/skills/development-workflow/references/parallel.md`・`plugins/ndf/tests/progress/test_plan_run_base.py`
- **変更内容:** `_base_items` と `status_of` の `base`、結果のスキーマの `base`、`ndf check --write-spec` での規約の文書の作り直し、オーガナイザーの手順書の知らせの表の `base_behind` の行（詳細設計書の「計画の状態」と「規約と手順書」、設計書の決定 5）
- **満たす受け入れ条件:** 5006:2
- **進め方:** 失敗するテスト（衝突の知らせがあるレーンに `base` が番号と `conflicting` で載り GitHub のテストダブルは呼ばれない・遅れの知らせで `behind` と 200・知らせの無いレーンに `base` が無い・知らせが閉じると消える・`state` が別の値ならスキーマの検査で落ちる）→ 通す最小実装 → 整理

## レビューの単位

（`ndf plan units render` が単位のファイルから表を作る。手で書かない）

| 単位 | 含むタスク | 満たす受け入れ条件 | 見込みの差分の行数 | 実行順 | 先に要る単位 | マージの順 | 実際の行数 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 退行テストとアダプタ | Task 1・2 | 5006:8 | 230 | 1 | 無し | 2 |  |
| 遅れの判定 | Task 3 | 5006:4・5006:9 | 330 | 2 | 退行テストとアダプタ（base_watch が GitHub.base_statuses を呼び、同じ test_plan_run_base.py を触る） | 4 |  |
| 知らせの開閉 | Task 4 | 5006:1・5006:3・5006:5・5006:6・5006:7・5006:10 | 340 | 3 | 遅れの判定（observe が base_watch.watch を呼び、判断が BASE_BEHIND を読み、同じ test_plan_run_base.py を触る） | 5 |  |
| lanes status の表示 | Task 5 | 5006:2 | 100 | 4 | 知らせの開閉（status_of が開いている base_behind の知らせを読み、同じ test_plan_run_base.py を触る）、工程の一覧の原因（#5009。同じ commands.md を ndf check --write-spec で作り直す） | 6 |  |

## 並列と直列

（同じく `render` が作る）

| 実行順 | この実行順の単位 | 並列に流れる単位（依存が無く、触るファイルが重ならない） | 直列に残す依存と理由 |
| --- | --- | --- | --- |
| 1 | 退行テストとアダプタ | 退行テストとアダプタ: サブエージェントの終わりの判定（#4635）、工程の一覧の原因（#5009） | 無し |
| 2 | 遅れの判定 | 遅れの判定: サブエージェントの終わりの判定（#4635）、工程の一覧の原因（#5009） | 退行テストとアダプタ → 遅れの判定: base_watch が GitHub.base_statuses を呼び、同じ test_plan_run_base.py を触る |
| 3 | 知らせの開閉 | 知らせの開閉: サブエージェントの終わりの判定（#4635）、工程の一覧の原因（#5009） | 遅れの判定 → 知らせの開閉: observe が base_watch.watch を呼び、判断が BASE_BEHIND を読み、同じ test_plan_run_base.py を触る |
| 4 | lanes status の表示 | lanes status の表示: サブエージェントの終わりの判定（#4635） | 知らせの開閉 → lanes status の表示: status_of が開いている base_behind の知らせを読み、同じ test_plan_run_base.py を触る<br>工程の一覧の原因（#5009） → lanes status の表示: 同じ commands.md を ndf check --write-spec で作り直す |

## リファクタリングの時機

| 時機 | 対象 | 理由 |
| --- | --- | --- |
| 実装の前（プレリファクタリング） | しない | 触るコードの大きいファイルは `run.py` 991 行・`github.py` 990 行・`run_decide.py` 972 行で、どれも足す関数を置く場所が決まっている（詳細設計書の地図）。5 タスクのうち同じファイルを触る割合が最も高いのは新設の `test_plan_run_base.py` の 4 タスク（80%）で、コードのファイルはどれも 1 タスクだけが触る（20%）。覆うテストは既存の `-k "stall or launch"` の 318 件 |
| 実装の中 | 各タスクで行う | `tdd-cycle` のリファクタリングのステップ |
| スプリントの終わり（cross-refactoring） | `run_decide.py` の `_notice_bases`・`_base_withdrawable` と、既存の止まりの知らせを開き閉じる処理 | 設計書の決定 2 で同じ開閉の型に種類を 1 つ足すため、知らせを 1 回だけ開きキーが消えたら閉じる処理が種類ごとに並ぶ |

## リスクと対処

| リスク | 対処 |
| --- | --- |
| 読み直しの GraphQL の利用量が、計画を流す間 1 分にリポジトリの数だけ増える（設計書の「影響と危険」） | Task 4 で同じリポジトリのレーンの読み取りが 1 回にまとまることをテストで縛る |
| `commands.md` は #5009（ https://github.com/devbasex/ai-plugins/issues/5009 ）も作り直す | Task 5 の単位を #5009 の単位の後に流し、後の単位が `ndf check --write-spec` で作り直す |

## 完了の定義

- [ ] 受け入れ条件 5006:1〜10 をすべて満たし、条件ごとに検証手段と結果が対応している
- [ ] `standard` の検証の段階（`quality-gates`）を通している
