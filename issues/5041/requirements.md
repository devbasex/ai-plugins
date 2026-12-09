# CI の待ち: プランを組んだ後に必須のチェックの設定が変わっても、PR の CI が作らなくなったチェックを待って止まらない（#5041）

元の Issue: https://github.com/devbasex/ai-plugins/issues/5041

## 何が起きたか

2026-12-01、Issue #3692（ https://github.com/devbasex/ai-plugins/issues/3692 ）のスプリントを無人で進めていたとき、工程「設計」が設計 PR #5036 を作った直後の CI の待ち（ステップ `ci-before-review`）で止まった。停止理由は `precondition`、説明は「#5036（16239a3c9d1a）の CI: missing」（必須のチェックが PR に無い）だった。PR はマージ先と衝突していなかった。conductor が `ndf progress retry` で工程を実行し直すと通った。

Issue の起票者は、前のジョブが終わってから作られるチェックを、CI の待ちが無いと判定したと推した。この要求仕様書を書くために記録を調べたところ、止まった原因は別にあった。CI の待ちが待っていた必須のチェックの並びに、2026-11-30 に CI から外した `markdown-link-check` が入っていた。

## 種類

不具合（実装と設計のプランは、リポジトリの設定（`.ndf/project.json` の `ci.required_checks`）に書いた必須のチェックを待つと定めているのに、プランを組んだ後に設定が変わると、PR の CI がもう作らないチェックを待ち、`missing` で止まるため）

## 今の姿

`ndf progress` は、設計や実装などの工程ごとに、実行するステップの並び（プラン）をテンプレートから組み立てて実行する。プランは、工程に入ったときに 1 度だけ組む。テンプレートには `{{名前}}` の形で値を埋める所があり、プランを組むときに設定などから読んだ値をそこへ埋める。この値を差し込みの値と呼ぶ。`ndf progress` は、埋めた差し込みの値を `values.json` に保存する（`plugins/ndf/src/ndf/progress/invoke.py` の `prepare_plan`）。必須のチェックの並び（差し込み `required`）は、そのときの工程の worktree の `.ndf/project.json` の `ci.required_checks` から読む（同じファイルの `FILL_SOURCES`・`PROJECT_KEYS`）。

設計と実装のプランは、PR を作る前にマージ先を作業ブランチへマージする（ステップ `base-merge`。`plugins/ndf/contracts/templates/design.json`・`impl.json`）。そのため PR の HEAD には、プランを組んだ時点の worktree に無かったマージ先の変更が入ることがある。必須のチェックの並びは組んだときの値のまま変わらない。

CI の待ち（`ndf ci watch`）は、PR の HEAD に付いているチェックがすべて終わった後も必須のチェックが現れなければ `missing`（停止理由 `precondition`）と判定する（`plugins/ndf/src/ndf/adapters/ci.py` の `read`）。後から作られるチェックは、ほかのチェックが動いている間は待つ（ https://github.com/devbasex/ai-plugins/issues/2317 ）。

**根本原因**: プランを組んだ時点の必須のチェックの並びと、PR の HEAD の CI が作るチェックが食い違った。2026-12-01 の場面では次の順で起きた。

| 時刻（UTC） | 起きたこと | 根拠 |
| --- | --- | --- |
| 2026-11-30 13:27 | `markdown-link-check` のワークフローと、設定の `ci.required_checks` の行を外すコミット（34a09830b）ができた | https://github.com/devbasex/ai-plugins/issues/4883 |
| 2026-11-30 23:22 | そのコミットが main へマージされた（PR #5011） | `git log` |
| 2026-12-01 01:00 | 工程「設計」が始まった（作業の指示のファイルの作成時刻） | 工程の作業ディレクトリ |
| 2026-12-01 01:13 | 設計 PR #5036 を作った。PR の HEAD（16239a3c9d1a）は 34a09830b を含み、`markdown-link-check` を作らない | `git merge-base --is-ancestor` |
| 2026-12-01 01:13〜01:14 | CI の待ちのログは、毎回の待ちの一覧に `markdown-link-check` を出していた | ステップ `ci-before-review` のログ |
| 2026-12-01 01:14:12 | PR のチェックがすべて終わった（最後は `script-structure-check`。`pytest` は 01:14:11 に通った） | GitHub の API（2026-12-07 に確かめた） |
| 2026-12-01 01:14:16 | CI の待ちが `missing` で止まった | 進捗ログ |
| 2026-12-01 01:14:32 | `ndf progress retry` が差し込みの値を組み直した。新しい値に `markdown-link-check` は無く、CI の待ちは 11.7 秒で通った | `values.json`・`ci.json` |

プランを組んだときの worktree が、34a09830b を含まない状態だったことは、時刻からの推定である（工程の開始時の worktree の HEAD の記録は残っていない）。

起票者が推した形（後続のジョブのチェックを無いと判定した）は起きていない。後続のジョブ `pytest` が作られる前（01:14:07 より前）は、`script-structure-check` が実行中だったので、CI の待ちは `pytest` を待っていた（ログの「CI を待っている（53 秒）: script-structure-check, markdown-link-check, pytest」）。

## 起きている問題

ステップ `ci-before-review` の結果（進捗ログ）:

```text
工程 設計 が失敗した: ステップ ci-before-review が precondition で止まった: #5036（16239a3c9d1a）の CI: missing
```

CI の待ちのログ（抜粋）:

```text
CI を待っている（0 秒）: doc-line-limit-check, glossary-check, guard, lint, markdown-link-check, pytest, …
CI を待っている（42 秒）: script-structure-check, markdown-link-check, pytest
CI を待っている（53 秒）: script-structure-check, markdown-link-check, pytest
```

PR #5036 の HEAD に付いたチェック 28 件に、`markdown-link-check` は無かった。

## 期待する結果

CI の待ちは、PR の HEAD の CI が作る必須のチェックを待つ。プランを組んだ後にマージ先のマージで必須のチェックの設定が変わっても、外したチェックを待って止まらない。

## 再現手順

1. 工程（設計か実装）を始め、プランを組ませる。このとき worktree の `.ndf/project.json` の `ci.required_checks` にチェック X があり、X を作るワークフローもある
2. マージ先で、X のワークフローと設定の X の行を外す変更をマージする
3. 工程のプランがマージ先をマージし（`base-merge`）、PR を作って CI の待ちに着く
4. PR のチェックがすべて終わると、CI の待ちが X を `missing` として止まる

観測は 2026-12-01 の 1 回で、手順どおりに再現させたことはない。

## 環境

- NDF 11.0.63、Claude Code、Linux
- ステートマシン `sprint:2cea9b46d998:p9-le2e-r1-9dbdb9f74be2`、実行 `run-d46ee2e03cb11c0e9f56c1313f29f5e6`
- 工程の作業ディレクトリ: `.ndf/var/state/progress-work/a63fd65f0e84/design/design-g0`

## なぜ困るか

- 無人で流すスプリントが設計や実装の工程で止まり、conductor が原因を調べて工程を実行し直す必要がある
- 停止理由が `precondition` なので、受けた側は「チェックが後から現れるのを待てなかった」のか「設定が誤っている」のかを区別できない。2026-12-01 の場面でも、起票者は原因を取り違えた
- CI のワークフローと必須のチェックの設定を変える変更は、並行するスプリントがあるたびに同じ形の止まりにつながりうる

## 目的

- 必須のチェックの設定を変える変更がマージ先へ入っても、進行中の工程の CI の待ちが、PR の CI と合った必須のチェックを待てるようにすることです（判断の不要な待ちで止まらず、同じ手順が毎回同じ結果になるため。MVV の Value 3）
- 必須のチェックが本当に作られないとき（ワークフローの誤りなど）は、今と同じく止まり、どのチェックが無いかを知らせることです（設定の誤りを黙って通さないため）

## 対象範囲

含む:
- プランを組んだ後、CI の待ちより前に、マージ先のマージで必須のチェックの設定が変わったときに、CI の待ちが待つ必須のチェック
- 設計と実装の工程の CI の待ち（`ci-before-review`・`ci`）と、同じ `ndf ci watch` を使うほかの CI の待ち。ほかの CI の待ちは、次の 3 種類である
  - 工程「検査」「閉じ」「即時修正」「マージ」「確定仕様化」のプランの CI の待ち（テンプレートの `check.json`・`close.json`・`fix.json`・`merge.json`・`plan-to-spec.json`）
  - 設計 PR の CI の待ち（ドキュメントレビュー。テンプレートの `docs-ci.json`）
  - ドキュメント再構成の CI の待ち

含まない:
- 衝突した PR で `missing` と判定する形（ https://github.com/devbasex/ai-plugins/issues/4604 の要求仕様書で扱う）
- ブランチの ruleset に載った必須のチェックと、リポジトリの設定の `ci.required_checks` を揃える仕組み（2026-12-01 の止まりは、両方から外した後に起きたため）
- 後続のジョブが作られる前の待ち（今の振る舞いで待てていることを記録で確かめたため。退行しないことだけを受け入れ条件 3 で確かめる）

## 前提

- 前提 1: 必須のチェックの並びの正は、PR の HEAD のリポジトリの設定（`.ndf/project.json` の `ci.required_checks`）である。PR の HEAD の設定とワークフローは、同じコミットで揃って変わる

## 受け入れ条件

- [ ] 1. プランを組んだときの設定の必須のチェックにあったチェック X が、マージ先のマージで設定から外れたとき、CI の待ちは X を待たず、ほかの必須のチェックが通れば通ったと返す
- [ ] 2. プランを組んだ後に、マージ先のマージで設定に必須のチェック Y が加わったとき、CI の待ちは Y も待つ
- [ ] 3. 一覧のほかのチェックが動いている間に、後続のジョブの必須のチェックがまだ作られていないときは、今と同じく `missing` と判定せずに待つ（退行しない）
      前提の確かめ: 2026-12-07 の main（7c143e01e）で、実行中のチェック 1 件と、まだ無い必須のチェック `pytest` を `read` へ渡すと `verdict=pending` になった。2026-12-01 の記録でも、`pytest` が作られる前は待っていた
- [ ] 4. PR の HEAD の設定にある必須のチェックが、一覧のチェックがすべて終わっても現れないときは、今と同じく `missing`（停止理由 `precondition`）を返し、説明に無いチェックの名前が載る（退行しない）

## 影響

| 対象 | 影響 |
| --- | --- |
| 公開インタフェース | ~~変わらない（`ndf ci watch` と `ndf progress` の引数と結果 JSON の形は同じ）~~ → 結果 JSON の形と `ndf progress` の引数は変わらない。`ndf ci watch` には、必須のチェックの並びを持つ設定のキーを受ける `--required-key` が増え、`--required` とどちらか一方を渡す形になる。`--required-key` と `--test` を一緒に渡すと、引数の誤り（`invalid`）になる。`--required` と `--test` を渡すこれまでの打ち方はそのまま使える（2026-12-07、設計の決定 1。設計書の「影響と危険」の「公開インターフェース」） |
| 重さ | これまで、必須のチェックの設定が変わった直後に始まっていた工程が、CI の待ちで止まっていた。修正までの回避の手段は `ndf progress retry` で工程を実行し直すことである（差し込みの値が組み直される） |
| データ | 変わらない |
| 既存の振る舞い | この Issue の修正により、プランを組んだ後に必須のチェックの設定が変わったときに、CI の待ちが待つチェックが変わる。設定が変わらないときの振る舞いは同じ |

## 検証手段

| 項目 | 手段 |
| --- | --- |
| テスト | `uv run --frozen --project plugins/ndf pytest -c plugins/ndf/pyproject.toml --rootdir plugins/ndf plugins/ndf/tests -q -n 4`（CI テストの設定があるので、合否は PR の CI の `pytest` で決める） |
| 静的解析・型検査 | `bash scripts/check-lint.sh` |

## 起票者の推定

| # | 条件 | 推定の根拠 | この要求での扱い |
| --- | --- | --- | --- |
| S1 | 前のジョブが終わってから作られるチェックを、無いと判定した | Issue の本文の「原因」（未確認と明記） | 採らない。記録では、後続のジョブ `pytest` が作られる前は待っていた。止まった原因は、CI から外したチェックを待っていたこと（「今の姿」） |
| S2 | PR の作成の直後で、必須のチェックがまだ現れていないだけのときは、現れるまで待つ | Issue の本文の「期待する結果」（S1 の推定から書いた） | 受け入れ条件 3（今の振る舞いを保つ）として採る。止まった場面を直す条件は受け入れ条件 1・2 に書き直した |

## リクエスト（原文）

Issue の本文（書き手: 起票者、日付: 2026-12-01）を、書き換えずに載せる。

```text
## 起きている問題

工程「設計」で、設計 PR を作った後の `ci-before-review` ステップが、`#5036（16239a3c9d1a）の CI: missing`（`precondition`）で止まった。PR は宛先と衝突していない。

- PR の作成: 2026-12-01 01:13:03 UTC。チェックの開始は 01:13:10 から
- ステップが失敗として記録された時刻: 01:14:16 UTC
- 必須のチェックの集約ジョブ `pytest` は、前のジョブの後に 01:14:07 に始まり、01:14:11 に成功した
- `ndf progress retry` で打ち直すと通った

## 期待する結果

PR の作成の直後で、必須のチェックがまだ現れていないだけのときは、現れるまで待つ。

## 再現手順

`ndf progress next` で工程「設計」を流した。観測は 1 回で、再現するかは確かめていない。

## 原因

未確認。後から現れるチェック（前のジョブに依存するジョブ）を、無いと判定した可能性がある。

## 環境

NDF 11.0.63、Claude Code、Linux。ステートマシン `sprint:2cea9b46d998:p9-le2e-r1-9dbdb9f74be2`、実行 `run-d46ee2e03cb11c0e9f56c1313f29f5e6`。

## 影響

無人で流すスプリントが設計の工程で止まり、conductor が打ち直す必要がある。

## 由来

#3692 のスプリントの実行で見つけた。原因が未特定で即時修正の条件を満たさないため起票した。#4604 は宛先との衝突が原因の `missing` で、この問題とは条件が違う。
```
