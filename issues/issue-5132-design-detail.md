# #5132 の詳細設計: 読み手役の記録を調べる guard を外し、区分の見分けを `ask-forward` へ移す

設計文書 [issue-5132-design.md](./issue-5132-design.md) の構成要素を、ファイルと関数の粒度へ下ろした文書である。なぜ guard を外すか、採らなかった案、手順書と確定仕様の直し方は設計文書にあり、ここでは繰り返さない。別ファイルにしたのは、既存の関数のシグネチャを 1 つ変える（`ask._write_relay` の引数 `extra` を外す）ためである。

読み手役は、会話の経緯を知らずに文書を読み、読み手に通じない文を指摘する AI である。これまで guard `reading-check` は、読み手役がその質問の文を確かめた記録（`ndf records reading add` や `ndf document-rebuild gate` が書く `reading-checks.jsonl`）が無い承認・判断の質問を止めていた。中継・オーガナイザー・レーンの意味は、要求仕様書 [issue-5132-requirements.md](./issue-5132-requirements.md) の「用語」にある。

## 地図

パッケージ・モジュール構成（触るファイルだけ。手順書と確定仕様は設計文書の「`reading-check` の当たりの判定」の表に従い、ここには載せない）:

```text
plugins/ndf/
├── contracts/
│   ├── hooks/guards.json
│   ├── hooks/runtimes.json
│   └── limits/hook.git-rev-parse.json        （削除）
├── src/ndf/
│   ├── domains/hooks/guards/
│   │   ├── ask.py
│   │   └── reading_check.py                  （削除）
│   └── progress/plan/__init__.py
└── tests/
    ├── core/test_places.py
    └── domains/hooks/
        ├── test_ask_forward_lane.py
        ├── test_budget.py
        ├── test_env_key_guards.py
        ├── test_guards.py
        └── test_reading_check.py             （削除）
scripts/pytest-shard-seconds.json
```

依存の向き:

- `ask.py` は guard の表（`domains/hooks/tables.py` 経由で `contracts/hooks/guards.json`）を読む。`progress/plan/__init__.py` も同じ表を読む
- `ask.py` が `reading_check.py` を読む向きは消え、`reading_check.py` を読むモジュールは残らない。循環は無い
- 確かめた手段は 2026-12-02 の `grep -rn 'reading_check' plugins/ndf/src plugins/ndf/tests` である。当たりは `ask.py`・`test_ask_forward_lane.py`・`test_places.py` と、`records/cli.py` の `_reading_check`・`tests/contracts/test_internal.py` だけだった。後の 2 つは guard でなく記録の種類の名前を指すので触らない

| パス | 種類 | 役割 1 文 | 依存する先 | クラスまたはモジュール | メソッドと最上位の関数 |
| --- | --- | --- | --- | --- | --- |
| `plugins/ndf/contracts/hooks/guards.json` | 変更 | guard の表。`reading-check` の項目を消し、`ask-forward` の `params` に区分の接頭辞を持たせる | — | — | — |
| `plugins/ndf/contracts/hooks/runtimes.json` | 変更 | Codex で動かない guard の一覧から `reading-check` の行を消す | — | — | — |
| `plugins/ndf/contracts/limits/hook.git-rev-parse.json` | 削除 | hook が git を起動する時間の上限。このファイルを読むコードが無くなる | — | — | — |
| `plugins/ndf/src/ndf/domains/hooks/guards/reading_check.py` | 削除 | 読み手役の記録を調べる guard | — | — | — |
| `plugins/ndf/src/ndf/domains/hooks/guards/ask.py` | 変更 | 質問を中継・オーガナイザーへ転送する。この設計では、レーンで出た区分の無い質問だけを拒否する | `tables`・`signals`・`outbox` | `ndf.domains.hooks.guards.ask` | `kind_of`（新設）、`_lane_denial`・`_category`・`_to_organizer`・`_write_relay`（変更）、`_question_extra`（削除） |
| `plugins/ndf/src/ndf/progress/plan/__init__.py` | 変更 | レーンの質問のリクエストを開き、承認ゲートの質問かを見分ける | `contracts` | `ndf.progress.plan` | `gate_question`（説明の文だけ）。質問の項目の一覧から `reading` を外す |
| `plugins/ndf/tests/domains/hooks/test_reading_check.py` | 削除 | guard のテスト | — | — | — |
| `plugins/ndf/tests/domains/hooks/test_ask_forward_lane.py` | 変更 | レーンの質問の拒否と転送のテスト | `ask` | — | — |
| `plugins/ndf/tests/domains/hooks/test_budget.py` | 変更 | guard の部品の上限の期待値から `reading-check` の行を消す | `budget` | — | — |
| `plugins/ndf/tests/domains/hooks/test_guards.py`・`test_env_key_guards.py` | 変更 | `reading-check` に触れるコメントを消す | — | — | — |
| `plugins/ndf/tests/core/test_places.py` | 変更 | `reading_check._tracked` を呼ぶ 1 行と import を消す | `strict` | — | — |
| `scripts/pytest-shard-seconds.json` | 変更 | 消すテストのファイルの行を消す | — | — | — |

`hook.git-rev-parse` の上限は、設計文書の「未確認のまま残ること」の 1 行目に挙げた「このファイルを読むコードがほかにあるか」を、詳細設計で確かめた。`ndf.domains.hooks.budget` は、guard の表の各項目の `limits` に名前がある上限だけを読む。`budget.py` の `_pair_errors` が `guard["limits"]` を回すためである。名前を持つのは `reading-check` の項目だけなので、項目を消すと、上限のファイルを読むコードが無くなる。そのため上限のファイルを消す。

## guard の表と Codex の一覧

満たす決定: 決定 1・決定 2、受け入れ条件 7

- `guards.json` から `name` が `reading-check` の項目を丸ごと消す。`ask-forward` の項目の `params`（今は空）を `{"gate_prefix": "ndf-gate:", "ask_prefix": "ndf-ask:"}` にする。接頭辞の値は、`reading-check` の `params` にあった値から変えない
- `ask-forward` の `summary` から次の 2 つを消す。「reading-check が no_record・head_moved とした質問を拒否し」と「検査の結果（reading）」である
- 同じ `summary` に「区分の接頭辞を params に持つ」ことを足す
- `runtimes.json` の 82 行目（`"reading-check": "Codex には AskUserQuestion の Tool が無い"`）を消す

## `ask.py`

満たす決定: 決定 1・決定 2・決定 3、受け入れ条件 1〜6・8〜10

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `kind_of` | `plugins/ndf/src/ndf/domains/hooks/guards/ask.py` | 新設 | `kind_of(source: Optional[str]) -> Optional[str]` | 質問の区分（`GATE` か `ASK`）を返す。区分の無い質問は None |
| `_lane_denial` | 同上 | 変更 | `_lane_denial(ctx, svc, kind: str, wait: float) -> Optional[Verdict]`（変えない） | レーンの区分なしの質問だけを拒否して数える。区分つきは常に None |
| `_category` | 同上 | 変更 | `_category(ctx) -> Optional[str]`（変えない） | 同じモジュールの `kind_of` で区分を返す |
| `_to_organizer` | 同上 | 変更 | `_to_organizer(ctx, svc, wait: float) -> bool`（変えない） | オーガナイザーの質問の保存先へ、`extra` を渡さずに書く |
| `_write_relay` | 同上 | 変更 | `_write_relay(relay, ctx, wait: float) -> bool`（引数 `extra` を外す） | 中継の `question.json` へ、この hook の呼び出しで受けた質問を書く |

`kind_of` は `reading_check.kind_of` を移したもので、振る舞いは変えない。区分の並び `_KINDS` も一緒に移す。

- `_lane_denial`
  - 変える前: 区分つきの質問は、`reading_check.outcome_of` の結果が `no_record`・`head_moved` のとき、その語ごとに数えて拒否した
  - 変えた後: 区分つきの質問は数えずに None を返す。区分なしの質問の拒否と数え方（質問の並びのハッシュごと）は変えない
- `check`: 中継へ書くときに `_question_extra(ctx)` を渡さない。同じ PreToolUse のイベントで `ask-forward` より先に動く guard（`ask-closed` など）が止めた質問を中継へ書かないため、その分岐（`svc.decided`）は残す
- モジュールの docstring と `_lane_denial` の docstring から、`reading-check` の結果で拒否する記述を消す

### 異常系の処理

`ask.py` の失敗の扱いは変えない。中継へ書けなければ拒否し、オーガナイザーと知らせの失敗は通して計測に残す。区分つきの質問から消える失敗の経路は次の 1 つだけである。

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_lane_denial` | （消える）読み手役の記録が無い区分つきの質問の拒否 | 記録が無い・head が動いた | これまでの `reading_check.check` | 消す。区分つきの質問は拒否しない | 拒否の理由（`ndf records reading add` を求める文）が出なくなる | — |

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `GATE`・`ASK` | 定数 | `ask.py`（値の保存先は `guards.json` の `ask-forward` の `params`。`tables.guards()` から import の時点で読む） | `ndf-gate:`・`ndf-ask:` |
| `_KINDS` | 定数 | `ask.py` | `((GATE, "承認を求める質問"), (ASK, "判断を求める質問"))` |

この設計では、`GATE`・`ASK` の値は guard の表の `ask-forward` の項目の 1 か所だけが持つ。`progress/plan/__init__.py` の `gate_question` も同じ項目を読む（`gate_prefix` を持つ guard を探すので、コードは変えない）。

### ログと記録の出力

| 関数 | 出すもの | レベルまたは書き先 | 出さないもの |
| --- | --- | --- | --- |
| `_write_relay`・`_to_organizer` | 質問のファイルの項目から `reading` を外す。`source` はこれまでどおり書く | 中継の `question.json`・オーガナイザーの `questions/<レーン名>.json` | 読み手役の確認の結果の語 |
| `check` | 計測の `reading` は guard ごと無くなる | hook の計測 | — |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `kind_of` | `reading_check.kind_of` | `grep -rn 'def kind_of' plugins/ndf/src` | 中身をそのまま移す。消す guard のモジュールに残すと、guard の無いモジュールを読み続けることになる（設計文書の決定 2 の採らなかった案） |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `kind_of` | `ndf-gate:x` は `GATE`、`ndf-ask:x` は `ASK` | None・空文字・接頭辞の途中まで（`ndf-gat`）は None | — |
| `_lane_denial` | 計画のレーンで、記録の無い区分つきの質問が拒否されず、`denied.json` が無い（受け入れ条件 6） | 同じ区分つきの質問を続けて出しても回数が増えない | 区分なしの質問はレーンで拒否され、理由に `ndf records reading add` が出ない（受け入れ条件 8・9） |
| `_write_relay`・`_to_organizer` | 計画のレーンで、区分つきの質問が中継の `question.json` とオーガナイザーの `questions/<レーン名>.json` の両方へ `source` つき・`reading` なしで書かれる（受け入れ条件 4）。オーガナイザーのレーン（計画の外でオーガナイザーが動かすレーン）のうち中継の下でないものでは後者だけへ書かれる（受け入れ条件 5） | — | 中継へ書けなければ拒否する（変えない） |
| guard の表 | `reading-check` の名前が無く、各項目の `module` が import できる（受け入れ条件 7） | — | — |

`test_ask_forward_lane.py` の `rc` を使う 3 つのテスト（142・155・173 行目）は、記録を作らずに区分つきの質問を出す形へ書き直す。期待値は上の表の `_lane_denial` と `_write_relay` の行である。

## 回答の記録（`progress/plan/__init__.py`）

満たす決定: 決定 2・決定 3、受け入れ条件 11

### 関数の仕様

コードを変える関数は無い。

- 質問のリクエストの本文を作る項目の一覧（688 行目の `fields`）から `"reading"` を外す
- `gate_question` の docstring の「guard `reading-check` の `params`」を「guard `ask-forward` の `params`」にする。読み取りのコード（`gate_prefix` を持つ guard を表から探す）は変えない

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `gate_question` | `source` が `ndf-gate:` で始まるリクエストは真、`ndf-ask:` は偽（受け入れ条件 11） | `source` が無いリクエストは偽 | `ask-forward` の `params` から `gate_prefix` を消すと、`gate_question` は guard を表から見つけられず、`next` が `StopIteration` を送出する（今のコードのまま変えない） |

## 消すテストと計測の表

満たす決定: 決定 1、受け入れ条件 7

- `test_reading_check.py` を消し、`scripts/pytest-shard-seconds.json` からそのファイルの行を消す
- `test_budget.py` の 89・90 行目（`reading-check の部品の上限 hook.counter-lock …`）を期待値から消す
- `test_guards.py` の 714 行目と `test_env_key_guards.py` の 17 行目のコメントから `reading-check` の説明を消す
- `test_places.py` の 26 行目の import と 480 行目を消す。同じテストのほかの行（`strict.main_dir_of`・`strict._remote_slug` など）は残す（設計文書の「設計の結果」の表の後の段落）
