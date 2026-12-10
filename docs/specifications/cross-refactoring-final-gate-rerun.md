# cross-refactoring: 最終ゲートで止まった実行を、同じコマンドで最終ゲートからやり直す

## 概要

**`ndf refactor run` の最終ゲートが止まると、状態ファイルの最終ゲートの記録（`final`）に、停止理由を `status` に入れた記録が必ず残る。** 同じコマンドで実行し直すと、`status` が `passed` の記録のときだけ最終ゲートを飛ばし、それ以外（停止理由の記録・`status` の無い記録）は提案と実装をやり直さずに最終ゲートだけを回し直す。

例: CI の経路で、項目を採った後に最終ゲートがベースブランチとの衝突（`base_conflict`）で止まった。状態ファイルの `final` は `{"status": "base_conflict"}` になる。衝突を解いて push し、同じコマンドを実行し直すと、最終ゲートから続く。

## 用語

最終ゲート・状態ファイル・修正の担当などの語の定義は、用語集（[docs/glossary.md](../glossary.md)）の「NDF の cross-refactoring（`ndf-cross-refactoring`）」が正である。この文書では、次の語を次の意味で使う。

| 語 | 意味 |
| --- | --- |
| 最終ゲートの記録 | 状態ファイル（`rf<PR>/state.json`）のキー `final` の値 |
| 停止の例外 | 最終ゲートの停止を知らせる例外 `GateStopped`。CI の経路（`final_gate.py`）と手元のテストの経路（`local_gate.py`）の両方が投げる |
| 再開 | 状態ファイルが残った実行を、同じコマンドで実行し直すこと |

## 背景

停止の例外は、記録を渡されない停止（`base_conflict`・`push_rejected`・手元のテストの経路の `precondition`・`fix_limit` など）では中身の無い記録 `{}` を持ち、そのまま状態ファイルに保存されていた。再開すると、最終ゲートの関数の先頭が `status` を必ずあるものとして読み、`KeyError: 'status'` で落ちた（[#5335](https://github.com/devbasex/ai-plugins/issues/5335)）。

設計の主な判断と理由は次のとおりである。

| # | 決定 | 理由 |
| ---: | --- | --- |
| 1 | 停止理由を記録の `status` へ入れるのは、停止の例外の 1 か所にする | 停止の呼び出しは 2 つの経路に 20 か所あまりあり、今後も足されうる。呼び出しごとに記録を渡す形では、渡し忘れで同じ不具合が戻る。保存する側で補う形では、停止の例外を受けるほかの 4 か所が後で記録を読むと再び当たる |
| 2 | 最終ゲートを飛ばすのは `status` が `passed` の記録だけにする | 最終ゲートを通った記録は必ず `status: passed` を持つ。状態ファイルを書き換える移行を置かずに、前のバージョンが残した `{}` も読める |
| 3 | 最終ゲートまで進んだ実行の再開では、担当すべての起動の確かめ（`_ready`）と MVV の読み込み（`_read_mvv`）を飛ばし、修正の担当は修正が必要だと判定した直後に確かめる | 再開に使わない提案の担当を起動できないだけで、最終ゲートに戻れなくなるのを防ぐ。修正が要らなければ、修正の担当を起動できなくても完了できる |

採らなかった案と理由:

- 修正の担当を起動する直前（`fix_or_undo` の中）で確かめる: CI の経路で失敗したテストの情報の取得を 1 回余分に打つ。担当を起動していなくても `fix_or_undo` の後始末が `git reset --hard` を打ち、利用者が CI の待ちの間に加えた未コミットの編集を消す
- 最終ゲートを回し直すときは最初に修正の担当だけを確かめる: 修正が要らずに通るはずの実行も、修正の担当を直すまで完了できない

## 対象範囲

含む:

- 最終ゲートの記録の形（`status` の決まり）
- 再開のときに最終ゲートを回し直すかの判定
- 最終ゲートの記録がある再開での、担当の起動の確かめと MVV の読み込み

含まない:

- `ndf refactor run` の引数と結果 JSON の形
- 完了の記録（`done`）の再利用の規則
- 再開のときの引数の比べ方（[cross-refactoring-scope-base-and-resume.md](cross-refactoring-scope-base-and-resume.md)）

## 仕様

### 構成要素と責務

パスは `plugins/ndf/src/ndf/domains/crossrefactor/` からの相対で書く。

| 要素 | 責務 |
| --- | --- |
| 停止の例外（`final_gate.py` の `GateStopped`） | 渡された記録のキーをコピーし、`status` を停止理由（`kind`）にした辞書を `record` に持つ。記録が無ければ `{"status": <kind>}`。渡された辞書そのものは書き換えない |
| 修正の担当の確かめ（`final_gate.py` の `require_fixer`・`FixerCheck`） | 確かめの関数が理由の文を返せば、`GateStopped("precondition", <理由>, <記録>)` を上げる |
| CI の経路（`final_gate.py` の `run_gate`） | CI の結果が修正を必要とし周が残っているとき、失敗したテストの取得・修正用の出力の初期化・`fix_or_undo` より前に `require_fixer` を呼ぶ |
| 手元のテストの経路（`local_gate.py` の `run_local_gate`） | 基準側との比較（`_compare`）が直させる suite を返した直後、修正中の印 `fixing` の保存と `fix_or_undo` より前に `require_fixer` を呼ぶ |
| 最終ゲートの関数（`drive.py` の `_final`） | 記録の `status` が `passed` のときだけ最終ゲートを飛ばす |
| 記録の保存（`drive.py` の `_record_final`） | 停止の例外の `record` をそのまま `final` に保存し、実行の停止（`DriveStopped`）に変える |
| 工程の流れ（`drive.py` の `_steps`・`_fixer_check`） | `final` がある状態から始めた実行（`resumed_final`）では `_ready` と `_read_mvv` を飛ばし、修正の担当だけを確かめる関数を最終ゲートへ渡す。始めに `_ready` で確かめた実行では、何も確かめずに None を返す関数を渡す |

### 最終ゲートの記録

| キー | 型 | 決まり |
| --- | --- | --- |
| `status` | 文字列 | `passed` か停止理由（結果 JSON の `cause.kind` と同じ値）。この変更の後に書く記録では欠けない。前のバージョンが残した `{}` では欠ける |
| `rounds`・`head`・`means` ほか | 経路ごと | 渡された記録のキーをそのまま残す。停止理由によっては無い |

修正の担当を起動できずに止まった記録は、`status` が `precondition` で、`rounds` と `head`（手元のテストの経路では加えて `means`）を持つ。

### 再開のときの判定

```mermaid
flowchart TD
    S["再開"] --> F{"final の記録があるか"}
    F -->|無い| N["_ready と _read_mvv の後、提案から"]
    F -->|ある| P{"status が passed か"}
    P -->|passed| D["最終ゲートを飛ばして完了へ"]
    P -->|停止理由・status が無い・辞書でない| G["最終ゲートを回し直す<br/>提案と実装はやり直さない"]
    G --> C{"修正が必要と判定したか"}
    C -->|しない| E["その結果で終える"]
    C -->|した| R{"修正の担当を起動できるか"}
    R -->|できる| X["修正の担当を起動"]
    R -->|できない| Q["precondition で止まる"]
```

`_init`・`_plan`・`_items` は、今と同じく済んだ記録を見て何もしない。

### 常に成り立つ条件

| # | 条件 |
| --- | --- |
| I1 | 停止の例外が持つ記録の `status` は、その停止理由と同じ値である |
| I2 | 最終ゲートを飛ばすのは、`status` が `passed` の記録だけである |
| I3 | 修正の担当を起動できないことで止まるとき、失敗したテストの取得・修正の担当の起動・作業場所の `git reset --hard` は行わない。手元のテストの経路では `fixing` も保存しない |

## エラー処理

| 場合 | 結果 |
| --- | --- |
| 最終ゲートが任意の停止理由で止まった | その停止理由で止まり、`final` に `status` が停止理由の記録を保存する |
| 再開で `final` が `{}`・辞書でない | 例外で落ちずに最終ゲートを回し直す |
| 再開で修正が必要になり、修正の担当を起動できない | `precondition`。理由は修正の担当を起動できない理由 |
| 再開で修正が必要にならない（通った・基準側でも落ちる・テスト環境の不備・修正回数の上限） | 修正の担当の確かめをせず、それぞれの結果か停止理由で終える |

## 運用

- 最終ゲートで止まったら、停止の原因（衝突・push の拒否など）を直し、同じコマンドで実行し直す。状態ファイルを手で直す必要は無い
- 完了報告（`report.md`）の「最終ゲート」の行には、止まった実行で停止理由の記録が出る
- 修正の担当を起動できず修正も必要になる再開では、止まるまでに次の処理が走る
  - CI の経路: 送信（ブランチの取得と載せ直し、push が各 1 回）、マージできるかの PR の照会 1〜3 回、CI の待ち 1 回。失敗したテストの情報の取得は打たない
  - 手元のテストの経路: PR のブランチの取得 1 回、テストの実行 1 回以上、テストが落ちたときは基準側との比較 1 回
- 記録が壊れていても止まらず、最終ゲートを 1 回多く回すことがある

## テスト観点

テストは `plugins/ndf/tests/domains/crossrefactor/test_drive.py`・`tests/domains/crossrefactor/test_local_gate.py` にある。

- CI の経路の `base_conflict`・`push_rejected`、手元のテストの経路の `base_conflict` で止まった後の再開は、提案と実装の担当を起動せずに最終ゲートを回し直す。提案の担当を起動できなくした状態でも回し直す
- 停止理由ごとに、記録の `status` が結果 JSON の `cause.kind` と同じ値になる。記録を渡さない停止（`base_conflict`・`push_rejected`・`precondition`・`fix_limit`）と渡す停止（`ci_failed`・`test_failed`）の両方で確かめる
- `"final": {}` を持つ状態ファイルの再開は、例外で落ちずに最終ゲートを回し直す
- `status: passed` の記録を持つ実行の再開は、最終ゲートを回し直さない。修正の担当を起動できなくても完了へ進む
- `ci_failed` で止まった後の再開は、最終ゲートを回し直す
- 修正が必要だと判定した直後に修正の担当を起動できないとき、記録の `status` が `precondition` になり `rounds`・`head`（手元のテストの経路では `means` も）が保存される。失敗したテストの取得と修正の担当の起動が呼ばれず、作業場所の未コミットの編集が残る。手元のテストの経路では `fixing` を保存しない
- 修正の担当を起動できなくても、基準側でも落ちる場合と修正回数の上限の場合は、確かめを呼ばずに `test_failed` で止まる

## 関連リンク

- [#5335](https://github.com/devbasex/ai-plugins/issues/5335)（この仕組みを決めた課題）・PR [#5547](https://github.com/devbasex/ai-plugins/pull/5547)（スプリントの PR）
- [cross-refactoring-verify-and-final-gate.md](cross-refactoring-verify-and-final-gate.md)（最終ゲートと最終ゲートの修正）
- [cross-refactoring-local-test-gate.md](cross-refactoring-local-test-gate.md)（手元のテストの経路の最終ゲート）
- [cross-refactoring-scope-base-and-resume.md](cross-refactoring-scope-base-and-resume.md)（再開のときの引数の比べ方）
- [ndf-default-launch-sprint-pr.md](ndf-default-launch-sprint-pr.md)（最終ゲートの CI の待ちの出力）
