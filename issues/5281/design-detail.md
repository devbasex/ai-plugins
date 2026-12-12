# 振り返り・棚卸し: 成果が GitHub に残ったときだけ工程が終了になるの詳細設計（#5281）

元の設計書は [design.md](./design.md) です。パスは、断りの無いかぎり `plugins/ndf/` からの相対です。

## モジュールマップ

```text
plugins/ndf/
├── contracts/
│   ├── templates/
│   │   ├── retrospective.json        # ステップ context・check を足す
│   │   └── backlog-refinement.json   # ステップ apply を足す
│   ├── worker/kinds.json             # retrospective・backlog-refinement の指示
│   ├── causes/needs_key.json *       # 停止理由「キーが無い」
│   └── domains/ndf-files.json        # rank-decided.json と approvals.jsonl の行
├── src/ndf/
│   ├── progress/
│   │   ├── run.py                    # プランの工程にも環境変数を渡す
│   │   └── tickets_stage.py          # first_entered
│   └── domains/
│       ├── records/
│       │   ├── retro_check.py *      # ndf records retro-check
│       │   └── cli.py                # サブコマンドの登録
│       └── backlog/
│           ├── actions_decide.py     # 反映の対象の絞り込み・記録のキー・マイルストーンの判定（純粋）
│           ├── actions.py            # 書き込み・書いた後の確かめ・apply-conflicts.json
│           ├── issues_gh.py          # まとめ読み・タイムライン・set_milestone の応答
│           ├── issues_redmine.py     # まとめ読み・対象バージョンの履歴
│           └── cli.py                # --unattended
├── docs/contracts/{commands,files,exit-codes}.md
├── skills/{progress-tracking,retrospective,backlog-refinement}/SKILL.md
├── skills/development-workflow/references/approval-answer.md
└── tests/{domains/records/test_retro_check.py *, domains/backlog/test_apply_actions.py, domains/backlog/test_issues_cli.py, progress/test_backlog_handoff.py *}
```

依存の向きは次の表のとおりです。どれも一方向で、循環はありません。

| 依存する元 | 依存する先 |
| --- | --- |
| `progress/run.py` | `progress/tickets_stage.py` |
| `domains/records/retro_check.py` | `progress/tickets_stage.py`・`progress/store.py`・`domains/records/close_decide.py`・`domains/release/record_read.py`・`domains/release/record_decide.py` |
| `domains/backlog/cli.py` | `actions.py` |
| `actions.py` | `actions_decide.py`・`issues_gh.py`・`issues_redmine.py` |

分け方の理由: 確かめの判定は、GitHub を読む部分と純粋な判定に分けます。判定だけを入力の組で単体テストできるようにするためです。`retro_check.py` は `domains/records/close_release.py` と同じく、1 つのファイルにコマンドのエントリポイント・読み取り・判定を置きます。`domains/records/cli.py` は今 866 行あります。そのため、この設計では `retro-check` の本体を `retro_check.py` に置き、`cli.py` には `add_retro_check` を呼んでパーサーを登録する処理だけを足します（`close_release.add_close_release` と同じ形）。棚卸しは、今の分け方（決まりは `actions_decide.py`、書き込みは `actions.py`）に従います。

| パス | 種類 | 役割 1 文 | 依存する先 | クラスまたはモジュール | メソッドと最上位の関数 |
| --- | --- | --- | --- | --- | --- |
| `contracts/templates/retrospective.json` | 変更 | worker の前に `context`、後に `check` のステップを流す | 無し | 無し | 無し |
| `contracts/templates/backlog-refinement.json` | 変更 | worker の後に `apply` のステップを流し、計画の誤りは `rework`・`reapply` で 1 回だけ直す | 無し | 無し | 無し |
| `contracts/worker/kinds.json` | 変更 | 振り返りと棚卸しの worker への指示を変える | 無し | 無し | 無し |
| `src/ndf/progress/run.py` | 変更 | プランの工程にもステートマシンの ID と作業の保存先を渡す | `tickets_stage` | モジュール | `_run_step`（変更） |
| `src/ndf/progress/tickets_stage.py` | 変更 | 工程に初めて入った時刻を読む | `run_view` | モジュール | `first_entered`（新設） |
| `src/ndf/domains/records/retro_check.py` | 新設 | worker の結果と GitHub の状態を突き合わせる | `tickets_stage`・`store`・`close_decide`・`record_read`・`record_decide` | モジュール | `retro_check`・`add_retro_check`・`load_settings`・`closing_mode`・`read_result`・`classify`・`row_findings`・`retro_finding`・`evidence_finding`・`issue_referenced`・`verdict_findings`・`skipped_findings`・`read_states`・`write_context`（すべて新設） |
| `src/ndf/domains/records/cli.py` | 変更 | `retro-check` を登録する | `retro_check` | モジュール | `_parser`（変更。登録の 1 行） |
| `src/ndf/domains/backlog/actions_decide.py` | 変更 | 反映の対象の `changes`・記録のキー・マイルストーンの扱いを決める | `model` | モジュール | `target_changes`・`unattended_gate`・`unattended_move`・`milestone_action`・`reschedule_key`・`history_result`・`empty_plan_error`・`undecided`・`Wrote`・`Held`・`Rules`・`approval_errors`・`approval_id`・`approval_row`・`changed_before`・`written_part`（新設）、`journal_key`・`diff`・`after_write`・`Diff`（変更） |
| `src/ndf/domains/backlog/actions.py` | 変更 | 書き込み・マイルストーンの付与の確かめ・記録・止めた Issue の書き出し | `actions_decide`・`issues_gh`・`issues_redmine` | `Journal`・モジュール | `apply_actions`・`reschedule`・`_one`・`create`（変更）、`recheck_recorded`・`confirm_milestones`・`write_conflicts`・`write_undecided`・`held_items`・`planned_keys`・`Journal.put_verified`・`Journal.put_check`・`Journal.put_decided`・`Approvals`（新設） |
| `src/ndf/domains/backlog/plan_decide.py` | 変更 | 決めた移動の候補と、算出し直した候補を照合する。`needs_decision` の付いた移動を保留にする | `rank_decide` | モジュール | `changed_candidates`・`stale_moves`（新設）、`check`・`_holds`（変更） |
| `src/ndf/domains/backlog/rank_decide.py` | 変更 | 移動の候補に、一緒に移さない依存先の一覧を足す | `model` | モジュール | `premise_of`（新設）、`Board`・`_forward_item`・`_backward`（変更） |
| `src/ndf/domains/backlog/reparent.py` | 変更 | 付け直しの前に、承認のときの親と照らす | `actions` | モジュール | `apply`（変更） |
| `src/ndf/domains/backlog/issues_gh.py` | 変更 | Issue のまとめ読みとマイルストーンの履歴を読む | `adapters/github` | モジュール | `set_milestone`（変更）、`issues_by_numbers`・`milestone_events`・`find_created`（新設） |
| `src/ndf/domains/backlog/issues_redmine.py` | 変更 | チケットのまとめ読みと対象バージョンの履歴を読む | `adapters/redmine` | モジュール | `issues_by_numbers`・`version_events`（新設） |
| `src/ndf/domains/backlog/cli.py` | 変更 | `--unattended` を受け、結果を組む | `actions`・`plan_decide`・`rank_decide` | モジュール | `cmd_candidates`・`cmd_apply`・`cmd_rank`・`_save_rank`・`_checked_rank`（変更）、`current_rules`・`_unattended_outcome`・`_keyless_outcome`・`recorded_moves`（新設） |
| `contracts/causes/needs_key.json` | 新設 | 停止理由 `needs_key`（課題管理の API キーが無い。終了コードは `precondition`、ルートは `conductor`、再試行なし） | 無し | 無し | 無し |
| `contracts/domains/ndf-files.json`・`docs/contracts/files.md` | 変更 | 決定に使う順位の記録 `backlog-rank-decided`（`<repo>/rank-decided.json`。ほかの項目は `backlog-rank` と同じ）と、承認の記録 `backlog-approvals`（`<repo>/approvals.jsonl`。追記だけの行の記録。ほかの項目は `backlog-journal` と同じ）の行を足す | 無し | 無し | 無し |
| `docs/contracts/commands.md`・`docs/contracts/exit-codes.md` | 変更 | `ndf records retro-check`・`ndf issues apply --unattended`・`ndf issues rank --decided` の引数と結果、停止理由 `needs_key` を載せる | 無し | 無し | 無し |
| `skills/progress-tracking/SKILL.md`・`skills/retrospective/SKILL.md`・`skills/backlog-refinement/SKILL.md` | 変更 | 工程のプランでは、閉じるのは振り返りの worker、反映はプランのステップと定める | 無し | 無し | 無し |
| `skills/development-workflow/references/approval-answer.md` | 変更 | `ndf progress wait` の結果の表に、棚卸しの止まりを `backlog-refinement` の手順へ渡す行を足す | 無し | 無し | 無し |
| `tests/domains/records/test_retro_check.py` | 新設 | `retro-check` の判定を縛る | `retro_check` | 無し | 無し |
| `tests/domains/backlog/test_apply_actions.py`・`tests/domains/backlog/test_issues_cli.py` | 変更 | `--unattended` とマイルストーンの付与を縛る | `actions`・`cli` | 無し | 無し |
| `tests/progress/test_backlog_handoff.py` | 新設 | 決定待ちの止まりが conductor へ届き、打ち直しが `apply` から続くことを縛る | `progress/invoke.py`・`progress/run.py` | 無し | 無し |

## 振り返りのプラン

満たす決定: 決定 1、決定 5、受け入れ条件 1・5

分け方の理由: 作業の保存先は、設計書のとおり環境変数 `NDF_STEP_WORK_DIR` で渡します。テンプレートの値で渡さないのは次の理由です。今の実装では、テンプレートの値は `progress/invoke.py` の `FILL_SOURCES` と `template_values` が埋めます。この 2 つは、この設計が触るファイルに含まれません。一方、プランのステップは `ndf plan` のプロセスの環境変数を受け継ぎます。`core/plan/steps.py` の `subprocess.Popen` は、`env` を省くか、`os.environ` に足して渡すためです。worker の作業の保存先は、工程のステップの保存先（`run.py` の `step_dir`）と同じディレクトリです。

この設計では、worker は次の 3 組の値を使います。

| 用途 | 値 |
| --- | --- |
| 閉じた時期の分類 | 工程「振り返り」に初めて入った時刻 |
| 振り返りの投稿 | 今回の実行の印（ステートマシンの ID） |
| 閉じ方の判定 | 記録の PR と閉じ方 |

これらを worker に推測させず、`retro-check` と同じ関数で求めた値をファイルで渡すため、worker の前に `context` のステップを置きます。設計書の「worker への指示にも同じ値を載せる」を、工程の定義（スプリントを作った時点のコピーで進む）を変えずに満たす形です。

### 定義の変更

このプランは関数を持たないので、ステップの定義だけを示します。

```json
{"id": "context", "run": ["ndf", "records", "retro-check", "--context"]},
{"id": "work", "run": ["{{worker}}", "retrospective"]},
{"id": "check", "run": ["ndf", "records", "retro-check"], "resume": "work"}
```

| 変える箇所 | 変える前 | 変えた後 |
| --- | --- | --- |
| `steps` | `work` だけ | `context` → `work` → `check`。`check` に `resume: work` を書き、確かめで止まった工程の打ち直しを worker から始める（指定が無いと `check` だけを流し直す） |
| `params` | `repo`・`worker` | 変えない（作業の保存先は環境変数で渡す） |
| `summary` | worker が振り返りを残す | worker が投稿とクローズを行い、スクリプトが GitHub の状態で確かめる |

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| ステップ `context` | 値を決められない | 作業の保存先かステートマシンの ID が環境変数に無い・閉じ方を決められない | `retro_check.load_settings` | 止める | `stopped`（`invalid`）。プランが止まり、工程の理由に要約が載る | 何も書かない。打ち直せる |
| ステップ `check` | 確かめが通らない | 「`retro_check`」の節の表 | `retro_check.retro_check` | 止める | `stopped`（`incomplete`・`invalid`・`infra_wait`） | 何も書かない。worker から打ち直せる |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| テンプレートの `retrospective` | `ndf route render` で組んだプランが `context`・`work`・`check` の順に並ぶ | 無し | 無し |

## 振り返りの作業の定義

満たす決定: 決定 1、受け入れ条件 1〜6

分け方の理由: 指示の文は `kinds.json` の `summary` だけが持ちます。値は `context` のステップが書いた `retro-context.json` から読ませ、指示の文に値を埋めません。工程の入力は工程の定義が決め、その定義を変えないためです（決定 5）。

### 定義の変更

| 項目 | 変える前 | 変えた後 |
| --- | --- | --- |
| `summary` | 振り返りを残す | 作業の保存先の `retro-context.json` を読み、振り返りを `retro_pr` の PR（`retro_on_issue` が真で Issue が 1 件ならその Issue でもよい）へ今回の実行の印つきで投稿し、各 Issue の本文に `振り返り: <retro_url>` の行を足し、閉じ方に従って Issue を閉じ（`closing` が `none` なら閉じない）、`retro-result.json` を書く。同じ印のコメントが投稿先にあり、書き手が自分（`gh api user` のログイン）なら、投稿せずにその URL を使う |
| `outputs` | `[]` | 変えない（`retro_url` は `check` のステップが `outputs` へコピーする） |
| `optional_outputs` | `["retro_url"]` | 変えない |

`retro-context.json` の形（`write_context` が書く）:

| キー | 値 |
| --- | --- |
| `machine_id` | ステートマシンの ID。振り返りのコメントに入れる印 `<!-- ndf-retro: <ID> -->` の値 |
| `first_entered` | 工程「振り返り」に初めて入った時刻（ISO 8601）。閉じた時期の分類に使う |
| `record_pr` | 記録の PR の番号。文脈の `release_pr`、無ければ `pr`（設計書の「`ndf records retro-check`」の読む元の表の「記録の PR」と同じ）。閉じる判定の記録を読む PR |
| `retro_pr` | 振り返りを投稿する PR の番号。GitHub で管理するリポジトリでは `record_pr` と同じ。Redmine で管理するリポジトリでは文脈の `pr`（スプリントの PR）で、`release_pr` があっても使わない |
| `retro_on_issue` | Issue が 1 件のとき、その Issue へ投稿してよいか。GitHub では真、Redmine では偽 |
| `release_bundle` | まとめの PR の番号。無ければ null |
| `closing` | `command`・`manual_record`・`bundle`・`skipped_deploy` のどれか（設計書の閉じ方の 4 つ）。Redmine で管理するリポジトリでは `none`（worker は閉じず、理由・条件・根拠を結果へ書く。スプリントを閉じるのは今と同じく工程の外） |
| `issues` | スプリントの Issue の番号の並び |

Redmine で管理するリポジトリでは、投稿先とクローズを今の扱いに固定します。今の工程の終わりの確かめ（`tickets_stage.retro_gap`）は、`retro_url` が文脈の `pr` のコメントを指すかを確かめ、チケットへの注記（`records.retro_notes`）も同じ `pr` を使います。`release_pr` を優先すると、worker が本番の PR へ正しく投稿しても、この確かめで止まるためです。

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| 作業の定義 `retrospective` | `ndf worker` の指示の組み立てが `summary` を載せる（文言は照合しない。指示に含む入力のキーだけを見る） | 無し | 無し |

## 成果の確かめ `ndf records retro-check`

満たす決定: 決定 1、決定 5、受け入れ条件 1〜6・10

分け方の理由: 判定は純粋な関数に分けます。`classify`・`row_findings`・`evidence_finding`・`issue_referenced`・`closing_mode` です。GitHub の読み取りは、`read_states` と `retro_check` の中の 1 か所に集めます。閉じてよいかの判定は、コマンドで閉じる実行では `close_decide.close_verdict` を、デプロイを飛ばした実行では `close-check` と同じ `close_decide.verdict` を呼び、同じ規則を 2 か所に持ちません（設計書「GitHub を読む回数」）。デプロイを飛ばした実行で `close_verdict` を使わないのは、リリース記録が無く、`close_verdict` で判定し直せないためです。工程に初めて入った時刻は `tickets_stage.first_entered` だけが求め、`context` と `check` の両方がこれを呼びます。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `first_entered` | `src/ndf/progress/tickets_stage.py` | 新設 | `(v: View, stage: str) -> Optional[datetime]` | 工程の行の最初の `STARTED` の事象の `entered_at`（無ければ事象の時刻）を返す |
| `_run_step` | `src/ndf/progress/run.py` | 変更 | 変えない | 工程のステップには、コマンドを直接打つもの（スクリプトの工程。定義の `call` が `ndf.script`、`invoke.SCRIPT`）と、プランのテンプレートを `ndf plan` で流すもの（プランの工程。`call` が `ndf.plan`、`invoke.PLAN`）がある。今はスクリプトの工程にだけ `env_extra` で `NDF_MACHINE_ID` を渡している。この分岐に、プランの工程のときも `NDF_MACHINE_ID` と `NDF_STEP_WORK_DIR`（`step_dir` の値）を `env_extra` に足す分岐を加える |
| `add_retro_check` | `src/ndf/domains/records/retro_check.py` | 新設 | `(sub: Any) -> None` | `retro-check` のパーサー（`--result`・`--machine`・`--context`）を登録する |
| `retro_check` | 同上 | 新設 | `(args: argparse.Namespace, root: Path) -> dict[str, Any]` | `--context` なら `write_context` を、ほかは確かめを行い、結果 JSON を返す |
| `load_settings` | 同上 | 新設 | `(root: Path, machine: Optional[str]) -> Settings` | ステートマシンと `.ndf/project.json` から判定に使う値を読む。管理先が Redmine なら、`retro_pr` を文脈の `pr`、`retro_on_issue` を偽、`closing` を `none` にし、`closing_mode` を呼ばない |
| `closing_mode` | 同上 | 新設 | `(context: Mapping[str, Any], target: Optional[str], store_kind: Optional[str], deploy_skipped: bool) -> str` | 閉じ方を上から順に決める（設計書の 1〜4）。`deploy_skipped` は、`load_settings` がステートマシンの工程「デプロイ」の行が飛ばした状態かを読んで渡す |
| `write_context` | 同上 | 新設 | `(settings: Settings, work_dir: Path) -> Path` | `retro-context.json` を書く |
| `read_result` | 同上 | 新設 | `(path: Path) -> Retro` | `retro-result.json` を読み、設計書の「振り返りの worker が書く結果」の形（`retro_url` と、`closing` の行ごとの `issue`・`result`・`reason`・`condition`・`evidence`。`result` は 4 つの値のどれかで、値ごとに必須の項目がある）かを確かめる。ファイルが無いか形が違えば、下の異常系の表のとおり止める |
| `read_states` | 同上 | 新設 | `(hub: GitHub, numbers: Sequence[int]) -> dict[int, IssueState]` | 全 Issue の本文・状態・閉じた時刻を `gh api graphql` 1 回で読む |
| `classify` | 同上 | 新設 | `(closed_at: datetime, entered: datetime) -> str` | 閉じた時刻が入った時刻より後なら `closed`、同じか前なら `already_closed` |
| `row_findings` | 同上 | 新設 | `(retro: Retro, states: Mapping[int, IssueState], settings: Settings) -> list[Finding]` | 結果の行と GitHub の状態の食い違いを、設計書の確かめの表の順に挙げる（`evidence` の中身と閉じる判定を除く） |
| `issue_referenced` | 同上 | 新設 | `(body: str, number: int) -> bool` | 本文に `#<番号>` の完全な参照がある（直前が英数字でなく、直後が数字でない） |
| `retro_finding` | 同上 | 新設 | `(comment: Comment, settings: Settings, viewer: Viewer) -> Optional[str]` | 振り返りのコメントが決まった場所にあり、今回の実行の印を持ち、書き手がこの実行の書き込み主体（`hub.viewer()` のアカウント）であるかを確かめ、通らなければ理由を返す |
| `evidence_finding` | 同上 | 新設 | `(comment: Comment, issue: int, settings: Settings, trusted: bool) -> Optional[str]` | 根拠のコメントが、信用する書き手のもので、この実行のこの Issue のものかを確かめ、通らなければ理由を返す。`trusted` は呼び手が `hub.trusts_strict` で求める |
| `verdict_findings` | 同上 | 新設 | `(retro: Retro, views: Mapping[int, Mapping[str, Any]], retro_at: str, settings: Settings, conditions: Mapping[str, Condition]) -> list[Finding]` | コマンドで閉じる実行で、`closed`・`not_closed` の Issue を `close_verdict` にかけ直す。`views` は `retro_check` が `read_with_map` を 1 回呼んで得た Issue ごとの記録、`retro_at` は読み済みの振り返りのコメントの投稿時刻 |
| `skipped_findings` | 同上 | 新設 | `(retro: Retro, record: Optional[Mapping[str, Any]], settings: Settings, conditions: Mapping[str, Condition]) -> list[Finding]` | デプロイを飛ばした実行で、`closed`・`not_closed` の Issue を `close-check` のデプロイを飛ばした実行の判定（`close_decide.verdict`）にかけ直す。`record` は、`retro_check` が記録の PR から読んだ、`state_machine` がこの実行の ID のリリース後テストの記録（無ければ None）。`state_machine` が違う記録は渡さない |

`verdict_findings` は、`close_verdict` の `retro_after` を、`retro_at` が Issue の記録の最後のリリース記録の時刻（`views[n][record_read.RELEASED_AT]`）より後かで決めます。記録の時刻が無ければ偽です。今の `close_release._retro_after` と同じ比べ方で、振り返りへのリンクがあることだけでは真にしません。リリース記録より前の振り返りを根拠に閉じた Issue を通さないためです。振り返りのコメントは `retro_finding` のために読み済みなので、投稿時刻のために GitHub を読み直しません。

`Settings`・`Retro`・`IssueState`・`Comment`・`Finding` は同じファイルの `NamedTuple` です（「内部のデータと定数」）。

- `first_entered`
  - 事後条件: 打ち直しで工程の行に開始の事象が増えても、返す値は変わらない
- `retro_check`
  - 事前条件: `--context` 以外では、`--result` を省けば `NDF_STEP_WORK_DIR` の `retro-result.json` を読む
  - 事後条件: 通れば `outputs.retro_url` に結果のファイルの `retro_url` が入り、`items` に Issue ごとの結果・理由・条件・根拠が入る
  - 副作用: GitHub の読み取り（「GitHub を読む回数」の表のとおり）。書き込みはしない
- `write_context`
  - 副作用: 作業の保存先にファイルを 1 つ書く（同じ内容で上書きする）

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `load_settings` | ステートマシンを決められない | `--machine` も `NDF_MACHINE_ID` も無い・ID のスプリントが無い | エントリポイント | 止める | `stopped`（`invalid`）、終了コード 1 | 無し。値を渡して打ち直せる |
| `load_settings` | 閉じ方か記録の PR を決められない | 設定のファイルが読めない・`release_pr`・`pr`・`release_bundle` のどれも無い | `closing_mode` の前 | 止める（どちらの閉じ方にも倒さない） | `stopped`（`invalid`）。読めなかった値を理由に載せる | 無し。設定を直して打ち直せる |
| `load_settings` | 工程に入った時刻が無い | 工程「振り返り」を始めていない | `first_entered` が None | 止める | `stopped`（`invalid`） | 無し |
| `read_result` | 結果のファイルが無い・形が違う・`retro_url` が無い | worker が書かなかった | エントリポイント | 止める | `stopped`（`incomplete`）。「振り返りが投稿されていない」 | 無し。worker から打ち直す |
| `row_findings` | 確かめが通らない | 設計書の確かめの表の各行 | 判定 | 止める | `stopped`（`incomplete`）。番号・理由・閉じた時刻を `items` に載せる | 無し。Issue は開き直さない |
| `retro_finding` | 振り返りが通らない | 印が無い・決まった場所でない・書き手がこの実行の書き込み主体でない | 判定 | 止める | `stopped`（`incomplete`）。「振り返りが投稿されていない」と通らなかった項目 | 無し。worker から打ち直す |
| `evidence_finding` | 根拠が通らない | 削除・別のリポジトリ・別の実行・別の Issue・信用しない書き手 | 判定 | 止める | `stopped`（`incomplete`）。番号と通らなかった項目 | 無し |
| `evidence_finding` の前 | 書き手の権限が分からない | `record_read.PermissionUnknown`（`hub.trusts_strict`） | 書き手の照会 | 止める | `stopped`（`infra_wait`） | 無し。打ち直すと読み直す |
| `read_states`・コメントの読み取り | 読めない | 通信の失敗・API の上限 | `GitHubError` | 止める（根拠の誤りと分ける） | `stopped`（`infra_wait`）。`retry_after` があれば載せる | 無し。打ち直すと読み直す |
| `verdict_findings` | 記録の作成者の権限が分からない | `record_read.PermissionUnknown` | `read_with_map` | 止める | `stopped`（`infra_wait`） | 無し |
| `retro_check` | 管理先が Redmine | 設定 | エントリポイント | GitHub を読まずに `ok` | `ok`。`outputs.retro_url` に結果のファイルの値をコピーする | 無し。工程の終わりの `retro_gap` が確かめる |

`load_settings` で閉じ方を決められないとき `invalid` にするのは、設計書の決めた扱いです。工程に入った時刻が無いときの `invalid` は、この詳細設計で決めました。時刻が無いと閉じた時期を分けられず、どちらかに倒すと worker との分類の食い違いを見逃すためです。

### 分岐の条件と結果

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `closing_mode` | `deploy_skipped` が真 | `skipped_deploy`（下の行より先に当てる） |
| `closing_mode` | 上に当たらず、`release_bundle` があり `release_pr` が無い | `bundle` |
| `closing_mode` | 上の 2 つに当たらず、`approval.target` が `production_pr` で `release.version_store.kind` が `none` でない | `manual_record` |
| `closing_mode` | どれでもない | `command` |
| `evidence_finding` | `trusted` が偽 | 「根拠の記録の書き手を信用できない」（下の行より先に当てる） |
| `evidence_finding` | コメントが `VERIFICATION_MARK` を持つ | 記録の `version`（単位が 2 つ以上なら `unit` も）が `product_version` と同じで、`issues` に番号が整数で含まれれば通す |
| `evidence_finding` | コメントが `## リリース記録` の見出しを持つ | 「対象のバージョン: <値>」が `product_version` と同じで、`issue_referenced` が真なら通す |
| `evidence_finding` | コメントがその Issue に付き、文脈に `product_version` が無い | 投稿の時刻が、工程「デプロイ」（工程「デプロイ」を飛ばした実行では「リリース後テスト」）に初めて入った時刻より後なら通す |
| `evidence_finding` | 上のどれにも当たらない | 「根拠の記録がこの実行のものでない」 |

| `retro_finding` | 書き手のアカウントが `hub.viewer()` と同じで、印と場所が合う | 通す |
| `retro_finding` | 書き手が違う（同じ印を持つ他人のコメント） | 「振り返りが投稿されていない」 |

根拠の記録の書き手は、今の記録の読み手（`read_with_map`）と同じ信頼判定（`hub.trusts_strict`。write 以上の権限か OWNER）で確かめます。3 種類の根拠のどれも、書き手を信用できなければ通しません。振り返りのコメントは、権限ではなく、この実行の書き込み主体と同じアカウントかで確かめます。worker と `retro-check` は同じプランのプロセスの認証で GitHub を使うので、worker が書いたコメントの書き手は `hub.viewer()` と同じになるためです。

- 繰り返しの終わる条件: 根拠の URL は重複を除いた集合を 1 回ずつ読む。振り返りのコメントと同じ URL は読み直さない
- 計算量の注意: GitHub の呼び出しは、Issue の数によらない次の和になる。状態の読み取り 1 回、振り返りのコメント 1 回、書き込み主体の読み取り（`hub.viewer()`）1 回、違う根拠の URL の数、根拠の書き手の権限の照会（違う書き手ごとに 1 回。同じ `GitHub` のインスタンスを `read_with_map` と共有するので、記録の書き手と同じなら照会し直さない）。コマンドで閉じる実行で `closed` か `not_closed` があれば、`read_with_map` の 1 回の呼び出しの分（設計書「GitHub を読む回数」の内訳）を足す。デプロイを飛ばした実行で `closed` か `not_closed` があれば、記録の PR のコメントの一覧（100 件ごとに 1 回）と、その書き手の権限の照会の分を足す

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `Settings` | 型（`machine_id`・`repo`・`issues`・`record_pr`・`retro_pr`・`retro_on_issue`・`bundle_pr`・`entered`・`deploy_entered`・`product_version`・`unit`・`closing`） | `retro_check.py` | 無し |
| `Retro` | 型（`retro_url`・`closing` の行の並び） | 同上 | 無し |
| `RESULTS` | 定数 | 同上 | `("closed", "already_closed", "not_closed", "failed")` |
| `RETRO_MARK` | 定数 | 同上 | `"<!-- ndf-retro: {} -->"` |
| `RESULT_FILE`・`CONTEXT_FILE` | 定数 | 同上 | `"retro-result.json"`・`"retro-context.json"` |
| `WORK_DIR_ENV` | 定数 | `src/ndf/progress/run.py`（`retro_check.py` はここから import する） | `"NDF_STEP_WORK_DIR"` |

`WORK_DIR_ENV` は書く側の `run.py` に置き、読む側は同じ定数を import します。同じ名前を 2 か所の文字列リテラルに持たないためです。

### ログと記録の出力

| 関数 | 出すもの | レベルまたは書き先 | 出さないもの |
| --- | --- | --- | --- |
| `retro_check` | Issue ごとの結果・理由・条件・根拠の URL、閉じる判定をし直さない実行（`manual_record`・`bundle`）では「中身は判定し直していない」の注記 | 結果 JSON の `items` | コメントの本文 |
| `retro_check` | `retro_url` | 結果 JSON の `outputs` | 無し |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `first_entered` | `tickets_stage.entered` | `grep -n "def entered" progress/tickets_stage.py` | 使えない。最後の開始の事象を読むので、打ち直すと値が変わる。同じファイルに並べ、`event_payload` の読み方は共有する |
| `read_states` | `domains/backlog/issues_gh._graphql_pages` | `grep -n "_graphql_pages" domains/backlog/issues_gh.py` | 使えない。`domains/backlog` の非公開の関数で、`records` から import すると依存が増える。問い合わせの組み立てだけを新設する |
| `verdict_findings` | `record_read.read_with_map`・`close_decide.close_verdict` | `grep -n "def read_with_map\|def close_verdict"` | 使う。`ensure` は渡さない |
| `skipped_findings` | `close_decide.verdict`（`close-check` が `--verification`・`--skipped-deploy` の経路で使う判定） | `grep -n "def verdict" domains/records/close_decide.py` | 使う。`close_verdict` は使わない。デプロイを飛ばした実行にはリリース記録が無く、`close_verdict` で判定し直せないため |
| `evidence_finding` | `record_decide.VERIFICATION_MARK` | `grep -n VERIFICATION_MARK domains/release/record_decide.py` | 使う |
| `add_retro_check` | `close_release.add_close_release` | `grep -n "def add_close_release"` | 形を合わせる（登録の関数を同じファイルに置く） |
| `closing_mode` | `core/branch_strategy.py` の `Strategy.version_store` | `grep -rn "version_store" src/ndf/core` | 使う。`load_settings` が設定を読み、`closing_mode` には値だけを渡す |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `first_entered` | 開始の事象が 2 つある行で、最初の事象の時刻を返す | `entered_at` が無い事象は事象の時刻 | 開始の事象が無ければ None |
| `closing_mode` | 4 つの閉じ方を返す | `release_bundle` と `release_pr` の両方がある実行は `bundle` にしない。工程「デプロイ」を飛ばした実行は、設定が `production_pr` でも `skipped_deploy` にする | 設定が読めないと止まる |
| `skipped_findings` | 記録の `issues` の行が合格なら、`closed` の Issue を通す | リリース後テストの記録が無いときは、`close-check` に記録を渡さないときと同じ判定になる | 閉じてよいと判定されない Issue の `closed`・閉じてよいと判定される Issue の `not_closed` で止まる。`close_verdict` を呼ばない |
| `load_settings`・`write_context` | GitHub では `retro_pr` が `record_pr`（`release_pr` があればそれ）と同じ | Redmine で `pr` と `release_pr` が違う実行では、`retro_pr` が `pr`、`retro_on_issue` が偽、`closing` が `none` になり、その `pr` へ投稿した `retro_url` を今の `retro_gap` が通す | 無し |
| `classify` | 後なら `closed` | 同じ時刻は `already_closed` | 無し |
| `row_findings` | 全行がそろい状態と一致すれば空 | Issue が 1 件で、振り返りがその Issue のコメントでも通る | 行の欠け・辿る行（各 Issue の本文の末尾に足す `振り返り: <retro_url>` の行）の欠け・`not_closed` の欄の欠け・CLOSED の `not_closed`・OPEN の `closed`・分類の違い・`failed` の行で、番号を持って止まる |
| `issue_referenced` | `#12` を含めば真 | `#123` だけなら `#12` に偽、`a#12` は偽 | 無し |
| `retro_finding` | この実行の書き込み主体が書いた印付きのコメントが通る | 同じ印のコメントが 2 つあり、片方だけが書き込み主体のもの | 他人が書いた同じ印のコメントを `retro_url` にすると止まる |
| `evidence_finding` | 信用する書き手の 3 種類の根拠が通る | 単位が 2 つ以上のとき `unit` の違いで止まる | 別のバージョン・別の Issue・別のリポジトリ・コメントでない URL・write の権限を持たない書き手の記録で止まる |
| `verdict_findings` | 閉じてよい Issue の `closed` が通る | 振り返りがリリース記録より前の時刻なら、リンクがあっても `retro_after` を偽にする | 閉じてよい Issue の `not_closed`、閉じてよくない Issue の `closed` で止まる |
| `retro_check`（読み取りの回数） | `read_with_map` を 1 回だけ呼ぶ | 対応の記録の有無で読み取りの回数が変わる。根拠の書き手が記録の書き手と同じなら権限を照会し直さない | 無し |
| `retro_check` | 通れば `outputs.retro_url` を返す | 管理先が Redmine なら GitHub を読まずに `ok` | 結果のファイルが無い・通信の失敗（`infra_wait`）・ID が無い（`invalid`） |

## 棚卸しのプラン

満たす決定: 決定 2、決定 5、受け入れ条件 7〜9

分け方の理由: 計画のファイルの場所は、振り返りと同じく作業の保存先（`NDF_STEP_WORK_DIR`）の `backlog-plan.json` にします。テンプレートの値を使わない理由は「振り返りのプラン」と同じです。`--plan` を必須のままにして、プランのステップで環境変数を引数へ展開する形は採りません。`ndf plan` は引数をシェルで展開しないためです。代わりに、`ndf issues apply` は `--plan` を省いたときに `NDF_STEP_WORK_DIR/backlog-plan.json` を読むようにします。

### 定義の変更

```json
{"id": "work", "run": ["{{worker}}", "backlog-refinement"]},
{"id": "apply", "run": ["ndf", "issues", "apply", "--unattended"], "on_cause": {"invalid": "rework"}, "next": "end"},
{"id": "rework", "run": ["{{worker}}", "backlog-refinement"]},
{"id": "reapply", "run": ["ndf", "issues", "apply", "--unattended"]}
```

`limit` は書きません。`reapply` から戻るルートが無く、プランは必ず終わるためです（設計書「打ち直しの開始位置」）。

| 変える箇所 | 変える前 | 変えた後 |
| --- | --- | --- |
| `steps` | `work` だけ | `work` → `apply` → 終わり。`apply` が `invalid` で止まったときだけ `rework` → `reapply` へ進む。ほかの止まりと、`reapply` の `invalid` は conductor へ返り、打ち直しは止まったステップ（`apply` か `reapply`）から始まる |
| `summary` | 整理を提案する | worker が反映の計画を書き、スクリプトが反映して結果を照合する |

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| ステップ `apply` | 計画のファイルが無い・形が誤っている | worker が書かなかった・誤って書いた | `cli.cmd_apply` の `invalid` | `rework` へ 1 回だけ進む | `reapply` も通らなければ `stopped`（`invalid`）。プランが止まり、工程の理由に要約が載る | 何も書かない。conductor が計画を直すと、`reapply` から打ち直せる |
| ステップ `apply` | 反映が済まない | 「棚卸しの反映」の節の表 | `cli.cmd_apply` | 止める | `stopped`（`incomplete`・`needs_key`） | 記録で 2 度書かない。打ち直せる |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| テンプレートの `backlog-refinement` | 組んだプランで、`apply` が通ると `rework` を流さずに終わる | `transition_decide.decide` に `apply` の `incomplete` を渡すと conductor へ返って終わり、`invalid` を渡すと `rework` へ進む | 開始点が `work` でも `apply` でも、`invalid` が 2 回続くと `invalid` で終わり、`rework` は 1 回しか流れない |
| 工程の打ち直し（`invoke.plan_start`） | 決定待ちで止まった前の回の結果から、開始点が止まったステップ（`apply` か `reapply`）になる | 振り返りの `check` で止まった回は `work` になる | 無し |
| 止まりの受け渡し（`run._step_draft`・`run._failed_report`） | `needs_decision` の欠けが、種類・名前・理由のまま工程の失敗の結果に残り、`routes` に `retry` がある | `needs_decision` と `plan_conflict` の両方が残る | 無し |

この 3 行のテストは、子のプロセスを起動せず、関数に記録と結果を渡して確かめます。

## 棚卸しの作業の定義

満たす決定: 決定 2、受け入れ条件 7・9

分け方の理由: この設計では、worker への指示を、計画を初めて書くことと、形の誤った計画を直すことの 2 つに絞ります。計画の作り直しの規則（設計書「計画の作り直し」の 1〜5）は、conductor が読む手順書 `skills/backlog-refinement/SKILL.md` に置きます。`apply-conflicts.json` は新しく作るファイルで、`apply` が書き、conductor が読むようにします。

### 定義の変更

| 項目 | 変える前 | 変えた後 |
| --- | --- | --- |
| `work` | `調査` | `修正`（計画のファイルを書くため） |
| `summary` | 整理を提案する | 手順書のとおり区分を決め、作業の保存先の `backlog-plan.json` に反映の計画を書く。変更を持つ項目ごとに、候補の収集の結果の `metrics.rules` の一覧を見て、当たる「必ず人の承認が要る操作」の番号を `redlines` に書き（無ければ空の配列）、規則の版を表す値を `rules` にコピーする。既存の Issue の題と本文の書き換えが要れば、新しい文面を書かず、区分「要判断」の項目にして理由に、変える項目の名前・場所（見出しや箇条の順番）・直し方の説明を書く。題と本文の原文は引用しない。秘密の値に気づいたら、値を書かず、区分「要判断」の理由に書かれている場所だけを書く。反映はしない。計画のファイルがすでにあれば、前の反映が形の誤りで受け付けなかった計画なので、誤りだけを直す。変える Issue が 0 件なら `no_change_reason` を書く |

今の実装では、`work` の値は、worker への指示の先頭に作業の種類として載るだけで、書き込みを縛りません。載せるのは `progress/gate/entry.py` の `work_prompt` で、`spec["work"]` をそのまま載せます。計画のファイルを書く作業なので、指示の先頭が実際の作業と合うように `修正` にします。

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| 作業の定義 `backlog-refinement` | 指示の組み立てが入力のキー `issues` を持つ | 無し | 無し |

## 棚卸しの反映 `ndf issues apply`

満たす決定: 決定 2、決定 3、決定 4、受け入れ条件 7〜9

この節の区分と扱いの名前は、今の手順書 `skills/backlog-refinement/SKILL.md` にあるものを使います。この設計で変えるのは、区分「要判断」を題・本文の書き換えと秘密にも使うことと、「conductor が決める項目」を新しく作ることです。棚卸しの計画の各項目には区分が付き、マイルストーンの移動（`reschedule`）の候補には扱いが付きます。

| 名前 | 意味 |
| --- | --- |
| 区分「やらない」 | Issue は成り立つが、抱える費用が直す費用を下回るので、理由と再検討条件を添えて閉じる |
| 区分「要判断」 | 無人の実行では決めきれなかったか、題・本文の書き換えや秘密のために conductor の判断が要る。反映せず、conductor が理由を読んで決める |
| 扱い「自動」 | 順位の算出（`ndf issues rank`）が、承認なしで移してよいとした前倒し |
| 扱い「承認」 | 移すのに承認が要る前倒し |
| 扱い「承認済み」 | `rank --approved` で承認を渡して算出し直した前倒し |
| conductor が決める項目 | 無人の実行で反映しなかった変更（区分「やらない」「要判断」・承認が要る移動・題と本文の書き換え・Issue の起票（`create`）・親 Issue の付け直し（`reparent`）・マイルストーンの付与がほかの人の変更とぶつかった競合）。結果の値は `needs_decision`。すべてに決定が付くまで工程は終了にならない（設計書「conductor が決める手順」） |

分け方の理由: 反映の対象の `changes` を作る関数を `target_changes` 1 つにします。書き込み・反映の記録（`journal.json`）の行を引く操作キーの算出・前の実行で反映済みの Issue の読み直し・Redmine の API キーを持たない実行の照合は、すべてこの関数を通します（設計書「無人の実行で反映しない変更」）。そのため `journal_key` のシグネチャを変え、元の `act` ではなく反映の対象の `changes` を受けます。`reschedule` の記録のキーは、`actions` と同じ関数の中で作ると入力の形が違うので、`reschedule_key` を分けます。マイルストーンの付与の判定（`milestone_action`）と、履歴を読んだ結果の判定（`history_result`）は純粋な関数にします。GitHub と Redmine の違いは、 `issues_gh`・`issues_redmine` の読み取りに閉じ込めます。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `Diff` | `src/ndf/domains/backlog/actions_decide.py` | 変更 | フィールド `milestone: Optional[MilestoneChange] = None` を足す | 書く差分にマイルストーンの付与と解除を持たせる。フィールドの None は「変えない」、`MilestoneChange(to=None)` は「外す」を表す |
| `target_changes` | 同上 | 新設 | `(act: dict[str, Any], unattended: bool) -> tuple[dict[str, Any], list[str]]` | 反映の対象の `changes` と、無人の実行で conductor へ残した理由の項目の名前を返す。無人の実行で `changes` が `title` か `body` を持てば、空の `changes` と、持っていた項目の名前（`title`・`body`）を返す。それ以外は元の `changes` の全体を返す |
| `unattended_gate` | 同上 | 新設 | `(act: dict[str, Any]) -> Optional[str]` | 無人の実行で、Issue を読む前に conductor へ残すと決まる理由。`redlines` が空でない項目は、区分によらず「人の承認が要る操作に当たる」と番号を返す。区分「やらない」（`approved` によらない）と「要判断」は理由の文、ほかは None |
| `unattended_move` | 同上 | 新設 | `(entry: Mapping[str, Any], holds: Collection[int]) -> bool` | `reschedule` の 1 件を無人の実行で移してよいか。扱いが「自動」の前倒しで、番号が `holds` に無いものだけが真 |
| `journal_key` | 同上 | 変更 | `(repo: str, act: dict[str, Any], changes: Mapping[str, Any]) -> str` | 反映の対象の `changes` と計画の `updated_at`・`digest` からキーを作る |
| `reschedule_key` | 同上 | 新設 | `(repo: str, entry: Mapping[str, Any], origin: Optional[str]) -> str` | `reschedule` の移す先と移す元からキーを作る |
| `milestone_action` | 同上 | 新設 | `(now: Optional[str], planned: Optional[str], expected: Optional[str] = None) -> str` | 付与（`assign`）・`unchanged`・失敗（`moved`）のどれかを返す。`planned` の None は解除を表し、`expected` があるときだけ渡す。`expected`（`milestone_from`）は、記録に競合の行がある Issue でだけ呼び手が渡し、今の値と同じなら `assign` を返す |
| `diff` | 同上 | 変更 | 変えない | `changes.milestone` があれば `milestone_action` の結果に従い `Diff.milestone` を埋める |
| `after_write` | 同上 | 変更 | 変えない | 書いた後の課題にマイルストーンを含める |
| `history_result` | 同上 | 新設 | `(events: Sequence[MilestoneEvent], read_at: str, wrote: Wrote) -> str` | 履歴の中から NDF 自身の付与を 1 つに特定し、その前後にほかの者の変更があったかを返す（`applied`・`moved_by_other`・`unknown`） |
| `empty_plan_error` | 同上 | 新設 | `(plan: Mapping[str, Any]) -> Optional[str]` | 計画の項目が 0 件で `no_change_reason` が無いときの理由。`decided` の行も項目に数える |
| `proposal_digest` | 同上 | 新設 | `(section: str, entry: Mapping[str, Any]) -> str` | 元の計画の項目の全体（付与の競合では記録の判断材料）から、決定を結び付ける要約値を作る。`reschedule` の `entry` には、呼び手（`held_items`）が元の順位の記録の候補（向き・移動元・移動先・依存先と、依存先ごとの移動元・`premise` の番号）を足して渡す |
| `undecided` | 同上 | 新設 | `(held: Sequence[Held], decided: Mapping[str, Any], recorded: bool) -> list[Held]` | conductor が決める項目のうち、決定の無いものを返す。`recorded` は、記録の `decided` の要約値が今のファイルと同じか。偽なら全件を返す |
| `Rules` | 同上 | 新設 | `(identity: str, numbers: Mapping[str, str])` | 今の規則の版を表す値と、「必ず人の承認が要る操作」の番号ごとの操作 |
| `approval_errors` | 同上 | 新設 | `(plan: Mapping[str, Any], rules: Rules, unattended: bool, used: Collection[str] = ()) -> list[str]` | 設計書「承認の要否の判定と、反映の前の検査」の表の検査を行い、誤りの文を返す。`unattended` が真なら、番号のある項目に `asked` を求めない（`held_items` が未決定に回す）。`used`（`Approvals.used_ids`）に当たる承認は、規則の版の違いを誤りにしない。書き込みを止めるのは、書く関数の側である。`cmd_apply` が、`--unattended` か `decided` を持つ計画のときだけ、`plan_errors` と同じ所で呼ぶ |
| `approval_id` | 同上 | 新設 | `(asked: Mapping[str, Any]) -> str` | 回答の付いた `asked` の行の全体（`entry`・`before`・`redlines`・`rules`・`answer` を含む）から `model.stable_digest` で作る、承認 1 件を見分ける値 |
| `approval_row` | 同上 | 新設 | `(asked: Mapping[str, Any], event: str, run_id: str, at: str, issue: Mapping[str, Any]) -> dict[str, Any]` | `approvals.jsonl` の 1 行（設計書「承認の記録」の表）を作る。題と本文は要約値にし、回答の文は入れない |
| `Approvals` | `src/ndf/domains/backlog/actions.py` | 新設 | `started(asked, issue) -> None`・`finished(asked, event, issue) -> None`・`used_ids() -> set[str]` | `approvals.jsonl` を `state.read_lines` で読み、`state.append` で足す。`used_ids` は、`applied` か `matched` のある承認（使い終えた承認）を返す。使い終えた承認には行を足さず、呼び手も書き込まない（設計書「承認の記録」の打ち直しの表）。`_one`・`reschedule`・`reparent.apply`・`create` が、`redlines` の空でない `asked` のある項目で、書き込みの前と後に呼ぶ |
| `current_rules` | `src/ndf/domains/backlog/cli.py` | 新設 | `(root: Path) -> Rules` | ベースブランチの MVV と共通原則を `records.mvv` で読み、`identity_of` の値と `mvv_material_decide.redlines` の番号を返す。MVV が無ければ共通原則だけを使い、その要約値も版を表す値に含める。`cmd_candidates` と `cmd_apply` が使う |
| `stale_moves` | `src/ndf/domains/backlog/plan_decide.py` | 新設 | `(metrics: Mapping[str, Any], moves: Sequence[Mapping[str, Any]], now: Mapping[int, Mapping[str, Any]], asked: Sequence[Mapping[str, Any]]) -> set[int]` | `asked` のある移動について、対象と、`moves` にある依存先の今のマイルストーンを `before` と照らし、`before` と `metrics`（計画が使う順位の記録）の `premise` を合わせた Issue と、`before` の依存先のうち `moves` に無い Issue が、前提を満たすかも見る。`now` は番号ごとの今の状態とマイルストーンで、読めなかった番号は満たさないと扱う。移動元でも移動先でもない値か、満たさない前提があれば、その移動と、`_holds` と同じ依存先の関係でつながる移動の番号をすべて返す |
| `changed_before` | `src/ndf/domains/backlog/actions_decide.py` | 新設 | `(cur: Mapping[str, Any], left: Diff, before: Mapping[str, Any]) -> list[str]` | まだ書いていない項目のうち、今の値が `asked` の `before` と違う項目の名前を返す。題と本文は要約値で比べる |
| `written_part` | 同上 | 新設 | `(before: Mapping[str, Any], after: Mapping[str, Any], planned: Diff) -> Diff` | 書き込みの失敗の後に読み直した Issue から、書く前は違っていて今は計画の値と同じ項目だけを `Diff` にして返す |
| `_one` | `src/ndf/domains/backlog/actions.py` | 変更 | `(gh, act, journal, issues, notes, unattended: bool, asked: Optional[Mapping[str, Any]] = None) -> tuple[str, str]` | 反映の対象の `changes` で照合して書き、マイルストーンを付与した Issue を確かめ待ちに入れる。`asked` の `redlines` が空でなければ、書く直前に `changed_before` で照らす。空なら、`asked` の無い項目と同じく `changed_since_plan` だけで見る。書き込みが失敗したら Issue を 1 回読み直し、`written_part` を `after_write` に渡した要約値を `partial` に残す |
| `apply_actions` | 同上 | 変更 | `(gh, journal, plan, issues=issues_gh, repo=None, unattended: bool = False) -> dict[str, Any]`（`plan` の `asked` から、案ごとの最後の行を選んで `_one` に渡す） | `--unattended` の範囲で反映し、確かめ待ちの付与を `confirm_milestones` へ渡す |
| `reschedule` | 同上 | 変更 | `(gh, plan, holds, origin, issues=issues_gh, journal: Optional[Journal] = None, repo: Optional[str] = None, unattended: bool = False, asked: Sequence[Mapping[str, Any]] = ()) -> Rescheduled` | `redlines` の空でない `asked` があれば、移す Issue・依存先・`premise` の Issue を `issues_by_numbers` でまとめて先に読み、`stale_moves` が返した番号は 1 件も書かずに失敗にする。読んだ値は今の移動元の確かめにも使い、読み直さない。移動を書いたら記録に残す。`unattended` が真なら、関数の中で `unattended_move` が偽の移動を書かずにconductor が決める項目へ回す |
| `apply` | `src/ndf/domains/backlog/reparent.py` | 変更 | 今の引数に `asked: Sequence[Mapping[str, Any]] = ()` と `approvals: Optional[Approvals] = None` を足す | `redlines` の空でない `asked` のある Issue について、書き込みの前に読む今の親を `before` と照らす。`before` の親でも新しい親でもない Issue は、付け直さずに失敗にする。付け直しの前後に `approvals` へ行を足す |
| `premise_of` | `src/ndf/domains/backlog/rank_decide.py` | 新設 | `(board: Board, n: int, direction: str, location: Mapping[int, Optional[str]], nearest: str) -> list[dict[str, Any]]` | 候補の `premise`（番号・状態・マイルストーン）を作る。前倒しでは、対象の推移的な依存先のうち `group` に入らないものと、対象と推移的な依存先の全件（`group` を含む）の見積の `depends_on` にある閉じた Issue。後ろ倒しでは、対象に依存する Issue。`Board` に、見積の `depends_on` のうち開いていない番号の表 `closed_deps` を足して使う。`_forward_item` と `_backward` が候補に入れる。`move_digest` の入力には含めないので、前の却下の記録はそのまま使える |
| `confirm_milestones` | `src/ndf/domains/backlog/actions.py` | 新設 | `(gh, journal: Journal, assigned: Sequence[Assigned], issues: ModuleType) -> Confirmed` | 付与した Issue の履歴をまとめて読み、記録の状態を `applied`・`milestone_conflict`・`awaiting_history` のどれかにする。`assigned` は、今回付与した行と、記録に `awaiting_history` で残った行（`read_at` と `wrote` を記録から復元したもの）を合わせたもの |
| `recheck_recorded` | 同上 | 新設 | `(gh, journal: Journal, plan: Mapping[str, Any], decided: Mapping[str, Any], issues: ModuleType, repo: str) -> list[Conflict]` | 記録に反映済みの Issue をまとめて読み直し、計画と違う Issue を返す。同じ Issue の同じ項目を `decided`（conductor の計画）も変えていれば、その値と比べる。`decided` の計画の操作のうち記録に反映済みのものも、同じまとめ読みで確かめる（本文だけの書き換えのように、元の計画の操作キーを持たない変更を含む）。違った操作キーの行には `Journal.put_check` で `changed_since_apply` を書く |
| `Journal.put_check` | 同上 | 新設 | `(self, key: str, state: str, fields: Sequence[str], at: str) -> None` | 操作キーの行に、最新の照合の結果（`applied` か `changed_since_apply`）と項目と時刻を残す。行の反映の要約値は消さない |
| `planned_keys` | 同上 | 新設 | `(plan: Mapping[str, Any], repo: str, unattended: bool, holds: Collection[int]) -> list[tuple[int, str]]` | 今の計画のうち、反映する変更の Issue と操作キーの組。`actions` は `target_changes` と `journal_key`、`reschedule` は `unattended_move` と `reschedule_key` で作る。書き込み・`recheck_recorded`・`_keyless_outcome` が同じ関数を使う。決定の計画のキーは `unattended` を偽にして作る |
| `write_conflicts` | 同上 | 新設 | `(plan_path: Path, conflicts: Sequence[Conflict]) -> None` | 計画と同じディレクトリの `apply-conflicts.json` を上書きし、0 件なら消す |
| `Journal.put_verified` | 同上 | 新設 | `(self, numbers: Sequence[int], at: str) -> None` | 確かめた範囲と時刻を記録の `verified` に残す |
| `held_items` | `src/ndf/domains/backlog/actions.py` | 新設 | `(plan: Mapping[str, Any], journal: Journal, repo: str, rank: Mapping[str, Any], holds: Collection[int]) -> list[Held]` | 元の計画・反映の記録・計画と組の順位の記録（`rank`）から、conductor が決める項目を作る。既存の Issue の題と本文は、`before`・`after` に文面を入れず、`fields` に項目の名前だけを入れる。項目ごとに `proposal_digest` を `Held.proposal` に入れる。`unattended_gate`・`target_changes`・`unattended_move` と、記録の `milestone_conflict` の行を読む。`_unattended_outcome` と `_keyless_outcome` が同じ関数を使う |
| `write_undecided` | 同上 | 新設 | `(plan_path: Path, held: Sequence[Held]) -> Path` | 計画と同じディレクトリの `backlog-undecided.json` を上書きし、0 件なら消す |
| `Journal.put_decided` | 同上 | 新設 | `(self, digest: str, at: str) -> None` | 反映が済んだ決定のファイルの要約値と時刻を、記録の `decided` に残す |
| `refresh_conflicts` | 同上 | 新設 | `(gh, journal: Journal, numbers: Sequence[int], issues: ModuleType) -> set[int]` | 競合の Issue の履歴を読み直し、記録の判断材料を最新にする。判断材料が変わった番号を返す。無人の実行は決定の無い競合をまとめて渡し、`_one` は書き戻しの直前に 1 件を渡す |
| `set_milestone` | `src/ndf/domains/backlog/issues_gh.py` | 変更 | `(gh, n, number) -> dict[str, Any]` | 更新の API の応答（更新後の Issue）を返す。`number` の None で外すのは今と同じ |
| `issues_by_numbers` | 同上 | 新設 | `(gh: GitHub, numbers: Sequence[int]) -> dict[int, dict[str, Any]]` | `gh api graphql` で 100 件ごとに 1 回読み、`_issue` と同じ形で返す |
| `milestone_events` | 同上 | 新設 | `(gh: GitHub, numbers: Sequence[int]) -> dict[int, list[MilestoneEvent]]` | タイムラインの `MilestonedEvent`・`DemilestonedEvent` を 100 件ごとに 1 回読む |
| `issues_by_numbers` | `src/ndf/domains/backlog/issues_redmine.py` | 新設 | `(ctx: TicketsContext, numbers: Sequence[int]) -> dict[int, dict[str, Any]]` | チケットの一覧の API に `issue_id` と、閉じたチケットも含める `status_id=*` を渡し、100 件ごとに 1 回読む |
| `create` | `src/ndf/domains/backlog/actions.py` | 変更 | 今の引数に `asked: Sequence[Mapping[str, Any]] = ()` と `approvals: Optional[Approvals] = None` を足す | GitHub では、起票の前に `creating` の行を記録し、本文に識別子の行を入れる。打ち直しで `creating` の行があれば `find_created` で探し、1 件ならその番号を記録する。0 件で `resend` が行の識別子と同じなら、行を新しい識別子で書き直して起票する。ほかは起票せずに失敗にする。4xx の応答では行を消す。Redmine では `find_created` の代わりに `write.create` の探索を使い、`resend` が行の識別子と同じときだけ `resend=True` を渡す |
| `find_created` | `src/ndf/domains/backlog/issues_gh.py` | 新設 | `(gh: GitHub, marker: str, since: str) -> list[int]` | Issue の一覧の API を `creator`（認証のアカウント）・`state=all`・`since` で読み、本文に識別子の行を持つ Issue の番号を返す |
| `version_events` | 同上 | 新設 | `(ctx: TicketsContext, n: int) -> list[MilestoneEvent]` | チケットの変更の履歴から対象バージョンの変更を読む |
| `changed_candidates` | `src/ndf/domains/backlog/plan_decide.py` | 新設 | `(before: Mapping[str, Any], after: Mapping[str, Any], approved: Sequence[int]) -> list[dict[str, Any]]` | 2 つの順位の記録から、決めた移動の候補の向き・移動元・移動先・依存先と、`premise` の番号の追加を照合し、変わった候補の番号と前後の値を返す（照合する候補の選び方と条件は、設計書「決定に使う順位の記録」の 2 つの表）。番号自身の候補（`own_candidate`）と、番号を `group` に持つ候補のうち `approved` にあるものすべてを、重複を除いて照合する。`lead_of` は最初の 1 件しか返さないので使わない。依存先の移動元は `rank_decide.origin` で読む |
| `cmd_candidates` | `src/ndf/domains/backlog/cli.py` | 変更 | 変えない | `--add` の番号のうち開いていないものを `issues_by_numbers` でまとめて読み、結果の `metrics.added_closed` に番号・状態・マイルストーン・`updated_at`・`digest` を載せる。読めない番号は、番号と理由だけを載せる。候補には入れない。`metrics.rules` に、`current_rules` の版を表す値と番号ごとの操作を載せる |
| `cmd_rank`・`_save_rank` | 同上 | 変更 | `_save_rank(sd, metrics, got, kept, decided: bool = False) -> None` | `--decided` が付けば、保存の前に `changed_candidates` で `backlog-rank` と照合する。変わった候補が無ければ、順位を `backlog-rank` でなく `backlog-rank-decided` に書く。見積の記録は今と同じ |
| `_holds`・`check` | `src/ndf/domains/backlog/plan_decide.py` | 変更 | 最後に `unattended: bool = False` を足す | `_holds` は、扱い「承認」の移動に加えて、`needs_decision` が真の移動と、無人の実行では `redlines` が空でない移動も保留の起点にする。依存先の関係でつながる移動へ広げる処理は今のまま使う。`check` は、`needs_decision` が真偽値でない `reschedule` の項目を誤りにする。`cmd_apply` は、`check` が返した `holds` を `reschedule`・`planned_keys`・`held_items` に渡す |
| `_checked_rank` | `src/ndf/domains/backlog/cli.py` | 変更 | 変えない | `backlog-rank` と `backlog-rank-decided` のうち、`digest` が計画の `rank` と同じものを使う。どちらとも違えば今と同じく `invalid` |
| `recorded_moves` | 同上 | 新設 | `(journal: Journal, plans: Sequence[Mapping[str, Any]], repo: str) -> tuple[dict[int, Optional[str]], set[int]]` | 元の計画と決定の計画の操作の記録から、確定した所属と、閉じた Issue を返す。所属は、反映済みの `reschedule` の移動・反映済みの `actions[].changes.milestone`・書き戻していない `milestone_conflict` の今の値から取る。解除と「今の値が無い」は、番号をキーに残して値を None にする（`retable` はキーが無い Issue だけを元の所属にする）。重ねる順は設計書「決定に使う順位の記録」のとおり。`cmd_apply` は、書き込みと履歴の確かめがすべて終わった後の記録で呼び、結果を `rank_decide.retable` に渡す |
| `cmd_apply` | 同上 | 変更 | 変えない | `--unattended` なら `_unattended_outcome`、Redmine でキーが無ければ `_keyless_outcome` へ進める。`--unattended` が無く、計画が `decided` を持ち、全件が反映されたら `Journal.put_decided` を呼ぶ。Redmine でキーが無くても、計画の項目が 0 件（`decided` がすべて `declined`）なら管理先を読まずに同じ記録をする |
| `_unattended_outcome` | 同上 | 新設 | `(repo: str, run_id: str, got: dict[str, Any], plan_path: Path) -> dict[str, Any]` | 無人の実行の結果（設計書の結果の表）を組む |
| `_keyless_outcome` | 同上 | 新設 | `(repo: str, journal: Journal, plan: Mapping[str, Any], plan_path: Path) -> dict[str, Any]` | Redmine のキーが無い実行の結果を、記録だけから組む。`planned_keys` の操作キーごとに、その行の最新の照合の結果を使う。決定の計画の操作キーも、決定の反映が記録に済んでいれば同じく照らす |

シグネチャを詳細設計で決めた関数の理由:

- `journal_key` は `changes` を引数で受けます。中で `target_changes` を呼ぶと、記録のキーが `unattended` の値に依存し、conductor の反映と無人の反映で同じ Issue のキーが分かれるためです。呼び手は、書き込みに使ったのと同じ `changes` を渡します
- `reschedule` の `journal` と `repo` は省略できるようにします。`ndf issues apply` 以外の呼び手（順位の算出のテスト）がそのまま呼べるようにするためです
- 無人の実行で移してよい移動の判定は `unattended_move` 1 つに置き、`reschedule` は `unattended` を受けて関数の中で絞り込みます。呼び手が絞り込む形にすると、`unattended` を渡し忘れた呼び手から承認待ちの移動が書かれるためです。`cmd_apply` は、`apply_actions` と `reschedule` の両方に同じ `unattended` を渡します。Redmine のキーが無いときの照合も、`planned_keys` を通して同じ `unattended_move` を使います
- `history_result` は、書いた応答から得た値（`Wrote`）を受けます。NDF 自身の付与を履歴の中で特定するためです
- `set_milestone` は応答を返すように変えます。書いた後の確かめを読み直しなしで行うためです（設計書「書いた後の確かめと API の呼び出し」）

- `_one`
  - 事前条件: `act` は `plan_errors` を通っている
  - 事後条件: `applied` のときは、記録の状態が `applied` で、書いた差分の要約値も記録にある。マイルストーンの付与を含む変更は、API が成功したら `awaiting_history` を、要約値・`read_at`・`wrote`（`Wrote` の 3 つの値）とともに残す。`confirm_milestones` が履歴で確かめた後にだけ `applied` にする。履歴に競合があれば `milestone_conflict` を、理由と、特定できた値と今の値（特定できなかった項目は理由）とともに残し、履歴を読めなければ `awaiting_history` のまま
  - 副作用: GitHub か Redmine への書き込み、`journal.json` の更新
- `confirm_milestones`
  - 副作用: 履歴の読み取り（GitHub は 100 件ごとに 1 回、Redmine はチケットごとに 1 回）、書き手のアカウントの読み取り（GitHub は `hub.viewer()`、Redmine は `/users/current.json`。どちらも 1 回の実行で 1 回）、`journal.json` の更新
- `write_conflicts`
  - 事後条件: `apply-conflicts.json` は今回止めた Issue だけを持つか、無い
  - 副作用: ファイルの上書きか削除
- `recheck_recorded`
  - 副作用: GitHub か Redmine の読み取り（100 件ごとに 1 回）

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `empty_plan_error` | 計画の項目が 0 件で理由が無い・計画のファイルが無い | worker が書かなかった | `cmd_apply` の最初 | 止める | `stopped`（`invalid`） | 何も書かない。`apply` で止まったら、プランが自動で `rework` へ進み、worker が計画を書き直す。`reapply` でも止まったら、conductor が計画を直して `reapply` から打ち直す |
| `_one` | 書き込みの失敗 | API の誤り・上限 | `ERRORS` | その Issue を `failed` にし、残りを続ける | 最後に `stopped`（`incomplete`）。番号と理由 | 失敗した Issue だけを 1 回読み直し、書けた分を `partial` と要約値に残す。読み直しにも失敗したら記録しない。打ち直しで残りを書く |
| `_one` | 書き込みの関数は失敗を返したが、状態は変わり、理由の注記だけを確かめられない | 注記の権限が無い・読み直しの遅れ | `write.py` の `WriteError`（`unknown`） | 状態を `partial` に残し、その Issue を `failed` にする | `stopped`（`incomplete`）。理由に注記の識別子 | conductor が Redmine で注記の有無を確かめ、無ければ `ndf tickets note` で書いてから打ち直す。打ち直しは残りの変更が無いので `unchanged` になる |
| `approval_errors` | 承認の要否の判定が無い・計画か承認の規則の版が古い | `redlines` か `rules` の書き忘れ・判定の後の MVV の改訂 | `cmd_apply` の最初 | 止める | `stopped`（`invalid`）。番号と欠けた項目 | 何も書かない。元の計画ならプランの `rework` が、決定の計画なら conductor が、今の規則で判定し直す |
| `approval_errors` | 承認の無い変更か、承認と違う変更か、回答者・経路の無い承認が計画にある | conductor が `asked` を書き忘れた・回答の前に計画へ足した・組み直した値が違う | 同上 | 止める | `stopped`（`invalid`）。番号と違う項目の名前 | 何も書かない。conductor が `asked` の行を足して問う |
| `current_rules` | MVV を読めない・本文が承認の記録と合わない | ベースブランチを読めない・承認の無い改訂 | `MvvError` | 止める | `stopped`（`precondition`） | 何も書かない。原因を直して打ち直す |
| `reschedule`・`reparent.apply` | 承認の後に、移動元・依存先・移動の前提・親が変わった | 人の変更 | `stale_moves`・今の親との比較 | 移動はつながる全件、付け直しはその Issue だけを書かずに `failed` | `stopped`（`incomplete`）。理由「承認のときと変更前の値が違う」か「移動の前提が変わった」 | 移動は「移動の競合の直し方」、付け直しは競合の表の、承認が要る行に従う |
| `_one` | 今の値が承認のときの `before` と違う | 承認の後の人の編集 | `changed_before` | 書かずにその Issue を `failed` | `stopped`（`incomplete`）。理由「承認のときと変更前の値が違う」 | 設計書「拾い残しの確かめ方」の競合の表の、承認が要る行に従う |
| `_one` | Redmine に書き込む権限が足りない | キーのアカウントの権限が読み取りだけ・許されない項目が無視された | `write.py` の `WriteError`（`forbidden`、または読み直しの `mismatch`） | その Issue を `failed` にし、残りを続ける。`applied` にしない | `stopped`（`incomplete`）。番号・項目・理由 | 同じ Issue で書けていた項目は `written_part` で `partial` に残し、打ち直しでは残りだけを書く。決定は残す。権限を足すかキーを替えた後に、設計書「Redmine に書き込む権限が足りないとき」のとおり再開する |
| `_one` | 計画の後に書き換わった | 人の編集 | `changed_since_plan` | 書かずに `skipped_changed` | `stopped`（`incomplete`）。`apply-conflicts.json` に `changed_since_plan` | conductor が計画し直す |
| `diff` | 別のマイルストーンが付いている | 移動を `changes` で書いた | `milestone_action` が `moved` | その Issue を `failed` | 理由「マイルストーンの移動は `reschedule` で書く」 | 計画を直して打ち直す |
| `_one` | 競合の記録の後に、ほかの者がマイルストーンを選び直した（NDF と同じ値を含む） | 人の変更 | 書き戻しの直前の `refresh_conflicts` | 書かずにその Issue を `failed` | `stopped`（`incomplete`）。理由「競合の後に選び直された」 | 記録の判断材料が変わり、前の決定は使えなくなる。conductor が決め直す |
| `confirm_milestones` | ほかの者のマイルストーンを置き換えた | 読み取りと付与の間の人の変更 | `history_result` が `moved_by_other` | 書き戻さず conductor へ残す | `stopped`（`incomplete`）。`backlog-undecided.json` に、ほかの者の値と時刻・NDF が付けた値（`Wrote` の `actor`・`title`・`upper`）・今の値を載せる | 記録は `milestone_conflict`。conductor が設計書「付与の競合の決め方」で決める |
| `confirm_milestones` | NDF 自身の付与を履歴で特定できない | 同じ書き手・同じ値の変更が 2 つ以上ある・書き手を読めない・付与が履歴に無い | `history_result` が `unknown` | 同上 | 同上。特定できなかった項目と理由を載せる | 同上（今の値を残す） |
| `undecided` | 決定の無い項目が残る | conductor がまだ決めていない・理由が空・`proposal` が今の案と違う・`applied` なのに計画の項目が無い・ファイルの要約値が記録と違う | `_unattended_outcome`・`_keyless_outcome` の最後 | 止める | `stopped`（`incomplete`）。件数・番号・`backlog-undecided.json` のパス | 自動の範囲の反映は済んでいる。conductor が決めて打ち直す |
| `diff` | `milestone_from` を使えない | 記録に競合の行が無い・今の値が `milestone_from` と違う | `_one` が記録を引いて `expected` を渡すとき | その Issue を `failed` | `stopped`（`incomplete`）。理由「競合の無い移動は `reschedule` で書く」か「決めた後に値が変わった」 | conductor が決め直す |
| `create` | 起票の成否が分からない | 応答を受け取る前に止まった・通信の失敗 | `creating` の行があり、`find_created` の結果が 1 件でない | 起票せずに `failed` | `stopped`（`incomplete`）。理由「起票の成否が分からない」と識別子 | conductor が Issue の有無を確かめ、無ければ `resend` に識別子を書いて打ち直す |
| `_one`・`reschedule`・`reparent.apply` | 使い終えた承認の項目の今の値が、変更後の値と違う | 反映の後に人が変えた | `Approvals.used_ids` と今の値 | 書かずに `failed` | `stopped`（`incomplete`）。理由「反映の後に書き換わった」 | conductor が今の値を残すか、今の規則で承認を受け直す |
| `cmd_rank`（`--decided`） | 決めた移動の候補が変わった | 無人の反映で順位の境界が動いた・人が Issue を変えた・依存関係が増えた | `changed_candidates` | 止める | `stopped`（`incomplete`）。`gaps` に `candidate_changed` と番号・前後の候補 | `rank-decided.json` を書かない。conductor が設計書「移動の競合の直し方」の順に元の計画の `rank` と `reschedule` を作り直し、工程を打ち直して決め直す |
| `cmd_rank`（`--decided`） | 元の順位の記録が無い | `rank` を 1 度も打っていない | `state.read` が None | 止める | `stopped`（`precondition`） | 何も書かない |
| `_keyless_outcome` | 前の照合で反映の後の書き換わりを見つけたまま | キーを持つ実行が `changed_since_apply` を書き、その後に計画を作り直していない | 操作キーの行の最新の照合の結果 | 止める | `stopped`（`incomplete`）。番号と項目。`apply-conflicts.json` に `changed_since_apply` | conductor が計画し直すと操作キーが変わる |
| `confirm_milestones` | 履歴を読めない | 通信の失敗・上限 | `ERRORS` | 止める | `stopped`（`incomplete`） | 記録の状態は `awaiting_history` のまま。打ち直すと履歴の読み取りから続ける |
| `recheck_recorded` | 反映の後に書き換わった | 人の編集 | 計画と今の値の比較 | 書き直さずに止める | `stopped`（`incomplete`）。「反映の後に書き換わった」と番号と項目 | `apply-conflicts.json` に `changed_since_apply` |
| `_keyless_outcome` | 記録に無い変更が残る | Redmine のキーが無い | `redmine.held_key()` が None | 止める | `stopped`（`needs_key`）。`next` と要約に `ndf issues apply --plan <同じファイル> --unattended`。決定の無い項目があれば件数も要約に載せる | 無し |

### 分岐の条件と結果

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `target_changes` | `unattended` が偽 | 元の `changes` をそのまま返す |
| `target_changes` | `unattended` が真で、`changes` が `title` か `body` を持つ | 空の `changes` と項目の名前を返す。呼び手はその Issue を書かず、記録にも書かず、conductor が決める項目に載せる |
| `target_changes` | `unattended` が真で、`changes` が `title` も `body` も持たない | 元の `changes` をそのまま返す |
| `unattended_gate` | 区分「要判断」 | 理由「conductor の判断が要る」と、計画の項目の `reason` |
| `unattended_gate` | 区分「やらない」 | 理由「閉じるかを conductor が決める」（`approved` を読まない） |
| `reschedule`（`unattended` が真） | `unattended_move` が真（扱いが「自動」の前倒しで、`holds` に無い） | 移す |
| `reschedule`（`unattended` が真） | `unattended_move` が偽（扱いが「承認」「承認済み」の前倒し、すべての後ろ倒し、`needs_decision` の付いた移動とそれにつながる移動） | 移さずに conductor が決める項目へ載せる |
| `history_result` | 読み取りの後の履歴に、書き手が NDF（`Wrote.actor`）で値が `Wrote.title` の付与がちょうど 1 つあり、その前後にほかの書き手の変更が無い | `applied` |
| `history_result` | 上の付与の前（読み取りの後）か後に、ほかの書き手の変更がある。同じ値を付け直した変更も含む | `moved_by_other` |
| `history_result` | 上の付与が 0 個か 2 個以上、または書き手を読めない変更がある | `unknown`（`applied` にしない） |
| `_one` | 操作キーの行が `awaiting_history` | 書かずに `confirm_milestones` へ回す（要約値との比較による `partial` の続きにはしない） |
| `_one` | 操作キーの行が `milestone_conflict` | 付与を書き直さない。`held_items` が記録から conductor が決める項目に載せる。決定が無ければ、その前に `refresh_conflicts` が判断材料を最新にする |
| `undecided` | `section`・番号（起票は題）・`proposal` の合う `decided` の行があり、`reason` が空でなく、`declined` か、`applied` で計画の側にも項目がある | 決定済みとして外す |
| `undecided` | 上に当たらない、または `recorded` が偽 | 残す |
| `_keyless_outcome` | どれかの操作キーの最新の照合の結果が `changed_since_apply`（下の行より先に当てる） | `stopped`（`incomplete`）。キーの無い打ち直しでも、既知の食い違いを引き継ぐ |
| `_keyless_outcome` | 上に当たらず、行の無い操作キーか `awaiting_history` の行がある（決定の無い項目が同時に残る場合を含む） | `stopped`（`needs_key`）。書き込みか履歴の読み取りにキーが要る |
| `_keyless_outcome` | 上の 2 つに当たらず、`undecided` が残る | `stopped`（`incomplete`） |
| `_keyless_outcome` | 上のどれにも当たらない（すべての操作キーの最新の照合の結果が `applied` か `milestone_conflict` で、`undecided` が 0 件） | `ok`（`at_key_run`） |
| `apply_actions`（`unattended`） | `create`・`reparent` | 書かずに conductor が決める項目へ載せる |
| `milestone_action` | 今が計画と同じ（どちらも無い場合を含む） | `unchanged`（下の行より先に当てる） |
| `milestone_action` | 今が無い | `assign` |
| `milestone_action` | 今が別の値で、`expected` が今の値と同じ | `assign`（`planned` が None なら外す） |
| `milestone_action` | 今が別の値で、上に当たらない | `moved` |
| `_unattended_outcome` | 失敗・計画の後の書き換わり・反映の後の書き換わりのどれかがある | `stopped`（`incomplete`）。書き換わりは `gaps` に種類 `plan_conflict` で、書き込みの失敗は `write_failed` で載せる。`undecided` も残れば `needs_decision` の行も載せ、`write_undecided` で書く |
| `_unattended_outcome` | 上に当たらず、`undecided` が残る | `stopped`（`incomplete`）。`write_undecided` で残りを書き、`gaps` に種類 `needs_decision`・名前（番号か題）・理由の行を項目ごとに載せる |
| `_unattended_outcome` | 上のどれにも当たらない | `ok`。反映した番号と、conductor の決定（番号・決定・理由）を `items` と要約に載せる |

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `CHANGE_KEYS`・`CHANGE_SHAPES` | 定数 | `actions_decide.py` | 今の値に `milestone`（文字列か null）を足す。null は、同じ項目に `milestone_from` があるときだけ受け、ほかは `plan_errors` が誤りにする |
| `MilestoneChange` | 型（`to: Optional[str]`）。`to` の None は解除 | 同上 | 無し |
| `UNATTENDED_DROPS` | 定数 | 同上 | `("title", "body")` |
| `MilestoneEvent` | 型（`actor`・`at`・`kind`・`title`・`order`）。`order` は履歴の中の順序（GitHub はタイムラインの並び、Redmine は journal の ID） | 同上 | 無し |
| 記録の行の状態 | 定数 | `actions.py` | 今の `applied`・`unchanged`・`partial` に、`creating`（起票を始めた。識別子と時刻を持つ）・`awaiting_history`（付与を書き、履歴の照合待ち。`read_at`・`wrote` を持つ）・`milestone_conflict`（履歴で競合を確かめた。理由と、特定できた値・今の値・特定できなかった項目と、読んだ履歴の最後の変更の `order` を持つ）・`changed_since_apply` を足す。承認を受けた変更の行には `approval_id` を足し、値の違う行は反映済みとみなさない。記録の最上位に `decided`（決定のファイルの要約値と時刻）を足す |
| `Wrote` | 型（`actor`・`title`・`upper`）。`title` は付けた値で、解除を書いたときは None。`history_result` は、None なら NDF 自身の解除の事象を、ほかは付与の事象を探す。`actor` は NDF が書いたアカウント（GitHub は `hub.viewer()` のログイン、Redmine は `/users/current.json` の ID）、`upper` は書いた応答の更新時刻（GitHub は応答の `updated_at`。Redmine の更新は応答に本文が無いので空にする。Redmine では、`history_result` が、履歴の事象（`MilestoneEvent`）のうち書き手が `actor` で値が `title` の付与を 1 つに特定し、ほかの者の変更がその前か後かを、事象の `order`（journal の ID）の大小で決める） | 同上 | 無し |
| `Conflict` | 型（`number`・`reason`・`section`・`plan`・`journal_key`・`fields`）。`plan` は、止めた項目を持つ計画を表し、元の計画なら `original`、conductor の決定の計画なら `decided` | `actions.py` | 無し |
| `CONFLICTS_FILE` | 定数 | 同上 | `"apply-conflicts.json"` |
| `create[].resend` | Issue が無いと確かめた起票の識別子（文字列）。`creating` の行の識別子と同じときだけ、もう一度起票する。`approval_errors` の比較と `create_key` には含めない | `backlog-decided.json` | 無し（再起票しない） |
| `redlines`・`rules` | 計画の項目ごとの番号の配列と、計画の最上位の文字列。`--unattended` か `decided` を持つ計画では必須 | `backlog-plan.json`・`backlog-decided.json` | 無し（省略は誤り） |
| `asked` | 決定のファイルの項目（`section`・`number` か `title`・`proposal`・`redlines`・`rules`・`needs_key`・`entry`・`before`・`answer`）。`answer` は null か、`value`・`by`・`via`・`answer_id`・`at`・`text` を持つ。回答の付いた行は書き換えず、問い直すときは行を足す。意味は設計書「問うた内容の記録」 | `backlog-decided.json` | 無し（利用者に問う項目が無ければ書かない） |
| `Held` | 型（`section`・`number`・`title`・`proposal`・`reason`・`fields`・`before`・`after`・`updated_at`・`digest`）。`fields` は変わる項目の名前。`before`・`after` は状態・ラベル・マイルストーン・移動の候補だけに使い、既存の Issue の題と本文は入れない（秘密が書かれていても複製しないため）。`title` は起票の題だけに使う。`section` は `actions`・`reschedule`・`create`・`reparent`・`milestone_conflict`。`updated_at`・`digest` は付与の競合だけが持つ（閉じた Issue は候補の収集で読めないため、反映のステップが `issues_by_numbers` で読む） | `actions_decide.py` | 無し |
| `DECIDED_FILE`・`UNDECIDED_FILE` | 定数 | `cli.py`・`actions.py` | `"backlog-decided.json"`・`"backlog-undecided.json"` |
| `PLAN_FILE` | 定数 | `cli.py` | `"backlog-plan.json"` |
| `metrics.verified` | 結果の値 | `cli.py` が書く | `current`（GitHub とキーを持つ実行）、`at_key_run`（Redmine のキーが無い実行） |

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| 無人の `apply` と、人が GitHub か Redmine で行う Issue の編集 | Issue の題・本文・ラベル・マイルストーン | 取らない（条件付きの更新が無い）。書く直前の読み取り・書いた後の履歴・記録の後の読み直しで検出する | 記録のキーで 2 度書かない。止めた Issue は `apply-conflicts.json` を読んで conductor が計画し直す |
| 同じ計画への `apply` の打ち直し | `journal.json` | 今の `state.write` の置き換え（1 プロセスずつ打つ前提はプランが持つ） | `partial` の要約値で自分の書き込みを見分ける |

### ログと記録の出力

| 関数 | 出すもの | レベルまたは書き先 | 出さないもの |
| --- | --- | --- | --- |
| `_unattended_outcome` | 反映・conductor が決める項目の件数と番号、決定と理由 | 結果 JSON の `items`・`summary` | 既存の Issue の題と本文（変更の前も後も） |
| `_keyless_outcome` | 確かめていないことと、最後に確かめた時刻 | 結果 JSON の `summary`・`metrics.verified` | Redmine の API キー |
| `Journal.put_verified` | 確かめた番号と時刻 | `journal.json` の `verified` | 無し |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `target_changes` | `actions_decide.changes_of` | `grep -n "def changes_of"` | 使う（元の `changes` を読む） |
| `unattended_gate` | `actions_decide.gate` | `grep -n "def gate"` | 使えない。`approved` を承認の証拠に数える。無人の実行の区分だけを新設し、記録の判定は `gate` を呼ぶ |
| `write_undecided` | `write_conflicts` と同じ `plan_files.write_json` | 同上 | 使う。0 件なら消す処理も `write_conflicts` と共有する |
| 決定のファイルの読み取り | `cli._read_plan`・`actions_decide.plan_errors` | `grep -n "def _read_plan\|def plan_errors"` | 使う。決定のファイルは計画と同じ形なので、形の確かめに `decided` を足すだけにする |
| `reschedule_key` | `rank_decide.origin`・`model.stable_digest` | `grep -n "def origin\|def stable_digest"` | 使う |
| `issues_by_numbers`（GitHub） | `issues_gh._graphql_pages`・`_issue`・`GitHub.repository` | `grep -n "_graphql_pages\|def _issue"` | `_graphql_pages` は使えない（接続のページ送りで、番号を指定して読めない）。番号ごとの別名（alias）を 100 件ずつ並べた問い合わせを `GitHub.repository` で送り、形は `_issue` に合わせる |
| `milestone_events` | `GitHub.repository` | 同上 | 使う。`issues_by_numbers` と同じ別名の問い合わせに `timelineItems(itemTypes: [MILESTONED_EVENT, DEMILESTONED_EVENT])` を足す |
| `issues_by_numbers`（Redmine） | `issues_redmine._as_issue`・`open_issues` | `grep -n "def _as_issue\|def open_issues"` | 使う（一覧の API の呼び方を共有する） |
| `version_events` | `adapters/redmine` のチケットの `journals` | `grep -n "journals" adapters/redmine.py` | 使う。アダプターが返す `journals` から対象バージョンの変更だけを取り出す |
| `recheck_recorded` | `actions_decide.changed_since_plan` | `grep -n "def changed_since_plan"` | 使えない。計画の値との比較で、記録の要約値とは比べる相手が違う。比較の関数は `model.snapshot_digest` を使う |
| `write_conflicts` | `state.write` | `grep -n "def write" domains/backlog/state.py` | 使えない。保存先が計画のディレクトリで、`state` の保存先と違う。`plan_files.write_json` を使う |
| `_keyless_outcome` | `redmine.held_key` | `grep -n "def held_key" adapters/redmine.py` | 使う。キーの有無はこれだけで決める |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `target_changes` | 無人の実行で、本文とラベルを変える Issue は空の `changes` になり、ラベルだけの Issue は元の `changes` のまま | 題だけ、または本文だけを持つ Issue も空になる | 無し |
| `journal_key` | 外した `changes` でキーを作り、打ち直しで本文の差に止まらない | `changes` が同じで `updated_at` が違えば別のキー | 無し |
| `reschedule_key`・`reschedule` | 移動を記録に書き、conductor の反映を無人の照合が反映済みと読む | 移す元が None | 移動を書いたのに記録を残さない実装なら、テストが失敗する |
| `milestone_action`・`diff` | 無いところへ付与する | 同じ値は `unchanged` | 別の値は失敗 |
| `confirm_milestones`（打ち直し） | `awaiting_history` の行は、記録の `read_at` と `wrote` で履歴を照合し、付与を書き直さない | `milestone_conflict` の行は、決定があれば履歴を読まず、無ければ 100 件ごとに 1 回で読み直す（呼び出しの回数で確かめる）。どちらも付与を書き直さない | 履歴を読めなければ `awaiting_history` のまま |
| `history_result`・`confirm_milestones` | ほかの変更が無ければ `applied` | 付与と同じ時刻のほかの書き手の変更は `moved_by_other`。付与の直後に人が同じ値を付け直したら `moved_by_other` | 人の値を置き換えたら `milestone_conflict`、自分の付与が履歴に 0 個か 2 個なら `unknown`、履歴が読めなければ記録の状態は `awaiting_history` のまま |
| `reschedule` | `unattended` が真なら「自動」の前倒しだけを書く | `unattended` を省いた呼び出しは今と同じ | 承認待ちの移動を無人の実行で書くと落ちる |
| `plan_decide.check`・`unattended_move`・`planned_keys`・`held_items`（`needs_decision`） | 印の付いた「自動」の前倒しは、書かれず、`planned_keys` に含まれず、`held_items` に載る | 印の付いた移動と依存先でつながる移動も同じ扱いになる。つながりの無い「自動」の前倒しは書く | 真偽値でない印は計画の誤り |
| `_one` | GitHub の応答で確かめ、読み直さない（呼び出しの回数で確かめる） | 本文を書いた後にラベルが失敗した `partial` の打ち直しは、ラベルだけを書く。書き込みが成功した Issue は読み直さず、失敗した Issue だけを 1 回読み直す | 書き込みの失敗・書き換わり。`before` と違う今の値は書かずに失敗 |
| `written_part` | 状態だけが計画の値に変わっていれば、状態だけを返す | 書く前から計画の値と同じ項目は含めない。1 つも書けていなければ空 | 計画に無い項目の人の編集は含めない |
| `approval_errors`・`changed_before` | 承認された内容と同じ計画は空 | `updated_at`・`digest` だけの違いは空。全項目の `redlines` が空なら `asked` が無くても空。無人の実行では、番号のある項目に `asked` が無くても空。同じ案の行が 2 つあれば最後の行で決める。反映し終えた承認は版が古くても空 | `redlines` か `rules` が無い・計画か承認の版が古い・規則に無い番号・番号があるのに `asked` が無い・回答が無い・拒否された・回答者か経路が無い・同じ欄に別の値を書く、のどれでも誤りを返す。変更前の値が違えば項目の名前を返す |
| `stale_moves`・`reparent.apply` | 移動元か移動先にあれば空。親が `before` か新しい親なら付け直す | 依存先を共有する移動は、1 件の違いで全部が返る。つながりの無い移動は返らない | 依存先だけが変わっても、前提の依存先が移動先を離れるか開き直されても返る。前提の依存先が閉じただけなら返らない。親が変わった Issue だけが失敗になる |
| `approval_id`・`approval_row`・`Approvals` | 回答者・経路・時刻・番号・規則の版・変更前後の値が行に入る | 変更前の値か回答の時刻だけが違う承認は別の値になる。同じ承認の打ち直しで `applied` は増えない。`started` だけが残り今の値が変更後の値と同じなら `matched` を、反映の記録に同じ `approval_id` の行があれば `applied` を足す。別の `approval_id` の行では反映済みとしない。`matched` も使い終えた承認に数える | 本文か回答の文が行に現れると落ちる |
| `premise_of` | 移動先にある依存先と、閉じた依存先が載る | 依存先が無ければ空。一緒に移す依存先は載らないが、それが依存する閉じた Issue は載る | 無し |
| `create`・`find_created` | 識別子を持つ Issue が 1 件なら、起票の API を呼ばずに番号を記録する | `resend` が行の識別子と同じなら、0 件のときに起票する。作成済みの行があれば、`resend` があっても起票しない | `resend` が無いか識別子の違う 0 件・2 件以上・一覧を読めない、のどれでも起票せずに失敗にする。4xx の後は印が無くても起票できる |
| `cmd_candidates`（`--add`） | 閉じた Issue の今の値が `metrics.added_closed` に載り、候補には入らない | 開いた番号だけなら読み取りは増えない（呼び出しの回数で確かめる） | 読めない番号は理由が載る |
| `recheck_recorded` | 記録にある Issue を 100 件ごとにまとめて読む | 101 件で 2 回 | マイルストーンが後から外されていれば止まる |
| `write_conflicts` | 書き換わりで止めた Issue だけを書く | 0 件ならファイルを消す | 書き込みの失敗だけの実行では消える |
| `_unattended_outcome` | 自動の範囲を反映した後、承認の印・起票・付け直しを反映せずに `incomplete` で止まり、`backlog-undecided.json` に全件を書く | 決定がそろえば `ok` で、番号・決定・理由が載る。すべて `declined` でも `ok` | 理由の無い空の計画は `invalid` |
| `undecided` | 5 種類の `section` の決定がそろえば空 | 起票は題で照らす。同じ Issue に `actions` と `reschedule` の 2 項目があれば、決定も 2 行要る。案を作り直した項目だけが残り、ほかの決定は使える。決定の計画から項目と `decided` の行を両方外すと、その項目が残る | 理由が空・`applied` なのに計画の項目が無い・反映の後にファイルを書き換えた、のどれでも残る |
| `recheck_recorded`（conductor の決定の後） | 無人の実行が前倒しした Issue の本文を conductor が書き換えても、一致と読む | conductor が同じ項目（ラベル）を変えたら、conductor の値と比べる | conductor の反映の後に人が変えたら止まる。元の計画で保留した本文だけの書き換えでも止まる。`Conflict.plan` は `decided` になる |
| `milestone_action`（`expected`） | 競合の行がある Issue で、今の値が `milestone_from` なら戻す | `planned` が None なら外し、`Diff` が「変えない」と区別される。戻した後の履歴にほかの者の変更があれば、もう一度 `milestone_conflict` | 競合の行が無い Issue は書かずに失敗。`milestone_from` の無い null は計画の誤り。競合の記録の後に、ほかの者が NDF と同じ値を選び直していれば書かない |
| `_checked_rank`・`cmd_rank` | `--decided` の算出の後も `rank.json` が変わらず、元の計画と決定の計画がそれぞれの順位と照らされる | `--decided` を付けない算出は今と同じ | どちらの要約値とも違う計画は `invalid` |
| `recorded_moves` | conductor が移した Issue・マイルストーンを書き戻した Issue・閉じた Issue を、元の計画の打ち直しの順位の表に反映する | 決定の計画が無ければ元の計画の分だけ。解除した Issue は None で返り、`retable` の後にどの表にも載らない。`declined` の競合は今の値になる | 失敗した操作と `awaiting_history` の付与は含めない |
| `changed_candidates` | 向き・移動元・移動先・依存先が同じなら空 | 依存先が減っただけ、境界や差の値が変わっただけなら空。依存先を共有する候補のうち、`approved` に無い候補だけが変わったなら空 | 候補が消えた・移動先が変わった・依存先が増えた・依存先の移動元が変わった・`premise` の番号が増えた、のどれでも番号と前後の値を返す。依存先を共有する 2 件目の候補だけが変わった場合と、ほかの候補の依存先でもある番号の自身の候補だけが変わった場合も返す。元の順位のどこにも無い番号も返す |
| `held_items`・`write_undecided` | 本文の書き換えの項目に、番号・`fields`・要約値・理由が載る | ラベルの変更の前後は載る | 元の本文か新しい本文がファイルか結果に現れると落ちる |
| `_keyless_outcome` | 記録に反映済みで決定がそろえば `ok` と `at_key_run` | すべて `declined` の決定は、キーが無くても記録できて `ok` | 決定が残れば `incomplete`。反映する変更が残れば `needs_key` と、`--unattended` 付きの案内（決定の無い後ろ倒しと未記録の付与が同居する計画でも `needs_key` が先）。キーを持つ実行が `changed_since_apply` を書いた後のキーの無い打ち直しは `incomplete` |

## 手順書

満たす決定: 決定 1、決定 2

分け方の理由: 手順書は関数を持ちません。工程のプランで流すときの担当と、プランが残した項目を conductor が決める手順を書きます。

### 定義の変更

| ファイル | 変える前 | 変えた後 |
| --- | --- | --- |
| `skills/progress-tracking/SKILL.md` | 「閉じるのは worker ではない」 | 工程のプランでは、GitHub Issues で管理するリポジトリの振り返りの worker が「スプリントを閉じる」を行い、`retro-check` が確かめる。Redmine で管理するリポジトリでは、今と同じく工程の外で閉じる（worker は閉じない） |
| `skills/retrospective/SKILL.md` | 投稿だけを求める | 工程のプランでは `retro-context.json` を読み、投稿・辿る行・クローズの後に `retro-result.json` を書く |
| `skills/backlog-refinement/SKILL.md` | 無人の経路では提案だけを書き、番号を「人の判断待ち」に載せて終える | 設計書「秘密が書かれた Issue の扱い」を載せる（worker は題と本文の文面を計画に書かないこと、conductor は `declined` にして値を消さないこと、利用者への報告に書く 3 つ、計画の作り直しで秘密に気づいたときの扱い）。設計書「拾い残しの確かめ方」の、決定の計画の競合の直し方も載せる。Redmine の API キーは利用者が会話の外で設定し、値を会話で求めないことを載せる。設計書「問うた内容の記録」「承認の要否の判定と、反映の前の検査」「承認の記録」「回答を受けた後の再開手順」と「Redmine に書き込む権限が足りないとき」も載せる。無人の経路では反映の計画を書き、反映は `ndf issues apply --unattended` が行う。conductor が計画を作り直す規則（競合した移動に `needs_decision` を付けること、「移動の競合の直し方」の順を含む）を載せる。終了コード 10〜19 の行・親 Issue の起票の行・「自動で反映してよい変更と、返す変更」の表にある「人の判断待ち」「返す」を、スプリントの中では conductor が決める形に改める。設計書「だれが何を決めるか」の表・「conductor が決める手順」・「利用者に問う条件」・「付与の競合の決め方」を手順として載せる |
| `skills/development-workflow/references/approval-answer.md` | 棚卸しの止まりの行が無く、`routes` から選ぶ | `ndf progress wait` の結果の表に、工程「棚卸し」の失敗で `gaps` に `needs_decision` か `plan_conflict` があれば、`retry` を先に打たず `backlog-refinement` の「conductor が決める手順」へ進む行を足す |
| `docs/contracts/commands.md` | 無し | `ndf records retro-check [--result <ファイル>] [--machine <ID>] [--context]` と `ndf issues apply [--plan <ファイル>] --unattended` の引数と結果。`ndf issues candidates` の結果の `metrics.added_closed`・`metrics.rules` |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| 手順書 | 文言を照合するテストは書かない（リポジトリの決まり）。`ndf check` の参照の検査が通る | 無し | 無し |
