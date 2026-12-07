# 設計の工程: 危険と失敗の形を設計で洗い出し、実装中に続いた設計の抜けを設計へ戻してから実装を続ける（#5357）

これまで、設計書には信頼の境界と失敗の形を問う欄が無く、危険な抜けは実装のレビューで 1 つずつ見つかり、ユニットの PR に直しが積み増されていた。この設計では、危険を扱う変更の設計書に「信頼の境界と失敗の形」のセクションを置き、設計の検査（`ndf records design check`）が欠けを設計承認ゲートの前で止め、設計の PR の cross-review に抜けを指摘させる基準を足す。実装中は、設計に関わる指摘が同じユニットで 2 ラウンド続くと cross-review がそのユニットのレビューを止め、conductor が設計書への追記を設計の PR として通してから実装を続け、安全に関わる抜けは今のバージョンで直す。採らなかった案は「決定の記録」に、外部の調査は末尾にある。

## 今の姿

何が起きたか・目的・受け入れ条件は要求仕様書（[issue-5357-requirements.md](./issue-5357-requirements.md)。要求の正）にある。この文書は「どう解くか」と「なぜその解き方か」だけを書く。

次の図は、設計から実装のレビューまでの流れと、この設計が手を入れる 5 か所（太枠）である。

```mermaid
graph TD
    A[設計書を書く<br/>テンプレート] --> B[設計の検査<br/>design check]
    B --> C[設計の PR の<br/>cross-review]
    C --> D[設計承認ゲート]
    D --> E[実装計画<br/>プレリファクタリングの判断]
    E --> F[ユニットの PR の<br/>cross-review]
    F --> G[スプリントの PR]
    style A stroke-width:4px
    style B stroke-width:4px
    style C stroke-width:4px
    style E stroke-width:4px
    style F stroke-width:4px
```

設計に関わる今の構造は次のとおりである。

| 場所 | 今の振る舞い |
| --- | --- |
| 設計書のテンプレート（`plugins/ndf/skills/design/references/design-template.md`） | 「影響と危険」は働く範囲・プロジェクトごとに違うもの・当たるモード・代表のリポジトリでの振る舞いを書く。信頼できない入力・外部の入力の実測を問う欄は無い |
| 設計の検査（`plugins/ndf/src/ndf/domains/records/design_check.py`・`design_check_rules.py`） | 規則は 1 つ（`unnamed_redline`。レッドラインの番号を示さずに判断を人へ残す行）だけである。`--base` のときは分岐点からの差分で変わった設計文書の、変わった行だけを見る |
| 設計のプラン（`plugins/ndf/contracts/templates/design.json`） | 設計を書いた後と、文書のレビューの直しの後に設計の検査を打ち、指摘があれば作業 `design-check-fix` の worker が直して検査をやり直す。検査が通るまで push と設計承認ゲートへ進まない |
| cross-review の指摘の基準（`plugins/ndf/contracts/data/review-criteria.json`・`domains/crossreview/criteria_decide.py`） | 設計の PR とコードの PR に同じ基準 1・2・4（と重点の 3、MVV の 5、文書の 6）を出す。設計の PR かは、起動の設定の `every_section`（テンプレート `design` の purpose）で既に見分けられるが、基準の組み立てには使っていない |
| 実装中の設計の抜け | 承認済みで未実装の #5304 の設計（[issue-5304-design.md](./issue-5304-design.md)）が、修正担当に設計どおりでは直せない指摘を「設計の不足」（`design_gap`）として返させ、conductor が今の Issue の設計をやり直すか次のバージョンへ回す Issue を起票する流れを足す。直すバージョンの基準は「利用者が普通に通る経路か」である。修正担当が直せる指摘として抜けを塞ぎ続けたときに、レビューを止める引き金は無い |
| プレリファクタリングの判断（`plugins/ndf/skills/implementation-plan/references/pre-refactoring.md`） | 触るファイルの行数・同じファイルを触るタスクの割合・テストの数の 3 つを測る |

## 文脈と制約

- #5304 の実装が、この変更の実装より先に main へ入る（要求仕様の前提 1）。この設計の「設計に関わる指摘」と戻り方は、#5304 の見送りの区分 `design_gap`・出所 `design_gap`・conductor の設計のやり直しの流れの上に置く。同じファイル（`criteria_decide.py`・`finish_decide.py`・`review-criteria.json`・`kinds.json`・`parallel.md`・`agent-layers.md`）を #5304 も変えるので、実装は #5304 のマージの後に始める
- 承認ゲートは設計承認ゲートとリリース承認ゲートの 2 つのまま。種類も承認の工程も足さない（受け入れ条件 11）
- コードの PR に出す指摘の基準は変えない（受け入れ条件 9）
- 設計書を書かないモード（`light`・`operation`・`documentation`）の工程は変えない（受け入れ条件 16）
- 過去にマージした設計書は書き直さない。設計の検査が読むのは、分岐点から変わった設計文書だけである
- 普及のフェーズまで後方互換は求めない（MVV の Value 4）。新しい設定のキーは省けるものとして足す
- 文言を照合するテストは書かない（AGENTS.md）。テストは検査の結果と、指示の組み立てが表の値を含むかで縛る

## 解き方の全体像

```mermaid
graph TD
    T[テンプレートの<br/>新しいセクション] --> K[設計の検査が<br/>欠けを止める]
    K --> R[設計の PR を<br/>抜けの基準で見る]
    R --> G[設計承認ゲート]
    G --> U[ユニットの<br/>cross-review]
    U -->|設計に関わる指摘が<br/>2 ラウンド続いた| S[レビューを止め<br/>conductor へ戻す]
    S --> P[設計書への追記を<br/>設計の PR で通す]
    P --> G
```

- この設計では、リリース・CD・認証情報・未承認のコード・外部の入力を扱う変更の設計書が「信頼の境界と失敗の形」のセクションを持ち、欄が埋まるまで設計の検査が設計承認ゲートへ進ませない。どの変更が当たるかは、設計書の「設計の結果」の触るファイルをプロジェクトの設定のパスと照らして決める（決定 1・2・3）
- 設計の PR のレビュー担当は、危険・並行・失敗からの戻り・境界の時点の抜けを指摘し、定期的に必ず来る境界の時点を「まず起きない条件」として外さない（決定 5）
- ユニットの PR では、設計に関わる指摘（設計の不足か、保護の種類の付いた指摘）が新しく出たラウンドが 2 つ続くと、cross-review がそのユニットのレビューを止めて conductor へ戻す。conductor は #5304 の設計のやり直しの流れで設計書へ追記し、今ある設計承認ゲートを通してから実装を再開する（決定 6・7）
- 安全に関わる抜けは稀な経路でも今のバージョンで直し、安全に関わらない端だけを別の Issue にして後の PATCH へ回す（決定 8）
- 実装計画は、同じ処理を 3 つ以上の層に書く見込みを測り、当たれば実装の前に共有する部品をまとめる（決定 9）

## ドメインモデル

### コンテキスト

| コンテキスト | 何の語が 1 つの意味に決まるか |
| --- | --- |
| NDF の設計（`ndf-design`） | 信頼の境界と失敗の形・危険を扱う変更・境界の時点・設計の検査の規則 |
| NDF の cross-review（`ndf-cross-review`） | 設計に関わる指摘・設計へ戻る・指摘の基準 |

`ndf-cross-review` が供給者、`ndf-design` と conductor の手順（`ndf-workflow`）が顧客の関係（顧客 / 供給者）。conductor は cross-review の結果の終わり方 `design_return` と `outputs.design_return` だけを受けて、設計のやり直しと起票を決める。

### 集約

| 集約 | オーナー（書き換えてよいもの） | 根 | エンティティ | 値オブジェクト |
| --- | --- | --- | --- | --- |
| 設計書 | 設計の工程の worker と、作業 `design-check-fix` の worker | 設計書（`issues/issue-<番号>-design.md`） | 「信頼の境界」の表の行・「外部の入力」の表の行 | 危険の種類（`trust`・`external_input`）・欄の値 |
| PR のレビューの状態 | `ndf cross-review run` | PR の状態ファイル | ラウンド・指摘の行 | 設計に関わる指摘が続いたラウンドの数・安全に関わるか |

### 不変条件

| # | 集約 | 条件 | 破れたときの扱い |
| --- | --- | --- | --- |
| I1 | 設計書 | 危険の種類 `trust` に当たる設計書は、「信頼の境界」の表に、4 つの欄（信頼できない入力・実行され得る場所・近くにある権限・塞ぎ方）がどれも空でない行を 1 行以上持つ | 設計の検査が `stopped`（`check_failed`）で止め、欠けたセクションか欄の名前を項目に出す |
| I2 | 設計書 | 危険の種類 `external_input` に当たる設計書は、「外部の入力」の表に 3 つの欄がどれも空でない行を 1 行以上持ち、テスト設計に境界の時点の応答をテストの入力に含めるかの行を持つ | I1 と同じ |
| I3 | PR のレビューの状態 | ユニットの経路で、設計に関わる指摘が新しく出たラウンドが上限（2）続いたら、次のラウンドを始めない | 終わり方 `design_return` で止め、結果に該当する指摘の一覧を載せる |
| I4 | PR のレビューの状態 | `outputs.design_return` の指摘ごとの `safety` は、指摘の行の保護の種類（`protect`）か C・P の番号（`mvv`）があれば真である | 結果を作る関数が行の値から計算し、修正担当や conductor の申告を読まない |

### ドメインイベント

要求仕様のイベントの番号を引き継ぐ。この設計では、E1 を要求仕様の「影響」でなく設計書の触るファイルで見分ける（決定 1）。

| # | イベント | 発生元 | 受け手 |
| --- | --- | --- | --- |
| E1 | 設計書の触るファイルが、設定の危険のパスに当たった | 設計の検査 | 設計の検査の規則 |
| E2 | 設計書に「信頼の境界と失敗の形」と外部の入力の欄を書いた | 設計の工程の worker | 設計の検査 |
| E3 | 設計の検査が欠けを見つけて止めた | 設計の検査 | 作業 `design-check-fix` の worker |
| E4 | 設計の PR の cross-review が、抜けの基準で指摘した | `ndf cross-review run`（`--purpose design`） | 修正担当 |
| E5 | 設計承認ゲートで承認され、実装が始まった | 人 | 工程のプラン |
| E6 | ユニットの PR で、設計に関わる指摘が 2 ラウンド続いた | `ndf cross-review run`（ユニットの経路） | 実装のプラン・conductor |
| E7 | 安全に関わる抜けを今のバージョンの設計のやり直しに記録し、関わらない端を別の Issue に起票した | conductor | 設計のプラン・承認資料（ラベル `design-gap`） |
| E8 | 追記を設計の PR としてレビューし、承認の後に実装を再開した | conductor | 実装のプラン |

## 構成要素

| 要素 | 責務 |
| --- | --- |
| 設計書のテンプレート（`design-template.md`）と書き方（`references/trust-boundary.md`（新設）） | 当たるときだけのセクション「信頼の境界と失敗の形」（表「信頼の境界」と表「外部の入力」）と、テスト設計の 1 行を持つ。書き方は構造で断つ案を先に挙げる手順と、境界の時点の例を持つ（決定 3） |
| `design` の SKILL.md・`deliverables.md` | 手順 1 の表に「危険を扱う変更」の行を足し、手順 3 の並びと成果物の要否の表にセクションを足す |
| 設計の検査の新しい規則（`domains/records/design_boundary_rules.py`（新設）） | 設計書の本文と当たる危険の種類から、欠けたセクション・空の欄を返す。ファイルと git を読まない純粋な判定（決定 2・3） |
| 設計の検査の入口（`domains/records/design_check.py`） | 分岐点の `.ndf/design.json` から危険のパスを読み、設計書の触るファイルと照らして危険の種類を決め、2 つの規則の指摘を項目にまとめる。項目の `rule` に規則の名前を入れる（決定 1・2） |
| 設計の結果の読み方（`core/design_results.py`） | 設計書の本文から、すべての行の触るファイルを返す関数を公開する |
| 設定（`.ndf/design.json` のキー `boundary_paths`）とスキーマ（`contracts/schemas/ndf-settings/design.schema.json`（新設）） | 危険の種類ごとのパスのパターンを持つ。省ける（決定 1） |
| 指摘の基準の表（`review-criteria.json`）と組み立て（`criteria_decide.py`） | 設計の PR にだけ基準 7 と、境界の時点を外さない注記を出す。判定役（`verify.py`）にも基準 7 の起きる結果を足す（決定 5） |
| 設計へ戻る判定（`domains/crossreview/design_return_decide.py`（新設）） | ラウンドごとの指摘の行から、設計に関わる指摘が新しく出たラウンドが続いた数と、指摘ごとの `safety` を返す純粋な判定（決定 6・8） |
| 終わり方と結果（`finish_decide.py`・`drive.py`・`outputs.py`、停止理由の表 `contracts/causes/design_return.json`（新設）、上限の表 `contracts/limits/cross-review.design-return-rounds.json`（新設）） | ユニットの経路で上限に達したら次のラウンドを始めず、`stopped`（`design_return`）と `outputs.design_return` を返す（決定 7） |
| conductor とオーガナイザーの手順書（`development-workflow` の `parallel.md`・`agent-layers.md`、`cross-review` の SKILL.md・`docs/03-rounds-and-tests.md`） | `design_return` を受けたときの流れと、直すバージョンの振り分けを書く（決定 7・8） |
| プレリファクタリングの基準（`pre-refactoring.md`・`implementation-plan` の SKILL.md） | 測る値に「同じ処理を書く層の数」を足し、3 以上でまとめる（決定 9） |

## 入出力のコントラクト

| 対象 | 入力 | 出力 | 失敗の形 |
| --- | --- | --- | --- |
| `ndf records design check`（変更） | 引数は変えない。`--base` のときは分岐点のコミットの `.ndf/design.json` を読み、ファイルを渡したときは作業場所の `.ndf/design.json` を読む | 項目の `rule` に `unnamed_redline` のほか `boundary_missing`（セクションか表が無い）・`boundary_blank`（欄が空の行しか無い）を出す。項目の `text` に欠けたセクションか欄の名前を書く。`summary` は規則ごとの件数にする | 設定の形が違う: `stopped`（`config_broken`）。設定が無い・`boundary_paths` が無い: パスでは当てず、セクションを書いた設計書だけを確かめる（止めない） |
| `.ndf/design.json`（キーを足す） | `boundary_paths`: `{"trust": [<パターン>...], "external_input": [<パターン>...]}`。パターンは gitignore の形 | — | 形が違えば設計の検査が止まる |
| `ndf cross-review run`（変更） | 引数は変えない。`--purpose design` のとき基準 7 を出す | ユニットの経路で上限に達したら `stopped`（`cause.kind` は `design_return`）。`outputs.design_return`: `{"rounds": [<ラウンドの番号>...], "findings": [{"id", "round", "reason": "design_gap" か "protect", "safety": <真偽>}]}`。指摘の本文は載せない（#5304 の公開しない欄と同じ） | ほかの終わり方は変えない |
| 停止理由 `design_return`（新設） | — | `exit` は `failed`、`route` は `conductor`、`retry` は無し | — |

設計書のセクションの形は次のとおりである（テンプレートの抜粋）。設計の検査は、見出しと表の列の名前でこの形を読む。

```markdown
## 信頼の境界と失敗の形

### 信頼の境界

| 信頼できない入力 | 実行され得る場所 | 近くにある権限 | 塞ぎ方 | 数え上げで塞ぐ理由 |
| --- | --- | --- | --- | --- |

### 外部の入力

| 外部の入力 | 形を決めた実測（回数と時点） | 境界の時点での振る舞い | 一時的な失敗と続く失敗の区別（知らせるまでの回数） |
| --- | --- | --- | --- |
```

テスト設計には、外部の入力に当たるときだけ `境界の時点の応答をテストの入力に含めるか: <含める（形の出所） / 含めない（理由）>` の 1 行を置く。

## 処理の流れ

ユニットの PR のレビューから設計へ戻り、実装を再開するまでの流れである。

```mermaid
sequenceDiagram
    participant R as cross-review
    participant I as 実装のプラン
    participant C as conductor
    participant D as 設計のプラン
    R->>R: ラウンドごとに設計に関わる指摘を数える
    R-->>I: 2 ラウンド続いた: stopped（design_return）
    I-->>C: プランを止めて戻す
    C->>C: safety で振り分ける（決定 8）
    C->>D: 設計書への追記を設計の PR で通す
    D-->>C: 設計承認ゲートの後、スプリントブランチへマージ
    C->>I: ユニットの実装を再開する
```

設計の検査の判定は次の順に進む。

```mermaid
graph TD
    A[変わった設計書] --> B{触るファイルが<br/>設定のパスに当たる}
    B -->|当たる| C[種類ごとに<br/>セクションと欄を確かめる]
    B -->|当たらない| D{セクションを<br/>書いている}
    D -->|書いている| C
    D -->|書いていない| E[新しい規則は<br/>指摘しない]
    C --> F[欠けを項目に出す]
```

## 決定の記録

### 決定 1: 書き忘れを機械で拾うため、危険を扱う変更を設計書の触るファイルと設定のパスで見分ける

- 質問: リリース・CD・認証情報・未承認のコード・外部の入力を扱う変更を、何で見分けるか（要求仕様の「未決」の 1）
- 選んだ案: 設計書の「設計の結果」の触るファイルを、`.ndf/design.json` の `boundary_paths` のパターンと照らす。当たった種類のセクションと欄を求める。加えて、パスに当たらなくてもセクションを書いた設計書は、書いた表の欄を確かめる。設定は `--base` のとき分岐点のコミットから読み、設計の PR が設定を消して検査を逃れられないようにする。このリポジトリには、CD の workflow・リリースの処理・Git の分離・秘密の行・hook を `trust` に、GitHub・Claude の使用率・HTTP・中継のアダプターを `external_input` に書く
- 理由: 「設計の結果」は必ず書くセクションで、触るファイルは設計の時点で決まっている。危険かどうかを設計者の判断だけに任せると、#5319 のように危険に気づかなかった設計がそのまま通る。どのパスが危険かはプロジェクトごとに違うので、設定で受ける
- 採らなかった案: 要求仕様の「影響」に行を足し、要求の工程で見分ける（要求を書く時点では触るファイルが分からず、要求仕様のテンプレートも変えることになる。要求仕様の「対象範囲」の外）
- 採らなかった案: 設計者がセクションを書いたかだけで見分ける（書き忘れた設計書が検査を通り、受け入れ条件 3 を満たせない）
- 採らなかった案: 要求仕様と設計書の本文の語（「トークン」「CD」など）で見分ける（語の有無は扱う中身と一致せず、誤って当てる・外すが起きる）
- 代償: 設定を書かないプロジェクトでは、パスによる見分けが働かず、セクションを書いた設計書の確かめと設計の PR のレビューだけが残る。パスのパターンの保守がプロジェクトに残る
- 作り方: 自前で作る・ライブラリやサービスを使う
- 比べた候補: LIB1 / STD1 / PRD2
- 根拠: Value 4「どのプロジェクトでもそのまま使える」・Value 3（MVV バージョン 11）。STD1・LIB1

### 決定 2: 欠けを設計承認ゲートの前で止めるため、設計の検査に規則を 2 つ足す

- 質問: セクションと欄の欠けを、どこで止めるか（要求仕様の「未決」の 2）
- 選んだ案: 設計の検査（`ndf records design check`）に規則 `boundary_missing`・`boundary_blank` を足す。設計のプランは今のまま、設計を書いた後と文書のレビューの直しの後にこの検査を打ち、指摘があれば作業 `design-check-fix` の worker が直す。新しい規則は、変わった行に限らず、変わった設計書の全文を見る
- 理由: 設計のプランは既に、この検査が通るまで push と設計承認ゲートへ進まない。規則を足せば、止める場所と直す担当を新しく作らずに済む。欠けは文書全体の性質なので、変わった行だけでは判定できない
- 採らなかった案: 設計の PR の cross-review だけで止める（AI の判断に任せると結果が実行ごとにばらつき、欠けを見落とすと承認ゲートまで進む）
- 採らなかった案: 設計承認ゲートの検査（`progress/gate/checks.py`）に足す（承認の直前で止まると、設計のやり直しと文書のレビューを承認の場から戻すことになる）
- 代償: 作業 `design-check-fix` の worker が、新しい規則の指摘を受けてセクションを書く。worker の作業の説明（`kinds.json`）を直す
- 作り方: 自前で作る
- 比べた候補: STD2 / PRD2
- 根拠: Value 3「同じ手順は毎回同じ結果になる」・Value 1（MVV バージョン 11）。STD2

### 決定 3: 機械で空かを見られるようにするため、セクションを 2 つの表と、テスト設計の 1 行にする

- 質問: 「信頼の境界と失敗の形」と外部の入力の 3 つの欄を、どの形で書かせるか
- 選んだ案: 当たるときだけのセクション「信頼の境界と失敗の形」の下に、表「信頼の境界」（信頼できない入力・実行され得る場所・近くにある権限・塞ぎ方・数え上げで塞ぐ理由の 5 列）と表「外部の入力」（外部の入力・形を決めた実測・境界の時点での振る舞い・一時的な失敗と続く失敗の区別の 4 列）を置く。塞ぎ方の列には、構造で断つ案（例: 未承認の PR を作業場所へ取り出さず、Git のオブジェクトだけで計算する）を先に書く。危ない機能を数え上げて塞ぐ部分があれば、その部分と理由を右の列に書き、構造で断つなら `—` にする。テスト設計には境界の時点の応答をテストの入力に含めるかの 1 行を置く。セクションは「影響と危険」の前に置く
- 理由: 表の列なら、設計の検査が空の欄を機械で見分けられる。数え上げの理由を独立した列にすると、構造で断つ案を書かずに数え上げだけを書いた行が、レビューで目に付く。「影響と危険」の前に置くのは、承認する人が決定を読んだ後に危険の洗い出しを読めるようにするためである
- 採らなかった案: 外部の入力の 3 つの欄を「入出力のコントラクト」に足す（「入出力のコントラクト」は呼び出される約束を変えるときだけ書くセクションで、外部の API を読むだけの変更では書かれない）
- 採らなかった案: 自由記述の段落で書かせる（空か、何が欠けたかを機械で示せない。受け入れ条件 3・5）
- 採らなかった案: 塞ぎ方を「構造で断つ案」と「選んだ案」の 2 列に分ける（構造で断つときは同じ値を 2 回書く。数え上げを選んだときだけ理由が必要なので、理由の列だけを足す）
- 代償: 当たる設計書は表を 1〜2 つ書く。表の列の名前を変えると検査が読めなくなるので、列の名前は検査と同じ定数を手順書が参照する
- 根拠: Value 3・Value 14（MVV バージョン 11）。STD1・STD2・PRD1・PRD3

### 決定 4: 境界の時点の応答は値を残さず形だけをテストの入力にし、記録のライブラリを使わない

- 質問: 境界の時点の実機の応答を、テストの入力にどう取り込むか（受け入れ条件 6）
- 選んだ案: テスト設計の 1 行で、含めるかと形の出所（実測の日時と、残したキーと型）を書かせる。形はテストのコードで作り物の値から組む
- 理由: 応答の値には利用者の識別子や使用量が入る。公開のリポジトリに実データを置かないため、形（キー・型・欠けるキー）だけを残す
- 採らなかった案: HTTP の往復を記録して再生するライブラリ（vcrpy）で応答を残す（値をそのまま残し、消し忘れた値が公開のリポジトリに入る。P4）
- 代償: 形を手で書き起こすので、実機の形が変わっても自動では追随しない。追随は実測の回数と時点の欄でレビューが見る
- 作り方: 自前で作る
- 比べた候補: LIB3 / PRD3
- 根拠: Value 17「公開を前提に、値を置かない」・P4（MVV バージョン 11）。LIB3

### 決定 5: 設計の PR で抜けを指摘させるため、設計の PR にだけ基準 7 と境界の時点の注記を出す

- 質問: 設計の PR のレビュー担当に、抜け（危険・並行・失敗からの戻り・境界の時点）をどう指摘させるか
- 選んだ案: `review-criteria.json` に設計の PR だけの基準 7「設計どおりに実装すると、信頼できない入力・並行・失敗からの戻り・境界の時点のどれかの扱いが抜ける」を足す。あわせて「定期的に必ず来る境界の時点（使用率の窓の切り替わり・トークンの更新・日付の変わり目など）は、まず起きない条件に含めない」の注記を、書かないものの行の後に出す。`criteria_lines`・`reviewer_block`・`fixer_block` に設計の PR かの引数を足し、起動の設定の `every_section` を渡す。判定役の指示にも基準 7 の起きる結果（設計どおりに実装したときに何が漏れるか・止まるか）を足す
- 理由: 起動の設定は設計の PR を既に見分けているので、その値で基準を切り替えればコードの PR の指示は変わらない。境界の時点は 5 時間に 1 回のように必ず来るので、「まず起きない条件」と読まれて外れると #5381 と同じ抜けが残る
- 採らなかった案: 基準 4 の文を広げる（基準 4 はコードの PR にも出るので、コードの PR の基準が変わる。受け入れ条件 9）
- 採らなかった案: プロジェクトの重点（`.ndf/review.json` の `focus`）に書く（プロジェクトごとの設定で、NDF を使うほかのプロジェクトに届かない）
- 代償: 設計の PR のレビュー担当と修正担当への指示が 2 行長くなり、呼び出しごとの token が増える
- 作り方: 自前で作る・標準に倣う
- 比べた候補: STD1 / STD2 / PRD2
- 根拠: Value 7「不具合が根本原因から直される」・Value 2（MVV バージョン 11）。STD2・PRD2

### 決定 6: 抜けの塞ぎ続けを拾うため、設計の不足と保護の種類の付いた指摘を数え、2 ラウンドを上限の表に固定する

- 質問: 「設計に関わる指摘」を何で数え、2 ラウンドを設定で変えられるようにするか（要求仕様の「未決」の 3）
- 選んだ案: ラウンドで新しく出た指摘のうち、次のどれかに当たるものを「設計に関わる指摘」と数える。(1) 修正担当が設計の不足（`design_gap`）として返した指摘。(2) 設計の不足を例外として人に問う区分へ移した指摘（出所 `design_gap`。#5304 の決定 6）。(3) 保護の種類（`protect`）が付いた指摘。前のラウンドから持ち越した指摘は数えない。このような指摘が 1 件以上出たラウンドが続いて 2 に達したら引き金とする。2 は上限の表 `cross-review.design-return-rounds` に置き、プロジェクトの設定では変えない
- 理由: #5319 では、修正担当が保護に関わる指摘を直せる指摘として 1 つずつ塞ぎ、設計の不足としては返らなかった。設計の不足だけを数えると、この形を拾えない。保護の種類は相手役か判定役が付ける値で、修正担当の申告を待たずに機械で数えられる。持ち越しを数えないのは、同じ指摘が未解決のまま残るだけで引き金が引かれないようにするためである
- 採らなかった案: 設計の不足だけを数える（修正担当が直し続けた #5319 の形を拾えない）
- 採らなかった案: 修正担当が直した指摘に、設計の決定に当たるかを申告させて数える（申告は修正担当の判断で、実行ごとにばらつく）
- 採らなかった案: ラウンドの数を `.ndf/review.json` で変えられるようにする（変えたい利用者がまだいない。後から上限の表を設定から読む形に足せる）
- 代償: 設計に関係しない保護の指摘（ログに秘密を出す 1 行など）が 2 ラウンド続いても設計へ戻る。戻った後の設計書への追記は小さく済むが、設計承認ゲートを 1 回通る
- 作り方: 自前で作る
- 比べた候補: PRD2 / PRD3
- 根拠: Value 3・Value 9「後から足せる土台に留める」（MVV バージョン 11）。PRD2

### 決定 7: ユニットの PR への積み増しを止めるため、cross-review が終わり方 `design_return` で止め、conductor は #5304 の設計のやり直しで戻る

- 質問: 引き金が引かれたとき、だれが何を止め、どの流れで設計へ戻るか
- 選んだ案: ユニットの経路（レビューの範囲の指示 `NDF_UNIT_FILE` があるとき）の `ndf cross-review run` が、引き金の後は次のラウンドを始めず、`stopped`（`design_return`）と `outputs.design_return` を返す。停止理由の表に `design_return`（`route` は `conductor`）を足す。実装のプランはこの停止理由にルートを持たないので、プランは止まって conductor へ戻る。conductor は手順書に従い、#5304 の「同じバージョンで直す不足」の流れで、今の Issue の設計書に追記する設計の PR を作り、設計のプラン（cross-review は `--purpose design`）と今ある設計承認ゲートを通してスプリントブランチへマージし、ユニットの実装のプランを再開する。設計の PR とユニットの PR はブランチが別なので、ユニットの PR には直しを積まない
- 理由: 機械で止めれば、conductor が結果を読む前にラウンドが進んで直しが積まれることが無い。戻り方は #5304 が設計承認ゲートを通す流れとして既に決めているので、引き金だけを足せば新しい承認の工程は増えない（受け入れ条件 11）
- 採らなかった案: conductor が cross-review の結果を読んで数える（手順の判断が実行ごとにばらつき、数える前にレビューが次のラウンドへ進む）
- 採らなかった案: 設計の追記だけを見る新しい承認ゲートを作る（承認ゲートの種類を増やす。受け入れ条件 11）
- 採らなかった案: スプリントの PR（ユニットでない PR）でも止める（スプリントの PR は全ユニットのまとめで、止めると全ユニットの出荷が止まる。要求の対象はユニットの PR である）
- 代償: 戻るたびに設計承認ゲートを 1 回通る。pace が `normal` のプロジェクトでは人の承認を待つ
- 根拠: Value 3・Value 1「人の判断を、読み切れる量の大事な所だけにする」（MVV バージョン 11）

### 決定 8: 危険を残したまま出さないため、安全に関わる抜けは今のバージョンで直し、判定は cross-review の結果の `safety` で決める

- 質問: 見つかった設計の抜けを直すバージョンを、何で振り分けるか
- 選んだ案: `outputs.design_return` の指摘ごとに `safety` を載せる。真にするのは、指摘の行に保護の種類（`protect`）か C・P の番号（`mvv`）があるときで、要求仕様の前提 2 の範囲と同じである。conductor の手順書は次のとおり振り分ける

  | 抜けの種類 | 直すバージョン | 扱い |
  | --- | --- | --- |
  | 安全に関わる（`safety` が真） | 今のバージョン。稀な経路でも次へ回さない | 設計書への追記に記録し、設計承認ゲートを通して直す |
  | 安全に関わらず、利用者が普通に通る経路 | 今のバージョン | #5304 の決定 7 のまま |
  | 安全に関わらない端（古い Git のバージョンでだけ起きるものなど） | 後の PATCH | 別の Issue（ラベル `design-gap`）として起票し、ユニットの PR では直さない |

- 理由: #5304 の基準「利用者が普通に通る経路か」だけでは、権限の外の操作を許す稀な経路が次のバージョンへ回りうる。安全かどうかを conductor の判断にすると見落としが残るので、相手役か判定役が付けた行の値から機械で決める
- 採らなかった案: すべての抜けを今のバージョンで直す（安全に関わらない端の直しでリリースが止まる）
- 採らなかった案: #5304 の基準のまま振り分ける（安全に関わる稀な経路の抜けが、直されずに利用者へ届く）
- 代償: 値が付かなかった安全の抜けは、conductor が読んで気づいたときだけ今のバージョンへ回る。手順書に、起票の前に安全に関わらないかを読むことを書く（#5304 の決定 6 の代償と同じ）
- 根拠: Value 7「人を害する・秘密・利用者のデータ・戻せない操作に関わる指摘は、効率に寄与しなくても直される」・Value 5（MVV バージョン 11）

### 決定 9: 層をまたぐ重複を実装の前にまとめるため、同じ処理を書く層の数を測り、3 以上でまとめる

- 質問: プレリファクタリングで「複数の層」を何層からとするか（要求仕様の「未決」の 4）
- 選んだ案: 実装計画を書くときに、詳細設計書のモジュールマップで分かれたディレクトリのうち、同じ処理（同じ判定・同じ照合・同じ組み立て）を書く見込みのものを数える。3 以上なら、共有する部品をまとめる変更を別の PR として先に通す。準備の行には `同じ処理を書く層 <数>（<処理の名前>: <層の一覧>）` を書く
- 理由: 重複が 3 か所になった時点でまとめる経験則（Rule of Three）が広く使われており、2 か所では抽象を早く作りすぎる。#5319 では 4 層に同じ処理を書き、最後の cross-refactoring でまとめた
- 採らなかった案: 2 層からまとめる（呼び出す側と呼ばれる側の 2 か所に同じ確かめを置く形はよくあり、早すぎる抽象で誤った境界を作る）
- 採らなかった案: 4 層からまとめる（#5319 の形にしか当たらず、3 層の重複を最後の cross-refactoring まで残す）
- 代償: 層の数は詳細設計書を読んだ人が数えるので、機械では確かめない。cross-review が実装計画の準備の行を読む
- 根拠: Value 11「重複と冗長が無い」・Value 10（MVV バージョン 11）。STD3

## 影響と危険

- **働く範囲**: 利用先のリポジトリでも働く。設計の検査の新しい規則、設計の PR の基準 7、ユニットの経路の `design_return` は、NDF を使うすべてのプロジェクトに届く
- **プロジェクトごとに違うもの**: 危険を扱うパスは設定（`.ndf/design.json` の `boundary_paths`）で受ける。設定が無ければパスでは当てない
- **この設計書自身の危険**: 触るファイルは設計の検査・cross-review の指示の組み立て・手順書・設定で、リリース・CD・認証情報・未承認のコード・外部の入力のどれも扱わない。cross-review は未承認のコードを読むが、この変更はその読み方と実行のしかたを変えない。そのため、この設計書には「信頼の境界と失敗の形」のセクションを置かない
- **当たるモード**: 設計書のセクションと設計の検査は `standard`・`legacy-refactor`（設計書を書くモード）。設計へ戻る流れはユニットの PR を持つ `standard`。`light`・`operation`・`documentation` は変わらない
- **#5304 の実装との順序**: この変更は #5304 の見送りの区分と設計のやり直しの流れを読む。#5304 が main へ入る前に実装を始めると、数える値（`design_gap`）が無い。実装計画で、#5304 のマージを最初のタスクの前提に置く
- **同じファイルを触る別の変更**: `criteria_decide.py`・`finish_decide.py`・`review-criteria.json`・`kinds.json`・`parallel.md`・`agent-layers.md` を #5304 も変える。#5304 のマージの後に、その形の上で変える
- **書きかけの設計書**: この変更のリリースの後に `--base` で検査される設計書は、パスに当たれば新しいセクションが必要になる。書き足すのは作業 `design-check-fix` の worker である
- **設定のパスが広すぎるとき**: `external_input` のパスにアダプター全体を書くと、外部の入力を扱わない変更でも表が必要になる。このリポジトリでは、外部の応答を読むファイルだけを挙げる

### 代表のリポジトリでの振る舞い

| 代表のリポジトリ | 設定の要点 | 直した後に起きること | この種類で扱えなくなること |
| --- | --- | --- | --- |
| Web サービス | テストと CI を持ち、ユニットの PR に cross-review を掛ける | `boundary_paths` を書けば、認証や外部の API を触る設計書にセクションが必要になる。設計の PR に基準 7 が出る。ユニットの PR で設計に関わる指摘が続けば設計へ戻る | 無し |
| モバイルアプリ | ストアへの提出を CD で行う | Web サービスと同じ。提出の workflow を `trust` に書ける | 無し |
| 業務文書だけ | モード `documentation` で設計書を書かない | 変わらない（設計書もユニットの PR も無い） | 無し |

### このリポジトリだけの事情

| 値 | 置く所 | 持つ Issue |
| --- | --- | --- |
| 危険を扱うパス（CD の workflow・リリースの処理・Git の分離・秘密の行・hook・外部の応答を読むアダプター） | `.ndf/design.json` の `boundary_paths` | #5357 |

## 用語

| 用語 | 意味 | 用語集への反映 |
| --- | --- | --- |
| 信頼の境界と失敗の形 | 危険を扱う変更の設計書に置くセクション。信頼できない入力・実行され得る場所・近くにある権限・塞ぎ方と、外部の入力の実測・境界の時点・一時的な失敗と続く失敗の区別を書く | 追加（`ndf-design`） |
| 境界の時点 | 外部の入力の値が切り替わる、定期的に必ず来る時点（使用率の窓の切り替わり・トークンの更新・日付の変わり目など）。まず起きない条件には含めない | 追加（`ndf-design`） |
| 危険を扱う変更 | 設計書の触るファイルが `.ndf/design.json` の `boundary_paths` に当たるか、「信頼の境界と失敗の形」のセクションを書いた変更 | 追加（`ndf-design`） |
| 設計へ戻る | ユニットの PR で設計に関わる指摘が続いたときに、cross-review がレビューを止め、conductor が設計書への追記を設計の PR として通してから実装を再開すること（終わり方 `design_return`） | 追加（`ndf-cross-review`） |

## テスト設計

| 受け入れ条件・不変条件 | どの振る舞いで縛るか | どう壊したら落ちるべきか |
| --- | --- | --- |
| 1・2 | テンプレートの「信頼の境界」の表をそのまま埋めた設計書が、`trust` に当たるとき検査を通る | 検査が読む列の名前とテンプレートの列の名前を食い違わせると落ちる |
| 3・I1 | `trust` のパスに当たる触るファイルを持ち、セクションが無い設計書で `boundary_missing` が出て `stopped`（`check_failed`）になる。欄が空の行しか無いと `boundary_blank` が出て、項目の `text` に欄の名前が入る | 全文でなく変わった行だけを見るように壊すと落ちる。設定を作業場所から読むように壊し、作業場所の設定から `boundary_paths` を消すと検査が通ってしまい落ちる |
| 4・5・I2 | `external_input` に当たる設計書で、3 つの欄のどれかが空なら `boundary_blank` が出て空の欄の名前が入る | 欄の 1 つを確かめないように壊すと落ちる |
| 6・I2 | `external_input` に当たる設計書で、テスト設計に含めるかの行が無いと `boundary_missing` が出る | テスト設計の行を確かめないように壊すと落ちる |
| 7 | `every_section` が真の起動で、相手役・修正担当・判定役の指示に、表の基準 7 の文と境界の時点の注記が入る | 引数を渡さないように壊すと落ちる |
| 8 | 同じ起動の指示で、境界の時点の注記が書かないものの行の後に入る | 注記を外すと落ちる |
| 9 | `every_section` が偽の起動の指示が、表の基準 1・2・4 と重点・MVV・文書の基準だけを持ち、基準 7 を持たない | コードの PR にも基準 7 を出すように壊すと落ちる |
| 10・I3 | ユニットの経路で、設計に関わる指摘が新しく出たラウンドが 2 つ続くと、3 つ目のラウンドを始めずに `stopped`（`design_return`）を返す。間に該当の無いラウンドがあれば数え直す。持ち越しの指摘だけのラウンドは数えない。ユニットでない経路では止めない | 持ち越しを数えるように壊すと落ちる。続いた数でなく合計で数えるように壊すと落ちる |
| 11 | `design_return` の後の流れは手順書と今ある設計のプランを使い、承認ゲートの種類の表（`progress/model.py`）は変わらない | 機械のテストは置かない。承認ゲートの種類を足すと、今の承認ゲートのテストが落ちる |
| 12・13・I4 | `outputs.design_return` の指摘ごとの `safety` が、`protect` か C・P の番号があるときだけ真になる | `safety` を修正担当の返した値から読むように壊すと落ちる。`Value 5` のような MVV の項目で真にすると落ちる |
| 14 | 機械のテストは置かない（実装計画の準備の行の値は人と cross-review が読む）。リリースの後の手動確認で、最初の `standard` の実装計画の準備の行に層の数が書かれたかを見る | — |
| 15 | パスに当たらず、セクションも無い設計書は、今と同じく `unnamed_redline` だけで判定され、指摘の数が変わらない | 当たらない設計書にもセクションを求めるように壊すと落ちる |
| 16 | 設計文書の名前（`issues/issue-<番号>-design*.md`）でないファイル（`light` の受け入れ条件のファイルなど）は、今と同じく `--base` の検査の対象にならない | 設計文書の名前の規則（`issue_docs.DESIGN_FILE`）の外のファイルにも新しい規則を当てると落ちる |

## 設計の結果

| 課題 | 扱い | 統合先 | 触るファイル |
| --- | --- | --- | --- |
| #5357 | 実装する | — | `plugins/ndf/skills/design/references/design-template.md`、`plugins/ndf/skills/design/references/trust-boundary.md`（新設）、`plugins/ndf/skills/design/references/deliverables.md`、`plugins/ndf/skills/design/SKILL.md`、`plugins/ndf/src/ndf/domains/records/design_boundary_rules.py`（新設）、`plugins/ndf/src/ndf/domains/records/design_check.py`、`plugins/ndf/src/ndf/core/design_results.py`、`plugins/ndf/contracts/schemas/ndf-settings/design.schema.json`（新設）、`plugins/ndf/contracts/schemas/io/records.result.schema.json`、`plugins/ndf/docs/contracts/ndf-settings.md`、`plugins/ndf/docs/contracts/commands.md`、`plugins/ndf/contracts/worker/kinds.json`、`.ndf/design.json`、`plugins/ndf/contracts/data/review-criteria.json`、`plugins/ndf/src/ndf/domains/crossreview/criteria_decide.py`、`plugins/ndf/src/ndf/domains/crossreview/reviewing.py`、`plugins/ndf/src/ndf/domains/crossreview/fixer.py`、`plugins/ndf/src/ndf/domains/crossreview/verify.py`、`plugins/ndf/src/ndf/domains/crossreview/design_return_decide.py`（新設）、`plugins/ndf/src/ndf/domains/crossreview/finish_decide.py`、`plugins/ndf/src/ndf/domains/crossreview/drive.py`、`plugins/ndf/src/ndf/domains/crossreview/outputs.py`、`plugins/ndf/contracts/causes/design_return.json`（新設）、`plugins/ndf/contracts/limits/cross-review.design-return-rounds.json`（新設）、`plugins/ndf/contracts/schemas/io/cross-review.result.schema.json`、`plugins/ndf/skills/cross-review/SKILL.md`、`plugins/ndf/skills/cross-review/docs/03-rounds-and-tests.md`、`plugins/ndf/skills/development-workflow/references/parallel.md`、`plugins/ndf/skills/development-workflow/references/agent-layers.md`、`plugins/ndf/skills/implementation-plan/references/pre-refactoring.md`、`plugins/ndf/skills/implementation-plan/SKILL.md`、`docs/glossary/glossary.json`、`docs/glossary.md`、`docs/glossary/ndf-design.md`、`docs/glossary/ndf-cross-review.md`、`plugins/ndf/tests/domains/records/test_design_check.py`、`plugins/ndf/tests/domains/records/test_design_boundary_rules.py`（新設）、`plugins/ndf/tests/core/test_design_results.py`、`plugins/ndf/tests/domains/crossreview/test_crossreview_criteria.py`、`plugins/ndf/tests/domains/crossreview/test_crossreview_finish.py`、`plugins/ndf/tests/domains/crossreview/test_crossreview_design_return.py`（新設） |

## 人へ残す判断

| 判断 | 当たるレッドライン | なぜ当たるか |
| --- | --- | --- |
| このリポジトリの `.ndf/design.json` に、危険を扱う変更を見分けるパス（`boundary_paths`）を書く | C7 | 利用者の設定（`.ndf/`）を書き換える。承認の工程は足さず、この変更を含む PR が通る設計承認ゲートとリリース承認ゲートで人が見る |

## 未確認のまま残ること

| 項目 | 内容 |
| --- | --- |
| 設計へ戻る回数と、戻った後のレビューのラウンド | 戻ったことでユニットの PR のラウンドとコミットが #5319（コミット 192 件・ユニットの PR 1 本で 8 ラウンド）より減るかは、リリースの後に最初に危険を扱う `standard` の変更で、ユニットの PR のラウンドの数と戻った回数を数えて分かる |
| 保護の指摘で戻りすぎないか | 決定 6 の数え方で、設計に関係しない保護の指摘による戻りが起きるかは、リリースの後の最初の 3 スプリントで `design_return` の指摘の内訳を読んで分かる |

## 外部の調査

| 種類 | 調べるか | 理由 |
| --- | --- | --- |
| 標準・仕様 | 調べる | 設計の時点の脅威の洗い出しと、重複をまとめる時期に、広く使われている形がある |
| 主要な製品 | 調べる | 未承認のコードを扱う CI と、外部の API の一時的な失敗を、主要な製品がどう扱っているかを比べる |
| ライブラリとサービス | 調べる | パスの照合・脅威の洗い出し・応答の記録に、使える既存のライブラリがある |

### 標準・仕様

| # | 標準・仕様 | 何を定めているか | 設計への反映 | 出典 |
| --- | --- | --- | --- | --- |
| STD1 | OWASP Threat Modeling Cheat Sheet | 脅威の洗い出しで、信頼の境界・データの流れ・データの置き場・外部の主体を明らかにする。データの信頼の水準が変わる所が信頼の境界である | 表「信頼の境界」の列（信頼できない入力・実行され得る場所・近くにある権限）にした（決定 3） | https://cheatsheetseries.owasp.org/cheatsheets/Threat_Modeling_Cheat_Sheet.html （2026-12-07） |
| STD2 | NIST SP 800-218 SSDF v1.1 の PW.1 | 設計の時点でセキュリティの要件と危険を洗い出し、脅威のモデルなどで評価し、設計で扱う（secure by design）。要件を緩めたときは理由を残す | 設計の検査で止め（決定 2）、設計の PR のレビューで抜けを見る（決定 5）。数え上げで塞ぐ理由の列（決定 3） | https://nvlpubs.nist.gov/nistpubs/specialpublications/nist.sp.800-218.pdf （2026-12-07） |
| STD3 | Rule of Three（Don Roberts の経験則。Martin Fowler『Refactoring』が紹介） | 同じことを 3 度目にするときにまとめる。2 か所でまとめると誤った抽象を選びやすい | プレリファクタリングの閾値を 3 層にした（決定 9） | https://en.wikipedia.org/wiki/Rule_of_three_(computer_programming) （2026-12-07） |

### 主要な製品

| # | 製品 | どう解いているか | 設計への反映 | 出典 |
| --- | --- | --- | --- | --- |
| PRD1 | GitHub Actions（`pull_request_target` の安全な使い方、GitHub Security Lab） | 権限のある文脈で未承認の PR のコードを取り出すことを危険とし、取り出さない構成（`pull_request` を使う・成果物をデータとして扱う）を勧める | 塞ぎ方の列で、構造で断つ案を先に書かせる（決定 3） | https://securitylab.github.com/research/github-actions-preventing-pwn-requests （2026-12-07）、https://docs.github.com/en/actions/reference/security/securely-using-pull_request_target （2026-12-07） |
| PRD2 | Microsoft SDL（Perform secure design review and threat modeling） | 設計の時点で脅威のモデルを作り、リリースの前に正確さと網羅を設計レビューで確かめる。後から足すより設計で扱うほうが安い | 設計の PR の基準 7（決定 5）と、実装中に抜けが続いたら設計へ戻る流れ（決定 6・7） | https://www.microsoft.com/en-us/securityengineering/sdl/practices/secure-by-design （2026-12-07） |
| PRD3 | AWS Builders' Library（Timeouts, retries, and backoff with jitter） | 一時的な失敗は再試行で乗り越え、再試行の回数に上限を置く。再試行してよい失敗と、してはいけない失敗を分ける | 表「外部の入力」の、一時的な失敗と続く失敗の区別と知らせるまでの回数の列（決定 3・4） | https://aws.amazon.com/builders-library/timeouts-retries-and-backoff-with-jitter （2026-12-07） |

### ライブラリとサービス

| # | 候補 | バージョン | ライセンス | 最後のリリースの日付 | 終了のアナウンス | 要件を満たすか | 出典 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| LIB1 | pathspec | 1.1.1（NDF が既に依存） | MPL-2.0 | 2026-04-27 | 無し | 満たす。gitignore の形のパターンで、触るファイルを危険のパスと照らせる（決定 1） | `plugins/ndf/pyproject.toml`・`.venv` の `pathspec-1.1.1.dist-info/METADATA`、https://pepy.tech/project/pathspec （2026-12-07） |
| LIB2 | OWASP pytm | 1.3.1 | MIT | 2024-04-25 | 無し | 満たさない。構成を Python で書いて脅威を生成する道具で、Markdown の設計書の欄が空かを確かめる用途に合わない | https://pyup.io/packages/pypi/pytm/ （2026-12-07）、https://owasp.org/www-project-pytm/ （2026-12-07） |
| LIB3 | vcrpy | 9.2.0 | MIT（Gentoo の ebuild は Apache-2.0 と記載し、食い違う） | 2026-10-25（PyPI の証明の日付） | 無し | 満たさない。応答の値をそのまま記録するので、形だけを残す要件と、公開のリポジトリに値を置かない要件に合わない（決定 4） | https://pypi.org/project/vcrpy/ （2026-12-07）、https://vcrpy.readthedocs.io/en/latest/advanced.html （2026-12-07） |

### 確かめられなかったこと

| 対象 | 試した手段 | 結果と理由 |
| --- | --- | --- |
| OWASP Threat Modeling Cheat Sheet・NIST SP 800-218・Builders' Library の本文 | Web 検索（ページの取得の手段が無い） | 検索結果の抜粋で確かめた。本文の全文は読んでいない |
| vcrpy の最新のバージョン | Web 検索「pypi vcrpy latest version 2026 license」 | PyPI の表示は 9.2.0、Snyk は 8.3.0 と食い違う。どちらが今の値かは確かめていない |

調べた量: 候補 9 件・取得の試み 11 回。
