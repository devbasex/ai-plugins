# 開発計画: スプリント実行計画と並列開発計画を同じ JSON の形で書き、耐久ワークフローが両方から組む（#4550）

これまで、2 つの開発計画は `実行計画` と `並列の計画` という用途の読み取りにくい名前で、形も Markdown の表と JSON に分かれ、耐久ワークフローは `並列の計画` だけを読んでいた。この設計では、名前を「スプリント実行計画」と「並列開発計画」に改め、スプリント実行計画も並列開発計画と同じく、スキーマで検査する JSON にする。`ndf lanes init`・`start` に 2 つの計画を渡すと、作業をレーンの行（レーンが順に流す単位）へ展開して依存とともにステートマシンへ書き、耐久ワークフローがその依存に沿って行を起動するようにする。採らなかった案は「決定の記録」に、調べた製品と標準は末尾の「外部の調査」にある。

省いた文書: スプリント実行計画（課題 1・作業 1）
省いた文書: 並列開発計画（レーン 1）

## 今の姿

何が起きたか・目的・受け入れ条件は要求仕様（[issue-4550-requirements.md](./issue-4550-requirements.md)、正は #4550 の本文）にある。この文書は「どう解くか」と「なぜその解き方か」だけを書く。

```mermaid
graph TD
    C[conductor] -->|書く・工程ごとに読む| EP[実行計画<br/>Markdown の表]
    C -->|書く| PP[並列の計画<br/>JSON]
    EP -.->|表を読んで手で起動| SP[スプリント]
    PP --> INIT[ndf lanes init / start]
    INIT --> SM[計画とレーンの<br/>ステートマシン]
    SM --> WF[耐久ワークフロー]
    WF -->|行を起動| LC[レーンの conductor]
    LC --> SP
```

変更の位置は、図の左の点線（conductor が表を読んで手で起動する経路）と、`ndf lanes init`・`start` が読む入力である。設計に要る今の構造は次のとおりである。

**`実行計画` はコードから読まれていなかった。** メインディレクトリの `issues/execution-plan-<キー>.md` に置く Markdown の表だった。行は、バンドルごとの設計の行と実装の行だった（[execution-plan.md](../plugins/ndf/skills/issue-plan-strategy/references/execution-plan.md)）。conductor が工程の終わりごとに表を読み、依存の済んだ行を手で起動していた。

| 探した場所（2026-11-29） | 件数 | 確かめたコマンド |
| --- | ---: | --- |
| プラグインのコード（`plugins/ndf/src`）とコントラクト（`plugins/ndf/contracts`）に出てくる `execution-plan` と `実行計画` | 0 | `git grep -n "execution-plan\|実行計画" -- plugins/ndf/src plugins/ndf/contracts` |
| メインディレクトリの `issues/` に開いている `実行計画` のファイル | 0 | `ls /work/ai-plugins/issues \| grep execution-plan` |

**11 系のスプリントは、設計から実装の単位までを 1 本のステートマシンで流す。** スプリントは `ndf progress new <名前> --issues <課題>...` で作る。設計の工程で課題ごとの設計文書を書き、実装の工程で実装計画のレビューの単位ごとに PR を出す（`plugins/ndf/src/ndf/progress/units_invoke.py`）。`実行計画` の設計の行と実装の行は、このステートマシンの中の工程に当たる。

**`並列の計画` は JSON で、スキーマ `plugins/ndf/contracts/workflow/parallel-plan.schema.json` が形を決める。** `ndf lanes init` が検査を通す。通れば、計画のステートマシンとレーンごとのステートマシンを作る（`plugins/ndf/src/ndf/progress/plan/__init__.py` の `create_plan`）。

- レーンの行は、スプリント 1 つ（`{"kind": "sprint", "issues": [...]}`）か開発ループである
- レーンの中の行は、上から順に 1 つずつ流れる
- 依存は、レーンの単位の `after`（`<レーン>` か `<レーン>/<行>`）だけが持つ

**耐久ワークフロー（`plugins/ndf/src/ndf/progress/plan/run.py` の `lanes_workflow`）は、ステートマシンだけを読む。** `plan.json` は入力で、起動の後は読まない。起動する行は、計画の決まり（`plugins/ndf/src/ndf/progress/lane/rules.py`）の `next_row` が決める。返すのは「依存の済んだ最初の未着手の行」である。`wakeable_lanes`・`lane_state`・`ndf lanes row start` の確かめも同じ関数（`next_row`）を呼ぶ。

計画の決まりは次の 6 つである。

| 決まり | 番号 |
| --- | --- |
| レーン名の重なり | — |
| after の先と輪 | I21 |
| 同じリポジトリのレーンの間の課題の重なり | I19 |
| 同時に動き得る行の触る場所の重なり | I13 |
| 行の位置 | I12a |
| 別のレーンの after が指す行 | I18 |

## 文脈と制約

- 受け入れ条件は元の指示の 3 点（名前・形・耐久ワークフローが両方から組む）だけである
- まだ main に無い設計を前提にしない（計画を工程ごとに分けて待たせる仕組み https://github.com/devbasex/ai-plugins/issues/4050 ）
- レーンが流す作業の呼び方を変えない（ https://github.com/devbasex/ai-plugins/issues/4250 ）
- 耐久ワークフローがファイルでなくステートマシンだけを読む形は変えない。ファイルを直すと再生の結果が変わり、落ちた後の続きが記録と食い違うためである
- 計画のファイルは入力で、コミットしない（今の `並列の計画` と同じ）
- 普及のフェーズまで後方互換は求めない（MVV Value 4）。一方で、動いている計画の進行と人の回答は失わない（MVV Value 3）
- `.md` の文言を照合するテストは書かない（`AGENTS.md`）。名前が揃ったことはコマンドで確かめる
- 新しい名前と廃止する名前は、この設計の変更の中で用語集（`docs/glossary/glossary.json`）へ反映した。旧い名前は、新しい項目の「廃止した語」に載せた

## 解き方の全体像

```mermaid
graph TD
    C[conductor] -->|書く| SPJ[スプリント実行計画<br/>JSON]
    C -->|書く| PPJ[並列開発計画<br/>JSON]
    SPJ --> INIT[ndf lanes init / start]
    PPJ --> INIT
    INIT -->|作業を行に展開| SM[計画とレーンの<br/>ステートマシン]
    SM --> WF[耐久ワークフロー]
    WF -->|依存の済んだ行を起動| LC[レーンの conductor]
    LC --> SP[スプリント]
```

この設計では、次のようにする。

- 2 つの計画を「スプリント実行計画」と「並列開発計画」と呼び、どちらもスキーマで検査する JSON にする。共通の項目（名前・触る場所・依存）は 1 つのスキーマの定義を参照し、書き方が同じになる
- スプリント実行計画には作業（計画の作業）を並べる。作業 1 つは課題のまとまり 1 つを流すスプリント 1 つに当たり、課題・触る場所・依存を持つ
- `ndf lanes init`・`start` は 2 つの計画を受け取る。レーンがスプリント実行計画を指していれば、そのレーンの行を作業から作る。作業の依存は行の依存としてレーンのステートマシンに残る。スプリント実行計画だけを渡したときは、レーン 1 つの計画を作る
- 耐久ワークフローは、レーンの依存と行の依存がどちらも済んだ行だけを起動する。`ndf lanes status` は行ごとに作業の名前と依存を出す
- conductor が表を読んで手で起動する手順と、閉じるときに PR へ投稿する手順は無くなる

## ドメインモデル

### コンテキスト

| コンテキスト | 何の語が 1 つの意味に決まるか |
| --- | --- |
| NDF の並列開発計画（`ndf-parallel`） | 開発計画・スプリント実行計画・並列開発計画・計画の作業・レーン・行の依存 |

スプリントの進行（`ndf progress`）は変えない。行から起動されたスプリントは、今どおり課題の並びとモードだけを受け取る。

### 集約

| 集約 | オーナー（書き換えてよいもの） | 根 | エンティティ | 値オブジェクト |
| --- | --- | --- | --- | --- |
| 計画 | オーガナイザー（作成・レーンをまたぐ変更）と耐久ワークフロー（完了） | 計画のステートマシン | レーンの宣言（`lane_added`） | レーンの目標・指したスプリント実行計画の名前 |
| レーン | オーガナイザー（作成）とレーンの conductor（行の変更） | レーンのステートマシン | 行（`row_added`） | 作業の名前・行の依存 |

2 つの計画のファイルは集約ではなく、作成の時点で 1 度だけ読む入力である。読んだ後の事実はステートマシンの事象だけが持つ。

### 不変条件

| # | 集約 | 条件 | 破れたときの扱い |
| --- | --- | --- | --- |
| I31 | 計画 | 1 つのスプリント実行計画の中で、作業の名前は重ならない | `init` は何も作らずに断り、重なる名前を返す |
| I32 | 計画 | 作業の依存は同じスプリント実行計画の作業だけを指し、輪にならない | 同上。指す先の無い依存と輪を返す |
| I33 | 計画 | 1 つの課題は、1 つのスプリント実行計画の 2 つの作業に入らない | 同上。重なる課題を返す。レーンをまたぐ重なりは今の I19 が断る |
| I34 | 計画 | 次の 3 つを満たす。(1) レーンが指すスプリント実行計画は渡されている。(2) 1 つのスプリント実行計画を指すレーンは 1 つだけである。(3) 渡したスプリント実行計画は、どれかのレーンが指す | 同上。足りない計画・2 つのレーンが指す計画・どのレーンも指さない計画を返す |
| I35 | レーン | 作業から作った行は、依存の先の行より後ろに並ぶ（同じ順位はファイルの並びのまま） | 展開が位相順に並べるので、作成の時点では破れない |
| I36 | レーン | 行の依存の先の行がすべて終わる（完了か中止）まで、その行を起動しない | `next_row` が依存の待ちとして返し、耐久ワークフローも `ndf lanes row start` も起動しない |
| I37 | レーン | ほかの行の依存が指す行は、消せず、指す行より後ろへも回せない | 今の I18 と同じに、`row cancel`・`row move`・`move` を断る |

### ドメインイベント

| # | イベント | 発生元 | 受け手 |
| --- | --- | --- | --- |
| E1 | conductor がスプリント実行計画を書いた | conductor | `ndf lanes init`・`start` |
| E2 | conductor が並列開発計画を書いた | conductor | `ndf lanes init`・`start` |
| E3 | 2 つの計画を読んだ（検査を通った） | `ndf lanes init`・`start` | 計画のステートマシン（`created`・`lane_added`） |
| E4 | ワークフローを組んだ（行と行の依存を書いた） | `ndf lanes init`・`start`・`lane add` | レーンのステートマシン（`row_added`）と、それを読む耐久ワークフロー |

E3 で片方の計画が無いときの扱いは決定 6、E4 で 2 つの計画が食い違うときの扱いは決定 7 にある。

## 構成要素

| 要素 | 責務 |
| --- | --- |
| スプリント実行計画のスキーマ（`plugins/ndf/contracts/workflow/sprint-plan.schema.json`、新設） | スプリント実行計画の形を決める。名前・触る場所・依存の定義は並列開発計画のスキーマの定義を参照する |
| 並列開発計画のスキーマ（`parallel-plan.schema.json`） | レーンの最初の入力に、スプリント実行計画の名前を指す書き方を足す。共通の定義を持つ |
| 計画の作成（`plugins/ndf/src/ndf/progress/plan/__init__.py`） | 2 つの計画を読み、I31〜I34 を検査し、作業を位相順の行に展開して計画とレーンのステートマシンを作る。スプリント実行計画だけのときはレーン 1 つの計画にする |
| `ndf lanes` の引数（`plugins/ndf/src/ndf/progress/plan/cli.py`） | `init`・`start`・`lane add` が、続けてスプリント実行計画のファイルを受け取る |
| レーンの型と畳み込み（`lane/types.py`・`lane/fold.py`・`lane/__init__.py`） | 行に作業の名前と行の依存を、レーンの宣言に目標と指したスプリント実行計画の名前を持たせる。欄の無い古い事象は空として読む |
| 計画の決まり（`lane/rules.py`） | `next_row` が行の依存を待ちに含める（I36）。行の依存を前後の鎖と after の先の検査と I18 の対象に入れる（I37） |
| 状態の出力（`plan/__init__.py` の `status_of`） | 行ごとに作業の名前と行の依存を、レーンごとに目標を出す |
| 手順書（`issue-plan-strategy` ほか） | 2 つの計画の名前・書き方・始め方を新しい形にする |

耐久ワークフロー（`plan/run.py`・`plan/run_decide.py`）は変えない。起動する行は `wakeable_lanes` が `next_row` から決めるため、`next_row` が行の依存を待ちに含めれば、耐久ワークフローは行の依存に沿って起動する。

## データ構造

### スプリント実行計画（新設）

```json
{
  "version": 1,
  "name": "s2400",
  "goal": "レビューの範囲を課題のまとまりごとに絞れるようにする",
  "works": [
    {"name": "review-scope", "issues": [3004, 3001], "touches": ["plugins/ndf/skills/cross-review/"]},
    {"name": "issue-3010", "issues": [3010], "touches": ["docs/"], "after": ["review-scope"], "args": ["--mode", "light"]}
  ]
}
```

| 項目 | 必須 | 意味 |
| --- | --- | --- |
| `version` | 必須 | `1` |
| `name` | 必須 | スプリント実行計画の名前。並列開発計画のレーンが指す名前になる。形は計画名・レーン名と同じ（英小文字・数字・`-`） |
| `goal` | 必須 | このスプリント実行計画で達成する 1 つのことを 1 文で書く（今の `目標:` の行） |
| `works` | 必須（1 件以上） | 作業の並び |
| `works[].name` | 必須 | 作業の名前（形は同じ）。代表の課題で `issue-<番号>` としてもよい |
| `works[].issues` | 必須（1 件以上） | 課題のまとまり。先頭が代表の課題 |
| `works[].touches` | 必須 | 触る場所（パスか glob） |
| `works[].after` | 任意 | 先に終わる作業の名前 |
| `works[].args` | 任意 | スプリントを作るときの引数（`--mode` など。今の行の `args` と同じ） |

### 並列開発計画（変える箇所）

レーンの最初の入力に `sprint_plan`（スプリント実行計画の名前）を足し、`input`・`rows`・`sprint_plan` のどれか 1 つを書く。`sprint_plan` を書いたレーンは `touches` を書かず、作業の触る場所の和をレーンの触る場所にする。ほかの欄と `version`（1）は変えない。

```json
{"version": 1, "name": "p1", "rules": ["マージの衝突は base-sync で解く"],
 "lanes": [
  {"name": "lroot", "input": {"kind": "loop", "loop": "lroot"}, "touches": ["plugins/ndf/"]},
  {"name": "lfac", "sprint_plan": "s2400", "after": ["lroot"]}
 ]}
```

**共通の項目は 1 つの定義を参照する。** 名前（`$defs/name`）・触る場所（`$defs/touches`）・依存の名前の並びを並列開発計画のスキーマの `$defs` に置き、スプリント実行計画のスキーマは `$ref` で指す。依存の値は、どちらも同じ計画の中の兄弟（レーンか作業）の名前で、並列開発計画だけが今どおり `<レーン>/<行>` も許す。

### ステートマシンの事象（足す欄）

| 事象 | 足す欄 | 値 | 欄が無い古い事象 |
| --- | --- | --- | --- |
| `lane_added` | `sprint_plan`・`goal` | 指したスプリント実行計画の名前と目標 | 無いものとして読む |
| `row_added` | `work`・`after` | 作業の名前と、行の依存（`<レーン>/<行>` の並び。作業の依存を展開の時点で行のキーへ置き換えた値） | 作業の名前なし・依存なしとして読む |

行の入力（`input`）の形は変えない。作業から作った行の入力は今の 1 スプリントの行と同じ `{"kind": "sprint", "issues": [...], "args": [...]}` である。ステートマシンの形の番号（`store_format` など）は上げない。欄は足すだけで、動いている計画は今の版のまま流れる。

## 入出力のコントラクト

| コマンド | 変える前 | 変えた後 |
| --- | --- | --- |
| `ndf lanes init` | `<plan.json>` | `<計画のファイル> [<スプリント実行計画のファイル>...]`。先頭が並列開発計画ならレーンが指すスプリント実行計画を続けて渡す。先頭がスプリント実行計画で続けて何も渡さなければ、レーン 1 つの計画を作る（計画名とレーン名はスプリント実行計画の名前） |
| `ndf lanes start` | `<plan.json>` | `init` と同じ引数。ステートマシンが既にあれば、今どおり読むだけで、続けて渡したファイルは読まない |
| `ndf lanes lane add` | `<計画> <lane.json> [--request]` | `<計画> <lane.json> [<スプリント実行計画のファイル>] [--request]`。`sprint_plan` を書いたレーンは、指したスプリント実行計画を渡す |
| `ndf lanes status` | レーンと行 | 行に `work`（作業の名前）と `after`（行の依存）を、レーンに `goal` を足す。待っている行の `waiting_after` には行の依存も入る |

ファイルの種類は最上位の欄で決める（`lanes` があれば並列開発計画、`works` があればスプリント実行計画）。どちらのスキーマにも通らなければ、今どおり `PlanInputError` で「形が違う」と断る。検査の決まりに反するものがあれば、今どおりステートマシンを 1 つも作らず、結果 JSON の `summary` に当たった決まりを並べる。

## 処理の流れ

```mermaid
sequenceDiagram
    participant C as conductor
    participant I as ndf lanes init / start
    participant S as ステートマシン
    participant W as 耐久ワークフロー
    C->>I: 並列開発計画とスプリント実行計画
    I->>I: スキーマ・I31〜I34 を検査
    I->>S: 計画・レーン・行（作業の名前と行の依存）を書く
    I->>S: 計画の決まり（I13・I19・I21）を検査
    W->>S: 読み直す
    S-->>W: 依存の済んだ行（next_row）
    W->>C: 行を起動（レーンの conductor）
```

作業の展開は `graphlib.TopologicalSorter` で位相順に並べる（同じ順位はファイルの並び）。行のキーは今どおり `r<番号>` で、作業の依存は展開の時点で `<レーン>/r<番号>` に置き換える。

## 決定の記録

### 決定 1: 名前から用途が分かるよう、2 つの計画を「スプリント実行計画」と「並列開発計画」と呼ぶ

- **質問**: `実行計画` と `並列の計画` をどの名前に改めるか
- **選んだ案**: 「スプリント実行計画」（スプリントをどの順で流すかの計画）と「並列開発計画」（レーンを同時に進める計画）にする。2 つの総称の「開発計画」は残す
- 採らなかった案: 「スプリント計画」（Scrum のスプリントプランニングと語が重なり、計画を立てる会議に読める）
- 採らなかった案: 「レーン計画」（レーンは NDF の中の語で、同時に進める開発の計画だと名前から読めない）
- **代償**: 手順書・確定仕様・用語集を中心に約 100 ファイルの名前を直す。同じファイルを触る別のブランチと衝突しやすい
- 根拠: Value 14「語は業界に流通している語で 1 語 1 意味にそろい」（MVV バージョン 11）

### 決定 2: 2 つの計画の形を揃えるため、スプリント実行計画もスキーマで検査する JSON にし、共通の項目の定義を 1 か所に置く

- **質問**: 揃える形を JSON と Markdown のどちらにし、どの項目を同じ書き方にするか
- **選んだ案**: スプリント実行計画を JSON にし、スキーマ `sprint-plan.schema.json` で検査する。名前・触る場所・依存の定義は並列開発計画のスキーマの `$defs` に置き、両方のスキーマが参照する
- 採らなかった案: 両方を Markdown にする（耐久ワークフローが組むには機械が読める形が要り、表の解析は JSON の検証より誤りが多い。`並列の計画` を JSON にした理由と同じ。確定仕様 `ndf-parallel-organizer.md` の決定の表）
- 採らなかった案: YAML にする（このリポジトリの契約はすべて JSON と JSON Schema で、YAML の読み込みの依存が増える）
- **代償**: 表のように一目で読めなくなる。読むときは `ndf lanes status` の出力を使う
- 作り方: 標準に倣う
- 比べた候補: STD1 / LIB2
- 根拠: Value 11「同じ規則・定数・処理は 1 か所にまとまり」・Value 3（MVV バージョン 11）。STD1

### 決定 3: 耐久ワークフローが起動できる単位に合わせるため、作業をスプリント 1 つ（課題のまとまり 1 つ）にする

- **質問**: スプリント実行計画の作業を、今の行と同じ「バンドルの設計か実装」にするか、スプリント 1 つにするか
- **選んだ案**: 作業 1 つを、課題のまとまり 1 つを流すスプリント 1 つにする。設計から実装の単位までは、今どおりスプリントのステートマシンが流す
- 採らなかった案: 作業を設計と実装に分ける（11 系のスプリントは設計から実装の単位までを 1 本で流すため、分けるには作業ごとの新しいステートマシンと起動の形が要る。元の指示の 3 点を超える仕組みになる）
- **代償**: 「B の設計は A の設計が収束したら始める」粒度の依存は書けない。作業の依存は「先の作業のスプリントが終わった後」だけになる
- 根拠: Value 9「まだ要らない仕組みは先回りして作らず」・Value 3（MVV バージョン 11）

### 決定 4: 2 つの計画をつなぐため、並列開発計画のレーンがスプリント実行計画を名前で指し、作成の時点で行へ展開する

- **質問**: 2 つの計画をどうつなぎ、耐久ワークフローがいつ読むか
- **選んだ案**: レーンの `sprint_plan` にスプリント実行計画の名前を書き、`ndf lanes init`・`start` へ両方のファイルを渡す。作成の時点で作業を行へ展開してステートマシンに書き、耐久ワークフローはステートマシンを読む
- 採らなかった案: パスで指す（置く場所を解決する規則が増え、別の場所から打つと読めない）
- 採らなかった案: スプリント実行計画の側にレーンを書く（レーンの事実が 2 つの計画に分かれる）
- 採らなかった案: 耐久ワークフローが実行中にファイルを読む（ファイルを直すと再生の結果が変わり、落ちた後の続きが記録と食い違う）
- **代償**: 始めるときに 2 種類のファイルを渡す。作成の後にスプリント実行計画のファイルを直しても反映されない（直すときは今どおり `ndf lanes row add`・`move`・`set` を打つ）
- 根拠: Value 8「同じ事実を 2 か所に持たない」・Value 3「進行中の作業と人の回答は失われず」（MVV バージョン 11）

### 決定 5: 作業の依存をワークフローで守るため、行に依存を持たせ、起動の判定と I18 に入れる

- **質問**: 作業の依存を行の並びだけで表すか、行の依存として持つか
- **選んだ案**: `row_added` に行の依存（`<レーン>/<行>`）を持たせ、`next_row` の待ち（I36）・前後の鎖・after の先の検査・I18（I37）に入れる。書き方はレーンの `after` と同じにする
- 採らなかった案: 行の並びだけで表す（`row move`・`move` で並びを変えると依存が黙って崩れ、`ndf lanes status` に依存が出ない）
- **代償**: 行の事象に欄が 2 つ増え、決まりの判定が行の依存を読む
- 作り方: 自前で作る・標準に倣う
- 比べた候補: PRD1 / PRD2 / PRD3 / LIB1
- 根拠: Value 3「判断の要らない手順は仕組みが進める」（MVV バージョン 11）。PRD1

### 決定 6: 片方の計画だけのときも耐久ワークフローが組むよう、スプリント実行計画だけならレーン 1 つの計画を作る

- **質問**: 片方の計画を書かないとき、耐久ワークフローは何に基づいてワークフローを組むか
- **選んだ案**: スプリント実行計画だけを渡したら、そのスプリント実行計画を指すレーン 1 つの計画を作る（計画名とレーン名はスプリント実行計画の名前）。並列開発計画だけなら、今どおりレーンの `input`・`rows` から組む。どちらも書かない（作業 1 つ・レーン 1 つ）ときは、今どおり `ndf progress new` でスプリントを始める
- 採らなかった案: スプリント実行計画だけのときは conductor が順に起動する（要求の「なぜ困るか」の 3 点目が残る）
- 採らなかった案: 並列開発計画を必ず書かせる（レーン 1 つを包むだけのファイルを毎回書かせる）
- **代償**: 作業が 2 つ以上なら conductor はオーガナイザー（`--parallel`）として始めるため、tmux とリレーハブが要る
- 根拠: Value 3（MVV バージョン 11）

### 決定 7: 2 つの計画が食い違ったまま流さないため、作成の検査で断って何も作らない

- **質問**: 指したスプリント実行計画が無い・どのレーンも指さない・2 つのレーンが同じ計画を指す・課題が重なるときをどう扱うか
- **選んだ案**: I31〜I34 と今の I19 で断り、ステートマシンを 1 つも作らない。当たった決まりを `summary` に並べる
- 採らなかった案: 警告して進める（読んでいない計画で流れ、課題が漏れる）
- 採らなかった案: どのレーンも指さないスプリント実行計画を新しいレーンにする（触る場所の重なりを人が見ないまま並列に流す）
- **代償**: 食い違いを直してから打ち直す手間がかかる
- 根拠: Value 3（MVV バージョン 11）

### 決定 8: 動いている計画を止めないため、並列開発計画のスキーマは足すだけにし、バージョンを上げない

- **質問**: 今の形で書いた計画と、動いている計画のステートマシンをどう扱うか
- **選んだ案**: 並列開発計画のスキーマに `sprint_plan` を足すだけにして `version` を 1 のままにする。事象の欄も足すだけにし、欄の無い古い事象を空として読む。Markdown の `実行計画` は読む手段を持たない（開いているファイルは 0 件）
- 採らなかった案: `version` を 2 に上げて移行のコマンドを置く（変える欄が無く、移すものが無い）
- **代償**: 古い NDF が `sprint_plan` を持つ計画を読むと、「新しいバージョン」ではなく「形が違う」と断る
- 根拠: Value 4「普及のフェーズに入るまで、後方互換は求めない」・Value 3（MVV バージョン 11）

### 決定 9: 計画の記録を 1 か所にするため、閉じるときの投稿と見直しの表をやめ、ステートマシンに寄せる

- **質問**: `実行計画` の「見直し」の表と、閉じるときに最後の PR へ全文を投稿してファイルを消す手順を残すか
- **選んだ案**: やめる。見直しの理由は `ndf lanes row add`・`row move`・`row cancel`・`set`・`move` の `--reason` が事象に残す。進み具合は `ndf lanes status` が出す。「変更重複」の表も、レーンの中の行は 1 つずつ流れ、レーンの間は I13 が断るので置かない
- 採らなかった案: 投稿を残す（同じ事実を PR のコメントとステートマシンの 2 か所に持ち、並列開発計画には無い手順で形が揃わない）
- **代償**: 振り返りが読む先が PR のコメントから `ndf lanes status` へ変わる
- 根拠: Value 8「同じ事実を 2 か所に持たない」・Value 6（MVV バージョン 11）

### 決定 10: 名前を揃える範囲を、今の振る舞いを書く文書に限り、記録として残す文書は直さない

- **質問**: どの文書の名前を直すか
- **選んだ案**: 次の文書を直す。手順書のファイル `execution-plan.md` は中身を書き直すので `sprint-plan.md` へ改名する。確定仕様のファイル名は変えない
  - 手順書（`plugins/ndf/skills/`）
  - 確定仕様（`docs/specifications/`）。10 系の記録として残した確定仕様も、名前だけは直す
  - 用語集
  - 契約の説明とその生成文書
  - 利用者向けの文（`README.md`・`docs/ndf-parallel-model.md`・コードのメッセージとコメント）
- 採らなかった案: 10 系の記録の確定仕様は直さない（用語集から旧い名前の項目が無くなり、記録を読む人が引けなくなる。受け入れ条件 1 が確定仕様で揃うことを求める）
- 採らなかった案: `CHANGELOG.md` も直す（リリース済みの版の変更点を書き換える）
- **代償**: 記録の確定仕様の差分が増える。直さない文書には旧い名前が残る。直さない文書は `CHANGELOG.md`・`docs/archive/`・`docs/ndf-12-survey/`・`scripts/ndf-next-parity/` の記録・過去の会話を写したテストのデータである
- 根拠: Value 14・Value 11（MVV バージョン 11）

## 影響と危険

- **働く範囲**: NDF を導入したすべてのリポジトリ。2 つの計画の書き方と `ndf lanes` の引数が変わる
- **プロジェクトごとに違うもの**: 無い。計画の中身は計画のファイルが持ち、設定と引数は足さない
- **当たるモード**: 計画はモードの上の層で、どのモードのスプリントにも同じに効く。スプリントのモードは今どおり作業の `args` かスプリントの判定が決める
- **動いている計画**: 欄を足すだけで形の番号を上げないため、今の版で動いている計画（`.ndf/parallel/` の計画とその耐久ワークフロー）は今の版のまま流れる
- **同じファイルを触る別の変更**: 名前の変更は約 100 ファイルに及ぶ。マージの前にベースを取り込み、衝突した箇所は同じ置き換えを当て直す
- **廃止した語の検査**: 用語集で `実行計画` を廃止した語にしたため、今後の変更で書き足す文の「テスト実行計画」や SQL の実行計画も、用語チェックに当たる。説明のために書くときはインラインコードで囲む
- **この Issue の前の設計文書**: 前の設計の詳細設計書と実装計画は引き継がない。そのため、この設計の変更で消した（`issues/issue-4550-design-detail.md`・`issues/issue-4550-plan.md`）。詳細設計と実装計画は後の工程が書く

### 代表のリポジトリでの振る舞い

| 代表のリポジトリ | 設定の要点 | 直した後に起きること | この種類で扱えなくなること |
| --- | --- | --- | --- |
| Web サービス | 計画に関わる設定は無い。課題を複数のまとまりに分けて進める | スプリント実行計画を書くと、耐久ワークフローがまとまりごとのスプリントを依存の順に流す。設計・設計の検査・cross-review・MVV 判定はスプリントの中で今どおり動く | 無し |
| モバイルアプリ | 同上 | 同上 | 無し |
| 業務文書だけ | 同上。`documentation` モードのスプリントを含む | 同上。作業の `args` に `--mode documentation` を書けばそのモードで流れる | 無し |

### このリポジトリだけの事情

- 無し（2 つの計画の名前と形は NDF の製品の仕様で、ai-plugins の運用の値を足さない）

## 用語

| 用語 | 意味 | 用語集への反映 |
| --- | --- | --- |
| スプリント実行計画 | 課題のまとまりごとのスプリントを作業として並べ、作業ごとの課題・触る場所・依存を書く JSON の計画 | 意味の変更（旧い名前を「廃止した語」に載せる） |
| 並列開発計画 | 同時に進めるレーンの一覧と、レーンに共通の決まりを書く JSON の計画 | 意味の変更（旧い名前を「廃止した語」に載せる） |
| 計画の作業 | スプリント実行計画に並べる 1 件。課題のまとまり 1 つを流すスプリント 1 つで、耐久ワークフローがレーンの行として起動する | 意味の変更 |
| 行の依存 | レーンの行が持つ、先に終わる行の並び（`<レーン>/<行>`）。作業の依存を展開した値 | 追加 |

## テスト設計

| 受け入れ条件・不変条件 | どの振る舞いで縛るか | どう壊したら落ちるべきか |
| --- | --- | --- |
| 受け入れ条件 1（名前） | 完了判定で、直す範囲（決定 10）に旧い名前を探すコマンドが 0 件を返す（テストにしない） | 範囲の文書に旧い名前を 1 か所残すと 1 件以上を返す |
| 受け入れ条件 2（形） | 同じ値（空の触る場所・形の違う名前）を、2 つのスキーマが同じに断る | スプリント実行計画のスキーマの触る場所を独自の定義に書き換えて空文字列を通すと、並列開発計画で断られる値が通って落ちる |
| 受け入れ条件 3（組む） | 並列開発計画とスプリント実行計画を `init` に渡すと、`status` にレーン・作業の名前・行の依存が出る | `row_added` に作業の名前か依存を書かないと、`status` の欄が空になって落ちる |
| 受け入れ条件 3・I36 | 依存の先の行が終わる前は、耐久ワークフローの起動の候補（`wakeable_lanes`）にも `row start` にもその行が出ない | `next_row` が行の依存を読まないと、先の行が終わる前に起動の候補に出て落ちる |
| I31・I32・I33・I34 | 決まりごとに、当たる計画を渡すと断り、ステートマシンが 1 つも残らない | 検査を作成の後へ回すと、断った後にステートマシンが残って落ちる |
| I35 | ファイルで依存の先より前に書いた作業も、行では依存の先より後ろに並ぶ | ファイルの並びのまま行にすると落ちる |
| I37 | ほかの行の依存が指す行の `row cancel` と後ろへの `row move` を断る | I18 が行の依存を読まないと、消せてしまって落ちる |
| 決定 6 | スプリント実行計画だけを渡すと、計画名とレーン名がその名前のレーン 1 つの計画ができる | 1 つ目のファイルを並列開発計画としてだけ読むと、形が違うと断って落ちる |
| 決定 8 | `sprint_plan` を使わない今の形の計画と、欄の無い古い事象が今どおり読めて起動する | 新しい欄を必須として読むと、古い事象の畳み込みで落ちる |

## 設計の結果

| 課題 | 扱い | 統合先 | 触るファイル |
| --- | --- | --- | --- |
| #4550 | 実装する | — | `plugins/ndf/contracts/workflow/sprint-plan.schema.json`（新設）、`plugins/ndf/contracts/workflow/parallel-plan.schema.json`、`plugins/ndf/src/ndf/progress/plan/__init__.py`、`plugins/ndf/src/ndf/progress/plan/cli.py`、`plugins/ndf/src/ndf/progress/lane/__init__.py`、`plugins/ndf/src/ndf/progress/lane/types.py`、`plugins/ndf/src/ndf/progress/lane/fold.py`、`plugins/ndf/src/ndf/progress/lane/rules.py`、`plugins/ndf/tests/progress/test_plan.py`、`plugins/ndf/tests/progress/test_lane.py`、`plugins/ndf/tests/progress/test_plan_run.py`、`plugins/ndf/src/ndf/domains/hooks/guards/full_test.py`、`plugins/ndf/src/ndf/domains/hooks/guards/stop_wait.py`、`plugins/ndf/src/ndf/domains/worktree/mainlock.py`、`plugins/ndf/contracts/domains/branch-flows.json`、`plugins/ndf/contracts/domains/env.json`、`plugins/ndf/contracts/schemas/ndf-settings/pace.schema.json`、`plugins/ndf/docs/contracts/env.md`、`plugins/ndf/docs/contracts/ndf-settings.md`、`plugins/ndf/tests/domains/docrebuild/test_docrebuild_select.py`、`scripts/measure/ai-branching.py`、`plugins/ndf/skills/issue-plan-strategy/SKILL.md`、`plugins/ndf/skills/issue-plan-strategy/references/sprint-plan.md`（新設）、`plugins/ndf/skills/issue-plan-strategy/references/execution-plan.md`（削除）、`plugins/ndf/skills/issue-plan-strategy/references/parallel-plan.md`、`plugins/ndf/skills/requirements-design/references/document-roles.md`、`plugins/ndf/skills/development-workflow/SKILL.md`、`plugins/ndf/skills/development-workflow/references/agent-layers.md`、`plugins/ndf/skills/development-workflow/references/asking.md`、`plugins/ndf/skills/development-workflow/references/context-window.md`、`plugins/ndf/skills/development-workflow/references/loop.md`、`plugins/ndf/skills/development-workflow/references/parallel-checks.md`、`plugins/ndf/skills/development-workflow/references/parallel-cross-repo.md`、`plugins/ndf/skills/development-workflow/references/parallel.md`、`plugins/ndf/skills/development-workflow/references/parallel-work.md`、`plugins/ndf/skills/development-workflow/references/relay.md`、`plugins/ndf/skills/implementation-plan/SKILL.md`、`plugins/ndf/skills/backlog-refinement/references/milestones.md`、`plugins/ndf/skills/out-of-scope/SKILL.md`、`plugins/ndf/skills/out-of-scope/references/issue-target.md`、`plugins/ndf/skills/progress-tracking/SKILL.md`、`plugins/ndf/skills/pr/SKILL.md`、`plugins/ndf/skills/release/references/release-steps.md`、`plugins/ndf/skills/worktree/references/ndf-settings.md`、`README.md`、`docs/ndf-parallel-model.md`、`docs/specifications/ndf-agent-layers-unattended-run.md`、`docs/specifications/ndf-approval-gate-names.md`、`docs/specifications/ndf-ask-guard.md`、`docs/specifications/ndf-branch-flow-declaration.md`、`docs/specifications/ndf-context-restart-policy.md`、`docs/specifications/ndf-development-document-roles.md`、`docs/specifications/ndf-development-loop-limits.md`、`docs/specifications/ndf-document-rebuild-default-launch.md`、`docs/specifications/ndf-estimate.md`、`docs/specifications/ndf-execution-plan-and-parallel-capacity.md`、`docs/specifications/ndf-lane-idle-conductor.md`、`docs/specifications/ndf-loop-human-answer-delivery.md`、`docs/specifications/ndf-loop-selection-touch-estimate.md`、`docs/specifications/ndf-parallel-cross-repo-lane.md`、`docs/specifications/ndf-parallel-durable-lane-launch.md`、`docs/specifications/ndf-parallel-empty-requests-and-settled-gates.md`、`docs/specifications/ndf-parallel-helper-confirmed-gate-and-launch-wait.md`、`docs/specifications/ndf-parallel-issue-bundles.md`、`docs/specifications/ndf-parallel-lane-end-and-verify-close.md`、`docs/specifications/ndf-parallel-lane-prod-stage-and-dropped-issues.md`、`docs/specifications/ndf-parallel-machine-plan-limit.md`、`docs/specifications/ndf-parallel-organizer-long-wait.md`、`docs/specifications/ndf-parallel-organizer.md`、`docs/specifications/ndf-parallel-other-repo-lanes-and-outside-plan.md`、`docs/specifications/ndf-parallel-plan-ledger.md`、`docs/specifications/ndf-parallel-sprint-design-gate-and-helper-reused-answers.md`、`docs/specifications/ndf-production-release-record.md`、`docs/specifications/ndf-reading-check-before-approval-gate.md`、`docs/specifications/ndf-rebuild-measure.md`、`docs/specifications/ndf-rebuild-scripted-flow.md`、`docs/specifications/ndf-relay-multi-session-supervisor.md`、`docs/specifications/ndf-release-approved-commit.md`、`docs/specifications/ndf-release-deploy-without-version-number.md`、`docs/specifications/ndf-release-via-cd.md`、`docs/specifications/ndf-repo-assumptions-check.md`、`docs/specifications/ndf-review-units-and-refactoring-timing.md`、`docs/specifications/ndf-shared-venv-and-relay-ls-failure.md`、`docs/specifications/ndf-sprint-final-check-scope.md`、`docs/specifications/ndf-state-home-by-owner.md`、`docs/specifications/ndf-supervise-base-sync.md`、`docs/specifications/ndf-training-optout-rewrite.md`、`docs/specifications/ndf-work-during-approval-wait-and-business-hours.md`、`docs/specifications/ndf-workflow-development-loop.md`、`docs/specifications/README.md`、`docs/glossary/glossary.json`、`docs/glossary.md`、`docs/glossary/ndf-parallel.md`、`docs/glossary/ndf-relay.md`、`docs/glossary/ndf-workflow.md`、`docs/glossary/ndf-branch-strategy.md` |

## 未確認のまま残ること

| 項目 | 内容 |
| --- | --- |
| 実機で作業の行が依存の順に起動するか | tmux とリレーハブのある環境で、耐久ワークフローが行の依存の済んだ行だけを起動することは、単体テストでは起動を差し替えて確かめる。実際のレーンでの振る舞いは、リリース後テストで 2 つの計画を書いて並列の開発を始め、conductor が `ndf lanes status <計画名>` で見て分かる |

## 外部の調査

| 種類 | 調べるか | 理由 |
| --- | --- | --- |
| 標準・仕様 | 調べる | 計画のファイルの形と、共通の定義を 2 つのスキーマで共有する書き方に標準がある |
| 主要な製品 | 調べる | ワークフローの実行基盤が、作業の依存をどう書かせているかを比べる |
| ライブラリとサービス | 調べる | 依存の並べ替えと輪の検出、形の検査、耐久の実行に、既に依存しているものを使えるかを確かめる |

### 標準・仕様

| # | 標準・仕様 | 何を定めているか | 設計への反映 | 出典 |
| --- | --- | --- | --- | --- |
| STD1 | JSON Schema Draft 2020-12 | JSON の形の記述と、`$defs` と `$ref` による定義の参照 | 2 つの計画を同じ形式のスキーマで検査し、共通の項目を `$defs` の 1 か所に置いて参照する（決定 2） | https://json-schema.org/draft/2020-12 （2026-11-29） |

### 主要な製品

| # | 製品 | どう解いているか | 設計への反映 | 出典 |
| --- | --- | --- | --- | --- |
| PRD1 | GitHub Actions | ジョブごとに `jobs.<job_id>.needs` へ、先に成功で終わるジョブの名前を並べる | 作業ごとに `after` へ、先に終わる作業の名前を並べる（決定 5） | https://docs.github.com/en/actions/reference/workflows-and-actions/workflow-syntax （2026-11-29） |
| PRD2 | Argo Workflows | タスクごとに依存を書いて有向非巡回グラフ（DAG）として定義し、並べられるものを並べる | 依存を作業ごとに書き、輪を断る（I32） | https://argo-workflows.readthedocs.io/en/latest/walk-through/dag/ （2026-11-29） |
| PRD3 | Tekton Pipelines | タスクごとに `runAfter` へ、先に実行するタスクを並べる | 依存は後の側に書く（先の側に後続を書かない） | https://tekton.dev/docs/pipelines/pipelines/ （2026-11-29） |

### ライブラリとサービス

| # | 候補 | バージョン | ライセンス | 最後のリリースの日付 | 終了のアナウンス | 要件を満たすか | 出典 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| LIB1 | Python 標準ライブラリ `graphlib.TopologicalSorter` | Python 3.14.4（3.9 から） | PSF | Python の版に従う | 無し | 満たす。位相順の並びと、輪のときの `CycleError` を返す。今の I21 の検査も使う | https://docs.python.org/3/library/graphlib.html （2026-11-29）・`uv run --frozen --project . python --version` |
| LIB2 | jsonschema | 4.26.0（固定。最新も 4.26.0） | MIT | 2026-01-07 | 無し | 満たす。今の計画の検査（`contracts.schema_errors`）が使う | https://pypi.org/pypi/jsonschema/json （2026-11-29） |
| LIB3 | DBOS | 3.4.0（固定。最新は 3.7.0、2026-11-24） | MIT | 2026-10-28（3.4.0） | 無し | 満たす。耐久ワークフローの基盤で、この設計は使い方を変えない | https://pypi.org/pypi/dbos/json （2026-11-29） |

調べた量: 候補 7 件・取得の試み 9 回。
