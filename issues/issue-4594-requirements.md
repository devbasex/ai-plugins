# 実装の工程: ユニットの PR が Draft のままでも、レビューと CI が済めば人の手当てなしでスプリントブランチへマージされる（#4594）

元の Issue: https://github.com/devbasex/ai-plugins/issues/4594

## 何が起きたか

2026-11-26、スプリント（ https://github.com/devbasex/ai-plugins/issues/1959 ）の実装の工程で、ユニット A1 の PR #4587 の cross-review が収束した後、ユニットの PR をスプリントブランチへマージする `ndf ci merge` が GitHub に断られた（HTTP 405）。PR が Draft（下書きの PR）のままだったためである。GitHub は Draft の PR のマージを受け付けない。工程はここで止まった。

止まりを解いたのは、人ではなく supervisor（実装などの工程のまとまりを進める AI の実行主体）である。supervisor が、工程の仕組みの外の操作として手で `gh pr ready` を実行して Draft を外し、マージを進めた（PR #4587 の記録では、2026-11-26 22:55 UTC に Draft が外されている）。仕組みが自分で進めたのではない。

この文書の「人の手当て」は、人か AI が工程の仕組みの外で行う操作を指す。元の Issue も、supervisor が手で `gh pr ready` を打った回避を「人手」と呼んでいる（「リクエスト（原文）」の「起きた例」と受け入れ条件）。

## 種類

不具合（実装の工程は、レビューが収束し CI が通ったユニットの PR を人の手当てなしでスプリントブランチへマージすると定めているのに、PR が Draft のときはマージが断られて止まるため）

## 今の姿

実装の工程は、ユニットごとに実装のプランを流し、プランが終わるとユニットの PR を `ndf ci merge --pr <番号> --branch <ユニットのブランチ> --base <スプリントブランチ> --reviewed=<レビューしたコミット>` でマージする（`plugins/ndf/src/ndf/progress/units_invoke.py`）。

PR を作るのは実装のプランのステップ `pr` で、`gh pr create` を Draft の指定なしで実行する（`plugins/ndf/contracts/templates/parts/steps.json` の `pr`）。2026-12-07 に GitHub の API で、2026-11-20 以降にスプリントブランチ宛てに作られた PR 403 件を調べた。

| 作られた時期 | PR の数 | Draft で作ったか、Draft にした・外した記録のある PR |
| --- | --- | --- |
| 2026-11-20〜2026-11-28 14:31 UTC | 215 | 83（最後は #4782。作った後に Draft へ戻された） |
| 2026-11-28 14:31 UTC より後 | 188 | 0 |

**根本原因**: これまで、ユニットの PR が Draft のままマージに着くと、それを外す仕組みが無かった。

- 実装のプランにも、マージする `ndf ci merge` にも、Draft を外す処理が無い
- `ndf ci merge` は、マージを断られた後に読み直した PR の状態が Draft なら、停止理由を `not_ci`（CI 以外の理由で断られた）にして止まる（`plugins/ndf/src/ndf/adapters/github_merge.py` の `_REFUSAL_KINDS`）
- 手順書は、今も「実装のプランは、実装の直後に Draft の PR を出す（`pr-draft`）」と書いている（`plugins/ndf/skills/development-workflow/SKILL.md` の「テストを CI に寄せる」の 4）。しかし、`pr-draft` という名前のステップは、11.0.43 以後のどのテンプレートにも無い（`git grep` で確かめた）。手順書と実装が食い違っており、手順書に従って Draft の PR を作った AI がいれば、同じ止まりが起きる

2026-11-28 までの Draft の PR を誰が作ったか（どの手順か）は、記録から特定できなかった（未確認）。

## 起きている問題

PR #4587 で、cross-review が収束した後に `ndf ci merge --branch <ユニットのブランチ> --reviewed <コミット>` を実行すると、GitHub が HTTP 405 でマージを断った。

## 期待する結果

ユニットの PR が Draft のままでも、レビューが収束し CI が通った後のマージの前に、仕組みが Draft を外し、マージまで人の手当てなしで進む。

## 再現手順

1. ユニットの PR を Draft で作る（`gh pr create --draft`）
2. 実装の工程を流し、cross-review を収束させ、CI を通す
3. 実装の工程がユニットの PR を `ndf ci merge` でマージしようとすると、GitHub に断られて止まる

今の実装のプランは Draft で PR を作らないので、手順 1 を手か別の手順で行ったときに起きる。

## 環境

- 発生: NDF 11.0.43 のころ（PR #4587、2026-11-26）、Claude Code、Linux
- 2026-12-07 の main（7c143e01e、NDF 11.3.5）でも、Draft を外す処理が無いことと、手順書の記述が残っていることを確かめた

## なぜ困るか

- Draft のユニットの PR があると、実装の工程が最後のマージで止まる。続けるには、supervisor か conductor（人間と対話してスプリント全体を進める AI のセッション）が、工程の仕組みの外で手で Draft を外し、工程を実行し直す必要がある
- 手順書がありもしないステップ（`pr-draft`）を書いているので、手順書を読んだ AI が Draft の PR を作り、同じ形で止まりうる
- 停止理由が `not_ci` なので、受けた側は Draft が原因だと結果から読み取れない

## 目的

- ユニットの PR が Draft かどうかによらず、レビューが収束し CI が通ったユニットが、人の手当てなしでスプリントブランチへマージされるようにすることです（プロジェクト MVV の Value 3「同じ手順は毎回同じ結果になる」は、判断が不要な手順は仕組みが進めると定めている。レビューと CI の後に Draft を外すのは、判断が不要な手順である）
- 手順書の記述を、実装のプランが実際に行うことと一致させることです（手順書に従った AI が、仕組みの想定しない状態を作らないため）

## 対象範囲

含む:
- 実装の工程が、ユニットの PR をスプリントブランチへマージする前に、Draft の PR を Draft でない状態にすること
- 手順書（`development-workflow` の「テストを CI に寄せる」）の、ユニットの PR を Draft で出すという記述を、実際の振る舞いと一致させること

含まない:
- スプリントの PR（スプリントブランチからベースブランチへの PR）の Draft の扱い（工程「Pull Request」が Draft を外すと定めており、この Issue の報告に無いため。`plugins/ndf/skills/development-workflow/references/stage-notes.md`）
- 複数 PR で進める手順（`issue-plan-strategy`）が Draft の PR を先に作る運用（実装の工程のプランとは別の手順のため）
- Draft の PR を作るかどうかの方針の見直し（どちらの方針でもマージまで進めることを、この要求で求めるため）

## 受け入れ条件

- [ ] 1. ユニットの PR が Draft のまま、レビューが収束し CI が通った状態で実装の工程のマージに着くと、工程は Draft を外してスプリントブランチへマージし、人の手当てを待たない
- [ ] 2. 条件 1 で Draft を外すのは、レビューの収束と CI の通過を確かめた後である（レビューの途中や CI が落ちているときに、Draft を外さない）
- [ ] 3. Draft でないユニットの PR は、今と同じくそのままマージされる（退行しない）
- [ ] 4. Draft を外せなかったとき（権限が無いなど）は、マージを試さずに止まり、結果の説明に PR が Draft のままであることが書かれる
- [ ] 5. `development-workflow` の手順書が、テンプレートに無いステップ（`pr-draft`）を書いておらず、ユニットの PR を Draft で出すかどうかの記述が実装のプランの振る舞いと一致する

## 影響

| 対象 | 影響 |
| --- | --- |
| 公開インタフェース | 要求を書いた時点では、変わらない（`ndf ci merge` と `ndf progress` の引数と結果 JSON の形は同じ）と見積もった。設計（[issue-4594-design.md](./issue-4594-design.md) の決定 1）で、この Issue の修正により `ndf ci merge` に引数 `--ready` が 1 つ増えることになった。渡さない呼び出しの振る舞いと、結果 JSON の形は変わらない |
| 重さ | これまで、Draft のユニットの PR があると、実装の工程が最後のマージで止まっていた。修正までの回避の手段は、手で `gh pr ready <番号>` を実行してから工程を実行し直すことである |
| データ | 変わらない |
| 既存の振る舞い | この Issue の修正により、Draft のユニットの PR が、マージの前に Draft でない状態になる。Draft でない PR の流れは変わらない |

## 検証手段

| 項目 | 手段 |
| --- | --- |
| テスト | `uv run --frozen --project plugins/ndf pytest -c plugins/ndf/pyproject.toml --rootdir plugins/ndf plugins/ndf/tests -q -n 4`（CI テストの設定があるので、合否は PR の CI の `pytest` で決める。GitHub の応答はテストダブルで与える） |
| 静的解析・型検査 | `bash scripts/check-lint.sh` |
| 手動確認 | リリースの後、Draft で作ったユニットの PR を含むスプリントで、実装の工程がマージまで進んだことを PR のイベントの記録（Draft を外した記録とマージ）で確かめる |

## 起票者の推定

| # | 条件 | 推定の根拠 | この要求での扱い |
| --- | --- | --- | --- |
| S1 | CI テストの設定があるリポジトリでは、実装のプランが実装の直後にユニットの PR を Draft で出す（`pr-draft`） | Issue の本文の「現状」（手順書の記述から推した） | 採らない。11.0.43 以後のテンプレートに `pr-draft` は無く、今のプランは Draft で PR を作らない（「今の姿」）。手順書との食い違いを受け入れ条件 5 で直す |
| S2 | Draft を外すのは、プランか `ndf ci merge` のどちらか | Issue の本文の「期待する結果」 | どちらで外すかは設計で決める。受け入れ条件 1・2 は外す場所を決めずに書いた |

## リクエスト（原文）

Issue の本文（書き手: 起票者、日付: 2026-11-26）を、書き換えずに載せる。

```text
## 現状

CI テストの設定（`.ndf/project.json` の `test.ci.only`）があるリポジトリでは、実装のプランが実装の直後に単位の PR を Draft で出す（`pr-draft`）。ところが、単位の PR をスプリントブランチへマージするまでの間に、プランも `ndf ci merge` も Draft を外さない。そのため `ndf ci merge --branch <単位のブランチ> --reviewed <コミット>` は GitHub に 405 で断られる。

## 起きた例

計画 p9 のレーン lmodel の単位 A1（PR #4587、#1959）。cross-review が収束した後に `ndf ci merge` を打つと 405 で断られた。supervisor が手で `gh pr ready` を打って回避した。

## 期待する振る舞い

単位のマージの前（レビューが収束し、CI が通った後）に、プランか `ndf ci merge` が Draft を外す。

## 受け入れ条件

- Draft の単位の PR で、プランの最後のマージが人手なしで通る
```
