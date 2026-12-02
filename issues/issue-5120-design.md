# cross-review のラウンドの上限: 実績から決めた既定の値を、プロジェクトの設定で変えられる（#5120）

これまで、AI のレビュー（cross-review）のラウンドの上限は実績の根拠が無い固定の値で、プロジェクトの側から変える手段も無く、複数の文書を載せる設計 PR で上限を使い切って止まった。この設計では、過去のレビューの記録に決めた規則を当てて既定の値を決め、根拠を文書に残す。今回の記録は件数が規則の下限に届かないので、既定の値は今のまま据え置く。そのうえで `.ndf/review.json` の `limits` に 3 つの値を書けるようにし、レビューが起動の時点でその値を読むので、止まりやすいプロジェクトは設定で上限を上げられる。実績の集計は [issue-5120-design-evidence.md](./issue-5120-design-evidence.md) に、採らなかった案は決定の記録にある。

## 今の姿

何が起きたか・目的・受け入れ条件は要求仕様書（[issue-5120-requirements.md](./issue-5120-requirements.md)）にある。この文書は、どう解くかとその理由だけを書く。

これまで、レビューのラウンドの上限は 3 つの値で決まり、どれも NDF の中の既定の値だった。スプリントの工程が打つ `ndf cross-review run` は `--max-rounds` を渡さない。そのため、工程のレビューはいつも既定の値で回っていた。渡さないことは、2026-12-02 に `grep -rn "max-rounds\|max_rounds" plugins/ndf/src/ndf/progress` が 0 件であることで確かめた。

```mermaid
graph TD
    A["ndf cross-review run<br>工程は --max-rounds を渡さない"] --> B["cli._run_config"]
    B -->|"通常ラウンド"| C["contracts/limits の既定<br>設計 3・実装 4"]
    B --> D["drive._plan"]
    D -->|"延長ラウンド"| E["contracts/limits の既定 2"]
    F[".ndf/review.json の limits"] -.->|"ラウンドの上限には使われない"| B
```

| 値 | これまでの決まり方 | プロジェクトから変えられるか |
| --- | --- | --- |
| 設計 PR の通常ラウンド（3） | `settings.default_max_rounds` が `cross-review.max-rounds.design` を読む | 変えられない。手で打つときの `--max-rounds` だけ |
| 実装 PR の通常ラウンド（4） | 同じ関数が `cross-review.max-rounds` を読む | 同上 |
| 延長ラウンド（2） | `drive._plan` が `cross-review.extension-rounds` を直接読む | どの手段でも変えられない |

これまでも、`.ndf/review.json` の `limits` は、秒（`seconds`）と費用（`usd`）のほかに `rounds`（1 以上の整数）を受けていた。3 つとも形を検証していた（`criteria_decide.ProjectLimits`・`review.schema.json`）。ただし `rounds`・`seconds`・`usd` のどれも、レビューの停止にも上限にも使われていない。要求仕様書の「今の姿」と「影響」も、この `rounds` と、それを書いたプロジェクトの移行を書いている。

- 2026-12-02 に `grep -rn "\.limits\b\|\blimits=" plugins/ndf/src/ndf/domains/crossreview` を打った。結果は、`ReviewSettings` を作る `settings.py` の 1 行だけだった
- スキーマの説明にも「今の実装は読み込みと検証までで、設定した値に達してもレビューは停止しない」とある

この設計では、1 つのキー `rounds` を 3 つのキーに置き換える（決定 2）。

## 文脈と制約

- 設定は、メインディレクトリの `.ndf/review.json` を `read_settings` が起動の始めに 1 回読む。`.ndf` か `review.json` がシンボリックリンクだと、レビューされる PR の中身がリンク先の設定を変えられる。そのため `limits` を読まず、既定を使う。PR が自分のレビューの上限を上げられないようにするためで、この設計でも変えない
- 既定の値は `plugins/ndf/contracts/limits/` に 1 か所だけ置き、コードの文字列リテラルに数を重ねない（要求仕様書の取り決め）
- 手で打つときの `--max-rounds` は、これまでどおり効く（前提 3）
- 本物の時間を待つテストと、子のプロセスを起動して確かめるテストは足さない

### ラウンドを数える区分

設定の値は、1 つの区分の中の上限である。区分は、ラウンドを数える単位である。`--round-pool` の名前で決まる（[cross-review-round-pools.md](../docs/specifications/cross-review-round-pools.md)、[#5042](https://github.com/devbasex/ai-plugins/issues/5042)）。同じ名前で起動し直せば、使用済みの数を引き継ぐ。起動のたびに区分を作り直すと、再開のたびに枠が戻るので、そうはしない。

| 起動の形 | 区分の名前 | 使用済みの数 |
| --- | --- | --- |
| 工程の既定のレビュー起動（`ndf progress`） | `<工程の id>.g<世代>.r<戻し回数>`。例: ドキュメントレビュー工程の初回は `document-review.g0.r0` | 同じ工程を同じ世代・戻し回数で再開すれば、同じ名前なので引き継ぐ |
| `workflow.launch.review` で起動を差し替えた工程 | 工程は名前を足さない（`plan_runs.pool_values`）。設定の起動に書いた `--round-pool` を使い、書いていなければ既定の区分（名前は空） | 既定の区分なら、工程をまたいで PR を通した使用済みの数を引き継ぐ。`workflow.launch.review` はどの工程も同じ起動の並びを使うので、固定の名前を書くと、その名前の区分を各工程が共有して使用済みの数を引き継ぐ。工程ごとに枠を分けるには、差し替えた起動が工程ごとに違う名前を渡す |
| 承認ゲートの変更要求か開き直し（`retry`）の後 | 世代が 1 つ進む。例: `document-review.g1.r0` | 新しい区分なので、通常ラウンドから数える |
| レビューのステップが未完了へ戻された後 | 戻し回数が 1 つ進む。例: `document-review.g0.r1` | 同上 |
| `--round-pool` を省いた手での起動 | 既定の区分（名前は空） | PR を通して同じ区分で数え、起動し直しても引き継ぐ |

## 解き方の全体像

```mermaid
graph TD
    R[".ndf/review.json の limits<br>design_rounds・code_rounds<br>extension_rounds"] --> S["read_settings<br>書かれない値に既定を入れる"]
    D["contracts/limits の既定<br>実績の集計に規則を当てた値"] --> S
    S --> C["_run_config<br>通常ラウンドだけ --max-rounds を優先"]
    C --> P["RunConfig<br>max_rounds・extension_rounds"]
    P --> L["drive._plan<br>区分ごとにラウンドを数える"]
```

この設計では、次のようにする。

- 既定の値は、過去のレビューの記録に規則を当てて決め、集計と規則を文書に残す。今回の記録では件数が足りないので、設計 PR は通常 3・実装 PR は通常 4・延長ラウンドは 2 のまま据え置く（決定 1）
- `.ndf/review.json` の `limits` に `design_rounds`・`code_rounds`・`extension_rounds` を書けるようにする。書かない値は既定になる
- `read_settings` は、設定に書かれていない値を既定で埋めて返す。`_run_config` がその値を `RunConfig` へ渡す。`drive` は設定も既定も読まず、`RunConfig` の値だけを使う
- スプリントの工程は引数を変えない。起動した `ndf cross-review run` がメインディレクトリの設定を読む。そのため、設計・ドキュメントレビュー・実装 PR のレビューのすべてが設定の値を使う。どの工程がどの値を使うかは、「代表のリポジトリでの振る舞い」の表にある

## 構成要素

| 要素 | 責務 |
| --- | --- |
| `criteria_decide.ProjectLimits`（変える） | `.ndf/review.json` の `limits` の形。`rounds` をやめ、`design_rounds`・`code_rounds`・`extension_rounds` を足す。値は 1 以上の整数値だけを受ける（`4.0` も受けて `int` にする） |
| `criteria_decide.project_limits_of`（変える） | 新しい 3 つのキーを検証する。形か範囲が違えば、キーの名前だけを挙げて `ReviewDeclInvalid` で止める |
| `settings._with_defaults`（変える） | 書かれない 3 つの値に、`contracts/limits/` の既定を入れる（秒と費用と同じ入れ方） |
| `settings.RunConfig`（変える） | `extension_rounds` を足す。`max_rounds` は今のまま |
| `cli._run_config`（変える） | 引数の有無で分けるのは `max_rounds` だけである。`--max-rounds` があればその値、無ければ設定の `design_rounds`（設計 PR）か `code_rounds`（ほか）を `max_rounds` に入れる。`extension_rounds` は、`--max-rounds` の有無によらず、いつも設定の値（書かれていなければ既定）を入れる。11.0.54 までの状態の移行（`_open_session`）には `max_rounds` を渡さず、設定を含まない上限を渡す（「設定を変えて再開するとき」） |
| `drive._plan`（変える） | 予備延長枠の基本の大きさを、`contracts/limits/` の既定を直接読まずに `cfg.extension_rounds` から取る。定数 `EXTENSION_ROUNDS` を消す |
| `contracts/limits/cross-review.*-rounds*.json`（変える） | 既定の値（今回は数を変えない）。説明に、実績の集計と規則から決めたことを書き、読む側の名前（`read_by`）を `settings` にそろえる |
| `review.schema.json`・`ndf-settings-renames.json`（変える） | スキーマに 3 つのキーを書く。改名表に、`limits.rounds` を消す行を足す |
| `experimental/ndf/cross_review_rounds.py`（新設） | 過去の状態ファイルから、設計側・実装側ごとのラウンド数の分布を数える。手で呼ぶ実験版 |

## 構造

```mermaid
classDiagram
    class ProjectLimits {
        +design_rounds
        +code_rounds
        +extension_rounds
        +seconds
        +usd
    }
    class ReviewSettings
    class RunConfig {
        +max_rounds
        +extension_rounds
    }
    ReviewSettings "1" --> "1" ProjectLimits : limits
    RunConfig "1" --> "1" ReviewSettings : settings
```

`ProjectLimits` の `rounds` は消え、3 つの値に置き換わる。既定を入れた後の `ReviewSettings.limits` は、5 つの値がすべて埋まる。

## 入出力のコントラクト

この設計では、`.ndf/review.json`（バージョン 1）の `limits` に書けるキーを次のとおりにする。機械が読む記述は `contracts/schemas/ndf-settings/review.schema.json` である。書き方の表（`docs/contracts/ndf-settings.md`）は、そこから `ndf check --write-spec` が作る。

| キー | 型・範囲 | 意味 | 省いたとき |
| --- | --- | --- | --- |
| `design_rounds` | 1 以上の整数値 | 設計 PR（`--purpose design`）の通常ラウンドの数 | 既定（`cross-review.max-rounds.design`） |
| `code_rounds` | 1 以上の整数値 | 設計 PR 以外（`--purpose code`）の通常ラウンドの数 | 既定（`cross-review.max-rounds`） |
| `extension_rounds` | 1 以上の整数値 | 予備延長枠の基本の大きさ。名前付きの区分では、この値がそのまま枠になる。`--round-pool` を省いた既定の区分に限り、承認ゲートの変更要求の回数を足す。変更要求の回数とは、承認者が設計や実装の修正を求め、直した PR をもう一度レビューした回数で、`--gate-rejections` の値と状態に記録済みの回数の大きい方である | 既定（`cross-review.extension-rounds`） |
| `seconds`・`usd` | 今のまま | 今のまま（読むだけで停止には使わない） | 今のまま |

「整数値」は、これまでの `rounds` と JSON Schema の `integer` と同じ扱いにする。`4` と `4.0` は受けて `4` にし、`4.5` は `invalid` にする。

| 起動の形 | 通常ラウンドの値 | 延長ラウンドの値 |
| --- | --- | --- |
| `--max-rounds` を渡す | 引数の値 | 設定の値、無ければ既定 |
| 渡さない（工程の起動） | 設定の値、無ければ既定 | 設定の値、無ければ既定 |

| 失敗 | 返し方 |
| --- | --- |
| 3 つのキーの値が 1 以上の整数値でない（0・負・`4.5` のような整数でない数・文字列・真偽値） | 相手役を起動する前に `stopped`・`invalid` で止まる。文にはキーの名前だけを載せ、書かれた値は載せない。既定へ黙って置き換えない |
| `limits` に知らないキー（改名前の `rounds` を含む） | 同じ `invalid`。許すキーの一覧を文に載せる |
| `.ndf` か `review.json` がシンボリックリンク | `limits` を読まず既定を使い、警告（`limits_ignored`）を出す。止まらない |
| 延長ラウンドが要るのに予備延長枠が残らない | これまでどおり `incomplete`（欠けの種類 `no_extension_round`）で止まる。この設計では、停止の文の次の操作に、同じ区分で続ける手順を足す。設定が読まれていれば、worktree を作った元の clone（メインディレクトリ）の `.ndf/review.json` で `limits.extension_rounds` を下の「続けるのに要る値」以上にし、同じ区分で続ける。工程から始めたレビューでは、工程の結果の `routes.retry` を実行してから、同じステートマシン ID を指定して `ndf progress next <machine_id>` で続け、単独で始めたレビューでは、同じ区分を指定して再実行する（「延長枠切れで止まったときの工程の経路」の最後）。元の clone と書くのは、`run` をレビュー対象の worktree から起動しても、`read_settings` が上限を読むのは元の clone の設定だからである。同じ起動で `limits_ignored` の警告が出ていれば、元の clone の `.ndf` と `review.json` をシンボリックリンクでない実体にしてから再実行する（リンクのままでは上げた値が読まれない）。名前付きの区分で変更要求の回数を足さないことの説明は残す |
| 進行中に `extension_rounds` を下げて再開し、最後のラウンド自身が critical と同じに扱う指摘を直した修正を読む延長ラウンドが残らない | 例: 旧い上限 3 で延長を 2 回使い、最後のラウンドで critical を直した直後に中断した。上限を 2 に下げて再開した。これまでは `rounds_decide.next_slot` の `ValueError`（実装の誤りの検知）を `drive` が `precondition` にしていた。上限を設定で変えられると、この状態は利用者の操作で起きる。そのため、この設計では上と同じ `incomplete`（`no_extension_round`）で止める。止める条件は、最後のラウンドにレビュー待ちの critical の修正があること（`rounds_decide._fixed_critical`）と、予備延長枠が残らないことの 2 つである。判定は `drive._rounds_from` の始め、止まったラウンドテストの再開（`_tests_resume`・`drive_tests.resume_tests`）より前に行う。そのため、critical を直した後にテストが `not_run` で止まった記録から再開するときも、テストを回さず、修正担当も起動せず、状態ファイルを書き換えない。直した修正は、相手役が読む前の記録のまま残る。停止の文には、使用済みの延長の数と、続けるのに要る値を載せる。設定を戻して再実行すれば、同じ区分で延長ラウンドから続く。一方、最後のラウンドが前の修正を読むために始まった延長ラウンドで、そのラウンド自身は何も直さず、テストだけが `not_run` で止まった場合は止めない。レビュー待ちの修正が無く、テストを再開して通れば収束するからである。この場合は、設定を変えずにテストの再開へ自動で進む。利用者に `extension_rounds` の引き上げを求めるのは、追加のレビューが要る場合だけである |

### 続けるのに要る値

続けるのに要る `extension_rounds` の値は、次の式で求める。予備延長枠は、設定の値に承認ゲートの変更要求の回数を足した大きさだからである（`rounds_decide.plan`）。

- 要る値 = 使用済みの延長ラウンドの数 + 1 − 変更要求による加算。1 より小さければ 1
- 変更要求による加算は、既定の区分では `--gate-rejections` と状態に記録済みの回数の大きい方、名前付きの区分では 0
- 例: 既定の区分で加算が 2、延長を 3 回使った状態なら、要る値は 2（3 + 1 − 2）。名前付きの区分で延長を 3 回使った状態なら 4

### 設定を変えて再開するとき

設定の値は起動のたびに読むので、止まったレビューを再開する前に利用者が値を変えることがある。この設計では、変えた値がどこから効くかを次のように決める。

| 場面 | 扱い | 理由 |
| --- | --- | --- |
| 判定待ちのラウンド（相手役の結果を保存した後、判定の前に止まった）の再開 | 保存した種類（`kind`）と最後のラウンドか（`last`）のまま判定する（`rounds_decide.resumed_slot`）。変えた通常ラウンドの値は、その次に計画するラウンドから効く | 保存した結果は、その種類と `last` で回したラウンドのものである。判定の前に書き換えると、同じ記録から打ち直しのたびに違う判定が出る（Value 3）。代償として、通常ラウンドを 4 から 2 に下げて第 2 ラウンドの判定待ちから再開すると、そのラウンドは最後と扱われないので、修正の後に次のラウンドを計画する。通常ラウンドは 2 回で使い切っているので、次は延長ラウンドになる。そのため major の指摘だけを直した場合も、延長を 1 回使う。上げた場合は、`last` が付いた判定待ちのラウンドはそのまま最後として判定し、次の起動から上げた値で数える |
| 延長枠切れと、進行中に延長の上限を下げた場合の停止 | 上の失敗の表のとおり `incomplete`（`no_extension_round`）を返す。工程のプランは、これまでの延長枠切れと同じ経路を通り、設計承認ゲートには着かない。経路は下の「延長枠切れで止まったときの工程の経路」にある | 延長枠切れは、これまでも同じ経路で止まっていた。停止の原因が設定の変更でも、欠けと次の操作を工程の結果に載せて人へ戻す点は同じなので、経路を 1 つに保つ。止め方の案と費用の比較も、同じ節にある |
| 11.0.54 までの状態ファイルを新しい保存先へ移すとき | 移す判定待ちのラウンドの種類を決める上限に、プロジェクトの設定の値を使わない。`run` は `--max-rounds` か、渡さなければ契約の既定（`default_max_rounds`）を `_open_session` に渡す。`cfg.max_rounds`（設定の値を含む）は渡さない | 移した結果は、移した後の再開すべての出発点になる。設定の値を使うと、設定を書いたプロジェクトだけ、最初に `run` と `report` のどちらを呼ぶかで移した結果が変わる。設計 PR の `run` は設計用の既定 3、`report` はいつも実装用の既定 4 を使うという差は、これまでからある。移行の処理は保持の日数が過ぎた後の版で消すもので、この設計では変えない |

#### 延長枠切れで止まったときの工程の経路

延長枠切れで止まったときの工程の経路は、これまでの延長枠切れと同じで、この設計は変えない。予備延長枠を使い切った通常の停止は、これまでも `incomplete` でこの経路を通っていた。この設計で経路が変わるのは、進行中に `extension_rounds` を下げて再開した場合だけである。この場合は、これまで `precondition`（実装の誤りの検知）で止まっていた。下の手順のうち「`precondition` で止めていたこれまで」と比べる箇所と、「増える処理」の表と、「止め方の案」の表は、この場合についての比較である。

`design-pr-review` のプラン（`contracts/templates/design-pr-review.json`）とステップの部品（`contracts/templates/parts/steps.json`）では、次のように進む。

1. レビューのステップが `incomplete` で終わる。`ndf cross-review run` は、止める前に結果の要約を書き、レビューした PR を確かめる（`drive._summary`）。`precondition` で止めていたこれまでは、この処理を通らなかった。欠けは結果の `outputs.gaps` に載る。`on_cause` の `incomplete` により、設計の検査へ進む
2. 設計の検査（`ndf records design check`）が通れば push する。push が拒まれると、30 秒待って 1 回だけ再試行する（`push` の `retry`）。それでも拒まれれば、worker（修正担当）が直して（`fix-push`）、設計の検査からやり直す
3. 設計の検査が落ちると、同じ原因の回数を数え（`ndf route repeat`。`design-check-repeat`）、worker が直し（`design-check-fix`）、直した版をレビューし直す（`review-fixed`）。このレビューは新しい `ndf cross-review run` の起動で、PR を GitHub から読み直し、要約を書く。同じ区分なので予備延長枠が残らず、相手役を起動せずに `incomplete` で終わる。`review-fixed` は `incomplete` の行き先を持たないので、プランはそこで止まる
4. 同じ原因の回数が上限に達すると、`ndf route repeat` が `fix_limit` でプランを止める。`review-fixed` には進まない。このとき、手順 1 で得た欠け（`no_extension_round`）と続けるのに要る値は、工程の結果に載らない。プランの実行器（`core/plan/runner.py` の `_stop_gaps`）と `ndf progress`（`progress/run_failed.py` の `failed_gaps`）は、停止の理由が `incomplete` のときだけ欠けを結果に載せるからである。利用者に伝わるのは、設計の検査の反復上限だけである
5. push まで終わっても、プランの最終結果は `incomplete` になる。`core/plan/runner.py` の `_finished_result` が、ステップが残した欠け（`outputs.gaps`）を見て `incomplete` を返すからである
6. `ndf progress` は、プランの `incomplete` を受けて工程を失敗にし、欠けの一覧を結果に載せる。設計承認ゲートへは進まない

`precondition` で止めていたこれまでと比べて増える処理は、経路ごとに次のとおりである。どの経路も、相手役（レビューする AI）は起動しない。push のステップは、試行のたびに先にリモートのブランチの先頭を `git ls-remote` で読み（`probe`）、手元の HEAD と一致していれば `git push` を打たずに済んだと扱う（`core/plan/steps.py` の `_probe`）。`review-fixed` の `ndf cross-review run` は、PR を GitHub から読み、PR のブランチとマージ先を `git fetch` で取得する。

| 経路 | 増える CLI・プロセスの起動 | 増えるリモートの照会・取得 | 増えるリモートへの書き込み | 増える待ち | 工程の結果の欠け |
| --- | --- | --- | --- | --- | --- |
| 検査が通り、push も通る | `ndf records design check` 1 回、`git ls-remote` 1 回、`git push` 0〜1 回 | `git ls-remote` 1 回 | ブランチが同期済みなら 0 回、そうでなければ push 1 回 | 無し | 載る |
| 検査が通り、push が 1 回拒まれる | 上に加えて `git ls-remote` 1 回、`git push` 0〜1 回 | `git ls-remote` 1 回を追加 | push 0〜1 回を追加 | 30 秒 | 載る |
| 検査が通り、push が 2 回拒まれる | 上に加えて worker 1 回、`ndf records design check` 1 回、push の試行（`git ls-remote` と `git push`）1 回以上 | 試行ごとに `git ls-remote` 1 回 | 試行ごとに push 0〜1 回 | 30 秒以上 | 載る |
| 検査が落ち、直した版をレビューし直す | `ndf records design check` 1 回、`ndf route repeat` 1 回、worker 1 回、`ndf cross-review run` 1 回 | `review-fixed` の起動ごとに、PR の取得（GitHub API）1 回と `git fetch` 1 回 | 無し（プランは push の前に止まる） | 無し | 載る |
| 検査が落ち、同じ原因の回数が上限に達する | `ndf records design check` 1 回、`ndf route repeat` 1 回（これより前の回の worker・レビューし直しを含むことがある） | 前の回の分だけ | 無し | 無し | 載らない（手順 4） |

止め方の案は、次の 3 つである。

| 案 | 工程の結果 | 増える処理 | 必要な変更 |
| --- | --- | --- | --- |
| これまでの `incomplete` の経路に乗せる（この設計の案） | 多くの経路で、工程の失敗に欠けの種類 `no_extension_round` と次の操作が載る。反復上限の経路では載らない | 上の表のとおり | `cross-review` の中だけ |
| `precondition` のまま止める（これまで） | 実装の誤りとして止まり、欠けと次の操作が工程の結果に載らない | 増えない | 無し |
| 欠けを保持して、その場で止める | どの経路でも、レビューのステップの時点で欠けと次の操作が工程の結果に載る。打ち直しはレビューのステップから始まる | 増えない。push の再試行の待ちも無い | 下の表のとおり |

`on_cause` は停止の理由の名前だけで行き先を選ぶ。そのため、延長枠切れと、ほかの `incomplete`（未解決の指摘を残して終わったレビュー。設計の検査と push へ進むべきもの）を見分けられない。その場で止める案では、延長枠切れに新しい停止の理由を足し、その理由の既定の動作をプランの停止にする。テンプレートの既存の `on_cause` の `incomplete` は、これまでの結果を受ける経路としてそのまま残る。変更が要る箇所と、回帰の確認だけが要る箇所は、次のとおりである。

| 箇所 | 扱い | 理由 |
| --- | --- | --- |
| `cross-review`（`drive._rounds_from` の停止の理由） | 変更 | 延長枠切れを新しい停止の理由で返す |
| 停止の理由の契約（`contracts/causes/` に 1 件足す） | 変更 | 新しい理由の意味と既定の動作（停止）を宣言する |
| `core/plan/runner.py` の `_stop_gaps`、`progress/run_failed.py` の `failed_gaps` | 変更 | 今は `incomplete` のときだけ欠けを結果に載せる。新しい理由でも欠けを載せる |
| レビューを起動するテンプレート（`check`・`cross-review`・`design`・`design-pr-review`・`document-review`・`impl`。`design`・`design-pr-review`・`document-review` は `review-fixed` も持つ） | 回帰の確認だけ | `on_cause` に新しい理由を書かないので、既定の停止になる。`incomplete` の行き先は変えない |
| レビューのステップを持たないテンプレート（`fix` など） | 対象外 | 新しい理由を返すステップが無い |

この設計は、これまでの `incomplete` の経路に乗せる案を選ぶ。延長枠切れの通常の停止は、これまでもこの経路を通っていた。上限を下げた再開で増える費用は、その通常の停止と同じ大きさである。一方で、この経路には次の欠点がある。

- push が拒まれると、利用者が案内を受けるまでに 30 秒の再試行の待ちが入る
- 設計の検査が反復上限に達すると、`no_extension_round` と続けるのに要る値が工程の結果から失われる（手順 4）
- 設計の検査が落ちると、予備延長枠が無いと分かっていても `review-fixed` が `ndf cross-review run` を起動し、PR を取得し直して同じ枠切れを返す。続けるのに要る値は手順 1 で決まっているのに、worker の修正が終わるまで利用者に届かない
- 工程の打ち直しは止まったステップから始まる。レビューのステップ（`review` か `review-fixed`）より後ろ（`fix-push`・`design-check-repeat` など）で止まった工程は、`extension_rounds` を上げて打ち直してもレビューを回さず、保存済みの欠けのせいで再び `incomplete` になる

その場で止める案は、これらをすべて解く。ただし、この設計書の本文・テスト設計・触るファイルと、実装計画は、`incomplete` の経路に乗せる案で書いている。変える範囲を cross-review の中に収めるためである。そのため、設計承認の承認資料の選択肢に、次の 2 つを載せる。推奨は 1 つ目である。1 つ目が選ばれたら、上の表の変更とテストを設計書と実装計画に足し、承認を取り直す。

1. この Issue に、その場で止める案を足す（上の表の変更と、延長枠切れからの打ち直しがレビューのステップから始まることのテストを、実装計画に加える）
2. この設計の案のまま進め、その場で止める案は別の Issue に分ける

工程を続ける操作は、レビューを始めた方法で違う。

- 工程から始めたレビュー: 元の clone の `.ndf/review.json` を直した後、工程の結果の `routes.retry`（`ndf progress retry <machine_id> <工程> --reason <理由>`）を実行する。続けて、そのコマンドと同じステートマシン ID を指定して `ndf progress next <machine_id>` を実行する。失敗した工程の打ち直しは世代も戻し回数も変えないので（`progress/folding.py` の `_started`）、工程は同じ区分の名前でレビューを起動し、使用済みの数を引き継ぐ。`ndf cross-review run` だけを手で打ち直しても、`ndf progress` の上の工程は失敗のままで、設計承認へ進まない。この設計の案では、この操作で続くのは、プランがレビューのステップで止まった場合だけである（上の欠点の 4 つ目）
- 単独で始めたレビュー: 同じ区分を指定して、`ndf cross-review run` を再実行する

互換の扱い: 新しい 3 つのキーは省いてよいので、書かないプロジェクトはそのまま動く。これまで `limits.rounds` は、読まれていなかったが検証はされていた。この設計の後は、このキーを書いていたプロジェクトは `invalid` で止まる。`ndf settings migrate` がこのキーを消す（決定 2）。

## 処理の流れ

```mermaid
sequenceDiagram
    participant W as 工程または人
    participant C as cli._run_config
    participant S as settings.read_settings
    participant D as drive._plan
    W->>C: ndf cross-review run（引数に上限なし）
    C->>S: メインディレクトリの review.json を読む
    alt 形が違う
        S-->>W: stopped・invalid（相手役を起動しない）
    else 読めた
        S-->>C: limits（書かれない値は既定）
        C->>D: RunConfig（max_rounds・extension_rounds）
        D-->>W: 区分ごとに数えたラウンドを回し、上限で止まるか収束する
    end
```

図は実行時の経路だけを描く。契約の既定のファイル・スキーマ・改名表・集計スクリプトは、実行時の経路に現れないので描かない。上限を使い切って止まった結果は、11.2.1 で直った形（止まりの理由・欠けの一覧・次の手）のまま返る。この設計は、その経路を変えない。

## 決定の記録

### 決定 1: 既定の値を説明できるよう、過去のレビューの記録から規則で決める

延長ラウンドは、通常ラウンドを使い切った後に自動で続くものではない。次の場面でだけ回る（`rounds_decide.next_slot`・`first_extend`、[cross-review-bounded-rounds.md](../docs/specifications/cross-review-bounded-rounds.md)）。そのため、通常と延長の合計は、条件を満たしたときに 1 つの区分で回り得る最大の数であり、毎回回る数ではない。

| 場面 | 次のラウンド |
| --- | --- |
| 通常ラウンドが残る | 通常ラウンド |
| 最後の通常ラウンドで、critical と同じに扱う指摘を直した | 延長ラウンドで相手役がその修正を読む。critical の無い修正なら、相手役に読み直させずに終える（責了） |
| 終わった後（収束・責了・上限・テストの失敗）の掛け直し | 通常ラウンドが残っていても延長ラウンドを 1 つ回す。そこで収束か責了なら終わる |
| 通常ラウンドを使い切った状態から、途中で止まったレビューを再開する | 延長ラウンド |
| 承認ゲートの変更要求の後の掛け直し（既定の区分だけ） | 延長ラウンド |
| 延長ラウンドが要るのに予備延長枠が残らない | ラウンドを足さず、`incomplete`（欠けの種類 `no_extension_round`）で人へ戻す |

- **質問**: 通常ラウンドと延長ラウンドの既定の値を、何を根拠にどう決めるか
- **選んだ案**: 過去のレビューの総ラウンド数の分布（[実績の集計](./issue-5120-design-evidence.md)）に、次の規則を当てる
  - 通常と延長を合わせた合計の 90 パーセンタイル（最近順位法）を、設計側・実装側ごとに求める。これは、件数が 30 以上の側の通常ラウンドを決めるのに使う
  - 延長ラウンドの既定は、設計側と実装側で共通の 1 つの値（`extension_rounds`）である。そのため、両側を合わせ、延長を 1 回以上使った組（PR とラウンドの区分の組。以下同じ）の延長ラウンド数から 90 パーセンタイルを求める。この標本が 30 組未満なら（延長を使った組が 0 のときも）、今の値を据え置く
  - 合計の件数が 30 未満の側は、その側の通常ラウンドの今の値を据え置く
  - 件数が 30 以上の側の通常ラウンドは、合計の 90 パーセンタイルから、採った延長ラウンドの値を引いた数にする。引いた数が 1 より小さければ 1 にする（契約は 1 以上の整数だけを受ける）
  - 据え置くのは通常ラウンドで、合計ではない。合計は、通常ラウンドと共通の延長ラウンドを足した結果である。延長が変われば、件数が 30 未満の側の合計も変わる。通常ラウンドを 1 に丸めた側では、合計が 90 パーセンタイルを超える。延長は両側で 1 つの値なので、片側の合計の目標より延長を優先する
- **今回の結果**: 公開リポジトリ 2 つの記録では、設計側・実装側の件数も、延長を使った組の数も、規則の下限 30 に届かなかった。そのため、設計 PR は通常 3・実装 PR は通常 4・延長ラウンドは 2 を据え置く。件数と参考の 90 パーセンタイルの実測値は、集計文書だけに置く（[実績の集計](./issue-5120-design-evidence.md) の「値の決め方と結果」の表と、「集計の結果」の「見る値」の表の「件数」「総ラウンド数の 90 パーセンタイル」「延長ラウンドを 1 回以上使った組」の行）。集計を取り直して数が変わったときに、この設計書の数が古いまま残らないようにするためである（Value 11）。既定では止まりが減らないので、止まりやすいプロジェクトは設定で上げる（決定 2）
- 採らなかった案: 3 つのリポジトリ（非公開の 1 つを含む）の記録で、設計 PR を通常 5・延長 2（合計 7）に上げる。この案は、レビューで直す前のこの設計書が選んでいた
  - 非公開のリポジトリの実績を、公開リポジトリの文書に載せることになる（Value 17 に反する）
  - 要求仕様書の前提 1 の範囲（ai-plugins と nd-factory）を超える
  - 公開の 2 つに絞ると件数が 30 に届かない。また、数えた記録の大半は 11.2.1 より前の数え方（区分を持たず、PR 全体で数える）で残った記録で、区分ごとの上限より大きく出る（集計の「読むときの注意」）
  - 費用は、1 区分あたり通常ラウンドが最大 2 つ増え、既定ではレビューする AI（相手役）を 2 つ起動するので、相手役の起動が最大 4 回増える。通常 3 で責了していたレビューも、上限を 5 にすると最後の修正を相手役に読ませるので、この増分を払う
  - 直す前の設計書が根拠にした「総ラウンド数が 7 以下の割合」は、過去の総ラウンド数の分布である。延長ラウンドが回る条件は上の表のとおり限られるので、新しい通常 5・延長 2 の枠で処理できる割合とは同じ指標でない。公開の記録でも、延長を 3 回以上使った組（PR 5033・5038・5074）は、新しい枠でも延長が足りない
- 採らなかった案: 延長ラウンドを、設計側だけの 90 パーセンタイルの 5 にする（両側を合わせると 3）
  - 設計側で延長を 3 回以上使った組の止まりを防げる見込みがある。ただし件数が下限に届かない
  - 費用は、延長が要る場面で 1 区分あたり最大 3 ラウンド、既定ではレビューする AI（相手役）を 2 つ起動するので、相手役の起動が最大 6 回増える
  - 延長が 2 回で尽きたレビューは、今と同じく `no_extension_round` で人へ戻る。人が設定の `extension_rounds` を上げるか、新しい世代で掛け直すかを決める
- 採らなかった案: 通常と延長の合計を中央値（設計 4）にする（設計側の 48% が 4 ラウンドで終わっておらず、止まる回が増える）
- 採らなかった案: 最大値にする（設計 PR は 9 ラウンドになり、1 回のレビューの費用の上限が今の約 2 倍になる）
- **代償**: 既定の値が変わらないので、設定を書かないプロジェクトでは止まりは減らない。止まりを減らしたいプロジェクトは、自分で設定を書く必要がある。どの値を上げるかは、止まり方で決まる
  - 新しい区分で通常ラウンドから回すレビューの枠を広げるときは、`design_rounds`（`code_rounds`）を上げる
  - 延長枠切れ（`no_extension_round`）で止まった区分を、同じ区分のまま再開するときは、`extension_rounds` を上げる。終わった後の同じ区分の掛け直しは、通常ラウンドが残っていても延長ラウンドを選ぶ（`rounds_decide.first_extend`）。そのため、`design_rounds` だけを上げても、同じ理由で再び止まる。起点の nd-factory の停止はこの形だった
  - 停止の文（`rounds_decide.no_reserve_detail`）の次の操作にも、この区別を載せる（「入出力のコントラクト」の失敗の表）
- **見直し**: 規則は件数が下限に届いたときに初めて値を動かすので、実績が増えたら集計を取り直して見直す
- **根拠**:
  - Value 2「費用が増える仕組みを足すときは、その理由と代わりの案が示される」: 根拠の弱い値で全リポジトリの費用の上限を上げない。上げる案は、費用の増分と代案を並べて退けた
  - Value 13「効果は実測（費用・秒・件数）で示され、測らずに良くなったとは言われない」: 値は実測の件数と規則から決め、件数が足りなければ動かさない
  - Value 17「公開を前提に、値を置かない」: 集計の入力を公開リポジトリの記録に限る

### 決定 2: プロジェクトが 3 つの値を区別して書けるよう、`limits` の `rounds` を 3 つのキーに置き換える

- **質問**: ラウンドの 3 つの値を、設定のどこにどんな名前で置くか
- **選んだ案**: 既存の `.ndf/review.json` の `limits` に、`design_rounds`・`code_rounds`・`extension_rounds` を置く。どこからも読まれていない `rounds` はやめる。`ndf settings migrate` がそれを消すよう、改名表の行を足す。信頼の規則（リンクを通すと読まない）・検証・既定の入れ方は、秒と費用の `limits` と同じ経路を使う
- 採らなかった案: `limits.rounds` を残して 1 つの値とし、足りない 2 つだけ足す（`rounds` が設計と実装のどちらを指すかが名前から読めず、3 つの名前がそろわない）
- 採らなかった案: ラウンドの値だけの新しいファイルを足す（読む場所・信頼の規則・検証を 2 か所に作ることになる）
- 採らなかった案: `.ndf/project.json` に置く（レビューの設定は `.ndf/review.json` が持ち、設定の持ち主が割れる）
- **代償**: `rounds` を書いていたプロジェクトは、移行するまで `invalid` で止まる。ai-plugins と nd-factory の設定には `limits` が無いことを確かめた（2026-12-02）
- **根拠**:
  - Value 4「設定か引数を渡せば同じ工程が使える」「旧い設定の形を残す互換の仕組みを持たず、移行のコマンドできれいな最終形へ移す」: 上限をプロジェクトの設定で変えられるようにする。`rounds` は互換で残さず、移行のコマンドで消す
  - Value 11「同じ規則・定数・処理は 1 か所にまとまり」: 新しいファイルを足さず、読む場所・信頼の規則・検証を秒と費用と共有する

### 決定 3: 手で打つ指定を壊さないよう、`--max-rounds` を設定より優先する

- **質問**: 設定と `--max-rounds` が両方あるとき、どちらを使うか
- **選んだ案**: `--max-rounds` を渡したときは引数の値、渡さないときは設定の値、設定に無ければ既定。延長ラウンドは引数を持たないので、`--max-rounds` の有無によらず設定の値か既定を使う
- 採らなかった案: 設定を優先する（手でラウンドを絞って打つ使い方が効かなくなる。前提 3 に反する）
- 採らなかった案: `--extension-rounds` を足す（延長ラウンドだけを引数で変える使い方の実例が無い。引数の面が増える）
- **代償**: 設定と引数が違うとき、引数の値が設定を隠す。設定を書いたプロジェクトでも、手で `--max-rounds` を付けた起動は、通常ラウンドに設定の値を使わない
- **根拠**:
  - Value 3「同じ操作を打ち直しても、結果は 1 回打ったときと変わらない」: 引数を付けた手での起動は、設定の有無によらず同じ上限で回る
  - Value 4「設定か引数を渡せば同じ工程が使える」: 工程は設定から、人は引数から、同じ上限を変えられる

### 決定 4: 既定の入れ方を 1 か所にするため、`drive` に延長ラウンドの既定を読ませず `RunConfig` から渡す

- **質問**: 延長ラウンドの値を、どこで設定と既定から決めるか
- **選んだ案**: `read_settings` が、秒と費用と同じ入れ方で 3 つの既定を入れる。`_run_config` が `RunConfig.extension_rounds` へ渡す。`drive._plan` は `cfg.extension_rounds` だけを読み、`EXTENSION_ROUNDS` の定数と `limits.value` の呼び出しを消す
- 採らなかった案: `drive._plan` が設定を読み直す（設定の信頼の規則を 2 か所で扱うことになる）
- 採らなかった案: 通常ラウンドは `RunConfig`、延長ラウンドは、これまでどおり `drive` が `contracts/limits/` の既定を直接読む（延長だけ設定の値を使えない）
- 採らなかった案: `.ndf/review.json` は 1 回だけ検証し、既定は起動の目的に要るものだけを `settings` が後から解決する。たとえば `--max-rounds` 付きの `run` は通常ラウンドの既定を読まず、`review-scope` はラウンドの既定を 1 つも読まない
  - 選んだ案では、設定が無い起動で、既定のファイルの読み込みと検証が `run` で 1〜2 件、`review-scope` で 3 件増える。`limits.policy` はファイルごとにプロセスで 1 回だけ読む
  - 2026-12-02 に手元で 3 件を読んで検証した時間は、合わせて 0.74 ミリ秒だった。CLI の起動・API の呼び出し・相手役の起動は増えない
  - 後から解決する案では、`ReviewSettings.limits` に、埋まった値と埋まっていない値が混ざる。読む側がどちらかを毎回確かめる必要があり、秒と費用と入れ方が分かれる。増える費用はこの複雑さに見合わないので、3 つとも先に読む
- **代償**: `RunConfig` の項目が 1 つ増える。`limits/cross-review.extension-rounds.json` の読み手が `drive` から `settings` に変わる。既定のファイルを使わない起動でも、ファイルを最大 3 件多く読む
- **根拠**:
  - Value 9「1 つのモジュール・クラス・関数が 1 つの責務を持ち」: 設定を読んで値を決めるのは `settings`、ラウンドを回すのは `drive` に分ける
  - Value 11「同じ規則・定数・処理は 1 か所にまとまり」: 既定の入れ方と信頼の規則を `read_settings` の 1 か所にする
  - Value 2「費用が増える仕組みを足すときは、その理由と代わりの案が示される」: 読み込みが増える分を実測し、後から解決する案と比べた

### 決定 5: 実績を再現できるよう、集計を実験版のスクリプトに残す

- **質問**: 実績の集計を、一度きりの作業にするか、再び数えられる形で残すか
- **選んだ案**: 集計を `experimental/ndf/cross_review_rounds.py` に残す。結果の表・読み方の注意・当時の集計の入力は、[issue-5120-design-evidence.md](./issue-5120-design-evidence.md) の形で文書に残す。手で呼ぶ補助のスクリプトなので実験版に置き、既定で動くものから参照しない。単体テストは持たず、作り物の状態データで手元で打って確かめる（既存の実験版 `mvv_replay.py` と同じ）。呼び出しのコマンドは、実装で動かして確かめてから文書に書く
- 採らなかった案: 一度きりのコマンドを文書に貼るだけにする（値を見直すときに同じ数え方を再現できない）
- 採らなかった案: `plugins/ndf/` の本体のコマンドにする（既定で動く面が増え、使い道が値の見直しの 1 回きりで見合わない）
- **代償**: 実験版は台帳を持たないので、使われなくなったときに消す判断は人が覚えておく
- **根拠**:
  - Value 13「手順やコードに書くコマンドは、書く前に実行して確かめられる」: 集計の手順を実行できる形で残し、コマンドは動かしてから書く
  - Value 16「呼んだときだけ働く仕組みは実験版として試し」: 手で呼ぶ集計は本体でなく実験版に置く

## 影響と危険

- **働く範囲**: `ndf cross-review run` を使うすべてのリポジトリに働く。既定の値は変えないので、設定を書かないリポジトリの上限は今と同じである
- **プロジェクトごとに違うもの**: ラウンドの 3 つの値は、メインディレクトリの `.ndf/review.json` の `limits` が受ける。引数は通常ラウンドの `--max-rounds` だけで、延長ラウンドには引数を足さない
- **当たるモード**: cross-review を通すすべてのモード。`standard` の設計・ドキュメントレビュー・実装 PR のレビュー、`documentation` の文書のレビュー、`legacy-refactor` の PR のレビューである
- 同じファイルを触る別の変更: 2026-12-02 に開いている PR の題を `gh pr list` で見た。題を見た限り、cross-review の `drive.py`・`settings.py` を触るものは無い。各 PR が変えるファイルの一覧までは確かめていない
- 壊れうる箇所:
  - `limits.rounds` を書いていた設定が `invalid` で止まる（決定 2。移行の行で消せる）
  - 設定で上限を上げたプロジェクトでは、レビュー 1 回の費用が上がる。`limits.seconds`・`limits.usd` はまだ停止に使われないため、ここでは歯止めにならない
  - 区分の数え方（#5042）は変えない。`rounds_decide` で変えるのは 2 つだけである。延長枠切れの停止の文（`no_reserve_detail`）を変え、延長枠切れを前もって判定する `reserve_short` を足す。進行中に上限を下げたときの停止は、`drive._rounds_from` の始めで `reserve_short` を使って判定する

### 代表のリポジトリでの振る舞い

どの工程がどちらの値を使うかは、起動の目的（`--purpose`）で決まる。この設計は起動の目的を変えない。

| 代表のリポジトリ | 工程（モード） | 起動の目的 | 使う通常ラウンドの値 |
| --- | --- | --- | --- |
| Web サービス・モバイルアプリ・業務文書だけ | 設計工程の設計書のレビュー（`standard` の設計工程の `design-review`。テンプレートは `document-review`） | `code`（`launch_scripts.review_command`） | `code_rounds` |
| Web サービス・モバイルアプリ・業務文書だけ | 設計 PR のドキュメントレビュー（`standard` のドキュメントレビュー工程の `design-pr-review`） | `design` | `design_rounds` |
| Web サービス・モバイルアプリ | 実装 PR のレビュー（`standard`） | `code` | `code_rounds` |
| 業務文書だけ | 文書のレビュー（`documentation` の `docs-review`。テンプレートは `document-review`） | `code`（`launch_scripts.review_command`） | `code_rounds` |

- `standard` モードでは、設計工程の `design-review` は、ステップ名に design が付いても `code_rounds` を使う。後続のドキュメントレビュー工程の `design-pr-review` だけが `design_rounds` を使う
- `documentation` モードの `docs-review` も `code_rounds` を使う
- 表は、工程が既定の起動（`launch_scripts.review_command`）を使う場合の対応である。`workflow.launch.review` で起動を差し替えた場合は、実際に渡す `--purpose` で決まる。`design` なら `design_rounds`、それ以外なら `code_rounds` を使う
- どちらの場合も、起動に `--max-rounds` を渡せば、通常ラウンドはその値が優先される
- 業務文書だけのリポジトリで、既定の起動のまま上限を変えるときは次のとおりである。`standard` モードの `design-pr-review` の上限なら `design_rounds` を書く。それ以外のステップの上限なら `code_rounds` を書く
- 延長ラウンドは、どの工程も `extension_rounds` を使う
- どの種類のリポジトリでも、この変更で扱えなくなることは無い

### このリポジトリだけの事情

| 値 | 置く所 | 持つ Issue |
| --- | --- | --- |
| 実績の集計の出所（このリポジトリと nd-factory の手元の状態ファイル） | [issue-5120-design-evidence.md](./issue-5120-design-evidence.md)。NDF の既定には、決めた値だけを入れる | [#5120](https://github.com/devbasex/ai-plugins/issues/5120) |

## 用語

| 用語 | 意味 | 用語集への反映 |
| --- | --- | --- |
| 通常ラウンド | 区分の中で `--max-rounds` か設定の値まで回すラウンド。既定は設計 PR 3・ほか 4 で、プロジェクトの設定（`design_rounds`・`code_rounds`）で変えられる | 意味の変更（`ndf-cross-review`） |
| 予備延長枠 | 延長ラウンドを回せる数。基本の大きさは設定の `extension_rounds`（既定 2）。`--round-pool` を省いた既定の区分に限り、承認ゲートの変更要求の回数（承認者が修正を求め、直した PR をもう一度レビューした回数。`--gate-rejections` と状態に記録済みの回数の大きい方）を足す。名前付きの区分には足さない | 意味の変更（`ndf-cross-review`） |

用語集（`docs/glossary/glossary.json` と `docs/glossary/ndf-cross-review.md`）の 2 つの定義は、既定の値を「3・4」と「2」と書いている。実装の変更と同じコミットで、設定で変えられることを書き足す。設計の時点で直すと、まだ実装が無い振る舞いを定義に書くことになるためである。

## テスト設計

| 受け入れ条件 | どの振る舞いで縛るか | どう壊したら落ちるべきか |
| --- | --- | --- |
| 1・2（集計と既定の値） | 文書の表が「集計の入力」の表から規則どおりに数えた数を示し、既定の値が規則の結果になっている。レビューする人が文書を読んで確かめる（手動） | 表の数字と決めた値の対応が読めなければ、レビューが指摘する |
| 3・4（設計・実装の通常ラウンド） | `limits.design_rounds`・`code_rounds` を書いた設定で、`--max-rounds` を渡さない `_run_config` が `--purpose` に応じた値を `max_rounds` に入れる | 設計と実装の値を取り違える、設定を読まず既定を使う |
| 5（延長ラウンド） | `limits.extension_rounds` を書くと、`RunConfig.extension_rounds` と `drive._plan` の予備延長枠の基本の大きさがその値になる | `drive` が契約の既定を直接読む形に戻すと、設定の値が効かず落ちる |
| 6（工程が起動するレビュー） | 工程が組むレビューの起動（`launch_scripts.review_command`）が `--max-rounds` を含まず、`_run_config` が設定の値を使う | 起動に `--max-rounds` を足す、起動が設定を読む前に既定を決める |
| 7（設定が無いとき） | 設定の無いメインディレクトリで、`max_rounds` と `extension_rounds` が `contracts/limits/` の値と同じになる。テストは数をリテラルで持たず、契約から読んだ値と比べる | コードが数を直接書いていると、`contracts/limits/` の値を変えたときに落ちる |
| 8（不正な値） | 3 つのキーに 0・負・`4.5`・文字列・真偽値を書くと、相手役を起動する前に `stopped`・`invalid` で止まり、文にキーの名前が入り、書かれた値が入らない。`4.0` は受けて `4` になる | 既定へ黙って置き換える、値を文に載せる、`4.0` を拒む |
| 9（引数の優先） | `--max-rounds` を渡すと、設定の値があっても通常ラウンドは引数の値になる。同じ起動で、設定の `extension_rounds` は `RunConfig.extension_rounds` に入る | 設定を優先するように壊す、延長ラウンドの設定を引数なしのときだけ渡すように壊すと落ちる |
| 10（止まった工程の結果） | 既存の `tests/progress/test_incomplete_report.py` に、ドキュメントレビュー工程の `design-pr-review` ステップの結果として 2 つの例を足す。1 つは最後のラウンドが上限（`max_rounds`）で終わった結果、もう 1 つは延長枠切れの `stopped`・`incomplete`（欠けの種類 `no_extension_round`）の結果である。どちらも `ndf progress next` の結果の組み立てが `gaps` と次の操作を返し、終了コード 2 にならないことを確かめる。結果の JSON を直接渡し、相手役も子のプロセスも起動しない | 欠けの一覧か次の操作を持たない結果を返すと落ちる |
| 11（秒と費用） | 秒と費用だけを書く設定で、秒と費用の値が今と同じで、ラウンドの 3 つの値が既定になる | 秒と費用の読み方を変えると落ちる |
| `.ndf` か `review.json` がシンボリックリンク | `limits` を読まず既定を使い、警告が出る（PR が上限を上げられない） | リンクを通した設定のラウンドの値を読むと落ちる |
| 延長枠切れの停止の文 | `rounds_decide.no_reserve_detail` の文が、既定の区分でも名前付きの区分でも、元の clone の `.ndf/review.json` で `limits.extension_rounds` を要る値以上にする操作と、続け方（工程から始めたレビューは `routes.retry` と `ndf progress next <machine_id>`、単独のレビューは同じ区分での再実行）を挙げる。要る値は、既定の区分で変更要求の加算 2・延長の使用 3 なら 2、名前付きの区分で延長の使用 3 なら 4 になる。`limits_ignored` の警告が出た起動では、リンクをやめて実体にする操作を挙げる | 次の操作から `extension_rounds`・元の clone・2 つの続け方・リンクの案内のどれかを落とす、要る値に変更要求の加算を入れ忘れる（既定の区分で 4 を求める）と落ちる |
| 進行中に `extension_rounds` を下げた再開 | 状態の辞書を直接組み、critical を直した最後のラウンドの後で延長を使い切った区分を、小さくした `RunConfig.extension_rounds` で計画する（相手役も子のプロセスも起動しない）。既定の区分と名前付きの区分の両方で確かめる。`incomplete`（`no_extension_round`）で止まり、停止の文に要る値が入り、状態の `rounds` が変わらない。critical を直した最後のラウンドのテストが `not_run` で止まった記録でも、テストの再開（`resume_tests` を差し替えた偽物）が呼ばれない。値を戻した計画では、同じ区分の延長ラウンドが critical の理由で選ばれる。もう 1 つの例として、最後のラウンドが前の修正を読むために始まった延長ラウンドで、自分では直さずテストだけが `not_run` で止まった区分を、延長を使い切った設定で計画する。こちらは止まらず、`resume_tests` が呼ばれる | `precondition` で止まる、レビュー待ちの修正があるのにテストを先に再開する、修正の無い記録でテストを再開せずに止まる、状態を書き換える、値を戻しても続けられないと落ちる |
| 判定待ちのラウンドの再開で通常ラウンドの値を変えた | 第 2 ラウンドを通常の上限 4（`last` なし）で保存した判定待ちを上限 2 で、上限 2（`last` 付き）で保存した判定待ちを上限 4 で、それぞれ計画する。どちらも `rounds_decide.resumed_slot` が保存した `kind` と `last` のままの枠を返す。次に計画するラウンドは変えた上限で数える | 判定待ちのラウンドの `last` を変えた上限で付け直すと落ちる |
| 延長枠切れの後のプランの経路 | 2 つのテストで、検査への遷移と工程の最終結果を確かめる。1 つは既存の `tests/route/test_templates.py` の `design-pr-review` の `incomplete` の経路のテストで、欠けの種類 `no_extension_round` を持つ結果の例を足し、設計の検査へ進むことを確かめる。もう 1 つは既存の `tests/core/plan/test_runner.py` の `final_result` のテストで、push まで終わったプランの `outputs.gaps` に `no_extension_round` の欠けがあると、最終結果が `incomplete` になり、その欠けを持つことを確かめる。どちらも記録を直接組み、子のプロセスを起動しない | `incomplete` の行き先を変える、欠けを持つプランを `ok` で終える（設計承認ゲートへ進める）と落ちる |
| 11.0.54 までの状態の移行 | `test_crossreview_max_rounds.py` で、`limits.code_rounds`（または `design_rounds`）に 2 を書いた設定で `run` の起動を組み立てると、移行（`_open_session`）に渡す上限が、設定の無いときと同じ値になる | `cfg.max_rounds` を移行へ渡すと落ちる |

詳細設計は [issue-5120-design-detail.md](./issue-5120-design-detail.md) に書く。新設する関数は 4 つで、集計スクリプトの 3 つ（`collect`・`percentile`・`main`）と、延長枠切れの事前判定の `rounds_decide.reserve_short` である。シグネチャを変える関数は `rounds_decide.no_reserve_detail`（停止の文へ設定の案内を載せるため、リンクの有無の引数を足す）の 1 つである。新設する関数が 2 つ以上で、シグネチャを変える関数もあるので、詳細設計を別ファイルにする。

## 設計の結果

| 課題 | 扱い | 統合先 | 触るファイル |
| --- | --- | --- | --- |
| #5120 | 実装する | — | `plugins/ndf/src/ndf/domains/crossreview/criteria_decide.py`、`plugins/ndf/src/ndf/domains/crossreview/settings.py`、`plugins/ndf/src/ndf/domains/crossreview/cli.py`、`plugins/ndf/src/ndf/domains/crossreview/drive.py`、`plugins/ndf/src/ndf/domains/crossreview/rounds_decide.py`、`plugins/ndf/contracts/schemas/ndf-settings/review.schema.json`、`plugins/ndf/contracts/data/ndf-settings-renames.json`、`plugins/ndf/contracts/limits/cross-review.max-rounds.design.json`、`plugins/ndf/contracts/limits/cross-review.max-rounds.json`、`plugins/ndf/contracts/limits/cross-review.extension-rounds.json`、`plugins/ndf/docs/contracts/ndf-settings.md`、`plugins/ndf/skills/cross-review/SKILL.md`、`plugins/ndf/skills/cross-review/docs/03-rounds-and-tests.md`、`docs/glossary/glossary.json`、`docs/glossary/ndf-cross-review.md`、`experimental/ndf/cross_review_rounds.py`、`plugins/ndf/tests/domains/crossreview/test_crossreview_limits.py`、`plugins/ndf/tests/domains/crossreview/test_crossreview_max_rounds.py`、`plugins/ndf/tests/domains/crossreview/test_crossreview_rounds.py`、`plugins/ndf/tests/progress/test_incomplete_report.py`、`plugins/ndf/tests/route/test_templates.py`、`plugins/ndf/tests/core/plan/test_runner.py` |

## 未確認のまま残ること

| 項目 | 内容 |
| --- | --- |
| 規則に当てた実績の偏り | 公開リポジトリ 2 つの記録で、件数はどちらの側も規則の下限に届かない（実測値は [実績の集計](./issue-5120-design-evidence.md) の「見る値」の表の「件数」の行）。実装で集計スクリプトを打ち直した結果が [実績の集計](./issue-5120-design-evidence.md)の表と違うときは、次のように扱う。既定の値が変わらない違い（件数・期間・分布の数）なら、集計した時点と入力の範囲を添えて表だけを直す。規則の結果として既定の値が変わるなら、契約のファイルを書き換えず、新しい集計と値を設計書へ戻して設計承認を取り直す |
| 延長枠切れの止め方 | この設計は、延長枠切れをこれまでの `incomplete` の経路に乗せる。この経路の欠点（push の再試行の待ち、反復上限で欠けが失われること、枠が無いと分かった後の `review-fixed` の起動、レビューより後ろで止まった工程の打ち直しがレビューを回さないこと）は、欠けを保持してその場で止める案で解ける。その案はプランの実行器・`ndf progress`・停止の理由の契約を変える。そのため、設計承認の承認資料の選択肢に、この Issue にその案を足すこと（推奨）と、別の Issue に分けることの 2 つを載せる（「延長枠切れで止まったときの工程の経路」） |
| 工程から起動したレビューが設定の値を使うこと（受け入れ条件 6） | 単体テストは `_run_config` と起動の組み立てまでを縛る。実際のスプリントの設計 PR のレビューが設定の数で回るかは、nd-factory で設定を書いて確かめる。分かるのはリリースの後 |

## 外部の調査

省く: 既存の設定ファイル `.ndf/review.json` の `limits` に同じ形の項目を足す変更で、値は手元の過去の記録から決める。外部の標準・製品・ライブラリで形が決まらない。
