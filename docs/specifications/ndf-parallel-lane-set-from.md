# 並列開発計画: 2 本以上のレーンの変更を 1 回で記録する `ndf lanes set --from`

## 概要

**`ndf lanes set --from <変更のファイル>` は、複数のレーンの `after` と触る場所を 1 回で変える。** すべての変更を当てた後の計画に検査を 1 回だけかけ、通れば 1 つのトランザクションで記録する。重なる 2 本のレーンの順序を、途中の状態を作らずに入れ替えられる（ https://github.com/devbasex/ai-plugins/issues/5299 ）。

例: 触る場所が重なるレーン A・B があり、B の後に A が動く（A の `after` が B を含む）とする。A を先にするには、A の `after` から B を外し、B の `after` に A を入れる。1 本ずつ変えると、途中の状態がどちらかの規則に当たる（A だけ変えると I13、B だけ変えると I21）。変更のファイルに 2 本の新しい `after` を書いて渡せば、入れ替えた後の状態だけを検査し、2 本とも記録される。

オーガナイザーの操作の手順は [parallel.md](../../plugins/ndf/skills/development-workflow/references/parallel.md)、コマンドの引数は [commands.md](../../plugins/ndf/docs/contracts/commands.md) の `ndf lanes set` にある。この文書は、決定の理由・常に成り立つ条件・入出力の形を持つ。同じスプリントで足した一覧の扱いは [ndf-parallel-merge-files.md](ndf-parallel-merge-files.md) にある。

### 構成要素と責務

| 要素 | 責務 |
| --- | --- |
| [`progress/plan/cli_parser.py`](../../plugins/ndf/src/ndf/progress/plan/cli_parser.py) | `set` の位置引数 `lane`（任意）と `--from`（`dest="from_file"`）の定義。`commands.md` と `lanes.args.schema.json` はここから `ndf check --write-spec` が作る |
| [`progress/plan/cli.py`](../../plugins/ndf/src/ndf/progress/plan/cli.py) | 引数の排他を確かめ、変更のファイルを書き込みのトランザクションの前に読む（`_read_changes`）。`_cmd_set` が `change_lanes` を呼ぶ |
| [`progress/plan/__init__.py`](../../plugins/ndf/src/ndf/progress/plan/__init__.py) | `change_lanes`（本体）と、その 1 件の場合を呼ぶ `change_lane` |
| [`progress/lane/rules.py`](../../plugins/ndf/src/ndf/progress/lane/rules.py) | `ordered_since` が、同じ `batch` の変更をまとめて当てる |
| [`contracts/workflow/parallel-plan.schema.json`](../../plugins/ndf/contracts/workflow/parallel-plan.schema.json) | 変更のファイルの形（`$defs/lane_changes`） |

## 用語

レーン・行・`after`・触る場所・オーガナイザー・耐久ワークフロー・リクエスト・重なりの知らせの定義は用語集（[docs/glossary/ndf-parallel.md](../glossary/ndf-parallel.md)）にある。この文書では次の言葉も使う。

| 言葉 | 意味 |
| --- | --- |
| 変更のファイル | `--from` に渡す JSON。レーンごとの新しい `after` と触る場所を並べる |
| 一括の変更 | 1 回の `set --from` で記録した 2 件以上の `lane_changed`。同じ `batch` を持つ |

## 背景

`ndf lanes set` は 1 本のレーンを変えるたびに計画の検査をかけていた。2026-12-06 の並列開発計画 p9 では、レーン lphase を lcrefac と i2884 の前へ出すために、触る場所を一時的に変えるなど 4 手の回避が必要だった。回避の途中で計画が進むと、同時に動いてはいけないレーンが起動しうる。

### 決定と理由

| 決定 | 理由 | 採らなかった案 |
| --- | --- | --- |
| 複数のレーンを 1 回で変える形にし、検査は全変更を当てた後に 1 回かける | 入れ替えの前後の状態はどちらも検査を通るので、途中を作らずに移れれば足りる。3 本以上の入れ替えや `after` の組み替えにも使える。データベースの遅延制約（トランザクションの終わりに検査する）と同じ考え方である | 「A を B の前へ出す」専用の操作（鎖の途中を含むと意味が決まらない）・検査を一時的に止める引数（迂回の口が残る） |
| 新しいサブコマンドを足さず、`set` に `--from` を足す | どちらも「レーンの触る場所と `after` を書く」同じ仕事で、書き込み元・理由・リクエストの扱いも同じである | `set-many` などの新しい動詞（同じ仕事の入口と引数の定義が 2 つになる） |
| 複数のレーンは JSON ファイルで渡し、スキーマで確かめる | 可変個の `--after` を複数のレーンで繰り返すと、引数の解析がどのレーンの値かを決められない。`lane add` の `lane.json` と同じ読み方（`read_doc`）を使える | `--lane A --after x y --lane B --after z` の繰り返し |
| 1 本の変更も `change_lanes` を通し、`change_lane` は 1 件の場合を呼ぶ薄い関数として残す | 検査・確かめ・追記の手順を 1 か所にし、1 本の `set` と同じ断り方を同じ関数で保つ。既存のテストが `change_lane` を直接呼び、変えずに通すことで退行が無いことを確かめる | `change_lane` を残して別の関数を書く（手順が 2 つになる） |

## 対象範囲

- 変えられるのは、レーンの触る場所と `after` だけである。行の移動は `ndf lanes move` で行う
- 検査の規則（I13・I21）は変えない
- 1 本だけを変える今の `ndf lanes set` の入力・結果・断り方は変えない

## 仕様

### コマンド

```text
ndf lanes set <計画> <レーン> [--touches <場所>...] [--after <先>...] --reason <理由> [--request <リクエスト>]
ndf lanes set <計画> --from <変更のファイル> --reason <理由> [--request <リクエスト>]
```

| 引数 | 内容 |
| --- | --- |
| `lane`（位置・任意） | 1 本のレーンを変える形。`--from` とは同時に渡せない |
| `--from <ファイル>` | 複数のレーンの変更を持つ JSON ファイル。`lane`・`--touches`・`--after` とは同時に渡せない |
| `--reason` | 変えたすべてのレーンのイベントに同じ文を書く |
| `--request` | この操作で対応する、計画上の開いているリクエストのキー。書き込みの前に開いていることを確かめ、全レーンの変更と同じトランザクションで 1 回だけクローズを記録する。断ったときはクローズも残らない。リリース承認のリクエスト（回答を記録する種類）は、レーンの変更では閉じない（`ndf lanes answer` で回答する） |

`lane` と `--from` の両方を渡すか、どちらも渡さないと、引数の誤り（`PlanInputError`）として断る。

### 処理の流れ

```mermaid
sequenceDiagram
    participant O as オーガナイザー
    participant C as ndf lanes set
    participant P as 計画の記録
    O->>C: --from 変更のファイル
    C->>C: 引数の排他と形を確かめる（トランザクションの前）
    C->>P: 計画のロックを取り、一覧を同期して読み直す
    C->>C: レーンの有無・重複・変える値・リクエストを確かめ、作業の名前を行のキーへ置き換える
    C->>P: 変更前の計画の検査を 1 回
    C->>P: 全レーン分の lane_changed と、リクエストのクローズを追記
    C->>P: 変更後の計画の検査を 1 回
    C-->>O: 変更前に無かった誤りがあれば断る（トランザクションを戻す）、無ければ通る
```

- 変更のファイルは、書き込みのトランザクションを開く前に読む。SQLite の `BEGIN IMMEDIATE` は保存先全体の書き込みを排他するので、ファイルを読む間ほかのレーンの記録を待たせないためである
- 可否は、変更後の誤りから変更前の誤りを除いた差で決める。変更と無関係に計画に既にある誤りでは断らない
- 次のとき `model.Refused` で断り、どのレーンも記録しない: 並びが空・同じレーンが 2 回ある・計画に無いレーンがある・変える値が無い件がある・開いていないリクエストやリリース承認のリクエストを指す・`after` の作業の名前を行のキーへ置き換えられない・変更後の検査に変更前に無い誤りがある
- 断る理由には、新しく当たった検査の誤りの文を載せる。I13 なら規則の名前と触る場所が重なる行の組、I21 なら規則の名前と輪の道筋で、1 本の `set` が断るときと同じ文である
- ロックの直後の一覧の同期と、`after` を書いたレーンの足した組の手放しは、[ndf-parallel-merge-files.md](ndf-parallel-merge-files.md) にある

### 常に成り立つ条件

- 別の接続から読める計画は、変更前の状態か全レーンを変えた後の状態だけである。耐久ワークフローとレーンの conductor は別の接続から読むので、途中の状態で行を起動しない
- 断った操作の後には、どのレーンの `lane_changed` も、リクエストのクローズも残らない
- 変えたレーンごとに `lane_changed` が 1 つ書かれ、値と同じ理由が載る

### 一括の変更の境目

コミットした後の記録を 1 件ずつ再生する処理には、途中の状態が現れる。重なりの観測が使う `rules.ordered_since` は、前回の比較の後に 2 つの行の間に前後の鎖が一度でもできたかを、`after` の変更を当てながら調べる。一括の変更を 1 件ずつ当てると、JSON の中の順番だけで意図に無い鎖が途中に現れ、知らせを開き直すかが変わってしまう。

- `change_lanes` は、2 件以上のとき、全件の `lane_changed` の中身に同じ `batch`（操作ごとの識別子）を入れる。1 件のとき（位置引数の形と、`--from` で 1 件だけ渡す形）は入れない
- 畳み込みは `scope_log` の各要素（`ScopeChange.batch`）に `batch` を写す
- `ordered_since` は、同じ `batch` を持つ連続した変更をまとめて当て、まとめの後でだけ鎖を調べる。`batch` を持たない変更は 1 件ごとに調べる

## データ・設定

### 変更のファイル

```json
{
  "changes": [
    {"lane": "lphase", "after": ["lrelstuck", "lhookfree"]},
    {"lane": "lcrefac", "after": ["lmac", "lphase"]},
    {"lane": "i2884", "after": ["lphase"]}
  ]
}
```

| 欄 | 内容 |
| --- | --- |
| `changes` | 1 件以上の並び。順序は書き込みの順になる |
| `changes[].lane` | 計画のレーンの名前（必須）。同じ名前を 2 回書かない |
| `changes[].after` | 新しい `after` の並び。空の並びで空にする。書かなければ変えない。値の形は `--after` と同じで、レーンの名前・`<レーン>/<行>`・`<レーン>/<作業の名前>` を書ける。作業の名前は記録の前に行のキーへ置き換える |
| `changes[].touches` | 新しい触る場所の並び。書かなければ変えない |

- 形は計画のスキーマの `$defs/lane_changes` にある（コードでは `plan/files.py` の `LANE_CHANGES_SCHEMA`）。`additionalProperties` は `false` で、各件は `after` と `touches` の少なくとも 1 つを持つ
- 版（`version`）を持たない。`read_doc` はファイルの先頭に整数の `version` があるときだけ版を比べる。読める版以下なら知らない欄として `PlanInputError`、読める版より新しければ `InternalError`（`precondition`）で、どちらも書き込みの前に断る
- JSON として読めないファイル・形の違うファイルは `PlanInputError` で断る

### 結果

| 場合 | 結果 JSON |
| --- | --- |
| 通った（`--from`） | 状態 `ok`。要約に変えたレーンの名前を並べる。`metrics.changes` はレーンの名前 → そのレーンへ入力した値 |
| 通った（位置引数で 1 本） | 従来と同じ。`metrics.changes.after`・`metrics.changes.touches` に入力した値を直接置く |
| 断った | 状態 `stopped`。理由は「処理の流れ」のとおり。どのレーンも記録されない |

`metrics.changes` は入力した値（作業の名前を行のキーへ置き換える前の値）を返し、記録の `lane_changed` には置き換えた後の値を書く。

| 置き場 | `lcrefac` の `after`（`refactor-docs` はレーン `lphase` の行 `r2` の作業の名前） |
| --- | --- |
| 結果の `metrics.changes.lcrefac.after` | `["lmac", "lphase/refactor-docs"]` |
| 記録の `lane_changed` の `after` | `["lmac", "lphase/r2"]` |

## セキュリティ

`--from` の変更のファイルで断るときは、計画に無いレーンや `after` の先を、入力の値でなく変更の位置（`changes[<i>].after[<j>]`）と誤りの種類で書く。形の誤りも、場所と規則の名前だけで返す。取り違えて貼った認証情報を拒否の文に載せないためで、計画の検査へは計画にある名前だけが届く。位置引数の形は、従来どおり入力の値を載せる。

## 運用

- 入れ替えるときは、入れ替える全レーンの新しい `after` を書く。今の並びは `ndf lanes status` で読める
- 変えた後は `ndf lanes status <計画>` で `after` が入れ替わったことを見る

## テスト観点

- 触る場所が重なる A・B（B → A）で、2 本の `after` を入れ替える変更を 1 回で渡すと入れ替わり、触る場所は変わらない
- p9 の事象と同じ形の計画（lphase・lcrefac・i2884 に相当する 3 本）で、触る場所を変えずに 1 回で入れ替えられる
- 一括の変更を JSON の中で順番を逆にして渡しても、`ordered_since` の結果と知らせを開き直すかが同じになる
- 別の接続から読めるのは変更前か全レーンを変えた後の状態だけで、断った操作の後にどの `lane_changed` も残らない
- 変更後の状態が I13 か I21 に新しく当たると断り、理由に規則の名前と重なる行の組か輪の道筋が載る。変更前から I13 に当たる無関係な組がある計画では、その組に触れない一括の変更が通る
- 変えたレーンごとに `lane_changed` が 1 つ書かれ、同じ理由が載る
- 計画に無いレーン・同じレーンの 2 回・`lane` と `--from` の両方かどちらも無い引数で断る
- `--request` を付けた一括の変更が通るとクローズが 1 回だけ記録され、断るとリクエストが開いたまま残る
- 例をそのまま保存した変更のファイルが読める。`version` を書いたファイルは書き込みの前に断る
- `<レーン>/<作業の名前>` を書いたとき、`metrics.changes` は入力した値、記録は行のキーになる。位置引数の結果はレーンの名前の階層を持たない
- 位置引数で 1 本を渡す既存の `set` のテストが変更なしで通る
- `ndf lanes set` の説明に `--from` と変更のファイルの形が載り、`ndf check` の生成物の検査が通る

## 関連リンク

- 起点の Issue: https://github.com/devbasex/ai-plugins/issues/5299
- 実装の Pull Request: https://github.com/devbasex/ai-plugins/pull/5379
- PostgreSQL の遅延制約: https://www.postgresql.org/docs/current/sql-set-constraints.html
