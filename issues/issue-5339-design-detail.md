# 中継の起動し直し: 新しい会話へ切り替えるのは文脈の量が上限以上のときだけにするの詳細設計（#5339）

元の設計書: [issue-5339-design.md](./issue-5339-design.md)。決定・不変条件（I）・入出力のコントラクトの番号と語は設計書のものを使う。「内側」「超過」は設計書の「文脈と制約」、「名前つきのラッパー」「耐久ワークフロー」などの語は設計書の「この文書で使う語」で定めている。

この詳細設計は、設計書の構成要素をファイルと関数の粒度へ下ろす。新設する関数が 2 つ以上あり、既存の関数のシグネチャも変えるので、設計書の「どこを変えるか」に畳まずに別ファイルにした。関数の中の細かい作り（文の文字列、引数の並びの細部）は書かず、テストで決める。

## モジュールマップ

```text
plugins/ndf/
├── contracts/
│   ├── hooks/guards.json                       （relay-marker の params に resume_fence を足す）
│   ├── limits/relay.plugin-update.json         （fresh_seconds・recover_seconds を足す）
│   ├── limits/relay.resume-confirm.json *
│   ├── limits/relay.handoff-index.json *
│   └── schemas/limits.schema.json
├── pyproject.toml                              （画面の復元に使うライブラリを足す）
└── src/ndf/
    ├── domains/
    │   ├── hooks/guards/
    │   │   ├── relay_mark.py                   （Stop: ndf-resume のブロックを resume.json へ）
    │   │   ├── approval_record.py *            （PostToolUse: 人の回答を承認の記録に残す）
    │   │   └── turn.py                         （UserPromptSubmit: 受理の記録・バージョンの知らせ）
    │   ├── records/cli.py                      （handoff check の後に登録）
    │   ├── records/handoff.py                  （読んだ本文を検査する check_text）
    │   └── relay/
    │       ├── context_thresholds.py           （超過の判定の 1 つの関数）
    │       ├── cli_context.py                  （context resolve が tokens・over を返す）
    │       ├── signals.py                      （resume.json・reopen.json・受理の環境変数）
    │       ├── switch_decide.py                （reopen・fallback・確認の画面の手）
    │       ├── wrapper.py                      （手の振り分け・起動の行・アカウントの判定のエントリポイント）
    │       ├── wrapper_launch.py               （受理の環境変数・入力の保留）
    │       ├── wrapper_answer.py               （渡し済みを受理で決める）
    │       ├── wrapper_resume.py *             （開き直し・失敗からの戻り・確認の画面・引継ぎ文書の 1 行）
    │       ├── wrapper_update.py               （期限つきの更新・共有の結果の記録）
    │       ├── plugin_update.py                （共有の結果・期限）
    │       ├── handoff_index.py *              （引継ぎ文書の登録）
    │       ├── pending_input.py *              （渡していない入力の保存・受理の記録）
    │       ├── screen_view.py *                （PTY の出力から今の画面を復元する）
    │       ├── account_share.py *              （履歴の共有の同意・会話の持ち主の記録）
    │       ├── cli_account.py                  （ndf relay account share）
    │       ├── notice.py                       （reopen の対応・バージョンの知らせの保存）
    │       ├── hub.py                          （restart・spawn が直前の会話を開く）
    │       └── cli.py                          （spawn・restart の引数、pending show / drop、notice の reopen）
    └── progress/
        ├── lane/launch.py                      （続きの起動の引数・確認の再開の起動）
        ├── lane/liveness.py                    （区分 resume_confirm）
        └── plan/
            ├── run.py                          （続きの起動・確認の予約の起動・作業の完了での片付け）
            ├── cli.py                          （ndf lanes confirm の振り分け）
            └── cli_parser.py                   （ndf lanes confirm の引数）
```

依存の向きは次のとおりで、下の層は上の層を読み込まない。

| 範囲 | 向き |
| --- | --- |
| 全体 | `progress/` → `ndf relay` のコマンド（サブプロセス）→ `domains/relay/` |
| `domains/relay/` の中 | `wrapper*.py` → `switch_decide.py`・`pending_input.py`・`handoff_index.py`・`notice.py`・`context_thresholds.py`・`plugin_update.py` → `signals.py` の一方向 |
| hook（`domains/hooks/guards/`） | `signals.py`・`pending_input.py`・`notice.py` だけを読み込み、`wrapper*.py` を読み込まない |
| 引継ぎ文書の登録 | `records/cli.py` は `relay/handoff_index.py` を呼ぶ。`handoff_index.py` は `records/handoff_decide.py`（セクションの分け方）だけを読み込む |

`handoff_decide.py` は `relay` を読み込まないので、循環は無い。

分け方の理由:

- 開き直し・失敗からの戻り・確認の画面・引継ぎ文書の 1 行は `wrapper_resume.py`（`Wrapper` の基底クラス `ResumeSteps`）に置く。`wrapper.py` は 926 行で、これまでも手ごとに `wrapper_answer.py` などへ分けてきたためである（設計書の「構成要素」の最後の段落）
- 引継ぎ文書の登録（`handoff_index.py`）と渡していない入力の保存（`pending_input.py`）は、ラッパーのほかからも呼ぶ。`ndf records handoff check`・hook・CLI である。`Wrapper` の状態を持たない関数のモジュールにし、hook がラッパーの重いモジュールを読み込まずに済むようにした（詳細設計で決めた）
- バージョンの知らせの保存は、カットポイントの知らせを持つ `notice.py` に置く。会話ごとの小さなファイルで、hook からも読むためである（詳細設計で決めた）
- ハブ（`hub.py`）は、開く会話の ID と作業の識別子をラッパーへ渡すだけにし、文脈の量で経路を選ぶのも、渡していない入力を読むのもラッパーが行う。経路の判定と入力の排他をラッパーの 1 か所に集めるためである（詳細設計で決めた）

| パス | 種類 | 役割 1 文 | 依存する先 | クラスまたはモジュール | メソッドと最上位の関数 |
| --- | --- | --- | --- | --- | --- |
| `plugins/ndf/src/ndf/domains/relay/context_thresholds.py` | 変更 | 超過の判定を 1 つの関数で返す | `domains/relay/observe.py`（読むだけ） | モジュール | `over`（新設）・`session_transcript`（新設） |
| `plugins/ndf/src/ndf/domains/relay/cli_context.py` | 変更 | `context resolve` が今の会話の文脈の量と超過を返す | `context_thresholds` | モジュール | `_context_resolve`（変更） |
| `plugins/ndf/src/ndf/domains/hooks/guards/relay_mark.py` | 変更 | 最後の応答の `ndf-resume` を `resume.json` へ書く | `signals`・`blocks` | モジュール | `check`・`_mark`（変更） |
| `plugins/ndf/src/ndf/domains/relay/signals.py` | 変更 | 中継のシグナルファイルの読み書き | — | モジュール | `write_resume`・`read_resume`・`write_reopen`・`take_reopen`・`reopen_on`（新設）、`write_next`・`launch_env`・`set_launch`（変更） |
| `plugins/ndf/src/ndf/domains/relay/switch_decide.py` | 変更 | 次の手を決める | — | `SectionState`・`Step`・モジュール | `decide`・`_ended`・`_alive`（変更）、`_confirm`（新設） |
| `plugins/ndf/src/ndf/domains/relay/wrapper.py` | 変更 | 手の振り分けと起動 | `wrapper_resume` ほか | `Launch`・`Section`・`Wrapper` | `_state`・`_act`・`_on_switch`・`_on_resume`・`_on_handover`・`_relaunch`・`_start`・`_first_start`・`_pump`（変更）、`_launch_choice`（`_cut_choice` を改名して変更） |
| `plugins/ndf/src/ndf/domains/relay/wrapper_launch.py` | 変更 | 起動先を試して子を起動する | `signals` | `LaunchSteps` | `_try`（変更） |
| `plugins/ndf/src/ndf/domains/relay/wrapper_answer.py` | 変更 | 回答の 1 行を渡して結果を書く | `pending_input` | `AnswerSteps` | `_note_answer`・`_on_answer`（変更） |
| `plugins/ndf/src/ndf/domains/relay/wrapper_resume.py` | 新設 | 開き直し・失敗からの戻り・確認の画面・引継ぎ文書の 1 行・受理の確かめ | `switch_decide`・`pending_input`・`handoff_index`・`notice`・`context_thresholds`・`signals` | `ResumeSteps` | `_on_reopen`・`_on_fallback`・`_resume_failed`・`_first_route`・`_write_handoff_line`・`_version_notice`・`_launch_purpose`・`_confirm_seen`・`_on_confirm_pick`・`_on_confirm_wait`・`_confirm_stuck`・`_prompt_ready`・`_delivered`・`_settle_delivered`・`_sent_status`・`_carry_to` |
| `plugins/ndf/src/ndf/domains/relay/screen_view.py` | 新設 | PTY の出力から今の画面を復元する | 端末のエミュレーターのライブラリ（`pyte` を候補。「再開の確認の画面」の「既存の部品の再利用」で決める） | `ScreenView` | `feed`・`lines`・`selected` |
| `plugins/ndf/src/ndf/domains/relay/account_share.py` | 新設 | 履歴の共有の同意の記録と、会話の持ち主の記録 | `account_registry`・`account_dir` | モジュール | `allowed`・`same_identity`・`share_lock`・`pair_locked`・`_digest`・`_version`・`request`・`apply`・`apply_now`・`_append`・`drop_for`・`owner`・`begin_move`・`set_owner`・`settle_move`・`approval_question` |
| `plugins/ndf/src/ndf/domains/hooks/guards/approval_record.py` | 新設 | 人の回答を承認の記録に残す（`AskUserQuestion` の PostToolUse） | `relay/signals` | モジュール | `check` |
| `plugins/ndf/src/ndf/domains/relay/cli_account.py` | 変更 | `ndf relay account share` | `account_share` | モジュール | `_account_share`（新設）、`parser`・登録の `remove` と登録し直し（変更。名前のロックの中で `drop_for` を呼ぶ） |
| `plugins/ndf/pyproject.toml`・`plugins/ndf/uv.lock`・`uv.lock` | 変更（ライブラリを採るときだけ） | 端末のエミュレーターの依存 | — | — | — |
| `plugins/ndf/src/ndf/domains/relay/wrapper_update.py` | 変更 | 更新の手と記録 | `plugin_update` | `UpdateSteps` | `_update_plugin`・`_log_update`（変更） |
| `plugins/ndf/src/ndf/domains/relay/plugin_update.py` | 変更 | 更新のコマンドと共有の結果 | — | `Updater`・`InstallKey`（新設）・モジュール | `Updater.__call__`・`Updater._update`（変更）、`read_shared`・`write_shared`（新設） |
| `plugins/ndf/src/ndf/domains/relay/handoff_index.py` | 新設 | 引継ぎ文書の登録と、ラッパーの 1 行の書き込み | `signals`・`blocks`・`records/handoff_decide` | `Entry`・モジュール | `register`・`lookup`・`verify`・`resume_command`・`write_wrapper_line`・`transfer`・`drop`・`sweep`・`doc_lock` |
| `plugins/ndf/src/ndf/domains/relay/pending_input.py` | 新設 | 渡していない入力の保存・移し・受理の記録 | `signals` | `Pending`・`Item`・`PendingError`・モジュール | `valid_session_id`・`locked`・`save`・`open_for`・`merge`・`move`・`mark_sent`・`mark_typed`・`sent_status`・`notify_unknown`・`write_accepted`・`accepted`・`settle`・`drop`・`retry`・`accept`・`drop_work`・`sweep_expired`・`show` |
| `plugins/ndf/src/ndf/domains/relay/notice.py` | 変更 | カットポイントの知らせと、バージョンの知らせの保存 | `signals` | `Notice`・モジュール | `lines`（変更）、`save_version`・`take_version`（新設） |
| `plugins/ndf/src/ndf/domains/hooks/guards/turn.py` | 変更 | 利用者の入力で数え手を数え直す。受理の記録とバージョンの知らせ | `pending_input`・`notice` | モジュール | `check`（変更）、`_accept`・`_version_context`（新設） |
| `plugins/ndf/src/ndf/domains/records/cli.py` | 変更 | `handoff check` が通った文書を登録する | `relay/handoff_index` | モジュール | `_handoff`（変更） |
| `plugins/ndf/src/ndf/domains/records/handoff.py` | 変更 | 引継ぎ文書を検査する | `records/handoff_decide` | モジュール | `check_text`（新設）・`check_file`（変更） |
| `plugins/ndf/src/ndf/domains/relay/hub.py` | 変更 | 直前の会話の ID と作業の識別子をラッパーへ渡す | `registry`・`signals` | モジュール | `restart`・`spawn`（変更）、`_last_segment`・`_confirm_matches`（新設） |
| `plugins/ndf/src/ndf/domains/relay/cli.py` | 変更 | `ndf relay` の引数と出力 | `hub`・`pending_input`・`notice` | モジュール | `_parser`（変更。`restart` に `--confirm-choice`・`--choices`・`--session`・`--work`・`--screen`・`--account-to`・`--answer`・`--request` を足す）・`_spawn_flags_error`・`_notice`（変更）、`_pending`（新設） |
| `plugins/ndf/src/ndf/progress/lane/launch.py` | 変更 | レーンのラッパーの起動 | `ndf relay`（サブプロセス） | モジュール | `spawn`・`replace`・`_spawn_args`（変更）、`confirm`（新設） |
| `plugins/ndf/src/ndf/progress/lane/liveness.py` | 変更 | レーンの生死の判定 | — | モジュール | `judge`（変更） |
| `plugins/ndf/src/ndf/progress/plan/run.py` | 変更 | 続きの起動・確認の予約の起動・作業の完了の片付け | `lane/launch` | モジュール | `launch_lane`・`_relaunch`・`lanes_workflow`（変更）、`write_confirm`・`confirm_due`・`drop_pending`（新設） |
| `plugins/ndf/src/ndf/progress/plan/cli.py` | 変更 | `ndf lanes confirm` の振り分けと回答の記録 | `run` | モジュール | `_cmd_confirm`（新設） |
| `plugins/ndf/src/ndf/progress/plan/cli_parser.py` | 変更 | `ndf lanes confirm` の引数 | — | モジュール | `confirm` の parser（変更。`<名前>` と 2 回目の `--approved`。`--choice` は持たない。選んだ選択肢は承認の記録から読む） |
| `plugins/ndf/contracts/hooks/guards.json` | 変更 | `relay-marker` の `params.resume_fence`、`approval-record` の guard の登録（`AskUserQuestion` の PostToolUse） | — | — | — |
| `plugins/ndf/contracts/limits/relay.plugin-update.json` | 変更 | `fresh_seconds`・`recover_seconds` | — | — | — |
| `plugins/ndf/contracts/limits/relay.resume-confirm.json` | 新設 | 画面ごとの見出しのマーカー・選択中の行のマーカー・選択肢ごと・画面ごとのキー列と確かめる文字・自動で選ぶ目的と選択肢、`step_seconds`・`appear_seconds`・`pending_days`・`prompt_marks`・`share_request_hours` | — | — | — |
| `plugins/ndf/contracts/limits/relay.handoff-index.json` | 新設 | `sweep_count` | — | — | — |
| `plugins/ndf/contracts/schemas/limits.schema.json` | 変更 | 上の 3 つの設定の形 | — | — | — |

設計書の「設計の結果」に挙がるが、関数を変えないファイルは次の 2 つである。`claude_args.py` は、利用者が `--resume` に渡した値をこれまでの `Parsed.resume` から読むので変えない。`progress/plan/keep.py` は、本数の判定と起動の打ち方を `run.py` が持つので変えない。

## 基準の文書と restart の Skill

満たす決定: 決定 1・4・5・6・15、受け入れ条件 1・2・3・4

分け方の理由: 基準の本文は `context-window.md` の新しいセクション「起動し直しの経路」だけが持ち（決定 1）、ほかの文書はリンクする。関数は持たない。

### 関数の仕様

この構成要素は文書だけで、関数を持たない。変える文書と中身は次の表のとおりである。

| 文書 | 変える中身 |
| --- | --- |
| `plugins/ndf/skills/development-workflow/references/context-window.md` | 「起動し直しの経路」を新設し、設計書の「場面ごとの経路」の 2 つの表を置く。カットポイントで切る理由は、2 つの値（判断開始の値と運用上限）を定めるセクションへ移す。カットポイントの手順を「`ndf relay context resolve` の `metrics.over` が真なら `ndf-next`、偽なら引継ぎ文書を更新して `check` を通し、次の工程へ進む。ランタイムが Claude Code でなければ読まずに切る」にする |
| `plugins/ndf/skills/restart/SKILL.md` | `ndf relay notice` の `metrics.reopen` と `ndf relay context resolve` の `metrics.over` を読んで、`ndf-resume` か `ndf-next` を出す。どちらでも先に引継ぎ文書を更新して `check` を通す（文書を持てない会話は除く）。内側で文脈を捨てる手段は足さない（決定 15） |
| `relay.md`・`relay-accounts.md`・`relay-background.md`・`handoff.md`・`parallel.md`・`waiting.md`・`asking.md`・`development-workflow/SKILL.md` | 基準の本文を消してリンクにする。`relay.md` に `ndf-resume`・`resume.json`・戻りの 1 行・確認待ち・`pending show / accept / retry / drop` を足す。`handoff.md` の「書く・消すのは conductor だけ」に、ラッパーのマーカーの付いた 1 行の例外を足す（決定 12）。`parallel.md` は行を増やさず、500 行のまま直す |
| `glossary.md`（Skill の側と `docs/`）・`docs/glossary/glossary.json`・`ndf-relay.md`・`ndf-context.md` | 設計書の「用語」の表のとおり足すか、意味を変える |

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `restart` の Skill の手順 | 引継ぎ文書を書けない・`check` が通らない | 文書の違反、書き込みの失敗 | `ndf records handoff check` の結果 JSON | ブロックを出さずに止める（決定 12） | 理由を会話で伝える | 直して打ち直せる |
| `restart` の Skill の手順 | `notice` か `context resolve` を読めない | ラッパーの外・古いラッパー | 結果 JSON の `metrics` | `notice` を読めなければ `reopen` を偽として扱い、`ndf-next` を出す。`reopen` が真で `context resolve` の `over` を読めなければ、内側とみなして `ndf-resume` を出す（設計書「文脈と制約」） | 無し | — |

### 単体テストの観点

`.md` の文言と突き合わせるテストは書かない。受け入れ条件 1 は読んで確かめる（設計書の「テスト設計」）。

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| （文書） | 受け入れ条件 1 が挙げる 6 つの文書（`restart` の SKILL.md・`relay.md`・`relay-accounts.md`・`context-window.md`・`handoff.md`・`parallel.md`）について、基準の本文が `context-window.md` の 1 つのセクションだけにあり、ほかの 5 つが本文をコピーせずにリンクしていることを、レビューで読む | — | — |

## `ndf relay context resolve`

満たす決定: 決定 3、受け入れ条件 3・4

分け方の理由: 超過の判定（`over`）は、コマンド・ラッパー・ハブが同じ関数を呼ぶ（決定 3）。会話の記録の探し方は、ラッパーが子に渡した環境で組むパスを持っているので、会話の ID だけで探す関数（`session_transcript`）はコマンドの側だけが使う。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `over` | `context_thresholds.py` | 新設 | `(tokens: Optional[int], t: Thresholds) -> bool` | `tokens` が `t.decide_from` 以上なら真、`None` なら偽 |
| `session_transcript` | `context_thresholds.py` | 新設 | `(environ: Mapping[str, str], session_id: str) -> Optional[Path]` | Claude Code の設定の根の `projects/*/<会話の ID>.jsonl` を探し、1 つに決まればそのパスを返す |
| `_context_resolve` | `cli_context.py` | 変更 | `(args: argparse.Namespace) -> int` | これまでの値に `metrics.tokens`・`metrics.over` を足す |

- `session_transcript`
  - 事前条件: `session_id` は `signals.SESSION_ID_RE` に合う（合わなければ探さずに `None`）
  - 副作用: ディレクトリの一覧を読むだけ
- `_context_resolve`
  - 事後条件: `CLAUDE_CODE_SESSION_ID` が無い・記録が無い・読めないときも終了コード 0 で、`tokens` は `null`、`over` は偽

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `session_transcript` | 記録が無い・2 つ以上ある | 会話の ID が別の設定の根にある、同じ ID が別のディレクトリにある | glob の結果の数 | `None` を返す（読めないとして内側） | 無し | 再実行できる |
| `_context_resolve` | 記録を読めない | 壊れた記録・権限 | `observe.context_tokens` が `None` | 既定値で続ける（`tokens: null`・`over: false`） | 終了コード 0 | 再実行できる |

2 つ以上見つかったときに最も新しいものを選ばないのは、別のディレクトリの同じ ID を取り違えると経路を誤るためである。読めないときは内側とみなすので、誤りは「切らない」側に倒れ、運用上限の仕組みが受け止める（決定 3 の代償）。

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `over` | `switch_decide._context_over`（運用上限との比較） | `grep -rn "context_limit\|decide_from" plugins/ndf/src/ndf/domains/relay` | 使えない。比べる値が運用上限で、判断開始の値ではない。`_context_over` は変えない |
| `session_transcript` | `observe.transcript_path`（作業ディレクトリから組む） | `grep -rnE "def (transcript_path\|find_transcript)"` | 使えない。conductor は worktree の中で打つので起動ディレクトリが分からない（決定 3 の理由）。量の読み取りは `observe.context_tokens` を使う |

### 単体テストの観点

`plugins/ndf/tests/domains/relay/test_context_thresholds.py`

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `over` | 判断開始の値より多いと真 | ちょうどで真、1 少ないと偽 | `None` で偽 |
| `session_transcript` | 1 つだけあるとそのパス | — | 無い・2 つある・形の違う ID で `None` |
| `_context_resolve` | `tokens` と `over` が入る | — | 会話の ID が無い・記録が壊れているとき終了コード 0 で `null`・偽 |

## relay-marker の hook

満たす決定: 決定 4、受け入れ条件 2・3

分け方の理由: `ndf-resume` は `ndf-next` と同じ守り（作業が残る間は書かない）を通すので、同じ `_mark` を書き先だけ変えて使う。ファイルの書き方は `signals` の 1 つの内部の関数にまとめ、`next.json` と `resume.json` で重ねて持たない（Value 11）。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `check` | `relay_mark.py` | 変更 | `(ctx, svc) -> Verdict \| None` | `ndf-next` が無ければ `params.resume_fence` のブロックを探し、あれば `resume.json` を書く。両方あれば `ndf-next` だけを書く |
| `_mark` | `relay_mark.py` | 変更 | `(ctx, directory: Path, block: str, counted: tuple[int, int], notes: dict, write: Callable[..., bool]) -> Verdict` | 作業が残れば変更要求、無ければ `write` でブロックを書く |
| `write_resume` | `signals.py` | 新設 | `(directory: Path, session_id: str, block: str, goal_active: bool, wait: float) -> bool` | `resume.json` を `next.json` と同じ形で書く |
| `read_resume` | `signals.py` | 新設 | `(directory: Path) -> Optional[dict[str, Any]]` | `resume.json` を読む |
| `write_next` | `signals.py` | 変更 | シグネチャは変えない | 書き方を内部の関数 `_write_block(directory, file, ...)` へ移し、`write_resume` と共有する |

- `check`
  - 副作用: `resume.json` を書く。`ndf-resume` のブロックは `blocks.fenced` で取り出し、中身が空でない 1 件だけのときに採る。空のブロックや 2 つ以上のブロックがあれば書かない
  - `ndf-resume` に `blocks.last_block` を使わない。`last_block` は、ブロックが 2 つ以上あれば最後の 1 件を返し、中身が空なら空の文字列を返す。そのため、同じ会話を開き直す指示を取り違えるおそれがある。`ndf-next` の取り出し方（`last_block`）は、これまでの契約のまま変えない

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `check` | 作業が残る | バックグラウンドの作業 | `_remaining` | 変更要求（これまでどおり） | 会話へ理由 | 作業が終われば書き直せる |
| `write_resume` | 書けない・ロックを取れない | 権限・競合 | `signals.held` | `False` を返し、判定の記録に残す | 無し（ラッパーは起動し直さない） | claude がブロックを出し直せば書ける |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `write_resume`・`read_resume` | `signals.write_next`・`read_next` | `grep -n "def write_next\|def read_next" plugins/ndf/src/ndf/domains/relay/signals.py` | 使う。書き方と読み方を内部の関数へ移して共有し、ファイル名だけを変える |

### 単体テストの観点

`plugins/ndf/tests/domains/hooks/test_guards.py`

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `check` | `ndf-resume` だけで `resume.json` が書かれ、`next.json` は書かれない | 両方あると `next.json` だけ | 空のブロック、2 つ以上のブロック（中身が同じでも）で書かない。作業が残ると変更要求 |

## ラッパーの判定（`switch_decide`）

満たす決定: 決定 4・10、受け入れ条件 2・9・12・13・14、I3

分け方の理由: 判定は状態（`SectionState`）だけを読む純粋な関数のまま保つ。失敗の判定（決定 10）と確認の画面のマーカーは、画面と記録を読む必要があるのでラッパー（`wrapper_resume`）が求めて `SectionState` に入れる。ログの `why` を手から引けるよう、`Step` に `why` を持たせる（詳細設計で決めた。`restart` の手は異常終了と無応答の両方に使われ、手の名前だけでは分けられないため）。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `SectionState` | `switch_decide.py` | 変更 | 項目 `resume_block: Optional[str]`・`resume_age_seconds: float`・`resume_failed: bool`・`confirm: Optional[str]`（`"pick"`・`"wait"`・`None`）を足す | 判定の材料 |
| `Step` | `switch_decide.py` | 変更 | 項目 `why: Optional[str] = None` を足す | ログの `why` の値を手と一緒に返す |
| `decide` | `switch_decide.py` | 変更 | シグネチャは変えない | `ndf-next` の枝の後に `resume_block` の枝（手 `reopen`、`why="restart_request"`）を置く。`_limit_or_auth` の後に `_confirm` を置く |
| `_confirm` | `switch_decide.py` | 新設 | `(state: SectionState) -> Optional[Step]` | `confirm` が `"pick"` なら手 `confirm_pick`、`"wait"` なら手 `confirm_wait`、無ければ `None` |
| `_ended` | `switch_decide.py` | 変更 | シグネチャは変えない | `resume_failed` なら手 `fallback`（再起動ループの検出を通す）、ほかの非 0 は `restart`（`why="abnormal_exit"`） |
| `_alive` | `switch_decide.py` | 変更 | シグネチャは変えない | 無応答の `restart` に `why="stalled"`、引継ぎの `handover` に `why="over_limit"` を付ける |

### 分岐の条件と結果

上から順に最初に当たった行で決まる。太字の行がこの設計で足す行で、ほかはこれまでの順のままである。

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `decide` | 質問の止まりの保持・API キーの子の停止・拒否の上限 | これまでどおり（`_overriding`） |
| `decide` | 回答待ちの質問がある | これまでどおり（`_question`）。`reopen`・`fallback` より先なので I3（回答待ちの質問がある間は、どの経路でも起動しない）を守る |
| `decide` | 利用上限・認証の失敗 | これまでどおり（`account`、`why="account"`） |
| `decide` | **`confirm` がある** | **`confirm_pick` か `confirm_wait`** |
| `decide` | `next_block` がある | `switch`（`why="over_limit"`）。静かな時間を待つのはこれまでどおり |
| `decide` | **`resume_block` がある** | **`reopen`。`next_block` と同じく、子が動いていて静かでなく、ブロックが新しい間は `wait`** |
| `decide` | 子が終わった・**`resume_failed`** | **`fallback`** |
| `decide` | 子が終わった・非 0 | `restart`（`why="abnormal_exit"`） |
| `decide` | 運用上限を超えた | `handover`（1 回だけ。I6 の `handover_asked`） |
| `decide` | 無応答 | `restart`（`why="stalled"`） |

- `confirm` を `next_block` より先に置くのは、確認の画面が出ている子は応答を書けず、ブロックも出ないためである。質問より後に置くのは、確認の画面の間は質問を出せないので、順を入れ替えても結果が同じで、I3 の守り（回答待ちの質問がある間は起動しない）を判定の先頭に保てるためである
- 停止シグナルファイル（I3・受け入れ条件 14）は、手を打つ側（`_before_start`）がこれまでどおり読むので、判定の順には足さない

### 異常系の処理

`decide` は例外を出さない。読めない材料はラッパーが `None`・偽で渡す。

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `decide` | `fallback` が続く | 戻った会話も起動に失敗する | `_spin_or` | `spin`（これまでの再起動ループの検出で止める） | `ndf-relay:` の 1 行 | 利用者が直して起動し直す |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `_confirm` | `_limit_or_auth`（画面から読んだ材料で手を返す形） | `switch_decide.py` を読む | 形をそろえる。確認の画面の手を返す関数はこれまで無い |

### 単体テストの観点

`plugins/ndf/tests/domains/relay/test_relay_decide.py`

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `decide` | `resume_block` で `reopen`。`resume_failed` で `fallback`。`confirm="pick"` で `confirm_pick` | ブロックを書いた直後で子が動いていれば `wait` | 質問があると `reopen`・`fallback` を返さない。`next_block` と両方で `switch` |
| `_ended` | 非 0 で `why="abnormal_exit"` | 終了コード 0 で `finish` | 再起動ループで `spin` |

## ラッパーの起動（開き直し・失敗からの戻り・ログ）

満たす決定: 決定 2・5・7・9・10・12・16、受け入れ条件 2・5・6・8・9・10・11、I1・I2・I4・I6・I7・I8

分け方の理由: 手ごとの処理は `wrapper_resume.ResumeSteps` に置き、`wrapper.py` の `_act` は振り分けだけを持つ。アカウントの判定は、これまでカットポイントだけが使っていた `_cut_choice` を `_launch_choice` に改名し、回答の受け渡しを除くすべての起動の直前に呼ぶ（決定 7）。判定の中身は、これまでの見回りと同じ `account_decide.choose("running", …)` で、新しい関数は作らない。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `Launch` | `wrapper.py` | 変更 | 項目 `why: str`・`fallback: bool = False`・`deliver: bool = False`・`work: Optional[str] = None`・`carried: Optional[str] = None` を足す | 起動の理由・戻りか・入力を渡す起動か・作業の識別子・保存した入力を持つ会話の ID |
| `Section` | `wrapper.py` | 変更 | 項目 `why`・`resumed: bool`・`stopped: bool`・`sent_digest: Optional[str]`・`work: Optional[str]` を足す | 失敗の判定と受理の確かめの材料 |
| `_state` | `wrapper.py` | 変更 | シグネチャは変えない | `resume.json`・`_resume_failed`・`_confirm_seen` の結果を `SectionState` へ入れる |
| `_act` | `wrapper.py` | 変更 | シグネチャは変えない | 手 `reopen`・`fallback`・`confirm_pick`・`confirm_wait` を `ResumeSteps` へ振り分ける |
| `_launch_choice` | `wrapper.py` | 変更（`_cut_choice` を改名） | `(self, sec: Optional[Section]) -> Choice` | 子を起動する直前のアカウントの判定。見回りと同じ `account_decide.choose("running", …)` を、見回りが保存した使用率で呼ぶ。呼ぶのは `_start` の中の 1 か所だけにする（下の箇条） |
| `_on_switch` | `wrapper.py` | 変更 | シグネチャは変えない | 新しい会話の起動の前に、渡していない入力を新しい会話へ移す（`_carry_to`）。中止の指示があれば起動せずに止まる |
| `_on_resume`・`_on_handover` | `wrapper.py` | 変更 | シグネチャは変えない | 子を止めた後に `_write_handoff_line` を呼ぶ。アカウントの判定は自分では呼ばず、`_start` に任せる |
| `_relaunch` | `wrapper.py` | 変更 | `(self, step, sec, choice, reason, handover_asked) -> Optional[Ended]`（変えない） | `_before_start(update=True, deadline=…)` で更新する（I2）。復旧の手（異常終了・無応答・アカウントの切り替えで起動し直す手。設計書の決定 8 の表の「作業が止まっている復旧」の行）は `recover_seconds` の期限を渡し、ほかの手は期限を渡さない |
| `_before_start` | `wrapper.py` | 変更 | `(self, update: bool, at: str, deadline: Optional[float] = None) -> Optional[Ended]` | 期限を `_update_plugin` へ渡す。期限を過ぎたら前のセグメントの起動先のまま続ける |
| `_start` | `wrapper.py` | 変更 | シグネチャは変えない | 回答の受け渡しを除くすべての起動で、子を起動する直前に `_launch_choice` を呼び、選んだアカウントで起動する。起動の行に `route`・`why`・`fallback`・`launch_id`・`context_tokens`・`plugin`・`update`・`handoff_write` を書く。`set_launch(…, reopen=True)` を書く。`req.deliver` なら受理の環境変数を渡す。`_version_notice` で最初の入力に知らせを足すか、知らせの保存を書く |
| `_first_start` | `wrapper.py` | 変更 | シグネチャは変えない | ハブが渡した起動の要求（`signals.take_reopen`）があれば、`_first_route` で開く会話を決める。このときは復旧の経路として、`wrapper.json` の前のセグメントの起動先を読み、`recover_seconds` の期限を `_before_start` へ渡す（下の箇条）。端末で `--resume <ID>` なら、その ID の保存を引く |
| `_try` | `wrapper_launch.py` | 変更 | シグネチャは変えない | 保存した入力を渡す起動（`req.deliver`）では、アカウントの種類によらず最初の入力を引数に載せずに `held` に入れる。例外は無い。下の「再開の確認の画面」の「入力欄の判定」で通常の入力欄と判定してから送る。これまでは API キーの子の回答だけがこの形だった。端末へ送る直前に `pending_input.mark_typed` で `typed_at` と `transcript_offset` を書き、書き終えてから送る |
| `_on_reopen` | `wrapper_resume.py` | 新設 | `(self, step: Step, sec: Section) -> Optional[Ended]` | `ndf-next` と同じ守りで子を止め、`resume.json` を消し、同じ会話を `--resume` で開く |
| `_resume_failed` | `wrapper_resume.py` | 新設 | `(self, sec: Section) -> bool` | 決定 10 の 4 つの条件を確かめる |
| `_on_fallback` | `wrapper_resume.py` | 新設 | `(self, step: Step, sec: Section) -> Optional[Ended]` | 登録した引継ぎ文書の再開コマンドで新しい会話を起動するか、`ndf-relay:` の 1 行で止まる |
| `_first_route` | `wrapper_resume.py` | 新設 | `(self, reopen: Mapping[str, Any]) -> Launch` | ハブが渡した会話の ID と作業の識別子・文脈の量・保存した入力から、最初の起動（経路と入力）を決める |
| `_carry_to` | `wrapper_resume.py` | 新設 | `(self, src: str, dst: str, work: Optional[str]) -> Union[str, Ended, None]` | 切り替え元の保存を受理の確かめの後に移し、続けて渡す入力を返す。中止の指示なら止まりを返す |
| `_write_handoff_line` | `wrapper_resume.py` | 新設 | `(self, sec: Section, why: str) -> str` | 登録した引継ぎ文書の「現在地」のマーカーの 1 行を書き換え、`handoff_write` の値を返す |
| `_version_notice` | `wrapper_resume.py` | 新設 | `(self, req: Launch, before: Optional[str], after: Optional[str]) -> str` | バージョンが替わった起動で、入力があれば末尾に 1 行を足した入力を返し、無ければ知らせの保存と端末の 1 行を書いて空を返す |

- `_launch_choice` の呼び出し位置
  - 子を起動する処理は、`_on_reopen`・`_on_fallback`・`_on_switch`・`_relaunch`・`_first_start`（ハブ経由も端末も）のどれも、最後に `_start` を通る。そこで、判定は `_start` の中の 1 か所だけで呼ぶ。手ごとに呼ぶと、新しく足す手で呼び忘れ、切り替え対象のアカウントで子を起動してしまう。その直後に見回りがアカウントを替えると、子の CLI の起動が 1 回増える（決定 7・受け入れ条件 6）
  - 回答の受け渡し（`req.why == "answer"`）では呼ばない（決定 7）
  - 手 `account` の起動では、手を決めたときの選択をそのまま使い、判定を 2 回しない
- `_first_start` の更新の期限（決定 8）
  - 新しく起動したラッパーのプロセスは、`launched_root` が `None` から始まる。そこで、セグメントを起動するたびに、確かめた起動先の根を `wrapper.json` の項目 `launched_root` へ書く。ハブ経由の最初の起動では、それを前のセグメントの起動先として読む
  - ハブが渡した起動の要求（`why` が `restart`・`continue`・`confirm`）は、止まったか待っていたレーンを動かす復旧の経路である。前のセグメントの起動先が読め、そのディレクトリがあるときだけ、`recover_seconds` の期限を渡す。期限を過ぎたら、その起動先で子を起動する
  - 前のセグメントの起動先が読めないか、ディレクトリが無いとき（古いラッパーの状態・キャッシュの削除）は、時間切れのときに使う起動先が無い。この場合は期限を置かず、これまでの上限で更新する
  - 端末で利用者が起動した最初のセグメントは、これまでどおり期限を置かない（設計書の決定 8 の表）
- `_resume_failed`
  - 事前条件: 子が終わっている
  - 事後条件: 真になるのは、次の 4 つがすべて成り立ち、会話の開始の記録を書く SessionStart の hook（`relay-busy`）を止めていないときだけ
    - `sec.resumed`（会話の ID を指定して `--resume` した）
    - `signals.read_busy` が `None`（会話の開始の記録が無い）
    - `not sec.stopped`
    - 終了コードが 0 以外
- `_on_fallback`
  - 副作用: `handoff_index.lookup`・`verify` で文書を読む。`pending_input.move` で入力を移す。起動できたら `handoff_index.transfer` で登録を新しい会話の ID へ移す
  - 事後条件: 起動した子の最初の入力は次の順に並ぶ（I4）
    1. 再開コマンド
    2. 現在地を確かめる 1 文（`wrapper_at` が `checked_at` より新しいか `handoff_write` が `failed` のときだけ）
    3. 渡すはずだった入力
- `_write_handoff_line`
  - 事前条件: 子が終わっているか、ラッパーが止めた後である（決定 12 の書き込みの排他）
  - 副作用: 引継ぎ文書と登録を書き換える（`handoff_index.write_wrapper_line`）

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_on_reopen` | 子を止められない | 作業が残る・質問がある | `_stop_if_clear` | 起動し直さず待つ（`ndf-next` と同じ） | 無し | `resume.json` を残し、次の見回りで再試行 |
| `_on_fallback` | 登録・文書・再開コマンドが無い、I7 で一致しない | `check` を打っていない会話、文書の書き換え | `lookup`・`verify`・`resume_command` | 止める（`precondition`） | `ndf-relay: 会話 <ID> を --resume で開けず、…`（設計書のコントラクト）。名前つきと端末で続け方を分ける | 保存した入力は残す。利用者かオーガナイザーが続けられる |
| `_on_fallback` | 渡すはずだった入力に中止の指示がある | — | `pending_input.open_for` | 止める（`precondition`） | 中止の指示を渡せない 1 行 | 保存を残し、オーガナイザーへ知らせる |
| `_carry_to` | 移すときにロックを取れない | 別の起動が同じ会話を引き受け中 | `pending_input.locked` | 入力を移さずに新しい会話を起動し、ログに残す | 無し | 保存は元に残り、次の起動で移す |
| `_write_handoff_line` | 書けない・一致しない | 文書が無い・識別子が違う | `write_wrapper_line` の返り | 既定値で続ける（起動し直しは続ける） | 無し。ログの `handoff_write` が `failed`・`mismatch`・`none` | 次の起動し直しで書き直す |
| `_version_notice` | 知らせの保存を書けない | 権限 | `notice.save_version` の例外 | 既定値で続ける | 端末の 1 行とログ | 無し |
| `_start` | ログを書けない | ディスク | `_log` | 既定値で続ける（起動は止めない。設計書の非機能） | 無し | — |
| `_launch_choice` | 指定が壊れている | 利用者の設定 | `accounts.AccountError` | 止める（これまでの `_halt_broken`） | `ndf-relay:` の 1 行 | 直して起動し直す |

`_carry_to` でロックを取れなくても新しい会話を起動するのは、切り替えを止めると引継ぎを書き終えた会話が上限を超えたまま残るためである（設計書「切り替え先へ移す手順」と同じ理由）。

### 分岐の条件と結果

`_first_route` は、ハブが渡した起動の要求から、最初の起動の経路と入力を決める。設計書の「中止の指示を先に決める」に合わせ、次の 3 つの手順で決める。

1. 対象の作業と会話を決める（下の 1 つ目の表）
2. 対象の作業の保存と、新しく渡された入力の両方を見て、中止の指示があるかを決める。中止の指示があれば 2 つ目の表の 1 行目で決まり、文脈の量は読まない
3. 中止の指示が無ければ、文脈の量で経路を決める（2 つ目の表の残りの行）

2 種類の `why` を混同しないよう、名前を分けて扱う。

| 呼び名 | 値 | 書く側と読む側 |
| --- | --- | --- |
| 要求の `why` | `restart`・`continue`・`confirm` | ハブが起動の要求（`reopen.json`）に書き、`_first_route` が読む。判定表の条件はこの値で書く |
| 起動ログの `why` | ハブ経由の起動はすべて `lane_restart`。要求が無い起動は `start` | `_start` が起動の行に書く（設計書のコントラクトの 8 つ）。判定には使わない |

対象の作業と会話は、次の表で決める。「作業ごとの保存の会話」は `wrapper.json` の `works[<作業>]` である。

| 要求の `why` | 対象の作業 | 対象の会話 |
| --- | --- | --- |
| `confirm` | 確認待ちの記録の作業 | 確認待ちの記録の会話 |
| `restart` | 直前のセグメントの作業 | 直前の会話 |
| `continue` で、作業の識別子が直前と一致する | 渡された作業 | 直前の会話 |
| `continue` で、一致しないか直前の識別子が無い | 渡された作業 | 作業ごとの保存の会話。無ければ無し |
| 要求が無い、または直前の会話の ID が無い | 渡された作業（無ければ無し） | 無し |

経路は、上から順に最初に当たった行で決まる。

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `_first_route` | 対象の作業の保存か新しく渡された入力に中止の指示があり、対象の会話がある | 対象の会話を `--resume` し、中止の指示だけを送る。超過でも引継ぎを頼まない。この `--resume` に失敗したら、`_on_fallback` が新しい会話を起動せず、`precondition` で止まる（下の異常系の表）。保存は残す |
| `_first_route` | 中止の指示があり、対象の会話が無い | これまでどおり新しい会話を起動し、新しく渡された入力をそのまま送る（新しく渡された入力に中止の指示があれば、それも含めて送る）。開き直す会話が無いので、中止で止める作業の文脈も無い |
| `_first_route` | 要求の `why` が `confirm` | 記録した会話を `--resume`。文脈の量を読まない。最初の入力はその会話の保存（無ければ送らない）。失敗しても戻らない |
| `_first_route` | 要求の `why` が `restart` で内側 | 直前の会話を `--resume`。最初の入力は保存した入力か、無ければ決定 13 の続きの文 |
| `_first_route` | 要求の `why` が `restart` で超過 | 直前の会話を `--resume`。最初の入力は引継ぎのリクエスト。保存した入力は送らない（`ndf-next` の切り替えで移す） |
| `_first_route` | `continue` で作業の識別子が直前と一致し内側 | 直前の会話を `--resume`。最初の入力は保存した入力と渡された入力の重なりの結果（`pending_input.merge`） |
| `_first_route` | `continue` で一致し超過 | 新しい会話。`_carry_to` で保存を移し、渡された入力の後に続ける |
| `_first_route` | `continue` で一致しない・直前の識別子が無い | 新しい会話（I8）。作業ごとの保存の会話に前の作業の保存があれば、それを移す |
| `_first_route` | 直前の会話の ID が無い | これまでどおり登録の引数で新しい会話 |

中止の指示の判定を `confirm` より先に置くのは、確認待ちの間に新しく届いた中止を、確認の選択より先に扱うためである。対象の会話を決めてから中止を見るので、レーンを別の作業に使い回した起動でも、古い作業の会話へ中止を送ることは無い。新しく中止を受けた作業を、その作業の会話とは別の会話で起動することも無い。

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `WHY_START` などの `why` の値 | 定数 | `switch_decide.py`（`Step.why` の値の唯一の保存先） | 設計書のコントラクトの 8 つ |
| 起動の要求 `reopen/<要求の ID>.json` | 型（ハブが書き、その要求の ID を渡されたラッパーだけが 1 回読む） | ラッパーの状態のディレクトリ | `request`（要求の ID）・`session_id`・`why`（`restart` / `continue` / `confirm`）・`work`・`carried`・`confirm`（`choice`・`choices`）。以下、この文書の `reopen.json` はこのファイルを指す |
| `wrapper.json` の項目 `work`・`works`・`confirm`・`launched_root`・`request` | 型 | ラッパーの状態（`registry.write_state`） | 作業の識別子、作業の識別子 → 保存を持つ会話の ID の表、確認待ちの会話の ID・作業・選択肢の一覧と識別子、最後のセグメントの起動先の根、最後に引き受けた起動の要求の ID |
| `launch.json` の項目 `reopen` | 型 | `signals.set_launch` | 新しいラッパーは常に真 |
| 現在地を確かめる 1 文・続きの文・引継ぎのリクエスト・戻りの 1 行 | 定数 | `wrapper_resume.py`（引継ぎのリクエストはこれまでの `switch_decide.HANDOVER_PROMPT`） | 設計書の文 |

ラッパーは、ハブから引数で渡された要求の ID を、起動した後に `wrapper.json` の `request` へ書く。耐久ワークフローは、これで確認の予約がもう起動したかを確かめる（下の「レーンの起動」の `confirm_due`）。

`reopen.json` を登録簿の引数に入れないのは、登録簿の引数は次の `restart` でも使い回され、1 回だけの指定が残るためである（詳細設計で決めた）。

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| ハブの `restart`・`spawn` とラッパーの最初の起動 | 起動の要求・`wrapper.json` の確認待ちの記録 | 要求は起動ごとのファイルに分け、共有しない。ハブは要求の ID を振り、`reopen/<要求の ID>.json` を書いてから、同じ ID を引数で渡してラッパーを起動する。ラッパーは `take_reopen(dir, <要求の ID>)` で自分の要求だけを読んで消す。`--confirm-choice` の照合と、ラッパーが確認の記録を照合し直すところだけは、`reopen.lock`（`signals.held`）の中で行う | 同じレーンへ続きの起動と確認の起動が重なっても、どちらのラッパーもほかの起動の要求を読まない。ラッパーが要求を読んで照合し直したとき、確認待ちの記録が要求と合わなければ（間に別の起動が記録を変えた）、子を起動せずに `precondition` で止まり、要求のファイルは消す。読んだ後に終わっても、ハブが次の `restart` で新しい要求を書く |
| ラッパーの 1 行と `handoff check` | 引継ぎ文書と登録 | 文書ごとの `<名>.lock`（`handoff_index.doc_lock`） | 置き換える直前に識別子を確かめ直す（`mismatch`）。登録は何回書いても同じ結果 |
| 同じ会話を開く 2 つの起動 | 渡していない入力の保存 | 会話ごとの `<会話の ID>.lock` を ID の文字の順に取る（`pending_input.locked`） | `sent` を書いた起動だけが送る。下の「渡していない入力の保存」 |

### ログと記録の出力

| 関数 | 出すもの | レベルまたは書き先 | 出さないもの |
| --- | --- | --- | --- |
| `_start` | 起動の行（`kind: section`）に `route`・`why`・`fallback`・`launch_id`・`context_tokens`・`plugin`・`update`・`handoff_write`。これまでの `resume` は残す | `log.jsonl` | 最初の入力・起動の引数・作業ディレクトリ |
| `_on_fallback` | 戻ったか、止まったか（理由の区分） | `log.jsonl`・端末の `ndf-relay:` の 1 行 | 渡していない入力の本文（有無だけ） |
| `_on_confirm_pick` | 自動か予約で選んだ番号と一覧の識別子 | `log.jsonl` | 画面の全文 |

`context_tokens` は、起動し直すと決めた時点で前のセグメントの会話の記録（`_recorded_transcript`）から `observe.context_tokens` で読む。

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `_on_reopen` | `_on_switch` の止め方（`_stop_if_clear`・`_not_stopped`） | `wrapper.py` の `_on_switch` を読む | 使う。守りの 5 つ（決定 4）をそのまま通す |
| `_resume_failed` | `signals.read_busy`（会話の開始の記録）、`exit_code` | `grep -n "def read_busy\|def exit_code"` | 使う |
| `_on_fallback` | `_start`・`Launch` | — | 使う。`resume=False`・`fallback=True` の `Launch` で起動する |
| `_first_route` | `context_thresholds.over`・`observe.context_tokens` | 上の構成要素 | 使う |
| `_write_handoff_line` | `handoff_index.write_wrapper_line` | — | 使う。書き方はそちらに置き、ラッパーは理由と時刻を渡すだけ |
| `_version_notice` | `markers.mark`（中継が送った入力のマーカー） | `turn.py` を読む | 使う。足した 1 行を含む入力にも、これまでどおりマーカーを付ける |
| `_launch_choice` | `_cut_choice`・`account_decide.choose` | `grep -n "account_decide.choose" wrapper*.py` | 使う。改名だけで判定の中身は変えない |
| `_carry_to` | `pending_input.move`・`accepted`・`settle` | 下の「渡していない入力の保存」 | 使う。ラッパーの側は起動の ID と作業を渡すだけ |

### 単体テストの観点

`plugins/ndf/tests/domains/relay/test_relay_wrapper_resume.py`（新設のテストは `wrapper_resume` の手ごとに置く）、`test_relay_wrapper.py`・`test_relay_wrapper_guard.py`・`test_relay_wrapper_version.py`

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `_on_reopen` | `resume.json` で同じ会話の ID の `--resume`、`why="restart_request"` | — | 質問・停止シグナルファイル・再起動ループで起動しない（受け入れ条件 12・14） |
| `_resume_failed` | 4 つの条件がそろうと真 | 終了コード 0・開始の記録がある・ラッパーが止めた・ID の無い `--resume` で偽 | `relay-busy` を止めた環境で偽 |
| `_on_fallback` | 再開コマンド＋入力で新しい会話、登録が新しい ID へ移る | `wrapper_at` が新しいと現在地の 1 文が入る | 登録・コマンドが無い・I7 の不一致・中止の指示で起動せず 1 行（受け入れ条件 10） |
| `_first_route` | 上の判定表の各行。会話の ID がある要求の `why` が `restart` の起動で、内側なら同じ会話の `--resume` と保存か続きの文、超過なら同じ会話の `--resume` と引継ぎのリクエスト。起動ログの `why` は `lane_restart` | 判断開始の値ちょうどで超過。中止の指示が保存にだけある場合と、新しい入力にだけある場合の両方で、対象の会話へ中止だけを送る | 作業の識別子が違うと新しい会話（I8）。使い回したレーンで、古い作業の保存の中止を新しい作業の起動へ送らない。中止を送る `--resume` が失敗すると、新しい会話を起動せずに `precondition` で止まる |
| `_write_handoff_line` | ラッパーの行が 1 つだけになり、`checked_at` を含む | 2 回書いても行は 1 つ | 子が動いている間は呼ばれない。一致しない文書に書かない |
| `_version_notice` | 入力のある起動の末尾に 1 行 | バージョンが同じなら何も足さない | 入力の無い起動へ何も送らず、保存と端末の 1 行 |
| `_start` | 各経路の行が 8 つの項目を持つ | 最初のセグメントの `context_tokens` は `null` | 項目の無い古い行を読む側が落ちない（受け入れ条件 11） |
| `_launch_choice` | 見回りと同じ判定で選ぶ。超過のカットポイントの直後に見回りが起動し直さない。`reopen`・`fallback`・ハブ経由の `_first_start` の起動でも 1 回だけ呼ばれ、切り替え対象のアカウントで起動しない | 替えないときは今のアカウント。手 `account` では 2 回目を呼ばない | 判定だけで新しい会話を起動しない（受け入れ条件 6）。回答の受け渡しでは呼ばない |
| `_first_start` | ハブ経由の起動で `recover_seconds` の期限が更新へ渡り、時間切れなら `wrapper.json` の前の起動先で起動する | 端末の最初の起動では期限を渡さない | 前の起動先が無い・ディレクトリが無いときは期限を渡さない |

## ラッパーの起動（プラグインの更新）

満たす決定: 決定 8、受け入れ条件 5、I2

分け方の理由: 共有の結果と期限は `plugin_update.Updater` の中に置き、ラッパーは期限を渡して結果を記録するだけにする。更新のロックを持つのが `Updater` なので、ロックの前後の鮮度の確かめも同じ場所に置く（決定 8）。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `InstallKey` | `plugin_update.py` | 新設 | `NamedTuple(market: str, url: str, scope: str, config_dir: str)` | 「同じ導入」の 3 つを持つ。導入元（`market` と `url`）・スコープ・設定ディレクトリである |
| `read_shared` | `plugin_update.py` | 新設 | `(path: Path, key: InstallKey, now: float, fresh: float) -> Optional[Updated]` | 鍵が一致し `fresh` 秒以内の `updated` か `up_to_date` の結果を返す |
| `write_shared` | `plugin_update.py` | 新設 | `(path: Path, key: InstallKey, got: Updated, now: float) -> None` | ロックを持ったまま結果を書く |
| `Updater.__call__` | `plugin_update.py` | 変更 | `(self, deadline: Optional[float] = None) -> Updated` | ロックの前と後に `read_shared` を確かめ、あれば結果 `shared` で一覧から起動先を決める。期限を過ぎたら結果 `timeout` |
| `Updater._update` | `plugin_update.py` | 変更 | `(self, deadline: Optional[float]) -> Updated` | 一覧の読み取り・ロックの待ち・2 つのコマンドの待ちを `deadline` で打ち切る。打ち切ったコマンドは止めずに背景で終わらせ、終わるまで更新のロックを持ち続ける（下の箇条） |
| `RESULTS` | `plugin_update.py` | 変更 | `shared`・`timeout` を足す | 結果の値の唯一の保存先 |
| `_update_plugin` | `wrapper_update.py` | 変更 | `(self, deadline: Optional[float] = None) -> Optional[Updated]` | 期限を渡して呼び、記録する |
| `_log_update` | `wrapper_update.py` | 変更 | シグネチャは変えない | 起動の行に載せる `update` と `plugin`（前と後）を覚える。`timeout` では `known_version` を進めない |

- `Updater.__call__`
  - 副作用: 共有の結果のファイル（更新のロックの横の `plugin-update.result.json`）を書く。`updated` か `up_to_date` のときだけ書く
  - 事後条件: `timeout` の結果の `target` は `UNKNOWN`。ラッパーは前のセグメントの起動先（`launched_root`）のまま起動し、一覧を読み直さない
- 期限を過ぎた後の更新のロック
  - これまでの `with signals.held(...)` の中から `timeout` を返すと、`with` を抜けた時点でロックが外れる。すると、まだ動いている更新のコマンドに、同じ導入を使う次のラッパーの更新が重なる
  - そこで、ロックを取ってからの更新（ロックの中の確かめ・2 つのコマンド・共有の結果の書き込み）は、背景のスレッドで動かす。ロックを取って放すのも、このスレッドが行う
  - 呼び出し元は、スレッドの終わりを `deadline` まで待つ。期限を過ぎたら待つのだけをやめて `timeout` を返す。スレッドはコマンドが終わるまでロックを持ち、結果を共有の結果へ書いてから放す
  - ロックを待つ間に期限を過ぎたときは、まだロックを取っていないので、スレッドはロックを取らずに終わる
  - ラッパーは、子が終わって自分が終わる前に、背景の更新のスレッドが終わるのを待つ。ラッパーが先に終わるとロックが外れ、コマンドだけが残るためである

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `Updater.__call__` | 共有の結果を書けない | 権限 | `write_shared` の `OSError` | 既定値で続ける（更新の結果は返す） | 無し | 次の更新で書く |
| `read_shared` | 読めない・形が違う・鍵が違う | 古いラッパー・別の設定ディレクトリ | JSON の読み取り | 結果が無いとして更新のコマンドを打つ | 無し | — |
| `write_shared` | 書けない | 権限 | `OSError` | 既定値で続ける（更新の結果は返す） | 無し | 次の更新で書く |
| `Updater._update` | 期限を過ぎた | 一覧・ロック・コマンドが遅い | `deadline` との比較 | 既定値で続ける（`timeout`） | 無し。ログの `update` が `timeout` | 次の起動で一覧を読み、結果を使う |
| `Updater._update` | コマンドの失敗 | ネットワーク | これまでどおり | これまでどおり（`failed`、今のバージョンで起動） | これまでの 1 行 | — |

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| 同じマシンの N 本のラッパーの更新 | 更新のロックと共有の結果 | これまでの更新のロック。鮮度をロックの前と、取った直後の 2 回確かめる。期限を過ぎて呼び出し元が `timeout` を返しても、ロックは実行中のコマンドが終わるまで背景のスレッドが持つ | 先に取った 1 本だけがコマンドを打ち、後の本数は `shared` になる。復旧の経路で待つのをやめても、同じ導入への更新のコマンドは重ならない |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `InstallKey` | `plugin_update.Origin`（導入元の名前と取得元） | `grep -n "class Origin" plugins/ndf/src/ndf/domains/relay/plugin_update.py` | 使う。`Origin` の 2 つにスコープと設定ディレクトリを足した組にする |
| `read_shared`・`write_shared` | `signals.write_json`・`replace_json` | `grep -n "def write_json\|def replace_json"` | 使う。置き換えで書くので、読む側が書きかけを読まない |

### 単体テストの観点

`plugins/ndf/tests/domains/relay/test_relay_plugin_update.py`・`test_relay_wrapper_version.py`（時計・一覧・更新の手は差し替える）

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `Updater.__call__` | 新しい結果があればコマンドを打たず `shared`。ロックを待つ間に別の結果が書かれたら取った後に `shared` | `fresh_seconds` ちょうど | 鍵が 1 つでも違う結果は使わない |
| `Updater._update` | 期限の内なら更新 | — | 期限を過ぎると `timeout` で一覧を読み直さない。差し替えたコマンドを止めたまま `timeout` を返した後も、同じ鍵の 2 本目の `Updater` はロックを取れず、コマンドを終わらせると取れる（時計とコマンドは差し替え、本物の時間は待たない） |
| `_relaunch` | `account`・`restart`・`handover`・`reopen`・レーンの起動で更新の手が呼ばれる。回答では呼ばない | 復旧の手（異常終了・無応答・アカウントの切り替え）だけ `recover_seconds` を渡す | 失敗しても起動する |
| `_first_start` | ハブ経由の最初の起動でも `recover_seconds` を渡す（決定 8） | — | 上の「ラッパーの起動（開き直し・失敗からの戻り・ログ）」の `_first_start` の行 |

## UserPromptSubmit の hook

満たす決定: 決定 9、受け入れ条件 9（入力の受理）、I4

分け方の理由: これまでの `turn` の guard に、受理の記録（`_accept`）とバージョンの知らせ（`_version_context`）の 2 つの関数を足す。どちらも同じ入力の時点で、会話の ID と起動の ID で引く小さなファイルを読み書きするだけで、新しい guard を足すほどの責務ではないためである（詳細設計で決めた）。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `check` | `turn.py` | 変更 | `(ctx, svc) -> Verdict` | 先に `_accept`、次にこれまでの数え直し、最後に `_version_context` を呼ぶ |
| `_accept` | `turn.py` | 新設 | `(ctx, svc) -> Optional[Verdict]` | 受理の環境変数があれば、入力の SHA-256 を、その起動で渡す予定の入力の SHA-256 と比べる。一致した入力でだけ受理の記録（SHA-256 と時刻）を書く。一致した入力で書けなければ、入力を止める `deny` を返す |
| `_version_context` | `turn.py` | 新設 | `(ctx, svc) -> Optional[str]` | 会話の ID が一致するバージョンの知らせの保存を読んで消し、添える文を返す |

- `_accept`
  - 事前条件: 受理の環境変数（`signals.launch_env` が入力を渡す起動でだけ渡す）がある。値は起動の ID と、渡す予定の入力の SHA-256 の組である
  - 予定の SHA-256 は、ラッパーが子を起動する前に決める。対象は実際に渡す本文（バージョンの知らせの 1 行と、起動の ID の 1 行（下の「受理の記録が無いときの扱い」）を足した後）である。同じ値を保存の `sent` にも書く。API キーの子へ後から端末で送る入力も、起動の前に本文が決まっているので、同じく起動の前に決める
  - 事後条件: 予定と一致しない入力（API キーの子で、保留した入力より先に利用者が打った入力など）は、記録を書かずに通す。受理の記録を確定させるのは、予定と一致した最初の入力だけで、確定した後は書き換えない
  - 副作用: `pending_input.write_accepted`
- `_version_context`
  - 副作用: `notice.take_version`（読んで消す）

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_accept` | 書けない | 権限・ディスク・想定しない例外 | `_accept` の中ですべての例外を捕まえる | 予定と一致した入力なら止める（入力を `deny` で拒む）。一致しない入力は通す | 入力が拒まれた理由 | 子は入力を実行しない。ラッパーは受理を確かめられず、次の起動で渡し直す |
| `_accept` | hook の時間切れ | マシンの過負荷 | Claude Code（`turn` は `fail_closed: false`） | 入力は記録なしで通る | 無し | 次の起動は、受理の記録が無いだけでは渡し直さない。会話の記録で照合し、受理が分からなければ自動で再送も削除もしない（下の「受理の記録が無いときの扱い」） |
| `_version_context` | 読めない・消せない | 権限 | `OSError` | 既定値で続ける（何も添えない）。hook のログに残す | 無し | — |

`_accept` が書けないときに入力を止めるのは、受理の記録が無いのに子が入力を実行すると、次の起動が同じ入力を渡し直して 2 回実行されるためである（設計書「保存する項目と保存先」）。hook の拒否は、ふつうは回数を数えられ、決まった回数を超えると案内へ弱められる。`guards.json` の `turn` は `deny_key: none` なので数えられず、この拒否は案内へ弱められない（`dispatch._counted`）。

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `_accept` | `pending_input.write_accepted`、`signals.relay_launch`（子の起動の ID の読み方） | `grep -n "def relay_launch" plugins/ndf/src/ndf/domains/relay/signals.py` | 使う |
| `_version_context` | `notice.take_version`、`Verdict` の `advise`（会話へ入る案内の文） | `grep -n "def advise" plugins/ndf/src/ndf/domains/hooks/verdict.py` | 使う |

hook の時間切れでは入力が記録なしで通る。`turn` を `fail_closed: true` にすると、数え直しの失敗でも利用者のすべての入力が止まるので、変えない（詳細設計で決めた）。そのため、「受理の記録が無い入力を子が実行したことは無い」は、hook が時間切れにならなかった場合にだけ成り立つ。受理の記録が無いことだけを理由に再送すると、時間切れを挟んだ入力を 2 回実行する。そこで、次の起動は受理の記録が無いときに会話の記録で照合する（下の表）。

#### 受理の記録が無いときの扱い

受理の記録が無い入力は、ラッパーが自分で残した「端末へ送った」記録が無いときだけ、未送達として渡し直す。会話の記録は受理済みと認めるためだけに使い、未送達の根拠にはしない。どちらとも決められなければ「受理が不明」とし、自動では再送も削除もしない。

会話の記録に発言が見つからないことを未送達の根拠にしないのは、見つからないことが届かなかった証拠にならないためである。子が発言を記録に残す前に終わることも、記録が同じ大きさ以上の別の内容に差し替わることもある。大きさ・JSON の形・終了の記録をそろえても、この 2 つは見分けられない。

**未送達の根拠（`typed_at`）**: 保存した入力を渡す起動では、アカウントの種類によらず、最初の入力を起動の引数に載せずに保留し、子の入力欄が出てから端末へ送る（設計書「渡していない入力の保存」の「渡し方」）。ラッパーは、子の画面が通常の入力欄になったと判定したら（「再開の確認の画面」の「入力欄の判定」）、端末へ送る直前に `sent` へ `typed_at` と `transcript_offset` を書き（`pending_input.mark_typed`）、ファイルへ書き終えてから送る。`typed_at` が無ければ、ラッパーは子へ入力を渡していない。`--resume` に失敗した子は入力欄が出ないので、`typed_at` は書かれない。

**照合を始める条件**: 保存の `sent` の起動に受理の記録が無く、次のどちらかに当たるとき、`pending_input.sent_status` で分ける。ラッパーは `_sent_status`（`wrapper_resume.py`、新設。`(self, p: Pending) -> str`）からこれを呼び、`ndf relay answer` も同じ関数を呼ぶ。どちらにも当たらなければ、送達の途中として送らない（設計書の「送達の途中」）。

| 場合 | 条件 | 理由 |
| --- | --- | --- |
| 自分の子を復旧する | `sent` の起動が、このラッパーが起動したセグメントで、その子の終了コードをこのラッパーが読んだ（`Section` の終了。ログの行は使わない） | `_on_fallback` は子が終わった直後に同じラッパーで動く。これまでのログの `kind: end` はラッパーの終了で書かれ、子の終了ごとの行ではないので使わない |
| 別のラッパーの起動 | `sent` の起動の子と、それを起動したラッパーの両方が終わっている（これまでの生死の判定） | 別のラッパーが動いている間は、そのラッパーが送達を引き受けている |

`_carry_to`・`_first_route`・`_on_fallback` は、保存した入力を送る前にこれを呼ぶ。

**送った起動を特定するマーカー**: 時刻と SHA-256 だけでは、同じ会話を開いた別の起動が後から送った同じ文と見分けられない。そこで、ラッパーは入力を渡す起動で、最初の入力の末尾に起動の ID の 1 行（`ndf-relay-launch: <起動の ID>`）を足す。予定の SHA-256 と `sent` の `digest` は、この 1 行を含めた本文から求める。別の起動が送った同じ文は起動の ID が違うので、SHA-256 も一致しない。

上から順に最初に当たった行で決まる。

| `sent` と会話の記録の様子 | 区分 | 扱い |
| --- | --- | --- |
| `typed_at` が無い | 未送達 | 送っていないものとして渡し直す |
| `typed_at` と `transcript_offset` があり、会話の記録のうち、開始の位置が `transcript_offset` 以上の行（ちょうどその位置で始まる行を含む）に、起動の ID の 1 行を含み、発言全体の SHA-256 が `sent` の `digest` と一致する利用者の発言がある | 受理済み | 再送しない。回答なら `entered` を書き、それから保存を消す |
| ほか（発言が見つからない・記録が無い・読めない・`transcript_offset` が無い・大きさが `transcript_offset` より小さい） | 受理が不明 | 下の「受理が不明のときの起動」に従う |

受理が不明な入力を自動で送らないのは、1 回打った指示を 2 回実行する方が、利用者が送り直す手間より戻しにくいためである。

**受理が不明のときの起動**: 受理が不明になった保存は、中止の指示を含まなければ、入力を除いて起動を続け、レーンを止めない。保存は残り、渡すはずだった入力は利用者かオーガナイザーが解決するまで送らない。

- 判定から知らせの完了までを、会話のロックの中で続けて行う（`pending_input.notify_unknown`）。下の解決の操作も同じロックを取るので、知らせの途中に解決が割り込むことも、解決の後に先に始まった知らせが結果を書き換えることも無い。ロックの中では次の順に進める
    1. 保存の `sent` が判定した起動を指したままで、その起動の受理の記録が無いことを確かめ直す。外れれば何も書かずに終える（ほかの処理が先に解決した）
    2. `unknown_at` が無ければ書く
    3. ログと `ndf-relay:` の 1 行で知らせ、レーンではオーガナイザーへも知らせる
    4. 回答なら、質問の ID ごとの `answer-result.json` に `unknown` を書く。`entered` か `failed` が既にあれば書き換えない
    5. `notified_at` を書く
- `unknown_at` があり `notified_at` が無い保存を読んだ処理（ラッパーか `ndf relay answer`）は、同じ `notify_unknown` を呼んで手順 1 からやり直す。そのため、途中でラッパーが終わっても、知らせと回答の結果は失われない。やり直しで知らせが 2 回出ることはあるが、`answer-result.json` は同じ内容の書き直しになる
- `notified_at` のある保存は、次の起動からは照合せず、知らせも出さず、送らない。そのため、同じ保存で照合と知らせを繰り返さない
- 保存に中止の指示があるときは、起動しない。中止が実行されたかが分からないまま作業を進めないためである。`ndf-relay:` の 1 行を出して `precondition` で止まり、保存を残す。このラッパー自身が子の終了を見た場合も同じである

入力を除いて起動するときの最初の入力は、次の表で決める。

| 呼び出し元と経路 | 最初の入力 |
| --- | --- |
| `_first_route` の `restart` で内側 | 決定 13 の続きの文 |
| `_first_route` の `restart` で超過 | 引継ぎのリクエスト（通常と同じ） |
| `_first_route` の `continue` | 渡された入力だけ（会話の選び方は通常と同じ） |
| `_first_route` の `confirm` | 送らない（確認の画面で選ぶだけ） |
| `_on_fallback` | 再開コマンドと、条件を満たせば現在地を確かめる 1 文だけ |
| `_carry_to`（`ndf-next` の切り替え） | `ndf-next` の中身だけ。保存は移さず、切り替え元の会話に残す |

**`ndf relay answer` が結果を返す条件**: `ndf relay answer` は、これまでどおり `relay.lanes-ask` の `answer_seconds`（初期値 30 秒）を上限に `answer-result.json` を待つ。待つ間、ラッパーが自動で起動し直さない場合にも結果を返せるよう、次の順に見る。

上から順に最初に当たった行で決まる。知らせの途中で終わった保存を先に見るのは、打ち直した `ndf relay answer` が `unknown` を返すだけで終わらず、残った知らせを完了させるためである（Value 3「同じ操作を打ち直しても、結果は 1 回打ったときと変わらない」）。

| 待つ間に見た様子 | 返す結果 |
| --- | --- |
| 回答の保存の `sent` に `unknown_at` があり、`notified_at` が無い | `notify_unknown` で知らせを完了させてから、`answer-result.json` の結果を返す |
| `answer-result.json` に結果がある | その結果（`entered`・`failed`・`unknown`） |
| 回答の保存の `sent` の起動の子とラッパーが両方終わっている | `pending_input.sent_status` で分ける。受理済みなら `entered` を書いて返し、受理が不明なら上の手順で `unknown_at`・知らせ・`unknown`・`notified_at` を書いて返す。未送達なら `not_entered` を返し、保存は次の起動のために残す |
| 上限に達した | これまでどおり `not_entered` |

**利用者とオーガナイザーが解決する操作**: 知らせの 1 行は次の手順を案内する。どのコマンドも、`pending show` で見た `sent` の起動の ID を `--sent` で渡す。解決操作は、移しを終えたときに入力を持つ保存（以下「本体」）だけに適用する。移しの途中（`moving`）や転送済み（`forwarded`）の保存に直接適用すると、切り替え先に残ったコピーが解決されず、破棄したはずの入力や受理済みの回答が次の起動で未解決のまま残るためである。

手順は、何も書かずに本体を見つけて `--sent` を照合する前半と、照合が通った後にだけ書く後半に分ける。古い `--sent` や承認の無い打ち間違いで、保存や転送元の記録を変えないためである。どの手順でも、会話の ID は `valid_session_id` で確かめてからロックを取る。確かめが外れた ID と、解決したパスが保存先の直下の通常のファイルでない保存は、たどらず、変えず、消さずに理由を返す（`pending show` と同じ）。ロックは、1 つの会話のロックを持ったまま別のロックを取り足さない。複数の会話のロックが必要になったら、持っているロックを放してから、必要なロックを会話の ID の文字の順にまとめて取る（`locked`）。

前半で照合する本体は、指定した会話の保存と転送先の状態で、次の表のとおりに決まる。表は設計書の「移しの続きと転送先のたどり方」と同じ場合分けで、「照合が通った後」はその表の続きの列にあたる。

| 指定した会話の保存 | 転送先の保存 | 照合する本体 | 照合が通った後 |
| --- | --- | --- | --- |
| 無い | — | 無い。`none`（保存が無い）を終了コード 0 で返す | — |
| `ready` | — | 指定した保存 | 移しは不要である。前半のロックを持ったまま後半へ進む |
| `moving`（入力を持つ切り替え元） | 無い | 指定した保存（切り替え先を作る前に中断した移しで、入力と `sent` はここに残っている） | 設計書の移しの手順 2 から続ける |
| `moving`（入力を持つ切り替え元） | `moving` | 転送先 | 設計書の移しの手順 3 から続ける |
| `moving`（`from` を持つ切り替え先） | — | 指定した保存 | `from` の最後の元から移しを続ける |
| `forwarded` | `moving` か `ready` | 転送先 | `moving` なら、設計書の表の同じ行のとおり、実際の切り替え元がまだ `moving` なら設計書の移しの手順 3 から続けてから転送先を `ready` にする |
| `forwarded` | `forwarded` | 連鎖の `to` をたどった先 | 連鎖の元の `to` を本体へ書き換える |
| `forwarded` | 無い | 無い。本体はすでに解決か期限切れで消えている。`none` を返す（中断した解決の打ち直しもここで終わる） | 残った元は、次に引いた起動が設計書の表のとおりに消す |

前半と後半の手順は次のとおりである（以下、この番号を「解決の手順」と呼ぶ）。

1. `accept` と `drop --sent` に `--human-approved` が無ければ、何も読まずに `needs_approval` を返す
2. 指定された会話のロックを取って保存を読む。転送先を読む必要があれば、ロックを放してから、指定した会話と転送先（連鎖ならたどった先まで）のロックをまとめて取り直して読む。上の表で本体を決め、本体の `sent` が `--sent` の起動を指しているかを確かめる。指していなければ、何も書かずに `sent_changed` を返す。結果には本体の会話の ID を載せ、利用者はその ID を `pending show` に渡して、今の入力と起動の ID を確かめる
3. 表の「照合が通った後」が移しの続きなら、ロックを放し、移しで触れるすべての会話のロックをまとめて取る。取った後、最初に書く前に、2 で読んだ値と読み直した値を比べる。比べるのは、指定した保存と転送先の `state`・`to`・`from` と、本体の `sent` である。1 つでも変わっていれば、何も書かずにロックを放して 2 からやり直す。変わっていなければ、同じロックの中で下の「4 つの確かめ」も行い、1 つでも外れれば何も書かずに理由を返す。拒む操作で保存を移さないためである。通れば移しを終え、本体の会話の ID で 2 からやり直す（4 つの確かめは、解決の手順 4 と 6 で改めて行う）
4. 本体が `ready` になったら、2 で取った本体のロックを持ち続けて進む。どの解決操作も、最初に本体の `sent` に `resolved` があるかを確かめる。あれば、人がすでに決めた解決なので、下の「4 つの確かめ」の後の段落のとおりに扱う。`retry` は、`resolved` があれば `sent` を消さずに残し、決まった解決（`accepted` か `dropped`）を返す。`accept` か `drop` が `resolved` を書いた直後に中断した保存では 4 つの確かめがまだ通るので、`retry` が `sent` を消すと、人が決めた解決が失われ、次の起動が同じ入力を送ってしまうためである。`resolved` が無ければ、`retry` は、このロックのまま「4 つの確かめ」を行う。通れば本体の `sent` を消し、保存は残す。次の起動が通常の経路で送る
5. `accept` と `drop --sent` は本体と `from` の元を消す。本体の `state`・`to`・`from`・`sent` を控え、`from` の各 ID を確かめて控える。本体のロックを放してから、本体と控えた `from` の元のすべてのロックをまとめて取る（「並行と排他」の表の「受理の後の削除・`drop`」と同じ取り方）
6. 取った後に本体を読み直し、5 で控えた値と比べる。変わっていれば、ロックを放した間に移しか別の解決が走ったので、ロックを放して 2 からやり直す。新しく読んだ `from` も 5 で確かめ直す。変わっていなければ、`from` の各元を、ある場合だけ読む。無い元は、消えているので消す対象から外す。`forwarded` の元は、`to` が本体を指すときだけ消す対象に入れる。本体を指さない元は、別の入力の転送の記録かもしれないので、消さずに外す（解決の手順 3 で移しを終えているので、この本体の元はすべて本体を指している）。入力を持つ元（`ready` か `moving`）は、ロックを取り直しても直らない壊れた保存なので、何も変えずに `inconsistent` を返し、ログに残す

解決の手順 4 と 6 で行う「4 つの確かめ」は次のとおりで、1 つでも外れれば保存を変えずに理由を返す。`accept` と `drop --sent` は、通れば 5 で取ったロックを放さずに、本体の `sent` に `resolved` を書き、回答の `answer-result.json` を書き直してから（`accept` は `entered`、`drop` は `failed`）、本体、`from` の元の順に消す。本体にすでに `resolved` があれば、どの解決操作も 4 つを確かめない。`accept` と `drop --sent` は、同じ解決なら残りを終えて結果を返し、違う解決なら何も変えずに決まった解決を返す。`retry` は、何も変えずに決まった解決を返す（解決の手順 4）。消す順と中断した後の扱いは、設計書の「移しの続きと転送先のたどり方」の後の「入力を消す順」に従う。

- 保存の `sent` がまだその起動を指している（外れれば `sent_changed`）
- `sent` に `unknown_at` がある（外れれば `not_unknown`。受理が不明と決まっていない保存は、ラッパーの通常の照合に任せる）
- その起動の受理の記録が無い（外れれば `accepted`。通常の受理の処理に任せる）
- `sent` の起動の子もラッパーも動いていない（外れれば `in_use`）

| 判断 | 操作 | 結果 |
| --- | --- | --- |
| 受理済みと判断した | `ndf relay pending accept <会話の ID> --sent <起動の ID>` | 通常の受理と同じく、回答なら先に `answer-result.json` を `entered` に書き直し、それから保存と `from` の元を消す |
| 再送すると判断した | `ndf relay pending retry <会話の ID> --sent <起動の ID>` | 保存の `sent` を消し、送っていない状態に戻す。次の起動が通常の経路で送り、受理を確かめてから保存を消す。利用者が入力を手で打ち直す必要は無い |
| 入力を捨てると判断した | `ndf relay pending drop <会話の ID> --sent <起動の ID>` | 回答なら `answer-result.json` を `failed` に書き直してから、保存を消す |

`accept` と `drop --sent` は、受理の証拠が無いまま、利用者の入力の唯一の保存を消す。これは共通原則の C4（戻せない操作。データの削除）に当たり、承認ゲートの外で実行する操作なので、実行の前に人へ戻す。そこで、次の契約にする。

- 2 つのコマンドは `--human-approved` が無ければ保存を変えず、`needs_approval` を返す。`retry` は保存を消さないので不要である
- オーガナイザーと conductor は、自分の判断で `--human-approved` を付けない。`pending show` の中身（入力の種類と本文、送った時刻、受理が不明になった理由）を判断の材料として利用者に示し、どの操作にするかを聞く。利用者が `accept` か `drop` を選んだときだけ、その回答を受けて `--human-approved` を付けて打つ
- 利用者が端末で自分で打つときも、同じく `--human-approved` を付ける

### 単体テストの観点

`plugins/ndf/tests/domains/hooks/test_guards.py`

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `_accept` | 予定と一致した入力で記録が書かれる | 予定と違う入力が先に届いても記録を確定させず、後から届いた予定の入力で記録が書かれる。記録の確定の後は書き換えない。環境変数が無ければ何もしない | 予定の入力で書けないと `deny`。予定と違う入力は書けなくても通す |
| `_sent_status`・`sent_status` | `typed_at` が無ければ未送達で渡し直す。開始の位置がちょうど `transcript_offset` の行（送った後に最初に記録された行）の発言が、起動の ID の 1 行を含み SHA-256 が一致すれば受理済み | 自分の子の終了コードを読んだ同じラッパーは、自分が動いていても分ける。別のラッパーが動いている起動は分けず送らない | 同じ会話を開いた別の起動が同じ文を送っていても受理済みにしない。起動の ID の 1 行が一致しても本文の SHA-256 が違えば受理済みにしない。`typed_at` があり発言が見つからない記録（記録が途中まで・同じ大きさ以上の別の記録へ差し替え・子が記録の前に終わった）は受理が不明で、再送も削除もしない |
| 受理が不明のときの起動 | 上の表の経路ごとの最初の入力で起動し、保存を残す。`unknown_at`、知らせと `unknown`、`notified_at` の順に書く | `unknown_at` の後・`notified_at` の前で終わらせても、次の起動が知らせと `unknown` を書き直す。`notified_at` の後の起動では照合も知らせもしない | 中止の指示を含む保存では起動せず `precondition` で止まる。自分の子の終了を見たラッパーでも同じ |
| `ndf relay answer` | 結果があれば返す。`unknown_at` があり `notified_at` が無い保存では、知らせを完了させてから返す（打ち直しても知らせが残らない） | 子とラッパーが両方終わり、受理が不明なら上限を待たずに `unknown` を返す（時計は差し替える） | 未送達なら `not_entered` を返し保存を残す |
| `_version_context` | 一致する保存で 1 行を添えて消す | 2 回目の入力では添えない | 別の会話の保存では添えない。読めなくても入力を止めない |

## 引継ぎ文書の登録

満たす決定: 決定 11・12、受け入れ条件 8・9・10、I5・I7

分け方の理由: 登録・照合・ラッパーの 1 行・引き継ぎ・片付けを 1 つのモジュールに置き、ロックの取り方を `doc_lock` の 1 か所に決める。再開コマンドの取り出しには、別の読み方を作らない。`handoff check` が使うセクションの分け方（`handoff_decide.sections`）と、`ndf-next` を拾う `blocks.last_block` を使う。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `Entry` | `handoff_index.py` | 新設 | `NamedTuple(session_id, path, name, sha256, checked_at, wrapper_at, next_sha256, next_wrapper_at)` | 登録 1 件。`next_` の 2 つは、ラッパーの 1 行を書き換える途中だけ値を持つ（下の `write_wrapper_line`） |
| `doc_lock` | `handoff_index.py` | 新設 | `(state_dir: Path, name: str, wait: float) -> ContextManager[bool]` | 文書ごとのロック `relay/handoff/<名>.lock` |
| `register` | `handoff_index.py` | 新設 | `(state_dir: Path, session_id: str, doc: Path, text: str, now: str) -> Entry` | 呼び出し元が `doc_lock` の中で検査した本文 `text` の SHA-256 を登録する。ファイルを読み直さない。同じ会話の前の登録を置き換え、`sweep` を呼ぶ |
| `lookup` | `handoff_index.py` | 新設 | `(state_dir: Path, session_id: str) -> Optional[Entry]` | 会話の ID の登録を読む |
| `verify` | `handoff_index.py` | 新設 | `(state_dir: Path, entry: Entry, handoff_root: Path) -> Optional[str]` | I7 の 3 つ（保存先の中・名が同じ・識別子が同じ）を確かめ、文書の本文を返す。書き換えの途中で終わった登録は、`doc_lock` の中で完了か復元をしてから確かめる（下の箇条） |
| `resume_command` | `handoff_index.py` | 新設 | `(text: str) -> Optional[str]` | 「次に実行するコマンド」のセクションの `ndf-next` のブロックの中身を返す |
| `write_wrapper_line` | `handoff_index.py` | 新設 | `(state_dir: Path, entry: Entry, handoff_root: Path, line: str, now: str) -> str` | ロックの中で照合し、「現在地」のマーカーの 1 行を書き換え、置き換える直前に識別子を確かめ直す。`written`・`failed`・`mismatch` を返す |
| `transfer` | `handoff_index.py` | 新設 | `(state_dir: Path, old: str, new: str) -> bool` | 登録を新しい会話の ID へ移す |
| `drop` | `handoff_index.py` | 新設 | `(state_dir: Path, session_id: str) -> None` | 登録を消す |
| `sweep` | `handoff_index.py` | 新設 | `(state_dir: Path, count: int) -> int` | 古い順に `count` 件だけ見て、文書が無い登録を消す |
| `_handoff` | `records/cli.py` | 変更 | シグネチャは変えない | `doc_lock` の中で、`--trim` の書き換え・本文の読み取り・検査・登録を続けて行う。検査が通ったら、検査した同じ本文で `register` を呼び、結果 JSON の `items` に登録の結果を足す |
| `check_text` | `records/handoff.py` | 新設 | `(text: str, root: Path, limits: hd.Limits) -> hd.CheckReport` | 読んだ本文を検査する。`check_file` は、ファイルを読んでこれを呼ぶ形に変える |

- `register`
  - 事前条件: `check` が通った（I5）。会話の ID は `CLAUDE_CODE_SESSION_ID` から読み、無いか形が違えば呼ばない
  - 副作用: `relay/handoff/<会話の ID>.json` を `0600` で書く
- `_handoff` の検査と登録
  - 検査した本文と登録する SHA-256 を同じ版にするため、本文は 1 回だけ読み、その文字列を `check_text` と `register` の両方へ渡す。`check_file` の後にファイルを読み直して登録すると、間に書き換えられた版（検査を通っていない版）の SHA-256 を登録してしまう
  - `doc_lock` で守る範囲は、`--trim` の書き換えの前から `register` の終わりまでである。ラッパーの `write_wrapper_line` も同じ `doc_lock` を取るので、検査と登録の間にラッパーの 1 行が入ることは無い。conductor のエディタによる書き換えはロックを取らないが、登録は検査した本文の SHA-256 なので、後から書き換えた版は `verify` で一致せず、戻りに使われない
- `write_wrapper_line`
  - 事後条件: 文書の「現在地」にマーカーの付いた行が 1 つだけあり、登録の `sha256` と `wrapper_at` が書き換わっている
  - 手順: 文書と登録は別のファイルなので、1 回の置き換えではそろえられない。そこで、`doc_lock` の中で次の順に書く
    1. 登録の `sha256` と照合し、新しい本文を作る
    2. 登録に `next_sha256`（新しい本文の SHA-256）と `next_wrapper_at` を書く。`sha256` はまだ変えない
    3. 置き換える直前に文書の SHA-256 を確かめ直し、一時ファイルから文書を置き換える
    4. 登録の `sha256` と `wrapper_at` を `next_` の値にし、`next_` の 2 つを消す
  - 途中で終わったときの扱い: `verify` は、登録に `next_sha256` が残っていれば、`doc_lock` の中で文書の SHA-256 を読む。`next_sha256` と一致すれば手順 4 を行い（完了）、`sha256` と一致すれば `next_` の 2 つを消す（復元）。どちらとも一致しなければ、これまでどおり一致しないとして `None` を返す。どちらの場合も、ラッパーが書くと決めた 2 つの版の SHA-256 だけを受け入れるので、既定の照合は弱めない

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `register` | 書けない・ロックを取れない | 権限・競合 | `OSError`・`doc_lock` | 呼び出し元へ返す。`_handoff` は `check` の結果を変えずに `items` に知らせる | 結果 JSON の項目 | 次の `check` で登録する |
| `verify` | 外にある・名が違う・識別子が違う | 文書の移動・書き換え | パスの正規化と比較 | `None` を返す（文書が無いとして扱う） | 無し | — |
| `write_wrapper_line` | 照合の後に内容が変わった | conductor が書き換えた | 置き換える直前の識別子の確かめ | 置き換えず `mismatch` | 無し | — |
| `sweep` | 消せない | 権限 | `OSError` | 既定値で続ける | 無し | 後の `check` で順に片付く |

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| `handoff check` とラッパーの 1 行 | 引継ぎ文書と登録 | `doc_lock`。`check` はロックの中で `--trim` から登録までを行い、検査した本文の SHA-256 を登録する。ラッパーはロックの中で照合し、登録に `next_sha256` を書いてから、一時ファイルから文書を置き換え、登録を確定する | 一時ファイルからの置き換えなので、途中で終わっても文書は前か後のどちらか。登録の `next_sha256` が残っていれば、次の `verify` が文書と照合して完了か復元をする |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `resume_command` | `handoff_decide.sections`・`section_of`、`blocks.last_block` | `grep -n "def " domains/records/handoff_decide.py domains/relay/blocks.py` | 使う |
| `doc_lock` | `signals.held` | `grep -n "def held" domains/relay/signals.py` | 使う |
| `write_wrapper_line` | `signals.replace_text`（一時ファイルからの置き換え） | 同上 | 使う |
| `verify` | `core/places.main_dir`（メインディレクトリの解決） | `grep -rn "def main_dir"` | 使う。保存先 `.ndf/handoff/` はメインディレクトリから求める |
| `register` | `domains/records/handoff.py` の `check_file` | `_handoff` を読む | 使う。登録は検査が通った後にだけ呼ぶ |
| `Entry`・`lookup`・`transfer`・`drop`・`sweep` | `signals.write_json`・`replace_json`・`_read`（状態のファイルの読み書き） | `grep -n "def write_json\|def replace_json\|def _read" plugins/ndf/src/ndf/domains/relay/signals.py` | 使う。会話の ID の形の確かめは `pending_input.valid_session_id` を使う |

### 単体テストの観点

`plugins/ndf/tests/domains/relay/test_handoff_index.py`・`plugins/ndf/tests/domains/records/test_cli.py`（ロックと時計は差し替える）

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `register` | 登録が書かれ、同じ会話の前の登録が置き換わる | `sweep_count` を超える登録で古い順に見る | `check` が失敗すると登録を変えない（I5） |
| `_handoff` | 検査した本文の SHA-256 が登録される | 検査の後・登録の前にファイルを書き換えても（差し替えた読み取りで再現する）、登録は検査した版の SHA-256 | ラッパーの 1 行の書き換えは、`check` が持つ `doc_lock` が外れるまで待つ |
| `verify` | 一致で本文 | `write_wrapper_line` の手順 2 の後・手順 3 の後で終わらせた登録でも、それぞれ復元・完了して本文を返す | 外・名が違う・識別子が違うで `None`。`next_sha256` とも `sha256` とも違う文書で `None` |
| `write_wrapper_line` | 行が 1 つだけになる | 2 回書いても 1 行 | ロックの間に変わると `mismatch` |
| `transfer`・`drop`・`sweep` | 戻りで移る。文書が無い登録が消える | 起動の前のラッパーは開く会話の登録だけを見る | 全体を読まない |

## 渡していない入力の保存

満たす決定: 決定 13・14、受け入れ条件 7・9、I4（設計書「渡していない入力の保存」）

分け方の理由: 保存・移し・重なり・受理・片付けをすべて `pending_input.py` に置き、ロックの取り方を `locked` の 1 か所に決める（取る順を会話の ID の文字の順に固定する）。ファイルの状態（`ready`・`moving`・`forwarded`）の移り変わりは、純粋な関数で決められるものを分け、ファイルに触れる関数から呼ぶ（詳細設計で決めた。移しの続きの表をテストで縛りやすくするため）。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `Pending`・`Item` | `pending_input.py` | 新設 | dataclass。項目は設計書の「保存する項目と保存先」 | 保存 1 件と入力 1 つ |
| `PendingError` | `pending_input.py` | 新設 | `ValueError` の派生 | 会話の ID の形とパスの違い |
| `valid_session_id` | `pending_input.py` | 新設 | `(value: str) -> str` | UUID の正規の表記でなければ `PendingError` |
| `locked` | `pending_input.py` | 新設 | `(state_dir: Path, ids: Iterable[str], wait: float) -> ContextManager[bool]` | 会話ごとのロックを ID の文字の順に取る |
| `save` | `pending_input.py` | 新設 | `(state_dir: Path, p: Pending, now: float, days: float) -> None` | `0600` で書き、`sweep_expired` を呼ぶ |
| `open_for` | `pending_input.py` | 新設 | `(state_dir: Path, session_id: str, work: Optional[str]) -> Optional[Pending]` | 開く会話のファイルだけを引き、`moving`・`forwarded` なら移しの続きを終えて、入力を持つ本体を返す |
| `merge` | `pending_input.py` | 新設 | `(saved: Sequence[Item], fresh: Sequence[Item]) -> tuple[list[Item], list[Item]]` | 重なりの表で送る入力と捨てる入力を決める（純粋な関数） |
| `move` | `pending_input.py` | 新設 | `(state_dir: Path, src: str, dst: str, work: Optional[str]) -> Optional[Pending]` | 手順 1〜4 で切り替え先へ移す |
| `mark_sent` | `pending_input.py` | 新設 | `(state_dir: Path, session_id: str, launch: str, digest: str, now: float) -> bool` | ロックの中で `sent`（起動の ID・時刻・SHA-256）を書く。ほかの動いている起動が引き受けていれば偽 |
| `mark_typed` | `pending_input.py` | 新設 | `(state_dir: Path, session_id: str, launch: str, transcript_offset: Optional[int], now: float) -> bool` | 端末へ送る直前に、ロックの中で `typed_at` と `transcript_offset` を書く。`sent` が `launch` を指していなければ偽で、送らない |
| `sent_status` | `pending_input.py` | 新設 | `(state_dir: Path, p: Pending, transcript: Optional[Path]) -> str` | 上の「受理の記録が無いときの扱い」の表で、`undelivered`・`accepted`・`unknown` を返す。ラッパーと `ndf relay answer` が共有する |
| `notify_unknown` | `pending_input.py` | 新設 | `(state_dir: Path, session_id: str, launch: str, notify: Callable[[Pending], None], now: float) -> bool` | 会話のロックの中で、確かめ直し・`unknown_at`・知らせ・`answer-result.json` の `unknown`・`notified_at` を順に行う（上の「受理が不明のときの起動」の手順 1〜5）。確かめ直しが外れれば何も書かずに偽 |
| `retry` | `pending_input.py` | 新設 | `(state_dir: Path, session_id: str, sent: str, alive: Callable[[str], bool]) -> Resolution` | ロックの中で、まず本体の `sent` に `resolved` があるかを確かめ、あれば `sent` を消さずに、決まった解決（`accepted` か `dropped`）を返す（解決の手順 4）。無ければ、解決の 4 つの確かめ（上の「利用者とオーガナイザーが解決する操作」）を通ったときだけ、`sent` を消して送っていない状態に戻す。外れれば `sent_changed`・`not_unknown`・`accepted`・`in_use`。保存が無ければ `none`、壊れた保存なら `inconsistent`。`Resolution` は結果の状態（`status`）と、照合した本体の会話の ID（`session`。本体が無ければ `None`）の組で、`_pending` が結果 JSON にそのまま載せる |
| `accept` | `pending_input.py` | 新設 | `(state_dir: Path, session_id: str, sent: str, alive: Callable[[str], bool], human_approved: bool) -> Resolution` | `human_approved` が偽なら `needs_approval`。同じ確かめを通れば、回答なら `entered` を書いてから `settle` と同じく消す |
| `write_accepted` | `pending_input.py` | 新設 | `(state_dir: Path, launch: str, digest: str, expected: str, now: float) -> bool` | `digest` が予定の `expected` と一致するときだけ受理の記録を書く（一致しないか、既にあれば書き換えずに偽） |
| `accepted` | `pending_input.py` | 新設 | `(state_dir: Path, launch: str, digest: str) -> bool` | 起動の ID と SHA-256 が一致する受理の記録があるか |
| `settle` | `pending_input.py` | 新設 | `(state_dir: Path, p: Pending) -> None` | 受理の後に、本体・`from` の元・受理の記録を消す。順と中断した後の扱いは、設計書の「入力を消す順」に従う |
| `drop` | `pending_input.py` | 新設 | `(state_dir: Path, session_id: str, alive: Callable[[str], bool], work: Optional[str] = None, sent: Optional[str] = None, human_approved: bool = False) -> Resolution` | 指定の会話の保存を消す。動いている起動が引き受けていれば `in_use`。`work` を渡したら、会話のロックの中で保存の `work` と照合し、違えば消さずに `work_mismatch` を返す。`sent` を渡したら、`human_approved` が真で、`retry` と同じ 4 つの確かめを通ったときだけ、回答なら `failed` を書いてから消す（偽なら `needs_approval`）。`sent` を渡さなくても、ロックの中で読んだ保存の `sent` に `typed_at` があり `resolved` が無ければ、消さずに返す。端末へ入力を書き始めた後にラッパーが終わると、次の起動が受理を照合するまでは `typed_at` があっても `unknown_at` が無く、ここで消すと受理の証拠が無いまま利用者の入力の唯一の保存が消えるためである。`unknown_at` があれば（受理が不明）`needs_approval` を返し、人が承認した解決（`--sent` と `--human-approved` を付けた `accept`・`drop`）に任せる。`unknown_at` が無ければ `unsettled` を返し、次の起動の受理の照合に任せる。受理の証拠が無いまま入力を渡した保存を消せるのは、`--sent` の照合と `--human-approved` を通った `drop` と `accept` だけである |
| `drop_work` | `pending_input.py` | 新設 | `(state_dir: Path, session_id: str, work: str) -> bool` | 作業の完了で、その作業のファイルを消す。`drop(…, work=work)` と同じく、ロックの中で作業を照合してから消す。端末へ入力を書き始めた後で受理が決まっていない保存（`sent` に `typed_at` があり `resolved` が無い。`unknown_at` の有無によらない）は、消さずにログに残す。`unknown_at` があれば人が承認した解決に、無ければ次の起動の受理の照合に任せる。期限の削除（`sweep_expired`）もこの保存を消さない |
| `sweep_expired` | `pending_input.py` | 新設 | `(state_dir: Path, now: float, days: float) -> int` | 期限を過ぎた保存と受理の記録を消す。受理が決まっていない保存（`sent` があり `resolved` が無い。`unknown_at` の有無によらない）は消さない。`typed_at` の無い保存（子へ入力を渡していない）も残す点で、`drop` と `drop_work` より広い条件である。その保存の `sent.launch` の受理の記録も、期限を過ぎても消さない。受理の証拠が無いまま消せるのは、人の承認付きの `accept`・`drop` だけである |
| `show` | `pending_input.py` | 新設 | `(state_dir: Path, session_id: str) -> Optional[Pending]` | 本文を含めて返す（`pending show` 用） |
| `_pending` | `relay/cli.py` | 新設 | `(args: argparse.Namespace) -> int` | `pending show / accept / retry / drop` の結果 JSON を出す |
| `_on_answer`・`_note_answer` | `wrapper_answer.py` | 変更 | シグネチャは変えない | `entered` を書くのを、会話の開始の記録ではなく `_delivered`（保留の解除と受理）で決める。受理の前に子が終わったら `failed` を書かずに保存へ残す |
| `_delivered` | `wrapper_resume.py` | 新設 | `(self, sec: Section) -> bool` | `sec.held is None` かつ `accepted(sec.launch, sec.sent_digest)` |
| `_settle_delivered` | `wrapper_resume.py` | 新設 | `(self, sec: Section) -> None` | 回答なら `entered` を書き、その後に `settle` を呼ぶ |

- `open_for`
  - 事前条件: `session_id` は `valid_session_id` を通っている
  - 事後条件: 返る `Pending` は `ready` で、`session_id`（とレーンでは `work`）が開く会話と作業に一致する。一致しなければ `None` を返し、ログに残す
- `move`
  - 事後条件: 入力は切り替え先の 1 か所にだけあり、切り替え元と `from` の元はどれも `to` が切り替え先の `forwarded`
- `_note_answer`
  - 事後条件: `entered` は受理の記録が載った後にだけ書かれる。会話の開始の記録だけ・確認待ちを解いただけでは書かない

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `valid_session_id` | 形が違う | 利用者の入力・壊れたファイルの `to`・`from` | 正規表現と、解決したパスが保存先の直下の通常のファイルか | 呼び出し元へ返す。コマンドは何も読まず変えず消さない。ラッパーは保存を引かずに続ける。ファイルの中の値（`to`・`from`）ならたどらず消さずログに残す | `pending show / accept / retry / drop` はどれも理由と終了コード 0 以外 | — |
| `open_for` | 作業の識別子が違う | レーンの使い回し | `work` の比較 | 使わずにログに残す | 無し | ファイルは残る |
| `open_for` | 転送先が同じ ID に戻る | 壊れた連鎖 | たどった ID の集合 | たどるのをやめてログに残す | 無し | 期限で消える |
| `mark_sent` | 別の起動が引き受け中 | 同じ会話を 2 つ開いた | `sent` の起動の子かラッパーが動いている | 保存した入力を送らず、新しい入力だけで続ける | 無し | 引き受けた起動が受理を確かめる |
| `drop` | 使用中 | 動いている起動が引き受けた | 同上 | 消さずに `in_use` | 結果 JSON | 終わってから打ち直す |
| `accept`・`drop`（`--sent`） | 人の承認が無い | オーガナイザーか conductor が自分の判断で打った | `--human-approved` の有無 | 変えずに `needs_approval` | 結果 JSON | 利用者に `pending show` の中身を示して聞き、選ばれた操作を `--human-approved` を付けて打つ |
| `retry`・`accept`・`drop`（`--sent`） | 使用中 | `sent` の起動の子かラッパーがまだ動いている | ロックの中で `alive` | 変えずに `in_use` | 結果 JSON | 終わってから打ち直す |
| `retry`・`accept`・`drop`（`--sent`） | 受理が不明と決まっていない・受理の記録がある・`sent` が変わった | 見た後に状態が変わった | ロックの中での比較 | 変えずに `not_unknown`・`accepted`・`sent_changed` | 結果 JSON（`sent_changed` には本体の会話の ID） | 結果の会話の ID を `pending show` に渡して見直す |
| `drop`（`--sent` 無し）・`drop_work` | 受理が決まっていない | 端末へ入力を書き始めた後（`typed_at` がある）にラッパーが終わり、`resolved` が無い | ロックの中で読んだ `sent` | 消さない。`unknown_at` があれば `needs_approval`、無ければ `unsettled`（`drop_work` は偽を返してログに残す） | 結果 JSON | `unsettled` は次の起動が受理を照合する。`needs_approval` は利用者に `pending show` の中身を示し、選ばれた `accept`・`retry`・`drop --sent` を打つ |
| `retry` | 解決が決まっている | `accept`・`drop --sent` が `resolved` を書いた後に中断した | ロックの中で読んだ `resolved` | `sent` を消さず、決まった解決を返す | 結果 JSON | 決まった解決のコマンドを打ち直すと、残りの削除を終える |
| `drop` | 作業が違う | 耐久ワークフローが一覧を読んだ後に、同じ会話へ別の作業の保存が書かれた | ロックの中での `work` の比較 | 消さずに `work_mismatch` | 結果 JSON | 別の作業の保存は、その作業の完了か期限で消える |
| `_note_answer` | 受理の前に子が終わった | 確認の画面・起動の失敗 | 子の生き死に | 結果を書かずに保存へ残す（次の起動で渡し直す） | `ndf relay answer` は 30 秒の待ちで結果が無いと返す | 次の起動が `_sent_status` で照合してから渡し直す |
| `_note_answer` | 受理が不明 | hook の時間切れの後、端末へ送ったが受理を確かめられない | `_sent_status`（上の「受理の記録が無いときの扱い」） | `unknown_at`・`answer-result.json` の `unknown`・`notified_at` の順に書き、保存を残す | `ndf relay answer` は受理が不明であることを返す | 利用者かオーガナイザーが `pending accept`・`retry`・`drop` で解決する |

### 分岐の条件と結果

`merge` は上から順に最初に当たった行で決まる（設計書「新しく渡された入力と重なったとき」）。

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `merge` | どちらかに中止の指示がある | 中止の指示だけを送り、ほかを捨てる側に入れる |
| `merge` | 同じ質問への回答どうし・続きの入力どうし | 新しい方だけ |
| `merge` | ほか | 保存を先、新しい入力を後に並べる |

`open_for` の移しの続きは、設計書の「移しの続きと転送先のたどり方」の表の 6 行をそのまま使う。

- 繰り返しの終わる条件: 転送先をたどるのは、入力を持つ本体（`ready` か `moving`）に着くか、無いか、同じ ID に戻るまで。手順 3 で `from` の元の `to` を書き換えるので、正しく移し終えた連鎖では 1 回で着く
- 計算量の注意: 期限切れを探すのは `save` のときだけで、会話を開く起動は開く会話のファイル（と転送先）だけを読む

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| 受理の環境変数の名前 | 定数 | `signals.py`（`identity.env_name("relay-accept")`。`launch_env` が渡し、hook が読む唯一の名前） | — |
| 保存先 | 定数 | `pending_input.py`（`relay/pending/`・`relay/accepted/`） | — |
| `pending_days` | 設定値 | `contracts/limits/relay.resume-confirm.json` | 30 日（実測していない） |

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| 移し・移しの続き・引き受け・受理の後の削除・`drop`・期限切れの削除 | 切り替え元・切り替え先・`from` の元のファイル | 触れるすべての会話のロックを ID の文字の順に取る。取った後に読み直し、`from`・`to`・`state` が変わっていれば放して取り直す | 各手順の後に終わっても、次の起動が移しの続きの表で同じ結果にする |
| `entered` の書き込みと削除 | `answer-result.json`・保存 | 結果を先に書き、それから消す | 同じ `entered` を何回書いても同じ結果 |

### ログと記録の出力

| 関数 | 出すもの | レベルまたは書き先 | 出さないもの |
| --- | --- | --- | --- |
| `open_for`・`merge`・`move`・`settle` | 入力の種類と識別子、捨てた入力の種類と識別子 | `log.jsonl` | 入力の本文 |
| `_pending`（`show`） | 本文 | 標準出力の結果 JSON（同じ OS の利用者が打ったときだけ読める） | — |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `locked` | `signals.held` | `grep -n "def held"` | 使う。複数のロックを順に取る部分だけを足す |
| `save` | `signals.write_json`（モードを指定して書く） | `grep -n "def write_json"` | 使う |
| `valid_session_id` | `signals.SESSION_ID_RE` | `grep -n "SESSION_ID_RE" signals.py` | 使う。UUID の形の正規表現がすでにある |
| `merge` | `wrapper_answer` の回答の 1 行の扱い | 読む | 使えない。保存と新しい入力の重なりを扱う関数は無い |
| `_delivered` | `signals.read_busy`（これまでの渡し済みの判定） | `wrapper_answer._note_answer` を読む | 使えない。開始の記録だけでは受理のマーカーにならない（設計書「入力を渡し終えた」） |
| `Pending`・`Item`・`PendingError` | `signals.SignalError`・`signals.Background`（状態の型の作り方） | `grep -n "class .*Error\|class Background" plugins/ndf/src/ndf/domains/relay/signals.py` | 形をそろえる。保存の型はこれまで無い |
| `open_for`・`move`・`mark_sent`・`settle`・`drop`・`drop_work`・`sweep_expired`・`show` | 渡していない入力を保存する仕組み | `grep -rn "pending" plugins/ndf/src/ndf/domains/relay/*.py` | 使えない。`relay/pending.py` と `relay.pending` の設定は、プラグインの更新を反映する再起動の前に読む「待ちを抱えた実行の一覧」（`ndf plan pending`）で、会話ごとの入力を保存しない。名前が近いので、モジュールの先頭の説明で違いを書く |
| `write_accepted`・`accepted` | `signals.write_busy`・`read_busy`（起動の ID ごとの記録） | `grep -n "def write_busy\|def _busy_path"` | 形をそろえる。起動の ID の形の確かめは `signals.LAUNCH_ID_RE` を使う |
| `_pending` | `relay/cli.py` の `_denials_reset`（引数を確かめて結果 JSON を出すサブコマンド） | `grep -n "def _denials_reset"` | 形をそろえる |
| `_settle_delivered` | `wrapper_answer._answer_result`（`answer-result.json` の書き方） | `wrapper_answer.py` を読む | 使う |

### 単体テストの観点

`plugins/ndf/tests/domains/relay/test_pending_input.py`・`test_relay_wrapper_question.py`・`test_relay_cli.py`（ロック・時計・保存先は差し替える）

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `open_for` | `ready` を返す | 移しの続きの表の 6 行。2 回切り替えた後に最初の ID から引いても 1 回で着く | 作業が違う・ID の形が違う・連鎖が戻るで使わない |
| `merge` | ほかは保存が先 | 中止が保存と新しい入力のどちらにあっても中止だけ | 同じ質問への回答で両方を送らない |
| `move` | 手順 1〜4 で入力が 1 か所 | 各手順の後で終わらせても次の起動が続ける | 端末で `work` が `null` のまま |
| `mark_sent`・`accepted` | 受理の記録で再送しない | 別の起動の同じ文で受理にしない | 送達の途中の起動の入力を再送しない |
| `retry`・`accept`・`drop`（`--sent`） | `retry` で `sent` が消え、次の起動が通常の経路で送る。`accept` で回答が `entered` になってから保存が消える。`drop` で回答が `failed` になってから保存が消える | 見た後に `sent` が別の起動へ変わっていれば `sent_changed` で何もしない。`resolved` を書いた後に中断した保存へ `retry` を打っても、`sent` は残り、決まった解決が返る | `sent` の起動の子かラッパーが動いていれば `in_use`。`unknown_at` が無ければ `not_unknown`。受理の記録があれば `accepted`。どれも保存を変えない |
| `notify_unknown` | 手順 1〜5 の後に `notified_at` がある | 手順 2〜4 の後で終わらせても、次の呼び出しが手順 1 からやり直して `notified_at` まで書く | `accept` が先に `entered` を書いた後に呼ばれても、`sent` か受理の記録の確かめ直しで止まり、`unknown` で上書きしない |
| `accept`・`drop`（`--sent`） | `--human-approved` 付きで消える | — | `--human-approved` が無いと `needs_approval` で何も変えない。形の違う会話の ID、保存先の外を指す `from` の元は、たどらず消さない |
| `mark_typed` | 端末へ送る前に `typed_at` が書かれる | 書き終える前に終わらせると `typed_at` は無く、次の起動が未送達として渡し直す | `sent` が別の起動を指していれば書かずに送らない |
| `drop`・`sweep_expired` | 消える | `pending_days` ちょうど | 使用中は消さない。`work` を渡した `drop` は、保存の作業が違えば消さない。`--sent` 無しの `drop` と `drop_work` は、`typed_at` があり `resolved` が無い保存を消さない（`unknown_at` があれば `needs_approval`、無ければ `unsettled`）。`sweep_expired` は、期限を過ぎても受理が決まっていない保存（`sent` があり `resolved` が無いもの。`unknown_at` の有無によらない）と、その起動の受理の記録を消さない。会話を開く起動は全体を読まない |
| `_note_answer` | 受理の記録の後に `entered` | SessionStart → 確認の画面 → 受理の順でも受理の後 | 開始の記録・確認待ちの解除だけで書かない。API キーの子は保留を送り終えるまで書かない |

## 再開の確認の画面

満たす決定: 設計書「`--resume` を使う目的」「再開の確認の画面で入力を待つとき」、決定 17・18、受け入れ条件 6・7

分け方の理由: 画面のマーカーの照合（`_confirm_seen`）と、起動の目的の決定（`_launch_purpose`）、自動の選択・確認待ちの手（`_on_confirm_pick`・`_on_confirm_wait`）、入力欄の判定（`_prompt_ready`）を `wrapper_resume` に置く。PTY の出力から今の画面を復元する部品（`ScreenView`）は、ラッパーの手から独立してテストできるように `screen_view.py` に分ける。履歴の共有の同意の記録（設計書の「履歴の共有の同意」）は、アカウントの登録簿と同じ保存先とロックを使うので `account_share.py` に置き、`ndf relay account share` から呼ぶ。端末への書き込みは、これまで API キーの子へ保留した入力を送る `_first_payout` と同じく、`sec.child.write` と描画が止まるまでの待ち（`TYPE_QUIET`）を使う。マーカー・キー・選べる選択肢は設定（`relay.resume-confirm`）が画面ごとに持ち、画面の設定が空なら、その画面の扱いを入れない（設計書の「長い会話の確認」の表の最後の行）。別アカウントの確認の設定は実測（設計書の PRD7）で入れて出す。長い会話の確認は、実装の前の実測でマーカーが決まらなければ空のまま出せる。

2 画面の確認は、画面を 1 つずつ進める小さな状態の遷移として扱う。ラッパーの見回りは 1 回ごとに戻る作り（`_first_payout` と同じ）なので、キーを送って待つ間も見回りを止めない。

```mermaid
stateDiagram-v2
    [*] --> 画面1: 1 つ目の画面の見出し（流れた字）と、復元した画面の 1 つ目の画面
    画面1 --> 画面1: 復元した画面を確かめてキーを 1 つ送り、描き直しを待つ
    画面1 --> 画面2: Enter の後に 2 つ目の画面の見出し（流れた字と復元した画面）
    画面2 --> 画面2: 復元した画面を確かめてキーを 1 つ送り、描き直しを待つ
    画面2 --> 抜けた: Enter の後に入力欄のマーカー（1 つ目の画面の見出しに戻らない）
    画面1 --> 抜けられない: 復元した画面を確かめられない・step_seconds の間に 2 つ目の画面の見出しが出ない・子が終わる
    画面2 --> 抜けられない: 復元した画面を確かめられない・1 つ目の画面の見出しに戻る・step_seconds の間に入力欄のマーカーが出ない・子が終わる
    画面1 --> 手動: 利用者が端末でキーを押した
    画面2 --> 手動: 利用者が端末でキーを押した
```

どのキーを送る前にも、復元した今の画面（`ScreenView`）で次の 3 つを確かめる。1 つでも確かめられなければ、そのキーを送らずに `_confirm_stuck`（`cause: screen_mismatch`）へ渡す。流れてきた字の見出しは引き金にだけ使い、送ってよいかの判断には使わない。会話の本文や、再描画で消えた前の画面の字に同じ文字があっても、入力欄へキーを送らないためである。

1. 今の画面の見出し（`stages[].mark`）が、復元した画面の行にある
2. 通常の入力欄のマーカー（`prompt_marks`）が、復元した画面に無い
3. Enter を送る前だけ、選択中の行（`selected_mark`。別アカウントの確認では `❯`）の行が、選ぶ選択肢のその画面の確かめる文字（`choices[].stages[].target`）を含む

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `_launch_purpose` | `wrapper_resume.py` | 新設 | `(self, req: Launch, prev_account: Optional[str]) -> str` | 起動の種類（`req.kind`）と、前のセグメントのアカウント・この起動のアカウント（登録の名前）から、設計書の「`--resume` を使う目的」の目的を返す。前のアカウントが分かり、この起動のアカウントが登録済みで、両者が違えば、手によらず `account` を返す |
| `_confirm_seen` | `wrapper_resume.py` | 新設 | `(self, sec: Section) -> Optional[tuple[str, str, Optional[int]]]` | 起動の後に流れてきた字の中に、設定にあるどれかの確認の、1 つ目の画面の見出しがあれば、画面の種類（`another_account` か `long_session`）、`"pick"` か `"wait"`、選ぶ選択肢の番号（`"pick"` のときだけ）を返す。下の「分岐の条件と結果」の表を上の行から順に当て、最初に当たった行の結果を返す。予約（`--confirm-choice`）の照合はこの関数だけが行い、`_on_confirm_pick` は返った番号を選ぶだけにする |
| `_on_confirm_pick` | `wrapper_resume.py` | 新設 | `(self, step: Step, sec: Section) -> Optional[Ended]` | 見回りの 1 回ごとに、上の 3 つを確かめてから、選ぶ選択肢の今の画面のキー列（`choices[番号].stages[画面の番号].keys`）の次の 1 つを送るか、描き直しか次の見出しを待つ。最後の画面のキー（Enter）の後は、その後に流れた字と復元した画面で次の見出しを照合する。最後の画面を抜けたら、保留した入力を入力欄の判定（`_prompt_ready`）へ渡し、`kind: resume_confirm` の行を書く。利用者のキーを受けたら（`sec.confirm.manual`）、キーを送らず `manual` の行を書いて終える |
| `_on_confirm_wait` | `wrapper_resume.py` | 新設 | `(self, step: Step, sec: Section) -> Optional[Ended]` | 端末のラッパーは 1 行を出して子を止めない。名前つきのラッパーは、新しい確認待ちの ID（`wait_id`）を振り、その画面の設定の選択肢の一覧・画面の種類・子の起動先のアカウント（登録の名前と本人識別子）・共有元（会話の持ち主。記録が無ければ「不明」）とともに記録し、入力を保存してから子を止め、`stalled`（`resume_confirm`）で終わる。記録する一覧は画面から読まず設定から取る |
| `_confirm_stuck` | `wrapper_resume.py` | 新設 | `(self, sec: Section, screen: str, stage: int, cause: str) -> Optional[Ended]` | 抜けられないときの終わり方を 1 か所にまとめる。名前つきのラッパーは入力を保存してから子を止め、`screen_unrecognized` で終わり、止まりの記録に `cause` を書く。端末のラッパーは子を止めず 1 行を出す。どちらも `kind: resume_confirm` の行（`unrecognized` と `cause`）を書く |
| `_prompt_ready` | `wrapper_resume.py` | 新設 | `(self, sec: Section) -> Optional[bool]` | 「入力欄の判定」を 1 か所で行う。復元した画面に確認の画面が無く、入力欄のマーカーがあり、出力が `TYPE_QUIET` の間止まったら真。確認の画面が出ている間は偽で期限を止める。期限を過ぎたら `None` を返し、呼び出し元が `_confirm_stuck`（`cause: screen_mismatch`）へ渡す。保留した入力を端末へ送る経路（`_try` の `held`、`_first_payout`、`_on_confirm_pick` の後）はすべて、送る直前にこの関数を呼ぶ |
| `ScreenView` | `screen_view.py` | 新設 | `feed(data: bytes) -> None`・`lines() -> list[str]`・`selected(mark: str) -> Optional[str]` | PTY の出力を端末のエミュレーターへ流し、今の画面の行と、選択中のマーカーで始まる行を返す。子の起動ごとに作り直し、`sec.view` に持つ。画面の本文を保存もログもしない |
| `allowed` | `account_share.py` | 新設 | `(store: Path, src: Identity, dst: Identity) -> Optional[str]` | `history.jsonl` で、共有元と共有先の本人識別子の組（`same_identity` で照合）の最新の 1 件が `grant` なら、その `consent_id` を返す。最新が `revoke`・`invalidate`、組織 ID の欠けた識別子、読めない履歴では `None` |
| `owner`・`begin_move`・`set_owner`・`settle_move` | `account_share.py` | 新設 | `(state_dir: Path, session_id: str) -> Owner`・`(state_dir, session_id, src: Optional[Identity], dst: Identity, launch_id: str) -> None`・`(state_dir, session_id, who: Identity, launch_id: str) -> None`・`(state_dir, session_id, launch_id: str, dst_opened: Optional[bool], alive: Callable[[str], bool]) -> Owner` | 会話ごとの持ち主の記録（`<状態の保存先>/relay/owner/<会話の ID>.json`、0600）。読み書きはすべて会話ごとのロック（同じ置き場の `<会話の ID>.lock`）の中で行う。`owner` は持ち主と移しの途中（`moving`。元と先と起動の ID）を返す。`begin_move` は確定の Enter の前に移しの途中を書く。移しの途中が既にあれば書かずに断る。`set_owner` は、新しい会話を始めた起動の後と、別アカウントの確認でコピーが成立した後に呼ぶ。移しの途中があれば、その起動の ID が自分のものと同じときだけ消して書き換える。`settle_move` は、移しの途中が残った会話を次に開いた起動が呼ぶ。移しの途中を書いた起動が `alive` で動いていれば何も変えない。終わっていれば、`dst_opened` が真（移し先のアカウントのこの起動で、その会話の受理の記録が書かれた）なら持ち主を移し先へ、偽（移し先のアカウントで別アカウントの確認が出た）なら持ち主は元のまま、それぞれ移しの途中を消す。`None`（確認の画面も会話が開いた証拠も得られない、移し先でないアカウント）なら何も変えない |
| `approval-record` の guard | `domains/hooks/guards/approval_record.py` | 新設 | `check(ctx, svc) -> Verdict` | `AskUserQuestion` の PostToolUse。既存の `launch-answer`（`domains/hooks/guards/launch_answer.py`）と同じ形で、部品は `ndf.adapters.launch_records` を使う。`launch_records.unattended(ctx.env)` が真なら何もしない。表示された `questions` の `canonical_sha` と会話の ID が、承認の質問の記録（`relay/approval-questions.jsonl`）の行と一致し、回答が `option_labels` のどれかと同じときだけ、承認の記録（`relay/approvals.jsonl`、0600、追記だけ）に要求の ID・選ばれたラベル・承認した人（OS の利用者名）・経路（`ask:redline:C3`）・会話の ID・`tool_use_id`・時刻を `write_row` で書く。止めない |
| `approval_question` | `account_share.py` | 新設 | `(state_dir: Path, env: Mapping[str, str], session_id: str, request_id: str, questions: list[dict[str, Any]], now: float) -> None` | `ndf relay account share` と `ndf lanes confirm` の 1 回目が、作った質問を承認の質問の記録に残す。`launch_records.unattended(env)` が真なら `Unattended` を投げ、呼び出し元は質問を作らずに断る |
| `same_identity` | `account_share.py` | 新設 | `(a: Identity, b: Identity) -> bool` | メールアドレス（大文字小文字を区別しない）と組織 ID がどちらも空でなく一致すれば真。`account_registry.same_person` は組織が分からなければ同じとみなすので、履歴の共有には使わない |
| `share_lock` | `account_share.py` | 新設 | `(store: Path) -> ContextManager[None]` | 共有のロック（`<保存先>/.share/share.lock`。登録名は「.」で始まらないので名前のロック `<保存先>/.locks/<名前>.lock` と重ならない）。ラッパーの確定の Enter はこのロックだけを取る |
| `pair_locked` | `account_share.py` | 新設 | `(store: Path, src: str, dst: str) -> ContextManager[None]` | 名前のロック（`account_registry.locked`）を共有元と共有先の 2 つ、名前の順に 1 回ずつ取り、続けて `share_lock` を取る。共有元と共有先が同じ名前なら取らずに `refused` を投げる。下の公開の関数はこれを 1 回だけ取り、中の処理（名前が `_` で始まる関数）はロックを取らない |
| `_digest`・`_version` | `account_share.py` | 新設 | `(store: Path, src: str, dst: str, op: str) -> str`・`(store: Path, src: Identity, dst: Identity) -> int` | ロックを取らない中の処理。`_digest` は登録の名前から今の登録簿の本人識別子を引き、名前・本人識別子・写る内容の説明・操作・同意の範囲と有効期間の説明から SHA-256 を求める。`_version` は `history.jsonl` のその組の件数を返す |
| `request` | `account_share.py` | 新設 | `(store: Path, state_dir: Path, env: Mapping[str, str], session_id: str, src: str, dst: str, op: str, now: float) -> Request` | `pair_locked` の中で、期限を過ぎた要求と承認の質問・承認の記録の行を片付け、要求の ID・`_version`・`_digest`（登録の世代を含む）・作った時刻を持つ要求を `.share/requests/<要求の ID>.json`（0600）に書く。材料を本文に書いた質問（1 番目の選択肢が「承認する」）を作り、`approval_question` で残してから返す |
| `apply` | `account_share.py` | 新設 | `(store: Path, state_dir: Path, request_id: str, now: float) -> Applied` | `pair_locked` の中で、次の順に確かめる。(1) `history.jsonl` にこの要求の ID の 1 件があれば、何も書かずにその 1 件から結果を作って返し、要求が使用済みでなければ使用済みのフラグだけを書く（履歴の追記の後、マーカーの前に中断した打ち直しも同じ結果になる）。(2) 要求が `share_request_hours` を過ぎていれば `ApprovalExpired`。(3) `relay/approvals.jsonl` にこの要求の ID の行が無いか、選ばれたラベルが「承認する」でなければ `NeedsApproval`。(4) 要求の版が `_version` と違うか、材料の識別子が `_digest` と違えば `ApprovalStale`。通れば `_append` で要求の ID を持つ 1 件を追記し（承認した人と経路は承認の記録から写す）、その後に要求へ使用済みのフラグと結果を書いて返す |
| `apply_now` | `account_share.py` | 新設 | `(store: Path, src: str, dst: str, op: str, shown_digest: str, shown_version: int, approved_by: str, now: float) -> Applied` | 対話式の経路。`yes` の入力の後に呼ぶ。`pair_locked` を 1 回だけ取り、その中で `_digest` と `_version` を求め直して、表示した `shown_digest`・`shown_version` と両方が同じときだけ `_append`（経路 `terminal`）を呼ぶ。違えば `ApprovalStale`。`request` と `apply` は呼ばない（ロックを 2 回取らない） |
| `_append` | `account_share.py` | 新設 | `(store: Path, entry: Mapping[str, Any]) -> str` | ロックを取らない中の処理。`history.jsonl`（0600）に 1 件を追記し、`consent_id` を返す。有効な同意と版は別に持たず、`allowed` と `_version` が履歴から求める |
| `drop_for` | `account_share.py` | 新設 | `(store: Path, name: str) -> None` | 登録の削除と登録し直しから、その名前のロックを持ったまま呼ぶ。`share_lock` だけを取り、その名前の本人を含む組の最新が `grant` なら、無効化の 1 件（操作 `invalidate`）を `_append` で追記する |
| `_account_share` | `cli_account.py` | 新設 | `(store: Path, args: argparse.Namespace) -> int` | `ndf relay account share`。標準入力が端末なら対話式で、`pair_locked` の中で求めた材料・`_digest`（登録の世代を含む）・`_version` を表示してロックを放し、`yes` なら表示した識別子と版を渡して `apply_now`（承認した人は OS の利用者名）を呼ぶ。それ以外なら何も書かない。端末でなければ非対話式で、`--human-approved` が無ければ `request` を呼んで要求の ID と質問（`questions`）を `needs_approval` で返す（`Unattended` なら `refused`）。`--human-approved` があれば `--request` を必須にして `apply` を呼ぶ。`ApprovalStale` は `approval_stale`、`ApprovalExpired` は `approval_expired`、`NeedsApproval` は `needs_approval` で返す |

- `_launch_purpose`
  - 事前条件: `prev_account` は `_start` が前のセグメントから渡す値。リレーハブから起動した最初のセグメントでは `_last_segment` が直前のラッパーの状態から読んだアカウント、端末のラッパーの最初のセグメントでは `None`
  - 副作用: 無し（目的を返すだけ）
  - 呼び出し元の `_start` が行う持ち主の記録（この関数は行わない）: `_start` は、子の起動先の登録の名前を `sec.account` に持つ。履歴の共有の同意の共有元には使わない（共有元は会話の持ち主の記録 `account_share.owner`。コピーせずに止まった起動でも持ち主は変わらない）。新しい会話を始めた起動では、子の設定ディレクトリの本人識別子で `set_owner` を呼ぶ。`--resume` の起動で移しの途中が残っていれば、その起動が移し先のアカウントのときだけ、会話が開いた証拠（この起動の ID で、その会話の入力の受理の記録が書かれた）か別アカウントの確認の画面のどちらかを得た時点で `settle_move` を呼ぶ。どちらも得られないまま子が終わるか画面を認識できなければ、`dst_opened` を `None` で渡し、持ち主を変えない。確認の画面が出なかったことだけを、コピーの成立とみなさない
  - 事後条件: `sec.purpose` に書き、起動の行（`kind: section`）の `why` とは別に持つ（`why` は引き金だけを書く。決定 16）
- `_confirm_seen`
  - 事前条件: `sec.purpose` は `_launch_purpose` が書いた値。`sec.reservation` は `--confirm-choice` の起動だけが持つ予約（番号・一覧の識別子・画面の種類・共有先の登録の名前と本人識別子・回答の ID と回答の記録の共有元と共有先）
- `_on_confirm_pick`
  - 副作用: 子の端末への書き込み（1 回の見回りで 1 キーまで）、`sec.confirm`（画面・選択肢の番号・何番目の画面か・送ったキーの数・最後に送った時刻・最後の Enter の後の出力の始まり・`manual`・`consent_id`）の更新、`log.jsonl` への 1 行（`picked` では `consent` に、`by: relay` なら `consent_id`、`by: user` ならハブとラッパーが確かめた `answer_id`）
  - 事前条件（別アカウントの確認でコピーを確定する 2 つ目の画面の Enter。`by: relay` と `by: user` の両方）: `share_lock` を取り、その中で次をすべて確かめたときだけ、`begin_move` で移しの途中を書き、書けたらロックを持ったまま Enter を書く。照合の相手は、`by: relay` なら同意の記録の共有元と共有先、`by: user` なら回答の記録（`answer_id` の行）の共有元と共有先である。
    - 会話の持ち主（`owner`）が共有元と同じで、移しの途中が残っていないこと。`by: user` で回答の共有元が「不明」のときだけ、持ち主の記録が無いことを一致とみなす
    - `by: relay` なら、同じ `consent_id` が `allowed` で有効なこと
    - 子の設定ディレクトリの本人（メールアドレスと組織 ID）が共有先と同じこと
    - 復元した画面の 2 つ目の画面の見出し「Copy this session to …?」から読んだ宛先のメールアドレスが共有先と同じこと。見出しから宛先を読めなければ送らない

    ロックは Enter を書き終えたら放す。待つのは 1 キーの書き込みの間だけである。どれかが違えば Enter を送らず、`_on_confirm_wait` へ渡す
  - 事後条件: 画面の種類が別アカウントの確認（`another_account`）のときだけ、最後の画面を抜けて入力欄を確かめたら、`set_owner` で会話の持ち主を共有先の本人識別子へ書き換え、移しの途中を消す。長い会話の確認（`long_session`）では、持ち主を読まず書き換えない。抜けられなかったときと確認待ちにしたときも書き換えない（移しの途中は残し、次の起動の `settle_move` で決める）
  - 事後条件: 最後の画面を抜けるまで、保留した入力を送らない。抜けた後の入力欄の判定は「入力欄の判定」のとおり
- `_on_confirm_wait`（名前つき）
  - 副作用: `wrapper.json` に確認待ちの記録、`pending_input.save`、子の停止
  - 事後条件: レーンの実行スロットは空いている

### 分岐の条件と結果

`_confirm_seen` は次の表を上の行から順に当てる。予約の行を目的の行より先に置くのは、予約の起動は目的が `account` でないこと（同じアカウントで止まったレーンを起こす）が普通で、目的で判定すると利用者の選択が反映されないためである。

| 順 | 画面 | 条件 | 結果 |
| --- | --- | --- | --- |
| 1 | どちらでも | `--confirm-choice` の起動で、画面の種類が予約と同じ。別アカウントの確認では、さらに子の起動先のアカウントの本人識別子と、復元した画面に出た共有先が、予約の共有先と同じ | `"pick"`、予約の番号。`by: user` |
| 2 | どちらでも | `--confirm-choice` の起動で、1 の条件に当たらない（画面の種類か共有先が違う） | `"wait"`。新しい一覧・画面の種類・共有先を記録し直す |
| 3 | 別アカウントの確認 | 目的が `account` で、会話の持ち主（`account_share.owner`）から、子が実際にログインしているアカウント（子の設定ディレクトリの `oauthAccount`。`account_dir.config_person`）への同意がある（`account_share.allowed` が `consent_id` を返す）。復元した画面の 1 つ目の画面の「Logged in as」と「Copy to … and continue」の行のメールアドレスが同意の共有先と同じ。持ち主の記録が無いか、ログイン先の組織 ID が読めなければこの行に当たらない | `"pick"`、設定の `pick_choice` の番号。`by: relay`。`consent_id` を `sec.confirm` に持つ |
| 4 | 別アカウントの確認 | 上のどれでもない（替えていない・前のアカウントが分からない・替え先が登録済みでない・同意が無い） | `"wait"` |
| 5 | 長い会話の確認 | 目的が設定の `pick_for` にある | `"pick"`、設定の `pick_choice` の番号。`by: relay` |
| 6 | 長い会話の確認 | 上に当たらない | `"wait"` |

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_confirm_seen` | マーカーが当たらない | Claude Code の文言の変更・設定が空の画面 | 画面の照合 | `None`。保存した入力を渡す起動は `_prompt_ready` の期限で `_confirm_stuck`（`screen_mismatch`）、それ以外の起動はこれまでの無応答の扱い（「入力欄の判定」の「確認の画面を認識できないとき」） | 保存した入力を渡す起動: `screen_unrecognized` の知らせ。それ以外: 無し | 保存した入力を渡す起動は起動し直さない。それ以外は再起動ループで止まる。どちらも作業は失われない |
| `_launch_purpose` | 前のセグメントのアカウントが分からない | 端末のラッパーの最初のセグメント・古いラッパーの状態 | `prev_account` が `None` | `account` にしない（起動の種類の目的を返す） | 無し | 別アカウントの確認が出たら確認待ち |
| `_on_confirm_pick` | 復元した画面で、今の画面の見出しが無い・入力欄のマーカーがある・Enter の前の選択中の行が選ぶ選択肢でない | 選択肢の並び・既定の位置の変更、見出しの文字が会話の本文に出ただけ | キーを送る前の復元した画面の照合 | キーを送らずに `_confirm_stuck`（`screen_mismatch`） | 端末: `ndf-relay:` の 1 行。名前つき: オーガナイザーへの知らせ | 版かマーカーの設定が変わるまで自動で起動し直さない。利用者の指示があれば起動し直す（下の「止まった後の再開」） |
| `_on_confirm_pick` | 1 つ目の画面の Enter の後、`step_seconds` の間に 2 つ目の画面の見出しが出ない | 描き直しの変更 | 最後の Enter からの秒 | `_confirm_stuck`（`screen_mismatch`）。キーを送り直さない | 同上 | 同上 |
| `_on_confirm_pick` | 2 つ目の画面の Enter の後に 1 つ目の画面の見出しが出る | 「Go Back」に当たった | 最後の Enter の後の字と復元した画面の照合 | 同上 | 同上 | 同上 |
| `_on_confirm_pick` | 2 つ目の画面の Enter の後、`step_seconds` の間に入力欄のマーカーが出ない | 描き直しの変更 | 最後の Enter からの秒 | 同上 | 同上 | 同上 |
| `_on_confirm_pick` | 確認の途中で子が終わる | 接続の切断・端末の状態・Claude Code の異常 | 子の終わり | `_confirm_stuck`（`child_exited`）。決定 10 の `--resume` の失敗として扱わない（確認の画面の途中の終わりなので、引継ぎ文書の戻りに入らない） | 同上 | 自動では起動し直さない。利用者の指示があれば、版や設定が変わっていなくても起動し直す |
| `_on_confirm_pick` | キーを送った後、`step_seconds` の間に出力が無い | 子が固まった・端末の状態 | 最後に送った時刻からの秒 | `_confirm_stuck`（`no_output`） | 同上 | 同上 |
| `_on_confirm_pick` | 利用者が端末でキーを押した | 端末のラッパーの利用者が自分で選び始めた | `_pump` が利用者の入力を子へ転送した | 以後キーを送らず、`manual` の行を書き、1 行を出す。保留した入力は `_prompt_ready` が真になってから送る | `ndf-relay:` の 1 行 | — |
| `_confirm_seen` | 予約の画面の種類か共有先が違う | 予約の後に、決定 7 の判定が別のアカウントを選んだ・別の確認の画面が出た | 予約と子の起動先・復元した画面の比較 | 送らずに止める（`resume_confirm`）。新しい一覧・画面の種類・共有先を記録する | オーガナイザーへの知らせ | オーガナイザーが聞き直す |
| `_on_confirm_wait`・`_on_confirm_pick` | 一覧が予約と違う | 設定の選択肢の変更 | 一覧の識別子の比較 | 送らずに止める（`resume_confirm`） | オーガナイザーへの知らせ | オーガナイザーが聞き直す |
| `account_share.allowed` | 同意の記録を読めない | 権限・壊れたファイル | `OSError`・JSON の誤り | 同意が無いものとして扱う（確認待ち） | 確認待ちの知らせ | 利用者が `ndf relay account share` で記録し直す |
| `_on_confirm_pick` | 2 つ目の画面の確定の Enter の前に、同意が無くなった・子のログイン先か画面の宛先が同意と違う・宛先を読めない | 取り消し・子が別のアカウントか別の組織にログインしている・画面の形の変更 | `share_lock` の中での `allowed` の読み直し、子の設定ディレクトリの本人と 2 つ目の画面の見出しの宛先の照合 | Enter を送らず `_on_confirm_wait` へ渡す。ロックを放す | 確認待ちの知らせ | 利用者が確認待ちで選ぶか、同意を記録し直す |
| `apply` | 承認の記録が無い・「承認する」以外が選ばれた | 人に質問を出していない・人が承認しなかった | `relay/approvals.jsonl` の読み取り | 書かずに `needs_approval` | 結果 JSON | 人の会話で 1 回目から打ち直し、質問を出す |
| `apply` | 要求の期限切れ | `share_request_hours` を過ぎた | 要求の作った時刻 | 書かずに `approval_expired` | 結果 JSON | 1 回目から打ち直す |
| `apply`・`apply_now` | 承認の要求が古い | 人が材料を見た後に、登録名が別の本人へ付け直された・その組の記録か取り消しが先に行われた | 名前のロックと `share_lock` の中での、版と材料の識別子（`approval_digest`）の比較 | 書かずに `approval_stale` | 結果 JSON | 1 回目から打ち直し、新しい材料を人に示す |
| `apply` | 記録の済んだ要求の打ち直し | 結果を受け取れずに打ち直した・履歴の追記の後、使用済みのフラグの前に中断した | 履歴の要求の ID | 何も書かず（マーカーが無ければマーカーだけ書く）、初めの結果を返す | 結果 JSON（初めと同じ `consent_id`） | — |
| `_on_confirm_pick` | `appear_seconds` の間に確認の画面のマーカーが出ない（保存した入力を渡す起動で入力欄のマーカーも出ないときは、先に「入力欄の判定」で `screen_unrecognized` として止まる） | 確認が不要になった | 起動からの秒 | そのまま続ける | 無し | — |
| `_on_confirm_wait`・`_confirm_stuck` | 保存を書けない | 権限 | `OSError` | 子を止めずに端末のラッパーと同じ扱いにする | ログ | 次の見回りで再試行 |

`_on_confirm_wait` と `_confirm_stuck` で保存を書けないときに子を止めないのは、止めると渡すはずだった入力が失われるためである（詳細設計で決めた）。抜けられないときにキーを送り直さないのは、当たらなかったキー列をもう一度送ると、ずれた位置からさらに別の選択肢へ移るためである（設計書の決定 18）。利用者のキーを受けたら自動の選択をやめるのは、両方のキーが同じ画面に混ざると、決まったキー列が前提にするカーソルの位置が崩れるためである。

**止まった後の再開**: `screen_unrecognized` で止まったレーンを起動し直す条件は、止まりの記録の `cause` で決める。`liveness.judge` は区分 `screen_unrecognized` に `cause` を添えて返す。`screen_mismatch` は、記録した Claude Code の版か `relay.resume-confirm` の設定の識別子が今と違えば、オーガナイザーが自動で起動し直してよい。`child_exited`・`no_output` は自動では起動し直さない。どの原因でも、利用者が再開を指示したら、オーガナイザーが `ndf relay restart <名前>` を打つ。版や設定が同じでも打ってよい。利用者の指示は、接続や端末の状態を直したことの代わりになるためである。

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `_confirm_seen` | `observe.plain`・`observe.limit_line`・`observe.auth_failed`（流れてきた字で見分ける読み方） | `grep -n "def plain\|def limit_line\|def auth_failed" plugins/ndf/src/ndf/domains/relay/observe.py` | 使う。見出しは字のまま流れる（PRD7）ので、引き金は `observe.plain` の字で照合する。キーを送ってよいかは `ScreenView` の復元した画面で決める。マーカーは設定から読む |
| `_launch_purpose` | 起動の行の `kind: account`（`from`・`account`）と `Section.account` | `sed -n 736,750p plugins/ndf/src/ndf/domains/relay/wrapper.py` | 使う。元と先のアカウントは `_start` が既に持つ値で、新しく読まない |
| `_on_confirm_pick` | `StopSteps._first_payout` の描画が止まるまでの待ち（`TYPE_QUIET` と `sec.last_output`）と `sec.child.write` | `grep -n "TYPE_QUIET\|def _first_payout" plugins/ndf/src/ndf/domains/relay/wrapper_stop.py` | 使う。キーは貼り付けの括り（`StopSteps.typed`）で包まず、生のキーのバイト列で送る。括ると Down・Enter が文字として入るためである |
| `_on_confirm_wait`・`_confirm_stuck` | `_write_state`（`stalled` と止まりの原因）・子の止め方（`StopSteps._stop_child`） | `wrapper.py`・`wrapper_stop.py` を読む | 使う。止まりの原因に `resume_confirm`・`screen_unrecognized` を足す |
| `ScreenView` | 端末のエミュレーターのライブラリ（`pyte` を候補） | 実装の前に `pyte` と自作の最小の解釈を比べる | 比べて決める。ライブラリを採れば `plugins/ndf/pyproject.toml` の `dependencies` に版を固定して足し、`plugins/ndf/uv.lock` と `uv.lock` を更新する |
| `account_share` | 登録簿の保存先とロック（`account_registry.store_dir`・`write`。`same_person` は組織が分からなければ同じとみなすので使わない） | `grep -n "def store_dir\|def write\|def same_person" plugins/ndf/src/ndf/domains/relay/account_registry.py` | 使う。登録の `remove` から `drop_for` を呼ぶ |
| 利用者のキーの検知 | `Wrapper._pump`（端末の入力を子へ転送する） | `grep -n "def _pump" plugins/ndf/src/ndf/domains/relay/wrapper.py` | 変える。`sec.confirm` があるときに利用者の入力を転送したら `sec.confirm.manual` を立てる |

### 内部のデータと定数

`relay.resume-confirm` は、画面ごとに次の項目を持つ（`screens.another_account`・`screens.long_session`）。キー列は選択肢ごとに持つ。選択肢ごとに送るキーが違うので、画面に 1 つのキー列しか持たない形では、予約の番号で選んだ選択肢を送れないためである。読み込みのときに、どの選択肢も画面の数だけキー列と確かめる文字を持つことを schema で確かめ、欠けていればその画面の設定を空として扱う。

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| 画面ごとの見出しのマーカー（`stages[].mark`） | 設定値 | `contracts/limits/relay.resume-confirm.json` | 別アカウントの確認: 1 つ目の画面 `This session belongs to another account`、2 つ目の画面 `Copy this session to`（PRD7）。長い会話の確認: 実装の前の実測で入れる。空なら扱いを入れない |
| 選択中の行のマーカー（`selected_mark`） | 設定値 | 同上 | 別アカウントの確認: `❯`（PRD7）。長い会話の確認: 実測で入れる |
| 選べる選択肢（`choices[]`）。選択肢ごとに、示す文（`label`）と、画面ごとに送るキー（`stages[].keys`）と Enter の前に選択中の行で確かめる文字（`stages[].target`） | 設定値 | 同上 | 別アカウントの確認: 1 つ。`label` は `Copy to <今のアカウント> and continue`、1 つ目の画面は keys `["down", "down", "enter"]`・target `Copy to`、2 つ目の画面は keys `["up", "enter"]`・target `Continue`（PRD7）。確認待ちで `label` の並びを利用者に示し、画面の種類と並びから一覧の識別子を求める。予約の番号は `choices` の何番目か（1 から）。キーの名前からバイト列への対応（`down` は `ESC [ B`、`up` は `ESC [ A`、`enter` は `CR`）はコードの定数に置く |
| 自動で選ぶ目的と選択肢（`pick_for`・`pick_choice`） | 設定値 | 同上 | 別アカウントの確認: `["account"]`・`1`（同意のある組だけ。「分岐の条件と結果」）。長い会話の確認: 実測で決める |
| `step_seconds` | 設定値 | 同上 | 10 秒（実測していない）。キーを送ってから出力を待つ上限。各画面の最後のキー（Enter）から、次の画面の見出し（2 つ目の画面の後は入力欄のマーカー）を待つ上限にも使う |
| 入力欄のマーカー（`prompt_marks`） | 設定値 | 同上 | 実装の前の実測で入れる。通常の入力欄が出ているときだけ画面に出て、確認の画面では出ない文字。空では出さない（決まらなければ設計へ戻す） |
| `appear_seconds` | 設定値 | 同上 | 30 秒（実測していない） |
| `share_request_hours` | 設定値 | 同上 | 24 時間（実測していない）。履歴の共有の承認の要求と承認の記録を残す時間。人がレッドラインの質問に答えるまでの待ちと、結果を受け取れなかったときの打ち直しに足りる長さ |

描き直しの待ちに新しい値を置かないのは、キーを送った後に出力が来て、それが `TYPE_QUIET` の間止まったことで描画が終わったとみなせるためである。これまでの入力欄の描画が止まるまでの待ちと同じ判断で、待ちの値を 2 つに分けない。

### ログと記録の出力

`kind: resume_confirm` の行の項目は設計書の「入出力のコントラクト」の表のとおりである。書く時点は、`picked`（最後の画面を抜けた）・`waiting`（`_on_confirm_wait`）・`unrecognized`（`_confirm_stuck`）の 3 つで、1 回の確認につき 1 行にする。画面ごとに行を書かないのは、確認の途中の状態は結果を読むのに使わないためである。端末の 1 行とオーガナイザーへの知らせには、アカウントの登録の名前だけを出し、画面の文字（メールアドレスを含む）は出さない。

### 入力欄の判定

保留した入力は、子の画面が通常の入力欄になったと判定できたときだけ送る。どのアカウントの種類でも、保存した入力を起動の引数に載せる例外は作らない。引数に載せると、子が入力を受け取らずに終わったことをラッパーの記録で示せず、会話の再開に失敗しただけの復旧でも受理が不明になって利用者の判断が必要になる。また、別の OS 利用者が子のコマンドラインを見られる環境では、回答や指示の本文が見えてしまう。

**照合する画面**: マーカーは、いま表示されている画面に対して照合する。これまでの `Section.screen` は PTY の出力を追記するだけのバッファで、`observe.plain` はカーソルの移動や消去を反映しないため、確認の画面を消して入力欄を描き直した後も、確認の画面の文字が残る。そこで、PTY の出力を端末のエミュレーター（既存のライブラリ `pyte` を候補とし、実装の前に依存へ足すかを比べて決める）へ流して画面を復元し、その画面の行で照合する。利用上限や認証の失敗の照合（これまでの `observe`）は変えない。確認の画面の見出し（`stages[].mark`）は、起動の後か最後の画面の Enter の後に流れてきた字（`observe.plain`）でも照合する。見出しは字のまま流れる（設計書の PRD7）ので、引き金を早く拾えるためである。ただし、流れた字は会話の本文の同じ文字も拾うので、引き金にだけ使う。キーを送ってよいか、確認の画面が出ているか・消えたか、入力欄のマーカーがあるかは、すべて復元した画面で決める。

**マーカーの条件**: マーカーは、確認の画面のマーカーと同じ実測（設計書「再開の確認の画面で入力を待つとき」）で決め、`relay.resume-confirm` に置く。入力欄のマーカー（`prompt_marks`）は、通常の入力欄のときだけ画面に出て、確認の画面では出ない文字でなければならない。実測でそのような文字が決まらなければ、実装の前に設計へ戻す（実装計画の「リスクと対処」）。確認の画面のマーカーが空のまま出す場合でも、入力欄のマーカーがあれば、確認の画面へ入力を送ることは無い。確認の画面では入力欄のマーカーが出ないためである。

**確認の画面を認識できないとき**: 確認の画面のマーカーが当たらない（設定が空の画面か、Claude Code の文言が変わった）ときの扱いは、保存した入力を渡す起動かどうかだけで決め、確認の画面の設定の有無では変えない。保存した入力を渡す起動では、入力欄のマーカーも出ないまま下の期限を過ぎ、`screen_unrecognized`（`cause: screen_mismatch`）で止まる。この判定を、これまでの無応答の起動し直しより先に当てる。保存した入力が無い起動（最初の入力を起動の引数で渡した起動と、入力の無い起動）は入力欄の判定を通らないので、これまでの無応答の扱いのままにする。前者は無応答の時間で起動し直され、繰り返せば再起動ループの検出で止まる。後者は通常の入力待ちと同じく何もしない。

**期限**: 入力欄を待つ期限は `appear_seconds` で、起動の時点から数える。確認の画面のマーカーが出ている間は数えない。確認の画面のマーカーが消えた時点から、`appear_seconds` を計り直す。端末の利用者が確認の画面で時間を掛けて選んでも、選んだ後の入力欄の描画を待てるようにするためである。

| 画面の様子（復元した今の画面） | 扱い |
| --- | --- |
| 確認の画面のマーカーが出ている | 保留を続け、期限を止める。`_on_confirm_pick` か `_on_confirm_wait` が扱う |
| 確認の画面のマーカーが無く、入力欄のマーカーがあり、出力が止まった。API キーの子では払い出しも確かめた | 通常の入力欄とみなし、`mark_typed` を書いてから、保留した本文を一括で貼り付けて（ブラケットペースト）送信する。1 行ずつ打たないのは、途中の改行で送信されないためである |
| 期限の間に、上のどちらにもならない | 下の「期限を過ぎたとき」 |

**期限を過ぎたとき**: 入力を送らず（`typed_at` は書かない）、同じ条件のままの起動し直しはしない。マーカーが Claude Code の更新で変わった場合、同じ版と同じマーカーで起動し直しても、子の CLI の起動と待ちを繰り返すだけで判定は変わらないためである（Value 2「役に立たない繰り返しに費用を使わない」）。

- 名前つきのラッパーは子を止め、止まりの原因 `screen_unrecognized`（`cause: screen_mismatch`）で終わる。この原因は、確認の画面をマーカーどおりに抜けられないとき（`_confirm_stuck`）と共通にする。どちらも Claude Code の画面が設定のマーカーと合わない状態で、版かマーカーの設定が変わるまで起動し直しても結果が変わらず、オーガナイザーの扱いも同じためである。原因ごとの再開の条件は「止まった後の再開」のとおりである。保存は残す。ログには、照合したマーカーの設定、Claude Code の版、復元した画面の末尾が入力欄のマーカーを含まなかったことを書く。画面の本文はログに出さない
- レーンでは、`liveness.judge` が区分 `screen_unrecognized` と `cause` を返し、オーガナイザーへ知らせ、実行スロットを返す。オーガナイザーは、Claude Code の版かマーカーの設定が変わるまで、そのレーンを自動では起動し直さない。利用者の指示があれば起動し直す。スロットはほかの作業に使う（Value 5「決められた範囲の資源はできるだけ使われる」）
- 端末のラッパーは子を止めず、`ndf-relay:` の 1 行で、入力欄を判定できず保存した入力を送らなかったことと、`ndf relay pending show` で中身を見られることを伝える

**次の起動の経路**: 期限を過ぎて止まった起動を、後で起動し直すときは、会話が成立したかで経路を決める。保存は、どちらの場合も今の場所に残す。

| その起動の会話 | 次の起動 | 保存 |
| --- | --- | --- |
| 会話の記録がある（同じ会話の再開か、`--session-id` で始めた会話が記録を作った） | その会話の ID で `--resume` | その会話の ID のまま |
| 会話の記録が無い（`--session-id` で決めた新しい会話が成立しなかった。`--resume` の失敗からの戻りと `ndf-next` の切り替えで起きる） | 同じ ID を `--session-id` に渡して新しい会話を起動し直す。最初の入力は、止まった起動と同じ組み立て（再開コマンドか `ndf-next` の中身に、保存した入力を続ける） | 移しの手順で切り替え先へ移した保存は、そのまま切り替え先の ID に残る |

### 単体テストの観点

`plugins/ndf/tests/domains/relay/test_relay_wrapper_resume.py`（子・画面・時計は差し替える）

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `_launch_purpose` | 前のセグメントと違う登録済みアカウントなら、手が `restart`（異常終了）でも `account` | 前のアカウントが `None` なら手の目的のまま。替え先が登録済みでなければ `account` にしない | 同じアカウントの `account` の手（見回りの確かめで替えなかった）は `account` にしない |
| `_confirm_seen` | マーカーで画面の種類と `"pick"` か `"wait"`。別アカウントの確認は、目的が `account` で同意のある組か、予約と画面の種類・共有先が一致する `--confirm-choice` の起動のときだけ `"pick"`。同じアカウントで確認待ちから `--confirm-choice` で起動した経路（目的は `account` でない）でも `"pick"` と予約の番号を返す | マーカーの設定が空で `None`。2 つ目の画面の見出しだけが流れても 1 つ目の画面として扱わない。登録だけで同意の無い組・記録した本人識別子が今の登録簿と違う組は `"wait"` | 入力の無い起動でマーカーが無ければ何もしない。予約の後に別のアカウントで起動した子（決定 7）では、一覧の識別子が同じでも `"wait"`。コピーせずに止まった起動の後の会話では、持ち主が元のままなので、止まった起動先からの同意では `"wait"`。持ち主の記録が無い会話は `"wait"`。子の設定ディレクトリの本人（組織 ID を含む）か画面の 1 つ目の画面の共有先が同意の共有先と違えば `"wait"` |
| `ScreenView` | 確認の画面を描いた出力列から、見出し・選択肢・選択中の行を返す | 変わった行だけを描き直す出力列（PRD7 の `ontinue`・`G Back`）でも、復元した行は欠けない | 画面を消去して入力欄を描いた後は、前の確認の画面の行を返さない |
| `account_share` | 承認の記録がある 2 回目（`apply`）の後に `allowed` が `consent_id` を返し、履歴に承認の記録から写した承認した人・経路と、操作・要求の ID・版が残る。対話式の `apply_now` も同じ履歴を残す。取り消しと登録の `remove` で `None`。有効な同意と版は履歴の最新の 1 件から求まる | 向きが逆の組は `None`。メールアドレスが同じでも組織 ID が違うか、どちらかの組織 ID が無ければ `None`。使用済みの要求の打ち直しは初めの結果を返し、履歴も版も増えない。`share_request_hours` を過ぎた要求と承認の記録は、次の `request` か `apply` で消える。登録名 `share` のアカウントでも名前のロックと共有のロックが重ならない | 承認の記録が無ければ `needs_approval` で書かない。引数で承認した人や経路を渡すインターフェースが無い。1 回目と 2 回目の間に登録名を別の本人へ付け直すか、同じ組の記録か取り消しが先に行われると `approval_stale`。対話式で表示の後に同じことが起きても `approval_stale`。取り消しの後に以前の記録の要求を送っても同意は戻らない。再承認の後に以前の取り消しの要求を送っても新しい同意は消えない。共有元と共有先に同じ名前を渡すと `refused`。対話式の `yes` で名前のロックを 2 回取らない（ロックの待ちで止まらない）。履歴の追記の後、要求に使用済みのフラグを書く前に中断した打ち直しは、`approval_stale` でなく初めの結果を返す。`share_request_hours` を過ぎた要求では、片付けの前でも記録しない。同じ本人で登録を消して作り直すと、作り直す前の要求と対話式の表示は `approval_stale` になる |
| `owner`・`begin_move`・`set_owner`・`settle_move` | 新しい会話の起動で持ち主が書かれ、確定の Enter の前に移しの途中が書かれ、コピーの成立で共有先へ書き換わって移しの途中が消える | 持ち主の記録が無い会話では `owner` が `None`。移しの途中を書いた起動が終わった後、移し先の起動で受理の記録があれば持ち主が先へ、移し先で確認が出れば元のまま | 確認の画面も受理の記録も無い（子が終わった・画面を認識できない）ときは持ち主も移しの途中も変えない。移しの途中を書いた起動が動いている間は、ほかの起動の `settle_move` も `set_owner` も変えない。長い会話の確認を抜けても持ち主を書き換えない |
| `approval-record` の guard | コマンドが作った質問がそのまま出され、選択肢が選ばれると、承認の記録が 0600 で 1 行追記される | 選択肢に無い自由入力の回答では書かない | 質問のハッシュか会話の ID が要求と違う（AI が質問を書き換えた・別の会話で出した）、`unattended` の会話（計画のレーン・オーガナイザーのレーンなど）では書かない |
| 入力欄の判定 | 復元した画面で、確認の画面のマーカーが無く、入力欄のマーカーがあり出力が止まると、保留した本文を一括で貼り付けて送る | 確認の画面を描いた後に、画面を消去して入力欄を描き直す出力列を流すと、確認の画面のマーカーが消えたと判定して送る。確認の画面を表示している間は期限を数えず、消えた時点から `appear_seconds` を計り直す | 確認の画面のマーカーが出ている間は、出力が止まっていても送らない。確認の画面のマーカーが空の設定でも、入力欄のマーカーが無い確認の画面には送らない（API キーの子でも同じ）。期限を過ぎると送らず `screen_unrecognized` で止まり、起動し直さない |
| 期限を過ぎた後の次の起動 | 会話の記録があれば同じ ID で `--resume` | 会話の記録が無い新しい会話は、同じ ID を `--session-id` に渡して起動し直し、移した保存を使う | 同じ版・同じマーカーのまま、オーガナイザーがレーンを起動し直さない |
| `_on_confirm_pick` | 別アカウントの確認で、1 回の見回りに 1 キーずつ、復元した画面を確かめ描き直しを待ってから Down・Down・Enter、2 つ目の画面の見出しの後に Up・Enter を送り、入力欄のマーカーの後に保留した入力を送る。`picked`・元と先のアカウントの 1 行をログに書き、画面の文字を書かない。予約の番号の選択肢のキー列を送る（選択肢が 2 つの設定で、番号ごとに違うキー列が送られる） | 1 つ目の画面の Enter の前に流れた 2 つ目の画面らしい字では次の画面へ進まない（Enter の後の字だけで照合）。`appear_seconds` を過ぎたらそのまま続ける。`--confirm-choice` では `by: user` | 流れた字に見出しがあっても、復元した画面に確認の画面が無いか入力欄のマーカーがあれば、キーも Enter も送らない。Enter の前に選択中の行が確かめる文字を含まなければ送らず `screen_mismatch`。利用者のキーを受けたら以後送らず `manual`。一覧が違うと送らない。2 つ目の画面の見出しが `step_seconds` の間に出ない・Enter の後に 1 つ目の画面の見出しに戻るときは `screen_mismatch`、確認の途中で子が終わるときは `child_exited`、キーの後に出力が無いときは `no_output` で、送り直さず `_confirm_stuck` へ渡し、子の終わりを `--resume` の失敗として扱わない。`by: relay` で、2 つ目の画面の Enter の前に取り消しが終わっていれば Enter を送らず確認待ちにする。2 つ目の画面の見出しから宛先を読めない・宛先が同意の共有先と違うときも送らない。2 つ目の画面では 1 つ目の画面の行を探さない。コピーが成立したら持ち主が共有先に書き換わる。取り消しは、ラッパーが `share_lock` を持つ間は終わらない |
| `_confirm_stuck` | 名前つきは入力を保存してから子を止め `screen_unrecognized` と `cause`、端末は子を止めず 1 行 | — | 保存を書けなければ子を止めない |
| `_prompt_ready` | 復元した画面に入力欄のマーカーがあり出力が止まれば真 | 確認の画面の設定が空でも、入力欄のマーカーが無ければ真にしない | 保存した入力を渡す起動で期限を過ぎたら `None`（`screen_mismatch` で止まり、無応答の起動し直しをしない）。保存した入力の無い起動では呼ばれない |
| `_on_confirm_wait` | 端末では子を止めず、確認の画面のマーカーが消えたら、会話の記録を待たずに確認待ちを解く。名前つきでは設定の一覧・画面の種類・子の起動先のアカウントを記録し、保存の後に止める。別アカウントの確認では示す文に共有元・共有先・写る内容が載る | — | 保存せずに止めない |

## リレーハブ（`restart`・`spawn`）

満たす決定: 決定 13・14、受け入れ条件 7、I8

分け方の理由: ハブは直前の会話の ID と作業の識別子を読み、`reopen.json` に書いてラッパーを起動するだけにする。文脈の量と保存した入力はラッパーの `_first_route` が読む（モジュールマップの分け方の理由）。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `_last_segment` | `hub.py` | 新設 | `(ctx: Context, name: str) -> Optional[dict[str, Any]]` | ラッパーの状態（`wrapper.json`）から直前の会話の ID・作業の識別子・作業ごとの保存の会話・確認待ちの記録・直前のセグメントのアカウント（登録の名前。起動の目的の決定にだけ使う。履歴の共有の同意の共有元には使わず、共有元は会話の持ち主の記録から引く）を読む |
| `_confirm_matches` | `hub.py` | 新設 | `(seg: Mapping[str, Any], req: Mapping[str, Any]) -> bool` | 確認待ちの会話の ID・作業の識別子・一覧の識別子・画面の種類・共有先のアカウントが引数（`--session`・`--work`・`--choices`・`--screen`・`--account-to`）と一致し、`--answer` の回答の ID の行が回答の記録にあって、その行の確認待ちの ID が今の確認待ちの記録の `wait_id` と同じで、会話・作業・画面の種類・一覧・選んだ番号・共有元と共有先が同じか。一致すれば、回答の ID と回答の記録の共有元と共有先を予約としてラッパーへ渡す。以前の確認待ちへの回答は、`wait_id` が違うので通らない |
| `restart` | `hub.py` | 変更 | シグネチャは変えない | 直前の会話の ID があれば、要求の ID を振って `reopen.json`（`why: restart`）を書き、その ID をラッパーの引数に渡して起動する。`confirm_choice` があれば、`reopen.lock` の中で `_confirm_matches` を確かめ、一致したときだけ `why: confirm` で書く。要求の ID は、呼び出し元が `--request` で渡せばそれを使う（確認の予約の ID。下の「レーンの起動」） |
| `spawn` | `hub.py` | 変更 | シグネチャは変えない | 要求の `continue_conversation` と `work` を、要求の ID ごとの `reopen.json`（`why: continue`）に書く。作業ごとの保存の会話から前の作業の会話の ID を `carried` に入れる |
| `write_reopen`・`take_reopen` | `signals.py` | 新設 | `(directory: Path, request: str, payload: Mapping[str, Any]) -> None` / `(directory: Path, request: str) -> Optional[dict[str, Any]]` | 要求の ID のファイルだけを書く・読んで消す。ID の形は `signals.LAUNCH_ID_RE` と同じ形で確かめる |
| `_parser`・`_spawn_flags_error` | `relay/cli.py` | 変更 | シグネチャは変えない | `spawn --continue-conversation --work`、`restart --confirm-choice --choices --session --work --screen [--account-to] --answer [--request <予約の ID>]`、`pending show`、`pending drop <会話の ID> [--work <作業>] [--sent <起動の ID>]`、`pending accept <会話の ID> --sent <起動の ID> --human-approved`、`pending retry <会話の ID> --sent <起動の ID>` を足す。`pending drop` の `--sent` にも `--human-approved` を求める。`restart` の `--request` は省略できる。レーンからの起動（`lane/launch.py` の `confirm`）は確認の予約の ID を渡し、省略したときはハブが要求の ID を振る（`restart` の行）。`--continue-conversation` に `--work` が無ければ断る |
| `_notice` | `relay/cli.py` | 変更 | シグネチャは変えない | `metrics.reopen` を足す |
| `lines` | `notice.py` | 変更 | シグネチャは変えない | 位置の起動の記録（`launch.json`）の `reopen` を `Notice.reopen` に入れる |
| `save_version`・`take_version` | `notice.py` | 新設 | `(state_dir: Path, session_id: str, before: str, after: str) -> None` / `(state_dir: Path, session_id: str) -> Optional[tuple[str, str]]` | バージョンの知らせの保存を書く・読んで消す |

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `restart` | 直前の会話の ID が無い | 古いラッパー・最初の起動の前 | `_last_segment` | これまでどおり登録の引数で起動 | 無し | — |
| `restart` | `--confirm-choice` の照合が合わない・記録が無い | レーンが別の作業に使われた | `_confirm_matches` | 起動しない（`precondition`） | `ndf-relay:` の 1 行と結果 JSON | 予約を消して知らせる（耐久ワークフロー） |
| `_parser` | `--continue-conversation` に `--work` が無い | 呼び出しの誤り | `_spawn_flags_error` | 断る（`invalid`） | 結果 JSON | 直して打ち直す |
| `lines` | 起動の記録を読めない | ラッパーの外・古いラッパー | `signals.reopen_on` | 既定値（偽）で続ける | `metrics.reopen: false` | — |

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| ハブの `restart --confirm-choice` と、同じレーンの別の作業の起動 | `wrapper.json` の確認待ちの記録 | `reopen.lock` の中で照合し、要求の ID ごとの `reopen.json` を書いてから放す。起動したラッパーは、要求を読んだ後にロックの中で記録を照合し直す | 合わなければ何も書かない。ハブの照合の後に記録が変わっていれば、ラッパーが子を起動せずに `precondition` で止まる。要求はファイルを分けるので、別の起動の要求を消費しない |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `_last_segment` | `registry.write_state` と、その読み手（`listing` の `_session`） | `grep -n "def write_state\|def read_state\|def _session" plugins/ndf/src/ndf/domains/relay/registry.py plugins/ndf/src/ndf/domains/relay/hub.py` | 使う。`wrapper.json` の読み方をそろえる |
| `_confirm_matches` | 無し | 同上 | 照合する値は上の関数の仕様の表のとおりで、値の比較だけなので新しく書く |
| `save_version`・`take_version` | `markers.mark`・`take`（会話ごとの小さなファイルを書いて読んで消す） | `grep -n "def mark\|def take" plugins/ndf/src/ndf/domains/relay/markers.py` | 形をそろえる。中身（前と後のバージョン）を持つので、`markers` には入れない |

### 単体テストの観点

`plugins/ndf/tests/domains/relay/test_relay_hub.py`・`test_relay_cli.py`・`test_notice.py`

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `restart` | 直前の会話の ID で `reopen.json` を書く | ID が無いと登録の引数 | 照合が合わないと起動しない |
| `take_reopen` | 自分の要求の ID のファイルだけを読んで消す | 同じレーンへ `spawn --continue-conversation` と `restart --confirm-choice` を続けて打っても、2 つのラッパーがそれぞれ自分の要求だけを読む | 形の違う ID では読まない。要求を読んだ後に確認待ちの記録が変わっていれば、ラッパーは子を起動せずに `precondition` で止まる |
| `spawn` | `--continue-conversation --work` を渡す | 作業の識別子が違う起動も `reopen.json` に `work` を書く | `--work` が無いと断る |
| `lines` | 新しいラッパーで `reopen` が真 | — | 古い起動の記録で偽 |

## レーンの起動（`progress/`）

満たす決定: 決定 2・14、受け入れ条件 7、I8（確認の予約は設計書「確認待ち」）

分け方の理由: 続きの起動かどうかは、2 つで決まる。これまでの `Launch.continues`（中止・回答の後の next・`/goal` の入れ直し）と、再開の指示による起動し直し（`act.recovery`）である。そこで `run.py` が、この 2 つから `--continue-conversation --work` を付ける。確認の予約は計画のステートマシンへイベントとして書き、空いたスロットで起動するのは `run.py` の 1 か所に置く。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `spawn` | `lane/launch.py` | 変更 | `(repo, plan, lane, cwd, first, run=None, work: Optional[str] = None, continue_conversation: bool = False) -> dict[str, Any]` | 引数を `_spawn_args` へ渡す |
| `replace` | `lane/launch.py` | 変更 | `(repo, plan, lane, cwd, first, seat, work: Optional[str] = None, continue_conversation: bool = False) -> dict[str, Any]` | 同上 |
| `_spawn_args` | `lane/launch.py` | 変更 | `(repo, plan, lane, cwd, first, own, work: Optional[str] = None, continue_conversation: bool = False) -> list[str]` | `--work`（いつも）と `--continue-conversation`（続きだけ）を足す |
| `confirm` | `lane/launch.py` | 新設 | `(repo, plan, lane, reservation: Mapping[str, Any], run=None) -> dict[str, Any]` | `ndf relay restart <名前> --confirm-choice <番号> --choices <一覧の識別子> --session <会話の ID> --work <作業の識別子> --screen <画面の種類> [--account-to <共有先の登録の名前>] --answer <回答の ID> --request <予約の ID>` を打つ。値はすべて予約から取る |
| `judge` | `lane/liveness.py` | 変更 | シグネチャは変えない | ラッパーの止まりの原因が `resume_confirm` なら区分 `resume_confirm`、`screen_unrecognized` なら区分 `screen_unrecognized` を返す（`ask_stalled` と分ける）。どちらも実行スロットを返す |
| `launch_lane`・`_relaunch` | `plan/run.py` | 変更 | シグネチャは変えない | 続きの起動に `continue_conversation=True` を、すべての起動に作業の識別子（スプリントの ID か開発ループの名前）を付ける |
| `write_confirm` | `plan/run.py` | 新設 | `(conn: Any, plan_id: str, reservation: Mapping[str, Any]) -> bool` | 予約に新しい予約の ID を振り、状態 `reserved` で計画のステートマシンへ書く。予約は、確認待ちの記録から写した画面の種類と共有先（登録の名前と本人識別子）も持つ。同じレーンの前の予約を置き換える |
| `confirm_due` | `plan/run.py` | 新設 | `(spec: dict[str, Any]) -> list[dict[str, Any]]` | 予約ごとに、起動の引き受けと結果を記録しながら `launch.confirm` を打つ（下の箇条）。予約したレーンがもう同じ確認待ちでなければ、予約を消して知らせる |
| `drop_pending` | `plan/run.py` | 新設 | `(spec: dict[str, Any], lane_name: str, work: str) -> None` | 作業の完了で、作業ごとの保存の会話を引いて `ndf relay pending drop <会話の ID> --work <作業>` を打つ |
| `lanes_workflow` | `plan/run.py` | 変更 | シグネチャは変えない | 1 回の判定で、ほかの起動より先に `confirm_due` を呼ぶ |
| `_cmd_confirm` | `plan/cli.py` | 新設 | `(a: argparse.Namespace, conn: Any, repo: str) -> dict[str, Any]` | 1 回目（`--approved` 無し）: レーンが確認待ちかを確かめ、確認待ちの記録の `wait_id`・会話・作業・画面の種類・一覧・共有元と共有先から材料の識別子を求め、それを持つ要求を作る。選択肢ごとに選ぶと会話がどうなるかと C3 の材料を書いた質問（選択肢は確認の画面の選択肢と「選ばない」）を作り、`approval_question` で残して返す。`Unattended` なら断る。2 回目（`--approved`）: 要求と同じレーンの状態のロックの中で、(1) 承認の記録から選ばれたラベルを読み（無ければ `needs_approval`）、「選ばない」なら何も書かない。(2) 今の確認待ちの記録から材料の識別子を求め直し、`wait_id` と識別子が要求と同じことを確かめる（違えば `approval_stale` で、回答の記録にも予約にも書かない）。(3) 回答の ID を求める。回答の記録（`relay/confirm-answers.jsonl`。0600 で作る）に同じ ID の行が無ければ、承認した人と経路を承認の記録から写した行を追記する。(4) その回答の ID の予約が無ければ `write_confirm` で書き、あればそのまま返す。(3) の後、(4) の前に中断しても、打ち直しで (4) が予約を書く |
| `confirm` の parser | `plan/cli_parser.py` | 変更 | `ndf lanes confirm <名前> [--approved]` | `--approved` を足す。`--choice` は持たない（選んだ選択肢は承認の記録から読む） |

- `confirm_due` の予約の扱い（耐久ワークフローの再実行で、同じ子を 2 回起動しないため）
  - 予約は予約の ID と状態（`reserved`・`launching`・`launched`・`dropped`）を持つ。状態を変える書き込みは、予約の ID が今の予約と同じときだけ行う。古い予約の結果で新しい予約を書き換えたり消したりしない
  - 起動の前に、状態を `launching` にして書く（引き受け）。それから、予約の ID を要求の ID として `launch.confirm` を打つ
  - 結果が成功なら `launched` にする。ハブが `precondition` で断ったか、確認待ちでなくなっていたら `dropped` にして知らせる
  - 中断から復帰して `launching` の予約を見つけたら、起動を打ち直す前に、ラッパーの状態（`wrapper.json` の `request`）を読む。予約の ID と同じなら起動は済んでいるので `launched` にする。違い、ラッパーも動いていなければ、まだ起動していないので打ち直す。違い、ラッパーが動いていれば、別の起動がレーンを使っているので `dropped` にして知らせる
  - ハブの側でも、同じ要求の ID の起動はラッパーが 1 つだけ引き受ける（要求のファイルは 1 回しか読めない）。耐久ワークフローの判定と合わせて、同じ予約で子を 2 回起動しない

`ndf lanes confirm` の `<名前>` は、レーンのラッパーの名前にする。計画は登録簿の項目の `plan` から引く。オーガナイザーへの知らせと `ndf relay restart <名前>` と同じ名前で打てるようにするためである（詳細設計で決めた）。

`confirm_due` を `lanes_workflow` の中で先に呼ぶのは、利用者が判断を済ませた作業を、まだスロットを得ていない作業より先に進めるためである（設計書「確認待ち」）。本数の上限の判定はこれまでの `_free` を使い、別の数え方を作らない。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_cmd_confirm` | 確認待ちでない・承認の記録で選ばれたラベルが今の一覧に無い | 状態の変化 | ラッパーの一覧の記録 | 予約せずに理由を返す | 結果 JSON | 直して打ち直す |
| `confirm_due` | 空きが無い | 本数の上限 | `_free` | 起動を打たずに次の判定を待つ | 無し | 予約は残る |
| `confirm_due` | 会話の ID か作業の識別子が予約と違う | レーンが別の作業に使われた | 起動の直前の一覧 | 起動せず予約を消し、オーガナイザーへ知らせる（`report`） | 計画の知らせ | オーガナイザーが聞き直す |
| `confirm_due` | ハブが `precondition` で断った | 照合の間の変化 | `launch.confirm` の結果 | 同上 | 同上 | 同上 |
| `drop_pending` | 消せない・使用中 | 動いている起動 | `pending drop` の結果 | 既定値で続ける（期限で消える） | 無し | — |

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| `ndf lanes confirm` と耐久ワークフローの判定 | 計画のステートマシンの予約 | 計画のステートマシンへの書き込み（これまでのトランザクション）。状態を変える書き込みは予約の ID が今の予約と同じときだけ | 予約は 1 つで、後の選択が置き換える。`launching` の後に中断しても、復帰した判定が `wrapper.json` の `request` で起動済みかを確かめ、打ち直さない |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `confirm` | `_relay`・`_entry`（`ndf relay` の打ち方） | `lane/launch.py` を読む | 使う |
| `write_confirm` | `table.open_request`・`store`（計画のステートマシンへの書き込み） | `run.py` の `write_report` を読む | 使う |
| `confirm_due` | `_free`・`_relaunch_check`・`launch.wrappers` | `grep -n "def _free\|def _relaunch_check" run.py` | 使う |
| `drop_pending` | `launch.wrappers`（ラッパーの状態の一覧） | 同上 | 使う。作業ごとの保存の会話は一覧の `works` から読む |
| `_cmd_confirm` | `plan/cli.py` の `_cmd_answered`（計画のステートマシンへ書くサブコマンド） | `grep -n "def _cmd_answered" plugins/ndf/src/ndf/progress/plan/cli.py` | 形をそろえる |

### 単体テストの観点

`plugins/ndf/tests/progress/test_lane_launch.py`・`test_lane_liveness.py`・`test_plan_run.py`・`test_plan_run_relaunch.py`・`test_plan_confirm.py`

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `launch_lane` | 続きの起動に `--continue-conversation --work`、新しい作業の起動は `--work` だけ | — | 名前の一致だけで続きにしない |
| `judge` | `resume_confirm`・`screen_unrecognized` を返す | — | `ask_stalled` として返さない |
| `confirm_due` | 空いた最初の判定で、ほかより先に打つ。成功で `launched` になる | 空きが無い間は打たない。`launching` で中断した後の判定は、`wrapper.json` の `request` が予約の ID と同じなら打ち直さない | 会話か作業が違えば打たずに予約を消して知らせる。古い予約の起動の結果で、後から置き換えた新しい予約を消さない |
| `_cmd_confirm` | 1 回目は質問を返し、承認の記録がある 2 回目で予約と回答の記録が書かれる。違う回答の 2 回目で予約が置き換わる。予約は回答の ID を持つ | 同じ回答の打ち直しは、回答の記録を増やさず同じ予約を返す。回答の行を書いた後、予約を書く前に中断した打ち直しでは予約が書かれる。予約を置き換えても消しても、回答の記録は残る。回答の記録は 0600 で作られる | 確認待ちでない・承認の記録が無い・「選ばない」が選ばれたで予約しない。1 回目の後に確認待ちが新しくなった（`wait_id` が違う）か材料が変わった 2 回目は、回答の記録にも予約にも書かない。AI が答えうる会話の 1 回目は断る |
| `drop_pending` | 作業の完了で消える。`--work` に完了した作業を渡す | レーンが別の作業を始めただけでは消さない | 消せなくても止まらない。一覧を読んだ後に同じ会話へ別の作業の保存が書かれていれば消さない |
