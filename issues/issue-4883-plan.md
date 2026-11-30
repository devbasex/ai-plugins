# #4883: 文書のリンクの追跡と修正をやめる

受け入れ条件のハッシュ値: #4883=4739b27effbc

## 関連リンク

- 要求仕様: [issue-4883-requirements.md](./issue-4883-requirements.md)。受け入れ条件は番号で指す
- 設計書: [issue-4883-design.md](./issue-4883-design.md)、詳細設計書: [issue-4883-design-detail.md](./issue-4883-design-detail.md)
- モード: `standard`（このリポジトリの CI と必須のチェック、製品の 5 つの Skill の手順を変える）

## 修正対象

関数ごとの仕様は詳細設計書の「地図」と各構成要素のセクションが持つ。

| ファイル | 変える中身 |
| --- | --- |
| `scripts/check-plugin-links.py`・`scripts/tests/test_check_plugin_links.py` | 新設 |
| `scripts/check-plugin-refs.py`・`scripts/tests/test_check_plugin_refs.py` | `.md` の中の参照を判定しない |
| `scripts/tests/test_check_markdown_links.py`・`scripts/pytest-shard-seconds.json` | テストと所要時間の行を削る |
| `plugins/ndf/skills/` の 5 つの Skill の 8 ファイル | リンクを追跡して直す手順と完了の条件を削る |
| `docs/specifications/` の 22 ファイル | 検査と付け替えの記述を直す |
| `scripts/validate-runtime-plugins.sh`・`scripts/tests/test_validate_wiring.py` | 残す 2 つの検査を打つ |
| `.github/workflows/runtime-plugin-validate.yml`・`.ndf/project.json`・`scripts/tests/test_check_required_checks.py` | ジョブ `markdown-link-check` を外す |
| `scripts/ci-heavy-skip.py`・`scripts/check-skill-repo-assumptions.py` | 説明と、このリポジトリだけの語を合わせる |
| `scripts/check-markdown-links.py`・`scripts/lib/md.py`・`plugins/ndf/skills/AUTHORING.md` | スクリプトと、使わなくなる読み取りを削る |
| `AGENTS.md`・`CONTRIBUTING.md`・`.github/pull_request_template.md`・`issues/README.md` | 指示書と案内を直す |

## 実装の開始前の準備

この計画では、実装の工程を始める前に、スプリントブランチの `.ndf/project.json` へ `workflow.unit_required_checks` を足してコミットする。値は、その時点の `ci.required_checks` から `markdown-link-check` だけを除いた一覧である。このキーは、単位の PR が待つチェックを `ci.required_checks` と別に宣言する。

- **理由**: 単位の PR が待つチェックの一覧は、実装の開始時に固定される（`ndf` 11.0.60）。この宣言が無いと `ci.required_checks` が読まれ、ジョブを消す単位の PR は、結果の来ない `markdown-link-check` を待って止まる
- **確かめ方**: 実装の開始時の出力で、待つチェックに `markdown-link-check` が無く、読んだキーが `workflow.unit_required_checks` であることを見る
- **後始末**: このキーはこのスプリントだけのものなので、Task 6 で削る。一覧は開始時に固定されているので、削っても流れている実装には影響しない
- 採らなかった案: 止まった単位の PR を手でマージして実装の工程を打ち直す。来ないチェックを待つ時間と、手の操作が増える

## タスク分解

テストの範囲は `uv run --frozen --project . --all-extras pytest scripts/tests -q -n 4` である。

### Task 1: 配る Skill の外向きリンクの検査を新しく置く

- **対象ファイル:** `scripts/check-plugin-links.py`、`scripts/tests/test_check_plugin_links.py`
- **変更内容:** 詳細設計書の「`scripts/check-plugin-links.py`」の関数の仕様と単体テストの観点のとおりに作る。呼び出しの切り替えは Task 6 で行う
- **満たす受け入れ条件:** 1、3
- **進め方:** 失敗するテスト → 通す最小実装 → 整理

### Task 2: check-plugin-refs の判定から .md を外す

- **対象ファイル:** `scripts/check-plugin-refs.py`、`scripts/tests/test_check_plugin_refs.py`
- **変更内容:** `check_current` の判定を `.md` でないファイルの参照に限り、モジュールの説明を合わせる
- **満たす受け入れ条件:** 1、5
- **進め方:** 失敗するテスト → 通す最小実装 → 整理

### Task 3: 旧い検査のテストを削る

- **対象ファイル:** `scripts/tests/test_check_markdown_links.py`、`scripts/pytest-shard-seconds.json`、`.ndf/project.json`
- **変更内容:** テストのファイルと、所要時間の表の行と、`docs.tested` のこのテストを指す項目を削る。詳細設計書は `docs.tested` の削除をジョブの削除と同じ単位に置くが、ここではテストの削除と一緒に行う。項目を残すと、無いテストを指す設定になるためである
- **満たす受け入れ条件:** 11
- **進め方:** テスト駆動は適用しない（削除だけで、新しい振る舞いが無い）。削った後に範囲のテストが通ることを確かめる

### Task 4: 製品の Skill の手順からリンクの追跡を削る

- **対象ファイル:** `plugins/ndf/skills/` の `plan-to-spec`・`quality-gates`・`tdd-cycle`・`ml-model-structure`・`development-workflow` の 8 ファイル
- **変更内容:** 設計書の「構成要素」の、製品の Skill の変更の表のとおりに直す。`AUTHORING.md` は Task 7 で直す
- **満たす受け入れ条件:** 7、8、9、10、15
- **進め方:** テスト駆動は適用しない（`.md` の文言を確かめるテストは書かない）。レビューと `ndf check` で確かめる

### Task 5: 確定仕様の記述を直す

- **対象ファイル:** `docs/specifications/` の 22 ファイル（設計書の「設計の結果」に挙げたもの）
- **変更内容:** 検査を打つ・CI が落とす・リンクを付け替えて保つという記述を直す。`doc-consistency-checks.md` は設計書の「設計の結果」の下の段落の形にする。直す箇所の引き方は詳細設計書の「指示書・案内・確定仕様」にある
- **満たす受け入れ条件:** 11
- **進め方:** テスト駆動は適用しない（文書だけの変更）。記法と行数の検査と、レビューで確かめる

### Task 6: 検査の呼び出しと CI の設定を切り替える

- **対象ファイル:** `scripts/validate-runtime-plugins.sh`、`scripts/tests/test_validate_wiring.py`、`.github/workflows/runtime-plugin-validate.yml`、`.ndf/project.json`、`scripts/tests/test_check_required_checks.py`、`scripts/ci-heavy-skip.py`、`scripts/check-skill-repo-assumptions.py`
- **変更内容:** `check-plugin-links.py` と `check-legacy-script-calls.py` を打つ形にする。ジョブ `markdown-link-check` を削る。`.ndf/project.json` の `test.suites`・`ci.required_checks` の同じ名前も削る。開始前に足した `workflow.unit_required_checks` も削る。テスト・説明・語の一覧を合わせる
- **満たす受け入れ条件:** 3、4、6、11、12
- **進め方:** 失敗するテスト（`test_validate_wiring.py`・`test_check_required_checks.py`） → 通す最小実装 → 整理

### Task 7: 旧い検査のスクリプトと使わなくなる読み取りを削る

- **対象ファイル:** `scripts/check-markdown-links.py`、`scripts/lib/md.py`、`plugins/ndf/skills/AUTHORING.md`
- **変更内容:** スクリプトを削り、`md.py` から詳細設計書の「`scripts/lib/md.py`」に挙げたものを削る。`AUTHORING.md` のスクリプトの例から消す名前を外す
- **満たす受け入れ条件:** 1、2、6、14
- **進め方:** テスト駆動は適用しない（振る舞いを足さない削除）。範囲のテスト、`bash scripts/validate-runtime-plugins.sh`、`claude plugin validate .` で確かめる。切れたリンクを足し、リンクされた `.md` を消した試しの変更に検査を打ち、リンクを理由に落ちないことも確かめる（コミットしない）

### Task 8: 指示書と案内を直す

- **対象ファイル:** `AGENTS.md`、`CONTRIBUTING.md`、`.github/pull_request_template.md`、`issues/README.md`
- **変更内容:** 詳細設計書の「指示書・案内・確定仕様」の表のとおりに直す
- **満たす受け入れ条件:** 11
- **進め方:** テスト駆動は適用しない（文書だけの変更）

## レビューの単位

| 単位 | 含むタスク | 満たす受け入れ条件 | 見込みの差分の行数 | 実行順 | 先に要る単位 | マージの順 | 実際の行数 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 新しい検査と判定の絞り込み | Task 1・2 | 4883:1・4883:3・4883:5 | 320 | 1 | 無し | 1 |  |
| 旧い検査のテストの削除 | Task 3 | 4883:11 | 873 | 2 | 新しい検査と判定の絞り込み（削るテストが確かめていた外向きリンクの観点を、先に新しいテストへ移す） | 2 |  |
| 手順と確定仕様 | Task 4・5 | 4883:7・4883:8・4883:9・4883:10・4883:11・4883:15 | 360 | 2 | 新しい検査と判定の絞り込み（確定仕様が新しい検査 check-plugin-links.py を指す） | 3 |  |
| 切り替えと旧い検査の削除 | Task 6・7・8 | 4883:1・4883:2・4883:3・4883:4・4883:6・4883:11・4883:12・4883:14 | 620 | 3 | 新しい検査と判定の絞り込み（呼び出しを新しい検査へ切り替える）、旧い検査のテストの削除（同じ .ndf/project.json を変え、テストを残したままスクリプトを消すとテストが落ちる） | 4 |  |

単位の外: #4883:13（マージ前、Pull Request）

行数の見込みのうち、旧い検査のテストを削る単位（約 870 行）と、切り替えの単位（約 620 行）は目安の 400 行を超える。大部分がファイルの削除で、上限の 1,000 行は超えない。

## 並列と直列

| 実行順 | この実行順の単位 | 並列に流れる単位（依存が無く、触るファイルが重ならない） | 直列に残す依存と理由 |
| --- | --- | --- | --- |
| 1 | 新しい検査と判定の絞り込み | 新しい検査と判定の絞り込み: 無し | 無し |
| 2 | 旧い検査のテストの削除、手順と確定仕様 | 旧い検査のテストの削除: 手順と確定仕様<br>手順と確定仕様: 旧い検査のテストの削除、切り替えと旧い検査の削除 | 新しい検査と判定の絞り込み → 旧い検査のテストの削除: 削るテストが確かめていた外向きリンクの観点を、先に新しいテストへ移す<br>新しい検査と判定の絞り込み → 手順と確定仕様: 確定仕様が新しい検査 check-plugin-links.py を指す |
| 3 | 切り替えと旧い検査の削除 | 切り替えと旧い検査の削除: 手順と確定仕様 | 新しい検査と判定の絞り込み → 切り替えと旧い検査の削除: 呼び出しを新しい検査へ切り替える<br>旧い検査のテストの削除 → 切り替えと旧い検査の削除: 同じ .ndf/project.json を変え、テストを残したままスクリプトを消すとテストが落ちる |

## リファクタリングの時機

| 時機 | 対象 | 理由 |
| --- | --- | --- |
| 実装の前（準備のリファクタリング） | しない | 中身を変える最も大きいコードは `check-plugin-refs.py`（668 行）で、触るのは 8 タスク中 1 タスク、テストは 33 件ある |
| 実装の中 | 各タスクで行う | `tdd-cycle` のリファクタリングのステップ |
| スプリントの終わり（cross-refactoring） | しない | 新しいコードは `check-plugin-links.py` の 1 本で、ほかは削除と設定・文書の変更である。単位をまたぐ重複は見えない |

## リスクと対処

| リスク | 対処 |
| --- | --- |
| 開始前の準備が漏れ、切り替えの単位の PR が、結果の来ない `markdown-link-check` を待って CI のステップで止まる | 次の 3 つをすべて確かめる。(1) 足りないチェックがこの 1 件だけで、ほかの必須のチェックが通っている。(2) cross-review が終わっている。(3) 未解決の指摘が 0 件である。単位の実行の保存先に、指摘が残ったことを示すファイル `unresolved` と `unresolved-delta` がどちらも無いことで見る。CI のステップは未解決の指摘の確かめより先にあるので、(2) だけでは分からない。確かめた後で単位の PR をスプリントブランチへマージし、実装の工程を打ち直す（マージ済みの単位は飛ばされる） |
| main の ruleset を切り替える前に、スプリントの PR が `required-checks-check` で落ちる | 設計書の「処理の流れ」の順で切り替え、手順をスプリントの PR の本文に書く |
| CHANGELOG の廃止（#4882）が指示書や `.ndf/project.json` を同時に変える | 後からマージする側が main を取り込んで直す |

## 切り戻し手順

- スプリントの PR のマージの前は、スプリントブランチを破棄すれば戻る。ruleset を外していた場合は `markdown-link-check` を戻す
- マージの後は、次の順で戻す。ruleset へ戻すのは revert の PR のマージの前である。revert の PR はジョブ `markdown-link-check` を復活させるので、ruleset にその名前が無いままだと、必須のチェック `required-checks-check` が「未登録」で落ちてマージできない
  1. revert の PR を出す
  2. マージの直前に、ruleset の必須のチェックへ `markdown-link-check` を戻す
  3. revert の PR の `required-checks-check` を打ち直し、通ることを確かめてマージする
  4. 手順 2 から 3 のマージまでの間は、ほかの PR の `required-checks-check` が「消えた必須」で落ちることがある。落ちた PR は、マージの後にブランチを main へ追従させる

## 完了の定義

- [ ] 受け入れ条件 1〜15 をすべて満たし、条件ごとに検証手段と結果が対応している
- [ ] 全体テスト、`bash scripts/validate-runtime-plugins.sh`、`claude plugin validate .`、CI の検査が通る
- [ ] マージの後に `python3 scripts/check-required-checks.py --repo devbasex/ai-plugins --branch main` が終了コード 0 で終わる
