# 開発計画: スプリント実行計画と並列開発計画を同じ JSON の形で書き、耐久ワークフローが両方から組む（#4550）

これまで、2 つの開発計画は `実行計画` と `並列の計画` という用途の読み取りにくい名前で、形も Markdown の表と JSON に分かれ、耐久ワークフローは `並列の計画` だけを読んでいた。この設計では、名前を「スプリント実行計画」と「並列開発計画」に改め、スプリント実行計画も並列開発計画と同じく、スキーマで検査する JSON にする。`ndf lanes init`・`start` に 2 つの計画を渡すと、作業をレーンの行（レーンが順に流す単位）へ展開して依存とともにステートマシンへ書き、耐久ワークフローがその記録に沿って行を起動するようにする。採らなかった案は「決定の記録」に、調べた製品と標準は末尾の「外部の調査」にある。

この #4550 の設計作業で使う計画の文書のうち、書かなかったものを次に示す。製品の入力として、作業 1 つのスプリント実行計画やレーン 1 つの並列開発計画を断るという意味ではない。

省いた文書: スプリント実行計画（課題 1・作業 1）
省いた文書: 並列開発計画（レーン 1）

## 今の姿

何が起きたか・目的・受け入れ条件は要求仕様（[issue-4550-requirements.md](./issue-4550-requirements.md)、正は #4550 の本文）にある。この文書は「どう解くか」と「なぜその解き方か」だけを書く。

### この文書で使う NDF の語

| 語 | 意味 |
| --- | --- |
| conductor | 利用者の指示を受けてスプリントを進める AI のセッション（Claude Code などのランタイムで動く）。計画のファイルを書き、`ndf` のコマンドを打つ |
| オーガナイザー | `--parallel <計画名>` を付けて起動した conductor。並列開発計画の人との窓口である。承認の求めは自分で決めず、利用者に届けて、利用者の回答をレーンへ返す。承認でないレーンからの質問は、自分で判断できるものに答え、判断できないものは同じく利用者へ届ける。レーンの起動と監視は耐久ワークフローが行う |
| レーン | 並列開発計画の下で、tmux のセッション 1 つの中の conductor が進める開発の流れ。レーンの conductor は、レーンの行を 1 つずつスプリントとして流す |
| リレーハブ | 同じマシンで最初に起動した NDF のラッパー（tmux のセッションで conductor を包むプロセス）が兼ねるプロセス。レーンのラッパーの登録・起動・同時に動かす数の判定をする。マシンに 1 つで、動いていれば後から起動するレーンは同じものを使う |
| スプリント | 1 回のリリースとして出す課題と Pull Request のまとまり。`ndf progress new` で作り、スプリントのステートマシンが工程（要求・設計・実装など）を流す |
| 11 系・10 系 | NDF のバージョン 11.x と 10.x。10 系の時代に書いた確定仕様は、記録として `docs/specifications/` に残している |
| バンドル | 1 本の設計 Pull Request で決める課題の集合。Markdown の `実行計画` は、バンドルごとに設計の行と実装の行を置いていた |
| 開発ループ | スプリントを 1 つ終えるたびに、次のスプリントを選んで続けて始める進め方 |
| モード | 変更の目的で決める工程の振り分け（`standard`・`light`・`documentation` など）。スプリントごとに 1 つ |
| ステートマシンと事象 | 計画・レーン・スプリントの状態を持つ表。状態の変化は事象（`row_added` などの名前を持つイベントの記録）として追記し、今の状態は事象を順に畳み込んで求める |
| 耐久ワークフロー | 落ちても記録から続きを流せる DBOS のワークフロー。並列開発計画ごとに 1 本（`parallel-<計画名>`）動き、レーンを起動する |
| MVV と Value の番号 | プロジェクトの Mission・Vision・Value。「Value 3」などは、承認済みの MVV（バージョン 11）の Value の番号である |

### 今の構造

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

**`実行計画` はコードから読まれていなかった。** メインディレクトリの `issues/execution-plan-<キー>.md` に置く Markdown の表だった。行は、バンドルごとの設計の行と実装の行だった（[execution-plan.md](../plugins/ndf/skills/issue-plan-strategy/references/execution-plan.md)）。conductor が工程の終わりごとに表を読み、依存の済んだ行を手で起動していた。表は行のほかに、次の 2 つの表と、閉じるときの手順を持っていた。

| 表・手順 | 何を書くか |
| --- | --- |
| 「変更重複」の表 | 同時に動く行どうしで触るファイルとセクションが重なる組と、その扱い（後の行の依存を足すなど） |
| 「見直し」の表 | 行・順序・依存を変えた時刻・契機・変えたこと・理由 |
| 閉じるときの手順 | すべての行がマージされたら、全文をスプリントで最後にマージした Pull Request へコメントとして投稿し、ファイルを消す。振り返りはこのコメントを読む |

| 探した場所（2026-11-29） | 件数 | 確かめたコマンド |
| --- | ---: | --- |
| プラグインのコード（`plugins/ndf/src`）とコントラクト（`plugins/ndf/contracts`）に出てくる `execution-plan` と `実行計画` | 0 | `git grep -n "execution-plan\|実行計画" -- plugins/ndf/src plugins/ndf/contracts` |
| このリポジトリ（ai-plugins）のメインディレクトリの `issues/` に開いている `実行計画` のファイル | 0 | `ls /work/ai-plugins/issues \| grep execution-plan` |

ほかの導入先のリポジトリの `実行計画` は、コミットしないファイルなので数えられない。

**11 系のスプリントは、設計から実装の単位までを 1 本のステートマシンで流す。** スプリントは `ndf progress new <名前> --issues <課題>...` で作る。設計の工程で課題ごとの設計文書を書き、実装の工程で実装計画のレビューの単位ごとに PR を出す（`plugins/ndf/src/ndf/progress/units_invoke.py`）。単位は、実装の工程の始めに実装計画の表から `units.json` へ並びを書き、その順に 1 つずつ流してマージする。`実行計画` の設計の行と実装の行は、このステートマシンの中の工程に当たる。

**`並列の計画` は JSON で、スキーマ `plugins/ndf/contracts/workflow/parallel-plan.schema.json` が形を決める。** `ndf lanes init` が検査を通す。通れば、計画のステートマシンとレーンごとのステートマシンを作る（`plugins/ndf/src/ndf/progress/plan/__init__.py` の `create_plan`）。

- レーンの最初の入力は、行 1 つの `input` か、行の並びの `rows` のどちらか 1 つを書く。行はスプリント 1 つ（`{"kind": "sprint", "issues": [...]}`）か開発ループである
- レーンの中の行は、上から順に 1 つずつ流れる
- 依存は、レーンの単位の `after`（`<レーン>` か `<レーン>/<行>`）だけが持つ
- `touches`（触る場所）は、空の並び `[]` を許し、空文字列を含む並び `[""]` を断る
- `create_plan` は、1 つのトランザクションの中で計画とレーンのステートマシンを書いてから計画の決まりを検査する。決まりに当たれば例外でトランザクションを戻し、何も残さない。`ndf lanes lane add --request` も、レーンの追加とリクエストを閉じる事象を同じトランザクションで書き、決まりに当たれば両方を戻す
- `ndf lanes start` は、先頭のファイルを読んで形を検査し、計画の名前を得る。その名前のステートマシンが無ければ作って始め（`plan_started` を書く）、あれば `start_plan` で未着手か区切りで止めた計画を始めるか再開する
- 読み込み（`read_doc`）は、`version` が読める版より新しければ、形の誤り（`PlanInputError`）とは別に「プラグインを更新する」を返す（`precondition`）

**耐久ワークフロー（`plugins/ndf/src/ndf/progress/plan/run.py` の `lanes_workflow`）は、ステートマシンだけを読む。** `plan.json` は入力で、起動の後は読まない。起動する行は、計画の決まり（`plugins/ndf/src/ndf/progress/lane/rules.py`）の `next_row` が決める。返すのは「実行中の行が無いレーンの、最初の未着手の行」と、満たされていないレーンの `after` である。`wakeable_lanes`・`lane_state`・`ndf lanes row start` の確かめも同じ関数（`next_row`）を呼ぶ。`ndf lanes row start` は、計画が記録した形の番号（`store_format`・`format`・`table_version`）を自分の番号と比べ、違えば行を起動しない。NDF のバージョンだけが違えば、警告を出して続ける。

**計画の決まりは次の 6 つである。** 番号は、計画とレーンのステートマシンを足した設計（#3097）の不変条件の番号で、`lane/rules.py` の冒頭に並ぶ。

| 決まり | 番号 | 断る条件 | 判定する関数 |
| --- | --- | --- | --- |
| レーン名の重なり | — | 1 つの計画に同じ名前のレーンが 2 つある | `plan/__init__.py` の `create_plan` |
| after の先と輪 | I21 | レーンの `after` が、計画に無いレーン・自分自身・そのレーンに無い行を指す。または `after` をたどると輪になる | `_after_errors` |
| 課題の重なり | I19 | 同じリポジトリの終わっていない 2 つのレーンで、終わっていない行に同じ課題がある | `_issue_errors` |
| 触る場所の重なり | I13 | 同じリポジトリの 2 つのレーンの `touches` が重なり、その 2 つのレーンの終わっていない行の組に、前後の鎖の無い組（同時に動き得る組）がある | `_touch_errors`・`_concurrent_pairs` |
| 行の位置 | I12a | 行を足す・動かす位置が、実行中か終わった行より前にある | `change_errors` |
| after が指す行 | I18 | 別のレーンの `after` が `<レーン>/<行>` で指す行を、中止する（`row cancel`）か後ろへ動かす（`row move`）。レーン間の `move` は元の行を中止するので、同じく断られる | `change_errors`・`_referenced` |

**前後の鎖**は、行を点、「この行の後にあの行が始まる」を辺にしたグラフである（`_order_graph`）。辺は 2 種類ある。1 つは、同じレーンの中の隣り合う行（上の行 → 下の行）である。もう 1 つは、レーンの `after` の起点 → そのレーンの行で、張り方は次のとおりである。

| `after` を持つレーン | 辺を張る先 | 起点（`<レーン>/<行>` を指すとき） | 起点（レーン全体を指すとき） |
| --- | --- | --- | --- |
| まだ始まっていない | 先頭の行 | 指した行 | 指したレーンの末尾の行 |
| 既に始まっている | 先頭の行 | 指した行 | 指したレーンの、未着手でない行のうち末尾の行（後続が始まった時点で終わっていた行。後から足した未着手の行は含めない） |
| 既に始まっている | 最初の未着手の行（あれば）。先頭の行への辺に加えて張る | 指した行 | 指したレーンの末尾の行（未着手の行は `after` の全行が終わるまで始まらないため） |

始まったレーンでも先頭の行への辺は残す。既に成り立った前後を外すと、その組を同時に動き得ると誤って判定するためである。2 つの行のどちらからも辺をたどって相手へ届かなければ、2 つは同時に動き得る（`_concurrent`）。

**行を変える操作は、1 件ずつ決まりで確かめてから書く。** `ndf lanes row add`・`row move`・`row cancel` と、レーン間の `move` は、`checked_write` が I12a・I18 と計画の決まりを確かめ、新しく当たる箇所があれば断る。レーン間の `move`（`move_row`）は、元の行を中止し、移す先へ元の行の `input` だけを渡して新しいキーの行を足す。

## 文脈と制約

- 受け入れ条件は元の指示の 3 点（名前・形・耐久ワークフローが両方から組む）だけである
- まだ main に無い設計を前提にしない（計画を工程ごとに分けて待たせる仕組み https://github.com/devbasex/ai-plugins/issues/4050 ）
- レーンが流す作業の呼び方を変えない（ https://github.com/devbasex/ai-plugins/issues/4250 ）
- 耐久ワークフローがファイルでなくステートマシンだけを読む形は変えない。ファイルを直すと再生の結果が変わり、落ちた後の続きが記録と食い違うためである
- 計画のファイルは入力で、コミットしない（今の `並列の計画` と同じ）
- 普及のフェーズまで後方互換は求めない（MVV Value 4）。一方で、動いている計画の進行と人の回答は失わない（MVV Value 3）
- `.md` の文言を照合するテストは書かない（`AGENTS.md`）。名前が揃ったことはコマンドで確かめる
- 新しい名前と廃止する名前は、この設計の変更の中で用語集（`docs/glossary/glossary.json`）へ反映した。旧い名前は、新しい項目の「廃止した語」に載せた。用語集の索引で旧い名前を引くと、新しい項目にたどり着く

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
- `ndf lanes init`・`start` は 2 つの計画を受け取る。レーンがスプリント実行計画を指していれば、そのレーンの行を作業から作り、依存の順に並べる。作業の依存は行の依存としてレーンのステートマシンに残る。スプリント実行計画だけを渡したときは、レーン 1 つの計画を作る
- 耐久ワークフローの起動の仕方は変わらない。各レーンは今どおり、最初の未着手の行を 1 つずつ起動する。そのため、同じスプリント実行計画の作業は 1 つのレーンで順に流れ、同時には流れない。同時に流したい作業は、別のスプリント実行計画に分けて、並列開発計画の別のレーンから指す
- 行の依存は、行を並べ替える操作の検査と、状態の表示に使う。依存の先より前へ動かす操作と、依存の先を中止する操作を断る。`ndf lanes status` は行ごとに作業の名前・依存・変更の理由を出す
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
| I34 | 計画 | 次の 4 つを満たす。(1) レーンが指すスプリント実行計画は渡されている。(2) 1 つのスプリント実行計画を指すレーンは 1 つだけである。`lane add` では、計画に既にあるレーンの `sprint_plan` も数える。(3) 渡したスプリント実行計画は、どれかのレーンが指す。(4) 渡した 2 つのファイルが同じ `name` を持たない | 同上。足りない計画・2 つのレーンが指す計画・どのレーンも指さない計画・同じ名前を持つ 2 つのファイルのパスを返す |
| I35 | レーン | 作業から作った行は、依存の先の行より後ろに並ぶ。次の行には、その時点で依存の先がすべて並んだ作業のうち、ファイルの並びで最も前のものを選ぶ（依存の無い 2 つの作業の順が、ファイルの並びと逆になることはある。「処理の流れ」の例の A と B） | 展開が下の「処理の流れ」の順で並べるので、作成の時点では破れない |
| I36 | レーン | 行の依存の先の行がすべて終わる（完了か中止）まで、その行を起動しない | `next_row` が依存の待ちとして `waiting_after` に返し、耐久ワークフローも `ndf lanes row start` も起動しない |
| I37 | レーン | 行の依存の先の行は、依存する行より前にあり、中止されない | 下の 2 種類の操作を断る |

I37 で断る操作は、今の I18 から引き継ぐものと、この設計で足すものに分かれる。

| 断る操作 | 引き継ぐか足すか |
| --- | --- |
| ほかの行の依存が指す行を `row cancel` で中止する | I18 から引き継ぐ。I18 の「指す行」に、行の依存が指す行を加える |
| 別のレーンの `after` が指す行を、後ろへ `row move` で動かす | I18 のまま変えない（どこへでも後ろへ動かす操作を断る） |
| 同じレーンの行の依存が指す行を、後ろへ `row move` で動かす | 足す。変えた後の並びで、依存の先が依存する行より後ろに来るときだけ断る。依存する行より前にとどまる移動は通す |
| 行の依存を持つ行を、依存の先の行より前へ `row move` で動かす | 足す。変えた後の並びで、依存する行が依存の先より前に来れば断る |

2 つの「足す」行は同じ判定で、変えた後の並びで、どの行の依存の先もその行より前にあれば通す。例えば、行が A・B・C で C が A に依存するとき、A を B と C の間へ動かす操作（並びは B・A・C）は通る。A を C の後ろへ動かす操作（B・C・A）と、C を A より前へ動かす操作（C・A・B など）は断る。別のレーンの `after` は I18 のとおり、指した行を後ろへ動かすだけで断る。
| 行の依存を持つ行か、ほかの行の依存が指す行を、レーン間の `move` で別のレーンへ移す | 足す。`move` は `input` だけを移し、作業の名前と依存を落とすためである。移したいときは、新しいスプリント実行計画にして `lane add` で足す |

### ドメインイベント

| # | イベント | 発生元 | 受け手 |
| --- | --- | --- | --- |
| E1 | conductor がスプリント実行計画を書いた | conductor | `ndf lanes init`・`start` |
| E2 | conductor が並列開発計画を書いた | conductor | `ndf lanes init`・`start` |
| E3 | 2 つの計画を読んだ（検査を通った） | `ndf lanes init`・`start` | 計画のステートマシン（`created`・`lane_added`） |
| E4 | ワークフローを組んだ（行と行の依存を書いた） | `ndf lanes init`・`start`・`lane add` | レーンのステートマシン（`row_added`）と、それを読む耐久ワークフロー |

要求仕様の E3・E4 は、耐久ワークフローが計画を読んで組むと書いている。この設計での「組む」は、初期化のコマンド（`ndf lanes init`・`start`・`lane add`）が 2 つの計画を実行できる行と依存に変えてステートマシンへ書き、耐久ワークフローがその記録から行を起動することを指す。耐久ワークフローは計画のファイルを読まない（「文脈と制約」）。読ませると、再開のときに直したファイルで実行の順が変わるためである。

E3 で片方の計画が無いときの扱いは決定 6、E4 で 2 つの計画が食い違うときの扱いは決定 7 にある。

## 構成要素

| 要素 | 責務 |
| --- | --- |
| スプリント実行計画のスキーマ（`plugins/ndf/contracts/workflow/sprint-plan.schema.json`、新設） | スプリント実行計画の形を決める。名前・触る場所・依存の定義は並列開発計画のスキーマの定義を参照する |
| 並列開発計画のスキーマ（`parallel-plan.schema.json`） | レーンの最初の入力に、スプリント実行計画の名前を指す書き方を足す。共通の定義を持つ |
| 計画の作成（`plugins/ndf/src/ndf/progress/plan/__init__.py`） | ファイルの種類を決め、2 つの計画を読み、I31〜I34 を検査し、作業を行に展開して計画とレーンのステートマシンを作る。スプリント実行計画だけのときはレーン 1 つの計画にする。`add_lane` は I34 を計画に既にあるレーンと合わせて確かめ、`format` に印の無い計画へ行の依存を持つレーンを足す操作を断る（決定 8）。`add_lane`・`set` は、作業の名前で書いた `after` を行のキーへ置き換える。`move_row` は I37 の移せない行を断る |
| `ndf lanes` の引数（`plugins/ndf/src/ndf/progress/plan/cli.py`） | `init`・`start`・`lane add` が、続けてスプリント実行計画のファイルを受け取る |
| レーンの型と畳み込み（`lane/types.py`・`lane/fold.py`・`lane/__init__.py`） | 行に作業の名前・行の依存・作業の触る場所を、レーンの宣言に目標と指したスプリント実行計画の名前を持たせる。欄の無い古い事象は空として読む。`format_check` は、形の番号の `format` に付いた機能の印（決定 8）を読み、知らない機能があれば断る |
| 計画の決まり（`lane/rules.py`） | `next_row` が行の依存を待ちに含める（I36）。`change_errors` が I37 を判定する。`_touch_errors` は、同時に動き得る行の組ごとに行の触る場所（作業から作った行は作業の `touches`、それ以外はレーンの `touches`）を比べる（I13）。行の依存は同じレーンの中だけを指し、同じレーンの並びが既に前後の鎖の辺なので、`_order_graph` には足さない |
| 状態の出力（`plan/__init__.py` の `status_of`） | 行ごとに作業の名前・行の依存・変更の理由を、レーンごとに目標を出す |
| 廃止した語の検査（`plugins/ndf/src/ndf/checks/words.py`・用語集の項目の欄を確かめる `plugins/ndf/src/ndf/domains/records/glossary_decide.py`） | 用語集の項目に `deprecated_except`（廃止した語を含んでも当てない語）を足し、検査はその語と項目の名前に当たる出現を外す（「影響と危険」の「廃止した語の検査」） |
| 手順書（`issue-plan-strategy` ほか） | 2 つの計画の名前・書き方・始め方・置き場・Markdown の表からの移し方を新しい形にする |
| 名前だけを直すファイル | 下の表のファイルは、旧い名前を含む説明・コメント・メッセージ・テストのデータだけを直し、振る舞いを変えない |

耐久ワークフロー（`plan/run.py`・`plan/run_decide.py`）は変えない。起動する行は `wakeable_lanes` が `next_row` から決めるため、`next_row` が行の依存を待ちに含めれば、耐久ワークフローは行の依存に沿って起動する。

名前だけを直すファイルと、直す箇所は次のとおりである。

| ファイル | 直す箇所 |
| --- | --- |
| `plugins/ndf/src/ndf/domains/hooks/guards/full_test.py` | モジュールの説明の文 |
| `plugins/ndf/src/ndf/domains/hooks/guards/stop_wait.py` | 利用者へ返すメッセージの文 |
| `plugins/ndf/src/ndf/domains/worktree/mainlock.py` | モジュールの説明の文 |
| `plugins/ndf/contracts/domains/branch-flows.json`・`plugins/ndf/contracts/domains/env.json`・`plugins/ndf/contracts/schemas/ndf-settings/pace.schema.json` | `summary`・`meaning`・`description` の文。キーと値の形は変えない |
| `plugins/ndf/docs/contracts/env.md`・`plugins/ndf/docs/contracts/ndf-settings.md` | 上の契約から生成する文書。生成し直す |
| `plugins/ndf/tests/domains/docrebuild/test_docrebuild_select.py` | テストのデータの `省いた文書: 実行計画` の行。設計書を省いた行と見分ける判定（`省いた文書: 設計書` だけを数える）の期待値は変えない |
| `scripts/measure/ai-branching.py` | コメントの文 |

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
| `goal` | 必須 | このスプリント実行計画で達成する 1 つのことを 1 文で書く（今の `目標:` の行）。計画全体に 1 つで、作業ごとには書かない |
| `works` | 必須（1 件以上） | 作業の並び |
| `works[].name` | 必須 | 作業の名前（形は同じ）。代表の課題で `issue-<番号>` としてもよい |
| `works[].issues` | 必須（1 件以上） | 課題のまとまり。先頭が代表の課題 |
| `works[].touches` | 必須 | 触る場所（パスか glob）。並列開発計画の `touches` と同じ定義で、空の並び `[]` は許し、空文字列を含む並びは断る |
| `works[].after` | 任意 | 先に終わる作業の名前 |
| `works[].args` | 任意 | スプリントを作るときの引数（`--mode` など。今の行の `args` と同じ）。モードはここで指定するか、スプリントの判定に任せる |

課題 1 件を複数の Pull Request に分けるときは、スプリント実行計画を書かない。PR の単位と順序は、スプリントの中の実装計画のレビューの単位の表が決める。実装の工程の始めに、スプリントのステートマシンがその表から `units.json` に並びを書き、その順に 1 つずつ流してマージする（`units_invoke.py`。今の振る舞い）。そのため、作業はスプリント 1 つの単位でだけ書き、I33 が 1 つの課題を 2 つの作業に入れることを断っても、PR の分け方は妨げない。

### 並列開発計画（変える箇所）

レーンの最初の入力に `sprint_plan`（スプリント実行計画の名前）を足し、`input`・`rows`・`sprint_plan` のどれか 1 つを書く。`sprint_plan` を書いたレーンは `touches` を書かない。作業の触る場所はその作業の行に書き、和をレーンの触る場所にする（下の「触る場所は、作業から作った行では作業の単位で見る」）。ほかの欄と `version`（1）は変えない。

```json
{"version": 1, "name": "p1", "rules": ["マージの衝突は base-sync で解く"],
 "lanes": [
  {"name": "lroot", "input": {"kind": "loop", "loop": "lroot"}, "touches": ["plugins/ndf/"]},
  {"name": "lfac", "sprint_plan": "s2400", "after": ["lroot"]},
  {"name": "ldoc", "input": {"kind": "sprint", "issues": [3020]}, "touches": ["README.md"], "after": ["lfac/review-scope"]}
 ]}
```

**触る場所は、作業から作った行では作業の単位で見る。** これまで I13 は、レーンの `touches` どうしで重なりを見ていた。この設計では、同時に動き得る 2 つの行の組ごとに、それぞれの行の触る場所を比べる。行の触る場所は次のとおりである。

| 行 | 行の触る場所 |
| --- | --- |
| スプリント実行計画の作業から作った行 | その作業の `touches`（`row_added` の `touches`） |
| それ以外の行（`input`・`rows` のレーンの行と、`row add` で足した行） | 今どおりレーンの `touches`（`lane_added` の値と、`ndf lanes set` で変えた値） |

例えば、レーン A の作業 A1 が `docs/`、A2 が `src/` を触り、`docs/` を触るレーン B が `after: ["A/a1"]` で A1 の後に動くとする。B と同時に動き得るのは A2 だけで、A2 の `src/` は B の `docs/` と重ならないので、I13 は断らない。レーンの和で見ると、A2 と B は実際には衝突しないのに断られ、B は A2 の完了まで待たされる（Value 5「並べられる作業は並べて進め」に反する）。`ndf lanes set` でレーンの `touches` を変えても、作業から作った行の触る場所は変わらない。触る場所は予測で、宣言の外を触ったことは止めない（今の扱い）ので、作業の範囲が広がっても行を作り直す必要は無い。

**別のレーンの `after` は、スプリント実行計画を指すレーンの行を作業の名前で指す。** `<レーン>/<作業の名前>`（上の例の `lfac/review-scope`）と書く。行のキーは展開の時点で初めて決まり、計画を書く人には見えないためである。`after` を受け取るコマンドは、どれも同じ規則で作業の名前を行のキー（`lfac/r1` など）へ置き換えてから事象に書く。

| コマンド | 受け取る `after` | 置き換えて書く先 |
| --- | --- | --- |
| `ndf lanes init`・`start`（作成するとき） | 並列開発計画のレーンの `after` | `lane_added` の `after` |
| `ndf lanes lane add` | 足すレーンの `after` | `lane_added` の `after` |
| `ndf lanes set` | 変えるレーンの `after` | `lane_changed` の `after` |

置き換えは次の規則による。

- 指したレーンが `sprint_plan` のレーンなら、`/` の後ろは常に作業の名前として読む。`row_added` の `work` がその名前である保存済みの行を探し、その行のキーに置き換える。作成のときは、同じ処理で展開した行の `work` を使う
- 作業の名前は `r1` の形でもよい。`lfac/r1` は、`lfac` に名前が `r1` の作業があればその作業の行を指し、無ければ行のキー `r1` があっても未定義の参照として I21 で断る。行のキーで指す書き方を `sprint_plan` のレーンでは受け付けないので、同じ文字列が 2 つの行を指すことはない
- `sprint_plan` のレーンに `row add` で足した行（作業の名前を持たない）は、行を 1 つだけ指せない。その行の後に動かしたいときは、レーン全体（`"lfac"`）を指す
- 指したレーンが `input`・`rows` のレーンなら、今どおり `<レーン>/r<番号>` の行のキーで書き、置き換えない
- `ndf lanes status` は、`after` を保存した行のキーで出し、行の `work` も出すので、同じ作業を指す `after` を次の `set` に作業の名前で書き直せる

**共通の項目は 1 つの定義を参照する。** 名前（`$defs/name`）・触る場所（`$defs/touches`）・依存の名前の並びを並列開発計画のスキーマの `$defs` に置き、スプリント実行計画のスキーマは `$ref` で指す。依存の値は、どちらも同じ計画の中の兄弟（レーンか作業）の名前で、並列開発計画だけが `<レーン>/<行>` も許す。

### ステートマシンの事象（足す欄）

| 事象 | 足す欄 | 値 | 欄が無い古い事象 |
| --- | --- | --- | --- |
| `created`（計画） | 欄は足さない。`formats` の `format` の値を変える | この版で作る計画は、すべて `"<durable.FORMAT>+row_after"`（形の番号に、要る機能の印を `+` でつないだ文字列）にする（決定 8） | 印の無い整数の `format` は、従来の番号として読む |
| `lane_added` | `sprint_plan`・`goal` | 指したスプリント実行計画の名前と目標 | 無いものとして読む |
| `row_added` | `work`・`after`・`touches` | 作業の名前と、行の依存（`<レーン>/<行>` の並び。作業の依存を展開の時点で行のキーへ置き換えた値）と、作業の触る場所。作業から作った行にだけ書く | 作業の名前なし・依存なし・レーンの触る場所を使う行として読む |

行の入力（`input`）の形は変えない。作業から作った行の入力は今の 1 スプリントの行と同じ `{"kind": "sprint", "issues": [...], "args": [...]}` である。ステートマシンの形の番号（`store_format` など）の数は上げず、この版の実行側は従来の番号の計画もそのまま読む。欄は足すだけで、動いている計画は今の版のまま流れる。古い版の実行側との境界は決定 8 にある。

## 入出力のコントラクト

| コマンド | 変える前 | 変えた後 |
| --- | --- | --- |
| `ndf lanes init` | `<plan.json>` | `<計画のファイル> [<スプリント実行計画のファイル>...]`。先頭が並列開発計画なら、レーンが指すスプリント実行計画を続けて渡す。先頭がスプリント実行計画なら、続けてファイルを渡さない。渡すと、何も作らずに `PlanInputError` で断る（単独のスプリント実行計画は 1 つだけを受け付ける）。単独のときはレーン 1 つの計画を作る（決定 6） |
| `ndf lanes start` | `<plan.json>` | `init` と同じ引数。下の「`start` の動き」の順に進む |
| `ndf lanes lane add` | `<計画> <lane.json> [--request]` | `<計画> <lane.json> [<スプリント実行計画のファイル>] [--request]`。`sprint_plan` を書いたレーンは、指したスプリント実行計画を渡す |
| `ndf lanes status` | レーンと行 | 行に `work`（作業の名前）・`after`（行の依存）・`changes` を、レーンに `goal` と `changes` を足す。待っている行の `waiting_after` には行の依存も入る |

`changes` は、行またはレーンを変えた事象のうち理由を持つもの（行は `row_added`・`row_moved`・`row_cancelled`、レーンは `lane_changed`）を、時刻・事象の名前・打った者・理由（`--reason` の値）の並びで出す。理由は既に事象に残っているので、新しく記録する値は無い。計画が完了した後も、`ndf lanes status <計画名>` で作業を外した・順番を変えた理由を読める。

**ファイルの種類と誤りの返し方は、次の順で決める。**

1. JSON として読めなければ `PlanInputError`
2. 最上位の欄で種類を決める。`lanes` があれば並列開発計画、`works` があればスプリント実行計画。どちらも無いか両方あれば `PlanInputError`
3. 決めた種類のスキーマの `version` より新しい `version` なら、今どおり `precondition`（「プラグインを更新する」）を返す
4. 決めた種類のスキーマに通らなければ `PlanInputError` で「形が違う」と断る

検査の決まりに反するものがあれば、今どおり 1 つのトランザクションを戻してステートマシンを 1 つも残さず、結果 JSON の `summary` に当たった決まりを並べる。

**`start` の動き。**

| 順 | 行うこと |
| ---: | --- |
| 1 | 先頭のファイルを読み、上の手順で種類と形を検査して、計画の名前を得る（並列開発計画は `name`、スプリント実行計画は単独の計画なのでその `name`） |
| 2 | 先頭がスプリント実行計画で、続けてファイルを渡していれば、計画のステートマシンの有無を見る前に `PlanInputError` で断る。初回でも再開でも、同じ引数は同じ結果になる。先頭が並列開発計画なら、続くファイルの数はここでは確かめない（再開では読まないため） |
| 3 | その名前の計画のステートマシンが無ければ、`init` と同じ検査と作成をして、同じトランザクションで `plan_started` を書く |
| 4 | あれば、続けて渡したファイルは読まず、保存済みのレーンと行をそのまま使う。`start_plan` が、未着手か区切りで止めた計画に `plan_started` を書いて始めるか再開する。それ以外の状態なら今どおり断る |

**単独のスプリント実行計画を作成に渡す形。** `ndf lanes init <スプリント実行計画>` は、読んだスプリント実行計画から次の並列開発計画を組み、並列開発計画を渡したときと同じ作成の処理へ渡す。`rules` は空の並びにする。

```json
{"version": 1, "name": "<スプリント実行計画の name>", "rules": [],
 "lanes": [{"name": "<スプリント実行計画の name>", "sprint_plan": "<スプリント実行計画の name>"}]}
```

## 処理の流れ

```mermaid
sequenceDiagram
    participant C as conductor
    participant I as ndf lanes init / start
    participant S as ステートマシン
    participant W as 耐久ワークフロー
    C->>I: 並列開発計画とスプリント実行計画
    I->>I: 種類・版・スキーマ・I31〜I34 を検査（何も書かない）
    I->>S: トランザクションを開き、計画・レーン・行（作業の名前と行の依存）を書く
    I->>S: 同じトランザクションの中で、計画の決まり（I13・I19・I21）を検査
    alt 決まりに当たる
        I->>S: トランザクションを戻す（何も残らない）
    else 当たらない
        I->>S: 確定する
    end
    W->>S: 読み直す
    S-->>W: 依存の済んだ行（next_row）
    W->>C: 行を起動（レーンの conductor）
```

I13・I19・I21 は、全レーンの行がそろわないと判定できないので、今の `create_plan` と同じく仮に書いてから同じトランザクションの中で検査する。戻すまでは確定していないので、外のコマンドと耐久ワークフローからは見えない。断った後は何も残らないので、入力を直して `init` を打ち直せる。

**作業は次の順で行に並べる。** 依存の先がすべて並んだ作業（並べられる作業）のうち、ファイルの並びで最も前のものを 1 つ選んで次の行にし、これを繰り返す（Kahn の方法で、毎回ファイルの順で最も前の 1 つを選ぶ）。`graphlib.TopologicalSorter.static_order()` は、並べられる作業どうしの順をファイルの並びに揃えると約束しないので使わない。輪の検出（I32）には今の I21 と同じく `TopologicalSorter.prepare()` の `CycleError` を使う。例えば、ファイルの並びが B・A・C で、B が C の後なら、最初に並べられるのは A と C で、A を選ぶ。次に C、最後に B で、行は A・C・B になる。

行のキーは今どおり `r<番号>` で、作業の依存は展開の時点で `<レーン>/r<番号>` に置き換える。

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
- **代償**: 「B の設計は A の設計が収束したら始める」粒度の依存は書けない。作業の依存は「先の作業のスプリントが終わった後」だけになる。また、同じスプリント実行計画の作業は 1 つのレーンで 1 つずつ流れる。今の `実行計画` は、依存の無いバンドルの設計の行を同時に流せた。この設計で同時に流すには、作業を別のスプリント実行計画に分けて並列開発計画の別のレーンから指す。別のレーンにすれば、先の作業の実装や承認を待つ間にも、依存の無い作業が始まる。同時に動くレーンの数はレーン数の上限が決める
- 根拠: Value 9「まだ要らない仕組みは先回りして作らず」・Value 3（MVV バージョン 11）。Value 5「並べられる作業は並べて進め」は、別のレーンに分ける入口で満たす

### 決定 4: 2 つの計画をつなぐため、並列開発計画のレーンがスプリント実行計画を名前で指し、作成の時点で行へ展開する

- **質問**: 2 つの計画をどうつなぎ、耐久ワークフローがいつ読むか
- **選んだ案**: レーンの `sprint_plan` にスプリント実行計画の名前を書き、`ndf lanes init`・`start` へ両方のファイルを渡す。作成の時点で作業を行へ展開してステートマシンに書き、耐久ワークフローはステートマシンを読む。作業の触る場所はその作業の行に書き、I13 は作業から作った行では行の触る場所で判定する（「並列開発計画（変える箇所）」）
- 採らなかった案: パスで指す（置く場所を解決する規則が増え、別の場所から打つと読めない）
- 採らなかった案: スプリント実行計画の側にレーンを書く（レーンの事実が 2 つの計画に分かれる）
- 採らなかった案: 耐久ワークフローが実行中にファイルを読む（ファイルを直すと再生の結果が変わり、落ちた後の続きが記録と食い違う）
- 採らなかった案: 触る場所をレーンの単位のまま（作業の触る場所の和）にする（同じレーンの別の作業だけが触る場所でも I13 が断り、衝突しない作業が直列になる。Value 5 に反する）
- 採らなかった案: `row add`・`ndf lanes set` にも行ごとの触る場所の指定を足す（作業から作った行で足りる。手で足す行は今どおりレーンの触る場所を使う）
- **代償**: 始めるときに 2 種類のファイルを渡す。作成の後にスプリント実行計画のファイルを直しても反映されない。直すときは今どおり `ndf lanes row add`・`row move`・`set` を打つ。行の依存を持つ行はレーン間の `move` で移せない（I37）ので、別のレーンへ移したい作業は新しいスプリント実行計画にして `lane add` で足す。I13 は、行の触る場所を読む分だけ判定が変わる
- 根拠: Value 8「同じ事実を 2 か所に持たない」・Value 3「進行中の作業と人の回答は失われず」・Value 5「並べられる作業は並べて進め」（MVV バージョン 11）

### 決定 5: 作業の依存をワークフローで守るため、行に依存を持たせ、起動の判定と並べ替えの検査に入れる

- **質問**: 作業の依存を行の並びだけで表すか、行の依存として持つか
- **選んだ案**: `row_added` に行の依存（`<レーン>/<行>`）を持たせ、`next_row` の待ち（I36）と `change_errors` の検査（I37）に入れる。書き方はレーンの `after` と同じにする。行の依存は同じレーンの行だけを指すので、前後の鎖（`_order_graph`）には足さない。同じレーンの並びが既に辺になっているためである
- 採らなかった案: 行の並びだけで表す（`row move`・`move` で並びを変えると依存が黙って崩れ、`ndf lanes status` に依存が出ない）
- **代償**: 行の事象に欄が 2 つ増え、決まりの判定が行の依存を読む。I35 と I37 が並びを守るので、ふつうは依存の先が先に終わり、I36 の待ちは並びが崩れたときの守りになる
- 作り方: 自前で作る・標準に倣う
- 比べた候補: PRD1 / PRD2 / PRD3 / LIB1
- 根拠: Value 3「判断の要らない手順は仕組みが進める」（MVV バージョン 11）。PRD1

### 決定 6: 片方の計画だけのときも耐久ワークフローが組むよう、スプリント実行計画だけならレーン 1 つの計画を作る

- **質問**: 片方の計画を書かないとき、耐久ワークフローは何に基づいてワークフローを組むか
- **選んだ案**: スプリント実行計画だけを渡したら、そのスプリント実行計画を指すレーン 1 つの計画を作る（計画名とレーン名はスプリント実行計画の名前、`rules` は空。「入出力のコントラクト」）。作業の数によらず同じに扱い、作業が 1 つでも断らずに計画を作る。並列開発計画だけなら、今どおりレーンの `input`・`rows` から組む。どちらの計画も書かないときは、今どおり `ndf progress new` でスプリントを始める。手順書は、課題のまとまりが 1 つでレーンも 1 つなら、計画を書かずに `ndf progress new` で始めるよう案内する
- 採らなかった案: スプリント実行計画だけのときは conductor が順に起動する（要求の「なぜ困るか」の 3 点目が残る）
- 採らなかった案: 並列開発計画を必ず書かせる（レーン 1 つを包むだけのファイルを毎回書かせる）
- 採らなかった案: 作業 1 つのスプリント実行計画を断って `ndf progress new` へ案内する（同じファイルの形で、作業の数によって受け付けるかが変わる）
- **代償**: 今の `実行計画` は conductor が自分で行を起動していた。この設計では、単独のスプリント実行計画を始めると、conductor はオーガナイザー（`--parallel`）として始め、次の常駐の処理が増える
  - 計画を進める耐久ワークフローのプロセスが計画ごとに 1 本（`ndf lanes start` が切り離して起動する）
  - レーン 1 つにつき、tmux のセッションとその中の conductor が 1 つ
  - マシンでリレーハブが動いていなければ、リレーハブの起動が 1 回。既に動いていれば同じものを使い、増えない
- 根拠: Value 3（MVV バージョン 11）。Value 2「費用が増える仕組みを足すときは、その理由と代わりの案が示される」には、上の代償と採らなかった案で応える

### 決定 7: 2 つの計画が食い違ったまま流さないため、作成の検査で断って何も作らない

- **質問**: 指したスプリント実行計画が無い・どのレーンも指さない・2 つのレーンが同じ計画を指す・同じ名前のファイルが 2 つある・課題が重なるときをどう扱うか
- **選んだ案**: I31〜I34 と今の I19 で断り、ステートマシンを 1 つも残さない（「処理の流れ」のトランザクション）。当たった決まりを `summary` に並べる。`lane add` では、計画に既にあるレーンの `sprint_plan` も合わせて I34 を確かめ、今の `add_lane` と同じく計画の排他（`lock_plan`）の中で判定する。断ったときは `--request` のリクエストも閉じない
- 採らなかった案: 警告して進める（読んでいない計画で流れ、課題が漏れる）
- 採らなかった案: どのレーンも指さないスプリント実行計画を新しいレーンにする（触る場所の重なりを人が見ないまま並列に流す）
- 採らなかった案: 同じ名前のファイルの後の方を採る（先に渡した計画の課題が黙って流れない）
- **代償**: 食い違いを直してから打ち直す手間がかかる
- 根拠: Value 3（MVV バージョン 11）

### 決定 8: 動いている計画を止めずに前の版の実行側を止めるため、形の番号の数を上げず、この版で作る計画の `format` に機能の印を付ける

- **質問**: 今の形で書いた計画、動いている計画のステートマシン、古い版の実行側、進行中の Markdown の `実行計画` をどう扱うか
- **選んだ案**: 次の 5 つにする
  - 並列開発計画のスキーマに `sprint_plan` を足すだけにして `version` を 1 のままにする。事象の欄も足すだけにし、欄の無い古い事象を空として読む
  - この版で作る計画は、行の依存の有無によらず、`created` の `formats` の `format` を `"<durable.FORMAT>+row_after"` にする。前の版の実行側は、`ndf lanes row start` の `format_check` で `format` を自分の整数と等しいかだけで比べるので、この値を見ると `FormatMismatch` で行を起動しない。版を上げた後に戻した場合も、版上げの前から前の版のまま動いているセッションの場合も同じである。前の版は `row move` などの並べ替えでは `format_check` を呼ばないので、並べ替えは通り得る。それでも行を起動できないので、依存の済んでいない作業は始まらない。この版の耐久ワークフローに戻せば、I36 の待ちが依存の順を守る
  - この版の `format_check` は、`format` を `+` で分け、前の部分が自分の番号と等しく、後ろの印がすべて自分の知る機能（この版では `row_after`）なら通す。印の無い整数の `format` は従来の番号として、そのまま通す。番号を上げることと、従来の番号を読めなくすることは別で、この版は従来の番号の計画も読む。照らすのは今の `ndf lanes row start` に加え、行を変える `checked_write`、レーンを変える `add_lane`・`change_lane`・`move_row` である。次に機能を足す版は印を足せば、この版の実行側にその計画を触らせない
  - 行の依存が後から入る経路は `ndf lanes lane add` で `sprint_plan` のレーンを足すときだけである（`row add` と `set` は行の依存を書かない）。足す先の計画が印を持つ（この版で作った）なら、印は作成の時点で既にあるので、`created` を書き直さずにそのまま足す。足す先が印の無い計画（前の版で作り、前の版の耐久ワークフローが進めているかもしれない計画）で、展開した行に行の依存が 1 つでもあれば、`add_lane` は同じ排他（`lock_plan`）の中で何も書かずに断り、その作業を新しい計画で始めるよう案内する。前の版の `created` は後から書き換えられず、前の版は `created` の後の事象から形の番号を読まないので、ほかに前の版を止める方法が無いためである。行の依存を持たない `sprint_plan` のレーンは、印の無い計画にも足せる
  - Markdown の `実行計画` は、この版からは読まない。読む仕組みは、もともとコードに無かった（conductor が手順書を見て手で読んでいた）。進行中の表は、新しい手順書（`sprint-plan.md`）の「Markdown の表から移す」の手順で conductor がスプリント実行計画へ移す（下の表）。この手順は変更履歴の移行の手順にも載せる

| 順 | conductor が行うこと |
| ---: | --- |
| 1 | まだマージしていない行の課題を作業として書く。マージ済みの行は書かず、マージ済みの行への依存も外す（もう満たされているため） |
| 2 | 動いているスプリントの課題は、移した計画にまだ入れずに控えておく（スプリントのステートマシンが持っているため）。そのスプリントへの依存も、作業の `after` に書くか外すかを決めずに控えておく |
| 3 | 動いているスプリントが終わるのを待つ。終わったら、スプリントの結果と課題ごとの Pull Request がマージされたかを `gh` で確かめる |
| 4 | マージされた課題は移した計画に入れず、その課題への依存を外す。中止か失敗で終わり、マージされていない課題は、移した計画へ作業として戻し、控えた依存も元どおり書く |
| 5 | 移した計画を `ndf lanes start` で始める |

- 採らなかった案: `version` を 2 に上げて移行のコマンドを置く（変える欄が無く、移すものが無い）
- 採らなかった案: `format` の整数を上げて前の実行側を止め、新しい版は新しい整数だけを読む（今の版で動いているすべての計画を、新しい版が起動できなくなる。Value 3 に反する）
- 採らなかった案: 行の依存を持つ計画だけに印を付ける（後から `lane add` で行の依存が入った計画を、前の版が止めずに起動する）
- 採らなかった案: `created` に別の欄（`requires`）で要る機能を記録する（前の版は読まないので、前の版を止められない）
- 採らなかった案: Markdown の表を読んで JSON に変える移行のコマンドを置く（表は conductor が手で書いた形で、列の値の書き方が揃っていない。読む仕組みを足すと、旧い形を読み続ける互換の仕組みになる）
- **代償**: 古い NDF が `sprint_plan` を持つ計画のファイルを読むと、「新しいバージョン」ではなく「形が違う」と断る。この版で作った計画は、行の依存を持たなくても、前の版の実行側では行を起動できない。前の版で作った計画には、行の依存を持つ `sprint_plan` のレーンを足せない。進行中の Markdown の表は、conductor が 1 回移す手間がかかる
- 根拠: Value 4「普及のフェーズに入るまで、後方互換は求めない」・Value 3（MVV バージョン 11）

### 決定 9: 計画の記録を 1 か所にするため、閉じるときの投稿と見直しの表をやめ、ステートマシンに寄せる

- **質問**: `実行計画` の「見直し」の表と、閉じるときに最後の PR へ全文を投稿してファイルを消す手順を残すか
- **選んだ案**: やめる。見直しの理由は `ndf lanes row add`・`row move`・`row cancel`・`set`・`move` の `--reason` が事象に残す。進み具合と変更の理由は `ndf lanes status` が出す（`changes`。「入出力のコントラクト」）。「変更重複」の表も、レーンの中の行は 1 つずつ流れ、レーンの間は I13 が断るので置かない。計画のファイルは、conductor が計画の記録の保存先（`.ndf/parallel/<計画名>/`）に置く。この保存先は今の契約（`plugins/ndf/contracts/domains/ndf-files.json` の `parallel`。コミットしない記録で、片付けで消える）が持ち主と消す時点を決めているので、計画の片付けで一緒に消える。区切りで止めた計画を `start` で再開するときも同じファイルを渡せる。利用者がほかの場所に置いたファイルは NDF の保存先の外なので、NDF は消さない
- 採らなかった案: 投稿を残す（同じ事実を PR のコメントとステートマシンの 2 か所に持ち、並列開発計画には無い手順で形が揃わない）
- 採らなかった案: `init` の後に計画のファイルをすぐ消す（区切りで止めた後の `start` に、同じファイルが要る）
- **代償**: 振り返りが読む先が PR のコメントから `ndf lanes status` へ変わる
- 根拠: Value 8「同じ事実を 2 か所に持たない」・Value 6「NDF が作業で生んだものは役目を終えると自動で片付き」（MVV バージョン 11）

### 決定 10: 名前を揃える範囲を、確定仕様を含む今も読まれる文書にし、リリース済みの変更履歴と保管した記録は直さない

- **質問**: どの文書の名前を直すか
- **選んだ案**: 次の文書を直す。手順書のファイル `execution-plan.md` は中身を書き直すので `sprint-plan.md` へ改名する。確定仕様のファイル名は変えない
  - 手順書（`plugins/ndf/skills/`）
  - 確定仕様（`docs/specifications/`）。10 系の時代の確定仕様も、計画の名前だけを直す。当時の計画の形（Markdown の表・バンドルの行・見直しの表）の説明は書き換えない。そのため、名前を直した箇所が当時の Markdown の表を指すと分かるよう、各ファイルで最初に出る箇所を「スプリント実行計画（当時は Markdown の表）」と書く
  - 用語集
  - 契約の説明とその生成文書
  - 利用者向けの文（`README.md`・`docs/ndf-parallel-model.md`・コードのメッセージとコメント）
- 採らなかった案: 10 系の時代の確定仕様は直さない（受け入れ条件 1 が、確定仕様で 2 つの計画を指す名前が揃うことを求める。旧い名前は用語集の「廃止した語」から引けるので、直しても記録を読む人は旧い名前から新しい項目へたどれる）
- 採らなかった案: 10 系の時代の確定仕様の計画の形の説明まで、新しい JSON の形に書き換える（当時の振る舞いの記録でなくなり、当時の表にしか無い項目が今の JSON でも使えると読める）
- 採らなかった案: `CHANGELOG.md` も直す（リリース済みの版の変更点を書き換える）
- **代償**: 確定仕様の差分が増える。直さない文書には旧い名前が残る。直さない文書は `CHANGELOG.md`・`docs/archive/`・`docs/ndf-12-survey/`・`scripts/ndf-next-parity/` の記録・過去の会話を写したテストのデータである
- 根拠: Value 14・Value 11（MVV バージョン 11）

## 影響と危険

- **働く範囲**: NDF を導入したすべてのリポジトリ。2 つの計画の書き方と `ndf lanes` の引数が変わる
- **プロジェクトごとに違うもの**: 無い。計画の中身は計画のファイルが持ち、プロジェクト別の設定は足さない。`ndf lanes init`・`start`・`lane add` には、スプリント実行計画のファイルを受け取る位置引数を足す（「入出力のコントラクト」）
- **当たるモード**: 計画はモードの上の層で、どのモードのスプリントにも同じに効く。スプリントのモードは今どおり作業の `args` かスプリントの判定が決める
- **動いている計画**: 欄を足すだけで形の番号を上げないため、今の版で動いている計画（`.ndf/parallel/` の計画とその耐久ワークフロー）は今の版のまま流れる
- **古い版の実行側**: 決定 8 のとおり、この版で作る計画は `format` の印を持ち、前の版の実行側はその計画の行を起動しない。この版の実行側は、知らない印を持つ計画を断り、印の無い従来の計画はそのまま動かす
- **進行中の Markdown の表**: 決定 8 の移す手順で、conductor がスプリント実行計画へ移す
- **同じファイルを触る別の変更**: 名前の変更は約 100 ファイルに及ぶ。マージの前にベースを取り込み、衝突した箇所は同じ置き換えを当て直す。#4517 の設計（モード判定の基準の見直し。 https://github.com/devbasex/ai-plugins/issues/4517 ）は、Markdown の `実行計画` のモードの列と並列開発計画の行の `judgments` を前提にしている。この設計のスプリント実行計画は `judgments` を持たないので、#4517 を作り直すときに合わせる
- **廃止した語の検査**: 用語集で `実行計画` を廃止した語にすると、今の検査（`checks/words.py`）は、廃止した語を含むすべての出現に当てる。新しい名前の「スプリント実行計画」も、別の分野の正しい語の「テスト実行計画」や SQL の実行計画も当たる。この設計では、用語集の項目に `deprecated_except`（廃止した語を含んでも当てない語の並び）を足し、検査は次の 2 つに当たる出現を外す
  - 用語集の項目の名前（`term`）。廃止した語を含む項目の名前は、どれも外す
  - その項目の `deprecated_except` の語。スプリント実行計画の項目には「テスト実行計画」「SQL の実行計画」「クエリの実行計画」を書く

  確かめる代表例は次のとおりである。「スプリント実行計画を書く」「テスト実行計画を見直す」「SQL の実行計画を読む」は当たらない。「実行計画を書く」は当たる。ほかの言い回しで一般の語として使うときは、インラインコードで囲む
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
| スプリント実行計画 | 課題のまとまりごとのスプリントを作業として並べる JSON の計画。計画全体の目標を `goal` に書き、作業ごとに課題・触る場所・先に終わる作業を書く | 意味の変更（旧い名前を「廃止した語」に載せる） |
| 並列開発計画 | 同時に進めるレーンの一覧と、レーンに共通の決まりを書く JSON の計画 | 意味の変更（旧い名前を「廃止した語」に載せる） |
| 計画の作業 | スプリント実行計画に並べる 1 件。課題のまとまり 1 つを流すスプリント 1 つで、耐久ワークフローがレーンの行として起動する | 意味の変更 |
| 行の依存 | レーンの行が持つ、先に終わる行の並び（`<レーン>/<行>`）。作業の依存を展開した値 | 追加 |

## テスト設計

| 受け入れ条件・不変条件 | どの振る舞いで縛るか | どう壊したら落ちるべきか |
| --- | --- | --- |
| 受け入れ条件 1（名前） | 完了判定で、直す範囲（決定 10）を下の「名前の確かめ方」で探し、0 件を返す（テストにしない） | 範囲の文書に旧い名前を 1 か所残すと 1 件以上を返す |
| 受け入れ条件 2（形） | 空文字列を含む触る場所（`[""]`）と形の違う名前を、2 つのスキーマが同じに断る。空の触る場所（`[]`）は、2 つのスキーマが同じに通す | スプリント実行計画のスキーマの触る場所を独自の定義に書き換えて空文字列を通すか空の並びを断ると、並列開発計画と結果が食い違って落ちる |
| 受け入れ条件 3（組む） | 並列開発計画とスプリント実行計画を `init` に渡すと、`status` にレーン・作業の名前・行の依存が出る | `row_added` に作業の名前か依存を書かないと、`status` の欄が空になって落ちる |
| 受け入れ条件 3・I36 | `next_row` に、依存の先の行が終わっていない行を先頭の未着手の行として渡すと（レーンの行の並びを直接組んで渡す）、`waiting_after` にその行の依存が入り、`wakeable_lanes` に出ない | `next_row` が行の依存を読まないと、`waiting_after` が空になって落ちる |
| I31・I32・I33・I34 | 決まりごとに、当たる計画を渡すと断り、ステートマシンが 1 つも残らない。I34 は、同じ名前の 2 つのファイル、`lane add` で既にあるレーンと同じ `sprint_plan` を指すレーンも含む。`lane add --request` で断ると、リクエストが開いたまま残る | 検査を書き込みの確定の後へ回すと、断った後にステートマシンが残って落ちる |
| I35 | ファイルの並びが B・A・C で B が C の後のとき、行が A・C・B に並ぶ | ファイルの並びのまま行にするか、`static_order()` の出力の順にすると落ちる |
| I37 | 行が A・B・C で C が A に依存するとき、A の `row cancel`、A を C の後ろへ動かす `row move`、C を A より前へ動かす `row move`、A と C のレーン間の `move` を断り、A を B と C の間へ動かす `row move` は通す | `change_errors` が行の依存を読まないと、断る操作が通って落ちる。依存の先を後ろへ動かす操作をすべて断ると、A を B と C の間へ動かす操作が断られて落ちる |
| 決定 6 | スプリント実行計画だけを渡すと、計画名とレーン名がその名前のレーン 1 つの計画ができる。続けてファイルを渡すと、`init` でも、計画が既にある `start` でも、何も作らずに断る | 1 つ目のファイルを並列開発計画としてだけ読むと、形が違うと断って落ちる |
| I13（作業の触る場所） | 「並列開発計画（変える箇所）」の A1・A2・B の例で、I13 が断らない。B の触る場所を `src/` にすると、A2 との組で断る | `_touch_errors` がレーンの触る場所の和だけで比べると、例で断って落ちる |
| 決定 8 | `sprint_plan` を使わない今の形の計画と、欄の無い古い事象と、整数の `format` の計画が今どおり読めて起動する。この版で作った計画の `format` は `+row_after` の印を持つ。知らない印を持つ計画は、`row start` と行の変更を断る。整数の `format` の計画へ行の依存を持つ `sprint_plan` のレーンを `lane add` すると、何も書かずに断る | 新しい欄を必須として読むか整数の `format` を断ると、古い計画が起動できずに落ちる。印を行の依存の有無で付け分けると、依存の無い計画に足した後も印が無く落ちる |
| 入出力（版の検出） | スプリント実行計画と並列開発計画のそれぞれで、`version` を読める版より大きくすると `precondition` を返す | 版の確かめをスキーマの検査の後へ回すと、`PlanInputError` になって落ちる |
| 廃止した語の検査 | 「影響と危険」の代表例が、当たる・当たらないのとおりになる | `deprecated_except` か項目の名前を外さないと、「スプリント実行計画」に当たって落ちる |

**名前の確かめ方（受け入れ条件 1）。** 旧い名前の `実行計画` は新しい名前の「スプリント実行計画」と別の分野の語に含まれ、用語集は「廃止した語」の欄に旧い名前を持つ。そのため、単純な検索ではなく、次の 2 つで確かめる。

1. 決定 10 の範囲から用語集（`docs/glossary/`・`docs/glossary.md`）を除いたファイルで、`git grep -nP '(?<!スプリント)(?<!テスト)実行計画|並列の計画' -- <範囲>` を打つ。当たった行のうち、次の 2 つだけは残してよく、件数から除いて行ごとに報告する。それ以外が 0 件なら合格である
   - インラインコードで囲んで旧い名前として示す箇所（「`実行計画`」など）
   - 別の分野の語として使う箇所（「SQL の実行計画」など。「影響と危険」の `deprecated_except` の語）
2. 用語集は、`glossary.json` の全項目の文字列のうち、`deprecated` と `deprecated_except` の値を除いたものを `jq` で取り出し、手順 1 と同じ式で探す。当たった箇所から手順 1 と同じ 2 つの例外を除き、残りが 0 件なら合格である。「スプリント実行計画」は式の否定の後読み（`(?<!スプリント)`）で当たらず、`deprecated_except` の語（「SQL の実行計画」など）は例外で外れるので、用語として残った旧い名前だけが数えられる

## 設計の結果

| 課題 | 扱い | 統合先 | 触るファイル |
| --- | --- | --- | --- |
| #4550 | 実装する | — | `plugins/ndf/contracts/workflow/sprint-plan.schema.json`（新設）、`plugins/ndf/contracts/workflow/parallel-plan.schema.json`、`plugins/ndf/src/ndf/progress/plan/__init__.py`、`plugins/ndf/src/ndf/progress/plan/cli.py`、`plugins/ndf/src/ndf/progress/lane/__init__.py`、`plugins/ndf/src/ndf/progress/lane/types.py`、`plugins/ndf/src/ndf/progress/lane/fold.py`、`plugins/ndf/src/ndf/progress/lane/rules.py`、`plugins/ndf/src/ndf/checks/words.py`、`plugins/ndf/src/ndf/domains/records/glossary_decide.py`、`plugins/ndf/tests/progress/test_plan.py`、`plugins/ndf/tests/progress/test_lane.py`、`plugins/ndf/tests/progress/test_plan_run.py`、`plugins/ndf/src/ndf/domains/hooks/guards/full_test.py`、`plugins/ndf/src/ndf/domains/hooks/guards/stop_wait.py`、`plugins/ndf/src/ndf/domains/worktree/mainlock.py`、`plugins/ndf/contracts/domains/branch-flows.json`、`plugins/ndf/contracts/domains/env.json`、`plugins/ndf/contracts/schemas/ndf-settings/pace.schema.json`、`plugins/ndf/docs/contracts/env.md`、`plugins/ndf/docs/contracts/ndf-settings.md`、`plugins/ndf/tests/domains/docrebuild/test_docrebuild_select.py`、`scripts/measure/ai-branching.py`、`plugins/ndf/skills/issue-plan-strategy/SKILL.md`、`plugins/ndf/skills/issue-plan-strategy/references/sprint-plan.md`（新設）、`plugins/ndf/skills/issue-plan-strategy/references/execution-plan.md`（削除）、`plugins/ndf/skills/issue-plan-strategy/references/parallel-plan.md`、`plugins/ndf/skills/requirements-design/references/document-roles.md`、`plugins/ndf/skills/development-workflow/SKILL.md`、`plugins/ndf/skills/development-workflow/references/agent-layers.md`、`plugins/ndf/skills/development-workflow/references/asking.md`、`plugins/ndf/skills/development-workflow/references/context-window.md`、`plugins/ndf/skills/development-workflow/references/loop.md`、`plugins/ndf/skills/development-workflow/references/parallel-checks.md`、`plugins/ndf/skills/development-workflow/references/parallel-cross-repo.md`、`plugins/ndf/skills/development-workflow/references/parallel.md`、`plugins/ndf/skills/development-workflow/references/parallel-work.md`、`plugins/ndf/skills/development-workflow/references/relay.md`、`plugins/ndf/skills/implementation-plan/SKILL.md`、`plugins/ndf/skills/backlog-refinement/references/milestones.md`、`plugins/ndf/skills/out-of-scope/SKILL.md`、`plugins/ndf/skills/out-of-scope/references/issue-target.md`、`plugins/ndf/skills/progress-tracking/SKILL.md`、`plugins/ndf/skills/pr/SKILL.md`、`plugins/ndf/skills/release/references/release-steps.md`、`plugins/ndf/skills/worktree/references/ndf-settings.md`、`README.md`、`docs/ndf-parallel-model.md`、`docs/specifications/ndf-agent-layers-unattended-run.md`、`docs/specifications/ndf-approval-gate-names.md`、`docs/specifications/ndf-ask-guard.md`、`docs/specifications/ndf-branch-flow-declaration.md`、`docs/specifications/ndf-context-restart-policy.md`、`docs/specifications/ndf-development-document-roles.md`、`docs/specifications/ndf-development-loop-limits.md`、`docs/specifications/ndf-document-rebuild-default-launch.md`、`docs/specifications/ndf-estimate.md`、`docs/specifications/ndf-execution-plan-and-parallel-capacity.md`、`docs/specifications/ndf-lane-idle-conductor.md`、`docs/specifications/ndf-loop-human-answer-delivery.md`、`docs/specifications/ndf-loop-selection-touch-estimate.md`、`docs/specifications/ndf-parallel-cross-repo-lane.md`、`docs/specifications/ndf-parallel-durable-lane-launch.md`、`docs/specifications/ndf-parallel-empty-requests-and-settled-gates.md`、`docs/specifications/ndf-parallel-helper-confirmed-gate-and-launch-wait.md`、`docs/specifications/ndf-parallel-issue-bundles.md`、`docs/specifications/ndf-parallel-lane-end-and-verify-close.md`、`docs/specifications/ndf-parallel-lane-prod-stage-and-dropped-issues.md`、`docs/specifications/ndf-parallel-machine-plan-limit.md`、`docs/specifications/ndf-parallel-organizer-long-wait.md`、`docs/specifications/ndf-parallel-organizer.md`、`docs/specifications/ndf-parallel-other-repo-lanes-and-outside-plan.md`、`docs/specifications/ndf-parallel-plan-ledger.md`、`docs/specifications/ndf-parallel-sprint-design-gate-and-helper-reused-answers.md`、`docs/specifications/ndf-production-release-record.md`、`docs/specifications/ndf-reading-check-before-approval-gate.md`、`docs/specifications/ndf-rebuild-measure.md`、`docs/specifications/ndf-rebuild-scripted-flow.md`、`docs/specifications/ndf-relay-multi-session-supervisor.md`、`docs/specifications/ndf-release-approved-commit.md`、`docs/specifications/ndf-release-deploy-without-version-number.md`、`docs/specifications/ndf-release-via-cd.md`、`docs/specifications/ndf-repo-assumptions-check.md`、`docs/specifications/ndf-review-units-and-refactoring-timing.md`、`docs/specifications/ndf-shared-venv-and-relay-ls-failure.md`、`docs/specifications/ndf-sprint-final-check-scope.md`、`docs/specifications/ndf-state-home-by-owner.md`、`docs/specifications/ndf-supervise-base-sync.md`、`docs/specifications/ndf-training-optout-rewrite.md`、`docs/specifications/ndf-work-during-approval-wait-and-business-hours.md`、`docs/specifications/ndf-workflow-development-loop.md`、`docs/specifications/README.md`、`docs/glossary/glossary.json`、`docs/glossary.md`、`docs/glossary/ndf-parallel.md`、`docs/glossary/ndf-relay.md`、`docs/glossary/ndf-workflow.md`、`docs/glossary/ndf-branch-strategy.md` |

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
| LIB1 | Python 標準ライブラリ `graphlib.TopologicalSorter` | Python 3.14.4（3.9 から） | PSF | Python の版に従う | 無し | 一部を満たす。輪のときの `CycleError` を返し、今の I21 の検査も使う。並べられる作業どうしの順は約束しないので、行の並べ方は「処理の流れ」のとおり自前で決める | https://docs.python.org/3/library/graphlib.html （2026-11-29）・`uv run --frozen --project . python --version` |
| LIB2 | jsonschema | 4.26.0（固定。最新も 4.26.0） | MIT | 2026-01-07 | 無し | 満たす。今の計画の検査（`contracts.schema_errors`）が使う | https://pypi.org/pypi/jsonschema/json （2026-11-29） |
| LIB3 | DBOS | 3.4.0（固定。最新は 3.7.0、2026-11-24） | MIT | 2026-10-28（3.4.0） | 無し | 満たす。耐久ワークフローの基盤で、この設計は使い方を変えない | https://pypi.org/pypi/dbos/json （2026-11-29） |

調べた量: 候補 7 件・取得の試み 9 回。
