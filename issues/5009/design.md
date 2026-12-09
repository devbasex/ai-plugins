# ndf progress show: 失敗した工程の原因を工程の一覧の項目に載せる（#5009）

これまで、`ndf progress show` の工程の一覧の項目は、失敗の事象が持つ原因（種類と説明）をコピーせず、理由（`reason`）も空だったため、一覧だけを読んだ監視する側は原因が記録されていないと読み違えていた。この設計では、一覧の 1 行を作る処理が、工程の今の状態を決めた事象の中身から原因を取り出し、状態が失敗のときだけ項目の `cause`（種類と説明）に載せる。記録の形と保存先は変えない。採らなかった案は「決定の記録」にあり、外部の調査は省いた（理由は末尾）。

## 今の姿

何が起きたか・目的・受け入れ条件は要求仕様書（[issue-5009-requirements.md](requirements.md)。要求の正）にある。この文書は「どう解くか」と「なぜその解き方か」だけを書く。

変えるのは、工程の一覧の 1 行を作る処理と、その出力の規約の 2 か所である。太枠が変える箇所である。

```mermaid
graph TD
    E["スプリントの事象<br/>failed の payload.cause"] --> F["畳み込み<br/>model.fold"]
    F --> R["工程の今の状態<br/>RowState（payload を持つ）"]
    R --> W["一覧の 1 行<br/>command.py の _row"]:::chg
    W --> S["出力の規約<br/>progress.result.schema.json"]:::chg
    classDef chg stroke-width:3px
```

設計に要る今の構造は次のとおりである。

| 点 | 今の構造 | 根拠 |
| --- | --- | --- |
| 失敗の事象 | 状態を `failed` にする事象で、中身は `{"cause": {"kind": …, "detail": …}, "step": …}`。理由の欄は持たない | [plugins/ndf/src/ndf/progress/run.py](../../plugins/ndf/src/ndf/progress/run.py) の `_failed_with` |
| 工程の今の状態 | 状態を持つ事象だけで畳み込み、最後の事象の状態・時刻・理由・中身（`payload`）を持つ。状態を持たない事象（`outputs_recorded` など）は畳み込みに入らないので、失敗のままなら中身は最後の失敗の事象のものである | [plugins/ndf/src/ndf/progress/model.py](../../plugins/ndf/src/ndf/progress/model.py) の `fold`・`RowState`、[contracts/workflow/progress.json](../../plugins/ndf/contracts/workflow/progress.json) の `events` |
| 状態を `failed` にする事象 | `failed` の 1 種類だけで、`pending`・`running` から移る。`failed` から出る事象（打ち直しの `retry` など）は別の状態にする | `progress.json` の `events` |
| 一覧の 1 行 | 理由（`reason`）はコピーするが、中身はコピーしない。同じ関数を `ndf progress new` も使う | [plugins/ndf/src/ndf/progress/command.py](../../plugins/ndf/src/ndf/progress/command.py) の `_row` |
| 出力の規約 | `items` の要素に `cause` は無い。規約の文書は結果のスキーマから生成する | [plugins/ndf/contracts/schemas/io/progress.result.schema.json](../../plugins/ndf/contracts/schemas/io/progress.result.schema.json)、[plugins/ndf/docs/contracts/commands.md](../../plugins/ndf/docs/contracts/commands.md)（`ndf check --write-spec` が作る） |

受け入れ条件 6 の前提（既存のテストが通ること）を、2026-12-01 に確かめた。`uv run --frozen --project . --all-extras pytest plugins/ndf/tests/progress -q -n 4 -k show` で 40 件が通った。

## 文脈と制約

- 失敗の事象の書き方と履歴（`metrics.history`）の形は変えない（要求仕様書の「含まない」）
- 失敗の事象の理由（`reason`）の欄は埋めない（要求仕様書の「含まない」）
- `ndf lanes status` などほかのコマンドの出力は変えない（要求仕様書の「含まない」）
- 原因の説明は記録された文をそのまま出し、切らない（前提 1）
- 今のキーと値は変えない。足すのは `cause` の 1 つだけである（受け入れ条件 6）

## 解き方の全体像

この設計では、一覧の 1 行を作るときに、工程の今の状態を決めた事象の中身を次のように読む。

```mermaid
graph TD
    A{"工程の状態は<br/>failed か"} -->|いいえ| N["cause は null"]
    A -->|はい| B{"中身の cause は<br/>kind と detail の<br/>文字列を持つか"}
    B -->|いいえ| N
    B -->|はい| C["cause は<br/>kind と detail"]
```

この設計では、次のようになる。

- 状態が失敗の工程の項目にだけ、最後の失敗の原因（種類と説明）が載る。2 回失敗した工程は 2 回目の原因になる
- 打ち直して状態が失敗でなくなった工程と、1 度も失敗していない工程の `cause` は `null` になる
- 原因の無い・形の違う古い記録でも `cause` を `null` にするだけで、`ndf progress show` は失敗しない
- `ndf progress new` も同じ 1 行の作り方を使うので、作った直後の一覧の `cause` はすべて `null` になる

## 入出力のコントラクト

| 項目 | 変わる規約 |
| --- | --- |
| 名前 | `ndf progress show <ID>`（同じ 1 行を返す `ndf progress new` も） |
| 出力 | `items` の要素に `cause`（object か null）が増える。object は `kind`（string）と `detail`（string）の 2 つだけを持つ |
| 失敗の形 | 変わらない。原因が読めないときは `cause` を `null` にし、終了コードも結果の `status` も変えない |
| 互換性 | 足すだけで、今のキー（`stage`・`phase`・`state`・`label`・`at`・`reason`・`gates`・`outputs`）と値は変わらない |
| 置く場所と検査 | `progress.result.schema.json` の `items` の要素の `properties` に `cause` を足し、`ndf check --write-spec` で `commands.md` を作り直す。生成の食い違いと、スキーマに無いキーを返す出力は、CI の既存の規約の検査がこれまでも落としている。この変更では CI に手を入れない |

## 決定の記録

### 決定 1: 履歴を探さずに済むよう、工程の今の状態を決めた事象の中身から原因を取り出す

- **質問**: 「最後の失敗の原因」を、どの記録から取り出すか
- **選んだ案**: 畳み込んだ工程の今の状態（`RowState`）が持つ中身から取り出し、状態が `failed` のときだけ載せる。状態を `failed` にする事象は `failed` だけなので、失敗のままの工程の中身は最後の失敗の事象の中身である
- 採らなかった案: 履歴（事象の並び）を後ろから探し、最後の `failed` の事象を見つける（畳み込みが既に持つ値をもう一度探すことになり、打ち直した後の工程で古い失敗を拾わないための条件を別に書く必要がある）
- 採らなかった案: 失敗の事象を書くときに理由（`reason`）の欄も埋める（要求仕様書の「含まない」。記録の形を変え、古い記録には効かない）
- **代償**: 将来、状態を `failed` にする事象の種類が増え、その中身が `cause` を持たないときは `null` になる。そのときは事象の定義の側で `cause` を持たせる
- 根拠: Value 8「データ構造は正規化を既定にし、同じ事実を 2 か所に持たない。ほかの置き場（表示・連携先・引継ぎの文書）は正本から作られる」・Value 11「同じ規則・定数・処理は 1 か所にまとまり、ほかはそこを参照する」（MVV バージョン 11）。一覧の項目の原因は、正本の失敗の事象から作る表示である（Value 8）。「工程の今の状態を決めた最後の事象」を選ぶ処理は畳み込みが既に持っているので、履歴を探す処理を別に書かずにそれを使う（Value 11）

### 決定 2: 返りの形を固定するため、載せる原因を種類と説明の 2 つに絞る

- **質問**: 記録された原因の object をそのまま載せるか、決めたキーだけを載せるか
- **選んだ案**: `kind` と `detail` の 2 つだけを持つ object にする。どちらかが文字列でなければ `null` にする
- 採らなかった案: 記録された object をそのまま載せる（原因は `instance`・`retry_after` を持つことがあり、記録の形の変化がそのまま出力の規約に出る。要求仕様書の受け入れ条件 1 が求めるのは種類と説明である）
- **代償**: `instance` と `retry_after` を見たい読み手は、これまでどおり履歴を読む
- 根拠: Value 15「NDF の操作は、Skill の本文の手順だけでなく、`ndf` のコマンドと規約（`plugins/ndf/contracts/`）から同じように呼べる」（MVV バージョン 11）。監視する側の AI やスクリプトは、Skill の本文でなく結果のスキーマ（規約）を頼りに出力を読む。載せるキーを 2 つに決めておけば、規約に書いた形と実際の出力が、記録の形の変化によらず一致し続ける。記録された object をそのまま載せると、規約に書けない形の値が出力に出て、規約から呼ぶ読み手が読み違える

## 影響と危険

- **働く範囲**: 利用先のリポジトリでも働く。スプリントのステートマシンを使うすべての利用先の `ndf progress show` と `ndf progress new` の出力に効く
- **プロジェクトごとに違うもの**: 無い。設定と引数を足さない
- **当たるモード**: スプリントのステートマシンを作るすべてのモード
- **壊れうる箇所と扱い**:
  - 結果のスキーマは `additionalProperties: false` なので、スキーマに `cause` を足さずに出力だけ変えると、結果の検査で落ちる。スキーマ・生成した規約の文書・出力を同じ変更に入れる
  - **移行**: 要らない。記録（失敗の事象）の形と保存先を変えず、表示のときに既にある記録から原因を取り出すだけだからである。古い記録で原因の形が違っても `cause` が `null` になるだけで、書き直す記録は無い。結果のスキーマ（`contracts/schemas/io/progress.result.schema.json`）はコマンドの出力の形を決めるもので、保存された記録の形ではない。`cause` を足しても、書き直す保存データは無い
  - この変更が触る `command.py`・`progress.result.schema.json`・`commands.md` のうち、同じスプリントの #5006（ https://github.com/devbasex/ai-plugins/issues/5006 ）も作り直すのは `commands.md` だけである。#5006 は、レーンの Pull Request の衝突と遅れをオーガナイザーへ知らせる変更である。どちらも `ndf check --write-spec` の生成なので、後にマージする側が生成し直せば食い違いは残らない

### 代表のリポジトリでの振る舞い

| 代表のリポジトリ | 設定の要点 | 直した後に起きること | この種類で扱えなくなること |
| --- | --- | --- | --- |
| Web サービス | スプリントのステートマシンの使い方は種類に依らない | 失敗した工程の一覧の項目に原因が載る | 無し |
| モバイルアプリ | 同上 | 同上 | 無し |
| 業務文書だけ | 同上 | 同上 | 無し |

### このリポジトリだけの事情

- 無し（出力の項目を足すだけで、ai-plugins の運用で決めた値を使わない）

## テスト設計

| 受け入れ条件 | どの振る舞いで縛るか | どう壊したら落ちるべきか |
| --- | --- | --- |
| 1 | 原因（`base_conflict`・「Pull Request がベースブランチと衝突している」）の失敗の事象を持つスプリントで、その工程の項目の `cause` が同じ種類と説明になる | 中身をコピーしないと落ちる |
| 2 | 同じ工程が 2 回失敗し、原因の種類が違うとき、`cause` は 2 回目の種類になる | 最初の失敗を拾うと落ちる |
| 3 | 失敗の後に打ち直して状態が `pending` か `running` か `finished` になった工程の `cause` は `null` | 状態を見ずに中身の `cause` をコピーすると落ちる |
| 4 | 1 度も失敗していない工程の `cause` は `null` | 既定を `null` 以外にすると落ちる |
| 5 | 失敗の事象の中身に `cause` が無い・`cause` が文字列・`kind` か `detail` が文字列でない記録で、`cause` が `null` になり、`show` は `ok` で返る | 形を確かめずに添字で読むと例外で落ちる |
| 6 | 既存の `pytest plugins/ndf/tests/progress -k show` の 40 件がそのまま通り、今のキーと値が変わらない | 既存のキーを消すか値を変えると落ちる |
| 7 | `ndf check --write-spec` の後に `commands.md` の `ndf progress show` の `items` の要素に `cause` が載り、規約の生成の検査が通る | スキーマに足さずに出力だけ変えると、結果の検査で落ちる |

## どこを変えるか

詳細設計はこのセクションに畳む。新設する関数が 1 つ（`_cause`）で、シグネチャを変える関数が 0 のためである。

| ファイル | 変える中身 | 決定 |
| --- | --- | --- |
| `plugins/ndf/src/ndf/progress/command.py` | 関数 `_cause(stage_progress: model.RowState \| None) -> dict[str, str] \| None` を新設する。工程の今の状態から、一覧の項目に載せる原因を作る。**入力**: 畳み込んだ工程の今の状態（まだ事象が無ければ `None`）。**返り**: 状態が `failed` で、中身（`payload`）の `cause` がオブジェクトであり、その `kind` と `detail` がどちらも文字列なら `{"kind": …, "detail": …}`。原因の説明は切らずにそのまま返す。それ以外は `None`。**異常系**: 例外を上げない。中身が `None`・`cause` が無い・`cause` がオブジェクトでない・`kind` か `detail` が文字列でないときは、`isinstance` で確かめて `None` を返す（添字で読まない） | 決定 1、決定 2 |
| `plugins/ndf/src/ndf/progress/command.py` | `_row` の責務を変える（シグネチャは変えない）。**変える前**: 工程の定義と今の状態から、`stage`・`phase`・`state`・`label`・`at`・`reason`・`gates`・`outputs` の 8 つのキーを持つ 1 行を返す。**変えた後**: 同じ 8 つのキーと値に、`cause`（`_cause(stage_progress)` の返り）を足した 1 行を返す。`ndf progress new` と `ndf progress show` は同じ `_rows` を通るので、どちらにも載る | 決定 1、決定 2 |
| `plugins/ndf/contracts/schemas/io/progress.result.schema.json` | `items` の要素の `properties` に `cause` を足す。型は `object` か `null` で、`object` は `kind`（string）と `detail`（string）を必須とし、`additionalProperties: false` にする | 決定 2 |
| `plugins/ndf/docs/contracts/commands.md` | `ndf check --write-spec` で作り直す。手で書かない | 決定 2 |
| `plugins/ndf/tests/progress/test_progress_show_cause.py`（新設） | テスト設計の受け入れ条件 1〜5 を縛る。スプリントのステートマシンに失敗の事象（中身の `cause` を変えたもの）・打ち直しの事象を書いてから `ndf progress show` の結果の `items` を読む。受け入れ条件 6 は既存の `-k show` のテスト、7 は CI の規約の検査で確かめる | 決定 1、決定 2 |

## 設計の結果

| 課題 | 扱い | 統合先 | 触るファイル |
| --- | --- | --- | --- |
| #5009 | 実装する | — | `plugins/ndf/src/ndf/progress/command.py`、`plugins/ndf/contracts/schemas/io/progress.result.schema.json`、`plugins/ndf/docs/contracts/commands.md`、`plugins/ndf/tests/progress/test_progress_show_cause.py`（新設） |

## 外部の調査

省く: 既存の出力へ、既に記録している値を 1 つ足す既存の形の延長で、形はプロジェクトの中の取り決め（結果のスキーマと規約の文書）だけで決まる。
