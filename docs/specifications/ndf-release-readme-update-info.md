# README の更新情報のセクションと変更点: リリースの手順は README に更新情報を書かず、子の箇条は親の項目の中に残す

plugin の README は現行版の説明と、GitHub Releases の一覧を参照する固定の「更新情報」のセクションだけを持つ。バージョンごとの
変化と移行の手順の全件は、版上げの PR の本文の変更点と、その単位の GitHub Release の本文が正本である。リリースの手順は README に
更新情報を書かないため、README の行数はリリースする変更の量で変わらない。あわせて、PR 本文の字下げした子の箇条は、親の項目の中に
入れ子として残す。

例: PR #1861 の本文の「利用者向けの変化」が次の形のとき。

```markdown
- ndf の design Skill では、決定を分けたファイルの形が次の 3 点に決まっています。
  - ファイルの名前
  - `## 決定の記録` の節
  - `### 決定 N` の見出し
```

変更点では 1 つの項目のままで、PR の番号の印は親の 1 行目にだけ付き、子の箇条 3 行は入れ子で並ぶ。

```text
- ndf の design Skill では、決定を分けたファイルの形が次の 3 点に決まっています。（#1861）
  - ファイルの名前
  - `## 決定の記録` の節
  - `### 決定 N` の見出し
```

この文書は、その形に**なぜしたか**（背景・決定と理由・常に成り立つ条件・テスト観点）を残す。
**手順・引数・結果 JSON の読み方の正は Skill とスクリプトにある。**

| 何を読むか | 正本 |
| --- | --- |
| 変更点の組み方・組み直し・置き換える箇条・公開が止まったとき | [`release` の `references/release-steps.md`](../../plugins/ndf/skills/release/references/release-steps.md) の「版上げの PR の変更点」 |
| リリースの手順と変更点の扱い | [`release` の SKILL.md](../../plugins/ndf/skills/release/SKILL.md) |
| PR 本文の `## 利用者向けの変化` の書き方 | [`pr` の SKILL.md](../../plugins/ndf/skills/pr/SKILL.md) |
| 版数を持つ箇所と、README が版ごとの更新のセクションを持たない決まり | [docs/versioning-and-distribution.md](../versioning-and-distribution.md) |
| 移行の手順の写し | [ndf-release-other-plugin-levels-and-migration.md](ndf-release-other-plugin-levels-and-migration.md) |

## 用語

「更新情報のセクション」「変更点」「子の箇条」の定義は用語集（[docs/glossary.md](../glossary.md)）が正である。この文書の
「版ごとの更新のセクション」は、README が持つことを禁じる `## v<版> へ更新するとき` の見出しから次の `## ` までを指す。

## 背景

10 系の `release-steps.py notes` は PR 本文の「利用者向けの変化」の箇条をすべて README の版ごとの更新のセクションへ写していた。10.17.68 では
`plugins/ndf/README.md` が 500 行の上限を超え、開発版と本番の両方で `sync` が落ちて、`fix` の worker（LLM。各約 $0.25）が README を
縮めた。縮め方は 2 回で違った（項目の併合と、1 項目 1 行の分割の取り消し）。更新のセクションの外が 478 行で、使えるのは 21 行だけだった。

2 回目の失敗（506 行）は、PR #1861 の本文の字下げした子の箇条を独立した項目として読み、2 つの PR の番号の印を
付けて 3 行に分けたことによる。割れたのはスプリント PR の本文を組む時点で、README を書かなくても
当時の変更履歴とスプリント PR の本文で同じ割れ方が起きる。

版ごとの更新のセクションは 11 本の README に 12 個あり（mcp-playwright は 2 個）、ndf のほかは手書きだった。版上げが見出しの版数だけを
書き換えるため、本文が前の版の説明のまま残りうる。

利用者の指示（設計承認ゲート）: README は現行版の情報だけを持ち、更新情報は別の保存先を参照する。

その保存先は当時の変更履歴のファイルだった。このファイルはリリースのたびに膨らみ、版上げのたびに本文を組み直す作業が要ったため、
持つのをやめて GitHub Release に改めた（#4882）。

## 決定と理由

| # | 決定 | 理由 | 採らなかった案 |
| ---: | --- | --- | --- |
| 1 | README に版ごとの更新のセクションを置かず、リリースの手順は README に更新情報を書かない | README の行数をリリースする変更の量から切り離せる。同じ箇条を 2 か所へ書かないため、片方を直して食い違う経路も無くなる | 更新のセクションを残し、案内と移行の手順の件数だけを毎版書き直す（見出しが版を名乗る限り毎版 README に触れ続ける）。行数の予算の中で箇条を載せ、載らない分を案内 1 行に置き換える（上限の宣言・順序・止まる経路が要り、二重に残る） |
| 2 | README には版を名乗らない固定の `## 更新情報` のセクションを 1 つ置き、GitHub Releases の一覧の URL を指す | 版数を持たないため、版を上げても誰も書き換えない。URL は README の本文が持つため、スクリプトの既定にほかのプロジェクトの値が入らない | 案内を置かない（読み手が在りかを知る手がかりが無くなる） |
| 3 | `check-doc-staleness.py` は版ごとの更新のセクションがあれば落とし、全 plugin の README を見る | 人の手で書き足されたセクションは版を上げても古いまま残る。それを CI で止める | チェックを置かない（「README は現行版だけ」が崩れても気づけない） |
| 4 | 子の箇条は親の項目の中に Markdown の入れ子のまま残し、`（#番号）` は親の 1 行目にだけ付ける | 書き手が付けた構造をそのまま読み手へ渡せる。本文から読み直しても同じ形に戻る | 子の箇条を親の 1 行へつなぐ（区切りの語を選ぶ規則が要り、親の文末の句点と組み合わせると文が崩れる） |

## 仕様

### 常に成り立つ条件

| # | 条件 | 破れたときの扱い |
| --- | --- | --- |
| I1 | 変更点の組み立てと公開は plugin の README に更新情報を書かない | テストが落とす |
| I2 | plugin の README（`plugins/*/README.md`・`plugins/mcp/*/README.md`）に `## v<版> へ更新するとき` の見出しが無い | `check-doc-staleness.py` が非 0 で落とす（`validate-runtime-plugins.sh` から走る） |
| I3 | 字下げした子の箇条は親の項目の中に残り、独立した項目にならない。`（#番号）` は親の 1 行目にだけ付く | テストが落とす |

`check-doc-staleness.py` は ai-plugins の中のチェックで、NDF を使うほかのプロジェクトの README は見ない。

### 更新情報のセクションの形

```markdown
## 更新情報

バージョンごとの変更と移行の手順は [GitHub Releases の一覧](https://github.com/devbasex/ai-plugins/releases) の `ndf v<バージョン>` にあります。
```

`ndf v<バージョン>` の `ndf` は plugin の名前（`playwright-kit`・`mcp-serena` など）に置き換える。版数は書かない。1 本の README に
1 つだけ置く（`plugins/ndf/`・`plugins/playwright-kit/`・`plugins/mcp/` の 10 本の計 12 本）。

## 運用

### 既知の限界

| 項目 | 内容 |
| --- | --- |
| Release の無い版 | 変更履歴のファイルを持っていた版のうち一部は GitHub Release を持たない。その版の変化は、削除の前のファイルを持つタグと git の履歴にだけ残る |
| 過去のスプリント PR | PR #1863 の本文の割れた子の箇条（3 行）は過去の記録として残す |
| ほかのプロジェクトの README | 版ごとの更新のセクションがあっても、リリースの手順は書き換えない。外すかはそのプロジェクトが決める |

## テスト観点

変更点の組み方は [`test_release_notes.py`](../../plugins/ndf/tests/domains/release/test_release_notes.py)、見出しのチェックは
[`scripts/tests/test_doc_staleness.py`](../../scripts/tests/test_doc_staleness.py) にある。入力は実物の PR 本文の形（子の箇条・移行の手順あり）から作る。

| 観点 | 満たすこと |
| --- | --- |
| 子の箇条（I3） | PR #1861 の形で項目が 1 件、子の箇条が字下げした行として残り、`（#番号）` が 1 行目にだけ付くこと |
| 見出しのチェック（I2） | ndf・playwright-kit・MCP プラグインのいずれかの README に見出しがあると非 0、無ければ見出しを理由に落ちないこと |
| 手動 | 12 本の README に `## 更新情報` のセクションが 1 つあり、`check-doc-staleness.py --root .` と `check-markdown-links.py --root .` が exit 0 であること |

## 関連リンク

- [`domains/release/notes_decide.py`](../../plugins/ndf/src/ndf/domains/release/notes_decide.py) / [`scripts/check-doc-staleness.py`](../../scripts/check-doc-staleness.py)
- [ndf-release-other-plugin-levels-and-migration.md](ndf-release-other-plugin-levels-and-migration.md)（移行の手順）
- [docs/versioning-and-distribution.md](../versioning-and-distribution.md)（版数を持つ箇所）
- 課題 [#1867](https://github.com/devbasex/ai-plugins/issues/1867)・[#4882](https://github.com/devbasex/ai-plugins/issues/4882)・子の箇条が割れた PR [#1861](https://github.com/devbasex/ai-plugins/pull/1861) / [#1863](https://github.com/devbasex/ai-plugins/pull/1863)
