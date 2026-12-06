# relay の詳細設計（#5093・#5096）

relay は AI の対話 CLI を子プロセスとして動かし、会話の区切りで再開や引継ぎを行う NDF の中継機能である。レーンは、その中継で名前を付けて管理する 1 本の作業の流れを指す。binding（結び付き）は、1 つの起動と確定した会話 ID の対応である。

[設計書](issue-5093-5096-design.md) の決定を、実装するファイルと関数に下ろす。
新設する関数が2つ以上あり、既存の起動関数の引数も変えるため別ファイルとする。

## 地図

`session_unbound` は、会話 ID が未登録・欠落・競合のときに再開を拒否する理由を表す。例外の型名ではなく、内部の拒否理由である。CLI は既存の結果区分と理由の表示へ変換する。

この文書は、この設計で実装する変更を書く。地図の種類が「新設」の行はこれから作るもの、「変更」の行は今あるファイルを直すものである。

依存の向きは次の 2 本にする。

- 入口 → adaptor登録表 → 具体的adaptor → domain契約
- 共通ラッパー → domain契約

Claude adaptor は既存の認証・観測・更新を再利用する。この設計では、共通ラッパーは具体的CLIを import しない。

| パス | 種類 | 単位 | クラス・モジュール | 責務 | 変更する関数 |
| --- | --- | --- | --- | --- | --- |
| `plugins/ndf/src/ndf/domains/relay/runtime.py` | 新設 | 起動 | RelayRuntime / StartRequest / ResumeRequest / LaunchContext / LaunchSpec / ParsedArgs / Observation / RuntimeEvent / Capability | 契約と不変の値 | parse / prepare / observe / resume / event / child |
| `plugins/ndf/src/ndf/adapters/relay_runtime_registry.py` | 新設 | 起動 | resolve | adaptor登録表 | resolve(runtime) |
| `plugins/ndf/src/ndf/adapters/relay_claude.py` | 新設 | 起動 | ClaudeRelay | Claude固有の既存処理を包む | parse / prepare / observe / resume / event / child |
| `plugins/ndf/src/ndf/adapters/relay_codex.py` | 新設 | 起動 | CodexRelay | Codex引数とローカル起動 | parse / prepare / observe / resume / event / child |
| `plugins/ndf/src/ndf/domains/relay/cli.py` | 変更 | 起動 | 入口 | runtimeを受けて解決 | _run / wrapper_settings / _hub |
| `plugins/ndf/src/ndf/domains/relay/hub.py` | 変更 | 起動 | ハブ | runtimeを保存し再起動へ渡す | _spawn_admitted / restart / spawn_env / listing |
| `plugins/ndf/src/ndf/domains/relay/wrapper.py` | 変更 | 起動 | Wrapper | 外部差をadaptorへ渡す | _start / _env_for / _write_state / _recorded_transcript |
| `plugins/ndf/src/ndf/domains/relay/wrapper_launch.py` | 変更 | 起動 | LaunchSteps | Claude固有の準備をadaptorへ移す | _launch_target / _rewake_plan |
| `plugins/ndf/src/ndf/domains/relay/notice.py` | 変更 | 起動 | notice | 選択CLIの直接の子を判定 | position / lines |
| `plugins/ndf/src/ndf/domains/relay/runtime_sessions.py` | 新設 | 相関 | SessionBinding | 起動と会話の相関・観測の履歴 | append_event / bind / current |
| `plugins/ndf/src/ndf/domains/relay/signals.py` | 変更 | 相関 | signals | 未登録会話で起動IDを渡す | launch_env / set_launch |
| `plugins/ndf/src/ndf/domains/hooks/guards/relay_busy.py` | 変更 | 相関 | 開始イベント | Codexの開始登録を委譲 | check |
| `plugins/ndf/src/ndf/domains/hooks/guards/relay_mark.py` | 変更 | 相関 | 停止イベント | 完了と未知の活動を伝える | check |
| `plugins/ndf/src/ndf/domains/hooks/main.py` | 変更 | 相関 | hook入口 | 開始終了イベントを相関へ渡す | run_entry |
| `plugins/ndf/contracts/hooks/runtimes.json` | 変更 | 相関 | hook表 | Codex relay-busy のskipを実装に合わせて解除 | データ |
| `plugins/ndf/contracts/schemas/io/relay.args.schema.json` | 再生成 | 起動 | 引数契約 | --runtime を入口から生成 | 生成物 |
| `plugins/ndf/contracts/schemas/io/relay.result.schema.json` | 変更 | 起動 | 結果契約 | runtime・binding・能力を定義 | データ |
| `plugins/ndf/contracts/domains/env.json` | 変更 | 相関 | 環境契約 | runtime・未登録会話の環境の意味を定義 | データ |
| `plugins/ndf/tests/domains/relay/test_relay_runtimes.py` | 新設 | 起動 | 契約試験 | 3 adaptor の同じ操作を試す | tests |
| `plugins/ndf/tests/domains/relay/test_runtime_sessions.py` | 新設 | 相関 | 相関試験 | 競合・再開と安全性を試す | tests |
| `plugins/ndf/tests/domains/hooks/test_relay_runtime_events.py` | 新設 | 相関 | hook試験 | 実際のイベントの形を通す | tests |
| `plugins/ndf/skills/development-workflow/references/relay.md` | 変更 | 相関 | 利用手順 | runtime選択と非対応範囲を説明 | 文書 |

ここでいう能力は、adaptor が対応する操作と、非対応の理由の組（Capability）である。
継続入力は、会話が next.json に残す「次に行う指示」である。引継ぎは、その指示を新しい会話へ渡す操作で、同じ会話を開き直す再開とは区別する。
relay-busy は、子の背景作業を記録する既存の hook guard である。入れ子の起動は、管理対象の CLI がさらに別の CLI を起動することを指す。
これから追加する値や処理はこの文書の実装案であり、現状の定義はソースと地図の種類で見分ける。以降の関数の表は、この設計で実装する内容を書く。

型の定義先は `domains/relay/runtime.py` とする。地図の同ファイル行に挙げた型はすべてここで定義する。
`SessionBinding` だけは `domains/relay/runtime_sessions.py` に定義する。
次の関数表の parse/prepare/resume/observe/event/child は、runtime.py の Protocol にシグネチャを置く。
実装は `adapters/relay_claude.py::ClaudeRelay` と `adapters/relay_codex.py::CodexRelay` に置く。
resolve は地図の `adapters/relay_runtime_registry.py`、共通の起動関数は地図に名前を挙げた各モジュールに置く。
`RuntimeError` は Python 標準の例外である。独自の同名型を作らない。

## 起動と runtime の契約

満たす決定: 決定 1（登録式 adaptor）・決定 4（非対応機能の明示）。要求 #5093 の条件1〜8。

| 関数 | 新設／変更 | シグネチャ | 責務と出力 |
| --- | --- | --- | --- |
| resolve | 新設 | `(runtime: str) -> RelayRuntime` | 登録表から解決、未知なら RuntimeError。副作用前に呼ぶ |
| parse | 新設 | `(args: Sequence[str], env, tty: bool) -> ParsedArgs` | CLI固有の引数を初回・継続へ分ける。profile値や引用済み1引数を割らない |
| prepare | 新設 | `(request: StartRequest) -> LaunchSpec` | argvとenv、先に決められる会話ID、能力を返す。Codexは会話IDを未確定で返す |
| resume | 新設 | `(request: ResumeRequest) -> LaunchSpec` | 明示IDだけの再開。ID欠落を拒否し、Claude --resume / Codex resume IDを組む |
| observe | 新設 | `(launch: LaunchContext) -> Observation` | 応答・背景・文脈の既知/未知と、起動ID・応答ID・観測順序を共通型で返す |
| event | 新設 | `(context: HookContext, ancestry) -> Optional[RuntimeEvent]` | 対象CLIのroot hookだけを共通事象へ翻訳。直接子と起動の証拠を付ける |
| child | 新設 | `(ancestry, wrapper_pid, expected_child) -> Optional[int]` | 最寄りの対象CLIがwrapper直接子かを判定。入れ子CLIを越えて探索しない |
| _run | 変更 | `(args: Namespace) -> int` | runtime解決→専用parse→同じWrapper経路。端末をfinallyで復元 |
| wrapper_settings | 変更 | `(name, rest, parsed=None, runtime=None) -> Settings` | adaptorを注入。省略したときは既定のruntime（Claude）として登録表から解決 |
| _hub | 変更 | `(args: Namespace) -> int` | runtimeをspawn要求へ渡す |
| _spawn_admitted | 変更 | 既存引数を保持 | runtimeを登録行へ加える。未指定旧行だけClaudeと読む |
| restart | 変更 | 既存引数を保持 | 旧子の終了を確認して登録済み会話を同runtimeで再開 |
| spawn_env | 変更 | 既存引数を保持 | 共通の起動情報とadaptorの環境を渡す |
| listing | 変更 | 既存引数を保持 | runtime・binding・能力の理由を表示 |
| _start | 変更 | 既存Launchを共通StartRequestへ変換 | relayが採番した起動IDのUUIDを、CLIが決める会話IDと同一視せずadaptorへ渡す |
| _env_for | 変更 | 会話IDをOptional[str]へ変更 | 未取得のIDを偽のUUIDで埋めず、起動IDを渡す |
| _write_state / _recorded_transcript | 変更 | 既存引数を保持 | bindingとadaptorの観測だけを表示・記録へ使う |
| _launch_target / _rewake_plan | 変更 | 既存引数を保持 | Claude固有の候補・hook設定はClaude adaptorへ渡す |
| position / lines | 変更 | 既存引数にadaptor任意注入 | CLIの直接の子かを判定、選択runtimeの案内を返す |

`StartRequest` は次の項目を持つ。

- レーン・起動ID・cwd・初回引数・prompt
- kind（new/resume/handover）
- 任意のhandover_from（runtime/会話ID/起動ID）
- 継続入力のハッシュ

`LaunchSpec` はargv・env・任意のexpected_session・能力を持つ。`Observation` はlaunch_id・session_id・turn_id・revision・turn_done・backgroundを持ち、未観測はNone。
この設計では、revisionをその起動の事象追記順とし、時刻だけで鮮度を決めない。
自動切替の前に完了を確認する。確認できるのは、次の 3 つがそろうときだけである。

- 開始した応答の turn_id と最新の完了事象が一致する
- その後に新しい入力（hookのUserPromptSubmit）が無い
- その後に作業開始が無い
IDや開始事象が取れないadaptorには、この設計では完了不明を返させる。
この設計では、CLIの実行に既存のspawn_ptyを使う。新しいフレームワーク・自動pluginロードを加えない。
Codex引数は --no-daemon を強制し、--remote、resume --last、会話選択の曖昧な指定を拒否する。
CLIに渡すpromptは必ず1引数。引数末尾の -- とハイフン開始のpromptの扱いを実CLIで確かめ、オプションとして読まれない形にする。

### 異常系

| 失敗 | 検出 | 扱い | 後始末 |
| --- | --- | --- | --- |
| runtime未登録 | resolve | invalidで起動しない | 登録行を書かない |
| 実行ファイル無し・版不足 | adaptorのprepare | 既存の起動失敗区分、理由表示 | 端末復元・launch.json の起動IDを None に戻す |
| CodexでClaude機能要求 | capability検査 | unsupportedと理由 | 他CLIへ落とさない |
| spawn後の早期終了 | Wrapper | 子の終了コードを保持 | 現起動だけ完了にする |
| resumeのID欠落 | resume | session_unbound | 元bindingを消さない |

### 再利用と単体試験

`claude_args.parse`、`accounts`、`plugin_update.Updater`、`observe` をClaude adaptorから使う。
調査はそれらの関数と呼び出し元のrg検索で行った。共通WrapperのPTYと停止・サイズ変更を再利用する。
3つ目の偽adaptorをテスト内の登録表へ加え、CLI・hub・Wrapperを変えずに起動・一覧・停止・再開が通ることを検査する。
Claude互換・Codex profile・不正runtime・非対応能力・終了コードをそれぞれ壊して落ちる試験を置く。

## 会話の相関とイベント

満たす決定: 決定 2（起動と会話の分離）・決定 3（未知を保つ）。要求 #5096 の条件1〜9。

| 関数 | 新設／変更 | シグネチャ | 責務 |
| --- | --- | --- | --- |
| append_event | 新設 | `(directory, event: RuntimeEvent) -> None` | 起動に相関する正規化事象を排他下で追記。hookはbindingを直接更新しない |
| bind | 新設 | `(directory, launch, child_pid, events) -> Optional[SessionBinding]` | 現起動・runtime・CLIの直接子・会話IDが一致した開始だけ確定 |
| current | 新設 | `(directory, launch=None) -> Optional[SessionBinding]` | 破損を成功扱いせず、最後の確定会話を読む |
| launch_env | 新設 | `(directory, launch, session_id: Optional[str], runtime) -> dict` | 会話未登録はsession変数を入れず、runtimeと起動IDを渡す |
| set_launch | 変更 | 既存引数にruntimeとchild_pidを任意追加 | 起動IDと直接子PIDを launch.json に保存（起動前に起動IDを書き、spawn後に直接子PIDを足す） |
| relay_busy.check | 変更 | 既存Context | root SessionStartの証拠をadaptorにより正規化 |
| relay_mark.check | 変更 | 既存Context | Stopの完了と背景の既知/未知を正規化。未知を0にしない |
| hooks.main.run_entry | 変更 | 既存引数を保持 | SessionStart/Stop/SessionEnd に加え、UserPromptSubmit と作業開始（PreToolUse）も `append_event` で追記する。追記のたびに revision が進み、これより前の Stop は完了の根拠にならない |
| write_next | 変更 | `(directory, session_id, block, goal_active, wait, launch: Optional[str] = None) -> bool` | next.json に、書いた時点の起動ID（環境変数 `NDF_RELAY_LAUNCH` の値）を `launch` として保存する。起動IDが現在の launch.json と一致しない書き込みは拒否する |
| read_next | 変更 | `(directory, launch: Optional[str] = None) -> Optional[dict]` | next.json の `launch` と `session_id` が、現在の launch.json の起動IDと登録済みbindingの会話IDに一致するときだけ返す。不一致は None |
| save_pending | 新設 | `(directory, launch: str, session_id: str, block: str, next_hash: str) -> None` | 停止の前に read_next で照合できた継続入力の本文（block）を、元の起動ID・会話ID・ハッシュと一緒に pending-handover.json へ原子的に書く |
| read_pending | 新設 | `(directory) -> Optional[dict]` | 停止後と spawn 失敗後の再試行で使う。pending-handover.json の block を、ハッシュが保存した値と一致するときだけ返す。next.json は読まない |
| Wrapper._on_switch | 変更 | 既存引数を保持 | 既存の順序（停止成功→`signals.drop(NEXT_FILE)`→次の spawn）は変えない。drop の前に save_pending を呼び、停止後の継続入力を pending-handover.json から取る |
| consume_next | 新設 | `(directory, next_hash: str, launch: str, session_id: str) -> bool` | consumed-next.json へ原子的に追記する。同じキーが既にあれば False を返し、二重の引継ぎを止める |
| relay_mark.check（write_next の呼び出し） | 変更 | 既存Context | hook の環境の `NDF_RELAY_LAUNCH` を読み、write_next の `launch` へ渡す |

起動IDは、relay が起動のたびに採番する UUID である。launch.json の `launch` 項目に保存し、子には環境変数 `NDF_RELAY_LAUNCH` で渡す。この文書の「現在の起動ID」は launch.json の値を指し、別の保存項目は作らない。「起動IDを None に戻す」は、起動失敗時に launch.json の `launch` を None で書き直す既存の挙動である。

この設計では、Codex hookの child_pid を入力JSONから推測しない。no-daemon構成（`--no-daemon` を付けたローカル起動）でhookプロセスの祖先を `psutil` で調べる。
最も近い対象CLIがwrapper直下のCLIで、起動IDが一致したrootイベント（入れ子でない最上位の会話の事象）だけを受ける。入れ子の対象CLIを越えて探索しない。
spawn前に来たイベントは履歴へ置き、親がPIDを確定した後に照合する。イベントの時刻だけで相関を決めない。
root会話を区別できない構成はbinding未確定として実装の受入を失敗にし、方式を見直す。

これまで next.json は、会話が次に行う指示を残すだけで、書いた起動IDを持たなかった。この設計では、write_next が起動IDを `launch` 項目として保存し、引継ぎで、その指示を新しい会話で一度だけ実行する。
使う前に、read_next が next.json の `launch` と `session_id` を、現在の起動IDと登録済みbindingの会話IDに照合する。
照合は、起動のたびに採る既存のラッパー排他（stop-lock）の下で行う。
既存の停止処理（wrapper_stop.py の `_stop_if_clear`・`_clear_launch`）は、停止の後に launch.json の起動IDを None に戻す。そのため停止後は read_next が一致しない。そこで、停止の前に照合できた引継ぎ要求を save_pending で pending-handover.json に永続化する。停止後と spawn 失敗後の再試行は、read_pending でその要求を使う。既存の `Wrapper._on_switch` は、停止成功の後、次の spawn の前に next.json を削除する。そのため pending-handover.json は継続入力の本文（block）自体を持ち、停止後は next.json が無くても再試行できるようにする。別の起動が遅れて書いた next.json は、再試行では読まないため混ざらない。consume_next の成功後に pending-handover.json を消す。
処理済みの継続入力は、起動ID・会話ID・nextの内容のハッシュをキーに consume_next が consumed-next.json へ原子的に記録し、同じ入力を2回起動しない。
再開と引継ぎは StartRequest の kind で区別し、永続記録にも残す。引継ぎの要求を出すときに、runtime-events.jsonl へ `handover_requested` 事象を追記する。この事象は `event`（種別）、`handover_from`（元のruntime・会話ID・起動ID）、継続入力のハッシュを持つ。
新しい会話のbindingが確定したときに `handover_bound` 事象を追記し、新しい起動IDと新しい会話IDを `handover_from` へ結び付ける。再起動後も、この2つの事象を読めば、同じ会話の再開（`resume_requested`）と新しい会話への引継ぎを区別できる。
新会話のbinding確定後に処理済みを確定する。
spawn失敗時は未消費のまま失敗を記録して再試行可能にし、起動したか不明なら自動再試行せず重複を防ぐ。
背景不明で保留した継続入力は失わず、明示停止で終了を確認した後にだけ引継ぎを行う。

### 並行と排他

| 同時の処理 | 資源 | 排他・冪等性 |
| --- | --- | --- |
| hook追記と親の登録 | 起動情報・binding・事象 | 既存question.json.lockを共有。起動IDを取り直してから原子的置換 |
| 遅れたSessionEndと次の開始 | binding | 終了イベントは、起動IDが現在の launch.json と異なれば bindingを消せない。binding履歴を残す |
| 重複SessionStart | 起動と会話 | 同じ組は同じ結果。異なる会話は競合で拒否 |
| 再開とstop | 子のプロセス | 既存stop-lockと終了確認。二重起動しない |

### 異常系と記録

| 失敗 | 扱い | 利用者の表示 | 再実行 |
| --- | --- | --- | --- |
| 読めない・壊れたbinding | 会話を推定しない | session_unbound | 正しい開始イベントが得られれば再登録 |
| 遅延・入れ子・別レーン | 受け入れず原因を記録 | binding状態は変えない | 現在の起動IDを持つイベントを待つ |
| 背景作業の観測無し | 自動切替は待つ | automatic_handover unsupportedと理由 | 明示停止→終了確認→同会話再開は可能 |
| イベントの追記失敗 | 未確認を保つ | runtime_event_unreadable | 原因解消後のイベントで回復 |

この設計では、記録にruntime・起動ID・会話ID・応答ID・単調なrevision・種別（event）・引継ぎ元（handover_from）・時刻・PID・拒否理由・継続入力のハッシュだけを含める。認証、引数の秘密、prompt本文を記録しない。
新しい秘密読取処理は作らず、認証をCLIへ任せる。
単体テストでは遅延・重複・同cwdの二レーン・入れ子・背景不明・古いStop・終了後binding保持を固定する。
認証付きtmux試験では2会話を作り、停止後の明示restartが同じ会話に戻ることを確認する。

## 合否を判断する具体例

要求仕様の条件を追加・変更せず、検証する入出力と判定方法を示す。

| 要求条件 | 入力・観測 | 合格の判定 |
| --- | --- | --- |
| #5093:2 | profile名、モデル名、空白と改行を含むプロンプトを渡し、注入したspawnでargvを取得 | profileは -p/--profile の値、モデルは -m/--model の値、プロンプトは1引数で値を保持。Claudeの --session-id をCodexに加えない |
| #5093:4 | 擬似端末の入力とサイズを変更し、子が0と7で終了する例、実行ファイルが無い例 | 子へ同じ入力とサイズが届く。0と7を保持し、起動不能は127と標準エラーの理由で区別。親の端末状態を復元 |
| #5093:5 | Codexから非対応の自動更新・アカウント切替・キャッシュ起床を要求 | 操作を実行せずunsupportedと理由を返す。Claude認証・使用率のspyは0回 |
| #5093:6 | 別モジュールで定義した偽adaptorを登録表へ追加しrun/spawn/ls/stopを呼ぶ | 共通制御のソース変更なしで偽adaptorへ処理が届き、一覧のruntimeと終了コードが一致 |
| #5093:8 | 実CLIの2つのtmuxレーンで入力、応答、ls、stopを実施 | 応答が見え、一覧のレーンとruntimeが一致し、指定したレーンだけが停止。版・実施結果を記録 |
| #5096:2・3 | runtime/起動ID/直接子PIDが異なる開始イベント、同じイベントの再送、同一起動の別会話 | 別の起動のbindingを変えない。同じイベントは同じ結果。同一起動の別会話は競合として拒否し最初の対応を維持 |
| #5096:5 | 同じruntime/会話ID/起動ID/継続入力ハッシュの要求を2回渡す | 新規の引継ぎ起動は1回。同会話のresumeと引継ぎ先の新会話を別のkindで記録 |
| #5096:6 | 応答中、背景作業あり、未知、完了かつ背景0の観測を順に与える | 先の3状態では自動切替しない。最後だけ切替できる。明示stopの後は子の終了確認が再開に先行 |
| #5096:9 | 同じcwdの2レーンで別々の実会話を登録してrestart | それぞれの再開後IDがそのレーンの元IDと同じで、もう一方のIDに変わらない |
