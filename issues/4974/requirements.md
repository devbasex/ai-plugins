# 工程「要求と受け入れ条件」: AI が書いた要求仕様書のパスを工程へ渡し、手で終えなくても次の工程へ進める（#4974）

元の Issue: https://github.com/devbasex/ai-plugins/issues/4974

## 何が起きたか

NDF でスプリントを流すと、最初の工程「要求と受け入れ条件」で次のことが繰り返し起きていた。要求仕様書を書く AI（作業の担当。worker）は、要求仕様書を `issues/` に書き終え、完了を返していた。ところが工程は「出力に要求仕様書のパスの一覧（`requirements_docs`）が無い」という理由で失敗していた。

Issue の報告とコメントには、2026-11-30 から 2026-12-07 までの 12 回の記録がある（NDF 11.0.60〜11.3.3）。そのたびに、スプリントを進める AI（conductor）が出力の JSON を手で作り、`ndf progress finish` で工程を終えて先へ進めていた。2 回目以降の記録では、作業の担当が書いた結果ファイルにはパスの一覧があった。それでも、工程が受け取った出力からは落ちていた。

## 種類

不具合（工程の定義と確定仕様は、この工程が要求仕様書のパスの一覧を次の工程へ渡すと既に約束しており、その約束どおりに戻すため）

## 今の姿

工程「要求と受け入れ条件」は、要求仕様書のパスの一覧を出力に持つ。工程の出力を確かめるコマンドがパスごとに内容の SHA-256 を添えて記録し、次の工程「作業場所の用意」がその記録を読んで要求仕様書を worktree へ移す。この約束は工程の定義（[requirements.json](../../plugins/ndf/contracts/workflow/stages/requirements.json) の `outputs`）と、確定仕様の「要求の工程の出力と移送」（[ndf-requirements-doc-as-source.md](../../docs/specifications/ndf-requirements-doc-as-source.md) ）にある。作業の担当への起動指示も、結果ファイルの outputs にパスを並べるよう求めている。

**根本原因は、作業の結果ファイルから工程へ渡す値を決める表に、要求仕様書のパスの一覧が載っていないことである。** 作業の実行（`ndf worker run`）は、作業種別ごとの定義（[kinds.json](../../plugins/ndf/contracts/worker/kinds.json) の `outputs`）に挙げた名前の値だけを確かめて、工程へ渡す。挙げていない値は、結果ファイルにあっても渡さない（[worker_outcome.py](../../plugins/ndf/src/ndf/core/worker_outcome.py) の `require_outputs` と `outcome_of`）。作業種別 `requirements` の `outputs` は空の並びなので、結果ファイルにパスの一覧があっても工程の出力から落ちる。作業の担当が判断を求め、回答で承認されたときも、渡すのは表に挙げた値だけなので同じく落ちる。

同じ表から、起動指示の「結果ファイルに必ず入れる outputs」の行も作られる（[entry.py](../../plugins/ndf/src/ndf/progress/gate/entry.py) の `_outputs_of`）。そのため起動指示の中では、パスを outputs に並べよという指示と「結果ファイルに必ず入れる outputs: 無し」の行が食い違っている。この要求仕様書を書いた作業（NDF 11.3.5、2026-12-07）の起動指示にも、この 2 つが並んでいた。表に無いので、作業の担当がパスを書き忘れても、作業の欠けとして扱われない。2026-11-30 の 1 回目の記録は、結果ファイルにパスが無かった例である。

## 事象

作業の担当は完了を返したが、工程は次の理由で失敗した（2026-11-30、NDF 11.0.60）。

```
工程 要求と受け入れ条件 の出力が規約に合わない: outputs: 文脈のキー requirements_docs が無い
cause.kind: bad_report
```

作業の担当が判断を求め、`ndf progress answer --answer approved` で回答した後も、工程は `足りない出力: requirements_docs`（`bad_report`）で失敗した（2026-12-01、NDF 11.0.63。2026-12-07、NDF 11.3.3）。

2026-12-07 の記録（NDF 11.3.3）では、作業の結果ファイル `requirements.result.json`（status `ok`）に `outputs.requirements_docs` が 4 本あった。プランの実行の結果 `run-306185ff6390aa952f6df302d30bd32b.json` には `outputs` が無かった。

## 期待する結果

作業の担当が結果ファイルの outputs に要求仕様書のパスを並べて終えると、工程は手で出力を渡さなくても完了し、パスと SHA-256 が記録される。判断を求めて承認された場合も同じである。

## 再現手順

1. `ndf progress new <名前> --mode standard --issues <番号>` でスプリントのステートマシンを作る
2. `ndf progress next` で工程「要求と受け入れ条件」を流す
3. 作業の担当が要求仕様書を書き、結果ファイルの outputs に `requirements_docs` を並べて終える
4. 工程が `bad_report`（文脈のキー requirements_docs が無い）で失敗する

12 回の記録のうち、結果ファイルにパスがあった回はすべて同じ形で失敗した。原因がコードの表にあるため、毎回起きる。

## 環境

- 観測したバージョン: NDF 11.0.60・11.0.63・11.2.0・11.2.1・11.2.2・11.3.3
- 原因の箇所を確かめたバージョン: NDF 11.3.5（コミット 7c143e01e）
- Claude Code、Linux

## なぜ困るか

- **無人で流すスプリントが、最初の工程で必ず止まる。** 要求仕様書ができていても、conductor か人が出力を手で作らないと先へ進まない
- **手で終える手順が知られていないと、作り直しになる。** `retry` を選ぶと、書き終えた要求仕様書を作り直すため、時間と費用がもう 1 回かかる（2026-11-30 の例で約 9 分）
- **手で終える手順も一度では通らない。** 結果ファイルをそのまま渡すと `'steps' is a required property` で断られ、`steps`・`summary`・`outputs` をそろえた JSON を作り直す必要がある
- 8 日間で 12 回起きており、スプリントのたびに同じ手当てが繰り返されている。MVV の Value 1（再起動や確認のようなワークフローの問題で、利用者に操作を求めない）と Value 3（同じ手当てが繰り返されたら、まずその手順そのものを無くす）に反する

## 目的

- 工程「要求と受け入れ条件」を、作業の担当が書いた結果だけで完了させ、次の工程へ進める（conductor や人が出力を手で作る手当てを無くすため）
- 作業の担当がパスを書き忘れたときは、工程の出力の誤りとして止めるのではなく、作業の欠けとして示す（作業をやり直せば直る状態にし、書き終えた要求仕様書を手で救う必要を無くすため）

## 対象範囲

含む:

- 作業の結果ファイルの要求仕様書のパスの一覧が、工程の出力に届くこと（作業の担当が完了したときと、判断を求めて承認されたとき）
- 作業の担当がパスの一覧を書かなかったか、形の違う値を書いたときの扱い
- 起動指示の中の、outputs についての指示の食い違い

含まない:

- まとめ用の Issue の要求仕様書を、工程の出力の検査が断る件（[#5140](https://github.com/devbasex/ai-plugins/issues/5140) で扱う。検査が受けるパスの規則が原因で、この Issue とは別の原因である）
- 工程の出力の検査の規則（対象の Issue ごとのパスがあるか、ファイルを読めるか）の変更（検査は約束どおりに動いており、この不具合の原因ではない）
- 作業場所の用意が要求仕様書を worktree へ移す仕組み（記録が届けば今のまま動く）

## 受け入れ条件

- [ ] 1. 作業の担当が結果ファイルを status `ok` で書き、outputs の `requirements_docs` に Issue ごとの要求仕様書のパス（SHA-256 を書かない文字列の並び）を並べると、工程「要求と受け入れ条件」は完了する。`ndf progress show` の記録には、各パスと SHA-256 が載る。conductor は `ndf progress finish` を打たない
- [ ] 2. 作業の担当が結果ファイルを status `gate` で書いて同じパスを並べ、`ndf progress answer --answer approved` で承認すると、工程は完了し、受け入れ条件 1 と同じく記録にパスと SHA-256 が載る。`足りない出力: requirements_docs` で失敗しない
- [ ] 3. 作業種別 `requirements` の起動指示に、「結果ファイルに必ず入れる outputs: 無し」の行が載らない。代わりに `requirements_docs` を必ず入れる名前として示す
- [ ] 4. ~~作業の担当が status `ok` で、outputs に `requirements_docs` を書かずに終えると、工程の結果は作業を残したものとして返る。残した作業の一覧（gaps）に `requirements_docs` の欠けが載る。工程の出力の規約違反（`bad_report`）としては止まらない~~ → 作業の担当が完了を返したのに、結果ファイルに要求仕様書のパスの一覧が無い場合、工程は未完了で止まり、足りないものとして要求仕様書のパスの一覧を示す。工程の出力の誤りとしては失敗しない。要求仕様書ができている場合は、スプリントを進める AI（conductor）がパスの一覧を補い、今ある手段で工程を完了できる。補うための新しい仕組みは作らない。手段は下の「エンジニア向けの補足」にある（2026-12-07、設計のレビューで、利用者が次に何をすればよいか分かる文に直した。条件の中身は変えていない）
- [ ] 5. ~~作業の担当が `requirements_docs` に文字列の並びでない値を書いたときも、受け入れ条件 4 と同じく、作業を残したものとして返る~~ → 作業の担当がパスの一覧の欄に、パスを並べたもの以外の値を書いた場合も、受け入れ条件 4 と同じく工程は未完了で止まり、足りないものとしてパスの一覧を示す（2026-12-07、受け入れ条件 4 と同じ理由で文を直した。条件の中身は変えていない）
- [ ] 6. 出力に対象の Issue のパスが欠けているか、パスのファイルが無いときは、今と同じく工程を完了にしない（退行しない）
      前提の確認: `uv run --frozen --project . --all-extras pytest plugins/ndf/tests/progress/test_requirements_stage.py -q -n 4 -k "refuses_an_output_without_the_path_of_each_issue or records_each_path_with_its_sha256 or check_on_the_requirements_stage_refuses or finish_refuses_requirements"` → 6 件が通る（NDF 11.3.5、2026-12-07）

### エンジニア向けの補足

- 受け入れ条件 4・5 の「未完了で止まる」は、作業の結果が `stopped`（理由 `incomplete`）になることを指す。残した作業の一覧 `gaps` に、`kind` が `output`、`name` が `requirements_docs` の項目が載る。工程の失敗の種類は `bad_report` にならない
- 止まった後は、conductor が `ndf progress retry` で作業をやり直すか、要求仕様書ができていれば、パスの一覧を補った出力を `ndf progress finish --output` に渡して工程を終える。`finish` 自体が同じ検査をするので、`ndf progress check` は、書き込む前に結果を確かめたいときにだけ打つ

## 影響

| 対象 | 影響 |
| --- | --- |
| 公開インタフェース | 変わらない。コマンドと工程の出力の形は今の約束のままで、作業の担当への起動指示の文だけが変わる |
| 重さ | これまでは、無人で流すスプリントが最初の工程で止まり、スプリントを進める AI が出力を作って工程を手で終えていた。この変更で、作業の担当がパスの一覧を結果ファイルに書けば、その操作は必要なくなる（これまでの手順の詳細は下の補足） |
| データ | 記録の形は変わらない。移行は無い |
| 既存の振る舞い | 作業種別 `requirements` の作業の結果の受け取り方と、その起動指示 |

### エンジニア向けの補足

これまでの回避の手順は、conductor が `steps`・`summary`・`outputs` をそろえた出力の JSON を作り、`ndf progress check` の後に `ndf progress finish --output` で工程を終えることだった。

## 用語

| 用語 | 意味 |
| --- | --- |
| 作業 | supervisor か工程が worker に任せる 1 回の仕事。ここでは要求仕様書を書く仕事 |
| 作業種別 | 作業の名前と、その作業に渡す入力・返す出力の定義。ここでは `requirements` |
| 結果ファイル | 作業の担当が終わる前に書く、status と outputs を持つ JSON のファイル |
| 要求仕様書 | Issue の報告をもとに要求と受け入れ条件を書いたファイル `issues/issue-<番号>-requirements.md` |

## ドメインイベント

| # | イベント | 引き金 | 失敗したとき | 順序の前提 |
| --- | --- | --- | --- | --- |
| E1 | 作業の担当が起動指示を受け取った | `ndf progress next` が工程「要求と受け入れ条件」を流した | 起動できなければ工程は止まる（今の振る舞い） | — |
| E2 | 作業の担当が要求仕様書をメインディレクトリの `issues/` に書いた | E1 の起動指示 | 書けなければ status `stopped` か `gate` で返す | E1 |
| E3 | 作業の担当が結果ファイルに status とパスの一覧を書いた | E2 を終えた | 一覧を書き忘れた・形が違う → 受け入れ条件 4・5 | E2 |
| E4 | 作業の実行が結果ファイルを読み、工程へ渡す値を取り出した | 作業の担当が終わった | 結果ファイルが無い・読めない → `bad_report`（今の振る舞い） | E3 |
| E5 | 判断を求めた作業に回答が付いた | 作業の担当が status `gate` を返した | 回答が `rejected` なら工程は完了しない（今の振る舞い） | E4 |
| E6 | 工程が出力を確かめ、パスと SHA-256 を記録した | E4（gate のときは E5） | パスの欠け・ファイルの欠け → 受け入れ条件 6 | E4、gate のときは E5 |
| E7 | 作業場所の用意が記録を読み、要求仕様書を worktree へ移した | 次の工程の開始 | 今の `ndf progress move-requirements` の扱い | E6 |

## 検証手段

| 項目 | 手段 |
| --- | --- |
| テスト | `uv run --frozen --project . --all-extras pytest plugins/ndf/tests/progress/test_requirements_stage.py plugins/ndf/tests/core -q -n 4` |
| 静的解析・型検査 | `uv sync --frozen --all-extras --group lint` の後に `bash scripts/check-lint.sh` |
| 手動確認 | リリースの後、conductor が `standard` のスプリントを 1 本流し、工程「要求と受け入れ条件」が手で終えずに完了したことを `ndf progress show` の記録で見る |

## リリース後の確認の計画

| 条件 | 経路を動かすバージョン | 確かめる時点 |
| --- | --- | --- |
| 1. 結果ファイルのパスの一覧で、工程が手で終えずに完了する | 配ったバージョン | このリリースの後 |

## 起票者の推定

| # | 条件 | 推した出所 | この要求での扱い |
| --- | --- | --- | --- |
| S1 | 作業の担当がパスを書き忘れても、工程を失敗にする前に直せるようにする | Issue の本文の「起票者の推定」（上の「影響」から推した。利用者の指示には無い） | 受け入れ条件 4・5 |

## リクエスト（原文）

Issue の本文とコメントは、どれも起票した AI（conductor）が不具合の報告と再発の記録として書いた（Issue の作成者は利用者のアカウントだが、本文の書き方と経緯から起票者と決めた）。利用者の指示の原文は含まれない。

<details>
<summary>Issue #4974 の本文</summary>

> ## 事象
>
> 2026-11-30、工程「要求と受け入れ条件」の作業は要求仕様書（`issues/issue-4883-requirements.md`）を書き終えて `ok`（「requirements が終わった」）を返した。しかし工程は次の理由で失敗になった。
>
> ```
> 工程 要求と受け入れ条件 の出力が規約に合わない: outputs: 文脈のキー requirements_docs が無い
> cause.kind: bad_report
> ```
>
> 作業の結果の `report` には `outputs` が無かった（`ndf progress show` の履歴の `step_recorded`）。
>
> ## 期待する結果
>
> 要求仕様書を書き終えた作業は、`outputs.requirements_docs` を持つ出力で工程を終える。書き忘れても、工程全体を失敗にする前に直せる。
>
> ## 再現手順
>
> `ndf progress new <名前> --mode standard --issues 4883` のあと `ndf progress next` で工程「要求と受け入れ条件」を流した。1 回だけ観測しており、再現するかは確かめていない。原因（作業が書かなかったのか、途中で落ちたのか）も未確認。
>
> 回避: `outputs.requirements_docs` を書いた出力の JSON を作り、`ndf progress check` のあと `ndf progress finish` で終えた。
>
> ## 環境
>
> NDF 11.0.60、Claude Code、Linux。ステートマシン `sprint:2cea9b46d998:p9-lnolink-r1-4f496cfa4f60`、実行 `run-2ff9a55a074d0f3411bec63d0408de93`、作業のモデル `claude-sonnet-5-5`。
>
> ## 影響
>
> 無人で流すスプリントが最初の工程で止まる。`retry` を選ぶと、書き終えた要求仕様を作り直す時間と費用（今回は約 9 分）がかかる。
>
> ## 起票者の推定
>
> - 工程を失敗にする前に直せるようにする（推した出所: 上の影響。利用者の指示には無い）
>
> ## 由来
>
> issue #4883 のスプリントの実行で見つけた。#4883（文書のリンクの追跡をやめる）の範囲外である。原因が未特定のため即時修正の条件を満たさず起票した。根拠: Value 1「ワークフロー上の課題で、利用者に操作を求めない」（MVV バージョン 1）。
>
>
> ## 追加の観測（2026-12-01、NDF 11.0.63、#4044 のスプリント）
>
> 同じ失敗が再び起きた。今回は作業が書いた結果ファイル（`requirements.result.json`）に `outputs.requirements_docs` が**あった**が、プランの実行の結果（`results/run-6053740458a75a6e7292a8d296dd4311.json`）と工程の `step_recorded` の `report` には `outputs` が無かった。作業の書き忘れではなく、作業の結果ファイルからプランの結果へ移すところで `outputs` が落ちている可能性が高い（コード上の原因は未確認）。作業の指示には「結果ファイルに必ず入れる outputs: 無し」とあった。
>
>
> ## 再発（2026-12-01 22 時台 JST、NDF 11.2.0、#4635・#5006・#5009 のスプリント）
>
> 承認の待ちを挟まずに、2 回目の観測と同じ形で起きた。11.2.0 でも直っていない。
>
> - 作業の結果ファイル `requirements.result.json` には `outputs.requirements_docs`（3 本）があった
> - プランの実行の結果（`results/run-ea030d4ca0eeeb6712f388fe635718dc.json`）には `outputs` が無かった
> - 回避: 結果ファイルの `outputs` を写した出力の JSON を作り、`ndf progress check` のあと `ndf progress finish --output` で終えた
>
> ステートマシン `sprint:2cea9b46d998:p9-lwatch-r1-372169db53f6`。
>
>
>
> ## 再発（2026-12-02 19 時台 JST、NDF 11.2.1、#5120 のスプリント）
>
> 11.2.1 でも同じ形で起きた。
>
> - プランの step `requirements`（`run-932ca111d288a425c44238f4d040455f`）は「終わった」を返し、要求仕様書 `issues/issue-5120-requirements.md` もできていた
> - 工程の `step_recorded` の `report` に `outputs` が無く、`bad_report`（`文脈のキー requirements_docs が無い`）で失敗した
> - 回避: 要求仕様書のパスを `outputs.requirements_docs` に載せた出力の JSON を作り、`ndf progress finish --output` で終えた
>
> ステートマシン `sprint:2cea9b46d998:p9-lrounds2-r1-9a03b264d170`。
>
>
> ## 再発（2026-12-02、NDF 11.2.1）
>
> - 計画 p9 のレーン i2884 のステートマシン `sprint:2cea9b46d998:p9-i2884-r1-8766ac145d3b` で同じ形で止まった（22:30 JST）
> - worker の結果 `requirements.result.json` には `outputs.requirements_docs: ["issues/issue-2884-requirements.md"]` があるが、プランの集約結果（`results/run-91b89896531134138abdf9616e11370c.json`）には `outputs` が無く、`bad_report`（文脈のキー requirements_docs が無い）で失敗した
> - conductor は worker の結果から出力を写して `ndf progress finish` で工程を終えた
>
>
>
> ## 再発（2026-12-02 22 時台 JST、NDF 11.2.1、#5090・#4805 のスプリント）
>
> 2 回続けて同じ形で起きた（最初の実行と、`retry` の後の実行）。
>
> - 作業の結果ファイル `requirements.result.json` には `outputs.requirements_docs` があった
> - プランの実行の結果（`results/run-bea5b871bb5aa4b65a148cd4ae910445.json`）には `outputs` が無かった
> - 1 回目の実行（`run-3c0926e104935fd09677cfea17e0bfb4`）は報告が空のまま終わっていた
> - 今回は回避の手順（出力の JSON を作って `check` → `finish`）でも通らなかった。作業がまとめ用の Issue の要求仕様書を書いたためで、別の不具合として #5140 に起票した
>
> ステートマシン `sprint:2cea9b46d998:p9-lmac-r1-06afc4860739`。
>
>
>
> ## 再発（2026-12-02 22 時台 JST、NDF 11.2.1、#5138 のスプリント）
>
> - 計画 p9 のレーン lmac のステートマシン `sprint:2cea9b46d998:p9-lmac-r2-9fe45300231f` で同じ形で止まった（22:55 JST）
> - プランの step `requirements`（`run-7aff3d39b8cea191ec4ba52d811f7f1e`、`claude-opus-5-5`、98 秒）は「終わった」を返し、要求仕様書 `issues/issue-5138-requirements.md` もできていた。`step_recorded` の `report` に `outputs` が無かった
> - 回避: 要求仕様書のパスを `outputs.requirements_docs` に載せた出力の JSON を作り、`ndf progress check` のあと `ndf progress finish --output` で終えた
>
>
>
>
> ## 再発（2026-12-03 17 時台 JST、NDF 11.2.2、#5185・#5181 のスプリント）
>
> - 計画 p9 のレーン lholdline のステートマシン `sprint:2cea9b46d998:p9-lholdline-r1-0f12968b3d99` で同じ形で止まった（17:44 JST）
> - プランの step `requirements`（`run-26cc2c196c934f830cefa22f949281e8`、`claude-opus-5-5`）は「終わった」を返し、要求仕様書 `issues/issue-5185-requirements.md`・`issues/issue-5181-requirements.md` もできていた。`step_recorded` の `report` に `outputs` が無かった
> - 回避: 2 本のパスを `outputs.requirements_docs` に載せた出力の JSON を作り、`ndf progress finish --output` で終えた。11.2.2 でも直っていない
>
>
> ## 再発（2026-12-07 08 時台 JST、NDF 11.3.3、#4634・#4716・#5335 のスプリント）
>
> - ステートマシン `sprint:2cea9b46d998:p9-lrefstep-r2-74fde5c29226`（計画 p9 のレーン lrefstep の行 r2）
> - プラン `requirements`（実行 `run-1aa5b22829c293111a54e694b4fe2c0d`、sonnet）は要求仕様書 3 本を `issues/` に書いて `status: ok` で終えたが、出力に `requirements_docs` が無く `bad_report` で失敗した
> - conductor が `ndf progress finish` で 3 本のパスを `outputs.requirements_docs` に載せて記録し、続けた
>
>
>
> ## 再発（2026-12-07 08 時台 JST、NDF 11.3.3、#4754・#5121・#5239・#4721・#5108 のスプリント）
>
> 11.3.3 でも、作業が判断を求めた後の回答で同じ形で起きた。
>
> - 作業の結果ファイル `requirements.result.json`（status `gate`）には `outputs.requirements_docs`（4 本）があった
> - `ndf progress answer --answer approved` の後、工程が `足りない出力: requirements_docs`（`bad_report`）で失敗した
> - 回避: `ndf progress finish --output` で出力を手で渡した
>
> ステートマシン `sprint:2cea9b46d998:p9-lrevfix-r1-b9dda8209b88`。
>
>
>
> ## 再発（2026-12-07 09 時台 JST、NDF 11.3.3、#4261・#4558・#5055・#5350 のスプリント）
>
> - ステートマシン `sprint:2cea9b46d998:p9-llanefix-r2-75eeec88af11`（計画 p9 のレーン llanefix の行 r2）
> - worker の結果ファイル `requirements.result.json`（status `ok`）には `outputs.requirements_docs`（4 本）があったが、プランの結果 `run-306185ff6390aa952f6df302d30bd32b.json` に `outputs` が無く、`bad_report` で失敗した
> - 起動指示 `requirements.prompt.md` は 6 行目で「結果ファイルの outputs の requirements_docs に並べる」と書く一方、45 行目で「結果ファイルに必ず入れる outputs: 無し」と書いており、プランのステップの outputs の宣言から requirements_docs が抜けている可能性がある
> - 回避: `steps`・`summary`・`outputs` をそろえた出力の JSON を作り、`ndf progress finish --output` で終えた（worker の結果ファイルをそのまま渡すと `'steps' is a required property` で断られる）

（書き手: 起票者、日付: 2026-11-30。再発の記録は追記した日付をそれぞれの見出しに持つ）

</details>

<details>
<summary>Issue #4974 のコメント（2026-11-30）</summary>

> ほかの Issue への記録: レーン lnolink（#4883、NDF 11.0.60）で観測した。工程は手で終えて続けている。

（書き手: 起票者、日付: 2026-11-30）

</details>

<details>
<summary>Issue #4974 のコメント（2026-12-01）</summary>

> ## 再発（2026-12-01、NDF 11.0.63、#3692 のスプリント）
>
> 作業が判断を求めて工程が待ちになり、`ndf progress answer --answer approved` で回答した後、工程が `足りない出力: requirements_docs`（`bad_report`）で失敗した。
>
> - 作業の結果ファイル `requirements.result.json` には `requirements_docs` があった
> - 回答の後の `step_recorded` の `report` は「プラン requirements の最後の承認ゲートが承認された」だけで、`outputs` が無かった
> - 回避: `ndf progress finish --output` で出力を手で渡した
>
> ステートマシン `sprint:2cea9b46d998:p9-le2e-r1-9dbdb9f74be2`。

（書き手: 起票者、日付: 2026-12-01）

</details>
