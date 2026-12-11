# relay: Codex の会話をレーンに結び、同じ会話へ戻す（#5093・#5096）

relay は AI の対話 CLI を子プロセスとして動かし、会話の区切りで再開や引継ぎを行う NDF の中継機能である。レーンは、その中継で名前を付けて管理する 1 本の作業の流れを指す。adaptor は、Claude や Codex など runtime ごとの起動と観測の差を包む部品である。自動切替は、応答の完了後に自動で行う引継ぎを指す。起動 ID は relay が起動のたびに採番する UUID で、binding は 1 つの起動と確定した会話 ID の対応である。

今の relay は Claude Code の起動引数・会話 ID・認証を共通制御の中に持つため、Codex の対話会話を管理できない。この設計では起動と観測を adaptor に渡し、レーンの管理と安全な切替を共通にする。Codex が発行する会話 ID は起動 ID と対応付けて受け取り、別レーンの会話を選ばない。比較した案と採用理由は「決定の記録」と末尾の調査にある。

## 今の姿

要求の正は [起動の要求](issue-5093-requirements.md) と [再開の要求](issue-5096-requirements.md) にある。
両課題の共通原因は、relay のラッパーが外部ランタイムの差を所有していることである。同じ境界を変えるため設計をまとめる。

```mermaid
graph TD
  CLI[relay run / spawn] --> Parse[claude_args.parse]
  Parse --> Wrapper[共通ラッパー]
  Wrapper --> Args[Claude の会話 ID を先に発行]
  Wrapper --> Auth[Claude の認証と更新]
  Args --> Child[claude]
```

`cli.py::_run` は常に `claude_args.parse` を呼ぶ。
`wrapper.py::_start` は `--session-id` / `--resume` を組む。
`wrapper_launch.py` は Claude の hook 登録・認証・利用率に依存する。
`notice.py::first_claude` もプロセス名を固定する。`hooks/runtimes.json` は Codex の `relay-busy` を対象外にしている。

## 文脈と制約

- この設計では、既定の runtime を Claude とし、既存の登録簿に runtime が無い行は Claude として読む。
- Codex CLI 0.172.0 は会話 ID を自分で発行する。`-p` は profile であり、Claude の非対話フラグと意味が違う。
- 新しい共通制御は runtime 名で分岐しない。実装の登録表だけが具体的 adaptor を知る。
- Kiro・agy の実対応、Codex のアカウント切替と自動更新、文脈量の同等化は後続課題とする。
- 利用者の認証と設定は変えない。Codex は既存のログインと設定を CLI 自身に読ませる。
- Codex の管理対象は `--no-daemon` を付けたローカル対話 CLI に限定する。`--remote` は管理対象として拒否する。

## 解き方の全体像

```mermaid
graph TD
  Entry[relay CLI とハブ] --> Registry[adaptor 登録表]
  Registry --> Port[RelayRuntime 契約]
  Port --> Claude[Claude adaptor]
  Port --> Codex[Codex adaptor]
  Entry --> Loop[共通ラッパーと切替判定]
  Loop --> Port
```

この設計では run と spawn が同じ登録表から adaptor を解決する。
adaptor は引数、実行環境、会話の識別、活動の観測を共通の値へ変換する。
共通制御は起動 ID とレーンの対応を管理し、取得できた会話だけを再開する。
能力が無い操作は理由付きで返し、ほかの runtime へ切り替えない。

## ドメインモデル

### コンテキストと集約

中継のコンテキストに属する。外部 CLI との間には、外部の仕様差を内側へ持ち込まない変換の層として adaptor を置く。
レーンに関わる状態の更新はラッパーだけが行い、レーンはレーン名、起動は起動 ID、会話は runtime と会話 ID の組で識別する。
hook は集約を書き換えず、相関情報の付いたイベントを置く。ラッパーだけが会話の binding を確定する。

### 不変条件

| # | 条件 | 破れたとき |
| --- | --- | --- |
| I1 | 1 つのレーンの有効な起動は 1 つ | 既存の排他と、起動 ID の照合で拒む |
| I2 | 会話の登録には runtime・起動 ID・直接の子の一致が要る | 遅延・入れ子・別レーンのイベントを登録に使わず、拒否した事象として記録する |
| I3 | 再開は登録した会話 ID だけを使う | ID 不明なら session_unbound で拒み、--last を使わない |
| I4 | 自動切替は応答完了かつ背景作業 0 が確認済みのときだけ | 不明・古い観測では待つ |
| I5 | runtime の追加は登録と adaptor の実装だけで済む | 第三の偽 adaptor による契約テストで破綻を検出する |

### ドメインイベント

要求仕様の番号を引き継ぐ。

| # | イベント | 発生元 | 受け手 |
| --- | --- | --- | --- |
| E1 | ランタイムを選択した | CLI | adaptor登録表 |
| E2 | レーンを起動した | ハブとラッパー | 子とhook |
| E3 | レーンを停止した | 停止要求 | ラッパーとハブ |
| E4 | 会話を登録した | 開始イベント | bindingの所有者 |
| E5 | 応答が完了した | Stopの観測 | 切替判定 |
| E6 | 会話を再開した | 明示restart | bindingの所有者 |
| E7 | 会話が終了した | SessionEnd | 現起動の状態 |

## 構成要素

この設計では、次の要素を作る。Claude adaptor は既存の処理を包み、そのほかは新設する。

| 要素 | 責務 |
| --- | --- |
| RelayRuntime | 起動引数・環境・観測・再開・能力の契約 |
| 登録表 | ID から adaptor を解決。未知の ID は副作用前に拒否 |
| Claude adaptor | 既存の引数・アカウント・更新・観測を包んで互換を維持 |
| Codex adaptor | 対話起動・明示 ID の resume・相関イベントの翻訳 |
| binding の管理 | 起動 ID と会話 ID の整合・排他・遅延イベントの検査 |
| 共通ラッパー・ハブ | 子の端末・停止・レーン数・切替の状態遷移 |
| hook の中継イベント | runtime 固有イベントを正規化し、起動の保存先へ渡す |

## 構造

この設計では、次の構造で作る（図は新設する契約）。

```mermaid
classDiagram
  class Wrapper
  class RelayRuntime {
    +prepare(request)
    +observe(launch)
    +resume(request)
    +event(context, ancestry)
    +child(ancestry, wrapper_pid, expected_child)
    +capabilities
  }
  class LaunchSpec {
    +argv
    +environ
    +expected_session
  }
  Wrapper "1" --> "1" RelayRuntime
  RelayRuntime --> LaunchSpec
```

型は標準の `Protocol` と不変 dataclass を使う。具体的 adaptor を domain が直接 import しない。
登録は `adapters/relay_runtime_registry.py` に置き、共通の型は `domains/relay/runtime.py` に置く。
機能ごとの能力は `Capability(supported, reason)` で持ち、非対応の理由を消さない。

## データ構造

```mermaid
erDiagram
  LANE ||--o{ LAUNCH : starts
  LAUNCH ||--o| SESSION_BINDING : binds
```

| 保存先 | 項目 | 意味・空の扱い |
| --- | --- | --- |
| ハブの登録行と wrapper.json | runtime: string | 省略した旧行だけ claude。未知の値は拒否 |
| launch.json | launch、runtime、child_pid | 今の起動。child_pid は spawn 完了まで未確定 |
| session-binding.json | launch、runtime、session_id、child_pid、at | 確定した binding。未取得時はファイルを作らない |
| runtime-events.jsonl | launch、runtime、session_id、turn_id、revision、event（種別）、at、child_pid、handover_from（元の runtime・会話 ID・起動 ID）、next_hash、reject_reason | 起動単位の事象の履歴。handover_from と next_hash は引継ぎの事象（`handover_requested`・`handover_bound`）だけ、reject_reason は拒否した事象だけに入れる。本文と秘密は入れない |
| next.json | launch（書いた起動 ID）、session_id、block、at | 会話が残す継続入力。launch は write_next が保存する |
| pending-handover.json | launch、session_id、block（継続入力の本文）、next_hash | 停止の前に照合できた引継ぎ要求。停止後と spawn 失敗後の再試行で使い、処理済みの確定後に消す |
| consumed-next.json | launch、session_id、next_hash、at | 処理済みの継続入力。同じ組の再実行を止める |

C は作成、U は更新、R は参照を表す。

| 機能 | 登録行 | 起動 | binding | 事象 |
| --- | --- | --- | --- | --- |
| 起動 | C/U | C | — | C |
| hook 受信 | R | R | — | C |
| 登録の確定 | R | R | C/U | R |
| 再開 | R | C | R | C |
| 一覧 | R | R | R | R |

既存の登録行を一括変換しない。runtime を省略した行の読み方だけを限定して残す。
事象は追記で履歴を保ち、binding は現起動の投影として atomic replace する。
既存の wrapper.json は一覧用の投影であり、会話 ID を独立に推定する場所にしない。

## 入出力のコントラクト

| 入口 | 入力 | 成功 | 失敗 |
| --- | --- | --- | --- |
| run / spawn | --runtime ID（省略 claude）、既存引数、-- 後の runtime 引数 | 選択した CLI を起動、spawn は runtime を返す | 未登録 ID は invalid、起動失敗は既存の終了区分 |
| ls | 既存引数 | runtime、会話 ID、binding 状態、能力の非対応理由を追加 | 壊れた runtime は理由を表示 |
| restart | レーン名 | 保存した runtime と結び付いた会話を再開 | session_unbound / unsupported。新規会話で代えない |
| notice | 現在のプロセスと起動情報 | adaptor の直接の子判定で inside | 外・不明なら inside=false |

引数・結果の生成スキーマは実装時に入口の定義から再生成する。生成ファイルを手で変えない。
run の端末出力と終了コードは既存契約を維持する。Codex の CLI 引数は専用 parser が扱い、`-p` を profile の値と一緒に保持する。
`--resume` を共通の引数として流用せず、明示会話 ID の再開は adaptor の `resume` が組む。
`--no-daemon` は Codex adaptor が常に付ける。共有 daemon と remote は今回の相関保証の外とし、検出した指定を拒否する。
Codex の `resume --last` と選択画面による再開は管理対象として受け付けず、説明して拒否する。

## 処理の流れ

この設計で作る処理の流れを示す。

```mermaid
sequenceDiagram
  participant W as ラッパー
  participant A as adaptor
  participant C as 子と hook
  W->>A: prepare(起動要求)
  A-->>W: LaunchSpec
  W->>C: 起動 ID を渡して spawn
  C-->>W: 相関付き SessionStart
  W->>W: 直接の子と現起動を検査して登録
  C-->>W: Stop と活動の観測
  W->>A: observe(現起動)
  A-->>W: 完了・背景作業・不明
  W->>W: 不明なら待つ、条件成立なら切替
```

```mermaid
stateDiagram-v2
  [*] --> 起動中
  起動中 --> 未登録: spawn成功
  未登録 --> 登録済: 正しい開始イベント
  未登録 --> 停止済: 終了または起動失敗
  登録済 --> 登録済: 活動中または観測不明
  登録済 --> 再開中: 再開要求と安全な時点
  再開中 --> 未登録: 同じ会話IDでspawn
  登録済 --> 停止済: 停止要求または子の終了
  再開中 --> 停止済: 起動失敗
```

### 相関と切替の規則

この設計では、次の規則で相関と切替を実装する。

応答の完了は起動ID・会話ID・応答ID（turn_id）・事象の追記順を照合する。新しい入力・作業開始の後に古いStopを使わず、順序が不明なら完了不明を返す。
Codex が開始イベントを出してから親が child_pid を保存する競合は、hook が事象を追記しラッパーが後から照合することで扱う。
`child_pid` は hook 入力の項目として仮定しない。Codex adaptor のイベント生成部が、hook を実行したプロセスから `psutil` で祖先をたどる。そして、現 wrapper の PID とその直下にいる CLI の PID を証拠として記録する。
`--no-daemon` の管理対象構成では、wrapper 直下の CLI の子孫から来た root SessionStart だけを受ける。
`agent_id` 等の子識別があるイベントは除外する。
同一起動で異なる会話 ID が競合したときは、binding を不明にして再開を拒否する。
プロセス系譜や root 会話を識別できない実構成は session_unbound とし、認証付きの実 CLI で相関が通ることを実装の完了条件とする。
入れ子の子は起動 ID を継承しても直接の子のプロセス系譜と会話が一致しないため登録しない。
Stop は完了の根拠に使うが、背景作業の一覧を取得できなければ背景 0 にしない。
SessionEnd は現在の起動だけを終える。binding した会話 ID は終了後も保存し、遅れた終了イベントは新しい起動の binding を消せない。
明示 `restart` は既存 stop の契約に従って現 CLI の終了を確認し、保存した会話 ID で再開する。活動不明でも、終了した CLI に対する再開はできる。
自動の引継ぎは背景 0 が証明された場合だけで、証明不能の構成では `automatic_handover: unsupported` と理由を一覧に出す。手動の stop→restart と自動引継ぎを同一視しない。

## 決定の記録

### 決定 1: ランタイムの追加で制御を変えないよう、登録式 adaptor を使う

- 質問: Claude と Codex の差をどこで持つか。
- 選んだ案: 標準 Protocol と登録表で起動・観測・能力を解決する。
- 採らなかった案: 共通 wrapper の runtime 名ごとの if（追加のたびに既存経路を変える）、外部 plugin 自動ロード（今は要らず実行元が増える）。
- 代償: Claude の既存コードを adaptor の境界へ移す退行検査が要る。
- 作り方: 標準に倣う。
- 比べた候補: 標準 Protocol（STD1）、標準 Protocol と dataclass（LIB1）。
- 根拠: Value 9（MVV バージョン 11）。
- 根拠: Value 11（MVV バージョン 11）。
- 趣旨: Value 9 は責務の分かれた設計、Value 11 は重複と冗長が無いこと。

### 決定 2: 別レーンへの誤再開を防ぐため、起動と会話を分ける

- 質問: Codex が発行する会話 ID をいつ確定するか。
- 選んだ案: ラッパーの起動 ID と直接の子の開始イベントを照合して binding を確定する。
- 採らなかった案: cwd の最後の会話、--last、端末の文字列検索（同時起動や入れ子で相関が曖昧）。
- 代償: 開始イベントが無い間は起動できても再開できない。
- 作り方: 既存 signals の排他と原子的置換を再利用する。
- 比べた候補: Codex CLI の再開方式（PRD1）、Claude の既存方式（PRD2）。
- 根拠: Value 3（MVV バージョン 11）。
- 根拠: Value 8（MVV バージョン 11）。
- 根拠: Value 13（MVV バージョン 11）。
- 趣旨: Value 3 は再起動をまたいで作業が続くこと、Value 8 は正しいデータ構造、Value 13 は確かめたことだけを済んだとすること。

### 決定 3: 観測できない背景作業を止めないよう、未知を保つ

- 質問: Codex の hook に背景作業一覧が無いとき何をするか。
- 選んだ案: `unknown` を共通観測に残し、自動切替を許可しない。明示 restart は停止・終了確認後、保存した会話 ID で再開する。自動引継ぎの可否を能力に明示する。
- 採らなかった案: 出力が静かなだけで停止、Stop を背景 0 と同一視（動いている作業を止める）。
- 代償: Codex の実観測が対応するまで自動引継ぎが待つ場合がある。文脈量の同等化は後続の課題「Codex relay の文脈量・活動・利用量を観測 adaptor で扱う」（ https://github.com/devbasex/ai-plugins/issues/5103 ）で扱う。
- 作り方: 既存の安全な切替判定へ共通観測を渡す。
- 比べた候補: Codex CLI の再開方式（PRD1）、Claude の既存方式（PRD2）。
- 根拠: Value 3（MVV バージョン 11）。
- 根拠: Value 13（MVV バージョン 11）。
- 趣旨: Value 3 は進行中の作業が失われないこと、Value 13 は確かめていないことを済んだとしないこと。

### 決定 4: Codex 起動が Claude に依存しないよう、非対応機能を明示する

- 質問: Claude 固有のアカウント・更新・キャッシュをどうするか。
- 選んだ案: Claude adaptor が既存処理を所有し、Codex adaptor は既存ログインで起動。自動更新・アカウント切替・キャッシュ起床（待機中の会話のプロンプトキャッシュが切れる前に起こす操作）は unsupported と理由を返す。
- 採らなかった案: Codex の前に Claude の preflight を通す、認証ファイルを複製（利用者の意図と違う）。
- 代償: アカウント切替と自動更新の同等化は後続の課題「Codex relay の導入・更新・アカウント処理を runtime adaptor へ分ける」（ https://github.com/devbasex/ai-plugins/issues/5104 ）、文脈量の同等化は #5103（ https://github.com/devbasex/ai-plugins/issues/5103 ）で扱う。
- 作り方: CLI の既存機能を再利用する。
- 比べた候補: Codex CLI の再開方式（PRD1）、既存の PTY 実装の再利用（LIB2）。
- 根拠: Value 4（MVV バージョン 11）。
- 根拠: Value 9（MVV バージョン 11）。
- 根拠: Value 12（MVV バージョン 11）。
- 趣旨: Value 4 はどのプロジェクトでも使えること、Value 9 は責務の分かれた設計、Value 12 は調べた実績のあるやり方を使うこと。

## 継続入力と引継ぎ

満たす決定: 決定 2（起動と会話の分離）。要求 #5096 の条件 5（継続入力を一度だけ使い、再開と引継ぎを区別して記録する）。

この設計では、引継ぎを次のように作る。継続入力は、会話が `next.json` に残す「次に行う指示」である。

| 項目 | 内容 |
| --- | --- |
| 保存先 | 継続入力は next.json。引継ぎ要求の永続化は pending-handover.json。処理済みの記録は consumed-next.json。再開と引継ぎの区別は runtime-events.jsonl の `handover_requested` と `handover_bound`（引継ぎ元の runtime・会話 ID・起動 ID を持つ） |
| 停止後の扱い | 明示停止の前に照合した要求を pending-handover.json へ永続化する。停止で launch.json の起動 ID が None に戻るため、停止後と spawn 失敗後の再試行はこの要求を使う。停止の処理は次の spawn の前に next.json を削除するため、pending-handover.json が継続入力の本文も持ち、再試行では next.json を読まない。遅れた別起動の next.json は混ざらない |
| 一度だけ実行する条件 | next.json の起動 ID と会話 ID が、現在の起動と登録済みの会話に一致する。かつ、起動 ID・会話 ID・内容のハッシュの組が consumed-next.json に無い |
| 処理済みの確定 | 新しい会話の binding が確定した後に、組を原子的に記録する |
| 失敗時 | spawn の失敗は未消費のまま記録して再試行できる。起動したか不明なときは自動で再試行せず、二重の引継ぎを防ぐ。照合と抜け方は「起動結果を判別できない場合」に従う |
| 背景作業が不明のとき | 継続入力を捨てず、明示停止で終了を確認した後にだけ引継ぎを行う |

これまでの next.json は起動 ID を持たなかった。この設計では、書き手の `write_next` が起動 ID を保存する。詳細は[詳細設計](issue-5093-5096-design-detail.md)の「会話の相関とイベント」にある。

## 影響と危険

働く範囲は relay run/spawn/ls/stop/restart/notice と、その子の開始・終了・活動イベントである。
変更は全 workflow モード（NDF の作業の進め方の区分）の入口に効く。ホストの自動推定で切り替えず、既定 Claude と明示 runtime を使う。
Web サービス・モバイル・業務文書のどれでも、作業ディレクトリやテストの種類に依存せず同じ relay を使える。

| 危険 | 対処 |
| --- | --- |
| Claude のアカウント切替を壊す | 既存経路の退行テストを最初の単位で固定 |
| Codex の新しい会話形式・実行構成 | 形式を adaptor に閉じ、観測できないときは自動切替をせず待つ |
| hook のイベントが届かない | session_unbound を表示して誤再開を拒否 |
| launch ID を継承した入れ子 | 直接の子の PID と会話の一致を検査 |

## テスト設計

| 条件・不変条件 | 縛る振る舞い | 壊し方 |
| --- | --- | --- |
| #5093 の起動条件、I5 | Claude/Codex/第三の偽 adaptor で run/spawn/ls/stop の共通契約 | 共通制御へ runtime 固定分岐を入れる |
| I1 | 同名の同時 spawn は 1 つだけ起動 | 排他を外して二重起動 |
| I2 | 同 cwd の 2 レーン・遅延・入れ子イベントを分離 | cwd の最後を binding に使う |
| I3 | 明示した会話だけ resume、未登録は拒否 | --last を使う、新しい会話に落ちる |
| I4 | 背景作業不明・古い Stop で切替しない | None を 0 と扱う |
| 継続入力（#5096 条件 5） | 同じ継続入力で二重に引継ぎしない。別の会話の next.json では引継ぎしない | consumed-next.json の確認を外す、起動 ID の照合を外す |
| Claude互換 | 引数、認証候補、更新、notice、停止と終了コード | Claude 固有機能を共通の no-op にする |
| Codex独立 | Claude CLI を解決できない環境で Codex を起動 | Claude の preflight を呼ぶ |

範囲テストと全体テストは CI の pytest に任せる。手元では静的解析・設計検査・単位定義の検査を行う。
認証付き実 CLI と tmux の試験は #5093/#5096 の実装の受け入れ確認として残し、設計段階で合格と数えない。

## どこを変えるか

新設関数が 2 つ以上あり既存関数のシグネチャも変えるため、[詳細設計](issue-5093-5096-design-detail.md) を別に置く。

## 設計の結果

| 課題 | 扱い | 統合先 | 触るファイル |
| --- | --- | --- | --- |
| #5093 | 先行実装 | 起動の単位 | 詳細設計の地図の「起動」行 |
| #5096 | 直後に実装 | 会話の登録と再開の単位 | 詳細設計の地図の「相関」行 |
| 文脈量・活動・利用量の観測（[#5103](https://github.com/devbasex/ai-plugins/issues/5103)）、導入・更新・アカウント処理（[#5104](https://github.com/devbasex/ai-plugins/issues/5104)） | 後続 | 同じ milestone | 先行実装の能力表示だけを扱う |

## 未確認のまま残ること

Codex の実ログインによる開始・終了イベントの到着と tmux 上の同一会話再開は、実装後に確認する。
会話 ID を取り出せても直接の子を証明できない実行構成では、結び付けを成功扱いにしない。
Codex の root hook と入れ子 hook を実際に識別できるかは、実装の最初の試走で確かめる。できなければ正常扱いで先へ進めず、設計の相関方式を見直す。

## 外部の調査

| 種類 | 調べるか | 理由 |
| --- | --- | --- |
| 標準・仕様 | 調べる | Python の構造的部分型と CLI の引数契約を使う |
| 主要な製品 | 調べる | Codex と Claude の会話の開始・再開方式を比べる |
| ライブラリとサービス | 調べる | 既存の PTY と標準 Protocol を再利用できる |

| # | 候補と結果 | 出典・取得日 |
| --- | --- | --- |
| STD1 | Python Protocol。型の契約として採用し、runtime の自動ロードは足さない | https://docs.python.org/3/library/typing.html#typing.Protocol （2026-12-02） |
| PRD1 | Codex CLI 0.172.0。`resume SESSION_ID`、`-p profile` を実測。管理対象の再開では --last を使わない | `codex --version`・`codex --help`・`codex resume --help`（2026-12-02）、https://learn.chatgpt.com/docs/developer-commands?surface=cli |
| PRD2 | Claude 既存方式。会話 ID の先採番と --resume を Claude adaptor に閉じる | `domains/relay/wrapper.py::_start`・`claude_args.py`（2026-12-02） |
| LIB1 | 標準 Protocol と dataclass。追加依存不要で構造を表せる | STD1（2026-12-02） |
| LIB2 | 既存 ptyprocess と spawn_pty を再利用。対話端末を共通化し、外部SDKへ置き換えない | `plugins/ndf/pyproject.toml`・`domains/relay/wrapper.py::spawn_pty`（2026-12-02） |

ptyprocess の外部 API ページは取得できなかった（https://pexpect.readthedocs.io/en/stable/api/ptyprocess.html）。利用済みの公開 API を変えない。
調べた量: 候補 5 件・Web 取得の試み 3 回。手元の一次情報の確認は CLI 3 回と上記ソース読解。

## 起動結果を判別できない場合

spawnが子のハンドルを返す前に失敗し、子が作られていないと確定した場合は起動失敗として再試行できる。
子が作られた後、bindingの確定前に親が中断した場合は、起動したか不明な記録として扱う。
後者では子の生死と現起動を照合できるまで自動で再試行しない。この設計では、次のように決める。

| 項目 | 内容 |
| --- | --- |
| 保存先 | launch.json に `launch_state: unknown` と、記録した子の PID・起動 ID を残す。pending-handover.json は消さずに保持する |
| 照合の手段 | ls・spawn・restart のたびに、記録した PID が生きているかと、その PID の親子関係が現起動のものかを確かめる。時間では判定しない |
| 子が死んでいると確認できたとき | binding が無いことを確かめたうえで、`launch_state` を起動失敗に戻す。以後は spawn 失敗と同じく、保持した要求で再試行できる |
| 子が生きている、または確認できないとき | 自動の再試行も一定時間後の再試行もしない。ls は `launch_unknown` を理由に、レーン名・記録した PID・抜け方（`relay stop <レーン名>`）を表示する。表示の形は session_unbound と同じ結果区分と理由の欄を使う |
| 抜け方 | 人が `relay stop <レーン名>` で明示停止する。停止が子の終了を確認した後に、launch.json の `launch_state` と pending-handover.json を破棄する。引継ぎが必要なら、停止後に改めて spawn する |
| 消える時期 | 照合で子の死亡が確認できたとき、または明示停止が終わったときだけ。それ以外では消さない |

同一起動で二重の引継ぎにならないよう、継続入力の表（「継続入力と引継ぎ」）の「起動したか不明なとき」もこの扱いに従う。
同一起動に複数の会話IDが来た競合は事象履歴に拒否理由を追記し、確定済みbindingを置き換えない。
現在の起動は競合状態として再開を拒否する。登録済みIDと競合の事実の両方を保持する。
