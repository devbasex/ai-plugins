# #5133: 工程の外で作った PR を、本番へ自動で届くリポジトリでも承認待ちにせずマージする（実装計画）

受け入れ条件のハッシュ値: #5133=119c23db72ea

## 関連リンク
- 要求仕様: [issue-5133-requirements.md](./issue-5133-requirements.md)（元の課題は https://github.com/devbasex/ai-plugins/issues/5133 ）。受け入れ条件は番号で指す（取り消し線の付いた条件は数えない）
- 設計書: [issue-5133-design.md](./issue-5133-design.md)、詳細設計書: [issue-5133-design-detail.md](./issue-5133-design-detail.md)
- モード: `standard`。公開インタフェースが変わる機能追加で、課題が 2 つあるため、実装計画を省く条件に当たらない

## 修正対象

詳細設計書の「地図」と、設計書の「設計の結果」の触るファイルから引き写した。関数の仕様は詳細設計書の該当する節にある。

| ファイル | 変える中身 |
| --- | --- |
| `plugins/ndf/src/ndf/domains/release/process_pulls.py`（新設） | head のブランチ名と設定の版の並びから、工程の PR かを 3 値（`PROCESS`・`OUTSIDE`・`UNDECIDED`）で返す（`classify`・`judge`・`section_of`・`prefixes`） |
| `plugins/ndf/src/ndf/domains/release/names_decide.py` | 書式との形だけの照合 `fits_branch_form` を足し、`_pattern` が `{version}` の形を受けられるようにする |
| `plugins/ndf/src/ndf/domains/worktree/merged_decide.py` | `SPRINT_PREFIX` を進行の表から読む |
| `plugins/ndf/src/ndf/core/production_merge.py` | `may_skip` を新設し、`needs_approval` に `outside` を足す |
| `plugins/ndf/src/ndf/adapters/github_pulls.py` | `Pull` に作成時刻を持たせ、複数のコミットの 1 ファイルを読む照会の文 `FILES_AT` を置く |
| `plugins/ndf/src/ndf/adapters/github.py` | `GitHub.files_at` で、複数のコミットの 1 ファイルの本文を 1 回の照会で読む |
| `plugins/ndf/src/ndf/core/release_config.py` | `effective_commits`・`config_versions` を新設し、マージ先のブランチの更新履歴から PR を開いてから有効だった設定の版を読む。`PullState` に作成時刻、`QueueGroup` にマージ先の設定の本文を持たせる |
| `plugins/ndf/src/ndf/ci_cli.py` | `ndf ci merge` で見分けを呼び、工程の外なら承認を求めない。引数 `--pr-head`・`--match-head-commit` を足す |
| `plugins/ndf/src/ndf/ci_plan.py` | `strict` の早送りで、承認を省くときは設定の blob が同じでも判定し直す |
| `plugins/ndf/src/ndf/core/merge_method.py` | 必須のチェックのジョブが、配るテンプレートと同じ形で、`merge_group` のときに `ndf ci queue-check --judge-unbound` を 1 つのコマンドとして必ず実行するかを返す（`unbound_checking`・`UNBOUND_FLAG`） |
| `plugins/ndf/src/ndf/adapters/github_merge.py` | `FileAt` にマージ先のブランチの先端のコミット ID（`tip`）を持たせ、送信の直前の確かめから `_Rejudge` へ渡す |
| `plugins/ndf/skills/release/assets/workflows/ndf-release-queue-check.yml`、`plugins/ndf/contracts/schemas/io/ci.args.schema.json` | キューの検査のテンプレートと引数の契約に `--judge-unbound` を足す |
| `plugins/ndf/src/ndf/ci_queue.py` | キューの検査で、承認との結び付けの無い項目も見分ける（`_unbound_refusal`） |
| `plugins/ndf/src/ndf/domains/hooks/strict.py` | 直の `gh pr merge` を止めるときに、マージ先と対象を付けた `ndf ci merge` を案内する（止める判定は変えない） |
| `plugins/ndf/contracts/domains/env.json` | 環境変数 `GH_HOST` の行（キー `gh-host`）を足す |
| `plugins/ndf/contracts/hooks/guards.json` | `merge-production` の要約に、止めるときに `ndf ci merge` を案内することを足す |
| テスト（`test_process_pulls.py`（新設）・`test_production_merge.py`・`test_github_pull.py`・`test_release_config.py`・`test_github_rules.py`・`test_ci_cli.py`・`test_ci_cli_queue_check.py`・`test_strict.py`） | 詳細設計書の各節の「単体テストの観点」を縛る |
| `plugins/ndf/skills/development-workflow/references/production-merge.md`・`SKILL.md`、`plugins/ndf/README.md`、`docs/specifications/ndf-production-merge-approval.md` | 工程の外の PR の扱いと、hook の案内を書く |

## タスク分解

機能単位で分ける。変更の種類は機能追加なので、最初のタスクで今の振る舞いのうち変えないものを退行テストで縛る。部品（見分け・承認の要否・GitHub から読む値）を先に作り、使う側（`ndf ci merge`・キューの検査・hook）を後に作る。

### Task 1: 変えない振る舞いを退行テストで縛る
- **対象ファイル:** `plugins/ndf/tests/domains/hooks/test_strict.py`、`plugins/ndf/tests/adapters/test_ci_cli.py`
- **変更内容:** 次の振る舞いを既存のテストで縛れているか確かめ、足りなければ足す。要求仕様の「前提の確認」のテストを起点にする
  - 自動で届く設定で、hook が直の `gh pr merge` を止める
  - 手動だけの設定で止めない
  - 証跡のマーカーを含むコメントを止める
  - `ndf ci merge` が `sprint/` の PR を、証跡なしなら `--production-gate` の形で終える
- **満たす受け入れ条件:** 2・5・6・7
- **進め方:** 今のコードで通るテストを先に置き、以後のタスクの後も通り続けることで退行を見る

### Task 2: 工程の PR の見分けを作る
- **対象ファイル:** `plugins/ndf/src/ndf/domains/release/process_pulls.py`、`plugins/ndf/src/ndf/domains/release/names_decide.py`、`plugins/ndf/src/ndf/domains/worktree/merged_decide.py`、`plugins/ndf/tests/domains/release/test_process_pulls.py`
- **変更内容:** 詳細設計書の「工程の PR の見分け」のとおり。`classify` は設定の版のどれかで head が工程の名前に合えば `PROCESS` を返す。合う版が無く、読めない版が 1 つでもあれば `UNDECIDED` を返す（合わない版と読めない版が混ざるときも `OUTSIDE` にしない）。`judge` は今の設定で `PROCESS` なら履歴を読まない。実装の最初に、PR を作る Skill とスクリプトの head を一覧にする。接頭辞の表に合わない経路があれば表へ足す（設計書の「未確認のまま残ること」の 1 行目）
- **満たす受け入れ条件:** 3・4・5
- **進め方:** 失敗するテスト（詳細設計書の `classify`・`judge`・`fits_branch_form` の単体テストの観点。合わない版と読めない版が混ざる並びで `UNDECIDED` になることを含む）→ 通す最小実装 → 整理

### Task 3: 承認を省ける判定の値を決める
- **対象ファイル:** `plugins/ndf/src/ndf/core/production_merge.py`、`plugins/ndf/tests/core/test_production_merge.py`
- **変更内容:** `may_skip`（`automatic`・`unset` だけ真）を足し、`needs_approval(v, outside)` が `outside` かつ `may_skip(v)` のときだけ偽を返す。`unknown` は `outside` によらず承認を求める
- **満たす受け入れ条件:** 3・4
- **進め方:** 失敗するテスト（判定の値ごとの `needs_approval` の表）→ 通す最小実装 → 整理

### Task 4: PR を開いてからの設定の版を GitHub から読む
- **対象ファイル:** `plugins/ndf/src/ndf/adapters/github_pulls.py`、`plugins/ndf/src/ndf/adapters/github.py`、`plugins/ndf/src/ndf/adapters/github_merge.py`、`plugins/ndf/src/ndf/core/release_config.py`、`plugins/ndf/tests/adapters/test_github_pull.py`、`plugins/ndf/tests/core/test_release_config.py`
- **変更内容:** 詳細設計書の「GitHub から読む値」のとおり。設定の版は、コミットの作成時刻ではなく、マージ先のブランチの更新履歴（Activity API。既存の `GitHub.branch_activity`）から、PR を開いた時点とそれ以後にブランチが指したコミットを特定して読む。履歴が判定に使ったマージ先のコミット（`FileAt` に足す `tip`）までつながることも確かめる。実装の最初に、`gh api` で Activity API の `timestamp`・`before`・`after` と、GraphQL の `object(oid:)` の `file(path:)` の返りを 1 回打って確かめる（AGENTS.md の「外部コマンドを書く前に実行して確かめる」）。有効だった版を特定できない・読めないときは `config_versions` が None を返し、見分けは `UNDECIDED` に倒れる
- **満たす受け入れ条件:** 3・4
- **進め方:** 失敗するテスト（GitHub の応答を差し替え、作成時と作成後のコミットの並び・設定を変えたコミットが PR より前に作られ、PR を開いた後に fast-forward で入った履歴で旧設定を含むこと・履歴の抜けと遡れない一覧の None・空の応答の None・判定に使ったコミットが履歴に無いときの None・作成時刻が空のときの None・`versions_since` の差分だけの読み取りと、前回の項目の ID まで遡れないときの全件の読み直し・先端が A → B → A と動いても途中の B の版を読むこと）→ 通す最小実装 → 整理

### Task 5: `ndf ci merge` で工程の外の PR の承認を省く
- **対象ファイル:** `plugins/ndf/src/ndf/ci_cli.py`、`plugins/ndf/src/ndf/ci_plan.py`、`plugins/ndf/src/ndf/core/merge_method.py`、`plugins/ndf/tests/adapters/test_ci_cli.py`、`plugins/ndf/tests/adapters/test_github_rules.py`
- **変更内容:** 詳細設計書の「`ndf ci merge`」のとおり。初めの判定と判定し直し（`_Rejudge`）の両方で見分けを呼び、merge queue ではキューの検査で見分け直せる構成のときだけ承認を省く。見分け直せる構成には、必須のチェックのジョブが配るテンプレートと同じ形で、`merge_group` のときに `ndf ci queue-check --judge-unbound` を 1 つのコマンドとして必ず実行することを含める（`unbound_checking`）。形を確かめられない workflow では承認を求める。`_outside` の戻り値は展開し、承認の要否には第 1 要素だけを使う。送信の直前は、規則の一覧を読み直し、固定の workflow の本文は SHA が同じなら使い回す。承認を省くときは、送信の直前に設定の blob が同じでも判定し直し、マージ方式と必須のチェックの構成も読み直す。送信の直前の履歴は、初めの判定で読んだ最も新しい更新の項目（Activity API の `id`）より後の差分だけを読む（`versions_since`）。`--match-head-commit` は初めの照合だけに使い、送信の期待 SHA は初めに読んだ完全な SHA にする。`--match-head-commit` だけが合わないときはマージキューの登録を外さない。引数 `--pr-head`・`--match-head-commit` を足す。実装で、`merge_base_branch` の版上げの PR の head が `branches.base` かリリースブランチかを確かめる。確かめた結果に見分けの表を合わせる（設計書の「未確認のまま残ること」の 2 行目）
- **満たす受け入れ条件:** 1・3・4・5
- **進め方:** 失敗するテスト（`fix/typo` の PR を証跡なしでマージへ進める・判定し直しで工程の PR に変われば止まる・設定が変わって元へ戻り blob が同じでも、通常のマージと早送りで判定し直す・待つ間に検査の無い merge queue へ変われば止まる・`--judge-unbound` の無い workflow、別のジョブにだけ引数がある workflow、検査の手順の `if` が `merge_group` で必ず実行される形でない workflow、`run` が 1 つのコマンドでない workflow では証跡を求める・再判定で工程の PR と分かれば `_outside` の戻り値がタプルでも止まる・`--pr-head` の 0 件と 2 件以上・`--match-head-commit` の不一致でキューから外さない・短い `--match-head-commit` でも送信は完全な SHA）→ 通す最小実装 → 整理

### Task 6: キューの検査で結び付けの無い項目を見分ける
- **対象ファイル:** `plugins/ndf/src/ndf/ci_queue.py`、`plugins/ndf/src/ndf/core/merge_method.py`（定数 `UNBOUND_FLAG`）、`plugins/ndf/skills/release/assets/workflows/ndf-release-queue-check.yml`、`plugins/ndf/contracts/schemas/io/ci.args.schema.json`、`plugins/ndf/tests/adapters/test_ci_cli_queue_check.py`
- **変更内容:** 詳細設計書の「キューの検査」のとおり。グループのマージ先の設定と PR を開いてからの版で見分け、工程の PR と決められない項目は失敗にする。履歴はグループのマージ先のコミット（`merge_group.base_sha`）までつながることを確かめる。`ndf ci queue-check` に引数 `--judge-unbound` を足し、配るテンプレートの呼び出しに付ける。実装の最初に、キューで 2 番目以降に並ぶ項目の `merge_group.base_sha` がマージ先のブランチのコミットかを `gh api` で確かめる
- **満たす受け入れ条件:** 4・5
- **進め方:** 失敗するテスト（承認を省いて足した後に書式が head に合う形へ変われば失敗・`sprint/` の項目は失敗・`manual` は通す・履歴に `merge_group.base_sha` が無ければ失敗・`--judge-unbound` を受ける）→ 通す最小実装 → 整理

### Task 7: hook が止めるときに、対象を付けた `ndf ci merge` を案内する
- **対象ファイル:** `plugins/ndf/src/ndf/domains/hooks/strict.py`、`plugins/ndf/contracts/domains/env.json`、`plugins/ndf/contracts/hooks/guards.json`、`plugins/ndf/tests/domains/hooks/test_strict.py`
- **変更内容:** 詳細設計書の「hook の案内」のとおり。止める判定は変えず、止める理由を `_guide` の案内（`ndf ci merge --repo <マージ先> --pr <番号>` か `--pr-head <ブランチ名>`。元のマージの方式は `--method` に引き継ぐ。自動マージの解除（`--disable-auto`）など `ndf ci merge` で表せない指定があるときと、同じ操作だと確かめられないときはコマンドを示さない）にする。git は起動しない
- **満たす受け入れ条件:** 1・2・3・6・7
- **進め方:** 失敗するテスト（番号・ブランチ名・対象を省いた呼び出しの案内・別ホストと `$SHA` ではコマンドを示さない・detached では対象を求める）→ 通す最小実装 → 整理

### Task 8: 手順書と確定仕様に、工程の外の PR の扱いを書く
- **対象ファイル:** `plugins/ndf/skills/development-workflow/references/production-merge.md`、`plugins/ndf/skills/development-workflow/SKILL.md`、`plugins/ndf/README.md`、`docs/specifications/ndf-production-merge-approval.md`
- **変更内容:** `ndf ci merge` が工程の外の PR の承認を省くこと、省かない例外、hook の案内に従って打ち直す手順を書く
- **満たす受け入れ条件:** 1・4
- **進め方:** テスト駆動を適用しない（文書の変更で、`.md` の文言を照合するテストは書かない決まりのため）。Task 5・7 の振る舞いと読み比べ、レビューで確かめる

## レビューの単位
（`ndf plan units render` が単位のファイルから表を作る。手で書かない）

単位の外: #5133:8（マージ前、設計）

| 単位 | 含むタスク | 満たす受け入れ条件 | 見込みの差分の行数 | 実行順 | 先に要る単位 | マージの順 | 実際の行数 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 工程の PR の見分け | Task 1・2・3 | 5133:2・5133:3・5133:4・5133:5・5133:6・5133:7 | 440 | 1 | 無し | 2 |  |
| 設定の版の読み取り | Task 4 | 5133:3・5133:4 | 260 | 1 | 無し | 3 |  |
| キューの検査 | Task 6 | 5133:4・5133:5 | 200 | 2 | 工程の PR の見分け（キューの検査が process_pulls.judge と needs_approval を使う）、設定の版の読み取り（キューの検査が config_versions と QueueGroup の base_text を読む） | 4 |  |
| ndf ci merge の承認の省略 | Task 5 | 5133:1・5133:3・5133:4・5133:5 | 460 | 3 | 工程の PR の見分け（承認の判定が process_pulls.judge と needs_approval の outside を使い、test_ci_cli.py を同じく触る）、設定の版の読み取り（_outside が config_versions と Pull の作成時刻を読む）、キューの検査（承認を省いて merge queue へ足すのは、キューの検査が結び付けの無い項目を見分け直せるようになってから） | 5 |  |
| hook の案内 | Task 7 | 5133:1・5133:2・5133:3・5133:6・5133:7 | 430 | 4 | ndf ci merge の承認の省略（案内する --pr-head と --match-head-commit が ndf ci merge にそろってから案内する）、工程の PR の見分け（test_strict.py を同じく触る）、読み手役の guard を外す（#5132。guards.json を同じく触る） | 6 |  |
| 手順書と確定仕様 | Task 8 | 5133:1・5133:4 | 150 | 5 | ndf ci merge の承認の省略（手順書が ndf ci merge の承認を省く振る舞いと引数を書く）、hook の案内（手順書が hook の案内に従って打ち直す手順を書く） | 7 |  |

## 並列と直列
（同じく `render` が作る）

| 実行順 | この実行順の単位 | 並列に流れる単位（依存が無く、触るファイルが重ならない） | 直列に残す依存と理由 |
| --- | --- | --- | --- |
| 1 | 工程の PR の見分け、設定の版の読み取り | 工程の PR の見分け: 読み手役の guard を外す（#5132）、設定の版の読み取り<br>設定の版の読み取り: 読み手役の guard を外す（#5132）、工程の PR の見分け | 無し |
| 2 | キューの検査 | キューの検査: 読み手役の guard を外す（#5132） | 工程の PR の見分け → キューの検査: キューの検査が process_pulls.judge と needs_approval を使う<br>設定の版の読み取り → キューの検査: キューの検査が config_versions と QueueGroup の base_text を読む |
| 3 | ndf ci merge の承認の省略 | ndf ci merge の承認の省略: 読み手役の guard を外す（#5132） | 工程の PR の見分け → ndf ci merge の承認の省略: 承認の判定が process_pulls.judge と needs_approval の outside を使い、test_ci_cli.py を同じく触る<br>設定の版の読み取り → ndf ci merge の承認の省略: _outside が config_versions と Pull の作成時刻を読む<br>キューの検査 → ndf ci merge の承認の省略: 承認を省いて merge queue へ足すのは、キューの検査が結び付けの無い項目を見分け直せるようになってから |
| 4 | hook の案内 | hook の案内: 無し | ndf ci merge の承認の省略 → hook の案内: 案内する --pr-head と --match-head-commit が ndf ci merge にそろってから案内する<br>工程の PR の見分け → hook の案内: test_strict.py を同じく触る<br>読み手役の guard を外す（#5132） → hook の案内: guards.json を同じく触る |
| 5 | 手順書と確定仕様 | 手順書と確定仕様: 無し | ndf ci merge の承認の省略 → 手順書と確定仕様: 手順書が ndf ci merge の承認を省く振る舞いと引数を書く<br>hook の案内 → 手順書と確定仕様: 手順書が hook の案内に従って打ち直す手順を書く |

## リファクタリングの時機

| 時機 | 対象 | 理由 |
| --- | --- | --- |
| 実装の前（プレリファクタリング） | しない | 触るファイルの行数は `ci_cli.py` が 995、`github.py` が 990、`strict.py` が 589 で大きいが、`ci_cli.py` を触るのはタスク 8 のうち 1 つ（Task 5）、`github.py` はメソッド 1 つを足すだけで、`strict.py` を触るのは Task 1（テストだけ）と Task 7 の 2 つである。見分けの処理は新設の `process_pulls.py` に置くので、大きなファイルへ積む量は少ない。覆うテストは `test_ci_cli.py` が 28 件、`test_strict.py` が 28 件ある |
| 実装の中 | 各タスクで行う | `tdd-cycle` のリファクタリングのステップ |
| スプリントの終わり（cross-refactoring） | `ci_cli.py` の `_outside` と `ci_queue.py` の `_unbound_refusal` が持つ「見分けと版の読み取りの呼び方」、`strict.py` の `host_of_url` と `adapters/git_parse.py` の `slug_of_url` の URL の読み方 | 別の単位（`ndf ci merge` とキューの検査）が同じ形で `process_pulls.judge` と `release_config.config_versions` を呼ぶ。hook は標準ライブラリだけで動くため、URL の読み方を `git_parse` と分けて持つ |

## リスクと対処

| リスク | 対処 |
| --- | --- |
| 差分の見込みが約 1,940 行で、1 単位の上限 1,000 行を超える | 依存の向きで 6 つの単位に分けた（部品 → 使う側 → 手順書）。どの単位も単独でテストが通る |
| 承認を省いてキューへ足す経路が、キューの検査より先に入り、検査で見分け直せない期間ができる | 「`ndf ci merge` の承認の省略」の単位を、「キューの検査」の単位の後に流す依存を書いた |
| Activity API の更新履歴と GraphQL の `object(oid:)` の `file(path:)` が想定どおりに返らない | Task 4 の最初に `gh api` で確かめる。読めない・PR を開いた時点まで遡れないときは承認を求める側へ倒れる |
| このリポジトリのキューの検査（`.github/workflows/ndf-release-queue-check.yml`。`ref: ndf--v11.2.0`）に `--judge-unbound` を先に足すと、従来版の NDF が知らない引数で失敗し、このリポジトリの merge queue が止まる | 引数を受ける版をリリースした後に、`ref` をその版のタグへ上げる変更と同じ PR で引数を足す。それまでは `ndf ci merge` が承認を省かない側へ倒れるだけで、止まらない |
| PR を作るほかの経路（リリースの組み立て・振り返り・cherry-pick）の head が接頭辞の表に合わず、工程の PR が工程の外として通る | Task 2 の最初に head を一覧にし、合わない経路を表へ足してから見分けを入れる |
| #5132 の単位も `guards.json` を触る | 「hook の案内」の単位を、#5132 の単位の後に流す依存を書いた |

## 切り戻し手順
- 単位ごとの Pull Request を `revert` すれば戻せる。データ移行は無い。後の単位から順に戻す（「`ndf ci merge` の承認の省略」を戻せば、承認を省く経路は無くなる）

## 完了の定義
- [ ] 受け入れ条件 1〜8 をすべて満たし、条件ごとに検証手段と結果が対応している
- [ ] CI の pytest-ndf ジョブで、Task 1〜7 が変更・追加したテストファイルをすべて実行し、チェック名と結論を記録する。`.ndf/project.json` の `test.ci.only: true` に従い、ローカルでは全体の suite を打たない。対象は `test_strict.py`・`test_ci_cli.py`・`test_process_pulls.py`・`test_production_merge.py`・`test_github_pull.py`・`test_release_config.py`・`test_ci_cli_queue_check.py`
- [ ] リポジトリの根で `bash scripts/check-lint.sh` が通る
- [ ] 受け入れ条件 8 は、設計書の「今の姿」の表と決定 4 をレビューで読んで確かめた
