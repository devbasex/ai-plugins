# cross-review のラウンドの上限をプロジェクトの設定で変え、延長枠切れで止まった工程を利用者の回答で続ける仕組み（#5120）

cross-review のラウンドの上限は 3 つの値で決まる。設計 PR の通常ラウンド・それ以外の通常ラウンド・予備延長枠の基本の大きさである。既定の値は `plugins/ndf/contracts/limits/` が持ち（設計 PR 5・それ以外 10・延長 15）、プロジェクトは `.ndf/review.json` の `limits` で 3 つとも変えられる。設計 PR のドキュメントレビューが予備延長枠を使い切って止まったときは、`ndf progress` が続け方の選択肢を結果に載せ、conductor が利用者に問い、`ndf progress recover` が回答を記録して設定の書き換えと工程の操作まで行う。

操作と判定の手順は Skill が正である。この文書には、手順書に載せない次の内容を置く。

- 常に成り立つ条件
- そう決めた理由
- テストの観点

| 知りたいこと | 正の文書 |
| --- | --- |
| 設定の 3 つのキーの書き方・既定・`--max-rounds` との関係・延長枠切れで続ける操作 | [SKILL.md](../../plugins/ndf/skills/cross-review/SKILL.md)・[03-rounds-and-tests.md](../../plugins/ndf/skills/cross-review/docs/03-rounds-and-tests.md) |
| `.ndf/review.json` のキーの一覧（スキーマから生成） | [ndf-settings.md](../../plugins/ndf/docs/contracts/ndf-settings.md) |
| 止まった工程の続け方を利用者に問う手順 | [progress-tracking の SKILL.md](../../plugins/ndf/skills/progress-tracking/SKILL.md) の「延長ラウンドを使い切って止まった工程の続け方」・[approval-answer.md](../../plugins/ndf/skills/development-workflow/references/approval-answer.md) |
| 上限を区分ごとに数える決まり | [cross-review-round-pools.md](cross-review-round-pools.md) |
| 通常・延長ラウンドと責了の元の決まり | [cross-review-bounded-rounds.md](cross-review-bounded-rounds.md) |
| 既定の値を決めたときの集計 | [cross-review-round-limits-evidence.md](cross-review-round-limits-evidence.md) |

## 概要

```mermaid
graph TD
    R[".ndf/review.json の limits<br>design_rounds・code_rounds<br>extension_rounds"] --> S["settings.read_settings<br>書かれない値に既定を入れる"]
    D["contracts/limits の既定<br>設計 5・それ以外 10・延長 15"] --> S
    S --> C["cli._run_config<br>通常ラウンドだけ --max-rounds を優先"]
    C --> P["RunConfig<br>max_rounds・extension_rounds"]
    P --> L["drive._plan・_rounds_from<br>区分ごとにラウンドを数える"]
    L -->|"延長枠切れ（no_extension_round）"| F["ndf progress の失敗の結果<br>metrics.recovery"]
    F --> Q["conductor が利用者に問う"]
    Q --> V["ndf progress recover<br>記録 → 設定の書き換え → 工程の操作"]
```

スプリントの工程は `ndf cross-review run` に `--max-rounds` を渡さない。起動したレビューが元の clone（worktree を作ったメインディレクトリ）の `.ndf/review.json` を読むので、工程のレビューはすべて設定の値で回る。

## 用語

通常ラウンド・延長ラウンド・予備延長枠・ラウンドの区分・責了の定義は、用語集の [NDF の cross-review](../glossary/ndf-cross-review.md) にある。この文書は定義を写さない。

| この文書で使う語 | 意味 |
| --- | --- |
| 元の clone | worktree を作ったメインディレクトリ。`read_settings` は、レビューを worktree から起動しても、ここの `.ndf/review.json` を読む |
| 延長枠切れ | 延長ラウンドが要るのに予備延長枠が残らず、ラウンドを足さずに `incomplete`（欠けの種類 `no_extension_round`）で止まること |
| 続けるのに要る値 | 延長枠切れの区分で、延長ラウンドを 1 回始めるのに要る `extension_rounds` の最小値 |
| 変更要求による加算 | 既定の区分（`--round-pool` を省いた起動）に限り、予備延長枠へ足す承認ゲートの変更要求の回数。`--gate-rejections` と状態に記録済みの回数の大きい方。名前付きの区分では 0 |

## 背景

これまで 3 つの上限は NDF の中の固定の値（設計 PR 3・それ以外 4・延長 2）で、実績の根拠が無く、プロジェクトから変える手段も無かった。延長ラウンドの値は `drive` が契約の既定を直接読み、手で打つ `--max-rounds` でも変えられなかった。`.ndf/review.json` の `limits.rounds` は検証されるだけで、どこからも読まれていなかった。その結果、複数の文書を載せる設計 PR が上限を使い切って止まり（ https://github.com/devbasex/ai-plugins/issues/5120 ）、止まった工程は欠けを結果に載せるだけで、誰が利用者に判断を求めるかが決まっていなかった。

既定の値は、過去のレビューの記録に規則を当てて決めることにした。ただし、公開リポジトリ 2 つの記録では件数が規則の下限に届かなかった。そこで、利用者の決定（2026-12-02）により多めの初期値（設計 5・それ以外 10・延長 15）を置き、集計を取り直して絞ることにした。2026-12-03 の取り直しでは規則が値を出したが、記録の回数がこれまでの上限で頭打ちになっていたため、利用者の回答で初期値を保った。経緯と数は [cross-review-round-limits-evidence.md](cross-review-round-limits-evidence.md) にある。規則の直しは https://github.com/devbasex/ai-plugins/issues/5183 が扱う。

## 対象範囲

- 含む: `.ndf/review.json` の `limits` の 3 つのキーと検証、既定の値と移行用の上限、`--max-rounds` との優先、延長枠切れの事前の判定と停止の文・欠け、設計 PR のドキュメントレビュー（`design-pr-review`）の延長枠切れで続け方を問う仕組み（`metrics.recovery`・`ndf progress recover`）、実績の集計スクリプト
- 含まない: 区分の数え方（[cross-review-round-pools.md](cross-review-round-pools.md)）、`limits.seconds`・`limits.usd` で止めること（今も読むだけ）、延長枠切れをレビューのステップでその場で止めるプランの変更、次の 4 つの問い方。「そのまま通過とする」を選べること、続け方 A を載せられない停止で C と D だけを問うこと、対象外の停止で問うこと、Factory の実行（`NDF_FACTORY_RUN`）で回答を返す経路

## 仕様

### 構成要素と責務

パスの起点は `plugins/ndf/src/ndf/` である。

| 構成要素 | 責務 |
| --- | --- |
| `domains/crossreview/criteria_decide.py` | `ProjectLimits`（`design_rounds`・`code_rounds`・`extension_rounds`・`seconds`・`usd`）と `project_limits_of` の検証。キー名の並びは定数 `ROUND_KEYS` |
| `domains/crossreview/settings.py` | `_with_defaults` が書かれない値に契約の既定を入れる。`RunConfig.extension_rounds` を持つ。`legacy_max_rounds` が 11.0.54 までの状態の移行の上限を読む |
| `domains/crossreview/cli.py` | `_run_config` が `max_rounds` と `extension_rounds` を決める。`_ready`・`_state_session` が移行の上限を渡す |
| `domains/crossreview/drive.py` | `_plan` が `cfg.extension_rounds` を予備延長枠の基本の大きさにする。`_rounds_from` が始めに延長枠切れを判定し、`_no_reserve` が停止の文と欠けの材料を組む |
| `domains/crossreview/rounds_decide.py` | `unreviewed_fix`・`fixed_critical`・`reserve_short`・`required_extension`・`no_reserve_detail`（純粋な処理） |
| `domains/crossreview/finish_decide.py` | 延長枠切れの欠けの名前に続けるのに要る値を入れ、未レビューの修正の欠けと、未解決の指摘の欠けの `severity` を載せる |
| `contracts/review_gaps.py` | 欠けの種類と名前の語（`no_extension_round`・`extension_rounds>=`・`unreviewed_fix` など）と、問い合わせの区分 `ndf-ask:redline:C7`。cross-review と工程の層の両方が読む |
| `progress/run_failed.py` | `recovery_target`（対象の停止か）・`recovery_of`（`metrics.recovery` を組む）・`Restart`・`recovery_reason`・`pending_command`・`_well_formed_gaps`（`severity` も写す） |
| `progress/run.py` | `_failed_report` が `next` と `wait` の失敗の結果に `metrics.recovery` を載せる |
| `progress/recover.py` | `ndf progress recover` の本体（`run_recover`）、設定の状態の判定（`settings_state`）、設定の書き換え（`write_extension_rounds`）、選択肢の材料の収集（`recovery_metrics`） |
| `progress/folding.py` | 事象 `recovery_answered`・`recovery_applying`・`recovery_applied` を停止ごとに読む（`recovery_records`） |
| `contracts/result.py` | `carry_cwd` が `metrics.recovery` の `choices` と `pending` のコマンドにも `--cwd` を足す |
| `experimental/ndf/cross_review_rounds.py`（リポジトリの根から） | 状態ファイルから設計側・実装側のラウンド数の分布を数え、規則の値を出す実験版 |

### 常に成り立つ条件

| 番号 | 条件 |
| --- | --- |
| L1 | 3 つの既定の数は `contracts/limits/` の契約のファイルだけが持つ。コードもテストも数を文字列リテラルで重ねない |
| L2 | `read_settings` の後の `ReviewSettings.limits` は 5 つの値がすべて埋まっている。`drive` は設定も契約も読まず、`RunConfig` の値だけを使う |
| L3 | 通常ラウンドは `--max-rounds` があればその値、無ければ設計 PR（`--purpose design`）は `design_rounds`、それ以外は `code_rounds`。延長ラウンドは `--max-rounds` の有無によらず設定の値か既定 |
| L4 | `.ndf` か `review.json` がシンボリックリンクなら `limits` を読まず既定を使い、警告 `limits_ignored` を出す。レビューされる PR が自分の上限を上げられないようにするためである。リンク切れ・JSON でない・既存の項目の検査エラーは、リンクでも `invalid` で止まる |
| L5 | 3 つのキーの値が 1 以上の整数値でなければ、相手役を起動する前に `stopped`・`invalid` で止まる。既定へ黙って置き換えない。止める文に書かれた値を載せない |
| L6 | 11.0.54 までの状態の移行の上限は、設定の値にも新規のレビューの既定にも左右されない（移行用の契約で設計 PR 3・それ以外 4） |
| L7 | 判定待ちのラウンドの再開は、保存した種類（`kind`）と `last` のまま判定する。変えた通常ラウンドの値は、次に計画するラウンドから効く |
| L8 | 延長枠切れの事前の停止は、状態の `rounds` を書き換えず、修正担当・相手役・ラウンドテストのどれも起動しない |
| L9 | 続け方の選択肢を組む対象は、テンプレート `design-pr-review` と欠けの種類 `no_extension_round` の組だけである。対象外なら、プランの記録・元の clone の設定・レビューの起動形式を読まない |
| L10 | 1 つの停止に記録できる回答は 1 つである。同じ回答の再送には 1 回目と同じ成功の結果を返し、違う回答は何も書かずに断る |
| L11 | `extension_rounds` の書き換えは、今の値より大きいときだけ行う。元の clone の外のファイル（リンク先）は書かない |

### 設定の 3 つのキー

`.ndf/review.json`（バージョン 1）の `limits` が受けるキーは次の 5 つである。機械が読む記述は `plugins/ndf/contracts/schemas/ndf-settings/review.schema.json` にある。

| キー | 型・範囲 | 意味 | 省いたとき |
| --- | --- | --- | --- |
| `design_rounds` | 1 以上の整数値 | 設計 PR の通常ラウンドの数 | `cross-review.max-rounds.design`（5） |
| `code_rounds` | 1 以上の整数値 | 設計 PR 以外の通常ラウンドの数 | `cross-review.max-rounds`（10） |
| `extension_rounds` | 1 以上の整数値 | 予備延長枠の基本の大きさ。名前付きの区分ではこの値がそのまま枠になり、既定の区分では変更要求による加算を足す | `cross-review.extension-rounds`（15） |
| `seconds`・`usd` | 正の数 | 読んで検証するだけで、停止には使わない | 契約の既定 |

「整数値」は JSON Schema の `integer` と同じ扱いで、`4` と `4.0` を受けて `4` にし、`4.5` は拒む。

| 止まる設定 | 止める文に載せるもの |
| --- | --- |
| 3 つのキーの値が 0・負・整数でない数・文字列・真偽値 | キーの名前と、1 以上の整数値が要ること |
| 旧版のキー `limits.rounds` | 3 つのキーに置き換えて廃止したことと、移行の手順（元の clone で `ndf settings migrate --root <元の clone>` を打って差分を確かめ、示された `--apply <差分のハッシュ>` で適用する）。キーの名前は改名表 `contracts/data/ndf-settings-renames.json` の行から取る |
| それ以外の知らないキー | 許すキーの一覧だけ。書かれたキーの名前は載せない（キーの位置に誤って貼った認証情報を結果に出さないため） |

これまでの上限に戻したいプロジェクトは、`limits` に `design_rounds: 3`・`code_rounds: 4`・`extension_rounds: 2` を書く。

### どの工程がどの値を使うか

値は起動の目的（`--purpose`）で決まる。工程が既定の起動（`launch_scripts.review_command`）を使う場合の対応は次のとおりである。

| 工程（モード） | 起動の目的 | 通常ラウンドの値 |
| --- | --- | --- |
| 設計工程の設計書のレビュー（`standard` の `design-review`。テンプレートは `document-review`） | `code` | `code_rounds` |
| 設計 PR のドキュメントレビュー（`standard` の `design-pr-review`） | `design` | `design_rounds` |
| 実装 PR のレビュー（`standard`） | `code` | `code_rounds` |
| 文書のレビュー（`documentation` の `docs-review`） | `code` | `code_rounds` |

- `design-review` はステップ名に design が付いても `code_rounds` を使う
- `workflow.launch.review` で起動を差し替えた工程は、実際に渡す `--purpose` で決まる
- 延長ラウンドは、どの工程も `extension_rounds` を使う

### 11.0.54 までの状態の移行の上限

旧い保存先の状態を新しい保存先へ移すとき、移す判定待ちのラウンドが通常か延長か、最後のラウンドか（`last`）を、終えたラウンドの数と上限を比べて決める（`rounds_decide.normalize_legacy`）。この上限には、移行用の契約 `cross-review.legacy-max-rounds.design.json`（3）と `cross-review.legacy-max-rounds.json`（4）を `settings.legacy_max_rounds` で読んだ値を使う。

| 入口 | 渡す上限 |
| --- | --- |
| `run`（`_ready`） | `--max-rounds` があればその値、無ければ `legacy_max_rounds(cfg.every_section)` |
| `report`・`merge-fix`・`fix-gate`・`state-file`（`_state_session`） | `legacy_max_rounds(False)` |

移す記録は旧版が旧い上限で回したものである。新しい既定（5・10）や設定の値で移すと、同じ記録の行き先が版や設定で変わる。たとえば旧い設計 PR の第 3 ラウンドの判定待ちは、上限 3 なら `last` が付き、critical と同じに扱う項目の無い修正は責了で終わるが、上限 5 なら追加のレビューへ進む。最初に開いたコマンドで設計用（3）か実装用（4）かが変わる違いは以前からあり、https://github.com/devbasex/ai-plugins/issues/5147 が扱う。移行の処理と移行用の契約は、保持の日数が過ぎた後の版で一緒に消す。

### 延長枠切れの判定

`drive._rounds_from` は、始めに次の順で判定する。

| 条件 | 結果 |
| --- | --- |
| `reserve_short(plan, 区分の記録)` が真 | `incomplete`（`no_extension_round`）で止める。止まったラウンドテストの再開（`_tests_resume`・`drive_tests.resume_tests`）に進まない |
| 偽で、`_tests_resume` が記録を返す | テストを再開する |
| 偽で、判定待ちのラウンドがある | `resumed_slot` が返す保存した種類と `last` のまま判定する |
| ほか | `first_extend` の理由で `next_slot` へ進む。延長ラウンドを 1 つも回せなければ、同じ形の `incomplete` で止める |

判定に使う関数は次のとおりである。

| 関数 | 真になる条件 |
| --- | --- |
| `unreviewed_fix(row)` | 指摘の修正（`fix`）とテストの修正（`test_fixes` の各要素）のコミットのどれかが、ラウンドの読んだ `head` と違う。比べるのは報告したコミット `commit` と送ったコミット `pushed` で、修正担当の起動の前後で HEAD が進まなかった記録（`advanced` が偽）は `pushed` だけを見る。重要度は見ない |
| `fixed_critical(row)` | `unreviewed_fix` が真で、かつ記録が critical の印を持つ。印は、修正担当を起動する前に `drive._judged` が critical と同じに扱う項目（critical の指摘・重要度が無いか尺度に無い指摘・直すか見送るかが決まっていない `--findings` の項目。`rounds_decide.critical_like`）を見つけると付く |
| `reserve_short(plan, done)` | 判定待ちのラウンドの再開（`Start.PENDING`）でなく、区分の最後のラウンドで `fixed_critical` が真で、予備延長枠から区分の延長ラウンドの数を引いた残りが 0 以下 |

`first_extend` が `critical` を返す条件と、`next_slot` の `ValueError`（実装の誤りの検知）の条件も `fixed_critical` を使う。

- 印だけで判定しないのは、修正担当が全件を見送ってコミットが進まなかったラウンドまで「critical を直した」と扱い、テストの再開の後に `precondition` で止まるからである
- `unreviewed_fix` だけで判定しないのは、major の修正だけを送ってテストが中断した記録まで、テストの再開を止めてしまうからである
- `first_extend` で判定しないのは、前の修正を読むために始まった延長ラウンドで、自分では直さずテストだけが止まった記録まで止めてしまうからである。この記録は、テストを再開して通れば収束する

この事前の判定は、進行中に `extension_rounds` を下げて再開した場合に当たる。これまでは `next_slot` の `ValueError` を `precondition` にしていたが、上限を設定で変えられると利用者の操作で起きるので、通常の延長枠切れと同じ `incomplete` にした。

### 延長枠切れの停止の文と欠け

続けるのに要る値は `rounds_decide.required_extension` が求める。

```text
要る値 = max(1, 使用済みの延長ラウンドの数 + 1 − 変更要求による加算)
```

例: 既定の区分で加算 2・延長を 3 回使った状態なら 2、名前付きの区分で延長を 3 回使った状態なら 4。

停止の文（`no_reserve_detail(plan, pool, ignored)`）は、これまでの使い切った数と変更要求の説明に続けて、次を載せる。

- 元の clone の `.ndf/review.json` で `limits.extension_rounds` を要る値以上にする操作。worktree の設定を直しても上限は変わらない
- 工程から始めたレビューの続け方: 工程の結果の `routes.retry` を実行し、同じステートマシン ID で `ndf progress next <machine_id>` を打つ。工程の打ち直しがレビューのステップ（`review` か `review-fixed`）を通る場合に限る
- 単独で始めたレビューの続け方: 同じ区分を指定して `ndf cross-review run` を再実行する
- `ignored` が真（同じ起動で `limits_ignored` が出た）なら、元の clone の `.ndf` と `review.json` を実体にする操作

結果の欠け（`outputs.gaps`）は次のとおりである。

| 欠け | 載る条件 |
| --- | --- |
| 種類 `no_extension_round`、名前 `extension_rounds>=<要る値>` | 延長枠切れのとき。`ndf progress` は値を文から読み取らず、名前から取る（`review_gaps.required_of`） |
| 種類 `unreviewed_fix`、名前 `last_round` | 延長枠切れのとき、区分の最後のラウンドが責了で終わっておらず、`unreviewed_fix` が真なら。重要度を問わない。事前の停止かラウンドを回した後の停止かも問わない |
| 種類 `unresolved_finding`・`mvv_unresolved` の `severity` | 指摘の重要度。重要度が無いか尺度に無い指摘では省く。結果の欠けの形（`contracts/schemas/result.schema.json`）は省いてよい `severity` を持つ |

### 延長枠切れの後のプランの経路

延長枠切れは、これまでどおり `incomplete` の経路を通る。止まり方をプランの側で変えると、変える範囲がプランの実行器・`ndf progress`・停止の理由の契約へ広がるからである。

- `design-pr-review` では、`on_cause` の `incomplete` で設計の検査と push へ進み、push まで終わってもプランの最終結果は欠けを持つので `incomplete` になる。設計承認ゲートへは進まない
- 設計の検査が反復上限（`fix_limit`）に達すると、`no_extension_round` の欠けは工程の結果に残らない
- `impl` では、`mark-unresolved` から CI を通って `resolved` で止まる。工程の結果に残るのは `resolved` の欠けだけで、打ち直しも `resolved` から始まるので、上限を上げて同じ区分で続ける手段は無い

### 止まった工程の続け方（`metrics.recovery`）

`_failed_report` は、`next` と `wait` の両方の失敗の結果を組む。先にテンプレートと欠けだけで `recovery_target` を判定する。失敗の事象はテンプレートの名前を持たないので、事象の `step` のステップを止まった工程の定義から引き、その `with.plan` をテンプレートにする。

| テンプレート | 欠け | 対象か | 理由 |
| --- | --- | --- | --- |
| `design-pr-review` | `no_extension_round` | 対象 | 欠けが延長枠切れを示し、続けるのに要る値を持つ |
| `impl` | `resolved` のステップの欠け | 対象外 | 延長枠切れと、レビュー済みの HEAD に指摘が残った場合を区別できない |
| ほかのテンプレート（`cross-review` など） | どれも | 対象外 | 打ち直しの経路と再開点を確かめていない |
| 実装単位を使う実装の工程 | 補った欠け `step`・`implement` | 対象外 | 単位の流れが単位の欠けを落とす |
| どれでも | `fix_limit`・`max_rounds`・枠切れの後の別の停止 | 対象外 | 延長枠切れの欠けが残らないか、上げるべき値が `extension_rounds` とは限らない |

対象の停止では、`metrics.recovery` に次を載せる。

| 値 | 中身 |
| --- | --- |
| `stop` | 止まった工程の失敗の事象の番号 |
| `explanation` | 「追加のレビューに使える延長ラウンドが残っていません」。`unreviewed_fix` の欠けがあれば、最後の修正をレビューする AI がまだ読んでいないことを足す。続けて、`required` で再開すると延長ラウンドを 1 回だけ回せ、そこで critical と同じに扱う項目が残ると修正の前に止まること、読み直させるには `required + 1` が要ることを書く |
| `required` | 延長枠切れの欠けの名前から取った要る値。名前の形が違えば載せず、A も載せない |
| `recommended` | `unhandled_finding` の欠けが 1 件以上あれば `required + 1`、無ければ `required` |
| `pr` | ステートマシンの記録の `repo` と、`approval_decide.gate_pr` と同じ規則で取った `design_pr` から組む URL。どちらかが無ければ空 |
| `findings` | 未解決の指摘の欠けを `severity` ごとに数えた件数（欄の無いものは `unrated`）と、`unhandled_finding` の件数 |
| `checks` | `mvv_unresolved` のうち指摘でない欠け（`citation_check`・`unsent_citations`）。指摘の件数に数えない |
| `restart_known`・`restart`・`passes_review` | 打ち直しの再開点（下の表） |
| `settings_writable` | 元の clone の設定に A の値を書けるか |
| `choices` | 下の選択肢のうち条件を満たすもの。A を載せられなければ空 |
| `ask_source` | 質問の `metadata.source`。A を載せるときは `ndf-ask:redline:C7`（`.ndf/` を書き換えるため）、載せないときは空で、conductor は問わない |
| `pending` | 回答が記録済みで操作が終わっていないとき、続きを打つ `recover` のコマンド |
| `sign_off` | `findings` の未解決の指摘と決まっていない変更要求、`checks` がすべて 0 件のときだけ真。真なら conductor は質問より先に、CI と読まれていない差分を確かめて責了にできるかを見て、できれば `routes.finish` で工程を終える |

再開点は、工程のプランの保存先から前の回の記録（`plan_runs.previous`）を読み、`invoke.plan_start` と同じ規則で決める。

| 前の回の記録 | `restart` | `passes_review` |
| --- | --- | --- |
| 無いか読めない | 不明（`restart_known` が偽） | 偽 |
| 止まって続きのステップを持つ | その `--from` の値 | 初めから・テンプレートのステップの並びで `review` 以前・`review-fixed` のどれかなら真 |
| 続きを持たない | 前の回の開始点（空なら初めから） | 同上 |

選択肢は次の 3 つである。

| 選択肢 | 載せる条件 | 打つコマンド |
| --- | --- | --- |
| A. 上限を上げて再開する（推奨） | `passes_review`・`settings_writable` が真で、工程が既定のレビューの起動を使った（`workflow.launch.review` で差し替えていない） | `ndf progress recover <machine_id> <工程> --stop <stop> --choice extend --value <値> --answer … --by … --via … [--answer-id …]`。`--value` を省くと `recommended` |
| C. 前の工程（`<工程>`）に戻す | A を載せる停止で、止まった工程より前に終わった工程ごと | 同じコマンドの `--choice reopen --to <戻す工程>`。文に、開き直す工程と、区分が新しくなり通常ラウンドから数え直すことを書く |
| D. このスプリント全体を中止する | A を載せる停止で、いつも | `--choice cancel`。文に、ステートマシンの未完了の工程すべてとステートマシン自体を中止し、`retry --later reopen` でも開き直せないことを書く |

A の条件に既定の起動を含めるのは、書き換えた設定が次のレビューで読まれると確かめられるのが、元の clone の設定を読む `ndf cross-review run` を打つ既定の起動だけだからである。

### `ndf progress recover`

回答の記録・設定の書き換え・工程の操作を 1 つのコマンドで行う。conductor は `choices` のコマンドに回答の値を入れて打つだけで、`--reason` の形を自分で組まない。

| 段 | すること |
| --- | --- |
| 1. 確かめる | 同じ `--stop` の `recovery_answered` が記録済みなら、記録した選択肢・値・戻し先と引数を比べる（`--value` を省いた `extend` は記録した値で埋める）。違えば `precondition` で断る。記録が無ければ、`--stop` が今の失敗の事象の番号かを確かめ（違えば `precondition`）、`settings_writable` を真とみなして選択肢を組み直し、`--choice`・`--to`・`--value`（`required` 以上の整数）を確かめる（満たさなければ `invalid`）。`extend` だけは、続けて元の clone の設定の状態を確かめ、書けなければ `invalid` で断る。どの断りも何も書かない |
| 2. 記録する | 事象 `recovery_answered` に、停止の番号・選択肢・値・戻し先・回答の文・`--by`・`--via`・`--answer-id` を書く。閲覧範囲を利用者に限れない保存先（`Store.private` が偽）には回答の文を書かない |
| 3. 設定を書き換える（`extend` だけ） | 設定の状態を確かめ直し、`write_extension_rounds` で `limits.extension_rounds` を値にする。置き換えの前に `recovery_applying`（パス・前の値・後の値）、後に `recovery_applied`（同じ値と `confirmed`）を書く |
| 4. 工程を動かす | `extend` は失敗した工程の `retry`、`reopen` は `--to` の工程の `retry --later reopen`、`cancel` は中止。理由は `recovery_reason` が組む `recovery: stop=… choice=… value=… by=… via=…` |
| 5. 返す | `next` に `ndf progress next <machine_id>` を載せる |

段 2 以降は、事象から済んだ段を読んで飛ばす。

| 中断した所 | 打ち直したときの扱い |
| --- | --- |
| 段 2 の後 | 段 1 は記録済みの回答と照らすだけで、段 3 から続ける |
| `recovery_applying` の後、`recovery_applied` の前 | 前の置き換えを済んだとは記録しない。ロックを取って実ファイルを読み、今の値が後の値以上なら書き直さずに `confirmed` が偽の `recovery_applied`（当時の前と後の値、再開時の値 `observed`）を書く。小さければ、読み直した値を前の値として新たに置き換え、`confirmed` が真の `recovery_applied` を書く |
| 段 3 の後 | 段 4 から続ける |
| 段 4 の後 | 工程の事象に同じ理由の文があれば済んでいる。何も書かずに 1 回目と同じ成功の結果を返す |

段 4 が済んだかを工程の状態で判定しないのは、`retry`・開き直し・中止の後は工程が失敗でなくなり、同じ回答の再送と古い停止への新しい操作を区別できないからである。回答を記録した後に中断した停止では、`_failed_report` が記録した引数から組んだコマンドを `pending` に載せ、conductor は質問を出さずにそれを打つ。

3 つの事象は、事象の規約（`contracts/workflow/progress.json` の `events`）に、書き手 `conductor`・対象 `row`・書ける状態 `failed` の行として定義してある。どれも工程の状態を変えない。`store.append_events` は表に無い事象を断る。

### 設定の書き換え（A）

`settings_state` は元の clone の `.ndf/review.json` を次の 5 つに分ける。`recovery_of` の `settings_writable` と `recover` の確かめが共有する。

| 状態 | 中身 | 扱い |
| --- | --- | --- |
| `absent` | `review.json` が無い（`.ndf` も無い場合を含む） | `{"version": 1, "limits": {"extension_rounds": <値>}}` を作る |
| `writable` | 有効な設定 | `limits` が無ければ作る。既存のキーと `limits` の外の項目を保つ |
| `linked` | `.ndf` か `review.json` がシンボリックリンク | 書かない。A を載せない。`extend` は実体にしてから打ち直すよう案内して断る |
| `legacy` | `limits` に旧版の `rounds` がある | 書かない。`ndf settings migrate` を案内して断る |
| `invalid` | 読めない・JSON でない・ほかの検査エラー | 書かない。ファイルを直すよう案内する（移行のコマンドは JSON の読み取りに失敗すると止まるので案内しない） |

`reopen` と `cancel` は設定の状態を確かめない。設定が壊れていても進む。

並列開発の各レーンの `recover` は、同じ元の clone の設定を書き換える。そのため `write_extension_rounds` は次のように守る。

- `recover` どうしは、進行の記録の置き場に置く 1 つのロックファイル（`review-settings.lock`。`core/durable_locks.exclusive_lock`）で、読み取りから置き換えまでを 1 つずつにする
- 値は今の値より大きいときだけ書く。先に大きい値が書かれていれば書き換えない
- 利用者の手での編集はロックを取らないので、一時ファイルを書いた後、置き換えの直前に実ファイルを読み直す。変わっていれば最新の内容で比べ直してから書き直す

書き換えた設定は元の clone の手元の変更として残る。プロジェクトの設定として残すなら、通常の変更（PR）で入れる。

## データ・設定

| 項目 | 内容 |
| --- | --- |
| `.ndf/review.json` の `limits` | `design_rounds`・`code_rounds`・`extension_rounds`・`seconds`・`usd`。`rounds` は廃止 |
| 新規のレビューの既定 | `contracts/limits/cross-review.max-rounds.design.json`（5）・`cross-review.max-rounds.json`（10）・`cross-review.extension-rounds.json`（15）。読み手（`read_by`）は `ndf.domains.crossreview.settings` |
| 移行用の上限 | `contracts/limits/cross-review.legacy-max-rounds.design.json`（3）・`cross-review.legacy-max-rounds.json`（4）。新規のレビューの既定を変えても変えない |
| 改名表 | `contracts/data/ndf-settings-renames.json` に `limits.rounds` を消す行。`ndf settings migrate` が使う |
| 欠けの形 | `contracts/schemas/result.schema.json` の欠けに、省いてよい `severity` |
| 工程の結果の形 | `contracts/schemas/io/progress.result.schema.json` の `metrics.recovery` |
| 事象 | `recovery_answered`・`recovery_applying`・`recovery_applied`（`contracts/workflow/progress.json`） |
| 生成する文書 | `plugins/ndf/docs/contracts/ndf-settings.md`・`commands.md`・`progress.args.schema.json` は `ndf check --write-spec` で生成する |

## 外部連携

| 連携先 | 内容 |
| --- | --- |
| `ndf progress` → `ndf cross-review run` | 工程は `--max-rounds` を渡さず、上限は起動したレビューが元の clone の設定から読む |
| cross-review → `ndf progress` | 結果 JSON の欠けの種類・名前・`severity` だけで渡す。語は `contracts/review_gaps.py` に 1 か所で置く（工程の層は cross-review を読めない） |
| conductor | `next`・`wait` の結果に `metrics.recovery` があれば、`routes` を自分で選ばずに問う手順へ進む。並列開発のレーンでは、hook の guard `ask-forward` が区分つきの質問をオーガナイザーへの質問のリクエストへ写し、`recover` の `--via` は `lane`、`--answer-id` は質問のリクエストの ID にする |

## 決定と理由

| 決定 | 理由 | 採らなかった案 |
| --- | --- | --- |
| 既定は多めの初期値（5・10・15）にし、集計を取り直して絞る | 規則の下限（30 件）に届く記録が無く、記録の回数はこれまでの上限で頭打ちになっていて、要る回数を小さめに見積もる | 今の値を据え置く（設定を書かないプロジェクトの止まりが減らない）。参考の 90 パーセンタイルに合わせる（下限に届かない標本で決める）。非公開のリポジトリの記録も使う（公開リポジトリに非公開の実績を載せる） |
| `limits.rounds` を 3 つのキーに置き換え、移行のコマンドで消す | 設計と実装と延長を区別して書け、信頼の規則・検証・既定の入れ方を秒と費用と共有できる | `rounds` を残す（どの値を指すか読めない）。別のファイルを足す（読む場所と検証が 2 か所になる）。`.ndf/project.json` に置く（設定の持ち主が割れる） |
| `--max-rounds` を設定より優先し、延長ラウンドの引数は足さない | 手でラウンドを絞って打つ使い方を壊さない | 設定を優先する。`--extension-rounds` を足す（使い道の実例が無い） |
| 既定は `read_settings` で 3 つとも先に埋め、`drive` は `RunConfig` だけを読む | 既定の入れ方と信頼の規則を 1 か所にする。増える読み込みは契約のファイル最大 3 件（手元の実測で 0.74 ミリ秒） | `drive` が設定を読み直す。起動の目的に要る既定だけ後から解決する（埋まった値と埋まっていない値が混ざる） |
| 延長枠切れはこれまでの `incomplete` の経路に乗せる | 変える範囲を cross-review の中に収める | レビューのステップでその場で止める（プランの実行器・`ndf progress`・停止の理由の契約とすべてのレビューのテンプレートが変わる） |
| 続け方の選択肢は `ndf progress` がスクリプトで組み、conductor が問う | `next` と `wait` のどちらで受けても同じ選択肢になり、条件を単体テストで確かめられ、人へ問えない実行も同じ結果 JSON を読める | 手順書に条件を書いて conductor に組ませる |
| 「そのまま通過とする」は載せない | 手で工程を終える `ndf progress finish` に要る記録（レビューした HEAD の `reviewed`・単位の `gathered`）が延長枠切れの停止には無く、作って渡すと未レビューの HEAD を済んだものとして渡す | 欠けた記録を作って通す |
| 集計は実験版のスクリプトに残す | 値を見直すときに同じ数え方を再現できる。手で呼ぶ補助なので本体に置かない | コマンドを文書に貼るだけにする。本体のコマンドにする |

**代償**: 設定を書いていないプロジェクトの上限が上がる。変更要求による加算が無い区分で回り得るラウンドの最大は、設計 PR が 5 から 20、それ以外が 6 から 25 になる。相手役・修正担当・判定役の起動、CI の照会と実行、関連テストの実行も、回るラウンドの数に応じて増えうる。延長ラウンドは決まった場面（[cross-review-bounded-rounds.md](cross-review-bounded-rounds.md)）でだけ回るので、毎回この数を回すわけではない。`limits.seconds`・`limits.usd` は停止に使われないので、費用の歯止めにならない。

## エラー処理

| 状況 | 扱い |
| --- | --- |
| `limits` の 3 つのキーの値が不正・`rounds` がある・知らないキーがある | 相手役を起動する前に `stopped`・`invalid`（「設定の 3 つのキー」の表の文） |
| 既定の契約のファイルが読めない | 設計外の誤りとして捕まえない（`LimitsError`） |
| 延長枠切れ（通常の停止と、進行中に `extension_rounds` を下げた再開） | `incomplete`（`no_extension_round`）。状態は変わらず、要る値以上にして打ち直せば同じ区分の延長ラウンドから続く |
| `next_slot` の `ValueError` | 実装の誤りの検知として残し、`precondition` |
| 工程のプランの保存先が無い・読めない | `restart_known` を偽にし、A を載せない。結果は止めない |
| `recover` の回答が選択肢・値・戻し先の条件を満たさない | 何も書かずに `invalid` |
| `recover` の `--stop` が今の停止でない（記録が無いとき）、記録済みの停止へ違う回答 | 何も書かずに `precondition` |
| `recover` の書き換えで設定がリンクか壊れている | `invalid`。記録済みの回答は残り、設定を直して打ち直せば書き換えの段から続く |
| `recover` の書き換えで書けない（権限・ディスク）・ロックが取れない | `recovery_applied` を書かずに止まる。打ち直すと書き換えの段から続く |

## セキュリティ

- シンボリックリンクを通した設定の `limits` を読まないので、レビューされる PR は自分の上限を上げられない。`recover` もリンク先を書かない
- 止める文は、書かれた値と書かれた知らないキーの名前を載せない。`rounds` は改名表に載る既知の名前なので載せる
- 集計の入力は公開リポジトリ 2 つの記録に限る
- 閲覧範囲を利用者に限れない保存先には回答の文を書かない

## 運用

- **移行**: `limits.rounds` を書いたプロジェクトは `invalid` で止まるので、`ndf settings migrate --root <元の clone>` で消す。新しい 3 つのキーは省いてよい
- **バージョンを戻す場合**: 旧版は 3 つのキーを知らないキーとして拒むので、戻す前に `limits` から `design_rounds`・`code_rounds`・`extension_rounds` を外す。状態ファイルの形は変えていないので、データの移行は無い
- **値の見直し**: 実績が増えたら、リポジトリの根で `uv run --frozen --project . --all-extras python experimental/ndf/cross_review_rounds.py <.ndf/cross-review の置き場>...` を打って集計を取り直し、規則で絞る。延長枠切れは状態ファイルにラウンドを残さないので、スクリプトの出力に現れない。初期値で延長枠切れが減ったかは、工程の結果から停止の率を別に測るまで確かめられない

## テスト観点

| 観点 | 確かめること |
| --- | --- |
| 設定のキー | 3 つのキーを書くと `int` で返り、`4.0` は `4` になる。0・負・`4.5`・文字列・真偽値で `invalid`、文にキーの名前が入り値が入らない。`rounds` では廃止の理由と移行の手順、ほかの知らないキーでは許すキーの一覧だけが入る |
| 既定 | 設定が無いと `max_rounds` と `extension_rounds` が契約の値になる。期待値は契約から読み、リテラルで持たない |
| 秒と費用 | 秒と費用だけを書いた設定で、その値が変わらず、ラウンドの 3 つが既定になる |
| 起動 | 設計 PR で `design_rounds`、それ以外で `code_rounds` が `max_rounds` に入る。`--max-rounds` があれば通常ラウンドは引数、延長ラウンドは設定。工程が組むレビューの起動は `--max-rounds` を含まない。リンクの設定では既定になり警告が付く |
| 予備延長枠 | `cfg.extension_rounds` が `_plan` の予備延長枠の基本の大きさになり、変更要求の加算が足される |
| 移行の上限 | `code_rounds` を書いても移行に渡る上限は変わらない。新規の既定を差し替えて上げても、`run` と `report` から移した判定待ちの種類と `last` は移行用の契約で決まる |
| 判定待ちの再開 | 通常ラウンドの値を変えて再開しても、保存した `kind` と `last` のまま判定する |
| 延長枠切れの事前の停止 | critical を直した最後のラウンドの後で延長を使い切った区分を、下げた `extension_rounds` で計画すると、既定の区分でも名前付きの区分でも `incomplete` で止まり、`rounds` が変わらず、テストの再開も呼ばれない。値を戻すと同じ区分の延長ラウンドが選ばれる。前の修正を読む延長ラウンドでテストだけが止まった記録と、critical を見送っただけで `fix.commit` が `head` と同じ記録は止まらず、テストを再開する |
| 停止の文と欠け | 要る値（既定の区分で加算 2・使用 3 → 2、名前付きで使用 3 → 4、1 より小さければ 1）・元の clone・2 つの続け方・リンクの案内が文に入る。`unreviewed_fix` の欠けは責了・修正の記録が無い・コミットが進まなかったラウンドでは付かない。`severity` が `_well_formed_gaps` を通っても残る |
| プランの経路 | `design-pr-review` の `incomplete` は設計の検査へ進み、push まで終わったプランが `no_extension_round` の欠けを持つと最終結果が `incomplete` になる。`ndf progress next` は終了コード 2 にならない |
| 続け方の対象 | `design-pr-review` の `no_extension_round` で `metrics.recovery` が載り、`impl` の `resolved`・`cross-review` テンプレート・補った欠け・`fix_limit`・`max_rounds` では載らず、プランの記録・設定・起動形式を読まない |
| 選択肢 | A・C・D と推奨・`ask_source`・`required`・`recommended`・`findings`・`checks`・`pr`・`sign_off` が組まれる。前の回の記録が無い・レビューより後ろで止まった・設定がリンク・起動を差し替えた停止では `choices` と `ask_source` が空。各コマンドは `ndf progress` の実物の引数解析器で解析が通り、C の位置引数と `--to` を取り違えない。`--cwd` 付きの結果では `choices` と `pending` にも付く |
| `recover` | 段ごとに中断させた状態から打ち直すと残りの段だけが進み、同じ事象が 2 回書かれない。`recovery_applying` の後の再開は `confirmed` を真と記録しない。動かした後の再送は同じ成功の結果を返し、違う回答・小さい値・載せていない戻し先は何も書かずに断る。回答の後に設定をリンクにすると、`reopen`・`cancel` は進み、`extend` は断る。3 つの事象は実物の `store.append_events` で追記でき、失敗でない工程には断られる |
| 設定の書き換え | ファイルが無ければ作り、`limits` の無い設定・空の `limits`・ほかのキーのある設定を保って書く。置き換えの直前に内容が変わっていれば最新の内容で判定し直す。先に大きい値があれば書き換えない |
| 実時間を待たない | 状態とプランの記録をメモリ上か一時ディレクトリに組み、相手役も子のプロセスも起動しない |

テストは `plugins/ndf/tests/domains/crossreview/`（`test_crossreview_limits.py`・`test_crossreview_max_rounds.py`・`test_crossreview_rounds.py`・`test_crossreview_store.py`・`test_crossreview_lowered_resume.py`・`test_crossreview_reserve_remaining.py` など）、`plugins/ndf/tests/progress/`（`test_incomplete_report.py`・`test_recover.py`）、`plugins/ndf/tests/route/test_templates.py`、`plugins/ndf/tests/core/plan/test_runner.py` にある。実装 PR の工程から起動したレビューが設定の値で回ることは、リリース後に実際の工程で確かめる。

## 関連リンク

- 要求仕様: [issue-5120-requirements.md](https://github.com/devbasex/ai-plugins/blob/af8a90fe984fe27f64ab9f6c7b35cd2e2dfee9dc/issues/issue-5120-requirements.md)
- 既定の値を決めたときの集計: [cross-review-round-limits-evidence.md](cross-review-round-limits-evidence.md)
- 区分の数え方: [cross-review-round-pools.md](cross-review-round-pools.md)
- 通常・延長ラウンドと責了: [cross-review-bounded-rounds.md](cross-review-bounded-rounds.md)
- 工程の止まり方: [ndf-stage-failure-gaps-and-hand-finish-record.md](ndf-stage-failure-gaps-and-hand-finish-record.md)
- 実装の PR: https://github.com/devbasex/ai-plugins/pull/5198
