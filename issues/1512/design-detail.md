# `.ndf/` の設定: 作る・見直す・やめる時点と個人設定の詳細設計（#1512）

元の設計書は [design.md](./design.md) にある。この文書は、設計書の構成要素をファイルと関数の粒度へ下ろす。設計書の決定で説明が済むことは決定の番号で指し、この文書で新たに決めたことには理由を書く。

## モジュールマップ

触るファイルだけを示す（`*` は新設）。パスは `plugins/ndf/` からの相対で、型の関係は設計書の「構成要素」の図を指す。

```text
plugins/ndf/
├── contracts/
│   ├── domains/ndf-files.json            列 step0・enables・create・review・retire・overlays と行を足す
│   ├── domains/entrypoints.json          ndf settings の prepare・apply・show
│   ├── hooks/guards.json                 launch-answer の説明
│   └── schemas/
│       ├── ndf-settings/document.schema.json *
│       ├── ndf-settings/document-local.schema.json *
│       └── io/settings.args・settings.result・project.result の 3 つ
├── src/ndf/
│   ├── core/
│   │   ├── places.py                     add_ignore_line を公開する
│   │   └── settings_overlay.py *         共有設定に個人設定を重ねる（純粋）
│   ├── adapters/launch_records.py        回答のラベルの読み取り・回答できる会話・パスそのもののロック
│   ├── checks/spec_model.py・spec_docs.py・spec_render.py
│   ├── progress/units_invoke.py・redo.py 開発工程の create に --no-ignore-line
│   └── domains/
│       ├── settings/
│       │   ├── cli.py                    prepare・apply・show の入口
│       │   ├── launch_config_cli.py      回答できる会話の判定を launch_records へ寄せる
│       │   ├── prepare.py *              計画の作成と、計画の保存・保護の確かめ（I/O）
│       │   ├── prepare_decide.py *       計画の項目・質問・終了コードの判定（純粋）
│       │   └── apply.py *                計画の適用と適用の記録（I/O）
│       ├── hooks/guards/launch_answer.py 設定の質問への回答を記録する
│       ├── project/cli.py・write.py      --digest と書き出しの公開
│       ├── backlog/capacity_decide.py *  容量の案（純粋）
│       ├── backlog/issues_gh.py          閉じたマイルストーンの取得
│       ├── worktree/ndf_settings.py      併合を core へ移す
│       └── worktree/create.py・cli.py・guard_decide.py・session_decide.py  create --no-ignore-line とその案内
├── docs/contracts/ndf-settings.md・commands.md・files.md   ndf check --write-spec が生成する
├── skills/                               手順書 10 本
└── tests/                                下の「単体テストの観点」
```

### 依存の向きと分け方の理由

依存は次の一方向である。

```text
settings/cli → settings/prepare・settings/apply
             → settings/prepare_decide・backlog/capacity_decide・core/settings_overlay（純粋な処理）
```

`apply` は `prepare` の計画の保存と保護の確かめを使い、`prepare` は `apply` を読まない。`project`・`backlog`・`worktree` のドメインは `settings` を読まない。hook `launch-answer` は hook の import の表に収めるため、`adapters/launch_records` だけを読む。`checks/*` は契約の表とスキーマだけを読む。循環は無い。

分け方の理由: 判定（どの項目を問うか・終了コード・保護の状態の区分）は純粋な `*_decide.py` に置き、git・ファイル・GitHub に触る処理と分ける。既存の `domains/*/..._decide.py` と同じ分け方で、判定を git なしで網羅的に試せる。計画の保存と保護の確かめは `prepare` と `apply` の両方が使う。そこで、計画を作る側の `prepare.py` に置き、`apply.py` から呼ぶ。別のモジュールを立てると、両方からしか呼ばれない小さなファイルが増えるためである。

### ファイルごとの役割と関数

| パス | 種類 | 役割 1 文 | 依存する先 | クラスまたはモジュール | メソッドと最上位の関数 |
| --- | --- | --- | --- | --- | --- |
| `contracts/domains/ndf-files.json` | 変更 | 設定ごとの定義の唯一の正 | — | 表 | 列 6 つ、行 `document`・`document-local`・`settings-plan`・`settings-apply-log`、`launch-questions`・`launch-answers` の `writer` |
| `contracts/domains/entrypoints.json` | 変更 | 入口の表 | — | 表 | `ndf settings` の行の説明 |
| `contracts/hooks/guards.json` | 変更 | hook の説明 | — | 表 | `launch-answer` の `summary` |
| `contracts/schemas/ndf-settings/document.schema.json` | 新設 | 提出先の共有設定の形 | — | スキーマ | — |
| `contracts/schemas/ndf-settings/document-local.schema.json` | 新設 | 提出先の個人設定の形（`auth` を I5 で絞る） | — | スキーマ | — |
| `contracts/schemas/io/settings.args.schema.json` | 変更 | `ndf settings` の引数 | — | スキーマ | `prepare`・`apply`・`show` |
| `contracts/schemas/io/settings.result.schema.json` | 変更 | `ndf settings` の結果 | — | スキーマ | `metrics.protection`・`resume_plan`・`answers_needed`・`progressed`・`plan` |
| `contracts/schemas/io/project.result.schema.json` | 変更 | `ndf project write` の結果 | — | スキーマ | `metrics.digest` |
| `src/ndf/core/places.py` | 変更 | 保存先の解決 | `adapters/git` | モジュール | `add_ignore_line`（`_add_ignore_line` を公開に改名） |
| `src/ndf/core/settings_overlay.py` | 新設 | 個人設定を重ねる純粋な処理 | 標準ライブラリ | モジュール | `merge`・`overlay_destinations`・`auth_problems` |
| `src/ndf/adapters/launch_records.py` | 変更 | 承認の記録の読み書き | 標準ライブラリ・`filelock` | モジュール | `answer_session`・`chosen_labels`・`lock_at_path`（新設）・`file_lock`（中身を `lock_at_path` へ寄せる） |
| `src/ndf/checks/spec_model.py` | 変更 | 規約のモデル | 契約の表 | `NdfSettingsSpec`・モジュール | `NdfSettingsSpec`（欄を足す）・`ndf_settings`（変更）・`scope_of`（新設） |
| `src/ndf/checks/spec_docs.py` | 変更 | 規約の検査 | `spec_model` | モジュール | `lifecycle_errors`（新設）・`decl_findings`（変更） |
| `src/ndf/checks/spec_render.py` | 変更 | 規約の文書の生成 | `spec_model` | モジュール | `page_ndf_settings`・`_ndf_settings`（変更）・`_lifecycle_table`（新設） |
| `src/ndf/domains/settings/cli.py` | 変更 | `ndf settings` の入口 | `prepare`・`apply`・`settings_overlay` | モジュール | `_parser`・`main`（変更）・`show`（新設） |
| `src/ndf/domains/settings/launch_config_cli.py` | 変更 | 起動の承認 | `launch_records` | モジュール | `_answer_session`（`launch_records.answer_session` を呼ぶ） |
| `src/ndf/domains/settings/prepare.py` | 新設 | 計画を作り、保存し、保護を確かめる | `prepare_decide`・`project`・`worktree.setup`・`backlog`・`launch_records` | モジュール | `prepare`・`probe_protection`・`plan_lock`・`load_plan`・`save_plan`・`drop_plan`・`repo_plans`・`checkout_key`・`repo_label` |
| `src/ndf/domains/settings/prepare_decide.py` | 新設 | 計画の項目・質問・状態・終了コードの判定 | 標準ライブラリ | モジュール | `personal_rels`・`classify`・`overall`・`build_items`・`build_question`・`prepare_exit`・`apply_exit`・`approved`・`settle`・`refused_before` |
| `src/ndf/domains/settings/apply.py` | 新設 | 承認された項目を書き、記録する | `prepare`・`prepare_decide`・`project.cli`・`places`・`launch_records` | モジュール | `apply`・`_write_item`・`_reconcile`・`_log` |
| `src/ndf/domains/hooks/guards/launch_answer.py` | 変更 | 承認の質問への回答の記録 | `launch_records` | モジュール | `check`・`_request`（変更）・`_settings_answer`（新設） |
| `src/ndf/domains/project/cli.py` | 変更 | `ndf project` の入口 | `project.write` | モジュール | `_write`・`_parser`・`_report_write`（変更）・`commit`（`_commit` を公開に改名） |
| `src/ndf/domains/project/write.py` | 変更 | 解析の書き出しの計画 | — | モジュール | `plan_digest`（新設） |
| `src/ndf/domains/backlog/capacity_decide.py` | 新設 | 容量の案と根拠 | `backlog.table_decide` | モジュール | `capacity_draft` |
| `src/ndf/domains/backlog/issues_gh.py` | 変更 | GitHub の Issue とマイルストーン | `adapters/github` | モジュール | `closed_milestones`（新設） |
| `src/ndf/domains/worktree/ndf_settings.py` | 変更 | worktree の設定を読む | `core/settings_overlay` | モジュール | `_merge` を消し `settings_overlay.merge` を呼ぶ |
| `src/ndf/domains/worktree/create.py` | 変更 | worktree を作る | `worktree.setup` | モジュール | `create`（引数 `add_ignore` を足す） |
| `src/ndf/domains/worktree/cli.py` | 変更 | `ndf worktree` の入口 | `worktree.create` | モジュール | `_parser`・`_create`（`create --no-ignore-line`） |
| `src/ndf/domains/worktree/guard_decide.py`・`session_decide.py` | 変更 | 開発中の AI への worktree の案内 | — | モジュール | `CONTEXT`・`DIRTY`（案内のコマンドに `--no-ignore-line`） |
| `src/ndf/progress/units_invoke.py` | 変更 | 単位の実行 | `ndf` のコマンド | モジュール | `_created`（`--no-ignore-line` を付ける） |
| `src/ndf/progress/redo.py` | 変更 | 設計の開き直し | `ndf` のコマンド | モジュール | `ensure_workspace`（`--no-ignore-line` を付ける） |

## 保存先の表の列と設定の検査

満たす決定: 決定 1・6・7・10、受け入れ条件 2・4・5、不変条件 I4

分け方の理由: 列は保存先の表に置き（決定 1）、読み込みは `spec_model`、検査は `spec_docs`、文書の生成は `spec_render` という今の分担に乗せる。範囲（共有・個人・両方）は表の 2 列から導ける値なので、表に列を持たせず `spec_model.scope_of` で求める。`relay-pinned-account` は `.ndf/` の外にあり、`spec_model.ndf_settings` の対象（`.ndf/` の行だけ）に入らない。I4 は種類 `ndf_settings` のすべての行に当たるので、検査と作る・見直す・やめるの一覧は、`model.ndf_settings` ではなく表のすべての行（`model.files`）から作る。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `NdfSettingsSpec` | `checks/spec_model.py` | 変更 | 欄 `step0: str`・`enables: str`・`create: str`・`review: Mapping[str, str]`・`retire: str`・`overlays: str \| None` を足す | 設定 1 つの定義を持つ |
| `ndf_settings` | `checks/spec_model.py` | 変更 | `(plugin_root: Path, public: PublicIds) -> list[NdfSettingsSpec]`（変えない） | 足した列を `opt` で読む。無い列は空の値にし、空かどうかの判定は検査に任せる |
| `scope_of` | `checks/spec_model.py` | 新設 | `(row_id: str, rows: Sequence[Mapping[str, Any]]) -> Literal["shared", "personal", "both"]` | 設計書の「範囲の決め方」の 3 行で範囲を返す |
| `lifecycle_errors` | `checks/spec_docs.py` | 新設 | `(row: Mapping[str, Any]) -> list[str]` | 種類 `ndf_settings` の行の空の列（`review` は `who`・`when`・`trigger` ごと）と、`step0` の値の外れを文にする |
| `decl_findings` | `checks/spec_docs.py` | 変更 | `(model, repo_root, rel) -> list[Finding]`（変えない） | `model.files` の種類 `ndf_settings` のすべての行に `lifecycle_errors` を当て、規則 `spec-decl` の指摘に足す |
| `_lifecycle_table` | `checks/spec_render.py` | 新設 | `(model: SpecModel) -> str` | 種類 `ndf_settings` のすべての行を、設計書の「設定ごとの定義」の列（範囲・手順 0・作る時点と初期値・見直す人・時点・契機・やめ方）の表にする |
| `page_ndf_settings` | `checks/spec_render.py` | 変更 | 変えない | 前置きの後に `_lifecycle_table` を置く |
| `_ndf_settings` | `checks/spec_render.py` | 変更 | 変えない | 範囲の語を `SCOPE_WORDS[tracked]` の 2 値から `scope_of` の 3 値に替える |

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `lifecycle_errors` | 列が空・無い | 行を足した人が書き忘れた | 行ごとの判定 | 指摘を返す | `ndf check` が `spec-decl: 設定 <id>: 列 review.trigger が空` の形で落ちる（今の check の失敗と同じ終了コード） | 表を直して打ち直す |
| `lifecycle_errors` | `step0` が `create`・`propose`・`none` の外 | 打ち間違い | 同上 | 同上 | 同上 | 同上 |
| `scope_of` | `overlays` が表に無い行を指す | 打ち間違い | 範囲を求めるとき | `lifecycle_errors` と同じ指摘にする（`overlays の <id> が表に無い`） | 同上 | 同上 |

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| 列 `step0`・`enables`・`create`・`review`・`retire`・`overlays` | 表の列 | `contracts/domains/ndf-files.json` の `columns` | すべて `"optional": true`。種類 `ndf_settings` の行でだけ `lifecycle_errors` が必須として扱う（設計書の「影響と危険」） |
| `STEP0_VALUES` | 定数 | `checks/spec_docs.py` | `("create", "propose", "none")` |
| `SCOPE_WORDS` | 定数 | `checks/spec_render.py` | `{"shared": "共有", "personal": "個人", "both": "両方"}`（今の 2 値の辞書を置き換える） |
| 行 `document` | 表の行 | `ndf-files.json` | 場所 `ndf`・`document.json`・`tracked` 真 |
| 行 `document-local` | 表の行 | 同上 | 場所 `ndf-main`・`document.local.json`・`tracked` 偽・`overlays` `document`・`keys` `["destinations"]` |
| 行 `settings-plan` | 表の行 | 同上 | 場所 `state-root`・`settings-plans/<checkout>/<id>.json`・種類 `record`・`ends` `run` |
| 行 `settings-apply-log` | 表の行 | 同上 | 場所 `state-root`・`settings-apply.jsonl`・種類 `record`・`ends` `kept` |

設定ごとの列の値は、設計書の「設定ごとの定義」の表をそのまま写す。`step0` は表の「手順 0」の列（作る → `create`・提案する → `propose`・扱わない → `none`）である。

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `scope_of` | `spec_render.SCOPE_WORDS`（`tracked` の 2 値） | `grep -n "SCOPE_WORDS" checks/spec_render.py` | 使えない（両方を表せない）。置き換える |
| `lifecycle_errors` | `spec_docs._keys_errors`・`checks/places._row_fault` | `grep -n "^def " checks/spec_docs.py checks/places.py` | 使えない（キーと場所の規則）。同じ `spec-decl` の指摘の形にそろえる |
| `_lifecycle_table` | `spec_render.md_table` | `grep -n "def md_table" checks/spec_render.py` | 使う |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `scope_of` | `worktree` は両方、`worktree-local` は個人、`backlog` は共有 | `tracked` が偽で `overlays` も持つ行は個人 | 無い行を指す `overlays` は指摘になる |
| `lifecycle_errors` | 実物の表で指摘が 0 件 | `review.trigger` に「契機なし（時点だけで見直す）」は通る | 列ごとに空にすると、その列の名前を含む指摘が出る。`relay-pinned-account` の列を空にしても落ちる |
| `_lifecycle_table` | 生成した `ndf-settings.md` に全 21 行と `document`・`document-local` が出る | — | 手で直した生成物は今の `docs_findings` が落とす |

## 計画の作成（`ndf settings prepare`）

満たす決定: 決定 2・3・4・9、受け入れ条件 1・3・7・8、不変条件 I2・I6・I7

分け方の理由: `prepare` は、今の `worktree check`・`project check`・`project measure` を同じプロセスで呼ぶ（決定 3）。判定は `prepare_decide` に、git・ファイル・GitHub への問い合わせは `prepare` に置く。計画のファイルは `apply` も読むので、保存・読み込み・ロックの関数を `prepare.py` の公開の関数にする。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `prepare` | `domains/settings/prepare.py` | 新設 | `(root: Path, drafts: bool, plan_id: str \| None, answers: Path \| None, reask_ignore: bool, env: Mapping[str, str], protection_only: bool = False) -> tuple[dict[str, Any], int]` | 設計書の「`prepare` の終了コードの決め方」の順に判定し、結果 JSON と終了コードを返す。`protection_only` が真なら、リポジトリの判定に使う `git rev-parse --show-toplevel` の出力を作業場所の最上位 `top` とし、`check.repo_dirs` を呼ばずに `probe_protection(top, top, rels)` だけを行う（`--root` の作業場所だけを調べる）。`metrics.protection` と、`ok` で 0、それ以外（`not_repository` を含む）で 3 を返す（計画・質問・測定・GitHub の呼び出しは無い。下の「開発工程から作る worktree と無視の行」） |
| `probe_protection` | `domains/settings/prepare.py` | 新設 | `(main: Path, caller: Path, rels: Sequence[str]) -> Probe` | メインディレクトリと呼び出し元の worktree で、個人設定のパスごとに索引・無視・ファイルの有無・行を足せるかを調べる |
| `plan_lock` | `domains/settings/prepare.py` | 新設 | `(main: Path) -> FileLock` | `ndf project write` と同じロック（`strategy_write.lock_at`、待ちの上限 `branch-strategy.write-lock`）を返す |
| `repo_label` | `domains/settings/prepare.py` | 新設 | `(main: Path) -> str` | 記録に書くリポジトリの識別子（設計書の「計画の適用の約束」の表の 1 行目）を返す。計画の置き場と列挙には使わない |
| `checkout_key` | `domains/settings/prepare.py` | 新設 | `(main: Path) -> str` | 計画の置き場と列挙の範囲にするチェックアウト（clone）の識別子。メインディレクトリの実パスの SHA-256 の先頭 16 桁 |
| `repo_plans` | `domains/settings/prepare.py` | 新設 | `(checkout: str) -> list[Path]` | 同じチェックアウトの計画のファイルを、作った順に返す |
| `load_plan` | `domains/settings/prepare.py` | 新設 | `(checkout: str, plan_id: str) -> dict[str, Any] \| None` | 計画を読む。無い・版が違う・壊れている・計画の `main` が今のメインディレクトリと違うは `None`（無効な計画） |
| `save_plan` | `domains/settings/prepare.py` | 新設 | `(checkout: str, plan: Mapping[str, Any]) -> Path` | 所有者だけが読めるファイルへ、一時ファイルを経て書く |
| `drop_plan` | `domains/settings/prepare.py` | 新設 | `(checkout: str, plan_id: str) -> None` | 計画を消す。無ければ何もしない |
| `personal_rels` | `domains/settings/prepare_decide.py` | 新設 | `(rows: Sequence[Mapping[str, Any]]) -> list[str]` | 種類 `ndf_settings`・`tracked` 偽・場所 `ndf` か `ndf-main` の行の、`.ndf/` からの相対パス（今は 2 つ） |
| `classify` | `domains/settings/prepare_decide.py` | 新設 | `(probe: Probe) -> dict[str, PathState]` | 決定 9 の表の順 1〜5（と 1a）で、パスごとの状態を決める |
| `overall` | `domains/settings/prepare_decide.py` | 新設 | `(states: Mapping[str, PathState], refused: bool) -> tuple[Protection, bool]` | `metrics.protection` の値と、行の追加だけで直るか（fixable）を返す |
| `build_items` | `domains/settings/prepare_decide.py` | 新設 | `(facts: PrepareFacts) -> list[Item]` | 設計書の「`prepare` は、ファイルごとの状態で測定と案を分ける」の表で、計画の項目を作る |
| `build_question` | `domains/settings/prepare_decide.py` | 新設 | `(plan_id: str, items: Sequence[Item], proposals: Sequence[Mapping[str, Any]]) -> dict[str, Any]` | `AskUserQuestion` へそのまま渡す `questions`（複数選択・項目ごとの選択肢と「どれも書かない」）を作る |
| `prepare_exit` | `domains/settings/prepare_decide.py` | 新設 | `(f: ExitFacts) -> int` | 「`prepare` の終了コードの決め方」の表を上から当てる |
| `refused_before` | `domains/settings/prepare_decide.py` | 新設 | `(answer_rows: Sequence[Mapping[str, Any]], line_sha: str, placement_sha: str) -> bool` | 同じ足す行と同じ置き場の状態で、無視の行が断られた記録があるか |

- `prepare`
  - 事前条件: `plan_id` と `answers` は両方あるか両方無い（引数の検査は `cli.py`）
  - 事後条件: 設定ファイルと `.gitignore` は 1 バイトも変わらない。終了コードが 10 のときと、解析の記録だけを書き直す項目があって 0 のときは、有効な計画がちょうど 1 つある。質問を出す回は、`launch-questions.jsonl` に計画の ID を持つリクエストの行がある
  - 副作用: git の起動（判定と保護の確かめ）、`project measure` と同じ測定、容量の案のときに GitHub の GraphQL を 1 回、計画のファイルとリクエストの行の書き込み
- `probe_protection`
  - 副作用: 作業場所ごとに次の 2 つを 1 回ずつ打つ（設計書の「処理の回数」）
    - `git ls-files --cached -z -- <パス>`
    - `git check-ignore --stdin -z -v -n`

`prepare_exit` は、承認の質問を出せない基盤（下の `answer_session` が `None`）でも 10 を返す。そのとき結果の `items` には、項目ごとの書き込み先・中身か差分・根拠を載せ、回答を記録する経路（キー `routes`）は載せない。手順 0 は、設計書のテスト設計の「回答の無い基盤」の行のとおり、この `items` を利用者へ示し、手で書くかを利用者に委ねる。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `prepare` | git の外 | `git rev-parse --show-toplevel` が失敗 | `check.repo_dirs` の前に自分で打つ | 計画も質問も作らずに返す | `metrics.protection` が `not_repository`。終了コードは設計書の「`prepare` の終了コードの決め方」のモードごとの規則に従い、通常のモードで 0、`protection_only` で 3 | 無し |
| `prepare` | 共有設定が壊れている | `worktree.json`・`project.json` が JSON として読めない・スキーマに通らない。`project.json` に `branch_strategy` のセクションがあり、スキーマに通らないか旧いキーが残る | `setup.state`・`ndf_settings.strategy`・`check.judge` | 止める | 種類 `invalid` で 2。保護は見ない（設計書の「進む条件」の 1） | 直して打ち直す |
| `prepare` | 解析を判定できない | `check.judge` の `CheckError` | `check.judge` | 止める | 種類 `invalid` で 2 | 打ち直す |
| `prepare` | `--plan` の計画が無い・別のチェックアウトの計画 | 捨てた・置き換わった | `load_plan` | 止める | 種類 `invalid` で 2。`--plan` なしで打ち直す案内 | 打ち直す |
| `prepare` | 実績を読めない | GitHub のリモートが無い・`gh` が失敗・`issues.primary` が `redmine` | `issues_gh.closed_milestones` の呼び出し | 既定値で続ける | 容量の案を出さず、根拠に理由を書く（設計書のとおり失敗にしない） | 次の手順 0 か棚卸しで再び試す |
| `prepare` | 測定が締め切りを超えた | `project measure` と同じ締め切り | `measure_project` | 測定の結果の `unknown` の項目のまま続ける | 今の `project measure` と同じ | 無し |
| `probe_protection` | git のコマンドが失敗 | 終了コード 128 など | `git ls-files`・`git check-ignore` の終了コード | 呼び出し元へ返す | `unknown` → 3 | 打ち直す |
| `save_plan` | 書けない | 状態のディレクトリに書けない | `OSError` | 止める | 種類 `invalid` で 2（計画が無いと承認を結び付けられない） | 打ち直す |
| `plan_lock` | 待ちの上限を超えた | 別の `prepare`・`apply`・`project write` が書いている | `filelock.Timeout` | 止める | 種類 `check_failed` で 1。「別の実行が設定を書いています」（`ndf project write` と同じ文） | 終わってから打ち直す |

**ブランチ戦略が無いことは、壊れた設定に数えない。** 今の `ndf_settings.strategy` は、`branch_strategy` のセクションが無いときも `NdfSettingsError` を投げる。そのまま `prepare` が呼ぶと、NDF を初めて導入するリポジトリで手順 0 が 2 で止まり、利用者は `project.json` と `worktree.json` を作る承認にたどり着けない。そこで `prepare` は、`project.json` が無いか、`branch_strategy` のセクションが無いときは `strategy` を呼ばず、ブランチ戦略を「未設定」として扱う。セクションがあって読めないときだけ、上の表の「共有設定が壊れている」で 2 を返す。

`git check-ignore` は、無視されたパスが 1 つも無いと 1 で終わる。そのため、0 と 1 を成功、それ以外を失敗とする。`-v -n` を付けると、パスごとに「出所・行番号・パターン・パス」の 4 つの欄が NUL で区切って返り、一致しないパスは前の 3 欄が空になる。パターンが `!` で始まる一致は「無視しない」と読む（2026-12-11 に git 2.x で確かめた）。

`.ndf/.gitignore` の末尾に足した行は、同じファイルの前にある否定の行（`!`）より後に読まれるので勝つ（同日に確かめた）。そのため、「行を足せない」（決定 9 の表の順 4）は、`.ndf/` か `.ndf/.gitignore` がシンボリックリンク、または書けないときだけとする。否定の行が今あることは、足せない理由に数えない。否定の行の後ろへ足すときに、同じ文字列が前にあっても足すことは、下の「書き込みの指紋」の段落にある。

### 分岐の条件と結果

`classify` は、パスごとに次の順で最初に当たる行を返す。索引を先に見るのは、作業ツリーから消しても索引に残る値を見逃さないためである（決定 9）。

呼び出し元の worktree の置き忘れ（順 1a）は、メインディレクトリの無視（順 2）より先に見る。メインディレクトリの `.ndf/.gitignore` の規則は、リンクされた worktree のファイルには効かないからである。リンクされた worktree の `.ndf/.gitignore` は、その worktree のブランチの中身であり、メインディレクトリの `.ndf/.gitignore` とは別のファイルである。順 2 を先に見ると、メインディレクトリでは無視されていても、worktree に置いた個人設定が `git add -A` でステージされ、コミットに入る。

| 順 | 条件 | 状態 |
| --- | --- | --- |
| 1 | どちらかの作業場所の `git ls-files --cached` に出る | `indexed`（止まる） |
| 1a | 呼び出し元がリンクされた worktree で、その `.ndf/` にファイルがあり、そこで無視されていない（メインディレクトリで無視されているかは問わない） | `stray_in_worktree`（止まる） |
| 2 | メインディレクトリの `check-ignore` で無視されている | `ignored` |
| 3 | メインディレクトリで無視されず、行を足せる | `addable` |
| 4 | 行を足せない | ファイルがあれば `blocked`（止まる）、無ければ `note` |

`overall` は、`indexed`・`stray_in_worktree`・`blocked` が 1 つでもあれば `unprotected`（行の追加では直らない）を返す。`addable` でファイルがあるパスだけが残るときは `unprotected` と fixable を返す。`addable` でファイルが無いパスと `note` だけなら `ok` を返す。断った行（`refused_before` が真）でファイルがあるときは、`unprotected` で fixable を偽にする。

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `Item` | 型（`TypedDict`） | `prepare_decide.py` | `id`・`kind`・`approval: bool`・`writes: list[Write]`・`inputs_sha: str \| None`・`state`・`basis` |
| `Write` | 型 | `prepare_decide.py` | `path`（メインディレクトリからの相対）・`op`（`append-line`・`create-file`・`replace-file`）・`before`・`after`・`after_sha` |
| 項目の種類 `kind` | 定数 | `prepare_decide.py` | `ignore-line`・`worktree`・`project`・`analysis-record`・`backlog-create`・`backlog-capacity` |
| 項目の状態 `state` | 定数 | `prepare_decide.py` | `pending`（未処理）・`awaiting`（回答待ち）・`written`・`already`・`confirmed`・`refused`・`expired`（設計書の「項目の状態」の表と 1 対 1） |
| 書く順 `WRITE_ORDER` | 定数 | `prepare_decide.py` | `ignore-line` → `worktree` → `project`・`analysis-record` → `backlog-*`（設計書の「計画の適用の約束」の 5） |
| 計画のファイル | JSON | 行 `settings-plan` | `{"version": 1, "plan_id", "repo", "main", "created_at", "measure", "capacity", "protection", "answers_needed", "items", "question", "question_sha"}` |
| リクエストの行 | JSONL の行 | 行 `launch-questions`（今の記録に足す） | `{"source": "settings", "request_id": <plan_id>, "repo", "session", "question_sha", "options": {<ラベル>: [<項目の ID>]}, "after": {<項目の ID>: <after_sha>}, "ignore_fp": {<項目の ID>: [<line_sha>, <placement_sha>]}, "lock", "lock_wait", "at"}` |
| 選択肢のラベル | 書式 | `build_question` | `<項目の ID>: <書く先>を<作る / 足す / 変える>`。`, ` を含めない（下の `chosen_labels` が区切るため） |
| 「どれも書かない」のラベル | 定数 | `prepare_decide.py` | `どれも書かない` |

**書き込みの指紋を書き込みの種類ごとに分ける。** `append-line` の「書いた後」は「その行が効いている」、「書く前」はそれ以外とする。`create-file` の「書く前」は「ファイルが無い」、`replace-file` はファイル全体の SHA-256 である。

`append-line` で「その行が効いている」とは、`.ndf/.gitignore` にその行があり（末尾の空白を除いた一致）、最後に現れた位置より後ろに `!` で始まる行が無いことである。同じ文字列の有無だけで決めると、`/document.local.json` の後に `!/document.local.json` があるファイルで、行を足さずに「書いた後」と判定してしまう。そうなると、利用者が追加を承認しても個人設定は無視されず、手順 0 が止まり続けるか、後から置いたファイルがステージされる。後ろの `!` の行が別のパスを指していても「効いていない」と数える。その場合は同じ行をもう一度末尾に足すだけで、害が無く、足した後は効いている側に判定が変わるので 2 回目は足さない。git を起動せずにファイルの中身だけで決められる。

`apply` の `append-line` は、この判定で「書く前」のときに末尾へ行を足す。`places.add_ignore_line` に引数 `effective` を足し、真のときは「効いている」ときだけ足さない。既定は偽で、今の `ndf worktree init` と `create` の動き（同じ文字列があれば足さない）を変えない（受け入れ条件 11）。

`append-line` をファイル全体の指紋にしないのは、次の理由による。`worktree` の項目（`worktree.local.json` の行を含む。決定 9）と、`document.local.json` の `ignore-line` の項目は、同じ `.gitignore` に書く。ファイル全体の指紋にすると、先に書いた項目が後の項目の前提を変え、後の項目が必ず失効する。

**計画の ID は `uuid4().hex`、計画のファイルの置き場の `<checkout>` は `checkout_key`（メインディレクトリの実パスの SHA-256 の先頭 16 桁）にする。** ハッシュにするのは、パスや URL をディレクトリ名に出さないためである（I7）。桁数は `launch_approval.repo_digest` にそろえる。

置き場を remote から求める `repo_label` にしないのは、排他の範囲とそろえるためである。ロック（`plan_lock`）はメインディレクトリの `.ndf/var/locks/` にあり、clone ごとに別になる。置き場を remote で決めると、同じ remote を持つ別の clone の計画が、ロックの外から再開の候補に出たり、置き換えられたりする。そこで、保存・列挙・再開・破棄・適用のすべてを `checkout_key` の範囲で行い、`load_plan` は計画に書いた `main` が今のメインディレクトリと同じかも確かめる。`repo_label` は、適用の記録と回答の記録に書く識別子としてだけ使う。

**承認の質問のリクエストは、新しい記録を作らず `launch-questions.jsonl` に `source: "settings"` の行として足す。** hook `launch-answer` が今読む記録なので、hook の読む先を増やさずに済む。

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| 同じチェックアウトの `prepare` と `prepare`・`apply`・`ndf project write`・`ndf project branch-strategy` | 計画のファイル・`.ndf/` の設定 | `plan_lock`（メインディレクトリの `.ndf/var/locks/` の 1 つのファイル）。計画を作る・置き換える・捨てる・リクエストの行を書くまでを持つ | `prepare` は設定を書かないので、何度打っても設定は変わらない。古い計画の置き換えは、未処理の項目が無く、回答待ちの項目に合う回答の記録も無いときだけ。ロックの中で `prepare_decide.approved` と `settle` を古い計画に当て、選ばれた項目があれば計画を保存し直して `resume_plan` で返す（設計書の「計画と承認の結び付け」の「回答待ちの計画は、置き換える前に回答の記録と照合する」） |
| `prepare` と、ロックを取らない `ndf worktree init`・`create` | `.ndf/.gitignore`・`worktree.json` | 取らない（今の動きを変えない。受け入れ条件 11） | 後の `apply` が前提を確かめ直す |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `prepare` | `project.check.judge`・`project.cli.measure_project`・`worktree.setup.state`・`ndf_settings.strategy` | `grep -n "^def " domains/project/*.py domains/worktree/setup.py` | 使う（今のコマンドと同じ判定を `metrics` に返すため） |
| `probe_protection` | `project.write.check_ignored` | 同上 | 使えない。記録のディレクトリ 1 つを `git check-ignore` で見るだけで、索引と作業場所 2 つを見ない |
| `plan_lock` | `strategy_write.lock_at`・`limits.seconds(LOCK_LIMIT)` | `grep -rn "def lock_at"` | 使う（設計書が同じロックを求める） |
| `repo_label` | `places.repo_ids`・`places._without_userinfo` | `grep -n "def repo_id" core/places.py` | `repo_ids` を使い、URL ならクエリと断片を外し、パスなら SHA-256 にする。`repo_ids` はクエリを外さないため、そのままでは使えない |
| `load_plan`・`save_plan` | `worktree.atomic.write_text`・`launch_records.private_to_me` | `grep -rn "def write_text\|def private_to_me"` | 使う。作るときは `0o600` で開き、読むときは `private_to_me` で確かめる |
| `checkout_key`・`repo_plans`・`drop_plan` | `identity.load().state_dir`・`launch_approval.repo_digest`・`facts.value("ndf-files", ...)` | `grep -n "def state_file" adapters/launch_approval.py` | 使う（`launch_approval.state_file` と同じ引き方で行 `settings-plan` の場所を求める。`checkout_key` は `repo_digest` と同じ桁の切り方にする） |
| `personal_rels` | `places.file_relpath` | `grep -n "def file_relpath" core/places.py` | 使う。行の選び方（種類・`tracked`・場所）だけを新しく書く |
| `build_items` | `project.write.plan`・`worktree.setup.init` の既定値 | `grep -n "def plan\|def init"` | 使う。`project` の項目の中身は `write.plan` の結果、`worktree` の項目の中身は `{"version": ndf_settings.VERSION}` |
| `prepare_exit` | `worktree.cli._check`・`project.cli._check` の終了コード | 読んで比べた | 使えない（2 つの判定を別々に返す）。今の 2 コマンドの区分を設計書の表へ写す |
| `classify`・`overall` | 無し | `grep -rn "check-ignore" src/ndf` | 新しく書く |
| `build_question` | `launch_config_cli._launch_approval_question` | 読んで比べた | 使えない（承認する・しないの 2 択で、項目ごとの複数選択でない）。質問の形の約束（`questions` の 1 要素）だけをそろえる |
| `refused_before` | `reading_decide.used_row` | `grep -rn "def used_row"` | 使えない（読み手役の記録の形）。同じ考え方（最後に当たった行）を使う |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `prepare` | 設定の無いリポジトリ（`project.json` が無く、ブランチ戦略も未設定）で 10、作る 2 つと提案のすべて、ファイルを書かない。`branch_strategy` の無い `project.json` でも 2 にならない。設定がそろって無視の行もあれば 0 で、`metrics` の判定が今の 2 コマンドと同じ | 解析だけが古く差分が無いと `analysis-record` の項目だけで 0。2 回目（`--plan --answers`）は同じ ID で、取得を呼ばない。同じ remote を持つ別の clone の計画を、再開の候補にも置き換えの対象にもしない。回答待ちの項目だけの古い計画に合う回答の記録があると、置き換えずに `resume_plan` で返す | git の外は `not_repository` で 0。`protection_only` で `--root` の作業場所が保護されていなければ 3、計画のファイルも質問も作らない。`protection_only` で git の外なら `not_repository` で 3。`--root` がリンクされた worktree なら、メインディレクトリだけの未保護では 0。git の起動を差し替えて数え、3 回（`rev-parse`・`ls-files`・`check-ignore`）。壊れた設定は 2。無効な `--plan` は 2。ロックの待ち切れは 1 |
| `probe_protection` | 2 つの作業場所でパスごとの 4 つの事実を返す | 作業ツリーから消して索引だけに残るパスを `indexed` の材料として返す | `git` が 128 で終わると `unknown` の材料を返す |
| `classify` | 決定 9 の表の各行 | 索引にあり、かつ無視の行もあるパスは `indexed`。メインディレクトリで無視され、かつ呼び出し元の worktree に無視されずに置かれているパスは `stray_in_worktree`（`ignored` にしない） | — |
| `overall` | `ok`・`unprotected`（fixable の真と偽） | ファイルの無い `addable` だけなら `ok` | — |
| `build_items` | `worktree.json` が無いと `worktree` の項目に `.gitignore` の書き込みも入る | 既にある `backlog.json` で `--drafts` の差は `capacity` だけを変える `replace-file` | — |
| `build_question` | 項目ごとの選択肢と「どれも書かない」、文に計画の ID | ラベルに `, ` が入らない | — |
| `prepare_exit` | 表の 7 行 | 保護されていない個人設定と解析の記録だけの項目が同時にあると 0 を返さない | — |
| `refused_before` | 同じ 2 つの指紋で真 | 置き場の指紋だけが違えば偽 | — |

## 容量の案の算出

満たす決定: 決定 4、受け入れ条件 3

分け方の理由: GitHub の取得（`issues_gh.closed_milestones`）と数え方（`capacity_decide.capacity_draft`）を分ける。数え方は純粋な処理にし、取得を差し替えずに条件の組み合わせを試すためである。取得は今の GitHub の接続に足し、API の client を新しく持たない（決定 4）。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `closed_milestones` | `domains/backlog/issues_gh.py` | 新設 | `(gh: GitHub, count: int = 20, per: int = 100) -> list[dict[str, Any]]` | 1 回の GraphQL で、直近に閉じたマイルストーン `count` 件の題・説明・閉じた Issue の番号と、取り切れたか（`complete`）を返す |
| `capacity_draft` | `domains/backlog/capacity_decide.py` | 新設 | `(milestones: Sequence[Mapping[str, Any]], current: int \| None = None) -> CapacityDraft` | 決定 4 の条件でマイルストーンを選び、和の中央値（切り下げ）と、使った名前と和・数えなかった名前と理由を返す |

- `closed_milestones`
  - 副作用: `gh` を通した GraphQL の呼び出し 1 回

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `closed_milestones` | 取得できない | 認証・ネットワーク・権限 | `GitHubError` | 呼び出し元へ返す | `prepare` が容量の根拠に理由を書く。終了コードは変えない | 次の回に再び試す |
| `capacity_draft` | 条件に合うマイルストーンが 2 件以下 | 実績が少ない | 件数の判定 | 容量を `None` にする | 根拠に「条件に合うマイルストーンが <n> 件」 | 無し |

### 分岐の条件と結果

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `capacity_draft` | `complete` が偽 | 数えず、名前と「閉じた Issue が 100 件を超えた」を根拠に出す |
| `capacity_draft` | 閉じた Issue が 3 件未満 | 数えない |
| `capacity_draft` | `parse_rows` の行のうち、閉じた Issue の番号と一致し `size` が整数の行が、閉じた Issue の 8 割未満 | 数えない |
| `capacity_draft` | 条件に合う（新しい順に 5 件まで） | 一致して `size` が整数の行の和を使う |
| `capacity_draft` | 使えるマイルストーンが 3 件以上 | 和の中央値（切り下げ）。`current` が渡され、中央値と等しければ「差が無い」 |

- 繰り返しの終わる条件: マイルストーンの一覧は最大 20 件で、5 件そろったら打ち切る
- 計算量の注意: 無し（最大 20 件 × 100 件）

`size` が `OVER_SCALE`（上限を超えた印）の行は整数でないので数えない。`parse_rows` が見積もりの記録で重ねた行の `size` を `None` で返すのと同じ扱いで、根拠の示せる値だけを数えるためである。

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `CapacityDraft` | 型（`NamedTuple`） | `capacity_decide.py` | `value: int \| None`・`used: list[(題, 和)]`・`skipped: list[(題, 理由)]`・`reason: str \| None` |
| `MIN_ISSUES`・`MIN_SIZED_RATIO`・`MAX_USED`・`MIN_USED` | 定数 | `capacity_decide.py` | `3`・`0.8`・`5`・`3`（決定 4 の値。ほかに持つ場所は無い） |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `closed_milestones` | `issues_gh._graphql_pages`・`milestone_rows`・`closed_since` | `grep -n "^def " domains/backlog/issues_gh.py` | `gh.repository(query, vars)` の呼び方を使う。`_graphql_pages` はページを送るので使わない（1 回で取り、取り切れないマイルストーンは数えない。決定 4） |
| `capacity_draft` | `table_decide.parse_rows`・`core.tracker.kind_of` | `grep -n "def parse_rows" domains/backlog/table_decide.py` | 使う。課題管理先の判定は `prepare` が `tracker.kind_of` で行う |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `closed_milestones` | 差し替えた `gh` が 1 回だけ呼ばれ、`hasNextPage` が真のマイルストーンは `complete` が偽 | 閉じたマイルストーンが 0 件 | `GitHubError` を呼び出し元へ返す |
| `capacity_draft` | 和が 19・102・45 の 3 件で 45 | 閉じた Issue が 2 件のマイルストーンを数えない。閉じた Issue に無い行の Size を足さない | 2 件以下で `None` と理由 |

## 計画の適用（`ndf settings apply`）

満たす決定: 決定 3・9・11、受け入れ条件 7・8・10、不変条件 I1・I2・I6・I7

分け方の理由: 設計書の「計画の適用の約束」の 1〜6 を `apply` の本体に順に並べる。次の 4 つは関数に分ける。書き込みの規則と記録の規則を別々に試せるようにするためである。

- 書き込み 1 件（`_write_item`）
- 再開の照合（`_reconcile`）
- 承認の確かめ（`prepare_decide.approved`。`prepare` も古い計画の置き換えの前に使うので、純粋な判定のモジュールに置く）
- 記録の追記（`_log`）

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `apply` | `domains/settings/apply.py` | 新設 | `(root: Path, plan_id: str, discard: bool) -> tuple[dict[str, Any], int]` | 約束の 1〜6 を行い、項目ごとの結果・`metrics.protection`・`metrics.progressed` と終了コードを返す |
| `approved` | `domains/settings/prepare_decide.py` | 新設 | `(plan: Mapping[str, Any], answer_rows: Sequence[Mapping[str, Any]]) -> tuple[set[str] \| None, Mapping[str, Any] \| None]` | 計画の ID・質問のハッシュ・項目の `after_sha` が合う最初の回答から、選ばれた項目の ID と回答の行を返す。回答が無ければ `None` |
| `_write_item` | `domains/settings/apply.py` | 新設 | `(main: Path, item: Item) -> Literal["written", "already", "expired"]` | 項目の書き込みを、`Write` ごとに前提を読み直してから行う |
| `_reconcile` | `domains/settings/apply.py` | 新設 | `(main: Path, item: Item, log_rows: Sequence[Mapping[str, Any]]) -> tuple[Literal["confirmed", "retry", "expired"], list[Write]] \| None` | 前の試行に「書く」行があり「書いた」行が無い項目を、`Write` ごとに今の中身で照合し、項目の判定と、まだ書く `Write` の並びを返す |
| `_log` | `domains/settings/apply.py` | 新設 | `(row: Mapping[str, Any]) -> None` | 適用の記録へ 1 行足す（`launch_records.write_row` を使う） |
| `settle` | `domains/settings/prepare_decide.py` | 新設 | `(items: Sequence[Item], chosen: set[str] \| None) -> list[Item]` | 回答で選ばれなかった承認の必要な項目を `refused`、回答が無ければ `awaiting`、承認されたか承認の要らない項目を `pending` にする |
| `apply_exit` | `domains/settings/prepare_decide.py` | 新設 | `(protection: Protection, plan_invalid: bool, failed: bool, no_answer: bool) -> int` | 3・2・1・10 の順に優先して終了コードを返す |
| `commit` | `domains/project/cli.py` | 変更 | `(main: Path, planned: write.Plan) -> None`（`_commit` の名前だけを変える） | 記録のディレクトリの確かめと書き出し。`apply` の `project` の項目が使う |
| `plan_digest` | `domains/project/write.py` | 新設 | `(planned: Plan, main: Path) -> str` | 計画のファイルごとの（メインディレクトリからの相対パス・今の中身・書く中身）の正規の JSON の SHA-256 |
| `_write` | `domains/project/cli.py` | 変更 | 変えない | `--digest` があれば、ロックの中で作り直した計画の `plan_digest` が合うときだけ書き、合わなければ種類 `refused` で 1。`--dry-run` は `metrics.digest` を出す |
| `add_ignore_line` | `core/places.py` | 変更 | `(folder: Path, line: str, effective: bool = False) -> None`（公開に改名し、引数 `effective` を足す） | `apply` の `append-line` が `effective=True` で使い、行が効いていなければ同じ文字列が前にあっても末尾に足す。既定の偽は今の動き |

- `apply`
  - 事前条件: `plan_id` は `prepare` が返した 32 桁の 16 進
  - 事後条件: 書いた項目は、どれも人の回答で選ばれたか承認の要らない項目で、ロックの中で前提が合った。適用の記録に、開始の行・項目ごとの「書く」と「書いた」の行・終わりの行がある。未処理と回答待ちの項目が無ければ計画は無い
  - 副作用: 適用の記録の追記、`.ndf/.gitignore`・`worktree.json`・`project.json`・解析の記録・`backlog.json` の書き込み、git の起動（保護の確かめ）

`project` の項目は、計画に保存した測定と回答から、ロックの中で `write.plan` を作り直す。`commit` で書くのは、次の 2 つが合うときだけである。`plan_digest` が項目の指紋と合うことと、`check.inputs` の指紋が `inputs_sha` と合うことである。今の `ndf project write` の書き出しを通すので、記録のディレクトリの確かめも同じになる。この設計で `ndf project write` に足す引数 `--digest` も、同じ `plan_digest` で照合する。

**複数のファイルを書く項目は、書き込み（`Write`）ごとに成立を照合して再開する。** `project` の項目は `project.json` と解析の記録の 2 つを書き、`commit` はファイルを順に置き換える。`project.json` を書いた後にセッションが止まると、項目全体は「書く前」とも「書いた後」とも一致しない。項目単位で照合すると、打ち直した `apply` がこの項目を失効させ、承認済みの解析の記録を書けなくなる。そこで次のようにする。

- 適用の記録の「書く」行と「書いた」行は `Write` ごとに書き、行に `Write` の `path` を持たせる
- `_reconcile` は、「書いた」行の無い `Write` を 1 つずつ今の中身と比べる。どの `Write` も「書く前」か「書いた後」のどちらかなら、項目を `retry` にし、「書く前」の `Write` だけを残りとして返す。残りが無ければ `confirmed` にする。どれか 1 つでもどちらでもなければ `expired` にする
- `project` の項目の再開では、項目全体の `plan_digest` を比べない（書き終えたファイルの今の中身が変わっているので合わない）。測定の入力の指紋（`inputs_sha`）と、`Write` ごとの照合で前提を確かめ、残りのファイルだけを書く。記録のディレクトリの確かめは `commit` と同じ関数を通す

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_log` | 適用の記録を開けない | 書けない・所有者だけの形でない | 開始の行の追記 | 設定を書かずに保護だけを確かめる | 種類 `check_failed` で 1。`metrics.progressed` は偽 | 直して打ち直す |
| `apply` | 計画が無効 | 無い・捨てた・置き換わった・版が違う | ロックの中の `load_plan` | 設定を書かずに保護だけを確かめる | 種類 `invalid` で 2 | `prepare` から打ち直す |
| `apply` | ロックを取れない | 別の実行が書いている | `filelock.Timeout` | 設定を書かずに保護だけを確かめる | 1（`ndf project write` と同じ文）。`progressed` は偽 | 打ち直す |
| `approved` | 回答の記録が無い | 人が回答しない・回答を記録できない基盤 | 回答の記録を読んだ後 | 承認の要らない項目だけを書く | 承認待ち（status `gate`、10）。`prepare` が承認を問うときと同じ | 次の手順 0 で改めて問う |
| `_write_item` | 前提が変わった | 承認の後に設定・`.gitignore`・測定の入力が変わった | `Write` ごとの読み直し | その項目を `expired` にして次の項目へ進む | 項目の結果に理由。1 | 次の `prepare` が改めて問う |
| `_write_item` | 書けない | `OSError` | 書き込み | その項目を `pending` のまま止め、残りの項目を書かない | 種類 `check_failed` で 1。書き終えた項目を `items` に出す | 打ち直すと残りから続く |
| `_write_item` | 既にあるファイルを作る項目 | 承認の後に作られた（読み直しの後、置く直前に作られた場合を含む） | `create-file` の読み直しと `os.link` の `FileExistsError` | `expired`（I1）。既にあるファイルは上書きしない | 1 | 同上 |
| `apply` | 保護されていない・確かめを終えられない | 質問を待つ間に個人設定が置かれた・git が失敗 | 最後の `probe_protection` | 結果を返す | 3（どの終わり方より優先） | 直し方を示す |

**回答の記録が無いときは承認待ち（status `gate`、10）で返す。** `prepare` が承認を問うときの 10 と同じ status `gate` で返せば、表に行を足さずに意味も合う（承認がまだ得られていない）。4 は使わない。共通の終了コードの表（`contracts/facts/exit-codes.json`）で 4 は `base_conflict`（ベースブランチと衝突）で、停止理由の表にも承認待ちへ写る行は無い。

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| `apply` と `apply`・`prepare`・`ndf project write` | 計画のファイル・`.ndf/` の設定 | `plan_lock` を、計画の有効性の確かめから最後のファイルを書くまで持つ（約束の 2） | 項目ごとに前提を持つので、打ち直すと未処理の項目だけを書く |
| `apply` と hook `launch-answer` | 回答の記録 | hook も同じロックの中で追記する（下の「回答の記録」） | `apply` はロックの中で回答を読むので、読み終えた後の回答は次の回に回る |
| 同じ記録への複数の `apply` の追記 | 適用の記録 | ロックの中で追記する。行は `write_row` が 1 回の `write` で書く | 書きかけの末尾は `TORN_END` で閉じ、読む側が捨てる |
| `apply` と、ロックを取らない `ndf worktree init`・利用者の手の編集 | `.ndf/.gitignore`・`worktree.json` | 取らない | `append-line` は行が既に効いていれば `already`。`create-file` は確かめと書き込みを 1 回の操作にする（下の段落）ので、確かめた後に作られたファイルも上書きせず `expired` |

**`create-file` は、無いことの確かめと置く操作を分けない。** 今の `worktree.atomic.write_text` は一時ファイルを `replace` で置くので、確かめた後に `ndf worktree init` や利用者の手の編集でファイルが作られると、それを上書きする。作ることだけを承認された `apply` が、利用者が後から作った設定を消してしまう。そこで `create-file` は、同じディレクトリの一時ファイルに書き終えてから `os.link(一時ファイル, 対象)` で置き、一時ファイルを消す。`os.link` は対象が既にあれば `FileExistsError` で失敗するので、その項目を `expired` にして中身に触れない。書いている途中で止まっても、対象は無いか書き終えた中身のどちらかになる。

**保護の確かめはロックを外した後に行う**（約束の 6）。git の起動の間、ほかの `prepare`・`apply` を待たせないためである。

### ログと記録の出力

| 関数 | 出すもの | レベルまたは書き先 | 出さないもの |
| --- | --- | --- | --- |
| `_log` | 設計書の「適用の記録の行には、次だけを書く」の表の 7 つ。行の種類 `start`・`write`・`wrote`・`end` と試行の ID。`write`・`wrote` の行には項目の ID と `Write` の `path`（メインディレクトリからの相対） | 適用の記録（行 `settings-apply-log`） | remote の URL のユーザー情報とクエリ、回答の原文、`git config user.name`、設定の値 |
| `apply` | 項目ごとの結果・`protection`・`progressed`・書き終えた項目 | 結果 JSON | 設定の値（項目の ID・パス・理由の種類だけ） |
| `repo_label` | host と path、または SHA-256 | 記録と計画 | `user:token@`・クエリ・断片 |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `apply` | `settings.cli.apply`（改名表の適用） | 読んで比べた | 使えない（差分全体を 1 つのハッシュで照合する。決定 3 で採らなかった形） |
| `_write_item` | `places.add_ignore_line`・`worktree.atomic.write_text`・`project.cli.commit` | `grep -rn "def _add_ignore_line\|def write_text\|def _commit"` | `add_ignore_line` と `commit` は公開に改名して使う。`write_text` は `replace-file` だけに使う。`create-file` には使えない（`replace` が既にあるファイルを上書きする）ので、一時ファイルを `os.link` で置く処理を新しく書く |
| `_log` | `launch_records.write_row`・`private_to_me` | `grep -n "def write_row" adapters/launch_records.py` | 使う（所有者だけの追記と書きかけの閉じ方が同じ） |
| `approved` | `launch_approval` の回答の照らし合わせ | 読んで比べた | 使えない（承認する・しないの 1 ラベル）。記録の読み方（`whole_rows`）だけを使う |
| `_reconcile` | 無し | `grep -rn "reconcile\|照合で確定" src/ndf` | 新しく書く |
| `settle`・`apply_exit` | 無し | 同上 | 新しく書く |
| `plan_digest` | `strategy_write` の差分のハッシュ | `grep -n "digest" domains/project/strategy_write.py` | 考え方（正規の JSON の SHA-256）を同じにし、対象を `write.Plan` のファイルにする |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `apply` | 承認した項目だけを約束の順に書き、記録に開始・項目ごと・終わりの行 | 一部だけを選んだ回答で、選ばれない項目が `refused` になり計画が消える | 記録を開けないと何も書かず 1。無効な計画は 2 で保護は確かめる。保護されていなければ 3 が優先 |
| `approved` | 1 件目の回答の項目を返す | 同じ計画と質問に 2 件の回答があっても 1 件目だけ | 別の計画・別の `after_sha` の回答は使わない |
| `_write_item` | `append-line` を 2 回打っても行が 1 つ。`replace-file` は `capacity` 以外のキーを残す | 書いた後の中身と同じなら `already`。`/document.local.json` の後に `!/document.local.json` があると `already` にせず末尾に足し、もう一度打っても増えない | 前提が変わると `expired`。既にあるファイルを作る項目は `expired`。読み直しの後、置く直前にファイルを作っても（置く関数を差し替えて間に作る）、その中身が残り `expired` |
| `_reconcile` | 「書く」の後に止まった項目が書いた後と一致すれば `confirmed` | 書く前のままなら `retry`。`project` の項目で `project.json` だけを書いて止まった状態からは `retry` と解析の記録の `Write` だけを返し、打ち直した `apply` が解析の記録を書いて計画が消える | どれかの `Write` が書く前とも書いた後とも違えば `expired` |
| `_log` | 行に token の文字列と回答の原文が入らない | — | 所有者だけの形でない記録には書かない |
| `settle` | 「どれも書かない」で承認の必要な項目がすべて `refused` | 回答が無ければ `awaiting` | — |
| `apply_exit` | 3・2・1・10 の優先 | 3 と 10 が同時なら 3 | — |
| `plan_digest`・`_write` | `--digest` が合えば書く | `--digest` を省くと今のまま書く | 合わなければ書かずに 1 |

## 回答の記録（hook `launch-answer` を広げる）

満たす決定: 決定 3・11、不変条件 I6・I7

分け方の理由: hook の判定（どのリクエストへの回答か・選んだラベルが選択肢か）は今の `check` に残し、設定の質問の回答だけを `_settings_answer` に分ける。起動の承認の回答の記録を変えないためである。複数選択の回答の読み取りと、回答を記録できる会話の判定は `launch_records` に置き、`prepare` と hook と `launch_config_cli` が同じ規則を使う。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `check` | `domains/hooks/guards/launch_answer.py` | 変更 | `(ctx, svc) -> Verdict`（変えない） | リクエストの行が `source: "settings"` なら `_settings_answer` へ渡す。ほかは今のまま |
| `_request` | `domains/hooks/guards/launch_answer.py` | 変更 | `(path: Path, sha: str, session: str) -> Mapping[str, Any] \| None`（識別子でなく行の全体を返す） | 同じ質問と会話の最後のリクエストの行を返す |
| `_settings_answer` | `domains/hooks/guards/launch_answer.py` | 新設 | `(ctx, svc, request: Mapping[str, Any], labels: list[str]) -> Verdict` | リクエストの行のロックの中で、同じ計画と質問の回答が無ければ、選んだ項目の ID と `after_sha` と断った無視の行の指紋を追記する |
| `chosen_labels` | `adapters/launch_records.py` | 新設 | `(question: Mapping[str, Any], raw: Any) -> list[str] \| None` | 回答の値を選択肢のラベルの並びにする。選択肢に無い値を含めば `None` |
| `lock_at_path` | `adapters/launch_records.py` | 新設 | `(lock_path: Path, timeout: float) -> FileLock` | 渡されたパスそのものをロックのファイルにする（`.lock` を足さない）。`file_lock` は `lock_at_path(Path(str(path) + ".lock"), timeout)` を返すだけにし、今の呼び手の動きを変えない |
| `answer_session` | `adapters/launch_records.py` | 新設 | `(env: Mapping[str, str]) -> str \| None` | 回答を記録できる会話の ID（`CLAUDE_CODE_SESSION_ID`）。`unattended` の会話か ID が無ければ `None`。作業場所の GitHub のリモートの有無は見ない（設計書の「人の回答の受け取り方」） |
| `_answer_session` | `domains/settings/launch_config_cli.py` | 変更 | 変えない | `answer_session(os.environ)` を呼ぶだけにする |

- `_settings_answer`
  - 事後条件: 同じ `(request_id, question_sha)` の回答の行は記録に高々 1 行
  - 副作用: リクエストの行の `lock` のファイルのロック（`lock_at_path(Path(request["lock"]), request["lock_wait"])`。待ちの上限は行の `lock_wait`）、`launch-answers.jsonl` への追記

**ロックのパスと待ちの上限は、`prepare` がリクエストの行に書く。** hook は import の表に収めるため `ndf.contracts` と `core.places` を読めず、メインディレクトリも上限の表も引けないからである。値の出所は `strategy_write.lock_at` と `limits.seconds(LOCK_LIMIT)` の 1 か所のままになる。

**hook は、リクエストの行の `lock` をそのままロックのファイルにする。** 行の `lock` は `strategy_write.lock_at` が返した完成済みのパスで、`plan_lock` も同じパスを `FileLock` に渡す。今の `launch_records.file_lock` は渡したパスに `.lock` を足すので、それに渡すと `apply` と別のファイルをロックし、回答の記録と設定の適用が同時に進む。そこで hook は `lock_at_path` を使う。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_settings_answer` | 同じ計画と質問に回答が既にある | 同じ質問をもう一度答えた | ロックの中で記録を読む | 書かない | `advise` で「前の回答を使う。この回答は記録しない」を会話へ返す | 変えたいときは `prepare` を打ち直して新しい計画で問う |
| `_settings_answer` | ロックを待ち切れない | `apply` が書いている | `filelock.Timeout` | 書かない | `advise` で「回答を記録できなかった。手順 0 をやり直す」 | 次の `prepare` で問い直す |
| `_settings_answer` | 記録に書けない | 所有者だけの形でない・書けない | `OSError` | 書かない（hook は止めない） | `advise` で同じ文 | 同上 |
| `chosen_labels` | 選択肢に無い値 | 自由入力の補足 | ラベルの照合 | `None` を返し、記録しない | 無し（今の起動の承認と同じ） | 無し |

ロックを待ち切れないときに書かないのは、設計書が回答の追記をロックの中で行うと決めているためである（「1 つの計画への回答は、最初に記録された 1 件だけが有効」）。今の起動の承認の回答は、ロックを取らずに追記する。この違いは、設定の回答だけが同じ計画への 2 件目を断る必要を持つことから来る。

### 分岐の条件と結果

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `chosen_labels` | `raw` が文字列で、選択肢のどれかと同じ | `[raw]` |
| `chosen_labels` | `raw` が文字列で、`, ` で区切った各部分がどれも選択肢 | 区切った並び |
| `chosen_labels` | `raw` が文字列の配列で、どれも選択肢 | その並び |
| `chosen_labels` | ほか | `None` |
| `_settings_answer` | 選んだラベルに「どれも書かない」がある | ほかを選んでいても、選んだ項目を空にする（書かない側に倒す。共通原則 C7「`.ndf/` の書き換えには人の承認が必要」） |

`AskUserQuestion` の複数選択の回答が、どの形（区切った文字列か配列か）で hook に届くかは、この文書を書いた時点で確かめていない。`chosen_labels` は上の 3 つの形を受け、実装の最初に実際の質問を 1 回出して届く形を確かめる（AGENTS.md の「外部コマンドの挙動を書く前に確かめる」）。

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `_settings_answer` | `launch_answer._request`・`launch_records.write_row`・`file_lock` | `grep -n "^def " domains/hooks/guards/launch_answer.py adapters/launch_records.py` | `_request` と `write_row` を使う。`_request` は行の全体を返すように直し、`source` で分ける。`file_lock` はパスに `.lock` を足すので使えない。完成済みのパスをそのままロックする `lock_at_path` を足し、`file_lock` をその上に作り直す |
| `chosen_labels` | `launch_records.option_labels`・`reading_decide.question_key` | `grep -rn "multiSelect" src/ndf` | `option_labels` を使う。複数選択の回答を読む部品は無いので新しく書く |
| `answer_session` | `launch_config_cli._answer_session` | `grep -rn "CLAUDE_CODE_SESSION_ID" src/ndf` | 移す（`prepare` と同じ規則にするため） |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `_settings_answer` | 選んだ項目の ID と `after_sha` を 1 行書く | 2 件目の回答は書かずに `advise` | ロックの待ち切れ・書けない記録で書かずに `advise`。`plan_lock` で同じパスのロックを持った間に hook を呼ぶと待ち切れになる（hook と `apply` が同じファイルを取る）。`unattended` の会話では書かない |
| `lock_at_path` | 渡したパスのファイルをロックする | `file_lock` は今と同じ `<パス>.lock` を取る | — |
| `chosen_labels` | 3 つの形 | 1 つだけ選んだ複数選択 | 選択肢に無い部分を含めば `None` |
| `answer_session` | ID を返す | — | `NDF_AI_CHILD` などがあれば `None` |

## 個人設定の重ねと `document.json` のスキーマ・実効設定の表示（`ndf settings show`）

満たす決定: 決定 7・8・10、受け入れ条件 5・6・9、不変条件 I3・I5

分け方の理由: 併合の規則は 1 つにし（決定 8）、今の `ndf_settings._merge` を `core/settings_overlay.merge` へ移す。worktree の許すキーと `testenv` から除くキーの規則は worktree のドメインに残す（今の規則を変えない。受け入れ条件 11）。提出先だけの規則（`name` で対応させ、本番でない提出先の `auth` だけを重ねる）は `overlay_destinations` に置く。ファイルを読むのは `show` だけにし、重ねる処理は純粋にする。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `merge` | `core/settings_overlay.py` | 新設 | `(base: Mapping[str, Any], over: Mapping[str, Any]) -> dict[str, Any]` | オブジェクトは深く併合し、ほかの値（配列を含む）は置き換える（今の `_merge` と同じ） |
| `overlay_destinations` | `core/settings_overlay.py` | 新設 | `(shared: Mapping[str, Any], local: Mapping[str, Any]) -> tuple[dict[str, Any], list[str]]` | 共有設定の `destinations` の要素に、`name` の合う個人設定の要素の `auth` を、`production` が偽の要素にだけ重ね、重ねなかったキーの位置を返す |
| `auth_problems` | `core/settings_overlay.py` | 新設 | `(auth: Any, where: str) -> list[str]` | I5 の形に合わない `auth` の、キーの位置と破った規則（値を含めない） |
| `show` | `domains/settings/cli.py` | 新設 | `(root: Path, file_id: str) -> tuple[dict[str, Any], int]` | 表の場所の定義どおりに共有設定を読み、メインディレクトリの個人設定を重ねて返す |
| `_local_overrides`・`load` | `domains/worktree/ndf_settings.py` | 変更 | 変えない | `_merge` の代わりに `settings_overlay.merge` を呼ぶ |

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `show` | 共有設定が読めない・スキーマに通らない | JSON でない・形が違う・共有設定の `auth` が I5 に合わない | 読み込みとスキーマの検査 | 止める | 種類 `invalid` で 2。位置と規則だけ | 直して打ち直す |
| `show` | 個人設定だけが読めない | 同上 | 同上 | 重ねずに続ける | 警告と、重ねなかったキーの位置。0 | 無し |
| `show` | 設定の ID が表に無い・個人設定の行を指す | 打ち間違い | 表の引き当て | 止める | 種類 `invalid` で 2 | 打ち直す |
| `overlay_destinations` | 本番の要素・`location`・`production`・共有設定に無い `name` | 個人設定が許されないキーを持つ | 要素ごとの判定 | 重ねない | 重ねなかった位置を `items` に出す（I3） | 無し |
| `auth_problems` | 形に合わない `auth` | 環境変数の名前でない・識別子でない | 正規表現の照合 | その要素を重ねない | 位置と規則だけを出す（I5） | 無し |

`show` は、ファイルが無いときに「無い」を返して 0 で終える（設計書の入出力のコントラクト）。

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `ENV_NAME`・`SECRET_REF` | 定数（正規表現） | `document-local.schema.json` の `pattern` と `core/settings_overlay.py` | `^[A-Z][A-Z0-9_]{0,63}$`・`^[A-Za-z0-9._/:-]{1,128}$` |

**正規表現はスキーマに置き、`settings_overlay` は読み込んだスキーマの `pattern` を使う。** 同じ値を 2 か所の定数に持たないためである。共有設定の `document.json` の `auth` も同じ `$defs` を参照する。

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `merge` | `worktree.ndf_settings._merge` | `grep -rn "def _merge" src/ndf` | 移す（中身を変えない） |
| `overlay_destinations` | `deepmerge`・`json-merge-patch` | 設計書の外部の調査 LIB1・LIB2 | 使わない（決定 8） |
| `auth_problems` | `contracts.schema_errors` | `grep -rn "def schema_errors"` | 使う。エラーの文から値を除き、位置と規則だけを残す |
| `show` | `places.settings_path`・`places.file_path` | `grep -n "def settings_path\|def file_path" core/places.py` | 使う（場所の定義どおりに読む） |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `merge` | 今の worktree の init と gitignore のテストがそのまま通る | 配列は置き換え | — |
| `overlay_destinations` | 本番でない要素の `auth` を個人設定の値にする | 個人設定が無ければ共有設定のまま | `production`・`location`・本番の `auth`・無い `name` を重ねず、位置を返す |
| `auth_problems` | 合う形で空 | `keys` が 0 件 | 値の文字列が出力に含まれない |
| `show` | `document` と `worktree` で個人設定が勝つ | ファイルが無いと「無い」で 0 | 共有設定が壊れていると 2、個人設定だけが壊れていると警告で 0 |

## 開発工程から作る worktree と無視の行（`ndf worktree create --no-ignore-line`）

満たす決定: 決定 9、受け入れ条件 7・8・11

この設計では、開発工程が worktree を作るときに `.ndf/.gitignore` へ行を足さないようにする。開発工程は、利用者が手順 0 で `worktree.json` や `.ndf/.gitignore` への追加を断っても、worktree を作って進むためである（設計書の「処理の流れ」の後の箇条）。

これまでの `worktree create` は、`worktree.json` があると `setup.ignore_local` を呼び、`.ndf/.gitignore` に行を足していた。手順書が `ndf worktree init` を避けるだけでは、開発工程から呼んだ `create` が、利用者の断った行を承認の範囲の外で足してしまう。そこで、この設計では `create` に行を足さない引数 `--no-ignore-line` を設け、NDF の開発工程の呼び出しと、開発中の AI へ出す案内はすべてそれを付ける。引数を付けない `create`（利用者が Skill `worktree` から自分で起動したとき）は、これまでどおり行を足す（受け入れ条件 11）。

| 関数・ファイル | 保存先 | 種類 | 変える中身 |
| --- | --- | --- | --- |
| `create` | `domains/worktree/create.py` | 変更 | 引数 `add_ignore: bool = True` を足す。偽のときは `setup.ignore_local` を呼ばない。ほかの動き（設定の読み込み・起点・fetch）は変えない |
| `_parser`・`_create` | `domains/worktree/cli.py` | 変更 | `_parser` で `create` の `--no-ignore-line` を受け付ける。`_create` は、指定されたときに `add_ignore=False`、省いたときに `add_ignore=True` を `create` に渡す |
| `_created`（単位の作業場所を作る） | `progress/units_invoke.py` | 変更 | `ndf worktree create` の引数に `--no-ignore-line` を足す。`worktree.json` が無いときも、これまでどおり worktree を作る（`create` は設定が無ければ `.ndf/` に書かない） |
| `ensure_workspace`（設計を開き直す作業場所を用意する） | `progress/redo.py` | 変更 | `_worktree_words(main, "create", ...)` の引数に `--no-ignore-line` を足す |
| `CONTEXT`（メインディレクトリを編集した AI への案内） | `domains/worktree/guard_decide.py` | 変更 | 案内の `ndf worktree create <ブランチ名>` に `--no-ignore-line` を付ける。開発中の AI はこの案内に従って worktree を作るため |
| `DIRTY`（メインディレクトリに未コミットの変更があるときの案内） | `domains/worktree/session_decide.py` | 変更 | 同上 |
| `skills/worktree/SKILL.md`・`skills/issue-plan-strategy/SKILL.md`・`skills/pr/SKILL.md`・`skills/development-workflow/references/issue-trackers.md` | 手順書 | 変更 | この節の後半の表（Skill `worktree` に設ける「開発工程から作業場所を用意する」節）と、その後の段落のとおり |

**開発工程から Skill `worktree` を参照する経路でも、`init` を打たせない。** Skill `worktree` は、これまで起動するたびに手順 0 で `ndf worktree init` を打っていた。`init` は `worktree.json` が既にあっても `.ndf/.gitignore` に行を足す。開発工程の手順書（`issue-plan-strategy` の Step 5、`pr` の「今のブランチがベースブランチのとき」）は `/ndf:worktree` を案内しているので、AI が案内に従うと、利用者が断った行を承認なしに書き込む（C7 に当たる）。

そこで、この設計では Skill `worktree` に「開発工程から作業場所を用意する」節を新しく設け、開発工程の手順書はこの節だけを参照する。手順 0（`init`）は、利用者が明示して Skill を起動したときだけ実行する。新しい節は、次の順に進む。

| 順 | 条件 | すること |
| --- | --- | --- |
| 1 | 常に（最初に） | `ndf worktree create <ブランチ> --no-ignore-line` で作り、`ndf worktree deps` の後に移る。`worktree.json` の有無で分けない。起点は `create` の既定（ブランチ戦略の設定のスプリントの起点）で、今の HEAD は使わない。ブランチ戦略が未設定なら `create` が理由を出して止まり、既定ブランチへは落ちない。スプリントの中で課題の worktree を作るときは、`--from <作業の全体のブランチ>` を残したうえで `--no-ignore-line` も必ず付ける。作業の全体のブランチを作るときは、課題管理ツールごとの事情（`issue-trackers.md` の「10 作業の全体のブランチ」）の「作る」の行のコマンドを打つ。この設計で、その行の 2 つのコマンドに `--no-ignore-line` を付ける（GitHub Issues は `ndf worktree create sprint/<名前> --no-ignore-line`、Redmine は `ndf worktree create --ticket <番号> --summary <要約> --no-ignore-line`）。Redmine の `--ticket` と `--summary` は、`create` が設定の `branch_prefix` からブランチ名を組み立てるのに使うので省かない。`create` が「worktree の保存先が既にある」（`refused`）で止まったときは、メインディレクトリで `git worktree list --porcelain` を 1 回打ち、その保存先がこのリポジトリの worktree として登録され、同じブランチを checkout しているかを確かめる。合えば、続けてその worktree で `git status --porcelain` を 1 回打つ。出力が空（未コミットの変更も、無視されていない未追跡のファイルも無い）なら再利用し、`ndf worktree deps --if-unprepared` を打ってから 2 へ進む。`--if-unprepared` は、今の HEAD と設定で用意済みなら依存の用意を省く。出力が空でなければ、利用者がその worktree で進めていた作業が今回の PR のコミットに混ざるので、再利用せずに、変更のあるパスと `create` の理由を示して止まる。登録やブランチが合わないときも、`create` の理由を示して止まる。同じブランチの既存のコミットは混入として扱わない。通常の `create` も既にあるブランチを checkout するので、そのコミットは今回の PR に含まれるのが前提である |
| 2 | 1 の後、メインディレクトリに未コミットの変更が残っている（移送する回だけ） | 移す前に、`ndf settings prepare --root <メインディレクトリ> --protection-only` で移送元の個人設定の保護を確かめる。`metrics.protection` が `ok` でなければ、移さずに止まり、理由と直し方を示して、呼び出し元の手順へ戻らない。`not_repository` も、保護を確かめられなかった理由として示して止まる。1 で作った worktree はそのまま残す。利用者が保護を直して同じ操作をやり直すと、1 の再利用の経路でこの worktree に戻り、この確かめから続く |
| 3 | 2 で `ok` だった | 同じ Skill の手順 3（メインディレクトリに残った変更を移す）で、移すファイルを示して人の承認を受けてから移す。呼び出し元へ戻る前に、承認の結果（承認されたパスの一覧）と、移送の結果（パスごとの `git apply` の成否と、未追跡のファイルの複製で衝突したパス）を別々に確かめる。承認したパスのうち 1 つでも移せなかったら、失敗したパスを示して止まり、PR のコミットなど呼び出し元の手順へ戻らない |

2 で保護を確かめるのは、この節が単独で起動した `pr` からも参照されるためである。個人設定の保護を確かめる手順 0 は `development-workflow` にしか無い。移送の前の確かめが無ければ、`pr` だけを頼んだ利用者のメインディレクトリにある、無視されていない `.ndf/document.local.json` が手順 3 の移送の候補に入り、コミットに含まれるおそれがある。この設計では、手順 2 で保護を確かめられた場合にだけ手順 3 へ進む。保護が `ok` なら、個人設定は無視されているので、`git status --short` にも `git add -A` にも現れない。確かめを移送の直前に置き、worktree の作成と依存の用意（1）の後にするのは、移送の無い回まで止めないためと、保護を直す必要がある利用者にも worktree の用意を先に済ませるためである。移送しない回は、保護の確かめを打たない。`--protection-only` は `--root` の作業場所だけを `probe_protection` で調べ、計画も質問も作らず、測定も GitHub の呼び出しもしない。調べる範囲を `--root` に限るのは、その操作が git に渡すファイルがその作業場所にしか無いためである。git の起動は、リポジトリの判定を兼ねた `rev-parse --show-toplevel` の 1 回と、保護の確かめの 2 回の、合わせて 3 回である。`--root` がメインディレクトリでもリンクされた worktree でも変わらない。終了コードは `ok` で 0、それ以外で 3 である。`not_repository` も 3 にするのは、呼び出し元がこれから git の操作をする作業場所を、git のリポジトリとして解決できなかったことを意味するためである。保護を確かめられないまま `git add -A` や移送へ進むと、未保護の個人設定がコミットに入りうる。

1 で `worktree.json` の有無を分けないのは、設計書の「処理の流れ」の後の箇条のとおり、開発工程が設定の有無によらず worktree を使うためである。単位の実行（実装計画を分けた単位ごとに、`progress/units_invoke.py` の `_created` が作る worktree）も、同じく設定の有無によらず `create --no-ignore-line` で作る。3 で承認と移送を別々に確かめるのは、手順 3 が未追跡のファイルの複製で衝突を避けて上書きしないためである。移送先にパスが見えても、承認した中身が届いているとは限らない。確かめずに戻ると、元の変更を含まない PR が作られる。

この設計では、Skill `pr` の手順書に、この節を参照するベースブランチからの経路のほかに、手順 2（コミット）の `git add -A` の前に `ndf settings prepare --root <dir> --protection-only` を打つ手順を足す。`<dir>` には、`git add -A` を実行する作業ディレクトリ（多くはリンクされた worktree）を渡す。そのコマンドが返す `metrics.protection` が `ok` でなければ、コミットせずに止まる。`not_repository` のときも、保護を確かめられなかった理由（作業場所を git のリポジトリとして解決できない）を示して止まる。調べるのはその worktree だけで、メインディレクトリの未保護の個人設定では止めない。既存の worktree の `pr` はメインディレクトリから変更を移さず、その索引も使わないためである。worktree の中で `pr` を頼まれたときは、この節を通らないので、この手順が必要になる。

この設計で足すこの手順は、`pr` のコミットのたびに、NDF の CLI の起動を 1 回と git の起動を 3 回増やす。ベースブランチから作業場所を用意してコミットする経路では、メインディレクトリから変更を移す回だけ、この節の手順 2 と合わせて NDF の CLI が 2 回、git が 6 回増える。移さない回は、コミットの前の 1 回分だけである。保護を直して作業場所の用意をやり直す回は、手順 1 の再利用の確かめで git が 2 回（`worktree list` と `status`）増える。依存の用意は `--if-unprepared` なので、NDF の CLI は 1 回打つが、用意済みなら `deps.run` のコマンドは打ち直さない。

この節の条件とコマンドは、ここの表と直後の 4 段落だけに書く。下の「手順書」の表は、対象のファイルとこの節への参照だけを持つ。

行を足さないで作った worktree に個人設定が無視されずに置かれても、手順 0 と `apply` の保護の確かめ（順 1a）が止める。次の手順 0 では、実際の git の状態で判定し、設計書の決定 9 の表の順 3（メインディレクトリで無視されず、行を足せる）に当たる行だけを質問の候補にする。`.ndf/.gitignore` に NDF の行の文字列があるかでは判定しないので、別の無視の規則で既に無視されているパス（順 2）は問わない。候補にした行を実際に問うかは、設計書の「断った無視の行は、同じ状態のあいだ問い直さない」に従う（`--reask-ignore` のときは記録によらず問う）。

単体テストの観点:

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `create` | `add_ignore=False` で `.ndf/.gitignore` が 1 バイトも変わらない。`worktree.json` が無くても worktree を作り、`.ndf/` に何も作らない | 引数を省くと今のまま行を足す（今のテストがそのまま通る） | — |
| `_create`（CLI） | `--no-ignore-line` を付けると `create` が `add_ignore=False` で呼ばれる | 省くと `add_ignore=True` で呼ばれる（`create` を差し替えて渡した値を確かめる） | — |
| `_created`・`ensure_workspace` | 組み立てたコマンドに `--no-ignore-line` が入る（`Ports` を差し替えて確かめ、子のプロセスを起動しない） | — | — |

## 手順書

満たす決定: 決定 3・5・9、受け入れ条件 1・3・7・8

分け方の理由: 手順書はコマンドを呼ぶ時点と承認の取り方だけを持ち、設定の一覧とキーの意味を写さない（設計書の「文脈と制約」）。関数を持たないので、関数の仕様と異常系はこのセクションに無い。確かめ方は設計書の「テスト設計」の末尾の段落（手動の確認）にある。

| ファイル | 変える中身 |
| --- | --- |
| `skills/development-workflow/SKILL.md` | 手順 0 を `ndf settings prepare` → 質問 → `ndf settings apply` に替え、設計書の「手順 0 が手順 1 へ進む条件」と「途中で止まった計画の再開」の表に従う。後の手順で `ndf worktree init` を呼ばない |
| `skills/development-workflow/references/project-analysis.md` | 解析の書き出しを `prepare --plan --answers` と `apply` に替え、`ndf project write` を手で打つのは回答を記録できない基盤だけにする |
| `skills/development-workflow/references/document-destinations.md` | 提出先を `ndf settings show --file document` で読む。`document.local.json` の形と、重ねられるキー |
| `skills/document-systems/SKILL.md` | `document.json` を直接読む記述を `ndf settings show` に替える |
| `skills/worktree/SKILL.md` | 上の「開発工程から作る worktree と無視の行」のとおり、手順 0 の実行の条件と、開発工程から作業場所を用意する節を書く |
| `skills/issue-plan-strategy/SKILL.md`・`skills/pr/SKILL.md` | worktree の案内を、Skill `worktree` の「開発工程から作業場所を用意する」節への参照に替える。`pr` はコミットの前の保護の確かめも足す（上の「開発工程から作る worktree と無視の行」） |
| `skills/development-workflow/references/issue-trackers.md` | 「10 作業の全体のブランチ」の「作る」の行のコマンドを残し、`--no-ignore-line` を付ける（上の「開発工程から作る worktree と無視の行」） |
| `skills/backlog-refinement/SKILL.md` | 順位付けの前に `prepare --drafts` を打ち、容量の差を質問し、`apply` で書く |
| `skills/retrospective/SKILL.md` | 生成した `ndf-settings.md` から、見直す時点が「振り返り」の設定を探す。その設定ごとに、契機に当たる出来事があったかを確かめる |
