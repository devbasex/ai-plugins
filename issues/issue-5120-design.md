# cross-review のラウンドの上限: 実績から決めた既定の値を、プロジェクトの設定で変えられる（#5120）

これまで、AI のレビュー（cross-review）のラウンドの上限は実績の根拠が無い固定の値で、プロジェクトの側から変える手段も無く、複数の文書を載せる設計 PR で上限を使い切って止まった。この設計では、過去のレビューの記録に決めた規則を当てて既定の値を決め、根拠を文書に残す。今回の記録は件数が規則の下限に届かず、規則では値を決められない。そこで、利用者の決定（2026-12-02 の設計承認ゲートの変更要求）により、既定の値を多めの初期値（設計 PR の通常ラウンド 5・ほかの通常ラウンド 10・延長ラウンド 15）に上げる。止まりを防ぎ、集計を取り直して統計で絞っていくためである。そのうえで `.ndf/review.json` の `limits` に 3 つの値を書けるようにし、レビューが起動の時点でその値を読むので、止まりやすいプロジェクトは設定で上限を上げられる。実績の集計は [issue-5120-design-evidence.md](./issue-5120-design-evidence.md) に、採らなかった案は決定の記録にある。

## 今の姿

何が起きたか・目的・受け入れ条件は要求仕様書（[issue-5120-requirements.md](./issue-5120-requirements.md)）にある。この文書は、どう解くかとその理由だけを書く。

これまで、レビューのラウンドの上限は 3 つの値で決まり、どれも NDF の中の既定の値だった。スプリントの工程が打つ `ndf cross-review run` は `--max-rounds` を渡さない。そのため、工程のレビューはいつも既定の値で回っていた。渡さないことは、2026-12-02 に `grep -rn "max-rounds\|max_rounds" plugins/ndf/src/ndf/progress` が 0 件であることで確かめた。

```mermaid
graph TD
    A["ndf cross-review run<br>工程は --max-rounds を渡さない"] --> B["cli._run_config"]
    B -->|"通常ラウンド"| C["contracts/limits の既定<br>これまで 設計 3・実装 4"]
    B --> D["drive._plan"]
    D -->|"延長ラウンド"| E["contracts/limits の既定<br>これまで 2"]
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
    D["contracts/limits の既定<br>設計 5・ほか 10・延長 15<br>集計で絞っていく初期値"] --> S
    S --> C["_run_config<br>通常ラウンドだけ --max-rounds を優先"]
    C --> P["RunConfig<br>max_rounds・extension_rounds"]
    P --> L["drive._plan<br>区分ごとにラウンドを数える"]
```

この設計では、次のようにする。

- 既定の値は、過去のレビューの記録に規則を当てて決め、集計と規則を文書に残す。今回の記録では件数が足りず、規則では値を決められない。そこで、利用者の決定により、設計 PR の通常ラウンドを 3 から 5 に、ほかの通常ラウンドを 4 から 10 に、延長ラウンドを 2 から 15 に上げる。これは多めの初期値で、件数が下限に届いたら規則で絞る（決定 1）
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
| `cli._run_config`（変える） | 引数の有無で分けるのは `max_rounds` だけである。`--max-rounds` があればその値、無ければ設定の `design_rounds`（設計 PR）か `code_rounds`（ほか）を `max_rounds` に入れる。`extension_rounds` は、`--max-rounds` の有無によらず、いつも設定の値（書かれていなければ既定）を入れる。11.0.54 までの状態の移行（`_open_session`）には、`max_rounds` も新しい既定も渡さず、移行用の旧い上限を渡す（「設定を変えて再開するとき」） |
| `settings.legacy_max_rounds`（新設） | 11.0.54 までの状態の移行で使う上限を、移行用の契約のファイルから読む。新規のレビューの既定（`default_max_rounds`）とは別の値で、既定を上げても変わらない |
| `contracts/limits/cross-review.legacy-max-rounds*.json`（新設） | 移行用の旧い上限。設計 PR 用（`.design`）が 3、ほかが 4 で、これまでの既定と同じ値に固定する。読む側は `settings` |
| `drive._plan`（変える） | 予備延長枠の基本の大きさを、`contracts/limits/` の既定を直接読まずに `cfg.extension_rounds` から取る。定数 `EXTENSION_ROUNDS` を消す |
| `contracts/limits/cross-review.max-rounds.design.json`・`cross-review.max-rounds.json`・`cross-review.extension-rounds.json`（変える） | 新規のレビューの既定の値（移行用の `cross-review.legacy-max-rounds*.json` は変えない）。設計 PR の通常ラウンドを 3 から 5、ほかの通常ラウンドを 4 から 10、延長ラウンドを 2 から 15 に変える。説明に、集計で規則が値を決められず、多めの初期値を置いて集計で絞ることを書き、読む側の名前（`read_by`）を `settings` にそろえる |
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
| `limits` に旧版のキー `rounds` が残っている | 同じ `invalid`。止めた理由（`limits.rounds` は 3 つのキーに置き換えて廃止した）と、移行の手順を文に載せる。手順は、元の clone で `ndf settings migrate --root <元の clone>` を打って示された差分を確かめ、示された `--apply <差分のハッシュ>` を付けて打ち直して適用することである。`rounds` は改名表に載る既知のキーの名前で、利用者が書いた値ではないので、名前を文に載せる。書かれた値は載せない |
| `limits` にそれ以外の知らないキー | 同じ `invalid`。許すキーの一覧を文に載せる。書かれた知らないキーの名前は載せない |
| `.ndf` か `review.json` がシンボリックリンク | リンク切れ・JSON として読めない・既存の設定項目（`version`・`focus`・`fixer_sessions`）の検査エラーなら、これまでどおり `invalid` で止まる。それらの検査を通った設定に限り、これまでどおり `limits` を読まず既定を使い、警告（`limits_ignored`）を出して続ける。この設計で足す 3 つのキーも、同じく読まない |
| 延長ラウンドが要るのに予備延長枠が残らない（延長枠切れ） | これまでどおり `incomplete`（欠けの種類 `no_extension_round`）で止まる。止まり方は変えない |
| 延長枠切れの停止の文: 設定を直す操作（この設計で足す） | worktree を作った元の clone（メインディレクトリ）の `.ndf/review.json` で、`limits.extension_rounds` を下の「続けるのに要る値」以上にする操作を載せる。元の clone と書くのは、`run` をレビュー対象の worktree から起動しても、`read_settings` が上限を読むのは元の clone の設定だからである |
| 延長枠切れの停止の文: 設定を直した後の続け方（この設計で足す） | 工程から始めたレビューは、工程の結果の `routes.retry` を実行し、続けて同じステートマシン ID を指定して `ndf progress next <machine_id>` を打つ。単独で始めたレビューは、同じ区分を指定して `ndf cross-review run` を再実行する。工程の続け方が効く範囲は、「延長枠切れで止まったときの工程の経路」の最後にある。工程から始めたレビューでは、この操作を利用者が打つのではなく、conductor が利用者に問い、回答を受けて実行する（「止まった後に利用者へ問う手順」） |
| 延長枠切れの停止で、同じ起動に `limits_ignored` の警告が出ていた | `limits_ignored` は、`.ndf` か `review.json` がシンボリックリンクで、`limits` を読まなかった起動に付く警告である。このときは、停止の文に、元の clone の `.ndf` と `review.json` をシンボリックリンクでない実体にしてから再実行する操作を足す。リンクのままでは、上げた値が読まれないからである |
| 延長枠切れの停止の文: これまでからある説明 | 名前付きの区分では変更要求の回数を予備延長枠に足さない、という説明は、これまでの停止の文にある。この設計でも消さない |
| 進行中に `extension_rounds` を下げて再開したため、最後のラウンドが直した修正を相手役が読む延長ラウンドが残らない | 最後のラウンドが、critical と同じに扱う項目を修正担当に直させた場合に起きる。critical と同じに扱う項目は、critical の指摘・重要度が無いか尺度に無い指摘・まだ直すか見送るかが決まっていない足すべき内容（`--findings`）の 3 つである（[cross-review-bounded-rounds.md](../docs/specifications/cross-review-bounded-rounds.md)）。これらを直した修正は、延長ラウンドで相手役に読ませる決まりである。これまでは `rounds_decide.next_slot` の `ValueError`（実装の誤りの検知）を `drive` が `precondition` にしていた。上限を設定で変えられると、この状態は利用者の操作で起きる。そのため、この設計では延長枠切れと同じ `incomplete`（`no_extension_round`）で止め、停止の文も延長枠切れと同じにする |
| 上の行の例 | 旧い上限 3 で延長を 2 回使い、最後のラウンドで critical を直した直後に中断した。上限を 2 に下げて再開した |
| 上の行の止め方 | 判定待ちのラウンドの再開を除き、予備延長枠が残らず、区分の最後のラウンドに critical の印と未レビューの修正がそろっていれば止める。critical 相当の指摘をすべて見送り、テストの修正だけを送った場合も含む。判定は `rounds_decide.reserve_short` が行い、条件の正本は[詳細設計の `reserve_short` の事後条件](./issue-5120-design-detail.md#ラウンドの計画と延長枠切れの停止構成要素-driverounds_decide)にある。critical の印と未レビューの修正がそろうかは `rounds_decide.fixed_critical` が見る。`fixed_critical` は、下の「延長枠切れの欠けに載せる値」の未レビューの判定（`unreviewed_fix`）に、修正の前に付いた critical の印の条件を加えたものである。major の修正だけが残る記録は止めず、テストの再開へ進める。判定は `drive._rounds_from` の始め、止まったラウンドテストの再開（`_tests_resume`・`drive_tests.resume_tests`）より前に行う。そのため、修正の後にテストが `not_run` で止まった記録から再開するときも、テストを回さず、修正担当も起動せず、状態ファイルを書き換えない。直した修正は、相手役が読む前の記録のまま残る。停止の文には、使用済みの延長の数と、続けるのに要る値を載せる。設定を戻して再実行すれば、同じ区分で延長ラウンドから続く |
| 上の行で止めない場合 | 最後のラウンドが前の修正を読むために始まった延長ラウンドで、そのラウンド自身は何も直さず、テストだけが `not_run` で止まった場合は止めない。レビュー待ちの修正が無く、テストを再開して通れば収束するからである。この場合は、設定を変えずにテストの再開へ自動で進む。利用者に `extension_rounds` の引き上げを求めるのは、追加のレビューが要る場合だけである |

### 続けるのに要る値

続けるのに要る `extension_rounds` の値は、次の式で求める。予備延長枠は、設定の値に承認ゲートの変更要求の回数を足した大きさだからである（`rounds_decide.plan`）。

- 要る値 = 使用済みの延長ラウンドの数 + 1 − 変更要求による加算。1 より小さければ 1
- 変更要求による加算は、既定の区分では `--gate-rejections` と状態に記録済みの回数の大きい方、名前付きの区分では 0
- 例: 既定の区分で加算が 2、延長を 3 回使った状態なら、要る値は 2（3 + 1 − 2）。名前付きの区分で延長を 3 回使った状態なら 4

要る値で保証するのは、延長ラウンドを 1 回始められることだけである。延長ラウンドはいつも最後のラウンドとして扱われる。そのため、そのラウンドで critical と同じに扱う項目が 1 件でも残ると、予備延長枠が残らないので、`rounds_decide.pre_fix` が修正の前に `max_rounds` で止める。critical と同じに扱う項目は、修正の前の判定（`drive._judged`）が `rounds_decide.critical_like` で数えるものと同じで、critical の指摘・重要度が無いか尺度に無い指摘・まだ直すか見送るかが決まっていない変更要求（`--findings` で渡した項目）の 3 つである。たとえば、前の区分が `max_rounds` で critical を直さずに止まり、掛け直しが延長枠切れになった場合、要る値で再開しても、同じ項目が残れば修正へ進めず、相手役の起動 1 回分の費用だけを使う。これらを直して相手役に読み直させるには、要る値に 1 を足した値が要る。

この設計では、推奨の値（`recommended`）を、再開する前に分かる事実から決める。

| 停止の時点で分かること | 推奨の値 | 理由 |
| --- | --- | --- |
| まだ直すか見送るかが決まっていない変更要求（欠け `unhandled_finding`）が 1 件以上残る | 要る値 + 1 | 同じ変更要求を渡して再開すると、修正担当が扱う前に `journal.pending` がその要求を返し、`critical_like` が真になる。要る値の 1 回分では `pre_fix` が修正の前に止めるので、修正と読み直しまで進められる値を 1 回の質問で勧める。要る値だけでは、修正に着手できないレビューが 1 ラウンド増え、相手役ごとに CLI を 1 回起動したうえで、復旧の質問の対象外の `max_rounds` の停止へ移る |
| 上の欠けが無い | 要る値 | critical の指摘や重要度の無い指摘は、相手役が読み直すと解消されることがあり、残るかは延長ラウンドを回すまで分からない。残らなければ 1 回で収束する |

推奨の値と要る値が違うときも、要る値は利用者が選べる値として質問に示す。質問の `explanation` には次の 2 つを書く。止める条件の文は、`critical_like` と同じ 3 つの項目から組み、critical だけに絞らない。

- 要る値で回せるのは延長ラウンド 1 回で、critical と同じに扱う項目が残ると直さずに止まること
- それらを直して読み直させるのに要る値（要る値 + 1）

質問の材料には、未解決の指摘の重要度別の件数と、まだ直すか見送るかが決まっていない変更要求の件数（どちらも `findings`）を載せる。利用者は、critical が 0 件でも変更要求が残っていれば 1 回分では足りないと読める

### 設定を変えて再開するとき

設定の値は起動のたびに読むので、止まったレビューを再開する前に利用者が値を変えることがある。この設計では、変えた値がどこから効くかを次のように決める。

| 場面 | 扱い | 理由 |
| --- | --- | --- |
| 判定待ちのラウンド（相手役の結果を保存した後、判定の前に止まった）の再開 | 保存した種類（`kind`）と最後のラウンドか（`last`）のまま判定する（`rounds_decide.resumed_slot`）。変えた通常ラウンドの値は、その次に計画するラウンドから効く | 保存した結果は、その種類と `last` で回したラウンドのものである。判定の前に書き換えると、同じ記録から打ち直しのたびに違う判定が出る（Value 3）。代償として、通常ラウンドを 4 から 2 に下げて第 2 ラウンドの判定待ちから再開すると、そのラウンドは最後と扱われないので、修正の後に次のラウンドを計画する。通常ラウンドは 2 回で使い切っているので、次は延長ラウンドになる。そのため major の指摘だけを直した場合も、延長を 1 回使う。上げた場合は、`last` が付いた判定待ちのラウンドはそのまま最後として判定し、次の起動から上げた値で数える |
| 延長枠切れと、進行中に延長の上限を下げた場合の停止 | 上の失敗の表のとおり `incomplete`（`no_extension_round`）を返す。工程のプランは、これまでの延長枠切れと同じ経路を通り、設計承認ゲートには着かない。経路は下の「延長枠切れで止まったときの工程の経路」にある | 延長枠切れは、これまでも同じ経路で止まっていた。停止の原因が設定の変更でも、欠けと次の操作を工程の結果に載せて人へ戻す点は同じなので、経路を 1 つに保つ。止め方の案と費用の比較も、同じ節にある |
| 11.0.54 までの状態ファイルを新しい保存先へ移すとき | 移す判定待ちのラウンドの種類を決める上限に、プロジェクトの設定の値も、新規のレビューの既定（`default_max_rounds`）も使わない。移行用に別の契約のファイル（`cross-review.legacy-max-rounds.design.json` が 3、`cross-review.legacy-max-rounds.json` が 4）を置き、`settings.legacy_max_rounds` で読む。`run` は `--max-rounds` か、渡さなければ `legacy_max_rounds(cfg.every_section)` を `_open_session` に渡す。`report` などの状態を開くコマンド（`_state_session`）は `legacy_max_rounds(False)` を渡す。`cfg.max_rounds`（設定の値を含む）は渡さない | 移す記録は旧版が旧い上限（設計 PR 3・ほか 4）で回したものである。この設計の前の版で移した結果と同じにするため、移行の上限をその値に固定する（Value 3）。次の判定は、11.0.54 の規則ではなく、移した後の版の規則である。11.0.54 は起動ごとに上限を数えて、枠を使い切ると `max_rounds` で終え、責了（`signed_off`）の終わり方を持たなかった。移した後の規則では、上限 3 で移すと、旧い設計 PR の第 3 ラウンドの判定待ちに `last` が付き、critical と同じに扱う項目の無い修正は責了で終わる。新しい既定 5 で移すと、第 3 ラウンドに `last` が付かず、修正の後に追加のレビューへ進む。既定は Task 5 で 3 から 5、4 から 10 に上がるので、`default_max_rounds` を渡すと、同じ記録の行き先がこの設計の前後で変わる。設定の値も同じ理由で使わない。この移行には、入口による違いがもともとある。設計 PR の `run` は設計用の 3、`report` などはいつも実装用の 4 で移すので、設定が無くても、最初に開いたコマンドで移した結果が変わる。この違いは以前からあり、この設計では変えない。設定の値を使うと、この違いに加えて、プロジェクトが書いた値によっても移した結果が変わる。そのため、設定の値も使わない。入口による違いを直す Issue は「cross-review: 11.0.54 までの状態の移行で、最初に開いたコマンドによって判定待ちのラウンドの分類が変わる」（ https://github.com/devbasex/ai-plugins/issues/5147 ）である。移行の処理と移行用の契約のファイルは、保持の日数が過ぎた後の版で一緒に消す |

#### 延長枠切れで止まったときの工程の経路

延長枠切れで止まったときの工程の経路は、これまでの延長枠切れと同じで、この設計は変えない。予備延長枠を使い切った通常の停止は、これまでも `incomplete` でこの経路を通っていた。この設計で経路が変わるのは、進行中に `extension_rounds` を下げて再開した場合だけである。この場合は、これまで `precondition`（実装の誤りの検知）で止まっていた。下の手順のうち「`precondition` で止めていたこれまで」と比べる箇所と、「増える処理」の 2 つの表と、「止め方の案」の表は、この場合についての比較である。経路は、設計 PR のドキュメントレビュー（`design-pr-review`）と実装 PR（`impl`）で違うので、分けて書く。

##### 設計 PR のドキュメントレビュー（`design-pr-review`）の経路

`design-pr-review` のプラン（`contracts/templates/design-pr-review.json`）とステップの部品（`contracts/templates/parts/steps.json`）では、次のように進む。

1. レビューのステップが `incomplete` で終わる。`ndf cross-review run` は、止める前に結果の要約を書き、レビューした PR を確かめる（`drive._summary`）。`precondition` で止めていたこれまでは、この処理を通らなかった。欠けは結果の `outputs.gaps` に載る。`on_cause` の `incomplete` により、設計の検査へ進む
2. 設計の検査（`ndf records design check`）が通れば push する。push が拒まれると、30 秒待って 1 回だけ再試行する（`push` の `retry`）。それでも拒まれれば、worker（修正担当）が直して（`fix-push`）、設計の検査からやり直す
3. 設計の検査が落ちると、同じ原因の回数を数え（`ndf route repeat`。`design-check-repeat`）、worker が直し（`design-check-fix`）、直した版をレビューし直す（`review-fixed`）。このレビューは新しい `ndf cross-review run` の起動で、PR を GitHub から読み直し、要約を書く。同じ区分なので予備延長枠が残らず、相手役を起動せずに `incomplete` で終わる。`review-fixed` は `incomplete` の行き先を持たないので、プランはそこで止まる
4. 同じ原因の回数が上限に達すると、`ndf route repeat` が `fix_limit` でプランを止める。`review-fixed` には進まない。このとき、手順 1 で得た欠け（`no_extension_round`）と続けるのに要る値は、工程の結果に載らない。プランの実行器（`core/plan/runner.py` の `_stop_gaps`）と `ndf progress`（`progress/run_failed.py` の `failed_gaps`）は、停止の理由が `incomplete` のときだけ欠けを結果に載せるからである。利用者に伝わるのは、設計の検査の反復上限だけである
5. push まで終わっても、プランの最終結果は `incomplete` になる。`core/plan/runner.py` の `_finished_result` が、ステップが残した欠け（`outputs.gaps`）を見て `incomplete` を返すからである
6. `ndf progress` は、プランの `incomplete` を受けて工程を失敗にし、欠けの一覧を結果に載せる。設計承認ゲートへは進まない

`precondition` で止めていたこれまでと比べて増える処理は、経路ごとに次のとおりである。どの経路も、相手役（レビューする AI）は起動しない。push のステップは、試行のたびに先にリモートのブランチの先頭を `git ls-remote` で読み（`probe`）、手元の HEAD と一致していれば `git push` を打たずに済んだと扱う（`core/plan/steps.py` の `_probe`）。`review-fixed` の `ndf cross-review run` は、PR を GitHub から読み、PR のブランチとマージ先を `git fetch` で取得する。

枠切れを返すレビューの起動は、`incomplete` で止まるときも `cli._run_locked` から `_report` を呼び、`cli_report._publish` で結果を PR へ公開する。`precondition` で止めていたこれまでは、この処理を通らなかった。この公開の処理は、レビューの起動 1 回ごとに次のリモート操作を行う（以下「公開 1 回分」）。回数は、同期するスレッドと起票の候補があるかで変わる。

| 公開の処理 | 照会 | 書き込み |
| --- | --- | --- |
| PR の記録のコメント（`hub.comment`） | 無し | 1 回（前の回のコメントがあれば書き換える） |
| 指摘のスレッドの同期（`threads.sync`）。同期の対象が無い | 0 回 | 0 回 |
| 同上。同期の対象がある | `port.changed()` と `port.open_threads()` で 2 回。レビューを書いたときは、ID を埋める読み取りを足す | 状態が変わったスレッドごとに 1 回 |
| 起票の候補がある（`_file_leftovers`） | 候補ごとの照会 | 候補ごとの起票 |

初回の `review` は、どの経路でも公開 1 回分を足す。`review-fixed` を起動する経路では、その起動ごとに公開 1 回分をもう 1 つ足す。下の表の「公開」は、この表の操作を指す。

| 経路 | 増える CLI・プロセスの起動 | 増えるリモートの照会・取得 | 増えるリモートへの書き込み | 増える待ち | 工程の結果の欠け |
| --- | --- | --- | --- | --- | --- |
| 検査が通り、push も通る | `ndf records design check` 1 回、`git ls-remote` 1 回、`git push` 0〜1 回 | `git ls-remote` 1 回、初回の `review` の公開 1 回分の照会 | 初回の `review` の公開 1 回分の書き込み。push はブランチが同期済みなら 0 回、そうでなければ 1 回 | 無し | 載る |
| 検査が通り、push が 1 回拒まれる | 上に加えて `git ls-remote` 1 回、`git push` 0〜1 回 | `git ls-remote` 1 回を追加 | push 0〜1 回を追加 | 30 秒 | 載る |
| 検査が通り、push が 2 回拒まれる | 上に加えて worker 1 回、`ndf records design check` 1 回、push の試行（`git ls-remote` と `git push`）1 回以上 | 試行ごとに `git ls-remote` 1 回 | 試行ごとに push 0〜1 回 | 30 秒以上 | 載る |
| 検査が落ち、直した版をレビューし直す | `ndf records design check` 1 回、`ndf route repeat` 1 回、worker 1 回、`ndf cross-review run` 1 回 | `review-fixed` の起動ごとに、PR の取得（GitHub API）1 回と `git fetch` 1 回。初回の `review` と `review-fixed` の起動ごとに、公開 1 回分の照会 | 初回の `review` と `review-fixed` の起動ごとに、公開 1 回分の書き込み。push は無し（プランは push の前に止まる） | 無し | 載る |
| 検査が落ち、同じ原因の回数が上限に達する | `ndf records design check` 1 回、`ndf route repeat` 1 回（これより前の回の worker・レビューし直しを含むことがある） | 初回の `review` の公開 1 回分の照会と、前の回の `review-fixed` の分 | 初回の `review` の公開 1 回分の書き込みと、前の回の `review-fixed` の分 | 無し | 載らない（手順 4） |

##### 実装 PR（`impl`）の経路

実装 PR のプラン（`contracts/templates/impl.json`）では、これまでどおり、延長枠切れのレビューは CI まで進んでから止まる。この設計はこの経路を変えない。このプランは、レビューが未解決の指摘を残して `incomplete` で終わっても、CI まで通してから止める作りだからである（テンプレートの `summary`）。延長枠切れのレビューはどのコミットも読まないので、読んだ HEAD の記録が空のまま、未解決のフラグだけが残る。

1. レビューのステップ（`review`）が `incomplete` で終わり、`on_cause` により未解決のフラグを置く（`mark-unresolved`）
2. push する（`push-reviewed`）。レビューはコミットを足さないので、多くの場合はリモートの先頭と一致し、`git push` を打たない
3. 今の HEAD がレビューした HEAD かを確かめる（`review-head`）。読んだ HEAD の記録が空で未解決のフラグがあるので、通す
4. CI を待つ（`ci`。`ndf ci watch`）
5. CI が通った HEAD がレビューした HEAD かを確かめる（`head-reviewed`）。3 と同じ理由で通す
6. 未解決の指摘が無いかを確かめ（`resolved`）、フラグがあるので `incomplete` でプランを止める。工程の結果の欠けは、`resolved` のステップの欠け 1 件（欠けの種類 `step`。理由は「レビューがどのコミットも読まずに incomplete で終わった（延長ラウンドが残らないなど）」）になる。プランの実行器（`core/plan/runner.py` の `_stop_gaps`）は、止まった最後のステップの欠けだけを引き継ぐからである。レビューのステップが返した欠け（`no_extension_round`）と続けるのに要る値は、工程の結果に載らない

`precondition` で止めていたこれまでは、レビューのステップでプランが止まり、上の 1〜6 を通らなかった。正常な経路で増える処理は次のとおりである。どれも相手役は起動しない。

| 増えるもの | 回数 |
| --- | --- |
| プランのステップ | 6（`mark-unresolved`・`push-reviewed`・`review-head`・`ci`・`head-reviewed`・`resolved`） |
| リモートの照会 | `git ls-remote` 1 回（`push-reviewed` の `probe`）と、`review` の公開 1 回分の照会 |
| リモートへの書き込み | `review` の公開 1 回分（「設計 PR のドキュメントレビュー」の経路の公開の表）。push はブランチが同期済みなら 0 回、そうでなければ 1 回 |
| CI の待ち | `ndf ci watch` 1 回。CI が終わるまで、工程の結果は返らない |
| 工程の結果の欠け | `resolved` の欠けだけが載る。`no_extension_round` と続けるのに要る値は載らない |

この経路には、設計 PR の経路に無い問題が 3 つある。

- 続けるのに要る値は、レビューのステップで決まっている。それでも、CI が終わるまで工程の結果は返らず、返った結果にもその値は載らない
- push と CI を通った場合、プランは `resolved` で止まる。工程の打ち直しは止まったステップから始まるので、`extension_rounds` を上げて `routes.retry` を打っても、レビューを回さずに `resolved` で再び `incomplete` になる。つまり、上限を上げて同じ区分で続ける手段が無い。続けるには、前の工程から開き直して、新しい区分で通常ラウンドから回すことになる（下の「止まった後に利用者へ問う手順」の選択肢 C にあたる操作。ただしこの停止は問う手順の対象外で、これまでどおり失敗した工程として報告する）
- 枠切れの後に、別の理由でプランが止まることもある。共有の `ci` のステップは、テストの落ちで `repeat-check` へ、マージ先との衝突で `base-sync` へ進み、その先の反復上限などで止まる。この場合の工程の結果は、その停止の理由と欠けになり、最初の枠切れは結果に残らない。この設計では、この停止を利用者へ問う手順の対象にしない（「対象にする停止」）

この処理を枠切れの後に通す必要は、動作の面では無い。CI の結果は、利用者が上限を上げて再開するかどうかの判断に使わないからである。この設計の案でこの経路を残すのは、変える範囲を cross-review の中に収めるためだけである（下の「止め方の案」）。

止め方の案は、次の 3 つである。

| 案 | 工程の結果 | 増える処理 | 必要な変更 |
| --- | --- | --- | --- |
| これまでの `incomplete` の経路に乗せる（この設計の案） | 多くの経路で、工程の失敗に欠けの種類 `no_extension_round` と次の操作が載る。設計 PR の反復上限の経路では載らない。実装 PR では CI が終わってから止まり、未解決の指摘が残るという欠けだけが載る | 上の 2 つの表のとおり | `cross-review` の中だけ |
| `precondition` のまま止める（これまで） | 実装の誤りとして止まり、欠けと次の操作が工程の結果に載らない | 増えない | 無し |
| 欠けを保持して、その場で止める | 設計 PR でも実装 PR でも、レビューのステップの時点で欠けと次の操作が工程の結果に載る。打ち直しはレビューのステップから始まる | 増えない。push の再試行の待ちも、実装 PR の CI の待ちも無い | 下の表のとおり |

`on_cause` は停止の理由の名前だけで行き先を選ぶ。そのため、延長枠切れと、ほかの `incomplete`（未解決の指摘を残して終わったレビュー。設計の検査と push へ進むべきもの）を見分けられない。その場で止める案では、延長枠切れに新しい停止の理由を足し、その理由の既定の動作をプランの停止にする。テンプレートの既存の `on_cause` の `incomplete` は、これまでの結果を受ける経路としてそのまま残る。変更が要る箇所と、回帰の確認だけが要る箇所は、次のとおりである。

| 箇所 | 扱い | 理由 |
| --- | --- | --- |
| `cross-review`（`drive._rounds_from` の停止の理由） | 変更 | 延長枠切れを新しい停止の理由で返す |
| 停止の理由の契約（`contracts/causes/` に 1 件足す） | 変更 | 新しい理由の意味と既定の動作（停止）を宣言する |
| `core/plan/runner.py` の `_stop_gaps`、`progress/run_failed.py` の `failed_gaps` | 変更 | 今は `incomplete` のときだけ欠けを結果に載せる。新しい理由でも欠けを載せる |
| レビューを起動するテンプレート（`check`・`cross-review`・`design`・`design-pr-review`・`document-review`・`impl`。`design`・`design-pr-review`・`document-review` は `review-fixed` も持つ） | 回帰の確認だけ | `on_cause` に新しい理由を書かないので、既定の停止になる。`incomplete` の行き先は変えない。`impl` では、延長枠切れのレビューが `mark-unresolved` から `resolved` へ進まず、レビューのステップで止まることを確かめる |
| レビューのステップを持たないテンプレート（`fix` など） | 対象外 | 新しい理由を返すステップが無い |

この設計は、これまでの `incomplete` の経路に乗せる案を採り、推奨もこの案にする。延長枠切れの通常の停止は、これまでもこの経路を通っていた。上限を下げた再開で増える費用は、その通常の停止と同じ大きさである。一方で、この経路には次の欠点がある。

- push が拒まれると、利用者が案内を受けるまでに 30 秒の再試行の待ちが入る
- 設計の検査が反復上限に達すると、`no_extension_round` と続けるのに要る値が工程の結果から失われる（手順 4）
- 設計の検査が落ちると、予備延長枠が無いと分かっていても `review-fixed` が `ndf cross-review run` を起動し、PR を取得し直して同じ枠切れを返す。続けるのに要る値は手順 1 で決まっているのに、worker の修正が終わるまで利用者に届かない
- 工程の打ち直しは止まったステップから始まる。レビューのステップ（`review` か `review-fixed`）より後ろ（`fix-push`・`design-check-repeat` など）で止まった工程は、`extension_rounds` を上げて打ち直してもレビューを回さず、保存済みの欠けのせいで再び `incomplete` になる
- 実装 PR では、枠切れの後に 6 つのステップと CI の待ちが入り、工程の結果は CI の終わりまで返らない。返った結果にも `no_extension_round` と続けるのに要る値は載らない。また、プランが必ず `resolved` で止まるので、上限を上げて同じ区分で続けることができない（「実装 PR（`impl`）の経路」）

その場で止める案は、これらをすべて解く。それでもこの設計の案を推すのは、変える範囲を cross-review の中に収めるためである。その場で止める案は、プランの実行器・`ndf progress`・停止の理由の契約を変え、レビューを起動するすべてのテンプレートの回帰の確認を要する。この Issue の目的（ラウンドの上限を実績と設定で決める）とは別の、工程の止め方の変更である。この設計書の本文・テスト設計・触るファイルと、実装計画の単位「延長枠切れの停止」（Task 4）も、この設計の案で書いている。

ただし欠点が残るので、どちらにするかは承認する人が決める。設計承認の承認資料の選択肢に、次の 2 つを載せる。

1. この設計の案のまま進め、その場で止める案は別の Issue に分ける（推奨）。上の 5 つの欠点は、その Issue が解くまで残る
2. この Issue に、その場で止める案を足す。選ばれたら、上の表の変更と、延長枠切れからの打ち直しがレビューのステップから始まることのテストを設計書と実装計画に足し、承認を取り直す。実装 PR では、CI はレビューを続けて収束した後に、これまでどおりプランの中で回る。枠切れで止まった時点では CI を待たない

工程を続ける操作は、レビューを始めた方法で違う。

- 工程から始めたレビュー: 元の clone の `.ndf/review.json` を直した後、工程の結果の `routes.retry`（`ndf progress retry <machine_id> <工程> --reason <理由>`）を実行する。続けて、そのコマンドと同じステートマシン ID を指定して `ndf progress next <machine_id>` を実行する。失敗した工程の打ち直しは世代も戻し回数も変えないので（`progress/folding.py` の `_started`）、工程は同じ区分の名前でレビューを起動し、使用済みの数を引き継ぐ。`ndf cross-review run` だけを手で打ち直しても、`ndf progress` の上の工程は失敗のままで、設計承認へ進まない
- 単独で始めたレビュー: 同じ区分を指定して、`ndf cross-review run` を再実行する

工程から始めたレビューの上の操作で続くのは、打ち直しがレビューのステップ（`review` か `review-fixed`）を通る場合だけである。打ち直しの再開点は `invoke.plan_start` が決め、その判定は下の「結果に載せる続け方」の `passes_review` である。プランがレビューより後ろのステップ（`fix-push`・`design-check-repeat` など）で止まった場合は、次のとおりである。

- 打ち直しは止まったステップから始まり、レビューを回さない。ステップが残した欠けのせいで、工程は再び `incomplete` になる（上の欠点の 4 つ目）
- この設計の案では、この場合に同じ区分で工程を続ける手段を用意しない。用意するには、打ち直しをレビューのステップから始めるよう、プランの実行器か `ndf progress` を変える必要がある。それは、その場で止める案と同じ変更である
- そのため、停止の文の続け方は、打ち直しがレビューのステップを通る場合に限ると明記する。停止の文はレビューのステップが書くので、後ろのステップのどこでプランが止まるかを知らないからである
- この場合は、下の「止まった後に利用者へ問う手順」で A を載せないので、この設計では問わない。結果の `metrics.recovery` の `choices` は空になり、conductor は止まった工程と、利用者が取れる手段（前の工程に戻す・中止する）を報告に書いて待つ（同じ節の保留の範囲）。push と CI を通った実装 PR は、`resolved` の欠けから延長枠切れを見分けられないので、問う手順の対象外にし、これまでどおり失敗した工程として報告する（「対象にする停止」）。同じ区分で続ける手段は、承認資料の選択肢 1 で分ける Issue で決める。承認資料の選択肢 2 が選ばれれば、レビューのステップで止まるので、この場合は起きない

#### 止まった後に利用者へ問う手順

これまで、延長枠切れで止まった工程は、欠けと次の操作を工程の結果に載せて止まるだけだった。誰が利用者に判断を求め、回答を受けて何をするかは決まっていなかった。そのため、利用者は停止の文を読んで、復旧の手順を自分で組み立てる必要があった。

この設計では、続け方の選択肢を `ndf progress` が組み、conductor（利用者と対話しているセッション。`development-workflow` の `references/agent-layers.md`）が AskUserQuestion で問う。選択肢と載せる条件をスクリプトで決めるのは、次の 3 つのためである。

- `ndf progress next` と `ndf progress wait` のどちらで停止を受けても、同じ選択肢が出る。2 つは失敗の結果を同じ関数（`progress/run.py` の `_failed_report`）で組むので、そこへ足す
- 選択肢の条件を、手順書の文ではなく、止まった結果を入力にした単体テストで確かめられる
- 人へ問えない実行（Factory の `NDF_FACTORY_RUN` など）も、同じ結果 JSON から同じ選択肢を読める。読んだ後に回答を返す経路は、この設計では決めない（「未確認のまま残ること」）

worker と supervisor は人へ問えないので、この手順を持たない。この質問は、新しい承認ゲートではない。設計承認と本番配布の 2 つの承認ゲートは変わらない。

##### この設計で実装する範囲と、利用者の判断を待つ範囲

利用者の変更要求に対し、この設計で実装するのは次の範囲である。

- 対象にする停止（下の表）で、AskUserQuestion で「A. 上限を上げて再開する」「C. 前の工程に戻す」「D. このスプリント全体を中止する」を問い、回答を記録して実行する。A を載せられる停止だけで問う
- 回答の記録・設定の書き換え・打ち直しを 1 つのコマンド（`ndf progress recover`）で行い、中断しても記録から続ける

次の 4 つは、この設計では実装せず、設計承認で利用者が決める（「未確認のまま残ること」）。どれも、今の仕組みのままでは正しく作れないからである。

| 保留する範囲 | 保留する理由 |
| --- | --- |
| 「そのまま通過とする」（B） | 工程を手で終えるのに要る記録が、延長枠切れの停止には無い（下の「B を載せない理由」） |
| A を載せられない停止で、C と D だけを選択肢にして問うこと（今の規則では、C と D は A を載せる停止でだけ出す） | C と D は、今ある問い合わせの区分（質問の `metadata.source` に付ける値。レビューのラウンドを数える区分とは別のもの）のどれにも当たらない。問い合わせの区分の無い質問は出せない（並列開発のレーンでは hook が拒む）。この停止では問わない。`metrics.recovery` の `choices` を空にし、conductor は止まった工程と、利用者が取れる手段（前の工程に戻す・中止する）を報告に書いて待つ |
| 対象外の停止（下の表）で問うこと | 結果から停止の原因を確かめられない |
| Factory の実行（`NDF_FACTORY_RUN`）で回答を返す経路 | 結果の `metrics.recovery` は読めるが、回答を受けて `recover` を打つ経路が Factory に無い |

##### 対象にする停止

対象は、工程のプランのテンプレートと欠けの組で 1 つの規則に決める。`recovery_of` はこの表だけで判定する。

| テンプレート | 欠け | 対象か | 理由 |
| --- | --- | --- | --- |
| `design-pr-review`（設計 PR のドキュメントレビュー） | 種類 `no_extension_round` | 対象 | 欠けが延長枠切れを示し、続けるのに要る値を持つ |
| `impl`（実装単位を使わない実装 PR） | `resolved` のステップの欠け | 対象外 | `resolved` は、延長枠切れでも、レビュー済みの HEAD に未解決の指摘が残ったときでも同じ欠けを返し、区別できない。延長枠切れの説明や `required` を載せると、延長枠が残っている PR まで枠切れと報告してしまう。打ち直しも `resolved` から始まりレビューを通らない |
| `cross-review`（コードレビューの工程）など、上の 2 つ以外のテンプレート | 種類 `no_extension_round` を含むどの欠けも | 対象外 | この設計で打ち直しの経路と再開点を確かめたのは上の 2 つだけである |
| 実装単位を使う実装の工程 | 補った欠け `kind: step, name: implement` | 対象外 | 単位の流れ（`units_invoke._unit_stop_of`・`units_flow.stopped_stage`）が単位の欠けを落とす |
| どれでも | 設計の検査の反復上限（`fix_limit`）、通常ラウンドの上限（`max_rounds`）、実装 PR で枠切れの後に別の理由で止まったもの | 対象外 | 延長枠切れの欠けが結果に残らないか、上げるべき値が `extension_rounds` とは限らない |

対象外の停止は、これまでどおり失敗した工程として、理由と `routes` を利用者へ報告する。

##### 延長枠切れの欠けに載せる値（Task 4 で足す）

これまで、延長枠切れの欠けは 1 件で、名前は `rounds`、続けるのに要る値は理由の文の中にだけあった。この設計では、`ndf progress` が値を文から読み取らずに使えるように、cross-review が欠けを次のように返す。

- 延長枠切れの欠け（種類 `no_extension_round`）の名前を `extension_rounds>=<要る値>` にする。要る値は「続けるのに要る値」の式で求めた整数である
- 延長枠切れの停止では、区分の最後のラウンドが責了（`signed_off`）で終わっておらず、`rounds_decide.unreviewed_fix` が真なら、直した指摘の重要度にかかわらず、種類 `unreviewed_fix`・名前 `last_round` の欠けを 1 件足す（`drive._unread_fix`）。重要度を問わないのは、最後の延長ラウンドで major を直して送った後に、責了の条件がそろわず誤りで止まった区分でも、その修正を相手役がまだ読んでいないからである。責了で終えたラウンドの修正は、直した側の責任でレビュー済みと同じに扱うので、この欠けを足さない
  - 未レビューの修正が残っているかは、[詳細設計の `unreviewed_fix` の仕様](./issue-5120-design-detail.md#ラウンドの計画と延長枠切れの停止構成要素-driverounds_decide)に従って判定する。どのコミットを比べるかの判定式は、そこだけに置く。指摘の修正とテストの修正（`test_fixes`）の両方を見る。修正のコミットは最後のラウンドの後に置かれるので、`head` と違えば、相手役がまだ読んでいない変更が残っている
  - 延長枠を確保するための停止（`reserve_short`）と、延長ラウンドの理由を `critical` にする判定（`first_extend`）と、`next_slot` の誤りの検知は、`unreviewed_fix` ではなく `rounds_decide.fixed_critical` を使う。`fixed_critical` は、`unreviewed_fix` が真で、かつラウンドの記録が critical の印（`critical_like`）を持つときに真になる。major の修正だけを送ってテストが中断した記録で、延長枠が残らないからとテストの再開を止めないためである
  - critical の印は、指摘を直した結果ではなく、修正の前に付く。最後のラウンドで、修正担当を起動する前の判定（`drive._judged`）が critical と同じに扱う項目（`rounds_decide.critical_like` の 3 つ）を見つけると付ける。そのため、critical と同じに扱う指摘をすべて見送り、テストの修正（`test_fixes`）だけを送った記録でも、`fixed_critical` は真になる。critical の指摘を見送った判断も、その後に送ったテストの修正も、相手役はまだ読んでいないからである
  - 延長枠切れの事前の停止（`reserve_short`）は、判定待ちのラウンドの再開（`Start.PENDING`）を除き、再開の扱いを問わずに当てる。最後の延長ラウンドで critical を直した後にラウンドテストが `test_failed` で終わった履歴では、`_start` が掛け直し（`RERUN`）にするが、`reserve_short` は真になり、テストの再開の前に止まる
  - `unreviewed_fix` の欠けの判定は、停止の経路によらない。`reserve_short` による事前の停止でも、ラウンドを回した後に延長ラウンドが残らずに止まった場合でも、同じ条件で足す。たとえば、最後の延長ラウンドで major を直して送った後に、責了の条件がそろわず誤りで終わった区分は、`reserve_short` には当たらないが、この欠けを足す。最後のラウンドに修正の記録が無い停止では足さない
- 未解決の指摘の欠け（種類 `unresolved_finding` と `mvv_unresolved`。`finish_decide._finding_gaps` が、延長枠切れの停止でも未解決の指摘ごとに 1 件ずつ足す）に、指摘の重要度を `severity` の欄で足す。重要度が無いか尺度に無い指摘では欄を省く。欠けの形（`contracts/schemas/result.schema.json` の `gap`）に、省いてよい `severity` を足す。この欠けは、プランの実行器（`_stop_gaps`・`_finished_result`）では欄ごと引き継がれる。`ndf progress` の失敗の事象を書く `run._step_draft` は、`run_failed._well_formed_gaps` で `kind`・`name`・`reason` の 3 つだけを写すので、空でない文字列の `severity` も写すように変える。こうして `_failed_report` は、質問に載せる重要度別の件数を、要約の文を読み直さずに失敗の事象の欠けから数えられる。PR の通常の push 完了の後（`_finished_result` が要約を作り直す経路）でも、欠けは同じく残る

##### 結果に載せる続け方

`_failed_report` は、先にテンプレートと欠けだけで対象かを判定する（`run_failed.recovery_target`。`recover` も同じ関数で判定する）。失敗の事象（`run._failed_with` が書く）の中身は、停止の理由・止まったステップ（`step`）・欠けで、テンプレートの名前は持たない。そこで、テンプレートは、止まった工程の定義（`stages.StageDef`）から、事象の `step` のステップを引き、その `with.plan` を読んで決める。工程の定義は `_failed_report` が既に持つ表から引くので、読み取りは増えない。事象の形は変えないので、保存済みの事象もこの方法で読める。対象外なら、プランの記録・元の clone の設定・レビューの起動形式を読まずに、これまでどおりの失敗の結果を返す。対象外の失敗を報告するたびに読み取りが増えないようにするためである。対象の停止では、`_failed_report` が結果の `metrics.recovery` に次の値を載せる。`_failed_report` は `ndf progress next` と `ndf progress wait` の両方が使うので、どちらの入口でも同じ値が載る。

| 値 | 中身 |
| --- | --- |
| `stop` | 止まった工程の失敗の事象の番号。回答と記録をこの停止に結び付ける |
| `explanation` | 利用者に示す停止の説明。共通の文は「追加のレビューに使える延長ラウンドが残っていません」である。`unreviewed_fix` の欠けがあるときだけ「最後の修正を、レビューする AI がまだ読んでいません」を足す。続けて、`required` で再開した場合にできることを書く（下の「続けるのに要る値」の最後） |
| `required` | 続けるのに要る `extension_rounds` の最小値（整数）。延長枠切れの欠けの名前から取る。`--value` はこの値以上でなければ断る |
| `recommended` | A で勧める値。`unhandled_finding` の欠けが残れば `required + 1`、無ければ `required`（上の「続けるのに要る値」の最後） |
| `pr` | レビューの対象の PR の URL。ステートマシンが既に持つ 2 つの値から組む。リポジトリは、ステートマシンの記録の `repo`（作成の時に `progress/command.py` の `repo_id` が記録したリモートの URL）である。PR の番号は、設計承認ゲートの対象の PR を決める `approval_decide.gate_pr` と同じ規則で、文脈と済んだステップの出力から `design_pr` を取る。プランの記録の結果（`plan_runs.previous`）は使わない。`runner._pr_items` は PR を番号だけで返し、延長枠切れで 0 ラウンドの起動は `outputs.reviewed` も返さないからである。`design_pr` が無いか、リモートの URL が無ければ空 |
| `findings` | 失敗の事象の欠けから数えた、PR に残る個別の指摘の件数。数えるのは、未解決の指摘の欠け（`unresolved_finding`・`mvv_unresolved`）のうち、名前が指摘の id のものだけで、`severity` の欄ごとに数える。欄の無い欠けは「重要度なし」に数える（上の「延長枠切れの欠けに載せる値」）。`mvv_unresolved` には、個別の指摘のほかに、検査の状況をまとめた欠けも入る。名前が `finish_decide.CITATION_CHECK`（最後のコミットで根拠の記述を確かめられなかった）と `finish_decide.UNSENT_CITATIONS`（相手役へ送れなかった根拠の記述の誤りの件数）の 2 つである。これらは指摘ではないので、重要度別の件数に数えず、`checks` に名前と理由の文で分けて載せる。あわせて、まだ直すか見送るかが決まっていない変更要求の欠け（`unhandled_finding`）の件数を数える。`unresolved_finding` には入らないが、修正の前の判定では critical と同じに扱うからである |
| `checks` | 上の検査の状況の欠け（`citation_check`・`unsent_citations`）。質問では、未完了の検査として指摘の件数と分けて示す |
| `restart_known`・`restart`・`passes_review` | 打ち直しの再開点。下の「再開点の決め方」 |
| `settings_writable` | 元の clone の `.ndf/review.json` に A の値を書けるか。下の「A の書き換え」 |
| `choices` | 下の表の選択肢のうち、条件を満たすもの。各選択肢は、表示の文と、回答を受けて打つ `ndf progress recover` のコマンドを持つ |
| `ask_source` | 質問に付ける問い合わせの区分（`metadata.source` の値）。A を載せるときは `ndf-ask:redline:C7`（`.ndf/` を書き換えるため。`development-workflow` の `references/asking.md`）。A を載せないときは空で、conductor は問わない |
| `pending` | この停止への回答が記録済みで、操作が終わっていないとき、続きを打つ `recover` のコマンド。下の「記録と再開」 |
| `sign_off` | 設定を変えずに AI が責了にできるか。`findings` の未解決の指摘（重要度を問わない）と決まっていない変更要求、`checks` の未完了の検査がすべて 0 件のときだけ真で、`choices` を組む前に判定する。真なら `explanation` に、CI が通っていれば AI が読まれていない差分を読んで責了にできることを足す。conductor は質問より先に、`cross-review` の「延長ラウンド」の手順（CI が通っているか、読まれていない差分に大きな問題が無いか）を確かめ、責了にできれば利用者に問わずに `routes.finish` で工程を終える。責了にできなければ、`choices` で問う。未解決 0 件の上限停止を人へ戻さない規則（`cross-review` の「延長ラウンド」）と、この停止の続け方を一致させるためである |

**再開点の決め方**: `_failed_report` は、`next` と `wait` が使う保存先の根（`Store.root`）から、工程のプランの保存先を求める。そこで前の回の記録を `plan_runs.previous` で読む。

- 前の回の記録が無いか読めなければ、`restart_known` を偽にし、A を載せない。打ち直しがどこから始まるかを確かめられないからである
- 記録があれば `restart_known` を真にし、`restart` を `invoke.plan_start` と同じ規則で決める。次の順で決める。(a) 前の回の結果が止まり、続きのステップ（プランの結果の欄 `next`。コマンドの `ndf progress next` とは別）を持てば、その `--from` の値。(b) 持たなければ、前の回の開始点。(c) 開始点が空なら、初めから
- `passes_review` は、`restart_known` が真で、かつ `restart` が次のどれかのときに真である
  - 初めから
  - テンプレートのステップの並びで `review` 以前のステップ
  - `review-fixed`

設計 PR の主な経路（検査と push が通り、残った欠けで最終結果が `incomplete` になる。手順 5）では、結果が `next` を持たないので、`restart` は前の回の開始点になる。初回の起動なら初めからで、打ち直しはレビューのステップを通る。そのため A が載る。

##### 選択肢

| 選択肢 | 載せる条件 | 回答を受けて打つコマンド | 推奨 |
| --- | --- | --- | --- |
| A. 上限を上げて再開する | テンプレートが `design-pr-review`、`passes_review` が真、`settings_writable` が真、工程が既定のレビューの起動を使った（`workflow.launch.review` で差し替えていない） | `ndf progress recover <machine_id> <工程> --stop <stop> --choice extend --value <値> --answer <回答の文> --by <回答者> --via <経路> [--answer-id <ID>]`。`<値>` は、利用者が最初の質問で A と一緒に選んだ整数（推奨の値 `recommended`・最小の値 `required`・`required` 以上のほかの整数）。質問の本文で、A を選ぶならどの値にするかも答えるよう求める。`--value` を省くと推奨の値が入る | 付けて 1 番目に置く |
| C. 前の工程に戻す | A を載せる停止で、止まった工程より前に終了した工程がある | 戻せる工程ごとに、コマンドを 1 つずつ持つ。止まった工程を位置引数に、戻す工程を `--to` に入れる。`ndf progress recover <machine_id> <止まった工程> --stop <stop> --choice reopen --to <戻す工程> --answer … --by … --via …`。表示の文に、開き直す工程（戻す工程と、それより後ろで進みが記録された工程）と、開き直すとレビューの区分が新しくなり通常ラウンドから数え直すことを書く | 付けない |
| D. このスプリント全体を中止する | A を載せる停止で、いつも | `ndf progress recover <machine_id> <工程> --stop <stop> --choice cancel --answer … --by … --via …`。表示の文と質問に、止まった工程だけでなく、ステートマシンの未完了の工程すべてとステートマシン自体を中止すること（`ndf progress cancel` と同じ範囲）と、中止した後は `retry --later reopen` でも開き直せないことを書く | 付けない |

A の条件に既定のレビューの起動を含めるのは、書き換えた設定が次のレビューで読まれると確かめられるのが、既定の起動だけだからである。既定の起動は `ndf cross-review run` を打ち、それが元の clone の `.ndf/review.json` を読む。`workflow.launch.review` で差し替えた起動には、同じ設定を読む契約が無い。差し替えた起動が同じ欠けを返しても、元の clone の設定を書き換えただけでは、止まったレビューは同じ上限で再び止まりうる。差し替えた起動の工程では A を載せないので、問わずに報告する（保留の 2 つ目と同じ扱い）。

C の表示の文の区分の扱いは、既定の起動についてだけ書けばよい。開き直すと工程の世代が 1 つ進み（`progress/folding.py` の `_reopened`）、既定の起動では区分の名前に世代が入る（`plan_runs.pool_values`）ので、新しい区分で通常ラウンドから数え直す。

**B を載せない理由**: 利用者の変更要求にあった「そのまま通過とする」（B）は、この設計では載せない。手で工程を終える `ndf progress finish` は、工程の出力をすでにある記録から組む必要があり、延長枠切れの停止ではその記録が無いからである。

- ドキュメントレビューの工程は、承認の記録（`design_record.build`）に、レビューした HEAD の `reviewed` と同じ HEAD の `design_units` を求める。延長枠切れの起動は `reviewed` を返さず、後ろの `units-check` にも着かない
- 実装の工程は、`finish` に単位の PR を集めた記録（`gathered`）を求める。集めた事実は、`ndf progress check` の形の検査では確かめられない
- 欠けた記録を作って渡すと、未レビューの HEAD か未マージの実装単位を、済んだものとして後ろの工程へ渡すことになる

通過を選べるようにするには、未レビューの修正と残る指摘を、承認資料の「未確認の点」（`gate.asking.unconfirmed`）が読む形で引き継ぐ変更が要る。

##### 問い方

- **問い合わせの区分**: `metadata.source` に結果の `ask_source`（`ndf-ask:redline:C7`）を付ける。`ask_source` が空なら問わない
- **質問の前**: 質問の文を読み手役に確かめさせ、`ndf records reading add` で記録する（hook の guard `reading-check` が確かめる）
- **並列開発のレーン**: hook の guard `ask-forward` が、区分つきの質問をオーガナイザーへの質問のリクエストへ写す。回答の受け取りは、`parallel.md` の質問のリクエストの規約のとおりである。`recover` の `--via` は `lane`、`--answer-id` は質問のリクエストの ID、`--by` はその回答の記録の回答者にする
- **会話で答えたとき**: `--via` は `chat`、`--by` は回答した利用者にする。`--answer-id` は省く
- **材料**: 質問の本文には、止まった工程、PR の URL（`pr`）、`explanation`、`required`、PR に残る未解決の指摘の重要度別の件数（`findings`）を、選択肢より先に書く。どれも結果の `metrics.recovery` から写し、レビューの要約の文からは読み取らない。重要度別の件数は、cross-review の延長枠切れの停止が欠けに載せた `severity` を `_failed_report` が数えた値である（「延長枠切れの欠けに載せる値」）

##### `ndf progress recover`（この設計で足すコマンド）

回答の記録の形・検証・設定の書き換え・打ち直しを、手順書ではなくこのコマンドの 1 か所で行う。conductor は結果の `choices` のコマンドに回答の値を入れて打つだけで、`--reason` の形を自分で組まない。

コマンドは、次の順に進む。段 2 以降は、前の回の記録があれば打ち直さない。段 1 は、同じ停止への回答が記録済みかで、確かめる中身を変える。

1. **確かめる**: 同じ `--stop` の事象 `recovery_answered` が記録済みかで分ける
   - 記録済みのとき: 記録した選択肢・値・戻す工程と、今回の引数を比べる。`extend` で `--value` を省いた打ち直しは、その停止に記録した値を指定したものとして比べる。初回に `--value` を省いて打ったコマンドを、同じ形で再送しても断らないためである。1 つでも違えば、何も書かずに `precondition` で断り、記録済みの回答を文に載せる。同じなら、今の失敗の事象との照合と選択肢の組み直しを飛ばし、記録した値で段 2 以降の残りを続ける。段 4 まで済んでいれば、何も書かずに、1 回目と同じ形の成功の結果を返す
   - 記録が無いとき: `--stop` が、止まった工程の今の失敗の事象の番号と同じかを確かめる。違えば何も書かずに `precondition` で断る。同じ停止から `recovery_of` で選択肢を組み直し、`--choice` がその中にあるかを確かめる。組み直すときは、元の clone の設定を書けるか（`settings_writable`）を真とみなす。C と D の有無を、質問を出した後に変わりうる設定の状態に左右させないためである。こうして、提示した戻し先と中止は、設定がリンクになった後でも受け付ける。`reopen` では、`--to` が選択肢に載せた戻し先のどれかかも確かめる。`extend` では `--value` が整数で、`required` 以上かを確かめる。満たさなければ、何も書かずに `invalid` で断り、`required` を文に載せる。conductor は同じ質問を出し直す。`extend` に限り、記録の前に元の clone の設定の状態も確かめ、リンクか壊れていれば何も書かずに `invalid` で断る。記録した後では選択を変えられないので、書けないと分かっている A の回答を記録しないためである
2. **回答を記録する**: 事象 `recovery_answered` に、操作の全引数を保存する。中身は、停止の番号、選択肢、値（`--value` を省いたときは推奨の値 `recommended` に決めた後の値）、戻す工程（`--to`）、回答の文、回答者（`--by`）、経路（`--via`）、回答の ID（`--answer-id`）である
3. **設定を書き換える（`extend` だけ）**: 回答を記録した後に設定が変わることがあるので、もう一度、元の clone の設定の状態を確かめ、リンクか壊れていれば `invalid` で断る。回答の記録は残るので、設定を直して打ち直せば、この段から続く。書けるなら `limits.extension_rounds` を値にする（下の「A の書き換え」）。置き換えの前に、事象 `recovery_applying`（書くパス、前の値、後の値）を書く。置き換えた後に、事象 `recovery_applied`（パス、前の値、後の値と、この操作が書いたことを示す `confirmed` の真）を書く。`confirmed` が真になるのは、同じ実行の中で置き換えを終えた場合だけである
4. **工程を動かす**: `extend` は失敗した工程の打ち直し（`retry`）、`reopen` は戻す工程の開き直し（`retry --later reopen`）、`cancel` は中止を書く。理由には、記録した値から `recovery_reason` が組む文（`recovery: stop=… choice=… value=… by=… via=…`）を付ける
5. **返す**: `next` に `ndf progress next <machine_id>` を載せて返す

3 つの事象 `recovery_answered`・`recovery_applying`・`recovery_applied` は、`ndf progress` の事象の規約（`contracts/workflow/progress.json` の `events` の表）に行を足して定義する。`store.append_events` は、この表に無い事象を書く前に断るので、表に無いままでは最初の `recovery_answered` も書けない。足す行は次のとおりで、どれも工程の状態を変えない。

| 事象 | 書き手（`actors`） | 対象（`scope`） | 書ける工程の状態（`from`） | 理由 |
| --- | --- | --- | --- | --- |
| `recovery_answered` | `conductor` | `row` | `failed` | 回答は、失敗で止まった工程にだけ記録する |
| `recovery_applying` | `conductor` | `row` | `failed` | 段 3 は段 4 の前なので、工程はまだ失敗のままである |
| `recovery_applied` | `conductor` | `row` | `failed` | 同上 |

`recover` は `progress cancel` などと同じく `conductor` として書く。テストは、規約の表を読む実物の `store.append_events` で 3 つを追記し、失敗でない工程への追記が断られることも確かめる。

中断して打ち直したときは、事象から済んだ段を読み、残りの段だけを続ける。段ごとの読み方は次のとおりである。

| 中断した所 | 打ち直したときの扱い |
| --- | --- |
| 段 2 の後、段 3 の前 | 段 1 は記録済みの回答と引数を照らすだけで、今の失敗の事象との照合をしない。段 3 から続ける |
| 段 3 の `recovery_applying` の後で、`recovery_applied` の前 | 中断した置き換えが実際に行われたかは、再開しても確定できない。設定ファイルの値も中身も、別のレーンが同じ内容を書けば同じになるからである。そのため、前の置き換えを済んだものとして記録せず、ロックを取って実ファイルを読み、今の値で 2 つに分ける。(1) 今の値が保存した後の値以上なら、設定は目的の状態にある。書き直さずに、`confirmed` が偽の `recovery_applied` を書く。前の値と後の値は `recovery_applying` に保存した当時の値で、再開時に読んだ値を `observed` に入れる。これは「設定は目的の状態にあるが、この回答の操作が書いたかは確定できない」という記録で、回答者と操作の対応（`recovery_answered`）は保つ。(2) 今の値が保存した後の値より小さければ、新たに置き換える。このときの前の値は、ロックの中で読み直した今の値で、後の値は回答の値である。置き換えを終えたら、`confirmed` が真の `recovery_applied` を書く。たとえば当初の予定が 2 から 4 で、中断の間に別のレーンが 3 を書いた場合は、3 から 4 と記録する |
| 段 3 の後、段 4 の前 | 段 4 から続ける |
| 段 4 の後、返す前 | 工程の事象に、記録した値から組んだ理由の文を持つ事象があれば、段 4 は済んでいる。工程は失敗でなくなっているが、段 1 は記録済みの回答と照らすので断らない。何も書かずに、1 回目と同じ形の成功の結果を返す |

段 4 が済んだかを工程の状態（失敗かどうか）で判定しないのは、`retry`・開き直し・中止の後は工程が失敗でなくなり、状態からは、同じ回答の再送と、古い停止への新しい操作を区別できないからである。同じ回答の再送には成功の結果を返し、記録と違う操作を求めるときだけ断る。

**記録と再開**: 回答を記録した（2 の）後で、4 の前に中断すると、工程は失敗のまま残る。このとき `_failed_report` は、同じ停止に `recovery_answered` があることを読み、記録した引数（選択肢・値・戻す工程・回答の文・回答者・経路・回答の ID）から組んだ `recover` のコマンドを `metrics.recovery.pending` に載せて返す。conductor は、`pending` があれば質問を出さずにそのコマンドを打つ。こうして、再開した `next`・`wait` の結果を受けた conductor は、通常の打ち直しより先に、記録済みの回答の処理を続ける。後から記録を読む人は、`ndf progress show` の履歴で、停止の番号ごとに、だれがどの経路で何を選び、設定がどう変わり、どの操作を打ったかを読める。

##### A の書き換え

`recover` は、`read_settings` と同じ方法で元の clone を求め、そこの `.ndf/review.json` を次のように扱う。`recovery_of` も同じ判定で `settings_writable` を決め、書けない場合は A を載せない。

| 元の clone の状態 | 扱い |
| --- | --- |
| `review.json` が無い（`.ndf` も無い場合を含む） | `{"version": 1, "limits": {"extension_rounds": <値>}}` のファイルを作る。設定を書いていないプロジェクトはこの形になる |
| `.ndf` か `review.json` がシンボリックリンク | 書けないものとし、A を載せない。`read_settings` はリンクを通した設定の `limits` を読まないので、書いても同じ停止になる。リンク先を書き換えると元の clone の外のファイルが変わる。A を載せないので `choices` は空になり、問わずに報告する。実体にしてから打ち直す操作は、報告に載る停止の文が挙げる（「入出力のコントラクト」の `limits_ignored` の行） |
| 有効な `review.json` がある | `limits` が無ければ作る。`limits` がある場合は、空の場合を含め、既存のキーを保って `extension_rounds` を設定する。`limits` の外の設定項目も保つ。設定済みのプロジェクトの例（`focus` だけを書き `limits` を省いた設定、空の `limits`、`seconds` を書いた `limits`）でテストする |
| 読めない・JSON でない・`limits` に旧版の `rounds` がある | 書けないものとし、A を載せない。これらの設定では、レビューが起動の前に `invalid` で止まるので、延長枠切れの停止には着かない。問うた後に設定が壊れた場合に限り、`recover` でこの状態に当たる。回答の記録の前なら段 1 で、記録の後なら段 3 で、`extend` を `invalid` で断る。設定の状態を確かめるのは `extend` だけなので、`reopen` と `cancel` は、設定が壊れていても進む。旧版の `rounds` には `ndf settings migrate` を案内し、読めない・JSON でない場合とそれ以外の検査エラーでは、移行のコマンドを案内せずにファイルを直すよう案内する。JSON の読み取りに失敗した設定では、移行のコマンドも止まるからである。設定の状態を判定する `settings_state` が 2 つを `legacy` と `invalid` に分けて返し、段 1 の初回の確かめと段 3 の再開で同じ案内を返す |

書き換えは、設定ファイルごとに、読み取りから置き換えまでを保護する。並列開発の各レーンの `recover` は、同じ元の clone の `.ndf/review.json` を書き換えるからである。一時ファイルから置き換えるだけでは、2 つのレーンが同じ旧い値を読み、大きい値を書いた後に小さい値で上書きしうる。その間に利用者が変えた別のキーも失われる。そこで、次の契約にする。

- `recover` どうしは、元の clone の追跡しない進行の記録の置き場に置く 1 つのロックファイル（`core/durable_locks.exclusive_lock`）で、読み取りから置き換えまでを 1 つずつにする
- 値は、今の値より大きいときだけ書く。先に別のレーンが大きい値を書いていれば、書き換えずに `recovery_applied` を書く（前の値と後の値は、読んだ今の値）
- 利用者の手での編集はロックを取らない。そのため、一時ファイルを書いた後、置き換えの直前に実ファイルを読み直す。読んだ時から内容が変わっていれば、一時ファイルを捨て、最新の内容で比べ直してから書き直す

書き換えた `.ndf/review.json` は、元の clone の手元の変更として残る。プロジェクトの設定として残すなら、通常の変更（PR）で入れる。A の表示の文にこのことを書く。

利用者が回答しない間は、工程は止まったまま待つ。conductor は自分で選択肢を選ばない。

conductor が停止を受ける入口は 2 つある。`ndf progress wait` の失敗を扱う手順（`development-workflow` の `references/approval-answer.md`）と、`ndf progress next` の失敗を扱う手順（`progress-tracking` の SKILL.md）である。どちらも、結果に `metrics.recovery` があれば、`routes` を自分で選んで打たずに、この手順へ進むようにする。`pending` があれば質問を出さずにそのコマンドを打ち、`sign_off` が真なら質問より先に責了にできるかを確かめ（責了にできれば `routes.finish` で工程を終える）、`ask_source` が空なら問わずに報告して待つ。

`ndf progress next`・`wait` を `--cwd` 付きで打ったときは、結果の後続のコマンドに `--cwd` を足す処理（`result.carry_cwd`）を、`metrics.recovery` の `choices` と `pending` のコマンドにも当てる。これまでは、直下の `routes` と `next` にだけ足していた。このままでは、別のチェックアウトを操作する利用者が `recover` を打つと、手元のディレクトリで状態を探して失敗する。

互換の扱い: 新しい 3 つのキーは省いてよいので、書かないプロジェクトはそのまま動く。これまで `limits.rounds` は、読まれていなかったが検証はされていた。この設計の後は、このキーを書いていたプロジェクトは `invalid` で止まる。この設計で改名表に行を足し、`ndf settings migrate` がこのキーを消すようにする（決定 2）。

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
| 最後の通常ラウンドで、critical と同じに扱う指摘を直した | 延長ラウンドで相手役がその修正を読む。critical と同じに扱う指摘を直していない修正なら、相手役に読み直させずに終える（責了。最後の修正を修正担当の AI の直しで済んだものとし、レビューを終える終わり方） |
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
  - 件数が下限に届かない値は、規則では決まらない。そのときは今の既定の値を保つ。今回だけは、保つ代わりに利用者の決めた初期値へ変える（次の「今回の結果」）
- **今回の結果**: 公開リポジトリ 2 つの記録では、設計側・実装側の件数も、延長を使った組の数も、規則の下限 30 に届かなかった。そのため、規則では値を決められない。そこで、利用者の決定（2026-12-02 の設計承認ゲートの変更要求）により、既定の値を次の初期値にする。初期値を多めに置いて止まりを防ぎ、集計を取り直して統計で絞っていくためである
  - 設計 PR の通常ラウンド（`design_rounds`）: 3 から 5 に上げる
  - 設計 PR 以外（実装 PR など）の通常ラウンド（`code_rounds`）: 4 から 10 に上げる
  - 予備延長枠の基本の大きさ（`extension_rounds`）: 2 から 15 に上げる
- **表の数字との関係**: 3 つの初期値と集計の表の数字の関係は、次のとおりである。数字は [実績の集計](./issue-5120-design-evidence.md) の「見る値」の表と累積の表にある
  - 設計 PR の通常 5: 設計側の総ラウンド数が 5 以下だった組の割合は、累積の表の 5 の行にある。延長 15 を足した合計 20 は、設計側の総ラウンド数の最大を上回る
  - 設計 PR 以外の通常 10: 実装側の総ラウンド数の最大（「見る値」の表の「総ラウンド数の最大」）は 10 未満だった
  - 総ラウンド数は通常ラウンドと延長ラウンドの合計で、通常枠の値と比べても、その組が通常ラウンドだけで回れたとは限らない。終わった後の掛け直しは、通常枠が残っていても延長ラウンドへ進む（上の場面の表）。たとえば設計側の PR 5048（ https://github.com/devbasex/ai-plugins/pull/5048 ）の組は、総数 3 のうち延長を 1 回使っている（集計文書の「集計の入力」の表）。掛け直しで必要な延長枠は、延長ラウンドの実績から別に検討する（次の「延長 15」）
  - 延長 15: 延長ラウンド数の 90 パーセンタイル（設計側だけで求めた値と、両側を合わせた値）と、記録にある延長ラウンド数の最大（集計の入力の表の PR 5074）を上回る
  - 件数と参考の 90 パーセンタイルの実測値は、集計文書だけに置く。集計を取り直して数が変わったときに、この設計書の数が古いまま残らないようにするためである（Value 11）
- 採らなかった案: 件数が下限に届かないので、今の値（設計 PR は通常 3・実装 PR は通常 4・延長 2）を据え置く。設計承認ゲートの前のこの設計書が選んでいた
  - 設定を書かないプロジェクトでは止まりが減らない。止まりを減らすには、各プロジェクトが自分で設定を書く必要がある
  - 集計の表は、要るラウンドの数を小さめに見積もる向きに偏る（集計の「読むときの注意」の責了と、状態ファイルに残らない `no_extension_round` の停止）。表に合わせた値では、止まりを見落とす
- 採らなかった案: 3 つのリポジトリ（非公開の 1 つを含む）の記録で値を決める
  - 非公開のリポジトリの実績を、公開リポジトリの文書に載せることになる（Value 17 に反する）
  - 要求仕様書の前提 1 の範囲（ai-plugins と nd-factory）を超える
- 採らなかった案: 参考の 90 パーセンタイルや最大値に合わせる（設計 PR は合計 6 か 9）
  - 件数が下限に届かない標本の値で、既定を決めることになる
  - 上の偏りのため、表の値に合わせると、止まりを防ぐ余地が小さい
- **代償**: 設定を書いていないプロジェクトの上限が上がり、1 回のレビューの費用の上限も上がる
  - 1 つの区分で回り得るラウンドの最大は、承認ゲートの変更要求による加算が無い場合（名前付きの区分か、変更要求の無い既定の区分）、設計 PR が 5（通常 3 + 延長 2）から 20（通常 5 + 延長 15）に、設計 PR 以外が 6（通常 4 + 延長 2）から 25（通常 10 + 延長 15）になる。`--round-pool` を省いた既定の区分では、承認ゲートの変更要求の回数だけ延長枠が増える（`rounds_decide.plan`）。変更要求 1 回なら、設計 PR が 21、設計 PR 以外が 26 になる。延長ラウンドは上の表の場面でだけ回るので、毎回この数を回すわけではない
  - 相手役（レビューする AI）の起動は、次の 3 つを分けて数える（`reviewing.review_round`）
    - 初回の起動: 1 ラウンドごとに、席の数（既定は 2）だけ起動する。記録されたラウンドの初回の起動は、ラウンドの最大に 2 を掛けた数までである。変更要求による加算が無い場合は、設計 PR で 10 回から 40 回に、設計 PR 以外で 12 回から 50 回に増える。既定の区分で変更要求が 1 回なら、設計 PR で 42 回、設計 PR 以外で 52 回になる
    - 再起動: 結果を返さなかった席（claude 以外）を、同じラウンドで 1 回だけ起動し直す。上の初回の起動の数には含まない
    - 代役: 再起動の後も結果の無い席があり、ほかの席は結果を返した場合に、claude の読むだけの起動でその席を埋める（`participants.fill_targets`）。これも上の数に含まない
  - 40 回・50 回は、記録されたラウンドの初回の起動だけを数えた値で、区分全体の起動の上限ではない。応答の無い席が出たラウンドでは、その席ごとに再起動 1 回、代役が要ればさらに 1 回が加わる
  - 両方の席が再起動の後も結果を返さなければ、`drive._round_results` はラウンドを記録する前に `precondition` で止まる。このラウンドは枠を使わないので、同じ区分で打ち直すと、同じラウンドで 2 つの席をまた初回から起動する。そのため、記録せずに止まった試行ごとに、初回の起動 2 回と再起動 2 回（どちらの席も claude 以外の場合）が、上の数とは別にかかる。利用者が負う時間と費用は、上の初回の起動の数を超えうる
  - 増えるラウンドの数は、枠の上限の差と、実際に回るラウンドの差で分けて見る。変更要求による加算が無い場合の数は、次のとおりである
    - 枠の上限は、設計 PR で 15（5 から 20）、設計 PR 以外で 19（6 から 25）増える
    - これまでの既定の値で通常枠の最後のラウンドで責了していたレビューが、新しい既定の値では予備延長枠まで使い切る場合、実際に回るラウンドは、設計 PR で 17（3 から 20）、設計 PR 以外で 21（4 から 25）増える。下の CI の照会は、この 17・21 を上限として増える。修正は、テストからの再開が無い場合、1 ラウンドで最大 3 回である。CI の実行は修正の push ごとに数えるので、ラウンドの数の最大 3 倍まで増える。修正担当の CLI は修正ごとに 1 回起動し、会話が見つからない場合は、各修正につき再起動が最大 1 回加わる。テストからの再開ごとに、修正はさらに加わる（下の詳細）
  - ラウンドが増えると、GitHub の CI の照会も増える。`drive._round` は、相手役を起動する前に `drive_tests.read_ci` で PR の HEAD のチェックの一覧を取得する（`round_ci.read_round_ci` の `check_runs`）
    - 一覧の取得は、ラウンドごとに最大 1 回である。取得するのは、プロジェクトが必須のチェックを宣言していて、同じ起動の中で同じ HEAD の確定した結果を取得していない場合だけである
    - 1 回の一覧の取得では、チェックの件数に応じて REST のリクエストを 1 回以上送る。1 ページは 100 件で、契約の上限（`github.check-runs`）の 10 ページまで読むので、最大 10 回になる（`GitHub.check_runs`）
    - 新しく落ちたテストのチェックがあれば、一覧とは別のリクエストで、その失敗の結果（テストの結果の成果物など）を読む（`ci.failed_tests_of`）
    - そのため、区分ごとに増える一覧の取得は、枠の上限の差では設計 PR 15 回・設計 PR 以外 19 回、上の責了していた経路では設計 PR 17 回・設計 PR 以外 21 回までである。REST のリクエストは、その最大 10 倍まで増え、失敗の結果を読むリクエストがさらに加わる。記録せずに止まった試行も、相手役を起動する前に同じ取得をする
  - ラウンドが増えると、CI の実行も増える。CI の起動は push ごとに数える。テストからの再開が無い場合、1 ラウンドでは、指摘の修正 1 回に加え、関連テストの修正で最大 2 回の push がある
    - 指摘の修正: 修正のあるラウンドでは、`drive._fix_required` が修正のコミットを `fixer.send_fix` で PR のブランチへ push する
    - 関連テストの修正: 同じラウンドで、関連するテストが落ちれば、`drive_tests._fix_tests` が修正担当に直させ、`fixer.send_fix` で別に push する。この修正は `cross-review.test-fix-attempts`（既定 2）の回数まで繰り返す。指摘の修正が無いラウンドでも起きる。この設計では、修正担当の起動の前後で HEAD が進まなければ（作業ツリーだけを変えた、過去の SHA を報告した）、作業ツリーでテストを掛け直さず、そのラウンドのテストを `failed` で終える。PR に届いていない修正で通ったテストを、PR の HEAD の成功として記録しないためである
    - PR の更新で起動するワークフローは、push ごとに 1 回実行される。たとえば ai-plugins では、`.github/workflows/pytest.yml`（`Python tests`）が `pull_request` で起動するので、push のたびに実行が 1 回増える
    - そのため、テストからの再開が無い場合、上の責了していた経路で増える push は、区分ごとに設計 PR で最大 51 回（17 ラウンド × 3）、設計 PR 以外で最大 63 回（21 ラウンド × 3）である。このうち指摘の修正の push は 17・21 回まで、関連テストの修正の push は 34・42 回までである。PR の更新で起動するワークフローは、1 本あたり同じ回数まで多く実行され得る
    - テストからの再開があると、この見積もりを超える。関連テストを起動できずに `not_run` で止まったラウンドを打ち直すと、`drive_tests.resume_tests` が同じラウンドのテストから続け、`round_tests.run_round_tests` は修正の回数を 0 から数え直す。そのため、再開ごとに、同じラウンドで関連テストの修正の push が最大 2 回加わる。たとえば、関連テストの修正を 2 回送った後に `not_run` で止まり、1 回再開すると、そのラウンドの push は指摘の修正を含めて最大 5 回になる
  - ラウンドが増えると、相手役とは別の AI の起動も増える。ここでも、中断・再起動・テストからの再開が無い場合の数を示す
    - 修正担当: 1 ラウンドで、指摘の修正に 1 回、関連テストの修正に最大 2 回起動する（`fixer.run_fixer`）。指摘が無くても、ラウンドの始めに読んだ CI に失敗があれば、`drive._judged` は `drive._fix_required` を通して修正担当を起動する。上の責了していた経路では、修正ごとの初回の起動が、区分ごとに設計 PR で最大 51 回、設計 PR 以外で最大 63 回増える。テストからの再開ごとに、さらに最大 2 回加わる
    - 修正担当の再起動: 修正担当の会話を保存する設定（`fixer_sessions`）では、前の会話を続けて起動する。続けた会話が見つからず結果も無ければ、`fixer._launch_fixer` が新しい会話で 1 回だけ起動し直す。この再起動は上の 51 回・63 回に含まず、修正ごとに最大 1 回、1 ラウンドで最大 3 回加わる
    - 修正担当の起動の費用は、コミットを送れなかった場合にもかかる。結果を書かずに終わった起動や、送るのに失敗した起動も、push は増やさないが、起動 1 回分の時間と費用を使う
    - 判定役: 新しく出たか再び出た critical・major の指摘があるラウンドで、`drive._confirm_heavy` が判定役を 1 回起動して確かめる（`verify.ask`）。上の責了していた経路では、区分ごとに設計 PR で最大 17 回、設計 PR 以外で最大 21 回増える
  - ラウンドが増えると、作業環境で関連テストを実行する時間も増える。`round_tests.run_round_tests` は、ラウンドごとに関連テストを選んで実行し、落ちたテストの修正が入るたびに対象を選び直して実行し直す
    - 実行の機会は、既定では 1 ラウンドで最大 3 回である。初回に 1 回、関連テストの修正の後に最大 2 回（`cross-review.test-fix-attempts`）ある
    - 各回では、選んだテストのコマンドを 1 つずつ起動する。ただし、同じ HEAD・テストの設定・コマンドで成功した記録が前にあれば、起動せずにその結果を再利用する（`round_tests.execute`）。そのため、各回で起動するのは、再利用できないコマンドの数だけである
    - 上の責了していた経路では、実行の機会が区分ごとに設計 PR で最大 51 回、設計 PR 以外で最大 63 回増える。テストからの再開ごとに、さらに最大 3 回（再開の初回と修正後の 2 回）加わる
  - 通常ラウンドの上限が上がると、最後の修正を相手役に読ませて収束を確かめるラウンドが増える。今の上限で責了（最後の修正を相手役に読ませずに終える終わり方）していたレビューも、ラウンドが残れば相手役に読ませるので、その分の費用を払う
  - `limits.seconds`・`limits.usd` はまだ停止に使われないので、費用の歯止めにならない（「影響と危険」）
  - 費用を抑えたいプロジェクトは、設定の 3 つの値を下げて書く。どの値を変えるかは、止まり方で決まる
  - 新しい区分で通常ラウンドから回すレビューの枠を変えるときは、`design_rounds`（`code_rounds`）を変える
  - 延長枠切れ（`no_extension_round`）で止まった区分を、同じ区分のまま再開するときは、`extension_rounds` を上げる。終わった後の同じ区分の掛け直しは、通常ラウンドが残っていても延長ラウンドを選ぶ（`rounds_decide.first_extend`）。そのため、`design_rounds` だけを上げても、同じ理由で再び止まる。この Issue のきっかけになった nd-factory の停止はこの形だった
  - 停止の文（`rounds_decide.no_reserve_detail`）の次の操作にも、この区別を載せる（「入出力のコントラクト」の失敗の表）
- **見直し**: 実績が増えたら、`experimental/ndf/cross_review_rounds.py` で集計を取り直す。件数が下限に届いた値から、規則で絞る。規則が出す値は、今の初期値より小さくなる見込みである
- **根拠**:
  - Value 2「費用が増える仕組みを足すときは、その理由と代わりの案が示される」: 上の代償に費用の増分を示し、据え置く案と表の値に合わせる案と並べた。上げる理由は、止まりを防ぐことと、利用者の決定である
  - Value 13「効果は実測（費用・秒・件数）で示され、測らずに良くなったとは言われない」: 集計のスクリプトで確かめられるのは、ラウンド数の分布（初期値が実績に比べて大きすぎないか）だけである。そのため、集計を実験版のスクリプトに残す（決定 5）。今回減らしたい延長枠切れ（`no_extension_round`）の停止は、状態にラウンドを追記しないので、スクリプトの出力に現れない。初期値で延長枠切れの停止が減ったかは、工程の結果などから停止の率を別に測るまで、未確認として扱う（「未確認のまま残ること」）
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
  - 選んだ案では、設定が無い起動で、既定のファイルの読み込みと検証が `run` で 1〜2 件、`review-scope` で 3 件増える。既定のファイルを読むのは、モジュール `ndf.contracts.limits` の関数 `policy`（設定の `limits` のキーとは別物）で、ファイルごとにプロセスで 1 回だけ読む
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

- **働く範囲**: `ndf cross-review run` を使うすべてのリポジトリに働く。既定の値を上げる（決定 1）ので、設定を書かないリポジトリの上限も上がる
- **プロジェクトごとに違うもの**: ラウンドの 3 つの値は、メインディレクトリの `.ndf/review.json` の `limits` が受ける。引数は通常ラウンドの `--max-rounds` だけで、延長ラウンドには引数を足さない
- **当たるモード**: cross-review を通すすべてのモード。`standard` の設計・ドキュメントレビュー・実装 PR のレビュー、`documentation` の文書のレビュー、`legacy-refactor` の PR のレビューである
- 同じファイルを触る別の変更: 2026-12-02 に開いている PR の題を `gh pr list` で見た。題を見た限り、cross-review の `drive.py`・`settings.py` を触るものは無い。各 PR が変えるファイルの一覧までは確かめていない
- 壊れうる箇所:
  - `limits.rounds` を書いていた設定が `invalid` で止まる（決定 2。移行の行で消せる）
  - 設定を書いていないプロジェクトでは、既定の値が上がるので、上限が上がる（互換の影響）。設計 PR の通常ラウンドは 3 から 5、ほかの通常ラウンドは 4 から 10、延長ラウンドは 2 から 15 になる。これまで上限で止まっていたレビューは、さらにラウンドを回して収束か責了まで進む。その分、レビューの回数と相手役の起動が増え、時間と費用が増えうる（決定 1 の代償）。これまでの上限に戻したいプロジェクトは、`.ndf/review.json` の `limits` に `design_rounds: 3`・`code_rounds: 4`・`extension_rounds: 2` を書く
  - 既定の値や設定で上限を引き上げると、これまでの設定でレビューを終えていたラウンドより先まで回るレビューで、その分の費用が増える。終えていたラウンドは、通常枠と延長枠を足した上限とは限らない。たとえば、これまでの設定で第 3 ラウンド（通常枠の最後）に責了した設計 PR は、新しい設定では第 4 ラウンドで最後の修正を相手役に読ませる確認が加わることがある。第 4 ラウンドは、これまでの合計の上限 5 の内側である。この場合、レビュー 1 ラウンドと、既定で相手役 2 回分の起動が増える
  - 費用は、ラウンドが増える場合に加え、これまでの設定では上限のために省いていた修正や関連テストを、新しい設定で実行する場合にも増える。これまでの設定では、最後のラウンドで critical が残ると、直しても相手役が読む回が残らないので、修正の前に `max_rounds` で止まっていた（`rounds_decide.pre_fix`）。新しい設定では、同じラウンドが最後でなくなるので、修正へ進む。たとえば、通常ラウンド 3 回と延長ラウンド 1 回を使った設計 PR の第 5 ラウンドで critical が残ると、これまでの設定は修正の前に止まっていた。新しい設定では、同じ第 5 ラウンドで修正担当を 1 回起動し、関連テストも実行する。テストが落ち、修正しても通らなければ、そのラウンドは `test_failed` で終わる
  - `limits.seconds`・`limits.usd` はまだ停止に使われないため、上のどの費用の歯止めにもならない
  - 区分の数え方（#5042）は変えない。`rounds_decide` で変えるのは 2 つだけである。延長枠切れの停止の文（`no_reserve_detail`）を変え、延長枠切れを前もって判定する `reserve_short` を足す。進行中に上限を下げたときの停止は、`drive._rounds_from` の始めで `reserve_short` を使って判定する

### 要求仕様書の文との対応

要求仕様書の文のうち、この設計で読み方を決めるものは次のとおりである。要求仕様書の受け入れ条件の文は変えない。

| 要求仕様書の文 | この設計での扱い |
| --- | --- |
| 「影響」の表の「既存の振る舞い」の行と、「今の利用者への影響と互換」の 1 つ目の項目（既定の値を変えた場合は、設定を書いていないプロジェクトの上限が変わる） | この設計は既定の値を上げる（決定 1）ので、設定を書いていないプロジェクトの上限は、文のとおり変わる。設計 PR の通常ラウンドは 3 から 5、ほかの通常ラウンドは 4 から 10、延長ラウンドは 2 から 15 になる。影響は「影響と危険」の「壊れうる箇所」にある |
| 「ドメインイベント」の表の E4 の「設定が読めなければ止まる（受け入れ条件 8）」 | 設定が存在しないときだけ既定の値を使い、それ以外の読めない設定と誤った設定では止まる。元の clone の `.ndf/review.json` も `.ndf` も無ければ、止まらず既定の値を使う（受け入れ条件 7）。次の場合は、これまでどおり相手役を起動する前に `stopped`・`invalid` で止まる。リンク切れ（`.ndf` か `review.json` がリンクで、リンク先が無い）、ファイルとして読めない・JSON でない、既存の設定項目の検査エラー（`version` が 1 でない、`focus` の形が違う、`fixer_sessions` の形が違うか、真なのに実体がレビューする worktree の中にある）である。この設計で足す止まり方は、`limits` の形が違う場合（受け入れ条件 8）である。`.ndf` か `review.json` がシンボリックリンクで、ここまでの検査をすべて通った設定に限り、`limits` の検査だけを省く。その場合は `limits_ignored` の警告を出し、ラウンドの値に既定を使って続ける（`settings.read_settings`・`participants.setting_present`） |
| 受け入れ条件 11（時間と費用の上限だけを書いたプロジェクトでは、時間と費用の上限の振る舞いが変わらない） | 「時間と費用の上限だけ」は、`limits` に `seconds`・`usd` だけを書いた設定と読む。テストは 2 段で置く。実装計画の Task 1 で、今の実装のまま通る退行テストを先に置く。Task 2 で、同じ設定のまま秒と費用の値が変わらず、ラウンドの 3 つの値が既定になることを確かめる（「テスト設計」の 11 の行） |
| 「今の利用者への影響と互換」の 3 つ目の項目（`limits.rounds` を書いたプロジェクトは、移行のコマンドで消すまで止まる） | 受け入れ条件 11 とは食い違わない。`rounds` を書いた設定は、「時間と費用の上限だけ」を書いた設定ではないからである。この止まり方は、要求仕様書のこの項目が「受け入れ条件 8 と同じ止まり方」として決め、設計では決定 2 が決める。テストは「テスト設計」の 8 の行の `rounds` の例で縛る |

### 公開と信頼に関わる扱い

設計の工程のレビューで、レッドライン（MVV の、越えてはならない線）に当たるとして挙がった指摘は、次の 4 つの論点に関わる。それぞれをこの設計がどう扱うかを示す。

| 論点 | この設計の扱い |
| --- | --- |
| 集計の表に載せる記録 | 公開リポジトリ 2 つの記録だけを載せる。非公開のリポジトリの記録は、集計の入力にも文書にも使わない（決定 1 の採らなかった案、Value 17） |
| `ndf settings migrate` の差分の表示と適用 | この設計は、改名表に `limits.rounds` を消す行を足すだけで、コマンドは変えない。コマンドは、まず差分を示して承認を待つ。承認した差分のハッシュを `--apply` に渡した実行だけが、ファイルを書く。差分（JSON Patch）には、消す前の値を確かめる `test` の操作として、`rounds` に書かれていた値が載る。この値はラウンドの数で、秘密を含まない |
| 書かれた値とリンクの扱い | 不正な値で止まる文は、キーの名前だけを載せ、書かれた値を載せない（「入出力のコントラクト」の失敗の表）。リンクを通した設定の `limits` は読まない（「文脈と制約」の 1 つ目） |
| 知らないキーの名前 | 知らないキーで止まる文は、許すキーの一覧を載せ、書かれた知らないキーの名前は載せない。旧版で有効だった `limits.rounds` だけは例外で、止めた理由と `ndf settings migrate` で移す手順を載せる。`rounds` は改名表に載る既知の名前で、利用者が書いたものではないので、方針に反しない。書かれた値は載せない（詳細設計書の「異常系の処理」） |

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
| 通常ラウンド | 区分の中で `--max-rounds` か設定の値まで回すラウンド。既定は設計 PR 5・ほか 10 で、プロジェクトの設定（`design_rounds`・`code_rounds`）で変えられる | 意味の変更（`ndf-cross-review`） |
| 予備延長枠 | 延長ラウンドを回せる数。基本の大きさは設定の `extension_rounds`（既定 15）。`--round-pool` を省いた既定の区分に限り、承認ゲートの変更要求の回数（承認者が修正を求め、直した PR をもう一度レビューした回数。`--gate-rejections` と状態に記録済みの回数の大きい方）を足す。名前付きの区分には足さない | 意味の変更（`ndf-cross-review`） |

用語集（`docs/glossary/glossary.json` と `docs/glossary/ndf-cross-review.md`）の 2 つの定義は、既定の値を「3・4」と「2」と書いている。実装の変更と同じコミットで、既定の値を「5・10」と「15」に直し、設定で変えられることを書き足す。設計の時点で直すと、まだ実装が無い振る舞いを定義に書くことになるためである。

## テスト設計

| 受け入れ条件 | どの振る舞いで縛るか | どう壊したら落ちるべきか |
| --- | --- | --- |
| 1・2（集計と既定の値） | 文書の表が「集計の入力」の表から規則どおりに数えた数を示す。件数が下限に届かず規則が値を決められないことと、既定の値が利用者の決めた初期値（設計 5・ほか 10・延長 15）であることと、値ごとの表の数字との関係が文書に書かれている。レビューする人が文書を読んで確かめる（手動） | 表の数字と決めた値の対応が読めなければ、レビューが指摘する |
| 3・4（設計・実装の通常ラウンド） | `limits.design_rounds`・`code_rounds` を書いた設定で、`--max-rounds` を渡さない `_run_config` が `--purpose` に応じた値を `max_rounds` に入れる | 設計と実装の値を取り違える、設定を読まず既定を使う |
| 5（延長ラウンド） | `limits.extension_rounds` を書くと、`RunConfig.extension_rounds` と `drive._plan` の予備延長枠の基本の大きさがその値になる | `drive` が契約の既定を直接読む形に戻すと、設定の値が効かず落ちる |
| 6（工程が起動するレビュー） | 工程が組むレビューの起動（`launch_scripts.review_command`）が `--max-rounds` を含まず、`_run_config` が設定の値を使う | 起動に `--max-rounds` を足す、起動が設定を読む前に既定を決める |
| 7（設定が無いとき） | 設定の無いメインディレクトリで、`max_rounds` と `extension_rounds` が `contracts/limits/` の値と同じになる。テストは数をリテラルで持たず、契約から読んだ値と比べる | コードが数を直接書いていると、`contracts/limits/` の値を変えたときに落ちる |
| 8（不正な値） | 3 つのキーに 0・負・`4.5`・文字列・真偽値を書くと、相手役を起動する前に `stopped`・`invalid` で止まり、文にキーの名前が入り、書かれた値が入らない。`4.0` は受けて `4` になる。改名前の `limits.rounds` を書いた設定も同じ `invalid` で止まり、文に廃止の理由と `ndf settings migrate` の手順が入り、書かれた値が入らない。ほかの知らないキーでは、文に許すキーの一覧が入り、そのキーの名前が入らない | 既定へ黙って置き換える、値を文に載せる、`4.0` を拒む、`rounds` を黙って受ける、`rounds` で移行の手順を出さない、ほかの知らないキーの名前を文に載せる |
| 9（引数の優先） | `--max-rounds` を渡すと、設定の値があっても通常ラウンドは引数の値になる。同じ起動で、設定の `extension_rounds` は `RunConfig.extension_rounds` に入る | 設定を優先するように壊す、延長ラウンドの設定を引数なしのときだけ渡すように壊すと落ちる |
| 10（止まった工程の結果） | 既存の `plugins/ndf/tests/progress/test_incomplete_report.py` に、ドキュメントレビュー工程の `design-pr-review` ステップの結果として 2 つの例を足す。1 つは最後のラウンドが上限（`max_rounds`）で終わった結果、もう 1 つは延長枠切れの `stopped`・`incomplete`（欠けの種類 `no_extension_round`）の結果である。どちらも `ndf progress next` の結果の組み立てが `gaps` と次の操作を返し、終了コード 2 にならないことを確かめる。結果の JSON を直接渡し、相手役も子のプロセスも起動しない | 欠けの一覧か次の操作を持たない結果を返すと落ちる |
| 11（秒と費用） | 秒と費用だけを書く設定で、秒と費用の値が今と同じで、ラウンドの 3 つの値が既定になる | 秒と費用の読み方を変えると落ちる |
| 12（止まった後に利用者へ問う。この設計で実装する範囲） | `plugins/ndf/tests/progress/` で、失敗の事象・工程のプランの保存先の記録・元の clone の設定を実物の形でメモリ上か一時ディレクトリに組み、子のプロセスも本物の時間の待ちも使わずに確かめる。(a) `next` と `wait` の結果の組み立て（`_failed_report`）に渡し、対象の停止で `metrics.recovery` の選択肢・推奨・区分・`required` が「止まった後に利用者へ問う手順」のとおりになる。コードレビューの工程（`cross-review` テンプレート）の `no_extension_round` と `impl` の `resolved` では `metrics.recovery` が載らず、プランの記録・元の clone の設定・レビューの起動形式を読まない。前の回の記録が無い停止と、`workflow.launch.review` で起動を差し替えた工程では A が載らない。テンプレートは、失敗の事象の `step` から工程の定義の `with.plan` を引いて決まる（事象にテンプレートの名前を足さない）。`pr` は、実際の停止の結果の形（プランの結果の `items` が PR を番号だけで持ち、`outputs.reviewed` の無い 0 ラウンドの停止）で、ステートマシンの `repo` と `design_pr` から組んだ URL になる。欠けの `severity` から数えた重要度別の件数と、`unhandled_finding` の件数が `findings` に載る。指摘が 0 件で `unsent_citations` と `citation_check` の欠けだけがある停止では、重要度別の件数が 0 のままで、2 つは `checks` に載る。説明の止める条件が、critical・重要度の無い指摘・決まっていない変更要求の 3 つを挙げる。`unhandled_finding` の欠けがある停止では推奨の値 `recommended` が `required + 1` になり、`--value` を省いた A の回答にはその値が記録される。D の文が「このスプリント全体を中止する」で、開き直せないことを書く。(b) 選択肢の各コマンドを、`ndf progress` の実物の引数解析器で解析して通る。C は、止まった工程と戻す工程が違う例で、位置引数が止まった工程、`--to` が戻す工程になる。`--cwd` 付きの CLI の結果では、`choices` と `pending` のコマンドにも `--cwd` が付く。(c) `recover` を段ごとに中断させた状態から打ち直し、残りの段だけが進み、事象 `recovery_answered`・`recovery_applying`・`recovery_applied` と理由の文が 1 回ずつ書かれる。`recovery_answered` には `--to` を含む全引数が残り、`pending` はその保存値から組まれる。回答を記録した後に中断した停止では、`next` と `wait` の結果に `pending` が載る。`recovery_applying` の後で中断した打ち直しは、どの場合も前の置き換えを `confirmed` が真とは記録しない。今の値が後の値以上なら、ファイルを書き直さずに、当時の前の値と後の値・再開時の値 `observed` を持つ `confirmed` が偽の `recovery_applied` を書く（別のレーンが同じ内容を書いた例でも同じ）。今の値が後の値より小さければ新たに置き換え、前の値にロックの中で読み直した値を記録する（当初 2 から 4 の予定で、中断の間に 3 が書かれた例では 3 から 4）。動かす段（`retry`・開き直し・中止）の後で同じコマンドを打ち直すと、何も書かずに 1 回目と同じ成功の結果が返る。`--value` を省いた `extend` を同じ形で再送しても断られない。質問を出した後、回答の前に設定をリンクにしても、`reopen`・`cancel` の初回の回答は受け付けられ、`extend` の初回の回答は記録の前に断られる。3 つの事象は、規約の表を読む実物の `store.append_events` で追記でき、失敗でない工程への追記は断られる。回答を記録した後に設定をリンクにしても、`reopen`・`cancel` は進み、`extend` は段 3 で断る。(d) `--value` が `required` より小さいか整数でない、`--to` が選択肢に無い戻し先、記録済みの停止へ違う選択肢か値か戻し先を送る、のどれでも、何も書かずに断る。(e) `review.json` が無い・`limits` を省いた有効な設定・空の `limits`・他のキーがある・リンクの状態で、作る・`limits` を作る・保つ・保つ・A を載せないになる。一時ファイルを書いた後に実ファイルが別の内容に変わった場合（読み取りを差し替えた偽物で再現する）は、最新の内容で判定し直し、変わった内容のキーが残る。先に大きい値が書かれていれば書き換えない。保留した範囲（通過・C と D だけの停止で問うこと・対象外の停止・Factory）は確かめない | 選択肢が手順と違う、コードレビューの工程・`impl`・差し替えた起動で A が載る、記録の無い停止で A が載る、コマンドが引数解析で断られるか戻し先を取り違える、`--cwd` が付かない、打ち直しで同じ事象が 2 回書かれるか設定が二重に変わる、`pending` が載らないか戻し先を落とす、復旧済みの同じコマンドの再送を断る、記録と違う回答を受ける、前の値に変更後の値を記録する、小さい値で設定を書くか大きい値を小さい値で上書きする、無いファイルや `limits` を作れない、別のキーを消す、リンク先を書くと落ちる |
| `.ndf` か `review.json` がシンボリックリンク | `limits` を読まず既定を使い、警告が出る（PR が上限を上げられない） | リンクを通した設定のラウンドの値を読むと落ちる |
| 延長枠切れの停止の文 | `rounds_decide.no_reserve_detail` の文が、既定の区分でも名前付きの区分でも、元の clone の `.ndf/review.json` で `limits.extension_rounds` を要る値以上にする操作と、続け方（工程から始めたレビューは `routes.retry` と `ndf progress next <machine_id>`、単独のレビューは同じ区分での再実行）を挙げる。要る値は、既定の区分で変更要求の加算 2・延長の使用 3 なら 2、名前付きの区分で延長の使用 3 なら 4 になる。`limits_ignored` の警告が出た起動では、リンクをやめて実体にする操作を挙げる | 次の操作から `extension_rounds`・元の clone・2 つの続け方・リンクの案内のどれかを落とす、要る値に変更要求の加算を入れ忘れる（既定の区分で 4 を求める）と落ちる |
| 進行中に `extension_rounds` を下げた再開 | 状態の辞書を直接組み、critical を直した最後のラウンドの後で延長を使い切った区分を、小さくした `RunConfig.extension_rounds` で計画する（相手役も子のプロセスも起動しない）。既定の区分と名前付きの区分の両方で確かめる。`incomplete`（`no_extension_round`）で止まり、停止の文に要る値が入り、状態の `rounds` が変わらない。critical を直した最後のラウンドのテストが `not_run` で止まった記録でも、テストの再開（`resume_tests` を差し替えた偽物）が呼ばれない。下げた `extension_rounds` を元の値に戻して計画すると、同じ区分の延長ラウンドが critical の理由で選ばれる。もう 1 つの例として、最後のラウンドが前の修正を読むために始まった延長ラウンドで、自分では直さずテストだけが `not_run` で止まった区分を、延長を使い切った設定で計画する。こちらは止まらず、`resume_tests` が呼ばれる。3 つ目の例として、最後のラウンドで critical を修正担当に渡したが全件を見送り、`fix.commit` が `head` と同じで、テストが `not_run` で止まった区分を、延長を使い切った設定で計画する。こちらも止まらず、`resume_tests` が呼ばれ、`precondition` にならない | `precondition` で止まる、レビュー待ちの修正があるのにテストを先に再開する、修正の無い記録や見送りだけの記録でテストを再開せずに止まる、状態を書き換える、値を戻しても続けられないと落ちる |
| 延長枠切れの停止に載せる欠け | 検証を 2 か所に分ける。ラウンドの履歴から停止と未レビューの修正の有無を決める検証は、`drive._rounds_from` に状態のラウンドの記録を渡して行い、結果の `Review.extension`（`drive._no_reserve` が作る）を確かめる。`finish_decide` では、決まった `Review.extension` の値から欠けを組むことだけを確かめる（`finish_decide._extension_gaps` はラウンドの履歴を読まないので、ここに履歴を渡しても履歴の判定は検証できない）。`drive._rounds_from` の検証は次のとおり。最後の延長ラウンドで critical を直した後にラウンドテストが `test_failed` で終わった区分を、延長を使い切った設定で掛け直すと、`reserve_short` が真になって止まり、`unreviewed_fix` が真になる。最後の延長ラウンドで major を直して送った後に誤りで終わった区分（`reserve_short` は偽）でも、`unreviewed_fix` が真になる。責了で終えたラウンド、最後のラウンドに修正の記録が無い掛け直し、修正担当が全件を見送ってコミットが進まなかった（`fix.commit` が `head` と同じ）ラウンドでは偽になる。`finish_decide` の検証は次のとおり。`unreviewed_fix` が真の値からは `no_extension_round` の欠けと一緒に `unreviewed_fix` の欠けが載り、偽の値からは載らない。未解決の指摘の欠けに、指摘の重要度が `severity` で載り、`run_failed._well_formed_gaps` を通っても残る | `unreviewed_fix` を `reserve_short` の停止だけに付ける、責了で終えたラウンドにも付ける、見送りだけで修正のコミットが無い（`fix.commit` が `head` と同じか空の）ラウンドにも付ける、`severity` を落とすと落ちる |
| 判定待ちのラウンドの再開で通常ラウンドの値を変えた | 第 2 ラウンドを通常の上限 4（`last` なし）で保存した判定待ちを上限 2 で、上限 2（`last` 付き）で保存した判定待ちを上限 4 で、それぞれ計画する。どちらも `rounds_decide.resumed_slot` が保存した `kind` と `last` のままの枠を返す。次に計画するラウンドは変えた上限で数える | 判定待ちのラウンドの `last` を変えた上限で付け直すと落ちる |
| 延長枠切れの後のプランの経路 | 2 つのテストで、検査への遷移と工程の最終結果を確かめる。1 つは既存の `plugins/ndf/tests/route/test_templates.py` の `design-pr-review` の `incomplete` の経路のテストで、欠けの種類 `no_extension_round` を持つ結果の例を足し、設計の検査へ進むことを確かめる。もう 1 つは既存の `plugins/ndf/tests/core/plan/test_runner.py` の `final_result` のテストで、push まで終わったプランの `outputs.gaps` に `no_extension_round` の欠けがあると、最終結果が `incomplete` になり、その欠けを持つことを確かめる。どちらも記録を直接組み、子のプロセスを起動しない | `incomplete` の行き先を変える、欠けを持つプランを `ok` で終える（設計承認ゲートへ進める）と落ちる |
| 11.0.54 までの状態の移行 | `test_crossreview_max_rounds.py` で、`limits.code_rounds`（または `design_rounds`）に 2 を書いた設定で `run` の起動を組み立てると、移行（`_open_session`）に渡す上限が、設定の無いときと同じ値になる。`test_crossreview_store.py` で、旧い設計 PR の第 3 ラウンドの判定待ちを持つ 11.0.54 までの状態を置き、`run`（設計 PR）と `report` の両方の入口から移す。新規のレビューの既定（`default_max_rounds`）を差し替えて上げても、移した判定待ちの種類と `last` が `legacy_max_rounds` の値から決めたもの（`run` は最後のラウンド、`report` は旧版と同じく上限 4 で決めたもの）のままになる。期待値はリテラルで持たず、移行用の契約から読む | `cfg.max_rounds` か `default_max_rounds` を移行へ渡すと落ちる。`run` か `report` の片方だけを直すと落ちる |

詳細設計は [issue-5120-design-detail.md](./issue-5120-design-detail.md) に書く。新設する関数は 6 つ以上で、集計スクリプトの 3 つ（`collect`・`percentile`・`main`）と、延長枠切れの事前判定の `rounds_decide.reserve_short` と、旧状態の移行の上限を読む `settings.legacy_max_rounds` と、止まった工程の続け方を組む `run_failed.recovery_of`・`run_failed.recovery_reason` と、回答を受けて記録・適用・打ち直しを行う `recover` の関数（詳細設計書の「止まった工程の続け方」）である。シグネチャを変える関数は `rounds_decide.no_reserve_detail`（停止の文へ設定の案内を載せるため、リンクの有無の引数を足す）の 1 つである。新設する関数が 2 つ以上で、シグネチャを変える関数もあるので、詳細設計を別ファイルにする。

## 設計の結果

| 課題 | 扱い | 統合先 | 触るファイル |
| --- | --- | --- | --- |
| #5120 | 実装する | — | `plugins/ndf/src/ndf/domains/crossreview/criteria_decide.py`、`plugins/ndf/src/ndf/domains/crossreview/settings.py`、`plugins/ndf/src/ndf/domains/crossreview/cli.py`、`plugins/ndf/src/ndf/domains/crossreview/drive.py`、`plugins/ndf/src/ndf/domains/crossreview/rounds_decide.py`、`plugins/ndf/contracts/schemas/ndf-settings/review.schema.json`、`plugins/ndf/contracts/data/ndf-settings-renames.json`、`plugins/ndf/contracts/limits/cross-review.max-rounds.design.json`、`plugins/ndf/contracts/limits/cross-review.max-rounds.json`、`plugins/ndf/contracts/limits/cross-review.extension-rounds.json`、`plugins/ndf/contracts/limits/cross-review.legacy-max-rounds.design.json`、`plugins/ndf/contracts/limits/cross-review.legacy-max-rounds.json`、`plugins/ndf/tests/domains/crossreview/test_crossreview_store.py`、`plugins/ndf/docs/contracts/ndf-settings.md`、`plugins/ndf/skills/cross-review/SKILL.md`、`plugins/ndf/skills/cross-review/docs/03-rounds-and-tests.md`、`plugins/ndf/skills/progress-tracking/SKILL.md`、`docs/glossary/glossary.json`、`docs/glossary/ndf-cross-review.md`、`experimental/ndf/cross_review_rounds.py`、`plugins/ndf/tests/domains/crossreview/test_crossreview_limits.py`、`plugins/ndf/tests/domains/crossreview/test_crossreview_max_rounds.py`、`plugins/ndf/tests/domains/crossreview/test_crossreview_rounds.py`、`plugins/ndf/tests/progress/test_incomplete_report.py`、`plugins/ndf/tests/route/test_templates.py`、`plugins/ndf/tests/core/plan/test_runner.py`、`plugins/ndf/src/ndf/progress/run_failed.py`、`plugins/ndf/src/ndf/progress/run.py`、`plugins/ndf/src/ndf/progress/recover.py`、`plugins/ndf/src/ndf/progress/command.py`、`plugins/ndf/src/ndf/progress/folding.py`、`plugins/ndf/src/ndf/contracts/result.py`、`plugins/ndf/src/ndf/domains/crossreview/finish_decide.py`、`plugins/ndf/tests/progress/test_recover.py`、`plugins/ndf/skills/development-workflow/references/approval-answer.md`、`plugins/ndf/contracts/schemas/io/progress.result.schema.json`、`plugins/ndf/contracts/schemas/result.schema.json`、`plugins/ndf/contracts/schemas/io/progress.args.schema.json`、`plugins/ndf/docs/contracts/commands.md`、`plugins/ndf/contracts/workflow/progress.json` |

## 未確認のまま残ること

| 項目 | 内容 |
| --- | --- |
| 規則に当てた実績の偏り | 公開リポジトリ 2 つの記録で、件数はどちらの側も規則の下限に届かない（実測値は [実績の集計](./issue-5120-design-evidence.md) の「見る値」の表の「件数」の行）。実装では、集計文書にある設計の時点の表（件数・90 パーセンタイルなど）の値を、同じ文書の「集計の入力」の表（日時を固定した、組ごとに数え終えた行）から計算し直して確かめる。設計の時点の表は書き換えない。スクリプトは、「集計の入力」の表と同じ組になる作り物の状態 JSON を渡して、出力が計算し直した値と一致するかで確かめる（実装計画の Task 5）。そのうえで、今の状態ファイルの保存先（`.ndf/cross-review/` の下。集計文書の「置き場」の行）をスクリプトで読み、その結果を計測時点と入力範囲を付けて、集計文書の新しい表に記録する。この結果でも件数が下限に届かないままなら、既定の値は初期値（設計 5・ほか 10・延長 15）のままにする。件数が下限に届き、規則が初期値と違う値を出すなら、契約のファイルを書き換えず、新しい集計と値を設計書へ戻して設計承認を取り直す。**2026-12-03 の取り直しの結果**: 今の置き場の集計では、設計 PR の組と延長を使った組が下限に届き、規則は初期値と違う値を出した（件数と規則の値は [実績の集計](./issue-5120-design-evidence.md) の「今の置き場の計測（別の計測）」の節）。しかし、記録の多くの回数はこれまでの上限と一致しており、規則の値はこれまでの上限をなぞるだけのおそれがある。利用者の回答（2026-12-03、設計承認の取り直し）により、規則の値を採らず、初期値（設計 PR の通常 5・ほかの通常 10・延長 15）で契約を書き換える。判断の理由の詳細は、同じ節の「規則の値を採らなかった理由」にある。規則の直しは [#5183](https://github.com/devbasex/ai-plugins/issues/5183) で扱う |
| 延長枠切れの止め方 | この設計は、延長枠切れをこれまでの `incomplete` の経路に乗せる。この経路の欠点（push の再試行の待ち、反復上限で欠けが失われること、枠が無いと分かった後の `review-fixed` の起動、レビューより後ろで止まった工程の打ち直しがレビューを回さないこと、実装 PR で CI を待ってから止まり、上限を上げて同じ区分で続けられないこと）は、欠けを保持してその場で止める案で解ける。その案はプランの実行器・`ndf progress`・停止の理由の契約を変える。変える範囲が cross-review の外へ広がるので、この設計はその案を推さない。設計承認の承認資料の選択肢には、この設計の案のまま進めてその案を別の Issue に分けること（推奨）と、この Issue にその案を足すことの 2 つを載せる（「延長枠切れで止まったときの工程の経路」） |
| 止まった後に利用者へ問う範囲（設計承認の承認資料に載せる） | 利用者の変更要求のうち、次の 4 つはこの設計では実装しない。設計承認の承認資料に、それぞれを足すか分けるかの選択肢として載せる。(1) 「そのまま通過とする」を選べるようにするか。未レビューの修正と残る指摘を承認資料の「未確認の点」へ引き継ぐ変更が要る。(2) A を載せられない停止（C と D だけ）でも問うか。そのための問い合わせの区分を足す必要がある。(3) 対象外にした停止（実装単位を使う実装の工程、`impl` の `resolved` で止まった実装 PR、`design-pr-review` 以外のテンプレート、設計の検査の反復上限、通常ラウンドの上限、実装 PR で枠切れの後に別の理由で止まったもの）にも広げるか。停止の原因を結果に保持する変更が要る。(4) Factory の実行で、回答を受けて `ndf progress recover` を打つ経路をどうするか。4 つのそれぞれについて、この Issue に足すか、別の Issue に分けるかを選ぶ。この選択は、「延長枠切れの止め方」の承認資料の選択肢 1（その場で止める案を別の Issue に分ける）と選択肢 2（この Issue に足す）のどちらを選ぶかと合わせて決める。理由は「止まった後に利用者へ問う手順」の保留の表にある |
| 初期値で延長枠切れの停止が減ったか | 集計のスクリプトは状態ファイルのラウンドを数えるので、ラウンドを追記せずに止まる延長枠切れ（`no_extension_round`）は出力に現れない。スクリプトで確かめるのは、ラウンド数の分布までである。停止が減ったかは、工程の結果（失敗した工程の欠けの種類）などから停止の率を別に測るまで確かめられない。この設計は停止の率を測る仕組みを足さないので、効果は未確認のまま残る |
| 工程から起動したレビューが設定の値を使うこと（受け入れ条件 6） | 単体テストは `_run_config` と起動の組み立てまでを縛る。実際のスプリントの設計 PR のレビューが設定の数で回るかは、nd-factory で設定を書いて確かめる。分かるのはリリースの後 |

## 外部の調査

省く: 既存の設定ファイル `.ndf/review.json` の `limits` に同じ形の項目を足す変更で、値は手元の過去の記録から決める。外部の標準・製品・ライブラリで形が決まらない。
