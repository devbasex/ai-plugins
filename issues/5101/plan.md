# #5101: レーンの中ほどにある未着手の作業を、1 回の `lane add --replace` で別のレーンへ移す

受け入れ条件のハッシュ値: #5101=00a363b001a3

## 関連リンク

- 要求仕様: [issue-5101-requirements.md](requirements.md)。受け入れ条件は番号で指す
- 設計書: [issue-5101-design.md](design.md)、詳細設計書: [issue-5101-design-detail.md](design-detail.md)
- モード: `standard`（公開インタフェース（`lane add --replace` の受け付ける入力と断りの文）と保存の形を変える機能追加で、触るファイルが 21 あるため）

## 修正対象

詳細設計書の「地図」からコピーする。

| ファイル | 変える中身 |
| --- | --- |
| `plugins/ndf/src/ndf/progress/store.py` | 新しく作る表の版を 3 にする。版 2 の保存先は開いても書き換えず、後ろの行の after を要る書き込みと同じトランザクションで、旧版の操作を締め出してから版の値だけ書き換える（`SCHEMA_VERSION`・`ensure_schema`・`open_existing`・`migrating`・`read_version`・`MigrationNeeded`・`MigrationBusy`） |
| `plugins/ndf/src/ndf/progress/lane/__init__.py` | 計画が記録した表の版 2 と 3 のどちらも受ける。違反をキーで比べる。`tail_refs`・`Fresh`・`RuleError`・`plan_findings` を公開する（`TABLE_VERSIONS`・`format_check`・`checked_write`・`cancel_row`・`rules` からの取り込みの並び） |
| `plugins/ndf/src/ndf/progress/lane/types.py` | レーンの設定に後ろの行の after（`tail_after`）を持たせる（`LaneSpec`・`ScopeChange`） |
| `plugins/ndf/src/ndf/progress/lane/fold.py` | 後ろの行の after を初期値の空と `lane_changed` の置き換えで畳み込む（`_spec`・`_changed_spec`・`_scope_change`） |
| `plugins/ndf/src/ndf/progress/lane/rules.py` | 待ち・起動の順・輪の検査・I18・I38 で後ろの行の after を読む（`tail_refs`・`_tail_walk`・`_tail_referenced`・`_cycle_graph`・`_cycle_text`・`_row_depth`・`plan_findings` を新設、`implementation_wait`・`_order_graph`・`_after_errors`・`plan_errors`・`change_errors`・`wakeable_lanes` を変更） |
| `plugins/ndf/src/ndf/progress/plan/__init__.py` | `--replace` の書き分けと表の版の確かめ、`move` の I39、作業の名前の案内、違反のキーでの比べ、計画に実際の表の版を記録すること（`_replace_afters`・`_add_lane`・`move_row`・`resolve_after`・`_plan_errors`・`_new_errors`・`_errors_now`・`plan_payload`・`create_plan`） |
| `plugins/ndf/src/ndf/progress/plan/cli.py` | 書き込みが移行を要したら、締め出したトランザクションの中で走らせ直す。SQLite では通知を待つ間に保存先を開いたままにしない（`_dispatch`・`_cmd_wait`） |
| `plugins/ndf/src/ndf/progress/plan/run_order.py` | 既定の順序を足すかの判定で、違反をキーで比べる（`_adds_errors`） |
| `plugins/ndf/src/ndf/progress/plan/status_view.py` | レーンの要素に `tail_after` を載せる（`_lane_items`） |
| `plugins/ndf/src/ndf/progress/plan/touches.py` | 後ろの行の after の変更も順序の変更として数える（`_compared_pairs`） |
| `plugins/ndf/tests/progress/test_plan_lane_add.py` | `--replace` の受け入れ条件 1〜8 と、隣り合う作業・移した先をもう一度移す場合 |
| `plugins/ndf/tests/progress/test_plan.py` | `move` の I39、入口ごとの輪の断りの文、`status` の表示と版を書き換えないこと、比べ直し、表の版 2 の保存先からの `start --resume`、計画に記録する表の版、通知を待つ間のロック |
| `plugins/ndf/tests/progress/test_lane.py` | 輪の検査、I18・I38、畳み込み |
| `plugins/ndf/tests/progress/test_lane_order.py` | 待ちの判定と起動の並び |
| `plugins/ndf/tests/progress/test_store.py` | 開いても版を書き換えないこと、移行と旧版の締め出し、読むだけの経路での版 2 |
| `plugins/ndf/skills/issue-plan-strategy/references/parallel-plan.md` | 決まり I18・I21・I38・I39 と後ろの行の after の説明 |
| `plugins/ndf/skills/issue-plan-strategy/references/sprint-plan.md` | `--replace` で中ほどの作業を移せること |
| `plugins/ndf/skills/development-workflow/references/parallel.md` | 実装の待ちが後ろの行の after も待つこと |
| `plugins/ndf/skills/development-workflow/references/parallel-checks.md` | I21 の断りの文の読み方と直し方 |
| `plugins/ndf/docs/contracts/commands.md` | `status` の `tail_after`、`lane add --replace`・`move` の断り |
| `docs/glossary/glossary.json` | 「後ろの行の after」の追加、「実装の待ち」の意味の変更 |
| `docs/glossary/ndf-parallel.md`・`docs/glossary.md` | `ndf records glossary render` が作り直す |

## タスク分解

### Task 1: 今の `--replace` と輪の検査の振る舞いを退行テストで縛る

- **対象ファイル:** `plugins/ndf/tests/progress/test_plan_lane_add.py`、`plugins/ndf/tests/progress/test_lane.py`
- **変更内容:** 今の振る舞いのうち、既にテストがあるものは新しいケースを足さず、既存のケースを使う。足りない確かめは、そのケースに検証の項目として足す。同じ約束を確かめる場所を 1 つに保つためである
  - 末尾の未着手の行の `--replace`: `test_plan_lane_add.py` の `test_replace_moves_the_last_row_and_repoints_the_afters_that_wait_for_it` を使う。元のレーンの `after` が変わらないことを確かめていなければ、その項目を足す
  - 先頭の未着手の行（前に終わっていない行が無い）の `--replace`: `test_replace_makes_the_rows_behind_wait_for_the_moved_work` を使う。元のレーンの `after` に移した先の行が入ることを確かめていなければ、その項目を足す
  - 実行中の行を指したときの断り: `test_replace_that_breaks_a_rule_writes_nothing` の `running` を使う
  - レーンの `after` だけの輪の断り: `test_lane.py` の `test_creation_that_breaks_a_cross_lane_rule_leaves_nothing` を使う
  - 新しく足すケースは、既存のケースに無い条件だけにする。完了した行を指したときの断り（事象が増えないこと）と、`rows` で行を書いたレーンの中ほどの行を I21 で断ることの 2 つである。どちらも `test_replace_that_breaks_a_rule_writes_nothing` の引数の組に足す
  - 中ほどの行で I21 を確かめる既存の場合（同じテストの `I21`）は Task 7 で成功に変わるので、ここでは触らず、Task 7 で輪になる別の入力へ書き換える
- **満たす受け入れ条件:** 6、7
- **進め方:** 今の振る舞いを縛るテストを書き、変える前のコードで通ることを確かめる（機能追加の最初のタスク）

### Task 2: 表の版 3 を足し、版 2 の保存先を書き換えずに使い、移行の部品を作る

- **対象ファイル:** `plugins/ndf/src/ndf/progress/store.py`、`plugins/ndf/src/ndf/progress/lane/__init__.py`、`plugins/ndf/src/ndf/progress/plan/__init__.py`（`plan_payload`・`create_plan`）、`plugins/ndf/src/ndf/progress/plan/cli.py`（`_cmd_wait`）、`plugins/ndf/tests/progress/test_store.py`、`plugins/ndf/tests/progress/test_plan.py`
- **変更内容:** 詳細設計書の「保存先の表の版」のとおり。`SCHEMA_VERSION = 3`、`IN_PLACE_FROM = 2` にし、`ensure_schema`・`open_existing` が版 2 と 3 を書き換えずに開くようにする。`migrating`・`read_version` と、例外 `MigrationNeeded`・`MigrationBusy` を新設する。`plan_payload` は保存先の実際の表の版を記録する。`_cmd_wait` は、SQLite では読み取りのたびに保存先を開いて閉じ、移行の排他に当たった回は読まずに待ちを続ける。PostgreSQL ではこれまでどおり 1 回だけ開く。`TABLE_VERSIONS` を足し、`format_check` が `table_version` 2 と 3 を受ける。確かめること: 版 2 の保存先を `status` や `start --resume` で使っても版は 2 のまま。`migrating` は、ほかのハンドルが保存先を開いている間は締め切りで `MigrationBusy` を上げ、`with` の中が例外で抜けると版の書き換えも戻す。PostgreSQL の試行は、DB の応答を差し替えて、上限に当たったときに先に取ったロックをまとめて放すことを確かめる。移行のログと断りの文に接続 URL（クエリ引数の架空のパスワードを含む）が出ない。旧版（`SCHEMA_VERSION` を 2 に差し替えた比べ）は版 3 の保存先で `StoreFormatNewer` で止まる。版 2 の保存先で作った計画は `table_version` 2 を記録する。締め切りは時計と待ちを差し替えて確かめ、本物の時間を待たない
- **満たす受け入れ条件:** 無し（要求仕様の「影響」のデータの行と、設計書の「影響と危険」の「版の混ざり」を満たす）
- **進め方:** 失敗するテスト（開いても版が変わらない・移行は締め出せたときだけで、例外なら戻る・旧版は版 3 で止まる・計画は実際の表の版を記録する）→ 通す最小実装 → 整理

### Task 3: 後ろの行の after を保存し、読み戻し、表示する

- **対象ファイル:** `plugins/ndf/src/ndf/progress/lane/types.py`、`plugins/ndf/src/ndf/progress/lane/fold.py`、`plugins/ndf/src/ndf/progress/plan/status_view.py`、`plugins/ndf/src/ndf/progress/plan/touches.py`、`plugins/ndf/tests/progress/test_lane.py`、`plugins/ndf/tests/progress/test_plan.py`
- **変更内容:** `LaneSpec.tail_after`・`ScopeChange.tail_after` を足す。`_spec` は空、`_changed_spec` はキーがあれば置き換え・無ければ残す、`_scope_change` は積む。`_lane_items` は空でないときだけ載せる。`_compared_pairs` は `tail_after` の変更も順序の変更として数える。`tail_after` を持たない事象だけの計画が今までと同じに畳み込まれることを確かめる
- **満たす受け入れ条件:** 無し（受け入れ条件 3 の待ちを保存する基盤。条件は Task 7 で満たす）
- **進め方:** 失敗するテスト → 通す最小実装 → 整理

### Task 4: 実装の待ちと起動の順で後ろの行の after を読む

- **対象ファイル:** `plugins/ndf/src/ndf/progress/lane/rules.py`（`_tail_walk`・`tail_refs`・`implementation_wait`・`_order_graph`・`_row_depth`・`wakeable_lanes`）、`plugins/ndf/src/ndf/progress/lane/__init__.py`（`rules` からの取り込みの並びに `tail_refs` を足す）、`plugins/ndf/tests/progress/test_lane_order.py`
- **変更内容:** `_tail_walk` と `tail_refs` を新設し、`lane/__init__.py` から `tail_refs` を公開する（Task 6・7 が `lane.tail_refs` として呼ぶ）。`implementation_wait` が `after` に続けて効く後ろの行の after を待つ。`_order_graph` の行の辺に後ろの行の after を加え、全行を扱うので `_tail_walk` で 1 回たどる。起動の並びは、どのレーンも後ろの行の after を持たない計画では、これまでどおり `_after_depth`（レーンの深さ）で決める。持つレーンがあれば、Task 5 の `_cycle_graph` の上で行の深さを求める `_row_depth` で決める。`wakeable_lanes` の空き 2 未満の絞り込みは、候補の行に効く値を `tail_refs` で 1 回だけ取り出して見る。テストの計画は `lane_changed` の事象で `tail_after` を直接書いて作る。実装の PR では、詳細設計書の「待ちの判定と起動の順」のとおり、基準の行を調べた回数・張った辺の数・値の並びへのコピーの件数と、`wakeable_lanes` が `_cycle_graph` で調べた行の数と張った辺の数を、中ほどの移動を使わない計画と使う計画で分けて数え、本文に書く
- **満たす受け入れ条件:** 無し（受け入れ条件 2〜4 の待ちの判定。「受け入れ条件 1 の後」の通しの確かめは Task 7）
- **進め方:** 失敗するテスト（中ほどの移動が 2 つあり、先行の行が完了した計画で、空き 2 枠のとき移した先の行が先に並ぶ）→ 通す最小実装 → 整理

### Task 5: 輪の検査を行の単位にし、断りの文に直す値を載せる

- **対象ファイル:** `plugins/ndf/src/ndf/progress/lane/rules.py`（`Fresh`・`RuleError`・`_cycle_graph`・`_cycle_text`・`_after_errors`・`plan_findings`・`plan_errors`）、`plugins/ndf/src/ndf/progress/lane/__init__.py`（`checked_write`・`cancel_row`、`rules` からの取り込みの並びに `Fresh`・`RuleError`・`plan_findings` を足す）、`plugins/ndf/src/ndf/progress/plan/__init__.py`（`resolve_after`・`_plan_errors`・`_new_errors`・`_errors_now`・`create_plan`・`_add_lane` の `Fresh` の受け渡し）、`plugins/ndf/src/ndf/progress/plan/run_order.py`（`_adds_errors`）、`plugins/ndf/tests/progress/test_lane.py`、`plugins/ndf/tests/progress/test_plan.py`
- **変更内容:** 終わっていない行とレーンの終わりを節点にしたグラフで輪を探す。基準の行より後ろに終わっていない行が無い後ろの行の after では辺を張らない。同じ辺にまとまった値の出どころは、すべて残す。違反は `RuleError`（比べるキーと見せる文）で返し、`checked_write`・`_new_errors`・`_adds_errors` は文ではなくキーで比べる。`_cycle_text` で、輪の辺を作った値を、持つレーン（後ろの行の after なら基準の行）とともに出す。レーンの `after` の値は、保存済みのレーンなら `set --after` で直せる値、このコマンドで足すレーンなら渡したファイル（追加するレーンの設定ファイルか計画のファイル）で直す値として分ける。`create_plan` は計画のファイルの全レーンを、`_add_lane` は `--replace` の有無によらず足すレーンを、`Fresh` として `cancel_row` と `_new_errors` に渡す。I38 と後ろの行の after の先の確かめを足す。`resolve_after` は作業の名前で指すレーンを行のキーで書いたとき、作業の名前で書くことと指せる作業の名前を出す。断りの文は、`init`・`start`・`--replace` を付けない `lane add`・`set` のそれぞれで、この Task で確かめる。`--replace` を付けた `lane add` の断りは、後ろの行の after を書く Task 7 で確かめる
- **満たす受け入れ条件:** 9、10
- **進め方:** 失敗するテスト → 通す最小実装 → 整理

### Task 6: 後ろの行の after が指す行の中止・後ろへ回す・move を決める

- **対象ファイル:** `plugins/ndf/src/ndf/progress/lane/rules.py`（`_tail_referenced`・`change_errors`）、`plugins/ndf/src/ndf/progress/plan/__init__.py`（`move_row`）、`plugins/ndf/tests/progress/test_lane.py`、`plugins/ndf/tests/progress/test_plan.py`
- **変更内容:** `_tail_referenced` を新設し、後ろの行の after だけが指す行は後ろへ回すことを断り（I18）、中止は通す。`move_row` は計画の排他を取ってから、満たされていない後ろの行の after が効く行を断る（I39）
- **満たす受け入れ条件:** 無し（不変条件 I18・I39）
- **進め方:** 失敗するテスト → 通す最小実装 → 整理

### Task 7: `--replace` で中ほどの行を移すときに後ろの行の after を書く

- **対象ファイル:** `plugins/ndf/src/ndf/progress/plan/__init__.py`（`_replace_afters`・`_add_lane`）、`plugins/ndf/src/ndf/progress/plan/cli.py`（`--replace` の引数）、`plugins/ndf/tests/progress/test_plan_lane_add.py`
- **変更内容:** `_replace_afters` の戻り値の 2 つ目をレーン → `lane_changed` の中身に変え、元のレーンへの書き方を詳細設計書の 3 つの分岐で分ける。足すレーンの `after` に元のレーンの後ろの行の after を引き継ぐ。別のレーンの後ろの行の after も付け替える。`_add_lane` は中身をそのまま事象にする。すべての検査を通った後、`tail_after` を書いていて保存先が版 2 なら `MigrationNeeded` を上げる。`_dispatch` はそれを受けて、`store.migrating` の中で同じコマンドを走らせ直し、移行と移動を一緒に確定する。Task 1 の中ほどの行で I21 を確かめる既存の場合を、輪になる別の入力へ書き換える。`--replace` の断りの文（足す `lb` の設定ファイルの `after` が輪を作ると「追加するレーンの設定ファイルの after で直す値」を出し、`cancel_row` の検査では断らないこと）を確かめる。隣り合う作業を続けて移す場合、先の行が終わった後の 2 回目の移動、移した先をもう一度移す場合、前の版で作った計画での `--replace` を確かめる。更新の前の版が保存先を開いたまま（表の版 2 のまま）のときに中ほどの行の `--replace` が断られて事象が増えず、閉じた後の打ち直しで通ることも確かめる。PostgreSQL の保存先では、旧版の停止と接続設定を人が確かめたことを `--replace` の明示の引数で受け取って `PgTerms` へ渡し、省いた呼び出しは何も書かずに断って、確かめることと付ける引数を文で示すことも確かめる。末尾・先頭の行の `--replace`、実行中の行を指して断られた `--replace`、輪で断られた `--replace` の後は、保存先が版 2 のままであることも確かめる
- **満たす受け入れ条件:** 1、2、3、4、5、8
- **進め方:** 失敗するテスト（受け入れ条件 1 の `--replace` が成功する）→ 通す最小実装 → 整理

### Task 8: 手順書・コントラクト・用語集を変えた振る舞いに合わせる

- **対象ファイル:** `plugins/ndf/skills/issue-plan-strategy/references/parallel-plan.md`、`plugins/ndf/skills/issue-plan-strategy/references/sprint-plan.md`、`plugins/ndf/skills/development-workflow/references/parallel.md`、`plugins/ndf/skills/development-workflow/references/parallel-checks.md`、`plugins/ndf/docs/contracts/commands.md`、`docs/glossary/glossary.json`、`docs/glossary/ndf-parallel.md`、`docs/glossary.md`
- **変更内容:** 詳細設計書の「手順書と用語集」の表のとおり。`ndf records glossary render` で用語集の文書を作り直し、`ndf records glossary meanings` が `ok` であることを確かめる
- **満たす受け入れ条件:** 11
- **進め方:** テスト駆動を適用しない（`.md` の文言を照合するテストは書かない決まり。差分をレビューで読む）

## レビューの単位

<!-- ndf plan units render が作る -->

| 単位 | 含むタスク | 満たす受け入れ条件 | 見込みの差分の行数 | 実行順 | 先に要る単位 | マージの順 | 実際の行数 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 保存の形と表の版 | Task 1・2・3 | 5101:6・5101:7 | 310 | 1 | 無し | 1 |  |
| 実装の待ちと起動の順 | Task 4 | 無し | 170 | 3 | 保存の形と表の版（待ちの判定が LaneSpec.tail_after を読む）、輪の検査と断りの文（起動の並びが行の単位のグラフ（_cycle_graph）の深さを使う） | 3 |  |
| 輪の検査と断りの文 | Task 5 | 5101:9・5101:10 | 320 | 2 | 保存の形と表の版（輪の検査が LaneSpec.tail_after を読み、同じテストファイル test_lane.py・test_plan.py を触る） | 2 |  |
| 中ほどの行の --replace と move | Task 6・7 | 5101:1・5101:2・5101:3・5101:4・5101:5・5101:8 | 370 | 4 | 実装の待ちと起動の順（move_row の I39 と --replace の引き継ぎが tail_refs を使う）、輪の検査と断りの文（中ほどの行の --replace は行の単位の輪の検査が通して初めて成功し、同じテストファイル test_lane.py・test_plan.py を触る） | 4 |  |
| 手順書と用語集 | Task 8 | 5101:11 | 160 | 5 | 中ほどの行の --replace と move（手順書は変えた後の --replace と move の振る舞いを書く） | 5 |  |

## 並列と直列

<!-- ndf plan units render が作る -->

見込みの行数は追加と削除の和で、`ndf records glossary render` が作り直す `docs/glossary/ndf-parallel.md`・`docs/glossary.md` は数えない（`git diff --shortstat <ベース>...HEAD -- . ':(exclude)docs/glossary.md' ':(exclude)docs/glossary/ndf-parallel.md'`）。

| 実行順 | この実行順の単位 | 並列に流れる単位（依存が無く、触るファイルが重ならない） | 直列に残す依存と理由 |
| --- | --- | --- | --- |
| 1 | 保存の形と表の版 | 保存の形と表の版: 無し | 無し |
| 2 | 輪の検査と断りの文 | 輪の検査と断りの文: 無し | 保存の形と表の版 → 輪の検査と断りの文: 輪の検査が LaneSpec.tail_after を読み、同じテストファイル test_lane.py・test_plan.py を触る |
| 3 | 実装の待ちと起動の順 | 実装の待ちと起動の順: 無し | 保存の形と表の版 → 実装の待ちと起動の順: 待ちの判定が LaneSpec.tail_after を読む<br>輪の検査と断りの文 → 実装の待ちと起動の順: 起動の並びが行の単位のグラフ（_cycle_graph）の深さを使う |
| 4 | 中ほどの行の --replace と move | 中ほどの行の --replace と move: 無し | 実装の待ちと起動の順 → 中ほどの行の --replace と move: move_row の I39 と --replace の引き継ぎが tail_refs を使う<br>輪の検査と断りの文 → 中ほどの行の --replace と move: 中ほどの行の --replace は行の単位の輪の検査が通して初めて成功し、同じテストファイル test_lane.py・test_plan.py を触る |
| 5 | 手順書と用語集 | 手順書と用語集: 無し | 中ほどの行の --replace と move → 手順書と用語集: 手順書は変えた後の --replace と move の振る舞いを書く |

## リファクタリングの時機

| 時機 | 対象 | 理由 |
| --- | --- | --- |
| 実装の前（プレリファクタリング） | しない | 触るファイルで最も大きいのは `store.py` の 930 行・`plan/touches.py` の 964 行で、1,000 行を下回る。同じファイルを最も多く触るのは `rules.py`（8 タスク中 3）と `plan/__init__.py`（8 タスク中 3）で、それぞれ別の関数を触る。覆うテストは `tests/progress/` の 5 ファイル（`test_plan.py` 970 行・`test_lane.py` 987 行ほか）がある |
| 実装の中 | 各タスクで行う | `tdd-cycle` のリファクタリングのステップ |
| スプリントの終わり（cross-refactoring） | `lane/rules.py` の `_order_graph` と `_cycle_graph` | どちらも行の前後の鎖を作る。詳細設計書は節点の形の違い（終わった行を含むか）で分けたが、実装の後に共通にできる部分があるかを見る |

## リスクと対処

| リスク | 対処 |
| --- | --- |
| 輪の検査を行の単位に変えると、今まで断っていた入力を通してしまう | Task 1 でレーンの `after` だけの輪を退行テストで縛り、Task 5 でも同じテストが通ることを確かめる |
| 断りの文の一致で「新しく当たった」かを決める `checked_write`・`_new_errors` が、文の順の揺れで誤判定する | 詳細設計書のとおり節点と辺を `view.lanes` と行の並びの順にたどり、同じ計画を 2 回検査して同じ文になることをテストする |
| 更新の前の版が後ろの行の after を読み飛ばして実装を始める | Task 2 で表の版を上げ、更新の前の版が `StoreFormatNewer` で止まることをテストで確かめる |
| 版の検査を通った更新の前の版の操作が、版を上げた後に書き込む | Task 2 の `migrating` は、旧版の操作を締め出せたときだけ版を上げる。Task 7 で、後ろの行の after を要る書き込みは、移行と同じトランザクションで確定する。どちらもテストで確かめる。PostgreSQL に残る隙間は、管理者が旧版の停止を確かめたことを Task 7 の明示の引数で受け取ったときだけ移行することで避ける（詳細設計書の「保存先の表の版」） |

## 人の承認

既存の保存先の表の版を 2 から 3 へ書き換える移行は、共通原則の C3（利用者のデータを変える・移す）に当たる。同じ保存先を使うすべての計画に効き、書き換えた後は前の版の NDF で開けなくなるためである。

| 変更 | 移行が動くか | 承認 |
| --- | --- | --- |
| 単位「保存の形と表の版」（Task 2 の `migrating`・`upgrade_version`） | 動かない。呼ぶ経路が無い | スプリントブランチへのマージだけで、利用者へは届かない |
| 単位「中ほどの行の --replace と move」（Task 7。`--replace` から `migrating` を呼ぶ） | 動くようになる | スプリントの Pull Request を `main` へマージする前に、リリース承認ゲート（`ndf-gate:2`）で利用者が承認する |

スプリントの Pull Request は、`pace` の値と MVV 判定の結果によらず、自動の判定だけで承認ゲートを通さない。承認資料には次の 4 つを載せる。

- 移行で書き換わる保存先の範囲と、書き換えた後に前の版の NDF で開けなくなること
- PostgreSQL では (B)（管理者が旧版の停止を確かめた後にだけ移行する）を採ったこと
- PostgreSQL では、旧版の接続設定にパスワードが残っていると、移行の後に漏れること。次の 3 点に分けて書く
  - 漏れる条件: 接続 URL のクエリ引数に `password` か `sslpassword` を書いた設定で、旧版が移行後の保存先を開いたとき。旧版は `StoreFormatNewer` で止まり、そのエラー文に値がそのまま出る。旧版のコードは変えられないので、移行の前に設定を直して防ぐ
  - 確かめる範囲: 同じ保存先を使うすべての旧版の接続設定。別のホストや別の利用者の設定も含む。NDF が検査できるのは自分の接続 URL だけなので、ほかの設定は管理者が確かめる
  - 移行の前にすること: クエリ引数にパスワードがあれば、別の渡し方へ移して URL から消す。移す先は [parallel.md](../../plugins/ndf/skills/development-workflow/references/parallel.md) の「この設計のバージョンへの入れ替え」の表にある。管理者が確かめたと明示しなければ、NDF は移行を断る
- 移行のときに NDF が検知できない旧版が 2 通りあること（設計の承認のときに示した 2 件目）。危険の大きさが違うので、分けて書く
  - 保存先を閉じている旧版（SQLite と PostgreSQL の両方）: 後でまた保存先を開くことを、移行の時点では検知できない。移行の後に開いた旧版は版の検査で止まり、記録を書き換えない。その旧版の作業は、NDF を新しい版へ上げるまで進まない
  - 版の検査を通り、最初の SQL をまだ実行していない旧版の操作（PostgreSQL だけ）: この間に移行が確定すると、旧版は止まらずに書き込みまで進み、移した作業の完了を待たずに後ろの作業を始めうる。防ぐために、移行の前に管理者が旧版の停止を確かめる。SQLite では、旧版が保存先を開いている間は移行できないので、この危険は無い

## 切り戻し手順

コードは単位ごとに revert できる。保存先の扱いは、実際の表の版（`ndf_progress_meta` の `schema_version`）で分かれる。版 2 の保存先は、revert した版（`SCHEMA_VERSION` 2）でそのまま開ける。その保存先で新しい版が作った計画も `table_version` 2 を記録しているので、旧版で次の行を起動できる。

切り戻すときは、NDF の版ではなく、保存先の実際の `schema_version` を先に読んで分岐する。2 なら、上の段落のとおりそのまま開けるので、計画を止める手順も書き戻しも行わない。新しい版が作る保存先は版 2 で、中ほどの行の `--replace` で移行しない限り版 2 のままである。

`schema_version` が 3 の保存先（中ほどの行の `--replace` で移行した保存先）だけを、次の手順で戻す。版 3 の保存先は、revert した版では `StoreFormatNewer` で開けない。`schema_version` を 2 へ書き戻せば開けるが、保存先には旧版で扱えない形が 2 つ残りうる。

| 残りうる形 | 旧版で起きること |
| --- | --- |
| 満たされていない後ろの行の after | 読み飛ばすので、後ろの行が移した作業の完了を待たずに実装へ入る |
| 移行の後に、版 3 の保存先で作った計画（計画が記録した `created.formats.table_version` が 3） | `format_check` が形の番号の完全一致を求めるので `FormatMismatch` になり、移動を一度も使っていなくても次の行を起動できない |

確かめた後に新しい版が新しい待ちや計画を書くと、確かめが無駄になる。そのため、確かめる前に保存先への書き込みを止め、旧版への切り替えが済むまで止めたままにする。

1. 保存先を使う進行中の計画を、すべて `ndf lanes stop <計画> --reason <理由>` で止める。このコマンドは次の行の起動を止めるが、実行中の行は完了まで動かし、その終わりを記録する。`ndf lanes status <計画>` で、どの計画にも実行中の行が無く、計画が止まったことを確かめる。実行中の行が残る間は、終わるまで待つ。止まった計画では、見守りプロセスは起き直さない（`keep.ensure` は動いている計画でだけ起動し直す）
2. ここから手順 5 が済むまで、利用者も AI も、この保存先へ `status` 以外のコマンドを打たない。手順 3〜5 は、この止めた状態のまま続けて行う
3. 保存先にあるすべての計画で、次の 2 つを確かめる
   - どのレーンの後ろの行の after も、空か、値がすべて満たされている（指す行が完了か中止）。`ndf lanes status` のレーンの要素の `tail_after` と、指す行の状態で確かめる
   - 作成時の版が 3 の計画（版 3 の保存先で `init`・`start` で作った計画）は、すべての行が完了か中止である。作成時の版が 2 の計画は旧版で再開できるので、行が残っていてよい。作成時の版は、下の「計画の作成時の版の調べ方」で確かめる
4. 2 つとも満たせば、影響する保存先と計画、計画ごとの作成時の版、手順 3 で確かめた結果を承認資料に載せて利用者に示し、利用者が承認してから `schema_version` を 2 へ書き戻す（C3 に当たる）
5. revert した版を入れ、止めた計画を `ndf lanes start --resume <計画>` で再開する

### 計画の作成時の版の調べ方

作成時の版は、計画の `created` 事象に記録した `formats.table_version` を、保存先の DB から直接読む。`ndf lanes status` の `metrics.formats.table_version` は使わない。この値は保存先の今の版なので、移行の前に作った計画でも 3 になるためである。次の SQL は読むだけで、保存先にあるすべての計画の ID・リポジトリ・作成時の版を返す。手順 2 で止めた状態のまま実行してよい。

```sql
SELECT m.id, m.repo, json_extract(e.payload, '$.formats.table_version') AS created_table_version
FROM ndf_progress_machines m
JOIN ndf_progress_events e ON e.machine_id = m.id
WHERE m.level = 'plan' AND e.kind = 'created' AND e.row_key = '@plan'
ORDER BY m.id;
```

これは SQLite 用である。PostgreSQL では、`json_extract(...)` を `e.payload #>> '{formats,table_version}'` に替える。SQLite の DB のファイルは、読み取り専用（`file:<パス>?mode=ro`）で開く。

### 書き戻せないとき

手順 3 で満たさない計画があるときは、書き戻さない。止めた計画を新しい版のまま `start --resume` で再開し、移した作業と版 3 の保存先で作った計画を終えてから、手順 1 からやり直す。revert した版を先に入れてしまった場合も、保存先は `StoreFormatNewer` で止まるだけで記録は消えない。NDF を新しい版へ上げ直せば、どの計画も止まった所から続く。

## 完了の定義

- [ ] 受け入れ条件 1〜11 をすべて満たし、条件ごとに検証手段と結果が対応している
- [ ] NDF 用のテストのスイート（`.ndf/project.json` の `pytest-ndf`。NDF の依存の環境 `plugins/ndf/pyproject.toml` で回す）で、対象のテストが通る。範囲を絞るときは同じスイートの `scope_command` を使う: `uv run --frozen --project plugins/ndf pytest -c plugins/ndf/pyproject.toml --rootdir plugins/ndf plugins/ndf/tests/progress/test_plan_lane_add.py plugins/ndf/tests/progress/test_plan.py plugins/ndf/tests/progress/test_lane.py plugins/ndf/tests/progress/test_lane_order.py plugins/ndf/tests/progress/test_store.py -q`
- [ ] `bash scripts/check-lint.sh` が通る
- [ ] 受け入れ条件 11 は、手順書の差分をレビューで読んで確かめる
