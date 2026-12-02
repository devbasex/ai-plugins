# cross-review のラウンドの上限: 実績から決めた既定の値を、プロジェクトの設定で変えられる（#5120）

これまで、AI のレビュー（cross-review）のラウンドの上限は、実績の根拠が無い固定の値だった。プロジェクトの側から変える手段も無く、複数の文書を載せる設計 PR で上限を使い切って止まった。この設計では、過去のレビューの記録から決めた値を既定にする。`.ndf/review.json` の `limits` に 3 つの値を書けるようにし、レビューは起動の時点でその値を読む。実績の集計は [issue-5120-design-evidence.md](./issue-5120-design-evidence.md) に、採らなかった案は決定の記録にある。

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

**要求仕様書の記述と食い違う点が 1 つある。** 要求仕様書は、`.ndf/review.json` の `limits` が秒と費用だけを持つと書く。今のコードは `rounds`（1 以上の整数）も検証している（`criteria_decide.ProjectLimits`・`review.schema.json`）。ただし `rounds`・`seconds`・`usd` のどれも、レビューの停止にも上限にも使われていない。

- 2026-12-02 に `grep -rn "\.limits\b\|\blimits=" plugins/ndf/src/ndf/domains/crossreview` を打った。結果は、`ReviewSettings` を作る `settings.py` の 1 行だけだった
- スキーマの説明にも「今の実装は読み込みと検証までで、設定した値に達してもレビューは停止しない」とある

この設計では、1 つのキー `rounds` を 3 つのキーに置き換える（決定 2）。

## 文脈と制約

- 設定は、メインディレクトリの `.ndf/review.json` を `read_settings` が起動の始めに 1 回読む。`.ndf` か `review.json` がシンボリックリンクなら、PR が書き換えられるため `limits` を読まず既定を使う。PR が自分のレビューの上限を上げられないようにするためで、この設計でも変えない
- 既定の値は `plugins/ndf/contracts/limits/` に 1 か所だけ置き、コードの文字列リテラルに数を重ねない（要求仕様書の取り決め）
- ラウンドは区分（`--round-pool`）ごとに数える（#5042）。工程が入り直すたびに新しい区分になるので、設定の値は 1 つの区分の中の上限である
- 手で打つときの `--max-rounds` は、これまでどおり効く（前提 3）
- 本物の時間を待つテストと、子のプロセスを起動して確かめるテストは足さない

## 解き方の全体像

```mermaid
graph TD
    R[".ndf/review.json の limits<br>design_rounds・code_rounds<br>extension_rounds"] --> S["read_settings<br>書かれない値に既定を入れる"]
    D["contracts/limits の既定<br>実績の集計から決めた値"] --> S
    S --> C["_run_config<br>--max-rounds があればそれを優先"]
    C --> P["RunConfig<br>max_rounds・extension_rounds"]
    P --> L["drive._plan<br>区分ごとにラウンドを数える"]
```

この設計では、次のようにする。

- 通常ラウンドの既定を設計 PR 5・実装 PR 4、延長ラウンドの既定を 2 にする。値は過去のレビューの記録から決め、集計と規則は文書に残す（決定 1）
- `.ndf/review.json` の `limits` に `design_rounds`・`code_rounds`・`extension_rounds` を書けるようにする。書かない値は既定になる
- `read_settings` は、設定に書かれていない値を既定で埋めて返す。`_run_config` がその値を `RunConfig` へ渡す。`drive` は設定も既定も読まず、`RunConfig` の値だけを使う
- スプリントの工程は引数を変えない。起動した `ndf cross-review run` がメインディレクトリの設定を読む。そのため、設計・ドキュメントレビュー・実装 PR のレビューのすべてが設定の値を使う

## 構成要素

| 要素 | 責務 |
| --- | --- |
| `criteria_decide.ProjectLimits`（変える） | `.ndf/review.json` の `limits` の形。`rounds` をやめ、`design_rounds`・`code_rounds`・`extension_rounds` を足す。値は 1 以上の整数だけを受ける |
| `criteria_decide.project_limits_of`（変える） | 新しい 3 つのキーを検証する。形か範囲が違えば、キーの名前だけを挙げて `ReviewDeclInvalid` で止める |
| `settings._with_defaults`（変える） | 書かれない 3 つの値に、`contracts/limits/` の既定を入れる（秒と費用と同じ入れ方） |
| `settings.RunConfig`（変える） | `extension_rounds` を足す。`max_rounds` は今のまま |
| `cli._run_config`（変える） | `--max-rounds` が無ければ、設定の `design_rounds`（設計 PR）か `code_rounds`（ほか）を `max_rounds` に、`extension_rounds` を `RunConfig` に入れる |
| `drive._plan`（変える） | 予備延長枠の基本の大きさを、`contracts/limits/` の既定を直接読まずに `cfg.extension_rounds` から取る。定数 `EXTENSION_ROUNDS` を消す |
| `contracts/limits/cross-review.*-rounds*.json`（変える） | 実績から決めた既定の値。読む側の名前（`read_by`）を `settings` にそろえる |
| `review.schema.json`・`ndf-settings-renames.json`（変える） | スキーマに 3 つのキーを書く。改名表に、`limits.rounds` を消す行を足す |
| `experimental/ndf/cross_review_rounds.py`（新設） | 過去の状態ファイルから、設計 PR・実装 PR ごとのラウンド数の分布を数える。手で呼ぶ実験版 |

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
| `design_rounds` | 1 以上の整数 | 設計 PR（`--purpose design`）の通常ラウンドの数 | 既定（`cross-review.max-rounds.design`） |
| `code_rounds` | 1 以上の整数 | 設計 PR 以外の通常ラウンドの数 | 既定（`cross-review.max-rounds`） |
| `extension_rounds` | 1 以上の整数 | 予備延長枠の基本の大きさ。承認ゲートの変更要求の回数が足される | 既定（`cross-review.extension-rounds`） |
| `seconds`・`usd` | 今のまま | 今のまま（読むだけで停止には使わない） | 今のまま |

| 起動の形 | 通常ラウンドの値 | 延長ラウンドの値 |
| --- | --- | --- |
| `--max-rounds` を渡す | 引数の値 | 設定の値、無ければ既定 |
| 渡さない（工程の起動） | 設定の値、無ければ既定 | 設定の値、無ければ既定 |

| 失敗 | 返し方 |
| --- | --- |
| 3 つのキーの値が 1 以上の整数でない（0・負・小数・文字列・真偽値） | 相手役を起動する前に `stopped`・`invalid` で止まる。文にはキーの名前だけを載せ、書かれた値は載せない。既定へ黙って置き換えない |
| `limits` に知らないキー（改名前の `rounds` を含む） | 同じ `invalid`。許すキーの一覧を文に載せる |
| `.ndf` か `review.json` がシンボリックリンク | `limits` を読まず既定を使い、警告（`limits_ignored`）を出す。止まらない |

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

- **質問**: 通常ラウンドと延長ラウンドの既定の値を、何を根拠にどう決めるか
- **選んだ案**: 過去のレビューの収束までのラウンド数の分布（[実績の集計](./issue-5120-design-evidence.md)）に、次の規則を当てる。通常と延長を合わせた合計は、設計 PR・実装 PR ごとに 90 パーセンタイルにする。ただし件数が 30 未満の種類は、今の合計を据え置く。延長ラウンドは今の 2 を据え置く。使った件の延長ラウンド数の中央値は設計 2・実装 1 で、どちらも 2 に収まる。通常ラウンドは合計から延長ラウンドを引く。結果は設計 PR が通常 5・延長 2（合計 7。実績の 93% が収まる）、実装 PR が通常 4・延長 2（据え置き。件数 17）になる
- 採らなかった案: 通常と延長の合計を中央値の 4 ラウンドにする（設計 PR の 40% が 4 ラウンドで終わらず、止まる回が増える）
- 採らなかった案: 最大値にする（設計 PR は 10 ラウンドになり、1 回のレビューの費用の上限が今の 2 倍になる。Value 2 に反する）
- 採らなかった案: 今の値のまま据え置く（設計 PR の 19% が 5 ラウンドを超えており、止まりを防げない。値の根拠も説明できないまま残る）
- **代償**: 設計 PR のレビュー 1 回の上限が 5 ラウンドから 7 ラウンドへ増え、費用の上限が上がる。実装 PR の値は件数が 17 と少ないため、実績からは動かせない。規則は 3 日分の記録に当てたもので、後で実績が増えれば値を見直す
- 根拠: Value 2 / Value 13（MVV バージョン 11）

### 決定 2: プロジェクトが 3 つの値を区別して書けるよう、`limits` の `rounds` を 3 つのキーに置き換える

- **質問**: ラウンドの 3 つの値を、設定のどこにどんな名前で置くか
- **選んだ案**: 既存の `.ndf/review.json` の `limits` に、`design_rounds`・`code_rounds`・`extension_rounds` を置く。どこからも読まれていない `rounds` はやめる。`ndf settings migrate` がそれを消すよう、改名表の行を足す。信頼の規則（リンクを通すと読まない）・検証・既定の入れ方は、秒と費用の `limits` と同じ経路を使う
- 採らなかった案: `limits.rounds` を残して 1 つの値とし、足りない 2 つだけ足す（`rounds` が設計と実装のどちらを指すかが名前から読めず、3 つの名前がそろわない）
- 採らなかった案: ラウンドの値だけの新しいファイルを足す（読む場所・信頼の規則・検証を 2 か所に作ることになり、Value 11 に反する）
- 採らなかった案: `.ndf/project.json` に置く（レビューの設定は `.ndf/review.json` が持ち、設定の持ち主が割れる）
- **代償**: `rounds` を書いていたプロジェクトは、移行するまで `invalid` で止まる。ai-plugins と nd-factory の設定には `limits` が無いことを確かめた（2026-12-02）
- 根拠: Value 4 / Value 11（MVV バージョン 11）

### 決定 3: 手で打つ指定を壊さないよう、`--max-rounds` を設定より優先する

- **質問**: 設定と `--max-rounds` が両方あるとき、どちらを使うか
- **選んだ案**: `--max-rounds` を渡したときは引数の値、渡さないときは設定の値、設定に無ければ既定。延長ラウンドは引数を持たないので、設定の値か既定を使う
- 採らなかった案: 設定を優先する（手でラウンドを絞って打つ使い方が効かなくなる。前提 3 に反する）
- 採らなかった案: `--extension-rounds` を足す（延長ラウンドだけを引数で変える使い方の実例が無い。引数の面が増える）
- **代償**: 設定と引数が違うとき、引数の値が設定を隠す。設定を書いたプロジェクトでも、手で `--max-rounds` を付けた起動は設定の値を使わない
- 根拠: Value 3 / Value 4（MVV バージョン 11）

### 決定 4: 既定の入れ方を 1 か所にするため、`drive` に延長ラウンドの既定を読ませず `RunConfig` から渡す

- **質問**: 延長ラウンドの値を、どこで設定と既定から決めるか
- **選んだ案**: `read_settings` が、秒と費用と同じ入れ方で 3 つの既定を入れる。`_run_config` が `RunConfig.extension_rounds` へ渡す。`drive._plan` は `cfg.extension_rounds` だけを読み、`EXTENSION_ROUNDS` の定数と `limits.value` の呼び出しを消す
- 採らなかった案: `drive._plan` が設定を読み直す（設定の信頼の規則を 2 か所で扱うことになる）
- 採らなかった案: 通常ラウンドは `RunConfig`、延長ラウンドは、これまでどおり `drive` が `contracts/limits/` の既定を直接読む（延長だけ設定の値を使えない）
- **代償**: `RunConfig` の項目が 1 つ増える。`limits/cross-review.extension-rounds.json` の読み手が `drive` から `settings` に変わる
- 根拠: Value 9 / Value 11（MVV バージョン 11）

### 決定 5: 実績を再現できるよう、集計を実験版のスクリプトに残す

- **質問**: 実績の集計を、一度きりの作業にするか、再び数えられる形で残すか
- **選んだ案**: 集計を `experimental/ndf/cross_review_rounds.py` に残す。結果の表と読み方の注意は、[issue-5120-design-evidence.md](./issue-5120-design-evidence.md) の形で文書に残す。手で呼ぶ補助のスクリプトなので実験版に置き、既定で動くものから参照しない。単体テストは持たず、手元で打って確かめる（既存の実験版 `mvv_replay.py` と同じ）
- 採らなかった案: 一度きりのコマンドを文書に貼るだけにする（値を見直すときに同じ数え方を再現できない）
- 採らなかった案: `plugins/ndf/` の本体のコマンドにする（既定で動く面が増え、使い道が値の見直しの 1 回きりで見合わない）
- **代償**: 実験版は台帳を持たないので、使われなくなったときに消す判断は人が覚えておく
- 根拠: Value 13 / Value 16（MVV バージョン 11）

## 影響と危険

- **働く範囲**: `ndf cross-review run` を使うすべてのリポジトリに働く。設定を書かないリポジトリでは、設計 PR の通常ラウンドが 3 から 5 に変わる（実装 PR と延長ラウンドは今と同じ）
- **プロジェクトごとに違うもの**: ラウンドの 3 つの値は、メインディレクトリの `.ndf/review.json` の `limits` が受ける。引数は通常ラウンドの `--max-rounds` だけで、延長ラウンドには引数を足さない
- **当たるモード**: cross-review を通すすべてのモード。`standard` の設計・ドキュメントレビュー・実装 PR のレビューと、`legacy-refactor` の PR のレビューである
- 同じファイルを触る別の変更: 2026-12-02 に開いている PR の題を `gh pr list` で見た。題を見た限り、cross-review の `drive.py`・`settings.py` を触るものは無い。各 PR が変えるファイルの一覧までは確かめていない
- 壊れうる箇所:
  - `limits.rounds` を書いていた設定が `invalid` で止まる（決定 2。移行の行で消せる）
  - 設計 PR の上限が増え、レビュー 1 回の費用が上がる（決定 1）。`limits.seconds`・`limits.usd` はまだ停止に使われないため、ここでは歯止めにならない
  - 区分の数え方（#5042）を変えないこと（`rounds_decide` は触らない）

### 代表のリポジトリでの振る舞い

| 代表のリポジトリ | 設定の要点 | 直した後に起きること | この種類で扱えなくなること |
| --- | --- | --- | --- |
| Web サービス | この設計の後は、`.ndf/review.json` の `limits` で通常ラウンドと延長ラウンドを選べる | 設計 PR のレビューが既定で 5 ラウンドまで通常として回る。多くの文書を載せる PR は `design_rounds` を上げられる | 無し |
| モバイルアプリ | 同じ | 同じ | 無し |
| 業務文書だけ | 同じ。文書の PR は設計 PR と同じ数え方になる | 同じ | 無し |

### このリポジトリだけの事情

| 値 | 置く所 | 持つ Issue |
| --- | --- | --- |
| 実績の集計の出所（このリポジトリと nd-factory・carul の手元の状態ファイル） | [issue-5120-design-evidence.md](./issue-5120-design-evidence.md)。NDF の既定には、決めた値だけを入れる | [#5120](https://github.com/devbasex/ai-plugins/issues/5120) |

## 用語

| 用語 | 意味 | 用語集への反映 |
| --- | --- | --- |
| 通常ラウンド | 区分の中で `--max-rounds` か設定の値まで回すラウンド。既定は実績から決めた値（設計 PR 5・ほか 4） | 意味の変更（`ndf-cross-review`） |
| 予備延長枠 | 延長ラウンドを回せる数。基本の大きさは設定の `extension_rounds`（既定 2）に、承認ゲートの変更要求の回数を足す | 意味の変更（`ndf-cross-review`） |

用語集（`docs/glossary/glossary.json` と `docs/glossary/ndf-cross-review.md`）の 2 つの定義は、既定の値を「3・4」と「2」と書いている。実装の変更と同じコミットで、設定で変えられることと新しい既定の値に直す。設計の時点で直すと、まだ実装が無い振る舞いを定義に書くことになるためである。

## テスト設計

| 受け入れ条件 | どの振る舞いで縛るか | どう壊したら落ちるべきか |
| --- | --- | --- |
| 1・2（集計と既定の値） | 文書の表と集計スクリプトの出力が同じ数を示し、既定の値が規則の結果になっている。レビューする人が文書を読んで確かめる（手動） | 表の数字と決めた値の対応が読めなければ、レビューが指摘する |
| 3・4（設計・実装の通常ラウンド） | `limits.design_rounds`・`code_rounds` を書いた設定で、引数なしの `_run_config` が `--purpose` に応じた値を `max_rounds` に入れる | 設計と実装の値を取り違える、設定を読まず既定を使う |
| 5（延長ラウンド） | `limits.extension_rounds` を書くと、`RunConfig.extension_rounds` と `drive._plan` の予備延長枠の基本の大きさがその値になる | `drive` が契約の既定を直接読む形に戻すと、設定の値が効かず落ちる |
| 6（工程が起動するレビュー） | 工程が組むレビューの起動（`launch_scripts.review_command`）が `--max-rounds` を含まず、`_run_config` が設定の値を使う | 起動に `--max-rounds` を足す、起動が設定を読む前に既定を決める |
| 7（設定が無いとき） | 設定の無いメインディレクトリで、`max_rounds` と `extension_rounds` が `contracts/limits/` の値と同じになる。テストは数をリテラルで持たず、契約から読んだ値と比べる | コードが数を直接書いていると、`contracts/limits/` の値を変えたときに落ちる |
| 8（不正な値） | 3 つのキーに 0・負・小数・文字列・真偽値を書くと、相手役を起動する前に `stopped`・`invalid` で止まり、文にキーの名前が入り、書かれた値が入らない | 既定へ黙って置き換える、値を文に載せる |
| 9（引数の優先） | `--max-rounds` を渡すと、設定の値があっても引数の値になる | 設定を優先するように壊すと落ちる |
| 10（止まった工程の結果） | 上限を使い切って止まった工程の結果が、`ndf progress next` の形の検査を通り、終了コードが 2 にならない（既存の `tests/progress/test_incomplete_report.py` に、cross-review の `max_rounds` の結果の例を足す） | 欠けの一覧を持たない結果を返すと落ちる |
| 11（秒と費用） | 秒と費用だけを書く設定で、秒と費用の値が今と同じで、ラウンドの 3 つの値が既定になる | 秒と費用の読み方を変えると落ちる |
| `.ndf` か `review.json` がシンボリックリンク | `limits` を読まず既定を使い、警告が出る（PR が上限を上げられない） | リンクを通した設定のラウンドの値を読むと落ちる |

詳細設計は [issue-5120-design-detail.md](./issue-5120-design-detail.md) に書く。新設する関数は集計スクリプトの 3 つ（仮の名前は `collect`・`percentile`・`main`）で、シグネチャを変える関数は無い。新設する関数が 2 つ以上なので、詳細設計を別ファイルにする。

## 設計の結果

| 課題 | 扱い | 統合先 | 触るファイル |
| --- | --- | --- | --- |
| #5120 | 実装する | — | `plugins/ndf/src/ndf/domains/crossreview/criteria_decide.py`、`plugins/ndf/src/ndf/domains/crossreview/settings.py`、`plugins/ndf/src/ndf/domains/crossreview/cli.py`、`plugins/ndf/src/ndf/domains/crossreview/drive.py`、`plugins/ndf/contracts/schemas/ndf-settings/review.schema.json`、`plugins/ndf/contracts/data/ndf-settings-renames.json`、`plugins/ndf/contracts/limits/cross-review.max-rounds.design.json`、`plugins/ndf/contracts/limits/cross-review.max-rounds.json`、`plugins/ndf/contracts/limits/cross-review.extension-rounds.json`、`plugins/ndf/docs/contracts/ndf-settings.md`、`plugins/ndf/skills/cross-review/SKILL.md`、`plugins/ndf/skills/cross-review/docs/03-rounds-and-tests.md`、`docs/glossary/glossary.json`、`docs/glossary/ndf-cross-review.md`、`experimental/ndf/cross_review_rounds.py`、`plugins/ndf/tests/domains/crossreview/test_crossreview_limits.py`、`plugins/ndf/tests/domains/crossreview/test_crossreview_max_rounds.py`、`plugins/ndf/tests/progress/test_incomplete_report.py` |

## 未確認のまま残ること

| 項目 | 内容 |
| --- | --- |
| 規則に当てた実績の偏り | 3 つのリポジトリの 3 日分（2026-11-30〜2026-12-02）で、nd-factory の設計 PR は 1 件しかない。実装では集計スクリプトを打ち直し、規則の結果が [実績の集計](./issue-5120-design-evidence.md)の表と違えば、その値に従って件数・期間・値を直す。分かるのは実装の時点 |
| 工程から起動したレビューが設定の値を使うこと（受け入れ条件 6） | 単体テストは `_run_config` と起動の組み立てまでを縛る。実際のスプリントの設計 PR のレビューが設定の数で回るかは、nd-factory で設定を書いて確かめる。分かるのはリリースの後 |

## 外部の調査

省く: 既存の設定ファイル `.ndf/review.json` の `limits` に同じ形の項目を足す変更で、値は手元の過去の記録から決める。外部の標準・製品・ライブラリで形が決まらない。
