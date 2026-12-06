# issues/: Issue ごとのディレクトリにまとめ、閉じた Issue の文書が残ったら見つける（#5300）

これまで `issues/` の直下には Issue ごとの文書が 4〜6 ファイルずつ並び、閉じた Issue の文書を消す手順も確定仕様化の 1 か所だけだったので、197 ファイルのどれが作業中の文書かを見分けられなかった。この設計では、文書を `issues/<番号の並び>/` の下に種類の名前で置き、パスの形を 1 つのモジュール（`issue_docs`）だけが持つ。閉じた Issue の文書は、読むだけの検査 `ndf records issues check` が見つけて知らせ、消すのは既存の手順（確定仕様化か `git rm`）に任せる。比べた製品と採らなかった案は、決定の記録と外部の調査にある。

## 今の姿

要求と受け入れ条件は [issue-5300-requirements.md](./issue-5300-requirements.md) にある。この文書は「どう解くか」と「なぜその解き方か」だけを書く。

これまで、各工程は文書を `issues/` の直下の 1 階層に、Issue の番号を名前に含むファイルとして置いていた。読む側は 2 つの形に分かれていた。

- パスの形を `issue_docs` の関数で組み立てる側（要求仕様書の読み書き・用語集の検査・実装計画の既定）
- 同じ形を自分の正規表現や定数で持つ側。単位のファイルを読む `units_files.py`、文書の組み直しの関門 `docrebuild/gate.py`、Issue の素材の収集 `materials/collect.py` などがある

2026-12-06 の `main` で、`issues/issue-`・`issue-<番号`・`issue-{`・`issues/*` のどれかを含むファイルの数は次のとおりである。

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
- 要求仕様書の読み書きは、リンクをたどらず・所有者を確かめて開く安全な読み方（`requirements_docs` の `open_resolved`）を保つ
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
- 旧い形のパスは読まない。移行は `ndf records issues migrate` が 1 回行う（決定 3）

## 構成要素

| 要素 | 責務 |
| --- | --- |
| `issue_docs`（既存。拡張） | パスの形の唯一の定義。文書の種類ごとにパスを組み立てる関数と、パスから Issue の番号を読む関数を持つ。ほかのモジュールが持つ同じ形の正規表現と定数は消す |
| 文書を読み書きする側（`requirements_docs`・`requirements_history`・`units_files`・`units_read`・`docrebuild`・`materials`・`loop design_tests`・`records requirements`） | `issue_docs` だけからパスと形を得る。`issues/` の直下の 1 階層を前提にした読み方を、Issue のディレクトリを 1 階層下りる読み方に変える |
| `issues_decide`（新設。純粋な判定） | Issue のディレクトリの一覧と各 Issue の開閉から、閉じた Issue の文書を決める。旧い形のパスから新しい形のパスへの移行の計画も作る。ファイルと GitHub に触れない |
| `issues_cmd`（新設。`ndf records issues check`・`migrate`） | 作業場所のファイル（追跡しているものと追跡していないもの）と GitHub の開閉を読み、`issues_decide` へ渡し、結果 JSON を返す。`migrate` はファイルを移し、用語集の保存元（`pending_source`）を書き換える |
| `spec.finalize`（既存。拡張） | 文書を消した後、Issue のディレクトリが空になっていればそのディレクトリも消す |
| ワークフロー `issues-stale.yml`（新設） | 週 1 回と手動で `check` を打ち、見つかれば失敗にして知らせる |
| 手順書 28 本 | 文書のパスを新しい形で書く。`worktree` の手順に `check` を足す |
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
    C->>D: issues/ の直下のディレクトリ名から番号を読む
    C->>H: 番号ごとの開閉を 1 回の問い合わせで読む
    alt 読めない
        C-->>起動: stopped（github_unreadable）。残っていないとは言わない
    else 読めた
        C->>J: ディレクトリと開閉
        J-->>C: 番号がすべて閉じたディレクトリ
        C-->>起動: 残っていれば stopped（stale_docs）と一覧。無ければ ok
    end
```

図に描かない要素のうち、読み書きする側と手順書と設定は `issue_docs` の関数を呼ぶだけで、この流れに加わらない。`spec.finalize` の流れは決定 6 に、`migrate` の流れは決定 3 にある。

## 入出力のコントラクト

| コマンド | 入力 | 出力（結果 JSON） |
| --- | --- | --- |
| `ndf records issues check [--root <ディレクトリ>]` | `--root` は調べる作業場所（既定は `--cwd` のリポジトリのルート）。何も書き換えない | 下の表 |
| `ndf records issues migrate [--dry-run] [--with-settings]` | 旧い形のファイルを新しい形へ移す。`--with-settings` を付けたときだけ `.ndf/glossary.json` の対象パスも書き換える | 移したファイルの一覧（`items`）。`--dry-run` は何も書かない。旧い形のファイルが無ければ `ok` で `items` は空 |

`check` の結果 JSON:

| 状況 | `status` | `cause.kind` | 返すもの |
| --- | --- | --- | --- |
| 閉じた Issue の文書が残っていない | `ok` | — | — |
| 閉じた Issue の文書が残っている | `stopped` | `stale_docs` | `items` に 1 ディレクトリ 1 行 `{numbers, path, tracked, glossary_terms}`。`tracked` は追跡しているか、`glossary_terms` はその文書を `pending_source` に持つ用語集の語 |
| 開閉を読めない | `stopped` | `github_unreadable` | — |
| `issues/` の直下に旧い形のファイル（`issue-<番号の並び>-…`）が残っている | `stopped` | `legacy_layout` | 旧い形のファイルの一覧。`migrate` を促す |

旧い形のファイルを除くと、`check` が見るのは `issues/` の直下の Issue のディレクトリだけである。名前が `<番号>` か `<番号>-<番号>…`（`^[1-9][0-9]*(-[1-9][0-9]*)*$`）のディレクトリがこれに当たる。番号を持たない文書とそれ以外の名前のディレクトリは見ない。

## 決定の記録

### 決定 1: 1 つの Issue の文書を 1 か所で見つけられるよう、`issues/<番号の並び>/<種類>` に置く

- 質問: Issue ごとのディレクトリの名前と、中のファイルの名前をどうするか
- 選んだ案: ディレクトリ名は Issue の番号にする。まとめた設計は `4061-4062-4064` のように、昇順で `-` でつないだ番号の並びにする。中のファイルは種類の名前にする。要求仕様書は `requirements.md`、設計書は `design.md`、分けた設計書は `design-<主題>.md` とする。詳細設計書は `design-detail.md`、実装計画は `plan.md`、単位のファイルは `plan.units.json` とする。要求仕様書は Issue と 1 対 1 なので、番号が 1 つのディレクトリにだけ置く。まとめた設計・詳細設計・計画・単位のファイルは番号の並びのディレクトリに置く
- 理由: 番号の並びをディレクトリ名にすると、「名前に含む番号のどれで引いても見つかる」今の規則が、ディレクトリ名を見る 1 回の走査で成り立つ。要求仕様書は設計より先に書かれるので、保存先を設計の判断（まとめるか）に左右されない形にする。ファイルの名前から番号を外すので、`issue-<番号>-` を前提にした正規表現が要らなくなる。確定仕様化を終えた Issue は、ディレクトリごと消せば残りが無い
- 採らなかった案: 全文書を最小の番号のディレクトリに置く（ほかの番号からは全ディレクトリのファイル名を走査するまで見つからない）
- 採らなかった案: まとめた文書を番号ごとのディレクトリへ複製する（同じ事実が 2 か所に残り、片方だけ直される）
- 採らなかった案: `issues/<番号>/` と `issues/<番号の並び>/` の区別をやめ、要求仕様書もまとめたディレクトリに置く（要求の工程の時点ではまとめるかが決まっておらず、保存先が後から変わる）
- 代償: まとめた設計がある Issue の文書は 2 か所（`issues/<番号>/` と `issues/<番号の並び>/`）にまたがる。閉じた Issue の文書として扱うのは、ディレクトリ名のすべての番号が閉じているときだけである（決定 4）
- 根拠: Value 6、Value 11、Value 14（MVV バージョン 11）。仕様駆動の 3 製品（PRD1・PRD2・PRD3）がどれも「1 つの機能の文書を 1 つのディレクトリに置き、ファイル名は役割で付ける」形を採っている

### 決定 2: 番号を持たない文書は `issues/` の直下に残す

- 質問: README・MVV・共通原則・実行計画のような、Issue の番号を持たない文書をどこへ置くか
- 選んだ案: 番号を持たない文書は、今の場所のまま置く。これに当たるのは `issues/README.md`・`issues/mvv-*.md`・`issues/ndf-common-principles.md`・`issues/execution-plan-<キー>.md` である。番号でない名前のディレクトリ（`ai-dev-guideline/`）も同じ扱いにする。番号の形のディレクトリだけが Issue の文書である
- 理由: これらは Issue の完了で消える文書ではなく、`.ndf/` の設定・指示書・手順書が今のパスで参照している。直下に残せば、直下のファイルが番号を持たない文書だけになり、受け入れ条件 1 を満たしたまま移す対象が増えない
- 採らなかった案: `issues/shared/` のようなディレクトリへ集める（参照している設定・指示書・手順書のパスをすべて変える割に、Issue ごとに分ける目的と関係が無い）
- 代償: 直下に番号を持たない文書が残る。実行計画は「コミットしない」運用なので追跡しないファイルとして残り続ける
- 根拠: Value 11、Value 9（MVV バージョン 11）

### 決定 3: パスの形を `issue_docs` の 1 か所へ集め、旧い形は読まず、移行コマンドで最終形へ移す

- 質問: スプリントの途中にある利用者が工程を最初からやり直さずに続けるため、旧い形のパスを読み続けるか、移行の手順を用意するか
- 選んだ案: `issue_docs` が文書の種類ごとにパスを組み立てる関数と、パスから番号を読む関数を持つ。単位のファイル・組み直しの関門・収集・手順書の例などが持つ同じ形の正規表現と定数は消し、`issue_docs` を呼ぶ形にする。旧い形のパスを読む処理は足さない。`ndf records issues migrate` が `issue-<番号の並び>-<種類>` のファイルを新しい形へ移し、用語集の保存元（`pending_source`）の旧いパスを書き換える。`.ndf/glossary.json` の対象パスは、`--with-settings` を付けたときだけ書き換える
- 理由: 旧い形も読む仕組みを足すと、新旧 2 つの形を以後も保つことになる。プロジェクト MVV は普及のフェーズまで互換の仕組みを持たず、移行のコマンドで最終形へ移すと定めている。移行はファイルの移動と用語集の書き換えなので、1 回の実行で終わり、打ち直しても結果が変わらない。設定の書き換えは共通原則 C7 の操作なので、利用者が明示したときだけに限る
- 採らなかった案: 旧い形のパスを読む処理を残す（形が 2 つ残り続け、`issue_docs` が 1 つの形の正本でなくなる）
- 採らなかった案: `migrate` が設定も黙って書き換える（C7）
- 代償: 比べた 3 製品は移行のツールを持たず、アーカイブへ移す（PRD2）か規約だけを決めている。移行のツールは自前で作る。NDF を更新した後は、利用者が `migrate` を 1 回打つ必要がある。工程の記録（ステートマシン）のうち、要求の工程の出力に旧い形のパスを記録済みのものは、工程を打ち直す（`ndf progress retry <ID> 要求と受け入れ条件`）。手順は実装の PR の「移行の手順」に書く
- 作り方: 自前で作る
- 比べた候補: PRD1 / PRD2 / PRD3
- 根拠: Value 4、Value 3、Value 11（MVV バージョン 11）

### 決定 4: 閉じた Issue の文書は、読むだけの検査が見つけて知らせる

- 質問: 閉じた Issue の文書を見つける仕組みを、CI の検査・工程の検査・片付けの工程のどれに置くか。見つけたときに知らせるだけか、消すところまで行うか
- 選んだ案: 読むだけの `ndf records issues check` を 1 つ置き、2 か所から打つ。1 か所目は、週 1 回と手動で動くワークフロー `issues-stale.yml` である。見つかれば失敗にし、必須のチェックにはしない。2 か所目は工程「作業場所の用意」（`worktree` の手順）で、メインディレクトリに対して打つ。閉じた Issue の判定は「ディレクトリ名のすべての番号が GitHub で閉じている」とする。開いている Issue が 1 つでも含まれるディレクトリは当てない。開閉を読めなければ、読めなかったことを知らせて止まる
- 理由: 追跡していない文書（メインディレクトリにだけある）は CI から見えない。一方、作業場所の用意は新しいスプリントの最初に必ず通るので、メインディレクトリの残骸を人の気づきに頼らず拾える。CI は、新しいスプリントが始まらない間に溜まるものを拾う。判定を読むだけにすれば、2 か所から同じ結果が得られ、打ち直しても結果が変わらない。必須のチェックにしないのは、無関係な Pull Request（リリースの版上げを含む）を、別の Issue が閉じたことで止めないためである
- 採らなかった案: 必須の CI の検査にする（Issue が閉じるたびに無関係な Pull Request が落ちる）
- 採らなかった案: `check` が消すところまで行う（決定 5）
- 採らなかった案: Issue を閉じる操作の中で文書を消す（取りやめた Issue は閉じる場所が決まらず、確定仕様化の前に閉じると文書を失う）
- 代償: 週 1 回の CI が失敗しても、知らせが届くだけで消えはしない。スプリントが始まるまで文書が残りうる。Issue の開閉は既存の GitHub の読み出し（LIB1）を使い、判定の部分だけを新しく書く
- 作り方: 自前で作る
- 比べた候補: LIB1 / PRD2
- 根拠: Value 6、Value 3（MVV バージョン 11）

### 決定 5: 閉じた Issue の文書の片付けは、既存の手順に任せる

- 質問: `check` が見つけた文書を、だれがどの手順で消すか
- 選んだ案: 追跡している文書は、作業場所の用意が作る worktree の最初のコミットとして `git rm` で消す。その文書を `pending_source` に持つ用語集の語があれば、`git rm` の代わりに `ndf records spec finalize` で消す。消した文書の一覧は Pull Request の本文へ載せる。追跡していない文書は、AI が移し先（確定仕様か GitHub の Issue・Pull Request）を確かめてから消す。確かめられないものは消さず、報告に残す
- 理由: 追跡している文書は履歴から戻せるので、見つけたその場で消してよい。用語集の語が文書を保存元にしていれば、確定仕様へ付け替える `finalize` を通さないと用語の出所が失われる。追跡していない文書は履歴に無く、消すと戻せない（C4）ので、移した先を確かめる
- 採らなかった案: `check --fix` で消す（用語集の付け替えと、追跡の有無による消し方の違いを `check` に入れることになり、読むだけの判定でなくなる）
- 代償: 消す操作が手順書に従う AI の作業になり、コマンド 1 つでは終わらない
- 根拠: Value 6、Value 3（MVV バージョン 11）

### 決定 6: 確定仕様化は、空になった Issue のディレクトリも消す

- 質問: 確定仕様化で文書を消したあと、空のディレクトリをどうするか
- 選んだ案: `spec.finalize` が文書を消したあと、親の Issue のディレクトリが空であれば、そのディレクトリも消す。追跡していないファイルが残っていれば消さない
- 理由: Git は空のディレクトリを追跡しないが、作業場所には残る。残ると `check` はそのディレクトリを閉じた Issue の文書の候補として見つける
- 採らなかった案: ディレクトリを消す処理を呼び手（手順書）に任せる（消し忘れが残り、検査が毎回それを拾う）
- 代償: 無し
- 根拠: Value 3、Value 6（MVV バージョン 11）

### 決定 7: 溜まった文書は、この変更の実装の中で片付ける

- 質問: 2026-12-06 の `main` に溜まった文書（閉じた 11 件、開いている Issue のうち実装済みのもの、メインディレクトリの追跡しない 5 つ）を、どの手順で片付けるか
- 選んだ案: 実装の最初の単位が `migrate` で全文書を新しい形へ移し、続けて `check` を `origin/main` に対して打って閉じた Issue の文書を決める。開いている Issue のうち実装の Pull Request がマージ済みのものは、`gh pr list` で突き合わせて確定仕様化済みかを確かめる。済みなら消し、確定仕様化が残っていれば確定仕様へ移してから消す。片付けた文書ごとに、移したか消したか・理由・移し先の確定仕様のパスを、Pull Request の本文の一覧へ載せる
- 理由: 配置を変えるのと同じ変更で片付けないと、新しい配置にも閉じた Issue の文書が最初から残る。`check` は新しい形のディレクトリだけを見るので、先に `migrate` を打つ
- 採らなかった案: 配置の変更と片付けを別の Pull Request にする（間に旧い形の文書を新しい形へ移してから消す無駄が出る）
- 採らなかった案: `migrate` の前に旧い形のまま片付ける（旧い形を判定するコードを別に書くことになる）
- 代償: 1 本の Pull Request に、配置の変更と文書の削除が載る。削除は履歴から戻せる
- 根拠: Value 6（MVV バージョン 11）

## 影響と危険

- **働く範囲**: このリポジトリだけでなく、NDF を使う利用先のリポジトリでも働く。文書を `issues/` に置く工程はどの利用先でも同じ
- **プロジェクトごとに違うもの**: 用語集の検査の対象パスは設定 `.ndf/glossary.json` で受ける。`check` の対象は `issues/` の直下に固定する（手順書がその場所を決めている）
- **当たるモード**: `standard`・`legacy-refactor`・`light`（要求仕様書や受け入れ条件のファイルを `issues/` に置くモード）
- **壊れうる箇所と扱い**:
  - 書きかけの文書: 作業中のスプリントの worktree には旧い形の文書がある。`migrate` をその worktree で打つ。打たなければ、更新した NDF は新しいパスを読んで文書が無いと報告する
  - 同じファイルを触る別の変更: 同じ時期に別の Pull Request が `issues/issue-*` を足すと、移行の後にマージ先へ旧い形のファイルが戻る。`check` が旧い形のファイルを `legacy_layout` として知らせるので、気づかないまま残らない
  - 工程の記録（ステートマシン）: 要求の工程の出力に旧い形のパスを記録済みのものは、読めずに止まる。打ち直しで直る

### 代表のリポジトリでの振る舞い

| 代表のリポジトリ | 設定の要点 | 直した後に起きること | この種類で扱えなくなること |
| --- | --- | --- | --- |
| Web サービス | `issues/` に文書を置く既定の形 | 文書が Issue ごとのディレクトリに置かれる | 無し |
| モバイルアプリ | 同上 | 同上 | 無し |
| 業務文書だけ | 同上 | 同上 | 無し |

### このリポジトリだけの事情

| 値 | 置く所 | 持つ Issue |
| --- | --- | --- |
| 週 1 回のワークフロー `issues-stale.yml`・開閉の判定を読む Issue の範囲 | `.github/workflows/` | #5300 |
| 用語集の検査の対象パス | `.ndf/glossary.json` | #5300 |

## 用語

| 用語 | 意味 | 用語集への反映 |
| --- | --- | --- |
| Issue のディレクトリ | `issues/` の直下にある、名前が Issue の番号か番号の並びのディレクトリ。1 つの Issue の文書を置く | 追加（`ndf-workflow`） |
| 閉じた Issue の文書 | Issue のディレクトリのうち、名前のすべての番号の Issue が GitHub で閉じているものの中の文書 | 追加（`ndf-workflow`） |

## テスト設計

| 受け入れ条件・不変条件 | どの振る舞いで縛るか | どう壊したら落ちるべきか |
| --- | --- | --- |
| 1（直下に `issue-<番号>-` が無い） | `migrate` の後、作業場所の `issues/` の直下に `issue-` で始まるファイルが無く、番号を持たない文書は直下に残る。旧い形のファイルが直下にあると `check` が `legacy_layout` で止まる | `migrate` が 1 ファイル移し忘れる、`issue_docs` が旧い形を組み立てる、`check` が旧い形を見逃すと落ちる |
| 2（要求仕様書のパスと移送） | 要求仕様書が `issues/<番号>/requirements.md` に置かれ、`move-requirements` が worktree の同じパスへ移す。要求仕様書のパスは番号ごとに 1 つだけである。名前に番号が 2 つ以上あるディレクトリの中の文書は、要求仕様書に数えない | `requirements_path` が旧い形を返す、またはディレクトリを下りない読み方が残ると落ちる |
| 3（設計・詳細設計・計画・単位のファイルのパス） | 同じ Issue のディレクトリに置かれる。まとめた設計は番号の並びのディレクトリに置かれ、並びのどの番号で引いても見つかる。`123` が `1234` の番号に当たらない | 並びの一部の数字で一致させる、または最初の番号だけで引くと落ちる |
| 4（確定仕様化） | 文書を消した後、空になった Issue のディレクトリも消える。追跡していないファイルが残っていれば消えない | ディレクトリを消し忘れる、または残ったファイルごと消すと落ちる |
| 5（用語集の検査） | 新しい形の要求仕様書の「用語」に未登録の語を書くと、未登録の語として当たる | 対象パスが旧い形のままだと、検査が文書を拾わず落ちる |
| 6〜9（溜まった文書の片付け） | マージ前のブランチで `git ls-tree --name-only` を打ち、閉じた 11 件の文書が無い。片付けた文書の一覧が Pull Request の本文にある | 実行して確かめる（コードのテストでは縛らない） |
| 10・11（見つけて知らせる） | 閉じた Issue のディレクトリが追跡している場合も、追跡していない場合も、`check` が番号とパスを返す | 追跡していないファイルを見ない、または番号を返さないと落ちる |
| 12（開閉を読めない） | 開閉を読めないとき `github_unreadable` で止まり、`ok` を返さない | 読めない番号を開いている Issue として扱って `ok` を返すと落ちる |
| 13（開いている Issue の文書は当たらない） | 番号の 1 つでも開いているディレクトリは、`check` が当てない | 「1 つでも閉じていれば当てる」に壊すと落ちる |
| 14（`issues/README.md`） | 実行して確かめる。旧い「1 つの issue につき 1 ファイル」の記述が無い | — |
| 15（退行しない） | 旧い形のパスを持つ既存のテストを新しい形に直した後、すべて通る | — |
| `migrate` の冪等 | 2 回打っても結果が変わらない。`--dry-run` は何も書かない | 2 回目に旧い形のファイルが無いのに移そうとして失敗すると落ちる |
| `migrate` の用語集 | 移した文書を `pending_source` に持つ語の保存元が、新しいパスへ書き換わる | 書き換えない、または別のパスへ書き換えると落ちる |

## 設計の結果

| 課題 | 扱い | 統合先 | 触るファイル |
| --- | --- | --- | --- |
| #5300 | 実装する | — | `.github/workflows/issues-stale.yml`、`.ndf/glossary.json`、`docs/glossary/glossary.json`、`issues/README.md`、`plugins/ndf/contracts/data/review-criteria.json`、`plugins/ndf/contracts/schemas/io/loop.args.schema.json`、`plugins/ndf/contracts/schemas/io/records.args.schema.json`、`plugins/ndf/contracts/worker/document-rebuild.md`、`plugins/ndf/contracts/worker/kinds.json`、`plugins/ndf/contracts/workflow/context.schema.json`、`plugins/ndf/contracts/workflow/review-units.schema.json`、`plugins/ndf/docs/contracts/commands.md`、`plugins/ndf/src/ndf/checks/README.md`、`plugins/ndf/src/ndf/core/issue_docs.py`、`plugins/ndf/src/ndf/core/plan/cli.py`、`plugins/ndf/src/ndf/core/plan/review_units_decide.py`、`plugins/ndf/src/ndf/core/plan/units_decide.py`、`plugins/ndf/src/ndf/core/plan/units_files.py`、`plugins/ndf/src/ndf/core/requirements_docs.py`、`plugins/ndf/src/ndf/core/requirements_history.py`、`plugins/ndf/src/ndf/core/run_trailer_decide.py`、`plugins/ndf/src/ndf/domains/docrebuild/drive.py`、`plugins/ndf/src/ndf/domains/docrebuild/gate.py`、`plugins/ndf/src/ndf/domains/loop/design_tests.py`、`plugins/ndf/src/ndf/domains/materials/collect.py`、`plugins/ndf/src/ndf/domains/records/cli.py`、`plugins/ndf/src/ndf/domains/records/issues_cmd.py`、`plugins/ndf/src/ndf/domains/records/issues_decide.py`、`plugins/ndf/src/ndf/domains/records/requirements_cmd.py`、`plugins/ndf/src/ndf/domains/records/spec.py`、`plugins/ndf/src/ndf/progress/issue_values.py`、`plugins/ndf/src/ndf/progress/units_invoke.py`、`plugins/ndf/src/ndf/progress/units_read.py`、`plugins/ndf/src/ndf/progress/units_sync.py`、`scripts/check-plugin-refs.py`、`scripts/launch-document-rebuild.sh`、`scripts/legacy-branch-decl.json`、`scripts/measure/const-facts.py`、`scripts/ndf-next-parity/README.md`、`scripts/ndf-next-parity/parity/features.json`、`plugins/ndf/skills/design/references/decisions.md`、`plugins/ndf/skills/design/references/deliverables.md`、`plugins/ndf/skills/design/references/design-template.md`、`plugins/ndf/skills/design/references/design-writing.md`、`plugins/ndf/skills/design/references/detailed-design.md`、`plugins/ndf/skills/design/references/detail-template.md`、`plugins/ndf/skills/design/SKILL.md`、`plugins/ndf/skills/development-workflow/references/approval-request.md`、`plugins/ndf/skills/development-workflow/references/glossary.md`、`plugins/ndf/skills/development-workflow/references/stage-notes.md`、`plugins/ndf/skills/development-workflow/SKILL.md`、`plugins/ndf/skills/document-rebuild/SKILL.md`、`plugins/ndf/skills/fix/SKILL.md`、`plugins/ndf/skills/implementation-plan/references/plan-template.md`、`plugins/ndf/skills/implementation-plan/SKILL.md`、`plugins/ndf/skills/issue-plan-strategy/references/sprint-plan.md`、`plugins/ndf/skills/issue-plan-strategy/SKILL.md`、`plugins/ndf/skills/pr-review/SKILL.md`、`plugins/ndf/skills/pr/SKILL.md`、`plugins/ndf/skills/quality-gates/references/definition-of-done.md`、`plugins/ndf/skills/quality-gates/references/design-match.md`、`plugins/ndf/skills/requirements-design/references/document-roles.md`、`plugins/ndf/skills/requirements-design/references/glossary-format.md`、`plugins/ndf/skills/requirements-design/references/in-progress-work.md`、`plugins/ndf/skills/requirements-design/references/spec-template.md`、`plugins/ndf/skills/requirements-design/SKILL.md`、`plugins/ndf/skills/restart/SKILL.md`、`plugins/ndf/skills/worktree/SKILL.md`、`plugins/ndf/tests/adapters/test_git.py`、`plugins/ndf/tests/core/plan/test_inputs.py`、`plugins/ndf/tests/core/plan/test_inputs_check_rows.py`、`plugins/ndf/tests/core/plan/test_review_units.py`、`plugins/ndf/tests/core/plan/test_units_decide.py`、`plugins/ndf/tests/core/plan/test_units_files.py`、`plugins/ndf/tests/core/test_design_results.py`、`plugins/ndf/tests/core/test_issue_body.py`、`plugins/ndf/tests/core/test_issue_body_read_many.py`、`plugins/ndf/tests/core/test_issue_docs.py`、`plugins/ndf/tests/core/test_places.py`、`plugins/ndf/tests/core/test_requirements_docs.py`、`plugins/ndf/tests/core/test_requirements_history.py`、`plugins/ndf/tests/core/test_run_trailer.py`、`plugins/ndf/tests/domains/crossreview/test_crossreview_documents.py`、`plugins/ndf/tests/domains/docrebuild/test_docrebuild_checked.py`、`plugins/ndf/tests/domains/docrebuild/test_docrebuild_gate.py`、`plugins/ndf/tests/domains/docrebuild/test_docrebuild_run.py`、`plugins/ndf/tests/domains/docrebuild/test_docrebuild_select.py`、`plugins/ndf/tests/domains/hooks/fixtures/wait-corpus.json`、`plugins/ndf/tests/domains/loop/test_acceptance_release.py`、`plugins/ndf/tests/domains/loop/test_loop_acceptance.py`、`plugins/ndf/tests/domains/loop/test_loop_design_tests.py`、`plugins/ndf/tests/domains/materials/test_materials_cli.py`、`plugins/ndf/tests/domains/records/test_design_check.py`、`plugins/ndf/tests/domains/records/test_issues_cmd.py`、`plugins/ndf/tests/domains/records/test_issues_decide.py`、`plugins/ndf/tests/domains/records/test_mvv_gate.py`、`plugins/ndf/tests/domains/records/test_mvv_gate_bound.py`、`plugins/ndf/tests/domains/records/test_mvv_gate_table.py`、`plugins/ndf/tests/domains/records/test_requirements_cmd.py`、`plugins/ndf/tests/domains/release/test_acceptance_record.py`、`plugins/ndf/tests/progress/gate/test_gate_answer.py`、`plugins/ndf/tests/progress/gate/test_gate_design_record.py`、`plugins/ndf/tests/progress/gate/test_gate_reread_direct.py`、`plugins/ndf/tests/progress/test_command.py`、`plugins/ndf/tests/progress/test_design_record.py`、`plugins/ndf/tests/progress/test_invoke_issue_copies.py`、`plugins/ndf/tests/progress/test_invoke_refactor.py`、`plugins/ndf/tests/progress/test_plan_idle.py`、`plugins/ndf/tests/progress/test_requirements_stage.py`、`plugins/ndf/tests/progress/test_run.py`、`plugins/ndf/tests/progress/test_units_invoke.py`、`plugins/ndf/tests/progress/test_units_parallel.py`、`plugins/ndf/tests/progress/test_units_run.py`、`plugins/ndf/tests/progress/test_units_sync.py`、`plugins/ndf/tests/progress/test_units_unit_file.py`、`plugins/ndf/tests/support/sprint_fixture.py`、`scripts/tests/test_ci_heavy_skip.py` |

## 未確認のまま残ること

| 項目 | 内容 |
| --- | --- |
| 開いている Issue のうち、実装がマージ済みで確定仕様化だけが残った件数 | 実装の最初の単位で `check` と `gh pr list` の突き合わせを行って分かる。要求仕様書も未確認と書いている |
| 要求の工程の出力に旧い形のパスがある状態から、`ndf progress retry` で続けられるか | 実装でその状態を作って試す |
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
