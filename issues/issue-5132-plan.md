# #5132: 承認と判断の質問を、読み手役の確認の記録が無くても止めずに利用者へ届ける（実装計画）

受け入れ条件のハッシュ値: #5132=8b1d474c500a

## 関連リンク
- 要求仕様: [issue-5132-requirements.md](./issue-5132-requirements.md)（元の課題は https://github.com/devbasex/ai-plugins/issues/5132 ）。受け入れ条件は番号で指す
- 設計書: [issue-5132-design.md](./issue-5132-design.md)、詳細設計書: [issue-5132-design-detail.md](./issue-5132-design-detail.md)
- モード: `standard`。公開インタフェースが変わる機能追加で、課題が 2 つあるため、実装計画を省く条件に当たらない

## 修正対象

詳細設計書の「地図」と、設計書の「`reading-check` の当たりの判定」の表の「直す」の行から引き写した。関数の仕様は詳細設計書の該当する節にある。

| ファイル | 変える中身 |
| --- | --- |
| `plugins/ndf/contracts/hooks/guards.json` | `reading-check` の項目を消し、`ask-forward` の `params` に区分の接頭辞（`gate_prefix`・`ask_prefix`）を持たせる。`ask-forward` の要約を直す |
| `plugins/ndf/contracts/hooks/runtimes.json` | `reading-check` の行を消す |
| `plugins/ndf/contracts/limits/hook.git-rev-parse.json` | 削除（読み手が無くなる） |
| `plugins/ndf/src/ndf/domains/hooks/guards/reading_check.py` | 削除 |
| `plugins/ndf/src/ndf/domains/hooks/guards/ask.py` | `kind_of` を新設し、`_lane_denial`・`_category`・`_to_organizer`・`_write_relay` を変える。`_question_extra` を消す |
| `plugins/ndf/src/ndf/progress/plan/__init__.py` | 質問の項目の一覧から `reading` を外し、`gate_question` の説明の文を直す |
| `plugins/ndf/tests/domains/hooks/test_reading_check.py` | 削除 |
| `plugins/ndf/tests/domains/hooks/test_ask_forward_lane.py` | 記録を作らずに区分つきの質問を出す形へ書き直す |
| `plugins/ndf/tests/domains/hooks/test_budget.py`・`test_guards.py`・`test_env_key_guards.py` | `reading-check` の期待値とコメントを消す |
| `plugins/ndf/tests/core/test_places.py` | `reading_check._tracked` を呼ぶ 1 行と import を消す |
| `scripts/pytest-shard-seconds.json` | 消すテストのファイルの行を消す |
| `plugins/ndf/skills/development-workflow/references/asking.md`・`approval-request.md`・`approval-answer.md`、`plugins/ndf/skills/launch-config/SKILL.md` | hook が質問を止める前提の文を、止めない振る舞いと設計書の決定 4 の表に合わせて直す |
| `docs/ndf-plugin-reference.md`、`docs/specifications/ndf-writing-criteria-and-reading-check.md`・`ndf-reading-check-before-approval-gate.md`・`ndf-relay-pending-question-guard.md`・`ndf-parallel-unattended-progress.md`・`README.md` | guard の説明を、外した事実と理由に置き換える |

## タスク分解

機能単位で分ける。変更の種類は機能追加なので、最初のタスクで今の振る舞いのうち変えないものを退行テストで縛る。

### Task 1: 変えない振る舞いを退行テストで縛る
- **対象ファイル:** `plugins/ndf/tests/domains/hooks/test_ask_forward_lane.py`、`plugins/ndf/tests/progress/test_plan_answer.py`
- **変更内容:** 次の振る舞いを既存のテストで縛れているか確かめ、足りなければ足す
  - レーンの区分なしの質問が拒否される
  - レーンの外の区分なしの質問が通る
  - `ndf-gate:` の質問への回答が承認ゲートの回答として記録され、`ndf-ask:` は記録されない
- **満たす受け入れ条件:** 9・10・11
- **進め方:** 今のコードで通るテストを先に置き、Task 2 の後も通り続けることで退行を見る

### Task 2: guard `reading-check` を外し、区分の見分けを `ask-forward` へ移す
- **対象ファイル:** `plugins/ndf/contracts/hooks/guards.json`、`plugins/ndf/contracts/hooks/runtimes.json`、`plugins/ndf/contracts/limits/hook.git-rev-parse.json`、`plugins/ndf/src/ndf/domains/hooks/guards/reading_check.py`、`plugins/ndf/src/ndf/domains/hooks/guards/ask.py`、`plugins/ndf/src/ndf/progress/plan/__init__.py`、`plugins/ndf/tests/domains/hooks/test_reading_check.py`、`plugins/ndf/tests/domains/hooks/test_ask_forward_lane.py`、`plugins/ndf/tests/domains/hooks/test_budget.py`、`plugins/ndf/tests/domains/hooks/test_guards.py`、`plugins/ndf/tests/domains/hooks/test_env_key_guards.py`、`plugins/ndf/tests/core/test_places.py`、`scripts/pytest-shard-seconds.json`
- **変更内容:** 詳細設計書の「guard の表と Codex の一覧」「`ask.py`」「回答の記録」「消すテストと計測の表」のとおり。区分つきの質問は記録を調べずに通し、レーンでも拒否も数えもしない。質問のファイルに `reading` を書かない
- **満たす受け入れ条件:** 1・2・3・4・5・6・7・8・11
- **進め方:** 失敗するテスト（記録の無い区分つきの質問が通る・中継とオーガナイザーへ `reading` なしで書かれる・`denied.json` が無い・表に `reading-check` が無い・`kind_of` の境界値）→ 通す最小実装 → 整理

### Task 3: 手順書と確定仕様を、止めない振る舞いに合わせる
- **対象ファイル:** `plugins/ndf/skills/development-workflow/references/asking.md`、`plugins/ndf/skills/development-workflow/references/approval-request.md`、`plugins/ndf/skills/development-workflow/references/approval-answer.md`、`plugins/ndf/skills/launch-config/SKILL.md`、`docs/ndf-plugin-reference.md`、`docs/specifications/ndf-writing-criteria-and-reading-check.md`、`docs/specifications/ndf-reading-check-before-approval-gate.md`、`docs/specifications/ndf-relay-pending-question-guard.md`、`docs/specifications/ndf-parallel-unattended-progress.md`、`docs/specifications/README.md`
- **変更内容:** 設計書の「`reading-check` の当たりの判定」の表で「直す」とした行を 1 行ずつ読み、hook が質問を止める前提の文を直す。承認の質問の出し方は、設計書の決定 4 の場面ごとの表のとおりに書き直す。「残す」の行は触らない
- **満たす受け入れ条件:** 12
- **進め方:** テスト駆動を適用しない（文書の変更で、`.md` の文言を照合するテストは書かない決まりのため）。当たりの判定の表と突き合わせ、レビューで読んで確かめる

## レビューの単位
（`ndf plan units render` が単位のファイルから表を作る。手で書かない）

| 単位 | 含むタスク | 満たす受け入れ条件 | 見込みの差分の行数 | 実行順 | 先に要る単位 | マージの順 | 実際の行数 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 読み手役の guard を外す | Task 1・2・3 | 5132:1・5132:2・5132:3・5132:4・5132:5・5132:6・5132:7・5132:8・5132:9・5132:10・5132:11・5132:12 | 870 | 1 | 無し | 1 |  |

## 並列と直列
（同じく `render` が作る）

| 実行順 | この実行順の単位 | 並列に流れる単位（依存が無く、触るファイルが重ならない） | 直列に残す依存と理由 |
| --- | --- | --- | --- |
| 1 | 読み手役の guard を外す | 読み手役の guard を外す: 工程の PR の見分け（#5133）、設定の版の読み取り（#5133）、キューの検査（#5133）、ndf ci merge の承認の省略（#5133） | 無し |

## リファクタリングの時機

| 時機 | 対象 | 理由 |
| --- | --- | --- |
| 実装の前（プレリファクタリング） | しない | 触るコードは `ask.py` が 204 行、`progress/plan/__init__.py` が 906 行（項目の一覧の 1 語と docstring だけを直す）で、大きなファイルへの集中は無い。同じファイルを触るタスクの割合は、`test_ask_forward_lane.py` がタスク 3 のうち 2。覆うテストは `test_ask_forward_lane.py` が 14 件ある |
| 実装の中 | 各タスクで行う | `tdd-cycle` のリファクタリングのステップ |
| スプリントの終わり（cross-refactoring） | しない | 単位が 1 つで、単位をまたぐ重複は無い。#5133 の単位と同じ `guards.json` を触るが、別の項目（`ask-forward` と `merge-production`）で、同じ形の処理は無い |

## リスクと対処

| リスク | 対処 |
| --- | --- |
| 単位の見込みの行数が目安の 400 行を超える | 半分以上（約 480 行）は `reading_check.py` と `test_reading_check.py` を丸ごと消す差分で、読む量は行数より少ない。受け入れ条件がすべて同じ guard を外す変更にかかるため、1 つの単位のままにする |
| `gate_question` が接頭辞を引けなくなり、承認ゲートの回答が記録されない | Task 1 で受け入れ条件 11 を縛り、Task 2 の後も通し続ける |
| `ask.py` が `reading_check` の定数を参照したまま残り、拒否の理由に空の語が出る | `reading_check.py` を消すので、参照が残れば import の時点で落ちる。Task 2 で `kind_of` と定数を移す |
| #5133 の単位も `guards.json` を触る | #5133 の「hook の案内」の単位が、この単位の後に流れるよう依存を書いた |

## 切り戻し手順
- 単位の Pull Request を `revert` すれば戻せる。データ移行は無い。質問のファイルの `reading` の項目は読む側が無いので、戻しても形の不一致は起きない

## 完了の定義
- [ ] 受け入れ条件 1〜12 をすべて満たし、条件ごとに検証手段と結果が対応している
- [ ] CI の pytest-ndf ジョブで、Task 1・2 が変更したテストファイルをすべて実行し、チェック名と結論を記録する。`.ndf/project.json` の `test.ci.only: true` に従い、ローカルでは全体の suite を打たない。対象は `test_ask_forward_lane.py`・`test_plan_answer.py`・`test_budget.py`・`test_guards.py`・`test_env_key_guards.py`・`test_places.py`
- [ ] リポジトリの根で `bash scripts/check-lint.sh` が通る
- [ ] 受け入れ条件 12 は、設計書の当たりの判定の表の「直す」の行を、レビューで読んで確かめた
