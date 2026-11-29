# #4550: スプリント実行計画と並列開発計画を同じ JSON の形で書き、耐久ワークフローが両方から組む

## 関連リンク

- 要求仕様: [issue-4550-requirements.md](./issue-4550-requirements.md)（正は https://github.com/devbasex/ai-plugins/issues/4550 の本文）。受け入れ条件は 1〜3
- 設計書: [issue-4550-design.md](./issue-4550-design.md)。詳細設計書: [issue-4550-design-detail.md](./issue-4550-design-detail.md)
- モード: `standard`（NDF の既定で働く `ndf lanes` の入力・事象・計画の決まりと、手順書を変えるため）

## 修正対象

詳細設計書の「地図」と、構成要素ごとの関数の仕様から引き写した。関数ごとのシグネチャと責務は詳細設計書にある。

| ファイル | 変える中身 |
| --- | --- |
| `plugins/ndf/contracts/workflow/sprint-plan.schema.json`（新設） | スプリント実行計画の形 |
| `plugins/ndf/contracts/workflow/parallel-plan.schema.json` | 共通の `$defs`（`touches`・`issues`・`after_names`）と、レーンの `sprint_plan` |
| `plugins/ndf/src/ndf/progress/plan/__init__.py` | 計画のファイルを読む（`read_plan_file`・`read_inputs` ほか）・検査（`sprint_plan_errors`・`link_errors`）・展開（`work_order`・`lane_seeds`・`resolve_after`）・作成（`create_plan`）・再開（`start_from`・`resume_plan`）・追加と移動（`add_lane`・`_replace_target`・`_replace_afters`・`change_lane`・`move_row`）・状態の出力（`_row_item`・`_lane_items`） |
| `plugins/ndf/src/ndf/progress/plan/cli.py` | `init`・`start`・`lane add` の引数と `--resume`・`--replace` |
| `plugins/ndf/src/ndf/progress/lane/types.py`・`fold.py`・`__init__.py` | `RowSeed` と新しい欄、その畳み込み、`create_lane` の種 |
| `plugins/ndf/src/ndf/progress/lane/rules.py` | I13 を行の触る場所で判定する。同じリポジトリ内で比較対象になる `touches` の組を集め、同じ組は計画全体で 1 回だけ比べる |
| `plugins/ndf/src/ndf/checks/words.py`・`rules.json`、`plugins/ndf/src/ndf/domains/records/glossary_decide.py` | 廃止した語の検査で、項目の名前と `deprecated_except` の語を外す。`words.examples` に `sprint-plan.md` を足す |
| `plugins/ndf/tests/progress/test_plan.py`・`test_lane.py`・`plugins/ndf/tests/support/plan_decls.py` | 上の振る舞いのテストと、スプリント実行計画を組み立てるテストの共通部品 |
| `plugins/ndf/tests/checks/test_words.py`・`plugins/ndf/tests/domains/records/test_glossary.py` | 廃止した語の検査のテスト |
| `plugins/ndf/contracts/schemas/io/lanes.result.schema.json` | `items` の要素に `goal` を足す |
| `plugins/ndf/contracts/schemas/io/lanes.args.schema.json`・`plugins/ndf/docs/contracts/commands.md` | `ndf check --write-spec` で作り直す生成物 |
| `plugins/ndf/skills/` の手順書（詳細設計書の「手順書」の表） | 2 つの計画の名前・書き方・始め方・置き場・Markdown の表からの移し方。`execution-plan.md` を消して `sprint-plan.md` を置く |
| 名前だけを直すファイル（設計書の「構成要素」の表）・確定仕様・用語集・`README.md`・`docs/ndf-parallel-model.md` | 旧い名前を新しい名前に置き換える。振る舞いは変えない |

## タスク分解

### Task 1: 今の形の計画の振る舞いを縛る退行テストを足す

- **対象ファイル:** `plugins/ndf/tests/progress/test_lane.py`・`plugins/ndf/tests/progress/test_plan.py`
- **変更内容:** 機能追加なので、今の振る舞いを先に縛る。`input`・`rows` のレーンだけの計画が今どおり作られて起動し、`status` の出力が変わらないことを確かめる。I13 の比較の回数（旧い形の行を 3 件ずつ持つ同じリポジトリの 2 つのレーンで `_touch_hits` が 1 回、重ならなければ `_concurrent` が 0 回）も縛る。どちらも今のコードで通る
- **満たす受け入れ条件:** 3（今の計画を壊さないことの前提）
- **進め方:** 今のコードで通るテストを書いてコミットする。以後のタスクで落ちないことを確かめる

### Task 2: 2 つのスキーマと、計画のファイルを読む手を作る

- **対象ファイル:** `plugins/ndf/contracts/workflow/sprint-plan.schema.json`（新設）・`parallel-plan.schema.json`・`plugins/ndf/src/ndf/progress/plan/__init__.py`（`_json_of`・`plan_kind`・`read_plan_file`・`plan_digest`・`read_inputs`・`PlanFile`・`PlanInputs`・`read_doc`）・`test_plan.py`
- **変更内容:** 詳細設計書の「スプリント実行計画のスキーマと並列開発計画のスキーマ」と「計画のファイルを読む」のとおり
- **満たす受け入れ条件:** 2
- **進め方:** 失敗するテスト（`[""]` を 2 つのスキーマが同じに断り、`[]` を同じに通す。種類・版・形の順の誤り）→ 通す最小実装 → 整理

### Task 3: 2 つの計画から計画を作り、状態に作業の名前と目標を出す

- **対象ファイル:** `lane/types.py`・`lane/fold.py`・`lane/__init__.py`（`RowSeed`・`create_lane`・`_spec`・`_plan_base`・`_row_from`）・`plan/__init__.py`（`sprint_plan_errors`・`link_errors`・`single_plan_doc`・`work_order`・`lane_seeds`・`source_of`・`resolve_after`・`_works_by_lane`・`lane_payload`・`plan_payload`・`_lane_kind`・`create_plan`・`_row_item`・`_lane_items`）・`plan/cli.py`（`parser` の `init`・`_cmd_create` の `init`）・`lanes.result.schema.json`・生成物（`lanes.args.schema.json`・`commands.md`）・`test_plan.py`・`test_lane.py`・`tests/support/plan_decls.py`
- **変更内容:** 詳細設計書の「計画の作成（検査と展開）」「レーンの型と畳み込み」「状態の出力」と、「ndf lanes の引数」のうち `init` の分
- **満たす受け入れ条件:** 3
- **進め方:** 失敗するテスト（並列開発計画とスプリント実行計画を `init` に渡すと `status` にレーン・作業の名前・目標が出て、行が I35 の順に並び、`wakeable_lanes` が最初の作業の行を返す。I31〜I34 で断ってステートマシンが残らない。単独のスプリント実行計画でレーン 1 つの計画ができる）→ 通す最小実装 → 整理

### Task 4: I13 を作業の触る場所で判定する

- **対象ファイル:** `plugins/ndf/src/ndf/progress/lane/rules.py`（`_row_touches`・`_origins`・`_touch_hits`・`_concurrent_pairs`・`_touch_errors`）・`test_lane.py`
- **変更内容:** 詳細設計書の「計画の決まり（I13）」のとおり
- **満たす受け入れ条件:** 3
- **進め方:** 失敗するテスト（A1・A2・B の例で断らない。B を `src/` にすると断る）→ 通す最小実装 → Task 1 の比較の回数のテストが通ったままであることを確かめる → 整理

### Task 5: start の再開で要約を比べ、`--resume` を足す

- **対象ファイル:** `plan/__init__.py`（`start_from`・`source_mismatch`・`resume_plan`）・`plan/cli.py`（`parser` の `start`・`_cmd_create` の `start`）・`test_plan.py`
- **変更内容:** 詳細設計書の「start の再開と保存済みの計画を選ぶ入口」のとおり
- **満たす受け入れ条件:** 3
- **進め方:** 失敗するテスト（同じ名前の別の計画で断る・続くファイルの順を入れ替えても再開する・`--resume` で手直しの後も再開する・無い計画を `--resume` で作らない）→ 通す最小実装 → 整理

### Task 6: レーンの追加・`set`・レーン間の移動を、作業から作った行に合わせる

- **対象ファイル:** `plan/__init__.py`（`add_lane` の `sprint_plan` の分・`change_lane`・`move_row`）・`plan/cli.py`（`lane add` の `sprint_plan_file`・`_cmd_lane_add`）・`test_plan.py`
- **変更内容:** 詳細設計書の「レーンの追加と作業の行の移動」のうち、`--replace` を除く分（I34 を既にあるレーンと合わせて確かめる・`after` を作業の名前から置き換える・I37）
- **満たす受け入れ条件:** 3
- **進め方:** 失敗するテスト（別のスプリント実行計画を指すレーンを、既にあるレーンのファイルを渡さずに足せる。既にあるレーンと同じ計画を指すと断り、`--request` が開いたまま残る。`set --after lfac/review-scope` が行のキーで保存される。作業から作った行の `move` を断る）→ 通す最小実装 → 整理

### Task 7: `lane add --replace` で作業から作った行を移す

- **対象ファイル:** `plan/__init__.py`（`add_lane` の `replace` の分・`_replace_target`・`_replace_afters`）・`plan/cli.py`（`--replace`・`_replace_ref`）・`test_plan.py`
- **変更内容:** 詳細設計書の「レーンの追加と作業の行の移動」の処理の手順 a〜g
- **満たす受け入れ条件:** 3
- **進め方:** 失敗するテスト（設計書の「テスト設計」の `lane add --replace` の行の、正常と異常のすべての場合）→ 通す最小実装 → 整理

### Task 8: 廃止した語の検査で、項目の名前と `deprecated_except` を外す

- **対象ファイル:** `plugins/ndf/src/ndf/checks/words.py`（`BannedWords`・`_exempt_from`・`_exempted`・`banned_words`・`_check_source`）・`plugins/ndf/src/ndf/domains/records/glossary_decide.py`（`_live`）・`plugins/ndf/src/ndf/checks/rules.json`（`words.examples`）・`plugins/ndf/tests/checks/test_words.py`・`plugins/ndf/tests/domains/records/test_glossary.py`
- **変更内容:** 詳細設計書の「廃止した語の検査」のとおり。用語集に旧い名前を載せるのは Task 10 で行う
- **満たす受け入れ条件:** 1
- **進め方:** 失敗するテスト（設計書の「影響と危険」の代表例。`tests/checks/test_words.py`・`tests/domains/records/test_glossary.py`）→ 通す最小実装 → 整理

### Task 9: 手順書を新しい名前と形で書き直す

- **対象ファイル:** 詳細設計書の「手順書」の表のファイル
- **変更内容:** `execution-plan.md` を消して `sprint-plan.md` を書く。`parallel-plan.md`・`issue-plan-strategy/SKILL.md`・`implementation-plan/SKILL.md`・`document-roles.md`・`parallel.md`・`relay.md` を表のとおり直す。手順書に書くコマンドは、Task 3〜7 を入れた worktree の `plugins/ndf/bin/ndf` で打ってから書く（AGENTS.md の「書く前に実行して結果を確かめる」）
- **満たす受け入れ条件:** 1・2
- **進め方:** テスト駆動を適用しない（`.md` の文言を照合するテストを書かない決まり）。代わりに、手順書の例の JSON を 2 つのスキーマに通し、例のコマンドを打って結果を確かめる

### Task 10: 旧い名前を置き換え、用語集に廃止した語を載せる

- **対象ファイル:** 設計書の「構成要素」の「名前だけを直すファイル」の表のファイル、「設計の結果」の表の確定仕様・用語集の文書・`README.md`・`docs/ndf-parallel-model.md`、`docs/glossary/glossary.json`
- **変更内容:** 旧い名前を新しい名前に置き換える（10 系の時代の確定仕様は、最初に出る箇所を「スプリント実行計画（当時は Markdown の表）」とする）。`glossary.json` の「スプリント実行計画」に `deprecated: ["実行計画"]` と `deprecated_except`（「テスト実行計画」「SQL の実行計画」「クエリの実行計画」）を、「並列開発計画」に `deprecated: ["並列の計画"]` を書く。2 つの項目と「計画の作業」の「導入予定（#4550）」を外し、`source` を実装の保存先にする。`ndf check --write-spec` と `ndf records glossary render` で生成物を作り直す
- **満たす受け入れ条件:** 1
- **進め方:** テスト駆動を適用しない（名前の置き換えで、振る舞いを変えない）。完了判定で、設計書の「名前の確かめ方」の 2 つのコマンドの結果が 0 件（例外の行を除く）になることを確かめる。`ndf check` の `banned-word` が 0 件であることも確かめる

## レビューの単位

見込みの行数は追加と削除の和で、`git diff --shortstat <ベース>...HEAD -- . ':(exclude)plugins/ndf/docs/contracts' ':(exclude)plugins/ndf/contracts/schemas/io' ':(exclude)docs/glossary/*.md' ':(exclude)docs/glossary.md'` で数える（生成物を除く）。

| 単位 | 含むタスク | 満たす受け入れ条件 | 見込みの差分の行数 | 実際の行数 |
| --- | --- | --- | --- | --- |
| u1-create | Task 1・2・3 | 4550:2・3 | 約 600 | 693（追加 650・削除 43） |
| u2-rules-resume | Task 4・5 | 4550:3 | 約 300 | 338（追加 238・削除 100） |
| u3-lane-add | Task 6・7 | 4550:3 | 約 550 | 426（追加 379・削除 47） |
| u4-words | Task 8 | 4550:1 | 約 150 | 134（追加 123・削除 11） |
| u5-skills | Task 9 | 4550:1・2 | 約 600 | 949（追加 456・削除 493） |
| u6-rename | Task 10 | 4550:1 | 約 700 | 517（追加 267・削除 250） |

単位は、依存の向きで分けた。u2・u3 は u1 の型と作成の上に積み、u5 の手順書は u1〜u3 のコマンドを打って書く。u6 は u4 の検査の直しの後に旧い名前を廃止した語へ載せる（先に載せると、手順書の旧い名前を検査が断る。設計書の「文脈と制約」）。u1 は 400 行の目安を超える。スキーマと読み込みだけでは計画を作れず、受け入れ条件を 1 つも単独で満たせないためである。u6 は約 100 ファイルの置き換えで、1 ファイルあたりの差分が数行なので、読み切れる大きさと見込んだ。

## リファクタリングの時機

| 時機 | 対象 | 理由 |
| --- | --- | --- |
| 実装の前（プレリファクタリング） | しない | 測った値（2026-11-29）: いちばん多く触る `plugins/ndf/src/ndf/progress/plan/__init__.py` が 514 行。10 タスクのうち同じファイルを触るタスクは 5 つ（Task 2・3・5・6・7）。縛るテストは `test_plan.py` に 30、`test_lane.py` に 22 ある。読み込みの関数を別のモジュールへ分けると、設計書の「設計の結果」に無いファイルが増えるので、この変更では分けない |
| 実装の中 | 各タスクで行う | `tdd-cycle` のリファクタリングのステップ |
| スプリントの終わり（cross-refactoring） | `plan/__init__.py` の大きさ（実装の後に 750 行前後の見込み）と、計画のファイルを読む関数の置き場。`resolve_after` と `rules._target` の `<レーン>/<行>` の分け方の重なり | 複数の単位（u1・u2・u3）が同じファイルを触り、同じ形の値の分け方が 2 か所にできる |

## リスクと対処

| リスク | 対処 |
| --- | --- |
| 生成物と、閉じた結果のスキーマを直し忘れる。CLI の引数を変えると、`ndf check --write-spec` が `plugins/ndf/contracts/schemas/io/lanes.args.schema.json` と `plugins/ndf/docs/contracts/commands.md` を作り直す。レーンの項目に `goal` を足すと、`items` の要素を閉じている `plugins/ndf/contracts/schemas/io/lanes.result.schema.json` に通らない（どれも設計書の「設計の結果」に足した） | Task 3・5・6・7 で `parser` を直したら `ndf check --write-spec` を打ち、生成物を同じコミットに入れる（手で直さない）。Task 3 で `lanes.result.schema.json` に `goal` を足し、`status` の結果がスキーマに通ることをテストで確かめる。テストは今の置き場（`tests/checks/test_words.py`・`tests/domains/records/test_glossary.py`、共通部品は `tests/support/plan_decls.py`）に置く |
| 名前の置き換えが約 100 ファイルに及び、同じファイルを触る別のブランチと衝突する | u6 を最後に置き、マージの前にベースを取り込む。衝突した箇所は同じ置き換えを当て直す（設計書の「影響と危険」） |
| `create_plan`・`add_lane` の引数を足すと、今のテスト（`test_lane_machine.py`・`test_plan_wait.py` など）が呼ぶ形と食い違う | 足す引数はどれも省ける形（既定値 `None`）にし、今の呼び出しを変えない。Task 1 の退行テストと全体のテストで確かめる |
| `lane add --replace` の書く順を誤ると、断ったときに元の行が中止のまま残る | 詳細設計書の手順 a〜g の順で書き、設計書の「テスト設計」の、断った後に元の行が未着手のまま残る場合をすべてテストにする |

## 切り戻し手順

- 事象の欄を足すだけで、表のバージョンと列は変えない。そのため、Pull Request を revert すれば前の版に戻る。この版で作った計画は、前の版が欄を読み飛ばして読む（設計書の「影響と危険」の「古い版の実行側」）

## 完了の定義

- [ ] 受け入れ条件 1〜3 をすべて満たし、条件ごとに検証手段と結果が対応している（1 は設計書の「名前の確かめ方」、2 と 3 は設計書の「テスト設計」の行のテスト）
- [ ] `standard` の検証の段階（`quality-gates`）を通る。全体のテスト・`ndf check`・`ndf records glossary render --check`・`ndf records glossary meanings` が通る
- [ ] 実装が詳細設計書から外れた箇所を、完了判定の設計との突き合わせで並べてある
