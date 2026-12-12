# 設計 PR のレビュー: 直したバージョンを再レビューして「レビューした対象」を返すようにする詳細設計（#4987）

これまで、設計 PR のレビューで設計の検査の指摘を直した後の再レビューが、レビューした対象を空で返していた。そのため、工程「ドキュメントレビュー」が `approval_stale` で失敗していた。元の設計書（[issue-4987-design.md](design.md)）は、テンプレート `design-pr-review` で、直したコミットを PR へ push してから再レビューする順に並べ替えると決めた。あわせて、再レビューがレビューした対象を返せないときは、前のステップの値で補わずに、返せなかった理由を載せて止めると決めた。この文書は、その実装の詳細を決める。

新設する関数が 2 つ（`reviewed_pr.why_unreviewed`・`design_check.checked_at`）あり、詳細を書く量が多いので、この詳細設計を設計書とは別のファイルにした。2 つの関数は、モジュールマップのとおり既存のファイルに置く。

## モジュールマップ

```text
plugins/ndf/
├── contracts/
│   ├── templates/
│   │   ├── design-pr-review.json      … ステップの並びを変える
│   │   ├── params.json                … 差し込み design_branch を足す
│   │   └── parts/steps.json           … design-check に probe を足す
│   ├── causes/held_commits.json*      … 停止の理由の宣言（新設）
│   ├── schemas/result.schema.json     … outputs.held
│   ├── schemas/io/progress.args.schema.json   … recover の選択肢 include・keep_private・exclude・hold
│   ├── schemas/io/progress.result.schema.json … metrics.recovery の停止の値と質問の鍵
│   └── worker/kinds.json              … fix-push の optional_inputs と説明
├── skills/progress-tracking/
│   ├── SKILL.md                       … conductor の操作の表に 1 行
│   └── references/design-push-held-commits.md* … conductor が利用者に問う手順（新設）
└── src/ndf/
    ├── domains/
    │   ├── crossreview/
    │   │   ├── cli.py                 … outputs.reviewed_reason を出す
    │   │   ├── drive.py               … Outcome に reviewed_reason を持たせる
    │   │   └── reviewed_pr.py         … why_unreviewed*（新設）
    │   └── records/
    │       ├── cli.py                 … 設計の検査の結果に outputs.checked を載せる
    │       └── design_check.py        … checked_at*（新設）
    └── progress/
        ├── invoke.py                  … 差し込み design_branch を組む
        ├── plan_runs.py               … require_reviewed が理由を載せる
        ├── recover.py                 … held_commits の停止を回答で続ける
        └── run_failed.py              … held_commits の停止の metrics.recovery
```

依存の向き: `crossreview/cli.py` → `crossreview/drive.py` → `crossreview/reviewed_pr.py` の一方向で、今の向きを変えない。`records/cli.py` → `records/design_check.py` も今のままである。`progress/plan_runs.py` は cross-review の結果 JSON をキーの名前で読むだけで、cross-review のモジュールを import しない。テンプレート（JSON）からコードへの依存は無い。

分け方の理由:

| 置くもの | 置く場所 | 理由 |
| --- | --- | --- |
| 理由の文（決定 2） | `reviewed` を決める関数と同じ `reviewed_pr.py` | `reviewed` を決める値（`read_by_all_this_run`・`confirmed` の結果）と同じ場所で組まないと、どの確かめで外れたかを取り違える |
| 設計の検査の head と比較元 | `design_check.py` | 検査の対象を集める `design_check.py` が起点の解き方（`start_point.resolve`）を持つ |

| パス | 種類 | 役割 1 文 | 依存する先 | クラスまたはモジュール | メソッドと最上位の関数 |
| --- | --- | --- | --- | --- | --- |
| `plugins/ndf/contracts/templates/design-pr-review.json` | 変更 | 設計 PR のレビューのステップの並び | `parts/steps.json` | テンプレート `design-pr-review` | ステップ `design-check-fixed`・`push-fixed`・`fix-push-fixed`（新設）、`design-check-fix`・`fix-push`（次を変更） |
| `plugins/ndf/contracts/templates/parts/steps.json` | 変更 | 共通のステップの定義 | 無し | ステップ `design-check` | `probe`（新設） |
| `plugins/ndf/contracts/templates/params.json` | 変更 | 差し込みの定義 | 無し | 差し込み | `design_branch`（新設） |
| `plugins/ndf/contracts/worker/kinds.json` | 変更 | 作業の定義 | 無し | 作業 `fix-push` | `optional_inputs`・`summary`（変更） |
| `plugins/ndf/skills/progress-tracking/SKILL.md` | 変更 | conductor の工程の操作 | 無し | 「conductor の操作」の表 | 行を 1 つ足す（設計書の決定 3） |
| `plugins/ndf/skills/progress-tracking/references/design-push-held-commits.md` | 新設 | スプリントブランチにだけあるコミットで止まった工程を、conductor が利用者に問うて続ける手順 | `development-workflow` の `references/asking.md` | 参照文書 | 設計書の「2 つの git ref への push の拒否を解消する」の表・結び付ける値・強制の push・拒まれたときの扱い |
| `plugins/ndf/src/ndf/progress/recover.py` | 変更 | `ndf progress recover` の本体 | `run_failed.py`・`store.py` | モジュール `recover` | 選択肢 `include`・`keep_private`・`exclude`・`hold` の確かめ・記録・操作（下の「止まった工程を回答で続ける」） |
| `plugins/ndf/src/ndf/progress/run_failed.py` | 変更 | 止まった工程の続け方の判定 | 無し | モジュール `run_failed` | `recovery_target`・`recovery_of`（`held_commits` の停止を足す） |
| `plugins/ndf/contracts/schemas/io/progress.args.schema.json`・`progress.result.schema.json` | 変更 | `recover` の引数と `metrics.recovery` の形 | 無し | スキーマ | 選択肢・停止の値・質問の鍵 |
| `plugins/ndf/contracts/schemas/result.schema.json`・`plugins/ndf/contracts/causes/held_commits.json` | 変更・新設 | 共通の結果の形と停止の理由の宣言 | 無し | スキーマ・宣言 | `outputs.held`（型を決めたキー）と原因 `held_commits` |
| `plugins/ndf/src/ndf/progress/invoke.py` | 変更 | 工程の入力からプランの差し込みを組む | `core/branch_strategy.py` | モジュール `invoke` | `_fill_pr_branch`（注 1） |
| `plugins/ndf/src/ndf/progress/plan_runs.py` | 変更 | プランの結果を工程の結果へ直す | 無し（結果 JSON のキーだけ） | モジュール `plan_runs` | `require_reviewed`（変更） |
| `plugins/ndf/src/ndf/domains/crossreview/reviewed_pr.py` | 変更 | レビューした HEAD と読んだ PR の確かめ | `crossreview/store.py`・`threads.py` | モジュール `reviewed_pr` | `why_unreviewed`（新設） |
| `plugins/ndf/src/ndf/domains/crossreview/drive.py` | 変更 | ラウンドを回して結果を返す | `reviewed_pr.py` | `Outcome`・`_summary` | `Outcome.reviewed_reason`（新設の欄）、`_summary`（変更） |
| `plugins/ndf/src/ndf/domains/crossreview/cli.py` | 変更 | `ndf cross-review` の入口 | `drive.py`・`run_log` | モジュール `cli` | `main`・`cmd_run`（変更） |
| `plugins/ndf/src/ndf/domains/records/design_check.py` | 変更 | 設計の検査の対象を集めて検査する | `core/start_point.py` | モジュール `design_check` | `checked_at`（新設） |
| `plugins/ndf/src/ndf/domains/records/cli.py` | 変更 | `ndf records` の入口 | `design_check.py` | モジュール `cli` | `_design_check`（変更） |

注 1: `_fill_pr_branch` は、プランの差し込み `pr_branch`（設計 PR のブランチ）と `push_branches`（push の送り先のブランチ）を、テンプレートの名前とモードから組む関数である。今のコードには無い。別の課題 #4912（`standard`・`legacy-refactor` の設計 PR を `design/<スプリントブランチ名>` のブランチから出す変更）の実装で新設する。この設計は、その関数に `design_branch` を組む処理を足す。

## テンプレート `design-pr-review` のステップの並び

満たす決定: 決定 1、受け入れ条件 1・2・4

分け方の理由: 並びは設計書の「処理の流れ」の表のとおりにする。新設の 3 つのステップは共通の定義を `{"use": ...}` で使い、別の id を付けるだけにする。定義を写すと、共通のステップを直したときに片方だけが古いまま残るためである。push のステップは、共通のステップ `push-design`（スプリントブランチと設計 PR のブランチの 2 つの git ref へ送る）を使う。`push-design` は今のコードには無い。#4912 の実装で、設計の工程のプラン用に共通の `push` から分けて新設するステップである。設計書が「共通の `push`」と書いているのは、分ける前の今の名前である。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| ステップ `design-check-fix` | `design-pr-review.json` | 変更 | `{"use": "design-check-fix", "next": "design-check-fixed"}` | 直しのコミットの後、push の前の検査へ進む |
| ステップ `design-check-fixed` | `design-pr-review.json` | 新設 | `{"use": "design-check", "id": "design-check-fixed", "on_cause": {"check_failed": "design-check-repeat"}, "next": "push-fixed"}` | push の前に設計の検査を通す |
| ステップ `push-fixed` | `design-pr-review.json` | 新設 | `{"use": "push-design", "id": "push-fixed", "on_fail": "fix-push-fixed", "next": "review-fixed"}` | 直したコミットを PR へ送る |
| ステップ `fix-push-fixed` | `design-pr-review.json` | 新設 | `{"use": "fix-push", "id": "fix-push-fixed", "next": "design-check-fixed"}` | `push-fixed` の拒否を worker が解消する |
| ステップ `review-fixed` | `design-pr-review.json` | 変更なし | 今のまま（`--follow-base`、次は `design-check`） | 送った head を再レビューする |
| ステップ `push` | `design-pr-review.json` | 変更 | `{"use": "push-design", "on_fail": "fix-push", "next": "end"}` | 最後の push |
| ステップ `fix-push` | `design-pr-review.json` | 変更 | `{"use": "fix-push", "next": "design-check-fixed"}` | 最後の push の拒否を解消し、再レビューを通してから終える |

`design-check-fixed` の `on_cause` は、同じ原因の数え方を最初の検査と共有するため、`design-check-repeat` へ戻す。数える記録（`design-check-causes.jsonl`）が 1 つなので、最初の検査（`design-check`）と push の前の検査（`design-check-fixed`）のどちらで落ちても、同じ原因の繰り返しとして数えられる。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `design-check-fixed` | 検査が落ちる | 直しが足りない | `ndf records design check` の `check_failed` | `design-check-repeat` へ戻る（止める回数は今の `ndf route repeat` が決める） | プランの結果の `cause` | 打ち直してよい |
| `push-fixed` | push が拒まれる | リモートが先へ進んだ・スプリントブランチ側の拒否 | `git push` の終了コード 1（`push_rejected`） | 1 回だけ再試行し、だめなら `fix-push-fixed` | 無し（worker へ渡る） | worker の解消の後、`design-check-fixed` から流れ直す |
| `fix-push-fixed`・`fix-push` | worker が取り込みを断る（注 2） | スプリントブランチのリモートにだけコミットがある | worker の結果が `stopped`、原因が `held_commits` | プランを止める | プランの結果の `cause.kind` が `held_commits`、`outputs.held` に宛先・作業場所・2 つの git ref ・コミットの SHA・2 つの先頭（`cause.detail` は文字列のまま） | conductor が利用者に問い、`ndf progress recover` で続ける（注 2） |

注 2: 設計 PR のブランチは `design/<スプリントブランチ名>` である。#4912 の実装の後は、設計の工程の push が、同じコミットをスプリントブランチと設計 PR のブランチの 2 つへ送る。この設計では、`fix-push` の worker が入力 `design_branch` を受けたとき、push の拒否を解消するため、2 つのブランチのリモートの先頭のうち、手元の HEAD に無いコミットを持つ側を手元へマージするようにする。ただし、スプリントブランチのリモートに、設計 PR のブランチのリモートにも手元の HEAD にも無いコミットがあるときは、そのコミットを手元へ取り込まないようにする。取り込むと、次の push でそのコミットが設計 PR のブランチへ送られ、設計 PR に載るためである。このとき worker は作業を失敗として終え、プランは止まる。工程を進める AI（conductor）は、そのコミットを設計 PR に載せてよいか（P4）と、載せないならリモートのスプリントブランチの履歴を書き換えてよいか（C4）を、別の質問で利用者に問う。回答は `ndf progress recover` に渡し、操作と打ち直しはこのコマンドが行う（設計書の「処理の流れ」の「2 つの git ref への push の拒否を解消する」と、下の「止まった工程を回答で続ける」）。conductor が読む手順は `progress-tracking` の `references/design-push-held-commits.md` にあり、SKILL.md の「conductor の操作」の表から引く（設計書の決定 3）。

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| テンプレートの並び | 検査が落ちて直したとき、`push-fixed` が `review-fixed` より前に流れ、`outputs.reviewed.head` が直したコミット | 直しが 2 回続くとき、`push-fixed` が 2 回流れる | `push-fixed` が拒まれたとき `fix-push-fixed` → `design-check-fixed` の順に流れる。最後の `push` が拒まれたとき `fix-push` の次が `design-check-fixed` |
| 検査が通る経路 | 最初の検査が通れば、`review` の `outputs.reviewed` が承認の対象のまま（既存の 8 件） | — | 検査が通る経路に再レビューが入らない |

## 設計の検査の使い回し（`design-check` の `probe`）

満たす決定: 決定 1（代償の「設計の検査」の行）

分け方の理由: 前回の検査が通った head と比較元を、検査の結果の JSON（`design-check.json`）の `outputs.checked` に残す。結果のファイルを 1 つのままにするのは、`design-check-repeat` と worker（`design-check-fix`）が同じファイルを読むためである。

head と比較元を求める処理は、`from_base` の戻り値を変えずに別の関数 `checked_at` にする。`from_base` を呼ぶ側（`_design_check`）は 1 か所だけである。戻り値を変えると、対象の一覧と起点という別の役割の値を 1 つの戻り値に混ぜることになる。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `checked_at` | `domains/records/design_check.py` | 新設 | `checked_at(root: Path, base: str, remote: str, git_of: Callable[[Path], git.Git] = git.Git) -> dict[str, str]` | 作業場所の HEAD と、起点（`start_point.resolve`）の SHA を `{"head": ..., "base": ...}` で返す |
| `_design_check` | `domains/records/cli.py` | 変更 | 変えない | `--base` で検査して ok のときだけ、結果の `outputs.checked` に `checked_at` の値を載せる |
| ステップ `design-check` の `probe` | `contracts/templates/parts/steps.json` | 新設 | `["sh", "-c", "<下のスクリプト>", "{state_dir}/design-check.json", "{{remote}}", "{{base}}"]` | 前回の結果が今の HEAD・比較元と同じで、作業場所に変更が無いときだけ成功する |

`probe` のスクリプトは、次の順に確かめ、どれかが外れたら終了コード 1 で終え、検査を打たせる。すべて当たれば終了コード 0 で終え、検査の CLI を起動せずに通ったものとして次へ進む（設計書の「処理の流れ」）。終了コード 2 以上は返さない。`probe` の 2 以上は「確かめられない」として止まるためである（[core/plan/steps.py](../../plugins/ndf/src/ndf/core/plan/steps.py) の `probe` の回答）。

1. 結果のファイルがある
2. `git rev-parse HEAD` で今の HEAD を読める
3. 起点の SHA を `refs/remotes/<remote>/<base>`、無ければ `refs/heads/<base>` から読める（`start_point.resolve` と同じ順）
4. `git status --porcelain --untracked-files=all` が成功し、出力が空である
5. 結果のファイルに、`"checked": {"head": "<HEAD>", "base": "<起点>"}` の字面がそのまま含まれる

4 を足すのは、設計の検査が追跡していないファイルと未コミットの中身も読むためである（`design_check.from_base` の `ls-files --others --exclude-standard` と `_tree_text`）。HEAD と起点が同じでも、作業場所の中身が違えば検査の入力は違う。`--untracked-files=all` を明示するのは、利用者が `status.showUntrackedFiles=no` を設定していると、引数なしの `git status --porcelain` が未追跡のファイルを出さないためである。そのままでは、新しい設計文書を作った後も前回の検査の結果が使い回され、その文書の検査が飛ばされる。`--untracked-files=all` は設定より優先され、`.gitignore` で除いたファイルを出さない点は `from_base` の `--exclude-standard` と同じである。2・3・4 の Git のコマンドが失敗したときも、前回の結果を使わずに終了コード 1 で検査を打たせる。5 を字面の一致にするのは、`probe` が NDF の CLI も `jq` も起動しない約束を守るためである。NDF の CLI を起動しないことは、設計書の「設計の検査は同じ入力の結果を使い回す」が決めている。結果の JSON は `json.dumps` の既定の区切り（`", "` と `": "`）で書かれ、`checked` のキーは `head`・`base` の順に固定するので、字面が一意に決まる。

- `checked_at`
  - 副作用: `git rev-parse`（起点の解き方は `start_point.resolve` を呼ぶ。取得はしない）
- `_design_check`
  - 事後条件: `outputs.checked` は、状態が ok で、`--base` で対象を集めたときだけある。`checked_at` は対象を集める前に呼ぶ。呼んだ後に HEAD が動けば、記録した head は今の HEAD より古くなる。そのため次の `probe` は外れ、検査し直す

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `checked_at` | 起点を解けない | リモートの設定の誤り | `start_point.StartPointError` | `DesignCheckError` に包んで呼び手へ返す（`from_base` と同じ扱い） | `precondition` の結果 | 設定を直して打ち直す |
| `checked_at` | HEAD を読めない | 作業場所が壊れている | `git.GitError` | `DesignCheckError` に包んで呼び手へ返す | `precondition` の結果 | 打ち直してよい |
| `probe` | 結果のファイルが無い・字面が無い・変更がある | 初回・前回が落ちた・コミットが変わった | スクリプトの各確かめ | 終了コード 1 で検査を打たせる | 無し | — |
| `probe` | `git rev-parse`・`git status` が失敗する | 作業場所が壊れている・ロック | 終了コード | 前回の結果を使わず、終了コード 1 で検査を打たせる | 無し | — |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `checked_at` | HEAD と起点の SHA を返す | リモート追跡ブランチが無く手元の git ref だけがあるとき、手元の SHA | 起点を解けないと `DesignCheckError` |
| `_design_check` | ok の結果に `outputs.checked` がある | ファイルを渡した検査（`--base` なし）には `checked` が無い | `check_failed` の結果に `checked` が無い |
| `probe` | 前回 ok・HEAD と起点が同じ・変更なしで終了コード 0 | 未追跡のファイルが 1 つあるだけで終了コード 1。`status.showUntrackedFiles=no` を設定した作業場所でも同じく 1 | 結果のファイルが無い・前回 `check_failed`・HEAD が進んだ・起点が進んだときに終了コード 1（2 にならない） |

## 作業 `fix-push` への設計 PR のブランチの受け渡し

満たす決定: 決定 1（処理の流れの 6a と 9）、設計書の「処理の流れ」の `fix-push` の 2 つの足し分

分け方の理由: 違うときだけ値を持つ差し込みを `design_branch` として別に置き、作業の入力もこの名前にする。設計書の「違うときだけ渡す」を、この名前で満たす。

- 設計書は、作業の入力の名前を `pr_branch` とし、`{{pr_branch}}` が `{{branch}}` と違うときだけ渡すとしている
- 一方で、#4912 の詳細設計（[issue-4912-design-detail.md](../4912/design-detail.md)。#4912 の中身は上の注 1）では、差し込み `pr_branch` はどのモードでも値を持つ（PR の head を読むステップが使うため）
- 作業の入力の値は、同じ名前の差し込みから取られる（`worker_kinds.kind_values`）。そのため、入力の名前を `pr_branch` にすると、違わないときも渡ってしまう

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| 差し込み `design_branch` | `contracts/templates/params.json` | 新設 | 文字列。既定は空 | 設計 PR のブランチがスプリントブランチと違うときだけ、その名前を持つ |
| `_fill_pr_branch` | `progress/invoke.py` | 変更（#4912 の実装で新設する関数。上の注 1） | 変えない | `pr_branch` が `branch` と違うときだけ、`design_branch` にも同じ値を入れる |
| 作業 `fix-push` | `contracts/worker/kinds.json` | 変更 | `optional_inputs` に `design_branch` を足す | 入力 `design_branch` があれば、設計書の「処理の流れ」の指示（`branch` と `design_branch` の 2 つのリモートのブランチの先頭の取得・取り込みの条件・取り込まないときの失敗の終え方・`--no-overwrite-ignore` を付けたマージと、無視対象のファイルとぶつかったときの失敗の終え方）に従う |

`fix-push` の説明（`summary`）に足す文は、設計書の「処理の流れ」の引用の文を、入力の名前を `design_branch` に置き換えて使う。`design_branch` の無い起動の説明の読み方は変わらない（「入力 `design_branch` があれば」で始めるため）。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_fill_pr_branch` | 無し（文字列の比較だけ） | — | — | — | — | — |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `_fill_pr_branch` | `standard` で `design_branch` が `design/<branch>` | `light` で `design_branch` が無く、`fix-push` の起動指示に `design_branch` の行が無い | — |
| `fix-push` の起動指示 | `standard` の `design-pr-review` の 2 つのステップで、入力の欄に `design_branch` の行がある | — | — |

## 再レビューが返せなかった理由（`reviewed_reason`）

満たす決定: 決定 2、受け入れ条件 3

分け方の理由: `reviewed` が `null` になる箇所は 5 つある。設計書の決定 2 の箇所の数え方を、2026-12-07 の main のコードで次のとおり確かめた。

- 駆動の結果（`drive.Outcome`）を得ずに止まる 1 つ。`main` が `run --follow-base` の既定の outputs に `reviewed: None` を置き、`cmd_run` は `_drive_or_stop` が終了コードを返すとそのまま返すので、既定の値が残る
- 駆動の結果を得た後の 4 つ。`cmd_run` が `reviewed_pr.output(read, base, pr)` で `reviewed` を組み、`read`・`base`・`pr` のどれかが None なら None になる。`read` は `read_by_all_this_run`、`pr` は `confirmed`、`base` は `drive._summary` が決める。`pr` が None になる理由は 2 つ（読んだ PR が無い・読んだ head が PR の head でも送ったコミットでもない）に分かれ、`read` の None と `base` の None と合わせて 4 つになる

5 つの箇所と、どれにも当たらないのに `reviewed` が決まらないときの予備の文 1 つを、下の「分岐の条件と結果」の 1 つの表にまとめる。文を返す行は、`main` の既定の 1 行・`why_unreviewed` の 4 行・予備の 1 行の 6 行である。

今の `_ALWAYS_OUTPUTS` は、止まった結果にも載る。この設計では `reviewed_reason` をそこへ置くので、どの止まり方でも欠けない。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `why_unreviewed` | `domains/crossreview/reviewed_pr.py` | 新設 | `why_unreviewed(run: Run, read: Optional[str], pr: Optional[str], base: Optional[str]) -> Optional[str]` | `reviewed` が決まらない理由の文を、固定の文に PR の番号と SHA だけを差し込んで返す。決まれば None |
| `Outcome` | `domains/crossreview/drive.py` | 変更 | 欄 `reviewed_reason: Optional[str] = None` を足す | 駆動の結果に理由を持たせる |
| `_summary`（`Outcome` を組む箇所） | `domains/crossreview/drive.py` | 変更 | 変えない | `follow_base` の起動のときだけ `why_unreviewed` を呼んで `reviewed_reason` を埋める |
| `main` | `domains/crossreview/cli.py` | 変更 | 変えない | `run --follow-base` の既定の outputs に `reviewed_reason` を固定の文（下の分岐の表の 1）で置く |
| `cmd_run` | `domains/crossreview/cli.py` | 変更 | 変えない | `reviewed` と並べて `reviewed_reason` を `_ALWAYS_OUTPUTS` に置く。値は `run_log.redact` を通す |
| `require_reviewed` | `progress/plan_runs.py` | 変更 | 変えない | `approval_stale` の停止の詳細に、プランの結果の `outputs.reviewed_reason` を写す。無ければ「再レビューが理由を返さなかった」を写す |

- `why_unreviewed`
  - 事後条件: 返す文は下の分岐の表の 2〜5 の行の文のどれかで、差し込むのは PR の番号（`<所有者>/<リポジトリ>#<番号>` の番号の部分）と 9 桁の SHA だけである
- `cmd_run`
  - 事後条件: `reviewed` が dict のとき `reviewed_reason` は None、`reviewed` が None のとき `reviewed_reason` は空でない文字列。`why_unreviewed` が None を返したのに `reviewed` が None なら、分岐の表の 6 の行の予備の文を置く

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `why_unreviewed` | 分岐の表の 2〜5 のどれにも当たらないのに `reviewed` が決まらない | 実装の誤り | `cmd_run` の事後条件 | 分岐の表の 6 の行の予備の文を置く（理由の無い `null` を出さない） | 結果の `outputs.reviewed_reason` | 原因を直して打ち直す |
| `require_reviewed` | `reviewed_reason` が文字列でない | 古い NDF の cross-review が書いた結果 | `isinstance` の確かめ | 「再レビューが理由を返さなかった」で止める | `approval_stale` の `cause.detail` | 打ち直してよい |

### 分岐の条件と結果

`reviewed` と `reviewed_reason` の組み合わせは、この表だけが決める。上から順に当て、最初に当たった行の文を `reviewed_reason` に置く。

| # | いつ決まるか | 文を決める処理 | 条件 | `reviewed` | `reviewed_reason` |
| --- | --- | --- | --- | --- | --- |
| 1 | 駆動の結果を得る前 | `main` の既定 | 駆動の結果を得ずに止まった（状態を開けない・PR を読めない・ラウンドの途中で止まったなど） | null | 「レビューした対象を決める前に cross-review が止まった（停止の理由は同じ結果の cause にある）」 |
| 2 | 駆動の結果を得た後 | `why_unreviewed` | `read` が None | null | 「今回の起動で、相手役の全員が読んだラウンドが無い」 |
| 3 | 駆動の結果を得た後 | `why_unreviewed` | `read` があり、`run.read_pr` が None | null | 「PR の head が、レビューするブランチの取得した先頭 <synced_head の 9 桁> と違うか、PR を読めなかった」 |
| 4 | 駆動の結果を得た後 | `why_unreviewed` | `read` と `run.read_pr` があり、`pr` が None | null | 「レビューした head <read の 9 桁> が、PR #<番号> の head <head の 9 桁> でも、この起動が送ったコミットでもない」。`read` がこの起動の送ったコミット（`run.pushed`）なら、代わりに「レビューした head <read の 9 桁> はこの起動が送ったコミットだが、push の送り先が PR #<番号> の head のリポジトリだと確かめられなかった」 |
| 5 | 駆動の結果を得た後 | `why_unreviewed` | `read` と `pr` があり、`base` が None | null | 「PR #<番号> の比較元のブランチを決められなかった」 |
| 6 | 駆動の結果を得た後 | `cmd_run` の事後条件（予備） | `reviewed` が null なのに、2〜5 のどれにも当たらない（実装の誤り） | null | 「レビューした対象を決められなかった」 |
| 7 | 駆動の結果を得た後 | `why_unreviewed` | `read`・`pr`・`base` の 3 つがそろう | `{repo, pr, head, base}` | null |

数: `reviewed` が null になる箇所は 1〜5 の 5 つ（駆動の結果を得る前 1・後 4）、予備の文は 6 の 1 つ、`why_unreviewed` が文を返すのは 2〜5 の 4 つである。

### ログと記録の出力

| 関数 | 出すもの | レベルまたは書き先 | 出さないもの |
| --- | --- | --- | --- |
| `cmd_run` | `outputs.reviewed_reason` | 結果 JSON | 外部コマンドの出力・例外の文（固定の文だけを使い、さらに `run_log.redact` を通す） |
| `require_reviewed` | 理由の文 | 工程の結果の `cause.detail` | 伏せる前の文（cross-review が伏せた後の文をそのまま写す） |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `why_unreviewed` | `reviewed_pr.why_unread` | `grep -n "def why_unread" domains/crossreview/reviewed_pr.py` | 使えない。ラウンドの前に「読んだ PR を確かめられるか」を決める関数で、ラウンドの後の `read`・`pr`・`base` を見ない。文に読んだブランチ名も載せるので、固定の文に番号と SHA だけを差し込む約束（決定 2）にも合わない |
| `checked_at` | `start_point.resolve`・`design_check.from_base` | `grep -n "def resolve" core/start_point.py` | `resolve` を中で使う。`from_base` は戻り値が対象の一覧なので使わない（上の「分け方の理由」） |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `why_unreviewed` | 3 つがそろえば None（分岐の表の 7） | 分岐の表の 2〜5 の行ごとに、その文が返る | 文に PR の番号と SHA 以外の値（ブランチ名・コマンドの出力）が入らない |
| `cmd_run` | `--follow-base` で決まれば `reviewed_reason` が None | 駆動の結果を得ずに止まったとき、`reviewed` が None で `reviewed_reason` が分岐の表の 1 の文。`why_unreviewed` が None を返したのに `reviewed` が None なら 6 の文 | 原因の元の文にトークンの形の値と認証情報の付いた URL を入れても、`reviewed_reason` に生の値が無い |
| `require_reviewed` | 再レビューの `reviewed_reason` が停止の詳細に載る | 最初の `review` が別の `reviewed_reason` を返し、その後の `design-check-fixed` の結果に `warnings` があっても、停止の詳細に載るのは `review-fixed` の `reviewed_reason` だけ | `reviewed_reason` が無いと「再レビューが理由を返さなかった」が載る |

## 止まった工程を回答で続ける（`recover` の `held_commits`）

満たす決定: 決定 3

分け方の理由: 回答を受けて操作する入口を、延長ラウンドの続け方と同じ `ndf progress recover` にする。回答の記録・操作の進みのイベント・`pending` のコマンドを既存の仕組みのまま使えるので、セッションを入れ替えても止まった所から続く。停止の種類ごとに入口を分けると、Factory や CLI から呼ぶ側が覚える入口が増える。値の形・問い方・承認の確かめ・操作の前の確かめの順は、設計書の「処理の流れ」の「停止の結果に載せる値」から「スプリントブランチを戻す操作」までが決める。この節は、それを置く関数を決める。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `outputs.held` | `contracts/schemas/result.schema.json` | 新設 | リモート・宛先・作業場所（パス・ブランチ・HEAD）・対象の git ref ・設計 PR の git ref ・対象のコミットの SHA・公開されるコミットの SHA・更新前後の SHA を持つ object。題は持たない | worker の結果からプランの結果・工程の失敗のイベントまで、停止の値を構造化したまま運ぶ |
| 原因 `held_commits` | `contracts/causes/held_commits.json` | 新設 | 既存の宣言と同じ形（`exit` は `failed`） | 停止の理由を宣言する |
| `recovery_target` | `progress/run_failed.py` | 変更 | 変えない | `design-pr-review` の失敗の原因が `held_commits` の停止も対象にする |
| `held_questions` | `progress/run_failed.py` | 新設 | `held_questions(held: Mapping[str, Any], stop: int, round: int, first: int, answered: Optional[str]) -> Optional[list[dict[str, Any]]]` | 停止の値・最新の回の番号（`round`。最初の質問の回は 0）・その回の最初の質問の番号（`first`。第 0 回は 1、第 1 回以降は `recovery_reasked` の値）・その回に記録した最後の回答（`answered`）から、今答えを待つ質問の `questions` を組む。第 1 回以降の質問は、最初の質問か後の質問 2 かによらず回の番号を含むので、前の回の同じ質問と `question_key` が違う。その回に `hold`・`include`・`exclude` を記録していれば None。`recovery_of` と `recover` の両方がこれを呼ぶので、質問の本文は 1 か所で決まる |
| `recovery_of` | `progress/run_failed.py` | 変更 | 変えない | `held_commits` の停止では、イベントの `outputs.held` に停止の番号・公開先・退避先と、`held_questions` の質問・受け付ける選択肢（設計書の「問い方」の表）を足す |
| `recover` の承認の確かめ | `progress/recover.py` | 変更 | 変えない | `held_questions` の `questions` から `reading` と同じ計算で `question_key` を求め、記録の行にあるかを確かめる。経路は、進捗の記録にあるスプリントとレーンの対応から決め、レーンのスプリントではそのレーンの `--answer-id` の回答の記録の選択肢と `question_key` を照合する |
| `recover` の操作の前の確かめ | `progress/recover.py` | 変更 | 変えない | 最初に工程の記録を読み、設計書の「公開する push」の再開の表で分ける。`include` で `recovery_applied` があれば、宛先の解決も隔離したリポジトリの確かめもせずに、残った隔離したリポジトリを消して工程を打ち直す。`recovery_pushed` があれば、「操作の前の確かめ」を通らず、宛先を「宛先の固定」の 1・2・7 で固定して設計 PR の git ref が M を含むかだけを照会し、含めば手元の更新（5）から、含まなければ設計書の「公開を取り消されたとき」のとおりにする。どちらの記録も無い初回と再開では、設計書の「宛先の固定」で push の URL を一度だけ解き、利用者の設定を読まない隔離した bare リポジトリの一時的なリモート `ndf-held` に固定し、「操作の前の確かめ」の 1〜5 を、初回も再開も同じ順に行う |
| `recover` の出し直し | `progress/recover.py` | 変更 | 選択肢 `--reask include` と `--reask exclude` を足す | 設計書の「`hold` の後に答えを変える」の手順 1 の表のとおりにする。第 0 回で質問が答えを待っている間と、`include` か `exclude` を記録した後は断る。最新の回が `hold` で閉じているときは、新しい回の番号と最初の質問の番号を `recovery_reasked` に記録する。第 1 回以降で質問が答えを待っているときだけ、今答えを待っている質問と指定した操作を比べる。対応する質問（`include` は質問 1、`exclude` は質問 2）なら、回の最初の質問が何であっても、記録を足さずにその質問を返す。対応しなければ、新しい回を記録する。操作も回答の記録もしない |
| `recover` の操作 | `progress/recover.py` | 変更 | 変えない | `include` は一時的な作業場所で 2 つの先頭を 1 回のマージでまとめたマージのコミット M を作り、M が承認した「公開されるコミット」だけを足すことを確かめ、承認した 2 つの SHA を `--force-with-lease` の期待値にして 2 つの git ref へ atomic push する。`exclude` は退避用のコミットと atomic push を打つ。どちらも `ndf-held` へ打ち、済んだら工程を打ち直す。`keep_private`・`hold` は記録だけ |
| `checked_held` | `progress/recover/__init__.py` | 新設 | `checked_held(st: store.Store, machine_id: str, work_dir: Path, drafts: list[model.EventDraft]) -> list[model.EventDraft]` | 停止を記録する前に、worker が報告したリモート・作業場所・2 つの git ref・push 先を、プランの差し込みとステートマシンのリポジトリに突き合わせる。1 つでも合わなければ値を記録せず、原因を `bad_report` にする。質問が示す設計 PR と、実際に送る git ref を同じものにするためである |
| `discard_held` | `progress/recover/__init__.py` | 新設 | `discard_held(st: store.Store, machine_id: str) -> None` | 工程を打ち直す・開き直す・中止するなど、停止を離れる操作の後に、今の停止のものでない隔離したリポジトリを消す。`recover` が動いていれば触れない |
| `design_push.run` | `domains/records/design_push.py` | 新設 | `run(g: git.Git, remote: str, refs: Sequence[str], published: Sequence[str]) -> dict[str, Any]` | 承認して公開したコミットがある工程の push のステップが、`ndf records design push` として打つ。送る SHA を 1 回だけ読み、設計書の「公開を取り消されたとき」の確かめと push の両方に使う |

- `recover`（`held_commits`）
  - 事前条件: 回答は `--answer`・`--by` を持つ。レーンの中では `--answer-id` も持つ。`include`・`exclude` は、承認の確かめを通る
  - 事後条件: `recovery_answered` に、選択肢・回答・`question_key`・回の番号・質問の番号を残す。`include` はマージのコミット M の SHA を、送る前に `recovery_applying` に残す。`include` は push が済んだら `recovery_pushed` を残し、手元の更新が済んだか不要と決まったときだけ `recovery_applied` を残す（設計書の「公開する push」の 5 の表）。`exclude` は済んだ後に `recovery_applied` を残す。隔離したリポジトリは `recovery_applied` の後に消す
  - 副作用: 利用者のリポジトリで `git remote get-url --push --all`。`.ndf/` の下の隔離した bare リポジトリの作成と削除。隔離したリポジトリでの `ndf-held` への `git ls-remote`・`git fetch`・`git push --atomic`、`git worktree add`・`git merge`・git ref `refs/ndf/held/...`（`include`）、`git commit-tree`（`exclude`）

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `recover` の承認の確かめ | 質問の記録が無い・レーンで会話の回答・レーンの回答と食い違う | 質問を出し忘れた・値が変わった後の古い質問への回答 | 質問の記録とレーンの回答の記録 | 回答を記録せずに断る | 理由 | 今の `metrics.recovery` の質問で問い直す |
| `recover` の操作の前の確かめ | push の URL が宛先と違う・複数ある・退避先がある・先頭が停止の値と違う | 停止の後のリモートの設定の変更・前の push の後の戻し・承認の後の push | `git remote get-url`・`git ls-remote` | 操作せずに断る（回答が未記録なら記録もしない） | 理由と `ndf progress retry` の route | 工程を打ち直し、新しい停止で問い直す |
| `recover` の操作の前の確かめ | コミットが取れない・作業場所が停止と違うか変更がある | 別の clone での再開・承認を待つ間の利用者の作業 | `git fetch`・`git cat-file`・`git status` | 何も変えずに断る | 理由 | 原因を除いた後、同じ `recover` を打ち直す |
| `recover`（`include`） | マージが衝突する | 手元とスプリントブランチの同じ箇所の変更 | 一時的な作業場所の `git merge` の終了コード | 一時的な作業場所を消し、何も送らずに止める。利用者の作業場所は変わらない | 衝突したファイルの一覧 | 利用者が手元で更新前の SHA をマージして衝突を解き、コミットした後、`ndf progress retry` で工程を打ち直す（設計書の「公開する push」） |
| `recover`（`include`） | 手元の fast-forward が無視対象のファイルとぶつかる | M が追跡するパスと同じ名前の無視対象のファイルが利用者の作業場所にある | `git merge --ff-only --no-overwrite-ignore` の終了コード | ファイルと作業場所を変えずに止める。`recovery_pushed` だけを残し、`recovery_applied` は残さず、隔離したリポジトリも消さない | ぶつかったパス | 利用者がファイルを移した後、同じ `recover` を打つと、隔離したリポジトリの M で 5 からやり直す |
| `fix-push`（worker） | 設計 PR の先頭のマージが無視対象のファイルとぶつかる | 作業場所に変更があって `recover` が手元の更新を見送った後、同じパスの無視対象のファイルがある | `git merge --no-overwrite-ignore` の終了コード | ファイルを上書きせず、何もコミットせずに作業を失敗として終える | ぶつかったパス | 利用者がファイルを移してから工程を打ち直す |
| `recover`（`include`・`exclude`） | push が拒まれる | 先頭の変化・退避先の名前の重なり・保護や権限 | `git push` の終了コード | 確かめをやり直し、当たらなければ git の標準エラー（認証情報は伏せる）を示して止める | 理由 | 原因を除いた後、同じ `recover` を打ち直す |
| `recover`（`include`・`exclude`） | 通信が締め切りまでに終わらない | リモートが応答しない | git の操作全体の締め切り（`contracts/limits/progress.recover-git.json`） | 動いている git を打ち切って止める。記録済みの状態は残る。利用者の作業場所を進める操作には締め切りを掛けない | 理由 | 通信できることを確かめ、同じ `recover` を打ち直す |
| `design_push.run` | 設計 PR の先頭か履歴を読めない | 通信の失敗・作業場所が壊れている | `git.GitError` | 送らずに `push_rejected` で止める。祖先でない場合と理由の文を分ける | 理由 | 今の push の拒否と同じ |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| 値の受け渡し | `fix-push` の worker の結果の JSON を共通の結果のスキーマで検証し、プランの結果と工程の失敗のイベントを通した `metrics.recovery` に同じ値が載る | 同じ停止を 2 回読んでも、退避先と質問が同じ | 題とメッセージがどこにも無い |
| `held_questions` | 第 0 回で回答が無ければ質問 1、`keep_private` の後は質問 2。第 1 回以降で回答が無ければその回の最初の質問、`keep_private` の後はその回の質問 2 | その回に `hold`・`include`・`exclude` があれば None（出し直した質問に `hold` と答えた回も） | 第 1 回の質問 2 の `question_key` が、第 0 回の質問 2 と違う |
| `recover`（承認の確かめ） | 組み直した質問の `question_key` の記録があれば記録して操作する | `keep_private` の後の `exclude`・`hold` を受け付ける。`hold` の後は、最新の回の今答えを待つ質問の記録があるときだけ、その選択肢を受け付ける。同じ `--reask` を 2 回打っても回の番号が変わらず、1 回目に返した質問への回答が通る | 前の回の記録（`hold` の前に答えた質問 2 を含む）で `include`・`exclude` は通らない。記録が無い・レーンの中の `--via chat` は、操作も記録もしない |
| `recover`（`include`） | 2 つの先頭を祖先に持つ M を、承認した 2 つの SHA を期待値にして 2 つの git ref へ送り、利用者の作業場所が停止のときのままなら fast-forward で進める | 設計 PR 側だけが手元より進んでいても、設計 PR の git ref のコミットが外れない。M の記録の後に中断すると、記録した M を送るところから続ける | 衝突すると何も送らず、利用者の作業場所のブランチと未コミットの変更が変わらない。照会の後に一方の先頭を古い祖先へ戻すと、push が拒まれ、どちらの git ref も変わらない。停止の後に手元へ足したコミットが M に入ると断る。3 つの履歴が分かれていても、作るマージのコミットは M の 1 つで、承認した一覧と一致する。手元に M が追跡するパスと同じ名前の無視対象のファイルがあると、上書きせずに止まり、`recovery_pushed` だけが残り、隔離したリポジトリも残る。ファイルを移した後の同じ `recover` が、リモートを照合せずに隔離したリポジトリの M で作業場所を進めて `recovery_applied` を残す。その間に片方のブランチが進んでいても断らない。`recovery_applied` の後に中断すると、隔離したリポジトリが無くても同じ `recover` が工程を打ち直し、残っていれば消してから打ち直す。`recovery_pushed` の後に設計 PR のブランチを M の祖先へ戻すと、手元を進めずに `recovery_applied` を記録して工程を打ち直し、打ち直した工程が新しい停止で質問 1 から問う |
| 宛先の固定 | 隔離したリポジトリの設定ファイルに `ndf-held` と `user.name`・`user.email` だけがある。認証と通信の設定は、設計書の「宛先の固定」の 5 の表のキーだけが、通信する git の環境変数で渡る | 利用者のリポジトリに `url.*.pushInsteadOf` があり、環境に `GIT_CONFIG_COUNT` があっても、`ls-remote --get-url` が承認した URL を返す | URL にトークンがあると、通信の前に断る。利用者の設定の `http.extraHeader` が設定ファイルに書かれない。リモートがリダイレクトを返すと、転送先へ送らずに止まる |
| `recover`（`exclude`） | 2 つの SHA を取得し、退避先が退避用のコミットを指し、スプリントブランチが戻し先になる | push の後に中断して打ち直すと、push を打たずに済んだと記録する | 退避先の名前の git ref が先にあれば push しない。push の URL が 2 つあれば断る。git の引数に URL が無い |

テストのリモートは一時ディレクトリの bare リポジトリにし、ネットワークに出ない。
