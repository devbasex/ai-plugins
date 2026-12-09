# cross-refactoring: 最終ゲートで止まった実行を、同じコマンドで最終ゲートからやり直せるようにする（#5335）

元の Issue: https://github.com/devbasex/ai-plugins/issues/5335

まとめた Issue: #3890（ https://github.com/devbasex/ai-plugins/issues/3890 ）、#4163（ https://github.com/devbasex/ai-plugins/issues/4163 ）。閉じた #4007（ https://github.com/devbasex/ai-plugins/issues/4007 ）も同じ形の報告で、#3890 の重複として閉じている。

## 何が起きたか

リファクタリングの実行（`ndf refactor run`）は、改善の項目を適用した後、最後に最終ゲートで CI かテストの合否を確かめる。この最終ゲートがベースブランチとの衝突（`base_conflict`）で止まった後、衝突を解いて同じコマンドで実行し直すと、捕まえない例外 `KeyError: 'status'` で落ちた。ここでの「同じコマンド」は、同じ引数の `ndf refactor run` である。工程の中では、止まったステップを打ち直す `ndf progress retry` が、このコマンドを実行し直す。これが 2026-11-21 から 2026-12-07（JST）までに、少なくとも 6 回起きた。

| 日付 | PR | NDF | 出所 |
| --- | --- | --- | --- |
| 2026-11-21 | #3964 | 11.0.13 | #4007 |
| 2026-11-22 ごろ | #4152（#3604・#3864 のスプリント） | 11.0.15 | #4163 |
| 記録なし | #4325（スプリント p9-lsplit-r2） | 11.0.24 | #4007 のコメント |
| 2026-12-03 | #5202（#5007 のスプリント） | 11.2.2 | #4163 の「再発」 |
| 2026-12-03 06:00（JST）ごろ | #5152（レーン lmq） | 記録なし | #3890 の「再発」 |
| 2026-12-07（JST） | #5319（レーン lrelstuck） | 11.3.1 | #3890 のコメント |

困ったのは、リファクタリングの工程を流していた conductor（スプリントを受け持ち、工程を順に流す AI）と、その作業を見ていた利用者である。採った項目と push したコミットは残っていたのに、同じコマンドでは先へ進めなかった。そのたびに、状態ファイルから中身の無い最終ゲートの記録を手で外して実行し直すか（#4163・#3890）、状態ファイルに触れずに `ndf ci watch` で PR の CI を手で確かめた（#4007）。

## 種類

不具合（確定仕様は「最終ゲートで止まった実行は提案と実装をやり直さない」と定め、止まった後は原因を直して実行し直すよう案内している。この約束に戻すため。約束は「今の姿」に示す）

## 今の姿

最終ゲートは、リファクタリングの実行の最後に、全体テストか CI で合否を確かめる手順である。確定仕様は、停止時に作業の記録（状態ファイル `rf<PR>/state.json`）を残し、原因を直してから、停止した工程を再実行する `ndf progress retry` で続けると定めている。中断と再開については「最終ゲートで止まった実行は提案と実装をやり直さない」と定めている（[cross-refactoring-local-test-gate.md](../../docs/specifications/cross-refactoring-local-test-gate.md) の停止の表と「中断と再開」）。ところが、最終ゲートの一部の停止では、この再実行に失敗していた。

これまでの動きは次のとおりだった（main の 07325531d、NDF 11.3.3 で確かめた）。

| 動き | これまでの振る舞い | 根拠 |
| --- | --- | --- |
| 最終ゲートが止まったとき | 停止を知らせる例外（`GateStopped`）が持つ記録を、そのまま状態ファイルの `final` に保存していた | [drive.py の `_record_final`](../../plugins/ndf/src/ndf/domains/crossrefactor/drive.py) |
| 記録を持たない停止 | 例外に記録を渡さないと、記録は中身の無い `{}` になっていた。CI の経路の `base_conflict`・`push_rejected`、手元のテストの経路（`--local-test`）の `base_conflict`・すべての `precondition`・修正回数の上限（`fix_limit`）が、記録を渡していなかった。記録を渡す停止（`ci_failed`・`refused`・`work_stopped` など）は、`status` に停止理由を入れていた | [final_gate.py の `GateStopped`・`send`・`run_gate`](../../plugins/ndf/src/ndf/domains/crossrefactor/final_gate.py)、[local_gate.py](../../plugins/ndf/src/ndf/domains/crossrefactor/local_gate.py) |
| 実行し直したとき | 最終ゲートの関数（`_final`）の先頭が、`final` があれば必ず `status` を持つとして `run.state["final"]["status"]` を読み、`passed` なら最終ゲートを飛ばしていた | [drive.py の `_final`](../../plugins/ndf/src/ndf/domains/crossrefactor/drive.py) |

**根本原因:** 最終ゲートの止まった記録を書く側と読む側で、記録の形の決まりが食い違っていた。書く側は記録を省いた停止で `{}` を保存し、読む側は `status` が必ずあるものとして読んでいた。そのため、記録を省いた停止の後に実行し直すと、最終ゲートの関数の先頭で `KeyError` が起きていた。

## 事象

```text
File ".../domains/crossrefactor/drive.py", line 593, in _final
    if "final" in run.state and run.state["final"]["status"] == "passed":
KeyError: 'status'
{"tool": "refactor", "status": "stopped", "summary": "refactor が捕まえない例外で止まった: KeyError: 'status'", ...}
```

止まった実行の状態ファイルの `final` は `{}` だった。11.2.2 以降は、同じ判定が `drive.py` の 690 行で起きている。

## 期待する結果

最終ゲートがどの停止理由で止まっても、同じコマンドで実行し直すと、提案と実装をやり直さずに最終ゲートからやり直す。例外で落ちない。止まった記録には停止理由を残す。

## 再現手順

1. ベースブランチと衝突する PR で `ndf refactor run --pr <番号> ...` を打ち、項目を採った後に最終ゲートが `base_conflict` で止まるのを待つ
2. 衝突を解いて push し、同じコマンドを実行し直す → `KeyError: 'status'` で落ちる

`push_rejected`（PR のブランチへ送れない）で止まった後に実行し直しても、同じ経路を通る（#3890。コードを読んで確かめた。実行しての確かめはしていない）。

## 環境

- 観測した NDF: 11.0.13・11.0.15・11.0.24・11.2.2・11.3.1
- 原因のコードは、main の 07325531d（NDF 11.3.3）でも同じだった
- Claude Code / Linux

## なぜ困るか

- 最終ゲートの衝突は、スプリントブランチへベースブランチをマージするたびに起きうる。6 回の記録のとおり、普段の運用で繰り返し起きる
- 同じコマンドで先へ進めないため、conductor は状態ファイルを手で書き換えるか、最終ゲートと同じ確かめを手で行うしかない。状態ファイルの手での書き換えは、cross-refactoring の手順が避けるよう求めている操作である（#4007）
- 状態ファイルを消して実行し直すと、提案と実装を最初からやり直すことになり、採った項目の費用が無駄になる

## 目的

- この変更により、最終ゲートで止まった実行を、同じコマンドで最終ゲートから続けられるようにする（採った項目と push したコミットを捨てず、状態ファイルを手で書き換えずに済むようにするため）
- この変更により、止まった最終ゲートの記録に停止理由を残す（後から状態ファイルを読んで、何で止まったかを確かめられるようにするため）

## 対象範囲

含む:
- CI の経路と手元のテストの経路（`--local-test`）の両方の最終ゲート
- 最終ゲートのすべての停止理由（`base_conflict`・`push_rejected`・`precondition` など、記録を省いていたものを含む）
- この変更の前のバージョンが残した、中身の無い最終ゲートの記録（`"final": {}`）を持つ状態ファイルからの実行し直し

含まない:
- ベースブランチとの衝突を自動で解くこと（衝突を解くのは今と同じく利用者か conductor であるため）
- 最終ゲートを通った（`passed`）記録と、完了の記録（`done`）を再利用する規則（この不具合とは別の経路で、今のまま正しく動くため）
- リファクタリングの対象にするファイル（範囲）の決め方と、前回と違う引数で実行し直したときに再開を断る判定（#4634、 https://github.com/devbasex/ai-plugins/issues/4634 で扱う）

## 受け入れ条件

- [ ] 1. 前提: CI の経路で、項目を採った後に最終ゲートが `base_conflict` で止まり、状態ファイルが残っている
      操作: 衝突を解いて push し、同じコマンドを実行し直す
      結果: 例外で落ちず、提案と実装をやり直さずに最終ゲートを回し直す
- [ ] 2. CI の経路で最終ゲートが `push_rejected` で止まった後に、原因を直して同じコマンドを実行し直すと、1 と同じく最終ゲートを回し直す
- [ ] 3. 手元のテストの経路（`--local-test`）で最終ゲートが `base_conflict` で止まった後に、衝突を解いて同じコマンドを実行し直すと、1 と同じく最終ゲートを回し直す
- [ ] 4. 最終ゲートがどの停止理由で止まっても、状態ファイルの最終ゲートの記録に、その停止理由（結果 JSON の `cause.kind` と同じ値）が残る
- [ ] 5. この変更の前のバージョンが残した、中身の無い最終ゲートの記録（`"final": {}`）を持つ状態ファイルで同じコマンドを実行し直すと、例外で落ちずに最終ゲートを回し直す
- [ ] 6. 最終ゲートを通った（`status` が `passed`）記録を持つ実行を実行し直すと、これまでと同じく最終ゲートを回し直さない（退行しない）
      前提の確認: [drive.py の `_final`](../../plugins/ndf/src/ndf/domains/crossrefactor/drive.py) の先頭の判定は、`status` が `passed` のときだけ最終ゲートを飛ばす（コードを読んで確かめた、11.3.3）
- [ ] 7. 記録を渡す停止（`ci_failed` など）で止まった後に実行し直すと、これまでと同じく最終ゲートを回し直す（退行しない）
      前提の確認: [final_gate.py の `_record`](../../plugins/ndf/src/ndf/domains/crossrefactor/final_gate.py) は `status` に停止理由を入れ、`_final` はそれを `passed` でないとして最終ゲートへ進む（コードを読んで確かめた、11.3.3）

## 影響

| 対象 | 影響 |
| --- | --- |
| 公開インタフェース | 変わらない（`ndf refactor run` の引数と結果 JSON の形は変えない） |
| 重さ | これまでは、最終ゲートで止まった実行を同じコマンドで続けられず、状態ファイルの記録を手で直して実行し直すか、`ndf ci watch` で CI を手で確かめていた。この変更の後は、停止の原因を直して同じコマンドで続けられる |
| データ | 状態ファイルの最終ゲートの記録に、停止理由が必ず入るようになる。前のバージョンが残した `{}` も読める（受け入れ条件 5） |
| 既存の振る舞い | この変更では、次の 3 つを変える。(1) 最終ゲートが止まったときに、停止理由を記録に保存する。(2) 実行し直したときに、最終ゲートの関数（`_final`）の先頭で、最終ゲートを回し直すかを判定する条件を変える。(3) 最終ゲートの記録がある実行を再開するときは、提案や計画にだけ使う担当の起動の確かめと MVV の読み込みを省く。修正の担当を起動できるかは、最初ではなく、修正が必要だと分かった時点で確かめる。そのため、再開した時点で最終ゲートを通過済みの場合と、最終ゲートを回し直して通過した場合は、修正の担当を起動できなくても完了する。この変更の後は、修正の担当を起動できなくても、最終ゲートが修正を頼まずに止まった場合は、その停止理由を返す。たとえば、変更前のコード（基準側）でも同じテストが失敗した場合は `test_failed` を返す。修正が必要で、修正の担当を起動できない場合は、CI の経路では PR のブランチへの送信と CI の結果の確認の後に止まる。手元のテストの経路では、テストと基準側との比較の後に止まる（これまでは、どちらの経路でも、最初の担当の確かめで何も実行せずに止まっていた） |

## ドメインイベント

| # | イベント | 引き金 | 失敗したとき | 順序の前提 |
| --- | --- | --- | --- | --- |
| E1 | 改善の項目を採り、コミットを作った | `ndf refactor run` の実装の手順 | 項目を取り消す（今と同じ） | — |
| E2 | 最終ゲートが止まり、停止理由を記録に残した | 衝突・push の拒否・CI の失敗など | 停止理由を結果 JSON で返す | E1 |
| E3 | 利用者か conductor が原因を直した | 人か工程 | 直せなければ実行し直さない | E2 |
| E4 | 同じコマンドで実行し直し、最終ゲートからやり直した | 人か `ndf progress retry` | 同じ原因が残っていれば、E2 と同じ停止理由で止まる | E2・E3 |

## 検証手段

| 項目 | 手段 |
| --- | --- |
| テスト | `uv run --frozen --project . --all-extras pytest plugins/ndf/tests/domains/crossrefactor -q -n 4` |
| 静的解析・型検査 | `bash scripts/check-lint.sh` |
| 手動確認 | リリースの後に、最終ゲートが `base_conflict` で止まった実行が出たとき、conductor が衝突を解いて同じコマンドを実行し直し、最終ゲートから進むことを見る |

## リリース後の確認の計画

| 条件 | 経路を動かすバージョン | 確かめる時点 |
| --- | --- | --- |
| 1. `base_conflict` で止まった後、同じコマンドで最終ゲートからやり直す | 配ったバージョン | このリリースの後 |
| 5. 前のバージョンが残した `{}` の記録からも最終ゲートをやり直す | 配ったバージョン | このリリースの後 |

## 起票者の推定

| # | 条件 | 推した出所 | この要求での扱い |
| --- | --- | --- | --- |
| S1 | 最終ゲートが止まった実行を同じコマンドで実行し直すと、最終ゲートからやり直す（`final` に `status` が無い・`passed` でない記録は済んでいないとみなす） | #4163 の本文の「期待する結果」 | 受け入れ条件 1・5（括弧の中の判定の仕方は設計が決める） |
| S2 | 止まった記録には停止理由（`kind`）を残す | #4163 の本文の「期待する結果」 | 受け入れ条件 4 |
| S3 | 最終ゲートがどの理由で止まっても、実行し直しは最終ゲートを回し直すか、停止理由を結果 JSON で返す。例外で落ちない | #3890 の本文の「期待する結果」 | 受け入れ条件 1〜3・5（「停止理由を結果 JSON で返す」だけで終える案は採らない。確定仕様が最終ゲートからのやり直しを約束しているため） |
| S4 | 原因は `GateStopped` に記録が渡されないこと | #3890 の本文の「起票者の推定」 | 採らない（根本原因は書く側と読む側の食い違いで、どちらで直すかは設計が決める。「今の姿」に示した） |
| S5 | `base_conflict`・`push_rejected` 以外に `final` が `{}` になる経路は、CI の経路には無い | #3890 の本文の「起票者の推定」 | 採らない（手元のテストの経路の `base_conflict` と `precondition` も `{}` を残す。受け入れ条件 3・4 で扱う） |

## リクエスト（原文）

<details>
<summary>#4163 の本文（書き手: 起票者、日付: 2026-11-22。「再発」のセクションは 2026-12-03 に書き足された）</summary>

~~~text
## 事象

`ndf refactor run` の最終ゲートが止まった（例: `base_conflict`。PR がベースブランチと衝突して CI が始まらない）後、同じコマンドで打ち直すと、最終ゲートの前で捕まえない例外で止まる。

```text
File ".../domains/crossrefactor/drive.py", line 593, in _final
    if "final" in run.state and run.state["final"]["status"] == "passed":
KeyError: 'status'
{"tool": "refactor", "status": "stopped", "summary": "refactor が捕まえない例外で止まった: KeyError: 'status'", ...}
```

止まった実行の状態ファイル（`<作業場所>/.ndf/rf<PR>/state.json`）の `final` は `{}` だった。`_final` は `final_gate.GateStopped` の `exc.record` を `run.state["final"]` に書くが、`base_conflict` の止まりでは記録が空で、次の起動の `_final` の判定が `status` の無い記録を読む。

## 期待する結果

最終ゲートが止まった実行を同じコマンドで打ち直すと、最終ゲートからやり直す（`final` に `status` が無い・`passed` でない記録は済んでいないとみなす）。止まった記録には止まった理由（`kind`）を残す。

## 再現手順

1. ベースブランチと衝突する PR で `ndf refactor run --pr <N> ...` を打ち、項目を採った後に最終ゲートが `base_conflict` で止まるのを待つ
2. 衝突を解いて push し、同じコマンドを打ち直す → 上の KeyError

## 環境

- `plugins/ndf`（main の 3d5279f9f 以降、11.0.15）
- 由来: #3604 #3864 のスプリントのリファクタリングの工程（PR #4152）。回避として状態ファイルの空の `final` を消して打ち直した

## 再発（2026-12-03）

PR #5202（#5007 のスプリント）の工程「リファクタリング」で再発した。最終ゲートが `base_conflict` で止まって `state.json` に空の `final`（`{}`）を残し、main を取り込んで打ち直すと `drive._final` の `run.state["final"]["status"]` で `KeyError: 'status'` になった（11.2.2）。空の `final` を状態ファイルから外して打ち直し、先へ進めた。
~~~

</details>

<details>
<summary>#3890 の本文（書き手: 起票者、日付: 2026-11-20。「再発」のセクションは 2026-12-03 に書き足された）</summary>

```text
## 事象
`ndf refactor run`（cross-refactoring）の最終ゲートが `base_conflict` か `push_rejected` で止まると、状態ファイルの記録 `final` が `{}` になる。同じ引数で打ち直すと、`plugins/ndf/src/ndf/domains/crossrefactor/drive.py` の `_final`（591 行から）の先頭の `run.state["final"]["status"]`（593 行）で `KeyError: 'status'` が起き、再開できない。

- `plugins/ndf/src/ndf/domains/crossrefactor/final_gate.py` の 58・77 行（`base_conflict`）と 61 行（`push_rejected`）の `GateStopped` は記録（`record`）を渡さない
- `drive.py` の 607 行は、止まったときに `exc.record` をそのまま `run.state["final"]` へ書く

実地でも同じ `KeyError` が起きた: `ndf refactor run --pr 3964`（2026-11-21、#4007）。

## 期待する結果
最終ゲートがどの理由で止まっても、打ち直しは最終ゲートを回し直すか、止まった理由を結果 JSON で返す。例外で落ちない。

## 再現手順
1. 最終ゲートでベースブランチとの衝突（`base_conflict`）が起きる状態で `ndf refactor run` を打つ
2. `final_gate.GateStopped` の `exc.record` が空のまま `run.state["final"]` に書かれ、`DriveStopped` で止まる
3. 同じ引数で打ち直すと `_final` が `KeyError: 'status'` で落ちる

`push_rejected`（PR のブランチへ送れない）で止まった後の打ち直しも同じ経路を通る。

原因の見立て: `GateStopped` を投げる側が記録（`status` を含む）を渡していない。

## 環境
- NDF 11.0.8（main `f1f51f992` で該当コードを確かめた）。main（c870db5f6、11.0.26）でも同じコード
- Claude Code / Linux

## 影響
cross-refactoring を使う利用者が、最終ゲートでベースブランチと衝突したあと、同じコマンドで再開できない。状態ディレクトリを消して最初からやり直す必要があり、提案・実装のやり直しの費用がかかる。

## 起票者の推定
- 原因は `GateStopped` に記録が渡されないこと（推した出所: #3879 U4 の worker の調査。PR #3889 のテストは `ci_failed` で止める形にして避けた）
- `base_conflict`・`push_rejected` 以外の止まり方で `final` が `{}` になる経路は、`final_gate.py` の `GateStopped` の呼び出し（103・131・161 行は記録を渡す）を読んだ範囲では無い。実行しての確かめは未確認

## 由来
PR #3889（issue #3879 の U4）。#3879 U4 の実装中に、`plugins/ndf/tests/domains/crossrefactor/test_drive.py` に候補のテストを足す作業で worker が見つけた。#3879 の受け入れ条件 1〜5（単位の PR のレビュー・リファクタリングの時機・つなぎ目・流し直し・語彙）はいずれも cross-refactoring の再開を対象にせず、実装計画の修正対象にも `_final` は含まれないため範囲外とした。根拠: Value 7「不具合が根本原因から直される」（再開を壊す不具合で、原因の場所 `_final` と `GateStopped` を直す必要がある。#3879 の単位の中で直すと範囲が広がるため別に起票した）（MVV バージョン 9）。

## 再発（2026-12-03 06:00 JST ごろ、p9 のレーン lmq、PR #5152）

- 最終ゲートが base_conflict で止まり、状態ファイル `.ndf/var/work/rf5152/state.json` に空の `final`（`{}`）が残った
- 衝突を解いて再開すると、`plugins/ndf/src/ndf/domains/crossrefactor/drive.py:690` の `run.state["final"]["status"]` が `KeyError: 'status'` で落ちた
- 回避: 状態ファイルから空の `final` を外して工程をやり直した
```

</details>

<details>
<summary>#3890 のコメント（書き手: 起票者、日付: 2026-12-06（UTC）。本文では 2026-12-07 JST と書いている）</summary>

```text
11.3.1 で再発（レーン lrelstuck、PR #5319 の cross-refactoring、2026-12-07 JST）。最終ゲートの push 前の base_conflict（自分の未送信のコミットが origin の先頭と衝突）で止まり、state.json に `"final": {}` が残った。衝突を解いて打ち直すと drive.py:690 の `run.state["final"]["status"]` が KeyError: 'status' で落ちた。原因は final_gate.GateStopped が record を省くと {} を保存すること（final_gate.py:36）と、_final が status の有無を見ないこと。回避は空の final を state.json から外して打ち直す。閉じた #4007 と同じ形。
```

</details>
