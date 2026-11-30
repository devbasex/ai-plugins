# #4091 #4085: 待つ行の席を 4 つの段階で返し・取り直す

> **この実装計画は、書き直すまで実装に使わない。** 前の版の設計に沿った内容のままで、今の設計書 [issue-4091-4085-design.md](./issue-4091-4085-design.md) と食い違う（単位のファイル `issue-4091-4085-plan.units.json` も同じ）。
> 主な違いは、状態の欄の名前（`phase` でなく `status`）、ハブの排他と `quiet`・`probe` を使わないこと、`ndf lanes answered --gate` とレーンの質問のリクエストの `gate` があることである。
> 設計の承認の後、実装の前に今の設計書に合わせて書き直す。

## 関連リンク

- 要求仕様: [issue-4091-requirements.md](./issue-4091-requirements.md)（#4091 https://github.com/devbasex/ai-plugins/issues/4091 ）・[issue-4085-requirements.md](./issue-4085-requirements.md)（#4085 https://github.com/devbasex/ai-plugins/issues/4085 ）。#4088（ https://github.com/devbasex/ai-plugins/issues/4088 ）の 1・2 点もこの計画で満たす。受け入れ条件は `<課題>:<番号>` で指す
- 設計書: [issue-4091-4085-design.md](./issue-4091-4085-design.md)。詳細設計書は [issue-4091-4085-design-detail.md](./issue-4091-4085-design-detail.md)。#4085 と #4088 の 1・2 点は設計書の「設計の結果」で #4091 に統合している
- モード: `standard`（`ndf lanes status` の結果と、マシン全体の稼働中の数の数え方を変えるため）

この計画の実装は、#4050 の実装（`row_held`・`begin_implementation`・続きの手 `released`・`answered`）の上に乗る。#4050 の確定仕様は [ndf-parallel-plan-phases-and-idle-list.md](../docs/specifications/ndf-parallel-plan-phases-and-idle-list.md) にある。

## 修正対象

詳細設計書の「地図」から引き写す。パスは `plugins/ndf/` からの相対で書き、リポジトリの根のファイルには `（根）` を付ける。

| ファイル | 変える中身 |
| --- | --- |
| `contracts/workflow/progress.json` | 事象 `row_seat`（書き手 `workflow`） |
| `docs/contracts/commands.md` | `ndf lanes status` の行の `seat` |
| `src/ndf/progress/lane/types.py` | `Seat`・`SEATED`／`VACATING`／`VACATED`／`RESEATING`・`ROW_SEAT`・`MOVES`・`LaneRow.seat`・`LaneRow.counted`・`LaneRow.seated_at_seq` |
| `src/ndf/progress/lane/fold.py` | `row_seat` の畳み込み |
| `src/ndf/progress/lane/rules.py` | `seat_wait`・`GateNow` |
| `src/ndf/progress/lane/__init__.py` | `move_seat`・`begin_implementation`（段階を読む） |
| `src/ndf/progress/lane/machine.py` | `lanes_of`・`held_seats`（`counted` で数える） |
| `src/ndf/progress/lane/liveness.py` | `judge`（段階の分岐）・`needs_table` |
| `src/ndf/progress/plan/run.py` | `snapshot_of`・`gate_now`・`vacate_lane`・`settle_seat`・`launch_lane`（返却済みの分岐と T7） |
| `src/ndf/progress/plan/run_decide.py` | `Snapshot` の `seats`・`vacates`・`settles`、`Vacate`・`Settle`・`_launches`・`_observe`・`_expire_launched`・`_perform` の分岐 |
| `src/ndf/progress/plan/__init__.py` | `ndf lanes status` の行に `seat` を出す |
| `docs/specifications/ndf-parallel-machine-plan-limit.md`（根）・`skills/development-workflow/references/parallel.md`・`parallel-checks.md` | 詳細設計書の「手順書と契約」の表のとおり |
| `docs/glossary/glossary.json`・`docs/glossary.md`（根） | 「席の段階」「席を返す」「席を取り直す」 |
| `issues/issue-4050-4088-design.md`・`issue-4050-4088-design-detail.md`・`issue-4050-requirements.md`（根） | 設計書の「#4050 の設計の置き換え」の表のとおり。表の `issue-4050-design.md`・`issue-4050-design-detail.md` は、今は #4088 と合わせた `issue-4050-4088-design.md`・`issue-4050-4088-design-detail.md` にある |
| `tests/progress/test_lane.py`・`test_lane_machine.py`・`test_plan_run.py`・`test_run_hold.py` | 詳細設計書の「単体テストの観点」 |

設計書の「設計の結果」の触るファイルのうち、`src/ndf/progress/lane/launch.py`（`quiet`）・`src/ndf/domains/relay/hub.py`・`tmux.py`・`cli.py` と `tests/domains/relay/test_relay_hub.py`・`test_relay_cli.py` はこの計画で触らない。設計書の決定 8 で、ハブの排他の中での確かめ（`quiet`・`probe`）と手動の再起動の扱いを #4103 へ分けたためである。この計画の実装は、取り直しの起動の結果が「起動しなかった」と確定しない限り取り直し中のまま数える（安全側）。

`plugins/ndf/src/ndf/progress/plan/__init__.py` は設計書の「設計の結果」にあり、詳細設計書の地図に無い。`ndf lanes status` の行の `seat`（詳細設計書の「手順書と契約」の `commands.md` の行）は `plan/__init__.py` の `_row_item` が出す。そのため Task 6 で触る。

見込みの行数は、追加と削除の和である。再生成で作る `docs/glossary.md` と工程が書く `issues/issue-*` は数えない（`git diff --shortstat <ベース>...HEAD -- . ':(exclude)docs/glossary.md' ':(exclude)issues/issue-*'`）。

## タスク分解

### Task 1: 今の数え方と続きの手の起動を縛る退行テスト

- **対象ファイル:** `tests/progress/test_lane_machine.py`・`tests/progress/test_plan_run.py`
- **変更内容:** 機能追加の最初のタスクとして、変えてはいけない今の振る舞いを先に縛る。実行中の行を持つレーンがマシン全体の数に入ること、席ありの行の続きの手（`released`・`answered`）が上限の判定を通さずに置き換えで起動することを試験にする。#4050 の実装の上で通る
- **満たす受け入れ条件:** 無し（以後のタスクで、席ありの行の振る舞いが変わらないことを縛る）
- **進め方:** 今の振る舞いで通る試験を書いてコミットする

### Task 2: 席の 4 つの段階と数える規則

- **対象ファイル:** `contracts/workflow/progress.json`・`src/ndf/progress/lane/types.py`・`fold.py`・`machine.py`・`tests/progress/test_lane.py`・`tests/progress/test_lane_machine.py`
- **変更内容:** `Seat`・段階の定数・`MOVES`・事象 `row_seat` と畳み込み、`LaneRow.counted`（`state == RUNNING and seat.phase != VACATED`）、`seated_at_seq` が `seat.since` を返す、`lanes_of` と `held_seats` が `counted` で数える（設計書の決定 1）
- **満たす受け入れ条件:** 4085:1
- **進め方:** 失敗するテスト（返却済みだけを数えない・取り直し中はラッパーが一覧に無くても数える・上限 1 で別の計画が待つ）→ 通す最小実装 → 整理

### Task 3: 席を返す理由を 1 か所で決め、表の遷移だけを書く

- **対象ファイル:** `src/ndf/progress/lane/rules.py`・`__init__.py`・`src/ndf/progress/plan/run.py`・`tests/progress/test_lane.py`・`tests/progress/test_run_hold.py`
- **変更内容:** `rules.GateNow`・`seat_wait`、`lane.move_seat`（`MOVES` に無い遷移・番号の違う手・実行中でない行には書かない）、`run.gate_now`、`begin_implementation` が返却中・返却済みの行で `row_implementing` を書かない。回答済みかは質問の id で決める（決定 5）
- **満たす受け入れ条件:** 4091:4・4085:2
- **進め方:** 失敗するテスト（前の質問 Q1 の回答だけがあり Q2 のリクエストが開く行は `gate:Q2`・表に無い遷移を書かない）→ 通す最小実装 → 整理

### Task 4: 席の段階で生死を読み、一覧が要るかを決める

- **対象ファイル:** `src/ndf/progress/lane/liveness.py`・`tests/progress/test_lane.py`
- **変更内容:** `judge` が先頭で `seat.phase` を見て、返却中・返却済みは待ちの種類（`HELD`・`WAITING_ANSWER`）、取り直し中は `RESUMING` を返し、ラッパーもスプリントも読まない。`needs_table` を足す
- **満たす受け入れ条件:** 無し（Task 5 と合わせて 4091:1 の「止まりの知らせを出さない」を満たす）
- **進め方:** 失敗するテスト（段階ごとの判定・ラッパーとスプリントの読み取りが 0 回）→ 通す最小実装 → 整理

### Task 5: 待つ行のラッパーを止めて席を返す耐久ステップ

- **対象ファイル:** `src/ndf/progress/plan/run.py`・`run_decide.py`・`tests/progress/test_plan_run.py`
- **変更内容:** `snapshot_of` の `seats`・`vacates`・`settles`、`Vacate`・`Settle` と `_perform` の分岐、`vacate_lane`（T1 → T3）・`settle_seat`（T2）。段階の移りは観測が毎回記録と一覧から求め直し、手は書く前に段階の番号を照らす（決定 2）。生存は `liveness.wrapper_running` だけで読む
- **満たす受け入れ条件:** 4091:1・4085:3
- **進め方:** 失敗するテスト（返すと決めた記録の後・停止の後で止めて打ち直す・一覧を読めない・`registered: true, running: false` の行だけが載る）→ 通す最小実装 → 整理

### Task 6: 返した席を上限の判定を通して取り直し、失敗で返却済みへ戻す

- **対象ファイル:** `src/ndf/progress/plan/run.py`・`run_decide.py`・`src/ndf/progress/plan/__init__.py`・`tests/progress/test_plan_run.py`・`tests/progress/test_lane_machine.py`
- **変更内容:** `launch_lane` の返却済みの分岐（T4・T5）、取り直しの失敗は待ちの条件を照らさずに返却済みへ戻す（T6。決定 4）、取り直し中の行の T7、`_launches` が段階で手を選び同じキーのまま上限の判定へ回す（決定 3）、`_observe`・`_expire_launched` の期限の入力。`ndf lanes status` の行に `seat` を出す
- **満たす受け入れ条件:** 4091:2・4091:3・4091:5・4091:6・4088:1・4088:2
- **進め方:** 失敗するテスト（上限 1 で回答が載っても待ち、空いたら 1 回だけ起動・取り直しの手順 2 の後で止めて打ち直す・設計承認とリリース承認の回答の後の起動の失敗・`next` の前に conductor が落ちる）→ 通す最小実装 → 整理

### Task 7: 確定仕様・手順書・#4050 の文書を席の段階に合わせる

- **対象ファイル:** `docs/specifications/ndf-parallel-machine-plan-limit.md`（根）・`skills/development-workflow/references/parallel.md`・`parallel-checks.md`・`docs/contracts/commands.md`・`docs/glossary/glossary.json`（根）・`docs/glossary.md`（根）・`issues/issue-4050-4088-design.md`・`issues/issue-4050-4088-design-detail.md`・`issues/issue-4050-requirements.md`（根）
- **変更内容:** 詳細設計書の「手順書と契約」の表と、設計書の「#4050 の設計の置き換え」の表のとおり。#4103 へ分けた手動の再起動の数え方は書かない
- **満たす受け入れ条件:** 4091:7
- **進め方:** テスト駆動を適用しない（文書で、`.md` の文言を照合するテストは書かない方針のため）。`ndf records glossary render` で作り直し、`machine.py`・`liveness.py`・`plan/run.py` と読み合わせる

## レビューの単位

（`ndf plan units render` が単位のファイルから表を作る。手で書かない）

| 単位 | 含むタスク | 満たす受け入れ条件 | 見込みの差分の行数 | 実行順 | 先に要る単位 | マージの順 | 実際の行数 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 席の段階 | Task 1・2 | 4085:1 | 450 | 7 | 一覧からの割り当て（#4050。席の段階が #4050 の row_held・begin_implementation・続きの手（released・answered）の上に乗り、同じ progress.json・types.py・fold.py を触る） | 8 |  |
| 返す理由と生死 | Task 3・4 | 4085:2・4091:4 | 550 | 8 | 席の段階（seat_wait・move_seat・judge が LaneRow.seat と MOVES を読む） | 10 |  |
| 席の返却 | Task 5 | 4085:3・4091:1 | 500 | 9 | 返す理由と生死（返却の手が seat_wait・move_seat・needs_table を呼ぶ） | 11 |  |
| 席の取り直し | Task 6 | 4088:1・4088:2・4091:2・4091:3・4091:5・4091:6 | 500 | 10 | 席の返却（取り直しは返却済みの行から始まり、同じ run.py・run_decide.py を触る） | 12 |  |
| 席の段階の文書 | Task 7 | 4091:7 | 250 | 11 | 席の取り直し（文書が実装した席の段階・数え方・生死の判定を書く）、手順書と契約（#4088。同じ parallel.md・parallel-checks.md・commands.md・用語集を触り、#4050 の書いた節の上に足す） | 13 |  |

## 並列と直列

（同じく `render` が作る）

| 実行順 | この実行順の単位 | 並列に流れる単位（依存が無く、触るファイルが重ならない） | 直列に残す依存と理由 |
| --- | --- | --- | --- |
| 7 | 席の段階 | 席の段階: 手順書と契約（#4088） | 一覧からの割り当て（#4050） → 席の段階: 席の段階が #4050 の row_held・begin_implementation・続きの手（released・answered）の上に乗り、同じ progress.json・types.py・fold.py を触る |
| 8 | 返す理由と生死 | 返す理由と生死: 手順書と契約（#4088） | 席の段階 → 返す理由と生死: seat_wait・move_seat・judge が LaneRow.seat と MOVES を読む |
| 9 | 席の返却 | 席の返却: 手順書と契約（#4088） | 返す理由と生死 → 席の返却: 返却の手が seat_wait・move_seat・needs_table を呼ぶ |
| 10 | 席の取り直し | 席の取り直し: 手順書と契約（#4088） | 席の返却 → 席の取り直し: 取り直しは返却済みの行から始まり、同じ run.py・run_decide.py を触る |
| 11 | 席の段階の文書 | 席の段階の文書: 無し | 席の取り直し → 席の段階の文書: 文書が実装した席の段階・数え方・生死の判定を書く<br>手順書と契約（#4088） → 席の段階の文書: 同じ parallel.md・parallel-checks.md・commands.md・用語集を触り、#4050 の書いた節の上に足す |

## リファクタリングの時機

| 時機 | 対象 | 理由 |
| --- | --- | --- |
| 実装の前（プレリファクタリング） | しない | 触るファイルで最も大きいのは `src/ndf/progress/plan/run_decide.py` の 602 行（#4050 の実装の前の値）で、ほかは 514 行以下。7 タスクのうち同じファイルを触る割合が最も高いのは `plan/run.py` の 3 タスク（43%）。覆うテストは `test_plan_run.py` 47・`test_lane_machine.py` 31・`test_lane.py` 22 件 |
| 実装の中 | 各タスクで行う | `tdd-cycle` のリファクタリングのステップ |
| スプリントの終わり（cross-refactoring） | `plan/run.py` の `vacate_lane`・`settle_seat`・`launch_lane` の、記録を読み直して段階の番号を照らしてから書く処理 | 「席の返却」と「席の取り直し」の 2 つの単位が同じ形の処理を別々に足すため |

## リスクと対処

| リスク | 対処 |
| --- | --- |
| #4091 は、中継を別のプラグインへ分ける設計（#4171 https://github.com/devbasex/ai-plugins/issues/4171 ）まで保留すると 2026-11-22 に利用者が決めている | 設計承認ゲートで、このスプリントで実装するかを承認する人に確かめる。実装しないと決まれば、この計画の単位を流さない |
| 取り直しの起動の結果が分からない行が、取り直し中のまま数え続けられる（決定 8 の代償） | オーガナイザーが知らせで気付いて解く。#4103 の実装が置き換える |
| 単位が #4050 の単位の後に乗るので、#4050 の実装が遅れるとこの計画も遅れる | 単位「席の段階」の `after` に #4050 の「一覧からの割り当て」を書き、順を固定する |

## 完了の定義

- [ ] 受け入れ条件 4091:1〜7・4085:1〜3・4088:1・2 をすべて満たし、条件ごとに検証手段と結果が対応している
- [ ] `standard` の検証の段階（`quality-gates`）を通している
