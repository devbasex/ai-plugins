# 工程が止まった結果の欠けと、手で終えた工程の承認の記録（#4857・#5039）

`ndf progress` の工程が `incomplete` で止まったとき、`wait`・`next` が欠けの一覧つきの結果を返すこと。工程「ドキュメントレビュー」を `ndf progress finish` で手で終えたとき、承認の記録を終えた時点で組んで残し、承認資料と承認の回答がそれを読むこと。どちらも、ラウンドの上限で止まった工程から人が復旧する経路で、conductor が止まりの理由と次の手を読めることを守る。

コマンドの打ち方と結果の読み方は Skill が正である。この文書には、手順書に載せない次の内容を置く。

- 常に成り立つ条件
- そう決めた理由
- テストの観点

| 知りたいこと | 正の文書 |
| --- | --- |
| `wait`・`next`・`finish`・`retry` の打ち方と結果 | [`progress-tracking` の SKILL.md](../../plugins/ndf/skills/progress-tracking/SKILL.md) |
| 手で終えた回答待ちの工程の状態の遷移・有効な承認 | [ndf-stage-reopen-and-approval-hold.md](ndf-stage-reopen-and-approval-hold.md) |
| 止まった理由の元になるラウンドの上限 | cross-review-round-pools.md（`docs/specifications/cross-review-round-pools.md`。#6129 で消した。git の履歴にある） |

## 概要

| 項目 | 振る舞い |
| --- | --- |
| 止まった結果（#4857） | 理由が `incomplete` の失敗の事象は、止まったステップが返した欠け（`gaps`）を持つ。`wait`・`next` は、それを `gaps` に載せ、形の検査を通る結果（`status: stopped`・`cause.kind: incomplete`・`gaps` 1 件以上・`routes`）を返す。終了コード 2（形の誤り）にならない |
| 手で終えた承認の記録（#5039） | 承認ゲートが設計の承認の記録を求める工程（`design_record.applies`。標準と `legacy-refactor` のドキュメントレビュー）を `finish` で手で終えると、出力の `reviewed`・`design_units` から記録を 1 度だけ組み、回答待ち（事象 `finish_held`）の payload の `design_record` へ載せる。承認資料・承認の回答・古さの確かめは、この記録を読む |
| 回答待ちの外し方 | 回答待ちのステップが未了へ戻されたら、手で終えた回答待ちも外れる。次の `next` は工程を初めから流す |

## 用語

回答待ち・手で終える・承認ゲートの定義は [ndf-stage-reopen-and-approval-hold.md](ndf-stage-reopen-and-approval-hold.md) と用語集の [docs/glossary/ndf-workflow.md](../glossary/ndf-workflow.md) にある。

| この文書で使う語 | 意味 |
| --- | --- |
| 承認の記録 | 承認資料に載せる「レビュー済みの文書の一覧（`reviewed`）」と「設計の単位の一覧（`design_units`）」をまとめた値（`design_record.build` が組む）。回答の payload（`design_target`）にも同じ値を載せる |
| 欠け | 結果の形（`result.schema.json` の `$defs/gap`）が定める `kind`・`name`・`reason` の 3 つの文字列を持つ値。`incomplete` の結果は 1 件以上を必ず持つ |

## 背景

2026-12-01、設計レビューがラウンドの上限を使い切った PR で、ドキュメントレビューが止まった後の復旧が 2 か所で行き詰まった（要求仕様は [issue-4857-requirements.md](https://github.com/devbasex/ai-plugins/blob/af8a90fe984fe27f64ab9f6c7b35cd2e2dfee9dc/issues/issue-4857-requirements.md)・[issue-5039-requirements.md](https://github.com/devbasex/ai-plugins/blob/af8a90fe984fe27f64ab9f6c7b35cd2e2dfee9dc/issues/issue-5039-requirements.md)）。

| 起きたこと | 原因 |
| --- | --- |
| `ndf progress wait` が形の誤り（終了コード 2）で終わり、conductor が `retry` へ進めない | 工程の状態機械が、止まったステップの結果から理由（`cause`）だけを失敗の事象へコピーして `gaps` を捨てる。結果を作る側は `gaps` を渡さない。結果の形は `incomplete` に `gaps` を必須とする |
| 手で終えても承認資料が出ず、`next` が同じ分岐を繰り返す | 承認の記録は、工程が流したステップの出力からしか組まれない。手で終えた工程には流したステップが無く、組めない。組めないときに書くステップの未了化では、手で終えた回答待ちが消えない |

## 対象範囲

- 含む: `incomplete` の失敗の事象と `wait`・`next` の結果、手で終えた回答待ちの承認の記録、記録を取る読み取りの 1 本化、回答待ちを外す規則、`finish` と `check` の断り
- 含まない: 結果の形（`result.schema.json`）、`incomplete` 以外の失敗の結果、`show` の行、ドキュメントレビュー以外を手で終える流れ

## 仕様

### 構成要素と責務

パスの起点は `plugins/ndf/src/ndf/` である。

| 構成要素 | 責務 |
| --- | --- |
| `progress/run_failed.py` | `failed_gaps`（`incomplete` の失敗の欠けの一覧。形の整った欠けがあればそれを返し、無ければ止まったステップと理由の欠けを 1 件補う）、`_well_formed_gaps`（`kind`・`name`・`reason` が空でない文字列で揃った欠けだけをコピーする）。失敗した工程の手（`failed_routes`）もここにある |
| `progress/run.py` | `_step_draft`（止まったステップの結果の `gaps` を失敗の事象へ載せる）、`_failed_with`（`gaps` を payload へ載せる）、`_failed_report`（事象の `gaps` を結果へ載せる） |
| `progress/design_record.py` | `approval_record`（承認ゲートが読む承認の記録を取る唯一のエントリポイント）、`from_outputs`（`finish` の出力から記録を組む）、`from_steps`（流したステップの出力から組む）、`build`（`reviewed`・`design_units` から組み、欠けか HEAD の不一致があれば `model.Refused`） |
| `progress/gate/finishing.py` | `_finish_drafts`（回答待ちを書くとき、承認の記録を持つ工程では `from_outputs` の結果を payload の `design_record` へ載せる）、`_cmd_check`（`finish` が組む記録を、同じ関数で組めるか確かめる） |
| `progress/gate/design.py`・`progress/gate/asking.py` | 古さの確かめ・回答に添える記録・承認資料の単位の表が、記録を `approval_record` から取る |
| `progress/folding.py` | 手で終えた回答待ち（`held_finish`）を持つ。回答待ちのステップが未了へ戻されたら `held_finish` を外す |

### 常に成り立つ条件

| 番号 | 条件 |
| --- | --- |
| G1 | 理由が `incomplete` の失敗の結果は、必ず 1 件以上の欠けを持つ。止まったステップの結果が欠けを持てばその内容を、持たなければ止まったステップの id と理由から 1 件補う（`kind: "step"`。プランの停止結果の補い方と同じ形） |
| G2 | 形が整っていない欠け（`kind`・`name`・`reason` のどれかが空か文字列でない）は捨てる。残らなければ補う |
| G3 | `gaps` を持たない古い事象（バージョン 11.0.63 までに書いた失敗）も、`wait`・`next` が結果を作るときに同じ規則で補う。書き込み済みの事象は書き換えない |
| G4 | `incomplete` 以外の理由の失敗は、`gaps` を足さない。`show` の行（`cause` と `step`）は変わらない |
| H1 | 承認の記録を取るエントリポイントは `approval_record` の 1 つである。手で終えた回答待ちが `design_record` を持てばそれを返し（組み直さない）、無ければ流したステップの出力から組む。承認資料・回答に添える記録・古さの確かめは、どれもこのエントリポイントを通る |
| H2 | 承認の記録は `finish` を打った時点で、その出力（`outputs.reviewed`・`outputs.design_units`）だけから 1 度組む。文脈（前の回の値が混ざる）や出力ファイルのパス（後で変わる）からは読まない |
| H3 | 記録を組めない出力（`reviewed`・`design_units` の欠け、`design_units.head` が `reviewed.head` と違う）は、回答待ちを書く前に `precondition` で断り、足りない値の名前を返す。事象は 1 つも書かない |
| H4 | 回答待ちの承認ゲートのステップが未了へ戻される事象を読んだら、同じステップの `held_finish` を外す。別のステップの未了化では外さない（承認を待っている正しい回答待ちを外さない） |
| H5 | 手で終えた回答待ちの承認資料の単位の表は、自動の単位の確かめ（`units-check`）を流していないので、確かめていない旨の警告を載せる。前のコミットの警告は載せない |

### 止まった結果を読む流れ

止まったステップの結果（`incomplete`・`gaps`）を `_step_draft` が失敗の事象へコピーし、`wait`・`next` の `_failed_report` が `failed_gaps` で整えて結果へ載せる。承認の後に承認の対象が変わった停止（`approval_stale`）は、失敗の事象の `gaps` を持たず、今までどおりの経路（`stale_routes`）で返る。

### 手で終えた回答待ちの流れ

```mermaid
flowchart TB
  F["finish --output<br>reviewed・design_units"] --> B{"承認の記録を組めるか"}
  B -- いいえ --> R["回答待ちを書かずに断る<br>足りない値の名前を返す"]
  B -- はい --> H["finish_held に design_record を載せて書く"]
  H --> N["next: approval_record が回答待ちの記録を返す"]
  N --> O{"記録が今の PR に当てられるか"}
  O -- はい --> M["承認資料を出す"]
  O -- いいえ --> T["ステップを未了へ戻す<br>held_finish も外れる<br>次の next は工程を初めから流す"]
```

`design_record` を持たない回答待ち（記録を載せる前に書いた事象）は、`approval_record` が流したステップの出力から組もうとして `model.Refused` になり、承認ゲートの質問を出す側がレビューへ戻す。このとき `held_finish` が外れるので、次の `next` は同じ分岐を繰り返さず、`reset` の事象は `next` のたびに増えない。

## データ・設定

| 項目 | 内容 |
| --- | --- |
| 失敗の事象 `failed` の payload の `gaps` | 理由が `incomplete` のときだけ。形は `$defs/gap` の並び。無ければ `wait`・`next` が補う |
| 回答待ちの事象 `finish_held` の payload の `design_record` | 承認の記録を持つ工程だけ。定数は `design_record.HELD_KEY`。承認の回答の payload（`design_target`）が持つ同じ記録と、桁が同じ大きさである |
| 結果の形 | 変えない。検査を通らなかった結果が通るようになる |

## 外部連携

`ndf progress show` は変わらない。履歴（`history`）の新しい失敗の事象に `gaps` のキーが 1 つ増え、新しい回答待ちの事象に `design_record` のキーが 1 つ増える。`gaps` を読まない呼び手は影響を受けない。

## 決定と理由

| 決定 | 理由 | 採らなかった案 |
| --- | --- | --- |
| 欠けは事象を書く側でコピーし、結果を作る側は事象の `gaps` を載せる | 止まったステップが返した本物の欠け（欠けの名前）を失わない。欠けの正本はステップの結果で、事象はそれをコピーする | 結果の形で `incomplete` の `gaps` の必須を外す（`incomplete` は欠けを読むための理由、という約束が崩れる）。結果を作る側だけで補う（本物の欠けが失われる）。プランの保存先のファイルから読む（作業場所が消えた後や別の端末から読めない） |
| 承認の記録を `finish` の時点で組み、回答待ちの事象に持たせる | 手で書いた出力は、流したステップの出力として残らない。事象に残せば、バージョンを上げても再起動しても承認した記録が変わらない | 文脈から後で読む（前の回の値が混ざる）。出力ファイルのパスだけを持たせる（ファイルが変わるか消えると、承認した記録が変わる）。回答の時点で組む（承認資料の単位の表は回答より前に出す） |
| 記録を取る読み取りを `approval_record` の 1 つにそろえる | 回答待ちの事象と流したステップのどちらから読むかを呼び出し元ごとに持つと、承認資料と回答で記録が食い違う | 呼び出し元ごとに分岐する |
| 回答待ちを外す規則を、事象の読み方（`StepProgress`）に置く | 承認ゲートのステップを戻す書き込み元は、古さの確かめ・変更要求の再質問・読み手役の戻しなど複数ある。読み方に置けば、どの書き手でも同じ漏れが起きない | `gate/entry._restart` が外す事象を新しく書く（事象の種類が増え、別の書き込み元が同じ漏れを持つ）。`next` が起動のたびに外す（承認を待っている正しい回答待ちまで外す） |

**代償**: 失敗の事象と回答待ちの事象の payload にキーが 1 つずつ増える。ステップの未了化が回答待ちを外すという規則は、コード中のコメントとテストで縛る。

## エラー処理

| 状況 | 扱い |
| --- | --- |
| 欠けの形が不正（文字列でない・空） | その欠けを捨て、残らなければ補う。`wait`・`next` は `stopped`・`incomplete` と `gaps` を返す |
| 古い事象が `gaps` を持たない | 補う。事象は書き換えず、打ち直せる |
| `finish` の出力で `reviewed`・`design_units` が欠ける・HEAD が食い違う | 回答待ちを書かずに `precondition`。`build` の文（足りない値の名前）をそのまま返す。出力を直して打ち直せる |
| `check` が記録を組めない | `finish` の前に同じ断りを返す |
| 回答待ちも流したステップの出力も記録を組めない | 承認ゲートの質問を出す側が、理由つきでステップを未了へ戻す |

## 運用

- **移行**: 事象の種類は増えない。バージョン 11.0.63 までに手で終えた回答待ち（`design_record` を持たない）は、`approval_record` が組めないので、理由つきでレビューへ戻り、工程を初めから流す
- **バージョンを戻す場合**: 前のバージョンは `gaps` と `design_record` を読まないので、止まった結果は再び形の誤りで返り、手で終えた回答待ちの承認資料は出ない。戻す前に `ndf progress show` で対象のステートマシンを書き出し、`retry --later keep` で復旧する

## テスト観点

| 観点 | 確かめること |
| --- | --- |
| `incomplete` を `wait`・`next` が返す | `gaps` を持たない `incomplete` と、持つ `incomplete` の失敗の事象を入力に、結果が形の検査を通り、`gaps`・`routes` を持つ。持つ入力ではその内容が返る |
| 古い事象と不正な欠け | `gaps` の無い古い事象を補い、形の不正な欠けを捨てて補う |
| 他の理由は変えない | `incomplete` 以外の失敗は `gaps` を持たない。`show` の行は変わらない |
| 手で終えた後に承認資料が出る | `standard` と `legacy-refactor` の両方で、`finish` した後の `next` が承認資料（種別 `design`・HEAD・資料のハッシュ値）を返す |
| 組めない出力は断る | `reviewed` か `design_units` が欠ける出力で、`finish_held` が書かれず、足りない値の名前が返る |
| 同じ分岐を繰り返さない | 記録を持たない回答待ちで `next` を 2 回打つと、2 回目は 1 回目と違う結果になり、`reset` の事象は 2 回目で増えない |
| 別のステップの未了化では外さない | 回答待ちのステップ以外を未了へ戻しても `held_finish` が残る |

テストは `plugins/ndf/tests/progress/test_incomplete_report.py` と `plugins/ndf/tests/progress/test_hand_review_record.py` にある。`test_hand_review_record.py` は事象の列を本物のデータベースへ書いて確かめる。

## 関連リンク

- 要求仕様: [issue-4857-requirements.md](https://github.com/devbasex/ai-plugins/blob/af8a90fe984fe27f64ab9f6c7b35cd2e2dfee9dc/issues/issue-4857-requirements.md)・[issue-5039-requirements.md](https://github.com/devbasex/ai-plugins/blob/af8a90fe984fe27f64ab9f6c7b35cd2e2dfee9dc/issues/issue-5039-requirements.md)・[issue-5042-requirements.md](https://github.com/devbasex/ai-plugins/blob/af8a90fe984fe27f64ab9f6c7b35cd2e2dfee9dc/issues/issue-5042-requirements.md)
- 回答待ちの状態の遷移・有効な承認: [ndf-stage-reopen-and-approval-hold.md](ndf-stage-reopen-and-approval-hold.md)
- 工程が止まった元の原因（ラウンドの上限）: cross-review-round-pools.md（`docs/specifications/cross-review-round-pools.md`。#6129 で消した。git の履歴にある）
