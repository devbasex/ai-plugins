# 設計 PR をマージするプラン: 承認を待つステップにブランチ名が入らず、承認を問う前に止まる（#4804）

元の Issue: https://github.com/devbasex/ai-plugins/issues/4804

## 何が起きたか

2026-11-29 に、起票者（AI）は、設計 PR（ https://github.com/devbasex/ai-plugins/pull/4794 ）をマージしようとしていた。この PR は、NDF の開発の流れ（`ndf progress` が設計・承認・マージを順に進める仕組み。以下「工程」）を通さずに作ったもので、工程の承認ゲートを通っていない。設計 PR をマージするプランを組んで流すコマンド（`ndf route run design_merge`）を、ブランチ名を渡して打った。ところが、プランの中で人の承認を待つステップ（`merge-gate`）が「`{{branch}}` の開いた PR が無い」と表示して止まった。

渡したブランチ名は、そのステップの起動にだけ入っていなかった。ブランチ名を入れる差し込み（`{{branch}}`）が、文字のまま残っていた。起票者は承認を待つ起動の引数 7 つを `--add` で 1 つずつ書き直して回避し、PR をマージした。

## 種類

不具合（プランのテンプレートは、組むときに差し込み `{{名前}}` を渡した値で埋めると約束している。既定値の中の差し込みだけが埋まらないので、既存の約束を回復する変更である）

## 今の姿

プランのテンプレート（ `plugins/ndf/contracts/templates/` ）は、起動の引数の中に差し込み `{{名前}}` を置く。`ndf route render` と `ndf route run` は、プランを組むときに `--set` で渡した値で差し込みを埋める（ `plugins/ndf/src/ndf/core/route/__init__.py` の冒頭の説明「差し込み `{{名前}}` はここで埋める」）。

値を渡さなかった差し込みは既定値を使う。人の承認を待つ起動の引数の並び（差し込み `gate`）の既定値は `plugins/ndf/contracts/templates/params.json` の `gate.default` にあり、その中に `{{branch}}` を含む。

```json
["ndf", "ci", "ask", "--branch", "{{branch}}", "--presented-out", "{state_dir}/presented-merge-gate.json"]
```

**根本原因:** 差し込みの値が引数の並びのとき、並びを差し込む処理（`_expand_list_item`）は、並びの値をそのまま入れる。並びの要素の中にある `{{名前}}` は埋めない。そのため、テンプレートの本文に直接書いた `{{branch}}` は埋まるが、並びの値として入った `{{branch}}` は残る。

既定値に `{{…}}` を含む差し込みは、2026-12-07 の時点で `gate` の 1 つだけである（ `params.json` のすべての差し込みの `default` を読んで確かめた）。

## 事象

起票者が打ったコマンドと結果（2026-11-29）:

```bash
ndf route run design_merge --out <保存先>/result.json \
  --set branch=<設計 PR のブランチ> --set base=main --set worktree=<作業場所>
```

```json
{"status": "stopped", "summary": "ステップ merge-gate が precondition で止まった: {{branch}} の開いた PR が無い", ...}
```

2026-12-07 に 11.3.5 でプランだけを組むと、ステップ `merge-gate` の起動に `{{branch}}` が残っていた。同じプランのほかのステップでは、ブランチ名が入っていた。

```json
["ndf", "ci", "ask", "--branch", "{{branch}}", "--presented-out", "{state_dir}/presented-merge-gate.json"]
```

## 期待する結果

承認を待つステップの起動に、`--set branch=` で渡したブランチ名が入る（例: `--branch feat/x`）。

## 再現手順

1. このリポジトリで `ndf route render design_merge --out /tmp/plan.json --set branch=feat/x --set base=main --set worktree=/tmp/wt` を打つ（終了コード 0、`status: ok`）
2. `/tmp/plan.json` の、`id` が `merge-gate` のステップの `run` を見る。`"{{branch}}"` が残っている

## 環境

- 起票時: 2026-11-29。動かした NDF のバージョンは本文に無い（未確認）
- 再現: 2026-12-07、ndf 11.3.5、Linux の開発コンテナ

## なぜ困るか

- 工程の外で設計 PR をマージするプラン（`design_merge`）は、既定のままでは毎回、人に承認を問う前に止まる。工程を通さずに作った設計 PR をマージする手段は、このプランだけである
- 止まったときの表示が「PR が無い」なので、開いている PR を探し直すことになり、原因が差し込みだと分からない
- 回避するには、承認を待つ起動の引数 7 つを `--add` で全部書き直す必要がある。この手順は手順書に無く、1 つ打ち間違えると別の起動になる
- 既定値を使うと止まり、同じ値を手で書くと通る。同じ手順が同じ結果にならない（MVV の Value 3）

## 目的

- 差し込みの既定値に置いた `{{名前}}` が、テンプレートの本文に書いた `{{名前}}` と同じように埋まるようにすることです（既定値を使っても手で書いても同じ結果になり、工程の外の設計 PR のマージが回避の手順なしに承認待ちまで進むため）

## 対象範囲

含む:
- 差し込みの既定値（ `params.json` の `default` ）の中に置いた `{{名前}}` を、プランを組むときに埋めること
- 既定値に `{{名前}}` を含む差し込みのすべて（今は `gate` だけ。後から足す差し込みも同じ扱いにする）

含まない:
- 実行のときの差し込み `{名前}`（ `{state_dir}` など）（プランを流すときに埋めるもので、今も埋まっている）
- 工程（`ndf progress`）が組むプランの承認の起動（工程は `gate` に自分の起動を渡すので、既定値を使わない。 `params.json` の `gate.summary` ）
- `--add` で渡した並びの値の中の `{{名前}}` を埋めるか（今の約束に無い。下の「未決」で設計が決める）

## 受け入れ条件

- [ ] 1. `ndf route render design_merge --out <ファイル> --set branch=feat/x --set base=main --set worktree=<作業場所>` で組んだプランの、`id` が `merge-gate` のステップの起動は `--branch` の次に `feat/x` を持ち、`{{` を含まない
- [ ] 2. 受け入れ条件 1 と同じ値で `ndf route run design_merge` を打つと、ステップ `merge-gate` は「`{{branch}}` の開いた PR が無い」で止まらず、`feat/x` の PR への承認待ち（`status: gate`）になる（承認を問う起動を偽物に差し替えたテストで確かめる）
- [ ] 3. 既定値の中にだけ現れる差し込み（テンプレートの本文には現れない名前）の値を渡さずにプランを組むと、プランのファイルを書かずに「差し込みの値が無い」と名前を示して止まる（`{{名前}}` が文字のまま残ったプランを書かない）
- [ ] 4. テンプレートの一覧のすべてを、必要な差し込みに値を渡して既定値のまま組むと、どのステップの起動にも `{{` が残らない
- [ ] 5. `--add` で `{{` を含まない並びを `gate` に渡したときは、今と同じく渡した並びがそのまま起動に入る（退行しない）
      前提の確認: 起票者が 2026-11-29 に `--add` で 7 つを渡して承認待ちまで進み、PR 4794 をマージした（Issue の本文の「回避」）
- [ ] 6. 実行のときの差し込み `{state_dir}` は、プランを組んだ時点では今と同じく文字のまま残る（退行しない）
      前提の確認: 2026-12-07 に 11.3.5 で `ndf route render design_merge` を打ち、`merge-gate` の起動に `{state_dir}/presented-merge-gate.json` が残ることを見た

## 影響

| 対象 | 影響 |
| --- | --- |
| 公開インタフェース | 変わらない（`ndf route render`・`ndf route run` の引数と結果の形は同じ。組んだプランの中身だけが変わる） |
| 重さ（利用者の手間） | これまで、工程の外で設計 PR をマージするプラン（`design_merge`）は、既定のままでは毎回止まっていた。回避は `gate` の並びを `--add` で 7 つ書き直すことだった。この変更により、既定のまま承認待ちまで進み、書き直しは要らなくなる |
| データ | 変わらない |
| 既存の振る舞い | 変わるのは、既定値の `gate` を使うプランの、承認を待つステップの起動である。この変更により、その起動の `{{branch}}` が渡したブランチ名で埋まる。`--add` で `{{` を含まない `gate` を渡したプランの振る舞いは変わらない（受け入れ条件 5） |

## ドメインイベント

| # | イベント | 引き金 | 失敗したとき | 順序の前提 |
| --- | --- | --- | --- | --- |
| E1 | 利用者が、差し込みの値を渡してプランを組むよう求めた | `ndf route render` か `ndf route run` | テンプレートに無い差し込みなら止まる（今と同じ） | — |
| E2 | 差し込みごとに値を決めた（渡した値、無ければ既定値） | E1 | 値の無い差し込みがあれば止まる（今と同じ） | E1 |
| E3 | 既定値の中の差し込みを埋めた | E2 | 埋める値が無ければ止まる（受け入れ条件 3） | E2 |
| E4 | プランのファイルを書いた | E3 | 書けなければ止まる（今と同じ） | E3 |
| E5 | 承認を待つステップが、ブランチの PR について人に承認を問うた | `ndf route run` か `ndf plan next` | ブランチの開いた PR が無ければ `precondition` で止まる（今と同じ） | E4 |

## 検証手段

| 項目 | 手段 |
| --- | --- |
| テスト | `cd plugins/ndf && uv run --frozen --project . --all-extras pytest tests/route -q` |
| 静的解析・型検査 | `uv sync --frozen --all-extras --group lint` の後に `bash scripts/check-lint.sh` |
| 手動確認 | リリース後に、工程の外で作った設計 PR について `ndf route run design_merge` を既定のまま打ち、承認待ちまで進むことを見る |

## 未決

| 項目 | 誰が決めるか | 期限 |
| --- | --- | --- |
| `--add` で渡した並びの値の中の `{{名前}}` も埋めるか（埋めると、利用者が文字として渡した `{{…}}` も置き換わる） | 設計者 | 設計承認ゲートまで |

## 起票者の推定

| # | 条件 | 推した出所 | この要求での扱い |
| --- | --- | --- | --- |
| S1 | 同じ形の既定値を持つほかの差し込みも、同じ不具合を持ちうる | 本文「気づいたこと」の 2 つ目 | 受け入れ条件 4（2026-12-07 の時点では `gate` だけと確かめた） |
| S2 | 原因は `resolve` → `_fill` の順にある | 本文「気づいたこと」の 1 つ目 | 採らない（原因は、並びの値を差し込む処理が要素の中を埋めないことだと確かめた。直す場所は設計が決める） |

## リクエスト（原文）

<details>
<summary>Issue #4804 の本文</summary>

> ## 何が起きたか
>
> 工程の外で設計 PR をマージするために `ndf route run design_merge` を打つと、ステップ `merge-gate` が「`{{branch}}` の開いた PR が無い」（`precondition`）で止まる。
>
> 差し込み `gate` の既定値（`plugins/ndf/contracts/templates/params.json` の `gate.default`）は `["ndf", "ci", "ask", "--branch", "{{branch}}", "--presented-out", "{state_dir}/presented-merge-gate.json"]` で、中の `{{branch}}` が埋められないまま `ndf ci ask --branch {{branch}}` として打たれる。
>
> ## 再現
>
> ```bash
> ndf route run design_merge --out <保存先>/result.json \
>   --set branch=<設計 PR のブランチ> --set base=main --set worktree=<作業場所>
> ```
>
> 結果: `{"status": "stopped", "summary": "ステップ merge-gate が precondition で止まった: {{branch}} の開いた PR が無い", ...}`。組んだプランの `merge-gate` の `run` に `"{{branch}}"` がそのまま残る（同じプランの `merge` などのステップは、テンプレート本文の `{{branch}}` が埋まっている）。
>
> ## 回避
>
> `gate` の並びを `--add gate=ndf --add gate=ci --add gate=ask --add gate=--branch --add gate=<ブランチ> --add gate=--presented-out --add 'gate={state_dir}/presented-merge-gate.json'` で明示すると、承認待ち（`status: gate`）まで進み、`ndf plan next ... --answer approved --by human` でマージできた（PR https://github.com/devbasex/ai-plugins/pull/4794 、2026-11-29 JST）。
>
> ## 見つけた場面
>
> #4735（ https://github.com/devbasex/ai-plugins/issues/4735 ）の進め方 A で、ステートマシンの承認ゲートの外で作った設計 PR をマージしたとき。範囲外の課題として起票する。
>
> ## 気づいたこと
>
> - 既定値の中の差し込み（`{{名前}}`）が、既定を使ったときだけ展開されていないように見える（`core/route/__init__.py` の `resolve` → `_fill` の順を確かめていない）
> - 同じ形の既定を持つほかの差し込みも、同じ不具合を持ちうる

</details>

（書き手: 起票者、日付: 2026-11-29）
