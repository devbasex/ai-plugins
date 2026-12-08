# 工程「要求と受け入れ条件」: 要求仕様書のパスを作業の結果から工程へ渡し、手で終えずに次へ進める（#4974）

これまで、作業の担当（worker）が要求仕様書のパスの一覧を結果ファイルに書いても、工程へ届かずに失敗していた。この設計では、そのパスの一覧を作業種別 `requirements` の必須の出力にする。作業の結果を受け取る段階では、パスの一覧をパスの文字列の配列として検査する。工程の終了時には、これまでどおりパスと SHA-256 の組に変換し、文脈に記録する形（`stage-outputs`）で検査する。この設計は工程の終了時の検査を変えない。必須の出力にするだけでは直らない理由と、採らなかった案は「今の姿」と「決定の記録」にある。

## 今の姿

何が起きたか・目的・受け入れ条件は要求仕様書（[issue-4974-requirements.md](./issue-4974-requirements.md)。要求の正）にある。この文書は「どう解くか」と「なぜその解き方か」だけを書く。

この文書でいう「スプリントの文脈」は、1 つのスプリントの工程の間で受け渡す値の集まりである。対象の Issue の番号（`issues`）や、要求仕様書のパスと SHA-256 の組（`requirements_docs`）などを持つ。形は `contracts/workflow/context.schema.json` が定める。工程が終わると出力が文脈へ重ねて書かれ、後の工程は文脈から入力を読む。

「プラン」は、工程が流す手順の並びである。作業の実行（`ndf worker run`）もその 1 つの手順で、工程はプランの実行の結果（`run-….json`）から工程の出力を取り出す。

次の図は、これまで要求仕様書のパスが通っていた経路である。

```mermaid
graph TD
    W[作業の担当が結果ファイルを書く] --> R[作業の実行が必須の出力を確かめる]
    R -->|作業種別の定義に名前が無いので落ちる| P[プランの結果]
    P --> F[工程の終わりの検査がパスと SHA-256 の組にする]
    F --> C[スプリントの文脈]
```

根本原因は 2 つ重なっていた。**どちらも、変える場所は「作業の実行が必須の出力を確かめる」箇所の周りである。**

| # | これまでの状態 | 結果 |
| --- | --- | --- |
| 1 | 作業種別の定義（`contracts/worker/kinds.json`）の `requirements` の `outputs` が空だった | `ndf worker run` に `--require-output` が渡らず、結果ファイルの値は工程へ渡らなかった。起動指示には「結果ファイルに必ず入れる outputs: 無し」と出ていた |
| 2 | 必須の出力の形の検査（`core/worker_outcome.py` の `_output_gap`）は、結果の形に加えてスプリントの文脈の形も当てていた | 文脈の `requirements_docs` はパスと SHA-256 の組なので、作業の担当が書くパスの文字列の並びは必ず「形が違う」になる |

2 は、1 だけを直すと現れる。2026-12-07 に今のコード（コミット 7c143e01e）で、必須の名前に `requirements_docs` を渡して確かめた出力は次のとおりである。

```text
require_outputs({'status':'ok', ..., 'outputs':{'requirements_docs':['issues/issue-5-requirements.md']}}, ['requirements_docs'])
→ gaps: 作業の結果ファイルの outputs の値の形が違う: requirements_docs/0: 'issues/issue-5-requirements.md' is not of type 'object'
```

この 2 つの原因に関わる箇所が、ほかに 2 つある。

- プランの結果から工程の出力を取る側（`progress/plan_runs.py` の `finished`）は、`requirements_docs` だけを文脈の形の検査から外している。「工程の終わりで変換する値には文脈の形を当てない」という規則が、この 1 か所にしか無かった
- 起動指示の見本（`progress/gate/entry.py` の `_outputs_of`）は、どの必須の出力にも文字列の `"<値>"` を置いていた。並びを返す出力でも文字列の形に見える

## 文脈と制約

- 作業の結果のうち工程へ渡すのは、必須の名前で確かめを通った値だけである（結果ファイルに書いた値をそのまま渡さない）
- 作業の担当は SHA-256 を書かない。組にするのは工程の終わりの検査（`progress/requirements_stage.py`）である（#4735）
- 工程の出力の検査の規則（Issue ごとのパスがあるか、ファイルを読めるか）は変えない（要求仕様書の対象範囲）
- 層は `contracts` → `adapters` → `core` → `progress` の順で、`core` は `progress` を読まない
- 工程の定義と文脈の約束（`contracts/workflow/`）は変えない

## 解き方の全体像

この設計では、作業種別の定義に名前を 1 つ足し、文脈の形を当てない値の一覧を 1 か所に置いて、2 つの検査がそれを読む。

```mermaid
graph TD
    K[作業種別の定義に requirements_docs を足す] --> P[起動指示が必須の出力として示す]
    K --> R[作業の実行がパスの並びを確かめて渡す]
    L[終わりで変換する値の一覧] --> R
    L --> S[プランの結果を取る側]
    R --> F[工程の終わりの検査は今のまま]
```

この設計の後は、次のように動く。

- 作業の担当がパスを書き忘れるか違う形で書くと、作業の欠けとして返る。作業を再実行すれば直る
- 判断を求めて承認された作業も、確かめを通ったパスの並びが工程へ届く
- 受け渡しの仕組み（必須の名前・欠け・承認の後の引き継ぎ）は既にあるので、新しい経路は作らない

## 構成要素

| 要素 | 責務 | この変更 |
| --- | --- | --- |
| 作業種別の定義（`contracts/worker/kinds.json`） | 作業ごとの入力と必須の出力 | `requirements` の `outputs` に `requirements_docs` を置く |
| 終わりで変換する値の一覧（`contracts/internal.py`） | 作業が返す形と文脈の形が違うキーを持つ | 新しく置く。要素は `requirements_docs` の 1 つ |
| 必須の出力の確かめ（`core/worker_outcome.py`） | 欠けと形の違いを作業の欠けにする | 一覧のキーには、結果の形（`result.schema.json` の `$defs/outputs`）だけを当てる |
| プランの結果の受け取り（`progress/plan_runs.py`） | 工程の定義の出力だけを取り、形を確かめる | 同じ一覧を読む |
| 起動指示の組み立て（`progress/gate/entry.py`） | 必須の出力の名前と見本を書く | 見本の値の形を、出力の定義の型に合わせる |

```mermaid
graph TD
    K[作業種別の定義] --> G[起動指示の組み立て]
    K --> W[必須の出力の確かめ]
    I[終わりで変換する値の一覧] --> W
    I --> S[プランの結果の受け取り]
```

## 入出力のコントラクト

変わるのは作業種別 `requirements` の起動と結果の受け取り方だけである。`ndf` のコマンドの引数の定義、結果 JSON の形、工程の出力の形は変わらない。

| 項目 | これまで | この設計の後 |
| --- | --- | --- |
| `ndf worker run` の引数 | `--require-output` なし | `--require-output requirements_docs` |
| 起動指示の行 | 「結果ファイルに必ず入れる outputs: 無し」 | 「結果ファイルに必ず入れる outputs: requirements_docs」と、値を並びで書く見本 |
| `ok` でパスの並びがある | 出力から落ち、工程が `bad_report` | 工程へ渡り、工程の終わりの検査が SHA-256 を添える |
| `ok` でキーが無いか、文字列の並びでない | 工程が `bad_report` | 作業の結果が `stopped`（`incomplete`）。`gaps` に `kind` が `output`、`name` が `requirements_docs` |
| `gate` でパスの並びがある | 承認の後に `足りない出力: requirements_docs` | 承認の後に工程へ渡る |

## 処理の流れ

```mermaid
sequenceDiagram
    participant A as 作業の担当
    participant R as 作業の実行
    participant S as 工程
    A->>R: 結果ファイル（status と outputs）
    alt パスの並びがそろう（ok）
        R->>S: outputs.requirements_docs
        S->>S: Issue ごとのパスを確かめ、SHA-256 を添えて記録
    else 欠けか形の違い（ok）
        R-->>S: stopped（incomplete）と欠け
    else 判断を求めた（gate）
        R-->>S: gate（確かめを通った値と、通らなかった名前）
        S->>S: 承認の後、通った値で上の確かめへ進む
    end
```

作業種別の定義・起動指示の組み立て・終わりで変換する値の一覧は、起動の前か確かめの中で読む定義なので、上の図に含めない。プランの結果の受け取りは、作業の実行から工程への矢印の中にある。

通らなかった名前がある `gate` を承認した場合は、今と同じく `足りない出力: requirements_docs` で失敗する。受け入れ条件 4・5 が作業の欠けとして返すよう求めるのは `ok` の結果だけなので、この設計は `gate` のこの扱いを変えない。続けるには、決定 2 の代償と同じく、conductor が `ndf progress retry` で作業をやり直すか、`ndf progress finish --output` で正しい並びを渡して工程を終える。

## 決定の記録

### 決定 1: パスの一覧を工程へ届けるため、作業種別 `requirements` の必須の出力にする

- 質問: 作業の結果のパスの一覧を、どの経路で工程へ渡すか
- 選んだ案: `kinds.json` の `requirements` の `outputs` に `requirements_docs` を置く。今ある必須の出力の経路（引数・欠け・承認の後の引き継ぎ・起動指示の行）を使う
- 理由: 名前を 1 つ置くだけで、受け渡し・書き忘れの扱い・起動指示の食い違いの 3 つが同じ定義から直る。工程の定義の `outputs` が約束している値を、作業の定義だけが持っていなかった
- 採らなかった案: 結果ファイルの `outputs` をすべて工程へ渡す（確かめていない値が後の工程へ入る。今の経路が確かめた値だけを渡す理由に反する）
- 採らなかった案: 工程が `issues/` を調べてパスを組み立てる（中止した前の試行のファイルと今の成果物を見分けられない）
- 代償: パスを書き忘れた作業は、要求仕様書を書き終えていても欠けになり、作業の再実行か手での終了が必要になる
- 根拠（MVV バージョン 11）: Value 7「不具合が根本原因から直される」の「現象が出た場所ではなく根本原因の場所で直す」に当たる。現象は工程の終わりで出るが、原因は作業種別の定義の欠けにあるので、定義を直す。Value 3「同じ手順は毎回同じ結果になる」の「判断の要らない手順（検査など）は仕組みが進める」にも当たる。パスの書き忘れを conductor が手で救わず、作業の実行が欠けとして検出する

### 決定 2: 作業が返す形で確かめられるように、終わりで変換するキーには文脈の形を当てない

- 質問: パスの文字列の並びが文脈の形（パスと SHA-256 の組）の検査で落ちるのを、どこで解くか
- 選んだ案: 「作業が返す形と文脈の形が違うキー」の一覧を `contracts/internal.py` に置く。必須の出力の確かめ（`core/worker_outcome.py`）とプランの結果の受け取り（`progress/plan_runs.py`）の両方が、この一覧を読む。一覧のキーは結果の形（`result.schema.json` の `$defs/outputs`）で確かめる
- 理由: 結果の形は `requirements_docs` を要求仕様書のパスの文字列の並びと定義している。並びの要素は、文脈の定義の `$defs/requirements_path`（`issues/issue-<番号>-requirements.md` の形の文字列。パターンは既にあり、この設計では足さない）である。そのため、文字列 1 つ・組の並び・要求仕様書でないパスの並びは、どれも結果の形の確かめで欠けになり、受け入れ条件 5（パスを並べたもの以外の値は未完了で止める）をそのまま満たす。同じ例外は `plan_runs.py` に 1 か所あるので、コピーせずに 1 つにする
- 採らなかった案: 文脈の形が文字列の並びも受けるようにする（変換していない値が文脈へ入れるようになり、後の工程が 2 つの形を読むことになる）
- 採らなかった案: 作業の担当に SHA-256 まで書かせる（担当はハッシュを書かないという約束を変え、書いた値と内容の食い違いが生まれる）
- 採らなかった案: 作業の実行で組に変換する（変換は `progress` の層にあり、`core` から呼べない。変換が 2 か所になる）
- 代償: 空の並びや、Issue の一部だけの並びは作業の段階では通る。工程の終わりの検査（`progress/run.py` の `_finish_stage`）が今と同じく断り、工程は `bad_report` で失敗する。続けるには、conductor が次のどちらかを打つ。`ndf progress retry` で作業をやり直すか、`ndf progress finish --output` で正しい並びを渡して工程を終える。受け入れ条件 4・5 の形は作業の欠けとして返る。この 2 つの形はそれと違い、工程の失敗として止まる
- 根拠（MVV バージョン 11）: Value 11「重複と冗長が無い」の「同じ規則・定数・処理は 1 か所にまとまり、ほかはそこを参照する」に当たる。`plan_runs.py` だけにあった例外を一覧へ移し、2 つの検査が同じ一覧を読む。Value 8「正しいデータ構造で作られる」の「業務の規則は、コードだけでなくデータの制約（スキーマ）でも守る」にも当たる。作業が返す値の形は結果の形の定義で確かめ、コードに形の判定を書き足さない

### 決定 3: 担当が見本を写して違う形を書かないように、見本の値の形を出力の定義の型に合わせる

- 質問: 起動指示の見本が、並びを返す出力にも文字列の `"<値>"` を示すのをどうするか
- 選んだ案: 見本の組み立て（`_outputs_of`）が結果の形（`$defs/outputs`）の型を読む。型が並びのキーは `["<値>"]`、ほかは今と同じ `"<値>"` にする
- 理由: 必須の出力にした後で見本のとおり文字列を書くと、作業の欠けになって再実行が必要になる。型は定義にあるので、キーの名前ごとの分岐を足さずに済む
- 採らなかった案: 見本を変えない（作業の説明の文は「並べる」と求めるのに、見本は文字列で、指示の中の食い違いが形を変えて残る）
- 採らなかった案: `requirements_docs` だけ見本を書き分ける。`plan_omitted`（作業種別 `implementation-plan` が返す、実装計画を省いた Issue の番号の並び）も並びを返す必須の出力なので、同じ問題が残る。キーが増えるたびに分岐も増える
- 代償: `progress` の層の起動指示の組み立てが、作業の結果の形の定義（`contracts/schemas/result.schema.json`）を読むようになる。結果の形の定義を変えると起動指示の見本も変わるので、定義を変える人は起動指示のテストの期待も合わせて直す必要がある
- 根拠（MVV バージョン 11）: Value 3「同じ手順は毎回同じ結果になる」の「判断の要らない手順（起動の組み立てなど）は仕組みが進めるので、結果が実行ごとにばらつかない」に当たる。見本を定義から作れば、作業の担当が見本をコピーしたときの形が毎回同じになる。Value 7「不具合が根本原因から直される」の「形を変えて戻ってこない」にも当たる。指示の中の食い違いを残すと、必須の出力にした後で同じ不具合が別の形で出る

## 影響と危険

- **働く範囲**: NDF を利用するどのリポジトリでも働く
- **プロジェクトごとに違うもの**: 無し（作業の定義と結果の形は NDF が持つ）
- **当たるモード**: 要求の工程を持つ `standard`・`light`・`operation`・`documentation`
- **進行中のスプリント**: 作業の定義は起動のときに読むので、更新の後に流す要求の工程から働く。保存した記録の形は変わらない
- **既存のテスト**: `tests/progress/gate/test_gate_work.py` は、`requirements` に `--require-output` が無いことを確かめている。期待を逆にする
- **同じスプリントの別の変更**: [#5140 の設計](./issue-5140-design.md) は工程の終わりの検査を変える。この設計はそこへ値を届ける側で、触るコードのファイルは重ならない

### 代表のリポジトリでの振る舞い

| 代表のリポジトリ | 設定の要点 | 直した後に起きること | この種類で扱えなくなること |
| --- | --- | --- | --- |
| Web サービス | テストと CI を持つ | 要求の工程が手で終えずに完了する | 無し |
| モバイルアプリ | ストアへの申請でリリースする | 同上 | 無し |
| 業務文書だけ | テストを持たず `documentation` を使う | 同上 | 無し |

### このリポジトリだけの事情

- 無し（作業の定義と検査は、利用先の設定に依らず同じ値で働く）

## テスト設計

| 受け入れ条件 | どの振る舞いで縛るか | どう壊したら落ちるべきか |
| --- | --- | --- |
| 1 | `requirements` の作業が `ok` でパスの並びを返すと、プランの結果を経て要求の工程が完了し、記録にパスと SHA-256 が載る | 作業の定義の `outputs` を空へ戻す。必須の出力の確かめが文脈の形を当てるように戻す |
| 2 | `gate` でパスの並びを返し、承認すると、工程が完了して同じ記録が載る | `gate` の結果に確かめを通った値を載せないようにする |
| 3 | `requirements` の起動指示に、必須の出力の名前と並びの見本が載り、「無し」の行が無い | 作業の定義から名前を外す。見本を文字列へ戻す |
| 4 | `ok` でキーの無い結果は `incomplete` になり、`gaps` に `requirements_docs` が載る。工程の失敗の種類は `bad_report` でない | 欠けの追加を外し、`ok` のまま工程へ渡す |
| 5 | 文字列 1 つ・組の並び・要求仕様書でないパスの並びは、どれも同じ欠けになる | 一覧のキーの形の検査を丸ごと飛ばす |
| 6 | パスの欠けやファイルの欠けは、今と同じく工程を完了にしない | 既存の検査のテスト（`tests/progress/test_requirements_stage.py`）が落ちる変更を入れる |

## どこを変えるか

詳細設計はこのセクションに畳んだ（新設する関数は 0、シグネチャを変える関数は 0）。この設計で新しく置くのは定数 1 つで、変える関数は責務か失敗の扱いだけを変える。

| ファイル | 変える中身 | 決定 |
| --- | --- | --- |
| `plugins/ndf/contracts/worker/kinds.json` | `requirements` の `outputs` を `["requirements_docs"]` にする | 決定 1 |
| `plugins/ndf/src/ndf/contracts/internal.py` | 定数 `CONVERTED_AT_END`（作業が返す形と文脈の形が違うキーの集まり。要素は `REQUIREMENTS_DOCS` の 1 つ）を置く | 決定 2 |
| `plugins/ndf/src/ndf/core/worker_outcome.py` | `_output_gap`: これまでは、どの名前にも結果の形（`OUTPUTS_SCHEMA`）と文脈の形（`internal.CONTEXT`）の両方を当てていた。この設計では、`internal.CONVERTED_AT_END` にある名前には結果の形だけを当て、ほかの名前は今のまま両方を当てる。返す欠けの形（`kind` が `output`）と、呼び出し元の `require_outputs`・`_gate_outputs` は変えない | 決定 2 |
| `plugins/ndf/src/ndf/progress/plan_runs.py` | `finished`: 文脈の形の検査から外すキーを、`internal.REQUIREMENTS_DOCS` との比較から `internal.CONVERTED_AT_END` への所属に変える。外す対象は今と同じ | 決定 2 |
| `plugins/ndf/src/ndf/progress/gate/entry.py` | `_outputs_of`: 見本の値を、結果の形（`$defs/outputs`）でその名前の `type` が `array` なら `["<値>"]`、ほかは今と同じ `"<値>"` にする。型は `contracts.load_schema` で読んだ結果の形から取り、名前ごとの分岐を書かない | 決定 3 |
| `plugins/ndf/tests/core/test_worker_outcome.py` | 受け入れ条件 4・5 の欠け（キーが無い・文字列 1 つ・組の並び・要求仕様書でないパスの並び）と、パスの並びが通ることを足す | 決定 2 |
| `plugins/ndf/tests/progress/gate/test_gate_work.py` | `requirements` に `--require-output requirements_docs` が渡ることへ期待を逆にする。起動指示の見本が並びの形になることを足す | 決定 1・3 |
| `plugins/ndf/tests/progress/test_sprint_templates.py` | 要求の工程を `ok` と `gate` の結果で流し、プランの結果を経て工程が完了することを足す（受け入れ条件 1・2） | 決定 1 |

定数を `contracts/internal.py` に置く理由:

- `core/worker_outcome.py` と `progress/plan_runs.py` の両方から読める層は `contracts` だけである
- 層の向きは `contracts` → `adapters` → `core` → `progress` である
- `REQUIREMENTS_DOCS` も同じファイルにある

`_outputs_of` の型の読み方:

- 名前が結果の形に無いときと、`type` が並びでないときは、今と同じ `"<値>"` にする
- 結果の形を読めないときは、起動指示の組み立てが `contracts.ContractError` で止まる。今の `contracts.schema_errors` と同じ扱いである
- 形の定義はリポジトリに同梱する。読めないのは配布が壊れたときである

## 設計の結果

| 課題 | 扱い | 統合先 | 触るファイル |
| --- | --- | --- | --- |
| #4974 | 実装する | — | `plugins/ndf/contracts/worker/kinds.json`、`plugins/ndf/src/ndf/contracts/internal.py`、`plugins/ndf/src/ndf/core/worker_outcome.py`、`plugins/ndf/src/ndf/progress/plan_runs.py`、`plugins/ndf/src/ndf/progress/gate/entry.py`、`plugins/ndf/tests/core/test_worker_outcome.py`、`plugins/ndf/tests/progress/gate/test_gate_work.py`、`plugins/ndf/tests/progress/test_sprint_templates.py` |

## 未確認のまま残ること

| 項目 | 内容 |
| --- | --- |
| 実際のスプリントでの完了 | 手で終えずに要求の工程が完了することは、リリースの後に `standard` のスプリントを 1 本流し、`ndf progress show` の記録で分かる |

## 外部の調査

省く: NDF の中の作業の定義と検査の食い違いを直す変更で、プロジェクトの中の取り決めだけで形が決まる
