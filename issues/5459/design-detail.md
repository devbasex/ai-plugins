# design: 画面を変える設計を、画面の画像を見て承認できるようにするの詳細設計（#5459）

元の設計書: [design.md](./design.md)

この文書が根拠に引く不変条件の番号は、設計書の「不変条件」のものである。

| # | 条件の要約 |
| --- | --- |
| I1 | 検査が有効なとき、画面を変える設計は、画面モックの不足が無い場合だけ設計承認ゲートへ進む |
| I2 | PR の本文の画像の URL は、レビューした HEAD のコミットのファイルを指す。PR の head が違えば `approval_stale` で止まる |
| I3 | 検査が無効で、`mock/` も設計書の「画面モック」のセクションも無い設計では、GitHub の PR を読み書きしない |
| I4 | PR の本文の `## 画面モック` のセクションの外は書き換えない |

「単位のファイル」は、実装計画の作業単位を書いたファイル（`issues/<番号の並び>/plan.units.json`）である。「流し直す」は、ステップが `approval_stale`（PR がレビューの後に更新された）で止まったときに、工程「ドキュメントレビュー」の `design-pr-review` から `design-gate` までのステップを未了に戻してやり直すことである。「スナップショット」は、スプリントを始めたときに保存した工程の定義の写し（`stages.Snapshot`）で、進行中のスプリントはこの写しのとおりに進む。

## モジュールマップ

触るファイルだけを並べる（`*` は新設）。手順書と規約の文書は関数を持たないので、最後の 2 つの小見出しにまとめる。

```text
plugins/ndf/
├── src/ndf/
│   ├── domains/records/
│   │   ├── __init__.py                 責務の表に 1 行足す
│   │   ├── cli.py                      サブコマンド design mock を足す
│   │   ├── screen_mock.py *            読み書き（git・GitHub・設定）
│   │   └── screen_mock_rules.py *      判定（副作用なし）
│   └── progress/
│       ├── design_record.py            流し直しの対象に design-mock を足す
│       └── gate/asking.py              承認資料に「画面モック」の欄を足す
├── contracts/
│   ├── workflow/stages/document-review.json   ステップ design-mock を足す
│   ├── workflow/context.schema.json           $defs/screen_mock を足す
│   ├── schemas/result.schema.json             outputs.screen_mock を足す
│   ├── schemas/io/records.args.schema.json    （ndf check --write-spec が作る）
│   ├── schemas/io/records.result.schema.json  design mock の結果の形
│   ├── schemas/ndf-settings/design.schema.json *
│   └── domains/ndf-files.json・pr-body.json   行を足す
├── docs/contracts/*.md                         （ndf check --write-spec が作る）
├── skills/…                                    手順書（最後の小見出し）
└── tests/
    ├── domains/records/test_screen_mock.py *
    ├── progress/test_design_record.py
    └── progress/test_screen_mock_material.py *
```

依存の向き: `cli` → `screen_mock` → `screen_mock_rules` の一方向である。`screen_mock_rules` が読む先は、下の表の「依存する先」の列のとおりである。`asking` は `screen_mock` を import せず、ステップの出力（`outputs.screen_mock`）の辞書だけを読む。工程の層（`progress`）から記録の層（`domains/records`）へ依存しないためである。循環は無い。

分け方の理由: 判定を `screen_mock_rules` に、読み書きを `screen_mock` に分ける。この分け方は records の既存の組（`design_check_rules`・`design_check`、`mvv_decide`・`mvv`）に倣う。判定を副作用なしに置くと、不足の 5 つの規則と本文の書き換えを単体で確かめられる。git と GitHub の偽物が要らない（決定 8・決定 9）。

| パス | 種類 | 役割 1 文 | 依存する先 | クラスまたはモジュール | メソッドと最上位の関数 |
| --- | --- | --- | --- | --- | --- |
| `plugins/ndf/src/ndf/domains/records/screen_mock_rules.py` | 新設 | 設計書の本文・触るファイル・`mock/` のファイル名から、画面を変えるか・載せる画像・不足を決め、PR の本文を組む | `ndf.contracts`、`ndf.contracts.facts`、`ndf.core.plan.inputs_decide`、`ndf.core.plan.queue_decide`、`ndf.adapters.github_rules` | モジュール | `MockError`・`Image`・`Section`・`Folder`・`Verdict`（新設）、`settings_of`・`section_of`・`touched`・`judge`・`block_of`・`body_with`・`outside_of`・`outputs_of`・`_span`（新設） |
| `plugins/ndf/src/ndf/domains/records/screen_mock.py` | 新設 | レビューした HEAD の設定・設計書・単位のファイル・`mock/` を読み、PR の本文の「画面モック」を置き換えて結果を返す | `screen_mock_rules`、`ndf.core.plan.units_files`、`ndf.core.plan.issue_paths`、`ndf.adapters.git`、`ndf.adapters.github`、`ndf.adapters.publish`、`ndf.progress.definition`、`ndf.core.plan.runner` | モジュール | `gate`・`by_pr`（新設）、`_read`・`_mock_paths`・`_publish`（新設） |
| `plugins/ndf/src/ndf/domains/records/cli.py` | 変更 | `ndf records design mock` の引数を受け、`screen_mock` を呼ぶ | `screen_mock` | モジュール | `_design_mock`（新設）、`_add_design`（変更。中身だけ） |
| `plugins/ndf/src/ndf/domains/records/__init__.py` | 変更 | 責務の表に「画面モックの判定と掲載」の行を足す | — | モジュール | — |
| `plugins/ndf/src/ndf/progress/design_record.py` | 変更 | `approval_stale` で流し直すステップに `design-mock` を足す | — | モジュール | `STALE_STEPS`（定数の変更） |
| `plugins/ndf/src/ndf/progress/gate/asking.py` | 変更 | 設計承認ゲートの承認資料に「画面モック」の欄を組む | `ndf.progress.run` | モジュール | `mock_lines`・`_mock_section`（新設）、`material`（変更。中身だけ） |
| `plugins/ndf/contracts/workflow/stages/document-review.json` | 変更 | `docs-ci` と `design-mvv` の間にステップ `design-mock`（`modes: ["standard"]`）を置く | — | — | — |
| `plugins/ndf/contracts/workflow/context.schema.json` | 変更 | `$defs/screen_mock`（ステップの出力の形）を足す | — | — | — |
| `plugins/ndf/contracts/schemas/result.schema.json` | 変更 | `outputs` に `screen_mock` を足す（形は context の `$defs/screen_mock` を指す） | — | — | — |
| `plugins/ndf/contracts/schemas/io/records.args.schema.json` | 変更 | `design mock` の引数（`ndf check --write-spec` が生成する） | — | — | — |
| `plugins/ndf/contracts/schemas/io/records.result.schema.json` | 変更 | `design mock` の結果の形を足す | — | — | — |
| `plugins/ndf/contracts/schemas/ndf-settings/design.schema.json` | 新設 | `.ndf/design.json` の形（`representative_repos` と `screen_mock`） | — | — | — |
| `plugins/ndf/contracts/domains/ndf-files.json` | 変更 | 行 `design-settings`（`.ndf/design.json`）と `design-mock`（`issues/<n>/mock/<名前>`）を足す | — | — | — |
| `plugins/ndf/contracts/domains/pr-body.json` | 変更 | 行 `screen-mock`（`## 画面モック`、`order` 60）を足す | — | — | — |
| `plugins/ndf/docs/contracts/index.md`・`commands.md`・`files.md`・`ndf-settings.md` | 変更 | 規約のページ（`ndf check --write-spec` が生成する） | — | — | — |
| `plugins/ndf/skills/design/SKILL.md`・`references/screen-mock.md`（新設）・`deliverables.md`・`interface-ui.md`・`design-template.md`・`design-writing.md` | 変更 | 画面モックを求める手順と書き方（「手順書」の小見出し） | — | — | — |
| `plugins/ndf/skills/requirements-design/references/document-roles.md` | 変更 | 画面を変える変更は設計書を省かない条件 | — | — | — |
| `plugins/ndf/skills/development-workflow/SKILL.md`・`references/approval-request.md`、`plugins/ndf/skills/pr/SKILL.md` | 変更 | 工程のプランを使わないときの打ち方と承認資料の欄 | — | — | — |
| `plugins/ndf/tests/domains/records/test_screen_mock.py` | 新設 | 判定とコマンドの単体テスト | — | — | — |
| `plugins/ndf/tests/progress/test_design_record.py` | 変更 | 流し直しと、開始済みのスナップショットの進み方のテスト | — | — | — |
| `plugins/ndf/tests/progress/test_screen_mock_material.py` | 新設 | 承認資料の欄のテスト | — | — | — |

## 画面モックの判定（`screen_mock_rules`）

満たす決定: 決定 2・決定 5・決定 6・決定 7・決定 8・決定 9、受け入れ条件 11・13・14・15・16、不変条件 I1・I3・I4

分け方の理由: 入力を「Issue のディレクトリごとの読んだ中身（`Folder`）」に固め、1 つの `judge` が 5 つの規則をまとめて返す。規則ごとに関数を分けると、どの規則も「画面を変えるか」と「`画面を変えない:` で外すか」を同じように判定し直すことになるためである。本文の書き換えは `block_of`（セクションの中身）と `body_with`（本文への差し込み）に分ける。中身は承認資料と同じ事実から作り、差し込みは本文の境界だけを扱うので、壊れ方が別になる。セクションの境界は非公開の `_span` 1 つが持ち、`body_with` と `outside_of`（指されていない PNG の判定に使うセクションの外の文）がそれを使う。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `settings_of` | `screen_mock_rules.py` | 新設 | `(text: Optional[str]) -> Optional[tuple[str, ...]]` | `.ndf/design.json` の本文から画面のパターンを返す。ファイルか `screen_mock` が無ければ None（検査は無効） |
| `section_of` | `screen_mock_rules.py` | 新設 | `(text: str, folder: str) -> Optional[Section]` | 設計書の `## 画面モック` のセクションを読み、画像の行と理由の行に分ける。セクションが無ければ None |
| `touched` | `screen_mock_rules.py` | 新設 | `(designs: Mapping[str, str], issues: Sequence[int], unit_files: Sequence[str]) -> frozenset[str]` | 設計書の「設計の結果」の表の触るファイル（`issues` の行）と、単位のファイルのタスクの触るファイルを合わせる |
| `judge` | `screen_mock_rules.py` | 新設 | `(folders: Sequence[Folder], patterns: Optional[tuple[str, ...]], outside: str) -> Verdict` | 画面を変えるか・載せる画像・理由の行・不足を決める。`outside` は PR の本文のうち `## 画面モック` の外の文 |
| `block_of` | `screen_mock_rules.py` | 新設 | `(verdict: Verdict, head: str) -> str` | PR の本文の `## 画面モック` の中身を組む。載せるものが無ければ空文字 |
| `body_with` | `screen_mock_rules.py` | 新設 | `(body: str, block: str) -> str` | 本文の `## 画面モック` を `block` で置き換える。`block` が空ならセクションを消す。セクションが無ければ、`order` が 60 より大きい最初の部品の行（`line`・`trailer`）の直前に差し込み、その行が無ければ本文の末尾に足す |
| `outside_of` | `screen_mock_rules.py` | 新設 | `(body: str) -> str` | 本文のうち `## 画面モック` のセクションの外の文を返す |
| `_span` | `screen_mock_rules.py` | 新設 | `(lines: Sequence[str]) -> Optional[tuple[int, int]]` | セクションの行の範囲。見出しから、次のどちらかの行の直前まで: (1) 次の `## ` の見出し、(2) `pr-body.json` で `kind` が `line`（モードの行など）か `trailer`（末尾の署名）の部品の `text` で始まる行。無ければ None |
| `outputs_of` | `screen_mock_rules.py` | 新設 | `(verdict: Verdict, enabled: bool, repo: str, head: str) -> dict[str, Any]` | 結果の `outputs.screen_mock` を組む |

- `settings_of`
  - 事後条件: 返すパターンは空でない文字列の並びで、設定に書いた順のまま
- `body_with`
  - 事後条件: `## 画面モック` の外の行は 1 文字も変わらない（I4）。同じ `block` で 2 回打っても同じ本文になる
  - 事後条件: セクションが無ければ、`pr-body.json` で `order` が 60 より大きい最初の部品の行（`kind` が `line`・`trailer`。いまは署名の 80・90）の直前に差し込む。そのような行が無ければ本文の末尾に足す。モードの行（50）の直後には差し込まない。「決めたこと」のセクションはモードの行の後ろにあるが `pr-body.json` に登録されていないので、モードの行の直後に入れると画像が「決めたこと」の前に来てしまうためである
- `judge`
  - 事後条件: 検査が有効なら、不足の指摘を `Verdict.items` に入れる。無効なら同じ指摘を `Verdict.warnings` に入れ、`items` は空にする。`Verdict.images` は `mock/` に実在する PNG だけを持つ

`outside_of` を分けるのは、判定（`judge`）が本文の外の文を、書き換える中身（`block_of`）より先に要るためである。境界の規則は `_span` だけが持つので、2 か所に分かれない。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `settings_of` | 設定を読めない | JSON として読めない・重複したキー | `contracts.parse_json` | `MockError` を上げて呼び出し元へ返す | `precondition`、終了コード 3。要約に `.ndf/design.json` とスキーマの誤り | 書き込み前なので後始末なし。直して打ち直せる |
| `settings_of` | 設定の形が違う | `screen_mock.paths` が無い・空・文字列でない | `contracts.schema_errors(…, "ndf-settings/design")` | 同上 | 同上 | 同上 |
| `section_of` | 画像の行の指す先が `./mock/<名前>.png` の形でない | 手で別の場所を指した | 行の解析 | `Image.path` を None にして続ける。`judge` が `screen_mock_broken` にする | 不足の 1 件（`name` には、設計書に書かれた画像のリンク先をそのまま入れる） | — |
| `judge` | 不足がある | 5 つの規則のどれか | 規則の判定 | 検査が有効なら `items`、無効なら `warnings` に入れて返す | 呼び出し元が `check_failed` にする | — |

`./mock/` の外を指す画像を不足にするのは、設計書の決定に無い扱いである。検査は `mock/` のファイルの有無しか確かめられず、外を指す画像は、レビューした HEAD のファイルかどうかを保証できないためである（I2）。

### 分岐の条件と結果

`judge` は Issue のディレクトリごとに次の値を決め、規則を当てる。「有効」は `patterns` が None でないこと。表の 1〜4 行目は上から順に見て、最初に当たった行だけを当てる（設計書が無ければ 2 行目の `screen_design_missing` だけで、3 行目の規則は当てない）。最後の行は、1 行目に当たらないときに 1〜4 行目とは別に当てる。

| ディレクトリの条件 | 画面を変えるか | 当てる規則 |
| --- | --- | --- |
| 設計書のどれかの「画面モック」のセクションに `画面を変えない:` の行がある（`Section.unchanged` が真） | 変えない | 当てない。理由の行は `notes` に載せる |
| 有効で、触るファイルのどれかがパターンに当たり、設計書が無い | 変える | `screen_design_missing` |
| セクションがある（画像か `測定の外れ:`・`撮れない:` の行を持つ）、または、有効で触るファイルのどれかがパターンに当たる | 変える | `mock/` が空なら `screen_mock_missing`。HTML か PNG のどちらかが 0 件なら `screen_mock_incomplete`。セクションの画像が `mock/` に無ければ `screen_mock_broken` |
| 上のどれでもない | 変えない | 当てない |
| （1 行目に当たらなければ、画面を変えるかによらず）`mock/` に PNG がある | — | セクションの画像にも `outside` にもパスが現れない PNG ごとに `screen_mock_unreferenced` |

- パターンの一致は `github_rules.glob_match(path, pattern)` を使う（GitHub のルールセットと同じ規則。設計の「入出力のコントラクト」）
- 繰り返しの終わる条件: ディレクトリ・触るファイル・パターン・PNG のどれも有限の並びを 1 回ずつ回るだけである
- 計算量の注意: 触るファイル × パターンの総当たりになる。設計の触るファイルは数十件、パターンは数件なので、索引を作らない

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `MockError` | 例外 | `screen_mock_rules.py` | — |
| `Image(alt: str, target: str, path: Optional[str])` | 型 | `screen_mock_rules.py` | `path` はリポジトリの根からの相対パス。形が違えば None |
| `Section(images: tuple[Image, ...], notes: tuple[str, ...], unchanged: bool)` | 型 | `screen_mock_rules.py` | — |
| `Folder(path: str, designs: Mapping[str, str], unit_files: tuple[str, ...], mock: tuple[str, ...])` | 型 | `screen_mock_rules.py` | `designs` は設計書のパス → 本文、`mock` は `mock/` の通常ファイルのパス |
| `Verdict(images, notes, items, warnings)` | 型 | `screen_mock_rules.py` | `items`・`warnings` の要素は `{"rule", "name"}` |
| セクションの見出し `## 画面モック` | 定数 | `contracts/domains/pr-body.json` の行 `screen-mock` | `facts.value("pr-body", "screen-mock", "text")` で読む。設計書の見出しも同じ値を使う |
| 本文の中の位置 | 設定値 | 同じ行の `order` | 60。モードの行（50）の後、署名（80・90）の前。要求仕様書へのリンクと決めたことを読んだ後に画像を見る並びにする |
| 理由の行の頭 | 定数 | `screen_mock_rules.py` の `NOTE_HEADS` | `("測定の外れ:", "画面を変えない:", "撮れない:")` |
| 画像の URL | 定数 | `screen_mock_rules.py` の `BLOB` | 本文は `../blob/{head}/{path}?raw=true`。承認資料の絶対 URL は `asking` が `https://github.com/{repo}/blob/{head}/{path}?raw=true` で組む |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `settings_of` | `contracts.parse_json`・`contracts.schema_errors` | `grep -rn "def schema_errors" src/ndf/contracts` | 使う |
| `section_of` | `inputs_decide.section_lines` | `grep -n "def section_lines" src/ndf/core/plan/inputs_decide.py` | 使う。コードブロックとコメントの中を読まない規則も同じになる |
| `touched` | `inputs_decide.design_cells`・`files_cell`、`queue_decide.split_symbol` | `grep -rn "触るファイル" src/ndf`。`materials.collect.design_rows` も同じ読み方をする | 使う。`materials` は別のドメインなので、その下の `core` の関数を直に使う |
| `judge` | `github_rules.glob_match` | `grep -rln fnmatch src/ndf` | 使う |
| `body_with`・`outside_of`・`_span` | `progress.records.replace_section` | `grep -rn "def replace_section" src/ndf` | 使えない。終わりのマーカーの行を前提にしており、人が書く PR の本文のセクションには無い。境界は `release.notes_decide` と同じく「次の `## ` の見出しか、`pr-body.json` で `kind` が `line`・`trailer` の部品の行」にする |
| `block_of`・`outputs_of` | 無し | `grep -rn "raw=true" src/ndf` で 0 件 | 新しく書く |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `settings_of` | `screen_mock.paths` を返す | ファイルが無い・`screen_mock` が無いと None | 読めない JSON・空の `paths`・文字列でない要素で `MockError`（「設定の形」の行） |
| `section_of` | 画像の行と理由の行を書いた順に分ける | セクションが無いと None。コードブロックの中の画像の行は読まない | `./mock/` の外を指す画像は `path` が None |
| `touched` | 設計の結果と単位のファイルの和 | 別の課題の行は入らない | — |
| `judge` | 条件 13・14・15 の各行（テスト設計の表） | `画面を変えない:` で規則を外す。PNG が本文の外だけで指されていれば `unreferenced` にしない | 無効なら同じ指摘が `warnings` へ移る（条件 16） |
| `block_of` | 画像ごとに見出しと画像の行を書いた順で並べる | 載せるものが無ければ空文字 | — |
| `body_with` | セクションを置き換える。2 回打っても同じ本文（条件 11・I4） | セクションが無ければ署名の行の直前に差し込み、モードの行の後ろの「決めたこと」のセクションより後ろになる。署名の行も無ければ本文の末尾に足す。空の `block` でセクションを消す | セクションの外の行を変えるように壊すと落ちる |
| `outside_of`・`_span` | セクションの外の文だけを返す | セクションが本文の末尾・署名の直前・次の `## ` の直前で終わる。コードブロックの中の `## ` で終わらない | — |

## 画面モックのコマンド（`screen_mock`・`cli`）

満たす決定: 決定 7・決定 8・決定 10、受け入れ条件 11・13・14・16、不変条件 I2・I3・I4

分け方の理由: エントリポイントは工程の入力で打つ `gate` と、人が PR の番号で打つ `by_pr` の 2 つにする。PR の head をどこから得るか（入力の `reviewed` か、PR の今の head か）と、PR を読む前に終えてよいか（I3）が違うためである。読んでからの処理（判定・本文の書き換え・結果）は `_publish` 1 つに寄せる。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `gate` | `screen_mock.py` | 新設 | `(inputs: Mapping[str, Any], hub_of: Callable[[str], GitHub]) -> dict[str, Any]` | 工程の入力の `worktree`・`issues`・`reviewed` から、レビューした HEAD を読んで確かめ、結果 JSON を返す |
| `by_pr` | `screen_mock.py` | 新設 | `(root: Path, pr: int, issues: Sequence[int], hub: GitHub) -> dict[str, Any]` | PR の今の head を読んで確かめ、結果 JSON を返す |
| `_read` | `screen_mock.py` | 新設 | `(root: Path, head: str, issues: Sequence[int]) -> tuple[Optional[tuple[str, ...]], list[Folder]]` | コミット `head` の設定と、名前を `-` で区切った番号のどれかが課題の番号と一致する Issue のディレクトリの設計書・単位のファイル・`mock/` を読む |
| `_mock_paths` | `screen_mock.py` | 新設 | `(git: Git, head: str, folder: str) -> tuple[str, ...]` | コミット `head` の `<folder>/mock/` の通常ファイルのパスを返す |
| `_publish` | `screen_mock.py` | 新設 | `(hub: GitHub, pull: Pull, folders: Sequence[Folder], patterns: Optional[tuple[str, ...]], head: str) -> dict[str, Any]` | 判定し、本文が変わるときだけ書き換え、`ok` か `check_failed` の結果を返す |
| `_design_mock` | `cli.py` | 新設 | `(args: argparse.Namespace, root: Path) -> dict[str, Any]` | `--design-gate` なら `NDF_STAGE_INPUT` を読んで `gate`、`--pr` なら `by_pr` を呼ぶ |
| `_add_design` | `cli.py` | 変更 | `(sub: Any) -> None`（変えない） | `design` の下に `check` に加えて `mock` を登録する（`--design-gate` と `--pr` は排他。`--pr` には `--issue` を 1 つ以上求める） |

- `gate`
  - 事前条件: `inputs` は工程「ドキュメントレビュー」の入力の規約を通っている。規約は `definition.stage_input_errors(definition.stage_io("document-review"), …)` で、`_design_mock` が確かめる
  - 事後条件: 検査が無効で、どのディレクトリにもセクションも `mock/` のファイルも無ければ、GitHub へつながずに `ok`（I3）
  - 副作用: GitHub の PR を読む。本文が変わるときだけ PR の本文を書き換える
- `by_pr`
  - 事後条件: PR の head のコミットを手元で読めなければ、PR の本文を書かずに止まる
  - 副作用: GitHub の PR を読み、本文が変わるときだけ書き換える
- `_publish`
  - 事後条件: 本文の書き換えは、不足で `check_failed` を返す前に済む（止まった場合も、そろっている画像は PR で見られる。設計の「処理の流れ」）
  - 事後条件: 秘密の検査は、組んだ `block` だけにかける。`publish.Publisher(hub).guarded(block)` で伏せてから `body_with` で差し込み、PATCH では組んだ本文をそのまま送る。`Publisher.edit_body` は使わない。`edit_body` は本文の全体を検査するので、公開のリポジトリでは人が書いたほかのセクションの文まで伏せ字に書き換わり、I4 を破る
  - 副作用: PR の本文の PATCH（多くて 1 回）

`by_pr` は、I3 のように PR を読まずに `ok` を返す分岐を持たない。人が番号を指して打つ形で、PR の head を読まなければ読むコミットが決まらないためである。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_design_mock` | 入力の形が違う | `NDF_STAGE_INPUT` が無い・JSON でない・工程の入力の規約に合わない | `_design_mock` | 止める | `invalid`（終了コード 2） | 何も書いていない。入力を直して打ち直せる |
| `_design_mock` | 入力のキーが足りない | 規約の形には合うが、要るキーが無い | `_design_mock` | 止める | `input_missing`（終了コード 3） | 同上 |
| `gate` | レビューした対象が無い | 入力に `reviewed` が無い | `gate` | 止める | `precondition`、終了コード 3（`ndf plan units check --design-gate` と同じ扱い） | 同上 |
| `_read` | 設定を読めない・形が違う | `MockError` | `settings_of` | 止める | `precondition`、終了コード 3 | 同上 |
| `_read` | 単位のファイルを読めない | `units_files.UnitsFileError` | `units_files.load` | 止める | `precondition`、終了コード 3 | 同上 |
| `_read`・`_mock_paths` | コミットを読めない | head のコミットが手元に無い | `GitError` | 止める | `precondition`、終了コード 3。`by_pr` では要約に `git fetch` で head を取ってから打ち直すと書く | 同上 |
| `gate` | PR がレビューの後に変わった | PR の head が `reviewed.head` と違う | `gate` | 止める | `approval_stale`、終了コード 1。工程は `design-pr-review` から流し直す | 本文を書いていない。流し直しで打ち直す |
| `gate`・`by_pr`・`_publish` | GitHub を読めない・書けない | 一時的な失敗 | `GitHubError` | 止める（`cli._run` の既存の扱い） | `transient`、終了コード 75（`infra_wait`。再試行の対象） | 書き込みは 1 回の PATCH なので途中の状態は無い。打ち直せる |
| `_publish` | `block` の一部を伏せた | 秘密の検査が `block` の文字列に当たった | `Publisher.guarded` が返す件数 | 伏せた本文で続ける | `warnings` に件数 | — |
| `_publish` | 不足がある（検査が有効） | `Verdict.items` が空でない | `_publish` | 止める | `check_failed`、終了コード 1。`items` に `{"rule", "name"}` を 1 件ずつ | 本文は書き換え済み。画面モックを足して push すると、レビューから流し直す |

マージ先は比べない。`ndf plan units check --design-gate` と同じく、PR の今のマージ先と比べるのは承認ゲートの側（MVV 判定・承認の前の確認）である。

### 分岐の条件と結果

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `gate` | 無効、かつ全ディレクトリにセクションも `mock/` のファイルも無い | `ok`（`outputs.screen_mock.enabled` は偽、画像は空）。PR を読まない |
| `gate` | 上以外で、PR の head ≠ `reviewed.head` | `approval_stale` |
| `_publish` | 新しい本文 = 今の本文 | PATCH しない |
| `_publish` | 有効で `items` がある | 本文を書いた後に `check_failed` |
| `_publish` | それ以外 | `ok`（`outputs.screen_mock`、無効なら指摘を `warnings` に） |

- 検査が無効なリポジトリで、前の回に本文へ載せたセクションは、設計書からセクションと `mock/` を消しても本文に残る。このとき `gate` は I3 のとおり PR を読まずに `ok` を返し、本文を書き換えないためである。設計書から画面モックを消すのは、画面を変えない設計へ変えたときである。そのときは「画面モック」の欄が承認資料に出ないので、承認資料を読む承認する人の判断の材料には入らない。PR の本文に残った古いセクションを消すときは、人が `--pr` で打つ（載せるものが無いので `body_with` がセクションを消す）

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| `design-mock` と、PR の本文を書くほかの処理（`ndf progress` の記録の同期、人の `--pr` の実行） | PR の本文 | 取らない。工程のステップは 1 つずつ走り、同じステートマシンの中では重ならない | `body_with` は冪等なので、上書きで消えたセクションは打ち直しで戻る。ほかの処理のセクションは書き換えない（外の行をそのまま残す） |

排他を取らないのは、GitHub の本文の書き換えに条件付きの更新（ETag の一致）が無く、取れる排他が手元のロックしか無いためである。手元のロックは別の機械の書き込み元を止められない。

### ログと記録の出力

| 関数 | 出すもの | レベルまたは書き先 | 出さないもの |
| --- | --- | --- | --- |
| `_publish` | `outputs.screen_mock`（`enabled`・`repo`・`head`・`images`・`notes`）、不足の `items`、無効のときの指摘と伏せた件数の `warnings` | 結果 JSON | PR の本文そのもの |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `gate`・`by_pr` | `github.GitHub.pull`、`cli._repo_hub`・`cli._hub` | `grep -n "def pull" src/ndf/adapters/github.py` | 使う。`hub_of` には `_repo_hub` を渡す |
| `_read` | `units_files.Tree(root, commit)` の `read`・`read_all`・`names`、`units_files.find_paths`・`load`、`issue_paths.design_issues` | `grep -n "class Tree" src/ndf/core/plan/units_files.py` | 使う。設計書は `design_issues` で拾い、詳細設計書（`design-detail.md`）を除く |
| `_mock_paths` | `units_files.Tree.listing` | 同上 | 使えない。Issue のディレクトリの 1 階層下までしか読まない。`git ls-tree -r -z <head> -- <folder>/mock/` を `Git.run` で打ち、モードが `100644`・`100755` の項目だけを残す（リンクを読まない） |
| `_publish` | `publish.Publisher.guarded`・`edit_body` | `grep -n "def guarded\|def edit_body" src/ndf/adapters/publish.py` | `guarded` を `block` だけに使う。`edit_body` は本文の全体を検査して書き換えるので使えない（I4）。PATCH は `hub.rest("PATCH", "/repos/<repo>/issues/<番号>", {"body": …})` で送る |
| `_design_mock` | `cli._env_inputs`（MVV 判定の入力の確かめ） | `grep -n "def _env_inputs" src/ndf/domains/records/cli.py` | 使えない。承認ゲートの区分ごとの工程を見る形で、引数が違う。同じ `definition.stage_input_errors` を `document-review` で呼ぶ |
| `gate` の head の比べ方 | `mvv_gate._require_unmoved` | `grep -n "_require_unmoved" src/ndf/domains/records/mvv_gate.py` | 使えない。マージ先も比べ、`StaleReview` を上げる。head だけを比べる 1 行の比較にする |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `gate` | 画像の行を持つ設計書で、本文に画像リンクが載り `ok` | 無効で何も無いと GitHub の偽物が 1 回も呼ばれない（条件 16・I3） | head が違うと `approval_stale`（I2）。`reviewed` が無いと `precondition` |
| `by_pr` | PR の head のコミットを読んで `ok` | — | head のコミットが無いと `precondition` |
| `_read` | 番号の並びのディレクトリ（`4336-4592`）を番号のどれでも拾う | 番号の一部（`433`）では拾わない | 設定の形の違いで `precondition`。単位のファイルが読めないと `precondition` |
| `_mock_paths` | `mock/` の通常ファイルを返す | `mock/` が無いと空 | リンクは返さない |
| `_publish` | 本文が同じなら PATCH しない | 伏せた件数を `warnings` に | 有効で不足があると、本文を書いた後に `check_failed` |
| `_design_mock` | `--design-gate` と `--pr` を振り分ける | — | 両方・どちらも無し・`--pr` に `--issue` が無いと引数の誤り |

## 工程の定義と承認の記録（`document-review.json`・`design_record`）

満たす決定: 決定 10、不変条件 I2

分け方の理由: ステップは既存の `units-check` と同じ `ndf.script` の形にする。値は `argv: ["ndf", "records", "design", "mock", "--design-gate"]`、`kind: "record"`、`range: "none"` である。流し直しは `design_record.stale_step_drafts` がすでに持つので、対象の定数へ足すだけにし、関数は変えない。

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| ステップ `design-mock` | 工程の定義 | `contracts/workflow/stages/document-review.json` の `do` の `docs-ci` の次 | `modes: ["standard"]`（決定 10。`legacy-refactor` を通さない） |
| `STALE_STEPS` | 定数 | `src/ndf/progress/design_record.py` | 今の並びに `"design-mock"` を足す |
| `$defs/screen_mock` | スキーマ | `contracts/workflow/context.schema.json` | `enabled`（真偽値）・`repo`・`head`（文字列）・`images`（`alt`・`path` の配列）・`notes`（文字列の配列） |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `stale_step_drafts`（変えない。定数の確かめ） | `design-mock` の `approval_stale` で `design-pr-review` から `design-gate` までが未了に戻る | — | `design-mock` を `STALE_STEPS` から外すと落ちる |
| スナップショットの進み方 | `design-mock` を持つスナップショットは `docs-ci` の後に `design-mock` へ進む | `design-mock` を持たないスナップショットは `docs-ci` の後に `design-mvv` へ進む（影響と危険の「進行中のスプリント」） | 今の定義のステップを開始済みのスナップショットへ足すように壊すと落ちる |

## 承認資料の組み立て（`asking`）

満たす決定: 決定 7・決定 8、受け入れ条件 12

分け方の理由: 欄の行を組む純粋な関数 `mock_lines` と、ステップの出力を読む `_mock_section` に分ける。MVV 判定の欄（`mvv_lines`・`_judged`）と同じ分け方で、`material` の並びに 1 行足すだけで済む。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `mock_lines` | `src/ndf/progress/gate/asking.py` | 新設 | `(out: Mapping[str, Any], head: Optional[str], *, private: bool = True) -> list[str]` | `outputs.screen_mock` から「## 画面モック」の欄の行を組む。画像は絶対 URL |
| `_mock_section` | `src/ndf/progress/gate/asking.py` | 新設 | `(v: run.View, q: Question, private: bool) -> list[str]` | 設計承認ゲートの質問で、待っている工程の `design-mock` の済んだ出力があれば `mock_lines` の行を返す。無ければ空 |
| `material` | `src/ndf/progress/gate/asking.py` | 変更 | 変えない | 「## MVV 判定」の欄の後に `_mock_section` の行を足す |

- `mock_lines`
  - 事後条件: `out.head` が `head`（この承認の質問が対象にする PR の head）と違えば、画像を載せず「別の head で確かめた画像なので PR で見る」の 1 行だけを返す。画像も理由の行も無ければ空

`out.head` と見る head が違うときに画像を載せないのは、設計書の決定に無い扱いである。手で終えた回答待ちなどで、確かめた head と承認する head がずれた資料に古い画像を出さないためである（MVV 判定の欄の `_mismatch` と同じ考え方）。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_mock_section` | 出力が無い・形が違う | スナップショットに `design-mock` が無い（開始済みのスプリント）・ステップが止まった | `_mock_section` | 欄を出さずに続ける | 欄が無い（I3 と同じ見え方） | — |
| `mock_lines` | 保存先の閲覧範囲を限れない | `private` が偽 | `mock_lines` | 理由の行の文の代わりに件数を載せる（MVV 判定の欄と同じ） | 「理由の行 N 件（PR で見る）」 | — |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `mock_lines` | `asking.mvv_lines`・`bullets` | `grep -n "^def " src/ndf/progress/gate/asking.py` | `bullets` を使う。`mvv_lines` は MVV 判定の出力の形を読むので使えず、同じ組み方で書く |
| `_mock_section` | `asking._judged`、`run.step_progress` | 同上 | `run.step_progress(v, q.stage).done` を使う。`_judged` は `mvv_gate` のキーに固定しているので使えない |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `mock_lines` | 画像ごとに見出しと `https://github.com/<repo>/blob/<head>/<path>?raw=true` の行が並ぶ | 画像も理由も無いと空。`private` が偽なら件数 | head が違うと画像を載せない |
| `_mock_section`・`material` | `design-mock` の出力を持つ設計承認ゲートの資料に欄が出る（条件 12） | 出力が無いと欄が出ない | 欄の組み立てを消すと落ちる |

## 設定のスキーマと保存先の表

満たす決定: 決定 2・決定 9、受け入れ条件 13・16

分け方の理由: 設定の形の SSOT をスキーマ 1 つに置き、`settings_of` はそれを `contracts.schema_errors` で読むだけにする。`representative_repos` はスキーマに今の形のまま載せ、読む側のコードは足さない（設計の「入出力のコントラクト」）。規約の文書と引数のスキーマは `ndf check --write-spec` が作るので、手で書かずに生成してコミットする。

| ファイル | 変える中身 |
| --- | --- |
| `contracts/schemas/ndf-settings/design.schema.json`（新設） | `version`（整数）・`representative_repos`（今の形）・`screen_mock`（`paths`: 空でない文字列の空でない配列、`additionalProperties: false`） |
| `contracts/domains/ndf-files.json` | `{"id": "design-settings", "location": "ndf", "path": "design.json", "kind": "ndf_settings", "tracked": true, "writer": "人", "ends": "kept", "keys": ["version", "representative_repos", "screen_mock"]}` と、`{"id": "design-mock", "location": "issues", "path": "<n>/mock/<名前>", "kind": "document", "tracked": true, "writer": "設計の工程", "ends": "archived"}` |
| `contracts/domains/pr-body.json` | `{"id": "screen-mock", "kind": "section", "text": "## 画面モック", "order": 60, "reader": "設計承認ゲートの承認資料と承認する人（ndf records design mock が書く）"}` |
| `contracts/schemas/result.schema.json`・`schemas/io/records.result.schema.json` | `outputs.screen_mock` と `design mock` の結果 |
| `contracts/schemas/io/records.args.schema.json`、`docs/contracts/index.md`・`commands.md`・`files.md`・`ndf-settings.md` | `ndf check --write-spec` で作り直す |

`id` を `design-settings` にするのは、表に設計書の行 `design` がすでにあり、`id` が一意でなければならないためである。

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `settings_of`（スキーマを通す） | `representative_repos` だけの今の設定は通り、None を返す | — | `screen_mock` の形が違うと `precondition`（テスト設計の「設定の形」） |

## 手順書

満たす決定: 決定 1〜決定 7・決定 9、受け入れ条件 1〜10・12

分け方の理由: 撮り方と測り方は手順書のコマンドに置き、NDF のコードには持たせない（決定 4）。画面モックの書き方の SSOT は新しい参照文書 `screen-mock.md` 1 つにし、ほかの手順書はそこを指すだけにする（決定 2 の「同じ事実を 2 か所に持たない」）。

| ファイル | 変える中身 | 決定 |
| --- | --- | --- |
| `skills/design/references/screen-mock.md`（新設） | 保存先（`issues/<番号の並び>/mock/`）、HTML の作り方（`tokens.css`・`lang="ja"`・外部を読まない・作り物の値）、名前、5 つの状態と設計書の状態の表、2 つの幅、撮影と測定のコマンド（設計の「撮影のコマンド」）、書体の確かめ（`fc-match`）、撮れないとき、`127.0.0.1` で見せる、設計書の「画面モック」のセクションの書き方、`.ndf/design.json` の `screen_mock` の書き方 | 1〜7・9 |
| `skills/design/SKILL.md` | 手順 1 の表に「画面を追加・変更する」とき `screen-mock.md` も読むと足す。手順 3 の書く順に［画面モック］を足す | 1 |
| `skills/design/references/deliverables.md` | 成果物の表に画面モックの行（`standard` の画面を変える変更は必ず書く、ほかのモードは求めない） | 1 |
| `skills/design/references/interface-ui.md` | 状態の表を画面モックの状態の下限として指す 1 文と、`screen-mock.md` への参照 | 3 |
| `skills/design/references/design-template.md`・`design-writing.md` | 「画面モック」のセクションの位置と書き方（画像の行・理由の行） | 2・5・6 |
| `skills/requirements-design/references/document-roles.md` | 画面を変える変更は設計書を省く条件に当たらない | 1 |
| `skills/development-workflow/references/approval-request.md` | 設計承認ゲートの承認資料に「画面モック」の欄を載せる | 7・8 |
| `skills/development-workflow/SKILL.md`・`skills/pr/SKILL.md` | 工程のプランを使わないとき、承認を求める前に `ndf records design mock --pr <番号> --issue <番号>` を打つ | 8・10 |

手順書は文言のテストを書かず、設計承認と cross-review で読んで確かめる（設計の「テスト設計」）。撮影のコマンドは実装の担当が書いたとおりに打って確かめる（受け入れ条件 7）。
