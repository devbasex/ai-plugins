# #5101: レーンの中ほどにある未着手の作業を、1 回の `lane add --replace` で別のレーンへ移す

受け入れ条件のハッシュ値: #5101=eb1719beea03

## 関連リンク

- 要求仕様: [issue-5101-requirements.md](./issue-5101-requirements.md)。受け入れ条件は番号で指す
- 設計書: [issue-5101-design.md](./issue-5101-design.md)、詳細設計書: [issue-5101-design-detail.md](./issue-5101-design-detail.md)
- モード: `standard`（公開インタフェース（`lane add --replace` の受け付ける入力と断りの文）と保存の形を変える機能追加で、触るファイルが 21 あるため）

## 修正対象

詳細設計書の「地図」からコピーする。

| ファイル | 変える中身 |
| --- | --- |
| `plugins/ndf/src/ndf/progress/store.py` | 表の版を 3 にし、更新の前の版が保存先を開いていないときだけ、版 2 の保存先を版の値だけ書き換える。読むだけの経路は版 2 も読む（`SCHEMA_VERSION`・`open_store`・`ensure_schema`・`open_existing`・`_raise_version`・`read_version`） |
| `plugins/ndf/src/ndf/progress/lane/__init__.py` | 計画が記録した表の版 2 と 3 のどちらも受ける。`tail_refs` と `Fresh` を公開する（`TABLE_VERSIONS`・`format_check`・`rules` からの取り込みの並び） |
| `plugins/ndf/src/ndf/progress/lane/types.py` | レーンの設定に後ろの行の after（`tail_after`）を持たせる（`LaneSpec`・`ScopeChange`） |
| `plugins/ndf/src/ndf/progress/lane/fold.py` | 後ろの行の after を初期値の空と `lane_changed` の置き換えで畳み込む（`_spec`・`_changed_spec`・`_scope_change`） |
| `plugins/ndf/src/ndf/progress/lane/rules.py` | 待ち・起動の順・輪の検査・I18・I38 で後ろの行の after を読む（`tail_refs`・`_tail_walk`・`_tail_referenced`・`_cycle_graph`・`_cycle_text` を新設、`implementation_wait`・`_order_graph`・`_after_errors`・`plan_errors`・`change_errors`・`_after_depth`・`wakeable_lanes` を変更） |
| `plugins/ndf/src/ndf/progress/plan/__init__.py` | `--replace` の書き分けと表の版の確かめ、`move` の I39、作業の名前の案内、輪の断りの文に渡す「このコマンドで足すレーン」（`_replace_afters`・`_add_lane`・`move_row`・`resolve_after`・`_plan_errors`・`_new_errors`） |
| `plugins/ndf/src/ndf/progress/plan/status_view.py` | レーンの要素に `tail_after` を載せる（`_lane_items`） |
| `plugins/ndf/src/ndf/progress/plan/touches.py` | 後ろの行の after の変更も順序の変更として数える（`_compared_pairs`） |
| `plugins/ndf/tests/progress/test_plan_lane_add.py` | `--replace` の受け入れ条件 1〜8 と、隣り合う作業・移した先をもう一度移す場合 |
| `plugins/ndf/tests/progress/test_plan.py` | `move` の I39、入口ごとの輪の断りの文、`status` の表示、比べ直し、表の版 2 の保存先からの `start --resume` |
| `plugins/ndf/tests/progress/test_lane.py` | 輪の検査、I18・I38、畳み込み |
| `plugins/ndf/tests/progress/test_lane_order.py` | 待ちの判定と起動の並び |
| `plugins/ndf/tests/progress/test_store.py` | 表の版の書き換え、更新の前の版の締め出し、読むだけの経路での版 2 |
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

### Task 2: 表の版を 3 へ上げ、版 2 の保存先をそのまま使う

- **対象ファイル:** `plugins/ndf/src/ndf/progress/store.py`、`plugins/ndf/src/ndf/progress/lane/__init__.py`、`plugins/ndf/tests/progress/test_store.py`、`plugins/ndf/tests/progress/test_plan.py`
- **変更内容:** 詳細設計書の「保存先の表の版」のとおり。`SCHEMA_VERSION = 3`、`IN_PLACE_FROM = 2` にし、`_raise_version`・`read_version` を新設する。PostgreSQL は `ensure_schema` が版を上げる。SQLite は `open_store` が `<実ファイル>.lock` の排他を待たずに試し、取れたときだけ版を上げる。`open_existing` は版 2 の保存先も書き換えずに開く。`TABLE_VERSIONS` を足し、`format_check` が `table_version` 2 と 3 を受ける。確かめること: 更新の前の版（`SCHEMA_VERSION` を 2 に差し替えた比べ）が版 3 の保存先で `StoreFormatNewer` で止まる。更新の前の版が保存先を開いている間は版が上がらない。表の版 2 の保存先で `ndf lanes start --resume` が止まらずに再開する
- **満たす受け入れ条件:** 無し（要求仕様の「影響」のデータの行と、設計書の「影響と危険」の「版の混ざり」を満たす）
- **進め方:** 失敗するテスト（版 2 の保存先を開くと版が 3 になる・更新の前の版が開いている間は版が上がらない・版 3 を更新の前の版で開くと止まる・版 2 の保存先で `start --resume` が再開する）→ 通す最小実装 → 整理

### Task 3: 後ろの行の after を保存し、読み戻し、表示する

- **対象ファイル:** `plugins/ndf/src/ndf/progress/lane/types.py`、`plugins/ndf/src/ndf/progress/lane/fold.py`、`plugins/ndf/src/ndf/progress/plan/status_view.py`、`plugins/ndf/src/ndf/progress/plan/touches.py`、`plugins/ndf/tests/progress/test_lane.py`、`plugins/ndf/tests/progress/test_plan.py`
- **変更内容:** `LaneSpec.tail_after`・`ScopeChange.tail_after` を足す。`_spec` は空、`_changed_spec` はキーがあれば置き換え・無ければ残す、`_scope_change` は積む。`_lane_items` は空でないときだけ載せる。`_compared_pairs` は `tail_after` の変更も順序の変更として数える。`tail_after` を持たない事象だけの計画が今までと同じに畳み込まれることを確かめる
- **満たす受け入れ条件:** 無し（受け入れ条件 3 の待ちを保存する基盤。条件は Task 7 で満たす）
- **進め方:** 失敗するテスト → 通す最小実装 → 整理

### Task 4: 実装の待ちと起動の順で後ろの行の after を読む

- **対象ファイル:** `plugins/ndf/src/ndf/progress/lane/rules.py`（`_tail_walk`・`tail_refs`・`implementation_wait`・`_order_graph`・`_after_depth`・`wakeable_lanes`）、`plugins/ndf/src/ndf/progress/lane/__init__.py`（`rules` からの取り込みの並びに `tail_refs` を足す）、`plugins/ndf/tests/progress/test_lane_order.py`
- **変更内容:** `_tail_walk` と `tail_refs` を新設し、`lane/__init__.py` から `tail_refs` を公開する（Task 6・7 が `lane.tail_refs` として呼ぶ）。`implementation_wait` が `after` に続けて効く後ろの行の after を待つ。`_order_graph` の行の辺、`_after_depth` の深さ、`wakeable_lanes` の絞り込みにも後ろの行の after を加える。レーンの全行を扱う `_order_graph`・`wakeable_lanes` は、行ごとに `tail_refs` を呼ばず `_tail_walk` で 1 回たどる。テストの計画は `lane_changed` の事象で `tail_after` を直接書いて作る。実装の PR では、詳細設計書の「待ちの判定と起動の順」のとおり、基準の行を調べた回数と張った辺の数を分けて数え、本文に書く
- **満たす受け入れ条件:** 無し（受け入れ条件 2〜4 の待ちの判定。「受け入れ条件 1 の後」の通しの確かめは Task 7）
- **進め方:** 失敗するテスト → 通す最小実装 → 整理

### Task 5: 輪の検査を行の単位にし、断りの文に直す値を載せる

- **対象ファイル:** `plugins/ndf/src/ndf/progress/lane/rules.py`（`Fresh`・`_cycle_graph`・`_cycle_text`・`_after_errors`・`plan_errors`）、`plugins/ndf/src/ndf/progress/lane/__init__.py`（`rules` からの取り込みの並びに `Fresh` を足す）、`plugins/ndf/src/ndf/progress/plan/__init__.py`（`resolve_after`・`_plan_errors`・`_new_errors` と、計画を作る経路の呼び出し）、`plugins/ndf/tests/progress/test_lane.py`、`plugins/ndf/tests/progress/test_plan.py`
- **変更内容:** 終わっていない行とレーンの終わりを節点にしたグラフで輪を探す。基準の行より後ろに終わっていない行が無い後ろの行の after では辺を張らない。同じ辺にまとまった値の出どころは、すべて残す。`_cycle_text` で、輪の辺を作った値を、持つレーン（後ろの行の after なら基準の行）とともに出す。レーンの `after` の値は、保存済みのレーンなら `set --after` で直せる値、このコマンドで足すレーンなら渡したファイル（追加するレーンの設定ファイルか計画のファイル）で直す値として分ける。I38 と後ろの行の after の先の確かめを足す。`resolve_after` は作業の名前で指すレーンを行のキーで書いたとき、作業の名前で書くことと指せる作業の名前を出す。`init`・`start`・`lane add`・`set` のそれぞれで断りの文を確かめる
- **満たす受け入れ条件:** 9、10
- **進め方:** 失敗するテスト → 通す最小実装 → 整理

### Task 6: 後ろの行の after が指す行の中止・後ろへ回す・move を決める

- **対象ファイル:** `plugins/ndf/src/ndf/progress/lane/rules.py`（`_tail_referenced`・`change_errors`）、`plugins/ndf/src/ndf/progress/plan/__init__.py`（`move_row`）、`plugins/ndf/tests/progress/test_lane.py`、`plugins/ndf/tests/progress/test_plan.py`
- **変更内容:** `_tail_referenced` を新設し、後ろの行の after だけが指す行は後ろへ回すことを断り（I18）、中止は通す。`move_row` は計画の排他を取ってから、満たされていない後ろの行の after が効く行を断る（I39）
- **満たす受け入れ条件:** 無し（不変条件 I18・I39）
- **進め方:** 失敗するテスト → 通す最小実装 → 整理

### Task 7: `--replace` で中ほどの行を移すときに後ろの行の after を書く

- **対象ファイル:** `plugins/ndf/src/ndf/progress/plan/__init__.py`（`_replace_afters`・`_add_lane`）、`plugins/ndf/tests/progress/test_plan_lane_add.py`
- **変更内容:** `_replace_afters` の戻り値の 2 つ目をレーン → `lane_changed` の中身に変え、元のレーンへの書き方を詳細設計書の 3 つの分岐で分ける。足すレーンの `after` に元のレーンの後ろの行の after を引き継ぐ。別のレーンの後ろの行の after も付け替える。`_add_lane` は中身をそのまま事象にし、書いた後の検査に足すレーンを `Fresh` で渡す。`tail_after` を書くときは、同じトランザクションで表の版が 3 と読めたときだけ書き、2 なら何も書かずに断る。Task 1 の中ほどの行で I21 を確かめる既存の場合を、輪になる別の入力へ書き換える。隣り合う作業を続けて移す場合、先の行が終わった後の 2 回目の移動、移した先をもう一度移す場合、前の版で作った計画での `--replace` を確かめる。更新の前の版が保存先を開いたまま（表の版 2 のまま）のときに中ほどの行の `--replace` が断られて事象が増えず、閉じた後の打ち直しで通ることも確かめる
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
| 実装の待ちと起動の順 | Task 4 | 無し | 170 | 2 | 保存の形と表の版（待ちの判定が LaneSpec.tail_after を読む） | 2 |  |
| 輪の検査と断りの文 | Task 5 | 5101:9・5101:10 | 320 | 2 | 保存の形と表の版（輪の検査が LaneSpec.tail_after を読み、同じテストファイル test_lane.py・test_plan.py を触る） | 3 |  |
| 中ほどの行の --replace と move | Task 6・7 | 5101:1・5101:2・5101:3・5101:4・5101:5・5101:8 | 370 | 3 | 実装の待ちと起動の順（move_row の I39 と --replace の引き継ぎが tail_refs を使う）、輪の検査と断りの文（中ほどの行の --replace は行の単位の輪の検査が通して初めて成功し、同じテストファイル test_lane.py・test_plan.py を触る） | 4 |  |
| 手順書と用語集 | Task 8 | 5101:11 | 160 | 4 | 中ほどの行の --replace と move（手順書は変えた後の --replace と move の振る舞いを書く） | 5 |  |

## 並列と直列

<!-- ndf plan units render が作る -->

見込みの行数は追加と削除の和で、`ndf records glossary render` が作り直す `docs/glossary/ndf-parallel.md`・`docs/glossary.md` は数えない（`git diff --shortstat <ベース>...HEAD -- . ':(exclude)docs/glossary.md' ':(exclude)docs/glossary/ndf-parallel.md'`）。

| 実行順 | この実行順の単位 | 並列に流れる単位（依存が無く、触るファイルが重ならない） | 直列に残す依存と理由 |
| --- | --- | --- | --- |
| 1 | 保存の形と表の版 | 保存の形と表の版: 無し | 無し |
| 2 | 実装の待ちと起動の順、輪の検査と断りの文 | 実装の待ちと起動の順: 輪の検査と断りの文<br>輪の検査と断りの文: 実装の待ちと起動の順 | 保存の形と表の版 → 実装の待ちと起動の順: 待ちの判定が LaneSpec.tail_after を読む<br>保存の形と表の版 → 輪の検査と断りの文: 輪の検査が LaneSpec.tail_after を読み、同じテストファイル test_lane.py・test_plan.py を触る |
| 3 | 中ほどの行の --replace と move | 中ほどの行の --replace と move: 無し | 実装の待ちと起動の順 → 中ほどの行の --replace と move: move_row の I39 と --replace の引き継ぎが tail_refs を使う<br>輪の検査と断りの文 → 中ほどの行の --replace と move: 中ほどの行の --replace は行の単位の輪の検査が通して初めて成功し、同じテストファイル test_lane.py・test_plan.py を触る |
| 4 | 手順書と用語集 | 手順書と用語集: 無し | 中ほどの行の --replace と move → 手順書と用語集: 手順書は変えた後の --replace と move の振る舞いを書く |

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
| 版の検査を通った更新の前の版の操作が、版を上げた後に書き込む | Task 2 で、SQLite は更新の前の版が保存先を開いている間は版を上げない。Task 7 で、後ろの行の after は表の版が 3 と読めたときだけ書く。どちらもテストで確かめる。PostgreSQL に残る隙間は、詳細設計書の「保存先の表の版」のとおり変更履歴で案内する |

## 切り戻し手順

コードは単位ごとに revert できる。ただし、保存先は revert だけでは戻らず、版を書き戻すだけでも計画を進められるとは限らない。表の版を 3 へ書き換えた保存先は、revert した版（`SCHEMA_VERSION` 2）では `StoreFormatNewer` で開けない。`ndf_progress_meta` の `schema_version` を 2 へ書き戻せば開けるが、保存先には更新の前の版で扱えない形が 2 つ残りうる。

| 残りうる形 | 更新の前の版で起きること |
| --- | --- |
| 満たされていない後ろの行の after | 読み飛ばすので、後ろの行が移した作業の完了を待たずに実装へ入る |
| 新しい版で作った計画（計画が記録した `created.formats.table_version` が 3） | `format_check` が形の番号の完全一致を求めるので `FormatMismatch` になり、移動を一度も使っていなくても次の行を起動できない |

そのため、書き戻す前に、新しい版のまま、保存先にあるすべての計画で次の 2 つを確かめる。

1. どのレーンの後ろの行の after も、空か、値がすべて満たされている（指す行が完了か中止）。`ndf lanes status` のレーンの要素の `tail_after` と、指す行の状態で確かめる
2. 新しい版へ上げた後に `init`・`start`（計画のファイルから作る）で作った計画は、すべての行が完了か中止である

2 つとも満たせば、`schema_version` を 2 へ書き戻してから、revert した版を使う。

満たさない計画があるときは、書き戻さない。revert した版を入れてしまった場合も、保存先は `StoreFormatNewer` で止まるだけで記録は消えない。NDF を新しい版へ上げ直せば、どの計画も止まった所から続く。新しい版のまま、移した作業と新しい版で作った計画を終えて、2 つの条件を満たした時点で書き戻す。

## 完了の定義

- [ ] 受け入れ条件 1〜11 をすべて満たし、条件ごとに検証手段と結果が対応している
- [ ] NDF 用のテストのスイート（`.ndf/project.json` の `pytest-ndf`。NDF の依存の環境 `plugins/ndf/pyproject.toml` で回す）で、対象のテストが通る。範囲を絞るときは同じスイートの `scope_command` を使う: `uv run --frozen --project plugins/ndf pytest -c plugins/ndf/pyproject.toml --rootdir plugins/ndf plugins/ndf/tests/progress/test_plan_lane_add.py plugins/ndf/tests/progress/test_plan.py plugins/ndf/tests/progress/test_lane.py plugins/ndf/tests/progress/test_lane_order.py plugins/ndf/tests/progress/test_store.py -q`
- [ ] `bash scripts/check-lint.sh` が通る
- [ ] 受け入れ条件 11 は、手順書の差分をレビューで読んで確かめる
