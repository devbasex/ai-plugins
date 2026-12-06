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
- 作業場所では旧い形のパスを読まない。移行は、工程を進める AI が旧い形のファイルを見つけたときに `ndf records issues migrate` で 1 回行う。記録した過去のコミットを読むときだけ、旧い形のパスも読む（決定 3）

## 構成要素

| 要素 | 責務 |
| --- | --- |
| `issue_docs`（既存。拡張） | パスの形の唯一の定義。文書の種類ごとにパスを組み立てる関数と、パスから Issue の番号を読む関数を持つ。ほかのモジュールが持つ同じ形の正規表現と定数は消す |
| 文書を読み書きする側（`requirements_docs`・`requirements_history`・`design_results`・`plan idle`・`units_files`・`units_read`・`docrebuild`・`materials`・`loop design_tests`・`records requirements`） | `issue_docs` だけからパスと形を得る。`issues/` の直下の 1 階層を前提にした読み方を、Issue のディレクトリを 1 階層下りる読み方に変える。記録が指す過去のコミットを読む側は、決定 3 の「過去のコミットを読む経路」に従う |
| `issues_decide`（新設。純粋な判定） | Issue のディレクトリの一覧と各 Issue の開閉から、閉じた Issue の文書を決める。旧い形のパスから新しい形のパスへの移行の計画も作る。ファイルと GitHub に触れない |
| `issues_cmd`（新設。`ndf records issues check`・`migrate`） | 作業場所のファイル（追跡しているものと追跡していないもの）と GitHub の開閉を読み、`issues_decide` へ渡し、結果 JSON を返す。`migrate` はファイルを移し、用語集の保存元（`pending_source`）を書き換え、要求の工程の出力に記録した旧い形のパスを記録し直す |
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
    C->>D: issues/ の直下に旧い形のファイルがあるかを読む
    alt 旧い形のファイルがある
        C-->>起動: stopped（check_failed・legacy_layout の一覧）。GitHub は読まない
    else 無い
        C->>D: issues/ の直下のディレクトリ名から番号を読む
        C->>H: 番号ごとの開閉を 1 回の問い合わせで読む
        alt 1 つでも読めない
            C-->>起動: stopped（github）。残っていないとは言わない
        else すべて読めた
            C->>J: ディレクトリと開閉
            J-->>C: 番号がすべて閉じたディレクトリ
            C-->>起動: 残っていれば stopped（check_failed・stale_docs の一覧）。無ければ ok
        end
    end
```

図に描かない要素のうち、読み書きする側と手順書と設定は `issue_docs` の関数を呼ぶだけで、この流れに加わらない。`spec.finalize` の流れは決定 6 に、`migrate` の流れは決定 3 にある。

## 入出力のコントラクト

| コマンド | 入力 | 出力（結果 JSON） |
| --- | --- | --- |
| `ndf records issues check [--root <ディレクトリ>]` | `--root` は調べる作業場所（既定は `--cwd` のリポジトリのルート）。何も書き換えない | 下の表 |
| `ndf records issues migrate [--root <ディレクトリ>] [--dry-run] [--with-settings]` | 旧い形のファイルを新しい形へ移す。`--with-settings` を付けたときだけ `.ndf/glossary.json` の対象パスも書き換える | 移したファイルの一覧（`items`）と、移さずに残したファイルの一覧（`category` が `left`。理由を添える）。`--dry-run` は何も書かない。旧い形のファイルも未更新の参照も無ければ `ok` で `items` は空 |

`check` は、作業場所のパスを `--root` で受ける。Git の ref は受けない。ブランチの中身を調べるときは、そのブランチから作った worktree を `--root` に渡す（決定 7）。

`check` の結果 JSON は、既存の停止理由（`contracts/causes/`）だけを使う。新しい停止理由は足さない。見つけたものの種類は、`items` の各行の `category` で見分ける。

| 状況 | `status` | `cause.kind`（既存） | `items` |
| --- | --- | --- | --- |
| 閉じた Issue の文書も旧い形のファイルも無い | `ok` | — | 空 |
| `issues/` の直下に旧い形のファイル（`issue-<番号の並び>-…`）がある | `stopped` | `check_failed` | 旧い形のファイル 1 つに 1 行。`category` は `legacy_layout` |
| 開閉を 1 つでも読めない | `stopped` | `github` | 読めた分で閉じていると決まったディレクトリ（`category` は `stale_docs`）と、読めなかった番号を持つディレクトリ（`category` は `unreadable`） |
| 閉じた Issue の文書が残っている | `stopped` | `check_failed` | 閉じた Issue のディレクトリ 1 つに 1 行。`category` は `stale_docs` |

判定は表の上から順に行い、最初に当たった行を返す。旧い形のファイルは手元のファイルだけで決まるので、GitHub を読む前に返す。旧い形のファイルが残っている間は、新しい形のディレクトリだけを見ても閉じた Issue の文書を決めきれないので、`stale_docs` は返さない。`migrate` の後に打ち直すと、次の行へ進む。

`stale_docs` の行は `{numbers, path, files}` の形で、`files` に中のファイルを 1 つずつ `{path, tracked, generated, glossary_terms}` で並べる。

| 欄 | 意味 | 使う所 |
| --- | --- | --- |
| `tracked` | そのファイルを Git が追跡しているか | 決定 5 の消し方を、ファイルごとに分ける |
| `generated` | ファイルの名前が、NDF の工程が書く種類（決定 1 の表）か | 決定 5 で、自動で片付けるのを NDF が作ったものに限る |
| `glossary_terms` | そのファイルを `pending_source` に持つ用語集の語 | 決定 5 で、`git rm` の代わりに `spec finalize` を使う |

`check` が見るのは、旧い形のファイルを除くと、`issues/` の直下の Issue のディレクトリだけである。名前が `<番号>` か `<番号>-<番号>…`（`^[1-9][0-9]*(-[1-9][0-9]*)*$`）のディレクトリがこれに当たる。番号を持たない文書とそれ以外の名前のディレクトリは見ない。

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

- 表に無い名前の旧い形のファイル（2026-12-06 の `main` の `issue-159-telemetry.md`・`issue-4879-design-detail-2.md`・`issue-5007-criterion10.md` など）は、番号の並びの後ろの名前をそのまま使い、`issues/<番号の並び>/<残りの名前>` へ移す（例: `issues/159/telemetry.md`）。名前で種類を決められないので、決定 5 では NDF が作ったものとして扱わない（`generated` が偽）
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
- 選んだ案: `issue_docs` が文書の種類ごとにパスを組み立てる関数と、パスから番号を読む関数を持つ。ユニットのファイル・組み直しの関門・収集・手順書の例などが持つ同じ形の正規表現と定数は消し、`issue_docs` を呼ぶ形にする。作業場所のファイルを読み書きする処理には、旧い形のパスを読む処理を足さない。`ndf records issues migrate` が `issue-<番号の並び>-<残りの名前>` のファイルを新しい形へ移し（決定 1）、用語集の保存元（`pending_source`）の旧いパスを書き換える。`.ndf/glossary.json` の対象パスは、`--with-settings` を付けたときだけ書き換える。`migrate` の細かい約束は、次の 4 つの小見出しに書く

#### 過去のコミットを読む経路

作業場所の書き込み先を移すことと、記録が指す過去のコミットから当時の文書を読むことは分けて扱う。過去のコミットは書き換えられないので、`migrate` では新しい形にできない。

- 対象は、記録に残した SHA のツリーを読む 2 つの処理である。`requirements_history.release_docs` は、本番に入れたコミットと過去の PR の head から要求仕様書を読む。`design_results.scope_of` は、設計の PR のマージコミットから設計書と詳細設計書を読む
- この 2 つは、まず新しい形のパスを読み、そのコミットに無ければ旧い形のパスを読む。旧い形のパスを組み立てる関数は `issue_docs` に置き、Git のツリーを読む処理からだけ呼ぶ。作業場所のファイルには使わない
- `requirements_history` は、全 Issue に共通の 1 つのディレクトリ（`requirements_path(1)` の親）とファイル名（basename）をキーにする前提をやめる。`issues/` からの Issue ごとの相対パス（`<番号>/requirements.md`、旧い形なら `issue-<番号>-requirements.md`）をキーにする。削除の直前のツリーは、複数の番号の分を 1 回の `git ls-tree -r` でまとめて読む
- テスト: 旧い形の要求仕様書だけを持つコミットの SHA を記録に置き、版上げの後の `release_docs` と `scope_of` が当時の文書を読めること。同じ名前（`requirements.md`）の文書を 2 つの番号が持つコミットで、番号を取り違えないこと

#### 移し先との衝突と、途中で失敗したとき

- `migrate` は、ファイルを 1 つも動かす前に、すべての移し先を調べる。移し先に別の中身のファイルが既にあれば、何も書かずに `check_failed` で止まり、衝突したパスの組を返す。上書きはしない。移し先と移し元の中身が同じなら、移し元を消すだけにする
- `--with-settings` のときは、`.ndf/glossary.json` の書き換えの可否も同じ時点で調べる
- 用語集の `pending_source` と要求の工程の出力の書き換えは、移し元のファイルの有無から決めない。旧い形のパスから新しい形のパスへの対応は名前だけで決まるので、旧い形のパスを持つ参照を見つければ書き換える。ファイルを移した後に書き換えで失敗しても、打ち直せば残った参照だけが直る

#### 要求の工程の出力に記録した旧い形のパス

要求の工程を終えたスプリントの記録には、出力 `requirements_docs` に旧い形のパスとその SHA-256 が残っている。`migrate` は、要求の工程を開き直さずに、出力だけを新しい形のパスで記録し直す。使うのは、既存の `ndf progress finish`（要求の工程が完了済みなら出力の記録だけを書く `requirements_stage.finish_requirements`）と同じ経路である。

- 移すのはファイルの場所だけで中身は変わらないので、SHA-256 は同じ値のまま記録する。要求仕様書の本文は書き直さない
- 要求の工程を開き直さないので、後続の工程（設計・実装など）の記録はそのまま残る。既存の移送の記録（`requirements_move` の事象）は追記だけの記録なので、書き換えない
- `ndf progress retry` は使わない。`retry` は工程をやり直すための操作で、移行には不要な工程まで打ち直しになる

| 移行の時点 | 要求仕様書の場所 | `migrate` を打つ場所 | 記録し直すもの |
| --- | --- | --- | --- |
| 作業場所の用意の前（移送の前） | メインディレクトリ | メインディレクトリ | 要求の工程の出力 |
| 作業場所の用意の後（移送の後） | スプリントの worktree | その worktree | 要求の工程の出力 |
| 移送の途中で止まった | 退避先（`.ndf-move-…`）か移送元 | 先に既存の手順で移送を戻すか終える。その後で上の 2 行のどちらか | 上の 2 行と同じ |

- テスト: 移送の前と後の 2 つの状態をそれぞれ作り、`migrate` の後に要求の工程が完了のまま、出力のパスだけが新しい形になり、SHA-256 と後続の工程の記録が変わらないこと。移送の途中の状態は、移送を戻した後に同じ結果になること

#### だれが `migrate` を打つか

NDF を更新した後の移行は、利用者に打たせない。工程を進める AI が、旧い形のファイルを見つけたその場で打つ。

- 工程「作業場所の用意」と再開（`restart`）の手順で、AI が `check` を打つ。`legacy_layout` が返れば、AI が `migrate`（`--with-settings` なし）を打ち、要求の工程の出力も記録し直してから、工程を続ける（決定 4）
- `migrate` は文書の中身を変えず、場所だけを移す。追跡しているファイルの移動はコミットとして PR に載り、本番配布の承認で人が見るので、打つ前に別の承認は求めない
- 追跡していないファイルのうち、名前が NDF の工程が書く種類（決定 1 の表）でないものは、利用者のデータを移す操作（C3）に当たるので `migrate` は移さず、`left` として返す。AI は残したファイルを示して人に移すかを聞く
- `.ndf/glossary.json` の書き換え（`--with-settings`）は共通原則 C7 の操作である。AI は書き換えの差分を用意して利用者に示し、承認を得てから打つ。それまで、用語集の検査は新しい形の文書を拾わない。止まるのは用語集の検査だけで、工程は止めない
- `migrate` が衝突で止まったときは、どちらの中身を残すかを AI が決めず、衝突したパスの組を示して人へ戻す

- 理由: 旧い形も読む仕組みを作業場所に足すと、新旧 2 つの形を以後も保つことになる。プロジェクト MVV は普及のフェーズまで互換の仕組みを持たず、移行のコマンドで最終形へ移すと定めている。ただし過去のコミットは移行で書き換えられないので、記録した SHA を読む 2 つの処理だけは旧い形も読む。移行はファイルの移動と参照の書き換えなので、1 回の実行で終わり、打ち直しても結果が変わらない。設定の書き換えは共通原則 C7 の操作なので、利用者が承認したときだけに限る
- 採らなかった案: 作業場所でも旧い形のパスを読む処理を残す（形が 2 つ残り続け、`issue_docs` が 1 つの形の正本でなくなる）
- 採らなかった案: 過去のコミットも新しい形のパスだけで読む（版上げの前に記録した SHA から要求と設計を読めなくなり、止まった所から続けられない）
- 採らなかった案: `migrate` が設定も黙って書き換える（C7）
- 採らなかった案: 要求の工程の出力を `ndf progress retry` で直す（工程の開き直しになり、後続の工程まで打ち直す）
- 採らなかった案: 更新の後に利用者が `migrate` を打つ（判断の要らない操作を利用者に求める）
- 代償: 比べた 3 製品は移行のツールを持たず、アーカイブへ移す（PRD2）か規約だけを決めている。移行のツールは自前で作る。旧い形のパスを組み立てる関数が、過去のコミットを読むためだけに `issue_docs` に残る。手順は実装の PR の「移行の手順」に書く
- 作り方: 自前で作る
- 比べた候補: PRD1 / PRD2 / PRD3
- 根拠: Value 4「旧い設定の形を残す互換の仕組みを持たず、移行のコマンドできれいな最終形へ移す」・Value 3「版上げ・再起動・セッションの入れ替えをまたいでも、進行中の作業と人の回答は失われず、止まった所から続く」・Value 1「ワークフロー上の課題（再起動・告知・確認）で、利用者に操作を求めない」・Value 11「同じ規則・定数・処理は 1 か所にまとまり、ほかはそこを参照する」（MVV バージョン 11）。Value 4 は、作業場所で旧い形を読まず移行のコマンドで移す根拠である。Value 3 は、過去のコミットを旧い形でも読む経路と、要求の工程を開き直さずに出力だけを記録し直す経路の根拠である。Value 1 は、移行を利用者でなく AI が打つ根拠である。Value 11 は、パスの形を `issue_docs` の 1 か所に集める根拠である

### 決定 4: 閉じた Issue の文書は、読むだけの検査が見つけて知らせる

- 質問: 閉じた Issue の文書を見つける仕組みを、CI の検査・工程の検査・片付けの工程のどれに置くか。見つけたときに知らせるだけか、消すところまで行うか
- 選んだ案: 読むだけの `ndf records issues check` を 1 つ置き、2 か所から打つ。1 か所目は、週 1 回と手動で動くワークフロー `issues-stale.yml` である。見つかれば失敗にし、必須のチェックにはしない。2 か所目は工程「作業場所の用意」（`worktree` の手順）で、メインディレクトリに対して打つ。閉じた Issue の判定は「ディレクトリ名のすべての番号が GitHub で閉じている」とする。開いている Issue が 1 つでも含まれるディレクトリは当てない。開閉を読めなければ、`check` は読めなかったことを知らせて `stopped` を返す

`check` の `stopped` は、検査の結果であって工程の失敗ではない。作業場所の用意は、結果ごとに次のように扱う。どの結果でも、片付けの対象と無関係なスプリントの作業場所は作れる。

| 結果（`items` の `category`） | 作業場所の用意 | 扱う人 | 知らせる先 | 片付けを始める条件 |
| --- | --- | --- | --- | --- |
| `legacy_layout` | `migrate` が終わるまで進めない。`migrate` が通れば続ける。衝突で止まれば工程も止まる | 工程を進める AI が `migrate` を打つ（決定 3）。衝突は人へ戻す | 工程の結果の `warnings`。衝突のときは工程の停止として conductor へ | `migrate` の後に打ち直した `check` の結果で決める |
| `stale_docs`（`cause.kind` は `check_failed`） | 続ける | 工程を進める AI が決定 5 の片付けをする | 作る PR の本文の一覧と、工程の結果の `warnings` | ファイルごとに決定 5 の条件を満たすときだけ |
| 開閉を読めない（`cause.kind` は `github`） | 続ける | だれも片付けない | 工程の結果の `warnings` に、読めなかった番号を載せる | 始めない。`stale_docs` の行が一緒に返っても、読めなかった分があるときは片付けない。次の作業場所の用意か週 1 回の CI で打ち直す |

- 理由: 追跡していない文書（メインディレクトリにだけある）は CI から見えない。一方、作業場所の用意は新しいスプリントの最初に必ず通るので、メインディレクトリの残骸を人の気づきに頼らず拾える。CI は、新しいスプリントが始まらない間に溜まるものを拾う。判定を読むだけにすれば、2 か所から同じ結果が得られ、打ち直しても結果が変わらない。必須のチェックにしないのは、無関係な Pull Request（リリースの版上げを含む）を、別の Issue が閉じたことで止めないためである。作業場所の用意を `stale_docs` と GitHub の読み取りの失敗で止めないのも同じ理由で、別の Issue の文書や一時的な読み取りの失敗のために新しいスプリントを始められなくしない
- 採らなかった案: 必須の CI の検査にする（Issue が閉じるたびに無関係な Pull Request が落ちる）
- 採らなかった案: `check` の `stopped` を作業場所の用意の失敗として扱う（別の Issue の文書や GitHub の一時的な失敗で、新しいスプリントを始められない）
- 採らなかった案: `check` が消すところまで行う（決定 5）
- 採らなかった案: Issue を閉じる操作の中で文書を消す（取りやめた Issue は閉じる場所が決まらず、確定仕様化の前に閉じると文書を失う）
- 代償: 週 1 回の CI が失敗しても、知らせが届くだけで消えはしない。スプリントが始まるまで文書が残りうる。Issue の開閉は既存の GitHub の読み出し（LIB1）を使い、判定の部分だけを新しく書く
- 作り方: 自前で作る
- 比べた候補: LIB1 / PRD2
- 根拠: Value 6「定期的に棚卸しが行われ、使わなくなったコード・設定・文書・Issue と、片付け漏れが見つかって整理される」・Value 3「同じ操作を打ち直しても、結果は 1 回打ったときと変わらない」（MVV バージョン 11）。Value 6 は、週 1 回の CI と作業場所の用意の 2 か所で片付け漏れを人の気づきに頼らず見つける根拠である。Value 3 は、`check` を読むだけにして、どこから何度打っても同じ結果にする根拠である

### 決定 5: 閉じた Issue の文書の片付けは、既存の手順に任せる

- 質問: `check` が見つけた文書を、だれがどの手順で消すか
- 選んだ案: 閉じたことだけを理由に消さない。工程を進める AI が、`check` の `files` の 1 ファイルずつに次の 2 つを確かめる。確かめられないファイルは消さず、作る PR の本文と工程の結果に「残したファイルと理由」として載せる
  - 中身の行き先: 中身が確定仕様（`docs/specifications/`）か GitHub の Issue・Pull Request に移っているか、取りやめた Issue の文書で残さなくてよいか（要求仕様書の前提 2）。確かめた行き先のパスか URL を、ファイルごとに PR の本文へ載せる
  - 作った者: `generated` が真（NDF の工程が書く種類の名前）か

確かめた結果ごとの消し方は次のとおりである。

| ファイル | 消し方 |
| --- | --- |
| 追跡していて、`generated` が真 | 作業場所の用意が作る worktree の最初のコミットとして `git rm` で消す。その文書を `pending_source` に持つ用語集の語があれば、`git rm` の代わりに `ndf records spec finalize` で消す |
| 追跡していて、`generated` が偽（利用者が作った名前） | 自動では消さない。PR の本文の「削除の提案」の一覧に載せ、人が承認したら消す |
| 追跡していない | 自動では消さない。AI が行き先を確かめた一覧を示し、人が承認してから消す。承認は、既存の承認ゲートを通らないローカルの削除なので、削除の前に人へ戻して取る |

- worktree での `git rm` は、メインディレクトリのファイルに触れない。メインディレクトリに追跡しているファイルのコミット前の変更があっても、そのまま残る。変更があるファイルは消した一覧に載せる前に、PR の本文で「メインディレクトリに未コミットの変更がある」と知らせる
- 理由: Issue が閉じていても、確定仕様化が通らなかった Issue の設計の判断は、まだ確定仕様に移っていないことがある。そのため、閉じたことでなく中身の行き先をファイルごとに確かめる。追跡しているファイルは履歴から戻せるが、自動で片付けてよいのは NDF が作ったものだけなので、利用者が付けた名前のファイルは提案に留める。用語集の語が文書を保存元にしていれば、確定仕様へ付け替える `finalize` を通さないと用語の出所が失われる。追跡していないファイルは履歴に無く、消すと戻せない（C4）ので、行き先を確かめた上で人の承認を取る
- 採らなかった案: `check --fix` で消す（用語集の付け替えと、追跡の有無による消し方の違いを `check` に入れることになり、読むだけの判定でなくなる）
- 採らなかった案: 閉じた Issue のディレクトリを丸ごと消す（確定仕様化が通らなかった Issue の判断が、確定仕様に移る前に消える）
- 採らなかった案: 追跡していない文書を、行き先を確かめたことを条件に AI が消す（戻せない削除を人の承認なしに行う。C4）
- 代償: 消す操作が手順書に従う AI の作業になり、コマンド 1 つでは終わらない。利用者が作ったファイルは提案として残る。追跡していないファイルを消すかは C4 に当たるため、利用者が決める
- 根拠: Value 6「自動で片付けるのは NDF が自分で作ったものだけである。利用者が作ったものは棚卸しで整理を提案し、戻せない削除は人に確かめてから行う」・Value 3「同じ操作を打ち直しても、結果は 1 回打ったときと変わらない」（MVV バージョン 11）。Value 6 は、自動で消すのを NDF が作った追跡済みのファイルに限り、ほかは提案と人の承認に回す根拠である。Value 3 は、消す判断を読むだけの `check` から切り離し、`check` を何度打っても同じ結果にする根拠である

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
  1. `origin/main` から作った実装の worktree で `migrate` を打ち、追跡している全文書を新しい形へ移す。`migrate` が移さずに残す `issue-4061-4062-4064-requirements.md` は、2 の `check` の前に始末する。旧い形のファイルが残ると、`check` は `legacy_layout` で止まるためである。3 つの Issue がすべて閉じていれば、決定 5 の確かめ方で行き先を確かめてから `git rm` で消し、4 の一覧に載せる。開いた Issue を含めば、決定 1 の手順で Issue ごとの要求仕様書へ書き直す
  2. 同じ worktree を `--root` に渡して `check` を打つ。ここで調べるのは、`origin/main` の内容を移行した後のツリーである。`stale_docs` の行が、閉じた Issue の文書の候補になる
  3. 開いている Issue のうち、確定仕様化だけが残ったものを、次の 3 つをすべて確かめられた Issue に限って決める。1 つでも確かめられなければ作業中として扱い、消さない
     - Issue と PR の関連: GitHub の Issue と PR の関連（PR の本文の closing キーワードによる関連か、スプリントのブランチ名の番号）で、その Issue を指す PR が `main` にマージ済みであること
     - 取り込み先: マージ先が `main` であること。スプリントのブランチなど途中のブランチへのマージは数えない
     - 未完了の実装が無いこと: その Issue を指す開いた PR が無く、実装計画のユニットのファイルがあれば、すべてのユニットの PR がマージ済みであること
  4. 2 と 3 で決めた文書を、決定 5 の表で片付ける。確定仕様化が残っている文書は、確定仕様へ移してから消す。片付けた文書ごとに、移したか消したか・理由・移し先の確定仕様のパスを、Pull Request の本文の一覧へ載せる
  5. メインディレクトリの追跡していない 5 つ（要求仕様書の「何が起きたか」の表）は、AI が行き先を確かめた一覧を作り、人の承認を得てから消す（決定 5）。承認されなかったものは、残す理由を作業の報告に書いて残す
- 理由: 配置を変えるのと同じ変更で片付けないと、新しい配置にも閉じた Issue の文書が最初から残る。`check` は新しい形のディレクトリだけを見るので、先に `migrate` を打つ。`check` は ref を受けないので、`origin/main` から作った worktree を `--root` に渡す。開いている Issue は、実装の PR が 1 本マージされただけでは完了と言えないので、関連・取り込み先・残りの実装の 3 つを確かめる
- 採らなかった案: 配置の変更と片付けを別の Pull Request にする（間に旧い形の文書を新しい形へ移してから消す無駄が出る）
- 採らなかった案: `migrate` の前に旧い形のまま片付ける（旧い形を判定するコードを別に書くことになる）
- 採らなかった案: `check` に Git の ref を受ける引数を足す（ref のツリーは移行の前の旧い形なので、`legacy_layout` で止まるだけで候補を決められない）
- 代償: 1 本の Pull Request に、配置の変更と文書の削除が載る。追跡している文書の削除は履歴から戻せる。確かめきれない開いた Issue の文書は残り、次の `check` が知らせ続ける
- 根拠: Value 6「定期的に棚卸しが行われ、使わなくなったコード・設定・文書・Issue と、片付け漏れが見つかって整理される」（MVV バージョン 11）。配置の変更と同じ変更で、溜まった片付け漏れを整理する根拠である

## 影響と危険

- **働く範囲**: このリポジトリだけでなく、NDF を使う利用先のリポジトリでも働く。文書を `issues/` に置く工程はどの利用先でも同じ
- **プロジェクトごとに違うもの**: 用語集の検査の対象パスは設定 `.ndf/glossary.json` で受ける。`check` の対象は `issues/` の直下に固定する（手順書がその場所を決めている）
- **当たるモード**: `standard`・`legacy-refactor`・`light`（要求仕様書や受け入れ条件のファイルを `issues/` に置くモード）
- **壊れうる箇所と扱い**:
  - 書きかけの文書: 作業中のスプリントの worktree には旧い形の文書がある。工程を再開する AI が `check` で見つけ、その worktree で `migrate` を打つ（決定 3）
  - 同じファイルを触る別の変更: 同じ時期に別の Pull Request が `issues/issue-*` を足すと、移行の後にマージ先へ旧い形のファイルが戻る。`check` が旧い形のファイルを `legacy_layout` として知らせるので、気づかないまま残らない
  - 工程の記録（ステートマシン）: 要求の工程の出力に旧い形のパスを記録済みのものは、`migrate` が出力だけを新しい形で記録し直す（決定 3）。工程は開き直さない
  - 記録した過去のコミット: 版上げの前に記録した SHA のツリーは旧い形のままである。`requirements_history` と `design_results` は、そのツリーでは旧い形のパスも読む（決定 3）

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
| 1（直下に `issue-<番号>-` が無い） | `migrate` の後、作業場所の `issues/` の直下に `issue-` で始まるファイルが無く、番号を持たない文書は直下に残る。旧い形のファイルが直下にあると `check` が `legacy_layout` で止まる | `migrate` が 1 ファイル移し忘れる、`issue_docs` が旧い形を組み立てる、`check` が旧い形を見逃すと落ちる |
| 2（要求仕様書のパスと移送） | 要求仕様書が `issues/<番号>/requirements.md` に置かれ、`move-requirements` が worktree の同じパスへ移す。要求仕様書のパスは番号ごとに 1 つだけである。名前に番号が 2 つ以上あるディレクトリの中の文書は、要求仕様書に数えない | `requirements_path` が旧い形を返す、またはディレクトリを下りない読み方が残ると落ちる |
| 3（設計・詳細設計・計画・ユニットのファイルのパス） | 同じ Issue のディレクトリに置かれる。まとめた設計は番号の並びのディレクトリに置かれ、並びのどの番号で引いても見つかる。`123` が `1234` の番号に当たらない。レーンの起動候補（`plan idle` の `_design_numbers`）が、新しい形のディレクトリを持つコミットから設計済みの Issue を拾う。設計の対象範囲（`design_results.scope_of`）が、新しい形の詳細設計書の挙げたファイルを拾う | 並びの一部の数字で一致させる、最初の番号だけで引く、`issues/` の直下だけを読む、旧い名前の `-design.md` を切り落として詳細設計のパスを作ると落ちる |
| 4（確定仕様化） | 文書を消した後、空になった Issue のディレクトリも消える。追跡していないファイルが残っていれば消えない | ディレクトリを消し忘れる、または残ったファイルごと消すと落ちる |
| 5（用語集の検査） | 新しい形の要求仕様書の「用語」に未登録の語を書くと、未登録の語として当たる | 対象パスが旧い形のままだと、検査が文書を拾わず落ちる |
| 6〜9（溜まった文書の片付け） | マージ前のブランチで `git ls-tree --name-only` を打ち、閉じた 11 件の文書が無い。片付けた文書の一覧が Pull Request の本文にある | 実行して確かめる（コードのテストでは縛らない） |
| 10・11（見つけて知らせる） | 閉じた Issue のディレクトリが追跡している場合も、追跡していない場合も、`check` が番号とパスを返す。追跡しているファイルと追跡していないファイルが同じディレクトリにあるとき、`files` がファイルごとに `tracked` と `generated` を返す | 追跡していないファイルを見ない、番号を返さない、ディレクトリ単位で `tracked` を 1 つにまとめると落ちる |
| 12（開閉を読めない） | 開閉を 1 つでも読めないとき `cause.kind` が `github` で止まり、`ok` を返さない。読めなかった番号のディレクトリが `unreadable` で返る | 読めない番号を開いている Issue として扱って `ok` を返すと落ちる |
| `check` の判定の順 | 旧い形のファイルと閉じた Issue の文書が両方あると `legacy_layout` だけを返し、GitHub を読まない。返す `cause.kind` は既存の停止理由（`check_failed`・`github`）で、結果の標準の検証を通る | `stale_docs` を先に返す、表に無い `cause.kind` を返すと落ちる |
| 13（開いている Issue の文書は当たらない） | 番号の 1 つでも開いているディレクトリは、`check` が当てない | 「1 つでも閉じていれば当てる」に壊すと落ちる |
| 14（`issues/README.md`） | 実行して確かめる。旧い「1 つの issue につき 1 ファイル」の記述が無い | — |
| 15（退行しない） | 旧い形のパスを持つ既存のテストを新しい形に直した後、すべて通る | — |
| `migrate` の冪等 | 2 回打っても結果が変わらない。`--dry-run` は何も書かない | 2 回目に旧い形のファイルが無いのに移そうとして失敗すると落ちる |
| `migrate` の用語集 | 移した文書を `pending_source` に持つ語の保存元が、新しいパスへ書き換わる。ファイルを移した後に書き換えが失敗した状態から打ち直すと、旧い形の参照だけが直る | 書き換えない、別のパスへ書き換える、移し元が無いと参照を直さないと落ちる |
| `migrate` の衝突 | 移し先に別の中身のファイルがあると、何も動かさずに止まる | 1 ファイルでも動かしてから止まる、上書きすると落ちる |
| `migrate` の残すファイル | 名前に番号が 2 つ以上ある要求仕様書を移さず `left` で返す。表に無い名前のファイルは後ろの名前のまま移る | 要求仕様書を番号の並びのディレクトリへ移す、表に無い名前を飛ばすと落ちる |
| `migrate` の要求の記録 | 要求の工程を終えた記録の出力が、工程を開き直さずに新しいパスで記録し直され、SHA-256 と後続の工程の記録が変わらない（決定 3） | 工程を開き直す、後続の記録を消すと落ちる |
| リンクの境界 | `issues/` か Issue のディレクトリがシンボリックリンクのとき、`migrate` と `spec finalize` が何も動かさずに `precondition` で止まる | リンクの先のファイルを動かす・消すと落ちる |
| 過去のコミットを読む | 旧い形の要求仕様書・設計書だけを持つコミットの SHA から、`requirements_history.release_docs` と `design_results.scope_of` が当時の文書を読める。同じ名前の文書を複数の番号が持つコミットで、番号を取り違えない | 新しい形だけを読む、basename をキーにすると落ちる |

## 設計の結果

| 課題 | 扱い | 統合先 | 触るファイル |
| --- | --- | --- | --- |
| #5300 | 実装する | — | `.github/workflows/issues-stale.yml`、`.ndf/glossary.json`、`docs/glossary/glossary.json`、`issues/README.md`、`plugins/ndf/contracts/data/review-criteria.json`、`plugins/ndf/contracts/schemas/io/loop.args.schema.json`、`plugins/ndf/contracts/schemas/io/records.args.schema.json`、`plugins/ndf/contracts/worker/document-rebuild.md`、`plugins/ndf/contracts/worker/kinds.json`、`plugins/ndf/contracts/workflow/context.schema.json`、`plugins/ndf/contracts/workflow/review-units.schema.json`、`plugins/ndf/docs/contracts/commands.md`、`plugins/ndf/src/ndf/checks/README.md`、`plugins/ndf/src/ndf/core/design_results.py`、`plugins/ndf/src/ndf/core/issue_docs.py`、`plugins/ndf/src/ndf/core/plan/cli.py`、`plugins/ndf/src/ndf/core/plan/review_units_decide.py`、`plugins/ndf/src/ndf/core/plan/units_decide.py`、`plugins/ndf/src/ndf/core/plan/units_files.py`、`plugins/ndf/src/ndf/core/requirements_docs.py`、`plugins/ndf/src/ndf/core/requirements_history.py`、`plugins/ndf/src/ndf/core/run_trailer_decide.py`、`plugins/ndf/src/ndf/domains/docrebuild/drive.py`、`plugins/ndf/src/ndf/domains/docrebuild/gate.py`、`plugins/ndf/src/ndf/domains/loop/design_tests.py`、`plugins/ndf/src/ndf/domains/materials/collect.py`、`plugins/ndf/src/ndf/domains/records/cli.py`、`plugins/ndf/src/ndf/domains/records/issues_cmd.py`、`plugins/ndf/src/ndf/domains/records/issues_decide.py`、`plugins/ndf/src/ndf/domains/records/requirements_cmd.py`、`plugins/ndf/src/ndf/domains/records/spec.py`、`plugins/ndf/src/ndf/progress/issue_values.py`、`plugins/ndf/src/ndf/progress/plan/idle.py`、`plugins/ndf/src/ndf/progress/requirements_stage.py`、`plugins/ndf/src/ndf/progress/units_invoke.py`、`plugins/ndf/src/ndf/progress/units_read.py`、`plugins/ndf/src/ndf/progress/units_sync.py`、`scripts/check-plugin-refs.py`、`scripts/launch-document-rebuild.sh`、`scripts/legacy-branch-decl.json`、`scripts/measure/const-facts.py`、`scripts/ndf-next-parity/README.md`、`scripts/ndf-next-parity/parity/features.json`、`plugins/ndf/skills/design/references/decisions.md`、`plugins/ndf/skills/design/references/deliverables.md`、`plugins/ndf/skills/design/references/design-template.md`、`plugins/ndf/skills/design/references/design-writing.md`、`plugins/ndf/skills/design/references/detailed-design.md`、`plugins/ndf/skills/design/references/detail-template.md`、`plugins/ndf/skills/design/SKILL.md`、`plugins/ndf/skills/development-workflow/references/approval-request.md`、`plugins/ndf/skills/development-workflow/references/glossary.md`、`plugins/ndf/skills/development-workflow/references/stage-notes.md`、`plugins/ndf/skills/development-workflow/SKILL.md`、`plugins/ndf/skills/document-rebuild/SKILL.md`、`plugins/ndf/skills/fix/SKILL.md`、`plugins/ndf/skills/implementation-plan/references/plan-template.md`、`plugins/ndf/skills/implementation-plan/SKILL.md`、`plugins/ndf/skills/issue-plan-strategy/references/sprint-plan.md`、`plugins/ndf/skills/issue-plan-strategy/SKILL.md`、`plugins/ndf/skills/pr-review/SKILL.md`、`plugins/ndf/skills/pr/SKILL.md`、`plugins/ndf/skills/quality-gates/references/definition-of-done.md`、`plugins/ndf/skills/quality-gates/references/design-match.md`、`plugins/ndf/skills/requirements-design/references/document-roles.md`、`plugins/ndf/skills/requirements-design/references/glossary-format.md`、`plugins/ndf/skills/requirements-design/references/in-progress-work.md`、`plugins/ndf/skills/requirements-design/references/spec-template.md`、`plugins/ndf/skills/requirements-design/SKILL.md`、`plugins/ndf/skills/restart/SKILL.md`、`plugins/ndf/skills/worktree/SKILL.md`、`plugins/ndf/tests/adapters/test_git.py`、`plugins/ndf/tests/core/plan/test_inputs.py`、`plugins/ndf/tests/core/plan/test_inputs_check_rows.py`、`plugins/ndf/tests/core/plan/test_review_units.py`、`plugins/ndf/tests/core/plan/test_units_decide.py`、`plugins/ndf/tests/core/plan/test_units_files.py`、`plugins/ndf/tests/core/test_design_results.py`、`plugins/ndf/tests/core/test_issue_body.py`、`plugins/ndf/tests/core/test_issue_body_read_many.py`、`plugins/ndf/tests/core/test_issue_docs.py`、`plugins/ndf/tests/core/test_places.py`、`plugins/ndf/tests/core/test_requirements_docs.py`、`plugins/ndf/tests/core/test_requirements_history.py`、`plugins/ndf/tests/core/test_run_trailer.py`、`plugins/ndf/tests/domains/crossreview/test_crossreview_documents.py`、`plugins/ndf/tests/domains/docrebuild/test_docrebuild_checked.py`、`plugins/ndf/tests/domains/docrebuild/test_docrebuild_gate.py`、`plugins/ndf/tests/domains/docrebuild/test_docrebuild_run.py`、`plugins/ndf/tests/domains/docrebuild/test_docrebuild_select.py`、`plugins/ndf/tests/domains/hooks/fixtures/wait-corpus.json`、`plugins/ndf/tests/domains/loop/test_acceptance_release.py`、`plugins/ndf/tests/domains/loop/test_loop_acceptance.py`、`plugins/ndf/tests/domains/loop/test_loop_design_tests.py`、`plugins/ndf/tests/domains/materials/test_materials_cli.py`、`plugins/ndf/tests/domains/records/test_design_check.py`、`plugins/ndf/tests/domains/records/test_issues_cmd.py`、`plugins/ndf/tests/domains/records/test_issues_decide.py`、`plugins/ndf/tests/domains/records/test_mvv_gate.py`、`plugins/ndf/tests/domains/records/test_mvv_gate_bound.py`、`plugins/ndf/tests/domains/records/test_mvv_gate_table.py`、`plugins/ndf/tests/domains/records/test_requirements_cmd.py`、`plugins/ndf/tests/domains/release/test_acceptance_record.py`、`plugins/ndf/tests/progress/gate/test_gate_answer.py`、`plugins/ndf/tests/progress/gate/test_gate_design_record.py`、`plugins/ndf/tests/progress/gate/test_gate_reread_direct.py`、`plugins/ndf/tests/progress/test_command.py`、`plugins/ndf/tests/progress/test_design_record.py`、`plugins/ndf/tests/progress/test_invoke_issue_copies.py`、`plugins/ndf/tests/progress/test_invoke_refactor.py`、`plugins/ndf/tests/progress/test_plan_idle.py`、`plugins/ndf/tests/progress/test_requirements_stage.py`、`plugins/ndf/tests/progress/test_run.py`、`plugins/ndf/tests/progress/test_units_invoke.py`、`plugins/ndf/tests/progress/test_units_parallel.py`、`plugins/ndf/tests/progress/test_units_run.py`、`plugins/ndf/tests/progress/test_units_sync.py`、`plugins/ndf/tests/progress/test_units_unit_file.py`、`plugins/ndf/tests/support/sprint_fixture.py`、`scripts/tests/test_ci_heavy_skip.py` |

## 人へ残す判断

| 判断 | 当たるレッドライン | なぜ当たるか |
| --- | --- | --- |
| 追跡していないファイルを消す | C4 | Git の履歴に無く、消すと戻せない（決定 5・7） |
| 用語集の検査の対象パスを書き換える | C7 | `.ndf/glossary.json` は利用者の設定である（決定 3） |
| NDF の工程が書く種類でない、追跡していないファイルを移す | C3 | 利用者が作ったデータを移す（決定 3） |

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
