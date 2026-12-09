# #4044: 通常の起動と再起動も、実行中の行を持つレーンを数える

受け入れ条件のハッシュ値: #4044=8e91e40fff12

## 関連リンク

- 要求仕様: [issue-4044-requirements.md](./issue-4044-requirements.md)。受け入れ条件は番号で指す
- 設計書: [issue-4044-design.md](./issue-4044-design.md)、詳細設計書: [issue-4044-design-detail.md](./issue-4044-design-detail.md)。言葉の意味は設計書の「用語」にある
- モード: `standard`（サブコマンドを 1 つ足し、起動の判定と計画の索引の形を変える）

## 修正対象

関数ごとの仕様は詳細設計書の「地図」と構成要素のセクションが持つ。パスは `plugins/ndf/` からの相対である（`docs/specifications/` はリポジトリの根から）。

| ファイル | 変える中身 |
| --- | --- |
| `src/ndf/domains/relay/hub.py` | 通常の起動と再起動も要求の `held` を数え、レーンの名前の通常の起動を断る |
| `src/ndf/progress/store.py` | 索引に書く接続先を作って解く。読み取り専用の開き方を足す |
| `src/ndf/progress/lane/machine.py`・`src/ndf/progress/plan/run.py` | 索引をバージョン 2 にし、索引の計画からレーンの名前を作る |
| `src/ndf/progress/plan/cli.py`・`src/ndf/progress/lane/launch.py` | サブコマンド `ndf lanes seats` を足す |
| `contracts/schemas/io/lanes.args.schema.json`・`contracts/schemas/io/lanes.result.schema.json`・`docs/contracts/commands.md` | `seats` の引数と結果を足す（引数の規約と一覧は生成） |
| `src/ndf/domains/relay/seats.py`（新設）・`subcommand.py`・`cli.py` | レーンの名前を読み、要求の `held` と結果の `warnings` に載せる |
| `contracts/limits/relay.seats.json`（新設） | 読む秒の上限 |
| `docs/specifications/ndf-parallel-machine-plan-limit.md`・`skills/development-workflow/references/relay.md` | 直した後の振る舞いに合わせる |
| `tests/domains/relay/test_relay_hub.py`・`test_relay_cli.py` | 上の変更を確かめる |
| `tests/progress/test_store_sqlite.py`・`test_lane_machine.py`・`test_plan.py` | 上の変更を確かめる |
| `tests/progress/test_lane_launch.py` | `by_name` の観点を足すために、設計書の「設計の結果」に無いこのファイルを足す |

## タスク分解

テストの範囲は次のコマンドである。

```bash
uv run --frozen --project . --all-extras pytest plugins/ndf/tests/domains/relay plugins/ndf/tests/progress -q -n 4
```

### Task 1: 通常の起動と再起動も、ハブが要求の held を数える

- **対象ファイル:** `plugins/ndf/src/ndf/domains/relay/hub.py`、`plugins/ndf/tests/domains/relay/test_relay_hub.py`
- **変更内容:** 詳細設計書の「リレーハブ」のとおりに、`_spawn_admitted`・`restart`・`handle` とモジュールの説明を直す。現状固定テスト `test_a_restart_ignores_held_names_in_the_request` は書き替える
- **満たす受け入れ条件:** 1、2、3、5
- **進め方:** 再現のテスト（要求の `held` に止まったレーンがあっても、通常の起動と再起動が通る。今は落ちる） → 通す最小実装 → 整理。置き換えの起動と続きの起動の既存のテストは変えない

### Task 2: 索引に書く接続先を作り、読み取り専用で開く

- **対象ファイル:** `plugins/ndf/src/ndf/progress/store.py`、`plugins/ndf/tests/progress/test_store_sqlite.py`
- **変更内容:** 詳細設計書の「ステートマシンの保存」のとおりに、`index_url`・`indexed_url`・`_readonly_engine`・`_try_shared` を足し、`open_existing` に `read_only` を足す。`read_only` を渡さない呼び出しは変えない
- **満たす受け入れ条件:** 1、3
- **進め方:** 失敗するテスト → 通す最小実装 → 整理。`mode=ro` で開けない状態の挙動もテストで確かめる

### Task 3: 索引をバージョン 2 にし、索引の計画からレーンの名前を作る

- **対象ファイル:** `plugins/ndf/src/ndf/progress/lane/machine.py`、`plugins/ndf/src/ndf/progress/plan/run.py`、`plugins/ndf/tests/progress/test_lane_machine.py`、`plugins/ndf/tests/progress/test_plan.py`
- **変更内容:** 詳細設計書の「マシンの数え方」のとおりに、`read_indexed`・`machine_seats`・`_place` を足し、`index_plan`・`indexed`・`launch_lane`・`_relaunch` を直す
- **満たす受け入れ条件:** 1、3、5
- **進め方:** バージョン 1 の索引を起動の許可が数えることを固定するテスト → 失敗するテスト → 通す最小実装 → 整理

### Task 4: ndf lanes seats を足す

- **対象ファイル:** `plugins/ndf/src/ndf/progress/plan/cli.py`、`plugins/ndf/src/ndf/progress/lane/launch.py`、`plugins/ndf/contracts/schemas/io/lanes.args.schema.json`、`plugins/ndf/contracts/schemas/io/lanes.result.schema.json`、`plugins/ndf/docs/contracts/commands.md`、`plugins/ndf/tests/progress/test_plan.py`、`plugins/ndf/tests/progress/test_lane_launch.py`
- **変更内容:** 詳細設計書の「サブコマンド ndf lanes seats」のとおりに作る。引数の規約と `commands.md` は `ndf check --write-spec` で作り直す
- **満たす受け入れ条件:** 1、3
- **進め方:** 失敗するテスト → 通す最小実装 → 整理。`ndf lanes seats` 1 回の秒を測り、単位の PR に残す

### Task 5: 頼む側がレーンの名前を読み、要求の held に載せる

- **対象ファイル:** `plugins/ndf/src/ndf/domains/relay/seats.py`、`plugins/ndf/src/ndf/domains/relay/subcommand.py`、`plugins/ndf/src/ndf/domains/relay/cli.py`、`plugins/ndf/contracts/limits/relay.seats.json`、`plugins/ndf/tests/domains/relay/test_relay_cli.py`
- **変更内容:** 詳細設計書の「ndf relay の頼む側」と「名前の読み」のとおりに作る
- **満たす受け入れ条件:** 1、2、4、5
- **進め方:** 失敗するテスト → 通す最小実装 → 整理

### Task 6: 確定仕様と手順書を直した後の振る舞いに合わせる

- **対象ファイル:** `docs/specifications/ndf-parallel-machine-plan-limit.md`、`plugins/ndf/skills/development-workflow/references/relay.md`
- **変更内容:** 詳細設計書の「確定仕様と手順書」の表のとおりに直す
- **満たす受け入れ条件:** 6
- **進め方:** テスト駆動は適用しない（文書だけの変更）。`hub.py`・`machine.py` と読み合わせる

## レビューの単位

| 単位 | 含むタスク | 満たす受け入れ条件 | 見込みの差分の行数 | 実行順 | 先に要る単位 | マージの順 | 実際の行数 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| ハブの本数の判定 | Task 1 | 4044:1・4044:2・4044:3・4044:5 | 150 | 1 | 無し | 1 |  |
| 読み取り専用の接続 | Task 2 | 4044:1・4044:3 | 280 | 1 | 無し | 2 |  |
| 索引と計画の読み | Task 3 | 4044:1・4044:3・4044:5 | 320 | 2 | 読み取り専用の接続（索引の接続先を作る関数と、読み取り専用の開き方を使う） | 3 |  |
| lanes seats | Task 4 | 4044:1・4044:3 | 220 | 3 | 索引と計画の読み（レーンの名前を作る machine_seats を呼ぶ） | 4 |  |
| 頼む側と仕様 | Task 5・6 | 4044:1・4044:2・4044:4・4044:5・4044:6 | 380 | 4 | ハブの本数の判定（再起動の要求の held をハブが読んでから、頼む側が載せる）、lanes seats（ndf lanes seats を打って結果を読む） | 5 |  |

## 並列と直列

| 実行順 | この実行順の単位 | 並列に流れる単位（依存が無く、触るファイルが重ならない） | 直列に残す依存と理由 |
| --- | --- | --- | --- |
| 1 | ハブの本数の判定、読み取り専用の接続 | ハブの本数の判定: 読み取り専用の接続、索引と計画の読み、lanes seats<br>読み取り専用の接続: ハブの本数の判定 | 無し |
| 2 | 索引と計画の読み | 索引と計画の読み: ハブの本数の判定 | 読み取り専用の接続 → 索引と計画の読み: 索引の接続先を作る関数と、読み取り専用の開き方を使う |
| 3 | lanes seats | lanes seats: ハブの本数の判定 | 索引と計画の読み → lanes seats: レーンの名前を作る machine_seats を呼ぶ |
| 4 | 頼む側と仕様 | 頼む側と仕様: 無し | ハブの本数の判定 → 頼む側と仕様: 再起動の要求の held をハブが読んでから、頼む側が載せる<br>lanes seats → 頼む側と仕様: ndf lanes seats を打って結果を読む |

## リファクタリングの時機

| 時機 | 対象 | 理由 |
| --- | --- | --- |
| 実装の前（準備のリファクタリング） | しない | 触る大きいコードは `run.py`（959 行）・`plan/cli.py`（951 行）・`store.py`（797 行）で、それぞれ触るのは 6 タスク中 1 タスク。複数のタスクが触るのは `test_plan.py`（2 タスク）だけである。テストの関数は `test_relay_hub.py` 73・`test_relay_cli.py` 56・`test_plan.py` 61・`test_lane_machine.py` 31・`test_store_sqlite.py` 13 件ある |
| 実装の中 | 各タスクで行う | `tdd-cycle` のリファクタリングのステップ |
| スプリントの終わり（cross-refactoring） | `domains/relay/seats.py` と `domains/relay/pending.py`、`progress/lane/machine.py` の `read_lanes` と `read_indexed` | どちらも同じ形の処理（サブコマンドを打って型にする・読めない計画を行にする）が並ぶ。後者は `read_indexed` が足す形で、起動の許可の側と `ndf lanes seats` の側をまたぐ |

## リスクと対処

| リスク | 対処 |
| --- | --- |
| PR https://github.com/devbasex/ai-plugins/pull/4997 が先にマージされ、`store.open_existing` と `machine.py` の形が変わる（2026-12-01 の時点で開いていて main と衝突中） | Task 2・3 の始めにマージの有無を確かめる。マージ済みなら、その `open_existing`・`read_peer` の形に乗せ、読む関数を 2 つ作らない |
| `ndf lanes seats` が `relay.seats`（30 秒）に収まらない | Task 4 で秒を測って単位の PR に残す |

## 切り戻し手順

- スプリントの PR のマージの前は、スプリントブランチを破棄すれば戻る
- マージの後は revert の PR で戻す。バージョン 2 の索引は `plan_id`・`cwd`・`plan` を持つので、戻した後の起動の許可も読める。旧いコードの `machine.py` の `_read_index` は `version` を確かめず、この 3 項目だけを確かめる

## 完了の定義

- [ ] 受け入れ条件 1〜6 をすべて満たし、条件ごとに検証手段と結果が対応している
- [ ] PR の CI（テスト・静的解析・依存の向き）が通る
