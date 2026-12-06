# issues/: Issue ごとのディレクトリにまとめ、閉じた Issue の文書が残ったら見つける（#5300）

これまで `issues/` の直下には Issue ごとの文書が 4〜6 ファイルずつ並び、閉じた Issue の文書を消す手順も確定仕様化の 1 か所だけだったので、197 ファイルのどれが作業中の文書かを見分けられなかった。この設計では、文書を `issues/<番号の並び>/` の下に種類の名前で置き、パスの形を 1 つのモジュール（`issue_docs`）だけが持つ。閉じた Issue の文書は、読むだけの検査 `ndf records issues check` が見つけて知らせ、消すのは既存の手順（確定仕様化か `git rm`）に任せる。比べた製品と採らなかった案は、決定の記録と外部の調査にある。

## 今の姿

要求と受け入れ条件は [issue-5300-requirements.md](./issue-5300-requirements.md) にある。この文書は「どう解くか」と「なぜその解き方か」だけを書く。

これまで、各工程は文書を `issues/` の直下の 1 階層に、Issue の番号を名前に含むファイルとして置いていた。読む側は 2 つの形に分かれていた。

- パスの形を `issue_docs` の関数で組み立てる側（要求仕様書の読み書き・用語集の検査・実装計画の既定）
- 同じ形を自分の正規表現や定数で持つ側。ユニットのファイル（実装計画と組の JSON ファイル）を読む `units_files.py`、文書の組み直しの関門 `docrebuild/gate.py`、Issue の素材の収集 `materials/collect.py` などがある

2026-12-06 の `main` で、`issues/issue-`・`issue-<番号`・`issue-{`・`issues/*` のどれかを含むファイルの数は次のとおりである。要求仕様書の数（`plugins/ndf/` の下の 92 ファイルと `scripts/` の下の 5 ファイル）とは数え方が違う。要求仕様書は `issues/issue-` と `issue-<番号>` の 2 つの語で `plugins/ndf/` と `scripts/` の下だけを数えた。この表は、コードがパスを組み立てる書き方（`issue-{`）と glob の書き方（`issues/*`）も拾うため 2 つの語を足し、リポジトリ全体を数えた。触るファイルを漏らさないためで、変える対象は「設計の結果」の表にある。

| 種類 | ファイル数 |
| --- | ---: |
| コード・コントラクト・スクリプト・設定 | 29 |
| 手順書 | 28 |
| テスト | 47 |

```mermaid
graph LR
    要求[要求の工程] -->|issue-N-requirements.md| 直下[issues/ の直下 197 ファイル]
    設計[設計・詳細設計・計画の工程] -->|issue-N-design.md など| 直下
    直下 --> 読む[工程と検査が読む]
    確定[確定仕様化 spec finalize] -->|消す唯一の手順| 直下
```

閉じた Issue の文書が残る原因は、図のとおり、文書を消す経路が確定仕様化の 1 本しかないことである。確定仕様化が通らなかったとき、取りやめて閉じた Issue のとき、文書を消す手順が動かない。残った文書を見つける検査も無い。

## 文脈と制約

- 要求仕様書は Issue と 1 対 1 で、要求の工程が設計より先に書く。複数の Issue を 1 本の設計にまとめるかは設計の工程で決まるので、要求仕様書の保存先はまとめる前に決まっていなければならない
- 複数の Issue をまとめた設計書は、名前に含む番号のどれで引いても見つかる（`design` の SKILL.md の手順 3）
- 旧い形のパスを読み続ける仕組みは持たず、移行のコマンドで最終形へ移す（プロジェクト MVV の Value 4）
- 追跡していないファイルの削除は戻せない。NDF が自動で消してよいのは NDF が作ったものだけで、戻せない削除は人に確かめる（Value 6、共通原則 C4）
- 利用者の設定（`.ndf/`）を書き換えるのは利用者が明示したときだけである（共通原則 C7）
- 要求仕様書の読み書きは、リンクをたどらず・所有者を確かめて開く安全な読み方（`requirements_docs` の `open_resolved`）を保つ。Issue のディレクトリを通ってファイルを動かす・消す処理（`migrate`・`spec finalize`）も、同じ境界を守る（入出力のコントラクト）
- GitHub から開閉を読めなかったとき、「文書が残っていない」と報告しない（受け入れ条件 12）

## 解き方の全体像

この設計では、Issue の文書を 1 つの Issue ごとのディレクトリに置き、閉じた Issue のディレクトリが残ったら検査が見つけるようにする。パスの形は `issue_docs` の 1 か所に集め、ほかのコードと手順書はそこから得る。

```mermaid
graph TD
    subgraph issues/
        A["5300/ requirements.md design.md plan.md ..."]
        B["4061-4062/ design.md plan.units.json"]
        C["README.md・mvv-*.md など番号を持たない文書"]
    end
    P[issue_docs: パスの形の唯一の定義] --> A
    P --> B
    W[工程と検査] --> P
    K["ndf records issues check"] -->|Issue の開閉| A
    K --> B
    F[確定仕様化] -->|文書を消し、空のディレクトリも消す| A
```

この設計では、次のようにする。

- 1 つの Issue の文書が 1 つのディレクトリにまとまるので、文書がそろっているかが一覧から分かるようになる
- 閉じた Issue の文書は、確定仕様化が通らなかった場合も取りやめた場合も、同じ検査が見つけるようにする。消し方は文書の状況で変わるため、検査は知らせるだけにして、消す手順は既存のものに任せる（決定 4・5）
- 作業場所では旧い形のパスを読まない。移行は、工程を進める AI が旧い形のファイルを見つけたときに `ndf records issues migrate` で 1 回行う。過去のコミットと工程の記録を読むときだけ、旧い形のパスを新しい形へ対応付けて読む（決定 3）

## 構成要素

| 要素 | 責務 |
| --- | --- |
| `issue_docs`（既存。拡張） | パスの形の唯一の定義。文書の種類ごとにパスを組み立てる関数と、パスから Issue の番号を読む関数を持つ。ほかのモジュールが持つ同じ形の正規表現と定数は消す |
| 文書を読み書きする側（`requirements_docs`・`requirements_history`・`design_results`・`plan idle`・`units_files`・`units_read`・`docrebuild`・`materials`・`loop design_tests`・`records requirements`） | `issue_docs` だけからパスと形を得る。`issues/` の直下の 1 階層を前提にした読み方を、Issue のディレクトリを 1 階層下りる読み方に変える。過去のコミットと工程の記録を読む側は、決定 3 の「履歴を読む経路」に従う |
| `ndf progress next`・`work` が共有する、次の工程を決める処理（既存。拡張） | 次の工程を始める前に、そのスプリントの作業場所の移行の計画を作り、すぐ移せるものがあれば `migrate` のコマンドを、承認待ちがあれば人への質問を返す（決定 3） |
| `issues_decide`（新設。純粋な判定） | Issue のディレクトリの一覧と各 Issue の開閉から、閉じた Issue の文書を決める。旧い形のパスから新しい形のパスへの移行の計画も作る。ファイルと GitHub に触れない |
| `issues_cmd`（新設。`ndf records issues check`・`migrate`） | 作業場所のファイル（追跡しているものと追跡していないもの）と GitHub の開閉を読み、`issues_decide` へ渡し、結果 JSON を返す。`migrate` はファイルを移し、移行が済んだ用語集の保存元（`pending_source`）を書き換える。工程の記録は書き換えない |
| `spec.finalize`（既存。拡張） | 文書を消した後、Issue のディレクトリが空になっていればそのディレクトリも消す |
| ワークフロー `issues-stale.yml`（新設） | 週 1 回と手動で `check` を打ち、見つかれば失敗にして知らせる |
| 手順書 28 本 | 文書のパスを新しい形で書く。`worktree` の手順に `check` と、結果ごとの扱い（決定 4）を足す |
| 設定 `.ndf/glossary.json` | 用語集の検査の対象パスを新しい形にする |

## 処理の流れ

```mermaid
sequenceDiagram
    participant 起動 as 起動元（CI・作業場所の用意）
    participant C as issues_cmd
    participant D as issue_docs
    participant H as GitHub
    participant J as issues_decide
    起動->>C: ndf records issues check
    C->>D: 旧い形のファイルと用語集の旧い形の参照を読む
    C->>D: issues/ の直下のディレクトリ名から番号を読む
    C->>H: 番号ごとの開閉を aliased_partial で読む
    H-->>C: 読めた番号の開閉と、読めなかった番号
    C->>J: ディレクトリと開閉
    J-->>C: 番号がすべて閉じたディレクトリ
    alt 1 つでも読めなかった
        C-->>起動: stopped（github）。旧い形・stale_docs・unreadable の行を並べる。残っていないとは言わない
    else 行が 1 つ以上ある
        C-->>起動: stopped（check_failed）。旧い形と stale_docs の行を並べる
    else 行が無い
        C-->>起動: ok
    end
```

図に描かない要素のうち、読み書きする側と手順書と設定は `issue_docs` の関数を呼ぶだけで、この流れに加わらない。`spec.finalize` の流れは決定 6 に、`migrate` の流れは決定 3 にある。

## 入出力のコントラクト

| コマンド | 入力 | 出力（結果 JSON） |
| --- | --- | --- |
| `ndf records issues check [--root <ディレクトリ>]...` | `--root` は調べる作業場所で、複数を渡せる（既定は `--cwd` のリポジトリのルート）。複数を渡すと、すべての作業場所の番号を重複なく集めて開閉を 1 回で照会し、`items` の各行に `root` を付ける。Git の ref は受けない。何も書き換えない | 下の表 |
| `ndf records issues migrate [--root <ディレクトリ>] [--dry-run] [--with-settings]` | 作業場所の旧い形のファイルと、用語集に残った旧い形の参照を新しい形へ移す。どのファイルを動かすかは決定 3 の「`migrate` が動かすもの」にある。`--with-settings` を付けたときだけ `.ndf/glossary.json` の対象パスも書き換える | 移したファイル（`category` が `moved`）と、移さずに残したファイル（`category` が `left`。理由は `reason`）の一覧。`--dry-run` は何も書かない。移すものも残すものも無ければ `ok` で `items` は空 |

ブランチの中身を調べるときは、そのブランチから作った worktree を `--root` に渡す（決定 7）。

`check` は、見つけたものをすべて `items` に並べ、種類を `category` で分ける。

| `category` | 当たるもの |
| --- | --- |
| `legacy_layout` | `issues/` の直下に残った旧い形のファイル（`issue-<番号の並び>-…`） |
| `legacy_reference` | 用語集の `pending_source` に残った旧い形のパス |
| `stale_docs` | 名前のすべての番号の Issue が閉じた、Issue のディレクトリ |
| `unreadable` | 開閉を読めなかった番号を持つ、Issue のディレクトリ |

`status` と `cause.kind` は、次の表を上から順に見て、最初に当たった行で決める。`cause.kind` には既存の停止理由（`contracts/causes/`）だけを使い、新しい停止理由は足さない。

| 状況 | `status` | `cause.kind`（既存） |
| --- | --- | --- |
| 開閉を問い合わせた番号のうち、1 つでも読めなかった | `stopped` | `github` |
| `items` が 1 行以上ある | `stopped` | `check_failed` |
| 開閉をすべて読めて、`items` が空 | `ok` | — |

- 旧い形のファイルは、開閉を判定しない。旧い形のファイルがあっても、新しい形のディレクトリの開閉の判定は続ける。`migrate` が `left` で残したファイルがある間も、閉じた Issue の文書を見つけられるようにするためである
- 開閉は、LIB1 の `aliased_partial` で読む。`nodes`（中で使う `aliased`）は途中で失敗すると読めた分も返さないので使わない。問い合わせ全体が失敗したときは、すべてのディレクトリが `unreadable` になる。一部の番号だけを読めなかったときは、読めた分の `stale_docs` と、読めなかった分の `unreadable` を一緒に返す

`stale_docs` の行は `{category, numbers, path, entries}` の形にする。`entries` には、ディレクトリの中のファイルを 1 つずつ `{path, tracked, glossary_terms}` で並べる。`tracked` はそのファイルを Git が追跡しているか、`glossary_terms` はそのファイルを `pending_source` に持つ用語集の語である。決定 5 は、この 2 つでファイルごとの消し方を決める。

結果 JSON の形は `contracts/schemas/io/records.result.schema.json` が決めている。`items` の要素は閉じていて、スキーマに載っていない欄を持つと標準の検証で拒まれる。この設計では、`items` の要素に `category`・`numbers`・`entries`・`reason`・`root` を足す。既存の `files`（文字列の配列）は、今の使い方のまま残す。ファイルごとのオブジェクトは、新しい欄 `entries` に置く。2 つのコマンドの引数は `records.args.schema.json` に足す。

`check` が見るのは、旧い形のファイルと用語集の参照を除くと、`issues/` の直下の Issue のディレクトリだけである。名前が `<番号>` か `<番号>-<番号>…`（`^[1-9][0-9]*(-[1-9][0-9]*)*$`）のディレクトリがこれに当たる。番号を持たない文書とそれ以外の名前のディレクトリは見ない。

開閉を問い合わせる番号は、対象のディレクトリ名に含まれる番号を重複なく集めたものである。問い合わせ先のリポジトリは、ほかの `ndf` のコマンドと同じく、作業場所の Git のリモートから既存の GitHub の読み出し（LIB1）が決めるリポジトリである。CI でも同じ解き方を使い、別の照会先を持たない。

`migrate` と `spec finalize` がファイルを動かす・消すときは、次の境界を守る。

- 動かす元と先、消す対象の各階層（`issues/`・Issue のディレクトリ・ファイル）を、リンクをたどらずに調べる。どれかがシンボリックリンクか、リポジトリの外を指していれば、何も書かずに `precondition` で止まる
- ファイルの所有者が実行している利用者と違えば、同じく止まる。要求仕様書の読み書きと同じ確かめ方（`requirements_docs` の `open_resolved`）を、Issue のディレクトリ全体へ広げる

## 決定の記録

### 決定 1: 1 つの Issue の文書を 1 か所で見つけられるよう、`issues/<番号の並び>/<種類>` に置く

- 質問: Issue ごとのディレクトリの名前と、中のファイルの名前をどうするか
- 選んだ案: ディレクトリ名は Issue の番号にする。まとめた設計は `4061-4062-4064` のように、昇順で `-` でつないだ番号の並びにする。中のファイルは、次の表の種類の名前にする。要求仕様書は Issue と 1 対 1 なので、番号が 1 つのディレクトリにだけ置く。まとめた設計・詳細設計・計画・ユニットのファイルは番号の並びのディレクトリに置く

| 種類 | ファイルの名前 |
| --- | --- |
| 要求仕様書 | `requirements.md` |
| 設計書 | `design.md` |
| 分けた設計書 | `design-<主題>.md` |
| 詳細設計書 | `design-detail.md` |
| 実装計画 | `plan.md` |
| ユニットのファイル | `plan.units.json` |

- 表に無い名前の旧い形のファイル（2026-12-06 の `main` の `issue-159-telemetry.md`・`issue-4879-design-detail-2.md`・`issue-5007-criterion10.md` など）は、番号の並びの後ろの名前をそのまま使い、`issues/<番号の並び>/<残りの名前>` へ移す（例: `issues/159/telemetry.md`）
- 名前に番号が 2 つ以上ある旧い要求仕様書（2026-12-06 の `main` の `issue-4061-4062-4064-requirements.md`）は、`migrate` が移さずに残し、`left` として返す。要求仕様書は番号が 1 つのディレクトリにだけ置くので、どの番号の要求かを決めずに機械で置くと、新しい読み手が見つけられない。残したファイルは、既存の手順（`requirements-design` の `references/in-progress-work.md` の「コピーの名前が複数の番号を持つ」の行）で Issue ごとに要求を確かめ、番号ごとの要求仕様書へ書き直して消す。書き直すまでは `check` が `legacy_layout` で知らせ続ける
- 理由: 番号の並びをディレクトリ名にすると、「名前に含む番号のどれで引いても見つかる」今の規則が、ディレクトリ名を見る 1 回の走査で成り立つ。要求仕様書は設計より先に書かれるので、保存先を設計の判断（まとめるか）に左右されない形にする。ファイルの名前から番号を外すので、`issue-<番号>-` を前提にした正規表現が要らなくなる。確定仕様化を終えた Issue は、ディレクトリごと消せば残りが無い。表に無い名前を後ろの名前のまま移すのは、名前の意味を推測して付け替えると、書いた人が付けた名前で探せなくなるからである
- 採らなかった案: 全文書を最小の番号のディレクトリに置く（ほかの番号からは全ディレクトリのファイル名を走査するまで見つからない）
- 採らなかった案: まとめた文書を番号ごとのディレクトリへ複製する（同じ事実が 2 か所に残り、片方だけ直される）
- 採らなかった案: `issues/<番号>/` と `issues/<番号の並び>/` の区別をやめ、要求仕様書もまとめたディレクトリに置く（要求の工程の時点ではまとめるかが決まっておらず、保存先が後から変わる）
- 代償: まとめた設計がある Issue の文書は 2 か所（`issues/<番号>/` と `issues/<番号の並び>/`）にまたがる。閉じた Issue の文書として扱うのは、ディレクトリ名のすべての番号が閉じているときだけである（決定 4）
- 根拠: Value 6「利用者のストレージとリポジトリの構造は常に整理された状態に保たれる」・Value 11「文書も正本が 1 か所にあり、写さずに指す」・Value 14「番号ではなく中身の分かる語で書かれる」（MVV バージョン 11）。Value 6 は、1 つの Issue の文書を 1 つのディレクトリにまとめ、一覧で片付け忘れが分かる形を選ぶ根拠である。Value 11 は、まとめた設計を番号ごとに複製する案を退ける根拠である。Value 14 は、ファイルの名前を番号でなく役割の語で付ける根拠である。PRD1・PRD2・PRD3 も同じ形を採っている

### 決定 2: 番号を持たない文書は `issues/` の直下に残す

- 質問: README・MVV・共通原則・実行計画のような、Issue の番号を持たない文書をどこへ置くか
- 選んだ案: 番号を持たない文書は、今の場所のまま置く。これに当たるのは `issues/README.md`・`issues/mvv-*.md`・`issues/ndf-common-principles.md`・`issues/execution-plan-<キー>.md` である。番号でない名前のディレクトリ（`ai-dev-guideline/`）も同じ扱いにする。番号の形のディレクトリだけが Issue の文書である
- 理由: これらは Issue の完了で消える文書ではなく、`.ndf/` の設定・指示書・手順書が今のパスで参照している。直下に残せば、直下のファイルが番号を持たない文書だけになり、受け入れ条件 1 を満たしたまま移す対象が増えない
- 採らなかった案: `issues/shared/` のようなディレクトリへ集める（参照している設定・指示書・手順書のパスをすべて変える割に、Issue ごとに分ける目的と関係が無い）
- 代償: 直下に番号を持たない文書が残る。実行計画は「コミットしない」運用なので追跡しないファイルとして残り続ける
- 根拠: Value 11「文書も正本が 1 か所にあり、写さずに指す」・Value 9「まだ要らない仕組みは先回りして作らず、後から足せる土台に留める」（MVV バージョン 11）。Value 11 は、設定・指示書・手順書が今のパスで指している正本を動かさず、指し先を保つ根拠である。Value 9 は、Issue ごとに分ける目的と関係の無い `issues/shared/` を作らない根拠である

### 決定 3: パスの形を `issue_docs` の 1 か所へ集め、旧い形は読まず、移行コマンドで最終形へ移す

- 質問: スプリントの途中にある利用者が工程を最初からやり直さずに続けるため、旧い形のパスを読み続けるか、移行の手順を用意するか
- 選んだ案: `issue_docs` が文書の種類ごとにパスを組み立てる関数と、パスから番号を読む関数を持つ。ユニットのファイル・組み直しの関門・収集・手順書の例などが持つ同じ形の正規表現と定数は消し、`issue_docs` を呼ぶ形にする。作業場所のファイルを読み書きする処理には、旧い形のパスを読む処理を足さない。`ndf records issues migrate` が `issue-<番号の並び>-<残りの名前>` のファイルを新しい形へ移し（決定 1）、用語集の保存元（`pending_source`）の旧いパスを書き換える。`.ndf/glossary.json` の対象パスは、`--with-settings` を付けたときだけ書き換える。AI は、worktree で打つ `migrate` にこれを付ける（下の「移し先との衝突・途中の失敗・参照の書き換え」）。`migrate` と履歴の読み方の約束は、次の 4 つの小見出しに書く

#### 履歴を読む経路

過去のコミットと工程の記録は、書き換えない履歴である。`migrate` はこれらを新しい形にできないので、読む側が旧い形のパスを新しい形のパスへ対応付ける。作業場所のファイルを読み書きする処理には、この対応付けを使わない。

- 対応付けは、`issue_docs` の 1 つの関数にする。旧い形のパスを受け、名前だけから新しい形のパスを返す。名前に番号が 2 つ以上ある要求仕様書のように行き先が決まらないパスには、行き先が無いと返す
- Git の履歴とツリーを読む処理は、番号ごとに新しい形と旧い形の両方のパスを候補にする。1 つのコミットからどの候補を採るかは `issue_docs` の 1 つの関数が決め、下の 4 つの処理はどれもこの関数を使う。そのため、同じコミットを `--ref` で読んだ結果と、リリースの記録が読む要求の本文は食い違わない
  - 新しい形だけがあれば、新しい形を採る。旧い形だけがあれば、旧い形を採る
  - 両方があれば、新しい形を採る。移行で衝突して旧い形を `left` で残したコミットに当たる。結果には、旧い形も残っていることを警告として載せる
- 当たるのは次の 4 つの処理である
  - `requirements_docs.lookup`: `--ref` で指定したコミットと、ブランチの起点のツリーを読む（`ndf records requirements show --ref` など）
  - `requirements_history.branch_deleted_reading`: ブランチで消えた要求仕様書を、削除の履歴から読む
  - `requirements_history.release_docs`: 本番に入れたコミットと、過去の PR の head から要求仕様書を読む
  - `design_results.scope_of`: 設計の PR のマージコミットから、設計書と詳細設計書を読む
- パスから番号を読んで確かめる `requirements_decide.parse_doc` は、新しい形と旧い形のどちらのパスも受ける。番号は `issue_docs` の関数で読み、どちらの形にも同じ検証を通す
- 要求仕様書の履歴は、パスでなく Issue の番号で候補をまとめる。これまでの `requirements_history` は、`requirements_path(1)` の親を全 Issue に共通のディレクトリとし、ファイル名（basename）をキーにしていた。この前提はやめる
- 履歴は `--no-renames` で読むので、移行のコミットは「旧い形の削除」と「新しい形の追加」に見える。旧い形を消したコミットの結果のツリーに、同じ番号の新しい形の文書があれば、配置の変更として扱い、文書の削除に数えない。新しい形の文書を同じコミットで足したか、前のコミットから置いてあったかは問わない。確定仕様化で消えた本文を探すときは、配置の変更を除いた最後の削除を採る
- Git の子プロセスを起動する回数は、今の上限を保つ。今の `_History._specs` は、削除のコミットとその親を 1 つの `git cat-file` のセッションでまとめて読み、候補のコミットが増えても子プロセスを増やさない。新しい形では Issue のディレクトリのサブツリーも読む必要があるが、これも同じセッションでツリーのオブジェクトとして読む。コミットごとに `git ls-tree` を起動しない
- 工程の記録のうち、要求の工程の出力（`requirements_docs` のパスと SHA-256 の組）と移送の進捗（`requirements_move` の事象）は、旧い形のパスのまま残す。読む側は、記録のパスを対応付けた新しい形のパスで照らす。例えば `requirements_stage._last_step` は、記録のパスと問い合わせのパスを、どちらも対応付けた後のパスで比べる。こうすると、移行の後に同じ worktree へ `move-requirements` を打ち直しても移送済みと判定され、結果は 1 回目と変わらない
- 移送（`move_requirements`）は、記録のパスを読み元と書き先にそのまま渡さない。記録のパスを対応付けた新しい形のパスを `move_target` と `move_one` に渡し、読んだ本文を記録の SHA-256 で確かめる。記録のパスと SHA-256 は照合の値としてそのまま残す。要求の工程を終えた直後に NDF を更新し、メインディレクトリの要求仕様書を移した後でも、初回の移送が通る
- テスト:
  - 旧い形の要求仕様書だけを持つコミットを `--ref` に渡すと、`ndf records requirements show` が本文を返す。`release_docs` と `scope_of` も、旧い形のコミットの SHA から当時の文書を読める
  - 移行の後に要求仕様書の本文を直し、確定仕様化で消した履歴から、`release_docs` が確定仕様化の直前の本文を返す。移行の前の本文は返さない
  - 同じ名前（`requirements.md`）の文書を 2 つの番号が持つコミットで、番号を取り違えない
  - 同じ番号の新しい形と旧い形を両方持つコミットで、`--ref`・ブランチの起点・リリースの記録の 3 つが同じ新しい形の本文を返す
  - 前のコミットから新しい形があり、後のコミットで旧い形だけを消した履歴を、確定仕様化の削除に数えない
  - 要求履歴の 1 回の照会で起動する Git の子プロセスの数が、候補のコミットの数によらず今の上限に収まる
  - 旧い形のパスで要求の工程の出力と移送の完了を記録した後に `migrate` を打つ。同じ worktree への `move-requirements` の打ち直しが、移送済みとして終わる
  - 旧い形のパスで要求の工程の出力だけを記録し、移送の前にメインディレクトリの要求仕様書を移す。その後の初回の `move-requirements` が、新しい形のパスから worktree の新しい形のパスへ移す

#### `migrate` が動かすもの

`migrate` は、1 つの作業場所にある旧い形のファイルを新しい形へ移す。人が見る場所は、ファイルを Git が追跡しているかで分かれる。追跡しているファイルの移行はコミットになり、既存の承認ゲートで人が差分を見る。追跡していないファイルの移行は承認ゲートを通らないので、移す前に人に聞く。

| ファイル | 打つ場所 | 人が見る場所 | 動かし方 |
| --- | --- | --- | --- |
| 追跡している旧い形のファイル | スプリントの worktree | 本番配布の承認ゲート。移行のコミットはスプリントの PR に載る | `git mv` で移し、インデックスだけをコミットする（`git commit` に `-a` もパスも付けない）。コミットに載るのは、コミット済みの版の場所の変更だけである。利用者が旧いファイルに加えた未コミットの変更は、新しいパスの未コミットの変更として作業ツリーに残り、移行のコミットにも PR にも載らない |
| 追跡していない旧い形のファイル | メインディレクトリと worktree | 移す前の人への質問（利用者のデータを移す操作で、C3 に当たる） | 人が承認した一覧のファイルだけを移す。NDF が作ったかどうかでは分けない |
| メインディレクトリの、追跡している旧い形のファイル | — | — | 動かさない。メインディレクトリで移しても未コミットの変更に留まり、どのコミットにも載らないためである。移行を載せた PR がマージされた後に `main` を取り込むと、新しい形になる |

追跡していない旧い形のファイルには、次のものが入る。どれも同じ規則で扱う。

- メインディレクトリにある、作業場所の用意を待つ要求仕様書
- worktree へ移送済みで、まだコミットしていない要求仕様書
- worktree にある、コミット前の設計書・詳細設計書・実装計画・ユニットのファイルの下書き

追跡していないファイルを移すかは C3 に当たるため、利用者が決める。人に聞く回数と、承認の扱いは次のとおりである。

- 人に聞くのは、1 つの作業場所につき 1 回である。一覧には、移し元・移し先・本文の SHA-256 を載せる
- 移す直前に、ファイルの SHA-256 が一覧と同じかを確かめる。違えば移さずに聞き直す
- 承認の回答と移した結果は、そのスプリントの工程の記録に追記する。記録の形は、決定 5 の「承認と実行の記録」と同じにする

移行を載せる PR は、NDF を更新した後に最初に作業場所を用意したスプリントの PR である。同じ時期に複数のスプリントが同じ移行をコミットしても、移した中身は同じなので、後からマージする側も衝突しない。

#### 移し先との衝突・途中の失敗・参照の書き換え

- `migrate` は、ファイルを 1 つずつ扱う。移し先に既にファイルがあれば、中身が同じでも動かさず、`left`（理由は衝突）で残す。ほかのファイルの移行は続ける。上書きはせず、移し元だけを消す処理も持たない
- `migrate` は、ファイルを動かす前に移行の記録を書く。記録は、移し元・移し先・本文の SHA-256 の組で、作業場所の追跡しない `.ndf/` のディレクトリに置く
- 用語集の `pending_source` の旧い形のパスは、この記録に組があり、移し先のファイルの SHA-256 が記録と同じときだけ書き換える。記録に無い参照と、記録と中身が違う参照は書き換えず、`legacy_reference` として報告に残す。旧いパスが無く新しいパスがあるだけでは、同じ文書だと決めない
- この判定は記録だけで決まるので、ファイルを移した後に書き換えで失敗した状態から打ち直しても、同じ文書だと確かめられた参照だけが直る
- 用語集の検査の対象パス（`.ndf/glossary.json`）は、worktree で打つ `migrate` が書き換え、移行と同じコミットに載せる。利用者の設定を書き換える操作（C7）は既存の承認ゲートで人が見るので、別の承認を足さない。このコミットを含む PR は C7 の操作を含むので、本番配布の承認を MVV の判定で省かない。`.ndf/glossary.json` を追跡していないリポジトリでは、追跡していない `.ndf/glossary.json` を書き換えるかは C7 に当たるため、利用者が決める。書き換える前に人に聞く

#### だれが、いつ `migrate` を打つか

NDF を更新した後の移行は、利用者に打たせない。工程を進める AI が、旧い形のものを見つけたその場で打つ。

- 見つける処理は、`ndf progress next` と `ndf progress work` が共有する、次の工程を決める処理（`progress/run.py` の `_compared_move` から `play_move` の手前）に置く。`/ndf:development-workflow #<課題>`・`restart`・`next`・`work` のどの経路で再開しても、次の工程を始める前にこの処理を通る
- 調べる作業場所は、スプリントの状態で決める。作業場所の用意より前はメインディレクトリ、後はそのスプリントの worktree である
- 判定には、`migrate` と同じ移行の計画の関数（`issues_decide`）を使う。`migrate --dry-run` を起動はしない。計画は、旧い形のファイルと参照を 1 つずつ次の 3 つに分ける

| 分類 | 当たるもの | 次の工程を決める処理が返すもの |
| --- | --- | --- |
| すぐ移せる | worktree の追跡しているファイル、承認済みの一覧にある追跡していないファイル、worktree の用語集にある、移行の記録で確かめられる参照 | 次の工程の代わりに `migrate` のコマンド。AI はそれを打ち、移行をコミットしてから続ける |
| 承認待ち | 承認済みの一覧に無い、追跡していないファイル | 人への質問と、移す一覧 |
| 移せない | 移し先の衝突、行き先が決まらないパス（名前に番号が 2 つ以上ある要求仕様書など）、記録の無い参照 | 理由を `warnings` に載せて、次の工程を返す |

- 「承認待ち」と「移せない」のうち、そのスプリントの Issue の番号を名前に持つファイルがあれば、次の工程はそのファイルを読めない。この場合は次の工程を返さずに止まり、ファイルと理由を示して人へ戻す
- 「すぐ移せる」ものは `migrate` を 1 回打てば無くなるので、同じ `migrate` を返し続けることはない。「移せない」ものだけが残るときは `migrate` を返さない

- 理由: 旧い形も読む仕組みを作業場所に足すと、新旧 2 つの形を以後も保つことになる。プロジェクト MVV は、普及のフェーズまで互換の仕組みを持たず、移行のコマンドで最終形へ移すと定めている。ただし過去のコミットと工程の記録は書き換えない履歴なので、読む側で旧い形を対応付ける。記録のほうを新しい形で書き直すと、どの記録をどの作業場所の移行と結ぶかを決める仕組みが要り、移送の完了の照合も新旧の両方を見ることになる。追跡しているファイルの移行を worktree のコミットにするのは、メインディレクトリで移しても PR に載らないためである。共通原則は、承認を既存の承認ゲートで取り、新しい承認の工程を作らないと定める。そのため、コミットに載る移行と設定の書き換えは本番配布の承認で人が見て、承認ゲートを通らない追跡していないファイルの移行だけを、移す前に人に聞く
- 採らなかった案: 作業場所でも旧い形のパスを読む処理を残す（形が 2 つ残り続け、`issue_docs` が 1 つの形の正本でなくなる）
- 採らなかった案: 過去のコミットも新しい形のパスだけで読む（版上げの前の SHA を `--ref` に渡しても要求と設計を読めず、止まった所から続けられない）
- 採らなかった案: 工程の記録を新しい形のパスで記録し直す（記録と作業場所の対応を決める仕組みが要り、移送の完了の照合が新旧で割れる）
- 採らなかった案: 追跡していないファイルのうち、工程の記録で NDF が作ったと確かめられたものだけを聞かずに移す（コミット前の設計書や計画の下書きは記録に無く、本文を直した要求仕様書も記録と合わないので、進行中のスプリントが自分の文書を読めなくなる）
- 採らなかった案: 移し先と中身が同じなら移し元を消す（移し先が追跡されていないと、移行のコミットに削除だけが載る）
- 採らなかった案: メインディレクトリで追跡しているファイルを移す（未コミットの変更に留まり、worktree には旧い形が残る）
- 採らなかった案: 更新の後に利用者が `migrate` を打つ（判断の要らない操作を利用者に求める）
- 代償: 比べた 3 製品は移行のツールを持たず、アーカイブへ移す（PRD2）か規約だけを決めている。移行のツールは自前で作る。旧い形のパスを新しい形へ対応付ける関数が、履歴を読むためだけに `issue_docs` に残る。手順は実装の PR の「移行の手順」に書く
- 作り方: 自前で作る
- 比べた候補: PRD1 / PRD2 / PRD3
- 根拠: Value 4「旧い設定の形を残す互換の仕組みを持たず、移行のコマンドできれいな最終形へ移す」・Value 3「版上げ・再起動・セッションの入れ替えをまたいでも、進行中の作業と人の回答は失われず、止まった所から続く」・Value 1「ワークフロー上の課題（再起動・告知・確認）で、利用者に操作を求めない」・Value 11「同じ規則・定数・処理は 1 か所にまとまり、ほかはそこを参照する」（MVV バージョン 11）。Value 4 は、作業場所で旧い形を読まず、移行のコマンドで移す根拠である。Value 3 は、過去のコミットと工程の記録を読む側で旧い形を対応付け、どの再開の経路からでも移行してから続ける根拠である。Value 1 は、移行を利用者でなく AI が打つ根拠である。Value 11 は、パスの形と新旧の対応付けを `issue_docs` の 1 か所に集める根拠である

### 決定 4: 閉じた Issue の文書は、読むだけの検査が見つけて知らせる

- 質問: 閉じた Issue の文書を見つける仕組みを、CI の検査・工程の検査・片付けの工程のどれに置くか。見つけたときに知らせるだけか、消すところまで行うか
- 選んだ案: 読むだけの `ndf records issues check` を 1 つ置き、2 か所から打つ。1 か所目は、週 1 回と手動で動くワークフロー `issues-stale.yml` である。見つかれば失敗にし、必須のチェックにはしない。2 か所目は工程「作業場所の用意」（`worktree` の手順）で、メインディレクトリと worktree の両方を 1 回で調べる。閉じた Issue の判定は「ディレクトリ名のすべての番号が GitHub で閉じている」とする。開いている Issue が 1 つでも含まれるディレクトリは当てない。開閉を読めなければ、`check` は読めなかったことを知らせて `stopped` を返す

`check` の `stopped` は、検査の結果であって工程の失敗ではない。作業場所の用意が止まるのは、そのスプリント自身の要求仕様書を移せなかったときだけである。ほかの結果では工程を続け、別の Issue の文書や GitHub の一時的な失敗のために、新しいスプリントを止めない。

作業場所の用意は、次の順に進める。旧い形と追跡の有無は手元のファイルだけで決まるので、GitHub への開閉の照会は移行を終えた後に 1 回だけ行う。

1. メインディレクトリで、決定 3 の移行の計画を作る（GitHub は読まない）。このスプリントの要求仕様書が旧い形なら、決定 3 のとおり人に聞いてから `migrate` で移す。移せない、または承認されないときは、要求仕様書を移送できないので工程を止め、ファイルと理由を示して人へ戻す。ほかの Issue の旧い形のファイルが残っても、工程は止めない
2. worktree を作り、要求仕様書を移送する
3. worktree で移行の計画を作り、すぐ移せるものがあれば `migrate` を 1 回打って、移行をコミットする
4. `check --root <メインディレクトリ> --root <worktree>` を 1 回打つ。2 つの作業場所の番号を重複なく集めて開閉を 1 回で照会し、結果を作業場所ごとの行に当てる
5. 4 の結果を、次の表で扱う

| 結果（`category`） | 作業場所の用意 | 扱う人 | 知らせる先 | 片付けを始める条件 |
| --- | --- | --- | --- | --- |
| `legacy_layout`・`legacy_reference`（`migrate` の後も残ったもの） | 続ける | 承認待ちのものは、AI が一覧を示して人に移すかを聞く。移せないものは知らせるだけにする | 工程の結果の `warnings` と、利用者への質問 | — |
| `stale_docs` | 続ける | AI が決定 5 の確かめをして片付ける | 工程の結果の `warnings`、PR の本文の「削除の提案」、利用者への質問（追跡していないファイルだけ） | 決定 5 の条件を満たすファイルだけ |
| `unreadable`（`cause.kind` が `github`） | 続ける | だれも片付けない | 工程の結果の `warnings` に、読めなかった番号を載せる | 読めなかった番号のディレクトリは片付けない。次の作業場所の用意か、週 1 回の CI で打ち直す |

- 理由: 追跡していない文書（メインディレクトリにだけある）は CI から見えない。一方、作業場所の用意は新しいスプリントの最初に必ず通るので、メインディレクトリの残骸を人の気づきに頼らず拾える。CI は、新しいスプリントが始まらない間に溜まるものを拾う。判定を読むだけにすれば、2 か所から同じ結果が得られ、打ち直しても結果が変わらない。必須のチェックにしないのは、無関係な Pull Request（リリースの版上げを含む）を、別の Issue が閉じたことで止めないためである。作業場所の用意を、閉じた Issue の文書・ほかの Issue の旧い形のファイル・GitHub の読み取りの失敗で止めないのも同じ理由である。別の Issue の文書の承認待ちや一時的な読み取りの失敗のために、依存の無い新しいスプリントを始められなくしない
- 採らなかった案: 必須の CI の検査にする（Issue が閉じるたびに無関係な Pull Request が落ちる）
- 採らなかった案: `check` の `stopped` を作業場所の用意の失敗として扱う（別の Issue の文書や GitHub の一時的な失敗で、新しいスプリントを始められない）
- 採らなかった案: 旧い形のファイルが 1 つでも残る間は作業場所の用意を止める（人が `left` を片付けるまで、どのスプリントも始められない）
- 採らなかった案: `check` が消すところまで行う（決定 5）
- 採らなかった案: Issue を閉じる操作の中で文書を消す（取りやめた Issue は閉じる場所が決まらず、確定仕様化の前に閉じると文書を失う）
- 代償: 週 1 回の CI が失敗しても、知らせが届くだけで消えはしない。スプリントが始まるまで文書が残りうる。Issue の開閉は既存の GitHub の読み出し（LIB1）を使い、判定の部分だけを新しく書く
- 作り方: 自前で作る
- 比べた候補: LIB1 / PRD2
- 根拠: Value 6「定期的に棚卸しが行われ、使わなくなったコード・設定・文書・Issue と、片付け漏れが見つかって整理される」・Value 3「同じ操作を打ち直しても、結果は 1 回打ったときと変わらない」・Value 5「並べられる作業は並べて進め」（MVV バージョン 11）。Value 6 は、週 1 回の CI と作業場所の用意の 2 か所で片付け漏れを人の気づきに頼らず見つける根拠である。Value 3 は、`check` を読むだけにして、どこから何度打っても同じ結果にする根拠である。Value 5 は、作業場所の用意をそのスプリント自身の要求仕様書が移せないときだけ止め、ほかの Issue の文書の扱いを待たずに進める根拠である

### 決定 5: 閉じた Issue の文書は、人が見てから消す（追跡しているものは承認ゲート、追跡していないものは削除の前）

- 質問: `check` が見つけた文書を、だれがどの手順で消すか
- 選んだ案: 閉じたことだけを理由に消さない。工程を進める AI が、`entries` の 1 ファイルずつに中身の行き先を確かめる。行き先とは、中身を移した確定仕様（`docs/specifications/`）か GitHub の Issue・Pull Request である。取りやめた Issue の文書も同じ条件で確かめ、取りやめたことを行き先の代わりにしない。確かめられないファイルは消さずに残し、報告に載せる。確かめられたファイルは、次の表のとおり消す

| ファイル | 人が見る場所 | 消し方 |
| --- | --- | --- |
| 追跡していて、用語集の参照が無い | 本番配布の承認ゲート | 作業場所の用意が作った worktree のコミットとして `git rm` で消し、PR の本文の「削除の提案」に、パスと行き先を載せる。削除は PR の差分に載り、人は既存の承認ゲートで見る。別の承認は足さない |
| 用語集の参照がある（追跡の有無を問わない） | 同上 | 用語の移し先の確定仕様を決められるときだけ、worktree で `ndf records spec finalize --spec <確定仕様>` を打ち、用語の付け替えと削除を 1 回で行う。行き先が GitHub の Issue・PR だけで確定仕様が無いときは、`--spec` に渡すものが無いので消さずに残し、報告に載せる。追跡していないファイルは worktree の `finalize` で消せないので、参照がある間は残す |
| 追跡していなくて、用語集の参照が無い | 削除の前の人への質問（戻せない削除で、C4 に当たる） | 下の「追跡していないファイルを消す手順」で消す |

追跡していないファイルを消す手順は次のとおりである。追跡していないファイルを消すかは C4 に当たるため、利用者が決める。

1. AI は、作業場所・パス・本文の SHA-256・行き先を 1 ファイル 1 行にした一覧を作り、人に消してよいかを聞く
2. 人が承認したら、承認した一覧をそのまま工程の記録に追記する
3. 消す直前に、ファイルごとに次を確かめる。ファイルが今も追跡されていないこと、本文の SHA-256 が一覧と同じこと、パスの各階層がシンボリックリンクでないこと（入出力のコントラクトの境界）。メインディレクトリで直接消すファイルも、同じように確かめる
4. 確かめた結果が一覧と違うファイルは消さず、もう一度人に聞く
5. 消した結果をファイルごとに工程の記録に追記する

承認と実行の記録は、そのスプリントの工程の記録に追記する事象にする。事象には、だれが承認したか（人）、どの経路で承認したか（利用者への質問）、対象（作業場所・パス・SHA-256）、実行の結果（消した・変わっていたので消さなかった）を持たせる。別のセッションで再開した AI は、この記録で承認済みか、実行済みかを確かめる。決定 3 の、追跡していないファイルを移す承認も同じ形で記録する。

- PR の本文（公開）に載せるのは、追跡しているファイルのパスと、公開されている行き先（このリポジトリの確定仕様のパスと、Issue・PR の URL）だけである。追跡していないファイルの名前と行き先は、利用者への質問と工程の結果（手元の報告）にだけ書く。追跡していないファイルはリポジトリで公開されておらず、名前や行き先に公開していない情報が含まれうるためである。追跡していないファイルの名前と行き先を PR の本文に載せるかは P4 に当たるため、利用者が決める。既定では載せない
- worktree での `git rm` は、メインディレクトリのファイルに触れない。メインディレクトリで追跡しているファイルにコミット前の変更があっても、そのまま残る。変更があるファイルは、PR の本文の「削除の提案」で「メインディレクトリに未コミットの変更がある」と知らせる
- 理由: Issue が閉じていても、確定仕様化が通らなかった Issue の設計の判断は、まだ確定仕様に移っていないことがある。そのため、閉じたことや取りやめたことでなく、中身の行き先をファイルごとに確かめる。共通原則は、承認を既存の承認ゲートで取り、新しい承認の工程を作らないと定める。追跡しているファイルの削除は PR の差分に載り、本番配布の承認で人が見るので、PR の本文の「削除の提案」で見落とさないようにしたうえで、別の承認は足さない。利用者が作った文書も、ここで人が提案として見る。追跡していないファイルの削除は承認ゲートを通らず、消すと戻せない（C4）ので、消す前に人に聞く。承認の後に同じパスの中身が変わることがあるので、承認した本文と消す本文が同じかを確かめる。用語集の語が文書を保存元にしていれば、確定仕様へ付け替える `finalize` を通さないと用語の出所が失われる
- 採らなかった案: `check --fix` で消す（用語集の付け替えと、追跡の有無による消し方の違いを `check` に入れることになり、読むだけの判定でなくなる）
- 採らなかった案: 閉じた Issue のディレクトリを丸ごと消す（確定仕様化が通らなかった Issue の判断が、確定仕様に移る前に消える）
- 採らなかった案: 追跡しているファイルの削除も、承認ゲートとは別に人に聞く（共通原則が禁じる、新しい承認の工程を足すことになる）
- 採らなかった案: 追跡していない文書を、行き先を確かめたことを条件に AI が消す（戻せない削除を人の承認なしに行う。C4）
- 採らなかった案: 承認をファイルの一覧だけで取る（承認の後に利用者が同じパスへ書き足した中身まで消える）
- 代償: 消す操作が手順書に従う AI の作業になり、コマンド 1 つでは終わらない。追跡していないファイルを片付けるたびに、人への質問が 1 回増える。人が消さないと決めた文書と、用語の移し先が決まらない文書は残り、次の `check` が知らせ続ける
- 根拠: Value 6「利用者が作ったものは棚卸しで整理を提案し、戻せない削除は人に確かめてから行う」・Value 15「だれが・どの経路で承認し、何を行ったかが記録に残る」・Value 17「インフラの実際の値（アカウント ID・資源の ID・端点）・実在のアカウントや profile の名前・社内の事情・他社の実データを、リポジトリ・Issue・PR・CI の記録に置かない」（MVV バージョン 11）。Value 6 は、追跡しているファイルの削除を PR の「削除の提案」として人に見せ、戻せない削除だけを消す前に人に確かめる根拠である。Value 15 は、承認と実行を工程の記録に残す根拠である。Value 17 は、追跡していないファイルの名前と行き先を公開の PR の本文に載せない根拠である

### 決定 6: 確定仕様化は、空になった Issue のディレクトリも消す

- 質問: 確定仕様化で文書を消したあと、空のディレクトリをどうするか
- 選んだ案: `spec.finalize` が文書を消したあと、親の Issue のディレクトリが空であれば、そのディレクトリも消す。追跡していないファイルが残っていれば消さない。消す前に、入出力のコントラクトの境界（リンクをたどらない・リポジトリの中の実ディレクトリか・所有者）を確かめる
- 理由: Git は空のディレクトリを追跡しないが、作業場所には残る。残ると `check` はそのディレクトリを閉じた Issue の文書の候補として見つける
- 採らなかった案: ディレクトリを消す処理を呼び手（手順書）に任せる（消し忘れが残り、検査が毎回それを拾う）
- 代償: 無し
- 根拠: Value 3「判断の要らない手順（待ち・集計・検査・記録・整形・起動の組み立て）は仕組みが進めるので、結果が実行ごとにばらつかない」・Value 6「NDF が作業で生んだもの（ブランチ・作業ディレクトリ・状態の記録・一時ファイル）は役目を終えると自動で片付き」（MVV バージョン 11）。Value 3 は、空のディレクトリの削除を手順書に任せず `finalize` に入れる根拠である。Value 6 は、NDF が作った空のディレクトリを確定仕様化の後に自動で片付ける根拠である

### 決定 7: 溜まった文書は、この変更の実装の中で片付ける

- 質問: 2026-12-06 の `main` に溜まった文書（閉じた 11 件、開いている Issue のうち実装済みのもの、メインディレクトリの追跡しない 5 つ）を、どの手順で片付けるか
- 選んだ案: 実装の最初のユニットで、次の順に片付ける。消すかどうかの判断は、どれも決定 5 の確かめ方に従う
  1. `origin/main` から作った実装の worktree で `migrate` を打ち、追跡している全文書を新しい形へ移す。`migrate` が移さずに残す `issue-4061-4062-4064-requirements.md` は、3 つの Issue がすべて閉じていれば 4 の片付けの候補に足す。開いた Issue を含めば、決定 1 の手順で Issue ごとの要求仕様書へ書き直す。移行は、このユニットのブランチにコミットする
  2. 同じ worktree を `--root` に渡して `check` を打つ。ここで調べるのは、`origin/main` の内容を移行した後のツリーである。`stale_docs` の行が、閉じた Issue の文書の候補になる
  3. 開いている Issue のうち、確定仕様化だけが残ったものを、次の 3 つをすべて確かめられた Issue に限って決める。1 つでも確かめられなければ作業中として扱い、消さない
     - Issue と PR の関連: GitHub の Issue と PR の関連（PR の本文の closing キーワードによる関連か、スプリントのブランチ名の番号）で、その Issue を指す PR が `main` にマージ済みであること
     - 取り込み先: マージ先が `main` であること。スプリントのブランチなど途中のブランチへのマージは数えない
     - 未完了の実装が無いこと: その Issue を指す開いた PR が無く、実装計画のユニットのファイルがあれば、すべてのユニットの PR がマージ済みであること
  4. 2 と 3 で決めた文書を、決定 5 のとおり片付ける。確定仕様化が残っている文書は、確定仕様へ移してから消す。片付けた文書ごとに、移したか消したか・理由・移し先の確定仕様のパスを、Pull Request の本文の一覧へ載せる
  5. メインディレクトリの追跡していない 5 つ（要求仕様書の「何が起きたか」の表）は、AI が行き先を確かめた一覧を作り、人の承認を得てから消す（決定 5）。承認されなかったものは、残す理由を作業の報告に書いて残す
- 理由: 配置を変えるのと同じ変更で片付けないと、新しい配置にも閉じた Issue の文書が最初から残る。`check` は新しい形のディレクトリだけを見るので、先に `migrate` を打つ。`check` は ref を受けないので、`origin/main` から作った worktree を `--root` に渡す。開いている Issue は、実装の PR が 1 本マージされただけでは完了と言えないので、関連・取り込み先・残りの実装の 3 つを確かめる
- 採らなかった案: 配置の変更と片付けを別の Pull Request にする（間に旧い形の文書を新しい形へ移してから消す無駄が出る）
- 採らなかった案: `migrate` の前に旧い形のまま片付ける（旧い形を判定するコードを別に書くことになる）
- 採らなかった案: `check` に Git の ref を受ける引数を足す（ref のツリーは移行の前の旧い形で、`check` は旧い形のファイルの開閉を判定しないので、候補を決められない）
- 代償: 1 本の Pull Request に、配置の変更と文書の削除が載る。追跡している文書の削除は履歴から戻せる。確かめきれない開いた Issue の文書は残り、次の `check` が知らせ続ける
- 根拠: Value 6「定期的に棚卸しが行われ、使わなくなったコード・設定・文書・Issue と、片付け漏れが見つかって整理される」（MVV バージョン 11）。配置の変更と同じ変更で、溜まった片付け漏れを整理する根拠である

## 影響と危険

- **働く範囲**: このリポジトリだけでなく、NDF を使う利用先のリポジトリでも働く。文書を `issues/` に置く工程はどの利用先でも同じ
- **プロジェクトごとに違うもの**: 用語集の検査の対象パスは設定 `.ndf/glossary.json` で受ける。`check` の対象は `issues/` の直下に固定する（手順書がその場所を決めている）
- **当たるモード**: `standard`・`legacy-refactor`・`light`（要求仕様書や受け入れ条件のファイルを `issues/` に置くモード）
- **壊れうる箇所と扱い**:
  - 書きかけの文書: 作業中のスプリントの worktree には旧い形の文書がある。工程を再開する AI が `check` で見つけ、その worktree で `migrate` を打つ（決定 3）
  - 同じファイルを触る別の変更: 同じ時期に別の Pull Request が `issues/issue-*` を足すと、移行の後にマージ先へ旧い形のファイルが戻る。`check` が旧い形のファイルを `legacy_layout` として知らせるので、気づかないまま残らない
  - 工程の記録（ステートマシン）: 要求の工程の出力と移送の進捗に記録した旧い形のパスは、書き換えない。読む側が新しい形へ対応付けて照らす（決定 3）。工程は開き直さない
  - 記録した過去のコミット: 版上げの前に記録した SHA のツリーは旧い形のままである。Git の履歴とツリーを読む 4 つの処理は、新旧の両方のパスを候補にする（決定 3）

### 代表のリポジトリでの振る舞い

| 代表のリポジトリ | 設定の要点 | 直した後に起きること | この種類で扱えなくなること |
| --- | --- | --- | --- |
| Web サービス | `issues/` に文書を置く既定の形 | 文書が Issue ごとのディレクトリに置かれる | 無し |
| モバイルアプリ | 同上 | 同上 | 無し |
| 業務文書だけ | 同上 | 同上 | 無し |

### このリポジトリだけの事情

| 値 | 置く所 | 持つ Issue |
| --- | --- | --- |
| 週 1 回のワークフロー `issues-stale.yml`（打つ曜日と時刻） | `.github/workflows/` | #5300 |
| 用語集の検査の対象パス | `.ndf/glossary.json` | #5300 |

## 用語

| 用語 | 意味 | 用語集への反映 |
| --- | --- | --- |
| Issue のディレクトリ | `issues/` の直下にある、名前が Issue の番号か番号の並びのディレクトリ。単独の Issue の文書、または複数の Issue が共有する設計・計画などを置く | 追加（`ndf-workflow`） |
| 閉じた Issue の文書 | Issue のディレクトリのうち、名前のすべての番号の Issue が GitHub で閉じているものの中の文書 | 追加（`ndf-workflow`） |

## テスト設計

| 受け入れ条件・不変条件 | どの振る舞いで縛るか | どう壊したら落ちるべきか |
| --- | --- | --- |
| 1（直下に `issue-<番号>-` が無い） | `migrate` の後、作業場所の `issues/` の直下に `issue-` で始まるファイルが無く、番号を持たない文書は直下に残る。旧い形のファイルが直下にあると `check` が `legacy_layout` の行を返す | `migrate` が 1 ファイル移し忘れる、`issue_docs` が旧い形を組み立てる、`check` が旧い形を見逃すと落ちる |
| 2（要求仕様書のパスと移送） | 要求仕様書が `issues/<番号>/requirements.md` に置かれ、`move-requirements` が worktree の同じパスへ移す。要求仕様書のパスは番号ごとに 1 つだけである。名前に番号が 2 つ以上あるディレクトリの中の文書は、要求仕様書に数えない | `requirements_path` が旧い形を返す、またはディレクトリを下りない読み方が残ると落ちる |
| 3（設計・詳細設計・計画・ユニットのファイルのパス） | 同じ Issue のディレクトリに置かれる。まとめた設計は番号の並びのディレクトリに置かれ、並びのどの番号で引いても見つかる。`123` が `1234` の番号に当たらない。レーンの起動候補（`plan idle` の `_design_numbers`）が、新しい形のディレクトリを持つコミットから設計済みの Issue を拾う。設計の対象範囲（`design_results.scope_of`）が、新しい形の詳細設計書の挙げたファイルを拾う | 並びの一部の数字で一致させる、最初の番号だけで引く、`issues/` の直下だけを読む、旧い名前の `-design.md` を切り落として詳細設計のパスを作ると落ちる |
| 4（確定仕様化） | 文書を消した後、空になった Issue のディレクトリも消える。追跡していないファイルが残っていれば消えない | ディレクトリを消し忘れる、または残ったファイルごと消すと落ちる |
| 5（用語集の検査） | 新しい形の要求仕様書の「用語」に未登録の語を書くと、未登録の語として当たる | 対象パスが旧い形のままだと、検査が文書を拾わず落ちる |
| 6〜9（溜まった文書の片付け） | マージ前のブランチで `git ls-tree --name-only` を打ち、閉じた 11 件の文書が無い。片付けた文書の一覧が Pull Request の本文にある | 実行して確かめる（コードのテストでは縛らない） |
| 10・11（見つけて知らせる） | 閉じた Issue のディレクトリが追跡している場合も、追跡していない場合も、`check` が番号とパスを返す。追跡しているファイルと追跡していないファイルが同じディレクトリにあるとき、`entries` がファイルごとに `tracked` を返す | 追跡していないファイルを見ない、番号を返さない、ディレクトリ単位で `tracked` を 1 つにまとめると落ちる |
| 12（開閉を読めない） | 開閉を 1 つでも読めないとき `cause.kind` が `github` で止まり、`ok` を返さない。一部の番号だけを読めなかったとき、読めた分の `stale_docs` と読めなかった分の `unreadable` を一緒に返す | 読めない番号を開いている Issue として扱って `ok` を返すと落ちる |
| `check` の結果の形 | 旧い形のファイルと閉じた Issue の文書が両方あると、両方の行を返す。返す `cause.kind` は既存の停止理由（`check_failed`・`github`）で、`category`・`numbers`・`entries` を持つ結果が `records.result.schema.json` の検証を通る。既存の `files` を使う結果も通り続ける | 旧い形があると開閉の判定を飛ばす、表に無い `cause.kind` を返す、スキーマに無い欄を返すと落ちる |
| 13（開いている Issue の文書は当たらない） | 番号の 1 つでも開いているディレクトリは、`check` が当てない | 「1 つでも閉じていれば当てる」に壊すと落ちる |
| 14（`issues/README.md`） | 実行して確かめる。旧い「1 つの issue につき 1 ファイル」の記述が無い | — |
| 15（退行しない） | 旧い形のパスを持つ既存のテストを新しい形に直した後、すべて通る | — |
| `migrate` の冪等 | 2 回打っても結果が変わらない。`--dry-run` は何も書かない | 2 回目に旧い形のファイルが無いのに移そうとして失敗すると落ちる |
| `migrate` の用語集 | 移した文書を `pending_source` に持つ語の保存元が、新しいパスへ書き換わる。ファイルを移した後に書き換えが失敗した状態から打ち直すと、移行の記録と SHA-256 で同じ文書だと確かめられた参照だけが直る。記録の無い参照と `left` のファイルを指す参照は書き換わらない | 書き換えない、別のパスへ書き換える、旧いパスが無く新しいパスがあるだけで書き換えると落ちる |
| `migrate` の衝突 | 移し先にファイルがあると、中身が同じでもそのファイルだけを `left` で残し、ほかは移す | 上書きする、移し元だけを消すと落ちる |
| `migrate` が動かす範囲 | worktree の追跡しているファイルは移してインデックスだけをコミットし、旧いファイルに加えた未コミットの変更はコミットに載らず新しいパスに残る。追跡していないファイル（移送済みの要求仕様書・設計書や計画の下書きを含む）は、承認した一覧にあり SHA-256 が一覧と同じときだけ移す。メインディレクトリの追跡しているファイルは動かさない | 未コミットの変更をコミットに載せる、承認なしに追跡していないファイルを移す、一覧と中身が違うファイルを移すと落ちる |
| `migrate` の残すファイル | 名前に番号が 2 つ以上ある要求仕様書を移さず `left` で返す。表に無い名前のファイルは後ろの名前のまま移る | 要求仕様書を番号の並びのディレクトリへ移す、表に無い名前を飛ばすと落ちる |
| 記録した旧い形のパス | 旧い形のパスで要求の工程の出力と移送の完了を記録した後に `migrate` を打つと、同じ worktree への `move-requirements` の打ち直しが移送済みとして終わる（決定 3） | 記録のパスを対応付けずに比べると落ちる |
| 再開の入口 | `ndf progress next` と `work` が、すぐ移せるものがあれば `migrate` を、承認待ちがあれば質問を返す。移せないものだけなら `warnings` を付けて次の工程を返す。スプリントの Issue のファイルが承認待ちか移せないときは止まる。作業場所の用意の前はメインディレクトリを、後は worktree を調べる | `work` が移行の判定を通らない、移せないものだけで `migrate` を返し続ける、スプリントの文書が移せないのに次の工程へ進むと落ちる |
| `check` の照会の回数 | `--root` を 2 つ渡すと、GitHub への開閉の照会は 1 回で、結果が作業場所ごとの行に当たる | 作業場所ごとに照会すると落ちる |
| 削除の承認と記録 | 承認した後に追跡していないファイルの中身が変わると消さずに聞き直す。承認と実行の結果が工程の記録に残り、別のセッションから読める。用語の移し先の確定仕様が無いファイルは消さない | 一覧だけで消す、記録を残さない、確定仕様が無いのに `finalize` を打つと落ちる |
| リンクの境界 | `issues/` か Issue のディレクトリがシンボリックリンクのとき、`migrate` と `spec finalize` が何も動かさずに `precondition` で止まる | リンクの先のファイルを動かす・消すと落ちる |
| 過去のコミットを読む | 決定 3 の「履歴を読む経路」のテストのとおり。`--ref`・リリースの記録・設計の対象範囲で旧い形のコミットを読め、移行をまたいだ履歴で確定仕様化の直前の本文を返し、Git の起動の回数が今の上限に収まる | 新しい形だけを読む、basename をキーにする、移行のコミットを削除に数える、コミットごとに `ls-tree` を起動すると落ちる |

## 設計の結果

| 課題 | 扱い | 統合先 | 触るファイル |
| --- | --- | --- | --- |
| #5300 | 実装する | — | `.github/workflows/issues-stale.yml`、`.ndf/glossary.json`、`docs/glossary/glossary.json`、`issues/README.md`、`plugins/ndf/contracts/data/review-criteria.json`、`plugins/ndf/contracts/schemas/io/loop.args.schema.json`、`plugins/ndf/contracts/schemas/io/records.args.schema.json`、`plugins/ndf/contracts/schemas/io/records.result.schema.json`、`plugins/ndf/contracts/worker/document-rebuild.md`、`plugins/ndf/contracts/worker/kinds.json`、`plugins/ndf/contracts/workflow/context.schema.json`、`plugins/ndf/contracts/workflow/review-units.schema.json`、`plugins/ndf/docs/contracts/commands.md`、`plugins/ndf/src/ndf/checks/README.md`、`plugins/ndf/src/ndf/core/design_results.py`、`plugins/ndf/src/ndf/core/issue_docs.py`、`plugins/ndf/src/ndf/core/plan/cli.py`、`plugins/ndf/src/ndf/core/plan/review_units_decide.py`、`plugins/ndf/src/ndf/core/plan/units_decide.py`、`plugins/ndf/src/ndf/core/plan/units_files.py`、`plugins/ndf/src/ndf/core/requirements_decide.py`、`plugins/ndf/src/ndf/core/requirements_docs.py`、`plugins/ndf/src/ndf/core/requirements_history.py`、`plugins/ndf/src/ndf/core/run_trailer_decide.py`、`plugins/ndf/src/ndf/domains/docrebuild/drive.py`、`plugins/ndf/src/ndf/domains/docrebuild/gate.py`、`plugins/ndf/src/ndf/domains/loop/design_tests.py`、`plugins/ndf/src/ndf/domains/materials/collect.py`、`plugins/ndf/src/ndf/domains/records/cli.py`、`plugins/ndf/src/ndf/domains/records/issues_cmd.py`、`plugins/ndf/src/ndf/domains/records/issues_decide.py`、`plugins/ndf/src/ndf/domains/records/requirements_cmd.py`、`plugins/ndf/src/ndf/domains/records/spec.py`、`plugins/ndf/src/ndf/progress/issue_values.py`、`plugins/ndf/src/ndf/progress/plan/idle.py`、`plugins/ndf/src/ndf/progress/requirements_stage.py`、`plugins/ndf/src/ndf/progress/run.py`、`plugins/ndf/src/ndf/progress/units_invoke.py`、`plugins/ndf/src/ndf/progress/units_read.py`、`plugins/ndf/src/ndf/progress/units_sync.py`、`scripts/check-plugin-refs.py`、`scripts/launch-document-rebuild.sh`、`scripts/legacy-branch-decl.json`、`scripts/measure/const-facts.py`、`scripts/ndf-next-parity/README.md`、`scripts/ndf-next-parity/parity/features.json`、`plugins/ndf/skills/design/references/decisions.md`、`plugins/ndf/skills/design/references/deliverables.md`、`plugins/ndf/skills/design/references/design-template.md`、`plugins/ndf/skills/design/references/design-writing.md`、`plugins/ndf/skills/design/references/detailed-design.md`、`plugins/ndf/skills/design/references/detail-template.md`、`plugins/ndf/skills/design/SKILL.md`、`plugins/ndf/skills/development-workflow/references/approval-request.md`、`plugins/ndf/skills/development-workflow/references/glossary.md`、`plugins/ndf/skills/development-workflow/references/stage-notes.md`、`plugins/ndf/skills/development-workflow/SKILL.md`、`plugins/ndf/skills/document-rebuild/SKILL.md`、`plugins/ndf/skills/fix/SKILL.md`、`plugins/ndf/skills/implementation-plan/references/plan-template.md`、`plugins/ndf/skills/implementation-plan/SKILL.md`、`plugins/ndf/skills/issue-plan-strategy/references/sprint-plan.md`、`plugins/ndf/skills/issue-plan-strategy/SKILL.md`、`plugins/ndf/skills/pr-review/SKILL.md`、`plugins/ndf/skills/pr/SKILL.md`、`plugins/ndf/skills/quality-gates/references/definition-of-done.md`、`plugins/ndf/skills/quality-gates/references/design-match.md`、`plugins/ndf/skills/requirements-design/references/document-roles.md`、`plugins/ndf/skills/requirements-design/references/glossary-format.md`、`plugins/ndf/skills/requirements-design/references/in-progress-work.md`、`plugins/ndf/skills/requirements-design/references/spec-template.md`、`plugins/ndf/skills/requirements-design/SKILL.md`、`plugins/ndf/skills/restart/SKILL.md`、`plugins/ndf/skills/worktree/SKILL.md`、`plugins/ndf/tests/adapters/test_git.py`、`plugins/ndf/tests/core/plan/test_inputs.py`、`plugins/ndf/tests/core/plan/test_inputs_check_rows.py`、`plugins/ndf/tests/core/plan/test_review_units.py`、`plugins/ndf/tests/core/plan/test_units_decide.py`、`plugins/ndf/tests/core/plan/test_units_files.py`、`plugins/ndf/tests/core/test_design_results.py`、`plugins/ndf/tests/core/test_issue_body.py`、`plugins/ndf/tests/core/test_issue_body_read_many.py`、`plugins/ndf/tests/core/test_issue_docs.py`、`plugins/ndf/tests/core/test_places.py`、`plugins/ndf/tests/core/test_requirements_docs.py`、`plugins/ndf/tests/core/test_requirements_history.py`、`plugins/ndf/tests/core/test_run_trailer.py`、`plugins/ndf/tests/domains/crossreview/test_crossreview_documents.py`、`plugins/ndf/tests/domains/docrebuild/test_docrebuild_checked.py`、`plugins/ndf/tests/domains/docrebuild/test_docrebuild_gate.py`、`plugins/ndf/tests/domains/docrebuild/test_docrebuild_run.py`、`plugins/ndf/tests/domains/docrebuild/test_docrebuild_select.py`、`plugins/ndf/tests/domains/hooks/fixtures/wait-corpus.json`、`plugins/ndf/tests/domains/loop/test_acceptance_release.py`、`plugins/ndf/tests/domains/loop/test_loop_acceptance.py`、`plugins/ndf/tests/domains/loop/test_loop_design_tests.py`、`plugins/ndf/tests/domains/materials/test_materials_cli.py`、`plugins/ndf/tests/domains/records/test_design_check.py`、`plugins/ndf/tests/domains/records/test_issues_cmd.py`、`plugins/ndf/tests/domains/records/test_issues_decide.py`、`plugins/ndf/tests/domains/records/test_mvv_gate.py`、`plugins/ndf/tests/domains/records/test_mvv_gate_bound.py`、`plugins/ndf/tests/domains/records/test_mvv_gate_table.py`、`plugins/ndf/tests/domains/records/test_requirements_cmd.py`、`plugins/ndf/tests/domains/release/test_acceptance_record.py`、`plugins/ndf/tests/progress/gate/test_gate_answer.py`、`plugins/ndf/tests/progress/gate/test_gate_design_record.py`、`plugins/ndf/tests/progress/gate/test_gate_reread_direct.py`、`plugins/ndf/tests/progress/test_command.py`、`plugins/ndf/tests/progress/test_design_record.py`、`plugins/ndf/tests/progress/test_invoke_issue_copies.py`、`plugins/ndf/tests/progress/test_invoke_refactor.py`、`plugins/ndf/tests/progress/test_plan_idle.py`、`plugins/ndf/tests/progress/test_requirements_stage.py`、`plugins/ndf/tests/progress/test_run.py`、`plugins/ndf/tests/progress/test_units_invoke.py`、`plugins/ndf/tests/progress/test_units_parallel.py`、`plugins/ndf/tests/progress/test_units_run.py`、`plugins/ndf/tests/progress/test_units_sync.py`、`plugins/ndf/tests/progress/test_units_unit_file.py`、`plugins/ndf/tests/support/sprint_fixture.py`、`scripts/tests/test_ci_heavy_skip.py` |

## 人へ残す判断

| 判断 | 当たるレッドライン | なぜ当たるか |
| --- | --- | --- |
| 追跡していないファイルを消す | C4 | Git の履歴に無く、消すと戻せない。承認ゲートを通らない（決定 5・7） |
| 追跡していない `.ndf/glossary.json` を書き換える | C7 | 利用者の設定で、コミットに載らないので承認ゲートを通らない（決定 3） |
| 追跡していないファイルを移す | C3 | 利用者のデータを移す。コミットに載らないので承認ゲートを通らない（決定 3） |
| 追跡していないファイルの名前と行き先を PR の本文に載せる | P4 | 公開のリポジトリへ、公開していない情報を置きうる（決定 5） |

## 未確認のまま残ること

| 項目 | 内容 |
| --- | --- |
| 開いている Issue のうち、実装がマージ済みで確定仕様化だけが残った件数 | 実装の最初の単位で `check` と `gh pr list` の突き合わせを行って分かる。要求仕様書も未確認と書いている |
| 移送の途中で止まった状態（退避先 `.ndf-move-…` が残る）を、更新した NDF の既存の手順で戻せるか | 実装でその状態を作り、決定 3 のテストで確かめる。戻せなければ、`migrate` が退避先を見つけて止まり、人へ戻す |
| 新しいワークフローが必須チェックの照合（`required-checks-check`）に当たるか | 実装でそのチェックを打って確かめ、当たれば除外へ書く |
| `ndf records spec finalize` の `--remove` へ新しい形のパスを渡したときの用語集の付け替え | 実装の `test_spec` で、新しい形のパスの語が確定仕様へ付け替わることを確かめる |

## 外部の調査

| 種類 | 調べるか | 理由 |
| --- | --- | --- |
| 標準・仕様 | 調べない | 作業中の文書のディレクトリの形に業界の標準・仕様は無い。決定の記録の形式（ADR）は文書を連番の 1 階層に並べる形で、Issue ごとの作業文書には当たらない |
| 主要な製品 | 調べる | 同じ「1 つの機能の文書をまとめて置く」問題を、仕様駆動の製品がどう解いているかを比べる |
| ライブラリとサービス | 調べる | Issue の開閉を読む既存の部品があるかを確かめる |

### 主要な製品

| # | 製品 | どう解いているか | 設計への反映 | 出典 |
| --- | --- | --- | --- | --- |
| PRD1 | GitHub Spec Kit | 機能ごとのディレクトリ `specs/<連番>-<名前>/` に `spec.md`・`plan.md`・`research.md`・`data-model.md`・`contracts/` など、役割の名前のファイルを置く | ディレクトリ 1 つに 1 つの機能の文書を置き、ファイルの名前は役割で付ける（決定 1） | https://raw.githubusercontent.com/github/spec-kit/main/spec-driven.md （2026-12-06） |
| PRD2 | OpenSpec | 変更ごとのディレクトリ `openspec/changes/<名前>/` に `specs/`・`design.md`・`tasks.md` を置く。終わった変更は `openspec/changes/archive/<日付>-<名前>/` へ移す | 変更ごとのディレクトリにまとめる点は取り入れる。完了後はアーカイブへ移さない。履歴は Git に残るので、アーカイブを作ると移す先が二重になる。確定仕様へ移して消す（決定 1・3・4） | https://raw.githubusercontent.com/Fission-AI/OpenSpec/main/README.md （2026-12-06） |
| PRD3 | Kiro の仕様（Specs） | 仕様ごとのディレクトリ `.kiro/specs/<名前>/` に `requirements.md`（不具合は `bugfix.md`）・`design.md`・`tasks.md` の 3 ファイルを置く | ファイルの名前に `requirements.md`・`design.md` の役割の語を使う（決定 1） | https://kiro.dev/docs/specs/ （2026-12-06） |

### ライブラリとサービス

| # | 候補 | バージョン | ライセンス | 最後のリリースの日付 | 終了のアナウンス | 要件を満たすか | 出典 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| LIB1 | このリポジトリの GitHub の読み出し（`ndf.adapters.github.GitHub` の `nodes`。閉じる Issue を読む `cleanup_stage.closing_issues` と、Issue の状態を読む `issues_gh.issue_state` が使っている） | このリポジトリと同じ | このリポジトリと同じ | このリポジトリと同じ | 無し | 満たす。番号の一覧を 1 回の問い合わせで読み、読めなければ `GitHubError` を返す | `plugins/ndf/src/ndf/domains/records/cleanup_stage.py`・`plugins/ndf/src/ndf/domains/backlog/issues_gh.py`（2026-12-06） |

### 確かめられなかったこと

| 対象 | 試した手段 | 結果と理由 |
| --- | --- | --- |
| Kiro の仕様のディレクトリの正確なパス（`.kiro/specs/<名前>/`） | `curl https://kiro.dev/docs/specs/` を取得し、`.kiro/specs/foo` の出現と 3 ファイルの名前を確認した | パスの形は例の `foo` からの読み取りで、公式の説明文では確認していない |
| OpenSpec と Spec Kit が終わった文書を削除する手順 | 各 README を取得して `archive` を検索した | OpenSpec にはアーカイブの手順がある。Spec Kit には見つからなかった。無いとは断定しない |

調べた量: 候補 4 件・取得の試み 5 回。
