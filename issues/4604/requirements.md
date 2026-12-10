# CI の待ち: マージ先と衝突した PR では、ほかのチェックが一覧にあっても「衝突」と返し、プランがマージ先をマージする経路へ進む（#4604）

元の Issue: https://github.com/devbasex/ai-plugins/issues/4604

## 何が起きたか

2026-11-27、スプリント（ https://github.com/devbasex/ai-plugins/issues/1959 ）の実装の工程で、ユニットの PR #4596 の実装のプランが、CI の待ちのステップ（`ci`）で人の手当てを待つ状態になって止まった。CI の待ち（`ndf ci watch`）は、必須のチェック 15 個がすべて PR に無い（`missing`）と 1 秒で判定し、停止理由 `precondition` を返した。15 個は、このときの PR の必須のチェックの数である。「起きている問題」の `missing` に 2 個だけが並ぶのは、手元の再現で必須として 2 個だけを渡したためである。

このとき PR #4596 はマージ先（スプリントブランチ）と衝突していた。cross-review の間に、別のユニットの PR #4597 が同じファイルを変えてスプリントブランチへマージされたためである。GitHub は衝突した PR のテストのワークフローを起動しないので、必須のチェックは 1 つも作られていなかった。

当時の実装のプランにも、CI の待ちが衝突（`base_conflict`）を返したときに、マージ先の変更をユニットのブランチへ取り込むステップ（`base-sync`）へ進む経路があった。しかし `missing` が返ったので、この経路は使われなかった。supervisor が手でマージ先をマージし、衝突を解いて、プランを `--from ci` で実行し直した。

2026-11-27 には、PR #4683（ https://github.com/devbasex/ai-plugins/issues/2944 のユニット B3a）でも同じ形で止まった（必須のチェック 15 個がすべて `missing`、1.3 秒で `precondition`。PR #4682 のマージで 5 ファイルが衝突）。

## 種類

不具合（実装のプランは、CI の待ちが衝突を返したらマージ先をマージすると定めており、`ndf ci watch` も衝突した PR を衝突として返すと約束しているのに、チェックの一覧に別のチェックがあるときはその約束が守られないため）

## 今の姿

実装のプランの CI の待ちのステップ（`ci-before-review` と `ci`）は、`ndf ci watch --pr <番号> --required=<必須のチェック>…` を実行する。結果が衝突（`base_conflict`）なら、マージ先をマージするステップ（`base-sync`）へ進み、そのマージで衝突すれば修正担当が直すステップ（`fix-base`）へ進む（`plugins/ndf/contracts/templates/parts/steps.json` の `ci`・`base-sync`、`plugins/ndf/contracts/templates/impl.json`）。

`ndf ci watch` が衝突を返す経路は、今は次の 2 つだけである。

| 経路 | 条件 | 根拠 |
| --- | --- | --- |
| 起動の引数で確かめる | `--base` を渡し、PR が衝突している | `plugins/ndf/src/ndf/ci_cli.py` の `_target_changed`。実装のプランは `--base` を渡さない |
| チェックの一覧が空の間の監視 | PR の HEAD のチェックの一覧が 1 件も無く、PR が衝突している | `plugins/ndf/src/ndf/adapters/ci.py` の `NoChecks`（ https://github.com/devbasex/ai-plugins/issues/5230 で 2026-12 に入った） |

**根本原因**: 衝突した PR でも、マージ先の側で動くワークフロー（`pull_request_target` で起動するもの）はチェックを作る。PR #4596 の HEAD（178909717b5d）には、リリースの CD と Renovate の確かめのチェック 6 件（`merge`・`assemble`・`publish`・`renovate-gate-merge-queue`・`approval-check`・`renovate-gate`）が付き、すべて終わっていた（2026-12-07 に GitHub の API で確かめた）。

`ndf ci watch` の読み取り（`ci.py` の `read`）は、一覧にあるチェックがすべて終わった後も必須のチェックが現れなければ `missing` と判定する。チェックの一覧が空でないので、衝突を確かめる監視（`NoChecks`）は働かない。PR の衝突の状態（`mergeable`・`mergeStateStatus`）を読まないまま `missing` と判定し、停止理由 `precondition` を返す。

#5230 の直しは「チェックの一覧が空」の場合だけを扱っており、マージ先の側のワークフローを持つリポジトリ（ai-plugins を含む）では、この形が今も残る。

## 起きている問題

PR #4596 の実装のプランの `ci` ステップが返した結果 JSON:

```json
{"tool": "ci", "status": "stopped", "summary": "#4596（178909717b5d）の CI: missing", "metrics": {"rounds": 1, "elapsed": 1.0}, "cause": {"kind": "precondition", "detail": "#4596（178909717b5d）の CI: missing"}}
```

このとき PR の `mergeable` は `CONFLICTING`、`mergeStateStatus` は `DIRTY` だった。

2026-12-07 の main（7c143e01e、NDF 11.3.5）で、上の 6 件の終わったチェックを一覧として `read` へ渡すと、次のとおり判定した。

```text
verdict=missing listed=True settled=True missing=['lint', 'pytest'] cause=precondition
```

これは、上の 2026-11-27 の止まりとは別の、手元での再現である。2026-11-27 の止まりでは、PR の必須のチェック 15 個がすべて一覧に無かった。手元の再現では、必須のチェックとして `lint`・`pytest` の 2 個を `read` へ渡した。`missing` は、必須として渡したチェックのうち一覧に無いものを並べる（`ci.py` の `read`）。一覧の 6 件はどれも必須のチェックではないので、渡した 2 個がそのまま `missing` に並んだ。どちらの場合も、一覧には必須でないチェックだけがあった。

## 期待する結果

PR がマージ先と衝突しているときは、チェックの一覧にほかのチェックがあっても、`ndf ci watch` が衝突（`base_conflict`）を返す。実装のプランは `base-sync` → `fix-base` へ進み、人の手当てを待たない。

## 再現手順

1. ユニットのブランチから、スプリントブランチ宛ての PR を出す（PR #4596）
2. cross-review の間に、別のユニットの PR（#4597）が同じファイル（`ndf-files.json`・`rules.json`・実装計画）を変えてスプリントブランチへマージされる
3. プランが `ci` に着き、`ndf ci watch` が 1 秒で `missing` を返して止まる

手元で確かめるときは、マージ先の側のワークフローが作った終わったチェックだけを持つ一覧を `read` へ渡す（上の「起きている問題」）。

## 環境

- 発生: NDF 11.0.43、Claude Code、Linux
- 2026-12-07 の main（7c143e01e、NDF 11.3.5）でも、読み取りの判定が同じであることを確かめた
- マージ先の側で動くワークフロー（`pull_request_target`）を持つリポジトリで起きる。ai-plugins は `.github/workflows/` のリリースの CD と Renovate の確かめが当たる

## なぜ困るか

- 並行するユニットを持つスプリントでは、レビューの間にマージ先が進み、衝突がよく起きる。そのたびに実装のプランが止まり、supervisor か conductor が手でマージ先をマージし、プランを実行し直す必要がある
- プランが持つマージ先をマージする経路（`base-sync` → `fix-base`）が、衝突のときに使われない
- 停止理由が `precondition`（設定や前提の誤り）になるので、受けた側は衝突だと分からず、原因を調べる手間がかかる

## 目的

- マージ先と衝突したユニットの PR を、実装のプランが人の手当てなしでマージ先のマージへ進められるようにすることです（プロジェクト MVV の Value 3「同じ手順は毎回同じ結果になる」は、判断が不要な手順は仕組みが進めると定めている。衝突したときにマージ先を取り込むのは、判断が不要な手順である。あわせて、人の手当てを待つ時間を減らすため）
- 必須のチェックが本当に無いとき（設定の誤りなど）は、今と同じく止まって知らせることです（設定の誤りを衝突と取り違えて、マージ先のマージを繰り返さないため）

## 対象範囲

含む:
- `ndf ci watch` が、チェックの一覧に必須でないチェックがあり、必須のチェックが現れないまま一覧のチェックがすべて終わったときに、PR の衝突を確かめて衝突なら `base_conflict` を返すこと
- 実装のプランの `ci-before-review` と `ci` の両方のステップ（同じ `ndf ci watch` を使う）

含まない:
- 衝突の確かめ（`conflict-check`）のステップを置く位置の変更（`ndf ci watch` が衝突を返せば、プランの今の経路で足りるため）
- チェックの一覧が空のときの扱い（#5230 で直してある）
- 衝突していないのに必須のチェックが現れないとき（#5041 の要求仕様書で扱う）

## 受け入れ条件

- [ ] 1. PR がマージ先と衝突していて（REST の `mergeable` が false）、チェックの一覧に必須でないチェックだけがあり、それらがすべて終わっているとき、`ndf ci watch` は停止理由 `base_conflict` を返す
- [ ] 2. 条件 1 の場面で、実装のプランは `ci`（と `ci-before-review`）の後に `base-sync` へ進み、人の手当てを待つ状態にならない
- [ ] 3. 条件 1 の結果の説明（`summary` か `cause.detail`）に、PR がマージ先と衝突していることが書かれている
- [ ] 4. GitHub が衝突の有無を計算中（`mergeable` が null）のときは、`missing` と判定せずに計算が終わるのを待ち、衝突なら `base_conflict`、衝突していなければ条件 5 の判定へ進む
- [ ] 5. PR が衝突しておらず、一覧のチェックがすべて終わっても必須のチェックが現れないときは、今と同じく `missing`（停止理由 `precondition`）を返す（退行しない）
      前提の確かめ: 2026-12-07 の main（7c143e01e）で、必須でない終わったチェックだけを `read` へ渡すと `verdict=missing`・停止理由 `precondition` になった
- [ ] 6. チェックの一覧が空で PR が衝突しているときは、今と同じく `base_conflict` を返す（#5230 の振る舞いを保つ。退行しない）

## 影響

| 対象 | 影響 |
| --- | --- |
| 公開インタフェース | 変わらない（`ndf ci watch` の引数と結果 JSON の形は同じ。同じ場面で返る停止理由が `precondition` から `base_conflict` に変わる） |
| 重さ | これまで、衝突のたびに実装のプランが止まり、人の手当て（マージ先のマージとプランの実行し直し）を待っていた。修正までの回避の手段は、手でマージ先をマージし `--from ci` で実行し直すことである |
| データ | 変わらない |
| 既存の振る舞い | この Issue の修正により、必須のチェックが現れず一覧のチェックがすべて終わったときに、PR の衝突の状態を読むようになる。衝突していれば返す停止理由が変わる |

## 検証手段

| 項目 | 手段 |
| --- | --- |
| テスト | `uv run --frozen --project plugins/ndf pytest -c plugins/ndf/pyproject.toml --rootdir plugins/ndf plugins/ndf/tests -q -n 4`（CI テストの設定があるので、合否は PR の CI の `pytest` で決める。GitHub の応答はテストダブルで与える） |
| 静的解析・型検査 | `bash scripts/check-lint.sh` |
| 手動確認 | リリースの後、スプリントでユニットの PR が衝突したときに、実装のプランが `base-sync` へ進んだことを、プランの状態ディレクトリの `ci.json` と進捗ログで確かめる |

## 起票者の推定

| # | 条件 | 推定の根拠 | この要求での扱い |
| --- | --- | --- | --- |
| S1 | `adapters/github.py` の衝突の分類（`dirty` → `base_conflict`）はマージの拒否の分類にだけ使われ、`ci watch` の判定は `mergeStateStatus` を読んでいない | Issue の本文の「起票者の推定」（`src/ndf/adapters/github.py:57` と `src/ndf/ci_cli.py` の `_items` を読んだ） | 一部を採る。2026-12 に一覧が空の場合だけ衝突を読むようになった（#5230）。一覧が空でない場合に読まないことを「今の姿」で確かめた |
| S2 | 衝突の確かめ（`conflict-check`）は push の直後にしか実行されないため、レビューの後に起きた衝突を拾えない | Issue のコメント（PR #4683 の再発の報告） | 事実として採る。直し方として `conflict-check` の位置は変えない（対象範囲の「含まない」） |

## リクエスト（原文）

Issue の本文（書き手: 起票者、日付: 2026-11-27）を、書き換えずに載せる。

```text
## 起きている問題

実装のプランの `ci` ステップ（`ndf ci watch --pr <番号> --required ...`）が、宛先のブランチと衝突した PR で、必須のチェック 15 個をすべて `missing` と読み、`precondition` で止まった。

{"tool": "ci", "status": "stopped", "summary": "#4596（178909717b5d）の CI: missing", "metrics": {"rounds": 1, "elapsed": 1.0}, "cause": {"kind": "precondition", "detail": "#4596（178909717b5d）の CI: missing"}}

このとき PR の `mergeable` は `CONFLICTING`、`mergeStateStatus` は `DIRTY` で、衝突のため CI のワークフローは起動していなかった。プランは `ci` の `on_cause` の `base_conflict` → `base-sync`（宛先を取り込む）へ流れず、`human` へ止まった。

## 期待する結果

PR が宛先と衝突している（`DIRTY`）ときは、`ndf ci watch` が `base_conflict` を返し、プランが `base-sync` → `fix-base` へ進む。

## 再現手順

1. 単位のブランチから、スプリントブランチ宛ての PR を出す（PR #4596）
2. cross-review の間に、別の単位の PR（#4597）が同じファイル（`ndf-files.json`・`rules.json`・実装計画）を変えて宛先へマージされる
3. プランが `ci` に達し、`ndf ci watch` が 1 秒で `missing` を返して止まる

## 環境

- NDF 11.0.43（`/home/ubuntu/.claude/plugins/cache/ai-plugins/ndf/11.0.43`）
- Claude Code、Linux

## 影響

レビューの間に宛先が進むと、並行する単位を持つスプリントでは衝突がよく起きる。そのたびに実装のプランが人へ止まり、supervisor が手で宛先を取り込み、プランを打ち直す必要がある。`base-sync` の経路がそもそも使われない。

## 起票者の推定

- `adapters/github.py` の `_REFUSAL_KINDS`（`dirty` → `base_conflict`）はマージの拒否の分類にだけ使われ、`ci watch` の判定は `mergeStateStatus` を読んでいない（推した出所: `src/ndf/adapters/github.py:57` と `src/ndf/ci_cli.py` の `_items`）

## 由来

PR #4596（#1959 の単位 A2）。プランの `ci` ステップの結果（作業ディレクトリの `plan.state/ci.json`）で見つけた。この単位の受け入れ条件（1959:9・10・14）は起動の承認が対象で、CI の待ちのコマンドは含まないため範囲外とした。根拠: Value 3（同じ手順は毎回同じ結果になる。判断の不要な待ちと検査は仕組みが進める）、MVV バージョン 11。回避として、手で宛先を取り込み衝突を解いてから `--from ci` で打ち直した。
```

Issue のコメント（書き手: 起票者、日付: 2026-11-27）:

```text
## 同じ形の再発（PR #4683、#2944 の単位 B3a）

この課題と同じ形で、もう一度止まった。

- 実装のプランの `ci` のステップ（`ndf ci watch`）が、必須のチェック 15 個をすべて `missing` と読み、1.3 秒で `precondition` を返した
- PR の `mergeStateStatus` は `DIRTY` で、衝突のため CI のワークフローは起動していなかった
- 原因: cross-review の間に、別の単位の PR #4682（B2a）が宛先へマージされた。`model_choice.py`・実装計画・名前の表など 5 ファイルが衝突した
- プランは `base-sync` へ進まず、人へ止まった。衝突の確かめ（`conflict-check`）は push の直後にしか打たれないため、レビューの後に起きた衝突を拾えない

回避として、supervisor が手で宛先を取り込み、衝突を解いてからプランを打ち直す。

由来: PR #4683（#2944 の単位 B3a）、作業ディレクトリの `plan.state/ci.json`
```
