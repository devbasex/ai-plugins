# `.ndf/` の設定ファイル: 作る時点・見直す時点・やめ方と、共有設定と個人設定の分け方を定める（#1512）

元の Issue: https://github.com/devbasex/ai-plugins/issues/1512

## 何が起きたか

2026-09-29〜30 に、NDF を使う別のリポジトリ（devbasex/devbase）で、Issue の棚卸し（`/ndf:backlog-refinement --all`。open の Issue は 22 件）を実行した。着手の順位を出す手順（棚卸しの Skill `backlog-refinement` の手順 2C で打つ `rank` コマンド）は、チームの容量の設定（`.ndf/backlog.json`）が無いまま結果を返した。担当の AI は容量を 13 と置いて試算し、候補を示した。13 は、Issue の大きさ（Size）に使う値の並びの上から 2 番目の値で、実績から導いた値ではなかった。この値によって、devbase の Issue（固有の名前が文書に残っている問題。 https://github.com/devbasex/devbase/issues/294 ）が、着手の順に番号を付けたマイルストーンの 07 番から 03 番へ、承認なしで前倒しされる候補になった。

利用者の指示で、担当の AI は `.ndf/backlog.json`（`{"version": 1, "capacity": 13}`）を作った。続けて利用者に「作るタイミングは定義されているか」と問われ、調べたところ、作る時点の定義は無かった。ほかの設定ファイルにも同じ欠けがあった（下の「今の姿」）。

## 種類

機能追加（設定ファイルを作る時点・見直す時点・やめ方と、共有設定と個人設定の分け方は、今の保存先の表とスキーマのどこにも約束が無く、新しい約束を足すため）

## 今の姿

`.ndf/` には、リポジトリごとの設定ファイル（`project.json`・`backlog.json`・`pace.json` など）を置く。NDF の工程はこれらを読み、無ければ既定の動きになるか、その機能が動かない。2026-12-11 に main（`0794a13e1c`、ndf 11.3.5）で次を確かめた。

**設定ファイルの一覧は、保存先の表が持つ。** 表は [plugins/ndf/contracts/domains/ndf-files.json](../../plugins/ndf/contracts/domains/ndf-files.json) の種類 `ndf_settings` の 20 行で、行ごとに書き手（列 `writer`）と消す時点（列 `ends`）を持つ。**作る時点（いつ・どの工程やコマンドが作るか）と、見直す時点（誰が・いつ・何を契機に値を変えるか）の列は無い。** 書き手は 13 行が「人」、3 行が括弧の補足つきの「人」（`worktree.local.json`・`launch.json`・`pinned.json`）、2 行が「人と解析（M7）」、2 行が「人の承認（M7）」である（M7 は、表が書き手に添える NDF の部品の番号で、ここでは解析の処理を指す）。消す時点は、中継の固定のアカウント（`pinned.json`。`replaced`）を除いて `kept` である。

確かめたコマンド:

```bash
python3 -c "
import json;d=json.load(open('plugins/ndf/contracts/domains/ndf-files.json'))
for r in d['rows']:
  if r['kind']=='ndf_settings': print(r['id'], r['path'], r['tracked'], r.get('writer'), r.get('ends'))"
```

| 設定ファイル | 書き手（`writer`） | 作る時点の定義 | 見直す時点の定義 |
| --- | --- | --- | --- |
| `project.json` | 人と解析（M7） | 解析（`ndf project check` → `ndf project write`。[project-analysis.md](../../plugins/ndf/skills/development-workflow/references/project-analysis.md)） | 解析のやり直し |
| `instructions.json` | 人と解析（M7） | `ndf project write` が書く項目がある | 無し |
| `mvv.json`・`mvv.md` | 人の承認（M7） | MVV の策定（`development-workflow` の `references/project-mvv.md`） | 同じ文書の「改訂」 |
| `worktree.json` | 人 | `ndf worktree init`（[setup.py](../../plugins/ndf/src/ndf/domains/worktree/setup.py)） | 無し |
| `launch.json` | 人（Skill `launch-config` の承認の後の反映か、手の編集） | Skill `launch-config` | Skill `launch-config` |
| `backlog.json`・`review.json`・`release.json`・`supervise.json`・`pace.json`・`glossary.json`・`ask.json`・`estimate.json`・`issue-items.json`・`projects.json`・`code-metrics.json`・`runtimes.json` | 人 | 無し | 無し |
| `worktree.local.json`（git で追跡しない） | 人（各自の機械の値） | 無し | 無し |
| `pinned.json`（git で追跡しない） | 人（`ndf relay account use`） | 同じコマンド | 同じコマンド |

**表にもスキーマにも無い設定ファイルが 2 つある。** 設定ごとのキーの意味は、スキーマ（`plugins/ndf/contracts/schemas/ndf-settings/<名前>.schema.json`）と、そこから作る規約の文書 [plugins/ndf/docs/contracts/ndf-settings.md](../../plugins/ndf/docs/contracts/ndf-settings.md) が持つ。次の 2 つは、そのどちらにも載っていない。

| 設定ファイル | 読む所 |
| --- | --- |
| `document.json` | Skill `document-systems` と `development-workflow` の `references/document-destinations.md` などの手順書 |
| `design.json` | Skill `design` の手順書（`screen_mock.paths`）。このリポジトリでは git で追跡している |

**共有設定と個人設定の組は、worktree の設定の 1 組だけである。** 規約の文書の「範囲」の欄では、「チーム」は git が追跡するファイルを、「個人」は追跡しないファイルを指す。個人設定（git で追跡しない設定）は `worktree.local.json` だけで、共有設定（`worktree.json`）に個人の値を重ねる。ほかの設定ファイルには、個人の値を重ねる先が無い。Issue の報告は、個人の値を持ちうる項目がチームで共有する設定ファイルに混ざっていると見立てている（下の「起票者の推定」の S1〜S4）。

**`.ndf/.gitignore` を書くのは worktree の処理だけである。** `ndf worktree init` と `ndf worktree create` は、`.ndf/.gitignore` に `worktree.local.json` の行が無ければ足し、既にある行を消さない（[setup.py](../../plugins/ndf/src/ndf/domains/worktree/setup.py) の先頭の説明と `create.py`）。worktree の設定を使わないリポジトリでは、`.ndf/.gitignore` を作る処理が無い。このリポジトリの `.ndf/.gitignore` には、`worktree.local.json` と、工程が書く実行の記録の保存先（`backlog/`・`cross-review/`・`handoff/`・`loop/`・`parallel/`・`sprints/`・`sprint-*/`・`closing/`）がある。実行の記録の行を、ほかのリポジトリへ足す処理は無い。

[project-analysis.md の「`.ndf/` の追跡」](../../plugins/ndf/skills/development-workflow/references/project-analysis.md) は「`.ndf/` は追跡するのが標準で、外すのは個人の値と実行時の出力など」と定める。

### エンジニア向けの補足

- Issue の報告は ndf 11.0.8（2026-11-19）で調べ、「`.ndf/.gitignore` が既にあれば何も書かない」と書いていた。11.3.5 では、既にある `.ndf/.gitignore` にも行を足す。確かめたテスト: `uv run --frozen --project . --all-extras pytest plugins/ndf/tests/domains/worktree/test_worktree_cli.py -q -k "gitignore or init"` → 2 passed（`test_init_adds_the_ignore_line_to_a_repository_that_already_has_the_settings` が、既にある行 `keep` を残して `worktree.local.json` を足すことを確かめる）
- `design.json` の読み手は手順書だけで、`plugins/ndf` のコードに `screen_mock` を読む箇所は無い（`grep -rln screen_mock plugins/ndf --include=*.py --include=*.json` で tests を除くと 0 件）

## 何を足すか・変えるか

| | これまで | この変更の後 |
| --- | --- | --- |
| 作る時点 | `project.json`・`mvv.*`・`worktree.json` などの一部だけに定義があり、12 の共有設定と `worktree.local.json` には無かった | どの設定ファイルにも、作る工程かコマンドが定義されている。`development-workflow` の手順 0（`project.json` と同じ解析）が、必要な設定ファイルを作るか、作成を提案する |
| 作るときの値 | 担当の AI がその場で置いていた（容量 13 の例） | 実績から導ける値は実績から取り、根拠と一緒に示す。実績が無いときの既定値が決まっている |
| 見直す時点 | ほとんどの設定ファイルで、誰がいつ見直すかが決まっていなかった | 設定ファイルごとに、誰が・いつ・何を契機に見直すかが定義されている |
| やめるとき | `worktree.json` のほかに手順が無かった | 設定をやめるときの手順が必要かが決まり、必要なら定義されている |
| 共有設定と個人設定 | 個人設定は `worktree.local.json` の 1 つだけだった | 設定ファイルごとに、共有設定・個人設定・両方（共有設定に個人設定を重ねる）のどれかが決まっている |
| `.ndf/.gitignore` | worktree の処理だけが `worktree.local.json` の行を足していた | `.ndf/` を最初に作る処理が、個人設定を git から外す行の追加を提案し、利用者が承認すると足す。既に `.ndf/.gitignore` があるリポジトリにも、同じく承認の後に行を足す経路がある（受け入れ条件 7・8） |
| 表とスキーマに無い設定 | `document.json`・`design.json` はキーの意味が手順書にしか無かった | 表とスキーマに載せるかが決まっている |

## 今の利用者への影響と互換

- NDF を使うリポジトリの担当は、手順 0 で設定ファイルの作成を提案されるようになる。作るのは承認の後である（共通原則 C7「`.ndf/` の書き換えには人の承認が必要」）
- 既にある設定ファイルの値は変わらない。個人設定を足す設定ファイルでは、各自が個人設定に値を書けるようになる

## なぜ困るか

- **設定の欠けに気づけない。** 無いときに黙って既定の動きになる設定ファイル（`review.json`・`code-metrics.json`・`instructions.json`・`release.json`・`projects.json`）では、置けば効く機能があることを、利用者も担当の AI も知る機会が無い。`backlog.json` が無いリポジトリでは、着手の順位付けのうち、どの Issue がマイルストーンに収まるかの判定と、前倒し・後ろ倒しの判定が毎回働かない
- **値に根拠が無い。** 作るときの値を担当の AI がその場で置く。devbase では容量に 13 を置き、その値で Issue が承認なしで前倒しされる候補になった
- **承認の材料が無い。** `.ndf/` の書き換えには承認が必要である（C7）。しかし値の根拠を示して承認を求める手順が無いので、承認する人は材料の無いまま判断することになる
- **キーの意味が手順書にしか無い設定がある。** `document.json` と `design.json` は表にもスキーマにも無く、工程がどのキーを読むかを 1 か所で確かめられない
- **値が古くなる。** 見直す時点の定義が無い設定ファイルは、作った後に誰がいつ見直すかが決まっていない
- **個人の値が公開の履歴に入る。** `.ndf/.gitignore` の無いリポジトリでは、`worktree.local.json` が `git add -A` で公開の履歴に入る。個人の値を置く先の無い設定ファイルでは、各自の値がチームの値を上書きし合う

## 目的

- 設定ファイルが無いことに、利用者と担当の AI が手順 0 の時点で気づけるようにすることです（置けば効く機能を知らないまま既定の動きで使い続けないため）
- 設定ファイルに書く値には、実績か既定の根拠があり、承認する人がその根拠を見て判断できるようにすることです（担当の AI がその場で置いた値で、承認の無い前倒しなどが起きないため）
- 設定ファイルごとに、作る・見直す・やめる時点が決まっているようにすることです（値が古くなったまま残らないため）
- 個人の値が公開の履歴に入らず、各自の値がチームの値を上書きし合わないようにすることです

## 対象範囲

含む:
- 設定ファイル（`.ndf/*.json`・`.ndf/*.md`）を作る時点、作るときの値の決め方、見直す時点、やめるときの手順
- 作る時点と見直す時点を定義する場所（保存先の表の列にするかなど）
- `document.json`・`design.json` を保存先の表とスキーマに載せるか
- 設定ファイルごとの、共有設定と個人設定の分け方と、個人設定を共有設定に重ねる形
- `.ndf/.gitignore` を作る処理と時点、既にあるリポジトリへ個人設定の行を足す経路

含まない:
- 工程が書く実行の記録（`.ndf/handoff/`・`.ndf/loop/` など）の保存先・持ち主・消す時点（ https://github.com/devbasex/ai-plugins/issues/2600 で決めた。11 系では保存先の表の種類 `record`・`exchange` などが持つ）。`.ndf/.gitignore` に実行の記録の行を載せるかも、その決定に従う
- 各設定ファイルのキーの中身を変えること（この変更で決めるのは、作る・見直す・やめる時点と共有・個人の分け方だけで、キーの意味は変えない）
- devbase など、ほかのリポジトリの設定ファイルの値を直すこと（直す対象は NDF の手順とコードで、ほかのリポジトリには直すものが無い）

## 前提

- 前提 1: 設定ファイルを作るか見直すときは、書く前に値と根拠を示して利用者の承認を取る（共通原則 C7）。承認の工程は足さず、手順 0 の中で承認を取る
- 前提 2: 手順 0 が作る設定ファイルと、提案にとどめる設定ファイルの区別は、設計で決める（利用者の決定。2026-11-29）

## 受け入れ条件

- [ ] 1. `.ndf/` に設定ファイルの無いリポジトリで `development-workflow` の手順 0 を実行すると、設計で「作る」とした設定ファイルは承認の後に作られ、「提案する」とした設定ファイルはファイル名と、置くと何が働くかが利用者に示される
- [ ] 2. 保存先の表の種類 `ndf_settings` のすべての行について、作る時点（どの工程かコマンドが作るか）と見直す時点（誰が・いつ・何を契機に見直すか）が定義されており、どちらかが空の行が 0 件である。定義を置く場所と確かめ方は設計で決める
- [ ] 3. 設定ファイルを作る提案と、作った設定ファイルの値に、根拠（実績から導いた値か、既定値か）が示される。実績から導ける値（例: `backlog.json` の容量）は実績から導いた値になり、実績が無いときは定義された既定値になる
- [ ] 4. 設定ファイルをやめるときの手順が必要かが設計で決まり、必要とした設定ファイルでは手順が定義されている
- [ ] 5. すべての設定ファイルについて、共有設定・個人設定・両方のどれかが、規約の文書（`plugins/ndf/docs/contracts/ndf-settings.md`）の範囲の欄から読める
- [ ] 6. 両方とした設定ファイルでは、個人設定に書いた値が共有設定の値より優先して工程に読まれ、個人設定が無いときは共有設定の値が読まれる
- [ ] ~~7. worktree の設定を使わないリポジトリでも、手順 0 の後には `.ndf/.gitignore` に個人設定を git から外す行があり、`git add -A` で個人設定がステージされない~~ → 7. worktree の設定を使わないリポジトリでも、手順 0 で利用者が行の追加を承認した後には、`.ndf/.gitignore` に個人設定を git から外す行があり、`git add -A` で個人設定がステージされない。承認しなかったときに、git から外れていない個人設定のファイルが置かれていれば、手順 0 は先へ進まずに止まる（2026-12-11 に変更。設計のレビューで、行を承認なしで足すと共通原則 C7「`.ndf/` の書き換えには人の承認が必要」に当たると指摘されたため）
- [ ] ~~8. 既に `.ndf/.gitignore` があるリポジトリで手順 0 を実行すると、個人設定の行が無ければ足され、既にある行は消えない~~ → 8. 既に `.ndf/.gitignore` があるリポジトリで手順 0 を実行すると、個人設定の行が無ければ追加を提案され、承認すると足される。既にある行は消えない（2026-12-11 に変更。理由は 7 と同じ）
- [ ] 9. `document.json` と `design.json` を保存先の表とスキーマに載せるかが設計で決まり、載せると決めたものは表の行とスキーマがある
- [ ] 10. 既にある設定ファイルの値は、利用者が承認しない限り書き換えられない（退行しない）
      前提の確認: `uv run --frozen --project . --all-extras pytest plugins/ndf/tests/domains/worktree/test_worktree_cli.py -q -k "gitignore or init"` → 2 passed（`ndf worktree init` は既にある設定を上書きせず、`.ndf/.gitignore` の既にある行を残す。11.3.5）
- [ ] 11. `ndf worktree init` と `ndf worktree create` が `.ndf/.gitignore` に `worktree.local.json` の行を用意する今の動きは変わらない（退行しない。確かめた手段は 10 と同じ）

## 非機能の条件

| 大項目 | 条件 |
| --- | --- |
| 移行性 | 既に設定ファイルがあるリポジトリは、作り直さずに使い続けられる。個人設定の行が無い既存の `.ndf/.gitignore` には、受け入れ条件 8 の経路で行が足される |
| セキュリティ | 個人設定（各自の機械の値・認証に使う環境変数の名前など）は git で追跡されない |

## 影響

| 対象 | 影響 |
| --- | --- |
| 公開インタフェース | 変わる。手順 0 の出力に設定ファイルの作成の提案が加わり、保存先の表の列やスキーマが増えうる。既にある設定ファイルとキーはそのまま読めるので、互換を保つ |
| データ | 個人設定のファイル（`*.local.json` など）が増えうる。既にある設定ファイルの移行は無い |
| 既存の振る舞い | 手順 0（プロジェクトの解析）、`.ndf/.gitignore` を書く処理、設定を読む処理（個人設定を重ねる設定ファイル） |

## 用語

| 用語 | 意味 |
| --- | --- |
| 設定 | リポジトリの `.ndf/<名前>.json` に置く設定。無ければその機能は既定の動きになるか、何も動かない |
| 共有設定 | git で追跡し、チームで共有する設定 |
| 個人設定 | git で追跡しない、各自の機械や好みの値を書く設定 |
| 実効設定 | 共有設定に個人設定を重ねた結果。工程はこの値を読む |
| 保存先 | ファイル・ディレクトリを置く場所。保存先の表（`contracts/domains/ndf-files.json` など）が ID ごとに持つ |

## ドメインイベント

| # | イベント | 引き金 | 失敗したとき | 順序の前提 |
| --- | --- | --- | --- | --- |
| E1 | 利用者がリポジトリで手順 0（プロジェクトの解析）を始めた | 利用者が NDF の工程を初めて使う、か解析をやり直す | — | — |
| E2 | 手順 0 が、無い設定ファイルと、その値の根拠（実績か既定値）を示した | E1 | 実績を読めないときは既定値を根拠として示す（受け入れ条件 3） | E1 |
| E3 | 利用者が作成を承認した | E2 の提示 | 承認しなければ作らず、既定の動きのまま進む（前提 1） | E2 |
| E4 | 承認した設定ファイルが書かれた | E3 | 承認を求めた後、書く前までに、その設定ファイルか、値を導いた入力（解析で測った設定のファイルなど）が別の手段で作られたか書き換えられていて、承認した中身のとおりに書けない設定ファイルだけを書かず、理由を示す。ほかの承認した設定ファイルは書く。書かなかった設定ファイルは、次の手順 0 で改めて示す。工程を先へ進めるかは、最後に個人設定が git から外れていることを確かめてから決める（E4a） | E3 |
| E4a | 個人設定を git から外す `.ndf/.gitignore` の行が書かれた | E3 | 先に、個人設定が git に追跡されているか、コミットの対象に加えられている（作業ディレクトリから消しても git に残っている場合を含む）かを確かめ、そうなら手順 0 は先へ進まずに止まり、git から外す方法と、過去のコミットに値が残っていないかの確認を求める。そうでなく、行を書けないか承認されなかったときは、git から外れていない個人設定のファイルが置かれていれば止まり、理由と直し方を示す。ファイルが置かれていなければ、そのことを示して進む | E3 |
| E5 | 工程が実効設定を読んだ | 各工程の開始 | 設定ファイルが読めなければ止まる（今の動き） | E4（無ければ既定の動き） |
| E6 | 担当か利用者が設定の値を見直した | 設計で定義する契機（棚卸し・振り返り・解析のやり直しなど） | 見直しが承認されなければ値を変えない | E4 |
| E7 | 利用者が設定をやめ、設定ファイルを消した | 利用者の判断 | 手順が必要とされた設定では、その手順に従う（受け入れ条件 4） | E4 |

## 検証手段

| 項目 | 手段 |
| --- | --- |
| テスト | `uv run --frozen --project . --all-extras pytest plugins/ndf/tests -q -n 4`（手順 0・`.ndf/.gitignore`・実効設定の読み方のテストを含む） |
| 静的解析・型検査 | `bash scripts/check-lint.sh`（`uv sync --frozen --all-extras --group lint` の後） |
| 手動確認（マージ前） | エンジニアが、保存先の表と規約の文書を読み、受け入れ条件 2・5・9 の定義がすべての設定ファイルにあるかを確かめる |
| 手動確認 | リリースの後、設定ファイルの無い別のリポジトリで手順 0 を実行し、提案・承認・作成と `.ndf/.gitignore` の行を確かめる（受け入れ条件 1・3・7）。条件 7 では、設計で個人設定とした 2 つ（`worktree.local.json` と `document.local.json`）を置いて `git add -A` を打ち、ステージされないことも見る（2026-12-11 に単体テストから移した。テストのたびに `git add -A` の子プロセスを起動しないため） |

## リリース後の確認の計画

| 条件 | 経路を動かすバージョン | 確かめる時点 |
| --- | --- | --- |
| 1. 手順 0 が設定ファイルを作るか作成を提案する | 配ったバージョン | このリリースの後 |
| 7. 手順 0 で承認した後に `.ndf/.gitignore` に個人設定の行がある | 配ったバージョン | このリリースの後 |

## 前提とする取り決め

| 項目 | 参照先 / 決めたこと |
| --- | --- |
| プロジェクト構造 | 設定ファイルの一覧と保存先は保存先の表（`plugins/ndf/contracts/domains/ndf-files.json`）、キーの意味はスキーマ（`plugins/ndf/contracts/schemas/ndf-settings/`）を唯一の正とする。手順書に設定の定義を写さない |
| テスト戦略 | `.md` の文言を照合するテストは書かない（AGENTS.md）。振る舞いはコマンドの結果と書かれたファイルで確かめる |

## 境界

| 区分 | 内容 |
| --- | --- |
| 常に行う | 既にある設定ファイルと `.ndf/.gitignore` の行を残す |
| 確認してから行う | 設定ファイルを作る・値を変える（C7。手順 0 の中で承認を取る） |
| 行わない | 実行の記録の保存先と消す時点を変えること（#2600 の範囲）。各設定ファイルのキーの意味を変えること |

## 未決

| 項目 | 誰が決めるか | 期限 |
| --- | --- | --- |
| 1. 手順 0 が作る設定ファイルと、提案にとどめる設定ファイルの区別 | 設計者（設計承認ゲートで利用者が承認する） | 設計承認ゲート |
| 2. 設定ファイルごとの初期値の決め方と、実績が無いときの既定値 | 同上 | 設計承認ゲート |
| 3. 見直す時点（誰が・いつ・何を契機に） | 同上 | 設計承認ゲート |
| 4. 作る時点と見直す時点を定義する場所（保存先の表の列にするかなど）と、すべての行にあることの確かめ方 | 同上 | 設計承認ゲート |
| 5. 設定をやめるときの手順の要否 | 同上 | 設計承認ゲート |
| 6. 設定ファイルごとの共有設定・個人設定・両方の区別と、個人設定を重ねる形 | 同上 | 設計承認ゲート |
| 7. `.ndf/.gitignore` を作る処理と時点、既にあるリポジトリへ足す経路 | 同上 | 設計承認ゲート |
| 8. `document.json`・`design.json` を保存先の表とスキーマに載せるか | 同上 | 設計承認ゲート |

## 起票者の推定

| # | 条件 | 推した出所 | この要求での扱い |
| --- | --- | --- | --- |
| S1 | `pace.json` は、リポジトリの許可と各自の好みの 2 つを 1 つのファイルに持ち、個人の値を持ちうる | Issue の本文「チーム単位と個人単位が分かれていない」の表（10 系の調べ） | 前提にしない。分け方は未決 6 で設計が決める |
| S2 | `document.json` の提出先と認証に使う環境変数の名前は、個人の値を持ちうる | 同上 | 同上 |
| S3 | `supervise.json` の、端末の性能に依存する値は個人の値を持ちうる | 同上 | 同上 |
| S4 | `backlog.json` の容量は、1 人で回すリポジトリでは個人の稼働に依存する | 同上 | 同上 |
| S5 | 初期値は実績から取る。例: `backlog.json` の容量は、閉じたマイルストーンの Issue の Size の和から取る | Issue の本文「決めること」の「初期値の決め方」 | 受け入れ条件 3（実績から導ける値は実績から取る）。どの値をどの実績から取るかは未決 2 |
| S6 | 見直しの契機は、棚卸しや振り返り、解析で差分を示すこと | Issue の本文「決めること」の「更新の時点」の例 | 採らない（例として示すだけ）。契機は未決 3 |
| S7 | 作る時点と見直す時点を、保存先の表の列として持つ | Issue の本文「決めること」の「作成と更新の時点の置き場」 | 未決 4 |
| S8 | 個人設定の重ね方は、worktree の形（共有設定に個人設定を重ねる）を全体へ広げる | Issue の本文「決めること」の「チーム単位と個人単位の分け方」 | 受け入れ条件 6（個人設定が共有設定より優先する）。形は未決 6 |
| S9 | `.ndf/.gitignore` を、`.ndf/` を最初に作る処理（手順 0 の解析など）が作る | Issue の本文「決めること」の「`.gitignore` を持つ場所と作る時点」 | 受け入れ条件 7・8。作る処理は未決 7 |
| S10 | `document.json` を保存先の表とスキーマへ載せる | Issue の本文「決めること」の「形の置き場」 | 受け入れ条件 9（載せるかを決める）。`design.json` も同じ形の欠けとして足した（2026-12-11 の調べ） |

## リクエスト（原文）

Issue の本文には、利用者の文として次の 2 つがある。ほかは、起票した AI が棚卸しの記録として書いた報告である。

> 「作るタイミングは定義されているか」

（書き手: 利用者（Issue の本文の「どこで見つけたか」に引用された問い）、日付: 2026-09-30）

> 作る時点の原則（決定済み）。`development-workflow` の手順 0（`project.json` と同じ解析）で、要る宣言ファイルを作るか、作成を提案する。決定者は利用者（2026-11-29）。

（書き手: 起票者（利用者の決定を記録した文）、日付: 2026-11-29）

Issue の題と本文の全文（2026-12-11 に読んだ）:

<details>
<summary>Issue の題と本文</summary>

> **.ndf/ の定義ファイルに作成・更新の定義が無く、チーム単位と個人単位の区別と .gitignore による分離も無い**
>
> 2026-11-19 の棚卸しで 11 系の箇所へ書き直した。
>
> ## 目的
>
> `.ndf/` の宣言ファイル（`.ndf/*.json`・`.ndf/*.md`）ごとに、作成・更新・削除の時点と、チーム単位・個人単位の分け方を定める。設定の欠けに利用者と担当が気づけ、作る値に根拠があり、個人の値が公開の履歴に入らない状態にする（下の「直さないと何が起きるか」）。
>
> ## 対象範囲
>
> - 含む: 宣言ファイルの作成・更新・削除の時点、初期値の決め方、形の置き場、チーム単位と個人単位の分け方、`.ndf/.gitignore` を作る場所と時点（`*.local.json` の登録）。下の「決めること」の 8 項目（1 つ目は決定済み）
> - 含まない: 実行時の出力（`.ndf/handoff/` など）の置き場・持ち主・消す時点。#2600 が持つ（下の「#2600 との分担」）
>
> ## 受け入れ条件
>
> - [ ] `development-workflow` の手順 0 が、要る宣言ファイルを作るか、作成を提案する（決定済み。「決めること」の 1 つ目）
> - [ ] 下の「決めること」の残り 7 項目のそれぞれに、設計の承認で決定がある
> - [ ] 決定に沿って、作成・更新の時点が定義されていない宣言ファイル（下の表）が 0 件になる。確かめ方は設計で決める（未確認）
>
> ## 何を見つけたか
>
> 11 系（入れ替え #3304 の後の `plugins/ndf/`）では、`.ndf/` の設定ファイルの一覧は保存先の表 `plugins/ndf/contracts/domains/ndf-files.json` の種類 `ndf_settings` の行が持つ。表は設定ごとに書き手（列 `writer`）と消す時点（列 `ends`）を持つが、**作成（いつ・どの工程やコマンドが作るか）と更新（値を変える工程・コマンド・時点）の列は無い。** 20 行のうち 16 行は書き手が「人」で始まり（残りは「人と解析（M7）」2 行・「人の承認（M7）」2 行）、消す時点は中継の固定のアカウント（`pinned.json`。`replaced`）を除いて `kept` である。
>
> 確かめたコマンド（2026-11-19、main 2e43af7bc、ndf 11.0.8）:
>
> ```bash
> python3 -c "
> import json;d=json.load(open('plugins/ndf/contracts/domains/ndf-files.json'))
> for r in d['rows']:
>   if r['kind']=='ndf_settings': print(r['id'], r['path'], r['tracked'], r.get('writer'), r.get('ends'))"
> ```
>
> | ファイル | 書き手（`writer`） | 作成の定義 | 更新の定義 | 消す時点（`ends`） |
> | --- | --- | --- | --- | --- |
> | `project.json` | 人と解析（M7） | `ndf project check` → `ndf project write`（`development-workflow` の `references/project-analysis.md`） | 解析のやり直し | kept |
> | `instructions.json` | 人と解析（M7） | `ndf project write` が書く項目がある | 無し | kept |
> | `mvv.json`・`mvv.md` | 人の承認（M7） | MVV の策定（`references/project-mvv.md`） | 同じ文書の「改訂」 | kept |
> | `worktree.json` | 人 | `ndf worktree init`（`plugins/ndf/src/ndf/domains/worktree/setup.py`） | 無し | kept |
> | `backlog.json`・`review.json`・`release.json`・`supervise.json`・`pace.json`・`glossary.json`・`ask.json`・`estimate.json`・`issue-items.json`・`projects.json`・`code-metrics.json`・`runtimes.json` | 人 | 無し | 無し | kept |
> | `worktree.local.json`（追跡しない） | 人（各自の機械の値） | 無し | 無し | kept |
> | `document.json` | — | 表に行が無い（`document-systems` の Skill と `references/document-destinations.md` の 12 行が読む） | 無し | — |
>
> **形の意味は 11 系では文書になっている。** 設定ごとのスキーマ（`plugins/ndf/contracts/schemas/ndf-settings/<名前>.schema.json`）と、そこから生成する規約の文書 `plugins/ndf/docs/contracts/ndf-settings.md` が、キーごとの型・既定値・説明と、範囲（チーム・個人）と読む工程を持つ。`document.json` のスキーマは無い（`git -C /work/ai-plugins ls-files plugins/ndf/contracts/schemas/ndf-settings | grep -c document` → 0）。
>
> ### チーム単位と個人単位が分かれていない
>
> 規約の文書の範囲の欄は「チームは git が追跡するファイル、個人は追跡しないファイル」と定める。**個人は `worktree.local.json` の 1 つだけで、ほかのファイルには個人の値を重ねる先が無い。**
>
> | 仕組み | 11 系の定義 |
> | --- | --- |
> | チーム単位と個人単位の組 | `worktree.json`（チーム）と `worktree.local.json`（個人）の 1 組だけ |
> | `.ndf/.gitignore` | `ndf worktree init` が、ファイルが無いときに限って作る（`plugins/ndf/src/ndf/domains/worktree/setup.py` の 69〜75 行）。中身は `worktree.local.json` の 1 行だけ |
> | 実行時の出力 | 置き場・持ち主・消す時点は保存先の表（`ndf-files.json` の種類 `record`・`exchange` など）が持つ（#2600。閉じている） |
>
> ファイルの中身から見ると、個人の値を持ちうるものがチーム単位のファイルに混ざっている（この見立ては 10 系の調べから変わらない）。
>
> | ファイル | 個人の値を持ちうる項目 |
> | --- | --- |
> | `pace.json` | どこまで止まらずに進めるか（fast / auto を許すか）。リポジトリの許可と、各自の好みの 2 つが 1 つのファイルにある |
> | `document.json` | 提出先（個人の Drive のフォルダなど）と、認証に使う環境変数の名前 |
> | `supervise.json` | プランの実行で打つコマンドのうち、端末の性能に依存する値 |
> | `backlog.json` | 容量はチームの値だが、1 人で回すリポジトリでは個人の稼働に依存する |
>
> ### 10 系での調べ（ndf 10.17.43・10.27.47-dev.2）
>
> 起票の時点は 10 系の `plugins/ndf/scripts/` の読み手（`upkeep_rank_cmd.py`・`review_criteria_decl.py`・`declared_steps.py`・`supervise_lib/decl.py`・`lib/pace.py`・`projects-common.sh`・`worktree-declaration.sh` など）を 1 つずつ読み、作成が定義されていないもの 10 種・更新も無いもの 6 種を数えた。これらのスクリプトは 11 系に無い（`git -C /work/ai-plugins ls-files plugins/ndf/scripts | wc -l` → 0）。
>
> ## どこで見つけたか
>
> devbasex/devbase で `/ndf:backlog-refinement --all` を実行したとき（2026-09-29〜30、open の課題 22 件）。
>
> - 手順 2C の `rank` が、容量の無いまま返った
> - 担当は容量を 13 と置いて試算し、候補を示した。13 は尺度の上から 2 番目の値で、実績から導いた値ではない
> - 利用者の指示で `.ndf/backlog.json`（`{"version": 1, "capacity": 13}`）を作った。「作るタイミングは定義されているか」と問われて調べ、定義が無いことを確かめた。同じ形の欠けがほかのファイルにもあるかを調べ、上の表になった
>
> ## なぜこの変更の範囲外なのか
>
> devbase で行ったのは、既存の課題を現状に合わせる棚卸しである。NDF の工程の定義を直すことは、その受け入れ条件に含まれない。直す対象は Skill の手順とスクリプトで、devbase の側には直すものが無い。
>
> 根拠は、NDF の共通原則の「判断の範囲は目の前の変更・操作に限る」と、C7「`.ndf/` の書き換えには人の承認が要る」である（devbase のプロジェクト MVV は版 1）。
>
> ## 直さないと何が起きるか
>
> - **設定の欠けに気づけない。** 無いときに黙って既定値へ倒れるファイル（`review.json`・`code-metrics.json`・`instructions.json`・`release.json`・`projects.json`）では、置けば効く機能があることを、利用者も担当も知る機会が無い。`backlog.json` が無いリポジトリでは、着手の順位付けのうち、境界と前倒し・後ろ倒しの判定が毎回働かない
> - **値に根拠が無い。** 作るときの値を、担当がその場で置くことになる。devbase では容量に 13 を置き、その値で `#294` が 07 から 03 へ承認なしで前倒しされる候補になった
> - **承認の材料が無い。** `.ndf/` の書き換えは C7 で承認が要る。しかし、値の根拠を示して承認を求める手順が無く、承認は材料の無い判断になる
> - **形の意味が無い設定がある。** 11 系ではスキーマと規約の文書（`plugins/ndf/docs/contracts/ndf-settings.md`）が多くの設定の意味を持つが、`document.json` は保存先の表にもスキーマにも無い
> - **値が古くなる。** 更新の定義が無いファイルは、作った後に誰がいつ見直すかが決まっていない
> - **個人の値がコミットに入る。** `.ndf/.gitignore` の無いリポジトリでは、`worktree.local.json` が `git add -A` で公開の履歴に入る。個人の値を置く先の無いファイルでは、各自の値がチームの値を上書きし合う
>
> ## 現状（ndf 11.0.8 で確認、2026-11-19）
>
> devbasex/ai-plugins の `.ndf/.gitignore` は、個人の宣言 `worktree.local.json` と、工程が書く実行の記録の置き場（`backlog/`・`handoff/`・`loop/`・`parallel/`・`sprints/`・`sprint-*/`）を登録している。11 系の `ndf worktree init` が新しいリポジトリへ書くのは `worktree.local.json` の 1 行だけで、`.ndf/.gitignore` が既にあれば何も書かない（`plugins/ndf/src/ndf/domains/worktree/setup.py` の 69〜75 行）。実行の記録の行はこのリポジトリの `.ndf/.gitignore` にだけあり、ほかのリポジトリへ足す経路は無い。
>
> `development-workflow` の `references/project-analysis.md`（104〜113 行）は「`.ndf/` は追跡するのが標準で、外すのは個人の値と実行時の出力の 2 種類だけ」と定める。
>
> ## 決めること
>
> - **作る時点の原則（決定済み）。** `development-workflow` の手順 0（`project.json` と同じ解析）で、要る宣言ファイルを作るか、作成を提案する。決定者は利用者（2026-11-29）。ファイルごとの違い（手順 0 が作るもの・提案にとどめるもの）は、設計で確定する
> - **以下の 7 項目は、設計で確定する。** 手順 0 を前提に、それぞれの案と決定を設計文書へ書き、設計の承認で決める
> - **初期値の決め方。** 実績から導けるものは実績から取る。例: `backlog.json` の容量は、閉じたマイルストーンの課題の Size の和から取る。実績が無いときの既定も決める
> - **更新の時点。** 誰が・いつ・何を契機に見直すか。例: 棚卸しや振り返りで見直す、解析で差分を示す
> - **形の置き場。** 保存先の表とスキーマに無い `document.json` を表とスキーマへ載せるか（`review.json`・`supervise.json` の意味は 11 系ではスキーマと `plugins/ndf/docs/contracts/ndf-settings.md` にある）
> - **作成と更新の時点の置き場。** 作成と更新の時点を、保存先の表（`plugins/ndf/contracts/domains/ndf-files.json`）の列として持つか（今は書き手 `writer` と消す時点 `ends` だけがある）
> - **削除。** 設定をやめるときの手順が要るか。今は `worktree.json` のほかに定義が無い
> - **チーム単位と個人単位の分け方。** ファイルごとに、チーム単位・個人単位・両方（`*.local.json` を重ねる）のどれかを決める。重ね方は `worktree` の形（共有の値に個人の値を重ねる）を全体へ広げるかも決める
> - **`.gitignore` を持つ場所と作る時点。** `.ndf/.gitignore` を `ndf worktree init` だけが作る形をやめ、`.ndf/` を最初に作る処理（手順 0 の解析など）が作るか。既にあるリポジトリへ足す経路も決める。登録するものは、`*.local.json` と実行時の出力（置き場は #2600 の決定に合わせる）
>
> ## 由来
>
> devbasex/devbase の棚卸し（`/ndf:backlog-refinement --all`、2026-09-29）。
>
> ## #2600 との分担
>
> 実行時の出力（`.ndf/handoff/`・`.ndf/loop/`・`.ndf/sprints/`・`.ndf/parallel/`・`.ndf/tmp/`・`.ndf/backlog/`）の置き場・持ち主・消す時点は #2600 が持つ（#2600 は閉じ、11 系では保存先の表 `ndf-files.json` が持つ）。この課題が持つのは宣言ファイル（`.ndf/*.json`・`.ndf/*.md`）の作成・更新・削除の時点と、チーム単位と個人単位の分け方である（#2600 の「含まない」）。`.ndf/.gitignore` に実行時の出力を載せるかは #2600 の決定に合わせ、この課題は `*.local.json` の登録を持つ。

</details>

（書き手: 起票者（Issue を書いた AI の棚卸しの記録）。引用した利用者の文は上の 2 つ、日付: 2026-09-30 起票・2026-11-30 最終更新）
