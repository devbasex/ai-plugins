# 並列開発計画の登録・一時停止・再開: データ構造と処理の流れ（#5391）

[issue-5391-design.md](./issue-5391-design.md) から分けた、データ構造・入出力のコントラクト・処理の流れのセクションである。決定の番号は [issue-5391-design-decisions.md](./issue-5391-design-decisions.md) を指す。

## データ構造

計画ごとに 2 つの参照を置く。どちらもコミットの連なりで、過去のコミットを書き換えない（事象の記録の追記と同じ考え方。いつ何を書いたかは、コミットの履歴でたどれる）。

```mermaid
erDiagram
    計画の登録 ||--o{ 書き出し : "コミットの連なり"
    書き出し ||--|| 目録 : 持つ
    書き出し ||--o{ 記録のかたまり : 持つ
    書き出し ||--o{ 引継ぎ文書 : 持つ
    計画のロック ||--o{ ロックの更新 : "コミットの連なり"
    計画の登録 }o--|| 並列開発計画 : "計画名で指す"
    計画のロック }o--|| 並列開発計画 : "計画名で指す"
```

記録の参照（`refs/ndf/plans/<計画名>`）のコミットが持つファイルの並びは次のとおりである。

```text
manifest.json                         目録
records/<階層>/<名前>/<連番>.jsonl     記録のかたまり（ステートマシン 1 つの事象を 500 件ずつ）
records/<階層>/<名前>/machine.json     ステートマシンの行と定義の版
handoff/<引継ぎ文書の名前>.md           計画とレーンのスプリントの引継ぎ文書と、その履歴
```

事象を 500 件ずつに分けるのは、追記だけの記録では前のかたまりが変わらず、git が同じ中身を 1 回しか持たないためである（決定 4）。

目録（`manifest.json`）の項目:

| 項目 | 型 | 空を許すか | 意味 |
| --- | --- | --- | --- |
| `format` | 整数 | 許さない | 登録の形の版。読む側の NDF が知る版より大きければ取り込まない |
| `written_by` | 文字列 | 許さない | 書き出した NDF の版。取り込めないときに必要な版として示す |
| `plan` | 文字列 | 許さない | 計画名 |
| `creator` | 文字列 | 許す | 作った人（`gh` の認証ユーザーの小文字）。空は「有効にする前に作った計画で記録が無い」を表し、一覧は「不明」と出す |
| `created_at` | 時刻（UTC） | 許さない | 計画のステートマシンを作った時刻 |
| `exported_at` | 時刻（UTC） | 許さない | この書き出しの時刻 |
| `state` | 文字列 | 許さない | 計画の状態（実行中・一時停止の途中・一時停止した・停止・完了・中止） |
| `origin_key` | 文字列 | 許さない | 書き出した PC のリポジトリの識別子のハッシュ（12 桁）。取り込みで置き換える元の値 |
| `lanes` | 配列 | 許さない | レーンごとの名前・作業ブランチ・手元の HEAD・リモートより先にあるコミットの数・コミットしていない変更の有無。最後の書き出しの時点の値で、一時停止を経ない中断の後に失われた可能性のある作業を示す材料になる |
| `open_requests` | 配列 | 許さない | 開いていたリクエストのキーと種類とレーン |
| `withheld_lanes` | 整数 | 許さない | 公開の範囲が狭いために外したレーンの本数（名前は持たない） |
| `withheld` | 配列 | 許さない | 伏せた値の場所（文書と項目）と種類。値は持たない |

ロックの参照（`refs/ndf/locks/<計画名>`）のコミットが持つ `lock.json` の項目:

| 項目 | 型 | 空を許すか | 意味 |
| --- | --- | --- | --- |
| `holder` | 文字列 | 許さない | PC の識別値（決定 10） |
| `user` | 文字列 | 許す | 保持した人の `gh` の認証ユーザー。空は「取得できなかった」 |
| `updated_at` | 時刻（UTC） | 許さない | 最後の更新の時刻。期限はこの時刻から 30 分 |
| `held` | 真偽 | 許さない | 偽は手放した（解放した）ことを表す |

持ち運べる形への変換は、次の 2 つを置き換える。

| 置き換えるもの | 書き出すとき | 取り込むとき |
| --- | --- | --- |
| ステートマシンの識別子の中のハッシュ（`:<12 桁>:`）と、ステートマシンの行のリポジトリの列 | 書き出した PC の値のまま置き、目録の `origin_key` に元の値を残す | `origin_key` を、取り込む PC のリポジトリの識別子のハッシュへ置き換える |
| メインディレクトリの根から始まる絶対パス | `{main}` から始まる形に置き換える | 取り込む PC のメインディレクトリの根へ戻す |

それ以外の絶対パス（`/tmp` の下や設定ディレクトリなど）は、公開の検査が伏せる。どれも一時ファイルか PC ごとの値で、再開には使わない。

CRUD:

| 機能 | ステートマシンの DB | 記録の参照 | ロックの参照 | 引継ぎ文書 |
| --- | --- | --- | --- | --- |
| F1 計画を作る | C | C | C | — |
| F2 書き出す | R | U | U | R |
| F3 一時停止する | U | U | U | R |
| F4 再開する | C・U | R | U | C |
| F5 一覧を見る | — | R | R | — |

移行: 手元の DB の移行は無い。有効にする前に作った計画は、有効にした後の最初の書き出しで登録され、名前は変えない（受け入れ条件 3）。

## 入出力のコントラクト

どのコマンドも今の `ndf` の結果の形（`status`・`summary`・`items`・`next`・`cause`）で返す。

| 名前 | 入力 | 出力（成功） | 失敗の形 | 互換性 |
| --- | --- | --- | --- | --- |
| リポジトリの設定 `parallel.registry.enabled` | 真偽。既定は偽 | — | 形が違えば設定の検査が落とす | 足すだけ。無ければ無効 |
| `ndf lanes init` / `ndf lanes start <計画のファイル>` | 今と同じ | 今と同じ。有効なら計画を登録し、ロックを取る | 有効で名前の規則に合わなければ `invalid`。理由と正しい形の例（`<作った人>-20261207-release`）を `cause.detail` に入れ、何も作らない | 無効のリポジトリは今と同じ |
| `ndf lanes suspend <計画> --reason <理由>` | 計画名と理由 | 一時停止を指示したことと、終わりまで待つレーンの一覧。`next` は `ndf lanes wait` | 実行中でない計画は `refused`。登録が無効なら `precondition`（同じ PC で止めるには `stop` を使うと示す） | 新設 |
| `ndf lanes start --resume <計画> [--force]` | 計画名。`--force` は期限内のほかの PC のロックがあっても動かす指定 | 今と同じ再開。手元に記録が無く登録があれば取り込んでから再開する | 期限内のほかの PC のロックがあれば何も起動せず `gate`（ロックを持つ PC・人・最後の更新を `items` に入れ、`next` に `--force` 付きの形）。形の版を読めなければ `precondition`（必要な NDF の版を示す）。一時停止を経ない中断の後の最初の取り込みは、失われた可能性のある作業の一覧を返して `gate` で止まり、もう一度実行するとレーンを起動する | 手元に記録があるときは今と同じ |
| `ndf lanes list` | 無し | 登録された計画ごとに、計画名・作った人・作った時刻・状態・ロックの持ち主と最後の更新・期限切れか | GitHub に接続できなければ `work_stopped` | 新設。書き込みをしない |
| `ndf progress next` | 今と同じ | 今と同じ。属する計画が一時停止の途中か一時停止したなら、工程を始めずに止まる結果（理由は計画の一時停止）を返す | — | 計画が一時停止していなければ今と同じ |
| `ndf lanes wait` の知らせ | 今と同じ | 書き出しの失敗・ロックを取られた・GitHub に接続できない・一時停止の残りを、計画のリクエスト（種類 `registry_failed`・`lock_lost`・`suspend_blocked`）で知らせる | — | 知らせの種類を足すだけ |

計画の状態の語（コントラクト `progress.json` の `table_states.plan`）に、`suspending`（一時停止の途中）と `suspended`（一時停止した）を足す。事象には `plan_suspending`・`plan_suspended`・`plan_imported` を足す。

## 処理の流れ

下の図は、構成要素のうち次のものを参加者として描かず、呼び出す側の参加者の中の処理として描く。

| 構成要素 | 図の中で描く場所 |
| --- | --- |
| 登録の設定・名前の規則 | `ndf lanes init`・`start` のエントリポイントが呼ぶ |
| 持ち運べる形への変換と公開の検査 | 書き出しと取り込みの中 |
| 計画のロック | 書き出しと取り込みの中 |
| 一時停止の進行 | 耐久ワークフローの中 |
| 工程の区切りでの停止 | レーンの conductor が打つ `ndf progress next` の中 |
| 再開の照合 | 取り込みの後 |

一覧は参照を読むだけで状態を変えないので図にしない。

計画の状態の移り方（足す状態と遷移だけでなく、関係する今の遷移も描く）:

```mermaid
stateDiagram-v2
    [*] --> pending
    pending --> running: start
    pending --> cancelled: stop --now
    running --> paused: stop（区切りで止める。今のまま）
    paused --> running: start --resume
    paused --> cancelled: stop --now
    running --> suspending: suspend
    suspending --> suspending: 残りがある（一覧を知らせる）
    suspending --> suspended: push・最後の書き出し・ロックの解放が済んだ
    suspended --> running: start --resume（どの PC でも）
    suspending --> running: start --resume（同じ PC で一時停止を取りやめる）
    running --> completed: すべての行が終わった
    running --> cancelled: stop --now
    suspended --> cancelled: stop --now
    suspending --> cancelled: stop --now
    completed --> [*]
    cancelled --> [*]
```

`suspending` から `suspended` 以外へ直接移るのは、同じ PC の `start --resume`（一時停止の取りやめ）と `stop --now` だけである。一時停止の途中では新しい行を始めない（I5）。

ロックは、`start`（再開を含む）で取り、耐久ワークフローの周回で更新する。耐久ワークフローが `running` 以外の状態（`paused`・`suspended`・`completed`・`cancelled`）で終わるときは、最後の書き出しと同じ push で解放する。一時停止・完了・中止の計画にロックが残らず、すぐに再開や一覧の確認ができる（受け入れ条件 21）。PC が落ちたときだけ、ロックは期限の 30 分が過ぎるまで残る。

書き出し（耐久ワークフローの 1 周ごと）:

```mermaid
sequenceDiagram
    participant RUN as 耐久ワークフロー
    participant EXP as 書き出し
    participant GIT as 登録の読み書き
    participant GH as GitHub
    RUN->>EXP: 区切りの事象があった、または前回から 10 分
    EXP->>EXP: 内容を組み、公開の検査を通す
    alt 内容が前回と同じで、ロックの更新も不要
        EXP-->>RUN: 何もしない
    else 内容かロックを進める
        EXP->>GIT: 記録とロックの子のコミットを作る
        GIT->>GH: git push --atomic（2 つの参照の早送り）
        alt 受け付けた
            GH-->>EXP: 済み
        else 早送りでない（ロックを取られた）
            GH-->>EXP: 断る（どちらの参照も変わらない）
            EXP-->>RUN: lock_lost を知らせ、以後書き出さない
        else 接続できない
            GH-->>EXP: 失敗
            EXP-->>RUN: registry_failed を知らせ、次の区切りか 10 分後に書き直す
        end
    end
```

区切りの事象は、承認ゲートの回答・スプリントか開発ループの終わり・リリース・レーンの追加・順序か触る場所の変更である（受け入れ条件 7）。内容が前回と同じかは、目録とファイルの並びから作る git の tree の識別子で比べる。

一時停止（`ndf lanes suspend` の後）:

```mermaid
sequenceDiagram
    participant ORG as オーガナイザー
    participant RUN as 耐久ワークフロー
    participant LANE as レーンの conductor
    participant GH as GitHub
    ORG->>RUN: suspend（plan_suspending を書く）
    RUN->>RUN: 新しい行を始めない
    LANE->>LANE: 工程が終わり ndf progress next を打つ
    LANE-->>RUN: 計画の一時停止で止まる結果を受けて終わる
    RUN->>RUN: 回答待ち・承認待ちのレーンはそのままラッパーを止める
    RUN->>RUN: マージとリリースの途中なら終わりを待つ
    RUN->>GH: 各レーンの作業ブランチを push
    RUN->>GH: 最後の書き出しと、ロックの解放を同じ push で
    alt すべて済んだ
        RUN->>RUN: plan_suspended を書いて終わる
    else 残りがある
        RUN-->>ORG: suspend_blocked（対象と理由の一覧）
    end
```

push できないブランチ・コミットしていない変更・止まらないレーン・書き出しの失敗は、それぞれ対象と理由を一覧にし、計画を一時停止の途中に留める（I6）。コミットしていない変更は捨てない。`ndf lanes suspend` をもう一度実行すると残りだけをやり直す。

別の PC での再開:

```mermaid
sequenceDiagram
    participant ORG as オーガナイザー（PC B）
    participant IMP as 取り込み
    participant GH as GitHub
    participant DB as PC B の DB
    ORG->>IMP: ndf lanes start --resume 計画名
    IMP->>GH: 2 つの参照を取得
    IMP->>IMP: 形の版を確かめる（読めなければ止まる）
    IMP->>IMP: ロックが期限内でほかの PC なら --force が無い限り止まる
    IMP->>GH: ロックを取る（早送りの push）
    IMP->>DB: 識別子とパスを置き換えて 1 回のトランザクションで書く
    IMP->>IMP: 引継ぎ文書を置き、レーンの作業ブランチから作業場所を作る
    IMP->>GH: 最後の書き出しより後のマージとリリースを読む
    IMP->>DB: 済んだマージとリリースを記録し、対象の変わった承認を開き直す
    alt 最後の書き出しが一時停止の後でない
        IMP-->>ORG: 失われた可能性のある作業の一覧を返して止まる（もう一度実行すると続く）
    else 一時停止の後
        IMP->>ORG: 今と同じ再開（再開の指示と耐久ワークフローの起動）
    end
```

手元の DB にすでに同じ計画の記録があるときは、取り込みを飛ばし、ロックの確認から今と同じ再開へ進む。取り込みは 1 回のトランザクションなので、途中で落ちてももう一度実行すれば最初から取り込み、同じレーンを 2 本起動しない（I7・受け入れ条件 16）。
