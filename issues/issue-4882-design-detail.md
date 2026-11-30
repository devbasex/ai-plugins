# #4882 の詳細設計: 変更点を版上げの PR の本文に機械で組み、GitHub Release で届ける

設計書 [issue-4882-design.md](./issue-4882-design.md) の構成要素と構造を、ファイルと関数の粒度へ下ろした文書である。読み手は実装する人とコードを読むレビュー担当で、要る構成要素の小見出しだけを引いて読む。

数えた結果、新設する関数は 30 を超え、シグネチャを変える既存の関数は 13 ある。そのため設計書の「どこを変えるか」には書かず、この文書に書く。シグネチャを変える 13 の関数は次のとおりである。

- `assemble.assemble`・`assemble._write`
- `tagging.publish`・`tagging._publish_at`
- `Publisher.guarded`・`Publisher.edit_body`・`Publisher.comment_unchanged`
- `reading.material_hashes`・`reading.material_matches`・`reading._material_changed`
- `branch_strategy._check_files`
- `ndf_settings._parse`
- `release_map.ReleaseMap.__init__`

## この文書で使う語

設計書の「用語」に載る語のほか、この文書は次の語を使う。

| 語 | 意味 |
| --- | --- |
| 単位 | バージョンを別々に上げる対象（このリポジトリではプラグインのディレクトリ）。コードでは `Unit` で、ディレクトリは `Unit.dir` |
| 単位の外の PR | どの単位のディレクトリのファイルも変えていない PR |
| 代表の単位 | リリースブランチの名前（`release/v<バージョン>`）のバージョンを決める単位（`assemble._select_branch_unit` が選ぶ）。単位の外の PR はこの単位のブロックに載せる（設計書の決定 2） |
| 置き換える箇条 | 実装の PR の本文の `## 置き換える箇条` のセクション。同じバージョンの後の PR が、前の PR の「利用者向けの変化」の項目を取り下げるために書く。`Replace` の `source` は書いた PR の番号、`target` は取り下げる項目を持つ PR の番号、`text` は取り下げる項目の 1 行目の文である |
| 提示・回答・判定 | リリースの承認の 3 つの操作。提示は NDF が承認資料を版上げの PR にコメントとして投稿すること（そのコメントが「提示のコメント」で、GitHub のコメントの長さの上限 65,536 文字を受ける）。回答は承認する人の答えを証跡のコメントに記録すること。判定はマージの前に承認が有効かを決めること |
| 読み手役 | 承認を求める前に、承認資料を承認する人の立場で読み、通じない文を挙げる AI（`ndf document-rebuild gate` が起動する） |
| 目印の形・戻した形 | 承認資料の 2 つの形。目印の形は、変更点のブロックを単位ごとの 1 行の目印に置き換えた本文（`mask_notes` の戻り値）で、読み手役に渡す。戻した形は、目印をブロックへ戻した本文で、元の承認資料と同じものである |
| 寄せ方 | このリポジトリのスクリプトが、PR をどのバージョンに対応づけたかの方法の名前。リリースのコミットの行から決めたら `release_commit`、マージの時刻から決めたら `merged_at` |

## 地図

パッケージ・モジュール構成（触るファイルだけ。`*` は新設、`-` は削除）:

```text
plugins/ndf/
├── src/ndf/
│   ├── adapters/publish.py
│   ├── checks/experimental.py
│   ├── contracts/settings_renames.py
│   ├── core/branch_strategy.py
│   └── domains/
│       ├── docrebuild/{gate.py, gate_decide.py}
│       ├── records/reading.py
│       ├── settings/{renames.py, cli.py}
│       └── release/
│           ├── notes_decide.py *
│           ├── notes.py *
│           ├── changelog_decide.py -
│           ├── assemble.py, gather.py, materials_decide.py, record.py, record_decide.py
│           ├── tagging.py, trail.py, approval_decide.py, land.py, cli.py
│           └── names_decide.py, ndf_settings.py, route_decide.py, version_decide.py, __init__.py
├── contracts/
│   ├── causes/{github.json *, limit.json *}
│   ├── limits/{github.commit-pulls-retry.json *, github.body-chars.json *}
│   ├── data/ndf-settings-renames.json
│   ├── domains/{ndf-files.json, pr-body.json}
│   ├── schemas/ndf-settings/{release,project,instructions}.schema.json
│   └── worker/document-rebuild-gate.md
└── tests/ …（「単体テストの観点」の各表の保存先）
scripts/lib/release_map.py, scripts/token-usage-snapshot.py ほか
```

依存の向きは次のとおりである。設計書に「構造」のセクションは無く、型の関係は下の各表で示す。

- 純粋な判断の `notes_decide` は、次の 3 つだけに依る
  - `approval_decide`（提示のコメントの形）
  - `record_decide`（first-parent のメッセージ）
  - 契約の表（`contracts.facts`）
- 副作用を持つ `assemble`・`notes`・`tagging`・`trail`・`land`・`reading` が `notes_decide` を呼ぶ
- `adapters/publish.py` は `domains` を読まない。ブロックの内側の範囲は、呼び手が関数（`notes_decide.inner_spans`）で渡す
- `core/branch_strategy.py` は、`domains/settings/renames.py` の `legacy_detail` を新たに呼ぶ。`renames.py` は `ndf.contracts` だけに依存するので、循環はできない

| パス | 種類 | 役割 1 文 | 依存する先 | クラスまたはモジュール | メソッドと最上位の関数 |
| --- | --- | --- | --- | --- | --- |
| `plugins/ndf/src/ndf/domains/release/notes_decide.py` | 新設 | PR の本文から変更点のブロックを組み、読み戻し、置き換え、照らす | `approval_decide`・`record_decide`・`contracts.facts`・`contracts.limits` | モジュール | 新設: `sections`・`has_notes`・`build`・`render_block`・`digest`・`blocks`・`inner_spans`・`replace_blocks`・`release_body`・`notes_trailer`・`notes_of_message`・`recorded`・`mismatched`・`excess`・`pull_chars`・`unmatched_line`・`placement_lines` |
| `plugins/ndf/src/ndf/domains/release/notes.py` | 新設 | サブコマンド `notes` で版上げの PR の変更点を組み直す | `notes_decide`・`gather`・`land`・`trail`・`adapters.github`・`adapters.publish` | モジュール | 新設: `rebuild`・`_add_commit`・`_notify_reset` |
| `plugins/ndf/src/ndf/domains/release/changelog_decide.py` | 削除 | CHANGELOG のセクションを組む・差し込む・読む（不要になる） | — | モジュール | 削除: `block`・`insert`・`notes` |
| `plugins/ndf/src/ndf/domains/release/gather.py` | 変更 | 含む PR の本文・その PR のコミット・変えたファイル・単位の外の PR を集める範囲を読む | `record`（版上げの PR の探し方） | モジュール | 新設: `included_commits`・`changed_by_pull`・`outside_span`。変更: `pull_facts`・`included` |
| `plugins/ndf/src/ndf/domains/release/assemble.py` | 変更 | CHANGELOG を書かず、変更点を本文に、SHA-256 をコミットに書く | `notes_decide`・`gather` | モジュール | 新設: `_compose`・`_notes_trailers`・`TooLong`。変更: `assemble`・`_write`・`_facts`・`_unit_trailers`・`_open_pr`・`collect` |
| `plugins/ndf/src/ndf/domains/release/materials_decide.py` | 変更 | 「利用者向けの変化」にブロックと振り分けの行を出す | `notes_decide` | モジュール | 変更: `PullFact`・`Facts`・`render` |
| `plugins/ndf/src/ndf/domains/release/record.py` | 変更 | 版上げの PR の探し方（コミットから・リリースブランチの名前から）を公開と組み立てで共有する | `adapters.github` | モジュール | 新設: `bump_pull`・`_by_branch_name`。変更: 文言（CHANGELOG を消す） |
| `plugins/ndf/src/ndf/domains/release/record_decide.py` | 変更 | first-parent のメッセージの読み出しを公開の関数にする | — | モジュール | 変更: `_first_parent_messages` → `first_parent_messages` |
| `plugins/ndf/src/ndf/domains/release/tagging.py` | 変更 | 公開するコミットの版上げの PR の本文から Release の本文を作り、照らしてから作る | `notes_decide`・`record`・`adapters.publish` | モジュール | 新設: `looks_like_bump`・`_release_notes`・`PublishStopped`。変更: `publish`・`_publish_at`・`_released` |
| `plugins/ndf/src/ndf/domains/release/trail.py` | 変更 | 提示・回答・判定で本文のブロックをコミットの値と照らす | `notes_decide` | モジュール | 新設: `recorded_notes`・`notes_gap`。変更: `judged`・`present`・`answer` |
| `plugins/ndf/src/ndf/domains/release/approval_decide.py` | 変更 | 本文の不一致を `stale` の判定にする | — | モジュール | 新設: `notes_stale` |
| `plugins/ndf/src/ndf/domains/release/land.py` | 変更 | GitHub のレビューの判定でも本文を照らす | `trail` | モジュール | 変更: `_review_state`・`Lander._review_refusal`・`Lander._approved_at` |
| `plugins/ndf/src/ndf/domains/release/cli.py` | 変更 | サブコマンド `notes`・`notes-check` を足し、新しい停止の種類を結果に写す | `notes`・`adapters.publish` | モジュール | 新設: `cmd_notes`・`cmd_notes_check`。変更: `cmd_publish`・`_ERRORS`・`HANDLERS`・`ARGS` |
| `plugins/ndf/src/ndf/domains/release/names_decide.py` | 変更 | CHANGELOG の見出しの書式を持たなくなる | — | `NameFormats` | 削除: `changelog_heading`・`heading_of`・`heading_pattern`・`versions_pattern`。変更: `require_unit_names`・`formats_of` |
| `plugins/ndf/src/ndf/domains/release/ndf_settings.py` | 変更 | 項目 `changelog` を持たず、残っていれば止まる | `domains.settings.renames` | `NdfSettings` | 削除: `changelog`・`changelog_path`・`DEFAULT_CHANGELOG`。変更: `load`・`_parse` |
| `plugins/ndf/src/ndf/domains/release/route_decide.py`・`version_decide.py`・`__init__.py` | 変更 | モジュールの説明の文から CHANGELOG を消す | — | モジュール | 関数は変えない |
| `plugins/ndf/src/ndf/adapters/publish.py` | 変更 | 呼び手が渡した範囲に、コマンドを実行する環境に依らない伏せ字の規則を当てる（理由は設計書の「ブロックの伏せ字」） | `run_log` | `Publisher` | 新設: `SteadySecret`・`whole`・`_steady_scrub`・`locate`。変更: `guarded`・`edit_body`・`comment_unchanged` |
| `plugins/ndf/src/ndf/domains/records/reading.py` | 変更 | ブロックを目印に置き換える・戻す 1 組と、2 つのハッシュの形の使い分け | `release.notes_decide` | モジュール | 新設: `mask_notes`・`restore_notes`。変更: `material_hashes`・`material_matches` |
| `plugins/ndf/src/ndf/domains/docrebuild/gate.py` | 変更 | `--gate release` で読み手役にブロックを渡さず、終わったら戻す | `reading` | `Run`・モジュール | 新設: `_unmask_material`。変更: `Run.publish_all`・`plan_reads`・`verify_worker`・`drive_gate`・`write_records` |
| `plugins/ndf/src/ndf/domains/docrebuild/gate_decide.py` | 変更 | 読み手役が PR の本文から承認資料へ写した行を変えたかを、ブロックを戻した形どうしで判定する（目印の行は戻した後に残らないので、変えた行に数えない） | `reading` | モジュール | 変更: `body_edited` |
| `plugins/ndf/contracts/worker/document-rebuild-gate.md` | 変更 | 読み手役に「目印の行は読む対象外で、変えない」と伝える | — | 起動指示 | — |
| `plugins/ndf/src/ndf/domains/settings/renames.py` | 変更 | 同じファイルの中の項目を消す行（`new` が null・`new_file` が無い）を扱う | `contracts.settings_renames` | `Rename`・`LegacyKey`・モジュール | 変更: `Rename`・`LegacyKey`・`load`・`legacy_keys`・`_apply_row`・`migrate`・`legacy_detail` |
| `plugins/ndf/src/ndf/contracts/settings_renames.py` | 変更 | 消す行を 2 種類（セクションへ移した後に消す・その場で消す）に分ける | — | モジュール | 新設: `drops_in_place`。変更: `removes`・`renames_in_place` |
| `plugins/ndf/src/ndf/domains/settings/cli.py` | 変更 | 差分の表示で `remove` の操作を示す | `renames` | モジュール | 変更: `plan` の出力の文 |
| `plugins/ndf/src/ndf/core/branch_strategy.py` | 変更 | スキーマの検証の前に、その場で消す項目が残っていないかを見る | `domains.settings.renames` | モジュール | 変更: `_check_files`・`load`・`of_project` |
| `plugins/ndf/src/ndf/checks/experimental.py` | 変更 | 実験版を紹介してよい文書から `CHANGELOG.md` を外す | — | モジュール | 変更: `DOC_FILES` |
| `plugins/ndf/contracts/causes/github.json`・`limit.json` | 新設 | 停止の種類 `github`・`limit` の語を定める | — | 契約 | — |
| `plugins/ndf/contracts/limits/github.commit-pulls-retry.json`・`github.body-chars.json` | 新設 | 読み直しの回数と間隔、提示のコメントの長さの上限 | — | 契約 | — |
| `plugins/ndf/contracts/data/ndf-settings-renames.json` | 変更 | その場で消す 3 行を足す | — | 契約 | — |
| `plugins/ndf/contracts/domains/pr-body.json`・`ndf-files.json` | 変更 | 部品の読み手の列と `## 置き換える箇条` の行、`release` のキーの一覧 | — | 契約 | — |
| `plugins/ndf/contracts/schemas/ndf-settings/{release,project,instructions}.schema.json` と `plugins/ndf/skills/release/schemas/{release,instructions}.schema.json`・`plugins/ndf/skills/development-workflow/schemas/project.schema.json` | 変更 | 3 つの項目を消す | — | スキーマ | — |
| `scripts/lib/release_map.py` | 変更 | PR → バージョンをリリースのコミットの行から読む | git | モジュール | 新設: `release_commit_prs`。削除: `changelog_prs`。変更: `ReleaseMap.__init__`・`ReleaseMap.from_repo`・`ReleaseMap.version_of_pr` |
| `scripts/token-usage-snapshot.py` | 変更 | 「表に出ない版」の注記をタグから作る | `release_map` | モジュール | 変更: 注記を組む関数と引数 `--changelog` の削除 |
| `scripts/token-usage.py`・`scripts/measure/claude-p-usage.py`・`scripts/check-doc-line-limit.py`・`scripts/check-doc-staleness.py`・`scripts/validate-runtime-plugins.sh` | 変更 | CHANGELOG を前提にした説明・規則・寄せ方の名前を直す | — | モジュール | 変更: 寄せ方の値 `changelog` → `release_commit`、`CHANGELOG.md` の行の上限の規則と更新情報の文の削除 |

手順書・文書のファイル（設計書の「設計の結果」の `.md`・`.json`・workflow・`.ndf/` の各ファイル）は、最後の「手順書・文書」の小見出しにまとめる。

設計書が使うのに置き場を挙げていなかった値のために、契約のファイルを 3 つ新設する。停止の種類 `github` と `limit` は、契約の原因の一覧（`plugins/ndf/contracts/causes/`）にまだ無いので、`github.json`・`limit.json` で語を定める。`cli._ERRORS` は、`TooLong` を `limit` に、`PublishStopped` と組み立て・組み直しの `GitHubError` を `github` に写す。提示のコメントの長さの上限は、設計書が「上限の宣言に足す」とだけ書いていたので、`contracts/limits/github.body-chars.json`（`count: 65536`）に置く。3 つとも設計書の「設計の結果」の触るファイルに足した。

## 変更点の部品

満たす決定: 決定 1・決定 2・決定 3、受け入れ条件 2・3・4・5・6、不変条件 I1・I2

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `sections` | `notes_decide.py` | 新設 | `(body: str) -> Sections` | PR の本文から、利用者向けの変化・移行の手順・置き換える箇条の 3 つのセクションを取り出す |
| `has_notes` | `notes_decide.py` | 新設 | `(body: str) -> bool` | 単位の外の PR を代表の単位に載せる条件（「利用者向けの変化」か「移行の手順」のどちらかに、「無し」「なし」以外の中身がある）を判定する |
| `build` | `notes_decide.py` | 新設 | `(units: Sequence[UnitInput]) -> Composed` | 単位ごとの入力から、置き換える箇条を当てたブロックと SHA-256、当たらなかった箇条を組む |
| `render_block` | `notes_decide.py` | 新設 | `(unit: str, version: str, pulls: Sequence[int], changes: Sequence[str], migration: Sequence[str]) -> str` | 開始と終わりのマーカーで囲んだ 1 単位のブロックの文字列を作る |
| `digest` | `notes_decide.py` | 新設 | `(block: str) -> str` | 改行を LF にそろえ、行末の空白を除いた文字列の SHA-256 を返す |
| `blocks` | `notes_decide.py` | 新設 | `(text: str) -> list[Block]` | 本文から、開始と終わりのマーカーがそろった組を、単位・バージョン・番号・範囲つきで読み戻す |
| `inner_spans` | `notes_decide.py` | 新設 | `(text: str) -> list[tuple[int, int]]` | 組になったマーカーごとに、開始のマーカーの行の先頭から終わりのマーカーの行の末尾までの範囲を返す。名前の「内側」は組の内側の意味で、返す範囲はマーカーの行も含む。伏せ字の規則を当てる範囲として `Publisher` に渡す |
| `replace_blocks` | `notes_decide.py` | 新設 | `(body: str, notes: Sequence[UnitNotes], unmatched: str) -> str` | 本文の単位ごとのブロックと「当たらなかった置き換える箇条」の行だけを置き換える |
| `release_body` | `notes_decide.py` | 新設 | `(block: str) -> str` | マーカーを外し、`#### ` の見出しを `## ` にした Release の本文を返す |
| `notes_trailer` | `notes_decide.py` | 新設 | `(unit: str, version: str, sha256: str) -> str` | 行 `Ndf-Notes: <単位> <バージョン> <64 桁>` を作る |
| `notes_of_message` | `notes_decide.py` | 新設 | `(message: str) -> dict[tuple[str, str], str]` | 1 つのコミットのメッセージから `Ndf-Notes` の行を読む |
| `recorded` | `notes_decide.py` | 新設 | `(commits: Sequence[Mapping[str, Any]], head: str) -> Optional[dict[tuple[str, str], str]]` | `head` から first-parent でたどり、`Ndf-Notes` の行を持つ最も新しいコミットの全単位の値を返す。無ければ None |
| `mismatched` | `notes_decide.py` | 新設 | `(body: str, recorded: Mapping[tuple[str, str], str]) -> list[str]` | 値と一致しない単位（ブロックが無い単位を含む）の `<単位> <バージョン>` を返す |
| `excess` | `notes_decide.py` | 新設 | `(material: str) -> int` | 本文を提示のコメントの形にした長さが上限を超えた文字数を返す（0 以下は収まる） |
| `pull_chars` | `notes_decide.py` | 新設 | `(units: Sequence[UnitInput]) -> list[tuple[int, int]]` | PR ごとに変更点へ入る文字数を、大きい順に返す（上限を超えたときの `items`） |
| `unmatched_line` | `notes_decide.py` | 新設 | `(unmatched: Sequence[Replace]) -> str` | 承認資料の行「当たらなかった置き換える箇条: …」を作る |
| `placement_lines` | `notes_decide.py` | 新設 | `(representative: str, outside: Sequence[int], unplaced: Sequence[int], unmatched: Sequence[Replace]) -> list[str]` | 承認資料の「利用者向けの変化」のうち、振り分けの 3 行を作る |

- `build`
  - 事前条件: `UnitInput.pulls` は番号の小さい順で、本文はすべて取得済み（取得の失敗は呼び手が先に止める）
  - 事後条件: 各 `UnitNotes.block` は設計書の「版上げの PR の本文の変更点のブロック」の形で、`UnitNotes.sha256 == digest(block)` が成り立つ。`Composed.unmatched` は、当てなかった置き換える箇条（指す PR が書いた PR と別のブロックにある行と、一致する項目が無い行）だけを持つ
- `blocks`
  - 事後条件: 開始のマーカーの後に別の開始のマーカーが来た組は返さない。片方だけのマーカーも返さない
- `replace_blocks`
  - 事前条件: `notes` の各単位とバージョンのブロックが `body` にある
  - 事後条件: ブロックと「当たらなかった置き換える箇条」の行の外は 1 字も変わらない

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `replace_blocks` | 置き換える先のブロックが無い | 人がブロックを消した | 単位とバージョンの組を `blocks` で探して無い | `NotesError` を送出（呼び手へ返す） | 呼び手（`notes`）が `stopped`（`precondition`）。終了コードは結果の形が決める | 何も書いていない。版上げの PR を組み立て直す |
| `notes_of_message` | 行の形が崩れている | 手で書いた行 | 正規表現に合わない | その行を読まない（値が無いのと同じ） | 出さない。照らす側で「値が無い単位」として不一致になる | — |

### 処理の手順

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `sections` | セクションが無い | その種類は空で、「中身あり」は偽 |
| `sections` | 中身が「無し」か「なし」だけ | 空で、「中身あり」は偽 |
| `sections` | 最初の `- ` の行より前に地の文がある | `sections` は地の文を先頭の項目として返す。`build` が、その PR の題名で `- <題名>（#番号）` の項目を作り、地の文をその下へ字下げして置く |
| `build`（利用者向けの変化） | そのセクションに中身が無い PR | `- <題名>（#番号）` の 1 行 |
| `build`（移行の手順） | そのセクションに中身が無い PR | 載せない。全 PR がそうなら見出しを置かない |
| `build`（置き換える箇条） | 指す PR が同じブロックにあり、正規化した文が項目の 1 行目と一致 | その項目の全体を利用者向けの変化から外す。移行の手順は外さない |
| `build`（置き換える箇条） | 指す PR が書いた PR と別のブロックにある、または一致する項目が無い | 何も外さず `unmatched` に入れる |

- 正規化: 末尾の `（#N…）` と `(#N…)` を外し、空白の続きを 1 つにする
- 繰り返しの終わる条件: 項目の切り出しは、次の行頭の `- ` か、セクションの区切り（次の `## ` の見出し・`pr-body.json` の `line` と `trailer` の行。コードブロックの中を除く）で終わる。課題を閉じる語と参照だけの行は項目に入れない
- 計算量の注意: 置き換える箇条の照合は、指す PR の項目だけと比べる（全項目と総当たりしない）

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `PullBody` | 型（`number: int`・`title: str`・`body: str`） | `notes_decide.py` | — |
| `UnitInput` | 型（`unit: str`・`version: str`・`pulls: tuple[PullBody, ...]`） | `notes_decide.py` | — |
| `Sections` | 型（`changes: tuple[str, ...]`・`changes_present: bool`・`migration: tuple[str, ...]`・`replaces: tuple[Replace, ...]`） | `notes_decide.py` | — |
| `Replace` | 型（`source: int`・`target: int`・`text: str`） | `notes_decide.py` | — |
| `UnitNotes` | 型（`unit`・`version`・`pulls: tuple[int, ...]`・`block: str`・`sha256: str`） | `notes_decide.py` | — |
| `Composed` | 型（`notes: tuple[UnitNotes, ...]`・`unmatched: tuple[Replace, ...]`） | `notes_decide.py` | — |
| `Block` | 型（`unit`・`version`・`pulls`・`start: int`・`end: int`・`text: str`） | `notes_decide.py` | — |
| セクションの見出し 3 つ | 定数 | `contracts/domains/pr-body.json` の行 `changes`・`migration`・`replaces`（`facts.value` で読む。コードに見出しの文字列リテラルを置かない） | `## 利用者向けの変化`・`## 移行の手順`・`## 置き換える箇条` |
| マーカーの名前空間 | 定数 | `identity.FIXED_WORDS["workflow_namespace"]` | `ndf` |
| `TRAILER` | 定数 | `notes_decide.py` | `Ndf-Notes` |
| 提示のコメントの長さの上限 | 設定値 | `contracts/limits/github.body-chars.json` の `count` | 65,536 |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `sections` | `changelog_decide._span`（見出しの範囲） | `grep -n "def _span" domains/release/changelog_decide.py` | 使えない。CHANGELOG の見出しの式で範囲を取り、コードブロックの中の行を見分けない |
| `has_notes` | `materials_decide`（#2601 の直しで、「利用者向けの変化なし」の表示を PR の本文で決めないようにしたため、本文を読まない） | ファイルを読んだ | 無い（新しい判定） |
| `build`・`render_block` | `changelog_decide.block` | 読んだ | 使えない。題名の 1 行だけを並べる |
| `digest` | `trail.material_digest`・`reading.sha256` | `grep -rn "hashlib.sha256" src/ndf/domains/release` | 正規化（LF・行末の空白）が無いので使えない。ハッシュの計算は `reading.sha256` と同じ `hashlib` で書く |
| `blocks`・`inner_spans`・`replace_blocks` | `approval_decide.material_head`（1 行の値を読む） | 読んだ | 使えない。組の範囲を扱わない |
| `release_body` | `changelog_decide.notes` | 読んだ | 削除する側。見出しの直しが無い |
| `notes_trailer`・`notes_of_message` | `record_decide.unit_trailer`・`units_from_message` | 読んだ | 形を合わせる（`<単位> <バージョン> <値>`）。値の型が違うので関数は分ける |
| `recorded` | `record_decide._first_parent_messages`・`approved_units` | 読んだ | `_first_parent_messages` を公開の名前にして使う |
| `mismatched` | 無し | `grep -rn "sha256" src/ndf/domains/release` | 新設 |
| `excess` | `approval_decide.render_request` | 読んだ | 使う。HEAD は 40 桁の仮の値、資料の SHA-256 は 64 桁の仮の値で長さを求める |
| `pull_chars`・`unmatched_line`・`placement_lines` | `materials_decide._pull_line` | 読んだ | 使えない。CI の件数の行である |

### 単体テストの観点

保存先は `plugins/ndf/tests/domains/release/test_release_notes.py`（新設）。

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `sections` | 3 つのセクションを取り出す | 箇条の無い地の文だけ・コードブロックの中の `## `・`- `。最後の見出しのセクションの後ろの `モード: ` の行・レビュー言語の指定・生成の署名・`Closes #N` が項目に入らない | — |
| `has_notes` | どちらかに中身がある PR は真 | 「無し」「なし」だけ・セクションが無い | — |
| `build` | 2 本の PR で番号の順・`（#番号）`・入れ子を保ち 1 行も落とさない | 移行の手順が 0 件で見出しが無い・置き換える箇条の番号の大小が逆 | 一致しない箇条は外さず `unmatched` に入る |
| `digest` | 同じ文字列は同じ値 | CRLF と LF・行末の空白だけの違いは同じ値 | — |
| `blocks`・`inner_spans` | そろった組を読む | 開始のマーカーだけ・組の間に別の開始 | 対にならないマーカーは組に数えない |
| `replace_blocks` | ブロックと 1 行だけが変わる | — | ブロックが無いと `NotesError` |
| `release_body` | マーカーを外し見出しを `## ` に | 移行の手順の無いブロック | — |
| `notes_trailer`・`notes_of_message`・`recorded` | 書いた行を読み戻す。最も新しいコミットの全単位を読む | 行を持たないコミットが後ろにある | 形の崩れた行は読まない |
| `mismatched` | 一致すれば空 | 改行と行末の空白の違いは一致 | 1 字違う・ブロックが無い単位を返す |
| `excess`・`pull_chars` | 上限内は 0 以下 | 本文だけなら上限内でコメントの形で超える | — |

## 含む PR の取得

満たす決定: 決定 2、受け入れ条件 2・6、不変条件 I1・I2

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `pull_facts` | `gather.py` | 変更 | `(hub: GitHub, numbers: Sequence[int]) -> list[materials_decide.PullFact]` | 題と CI に加えて本文を読む（`PULL_SELECTION` に `body` を足す）。PR でない番号（GraphQL の node が null。squash の件名の `(#N)` が課題を指すものなど）を落とすのは今のまま |
| `included_commits` | `gather.py` | 新設 | `(repo_git: git_mod.Git, since: str, until: str, production: str, formats: names_decide.NameFormats) -> dict[int, str]` | 範囲の含む PR の番号から、件名に番号を読んだコミットの SHA への対応を返す |
| `included` | `gather.py` | 変更 | シグネチャは変えない | `included_commits` のキーを小さい順に返す（責務と失敗の扱いは今のまま） |
| `changed_by_pull` | `gather.py` | 新設 | `(repo_git: git_mod.Git, commits: Mapping[int, str]) -> dict[int, frozenset[str]]` | PR ごとに、そのコミットと第 1 親の差分のファイルを返す |
| `outside_span` | `gather.py` | 新設 | `(scope: Scope, hub: GitHub, kind: SpanKind, formats: names_decide.NameFormats, remote: str, production: str, representative_since: str, merge: Mapping[str, Any]) -> OutsideSpan` | 単位の外の PR を集める範囲の起点と、除く番号を、設計書の「直前の終点」の表で決める。`merge` は設定の `branch_strategy.merge` で、`record.bump_pull` へそのまま渡す |

- `pull_facts`
  - 事後条件: 返す `PullFact` は `body` を持つ。返る件数が渡した番号より少なくても失敗にしない。足りない番号は PR でないので、呼び手（`assemble._facts`・`notes.rebuild`）は含む PR にも変更点にも入れず、変えたファイルの読み取りと振り分けも返った番号だけで行う。読み取りの失敗は件数でなく `GitHubError` で知る（GraphQL は「その番号の PR が無い」だけの誤りを null で返し、ほかの誤りは `GitHubError` にする）
  - 副作用: GitHub の GraphQL を `github.graphql-batch-checks` 件ごとに 1 回
- `included_commits`
  - 事後条件: 値の SHA は、範囲の終点の first-parent か、スプリントブランチのマージの第 2 親の first-parent にある
  - 副作用: `git log` を範囲ごとに 1 回と、単位のマージごとに 1 回
- `changed_by_pull`
  - 副作用: `git diff --name-only -z <sha>^1 <sha>` を PR ごとに 1 回
- `outside_span`
  - 事前条件: `kind` が `TRUNK` か `UNITS` で、ディレクトリが根でない単位がある。当たるかは呼び手が見てから呼ぶ
  - 当たらないまま呼ばれたときは、この関数は API を呼ばずに `OutsideSpan(representative_since, frozenset())` を返す
  - 呼び手の `assemble._facts` は、`merge` に `setting.strategy.section["merge"]` を渡す。既定の値は持たせない。`tagging._release_notes` と同じ設定を渡すことで、`merge.commit` が `rebase` のときも同じ PR を選ぶ
  - 事後条件: 起点の SHA は手元の履歴にある
  - 副作用: リモートのタグを読む（`RemoteTags`）。`record.bump_pull` で PR の一覧・コミットを読む。直前の終点が手元に無ければ `git fetch <remote> refs/pull/<番号>/head`

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `pull_facts` | 本文を読めない | API の誤り・レート制限 | `hub.nodes` の `GitHubError` | 呼び出し元へ返す | 組み立ては `stopped`（`github`） | push の前なので何も残らない。打ち直せる |
| `included_commits`・`changed_by_pull` | git が失敗する | 浅い取得・壊れた参照 | `git_mod.GitError` | 呼び出し元へ返す | `stopped`（`precondition`） | 打ち直せる |
| `outside_span` | 版上げの PR・コミット・比較の API が失敗する | API の誤り | `GitHubError` | 呼び出し元へ返す（I2 と同じ） | `stopped`（`github`） | push の前。打ち直せる |
| `outside_span` | タグのコミットに当たる版上げの PR が 2 つ以上ある | 同じリリースブランチの名前の PR が、同じコミットで本番へ入ったと読める | `record.ManyBumpPulls` | 呼び出し元へ返す | `stopped`（`precondition`）。当たった PR の番号を出す | push の前。打ち直せる |
| `outside_span` | `refs/pull/<番号>/head` を取得できない | 権限・ネットワーク | `fetch` の終了コード | `GitError` を送出 | `stopped`（`precondition`） | 打ち直せる |

### 処理の手順

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `outside_span` | 版数を持つ `merge_base_branch`（開発のベースブランチから本番ブランチへ入れる方式で、バージョンの保存先を持つもの。`kind` が `BASE`） | 代表の単位の範囲の起点。API を呼ばない |
| `outside_span` | リモートの正式タグが本番の first-parent に無い | 代表の単位の範囲の起点 |
| `outside_span` | タグのコミットに版上げの PR が無いか、その PR に `Ndf-Included-Pulls` の行を持つコミットが無い | タグのコミット。除く番号は空 |
| `outside_span` | 組み立てのコミットが見つかった | その第 1 親と範囲の終点の merge-base。除く番号はそのコミットの含む PR の行の番号 |

- 繰り返しの終わる条件: 組み立てのコミットは、PR のコミットを古い順に見て最初に `Ndf-Included-Pulls` を持つもの
- 計算量の注意: 直前の終点を調べない設定では、API の呼び出しを増やさない

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `OutsideSpan` | 型（`start: str`・`excluded: frozenset[int]`） | `gather.py` | — |
| `PullFact.body` | 型の項目（`str`） | `materials_decide.py` | `""` |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `included_commits` | `gather.included` | 読んだ | 同じ履歴の読み方に SHA を残す形へ広げ、`included` はこの関数から作る |
| `changed_by_pull` | `repo_git.changed_files`・`tagging._released_by_files` の `diff` | 読んだ | `changed_files(f"{sha}^1", sha)` を使う |
| `outside_span` | `gather.prev_releases`・`names_decide.highest_tag`・`record.release_commits`・`record_decide.included_from_message` | 読んだ | タグの選び方・PR のコミットの読み方・行の読み方はこれらを使う。PR の探し方は新設の `record.bump_pull` |

### 単体テストの観点

保存先は `plugins/ndf/tests/domains/release/test_release_assemble.py`（git の履歴の模型と GitHub の偽物）。

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `pull_facts` | 本文が `PullFact.body` に入る | 空の本文。PR でない番号は落とし、失敗にしない | API の誤りを送出する |
| `included_commits` | スプリント経由の PR がスプリントブランチの側のコミットを指す | 単位のマージが 0 件 | — |
| `changed_by_pull` | 単位のマージ全体ではなく PR のコミットの差分 | 第 1 親が無いコミット | — |
| `outside_span` | 4 行の場合のそれぞれ。squash・rebase で直前の終点が祖先でない履歴 | 消したプラグインのタグが最も新しい | API の誤りで送出する。`merge_base_branch` で API を呼ばない |

## 組み立て

満たす決定: 決定 1・決定 2・決定 3、受け入れ条件 1・2・6・12、不変条件 I1・I2・I6

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `assemble` | `assemble.py` | 変更 | `(root: Path, hub: GitHub, target: Target, strategy: Strategy) -> Built` | 引数 `today` を消す。変更点を組み、長さを確かめてから、バージョンと `Ndf-Notes` の行のコミットを push し、本文にブロックを載せて PR を作る |
| `_write` | `assemble.py` | 変更 | `(root: Path, decl: decl_mod.NdfSettings, read: _Read) -> list[str]` | 引数 `formats`・`today` を消す。保存先でバージョンを書き、設定の手順を流す。CHANGELOG を書かず、書いてよいパスに足さない |
| `_facts` | `assemble.py` | 変更 | シグネチャは変えない | 含む PR の本文・コミット・変えたファイルを読み、単位ごとの PR と単位の外の PR を振り分けて `_Read` に入れる |
| `_compose` | `assemble.py` | 新設 | `(read: _Read, publisher: Publisher) -> notes_decide.Composed` | 単位ごとの入力を作り、`build` で組み、各ブロックを伏せ字の検査に通した文字列で組み直す |
| `_notes_trailers` | `assemble.py` | 新設 | `(notes: Sequence[notes_decide.UnitNotes]) -> str` | 全単位の `Ndf-Notes` の行を返す |
| `_unit_trailers` | `assemble.py` | 変更 | シグネチャは変えない | 代表の単位の `Ndf-Unit-Pulls` に、代表へ載せた単位の外の PR を足す |
| `_open_pr` | `assemble.py` | 変更 | シグネチャは変えない | 本文を `Publisher.edit_body(..., steady=notes_decide.inner_spans)` で書く |
| `collect` | `assemble.py` | 変更 | シグネチャは変えない | 承認資料の材料に、組んだ変更点と振り分けを入れる（`materials` の出力も同じ本文の形になる） |
| `TooLong` | `assemble.py` | 新設 | `class TooLong(AssembleError)`。項目 `excess: int`・`items: list[dict]` | 上限を超えたことと、直す先（PR ごとの文字数）を運ぶ |

- `assemble`
  - 事前条件: 設定に CHANGELOG の項目が残っていない（`ndf_settings.load` と `branch_strategy.load` が先に止める）
  - 事後条件: push したコミットの差分に `CHANGELOG.md` が無い。コミットのメッセージは含む PR の行・単位ごとの行・全単位の `Ndf-Notes` の行を持つ。PR の本文の各ブロックの `digest` は、その単位の `Ndf-Notes` の値と一致する
  - 副作用: git のコミットと push、GitHub の PR の作成と本文の書き込み、伏せ字のための公開範囲の照会
- `_compose`
  - 副作用: `Publisher.guarded` を通して公開範囲を照会する

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `assemble` | 含む PR の本文を読めない | API の誤り | `pull_facts` の `GitHubError` | 呼び出し元へ返す（I2） | `stopped`（`github`） | push の前。打ち直せる |
| `assemble` | 長さの上限を超える | PR の本文が長い | `notes_decide.excess(render(facts)) > 0`（push の前） | `TooLong` を送出 | `stopped`（`limit`）。`outputs.excess` と `items` | 何も書かない。PR の本文を縮めて打ち直す |
| `_compose` | ブロックに秘密の環境変数の値がある | 本文に値が書かれた | `Publisher.guarded` の `SteadySecret` | 呼び出し元へ返す | `stopped`（`precondition`）。値は出さない | push の前。本文を直して打ち直す |
| `_open_pr` | 本文を書けない | API の誤り | `GitHubError` | 呼び出し元へ返す | `stopped`（`github`） | ブランチと PR は残る。PR を閉じて組み立て直す（今と同じ） |

### 処理の手順

`_facts` の中の順序は設計書の「処理の流れ」のとおりで、振り分けは本文の取得の後に行う。表の 3 行目の `has_notes` が PR の本文を読むためである。

`included_commits`・`changed_by_pull`・`pull_facts` は、各単位の範囲の PR に加えて、`outside_span` の範囲にあって代表の単位の範囲に無い PR にも当てる。`outside_span` の起点は代表の単位の範囲の起点より前になることがあり（設計書の「止まったバージョンの変更点の届け方」）、その間の PR も表の 3 行目で代表の単位に載りうるためである。本文は、当てた PR の番号をまとめて 1 度だけ取得する。

振り分けは次の表で決める。

| 条件の組み合わせ | 結果 |
| --- | --- |
| 単位のディレクトリが根 | 単位の範囲の含む PR をすべてその単位に載せる |
| PR の変えたファイルに単位のディレクトリの下がある | その単位に載せる（複数の単位に当たればそれぞれに載せる） |
| どの単位のディレクトリも変えず、`has_notes` が真で、`outside_span` の範囲にあり、除く番号でない | 代表の単位（`_select_branch_unit`）に載せ、含む PR と代表の `Ndf-Unit-Pulls` に足す |
| どの単位のディレクトリも変えず、上に当たらない | 載せず、「どの単位の変更点にも載らない PR」に並べる |

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `_Read` | 型。項目を足す: `outside: tuple[int, ...]`（代表へ載せた番号）・`unplaced: tuple[int, ...]`・`representative: str` | `assemble.py` | — |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `_compose` | `Publisher.guarded`・`notes_decide.build` | 読んだ | 使う |
| `_notes_trailers` | `assemble._unit_trailers` | 読んだ | 同じ形（1 行ずつ改行で連ねる）で書く。値が違うので関数は分ける |
| `TooLong` | `AssembleError` | 読んだ | 派生にする。`cli._ERRORS` で `limit` に写す |

### 単体テストの観点

保存先は `plugins/ndf/tests/domains/release/test_release_assemble.py`。

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `assemble` | `CHANGELOG.md` の有無によらず差分に無い。本文のブロックとコミットの値が一致する | 単位 2 つ・根でない単位 1 つ・`github_release` が偽でもブロックを載せる | 本文の取得の誤りで push しない。上限を超えると push せず `TooLong` |
| `_write` | 保存先と手順の `writes` だけを書いてよいパスにする | — | — |
| `_facts` | 振り分けの表の 4 行 | 起点の違う 2 単位で古い単位だけを上げる。件名の末尾が課題の番号のコミットが範囲にあっても組み立てが通り、その番号は含む PR にも変更点にも入らない | — |
| `_compose` | 伏せ字の後の文字列で SHA-256 を求める | — | 秘密の環境変数の値で止まる |
| `_unit_trailers` | 代表の単位の行に単位の外の PR が入る | 単位 1 つでは行を書かない | — |

## 承認資料

満たす決定: 決定 1・決定 2、受け入れ条件 2・5

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `render` | `materials_decide.py` | 変更 | シグネチャは変えない | 「利用者向けの変化」に、ファイルの件数・振り分けの 3 行・単位ごとの `### <単位> <バージョン>` とブロックを出す。件数と「利用者向けの変化なし」はファイルの変化だけで決める（#2601 の直しを保つ。PR の本文が「無し」でも、リリース対象のファイルが変わっていれば「利用者向けの変化なし」と出さない） |

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `Facts` | 型。項目を足す: `notes: tuple[notes_decide.UnitNotes, ...]`・`representative: str`・`outside: tuple[int, ...]`・`unplaced: tuple[int, ...]`・`unmatched: tuple[notes_decide.Replace, ...]` | `materials_decide.py` | 空のタプルと空文字列 |

### 単体テストの観点

保存先は `plugins/ndf/tests/domains/release/test_release_decide.py`。

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `render` | 単位ごとのブロックが見出しの後に並ぶ | 件数の行は、ファイルの変化だけで決まる。リリース対象のファイルが 0 件の場合も、PR の本文が「無し」だけの場合も、件数の行は PR の本文の中身で変わらない | — |

## 組み直し

満たす決定: 決定 3・決定 4、受け入れ条件 7、不変条件 I2

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `rebuild` | `notes.py` | 新設 | `(hub: GitHub, strategy: Strategy, number: int, publisher: Publisher) -> Rebuilt` | ブロックの番号から PR の本文を読み直し、`_compose` と同じ手順で組んでから、知らせ → コミットの追加 → 本文の置き換えの順で書く |
| `_add_commit` | `notes.py` | 新設 | `(hub: GitHub, pull: Pull, notes: Sequence[notes_decide.UnitNotes]) -> str` | 今の HEAD と同じ tree の空のコミットに全単位の `Ndf-Notes` の行を書き、ブランチを早送りで進めて新しい HEAD を返す |
| `_notify_reset` | `notes.py` | 新設 | `(hub: GitHub, number: int, head: str) -> None` | 承認済みの head で値が変わるとき、その head を指す知らせのコメントを 1 件足す。同じ head を指すコメントがあれば足さない |
| `cmd_notes` | `cli.py` | 新設 | `(args: argparse.Namespace) -> dict` | `rebuild` を呼び、設計書の「サブコマンド `ndf release-steps notes`」の出力の形にする |

- `rebuild`
  - 事前条件: PR が開いていて、head がこのリポジトリにあり、head のブランチ名が設定のリリースブランチの書式に合う。本文にブロックがあり、版上げのコミットの行にあるすべての単位のブロックがそろう
  - 手順: 組み立ての `_compose` と同じく、`notes_decide.build` で組み、各ブロックを `publisher.guarded(..., steady=notes_decide.inner_spans)` に通し、通した後の文字列で `digest` を求める。本文の書き込み（`edit_body(steady=inner_spans)`）は同じ規則で検査するので、書いた本文のブロックはこの値と一致する。伏せ字の検査の前の文字列で値を求めると、書くときに置き換わった本文とコミットの値が合わず、承認が `stale` のまま公開も止まる。この手順は知らせの投稿とコミットの追加より前に終える
  - 事後条件: 本文のブロックの `digest` が、HEAD から読む `recorded` の値と一致する。値が変わらなければコミットを足さない
  - 副作用: PR の本文・コメント・コミットの読み取り、伏せ字のための公開範囲の照会、知らせのコメントの投稿、git のコミットと参照の更新（API）、本文の書き込み
- `_add_commit`
  - 副作用: `POST git/commits`（tree は HEAD の tree、親は HEAD）と `PATCH git/refs/heads/<head_ref>`（`force: false`）
- `_notify_reset`
  - 副作用: PR のコメントを読み、無ければ `Publisher.comment` で 1 件足す

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `rebuild` | ブロックが無い・PR が閉じている | 旧い組み立て・閉じた PR | `blocks` が空・`pull.state` | `NotesError("precondition")` を送出 | `stopped`（`precondition`） | 何も書かない |
| `rebuild` | 版上げの PR でない | フォークの PR・ほかのブランチの PR の番号を渡した | `pull.cross_repository`・`is_release_branch(pull.head_ref)` | `NotesError("precondition")` を送出 | `stopped`（`precondition`） | 何も書かない |
| `rebuild` | 一部の単位のブロックが無い | 手の編集でブロックを消した・終わりのマーカーを壊した | 版上げのコミットの行にある単位が `blocks` に無い | `NotesError("precondition")` を送出 | `stopped`（`precondition`） | 何も書かない。本文を戻して打ち直す |
| `rebuild` | 含む PR の本文・今の承認を読めない | API の誤り | `GitHubError` | 呼び出し元へ返す | `stopped`（`github`） | 何も書かない。打ち直せる |
| `rebuild` | 上限を超える | 本文が長い | `excess > 0` | `TooLong` を送出 | `stopped`（`limit`） | 何も書かない |
| `rebuild` | ブロックに秘密の環境変数の値がある | 含む PR の本文に値が書かれた | `Publisher.guarded` の `SteadySecret`（知らせとコミットの追加より前） | `NotesError("precondition")` を送出 | `stopped`（`precondition`）。値は出さない | 何も書かない。含む PR の本文を直して打ち直す |
| `rebuild` | 公開範囲を照会できない | API の誤り | `Publisher.guarded` の `GitHubError` | 呼び出し元へ返す | `stopped`（`github`） | 何も書かない。打ち直せる |
| `_notify_reset` | コメントを投稿できない | API の誤り | `GitHubError` | 呼び出し元へ返す | `stopped`（`github`） | コミットを足していない。打ち直せる |
| `_add_commit` | 早送りできない | 先に別のコミットが積まれた | `PATCH` の 422 | `GitHubError` を送出 | `stopped`（`github`） | 作ったコミットは参照されないまま残る（GitHub が後で消す）。打ち直せる |
| `rebuild` | コミットを足した後に本文を書けない | API の誤り | `edit_body` の `GitHubError` | 呼び出し元へ返す | `stopped`（`github`）。`outputs.approval_reset` は成功したときと同じ値 | 打ち直すと値は同じなので、コミットを足さずに本文だけを書く |

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| 2 つの会話のセッションが `notes` を打つ | 版上げのブランチ・PR の本文 | 参照の更新を早送りだけにする。後から来た側は 422 で止まる | 同じ状態で打ち直すと `changed` が偽。知らせのコメントは同じ head を指すものがあれば足さない |
| `notes` と `approval-check` の workflow | PR の HEAD と本文 | 排他しない。判定は読んだ時点の本文とコミットで決まり、コミットを足すか本文を書けば workflow が打ち直される | — |

### ログと記録の出力

| 関数 | 出すもの | レベルまたは書き先 | 出さないもの |
| --- | --- | --- | --- |
| `cmd_notes` | `outputs.changed`・`outputs.head`・`outputs.approval_reset`、`items` に単位ごとの `unit`・`version`・`pulls`・`notes_sha256` | 結果 JSON | PR の本文の全文 |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `rebuild` | `gather.pull_facts`・`land.approval_state`・`notes_decide`・`Publisher.guarded` | 読んだ | 使う。承認済みかは `land.approval_state(..., notes_checked=False)` の `judgment.approved` で読む（承認の方式によらない。本文のブロックの不一致は判定に使わない）。伏せ字の検査は `_compose` と同じく `guarded` に `steady=notes_decide.inner_spans` を渡す |
| `_add_commit` | `adapters.github` のコミットの作成 | `grep -n "git/commits" src/ndf/adapters/github.py src/ndf/domains/release/*.py` | 読み取り（`commit_parents`）しか無い。`hub.rest` で POST と PATCH を打つ |
| `_notify_reset` | `trail._has_trusted_mark`（印つきのコメントの有無） | 読んだ | 使う。印は `notes_decide` に置く固定の 1 行と head の SHA |
| `cmd_notes` | `cli.cmd_approval_state` の形 | 読んだ | 同じ形で書く |

### 単体テストの観点

保存先は `plugins/ndf/tests/domains/release/test_release_notes.py`。

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `rebuild` | 本文を差し替えて打つと、ブロックと 1 行だけが変わり、全単位の行のコミットが 1 つ足される | 片方の単位の PR だけ変えても新しいコミットは両方の行を持つ。同じ状態の打ち直しで `changed` が偽。手で直した本文はコミットを足さずに戻る。伏せ字に置き換わる語（秘密の形など）を含む本文でも、書いた本文のブロックとコミットの値が一致する | ブロックが無い・閉じた PR で止まる。本文の書き込みの失敗の後の打ち直しで直る。秘密の環境変数の値を含むと、知らせもコミットも書かずに止まる |
| `_notify_reset` | 承認済みで値が変わるとコミットより先に 1 件 | 同じ head を指すコメントがあれば足さない | 投稿の失敗でコミットを足さない |
| `_add_commit` | tree が HEAD と同じ | — | 早送りできないと止まる |

## 承認の提示と判定

満たす決定: 決定 3、受け入れ条件 7、不変条件 I3

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `recorded_notes` | `trail.py` | 新設 | `(hub: GitHub, pull: Pull) -> Optional[dict[tuple[str, str], str]]` | 開いた PR のコミット（`hub.compare_commits(pull.base_ref, pull.head_sha)`）から `notes_decide.recorded` の値を読む。1 回の実行で `(repo, head_sha)` ごとに 1 度だけ読む |
| `notes_gap` | `trail.py` | 新設 | `(hub: GitHub, pull: Pull, body: Optional[str] = None) -> list[str]` | 本文（省けば `pull.body`）のブロックがコミットの値と違う単位を返す。値が無い PR は空 |
| `judged` | `trail.py` | 変更 | シグネチャは変えない | `notes_gap(hub, pull)` が空でなければ、証跡によらず `approval_decide.notes_stale` の判定を返す |
| `present` | `trail.py` | 変更 | シグネチャは変えない | 資料のブロックと本文のブロックの両方を `notes_gap` で照らし、違えば提示しない。投稿の前に `excess` を確かめる。投稿は `steady=notes_decide.inner_spans` |
| `answer` | `trail.py` | 変更 | シグネチャは変えない | 書く前に `notes_gap` を照らし、違えば書かない |
| `notes_stale` | `approval_decide.py` | 新設 | `(units: Sequence[str], head: str) -> Judgment` | 本文の不一致の `stale` の判定と文を作る |
| `_review_state` | `land.py` | 変更 | シグネチャは変えない | レビューの承認の前に `notes_gap` を照らし、違えば `notes_stale` |
| `Lander._review_refusal`・`Lander._approved_at` | `land.py` | 変更 | シグネチャは変えない | GitHub のレビューの方式でも `notes_gap` が空でなければ承認と数えない |

- `recorded_notes`
  - 事後条件: 同じ実行で同じ head を 2 回渡しても、API は 1 度だけ呼ぶ。マージキューの読み直しで増えない
  - 副作用: GitHub の compare の API（ページ送り）

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `recorded_notes` | コミットを読めない | API の誤り | `GitHubError` | 呼び出し元へ返す（承認と数えない側へ倒す） | 提示・回答は `stopped`。判定の workflow（`approval-check`）は、今の `domains/release/cli.py` の `_stopped_of` が `GitHubError` を `stopped` に写す扱い（待てば直る誤りは `infra_wait`、ほかは `unknown`）を変えない | 書いていない。打ち直せる |
| `present` | 資料か本文のブロックが値と違う | 古い資料・書き直した本文 | `notes_gap` | `TrailError` を送出 | `stopped`（`refused`）。違う単位を示し、`notes` と資料の組み直しを案内する | 打ち直せる |
| `present` | 提示のコメントの形が上限を超える | 組み立ての後に資料が伸びた | `notes_decide.excess` | `TrailError` を送出 | `stopped`（`refused`）。ブロックの外を縮めるよう示す | 打ち直せる |
| `answer` | 本文のブロックが値と違う | 承認の前に本文が直された | `notes_gap` | `TrailError` を送出 | `stopped`（`refused`） | 証跡は書かない |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `recorded_notes` | `record.release_commits` | 読んだ | マージ済みの PR だけを読む（マージコミットが要る）ので使えない。`hub.compare_commits` を使う |
| `notes_gap` | `notes_decide.mismatched` | — | 使う |
| `notes_stale` | `approval_decide.Judgment`・`STALE` | 読んだ | 使う |

### 単体テストの観点

保存先は `plugins/ndf/tests/domains/release/test_trail.py`・`test_release_approval.py`。

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `judged`・`_review_state`・`_review_refusal`・`_approved_at` | 一致すれば今の判定のまま | 改行と行末の空白の違いは一致。行の無い PR は照らさない | 1 字変えると `stale`（証跡でもレビューでも）。戻すと `approved` |
| `present` | 一致すれば提示する | — | 古い資料で止まる。上限を超えると止まる |
| `answer` | 一致すれば書く | — | 不一致で書かない |
| `recorded_notes` | 同じ head の 2 回目は API を呼ばない | — | API の誤りを送出する |

## 本文の伏せ字

満たす決定: 決定 3、不変条件 I4

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `guarded` | `publish.py` | 変更 | `(self, *texts: str, assume_public: bool = False, steady: Optional[Callable[[str], Sequence[tuple[int, int]]]] = None) -> tuple[list[str], dict[str, int]]` | `steady` が返す範囲の内側だけ、アカウント名を伏せ字に置き換えず、秘密の環境変数の値があれば `SteadySecret` を送出する。外側と `steady` を省いた呼び手は今の検査のまま |
| `edit_body`・`comment_unchanged` | `publish.py` | 変更 | 末尾に `steady` の同じ引数を足す | `guarded` へ渡す |
| `_steady_scrub` | `publish.py` | 新設 | `(text: str, spans: Sequence[tuple[int, int]], public: bool, private: set[str], accounts: Iterable[str], bare: Optional[str]) -> Scrubbed` | 範囲の内側と外側に分けて `scrub` を当て、内側は `accounts=()` と秘密の形だけで伏せる |
| `whole` | `publish.py` | 新設 | `(text: str) -> list[tuple[int, int]]` | 本文の全体を 1 つの範囲として返す（公開の Release の本文に使う） |
| `SteadySecret` | `publish.py` | 新設 | `class SteadySecret(Exception)` | 内側に秘密の環境変数の値があることを知らせる。値は持たない |
| `locate` | `publish.py` | 新設 | `(self, text: str) -> list[tuple[int, str]]` | `text` の全体を `steady=whole` と同じ規則で調べ、当たった所の行番号（1 から）と規則の種類（秘密の形・秘密の環境変数の値・非公開の参照・ホームのパス・メール）を返す。当たった値は返さない。何も書かない |

- `guarded`
  - 事後条件: 内側の結果は、打つ環境のアカウント名と秘密の環境変数に依らない
  - 副作用: 公開範囲の照会（今のまま）

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `guarded` | 内側に秘密の環境変数の値がある | 本文に値が書かれた | `run_log.secret_values()` の値が内側に現れる | `SteadySecret` を送出 | 呼び手が `stopped`（`precondition`）。値は出さない | 何も書かない |
| `guarded` | 公開範囲を照会できない | API の誤り | `hub.visibilities` | 今のまま | 今のまま | 今のまま |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `_steady_scrub` | `scrub`・`run_log.secret_spans(text, secrets=[])`・`run_log.replace_spans` | 読んだ | 使う。秘密の形だけを求めるには `secrets=[]` を渡す |
| `whole` | 無し | `grep -n "def " src/ndf/adapters/publish.py` | 新設 |
| `locate` | `scrub`・`Publisher.guarded` | 読んだ | `guarded` は件数の和しか返さず、当たった行が分からない。同じ規則を使って行を返す関数を新設 |
| `SteadySecret` | `run_log` の例外 | 読んだ | 無い。新設 |

### 単体テストの観点

保存先は `plugins/ndf/tests/adapters/test_publish.py`。

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `guarded`（`steady` あり） | アカウント名の違う 2 つの環境で内側が同じ文字列。外側の同じ語は置き換わる | 開始のマーカーだけの本文は内側が無い | 内側に秘密の環境変数の値があると `SteadySecret` |
| `guarded`（`steady` なし） | マーカーの内側のアカウント名も置き換わる | — | — |
| `locate` | 当たった行番号と種類を返し、戻り値に値を含まない | 当たりが無ければ空 | 秘密の環境変数の値の行も返す |

## 承認資料の確認

満たす決定: 決定 1・決定 3、不変条件 I1

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `mask_notes` | `reading.py` | 新設 | `(text: str) -> tuple[str, tuple[str, ...]]` | ブロックを単位ごとの 1 行の目印に置き換えた本文と、元のブロックの並びを返す |
| `restore_notes` | `reading.py` | 新設 | `(masked: str, kept: Sequence[str]) -> Optional[str]` | 目印の行を元のブロックに戻す。目印が消えた・変わった・増えたら None |
| `material_hashes` | `reading.py` | 変更 | `(text: str, expected: str, masked: bool = False) -> tuple[str, str]` | `masked` が真なら、1 つ目を目印の形、2 つ目を戻した形から求める。`text` は戻した形で受ける。2 つの値の使い道は設計書の「承認資料の確認（`gate`）とブロック」の表にある |
| `material_matches` | `reading.py` | 変更 | `(text: str, expected: str, done: Mapping[str, Any], masked: bool = False) -> bool` | 戻した形で受け、`material_hashes` と同じ使い分けで照らす |
| `_material_changed` | `reading.py` | 変更 | `(done, docs, view, material, masked: bool) -> bool` | 呼び手 `check`（`records reading check`）が `gate == "release"` を `masked` に渡し、`material_matches` へ渡す。`material` が無い経路はコメントと本文を照らすので変えない |
| `Run.publish_all` | `gate.py` | 変更 | シグネチャは変えない | `--gate release` では `steady=notes_decide.inner_spans` を渡す。`SteadySecret` は `Precondition` にする |
| `post_material` | `gate.py` | 変更 | シグネチャは変えない | 戻した形を投稿する。`publish_all` を通らず `Publisher.comment_unchanged` を直接呼ぶので、`--gate release` ではここでも `steady=notes_decide.inner_spans` を渡し、`SteadySecret` は `Precondition` にする |
| `working_material` | `gate.py` | 変更 | シグネチャは変えない | 返す本文は戻した形。前の確認のコピーを照らす `material_matches` に、`--gate release` なら `masked=True` を渡す |
| `complete_check` | `gate.py` | 変更 | シグネチャは変えない | `material.md` は戻した形で読む。`--gate release` での 2 つの形の使い分けは、表の下の `complete_check` の箇条にある。`Final` に項目 `masked: bool` を足し、`Final.sha256` は目印の形から求める |
| `plan_reads` | `gate.py` | 変更 | シグネチャは変えない | `material.md`・`previous-material.md` を目印の形で置き、元のブロックを `Plan` に持つ |
| `verify_worker` | `gate.py` | 変更 | シグネチャは変えない | ハッシュの照合を目印の形で行った後、`_unmask_material` で戻す。戻せなければ欠け |
| `_unmask_material` | `gate.py` | 新設 | `(run: Run, plan: Plan) -> Optional[str]` | `material.md` を戻した形に書き戻す。戻せなければ読ませる前の本文を書き戻して None |
| `drive_gate` | `gate.py` | 変更 | シグネチャは変えない | 止まる経路（`Incomplete`・`Stop`・変更要求）でも、返す前に `_unmask_material` を通す。読ませる対象が無く `verify_worker` を呼ばない経路では、`complete_check` の前に通す（戻すのは 1 回の実行で 1 度） |
| `write_records` | `gate.py` | 変更 | シグネチャは変えない | 1 つ目のハッシュを目印の形、2 つ目と前の確認のコピーを戻した形で書く |
| `body_edited` | `gate_decide.py` | 変更 | シグネチャは変えない | 読み手役が PR の本文から承認資料へ写した行を変えたかを、戻した形どうしで比べて判定する（目印の行は戻した後に残らないので、変えた行に数えない） |

- `complete_check`（`--gate release`）
  - 目印の形（`mask_notes` を通した本文）を使う処理: 読ませた本文のハッシュ、残った文の引き継ぎの照合（前の確認で 2 回目にも残った文が、今の承認資料にまだあるかを照らす処理）、変わった段落の切り出し
  - 戻した形を使う処理: `post_material`（PR へのコメントの投稿）、同じコメントが既にあるかの判定、PR の本文から写した行を変えたかの判定、`Final.text`
- `_unmask_material`
  - 事後条件: 関数を抜けた後の `material.md` は、必ずブロックを含む
  - 副作用: `material.md` の書き込み

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_unmask_material` | 目印の行が消えた・変わった・増えた | 読み手役が目印を直した | `restore_notes` が None | 読ませる前の本文を書き戻し、欠け（`Incomplete`）にする | `stopped`。`gaps` に「変更点の目印を変えた」 | `material.md` はブロックを含む。打ち直せる |

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| 目印の行 | 定数 | `reading.py`（`notes_decide` の単位とバージョンで埋める書式） | `（<単位> <バージョン> の変更点は NDF が入れる。読む対象外）` |
| `Plan.kept_notes` | 型の項目（`tuple[str, ...]`） | `gate.py` | `()` |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `mask_notes`・`restore_notes` | `notes_decide.blocks`・`gate_decide.strip_marks` | 読んだ | `blocks` を使う。`strip_marks` は残った文のセクションを外すもので、用途が違う |
| `_unmask_material` | `gate._put_file`・`_file_text` | 読んだ | 使う |

### 単体テストの観点

保存先は `plugins/ndf/tests/domains/records/test_reading.py`・`plugins/ndf/tests/domains/docrebuild/test_docrebuild_gate.py`。

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `mask_notes`・`restore_notes` | 戻すと 1 字も変わらない | ブロックの無い本文はそのまま | 目印の行が消えた・変わった・増えたら None |
| `material_hashes`・`material_matches` | 直後の `records reading check --material` が `material_changed` を返さない | — | ブロックを 1 字変えると返す |
| `plan_reads`・`verify_worker`・`drive_gate` | 読み手役のファイルにブロックの中身が無く、終了後の資料は元と同じ | 同じ資料の打ち直しで読み直さない | 目印を変えると欠け。変更要求で止まった後もファイルはブロックを含む |

## 公開

満たす決定: 決定 1・決定 3・決定 7、受け入れ条件 8・9・10・11・12、不変条件 I4・I5

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `publish` | `tagging.py` | 変更 | `(root: Path, hub: GitHub, revision: str, strategy: Strategy, since: Optional[str] = None, *, sleep: Callable[[float], None] = time.sleep) -> list[Made]` | 引数 `sleep` を足す（読み直しの待ちをテストで差し替える）。止まったコミットで `PublishStopped` を送出し、それより前に作ったものは残す |
| `_publish_at` | `tagging.py` | 変更 | `(here: Path, hub: GitHub, strategy: Strategy, revision: str, released: list[tuple[store_mod.Unit, str]], notes: Mapping[str, str]) -> list[Made]` | CHANGELOG を読まず、`notes`（単位 → Release の本文）を使う |
| `_released` | `tagging.py` | 変更 | シグネチャは変えない | バージョンの保存先が `tag` のとき、版上げに見えるコミットの PR が見つからなければ、読み直し、上限まで無ければ `PublishStopped`（`github`） |
| `_release_notes` | `tagging.py` | 新設 | `(hub: GitHub, repo_git: git_mod.Git, strategy: Strategy, revision: str, released: Sequence[tuple[store_mod.Unit, str]], sleep: Callable[[float], None]) -> dict[str, str]` | 設計書の「Release の本文」の表で、単位ごとの本文を決め、決めた本文を `Publisher.guarded(本文, steady=whole)` に通す。止まる行と、通した結果が変わる本文では `PublishStopped`。タグを作る `_publish_at` より前に全単位分を終える。当たった単位があっても残りの単位を調べ、全単位の当たりを `Publisher.locate` で集めて 1 度に送出する。行番号は `release_body` の行で数える（`release_body` はマーカーの行を除くほかは行を足さず消さないので、開始のマーカーの次の行が 1 になる） |
| `looks_like_bump` | `tagging.py` | 新設 | `(repo_git: git_mod.Git, revision: str, formats: names_decide.NameFormats) -> bool` | 設計書の「版上げに見えるコミット」の 3 条件のどれかに当たるかを返す |
| `bump_pull` | `record.py` | 新設 | `(hub: GitHub, formats: names_decide.NameFormats, revision: str, production: str, released: Sequence[tuple[str, str]], merge: Mapping[str, Any]) -> Optional[Pull]` | 設計書の「版上げの PR の探し方」の 2 つの方法で PR を探す。無ければ None |
| `_by_branch_name` | `record.py` | 新設 | `(hub: GitHub, formats: names_decide.NameFormats, revision: str, production: str, released: Sequence[tuple[str, str]], merge: Mapping[str, Any]) -> Optional[Pull]` | リリースブランチの名前の閉じた PR のうち、コミット `revision` で本番へ入った PR（設計書の「版上げの PR の探し方」の表）で、PR のコミットに出した単位とバージョンの `Ndf-Notes` の行があるものを返す。当たる PR が 2 つ以上なら `ManyBumpPulls` を送出する |
| `ManyBumpPulls` | `record.py` | 新設 | `class ManyBumpPulls(Exception)`。項目 `numbers: tuple[int, ...]` | 公開するコミットに当たる版上げの PR が 2 つ以上あることを運ぶ |
| `PublishStopped` | `tagging.py` | 新設 | `class PublishStopped(Exception)`。項目 `kind: str`・`revision: str`・`hits: tuple[tuple[str, int, str], ...]`（単位・行番号・規則の種類） | 止まったコミットと原因の種類と、伏せ字の検査に当たった所を運ぶ。値は持たない |
| `cmd_publish` | `cli.py` | 変更 | シグネチャは変えない | `PublishStopped` を `stopped` にし、止まったコミットの SHA・作った件数・再実行の打ち方（`gh run rerun <実行の番号> --failed`）を書く。`hits` は `items` に `{"kind": "redacted", "unit", "line", "rule"}` で出す |
| `cmd_notes_check` | `cli.py` | 新設 | `(args: argparse.Namespace) -> dict` | `ndf release-steps notes-check --file <ファイル>`。ファイルを `Publisher.locate` に通し、当たりが無ければ `ok`、あれば `stopped`（`precondition`）で `items` に行番号と規則の種類を返す。値は出さず、何も書かない |

- `_release_notes`
  - 事前条件: `release.github_release` が真（偽なら呼ばず、PR の本文も読まない）
  - 事後条件: 返す本文は、その単位のブロックの `release_body` か、`<単位> v<バージョン>` の 1 行のどちらか
  - 副作用: `commits/<SHA>/pulls`・`pulls?state=closed&head=…`・PR のコミットの読み取り、読み直しの間の `sleep`、伏せ字のための公開範囲の照会
- `bump_pull`
  - 事後条件: 返す PR は、`revision` で本番へ入った PR である。`merge`・`squash` ではマージのコミットが `revision` と一致するマージ済みの PR か `record.landed_squash(hub, production, revision)` が返す PR、`rebase` ではマージ済みの PR。閉じただけの PR（閉じて組み立て直した前の版上げの PR）は返さない
  - 副作用: GitHub の API の読み取り
  - 呼び手: `_release_notes` と `gather.outside_span`（タグのコミットを `revision` に渡す）。`merge` には、どちらも設定の `strategy.section["merge"]` を渡す（`outside_span` は `assemble._facts` から受け取った値を渡す）。同じ設定を渡すので、どちらも同じ選び方になる

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_release_notes` | 一覧・本文・コミットの取得が失敗する（404 を含む） | API の誤り | `GitHubError` | `PublishStopped("github")` を送出 | `stopped`（`github`）。止まったコミットの SHA と再実行の打ち方 | タグは作っていない。workflow の実行を再実行すると作る |
| `_release_notes` | 版上げに見えるのに上限まで PR が見つからない | 一覧が空のまま | 読み直しの回数 | `PublishStopped("github")` を送出 | 同上 | 同上 |
| `_release_notes` | 公開するコミットに当たる版上げの PR が 2 つ以上ある | 同じリリースブランチの名前の PR が、同じコミットで本番へ入ったと読める | `record.ManyBumpPulls` | `PublishStopped("precondition")` を送出 | `stopped`（`precondition`）。当たった PR の番号を出す | タグも Release も作っていない。PR を確かめてから再実行する |
| `_release_notes` | 本文のブロックが無いか値と違う | 承認の後や公開の前に本文が直された | `notes_decide.mismatched` | `PublishStopped("precondition")` を送出 | `stopped`（`precondition`）。本文の編集履歴から戻す案内 | 戻して再実行すると作る |
| `_release_notes` | 伏せ字の検査で本文が変わる | 秘密などが入っている・参照先が非公開に変わった | `guarded` の戻りが元と違うか `SteadySecret`（公開範囲を照会できない `GitHubError` は `PublishStopped("github")`） | `PublishStopped("precondition")` を送出 | `stopped`（`precondition`）。当たった単位・行番号・規則の種類を出し、値は出さない | タグも Release も作っていない。原因が本文の外（参照先の公開範囲など）なら直して再実行する。本文にあるなら、直すとコミットの値と合わなくなるので CD ではこのバージョンを公開できない。次のバージョンを出すだけでは変更点は届かないので、停止の出力は設計書の「止まったバージョンの変更点の届け方」の手順を案内する |
| `publish` | 途中のコミットで止まる | 上の各行 | `PublishStopped` | 送出する（前のコミットの結果は捨てない） | `cmd_publish` が作った件数と止まった SHA を示す | 再実行で作り終えた分は `exists` |

### 処理の手順

設計書の「Release の本文」の表を判定表とする。`_release_notes` はその表の上から順に当てはめる。読み直しは 1 回ごとに `bump_pull` の 2 つの方法の両方を打つ。

- 繰り返しの終わる条件: PR が見つかるか、`github.commit-pulls-retry` の `attempts` 回に達したとき
- 計算量の注意: 版上げに見えないコミットでは、名前で引かず、読み直さない

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| 読み直しの回数と間隔 | 設定値 | `contracts/limits/github.commit-pulls-retry.json` の `attempts`・`interval` | 5 回・10 秒 |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `bump_pull` | `tagging._released_by_branch`・`_landed_here`・`record.landed_squash` | 読んだ | `merge`・`squash` の選び方は `_landed_here` と `landed_squash` を使う。`rebase` と名前で引く方法は新設 |
| `_by_branch_name` | `record.release_commits`・`names_decide.NameFormats.branch_of`・`record.landed_squash` | 読んだ | 使う。`strict` の squash で入れた PR は `landed_squash` で見分ける |
| `_release_notes` | `notes_decide.mismatched`・`release_body`・`recorded` | — | 使う |
| `looks_like_bump` | `included_decide._MERGE`・`_LAND`・`RELEASE_TITLE` | 読んだ | 件名の式を使う。`Release: ` の前置きは `RELEASE_TITLE` から作る |
| `PublishStopped` | `TagMoved` | 読んだ | 同じく `tagging.py` の例外として置く |

### 単体テストの観点

保存先は `plugins/ndf/tests/domains/release/test_release_repos.py`・`test_release_files.py`。

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `_release_notes` | 単位 2 つの各 Release が自分のブロックで、見出しが `## ` | 行の無い PR と、版上げに見えない直接のコミットは 1 行で、後者は読み直さない。`github_release` が偽なら PR を読まない | 404 を含む誤りで作らない。値が違うと作らない |
| `looks_like_bump` | 行・squash の件名・rebase の件名・リリースブランチからのマージの件名 | — | — |
| `bump_pull` | `commits/<SHA>/pulls` が空でも名前で引ける。squash で本文に行が無くても PR のコミットの行で選ぶ。`strict` の squash で閉じた PR を名前で引ける | rebase で版数を変えたコミットの後にコミットがある。閉じて組み立て直した前の版上げの PR が同じ名前で残っていても選ばない | 当たる PR が 2 つ以上なら `ManyBumpPulls` |
| `publish` | 読み直しの途中で PR が見つかれば本文のそろった Release を作る。止まった後に同じ `--revision`・`--since` で打ち直すと残りを作る。時計を差し替えて実時間を待たない | 既にある Release は作成も更新もしない | 上限まで空なら止まる |
| `publish`（伏せ字の検査） | — | — | 秘密の形の値を含む本文では、タグも Release も作らない。停止の出力に単位と行番号があり、値が無い |
| `cmd_notes_check` | 当たりの無いファイルは `ok` | — | 当たりがあれば `stopped` で、出力に値が無い |

## 設定

満たす決定: 決定 5、受け入れ条件 13・14

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `drops_in_place` | `settings_renames.py` | 新設 | `(row: Mapping[str, Any]) -> bool` | 同じファイルの中で項目を消す行（`new` が null で、キー `new_file` を持たない）を見分ける |
| `removes` | `settings_renames.py` | 変更 | シグネチャは変えない | セクションへ移した後に消す行（`new` が null で、キー `new_file` を持つ）だけを真にする。その場で消す行を `branch-strategy migrate` へ渡さない |
| `renames_in_place` | `settings_renames.py` | 変更 | シグネチャは変えない | その場で消す行を含める |
| `Rename` | `renames.py` | 変更 | 項目 `new: Optional[str]`、`when: Mapping[str, Any]`（既定は空）を足す | 消す行と条件を表す |
| `LegacyKey` | `renames.py` | 変更 | 項目 `new: Optional[str]` | 消す項目は `new` が None |
| `load` | `renames.py` | 変更 | シグネチャは変えない | 行の `when` を読む |
| `legacy_keys` | `renames.py` | 変更 | シグネチャは変えない | 消す行は、`when` の全条件（JSON Pointer の値の一致）が成り立つ位置だけを返す |
| `_apply_row` | `renames.py` | 変更 | シグネチャは変えない | 消す行には `test` と `remove` の操作を足す |
| `migrate` | `renames.py` | 変更 | シグネチャは変えない | 消す行を含めて差分を作る |
| `legacy_detail` | `renames.py` | 変更 | シグネチャは変えない | 消す項目は「`<位置>` は消す」と示す。打つコマンドの文は今のまま |
| `_check_files` | `branch_strategy.py` | 変更 | `(files: dict[str, dict], root: Path) -> Strategy` | スキーマの検証の前に `renames.legacy_detail("project", project, root)` を見て、残っていれば止まる |
| `load`・`of_project` | `branch_strategy.py` | 変更 | シグネチャは変えない | `_check_files` に根を渡す（`of_project` は `Path(".")`） |
| `load`・`_parse` | `ndf_settings.py` | 変更 | `_parse(raw: dict, root: Path) -> NdfSettings` | `renames.legacy_detail("release", raw, root)` が文を返せば `NdfSettingsError` で止まる。項目 `changelog` を読まない |
| `require_unit_names`・`formats_of` | `names_decide.py` | 変更 | シグネチャは変えない | 見出しの書式を見ない・読まない |

`.ndf/instructions.json` の `released` を読むコードは無い（`grep -rn "released" plugins/ndf/src` で確かめた）。この項目はスキーマの検証と `ndf settings migrate` だけが扱う。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `ndf_settings.load` | `changelog` が残る | 移行していない | `legacy_detail` | `NdfSettingsError` を送出 | `stopped`（`precondition`）。項目の名前と `ndf settings migrate --root <根>` | 移行して打ち直す |
| `_check_files` | `changelog_heading` が残る | 移行していない | `legacy_detail` | `StrategyError` を送出 | 同上 | 同上 |
| `_apply_row` | 消す項目と同じ位置に別の値がある | 利用者の手の変更 | `test` の操作 | `--apply` が JSON Patch の `test` で落ちる（今の扱い） | 今のまま | 今のまま |

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| その場で消す 3 行 | 設定値 | `contracts/data/ndf-settings-renames.json` | `release` の `/changelog`、`project` の `/branch_strategy/release/changelog_heading`、`instructions` の `/released`（`when`: `{"/released/source": "changelog"}`） |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `drops_in_place` | `settings_renames.removes` | 読んだ | 既存の消す行は `new_file` を null で持つ。キーの有無で分ける |

### 単体テストの観点

保存先は `plugins/ndf/tests/domains/settings/test_renames.py`・`test_cli.py`・`plugins/ndf/tests/domains/release/test_release_names.py`。

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `migrate`・`legacy_keys` | 3 つの項目を消す差分。`--apply` の後の設定がスキーマに合う | `released.source: tags` の `released` を消さない | — |
| `ndf_settings.load`・`_check_files` | 項目が無ければ読める | — | 残っていれば名前と移行のコマンドで止まる |
| `removes`・`drops_in_place` | 既存の消す行は `removes`、新しい行は `drops_in_place` | — | — |
| スキーマ | `released.source: tags` は通る | — | 3 つの項目を持つ設定は落ちる |

## このリポジトリのスクリプト

満たす決定: 決定 6、受け入れ条件 20・21

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `release_commit_prs` | `scripts/lib/release_map.py` | 新設 | `(repo: Path, plugin: str = DEFAULT_PLUGIN) -> dict[int, str]` | 本番ブランチの履歴から番号 → バージョンを返す。その単位の `Ndf-Unit-Pulls` の行があれば件名にかかわらずその行のバージョンを使う（複数のプラグインを同じリリースで出すと、件名に入るのはリリースブランチの名前を決める 1 つのプラグインだけのため）。行が無ければ、件名が `Release: <plugin> v<正式版>` に全体一致するコミットの `Ndf-Included-Pulls` を件名のバージョンで読む。先に現れた（新しい）バージョンを採る |
| `ReleaseMap.__init__`・`from_repo`・`version_of_pr` | `scripts/lib/release_map.py` | 変更 | 引数 `changelog` を `commits` に改める | 寄せ方の名前を `release_commit` にする |
| 「表に出ない版」の注記 | `scripts/token-usage-snapshot.py` | 変更 | 引数 `--changelog` を消す | タグ（`load_releases`）から読んだ版で注記を作る |

- `release_commit_prs`
  - 副作用: `git log -z --format=%H%n%s%n%b <本番ブランチ>` を 1 回。`--first-parent` は付けない。このリポジトリは版上げの PR を merge commit で入れる（`merge.commit: merge`）ので、本番ブランチの first-parent に並ぶのはマージのコミット（件名 `Merge pull request #N from …/release/v…`）で、件名が `Release: …` の版上げのコミットは第 2 親の側にある
  - 出力の割り方: 本文（`%b`）は複数行になるので、改行ではコミットを割れない。`-z` を付けると、git はコミットの間に NUL を置く。NUL はコミットのメッセージに現れないので、出力を NUL で割れば 1 件が 1 つのコミットになる。1 件の中は、最初の改行までがハッシュ、次の改行までが件名、残りが本文である（`%H` と `%s` は改行を含まない）

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `release_commit_prs` | git の履歴を読めない | リポジトリでない | `subprocess` の終了コード | 空の対応を返し、マージの時刻へ落ちる（今の CHANGELOG が無いときと同じ） | 寄せ方が `merged_at` になる | — |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `release_commit_prs` | `release_map.load_releases`（タグの読み方）・`record_decide.units_from_message` | 読んだ | スクリプトは NDF のパッケージを読まないので、行の式を同じ形で書く |

### 単体テストの観点

保存先は `scripts/tests/test_token_usage.py`・`test_token_usage_snapshot.py`・`test_claude_p_usage.py`。

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `release_commit_prs` | 行の番号がそのバージョンへ寄る。版上げの PR を merge commit で入れた履歴（版上げのコミットがマージの第 2 親の側にある）でも読む | 行の無いリリースのコミットはマージの時刻へ落ちる。`Release: ndf v11.0.7 の変更履歴に…` を読まない。本文が複数行のコミットが続く履歴で、書く側（`git log -z` の NUL）と同じ区切りで割る。本文の中の `Release: ndf v…` の行や 40 桁の 16 進の行を、別のコミットの件名やハッシュとして読まず、`Ndf-Unit-Pulls`・`Ndf-Included-Pulls` の番号が自分のコミットのバージョンへ寄る。件名に入らない単位（`--plugin mcp-x`）でも、その単位の `Ndf-Unit-Pulls` の行の番号がその行のバージョンへ寄る | — |
| 注記 | `CHANGELOG.md` の無い作業場所で、タグから「表に出ない版」の注記が出る | — | 「読めない」の注記を出さない |

## 手順書・文書

満たす決定: 決定 1・決定 5・決定 6、受け入れ条件 15・16・17・18・19

関数を持たない。直すファイルと中身を次の表に示す。文言を照合するテストは書かず、参照切れはチェックスクリプトが見る。

| ファイル | 変える中身 |
| --- | --- |
| `plugins/ndf/skills/release/SKILL.md`・`references/release-steps.md`・`references/form-package-plugin.md`・`references/instruction-files.md` | CHANGELOG の手順を消し、変更点・`notes`・上限を超えたときの直し方・公開が止まったときの再実行・止まったバージョンの変更点の届け方を書く |
| `plugins/ndf/skills/pr/SKILL.md`・`plugins/ndf/skills/development-workflow/references/production-merge.md`・`waiting.md`・`glossary.md`・`plugins/ndf/skills/document-style/SKILL.md`・`plugins/ndf/skills/quality-gates/references/design-match.md` | 「CHANGELOG のバージョンのセクション」を「変更点」と GitHub Release に改める。`## 置き換える箇条` の書き方を足す |
| `plugins/ndf/docs/contracts/ndf-settings.md` | 3 つの項目を消し、移行を書く |
| `plugins/ndf/README.md`・`plugins/playwright-kit/README.md`・`plugins/mcp/mcp-*/README.md`（10 本）・`README.md` | 更新情報の参照先を GitHub Releases の一覧にする |
| `AGENTS.md`・`CLAUDE.md`・`docs/versioning-and-distribution.md`・`docs/plugin-development-guide.md`・`docs/specifications/` の各ファイル（設計書の「設計の結果」の一覧） | `CHANGELOG.md` の参照を変更点と GitHub Release に改める |
| `docs/glossary/glossary.json`・`docs/glossary/ndf-release.md` | 設計書の「用語」の表を反映する（「バージョンのセクション」の廃止はこの実装の PR で行う） |
| `CHANGELOG.md`・`docs/changelog/before-ndf-v10.md` | 削除 |
| `.github/workflows/release-cd.yml` | 公開のステップの説明と停止の案内を直す |
| `.github/workflows/runtime-plugin-validate.yml`・`.ndf/project.json`・`.ndf/instructions.json`・`.ndf/glossary.json` | 設計書の「ai-plugins だけの事情」の表のとおり |
