# #4304 の詳細設計: 並列の計画の進行管理を耐久ワークフローと `ndf lanes` のコマンドへ移す

設計書 [issue-4304-design.md](./issue-4304-design.md) の構成要素を、ファイルと関数の粒度へ下ろした文書である。この文書の「今の」は、この設計で変える前のコードを指す。レーン・ラッパー・手・見守りプロセスなどの語の意味は、設計書の「今の姿」の表と「用語」、要求仕様の「用語」にある。計画（並列の計画）とプラン（`ndf plan` が流すステップの並び）は、別のものである。番号は、次の文書を指す。

- 決定の番号: [issue-4304-design-decisions.md](./issue-4304-design-decisions.md)
- 不変条件の番号（I1〜I11）: 設計書の「ドメインモデル」
- 受け入れ条件の番号: [要求仕様](./issue-4304-requirements.md)

見守りプロセスが使う値のうち 2 つは、読み方と保存先を次のとおりに決めた（決定 13・14）。

| 点 | 決めたこと | 理由 |
| --- | --- | --- |
| 導入済みのバージョンの形の番号の読み方（決定 13） | `ndf lanes status` の結果の `metrics` に `formats`（`lane.current_formats()`）を足し、見守りプロセスが導入済みのバージョンの `ndf lanes status` を打って読む | 形の番号は、チェックアウトの保存先・耐久の記録の呼び出しの順・ステートマシンの表の 3 つのバージョン番号である。計画はこの 3 つを記録していて、番号が違うバージョンの `lanes row start` は、その計画の作業の開始を断る。そのため見守りプロセスは、導入済みのバージョンへ耐久ワークフローを移す前に、そのバージョンの形の番号を知る必要がある（I8）。形の番号は Python の定数（`lane.current_formats`）で、今のコマンドには自分の形の番号を返すものが無い（`grep -rn "format_check" plugins/ndf/src/ndf/progress` は `lane/__init__.py` の `start_row` の 1 か所だけだった。2026-11-29）。`status` は書き込まずに読める既存のコマンドなので、新しいコマンドを増やさずに載せられる |
| 認証の変数の一覧の保存先（決定 14） | 残す変数・数える秘密の変数・取り除く変数の一覧は、環境変数のコントラクト（`contracts/domains/env.json`）の列 `keeper` の 1 か所に持つ。`keep.py` はコントラクトから読む。`domains/relay/account_registry.py` の定数（`METERED_CHECKED`・`SECRET_ENV`・`AWS_KEY_ENV`）も、文字列リテラルの並びをやめて `env.json` から得る。`env.json` に行が無い AWS・Google Cloud・Foundry・接続先・ヘッダーの変数は、行を足す | 見守りプロセスは `progress` のモジュールで、`progress` は `domains` を import しない（`grep -rn "from ndf.domains" plugins/ndf/src/ndf/progress` は 0 件だった。2026-11-29）。そのため `account_registry` の定数は使えない。同じ一覧を定数とコントラクトの 2 か所に書くと、片方だけを直したときに食い違う。値はコントラクトの 1 か所に置き、コードはそこから得る。2 か所が一致することをテストで確かめる形にはしない |

## 地図

パッケージ・モジュール構成（触るファイルだけ。`*` は新設。パスは `plugins/ndf/` から）:

```text
src/ndf/
├── core/
│   └── durable.py
├── progress/
│   ├── gate/
│   │   └── release.py
│   ├── lane/
│   │   ├── __init__.py
│   │   ├── fold.py
│   │   ├── liveness.py
│   │   ├── rules.py
│   │   └── types.py
│   └── plan/
│       ├── __init__.py
│       ├── cli.py
│       ├── deliver.py *
│       ├── external.py
│       ├── keep.py *
│       ├── keep_decide.py *
│       ├── release_assemble.py *
│       ├── run.py
│       ├── run_decide.py
│       ├── wait.py
│       └── wait_decide.py
└── domains/
    ├── release/
    │   ├── cli.py
    │   └── record.py
    ├── hooks/guards/
    │   ├── ask.py
    │   └── reading_check.py
    └── relay/
        ├── account_registry.py
        ├── cli.py
        ├── hub.py
        ├── signals.py
        ├── switch_decide.py
        └── wrapper.py
contracts/
├── domains/{entrypoints,env,ndf-files}.json
├── hooks/guards.json
├── limits/{parallel-run.keep *,parallel-run.deliver *,relay.lanes-ask}.json
├── templates/lanes-release.json *
└── workflow/progress.json
```

依存の向き: `progress/plan` の新設のモジュールは、`progress/lane`・`core`・`contracts` だけを import する。`keep.py` は `keep_decide.py` を、`run.py` は `run_decide.py`・`deliver.py`・`release_assemble.py` を import し、逆向きは無い。`progress` と `domains/relay` は互いを import せず、今のとおり CLI（`ndf relay`・`ndf lanes`）で呼び合う。`domains/hooks/guards` は `domains/relay/signals.py` を import する（今と同じ向き）。`keep.py` と `domains/relay/account_registry.py` は、どちらも環境変数のコントラクトを `contracts.facts` で読み、互いを import しない。循環は無い。

| パス | 種類 | 役割 1 文 | 依存する先 | クラスまたはモジュール | メソッドと最上位の関数 |
| --- | --- | --- | --- | --- | --- |
| `src/ndf/progress/plan/cli.py` | 変更 | `ndf lanes` のサブコマンドのエントリポイント | `plan`・`keep`・`wait`・`run` | モジュール | `_cmd_answer`（新設）・`_cmd_decided`（新設）・`_cmd_keep`（新設）・`_reset_denials`（新設）・`_cmd_request_close`・`_cmd_wait`・`_cmd_status`・`_detach_run`・`_dispatch`・`parser`（変更） |
| `src/ndf/progress/plan/__init__.py` | 変更 | 計画のステートマシンへの書き込み | `lane`・`model` | モジュール | `RequestAnswer`・`answer_request`・`record_decided`（新設）・`close_request`・`start_plan`・`ask_request`（変更） |
| `src/ndf/progress/plan/wait.py` | 変更 | 知らせを待つループ | `wait_decide` | モジュール | `wait`・`report`（変更） |
| `src/ndf/progress/plan/wait_decide.py` | 変更 | 待ちを終えるかの判断 | — | モジュール | `keeper_step`（新設）・`Seen`・`done`・`next_wait`（変更） |
| `src/ndf/progress/plan/run_decide.py` | 変更 | 耐久ワークフローの判断 | `core.loop` | モジュール | `Deliver`・`Release`・`Order`・`Assemble`・`Settle`・`with_progress`・`_deliveries`・`_after_deliver`・`_release_act`（新設）・`Snapshot`・`RunState`・`Policy`・`_after_observe`・`decide`（変更） |
| `src/ndf/progress/plan/run.py` | 変更 | 耐久ステップ | `run_decide`・`deliver`・`release_assemble` | モジュール | `merged_rows`・`deliver`・`release_touches`・`order`・`assemble`・`settle`（新設）・`snapshot_of`・`observe`・`_perform`・`policy`・`spec_of`・`workflow_id`・`advance`（変更）・`detach`（削除） |
| `src/ndf/progress/plan/deliver.py` | 新設 | 回答の 1 行の組み立てと、ラッパーへの受け渡し | `lane`・`lane.launch` | モジュール | `Delivery`・`pending`・`answer_line`・`to_wrapper`・`record_delivered`・`close_delivered` |
| `src/ndf/progress/plan/release_assemble.py` | 新設 | まとめたリリースの組み立てと結果の記録 | `lane`・`plan`・`core.plan` | モジュール | `assemblable`・`targets`・`phase`・`level_of`・`recorded_head`・`next_assembly`・`next_settle`・`advance_assembly`・`advance_settle`・`cleanup` |
| `src/ndf/progress/plan/keep.py` | 新設 | 見守りプロセスの本体と、起動し直しの環境 | `keep_decide`・`lane.launch`・`contracts` | モジュール | `run`・`hold`・`alive`・`detach`・`ensure`・`save_start`・`read_start`・`counted_secrets`・`restart_env`・`probe` |
| `src/ndf/progress/plan/keep_decide.py` | 新設 | 見守りプロセスの判断 | — | モジュール | `Seen`・`State`・`Step`・`Policy`・`decide`・`restartable` |
| `src/ndf/progress/plan/external.py` | 変更 | 外のオーガナイザーとのファイル | `contracts` | モジュール | `notice_body`・`write_notice`・`lane_body`・`write_lane`・`read_lanes`・`overlaps`（新設） |
| `src/ndf/progress/lane/__init__.py` | 変更 | レーンのステートマシンへの書き込み | `model` | モジュール | `record_answer`（変更） |
| `src/ndf/progress/lane/liveness.py` | 変更 | レーンの生死の判定 | `lane.types` | モジュール | `judge`（変更） |
| `src/ndf/progress/lane/rules.py` | 変更 | 計画の検査と既定の順序 | `lane.types` | モジュール | `default_order`（新設）・`_concurrent_pairs`・`_touch_errors`（変更） |
| `src/ndf/progress/lane/fold.py` | 変更 | 計画の事象の畳み込み | `lane.types` | モジュール | `_fold_plan_event`（変更） |
| `src/ndf/progress/lane/types.py` | 変更 | 計画とレーンの型 | — | `Request`・`PlanView` | 項目を足す |
| `src/ndf/domains/release/record.py`・`cli.py` | 変更 | リリース記録の読み書き | 今と同じ | モジュール | `release_holders`（新設）・`cmd_records`・`_records_selection`（変更。`--landed`） |
| `src/ndf/progress/gate/release.py` | 変更 | リリース承認ゲートの回答の受け取り | `plan` | モジュール | `_organizer_reply`（変更） |
| `src/ndf/core/durable.py` | 変更 | 耐久の記録の基盤 | — | モジュール | `app_version`・`launch`・`session`（変更） |
| `src/ndf/domains/hooks/guards/ask.py` | 変更 | 質問の guard `ask-forward` | `relay.signals`・`reading_check` | モジュール | `lane_kind`・`_lane_denial`（新設）・`check`・`_write_relay`（変更） |
| `src/ndf/domains/hooks/guards/reading_check.py` | 変更 | 質問の guard `reading-check` | — | モジュール | `outcome_of`（新設）・`check`（変更） |
| `src/ndf/domains/relay/signals.py` | 変更 | 中継のシグナルファイル | — | モジュール | `write_answer`・`read_answer`・`write_answer_result`・`read_answer_result`・`bump_denial`・`reset_denials`・`write_denied`・`read_denied`（新設）・`write_question`（変更） |
| `src/ndf/domains/relay/switch_decide.py` | 変更 | ラッパーの判断 | — | モジュール | `SectionState`・`decide`（変更） |
| `src/ndf/domains/relay/wrapper.py` | 変更 | ラッパーの見回り | `signals`・`switch_decide` | `Wrapper` | `_on_answer`・`_stop_for_answer`・`_note_answer`・`_on_ask_stalled`・`_on_ask_repost`・`_keep_question`（新設）・`_loop`・`_state`・`_on_wait_like`・`_write_state`（変更） |
| `src/ndf/domains/relay/hub.py` | 変更 | リレーハブと一覧 | `registry` | モジュール | `listing`（変更。行に `stall` を足す） |
| `src/ndf/domains/relay/cli.py` | 変更 | `ndf relay` のサブコマンドのエントリポイント | `signals`・`registry` | モジュール | `_answer`・`_denials_reset`（新設）・`_parser`（変更） |
| `src/ndf/domains/relay/account_registry.py` | 変更 | アカウントの登録簿と、従量の接続で比べる変数の定数 | `contracts.facts`（今と同じ） | モジュール | `METERED_CHECKED`・`SECRET_ENV`・`AWS_KEY_ENV`・`AUTH_ENV`・`API_KEY_WITH`（変更。値を `env.json` から得る）・`_AUTH_ENV`・`_AWS_ENV`・`_GOOGLE_ENV`・`_FOUNDRY_ENV`・`_ENDPOINT_ENV`・`_HEADER_ENV`・`_CHECKED_GROUPS`（削除） |
| `contracts/workflow/progress.json` | 変更 | 事象と書き込み元の定義 | — | — | — |
| `contracts/limits/parallel-run.keep.json`・`parallel-run.deliver.json` | 新設 | 起動し直しと返送の上限 | — | — | — |
| `contracts/limits/relay.lanes-ask.json` | 変更 | 質問の打ち直しと拒否の上限 | — | — | — |
| `contracts/templates/lanes-release.json` | 新設 | まとめたリリースの組み立てのプラン | — | — | — |
| `contracts/domains/env.json`・`ndf-files.json`・`entrypoints.json`、`contracts/hooks/guards.json` | 変更 | 認証の変数の一覧（列 `keeper` と、足す行）・外のオーガナイザーとのファイル・guard の説明 | — | — | — |
| `docs/contracts/env.md`・`docs/contracts/files.md`、`skills/development-workflow/references/parallel.md`・`asking.md`・`parallel-checks.md`、リポジトリの根の `docs/glossary/glossary.json`・`docs/glossary.md` | 変更 | 手順書・コントラクトの説明・用語集 | — | — | — |

テストのファイルは、構成要素ごとの「単体テストの観点」に書く。

## 計画のコマンド

満たす決定: 決定 3・4・6・13、受け入れ条件 2・3・6（I1・I2・I7・I8・I11）

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `RequestAnswer` | `progress/plan/__init__.py` | 新設 | `@dataclass(frozen=True) RequestAnswer(result: str, reason: str, by: str)` | 回答の記録 1 件の値 |
| `answer_request` | `progress/plan/__init__.py` | 新設 | `(conn: sa.Connection, pid: str, key: str, answer: RequestAnswer) -> tuple[bool, bool]` | I2・I11 を確かめ、回答を載せるレーンの作業を引き、`request_answered` と、レーンの `row_answered` を同じトランザクションで書く。返りは（新しく書いたか, レーンの作業を特定できたか） |
| `record_decided` | `progress/plan/__init__.py` | 新設 | `(conn: sa.Connection, sprint_id: str, decided: dict[str, Any]) -> tuple[str, str]` | スプリントを持つレーンの作業を引き、計画へ `lane_decided` を書く。（計画の ID, レーン）を返す |
| `close_request` | `progress/plan/__init__.py` | 変更 | `(conn: sa.Connection, pid: str, key: str, reason: str, actor: str = "organizer", level: Optional[str] = None) -> None` | 今の責務に加え、`level` を `request_closed` の中身に載せる。起動し直しをやめた `run_down` は断る |
| `start_plan` | `progress/plan/__init__.py` | 変更 | 今と同じ | 今の責務に加え、開いている「起動し直しをやめた `run_down`」を同じトランザクションで閉じる |
| `ask_request` | `progress/plan/__init__.py` | 変更 | 今と同じ | リクエストの中身へコピーする項目に `source`・`reading` を足す |
| `_cmd_answer` | `progress/plan/cli.py` | 新設 | `(a: argparse.Namespace, where: run.Where) -> dict[str, Any]` | レーンの環境を断り、承認ゲートの回答か証跡を書いた後に `answer_request` を呼ぶ |
| `_cmd_decided` | `progress/plan/cli.py` | 新設 | `(a: argparse.Namespace, conn: sa.Connection, repo: str) -> dict[str, Any]` | 質問のファイルを読み、`record_decided` を呼ぶ |
| `_reset_denials` | `progress/plan/cli.py` | 新設 | `(out: dict[str, Any], cwd: Path) -> None` | `decided` の後処理。環境変数 `NDF_RELAY_NAME` があれば `ndf relay denials-reset` を打つ |
| `_cmd_keep` | `progress/plan/cli.py` | 新設 | `(a: argparse.Namespace, where: run.Where) -> dict[str, Any]` | `--lock-fd`（移行で置き換わるときだけ付く引数）を渡して `keep.run` を呼び、終わりの結果 JSON を作る |
| `_cmd_request_close` | `progress/plan/cli.py` | 変更 | 今と同じ | `--level` を `close_request` へ渡す。`release_ready` でないリクエストに `--level` があれば断る |
| `_cmd_wait` | `progress/plan/cli.py` | 変更 | 今と同じ | 見回りの読み（`read`）に見守りプロセスの生死を足し、`--keeper-down-known` を `wait.wait` へ渡す |
| `_cmd_status` | `progress/plan/cli.py` | 変更 | 今と同じ | `metrics` に `formats`（`lane.current_formats()`）を足す。見守りプロセスの `probe` が、導入済みのバージョンのこの値を読む（決定 13） |
| `_detach_run` | `progress/plan/cli.py` | 変更 | 今と同じ（名前は `_detach_keep` にする） | `run.detach` の代わりに `keep.save_start` と `keep.detach` を呼び、`metrics.keep_pid` を載せる |
| `_dispatch` | `progress/plan/cli.py` | 変更 | 今と同じ | `start`・`keep`・`run`・`init` のほかのサブコマンドの後に `keep.ensure` を呼び、返った警告を `warnings` へ足す |
| `wait` | `progress/plan/wait.py` | 変更 | `(read: Callable[[], Seen], known: list[str], seconds: float, sleep=time.sleep, clock=time.monotonic, keeper_known: bool = False) -> Seen` | 読むたびに `wait_decide.keeper_step` を通し、警告で返るかを決める |
| `report` | `progress/plan/wait.py` | 変更 | `(plan: str, seen: Seen, known: list[str], keeper_known: bool = False) -> dict[str, Any]` | 見守りプロセスの警告を `warnings` に、通知済みのフラグを `next` に載せる |
| `keeper_step` | `progress/plan/wait_decide.py` | 新設 | `(keeper: str, known: bool) -> tuple[bool, bool]` | 見守りプロセスの状態（`up`・`restarted`・`down`）とフラグから、（警告で返るか, 次もフラグが効くか）を返す純粋な関数 |
| `Seen` | `progress/plan/wait_decide.py` | 変更 | 項目 `keeper: str = "up"` を足す | 1 回の読みに、見守りプロセスの状態を持たせる |
| `done` | `progress/plan/wait_decide.py` | 変更 | `(seen: Seen, known: Iterable[str], keeper_known: bool = False) -> bool` | 今の条件に、`keeper_step` が警告で返ると決めた場合を足す |
| `next_wait` | `progress/plan/wait_decide.py` | 変更 | `(plan: str, seen: Seen, keeper_known: bool = False) -> dict[str, Any]` | 警告で返った読みと、フラグが効いたままの読みでは `--keeper-down-known` を付ける |
| `record_answer` | `progress/lane/__init__.py` | 変更 | `(conn: sa.Connection, sprint_id: str, answer: dict[str, Any], actor: str = "organizer") -> Optional[int]` | 書き込み元を引数で受ける（リリースの結果は耐久ワークフローが載せる） |

- `answer_request`
  - 事前条件: 承認ゲートの質問と `release_ready` では、呼ぶ前に承認ゲートの回答か証跡が書けている
  - 事後条件: リクエストに回答が 1 件だけある。レーンの質問では、回答を載せるレーンの作業を、リクエストの中身の `sprint_state`（レーンのリリースのリクエストが持つ）か、無ければそのレーンの実行中の作業（`liveness.running_row`）から引く。引けた作業には回答（`{"answer": result, "request": key, "reason": reason}`）が載り、`request_answered` の `row`・`sprint_id` にその作業が入る。引けなければ `row_answered` を書かず、`row`・`sprint_id` は空にする。`release_ready` は差し戻す先のレーンが無いので `row_answered` を書かない
  - 副作用: 計画とレーンのステートマシンへの追記
- `_cmd_answer`
  - 事前条件: 環境変数に `NDF_RELAY_PLAN` も `NDF_ORGANIZER_DIR` も無い
  - 事後条件: 手順は次の順で、途中で断られたら後ろを行わない
    1. 計画を読み、リクエストの種類・区分（リクエストの中身の `source`）・`--by` を `answer_request` と同じ規則で確かめる
    2. 承認ゲートの質問（`source` が `ndf-gate:`）で `returned` でなければ、`progress.gate.answering.answer` を呼ぶ。渡すのは、冪等のキー `lanes:<リクエストのキー>` と、渡された `--gate`・`--head`・`--material-sha256`・`--body-sha256`・`--title-sha256`・`--presentation`・`--notes`・`--drop` である
    3. `release_ready` なら、自分のサブコマンド `ndf release-steps answer --repo <中身のリポジトリ> --pr <版上げの PR> --answer <result> --by user --presented <中身の HEAD> --material-sha256 <中身の値> --presentation <中身の提示の ID> --after <中身の前の回答の ID か none>` を打つ（値は組み立ての提示の出力）
    4. トランザクションで `answer_request` を呼ぶ。レーンの作業を特定できなかった回答では、結果の `warnings` に、画面へだけ返すことを載せる
  - 副作用: GitHub への証跡のコメント（手順 2・3）、ステートマシンへの追記
- `_detach_keep`
  - 副作用: 計画の記録の保存先に `start.json`（権限 0600）を書き、`ndf lanes keep <計画>` を切り離して起動する

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_cmd_answer` | レーンの環境からの回答 | `NDF_RELAY_PLAN` か `NDF_ORGANIZER_DIR` がある | `_cmd_answer` の最初 | 止める | `stopped`（`cause.kind` は `refused`）。理由に「レーンからは回答できない」 | 何も書かない |
| `answer_request` | リクエストが無い・閉じている | キーの誤り・二重の操作 | `_check_request` | 止める（`model.Refused`） | `stopped`（`refused`） | 何も書かない |
| `answer_request` | 違う回答が既にある（I2） | 打ち直しで別の `--result` を渡した | `Request.answer` と比べる | 止める | `stopped`（`refused`）。記録済みの回答を示す | 何も書かない。同じ回答なら「新しく書いたか」を偽で返し、`_cmd_answer` は成功で返す |
| `answer_request` | `--by organizer` で `returned` でない・`release_ready` への `returned`（I11） | 取り違え | `answer_request` の最初 | 止める | `stopped`（`refused`） | 何も書かない |
| `_cmd_answer` | 承認ゲートの引数が足りない | 承認ゲートの結果の `routes` が持つ値（`--gate`・`--head`・`--material-sha256` など。設計書の「承認ゲートの質問の引数」）を渡していない | 手順 (1) の後、(2) の前 | 止める | `stopped`（`invalid`）。足りない引数の名前 | 何も書かない。値は今の HEAD や資料から埋めない |
| `_cmd_answer` | 承認ゲートの回答か証跡が断られた | HEAD が動いた・資料が変わった・GitHub の失敗 | `answering.answer`・`release-steps answer` の結果 | 呼び出し元へ返す | 元の `stopped` の理由をそのまま返す | `request_answered` を書かない。同じ引数の打ち直しで続きから進む（冪等のキーが同じ） |
| `_cmd_answer` | (2)・(3) の後、(4) の前に落ちた | プロセスの中断 | 打ち直しの (2)・(3) が「記録済み」で返る | 再試行 | 打ち直しで成功 | 打ち直せる。(2) は同じ冪等のキー、(3) は同じ証跡で何も書かずに進む |
| `record_decided` | そのスプリントを持つレーンの作業が無い | レーンの外・ID の誤り | `lane.sprint_row` が None | 止める | `stopped`（`refused`）。理由に、決めたことと理由を今の工程の報告に書き、`ndf relay denials-reset "$NDF_RELAY_NAME"` を打つことを示す | 何も書かない |
| `_detach_keep` | `start.json` を書けない・起動できない | 保存先の権限・`bin/ndf` が無い | `keep.save_start`・`keep.detach` の `OSError` | 止める | `ndf lanes start` が `stopped`（`precondition`）。計画は始まっている | 直して `ndf lanes start` を打ち直す（始まっている計画は読むだけで、見守りプロセスを起動する） |
| `_reset_denials` | `ndf relay denials-reset` の失敗 | ラッパーが動いていない・時間切れ | サブコマンドの終了コード | 既定値で続ける | `warnings` に 1 行 | `lane_decided` は書けている。拒否の通算の回数は戻らない |
| `close_request` | 起動し直しをやめた `run_down` を閉じようとした | `request close` で閉じた | リクエストの中身の `gave_up` | 止める | `stopped`（`refused`）。`ndf lanes start` を打ち直す案内 | 何も書かない |
| `_cmd_request_close` | `release_ready` でないリクエストに `--level` | 取り違え | リクエストの種類 | 止める | `stopped`（`refused`） | 何も書かない |

### 処理の手順

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `answer_request` | 区分つきの質問か `release_ready`・`by` が `human` | 記録する |
| `answer_request` | 区分つきの質問・`by` が `organizer`・`result` が `returned` | 記録する（承認ゲートの回答も証跡も書かない） |
| `answer_request` | 区分つきの質問・`by` が `organizer`・`result` が `returned` でない | 断る |
| `answer_request` | `release_ready`・`result` が `returned` | 断る |
| `keeper_step` | `up` | 警告で返らない。フラグは効かなくなる |
| `keeper_step` | `restarted`（居なかったので起動し直した） | 警告で返らない。フラグは効かなくなる |
| `keeper_step` | `down`（起動し直せない計画で居ない）・フラグが無い | 警告で返る。次の `next` にフラグを付ける |
| `keeper_step` | `down`・フラグがある | 警告で返らない。フラグは効いたまま |

- 区分つきの質問かどうかは、リクエストの中身の `source` が `ndf-gate:` か `ndf-ask:` で始まるかで決める。`reading_check.GATE`・`ASK` と同じ接頭辞である。`progress` は `domains` を import しない。そのため、接頭辞は `contracts/hooks/guards.json` の `reading-check` の `params` に置き、両方がそこから読む

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `RETURNED` | 定数 | `progress/plan/__init__.py` | `"returned"` |
| `BY_HUMAN`・`BY_ORGANIZER` | 定数 | `progress/plan/__init__.py` | `"human"`・`"organizer"` |
| 種類の名前 `DELIVERY_FAILED`・`RELEASE_READY`・`RELEASE_STUCK`・`RELEASE_LEFTOVER`・`RUN_DOWN` | 定数 | `progress/plan/run_decide.py`（今の `LAUNCH_FAILED` と同じ場所。`RUN_DOWN` は `keep_decide.py`） | 種類の名前と同じ文字列 |

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| `ndf lanes answer` と耐久ワークフローの観測 | 計画のステートマシン | 今の計画の書き込みの排他（`lane.lock_plan`）を `answer_request` の最初に取る | `request_answered` は 1 件だけ。耐久ワークフローは、書けた後の観測で拾う |
| 2 つの `ndf lanes answer`（同じリクエスト） | 同上 | 同上 | 後の 1 回は、同じ回答なら何も書かず、違う回答なら断る |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `answer_request` | `plan.record_release`・`lane.record_answer` | `plugins/ndf/src/ndf/progress/plan/__init__.py` と `lane/__init__.py` を読んだ | `lane.record_answer` を使う。`record_release` はリクエストを閉じるので使えない（I1） |
| `_cmd_answer` | `progress.gate.answering.answer`（今の `ndf answer` の本体）・`ndf release-steps answer`（`domains/release/cli.py` の `cmd_answer`） | `grep -n "def answer" plugins/ndf/src/ndf/progress/gate/answering.py`・`grep -rn "def cmd_answer" plugins/ndf/src/ndf/domains/release` | どちらも使う。`release-steps` は `domains` なのでサブコマンドで呼ぶ |
| `record_decided` | `lane.sprint_row` | `lane/__init__.py` を読んだ | 使う |
| `_reset_denials` | `domains/relay/lane_question.py` の `subcommand.call` | 同ファイルを読んだ | `domains` なので使えない。`lane.launch._run`（自分のサブコマンドを打つ今の部品）を使う |
| `keeper_step` | `wait_decide.done` | 同ファイルを読んだ | `done` から呼ぶ形で足す |
| `RequestAnswer` | `plan.ReleaseAnswer`（まとめたリリースの回答の値） | `progress/plan/__init__.py` を読んだ | 使えない。バージョンとリリース記録の PR を持つ別の値である |
| `_cmd_decided` | `cli._read_question`（質問のファイルを読む） | `progress/plan/cli.py` を読んだ | 使う |
| `_cmd_keep` | `cli._cmd_run`（終わりの結果 JSON を作る） | 同上 | 同じ形で書く |

### 単体テストの観点

テストは `tests/progress/test_plan.py`・`test_plan_wait.py` に足す。

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `answer_request` | 実行中の作業を持つレーンの質問のリクエストに `request_answered` と `row_answered` が 1 件ずつ増える | 同じ回答の 2 回目は事象が増えない。実行中の作業が無いレーンでは `row_answered` が増えず、`row` が空の `request_answered` ができる | 異常系の表の `answer_request` の 3 行。どれも事象が増えない |
| `_cmd_answer` | 承認ゲートの質問で、`--drop` が `answering.answer` へ渡り、外した課題が記録される | `--result returned --by organizer` は承認ゲートの回答も証跡も書かない | `NDF_RELAY_PLAN` と `NDF_ORGANIZER_DIR` のそれぞれで断る。`--head` が無いと断り、今の値で埋めない。証跡が断られたら `request_answered` が無い |
| `record_decided` | `lane_decided` に質問・選んだ選択肢・理由が載る | — | レーンの作業が無ければ断る |
| `close_request` | `--level minor` が `request_closed` の中身に載る | `level` が無ければ中身に載らない | やめた `run_down` を断る |
| `_cmd_status` | `metrics.formats` が `lane.current_formats()` と同じ | — | — |
| `keeper_step`・`wait` | 見回りの結果の並び（`up`→`down`）を与えると、`down` の読みで警告を持って返り、`next` にフラグが付く | フラグのある `wait` は `down` のままでも返らない。`up` を 1 回見た後の `down` ではまた返る | 起動し直せる計画（`restarted`）では警告で返らない |

## 耐久ワークフローの判断

満たす決定: 決定 1・4・9・10・11、受け入れ条件 2・5・8（I1・I9・I10）

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `Deliver` | `progress/plan/run_decide.py` | 新設 | `@dataclass(frozen=True) Deliver(request: str, lane: str, row: str, close: bool = False)` | 回答を記録したリクエストを返送する手。`close` が真なら、受け取った記録を見て閉じる手 |
| `Release` | 同上 | 新設 | `@dataclass(frozen=True) Release(lane: str, row: str, sprint_id: str, restore: bool = False)` | PR をマージしたレーンの作業の触る場所を比較から外す手。`restore` が真なら、開き直された作業を比較へ戻す手。作業そのものは計画から外さない |
| `Order` | 同上 | 新設 | `@dataclass(frozen=True) Order(request: str)` | 重なりの知らせ 1 件に既定の順序を付ける手 |
| `Assemble` | 同上 | 新設 | `@dataclass(frozen=True) Assemble(batch: tuple[str, ...])` | まとめたリリースの組み立てを 1 つ進める手 |
| `Settle` | 同上 | 新設 | `@dataclass(frozen=True) Settle(ready: str)` | 回答を記録した `release_ready` の、マージの起動・結果の記録・片付けを 1 つ進める手 |
| `with_progress` | 同上 | 新設 | `(snap: dict[str, Any], deliveries: Sequence[Sequence[Any]], merged: Sequence[Sequence[str]], overlaps: Sequence[str], release: Mapping[str, Any]) -> dict[str, Any]` | スナップショットへ、この設計で足す 4 つの観測を載せる |
| `_deliveries` | 同上 | 新設 | `(state: RunState, snap: Snapshot, policy: Policy) -> list[Deliver]` | 返送する・閉じるリクエストの手（計画の並びの順） |
| `_after_deliver` | 同上 | 新設 | `(state: RunState, act: Deliver, value: dict[str, Any], policy: Policy) -> RunState` | 返送の結果を数える。上限で `delivery_failed` の知らせを `unreported` に置く |
| `_release_act` | 同上 | 新設 | `(snap: Snapshot) -> Optional[Act]` | スナップショットの `release` から、`Assemble` か `Settle` か、何もしないかを決める |
| `Snapshot` | 同上 | 変更 | 項目 `deliveries`・`merged`・`overlaps`・`release` を足す（既定は空） | この設計の前に記録されたスナップショットも読める |
| `RunState` | 同上 | 変更 | 項目 `delivered: tuple[tuple[str, int, int], ...] = ()`（リクエスト, 失敗の回数, 渡してからの観測の回数）を足す | 返送の回数と猶予を持つ |
| `Policy` | 同上 | 変更 | 項目 `deliver_attempts: int = 3`・`deliver_grace: float = inf` を足す | 返送の上限 |
| `_after_observe` | 同上 | 変更 | 今と同じ | 手の優先順位に、この設計の 5 つの手を足す |
| `decide` | 同上 | 変更 | 今と同じ | 5 つの手の結果を受ける分岐を足す |

- スナップショットの項目の形（耐久の記録へ書くので、JSON にできる値にする）
  - `deliveries`: （リクエスト, レーン, レーンの作業（特定できなければ空の文字列）, 渡した記録があるか, 受け取った記録があるか, `delivery_failed` が開いているか）の並び。回答（`request_answered`）か結果（`release_recorded`）があり、開いているレーンのリクエストだけを載せる
  - `merged`: （レーン, レーンの作業, スプリントの ID, 戻すか）の並び。外すのは、数えるマージの記録があり、外していない、実行中か終わったスプリント。戻すのは、外してあるのに数えるマージの記録が無い（工程が開き直された）スプリント。数えるマージの記録は `merged_rows` の事後条件で決める
  - `overlaps`: 開いている `touches_overlap` のリクエストのキーの並び（触る場所をファイル単位にして設計から決める変更 #4295 https://github.com/devbasex/ai-plugins/issues/4295 の実装が入るまで空）
  - `release`: `{"phase": <語>, "batch": [<リクエスト>...], "ready": <リクエストか null>}`。`phase` は `release_assemble.phase` の語

### 処理の手順

`_after_observe` の手の優先順位（上から順に最初に当たったものを返す）。

| 順 | 条件 | 手 |
| --- | --- | --- |
| 1 | 今の「終わり」と「完了」の判定（`_end_of`・`snap.complete`） | 今と同じ |
| 2 | 閉じられる止まりの知らせがある | `Withdraw`（今と同じ） |
| 3 | 書く知らせがある | `Report`（今と同じ。種類に `delivery_failed` を足す） |
| 4 | 計画が `running` か `paused` で、受け取った記録のあるリクエストか、レーンの作業が空で渡した記録のあるリクエストがある | `Deliver(close=True)` |
| 5 | 同じ状態で、渡した記録が無いか、猶予を過ぎたリクエストがあり、`delivery_failed` が開いていない | `Deliver` |
| 6 | 同じ状態で、`merged` がある | `Release` |
| 7 | 計画が `running` で、`overlaps` がある | `Order` |
| 8 | 計画が `running` か `paused` で、`release.phase` が `answered`・`settling` | `Settle` |
| 9 | 計画が `running` で、`release.phase` が `none`（対象がある）・`assembling` | `Assemble` |
| 10 | 起動の候補がある | `Launch`（今と同じ） |
| 11 | ほか | `Sleep`（今と同じ） |

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `_after_deliver` | 結果が `ok` | `delivered` の観測の回数を 0 から数え直す |
| `_after_deliver` | 結果が `ok` でない・失敗の回数が上限の手前 | 失敗を 1 回数える。次の観測で打ち直す |
| `_after_deliver` | 結果が `ok` でない・失敗の回数が上限に達した | `Report(kind=DELIVERY_FAILED)` を `unreported` に置く |
| `_deliveries` | 渡した記録があり、渡してからの観測の回数 × `policy.poll` が `deliver_grace` の手前 | 手を出さない（猶予の間） |
| `_deliveries` | 同じく猶予を過ぎ、受け取った記録が無い | 失敗を 1 回数え、`Deliver` を出す |
| `_deliveries` | 前の観測で開いていた `delivery_failed` が閉じた | 失敗の回数を 0 に戻し、`Deliver` を出す |
| `_release_act` | `phase` が `ready`（回答待ち）・`stuck`・`leftover` | 何もしない（I10） |

- 繰り返しの終わる条件: 1 回の観測で同じ手を 2 回出さない。`Deliver`・`Release`・`Order`・`Assemble`・`Settle` の結果を受けた後は、スナップショットから当のリクエストかレーンの作業を外して `_after_observe` へ戻る。今の `_after_withdraw` と同じ形である。`Assemble` と `Settle` は 1 回の観測に 1 回だけ出し、次は観測の後にする
- 猶予は、今の起動の期限（`_tick_waits`）と同じに観測の回数で数える。判断は時計を読まない
- 計画が完了になる条件（`snap.complete`）は今のまま、開いたリクエストが無いことを含む。返送待ちのリクエストと `release_ready` が開いている間は完了しない

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `Deliver`・`Release`・`Order`・`Assemble`・`Settle` | 今の手（`Launch`・`Report`・`Withdraw`） | `progress/plan/run_decide.py` を読んだ | 使えない。`Launch` はレーンの起動、`Report`・`Withdraw` は知らせの開閉だけを表す。`delivery_failed` の知らせは `Report` を使う |
| `with_progress` | `with_stalls`・`with_stall_requests`・`with_halts` | 同上 | 同じ形（`replace(Snapshot.of(snap), ...).as_dict()`）で書く |
| `_deliveries`・`_after_deliver` | `_tick_waits`・`_fail`・`_reopen_closed`（観測の回数で期限を数え、失敗を数え、閉じた知らせで回数を戻す） | 同上 | 数え方は同じ形にする。キーがリクエストなので、起動の `attempts`・`launched` とは別の項目（`delivered`）に持つ |
| `_release_act` | 無し（リリースを扱う手は今の判断に無い） | `grep -n "release" plugins/ndf/src/ndf/progress/plan/run_decide.py` は 0 件だった（2026-11-29） | 新しく書く |

### 単体テストの観点

テストは `tests/progress/test_plan_run.py` に足す。どれも `run_decide.decide` へ観測の結果を順に与え、返る手の並びを確かめる。

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `decide`（返送） | 回答を記録したリクエストに `Deliver`、受け取った記録の後に `Deliver(close=True)` が出る | 猶予の最後の観測では手が出ず、次の観測で出る | 返送を `deliver_attempts` 回失敗させると `Report(DELIVERY_FAILED)` が 1 回出る。閉じた後の観測で `Deliver` が出る |
| `decide`（解放・順序） | `merged` の行に `Release`（戻す行では `restore` が真）、`overlaps` に `Order` が出る | 止めた計画（`cancelled`）では出ない | — |
| `decide`（リリース） | 対象があれば `Assemble`、回答の記録があれば `Settle` が出る | `ready`・`stuck`・`leftover` の間は `Assemble` が出ない。結果を記録したリクエストが返送待ちで開いていても出ない | 回答の記録が無い `ready` で `Settle` が出ない |
| `Snapshot.of` | 足した 4 項目の無い辞書を読める | — | — |

## 耐久ワークフローの手

満たす決定: 決定 2・4・9・10・11、受け入れ条件 2・5・8（I1・I6・I9）

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `merged_rows` | `progress/plan/run.py` | 新設 | `(conn: Any, view: lane.PlanView, rows: dict[str, list[lane.LaneRow]]) -> list[tuple[str, str, str, bool]]` | スプリントのステートマシンを読み、触る場所を外す行と、比較へ戻す行を返す |
| `deliver` | 同上 | 新設 | `@durable.step (spec: dict[str, Any], request: str, lane_name: str, row: str, close: bool) -> dict[str, Any]` | `close` が偽なら、ラッパーへ渡すか起動し直して `answer_delivered` を書く。真なら、受け取った記録を確かめて閉じる |
| `release_touches` | 同上 | 新設 | `@durable.step (spec: dict[str, Any], lane_name: str, row: str, sprint_id: str, restore: bool) -> bool` | `restore` が偽なら `touches_released`、真なら `touches_restored` を書く（書けたら真） |
| `order` | 同上 | 新設 | `@durable.step (spec: dict[str, Any], request: str) -> dict[str, Any]` | `rules.default_order` の結果どおりに `lane_changed`（`rule` 付き）と `request_closed` を書く |
| `assemble` | 同上 | 新設 | `@durable.step (spec: dict[str, Any], batch: list[str]) -> dict[str, Any]` | `release_assemble.advance_assembly` を呼ぶ |
| `settle` | 同上 | 新設 | `@durable.step (spec: dict[str, Any], ready: str) -> dict[str, Any]` | `release_assemble.advance_settle` を呼ぶ |
| `snapshot_of` | 同上 | 変更 | `(view, rows, found=None, moved=None, spent=(), merged: Sequence[tuple[str, str, str, bool]] = (), release: Optional[Mapping[str, Any]] = None) -> dict[str, Any]` | `answered` から、回答か結果を記録した開いたリクエストを持つレーンの作業を外す。`with_progress` で 4 つの観測を載せる |
| `observe` | 同上 | 変更 | 今と同じ | 同じトランザクションで `merged_rows` と `release_assemble.phase` を読む |
| `_perform` | 同上 | 変更 | 今と同じ | 5 つの手を耐久ステップへ渡す |
| `policy` | 同上 | 変更 | 今と同じ | 上限 `parallel-run.deliver` を読む |
| `spec_of` | 同上 | 変更 | 今と同じ | `deliver_attempts`・`deliver_grace` を足す |
| `workflow_id` | 同上 | 変更 | 今と同じ | ID に並列の進行の番号（`LANES_REVISION`）を入れる |
| `advance` | 同上 | 変更 | 今と同じ | `durable.session` へ番号を渡す |
| `app_version` | `core/durable.py` | 変更 | `(run_key: str, revision: int = 0) -> str` | `revision` が 0 でなければ、アプリのバージョンの名前に入れる。0 は今と同じ名前 |
| `launch` | `core/durable.py` | 変更 | `(database_url: str, run_key: str, revision: int = 0) -> None` | `app_version` へ渡す |
| `session` | `core/durable.py` | 変更 | `(root: Path, run_key: str, database_url: str \| None = None, revision: int = 0) -> Iterator[SweepResult]` | `launch` へ渡す |

- `merged_rows`
  - 事後条件: 開発ループのレーンの作業は返さない（決定 9）。数えるマージの記録は、スプリントの直近の開き直し（事象 `reopened`。どの工程のものでもよい）より後の事象だけである。開き直しは過去の事象を消さないので、`store.read_events` で読んだ事象を番号で切る
  - 外す行（戻すかが偽）は、外していない（`view.released` に無い）作業で、数えるマージの記録が次のどちらかに当たるもの
    - 工程「Pull Request」の結果が `ok` で、`metrics.merge` が `deferred` でないスプリント
    - テンプレート `release` のステップ `release-merge` が成功したスプリント
  - 戻す行（戻すかが真）は、外してある実行中の作業で、数えるマージの記録が上のどちらにも当たらないもの
  - （未確認: 工程の結果の `metrics.merge` と `release-merge` の成功を、スプリントのステートマシンのどの事象の中身から読むか。定義は `skills/development-workflow/references/production-merge.md` と `core/production_merge.py` にある。実装の最初に、マージを先送りしたスプリントの記録で確かめる）
- `deliver`
  - 事前条件: リクエストに回答（`Request.answer`）か結果（`Request.release`）がある
  - 事後条件: `close` が偽で成功したら、`answer_delivered`（`via` は `screen` か `launch`）がある。リクエストの `delivered` が `screen`（前に画面へ渡して、受け取った記録が無い）なら、`ndf relay answer` を打たずに起動し直しで渡す。レーンの作業が空のリクエストは、起動し直しをせず、画面へ渡せなければ失敗を返す。`close` が真で、レーンの作業が空なら `answer_delivered` を確かめて閉じる。`close` が真で、レーンの作業に受け取った記録（`resumed_seq` ≥ 回答の番号）があれば、`request_closed`（書き込み元は耐久ワークフロー）がある
  - 副作用: `ndf relay answer` の起動、`ndf relay spawn --replace` の起動（今の `launch.replace`）、ステートマシンへの追記
- `order`
  - 副作用: ステートマシンへの追記。計画の検査（`lane.checked_write`）を通す

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `deliver` | `ndf relay answer` が `no_question` か `not_entered` | 質問が開いていない・ラッパーが動いていない・入力できなかった | サブコマンドの結果 | 既定値で続ける（回答の後の起動し直しへ進む。レーンの作業が空の回答は、失敗を返す） | 無し | — |
| `deliver` | 起動し直しも失敗 | ハブの上限・ラッパーの失敗 | `launch.replace` の結果 | 呼び出し元へ返す（`{"ok": False, "detail": ...}`） | 上限に達したら `delivery_failed` のリクエスト | 次の観測で打ち直す。`answer_delivered` は書かない |
| `deliver` | 渡せたが `answer_delivered` を書く前に落ちた | プロセスの中断 | 回復した耐久ステップが打ち直す | 再試行 | 無し | 2 回目の `ndf relay answer` は、入力済みの結果（`answer-result.json`）を読んで成功を返す。結果が残っていなければ `no_question` になり、起動し直しで渡す。起動し直しではレーンが同じ回答を 2 回受けうるが、`ndf lanes row resumed` は同じ番号で 1 回だけ記録される |
| `deliver` | 画面へ渡したのに、猶予の内に受け取った記録が無い | ラッパーが子を止められない・同じ会話を続けられない | 次の `Deliver` でリクエストの `delivered` が `screen` | 既定値で続ける（回答の後の起動し直しで渡し、`via` を `launch` にする） | 無し | `ndf relay spawn --replace` が元のラッパーを止めて起動する |
| `deliver`（`close`） | リクエストが既に閉じている・計画が動いていない | スナップショットが古い | 同じトランザクションで読み直す | 既定値で続ける（None を返す） | 無し | 判断は読み直す（今の `withdraw_report` と同じ） |
| `release_touches` | 同上 | 同上 | 同上 | 同上 | 無し | 同上 |
| `order` | `after` を足すと輪になる | 順序の鎖が既にある | `rules.default_order` が `cycle` を返す | 既定値で続ける（書かずに `{"left": True}`） | 知らせは開いたまま残る | 判断は同じ知らせに `Order` を出し直さない（`RunState.noticed` に入れる） |
| `order` | 計画の検査が断った | 足した `after` が別の決まりに当たる | `lane.checked_write` の `model.Refused` | 既定値で続ける（同上） | 同上 | 同上 |
| `assemble`・`settle` | `release_assemble` の中の失敗 | 「まとめたリリースの組み立て」の異常系の表 | — | — | — | — |

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `LANES_REVISION` | 定数 | `progress/plan/run.py` | `2`（この設計で手の並びを変えるので 1 つ上げる。今の実行は番号を持たない） |
| `NOTICE_FIELDS`・`NOTICE_REASONS` | 定数（変更） | `progress/plan/run.py` | `DELIVERY_FAILED: "delivery"`・「レーン {} へ回答を返送できない」を足す |

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| 前のバージョンの耐久ワークフローと新しいバージョンのもの | 同じ計画の耐久の記録 | 今の `durable.run_lock`（実行のキーごと）。番号が違うと別の ID とアプリのバージョンになり、前の実行を回復しない | 進みはステートマシンから読み直す。起動の回数などワークフローの中だけの値は 0 に戻る |
| 耐久ステップの回復 | ステートマシン | 各ステップは、書く前に同じトランザクションで状態を読み直す | `request_closed`・`answer_delivered` は、既にあれば書かない。`touches_released` は外していない場合だけ、`touches_restored` は外してある場合だけ書く |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `deliver` | `run.launch_lane`・`launch.replace`・`launch.continued` | `progress/plan/run.py` を読んだ | 起動し直しの部分は `launch.continued` と `launch.replace` を使う。最初の入力だけ `deliver.answer_line` に替える |
| `release_touches`・`order` | `run.write_report`・`withdraw_report`（状態を読み直してから書く形） | 同上 | 同じ形で書く |
| `merged_rows` | `run.last_moved`（スプリントの事象を読む） | 同上 | 同じ読み方（`store.read_events(conn, row.sprint_id)`）を使う |
| `assemble`・`settle` | `run.complete`（判断の本体を別のモジュールに置き、耐久ステップは呼ぶだけ） | 同上 | 同じ形で書く |

### 単体テストの観点

テストは `tests/progress/test_plan_run.py` に足す。`launch` と `ndf relay` の呼び出しは差し替える。

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `snapshot_of` | 回答を記録したレーンの作業が `answered` に無く、`deliveries` にある | 今あるコマンド `ndf lanes answered` だけで回答したレーンの作業は `answered` に残る。`delivery_failed` が開いていても `answered` に戻らない | — |
| `merged_rows` | マージの記録があるスプリントを返す | 先送り（`deferred`）だけなら返さず、`release-merge` の成功の後は返す。開発ループのレーンの作業は返さない。開き直しより前の `ok` と `release-merge` の成功は数えず、外してある実行中の作業は戻す行になる。開き直しの後のマージの記録で、また外す行になる | — |
| `deliver` | 質問が開いているラッパーには `ndf relay answer` が 1 回、そうでなければ起動し直しが 1 回出る | 開いた質問のあるラッパーを起動し直さない。`delivered` が `screen` のリクエストは、`ndf relay answer` を打たずに起動し直す | 異常系の表の `deliver` の行ごと |
| `order` | 後の側のレーンに `rule` 付きの `lane_changed` が書かれ、知らせが閉じる | 効くレーンが無い知らせは、理由付きで閉じるだけ | 輪になる組は何も書かない |
| `workflow_id`・`app_version` | 番号が ID とアプリのバージョンに入る | `revision=0` は今と同じ名前（`ndf plan` の実行が変わらない） | `durable.FORMAT` が今の値のまま |

## 返送

満たす決定: 決定 4・5、受け入れ条件 2（I1）

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `Delivery` | `progress/plan/deliver.py` | 新設 | `NamedTuple Delivery(request: str, lane: str, row: str, delivered: bool, resumed: bool, failed_open: bool)` | スナップショットの `deliveries` の 1 件 |
| `pending` | 同上 | 新設 | `(view: lane.PlanView, rows: Mapping[str, list[lane.LaneRow]]) -> list[Delivery]` | 返送の対象のリクエストを、計画の並びの順で返す純粋な関数 |
| `answer_line` | 同上 | 新設 | `(plan: str, request: lane.Request, row: lane.LaneRow, loop: Optional[str]) -> str` | 会話へ入力する 1 行を組み立てる純粋な関数 |
| `to_wrapper` | 同上 | 新設 | `(repo: str, plan: str, lane_name: str, tool_use_id: str, line: str, run: Optional[Any] = None) -> dict[str, Any]` | `ndf relay answer` を打ち、`{"ok": 真偽, "detail": 文}` を返す。`ok` が真なのは、ラッパーが回答の 1 行を会話へ入力した場合だけである。コマンドを待つ時間は `answer_seconds` より長くする |
| `record_delivered` | 同上 | 新設 | `(conn: Any, plan_id: str, request: str, via: str) -> bool \| None` | `answer_delivered` を書く |
| `close_delivered` | 同上 | 新設 | `(conn: Any, plan_id: str, request: str) -> bool \| None` | 受け取った記録を確かめ、`request_closed` を書く |

- `answer_line`
  - 事後条件: 1 行は、改行を含まず、次の 3 つをこの順に持つ
    1. リクエストのキーと回答（リリースの結果ではバージョンとリリース記録の PR、`returned` では理由）
    2. 最初に `ndf lanes row resumed <スプリントのステートマシンの ID>` を打つ指示
    3. 続け方（スプリントは `ndf progress next <ID>`、開発ループは `ndf loop get <レーン>`）
  - レーンの作業が空の回答では、1 だけを持つ（2 と 3 は書けない）
- `pending`
  - 事後条件: 受け取ったかどうかは、レーンの作業の `resumed_seq` が、その回答を載せた `row_answered` の番号以上かで決める。レーンの作業を特定できなかったリクエスト（回答の `row` が空）も、`row` を空にして載せる
- `to_wrapper`
  - 事前条件: リクエストの中身に `tool_use_id` がある（リリースのリクエストには無いので、呼ばずに起動し直しへ進む）
  - 副作用: 自分のサブコマンドの起動

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `to_wrapper` | サブコマンドが `no_question` で止まった | 質問が閉じた・別の質問が開いている・ラッパーが動いていない | 結果 JSON の `cause.kind` | 呼び出し元へ返す（`ok` は偽、`detail` に理由） | 無し | 呼び出し元（`run.deliver`）が起動し直しへ進む |
| `to_wrapper` | サブコマンドが `not_entered` で止まった | ラッパーが入力できなかった・上限までに結果が無い | 結果 JSON の `cause.kind` | 呼び出し元へ返す（同上） | 無し | 同上 |
| `to_wrapper` | サブコマンドが時間切れ・結果を読めない | ラッパーの見回りが止まっている | `subprocess` の例外・最後の行が JSON でない | 呼び出し元へ返す（同上） | 無し | 同上 |
| `record_delivered`・`close_delivered` | 計画が動いていない・リクエストが閉じている | スナップショットが古い | 同じトランザクションで読み直す | 既定値で続ける（None） | 無し | 判断が読み直す |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `answer_line` | `launch.resume_commands`・`launch.prompt`（回答の後の起動の入力） | `progress/lane/launch.py` の関数の一覧と `run.first_input` を読んだ | 続け方のコマンドは `launch.resume_commands` を使う。回答と `row resumed` の指示を足す部分だけ新しく書く |
| `to_wrapper` | `launch._relay`（`ndf relay` を打って結果を読む）・`launch.wrapper_name` | 同上 | 使う |
| `pending`・`Delivery` | `LaneRow.awaiting_next`（`answered_seq > resumed_seq`） | `progress/lane/types.py` を読んだ | 同じ比べ方を使う |
| `record_delivered`・`close_delivered` | `run.withdraw_report`（状態を読み直してから閉じる）・`plan.close_request` | `progress/plan/run.py`・`__init__.py` を読んだ | 閉じる部分は `plan.close_request`（書き込み元は耐久ワークフロー）を使う |

### 単体テストの観点

テストは `tests/progress/test_plan_deliver.py`（新設）に書く。

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `answer_line` | スプリントのレーンの作業で `ndf lanes row resumed` と `ndf progress next` を含む | 開発ループのレーンの作業では `ndf loop get <レーン>` になる。改行を含む理由は 1 行に畳む | — |
| `pending` | 回答を記録した開いたリクエストを返す | 閉じたリクエストと、回答の無いリクエストは返さない。レーンの作業が空の回答も、`row` を空にして返す | — |
| `to_wrapper` | `ok` の結果を真で返す | — | 異常系の表の 3 行 |
| `close_delivered` | 受け取った記録があれば閉じる。レーンの作業が空なら、渡した記録で閉じる | 受け取った記録が無ければ書かない | 閉じたリクエストでは None |

## 既定の順序

満たす決定: 決定 9・10、受け入れ条件 5（I6・I9）

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `default_order` | `progress/lane/rules.py` | 新設 | `(view: PlanView, lanes: Lanes, notice: Mapping[str, Any]) -> tuple[str, Optional[str], Optional[str]]` | 重なりの知らせの中身から、（結果の語, 後にするレーン, 足す `after`）を返す純粋な関数 |
| `_concurrent_pairs` | 同上 | 変更 | `(edges, lanes: Lanes, a: str, b: str, released: frozenset[tuple[str, str]] = frozenset()) -> list[str]` | 触る場所を外している（戻していない）レーンの作業（レーン, レーンの作業）を、同時に動き得る組から除く |
| `_touch_errors` | 同上 | 変更 | 今と同じ | `view.released` を `_concurrent_pairs` へ渡す |

### 処理の手順

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `default_order` | 知らせの `reorderable` が空 | `("base_sync", None, None)`。後にマージする側がベースブランチをマージして直す、と理由に書いて閉じる |
| `default_order` | `reorderable` があり、片方が実装のフェーズに入っている | 入っていない側を後にする。`after` は `<先のレーン>/<先の行>` |
| `default_order` | `reorderable` があり、両方が未着手 | レーンの名前の辞書順で後の側を後にする |
| `default_order` | 上で決めた `after` を足すと、順序のグラフ（`_order_graph`）で輪になる | `("cycle", None, None)`。知らせを開いたまま残す |
| `default_order` | 後にする側が `reorderable` に無い | 先と後を入れ替えて、上の 2 行をもう一度確かめる。入れ替えても足せなければ `base_sync` |

- 知らせの形（`reorderable`・`design_files`）は #4295 の実装に合わせる（設計書の「影響と危険」）。`default_order` は、知らせの中身のうち `lanes`（重なった 2 つのレーン）・`rows`・`reorderable` だけを読む
- 計算量の注意: 輪の確かめは今の `_reach`（到達できる節の探索）を 1 回使う

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `default_order` | `rules._order_graph`・`_reach`・`_after_errors` | `progress/lane/rules.py` を読んだ | 輪の確かめに `_order_graph` と `_reach` を使う |

### 単体テストの観点

テストは `tests/progress/test_lane.py` に足す。

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `default_order` | 処理の手順の表の行ごと | 両方が未着手で名前が辞書順に並ぶ組 | 輪になる組は `cycle` |
| `plan_errors`（I6） | 外したレーンの作業を持つレーンと同じ場所を触るレーンの追加が通る | 同じレーンの残りの行とは、今のとおり重なりで断る。`touches_released` が無いか、後に `touches_restored` があれば今と同じ | — |

## まとめたリリースの組み立て

満たす決定: 決定 11、受け入れ条件 8・12（I1・I10）

耐久ステップが長く止まると、レーンの起動と返送も止まる。そのため `assemble` と `settle` は、1 回の呼び出しで 1 つだけ進めて返る。組み立てのプランは切り離して起動し、進みは観測のたびに読む。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `assemblable` | `progress/plan/release_assemble.py` | 新設 | `(release: Mapping[str, Any]) -> Optional[str]` | リリースの設定（`branch_strategy.release`）が組み立ての対象でなければ、その理由を返す純粋な関数 |
| `targets` | 同上 | 新設 | `(view: lane.PlanView) -> list[str]` | 開いたリリースのリクエストのうち、結果の記録が無いもののキー。次の組み立ての開始の記録にだけ使う |
| `phase` | 同上 | 新設 | `(view: lane.PlanView) -> dict[str, Any]` | 計画の記録から、スナップショットの `release`（`phase`・`batch`・`ready`）を作る純粋な関数。`targets` を読むのは `none` のときだけで、ほかは開始の記録の `batch` を返す |
| `level_of` | 同上 | 新設 | `(view: lane.PlanView, batch: Sequence[str]) -> Optional[str]` | まとめたリクエストに対して、直前に指定された桁（無ければ None） |
| `recorded_head` | 同上 | 新設 | `(base: str, pushes: Sequence[tuple[str, str]]) -> str` | 組み立ての時点の HEAD と、プランのステップの（作ったコミット, その親）の並びから、計画が記録する HEAD を返す純粋な関数 |
| `next_assembly` | 同上 | 新設 | `(seen: Mapping[str, Any]) -> str` | 組み立ての次の 1 つ（`cleanup`・`start`・`wait`・`ready`・`stuck`）を返す純粋な関数 |
| `next_settle` | 同上 | 新設 | `(seen: Mapping[str, Any]) -> str` | 承認の後の次の 1 つ（`merge`・`wait`・`stuck`・`record`・`close`・`cleanup`・`done`）を返す純粋な関数 |
| `advance_assembly` | 同上 | 新設 | `(spec: Mapping[str, Any], batch: Sequence[str], ports: Ports = PORTS) -> dict[str, Any]` | `next_assembly` の結果を 1 つ行う |
| `advance_settle` | 同上 | 新設 | `(spec: Mapping[str, Any], ready: str, ports: Ports = PORTS) -> dict[str, Any]` | `next_settle` の結果を 1 つ行う |
| `cleanup` | 同上 | 新設 | `(record: Mapping[str, Any], ports: Ports) -> tuple[bool, str]` | 版上げの PR を閉じ、条件に当たるブランチを削除する。（片付いたか, 理由） |
| `release_holders` | `domains/release/record.py` | 新設 | `(hub: GitHub, number: int, production: str, formats: names_decide.NameFormats) -> tuple[str, tuple[int, ...], tuple[int, ...]]` | 本番へマージした版上げの PR から、（バージョン, 含めた PR, そのバージョンのリリース記録を持つ PR）を返す。`records --landed` が呼ぶ |

- `Ports` は、外への呼び出しをまとめた `NamedTuple` で、テストで差し替える。項目は次のとおりである
  - `strategy`: 設定を読む
  - `start_plan`: プランを切り離して起動する
  - `plan_result`: プランの結果を読む
  - `dispatch`: `cd.workflow` を起動する。`gh workflow run` は実行の ID を返さないので、実行は起動の前の最新の実行の ID（`latest_run`）より後のもので引く。起動の直前の時刻（手元の時計）を返す
  - `pull`: PR の状態と HEAD を読む
  - `close_pull`・`branch_head`
  - `delete_branch`: ブランチ名と期待するコミットを受け、`git push --force-with-lease=refs/heads/<ブランチ>:<コミット> <リモート> :refs/heads/<ブランチ>` で削除する。先頭が違えば `stale info` で断られる（2026-11-29 に一時リポジトリで確かめた）
  - `release_record`: 版上げの PR の番号を受け、リリースのバージョンとリリース記録の PR を返す。記録がそろっていなければ None
  - `latest_run`: `workflow_dispatch` で始まった `cd.workflow` の実行のうち、最新のものの ID を返す（無ければ 0）。この ID は、起動した実行を引くための基準として記録に残す
    - 組み立てでは、開始の記録（`release_assembly_started`）を書く前に読み、その記録の `after` に残す
    - マージでは、`cd.workflow` を起動する前に読み、起動の記録（`release_dispatched`）の `after` に残す
    - `cd_runs` には、結果を待っている起動の記録の `after` を渡す。マージの待ちに組み立ての `after` を使ってはならない。成功済みの組み立ての実行がマージの実行に数えられ、マージの実行が一覧に現れる前に「すべて終わった」と判定して `release_stuck` を開くためである
  - `cd_runs`: 実行の ID を受け、それより後に `workflow_dispatch` で始まった `cd.workflow` の実行の状態・結果・始まりと終わりの時刻を返す。手元の時計では絞らない（GitHub より進んでいると自分の実行が外れる）
  - `overdue`: 起動の記録の時刻を受け、実行が一覧に現れるのを待つ上限（`contracts/limits/parallel-run.release-listing`）を超えたかを返す。超えたら `release_waiting` を開き、世代は終わらせない
- `advance_assembly`
  - 事後条件: `start` では、開始の記録（`release_assembly_started`。無ければ書く）の世代のプランが起動している。`ready` では `release_ready` が開いている（中身は、世代の番号・開始の記録の並び・版上げの PR・承認資料と質問のファイルのパス・提示した HEAD・資料の SHA-256）。`stuck` では `release_stuck` が開いている（中身は、世代の番号・止まったステップ・理由・作った PR とブランチ・計画が記録した HEAD）
  - 副作用: 自分のサブコマンド（`ndf route`・`ndf plan`）の起動、GitHub の呼び出し、ステートマシンへの追記
- `advance_settle`
  - 事後条件: `merge` では `release_dispatched` がある。`record` では、`release_ready` の並びの各リクエストに `release_recorded` があり、各レーンの作業に回答が載っている。`close` では、出し終えた版上げを片付けた後に `release_ready` が閉じている（削除できないブランチは残し、リクエストは開かない）。`cleanup`（却下だけ）では、片付けを行った後に `release_ready` が閉じていて、削除できないブランチがあれば同じトランザクションで `release_leftover` が開いている。順は、承認では `record` → `close`、却下では `record` → `cleanup` である。`release_ready` が開いている間しか `Settle` が出ないので、片付けより先に閉じない
  - 副作用: 同上
- `recorded_head`
  - 事後条件: 並びを前から読み、親が直前の値と同じコミットだけで値を進める。親が違うコミットに当たったら、そこで止めて、それより後ろも読まない

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `advance_assembly` | プランのステップが止まった | `assemble` の失敗・CI の失敗・worker の失敗・読み手役の確認の不一致 | `ports.plan_result` の `status` が `ok` でない | 止める（`release_stuck` を開く） | `release_stuck` のリクエスト。中身に止まったステップと理由 | オーガナイザーが理由を直して閉じると、次の観測で組み立て直す |
| `advance_assembly` | 設定を読めない | `.ndf/project.json` が無い・形が違う | `ports.strategy` の例外 | 既定値で続ける（組み立ての対象でないとして何もしない） | `ndf lanes status` の `warnings` に 1 行 | 今の手順のままオーガナイザーが進める |
| `cleanup` | ブランチの先頭が記録の HEAD と違う | ほかの人がコミットを積んだ（読んだ後、削除の前に積まれた場合を含む） | `ports.branch_head` と記録の比較。比較の後の push は、`ports.delete_branch` の条件付きの削除が断る | 止める（削除しない） | 組み直しの前なら `release_stuck`、`rejected` の後なら `release_leftover`。中身にブランチ名・記録の HEAD・今の HEAD | オーガナイザーが、設計書の「まとめたリリース」の「残ったブランチの扱い」を行って閉じる |
| `cleanup` | PR がマージ済み | 承認のコメントで先にマージされた | `ports.pull` の状態 | 既定値で続ける（削除しない。片付いたとして返す） | 無し | — |
| `cleanup` | ブランチが既に無い | 手で削除した | `ports.branch_head` が None | 既定値で続ける（片付いたとして返す） | 無し | — |
| `advance_settle` | マージの起動か CD が失敗 | workflow の失敗・承認が古い | `ports.dispatch` の失敗。または、`ports.cd_runs` の実行がすべて終わったのに `ports.release_record` が None | 止める（`release_stuck` を開く。`release_ready` は開いたまま） | `release_stuck` のリクエスト（`ready` に `release_ready` のキー） | 閉じると起動の記録が無効になり、次の観測で `merge` から進め直す。マージ済みで記録がそろっていれば `record` へ進む |
| `advance_settle` | リリース記録か実行の一覧を読めない | GitHub の失敗・設定が読めない | `ports.release_record`・`ports.cd_runs` の例外 | 既定値で続ける（記録せずに待つ） | `ndf lanes status` の `warnings` に 1 行 | 次の観測で読み直す |
| `advance_settle` | 起動の後、`release_dispatched` を書く前に落ちた | プロセスの中断 | 次の呼び出しで記録が無い | 再試行（もう一度起動する） | 無し | `step=merge` は、マージ済みの PR には記録を補うだけで終わる |
| `advance_settle` | `record` の途中で落ちた | プロセスの中断 | 次の呼び出しが、`release_recorded` の無いリクエストだけを書く | 再試行 | 無し | 打ち直せる（リクエストごとに 1 回だけ書く） |

### 処理の手順

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `assemblable` | `cd.workflow` が無い・`approval.target` が `release_pr` でない・`approval.via` が `gate` でない・`merge.actor` が `ndf` でない・リリース方式が `release_branch`・`version_store.kind` が `none` | それぞれの理由を返す（組み立てない） |
| `phase` | 開いた `release_stuck` がある | `stuck` |
| `phase` | 開いた `release_leftover` がある | `leftover` |
| `phase` | 開いた `release_ready` があり、回答の記録が無い | `ready` |
| `phase` | 開いた `release_ready` があり、回答の記録がある | `answered`（記録が済んでいなければ）か `settling` |
| `phase` | 開始の記録があり、同じ世代の `release_ready` も `release_stuck` も、開いたものと閉じたもののどちらも無い | `assembling`（`batch` は開始の記録の並び） |
| `phase` | ほかで、`targets` が空でない | `none`（対象がある） |
| `next_assembly` | 前の版上げの PR かブランチの記録があり、片付いていない（結果が `released` と記録された版上げは数えない） | `cleanup` |
| `next_assembly` | この世代のプランを起動していない（開始の記録が無い場合を含む） | `start` |
| `next_assembly` | プランが流れている | `wait` |
| `next_assembly` | プランが `ok` で終わった | `ready` |
| `next_assembly` | プランが止まった | `stuck` |
| `next_settle` | 回答が `approved` で、有効な `release_dispatched` が無い | `merge` |
| `next_settle` | 起動の記録があり、リリース記録がそろわず、実行が残っているか一覧にまだ無い | `wait` |
| `next_settle` | 起動の記録があり、実行がすべて終わったのに、リリース記録がそろわない | `stuck`（`release_stuck` を開く） |
| `next_settle` | 次の両方に当たる。(1) 回答が `rejected` である、または版上げの PR がマージされてリリース記録がそろっている。(2) `release_recorded` の無いリクエストがある | `record` |
| `next_settle` | 全リクエストに `release_recorded` があり、`release_ready` が開いていて、回答が `approved` | `close`（出し終えた版上げを片付けてから `release_ready` を閉じる） |
| `next_settle` | 全リクエストに `release_recorded` があり、`release_ready` が開いていて、回答が `rejected` | `cleanup`（片付けの後に `release_ready` を閉じる。片付かなければ `release_leftover` も開く） |
| `next_settle` | `release_ready` が閉じている | `done` |

- `release_recorded` の値: `version` は `ports.release_record` のバージョン、`release` はその記録の PR（含めた PR のうち番号が最も小さいもの）、`store`・`delivery` は `ports.strategy` の設定から `plan.released_where` で決める。`batch` は `release_ready` の並びである
- `ports.release_record` は、自分のサブコマンド `ndf release-steps records --pr <版上げの PR> --landed` を打つ。`holders` が `included` のすべてになるまでと、版上げの PR が本番へ入っていない（停止理由の種類が `not_applicable`）間は None を返す。`strict` の squash で閉じた版上げの PR は、本番ブランチの直近のコミット（1 ページ）から、コミットメッセージの末尾の記録（trailer）がその PR を指すものを探して確かめる
- `release_dispatched` が有効なのは、その後に、同じ `release_ready` を指す `release_stuck` が閉じられていない間である
- 繰り返しの終わる条件: `advance_assembly` と `advance_settle` は、1 回の呼び出しで表の 1 行だけを行って返る。`wait` は何もせずに返る
- どの PR・ブランチ・HEAD を片付けるかは、直前の `release_ready`・`release_stuck` の中身から読む。組み立てのプランが提示の前に止まった場合は、プランの結果から `recorded_head` で求め、`release_stuck` の中身に書く。プランの結果は、各ステップの出力 `bump_pr`・`branch`・`head`・`parent` である
- 組み立てのプランのステップの並びは、設計書の「まとめたリリース」の 2 にある 9 つで、テンプレート `contracts/templates/lanes-release.json` が持つ。手引きに沿った書き足しのステップは、`ports.strategy` で読んだリリースの手順の設定に `stage: production` で `guide` を持つ手順が無ければ、テンプレートへ渡す値で省く

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `PHASES` | 定数 | `progress/plan/release_assemble.py` | `("none", "assembling", "ready", "answered", "settling", "stuck", "leftover")` |
| `TEMPLATE` | 定数 | 同上 | `"lanes-release"` |
| 組み立ての桁の既定 | 設定値 | CD の workflow（NDF は持たない） | `level_of` が None なら、起動の引数に桁を付けない |

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| 2 本のまとめたリリース | リリースブランチ・版上げの PR | `phase` が `none` のときだけ新しい組み立てを始める（I10）。`advance_assembly` は、開始の記録を書く前に同じトランザクションで `phase` を読み直す | プランの実行のキーは、計画の名前と世代の番号から決める。中断の後の打ち直しは、開始の記録の世代の実行を続ける。`release_stuck` を閉じた後と組み直しは、次の世代になる |
| 組み立てのプランと、ほかの人の push | リリースブランチ | 排他は取らない。`recorded_head` が親を確かめ、積まれたコミットを記録に入れない | 片付けは記録の HEAD と今の HEAD が同じときだけ削除する |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `advance_assembly` | プランの起動（`ndf route`・`ndf plan next`）・プランの結果の読み（`core/plan/runner.py` の `stored_result`） | `grep -nE "^def " plugins/ndf/src/ndf/core/plan/runner.py`・`grep -n "add_parser" plugins/ndf/src/ndf/core/plan/cli.py` | 起動は自分のサブコマンドで打ち、結果は `runner.stored_result` で読む |
| `advance_settle`（`cd.workflow` の起動） | `step=assemble`・`step=merge` で workflow を起動する関数 | `grep -rn "step=assemble\|step=merge\|workflow run" plugins/ndf/src/ndf --include=*.py` は 0 件だった（2026-11-29） | 既存の関数は無い。今の手順書はオーガナイザーが `gh workflow run` を打つ。`ports.dispatch` として新しく書く |
| `advance_settle`（結果の記録） | `plan.record_release`・`plan.released_where` | `progress/plan/__init__.py` を読んだ | `released_where` と回答の検査（`release_answer_errors`）は使う。`record_release` はリクエストを閉じるので使えない（I1） |
| `ports.release_record` | `record.released`・`record._record_holders`（版上げの PR から、バージョンと記録を持つ PR を引く） | `domains/release/record.py` を読んだ | 2 つとも使う。今は書き込みを止めるときの案内からしか呼べないので、`records --landed` で読めるようにする。`progress` は `domains` を import しないので、サブコマンドで呼ぶ |
| `assemblable` | `command.strategy`（設定を読む） | `progress/plan/cli.py` の `_read_delivered` を読んだ | 使う |
| `targets`・`phase`・`level_of` | `plan.release_counts`・`closed_requests`（リクエストからリリースの回答を読む） | `progress/plan/__init__.py` を読んだ | 使えない。どちらも閉じたリクエストの数え上げで、開いたリクエストの進みを返さない |
| `recorded_head`・`next_assembly`・`next_settle` | 無し | `grep -rn "recorded_head\|approved_head" plugins/ndf/src/ndf/progress/plan` は 0 件だった（2026-11-29） | 新しく書く |
| `cleanup` | 版上げの PR を閉じる・リリースブランチを削除する関数 | 上の `step=assemble` の検索と同じ（0 件）。今の手順書はオーガナイザーが手で行う | 新しく書く。GitHub と git の呼び出しは `Ports` に置く |

### 単体テストの観点

テストは `tests/progress/test_plan_release_assemble.py`（新設）に書く。git・GitHub・workflow・プランの呼び出しは `Ports` で差し替える。`records --landed` は `tests/domains/release/test_release_record.py` に足す。

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `assemblable` | 6 つの条件をすべて満たす設定は None | — | 条件を 1 つずつ外した 6 つの設定で理由が返る |
| `phase`・`targets` | 処理の手順の表の行ごと | 結果を記録して返送待ちの（開いた）リクエストは `targets` に入らない。開始の記録の後に届いたリクエストは `batch` に入らない | — |
| `recorded_head` | push のたびに値が進む | 並びが空なら組み立ての時点の値 | 親の違うコミットで止まり、それより後ろの値に進まない |
| `advance_assembly` | 開始の記録の後に `ok` のプランで `release_ready` が 1 件開く。並びは開始の記録のもの | `guide` を持つ手順が無い設定では、書き足しのステップを省く値を渡す。組み直しでは `cleanup` が `start` より先 | 異常系の表の `advance_assembly` と `cleanup` の行ごと |
| `advance_settle` | 承認で `merge` の起動が 1 回出て、記録がそろった後に `record`・`close` の順に進む。次の観測では起動し直さない | `rejected` では `record`・`cleanup` の順で、`cleanup` の後に `release_ready` が閉じている。`--level minor` の後の組み直しで桁が保たれる | 削除できないブランチで `release_leftover`。その後に組み直さない。実行が失敗で終わると `release_stuck` で、閉じた後にもう一度だけ起動する |

## 見守りプロセス

満たす決定: 決定 2・13・14、受け入れ条件 6（I7・I8）

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `Seen` | `progress/plan/keep_decide.py` | 新設 | `@dataclass(frozen=True) Seen(child: str, outcome: Optional[str], error: Optional[str], installed: Optional[str], formats: Optional[str], uptime: float = 0.0)` | 見回り 1 回の観測。`uptime` は子が起動してからの秒。`child` は `none`・`running`・`exited`。`formats` は `probe` の結果（打たなかった見回りでは None） |
| `State` | 同上 | 新設 | `@dataclass(frozen=True) State(own: str, failures: int = 0, last_error: Optional[str] = None, told_format: bool = False, checked: Optional[str] = None)` | 判断の状態。`checked` は形の番号を判定できた導入済みのバージョン |
| `needs_probe` | 同上 | 新設 | `(state: State, installed: Optional[str]) -> bool` | 導入済みのバージョンが自分とも `checked` とも違うときだけ真を返す純粋な関数 |
| `Step` | 同上 | 新設 | `NamedTuple Step(kind: str, seconds: float = 0.0, reason: str = "")` | 次の手。`kind` は `start`・`watch`・`wait`・`migrate`・`tell_format`・`give_up`・`finish` |
| `Policy` | 同上 | 新設 | `@dataclass(frozen=True) Policy(seconds: float, max_seconds: float, attempts: int, stable_seconds: float)` | 起動し直しの間隔と上限と、失敗の回数を戻すまでに子が動き続ける秒 |
| `decide` | 同上 | 新設 | `(policy: Policy, state: State, seen: Seen) -> tuple[Step, State]` | 次の手を返す純粋な関数 |
| `restartable` | 同上 | 新設 | `(counted: Sequence[str], gave_up: bool) -> bool` | サブコマンドが見守りプロセスを起動し直してよい計画か |
| `run` | `progress/plan/keep.py` | 新設 | `(where: run.Where, plan: str, ports: Ports = PORTS, lock_fd: Optional[int] = None) -> dict[str, Any]` | 排他を取り、計画が終わるまで `decide` の手を行う |
| `hold` | 同上 | 新設 | `(record: Path, fd: Optional[int] = None) -> Optional[IO[str]]` | 計画ごとの見守りプロセスの排他を取る。取れなければ None。`fd` が `keep.lock` を指すディスクリプタ（`fstat` の inode が同じ）なら、開き直さずにそれを使い、子へ継承しない設定に戻す |
| `alive` | 同上 | 新設 | `(record: Path) -> bool` | 見守りプロセスが動いているか（排他が取られているか）を、待たずに確かめる |
| `detach` | 同上 | 新設 | `(plan: str, cwd: Path, env: Mapping[str, str]) -> int` | `ndf lanes keep <計画>` を切り離して起動し、pid を返す |
| `ensure` | 同上 | 新設 | `(where: run.Where, plan: str, view: lane.PlanView, environ: Mapping[str, str]) -> tuple[str, Optional[str]]` | 見守りプロセスが居なければ起動し直すか、警告の文を返す。（状態の語, 警告） |
| `save_start` | 同上 | 新設 | `(record: Path, cwd: Path, environ: Mapping[str, str]) -> None` | 作業場所・残す変数の値・数えた秘密の変数の名前を `start.json` に書く |
| `read_start` | 同上 | 新設 | `(record: Path) -> Optional[dict[str, Any]]` | `start.json` を読む。無い・読めなければ None |
| `counted_secrets` | 同上 | 新設 | `(environ: Mapping[str, str]) -> list[str]` | `start` の環境で、選ばれている提供元と認証の方式が使う秘密の変数の名前を返す純粋な関数 |
| `restart_env` | 同上 | 新設 | `(caller: Mapping[str, str], saved: Mapping[str, Any]) -> dict[str, str]` | 起動し直しの環境変数を作る純粋な関数 |
| `probe` | 同上 | 新設 | `(entry: Path, plan: str, cwd: Path, run: Optional[Any] = None) -> Optional[str]` | 導入済みのバージョンの `ndf lanes status <計画>` を打ち、結果の `metrics.formats` を自分の `lane.current_formats()` と比べる。返りは `same`・`different`・`missing`（結果に項目が無い）。打てない・結果を読めないなら None |
| `METERED_CHECKED`・`SECRET_ENV`・`AWS_KEY_ENV`・`AUTH_ENV`・`API_KEY_WITH` | `domains/relay/account_registry.py` | 変更 | `tuple[str, ...]`（今と同じ型のモジュールの定数） | 従量の接続で比べる変数・そのうちの秘密の変数・AWS の鍵・認証の値の組・API キーの設定が併用できる変数。文字列リテラルの並びをやめ、`env.json` の列から得る（「内部のデータと定数」の表） |

- `run`
  - 事前条件: 計画が始まっている（`plan_started` がある）
  - 事後条件: 終わるのは、子が計画の終わりの語（`completed`・`stopped`・`paused`・`cancel_failed`）で終わったときと、起動し直しをやめたときである。`migrate` では、子を止めた後に、排他のファイルディスクリプタを継承できるようにし（`os.set_inheritable`）、導入済みのバージョンの `ndf lanes keep <計画> --lock-fd <番号>` へ自分を置き換える（`os.execv`）
  - 副作用: 子のプロセス（`ndf lanes run <計画>`）の起動と停止、`run.log` への追記、`run_down` のリクエストの追記
- `save_start`
  - 事後条件: `start.json` は権限 0600 で、`{"cwd": <パス>, "env": {<残す変数>: <値>}, "counted": [<秘密の変数の名前>]}` を持つ。値を持つのは残す変数だけである
  - 副作用: ファイルの書き込み（一時ファイルを 0600 で作ってから置き換える）
- `restart_env`
  - 事後条件: 設計書の「見守りプロセス」の 3 つの手順（中継とセッションの変数を取り除く → アカウントと認証と接続先の変数を取り除く → `start` で残した値を入れる）の結果である
- `ensure`
  - 事後条件: 返す状態の語は `up`（動いている）・`restarted`（起動し直した）・`down`（起動し直せない計画で居ない）・`idle`（計画が動いていない）。警告を返すのは `down` だけである
  - 副作用: `detach`

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `run` | 2 本目の見守りプロセス | 既に動いている | `hold` が None | 止める（何もせずに終わる） | 結果 JSON（`ok`）に動いている pid。終了コード 0 | 何も書かない |
| `run` | 子が異常に終わった | 例外・強制終了 | 子の終了コードと、`run.log` の最後の結果 JSON | 再試行（間隔を置いて起動し直す） | `run.log` に子の出力 | 同じ失敗が `attempts` 回続いたら `give_up` |
| `run` | 起動し直しをやめた | 同じ失敗が上限の回数続いた・今のバージョンの保存先が消えた | `decide` の `give_up` | 止める | `run_down` のリクエスト（`gave_up: true`・最後の終了コード・`run.log` のパス）。終了コード 1 | `ndf lanes start` の打ち直しで再開する |
| `run` | 導入済みのバージョンの形の番号が違う | メジャーバージョンの更新 | `probe` が `different` | 既定値で続ける（今のバージョンで続ける） | `run_down` のリクエスト（`gave_up: false`）を 1 回だけ | 閉じた後も開き直さない（`run_down` の事象を読んで `told_format` を復元する）。同じ導入済みのバージョンには `probe` を打ち直さない |
| `probe` | 結果を読めない | 導入の途中・サブコマンドの失敗 | 終了コード・JSON の形 | 既定値で続ける（None。移らず、`checked` を変えない） | 無し | 次の見回りで打ち直す |
| `ensure` | 起動し直せない計画 | `start.json` の `counted` が空でない・やめた `run_down` が開いている | `restartable` | 呼び出し元へ返す（`down` と警告） | サブコマンドの結果の `warnings` に「利用者の環境で `ndf lanes start <計画のファイル>` を打ち直す」 | 利用者が `start` を打ち直す |
| `ensure` | `start.json` が無い・読めない | この設計の前に始めた計画・ファイルの破損 | `read_start` が None | 呼び出し元へ返す（`down` と警告） | 同上 | 同上 |
| `save_start` | 書けない | 保存先の権限 | `OSError` | 止める | `ndf lanes start` が `stopped`（`precondition`） | 見守りプロセスを起動しない。直して打ち直す |

### 処理の手順

`decide` は上から順に最初に当たった行で決まる。

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `decide` | 子が `none` | `start` |
| `decide` | 子が `exited` で、`outcome` が計画の終わりの語 | `finish` |
| `decide` | 子が `exited` で、失敗の回数 + 1 が `attempts` に達した | `give_up` |
| `decide` | 子が `exited` | `wait`（秒は `min(seconds × 2^失敗の回数, max_seconds)`）。失敗を 1 回数える |
| `decide` | 子が `running`・導入済みのバージョンが自分と違う・`formats` が `same` | `migrate` |
| `decide` | 子が `running`・導入済みのバージョンが自分と違う・`formats` が `different`・`told_format` が偽 | `tell_format`（`told_format` を真にし、`checked` に導入済みのバージョンを置く） |
| `decide` | 子が `running`・`formats` が `different`（知らせ済み）か `missing` | `watch`。`checked` に導入済みのバージョンを置く |
| `decide` | ほか（`formats` が None を含む） | `watch`。`uptime` が `stable_seconds` 以上なら、失敗の回数を 0 に戻す。それより前には戻さない |
| `counted_secrets` | 環境に値が真の提供元の選択が無い（値を解けない選択だけの環境を含む。fallback の中の選択は見ない） | `ANTHROPIC_API_KEY`・`CLAUDE_CODE_OAUTH_TOKEN` のうち、空でない値で環境にあるもの |
| `counted_secrets` | 環境か読める `NDF_SUPERVISE_CLAUDE_FALLBACK` が AWS を使う提供元を選ぶ | `AWS_BEARER_TOKEN_BEDROCK`・AWS の鍵・`ANTHROPIC_AWS_API_KEY` のうち、空でない値で環境にあるもの |
| `counted_secrets` | 環境か読める `NDF_SUPERVISE_CLAUDE_FALLBACK` が Foundry を選ぶ | `ANTHROPIC_FOUNDRY_API_KEY`・`ANTHROPIC_FOUNDRY_AUTH_TOKEN` のうち、空でない値で環境にあるもの |
| `counted_secrets` | 提供元によらない | `ANTHROPIC_AUTH_TOKEN`・`ANTHROPIC_CUSTOM_HEADERS` のうち、空でない値で環境にあるもの |
| `counted_secrets` | `NDF_SUPERVISE_CLAUDE_FALLBACK` が空でなく、`KEY=VALUE` の並びとして読めないか、`env.json` の秘密でない行に無い `KEY` を持つか、URL に userinfo かクエリがある値を持つ | `NDF_SUPERVISE_CLAUDE_FALLBACK` を数える。どれでもなければ数えず、`save_start` が値を残す |
| `counted_secrets` | 残す変数の値の URL に userinfo かクエリがある | その変数を数える。`save_start` は値を残さない |

- `run` の繰り返しの終わる条件: `finish` か `give_up`。`migrate` は、プロセスを置き換えるので戻らない
- 見回りの間隔は、今の読み直しの間隔（`parallel-run.poll`）を使う
- `run` は、見回りで `needs_probe` が真のときだけ `probe` を打つ。並列の進行の番号（`LANES_REVISION`）は移れるかの判定に使わない

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `parallel-run.keep` | 設定値 | `contracts/limits/parallel-run.keep.json` | `seconds: 5`・`max_seconds: 300`・`attempts: 5`・`stable_seconds: 600`（間隔は 5・10・20・40 秒と広がり、5 回目でやめる。`stable_seconds` は見回りの間隔 `parallel-run.poll` より十分に長くする） |
| `START_FILE`・`KEEP_LOCK` | 定数 | `progress/plan/keep.py` | `"start.json"`・`"keep.lock"`（計画の記録の保存先 `run.record_dir` の中。`contracts/domains/ndf-files.json` の `parallel` の行に足す） |
| 残す変数・数える秘密の変数・取り除く変数の一覧 | 設定値 | `contracts/domains/env.json` の列 `keeper`（決定 14。値は下の表） | 設計書の「見守りプロセス」の一覧と表のとおり |
| `METERED_CHECKED`・`SECRET_ENV`・`AWS_KEY_ENV`・`AUTH_ENV`・`API_KEY_WITH`（変更） | 定数 | `domains/relay/account_registry.py` | 文字列リテラルの並びをやめ、`env.json` の列 `keeper`・`secret`・`provider` から得る（下の表）。名前と、含む変数の集合は今と同じ |

列 `keeper` は、文字列の任意の列である。値は次の 10 個で、1 つの行は 1 つの値だけを持つ。`account_registry.py` の今の組（`_AUTH_ENV`・`_AWS_ENV`・`_GOOGLE_ENV`・`_FOUNDRY_ENV`・`_ENDPOINT_ENV`・`_HEADER_ENV`）を、組の名前の値として移す。秘密かどうかは、今の列 `secret` で持つ。

| 列 `keeper` の値 | 当たる変数 | `env.json` の行 | 見守りプロセスの扱い |
| --- | --- | --- | --- |
| `keep` | `CLAUDE_CONFIG_DIR`・`NDF_SHARED_CONFIG_DIR`・`CODEX_HOME`・`NDF_STATE_HOME`・`XDG_STATE_HOME`・`XDG_CONFIG_HOME`・`GH_CONFIG_DIR`・`NDF_CLAUDE_ACCOUNT`・`CLAUDE_CODE_PLUGIN_CACHE_DIR`・`ANTHROPIC_MODEL` | `XDG_CONFIG_HOME`・`GH_CONFIG_DIR`・`ANTHROPIC_MODEL` の 3 行を足す。ほかの 7 行は今ある | 取り除き、`start` で残した値を入れる |
| `drop` | `NDF_CLAUDE_API_KEY_NAME`・`NDF_CLAUDE_API_KEY_GENERATION`・`NDF_CLAUDE_KEY_ACCOUNT`・`NDF_SUPERVISE_CLAUDE_FALLBACK` | 今ある | 取り除く。`NDF_SUPERVISE_CLAUDE_FALLBACK` は、秘密を含まない値に限り `start` の値を残す（処理の手順の最後の行） |
| `auth` | 秘密: `ANTHROPIC_API_KEY`・`CLAUDE_CODE_OAUTH_TOKEN`。秘密でない: `ANTHROPIC_PROFILE`・`ANTHROPIC_FEDERATION_RULE_ID`・`ANTHROPIC_ORGANIZATION_ID` | 今ある | 秘密の変数は、提供元を選んでいないときに数える |
| `auth-any` | `ANTHROPIC_AUTH_TOKEN`（秘密） | 今ある | 提供元によらず数える |
| `aws` | 秘密: `AWS_BEARER_TOKEN_BEDROCK`・`ANTHROPIC_AWS_API_KEY`。秘密でない: `AWS_PROFILE`・`AWS_CONFIG_FILE`・`AWS_SHARED_CREDENTIALS_FILE`・`ANTHROPIC_AWS_WORKSPACE_ID`・`CLAUDE_CODE_SKIP_BEDROCK_AUTH`・`CLAUDE_CODE_SKIP_MANTLE_AUTH`・`CLAUDE_CODE_SKIP_ANTHROPIC_AWS_AUTH` | 9 行を足す | 秘密の変数は、AWS を使う提供元を選んでいるときに数える |
| `aws-key` | `AWS_ACCESS_KEY_ID`・`AWS_SECRET_ACCESS_KEY`・`AWS_SESSION_TOKEN`（秘密） | 3 行を足す | AWS を使う提供元を選んでいるときに数える。取り除くのは、`start` の環境か呼び出し元の環境（それぞれの読める `NDF_SUPERVISE_CLAUDE_FALLBACK` を含む）が AWS を使う提供元を選んでいるときだけ |
| `google` | `GOOGLE_APPLICATION_CREDENTIALS`・`ANTHROPIC_VERTEX_PROJECT_ID`・`ANTHROPIC_GOOGLE_CLOUD_PROJECT`・`ANTHROPIC_GOOGLE_CLOUD_WORKSPACE_ID`・`CLAUDE_CODE_SKIP_VERTEX_AUTH`・`CLAUDE_CODE_SKIP_ANTHROPIC_GOOGLE_CLOUD_AUTH`（秘密でない） | 6 行を足す | 数える変数は無い |
| `foundry` | 秘密: `ANTHROPIC_FOUNDRY_API_KEY`・`ANTHROPIC_FOUNDRY_AUTH_TOKEN`。秘密でない: `ANTHROPIC_FOUNDRY_RESOURCE`・`CLAUDE_CODE_SKIP_FOUNDRY_AUTH` | 4 行を足す | 秘密の変数は、Foundry を選んでいるときに数える |
| `endpoint` | `ANTHROPIC_BASE_URL`・`ANTHROPIC_BEDROCK_BASE_URL`・`ANTHROPIC_BEDROCK_MANTLE_BASE_URL`・`ANTHROPIC_AWS_BASE_URL`・`ANTHROPIC_VERTEX_BASE_URL`・`ANTHROPIC_GOOGLE_CLOUD_BASE_URL`・`ANTHROPIC_FOUNDRY_BASE_URL`・`AWS_REGION`・`AWS_DEFAULT_REGION`・`CLOUD_ML_REGION`・`ANTHROPIC_GOOGLE_CLOUD_LOCATION`（秘密でない） | 11 行を足す | 数える変数は無い |
| `header` | `ANTHROPIC_CUSTOM_HEADERS`（秘密） | 1 行を足す | 提供元によらず数える |

- `auth` から `header` までの 8 つの値の行と、今の列 `provider` が真の行が、従量の接続で比べる変数である。この組の定義は `contracts/provider_flag.py`（`metered_checked`）の 1 か所に置き、`account_registry.METERED_CHECKED` も見守りプロセスもそれを参照する。見守りプロセスは、この変数を取り除き、秘密でないものは `start` で残した値を入れる（設計書の「見守りプロセス」の手順 2・3 と「残す変数」）
- 足す 37 行は、34 個の変数と、`keep` の 3 個である。34 個は、今の `account_registry.py` の組にあって `env.json` に行が無い変数（上の表の `aws`・`aws-key`・`google`・`foundry`・`endpoint`・`header`）である。34 個の `area` は `accounts`、`set_by` は `user` にする。`XDG_CONFIG_HOME` は今の `XDG_STATE_HOME` の行と同じ `identity`・`user`、`GH_CONFIG_DIR` は今の `GH_TOKEN` の行と同じ `ci`・`user` にする。`ANTHROPIC_MODEL` は `accounts`・`user` にし、AWS のアカウント ID を含む ARN を指定できるので `tmux_arg: false` を付ける。列 `child` は付けない。中継が起動する子への渡し方は、今のとおり `session_env.py` が `METERED_CHECKED` で決める
- `keep.py` は、変数の名前を文字列リテラルで持たない。`counted_secrets` と `restart_env` は、列 `keeper`・`secret`・`provider`・`child` の値で行を引く。処理の手順の表の変数の名前は、列の値に当たる行を示したものである

`account_registry.py` の定数は、次のように得る。行は `contracts.facts` で読み、並びは表の並びになる。

| 定数 | 得かた | 今の定義 |
| --- | --- | --- |
| `METERED_CHECKED` | `PROVIDER_ENV`（今と同じ。列 `provider` が真の行）に、列 `keeper` が `auth`・`auth-any`・`aws`・`aws-key`・`google`・`foundry`・`endpoint`・`header` の行を続ける | `PROVIDER_ENV` に `_CHECKED_GROUPS` の 6 つの組を続けた 46 個 |
| `SECRET_ENV` | 上の 8 つの値の行のうち、列 `secret` が真のもの | `_CHECKED_GROUPS` の各組の秘密の側の 11 個 |
| `AWS_KEY_ENV` | 列 `keeper` が `aws-key` の行 | 文字列リテラルの 3 個 |
| `AUTH_ENV` | 列 `keeper` が `auth`・`auth-any` の行 | `_AUTH_ENV` の 6 個 |
| `API_KEY_WITH` | `ANTHROPIC_API_KEY` に、列 `keeper` が `endpoint` の行を続ける | `ANTHROPIC_API_KEY` と `_ENDPOINT_ENV` の秘密でない側の 11 個 |

- `AUTH_ENV` と `API_KEY_WITH` は、3 つの定数と同じ組の定義（`_AUTH_ENV`・`_ENDPOINT_ENV`）から作られている。組の定義を `env.json` へ移すので、この 2 つも同じ行から得る
- 定数を使う側（`account_metered.py`・`session_env.py`・`account_choice.py`・`key_helper.py` の `GATED_ENV`）は変えない。定数の名前と、含む変数の集合は今と同じである
- 並びは今と変わる。今の `env.json` は `ANTHROPIC_API_KEY`・`CLAUDE_CODE_OAUTH_TOKEN`・`ANTHROPIC_AUTH_TOKEN` の順で、今の定数は `ANTHROPIC_AUTH_TOKEN` が先である。並びに意味を持つ読み手は無い。従量の接続の識別（`account_choice._metered_pin`）は、`json.dumps(..., sort_keys=True)` でキーを並べ直す。ほかの読み手は、含むかどうかの判定と、辞書の内包表記に使う

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| 2 本の見守りプロセス（`start` と、サブコマンドの `ensure` が同時に起動した場合を含む） | 計画ごとの `keep.lock` | 待たない `flock`（`locks.try_flock`）。取れなかった側は何もせずに終わる（I7） | プロセスが落ちれば排他は外れる。`alive` は同じ排他を試して、取れたらすぐ放す |
| 見守りプロセスの移行と、子の耐久ステップ | 耐久の記録 | 子へ SIGTERM を送り、終わるのを待ってから置き換える。待つ上限は今の `relay.stop-wait` と同じ形で `parallel-run.keep` の `seconds` を使い、過ぎたら SIGKILL | 耐久の記録は最後に終えたステップから続く。起動の耐久ステップは、済んだ起動を打ち直さない（今と同じ） |
| 2 本の耐久ワークフロー | 実行のキーの排他（`durable.run_lock`） | 今と同じ | 見守りプロセスの外で打った `ndf lanes run` は、排他を待つ |

### ログと記録の出力

| 関数 | 出すもの | レベルまたは書き先 | 出さないもの |
| --- | --- | --- | --- |
| `run` | 子の起動・終わり方・起動し直しの間隔・移行 | `run.log`（今の `RUN_LOG`）へ 1 行ずつ | 環境変数の値 |
| `save_start` | 残した変数の名前と、数えた秘密の変数の名前 | `start.json`（0600） | 秘密の変数の値・残す対象でない変数 |
| `ensure` | 起動し直したこと | 結果 JSON の `metrics.keep_pid` | — |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `detach` | `run.detach`（`ndf lanes run` を切り離して起動する） | `progress/plan/run.py` を読んだ | 同じ形で `keep` を起動する。`run.detach` は呼ぶ所が無くなるので削除する |
| `hold`・`alive` | `locks.try_flock` | `grep -rn "try_flock" plugins/ndf/src/ndf --include=*.py -l`（`core/durable_locks.py`・`progress/lane/machine.py`） | 使う |
| `run`（導入済みのバージョン） | `launch.installed_entry`・`identity.version_of` | `progress/lane/launch.py` を読んだ | 使う |
| `probe` | `lane.format_check`・`lane.current_formats` | `grep -rn "format_check" plugins/ndf/src/ndf/progress` | 比べる規則（`FORMAT_KEYS` の 3 つ）は使う。導入済みのバージョンの値を読む部品は無いので、`ndf lanes status` の `metrics.formats` を読む（決定 13） |
| `restart_env`・`counted_secrets` | `domains/relay/session_env.py`・`account_registry.METERED_CHECKED`・`SECRET_ENV` | `grep -n "METERED_CHECKED\|^SECRET_ENV\|^AWS_KEY_ENV" plugins/ndf/src/ndf/domains/relay/*.py` | `domains` なので import できない。一覧は `env.json` の列 `keeper` に置き、`keep.py` も `account_registry.py` も `contracts.facts` で読む（決定 14） |
| `METERED_CHECKED`・`SECRET_ENV`・`AWS_KEY_ENV`（`env.json` から得る） | `contracts.facts.ids`・`facts.rows`（今の `PROVIDER_ENV = facts.ids("env", provider=True)` と同じ読み方） | `grep -n "facts\." plugins/ndf/src/ndf/domains/relay/account_registry.py` | 使う。新しい読み手は作らない |
| `Seen`・`State`・`Step`・`Policy`・`decide`・`restartable` | `run_decide.decide`・`domains/relay/switch_decide.py` の `Spin`・`Streak`（起動から間もない終わりが続いたら止める判断） | `progress/plan/run_decide.py`・`switch_decide.py` を読んだ | 使えない。`run_decide` はレーンの起動の判断、`switch_decide` は `domains` である。純粋な関数と状態の値を分ける形は同じにする |
| `ensure` | `cli._detach_run`（`start` の後処理で切り離して起動する） | `progress/plan/cli.py` を読んだ | 起動は `keep.detach` にまとめ、`start` の後処理と `ensure` の両方が使う |
| `save_start`・`read_start` | `run.record_dir`（計画の記録の保存先） | `progress/plan/run.py` を読んだ | 保存先は使う |
| `run`（子の結果） | `launch._last_json`（出力の最後の JSON の行を読む） | `progress/lane/launch.py` の関数の一覧 | 使う（名前を `last_json` にして公開する） |

### 単体テストの観点

テストは `tests/progress/test_plan_keep.py`（新設）に書く。子のプロセスは起動せず、時間を待たない。

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `decide`・`needs_probe` | 処理の手順の表の行ごと | 間隔が `max_seconds` で止まる。`attempts` 回目の失敗で `give_up`。`uptime` が `stable_seconds` の手前（見回りの間隔より長くても）では失敗の回数が戻らず、以上で戻る | `formats` が None では移らず、知らせもせず、次も `needs_probe` が真。`different` と `missing` の後は、同じ導入済みのバージョンで `needs_probe` が偽、別のバージョンで真。`told_format` が真なら 2 回目を知らせない |
| `counted_secrets` | 設計書の表の 4 行 | 提供元の選択が無く AWS か Foundry の鍵だけがある環境は空。`CLAUDE_CODE_USE_BEDROCK` と `ANTHROPIC_AUTH_TOKEN` がある環境は数える | 読めない値・表に無い名前を持つ値・URL に userinfo かクエリがある `NDF_SUPERVISE_CLAUDE_FALLBACK` と、URL に userinfo かクエリがある接続先は数える。値が空の秘密の変数は数えない。提供元の選択の値を解けない環境は、その提供元の鍵と `ANTHROPIC_API_KEY`・`CLAUDE_CODE_OAUTH_TOKEN` の両方を数える |
| `save_start` | 残す変数の値と、数えた名前だけがある | 秘密を含まない `NDF_SUPERVISE_CLAUDE_FALLBACK` は値を残す | `GH_TOKEN`・`GITHUB_TOKEN` の値が無い。権限が 0600 |
| `restart_env` | `start` で設定されていた値になる（`CLAUDE_CODE_PLUGIN_CACHE_DIR` を含む） | `start` で未設定の変数は、呼び出し元にあっても無い。どちらの環境も提供元を選んでいなければ AWS の鍵は残る | 呼び出し元だけにある `NDF_SUPERVISE_CLAUDE_FALLBACK`・`NDF_CLAUDE_ACCOUNT`・`ANTHROPIC_API_KEY`・`ANTHROPIC_MODEL` が無い |
| `ensure` | 居なければ `start.json` の作業場所で `detach` が呼ばれる | 動いていれば何もしない。計画が動いていなければ何もしない | `counted` が空でない計画と、やめた `run_down` が開いている計画では、`detach` が呼ばれずに警告が返る |
| `hold` | 1 本目は取れる | 取った排他のディスクリプタを `fd` に渡すと取れる | 2 本目は None。`fd` を渡さずに開き直すと None |
| `probe` | `metrics.formats` が自分と同じ結果では `same`、違う結果では `different`（`run` の引数で呼び出しを差し替える） | `metrics` に項目が無い結果（この設計の前のバージョン）は `missing` | 終了コードが 0 でないと None |
| `METERED_CHECKED`・`SECRET_ENV`・`AWS_KEY_ENV`・`AUTH_ENV`・`API_KEY_WITH` | 今のテスト（`tests/domains/relay/test_account_registry.py`・`test_relay_parts.py`）が、変えずに通る（含む変数の集合が今と同じ） | `METERED_CHECKED` に重なりが無い（今のテスト） | — |

- `account_registry.py` の定数と `env.json` の一致を比べるテストは足さない。定数は `env.json` から得るので、比べる 2 つが無い
- 足した列と行の形は、コントラクトの検査（`python3 scripts/check-ndf-contracts.py`）が確かめる

## 質問の guard

満たす決定: 決定 6・8、受け入れ条件 1・3・4（I3・I4・I5）

今の拒否の緩め（同じ理由の拒否が上限を越えたら案内へ下げる）は、guard を順に呼ぶ `domains/hooks/dispatch.py` の `run` が行う。`reading-check` の拒否が案内に下がると、後ろの `ask-forward` は「前の guard が止めた質問」と見なさずに質問を書く。この設計では `dispatch.py` を変えず、レーンでは `ask-forward` が `reading-check` の結果を読んで自分で拒否する。`ask-forward` は `fail_closed` が真で `deny_key` が `none` の guard なので、その拒否は緩められない。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `outcome_of` | `domains/hooks/guards/reading_check.py` | 新設 | `(payload: Mapping[str, Any]) -> Optional[str]` | 同じ実行の `check` が決めた結果の語（`ok`・`unreadable`・`no_head`・`no_record`・`head_moved`）を返す。区分の無い質問と、別の実行の入力では None |
| `check` | `domains/hooks/guards/reading_check.py` | 変更 | 今と同じ | 判定は変えない。返す前に、入力のオブジェクトと結果の語をモジュールの変数に残す（今の `ask._recorded` と同じ持ち方） |
| `lane_kind` | `domains/hooks/guards/ask.py` | 新設 | `(env: Mapping[str, str]) -> Optional[str]` | `NDF_RELAY_PLAN` があれば `plan`、`NDF_ORGANIZER_DIR` があれば `organizer`、どちらも無ければ None |
| `_lane_denial` | `domains/hooks/guards/ask.py` | 新設 | `(ctx, svc, kind: str, wait: float) -> Optional[Verdict]` | レーンの質問を拒否するかを決め、拒否を数える。通すなら None |
| `check` | `domains/hooks/guards/ask.py` | 変更 | 今と同じ | レーンでは、書く前に `_lane_denial` を呼ぶ。通した質問で拒否の回数を 0 に戻す |
| `_write_relay` | `domains/hooks/guards/ask.py` | 変更 | `(relay, ctx, wait: float, extra: Mapping[str, Any]) -> bool` | 質問シグナルファイルに `source` と `reading` を載せる |
| `write_question` | `domains/relay/signals.py` | 変更 | `(path: Path, session_id: str, payload: Mapping[str, Any], wait: float, launch=UNCHECKED, extra: Optional[Mapping[str, Any]] = None) -> bool` | `extra` の項目（`source`・`reading`）を足して書く |
| `bump_denial` | `domains/relay/signals.py` | 新設 | `(directory: Path, launch: Optional[str], reason: str, text: str, wait: float) -> tuple[int, int]` | 起動ごとの拒否の記録を 1 つ進め、（同じ理由で続いた回数, 区分の無い質問の通算）を返す |
| `reset_denials` | `domains/relay/signals.py` | 新設 | `(directory: Path, wait: float, total_only: bool = False) -> bool` | 拒否の記録を 0 に戻す。`total_only` は通算だけを戻す |
| `write_denied` | `domains/relay/signals.py` | 新設 | `(directory: Path, session_id: str, payload: Mapping[str, Any], reason: str, wait: float) -> bool` | 上限を越えた質問と理由を `denied.json` に書く |

- `_lane_denial`
  - 事後条件: 区分の無い質問は必ず拒否する（I3）。区分つきで `reading_check.outcome_of` が `no_record` か `head_moved` の質問も必ず拒否する（I5）。拒否した質問は、質問シグナルファイルにも外のオーガナイザーの質問の保存先にも書かない
  - 副作用: 中継の保存先の `denials-<起動の ID>.json` の更新。上限を越えたら `denied.json` の書き込み
- 拒否の理由の文
  - 区分の無い質問（計画のレーン）: 先頭に「承認ゲート・レッドライン・費用・取り消せない操作などの区分に当たるなら、区分を付けて出し直す。当たらないときだけ自分で決める」。続けて「推奨の選択肢で決め、`ndf lanes decided <スプリントのステートマシンの ID> --questions <JSON のファイル> --choice <選んだ選択肢> --reason <理由>` で記録する。レーンの作業が無くて記録できないときは、決めたことと理由を今の工程の報告に書き、`ndf relay denials-reset "$NDF_RELAY_NAME"` を打つ」
  - 区分の無い質問（外のオーガナイザーのレーン）: 先頭は同じ。続けて「決めたことと理由を今の工程の報告に書き、その後で `ndf relay denials-reset "$NDF_RELAY_NAME"` を打つ」
  - 読み手役の記録の無い質問: `reading_check.denial` の今の文をそのまま使う

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_lane_denial` | 拒否の記録を読めない・書けない | 排他を取れない・中継の保存先が無い（中継の下でない外のオーガナイザーのレーン） | `bump_denial` の例外か、中継の保存先が None | 既定値で続ける（数えずに拒否する） | 拒否の理由は同じ | 上限では止まらない。今の静かな時間による止まりの判定に任せる |
| `_lane_denial` | `denied.json` を書けない | 同上 | `write_denied` が偽 | 既定値で続ける（拒否する） | 同上 | 次の拒否でもう一度書く |
| `outcome_of` | 同じ実行の結果が無い | `reading-check` が締め切りで呼ばれなかった・例外で落ちた | 入力のオブジェクトが違う | 呼び出し元へ返す（None） | — | `_lane_denial` は、区分つきで None の質問を `unreadable` として通す（今の「調べられなければ通す」と同じ） |
| `check`（`ask.py`） | 締め切りの割り込み | hook の締め切り | 今の `on_deadline` | 今と同じ（中継の下なら拒否） | 今と同じ | 今と同じ |

### 処理の手順

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `_lane_denial` | レーンでない（`lane_kind` が None） | 呼ばれない。今のとおり通す |
| `_lane_denial` | 区分が無い | 拒否する。同じ文の質問の回数と、通算を 1 つ進める |
| `_lane_denial` | 区分があり、結果が `no_record`・`head_moved` | 拒否する。その理由の回数を 1 つ進める（文が違っても数える） |
| `_lane_denial` | 区分があり、結果が `ok`・`unreadable`・`no_head`・None | 通す。回数をすべて 0 に戻す |
| `_lane_denial` | 進めた回数が上限を越えた（同じ理由は `denials`、通算は `denials_total`） | 拒否した上で、`denied.json` を書く |

- 同じ文かどうかは、質問の並びのハッシュ（`reading_decide.question_key` と同じ値）で比べる。理由のキーは、区分の無い質問では `no_source:<ハッシュ>`、ほかは結果の語にする
- 人のいない実行（`NDF_FACTORY_RUN`）の扱いは変えない。`reading-check` が通した質問は、結果が None か `ok` なので通る。区分の無い質問は、Factory の下のレーン（`NDF_ORGANIZER_DIR` がある）でも拒否する（I3）

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `relay.lanes-ask` の `attempts`・`denials`・`denials_total`・`retry_seconds`・`retry_max_seconds`・`answer_seconds` | 設定値 | `contracts/limits/relay.lanes-ask.json`（`read_by` に `ndf.domains.hooks.guards.ask`・`ndf.domains.relay.wrapper` を足す） | `attempts: 5`・`denials: 3`・`denials_total: 6`・`retry_seconds: 5`・`retry_max_seconds: 300`・`answer_seconds: 30`（設計書に値は無い。`denials_total` は `denials` より大きい値） |
| `DENIALS_PREFIX`・`DENIED_FILE`・`ANSWER_FILE`・`ANSWER_RESULT_FILE` | 定数 | `domains/relay/signals.py` | `"denials-"`・`"denied.json"`・`"answer.json"`・`"answer-result.json"` |
| 拒否の記録の形 | 型 | `domains/relay/signals.py` | `{"session_id", "reasons": {<理由のキー>: <回数>}, "total": <通算>, "at"}` |

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| hook（拒否を数える）と `ndf relay denials-reset` | 拒否の記録 | 今の質問のファイルの排他（`signals.held`・上限 `hook.ask-forward`） | 戻した後の拒否は 1 から数える |
| hook と、子を止めるラッパー | `denied.json`・質問シグナルファイル | 同上（今の `STOP_LOCK`） | ラッパーは、読んだ `denied.json` を、子を止めた後に消す |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `bump_denial` | hook の数え手 `counter.allow_deny`（利用者の入力ごとに数える） | `grep -rn "allow_deny" plugins/ndf/src/ndf --include=*.py`（`dispatch.py:143`・`counter.py:111`） | 使えない。数え手は利用者の入力ごとに 0 に戻り、レーンでは入力が無いまま拒否が続く。起動ごとの記録にする |
| `bump_denial`・`reset_denials`・`write_denied` | `signals.write_json`・`held`・`_busy_path`（起動ごとのファイル） | `domains/relay/signals.py` の関数の一覧 | 排他と書き込みは使う |
| `_lane_denial` | `dispatch.run` の拒否の緩め（`_counted`） | `plugins/ndf/src/ndf/domains/hooks/dispatch.py` の 128〜160 行を読んだ | 使えない。緩めは guard の外で掛かる。`ask-forward` は `fail_closed` が真で `deny_key` が `none` なので緩めの対象でなく、ここで拒否すれば下がらない |
| `outcome_of` | `ask._recorded`（同じ実行の入力のオブジェクトで見分ける持ち方） | `domains/hooks/guards/ask.py` を読んだ | 同じ持ち方を使う |
| `lane_kind` | `signals.relay_dir`・`external.organizer_dir` | 同上 | 変数の名前は環境変数のコントラクトから引く（`locations` の `organizer` の `env`） |

### 単体テストの観点

テストは `tests/domains/hooks/test_ask_forward_lane.py`（新設）と `test_reading_check.py` に書く。

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `check`（`ask.py`） | 計画のレーンで、区分つきで `ok` の質問が、`source` と `reading` を持つシグナルファイルになる | `unreadable`・`no_head` も通り、その語が載る。レーンでない会話の区分の無い質問は今のとおり通る | 計画のレーンと外のオーガナイザーのレーンの区分の無い質問は拒否され、シグナルファイルが無い |
| `_lane_denial` | `no_record`・`head_moved` を `hook.deny-repeat` の上限より多く出しても毎回拒否する | `denials` 回目までは `denied.json` が無く、次で書かれる。文を毎回変えた区分の無い質問は `denials_total` で書かれる | 拒否の記録を書けなくても拒否する |
| `_lane_denial`（理由の文） | 区分を付けて出し直す案内が先頭にあり、記録の案内が後にある | 外のオーガナイザーのレーンの文に `denials-reset` の手順がある | — |
| `bump_denial`・`reset_denials` | 区分つきの質問が通ると 0 に戻る | `total_only` は通算だけを戻す。別々の質問が 1 回ずつ拒否され、間に戻せば上限に達しない | — |
| `outcome_of` | 同じ入力のオブジェクトで結果の語を返す | 区分の無い質問は None | 別の入力のオブジェクトは None |

## 中継のラッパー

満たす決定: 決定 5・7・8、受け入れ条件 2・4・7（I4）

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `write_answer` | `domains/relay/signals.py` | 新設 | `(directory: Path, tool_use_id: str, line: str, wait: float) -> str` | 同じ ID の質問が開いていれば `answer.json` を書く。結果の語（`written`・`no_question`）を返す。`written` は、渡せたことを表さない |
| `write_answer_result`・`read_answer_result` | `domains/relay/signals.py` | 新設 | `(directory: Path, tool_use_id: str, result: str, detail: str = "") -> bool`・`(directory: Path) -> Optional[dict[str, Any]]` | 回答の結果のファイル `answer-result.json`（`result` は `entered`・`failed`）を書く・読む |
| `Wrapper._note_answer` | `domains/relay/wrapper.py` | 新設 | `(self, sec: Section) -> None` | 回答の 1 行で続けた子の起動の記録（`signals.read_busy`）があり、1 行を保留していなければ `entered` を書く。API キーの子は 1 行を起動の引数に載せずに保留し（`sec.held`）、最初の払い出しの後に端末へ送る。SessionStart は払い出しより前に動くので、送るまでは `entered` を書かない。1 行を送る前に止める必要が立ったとき（`sec.must_end`）と、起動の記録の前に子が終わったときは、`failed` を書く。見回りのたびに、子の終わりを扱う前に呼ぶ |
| `read_answer` | `domains/relay/signals.py` | 新設 | `(directory: Path) -> Optional[dict[str, Any]]` | `answer.json`（`tool_use_id`・`line`・`at`）を読む |
| `read_denied` | `domains/relay/signals.py` | 新設 | `(directory: Path) -> Optional[dict[str, Any]]` | `denied.json` を読む |
| `SectionState` | `domains/relay/switch_decide.py` | 変更 | 項目 `answer_line: Optional[str] = None`・`ask_failures: int = 0`・`ask_limit: int = 0`・`ask_retry_due: bool = True`・`ask_held: Optional[str] = None`・`denied: Optional[str] = None` を足す | 見回り 1 回に、回答・載せられなかった回数・次の打ち直しの時刻が来たか・質問の止まりの保持・上限を越えた拒否を持たせる。`ask_held` は `unsent`（質問を載せ直す）か `done`（載った、または拒否で止めた） |
| `decide` | `domains/relay/switch_decide.py` | 変更 | 今と同じ | 手の種類 `answer`（回答の 1 行で同じ会話を続ける）・`ask_stalled`（子を止めて質問の止まりにする）・`repost`（保持の間に質問を載せ直す）を足す |
| `Wrapper._on_answer` | `domains/relay/wrapper.py` | 新設 | `(self, step: switch_decide.Step, sec: Section) -> Optional[Ended]` | `_stop_for_answer` で子を止め、同じ会話を `step.prompt` で続ける。`answer.json` を消し、結果を待つ回答の ID をセグメントに残す。続けられなければ `failed` を書く |
| `Wrapper._stop_for_answer` | `domains/relay/wrapper.py` | 新設 | `(self, sec: Section, tool_use_id: str) -> str` | 質問の hook と同じ排他を取り、開いている質問の ID が `tool_use_id` と同じことを確かめて、起動の記録と質問のファイルを外してから子を止める。返りは `stopped`・`held`（排他を取れない）・`mismatch`（質問が閉じたか替わった）・`alive`（子が終わらない） |
| `Wrapper._on_ask_repost` | `domains/relay/wrapper.py` | 新設 | `(self, step: switch_decide.Step, sec: Section) -> Optional[Ended]` | 保存した質問を `ndf lanes question` で載せ直し、次の打ち直しの時刻を決める。載ったら `ask_held` を `done` にし、状態を待ちにする |
| `Wrapper._loop` | `domains/relay/wrapper.py` | 変更 | 今と同じ | 質問の止まりを保持している間は、今ある `_key_step`（API キーで従量の接続をする子を止める処理）を打たない。停止シグナルファイルがあれば終わる |
| `Wrapper._on_ask_stalled` | `domains/relay/wrapper.py` | 新設 | `(self, step: switch_decide.Step, sec: Section) -> Optional[Ended]` | 質問の中身と会話の ID を保存し、子を止め、状態を質問の止まりにして、保持を始める。終わり（`Ended`）は返さない |
| `Wrapper._keep_question` | `domains/relay/wrapper.py` | 新設 | `(self, sec: Section, question: Mapping[str, Any]) -> Path` | 質問を記録の保存先（ラッパーの保存先の `stalled-question.json`）に残し、そのパスを返す |
| `Wrapper._on_wait_like` | `domains/relay/wrapper.py` | 変更 | 今と同じ | 載せられなかった質問を「転送した」としない。失敗の回数を数え、次の打ち直しの時刻（`retry_seconds` から倍々で `retry_max_seconds` まで）を決める |
| `Wrapper._state` | `domains/relay/wrapper.py` | 変更 | 今と同じ | `answer.json`・`denied.json`・失敗の回数を読んで `SectionState` に載せる |
| `Wrapper._write_state` | `domains/relay/wrapper.py` | 変更 | `(self, state: str, reason: str, stall: Optional[str] = None) -> None` | 質問の止まりでは `wrapper.json` に `stall: "ask"` を書く。外のオーガナイザーのレーン（`NDF_ORGANIZER_DIR` がある）で状態が止まりになったら、自分のサブコマンドで停止の知らせ（`organizer-notice`）を書く。知らせの `at` には、止まりになった時刻を渡す（止まりが続く間は同じ値） |
| `listing` | `domains/relay/hub.py` | 変更 | 今と同じ | 行に `wrapper.json` の `stall` を載せる |
| `judge` | `progress/lane/liveness.py` | 変更 | 今と同じ | 回答の後の next 待ち（`awaiting_next`）の次、承認ゲートの待ちより前に、ラッパーが動いていて `stall` が `ask` なら、止まりの種類 `ask_stalled` を返す |
| `_answer` | `domains/relay/cli.py` | 新設 | `(args: argparse.Namespace) -> int` | `ndf relay answer`: レーンの環境（`NDF_RELAY_PLAN` か `NDF_ORGANIZER_DIR` がある）なら断る。そうでなければラッパーの保存先を引く。同じ ID の `entered` があれば成功で返す。無ければ `signals.write_answer` を呼び、同じ ID の結果を `answer_seconds` まで待つ。`entered` なら成功、`failed` と時間切れは `not_entered` で断る |
| `_denials_reset` | `domains/relay/cli.py` | 新設 | `(args: argparse.Namespace) -> int` | `ndf relay denials-reset`: `signals.reset_denials(total_only=True)` を呼ぶ |

- `Wrapper._on_answer`
  - 事前条件: 開いている質問の ID が `answer.json` の `tool_use_id` と同じ
  - 事後条件: 今の「同じ会話を続ける」起動（`_relaunch`）で、回答の 1 行を最初の入力にした子が動いている。`answer-result.json` の `entered` は、この時点では書かず、`_note_answer` が子の起動の記録を確かめて書く。今の停止の手順（`_stop_if_clear`）は使わない。質問のファイルが在れば必ず `held` を返し、子を止めないためである
  - `_stop_for_answer` の返りごとの扱い: `stopped` は起動へ進む。`held` は `answer.json` を残し、次の見回りでもう一度止める。`mismatch` は `answer.json` を消して `failed` を書く。`alive` は `failed` を書き、今と同じく、終わらない子として終わる（`_child_alive`）
  - 副作用: 子の停止と起動、質問のファイルとシグナルファイルの削除
- `Wrapper._on_ask_stalled`
  - 事後条件: ラッパーの状態が `stalled`・`stall: "ask"` で、理由に、止めた訳（載せられない・拒否が続いた）と保存した質問のパスがある。子は動いていない。起動の記録と質問のファイルは外してある。ラッパーは動き続け、`ask_held` は、載せられない訳なら `unsent`、拒否の訳なら `done`
  - 副作用: 子の停止、ファイルの書き込み
- `write_answer`
  - 副作用: `answer.json` の書き込み（質問のファイルと同じ排他の中で、開いている質問の ID を確かめてから書く）。前の試行の `failed` の結果は、同じ排他の中で消してから書く。前の失敗を今の試行の結果として読まないためである

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `write_answer` | 同じ ID の質問が開いていない | 質問が閉じた・子が替わった | 排他の中で `read_question` と比べる | 呼び出し元へ返す（`no_question`） | `ndf relay answer` が `stopped`（`cause.kind` は `no_question`） | 何も書かない。耐久ワークフローは起動し直しで渡す |
| `_answer` | ラッパーが動いていない | 止まった・名前の誤り | `registry.read_state` | 止める | 同上（`no_question`） | 同上 |
| `Wrapper._on_answer` | 止める排他を取れない | 質問の hook が同じ排他を持っている | `_stop_for_answer` が `held` | 再試行（次の見回り。`answer.json` を残す） | 無し | 排他が空かないまま `answer_seconds` を過ぎれば、`ndf relay answer` が `not_entered` で断り、耐久ワークフローが起動し直しで返す |
| `Wrapper._on_answer` | 同じ会話を続けられない | `claude --resume` の失敗 | `_start` の結果 | 止める（今の起動の失敗と同じに、ラッパーが終わる） | ラッパーの記録（`log.jsonl`）に 1 行 | `failed` を書くので `ndf relay answer` が `not_entered` で断る。耐久ワークフローは起動し直しで返し、レーンの作業が空の回答は閉じずに失敗を数える |
| `_answer` | レーンの環境からの `ndf relay answer` | `NDF_RELAY_PLAN` か `NDF_ORGANIZER_DIR` がある | `_answer` の最初 | 止める | `stopped`（`cause.kind` は `refused`） | 何も書かない |
| `_answer`・`Wrapper._answer_line` | `-` で始まる回答の 1 行 | 1 行は `claude` の起動の引数の最後に `--` を挟まずに付き、オプションとして読まれる（決定 5 の「残る危険」） | `signals.dashed_line` | 止める | `ndf relay answer` は `stopped`（`cause.kind` は `invalid`）。ラッパーが読んだ行は `failed` | `ndf relay answer` は何も書かない。ラッパーは `answer.json` を消し、子を止めない |
| `Wrapper._note_answer` | API キーの子が、保留した 1 行を送る前に止まる | 最初の払い出しを見届けられない（`_must_end` が保留を捨てる） | `sec.must_end` | 止める | `failed` | 起動の記録（SessionStart）があっても、保留した 1 行を端末へ送るまで `entered` を書かない |
| `Wrapper._on_wait_like` | `ndf lanes question` の失敗 | 計画の DB の排他・時間切れ・計画のレーンでない | `self._ask_plan` が理由を返す | 再試行（間隔を倍々に広げる） | 状態の理由に「計画のリクエストへ載せられない」 | 失敗が `attempts` 回に達したら `ask_stalled`。同じ質問は同じリクエストにまとまる（今の `_same_question`） |
| `Wrapper._on_ask_stalled` | 質問を保存できない | 保存先の権限 | `OSError` | 既定値で続ける（子は止め、理由にパスを載せない） | 状態の理由に「質問を保存できなかった」 | 止まりは知らせる |
| `Wrapper._write_state` | 停止の知らせを書けない | 外のオーガナイザーの保存先の権限 | サブコマンドの終了コード | 既定値で続ける | ラッパーの記録に 1 行 | 状態は止まりのまま。次の状態の変化では書き直さない |
| `_denials_reset` | ラッパーが動いていない | 止まった | `registry.read_state` | 既定値で続ける（何もせずに成功） | 結果 JSON（`ok`） | — |

### 処理の手順

`decide` に足す分岐。`ask_held` の 2 行は、今の `_revoked` を含むどの分岐よりも先に置く。ほかは `_revoked` の次、質問の分岐の中に置く。

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `decide` | `ask_held` が `unsent` で、`ask_retry_due` が真 | `repost` |
| `decide` | `ask_held` がある（ほか） | `wait`。子が終わっていても `restart`・`finish` にしない |
| `decide` | `denied` がある | `ask_stalled`（理由は拒否が上限を越えたこと） |
| `decide` | 質問が開いていて、`answer_line` がある | `answer`（`prompt` は `answer_line`） |
| `decide` | 質問が開いていて、`ask_limit` が 0 でなく、`ask_failures` が `ask_limit` 以上 | `ask_stalled`（理由は載せられないこと） |
| `decide` | 質問が開いていて、転送しておらず、`ask_retry_due` が偽 | `wait`（次の打ち直しの時刻を待つ） |
| `decide` | 質問が開いていて、転送していない | `forward`（今と同じ。載せられなかった質問は転送していない扱いのままなので、打ち直しの時刻にここへ来る） |
| `decide` | 質問が開いていて、転送した | `wait`（今と同じ） |

- 打ち直しの間隔は、`relay.lanes-ask` の `retry_seconds` から始めて失敗のたびに 2 倍にし、`retry_max_seconds` で止める。上限 5 回では、止めるまでに 5・10・20・40 秒の 75 秒を待つ。見回りの間隔（`relay.tick`。0.5 秒）は、打ち直しの時刻が来たかを調べるだけに使う
- 繰り返しの終わる条件: 子を止めた後の載せ直しは、載るか、ラッパーが止められるまで続く。間隔は同じく倍々で `retry_max_seconds`（300 秒）まで広がる。1 回の呼び出しの上限は今の `relay.lanes-ask` の `seconds` である
- 保持が終わる条件: `ndf relay stop`・`restart`・`spawn --replace` でラッパーが止められたとき。停止シグナルファイルがあれば、子が居なくても終わる
- 拒否で止めた質問は載せ直さない（リクエストにしない。設計書の「質問のルート」）
- 状態の変化: 質問の止まり（`stalled`・`stall: "ask"`）から、載せ直しに成功すると `waiting` になり、`stall` を外す。耐久ワークフローは停止の知らせを閉じる
- 生死の判定の `ask_stalled` は、止まりの知らせの対象（`STALL_KINDS`）に入れる。`/goal` の入れ直し（`run.py` の `_judge` の `relaunch`）は `stalled` だけを対象にするので、変えずに対象外になる

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| `_stop_for_answer` と、質問を書く・閉じる hook | 質問シグナルファイル・起動の記録 | 同上。ID の確かめから子の停止までを排他の中で行う | 排他を取れなければ次の見回りで打ち直す |
| `ndf relay answer` と、質問を閉じる hook | 質問シグナルファイル・`answer.json` | 今の質問のファイルの排他（`STOP_LOCK`） | 質問が先に閉じれば `no_question`。書いた後に閉じた場合は、ラッパーが ID の不一致で `answer.json` を消す |
| `ndf relay answer` の 2 回の打ち直し | `answer.json` | 同上 | 同じ ID と同じ 1 行で上書きする。ラッパーは 1 回だけ読んで消す |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `Wrapper._on_answer` | `Wrapper._on_resume`（同じ会話を 1 行で続ける起動）・`_stop_if_clear` | `domains/relay/wrapper.py` と `wrapper_stop.py` の関数の一覧 | 起動の部分（`_relaunch`）は使う。`_stop_if_clear` は質問が在ると止めないので使えず、`_stop_for_answer` を足す（子を止める部分は `_stop_child`、起動の記録と質問を外す部分は `_clear_launch` を使う）。子を止めて同じ会話を続けたとき、開いていた質問の扱いは実機で確かめていない（設計書の「影響と危険」）。続けられなければ `_on_answer` を足さず、起動し直しだけにする |
| `Wrapper._on_ask_stalled`・`Wrapper._keep_question` | `Wrapper._on_spin`・`_stop_child`・`_write_state("stalled", ...)`・`signals.replace_json` | 同上 | 子を止める部分・状態の書き込み・ファイルの置き換えは使う |
| `write_answer`・`read_answer`・`read_denied` | `signals.write_json`（`allow` で条件を確かめてから書く）・`_read` | `domains/relay/signals.py` の `write_question` を読んだ | 使う |
| `_answer`・`_denials_reset` | `registry.wrapper_dir`・`read_state`・`_stop_one` | `domains/relay/registry.py`・`cli.py` の関数の一覧 | ラッパーの保存先の引き方は使う |
| `Wrapper._write_state`（停止の知らせ） | `lane_question.plan_asker`（自分のサブコマンドを打つ） | `domains/relay/lane_question.py` を読んだ | 同じ形（`subcommand.call`）で `ndf progress` の側のサブコマンドを打つ。書く関数は `external.write_notice` |

### 単体テストの観点

テストは `tests/domains/relay/test_relay_wrapper_question.py`・`test_relay_wrapper.py`・`test_relay_cli.py` と `tests/progress/test_lane_liveness.py` に足す。判断は `switch_decide.decide` に回数を与えて確かめ、時間を待たない。

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `decide` | 処理の手順の表の行ごと | `ask_failures` が上限の 1 つ手前では `forward`、上限で `ask_stalled`。`ask_retry_due` が偽なら `wait`。`ask_held` があれば、子が 0 以外で終わった状態でも `restart` にならない | — |
| `Wrapper._on_wait_like`・`_on_ask_repost` | 失敗した質問を打ち直し、間隔が倍々に広がる | 止まった後に成功すると、リクエストが 1 件だけでき、状態が `waiting` になる | 上限の後も子が動いていれば、テストが落ちる |
| `Wrapper._on_ask_stalled` | 状態が止まりで、理由に保存した質問のパスがある | 外のオーガナイザーのレーンでは停止の知らせが 1 件書かれる | 異常系の表の行 |
| `write_answer`・`_answer` | 同じ ID の質問が開いていれば書き、`entered` の結果で成功する | 同じ ID の `entered` があれば、打ち直しは成功する。`failed` と結果の無い時間切れ（上限の値を 0 にして確かめる）は `not_entered` | ID が違う・質問が無い・ラッパーが動いていないは `no_question` |
| `Wrapper._on_answer`・`_stop_for_answer` | 質問のファイルが在る状態で子を止め、回答の 1 行を最初の入力に、同じ会話の起動が 1 回出る | ID が違えば `mismatch` で子を止めない。起動の記録があれば `_note_answer` が `entered` を書く | 排他を取れなければ `answer.json` を残す。起動の記録の前に子が終わると `failed` |
| `_answer`（レーンの環境） | — | — | `NDF_RELAY_PLAN` と `NDF_ORGANIZER_DIR` のそれぞれで断り、`answer.json` が無い |
| `judge`・`listing` | `stall` が `ask` の行は `ask_stalled`（`tests/progress/test_lane_liveness.py`） | スプリントが承認ゲートを待っていても `ask_stalled` | `/goal` の入れ直しの候補に入らない |
| `_denials_reset` | 通算が 0 になる | ラッパーが動いていなければ何もせずに成功 | — |

## 外のオーガナイザーとのファイル

満たす決定: 決定 12、受け入れ条件 7

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `notice_body` | `progress/plan/external.py` | 新設 | `(fields: Mapping[str, Any], ndf_version: str) -> dict[str, Any]` | 知らせの中身を、表（`ndf-files` の `organizer-notice` の `fields`）の項目だけで作る。`id` は中身（`kind`・`lane`・`with`・`files`）のハッシュから決める。`kind` が `lane_stalled` では、`at`（止まりになった時刻）もハッシュに含める |
| `write_notice` | 同上 | 新設 | `(root: Path, body: Mapping[str, Any]) -> tuple[Path, bool]` | `notices/<id>.json` を書く。同じ `id` は上書きしない |
| `lane_body` | 同上 | 新設 | `(fields: Mapping[str, Any], ndf_version: str) -> dict[str, Any]` | レーンの今の値の中身を、表の項目だけで作る |
| `write_lane` | 同上 | 新設 | `(root: Path, body: Mapping[str, Any]) -> Path` | `lanes/<レーン>.json` を、一時ファイルからの置き換えで書く |
| `read_lanes` | 同上 | 新設 | `(root: Path, but: str) -> dict[str, dict[str, Any]]` | 自分のほかのレーンの今の値を読む。読めないファイルは飛ばす |
| `overlaps` | 同上 | 新設 | `(own: Mapping[str, Any], others: Mapping[str, Mapping[str, Any]]) -> list[tuple[str, list[str]]]` | 自分の触る場所と重なるレーンと、重なったファイルを返す純粋な関数 |

- `write_lane` を呼ぶのは、レーンの `ndf progress` である。スプリントの PR を作った・更新した時点（触る場所は PR が変えたファイル）と、マージした時点（空の並び）に呼ぶ。呼ぶのは、外のオーガナイザーの保存先がある場合だけである。リリースのリクエストを書く今の `progress/gate/release.py` の `_file_request` と同じである
  - （未確認: PR を作った・更新した時点を `ndf progress` のどの関数が持つか。設計書の触るファイルの `progress` の下には当たるモジュールが `gate/release.py` しか無い。実装の最初に、工程「Pull Request」の結果を受ける関数を確かめる）
- `write_lane` の直後に `read_lanes` と `overlaps` を呼び、重なりがあれば `write_notice`（`kind` は `touches_overlap`）を呼ぶ。既定の規則（`rules.default_order` の辞書順の規則）で自分が後になる相手は、`after_proposed` に載せて `write_lane` で書き直す
- `progress/gate/release.py` の `_organizer_reply` は、計画のリクエストが開いたままでも、結果の記録（`Request.release`）があれば回答として返す。関数のシグネチャは変えず、`Request.release` を畳み込む事象が `request_closed` から `release_recorded` に増える（「事象と上限のコントラクト」）

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `notice_body`・`lane_body` | 項目が表と違う | 呼び出し元の誤り | 表の `fields` との比較 | 止める（`ExchangeError`） | `ndf progress` の結果の `warnings`（工程は止めない） | ファイルを書かない |
| `write_notice` | 同じ `id` が既にある | 打ち直し・2 本のレーンが同じ重なりを見つけた | `os.link` の `FileExistsError` | 既定値で続ける（既存のパスと偽を返す） | 無し | 上書きしない |
| `write_lane` | 書けない | 保存先の権限 | `OSError` | 呼び出し元へ返す | `ndf progress` の結果の `warnings` | 次に書く時点で書き直す |
| `read_lanes` | ほかのレーンのファイルを読めない | 書きかけ・形の違い | JSON の読みの例外 | 既定値で続ける（そのレーンを飛ばす） | 無し | 重なりの知らせは、次に書く時点で出る |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `notice_body`・`lane_body` | `external.request_body`（表の項目だけで中身を作る） | `progress/plan/external.py` を読んだ | 同じ形で書く |
| `write_notice` | `external.write_request`（ハードリンクで名前を付け、同じ ID を上書きしない） | 同上 | 共通の部分を `_write_once(path, body)` に出して両方が使う |
| `overlaps` | `rules.touch_hit`（触る場所の 2 つが重なるか） | `progress/lane/rules.py` を読んだ | 使う |
| `write_lane`・`read_lanes` | `signals.replace_json`（一時ファイルからの置き換え） | `domains/relay/signals.py` の関数の一覧 | `domains` なので使えない。`external.py` に同じ形で書く |

### 単体テストの観点

テストは `tests/progress/test_plan_external.py` に足す。

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `notice_body`・`lane_body` | 表の項目どおりの中身になる | 停止の知らせでは `with` と `files` が空の並び | 項目を足す・欠くと `ExchangeError` |
| `write_notice` | 新しい `id` は書かれる | 同じ中身の打ち直しは同じ `id` で、偽を返す。停止の時刻が違う 2 回の停止は、別の `id` で 2 件書かれる | 同じ `id` を上書きしない |
| `write_lane`・`read_lanes` | マージした時点では触る場所が空の並びになる | 自分のファイルは `read_lanes` に入らない | 読めないファイルを飛ばす |
| `overlaps` | 重なったレーンとファイルを返す | 相手の触る場所が空なら重ならない | — |
| `exchange_file`（今ある関数。パスからコントラクトの行の id を引く。関数は変えず、コントラクトに足した 2 行で通る） | `notices/<id>.json` と `lanes/<レーン>.json` が id を返す | — | 表に無いパスは None |

## 事象と上限のコントラクト

満たす決定: 決定 1・2・4・7・8・9・11・12、受け入れ条件 7・8（I2・I9）

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `Request` | `progress/lane/types.py` | 変更 | 項目 `answer: Optional[dict[str, Any]] = None`・`delivered: Optional[str] = None`・`level: Optional[str] = None`・`dispatched: Optional[dict[str, Any]] = None` を足す | 回答の記録・渡した記録の `via`・閉じたときの桁・マージの起動を持つ |
| `PlanView` | `progress/lane/types.py` | 変更 | 項目 `released: frozenset[tuple[str, str]] = frozenset()`・`decided: tuple[dict[str, Any], ...] = ()`・`assemblies: tuple[dict[str, Any], ...] = ()` を足す | 触る場所を外したレーンの作業と、レーンが自分で決めた質問の記録と、組み立ての開始の記録を持つ |
| `_fold_plan_event` | `progress/lane/fold.py` | 変更 | 今と同じ | 新設の 8 つの事象と、`lane_changed` の `rule`・`request_closed` の `level` を畳み込む |

- `_fold_plan_event` の畳み込み
  - `request_answered`: `Request.answer` に `result`・`reason`・`by`・`row`・`sprint_id` を置く
  - `release_assembly_started`: `PlanView.assemblies` に中身を足す
  - `release_dispatched`: `Request.dispatched` に中身を置く。`ready` を持つ `release_stuck` の `request_closed` で、その `release_ready` の `dispatched` を空に戻す
  - `answer_delivered`: `Request.delivered` に `via` を置く
  - `release_recorded`: `Request.release` に `result`・`version`・`release`・`batch`（`released` では `store`・`delivery` も）を置く。今の `request_closed` の中身の `release` も、今のとおり同じ項目へ置く
  - `request_closed` の中身に `release` が無ければ、この設計では `Request.release` を今の値のまま保つ。今の畳み込みは、中身に `release` が無いと None で上書きする。この設計では、`release_recorded` の後に、返送を終えたリクエストを中身に `release` の無い `request_closed` で閉じる。上書きを残すと、`ndf lanes status` の閉じたリクエストと `release_counts` から、バージョンとリリース記録の PR が消える
  - `touches_released`: `PlanView.released` に（レーン, `row`）を足す
  - `touches_restored`: `PlanView.released` から（レーン, `row`）を除く
  - `lane_decided`: `PlanView.decided` に中身を足す
  - `request_closed` の `level`: `Request.level` に置く
- `ndf lanes status` の `metrics` に、`decided`（`PlanView.decided`）と、開いたリクエストごとの `answer`・`delivered` を足す。足す場所は `plan._plan_metrics` で、オーガナイザーが、設計書の「ドメインイベント」の E6（レーンが区分の無い質問を決めた記録）を読む場所である

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| 書き込み元 `keeper` | 設定値 | `contracts/workflow/progress.json` の `actors` | 「見守りプロセス（`ndf lanes keep`）」 |
| 事象 `request_answered` | 設定値 | 同 `events`（`level: plan`・`scope: row`） | `actors: ["organizer"]` |
| 事象 `answer_delivered`・`release_recorded`・`touches_released`・`touches_restored`・`release_assembly_started`・`release_dispatched` | 設定値 | 同上 | `actors: ["workflow"]`（今の計画の知らせと同じ `model.WORKFLOW_ACTOR`） |
| 事象 `lane_decided` | 設定値 | 同上 | `actors: ["conductor"]` |
| 事象 `lane_changed`（変更） | 設定値 | 同上 | `actors: ["organizer", "workflow"]` |
| 事象 `request_opened`（変更） | 設定値 | 同上 | `actors: ["organizer", "workflow", "keeper"]` |
| 事象 `row_answered`（変更。レーンのステートマシン） | 設定値 | 同上 | `actors: ["organizer", "workflow"]` |
| `parallel-run.deliver` | 設定値 | `contracts/limits/parallel-run.deliver.json` | `attempts: 3`・`seconds: 600`（設計書に値は無い。今の起動の上限 `parallel-run.launch` と同じ値にする） |
| `organizer-notice`・`organizer-lane` | 設定値 | `contracts/domains/ndf-files.json` の行と、`entrypoints.json` の `file-organizer` の `files` | パスと項目は設計書の「外のオーガナイザーとのファイル」の表のとおり |
| `parallel` の行のファイル `start.json`・`keep.lock` | 設定値 | `contracts/domains/ndf-files.json` | — |
| guard `ask-forward`・`reading-check` の `summary`・`limits`・`params` | 設定値 | `contracts/hooks/guards.json` | `ask-forward` の `limits` に `relay.lanes-ask` を足す。区分の接頭辞（`ndf-gate:`・`ndf-ask:`）を `reading-check` の `params` に置く |

- 仕事ごとの分担（I9）は、事象の定義だけでは決まらない。`lane_changed` は `rule` の有無、`request_closed` は閉じるリクエストの種類で分かれる。この分担は、各コマンドと手が書く中身のテストで固定する（設計書の I9 の「破れたときの扱い」）

### 単体テストの観点

テストは `tests/progress/test_lane.py`・`test_plan.py` に足す。

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `_fold_plan_event` | 新設の 8 つの事象が、それぞれの項目に畳み込まれる。`touches_restored` で `released` から消え、次の `touches_released` でまた入る。`release_stuck` を閉じると `dispatched` が空に戻る。`release_recorded` の後に `release` を持たない `request_closed` を畳み込んでも、`Request.release` の結果が残る | この設計の前の事象の並び（`request_closed` の `release` だけ）を今のとおり読める | — |
| 事象の書き込み元 | 表の書き込み元は書ける | — | 定義に無い書き込み元（`request_answered` を `workflow` で書くなど）は断られる |

## 手順書

満たす決定: 決定 1・2・3・6・11、受け入れ条件 9・10・11

関数は足さない。書き換えるファイルと、書くことは次のとおりである。

| パス | 書くこと |
| --- | --- |
| `plugins/ndf/skills/development-workflow/references/parallel.md` | 「質問に回答する」を `ndf lanes answer` の 1 コマンドの手順に書き換える（`--by`・承認ゲートの質問の引数・`returned`）。「まとめたリリース」を、`release_ready` を受けて問う手順と、`release_stuck`・`release_leftover`・`delivery_failed`・`run_down` を受けたときの手順に書き換える。組み立ての対象でない設定では今の手順のまま、と書く。見守りプロセスの警告を受けたときの手順（利用者に `ndf lanes start` を頼み、`next` をバックグラウンドで打ち直す）と、この設計のバージョンへの入れ替えの手順（`ndf lanes stop` → 入れ替え → `ndf lanes start`）を足す |
| `plugins/ndf/skills/development-workflow/references/asking.md` | レーンの側に、区分の無い質問が拒否されたときの手順を足す（区分に当たるなら付けて出し直す。当たらなければ推奨で決め、計画のレーンは `ndf lanes decided`、外のオーガナイザーのレーンと、レーンの作業が無い計画のレーンは、報告に書いて `ndf relay denials-reset`） |
| `plugins/ndf/skills/development-workflow/references/parallel-checks.md` | 計画の検査の I13（触る場所の重なり。この文書の不変条件とは別の番号）の説明に、PR をマージしたレーンの作業を比較から除くことを足す |
| `plugins/ndf/docs/contracts/env.md`・`plugins/ndf/docs/contracts/files.md` | 列 `keeper` と足した変数の行の説明、足したファイルの行の説明 |
| `docs/glossary/glossary.json`・`docs/glossary.md` | 設計書の「用語」の 3 語を足し、`ndf records glossary render` で作り直す |

手順書に書くコマンドは、書く前に実行して結果を確かめる（AGENTS.md の「ベストプラクティス」）。
