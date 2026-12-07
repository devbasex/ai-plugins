# 工程「要求と受け入れ条件」: 要求仕様書のパスを作業の結果から工程へ渡し、手で終えずに次へ進める実装計画（#4974）

受け入れ条件のハッシュ値: #4974=f3f24aa0c4a4

## 関連リンク

- 要求仕様: [issue-4974-requirements.md](./issue-4974-requirements.md)
- 設計書: [issue-4974-design.md](./issue-4974-design.md)（詳細設計は設計書の「どこを変えるか」に畳んだ）
- モード: standard（スプリントの入力の値。課題が 2 件のスプリントなので、実装計画は省けない）

## 修正対象

設計書の「どこを変えるか」の表からコピーした。

| ファイル | 変える中身 |
| --- | --- |
| `plugins/ndf/contracts/worker/kinds.json` | 作業種別 `requirements` の `outputs` を `["requirements_docs"]` にする |
| `plugins/ndf/src/ndf/contracts/internal.py` | 定数 `CONVERTED_AT_END`（要素は `REQUIREMENTS_DOCS` の 1 つ）を置く |
| `plugins/ndf/src/ndf/core/worker_outcome.py` | `_output_gap` が、`CONVERTED_AT_END` にある名前には結果の形だけを当てる |
| `plugins/ndf/src/ndf/progress/plan_runs.py` | `finished` が文脈の形の検査から外すキーを、`CONVERTED_AT_END` への所属で決める |
| `plugins/ndf/src/ndf/progress/gate/entry.py` | `_outputs_of` が、結果の形で `type` が `array` の名前の見本を `["<値>"]` にする |
| `plugins/ndf/tests/core/test_worker_outcome.py` | キーが無い・文字列 1 つ・組の並び・要求仕様書でないパスの並びの欠けと、パスの並びが通ることを足す |
| `plugins/ndf/tests/progress/gate/test_gate_work.py` | `requirements` に `--require-output requirements_docs` が渡る期待にし、見本が並びの形になることを足す |
| `plugins/ndf/tests/progress/test_sprint_templates.py` | 要求の工程を `ok` と `gate` の結果で流し、工程が完了することを足す |

## タスク分解

分け方と順番の理由:

- 種類が不具合なので、今は落ちる再現のテストを最初に置く（Task 1）。再現のテストは、`ok` と `gate` の 2 つの経路で工程が完了しないことを示す。Task 2 と Task 3 の両方がそろうと通る
- Task 2（作業の定義と起動指示の見本）と Task 3（必須の出力の確かめ）は、触るファイルが重ならない。どちらを先にしてもよい
- Task 2 を先にする。必須の出力の名前が作業の定義に載らないと、Task 3 の確かめが働く経路にそもそも入らないためである

### Task 1: 要求の工程が `ok` と `gate` の結果で完了しないことを再現する

- **対象ファイル:** `plugins/ndf/tests/progress/test_sprint_templates.py`
- **変更内容:** 作業の担当がパスの並びを outputs に書いた結果を `ok` と `gate` で返し、プランの結果を経て要求の工程が完了し、記録にパスと SHA-256 が載ることを確かめるテストを足す。今は `足りない出力: requirements_docs` などで失敗する
- **満たす受け入れ条件:** 1、2
- **進め方:** 失敗するテストを書き、落ちる理由が要求仕様書の「事象」と同じことを確かめる。通すのは Task 2・3

### Task 2: 作業種別 `requirements` の必須の出力に要求仕様書のパスの一覧を載せ、見本を並びの形にする

- **対象ファイル:** `plugins/ndf/contracts/worker/kinds.json`、`plugins/ndf/src/ndf/progress/gate/entry.py`、`plugins/ndf/tests/progress/gate/test_gate_work.py`
- **変更内容:** `requirements` の `outputs` に `requirements_docs` を載せる。起動指示の見本の値を、結果の形の `type` が `array` の名前では `["<値>"]` にする（名前ごとの分岐は書かない）
- **満たす受け入れ条件:** 3
- **進め方:** `test_gate_work.py` の期待を逆にして落とす → 作業の定義と `_outputs_of` を直して通す → 整理

### Task 3: 必須の出力の確かめで、工程の終わりで変換するキーには結果の形だけを当てる

- **対象ファイル:** `plugins/ndf/src/ndf/contracts/internal.py`、`plugins/ndf/src/ndf/core/worker_outcome.py`、`plugins/ndf/src/ndf/progress/plan_runs.py`、`plugins/ndf/tests/core/test_worker_outcome.py`
- **変更内容:** 定数 `CONVERTED_AT_END` を置き、`_output_gap` と `finished` がその所属で扱いを決める。欠けの形（`kind` が `output`）と呼び出し元は変えない
- **満たす受け入れ条件:** 4、5、6
- **進め方:** 欠けの 4 つの形とパスの並びが通ることのテストを書いて落とす → 定数と 2 つの関数を直して通す → 既存の要求の工程のテスト（受け入れ条件 6 の前提の確認の 6 件）が通ることを確かめる → 整理

## レビューの単位

分け方の理由: 1 つの課題を 1 つの単位にした。見込みの差分は 300 行ほどで目安の 400 行に収まる。#5140 の単位とは触るファイルが重ならず、依存も無いので、並列に流れる。

| 単位 | 含むタスク | 満たす受け入れ条件 | 見込みの差分の行数 | 実行順 | 先に要る単位 | マージの順 | 実際の行数 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 要求仕様書のパスの一覧を必須の出力にする | Task 1・2・3 | 4974:1・4974:2・4974:3・4974:4・4974:5・4974:6 | 300 | 1 | 無し | 1 |  |

## 並列と直列

| 実行順 | この実行順の単位 | 並列に流れる単位（依存が無く、触るファイルが重ならない） | 直列に残す依存と理由 |
| --- | --- | --- | --- |
| 1 | 要求仕様書のパスの一覧を必須の出力にする | 要求仕様書のパスの一覧を必須の出力にする: 準備と所属の照合（#5140）、まとめの解決（#5140）、出力の検査と番号の置き換え（#5140）、照会の待ち（#5140）、移送と設計書を探す番号（#5140）、開き直しと手順書（#5140） | 無し |

## リファクタリングの時機

| 時機 | 対象 | 理由 |
| --- | --- | --- |
| 実装の前（準備のリファクタリング） | しない | 触るファイルの行数は `worker_outcome.py` 190 行・`plan_runs.py` 276 行・`gate/entry.py` 912 行・`internal.py` 308 行・`kinds.json` 28 行。同じファイルを触るタスクの割合は 0（どのファイルも 1 タスクだけが触る）。覆うテストは `test_worker_outcome.py` 14 件・`test_gate_work.py` 49 件・`test_sprint_templates.py` 20 件。`gate/entry.py` は 1000 行に近いが、変えるのは `_outputs_of` の見本の値の組み立てだけで、足す行は数行に収まる |
| 実装の中 | 各タスクで行う | `tdd-cycle` のリファクタリングのステップ |
| スプリントの終わり（cross-refactoring） | 工程の終わりで変換する要求仕様書のパスの一覧の扱い（`contracts/internal.py` の `CONVERTED_AT_END` と、#5140 が変える `progress/requirements_stage.py` の `converted`） | 2 つの課題が、作業の結果の値を工程の終わりで文脈の値へ変える処理を別々の場所で変える。同じ形の扱いが 2 か所に分かれていないかを、両方がそろった後に見る |

## 完了の定義

- [ ] 受け入れ条件（1〜6）をすべて満たし、条件ごとに確かめ方と結果が対応している
- [ ] 範囲のテスト（`test_sprint_templates.py`・`test_gate_work.py`・`test_worker_outcome.py`・`test_requirements_stage.py`）が通る
- [ ] 実装の確かめの段階（`quality-gates`）の証跡がそろっている
