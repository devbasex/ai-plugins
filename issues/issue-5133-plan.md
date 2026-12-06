# #5133: 工程の外で作った PR を、本番へ自動で届くリポジトリでも承認待ちにせずマージする（実装計画）

受け入れ条件のハッシュ値: #5133=80ab222a3bb1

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
| `plugins/ndf/src/ndf/core/production_merge.py` | `needs_approval` に `outside` を足し、`unknown` では承認を求めないようにする。`reaches_production` は値を変えずに自分の集合を持つ |
| `plugins/ndf/src/ndf/adapters/github_pulls.py` | `Pull` に作成時刻を持たせ、複数のコミットの 1 ファイルを読む照会の文 `FILES_AT` を置く |
| `plugins/ndf/src/ndf/adapters/github.py` | `GitHub.files_at` で、複数のコミットの 1 ファイルの本文を `github.graphql-batch` 件ごとに 1 回の照会で読む。`open_pulls_of_head` にフォークの PR も数える `forks` を足す。`merge` で、確かめの照会の前に `expect.before_verify` を呼び、返ったコミットの設定の本文を同じ照会に並べて読む |
| `plugins/ndf/src/ndf/core/release_config.py` | `effective_commits`・`config_versions`・`versions_since` を新設し、マージ先のブランチの更新履歴から PR を開いてから有効だった設定の版を読む |
| `plugins/ndf/src/ndf/ci_cli.py` | `ndf ci merge` で見分けを呼び、工程の PR と決まらなければ承認を求めない。`unknown` でも承認を求めない。引数 `--pr-head`・`--match-head-commit` を足す |
| `plugins/ndf/src/ndf/ci_plan.py` | `strict` の早送りで、承認を省くときは設定の blob が同じでも判定し直す。読み直しの照会（`read_pair_of`）の前に履歴の差分を読み、差分のコミットの設定の本文を同じ照会に並べる |
| `plugins/ndf/src/ndf/adapters/github_merge.py` | `FileAt` にマージ先のブランチの先端のコミット ID（`tip`）を持たせ、送信の直前の確かめから `_Rejudge` へ渡す。`MergeExpect` に `before_verify` を足し、確かめの照会の前に読んだ履歴の差分のコミットの設定の本文を、同じ照会に並べて読む |
| `plugins/ndf/src/ndf/domains/hooks/strict.py` | 直の `gh pr merge` を止めるのを `automatic` だけにし、マージ先の設定を読めないときは通す。止めるときに、マージ先と対象を付けた `ndf ci merge` を案内する |
| `plugins/ndf/contracts/domains/env.json` | 環境変数 `GH_HOST` の行（キー `gh-host`）を足す |
| `plugins/ndf/contracts/hooks/guards.json` | `merge-production` の要約に、止めるときに `ndf ci merge` を案内することを足す |
| テスト（`test_process_pulls.py`（新設）・`test_production_merge.py`・`test_github_pull.py`・`test_release_config.py`・`test_ci_cli.py`・`test_strict.py`） | 詳細設計書の各節の「単体テストの観点」を縛る |
| `plugins/ndf/skills/development-workflow/references/production-merge.md`・`SKILL.md`、`plugins/ndf/README.md`、`docs/specifications/ndf-production-merge-approval.md` | 工程の外の PR の扱いと、hook の案内を書く |

## タスク分解

機能単位で分ける。変更の種類は機能追加なので、最初のタスクで今の振る舞いのうち変えないものを退行テストで縛る。部品（見分け・承認の要否・GitHub から読む値）を先に作り、使う側（`ndf ci merge`・hook）を後に作る。

### Task 1: 変えない振る舞いを退行テストで縛る
- **対象ファイル:** `plugins/ndf/tests/domains/hooks/test_strict.py`、`plugins/ndf/tests/adapters/test_ci_cli.py`、`plugins/ndf/tests/adapters/test_ci_cli_queue_check.py`
- **変更内容:** 次の振る舞いを既存のテストで縛れているか確かめ、足りなければ足す。要求仕様の「前提の確認」のテストを起点にする
  - 自動で届く設定で、hook が直の `gh pr merge` を止める
  - 手動だけの設定で止めない
  - 証跡のマーカーを含むコメントを止める
  - `ndf ci merge` が `sprint/` の PR を、証跡なしなら `--production-gate` の形で終える
  - キューの検査（`ndf ci queue-check`）が、承認に結び付けずに入れた項目をこれまでどおり通す（このスプリントでは変えない。設計書の決定 3）
- **満たす受け入れ条件:** 2・5・6・7
- **進め方:** 今のコードで通るテストを先に置き、以後のタスクの後も通り続けることで退行を見る

### Task 2: 工程の PR の見分けを作る
- **対象ファイル:** `plugins/ndf/src/ndf/domains/release/process_pulls.py`、`plugins/ndf/src/ndf/domains/release/names_decide.py`、`plugins/ndf/src/ndf/domains/worktree/merged_decide.py`、`plugins/ndf/tests/domains/release/test_process_pulls.py`
- **変更内容:** 詳細設計書の「工程の PR の見分け」のとおり。`classify` は設定の版のどれかで head が工程の名前に合えば `PROCESS` を返す。合う版が無く、読めない版が 1 つでもあれば `UNDECIDED` を返す（合わない版と読めない版が混ざるときも `OUTSIDE` にしない）。`judge` は今の設定で `PROCESS` なら履歴を読まない。実装の最初に、PR を作る Skill とスクリプトの head を一覧にする。接頭辞の表に合わない経路があれば表へ足す（設計書の「未確認のまま残ること」の「工程が付ける head の一覧」）
- **満たす受け入れ条件:** 3・4・5
- **進め方:** 失敗するテスト（詳細設計書の `classify`・`judge`・`fits_branch_form` の単体テストの観点。合わない版と読めない版が混ざる並びで `UNDECIDED` になることを含む）→ 通す最小実装 → 整理

### Task 3: 承認を省ける判定の値を決める
- **対象ファイル:** `plugins/ndf/src/ndf/core/production_merge.py`、`plugins/ndf/tests/core/test_production_merge.py`
- **変更内容:** `needs_approval(v, outside)` が、`v` が `automatic`・`unset` で `outside` が偽のときだけ真を返すようにする。`unknown` は `outside` によらず承認を求めない（設計書の決定 5。これまでは求めていた）。`reaches_production` は `unknown` を含むこれまでの集合を自分で持ち、値を変えない
- **満たす受け入れ条件:** 3・4
- **進め方:** 失敗するテスト（判定の値ごとの `needs_approval` の表と、`reaches_production` が `unknown` で真のままであること）→ 通す最小実装 → 整理

### Task 4: PR を開いてからの設定の版を GitHub から読む
- **対象ファイル:** `plugins/ndf/src/ndf/adapters/github_pulls.py`、`plugins/ndf/src/ndf/adapters/github.py`、`plugins/ndf/src/ndf/adapters/github_merge.py`、`plugins/ndf/src/ndf/core/release_config.py`、`plugins/ndf/tests/adapters/test_github_pull.py`、`plugins/ndf/tests/core/test_release_config.py`
- **変更内容:** 詳細設計書の「GitHub から読む値」のとおり。設定の版は、コミットの作成時刻ではなく、マージ先のブランチの更新履歴（Activity API。既存の `GitHub.branch_activity`）から、PR を開いた時点とそれ以後にブランチが指したコミットを特定して読む。履歴が判定に使ったマージ先のコミット（`FileAt` に足す `tip`）までつながることも確かめる。実装の最初に、`gh api` で Activity API の `timestamp`・`before`・`after` と、GraphQL の `object(oid:)` の `file(path:)` の返りを 1 回打って確かめる（AGENTS.md の「外部コマンドを書く前に実行して確かめる」）。`config_versions` が None を返すのは、履歴や本文の照会そのものが失敗したときと、有効だった版を特定できないとき（履歴に抜けがある・PR を開いた時点まで遡れない・判定に使ったコミットが履歴に無い）だけである。履歴を取得でき、その中に読めない設定の版があるときは、None にせず、その版も含めた `Versions` を返す。ファイルが無いコミットの本文は None の要素になり、形が違う本文は文字列のまま入る。どちらも `process_pulls.section_of` が読めない版として扱う。呼び手（Task 5 の `_Held.versions`）はこの `Versions` を保持する。履歴全体を捨てると、送信の直前の差分の照会（`versions_since`）が省かれ、待つ間に足された設定で工程の PR と分かる場合も承認を確かめずにマージへ進むためである。`config_versions` を呼ぶのは、今の設定で head が工程の名前に合わないときだけである（今の設定で合えば、`process_pulls.judge` が履歴を読まずに `PROCESS` と決める。Task 2）。None のときと、読めない版のために `classify` が `UNDECIDED` を返すときは、どちらも承認を求めない（設計書の決定 5）。`versions_since` は、前回の確認位置か PR の作成時刻より前の項目の、先に当たった方まで 1 回だけ読み、取得したページを読み直さない。設定の本文は読まず、本文を読むコミットを返す（本文は送信の直前の確かめの照会に並べて読む）
- **満たす受け入れ条件:** 3・4
- **進め方:** 失敗するテスト（GitHub の応答を差し替え、作成時と作成後のコミットの並び・設定を変えたコミットが PR より前に作られ、PR を開いた後に fast-forward で入った履歴で旧設定を含むこと・履歴の抜けと遡れない一覧の None・ファイルが無い版か形が違う版を含む履歴では None にせず、その版も含めた `Versions` を返すこと・空の応答の None・判定に使ったコミットが履歴に無いときの None・作成時刻が空のときの None・`versions_since` の差分だけの読み取り・前回の項目が一覧から消えていても `branch_activity` を 2 回目に呼ばずに作成時刻まで遡った版を返すこと・抜けがあればその時点で None を返すこと・先端が A → B → A と動いても途中の B のコミットを返すこと・設定の本文を照会しないこと）→ 通す最小実装 → 整理

### Task 5: `ndf ci merge` で工程の外の PR の承認を省く
- **対象ファイル:** `plugins/ndf/src/ndf/ci_cli.py`、`plugins/ndf/src/ndf/ci_plan.py`、`plugins/ndf/src/ndf/adapters/github_merge.py`、`plugins/ndf/src/ndf/adapters/github.py`、`plugins/ndf/tests/adapters/test_ci_cli.py`
- **変更内容:** 詳細設計書の「`ndf ci merge`」のとおり。初めの判定で見分けを呼び、工程の PR と決まったときだけ証跡を求める。送信の直前の判定し直し（`_Rejudge`）で工程内外を見分け直すのは、初めの見分けで承認を省き、判定し直した値が `automatic` または `unset` の場合だけである。初めに証跡を確かめた PR は見分け直さず、これまでどおり証跡で決める。初めの判定が `unknown`・`manual`・`not_production` で証跡を探さなかった PR が承認の要る値へ変われば、見分け直さずに `TARGET_MOVED` で止まる。ほかの経路は詳細設計書の `_Rejudge.__call__` に従う。初めの判定と、送信の直前の見分け直しのどちらも、先に今の設定だけで head が工程の名前に合うかを調べ、合えば履歴を読めたかどうかによらず工程の PR とする（要求仕様の受け入れ条件 3 の例外 2）。履歴の読み取りの失敗を、今の設定での見分けより先に扱わない。初めの判定では、合えば履歴を読まずに証跡を求める。合わないときだけ履歴を読み、読めずに決められなければ承認を求めない。判定し直しでは、送信の直前の履歴は確かめの照会の前に `before_verify` が読んでいる。読み直した設定で合えば、その履歴を読めたかどうかによらず `TARGET_MOVED` で止まる（詳細設計書の `_Rejudge.__call__`）。`unknown` のときは承認を求めない（設計書の決定 5）。merge queue のマージ先でも、キューの検査の構成を読まずに承認を省いてキューへ足す（決定 3）。`_outside` の戻り値は展開し、承認の要否には第 1 要素だけを使う。承認を省くときは、送信の直前に設定の blob が同じでも判定し直す。送信の直前の履歴は、確かめの照会より前に、初めの判定で読んだ最も新しい更新の項目（Activity API の `id`）より後の差分だけを読み（`versions_since`・`_Rejudge.before_verify`）、差分のコミットの設定の本文は既存の確かめの照会に並べて読む（`MergeExpect.before_verify`）。確かめの照会の先端が読んだ履歴の最も新しい更新後のコミットと違えば `TARGET_MOVED` で止まる。確かめの照会はもう一度打たない。`--match-head-commit` は初めの照合だけに使い、送信の期待 SHA は初めに読んだ完全な SHA にする。`--match-head-commit` だけが合わないときはマージキューの登録を外さない。引数 `--pr-head`・`--match-head-commit` を足す。`--pr-head` はフォークの PR も候補に数え、同じリポジトリの PR が 1 件だけのときだけマージする。候補を 1 つに決められないときは `--repo <所有者>/<リポジトリ> --pr <番号>` の形で打ち直すよう案内する（`--pr` は URL を受けない）。`--pr-head` と `--reviewed` を組で使うときは、`--pr` と同じく選んだ PR の head と照らす（`_held_mismatch`）。規則の無い `strict` の早送りでは、`--method` が設定の `merge.commit` と違えば `refused` で止める（`ci_plan.method_check`）。証跡を確かめてから入れる工程の PR は、これまでどおり証跡があれば進め、キューの検査もこれまでどおり通す。実装で、`merge_base_branch` の版上げの PR の head が `branches.base` かリリースブランチかを確かめる。確かめた結果に見分けの表を合わせる（設計書の「未確認のまま残ること」の「ベースブランチから本番へ出す PR の head」）
- **満たす受け入れ条件:** 1・3・4・5
- **進め方:** 失敗するテスト（`fix/typo` の PR を証跡なしでマージへ進める・merge queue のマージ先でも構成によらず承認を省く・`unknown` のときに証跡なしで進める・履歴を読めないとき、今の設定で head が工程の名前に合わない PR は証跡なしで進める・今の設定で head が工程の名前に合う PR は、初めの判定で履歴の取得（`config_versions`）を呼ばず、証跡が無ければ `--production-gate` の形で終える（履歴の取得を失敗させる差し替えでも同じ結果になる）・初めに承認を省いた PR が判定し直しで工程の PR に変われば、証跡を探さずに `TARGET_MOVED` で止まる・初めの判定では工程の外で、送信の直前には読み直した設定で工程の PR に当たり、送信の直前の履歴の読み取りだけが失敗したときも `TARGET_MOVED` で止まる・初めの判定が `manual` で証跡を探さなかった PR は、待つ間に `automatic` へ変われば証跡を探さずに `TARGET_MOVED` で止まる・承認に結び付いたマージは、承認を省く経路でも取り消された回答で `approval_stale` で止まる・設定が変わって元へ戻り blob が同じでも、通常のマージと早送りで判定し直す・判定し直しの間に PR のマージ先が変われば `TARGET_MOVED` で止まる・再判定で工程の PR と分かれば `_outside` の戻り値がタプルでも止まる・`--pr-head` の 0 件と 2 件以上、同じリポジトリとフォークに同じ名前のブランチの PR があるとき・止まるときの案内が `--repo … --pr <番号>` の形であること・`--pr-head` と `--reviewed` の不一致で止まる・早送りで `--method` が `merge.commit` と違えば止まる・`--match-head-commit` の不一致でキューから外さない・短い `--match-head-commit` でも送信は完全な SHA）→ 通す最小実装 → 整理

### Task 6: hook が止めるのを `automatic` だけにし、止めるときに対象を付けた `ndf ci merge` を案内する
- **対象ファイル:** `plugins/ndf/src/ndf/domains/hooks/strict.py`、`plugins/ndf/contracts/domains/env.json`、`plugins/ndf/contracts/hooks/guards.json`、`plugins/ndf/tests/domains/hooks/test_strict.py`
- **変更内容:** 詳細設計書の「hook の案内」のとおり。止めるのを作業ツリーの設定が `automatic` のときだけにし、マージ先の設定を読めないとき（`unknown`、マージ先を明示せずに cd の先を決められない・リポジトリでない）は通す（設計書の決定 5）。マージ先を明示し、作業中のリポジトリと同じだと確かめられない呼び出し（別のリポジトリを明示した・リポジトリの外から打った、など）は、利用者が設計承認ゲートで決めるまで、これまでどおり止め、明示したマージ先を `--repo` に入れて案内する。`_judge` ではこの行を、作業ディレクトリを調べる行より先に照らす。止める理由を `_guide` の案内（`ndf ci merge --repo <マージ先> --pr <番号>` か `--pr-head <ブランチ名>`。元のマージの方式は `--method` に引き継ぐ。元の呼び出しに方式が無ければ、方式が選ばれていないことを伝え、マージ先と対象を入れて末尾を `--method` で終えた書式（方式の値だけを空ける）を示す。`--match-head-commit` は 40 桁の SHA だけを引き継ぎ、短い SHA ならコマンドを示さず完全な SHA を求める。自動マージの解除（`--disable-auto`）など `ndf ci merge` で表せない指定があるときと、同じ操作だと確かめられないときはコマンドを示さない）にする。コマンドを示すのは、対象（番号・URL・ブランチ名）・マージ先・`--match-head-commit` が、シェルの展開なしに 1 つに決まると確かめられるときだけにする（詳細設計書の `_LITERAL_TARGET`・`_LITERAL_REPO`。変数・ブレース・ワイルドカードの印を含めば示さず、番号か URL を求める）。そのうえで各引数を `shlex.quote` で引用する。git は起動しない
- **設計承認ゲートで決まること（利用者の判断待ち）:** マージ先を明示し、作業中のリポジトリと同じだと確かめられない呼び出し（別のリポジトリを明示した・リポジトリの外から打った、など）を通すか（設計書の決定 5 の「作業場所による差」と、「未確認のまま残ること」の「マージ先を明示した呼び出しを、作業場所によって通すか」）。作業場所を変えるだけで工程の PR を直の `gh pr merge` でマージできる差なので、利用者の指定（hook の `unknown`）とは分けて問う。利用者が選ぶまでは、この場合だけこれまでの停止を保って実装する。利用者が止める案を選べば、設計承認の後も止め続け、実装とテストはそのまま残す。通す案を選べば、`_judge` のその行と受け入れ条件 3 のテストを「通す」に変える
- **満たす受け入れ条件:** 1・2・3・6・7
- **進め方:** 失敗するテスト（番号・ブランチ名の案内・方式を書いていない呼び出しでは `--method` の値だけを空けた書式を示す・短い `--match-head-commit` ではコマンドを示さない・対象を省いた呼び出しでは作業中のブランチがあってもコマンドを示さず PR の番号か URL を求める・マージ先を書いていない呼び出し（`gh pr merge 5085`）ではリモートが 1 つでもコマンドを示さない・別ホストと `$SHA` と、`"$PR"`・`fix/{a,b}`・`fix/*` の対象と `"$REPO"` のマージ先ではコマンドを示さない・`unknown` のときと cd の先を決められないときは止めない・別のリポジトリの `-R` と、リポジトリの外からの `-R` では止めて `--repo` にそのリポジトリを入れて案内する）→ 通す最小実装 → 整理

### Task 7: 手順書と確定仕様に、工程の外の PR の扱いを書く
- **対象ファイル:** `plugins/ndf/skills/development-workflow/references/production-merge.md`、`plugins/ndf/skills/development-workflow/SKILL.md`、`plugins/ndf/README.md`、`docs/specifications/ndf-production-merge-approval.md`
- **変更内容:** 次の 4 つを書く
  - `ndf ci merge` が工程の外の PR の承認を省くことと、省かない例外
  - NDF が承認の要否を判定できないときの扱い。hook と `ndf ci merge` では読む値も条件も違うので、次のように分けて書く
    - hook は、設定の履歴を読まない。作業ツリーの設定で判定の値が `unknown` なら、元の `gh pr merge` を止めずに通す。マージ先を明示せず、cd の先を決められない・作業ディレクトリがリポジトリでないときも通す
    - hook の例外として、マージ先（PR の URL・`-R`・`--repo`・`GH_REPO`）を明示し、作業中のリポジトリと同じだと確かめられない呼び出しは止める。条件と案内は Task 6 のとおりに書く。利用者が設計承認ゲートで通す案を選んだら、その結果に合わせて書く
    - `ndf ci merge` の初めの判定と送信の直前の判定し直しは、詳細設計書の `_merge` と `_Rejudge.__call__` の条件に従って書く。どちらも、今の設定で head が工程の名前に合う PR は、履歴を読めなくても承認を求める（要求仕様の受け入れ条件 3 の例外 2）。今の設定を読めない（`unknown`）ときと、今の設定で合わず履歴を読めずに決められないときは、新たな承認を求めない
  - 承認済みの対象との照合に失敗した場合（`--approved-config` などで承認した後に設定や PR が変わり `approval_stale` で止まった場合）は、上の判定できない場合に当たらないこと。従来の停止の手順に従い、利用者に承認し直してもらう。設計書の決定 5 の「変えないもの」を参照させる
  - hook の案内に従って打ち直す手順
- **満たす受け入れ条件:** 1・3・4
- **進め方:** テスト駆動を適用しない（文書の変更で、`.md` の文言を照合するテストは書かない決まりのため）。Task 5・6 の振る舞いと読み比べ、レビューで確かめる

## レビューの単位
（`ndf plan units render` が単位のファイルから表を作る。手で書かない）

単位の外: #5133:8（マージ前、設計）

| 単位 | 含むタスク | 満たす受け入れ条件 | 見込みの差分の行数 | 実行順 | 先に要る単位 | マージの順 | 実際の行数 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 工程の PR の見分け | Task 1・2・3 | 5133:2・5133:3・5133:4・5133:5・5133:6・5133:7 | 440 | 1 | 無し | 2 |  |
| 設定の版の読み取り | Task 4 | 5133:3・5133:4 | 230 | 1 | 無し | 3 |  |
| ndf ci merge の承認の省略 | Task 5 | 5133:1・5133:3・5133:4・5133:5 | 430 | 2 | 工程の PR の見分け（承認の判定が process_pulls.judge と needs_approval の outside を使い、test_ci_cli.py を同じく触る）、設定の版の読み取り（_outside が config_versions と Pull の作成時刻を読む） | 4 |  |
| hook の案内 | Task 6 | 5133:1・5133:2・5133:3・5133:6・5133:7 | 430 | 3 | ndf ci merge の承認の省略（案内する --pr-head と --match-head-commit が ndf ci merge にそろってから案内する）、工程の PR の見分け（test_strict.py を同じく触る）、読み手役の guard を外す（#5132。guards.json を同じく触る） | 5 |  |
| 手順書と確定仕様 | Task 7 | 5133:1・5133:3・5133:4 | 150 | 4 | ndf ci merge の承認の省略（手順書が ndf ci merge の承認を省く振る舞いと引数を書く）、hook の案内（手順書が hook の案内に従って打ち直す手順を書く） | 6 |  |

## 並列と直列
（同じく `render` が作る）

| 実行順 | この実行順の単位 | 並列に流れる単位（依存が無く、触るファイルが重ならない） | 直列に残す依存と理由 |
| --- | --- | --- | --- |
| 1 | 工程の PR の見分け、設定の版の読み取り | 工程の PR の見分け: 読み手役の guard を外す（#5132）、設定の版の読み取り<br>設定の版の読み取り: 読み手役の guard を外す（#5132）、工程の PR の見分け | 無し |
| 2 | ndf ci merge の承認の省略 | ndf ci merge の承認の省略: 読み手役の guard を外す（#5132） | 工程の PR の見分け → ndf ci merge の承認の省略: 承認の判定が process_pulls.judge と needs_approval の outside を使い、test_ci_cli.py を同じく触る<br>設定の版の読み取り → ndf ci merge の承認の省略: _outside が config_versions と Pull の作成時刻を読む |
| 3 | hook の案内 | hook の案内: 無し | ndf ci merge の承認の省略 → hook の案内: 案内する --pr-head と --match-head-commit が ndf ci merge にそろってから案内する<br>工程の PR の見分け → hook の案内: test_strict.py を同じく触る<br>読み手役の guard を外す（#5132） → hook の案内: guards.json を同じく触る |
| 4 | 手順書と確定仕様 | 手順書と確定仕様: 無し | ndf ci merge の承認の省略 → 手順書と確定仕様: 手順書が ndf ci merge の承認を省く振る舞いと引数を書く<br>hook の案内 → 手順書と確定仕様: 手順書が hook の案内に従って打ち直す手順を書く |

## リファクタリングの時機

| 時機 | 対象 | 理由 |
| --- | --- | --- |
| 実装の前（プレリファクタリング） | しない | 触るファイルの行数は `ci_cli.py` が 995、`github.py` が 990、`strict.py` が 589 で大きいが、`ci_cli.py` を触るのはタスク 7 のうち 1 つ（Task 5）、`github.py` はメソッド 1 つを足して 2 つを少し変えるだけで、`strict.py` を触るのは Task 1（テストだけ）と Task 6 の 2 つである。見分けの処理は新設の `process_pulls.py` に置くので、大きなファイルへ積む量は少ない。覆うテストは `test_ci_cli.py` が 28 件、`test_strict.py` が 28 件ある |
| 実装の中 | 各タスクで行う | `tdd-cycle` のリファクタリングのステップ |
| スプリントの終わり（cross-refactoring） | `strict.py` の `host_of_url` と `adapters/git_parse.py` の `slug_of_url` の URL の読み方 | hook は標準ライブラリだけで動くため、URL の読み方を `git_parse` と分けて持つ |

## リスクと対処

| リスク | 対処 |
| --- | --- |
| 差分の見込みが約 1,700 行で、1 単位の上限 1,000 行を超える | 依存の向きで 5 つの単位に分けた（部品 → 使う側 → 手順書）。どの単位も単独でテストが通る |
| Activity API の更新履歴と GraphQL の `object(oid:)` の `file(path:)` が想定どおりに返らない | Task 4 の最初に `gh api` で確かめる。読めない・PR を開いた時点まで遡れないときは、見分けが「決められない」になり承認を求めない（設計書の決定 5）。そのため、想定と違う返りは承認の漏れとして表に出ない。実装の最初の確かめで返りの形を固める |
| PR を作るほかの経路（リリースの組み立て・振り返り・cherry-pick）の head が接頭辞の表に合わず、工程の PR が工程の外として通る | Task 2 の最初に head を一覧にし、合わない経路を表へ足してから見分けを入れる |
| 設定か履歴を読めないときに、工程の PR が承認なしで本番へマージされる | 利用者が決めた安全側（NDF が無い状態と同じ動き）による意図した振る舞いである（設計書の決定 5）。広げた範囲を受け入れるかは、設計承認ゲートで利用者が確かめる |
| #5132 の単位も `guards.json` を触る | 「hook の案内」の単位を、#5132 の単位の後に流す依存を書いた |

## 切り戻し手順
- 単位ごとの Pull Request を `revert` すれば戻せる。データ移行は無い。後の単位から順に戻す（「`ndf ci merge` の承認の省略」を戻せば、承認を省く経路は無くなる）

## 完了の定義
- [ ] 受け入れ条件 1〜8 をすべて満たし、条件ごとに検証手段と結果が対応している
- [ ] CI の pytest-ndf ジョブで、Task 1〜6 が変更・追加したテストファイルをすべて実行し、チェック名と結論を記録する。`.ndf/project.json` の `test.ci.only: true` に従い、ローカルでは全体の suite を打たない。対象は `test_strict.py`・`test_ci_cli.py`・`test_process_pulls.py`・`test_production_merge.py`・`test_github_pull.py`・`test_release_config.py`
- [ ] リポジトリの根で `bash scripts/check-lint.sh` が通る
- [ ] 受け入れ条件 8 は、設計書の「今の姿」の表と決定 4 をレビューで読んで確かめた
