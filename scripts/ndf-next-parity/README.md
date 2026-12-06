# 機能の対応表と直しの棚卸し

作り直しの入れ替え（S2）の前に、今のプラグインの機能が新しい側のどの子に移るかを 1 か所で持つ。11.0.0 の受け入れ条件の 1（全行が移行先の子か作らない理由を持つ）と 5（作り直しの間に起票された不具合の受け付け）の材料である。

例: 今の `scripts/merged-steps.py`（マージの後のクリーンアップ）は、対応表の次の行で M8 へ移る。移行後の保存先は `locations` の `M8` の値である。#3317（メインディレクトリのマージが止まる）はこの行を指して受け付け、M8 で直す。

```json
{"id": "entrypoint:scripts/merged-steps.py", "kind": "entrypoint", "feature": "merged のクリーンアップの決まった手順。", "now": "scripts/merged-steps.py", "to": "M8", "trial": null, "conductor": true}
```

| ファイル | 中身 |
| --- | --- |
| `features.json` | 機能の対応表。今の機能 1 つにつき 1 行 |
| `fixes.json` | 設計の承認（PR #3280、2026-11-13 19:40Z）以後に旧いプラグインへ入った直し・旧い側にしか無い回帰のテスト・受け付けた不具合 |
| `schema.json` | 2 つのファイルの形（JSON Schema） |
| `table.py` | 読み手。形の確かめ（`shape_errors`）・エントリポイントの一覧（`entrypoints`）・利用者のコマンドの移行先（`user_commands`） |
| `trial/` | 試走（T2 #3411）の記録（`<日付>.json`）と、行ごとの `trial` を書く確かめ（`probe.py`） |
| `field/` | NDF 11.x の実地の結果（#3692）。記録（`records/*.json`）・確かめる対象（`targets.json`）・根拠の文書（`local-logs.md`・`runs.md`）と、一覧と判定のコマンド（`report.py`）。下の「実地の結果」 |

## 対応表の行

**入れ替えの確かめが読むのは `feature`・`to`・`not_built`・`trial` の 4 つのキーだけである。** ほかのキーは人と後続の子が読む。

| キー | 中身 |
| --- | --- |
| `feature` | 今の機能 |
| `to` | 移行先の子の記号（`M8` など）。`locations` に無い記号は誤り |
| `not_built` | 作らない理由。`to` とどちらか 1 つだけを持つ |
| `trial` | 試走（T2）の結果。T2 が書くまでは `null`。`{"result": "passed"}`、または `failed` か `not_run` に `reason` を添える |
| `id` | `<種類>:<今の保存先>`。行の同一性で、書き換えない |
| `kind` | `entrypoint`・`hook-judgment`・`hook`・`skill`・`manifest`・`agent`・`contract`・`data`・`experimental`・`workflow`・`non-regression`・`from-issue` |
| `now` | 今の保存先（旧いプラグインの根からの相対）。保存先の無い行は `—` |
| `unowned` | 子の本文にオーナーが無く、この表で移行先を決めた行（#3342 の「オーナーの無いエントリポイント」）。オーガナイザーが移行先の子の本文へ足す |
| `conductor` | conductor の手順（development-workflow の Skill）と並列の計画の手順が直に打つエントリポイント |
| `user_command` | 利用者が手で打つコマンド |
| `source` | ほかの Issue から寄せた行の出所 |

`locations` は子ごとの移行後の保存先である（`issues/issue-1142-design-next-design-detail.md` の「ファイル配置」と #3395 の構成要素）。エントリポイントの移行後の保存先は、行の `to` の `locations` から引く（`table.entrypoints`）。利用者のコマンドの移行後のサブコマンドの名前は、表に写さず、移行先の子の保存先にモジュールがあるサブコマンドを `cli.COMMANDS` から引く（`table.user_commands`）。サブコマンドを足す子は、この表を書き換えずに済む。

退行させないもの（設計承認ゲートとリリース承認ゲート・hook の守り・秘密の検査・Codex 向けのリリース・Factory のコントラクト）は `kind` が `non-regression` の 5 行である。

## 書き換えてよい場合

| 誰が | 何を |
| --- | --- |
| T2 | 各行の `trial` |
| 移行先の子 | 自分の行の `to` を、子を分けた・寄せたときに書き直す。理由は子の PR 本文に書く |
| 受け付け（下のセクション） | 対応表に無い今の機能を見つけたら行を足す |

## 作り直しの間に起票された不具合の受け付け

旧いプラグインの不具合の Issue を見つけたら、次の順で移行先の子を決める。

1. 旧いプラグインの機能の不具合でなければ、受け付けない。`fixes.json` の `intake` に `not_taken` と理由を書く
2. 不具合が当たる機能の行を対応表から探す。無ければ、行を足して移行先の子を決める
3. その行の `to` を移行先の子にする。行が `not_built` なら、作らない理由を添えて Issue を閉じる
4. `fixes.json` の `intake` に、Issue・要旨・指した行（`row`）・移行先（`to`）を書く
5. ラベル `rebuild-1142` を付け、`issues/issue-3395-design-bugs.md` の一覧へ載せ、移行先の子の本文の「この子で解消する Issue」へ足す。済んだら `listed` を `true` にする。手順 5 はオーガナイザーが行う

旧いプラグインで既に直した不具合は、直しを `fixes` にも書く（次のセクション）。

## 直しの棚卸し

旧いプラグインへ入った直しは、入れ替えで消える前に新しい側へ移す。

| 部分 | 1 行の中身 |
| --- | --- |
| `fixes` | 直し 1 つ。Issue・PR・コミット・旧い側のテストと、移す先の子（`to`）か移さない理由（`not_moved`） |
| `regressions` | 閉じた不具合のうち、回帰のテストが旧い側にしか無いもの。移す先の子が同じ振る舞いをテストで縛る |
| `intake` | 受け付けた不具合（上のセクション） |

`fixes` は承認以後のコミットに加え、承認の前に develop へ入った実装済みの直し（移行先の表の R5）も持つ。develop で実装済みの件数は、数を書かずに `fixes` の `to` の行から数える。

承認以後に旧いプラグインへ入ったコミットは次のコマンドで出す。出た直しが `fixes` に無ければ足す。

```bash
git log origin/develop --since=2026-11-13T19:40:00Z --no-merges --format='%h %s' -- plugins/ndf
```

## 試走の記録

試走は、ndf-next だけを読む起動（`bin/ndf-claude`）でスプリントと計画を流し、行ごとの `trial` を書く。`trial` は次のコマンドが記録（`trial/<日付>.json` の `passed`）と本文から書く。手で書き換えない。

```bash
cd scripts/ndf-next-parity && uv run --frozen --project ../../plugins/ndf-next python -m parity.trial.probe --write
```

| 結果 | 決まり方 |
| --- | --- |
| `passed` | どれかの記録の `passed` に載る（試走で通した）か、作らない行（`not_built`）で ndf-next の本文に呼び手が無い |
| `failed` | 移行先の保存先が無い・ndf-next の Skill とエージェントと hook の本文がまだ旧いスクリプトを呼ぶ・workflow が旧いスクリプトを呼ぶ。`reason` に移行先の子を書く |
| `not_run` | 本文の確かめは通ったが、試走がその行まで届いていない |

移行先の子が直したら、試走を流し直して記録を足し、このコマンドを打ち直す。コマンドは `trial/` の記録をすべて読む。行の `record` は、その行を最後に `passed` に載せた記録で、どの記録にも載らない行は最新の記録になる。

同じ名前の旧いスクリプト（cross-review と cross-refactoring の `drive.py`）は `now` のパスで区別する。本文が名前だけで書いていれば、本文の置かれた Skill の下のスクリプトを呼ぶとみなす。

## 実地の結果

NDF 11.x を導入した環境で実際の Issue の作業か検証の手順に使ったとき、機能が通った・落ちた・未実行（実行して確かめていない。失敗ではない）のどれだったかを、対応表の行ごとに読めるようにする（#3692）。対応表は書き換えず、`field/records/` の記録に 1 件ずつ足していく。行の今の結果は、コマンドが記録から導く。

例: 書き方を示すための作り物の記録である。11.0.63 を入れた環境の lorg のレーンが、PR 5026 の作業で `non-regression:1`（2 つの承認ゲート）を通したとすると、次の 1 件を足す。

```json
{"row": "non-regression:1", "result": "passed", "at": "2026-12-01T00:00:00Z", "ndf": "11.0.63", "runtime": "claude", "lane": "lorg", "pr": 5026, "evidence": "https://github.com/devbasex/ai-plugins/pull/5026"}
```

### 記録の形

記録のファイルは `{"version": 1, "observations": [...]}` の形にする。形は `schema.json` の `observation` が決め、`table.field_errors` が確かめる。

| 項目 | 通った・落ちた | 未実行 | 中身 |
| --- | --- | --- | --- |
| `row` / `defect` / `feature` | どれか 1 つ | どれか 1 つ | 対象。対応表の行の id、`targets.json` の不具合の Issue の番号、`targets.json` の機能の名前 |
| `result` | 必須 | 必須 | `passed`・`failed`・`not_run`。不具合では `passed` が「再び起きない」、`failed` が「まだ起きる」 |
| `at` | 必須 | 必須 | 使った（未実行と判断した）UTC の日時（`YYYY-MM-DDTHH:MM:SSZ`） |
| `ndf` | 必須 | — | 使った NDF のバージョン（`X.Y.Z`）。`targets.json` の `from_version` 以上 |
| `runtime` | 必須 | — | `claude`・`codex` |
| `lane` | 必須 | — | レーンの名前。レーンの外で使ったときは `organizer` |
| `pr` | 必須 | — | 使った作業の Pull Request の番号。Pull Request を作らない操作は `null` |
| `evidence` | 必須 | — | 根拠の場所（下の「根拠にできるもの」） |
| `reason` | `failed` は必須 | 必須 | 何が起きたか、未実行の理由 |
| `issue` / `fix_pr` | `failed` はどちらかが必須 | — | 起票した Issue / 直した Pull Request |

- 結果が変わったら新しい記録を足す。足した記録は、書き誤りの訂正のほかは直さない
- 今の結果は、通った・落ちたの記録のうち `at` が最も新しいものである（同じ日時なら落ちた）。どちらも無いときだけ未実行の記録を使う。落ちた記録の番号は、後で通っても一覧に残る
- 対応表に作らない理由（`not_built`）を持つ行は、記録を書かなくてよい。一覧はその理由で「未実行」と出す
- 認証情報・実在のアカウント名・個人を特定できる情報・作業場所のパスを書かない

`targets.json` は、開始バージョン（`from_version`）・確認し直す不具合（`defects` の `issue` と `viewpoint`）・対応表の行に無いが必ず確かめる機能（`features`）を持つ。要求仕様が変わったときだけ直す。

### 根拠にできるもの

| 根拠 | 書き方 |
| --- | --- |
| このリポジトリの GitHub の Issue・Pull Request・コメント | `https://github.com/devbasex/ai-plugins/...` の URL |
| 手元の記録（使用量の記録・hook の判定の記録）の集計 | `field/local-logs.md`（見出しを指すときは `#<見出し>` を付ける）。件数・期間・取り方を書いてから指す |
| 検証の手順で実行した結果 | `field/runs.md#run-<連番>`。実行 1 回に見出し 1 つで、日時・NDF のバージョン・ランタイム・打ったコマンドと入力・終了コードと成否を判断した出力の行を書いてから指す |

手元のパスとほかのリポジトリの URL は根拠にできない（誰でも開けないため）。

### 一覧と判定のコマンド

```bash
cd scripts/ndf-next-parity && uv run --frozen --project ../.. --all-extras python -m parity.field.report [--final-version <X.Y.Z>]
```

| 指定 | 標準出力 | 終了コード |
| --- | --- | --- |
| 無し | 件数と、対応表の全行・表に無い機能・不具合の 3 つの表（Markdown） | 0。形の誤りがあれば、誤りを標準エラーへ出して一覧を出さずに 2 |
| `--final-version` | 同じ一覧 | 欠けが無ければ 0。欠けがあれば 1 行ずつ標準エラーへ出して 1。形の誤りと `--final-version` の形の違い（`v` や `-rc.N` を付けた値）は 2 |

`--final-version` が欠けと数えるのは次のとおりである。欠けの行は `条件1:` のように受け入れ条件の番号で始まる。

| 受け入れ条件 | 欠けと数えるもの |
| --- | --- |
| 1 | 記録の無い対応表の行（`not_built` を除く）と、記録の無い `targets.json` の機能 |
| 2 | 退行させないものの 5 行のうち、指定したバージョン以上の通った・落ちたの記録の中で最も新しいものが `passed` でない行（記録が無い行と、Issue を持つ落ちた記録を含む） |
| 3 | 指定したバージョン以上の通った・落ちたの記録が無い不具合 |

一覧はファイルとしてコミットしない（記録と同じ事実を 2 か所に持たないため）。
