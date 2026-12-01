# 触るシンボルで重なりを決め、単位の衝突は AI が解く手順へ進める

## 概要

**設計の結果と単位のファイルの触るファイルには、`<パス>::<名前>` で関数・クラスの名前を書ける。** 同じファイルでも名前が交わらない 2 つの単位は、依存が要らず並列に流れる。並んだ単位がスプリントブランチと衝突したら、止めずに AI が衝突を解く手順へ進む（ https://github.com/devbasex/ai-plugins/issues/2037 ）。

例: 単位 u1 の `files` が `a.py::f`、u2 が `a.py::g` なら、2 つを同時に始める。u2 を後でマージするときに衝突すれば、u2 の作業場所で `base-sync` と `fix-base` を流し、解けたら u2 を始め直す。

レーンの間の重なりはファイル単位で、名前を使わない（[ndf-parallel-touches-observation.md](ndf-parallel-touches-observation.md)）。

### 構成要素と責務

| 要素 | 責務 |
| --- | --- |
| [`core/plan/queue_decide.py`](../../plugins/ndf/src/ndf/core/plan/queue_decide.py) | 値をパスと名前に分け、2 つの値の重なりを決める唯一の関数（`shared_hits`） |
| [`core/plan/units_decide.py`](../../plugins/ndf/src/ndf/core/plan/units_decide.py) の規則 U4・[`units_files.py`](../../plugins/ndf/src/ndf/core/plan/units_files.py) の「並列と直列」の表 | 同じ関数で単位の重なりを決める |
| [`core/plan/review_units_decide.py`](../../plugins/ndf/src/ndf/core/plan/review_units_decide.py) の `Unit` | 単位の触る範囲 `touches`（担当タスクの `files` の和）を持ち、`units.json` に保存する |
| [`progress/units_invoke.py`](../../plugins/ndf/src/ndf/progress/units_invoke.py) | 単位の `touches` を実装のプランへ渡し、衝突を解く手順へ回す |
| [`progress/units_conflict.py`](../../plugins/ndf/src/ndf/progress/units_conflict.py)・[`unit-base-sync.json`](../../plugins/ndf/contracts/templates/unit-base-sync.json) | 単位の作業場所で衝突を解く手順と、マージの記録 |
| [`progress/units_read.py`](../../plugins/ndf/src/ndf/progress/units_read.py) | 実装計画と `units.json` を読む |
| [`core/route/__init__.py`](../../plugins/ndf/src/ndf/core/route/__init__.py)・[`impl.json`](../../plugins/ndf/contracts/templates/impl.json) | 差し込み `touches`。空なら実装のプランはキー `touches` を持たない |

## 用語

触るファイル・触るシンボルの定義は用語集（[docs/glossary.md](../glossary.md)）の「NDF の設計（`ndf-design`）」にある。

## 背景

自動で組む実装のプランには `touches` が無く、すべてのプランと重なる扱いで直列になった。単位の判定もファイルの文字列の一致だけを見たので、同じファイルの別の関数を変える単位には依存が要った。

## コンテキスト

| コンテキスト | この仕様で受け持つもの |
| --- | --- |
| `ndf-design` | 触るファイルのセルの書き方 |
| `ndf-supervise` | 単位のファイルの `files`・プランの `touches`・重なりの判定 |

## 対象範囲

- 工程「実装」を単位ごとに流す経路（`ndf progress units run`）と、プランのキュー（`ndf plan queue`・`ndf plan check`）
- 単位のファイルの `files` と、プランの `touches` の形は文字列の並びのまま変えない。値の中の `::` の読み方を足した

## 仕様

### 集約

| 集約 | 書き換えてよいもの | 持つ値 |
| --- | --- | --- |
| 単位のファイル | 工程「設計」「計画」の担当 | タスクの `files` |
| プラン | 単位を流す処理と、手で組む `ndf route` | `touches`（形は `files` と同じ） |

### 常に成り立つ条件

**I5: 2 つの値の並びの重なりは `queue_decide.shared_hits` だけで決める。** プランのキュー・単位の規則 U4・「並列と直列」の表が同じ関数を使う。

| 2 つの値 | 重なるか |
| --- | --- |
| `a.py` と `./a.py` | 重なる（パスをそろえて比べる） |
| `a.py` と `a.py::f` | 重なる（名前の無い値はファイル全体） |
| `a.py::f` と `a.py::g` | 重ならない |
| `a.py::C` と `a.py::C.m` | 重なる（一方が他方の `<名前>.` で始まる） |
| `/` で終わる値 | 重なりに数えない |
| `touches` の無いプラン | すべてのプランと重なる |

関数の交わりは書いた名前だけで決める。差分の行や構文解析では確かめない。単位の依存は実装の前に決まり、構文解析は言語ごとの解析器が要るためである。名前の外を変えて同じ箇所がぶつかれば、base-sync で直す。

### 書き方

触るファイルのセルは、`` `<パス>` ``（ファイル全体）か `` `<パス>::<名前>` ``（関数・クラス・`<クラス>.<メソッド>`）を、1 つの名前につき 1 つのバッククォートで書く。区切りは pytest のノード ID と同じである。書き方の手順は `design` の [design-template.md](../../plugins/ndf/skills/design/references/design-template.md) と `implementation-plan` の [SKILL.md](../../plugins/ndf/skills/implementation-plan/SKILL.md) が持つ。単位のファイルの `files` は、設計の結果の名前を写す。

ファイルの存在を見る側（材料の収集）は `::` より前だけを使う。

### 実装のプランの `touches`

| 単位 | プランの `touches` |
| --- | --- |
| 単位のファイルの単位で、`files` がある | 担当タスクの `files` の和 |
| `files` がすべて空、実装計画を省いた課題の補った単位、実装計画の表から読んだ並び | キーを持たない（直列） |
| 手で組むプラン | `--add touches=` の値。渡さないか空の文字列だけならキーを持たない |

組む時点で「設計の結果」を読んで補うことはしない。同じ課題を分けた単位がすべて同じ和を持って直列になるためである。

### 単位の衝突

次の 2 つの場合に、止めずに先へ進む。

| 場合 | 扱い |
| --- | --- |
| 単位を始める時のスプリントブランチのマージが衝突した | マージを取り消し、単位の作業場所で `unit-base-sync`（`base-sync`・`fix-base`。push しない）を流す。解けたら単位を始め直す |
| 単位の PR のマージが `base_conflict` か `behind` で断られ、単位の HEAD がスプリントブランチの HEAD を含まない | 単位を始め直す。始め直した単位が上の行を通る |

解けた判定は、結果が `ok` で、`MERGE_HEAD` が無く、HEAD がマージする対象を含むことである。解けなければ、解きかけのマージを残して停止の種類（`base_conflict`・`usage_limit` など）のまま止まる。

### 中断した解消の続き

NDF が始めたマージは、単位の保存先の `sprint-merge.json`（`head` と、解けずに止まった後の `state`）に記録する。打ち直しで次がすべて当たれば、`base-sync` を外して `fix-base` だけを流す。

- 記録と進行中のマージがあり、HEAD が記録のままである
- `MERGE_HEAD` がスプリントブランチの祖先である
- 変更しているパスが、マージの両側のどちらかが変えたファイルに収まる
- `state` を記録していれば、今の作業場所の状態（index と、変更しているファイルの内容のハッシュ）がそれと同じである

当たらないマージと作業場所の変更は、`precondition` で止めて触れない。`state` を記録できなかった中断では、利用者の手直しと AI の途中の内容を区別できないので、解く前に変更しているファイルを保存先の `before/` へ写して知らせる。

解いた内容を捨てて取り消さないのは、同じ起動をもう一度払うことになり、中断の後の手直しも戻せなくなるためである。

## データ・設定

| 保存先 | 項目 |
| --- | --- |
| `units.json` | 単位の `touches` |
| 単位の保存先の `sprint-merge.json` | `head`・`state` |
| 単位の保存先の `base-sync/<番号>/` | 解く手順の実行の記録と `before/` |

## エラー処理

| 起きたこと | 扱い |
| --- | --- |
| `fix-base` で解けない | `base_conflict`。マージを残して利用者へ戻す |
| 解けたと返ったがマージのコミットになっていない | `base_conflict`。始め直さない |
| 作業場所に未コミットの変更・記録の無い進行中のマージ | `precondition`。触れない |
| 解く前の変更を写せない | `precondition`。解かない |

## 運用

| # | 決定 | 理由 |
| --- | --- | --- |
| 8 | 関数の交わりは設計に書いた名前で決める | 依存とキューの組は実装の前に決まる |
| 9 | 名前は触るファイルのセルに `<パス>::<名前>` で書く | 表の列を足すと、4 列の見出しを読む読み手と文書をすべて書き換える |
| 10 | 実装のプランの `touches` は単位のファイルの `files` にする | 承認する人が分け方と一緒に見た値を、U4・並列の表・キューが共有する |
| 11 | 規則 U4 をキューと同じ判定にし、衝突した単位は AI が解く手順へ進める | 工程「実装」は単位の `after` で流れる。同じファイルの末尾に別の関数を足すだけでも衝突する |

代償は次のとおりである。

- AI がマージのどちらの側も変えていないファイルまで直している途中で中断すると、打ち直しは未コミットの変更として止まる
- 状態を記録できなかった中断の後の手直しは AI が引き継ぐ。元の内容は `before/` から戻せる
- 同じファイルを触る 2 本が並ぶと、後の単位はスプリントブランチを取り込んでテストとレビューを通し直す

## テスト観点

- I5 の表の各組が、プランのキューと U4 で同じ結果になること
- 単位のプランの `touches` が担当タスクの `files` の和で、打ち直しでも同じになること。`files` の無い単位はキーを持たないこと
- 衝突する単位で解く手順が流れ、解けたら始め直してマージまで進むこと。解けなければマージを残して止まり、push しないこと
- 中断した解消が打ち直しで続くこと。記録の無いマージと、手を加えた作業場所は止めて触れないこと
- 利用上限の停止で、停止の種類とマージが残ること

テストは `plugins/ndf/tests/core/plan/` の `test_queue.py`・`test_units_decide.py`・`test_units_files.py`、`plugins/ndf/tests/progress/` の `test_units_invoke.py`・`test_units_conflict.py`・`test_units_run.py`・`test_units_unit_file.py`、`plugins/ndf/tests/route/test_templates.py` にある。

## 関連リンク

- [ndf-implement-stage-review-units.md](ndf-implement-stage-review-units.md) — 単位ごとに流す工程「実装」
- [ndf-review-units-file-and-design-gate.md](ndf-review-units-file-and-design-gate.md) — 単位のファイルと規則 U4
- [ndf-parallel-touches-observation.md](ndf-parallel-touches-observation.md) — レーンの間の重なり
