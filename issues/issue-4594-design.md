# 実装の工程: ユニットの PR が Draft のままでも、レビューと CI が済めば人の手当てなしでスプリントブランチへマージされる（#4594）

これまで、実装の工程はユニットの PR が Draft かを確かめずに `ndf ci merge` を打っていたため、Draft の PR は GitHub に断られ、停止理由 `not_ci` で止まっていた。この設計では、実装の工程がユニットの PR をマージする直前に PR を読み、Draft なら Draft を外してから `ndf ci merge` を打つ。外せなければマージを打たずに、Draft のままであることを書いて止まる。あわせて、手順書の「Draft の PR を出す（`pr-draft`）」の記述を、実装のプランの今の振る舞いに合わせる。採らなかった案は「決定の記録」に、調べた GitHub の API は末尾の「外部の調査」にある。

## 今の姿

何が起きたか・目的・受け入れ条件は要求仕様書（[issue-4594-requirements.md](./issue-4594-requirements.md)。要求の正）にある。この文書は「どう解くか」と「なぜその解き方か」だけを書く。

ユニットのマージは、次の 2 つがそろったときだけ行う（`plugins/ndf/src/ndf/progress/units_flow.py` の `resume_of` が `merge` を返す条件）。

- ユニットの実装のプラン（CI の待ち `ci` とレビューを含む）が成功した
- レビューした HEAD が作業場所の HEAD と同じである

マージは `units_invoke.py` の `merge_unit` が `ndf ci merge` を子プロセスで打つ。

```mermaid
graph TD
    A["ユニットの実装のプラン<br/>（CI の待ちとレビューが成功）"] --> B["merge_unit<br/>★ 変える所"]
    B --> C["ndf ci merge --pr N --reviewed=…"]
    C -->|Draft の PR| D["GitHub が断る（HTTP 405）<br/>→ not_ci で止まる"]
    C -->|Draft でない PR| E["スプリントブランチへマージ"]
```

**根本原因**: ユニットの PR が Draft のままマージに着くと、それを外す処理がどこにも無い。PR を読む型（`plugins/ndf/src/ndf/adapters/github_pulls.py` の `Pull`）も Draft かどうかを持たない。マージを断られた後の分類（`plugins/ndf/src/ndf/adapters/github_merge.py` の `_REFUSAL_KINDS`）は、Draft を `not_ci` にまとめる。

**手順書との食い違い**: `plugins/ndf/skills/development-workflow/SKILL.md` の「テストを CI に寄せる」の 4 は、実装のプランが Draft の PR を出す（`pr-draft`）と書く。今の実装のプランのステップは `pr`（`gh pr create` を Draft の指定なしで打つ）である。`pr-draft` はどのテンプレートにも無い（`git grep -n "pr-draft" plugins/ndf/contracts` が 0 件。2026-12-07 に確かめた）。

## 文脈と制約

- Draft を外すのは、レビューの収束と CI の通過を確かめた後だけである（受け入れ条件 2）
- Draft でないユニットの PR の流れは今と同じにする（受け入れ条件 3）
- `ndf ci merge` と `ndf progress` の引数と結果 JSON の形は変えない
- スプリントの PR の Draft の扱い（工程「Pull Request」が外す）と、`issue-plan-strategy` の手順は扱わない
- GitHub の REST API の「PR の更新」は Draft を外す項目を持たないので、GraphQL の mutation で外す（外部の調査 STD1・STD2）

## 解き方の全体像

この設計では、`merge_unit` が `ndf ci merge` を打つ前に PR を 1 回読み、Draft なら Draft を外す。

```mermaid
graph TD
    A["merge_unit（プランとレビューが成功した後）"] --> B["PR を読む"]
    B -->|Draft でない| D["ndf ci merge（今と同じ）"]
    B -->|Draft| C["Draft を外す（GraphQL の mutation）"]
    C -->|外せた| D
    C -->|外せない| E["マージを打たずに precondition で止まる<br/>説明: PR #N は Draft のまま"]
```

この設計では、次のようにする。

- Draft かどうかは、PR を読む型 `Pull` に足す値（REST の `draft`・GraphQL の `isDraft`）で見る
- Draft を外す操作は、GitHub の adapter（`plugins/ndf/src/ndf/adapters/github.py`）の 1 つの関数にする。この関数は書き込みの制御（`write_gate`）を通す
- 手順書の「テストを CI に寄せる」の 4 には、次の 2 つを書く
  - 実装のプランは、実装の後に Draft でない PR を出す（ステップ `pr`）
  - Draft の PR でも、ユニットのマージの前に工程が Draft を外す

## 決定の記録

### 決定 1: Draft を外す時点をレビューと CI の後に限るため、Draft を外すのをユニットのマージの直前（`merge_unit`）に置く

- 質問: ユニットの PR の Draft を、どこで外すか
- 選んだ案: `merge_unit` が `ndf ci merge` を打つ直前に PR を読み、Draft なら外す
- 理由: `merge_unit` に着くのは、ユニットの実装のプラン（CI の待ちを含む）とレビューが成功し、レビューした HEAD が今の HEAD と同じときだけである。ここで外せば、レビューの途中や CI が落ちているときに外すことが無い（受け入れ条件 2）。ユニットの PR を作り、マージの時期を決めるのも実装の工程なので、Draft を外す判断も同じ所に置ける
- 採らなかった案: `ndf ci merge` が、送る直前に Draft の PR を一律に Draft でなくする（リリースの PR や `merged` の手順など、ユニット以外のすべてのマージの振る舞いが変わる。人が「まだマージしない」という意思表示として Draft にした PR まで外す）
- 採らなかった案: 実装のプランの最後に Draft を外すステップを足す（プランを流し直すときにもステップが走り、マージへ進まない回でも Draft が外れる。マージだけを実行し直す回ではプランが流れないので外れない）
- 代償: ユニットのマージのたびに、PR を読む API の呼び出しが 1 回増える
- 根拠: Value 3「同じ手順は毎回同じ結果になる」・Value 9（MVV バージョン 11）

### 決定 2: 止まった理由を結果から読めるようにするため、Draft を外せなければマージを打たずに `precondition` で止まる

- 質問: Draft を外せなかったとき（権限が無いなど）に、どう止まるか
- 選んだ案: `ndf ci merge` を打たず、停止理由 `precondition` で止まる。説明に「PR #N は Draft のまま」と、外せなかった理由（GitHub の応答）を書く
- 理由: 外せないままマージを打つと、GitHub に断られて `not_ci` で止まり、Draft が原因だと結果から読めない（要求の「なぜ困るか」）。`precondition` は、前提がそろわないために進めない止まりの種類で、受けた側は説明を読んで Draft を外せば実行し直せる
- 採らなかった案: 外せなくても `ndf ci merge` を打ち、断られた結果をそのまま返す（受け入れ条件 4 の「マージを試さずに止まる」に合わない）
- 代償: 権限の無い作業者では、Draft のユニットの PR は今と同じく人の手当てで止まる（止まる理由が読めるようになるだけである）
- 根拠: Value 1「AI が決められないことは、理由と根拠を添えて人へ戻ってくる」（MVV バージョン 11）

### 決定 3: GitHub への書き込みを 1 か所で制御するため、Draft を外す操作を adapter の GraphQL の mutation で行う

- 質問: Draft を外す操作を、GitHub の CLI（`gh pr ready`）で行うか、NDF の GitHub の adapter から API で行うか
- 選んだ案: adapter（`plugins/ndf/src/ndf/adapters/github.py`）に、GraphQL の mutation `markPullRequestReadyForReview` を送る関数を 1 つ足す
- 理由: NDF の GitHub への書き込みは、adapter の書き込みの制御（`write_gate`）と API の上限の扱いを通る。adapter から送れば、失敗の理由も GitHub の応答として受け取れ、決定 2 の説明に書ける。REST の PR の更新は Draft を変えられない（STD2）
- 採らなかった案: `gh pr ready <番号>` を子プロセスで打つ（書き込みの制御と API の上限の扱いを通らず、失敗の理由を終了コードと標準エラーから読むことになる）
- 代償: adapter に PR の node ID を読む処理と mutation の文が 1 つずつ増える
- 作り方: 自前で作る・標準に倣う
- 比べた候補: STD1 / STD2 / LIB1
- 根拠: Value 9「責務の分かれた設計で作られる」（MVV バージョン 11）。STD1

### 決定 4: 手順書と実装を 1 つの事実にそろえるため、手順書から `pr-draft` を消し、今のステップ `pr` の振る舞いを書く

- 質問: 手順書の「Draft の PR を出す（`pr-draft`）」を、実装に合わせるか、実装を手順書に合わせるか
- 選んだ案: 手順書を実装に合わせる。実装のプランは実装の後に Draft でない PR を出し（ステップ `pr`）、Draft の PR でもユニットのマージの前に工程が外すと書く
- 理由: 今のプランは Draft で PR を作らない。2026-11-28 14:31 UTC より後にスプリントブランチ宛てに作られた PR 188 件のうち、Draft の記録のあるものは 0 件である（要求仕様書の「今の姿」）。Draft で作る方針の見直しは要求の対象範囲の外である
- 採らなかった案: 実装のプランに Draft で PR を作るステップを戻す（Draft の方針の見直しは要求の「含まない」にあり、この Issue で決めない）
- 代償: 無し（手順書の記述だけを変える）
- 根拠: Value 14「判断の理由が残り、語がそろっている」（MVV バージョン 11）

## 影響と危険

- **働く範囲**: 利用先のリポジトリでも働く。実装の工程でユニットの PR をマージするすべてのリポジトリに効く
- **プロジェクトごとに違うもの**: 無い（設定も引数も足さない）
- **当たるモード**: ユニットに分けて実装する工程を通るモード（`standard`・`legacy-refactor`）
- **壊れうる箇所**: Draft を外すと、GitHub は PR のイベント `ready_for_review` を出す。このイベントで動くワークフローがあるリポジトリでは、マージの前に CI がもう 1 度走る。`ndf ci merge` はマージ先の規則が求めるチェックを GitHub に任せるので、マージがその CI を待つことがある
- **残る食い違い**: 確定仕様 `docs/specifications/ndf-ci-only-tests.md` も `pr-draft` を書く。ただし、その節は 10 系の実装（`supervise_lib`）の並び全体を書いている。この Issue の対象範囲（`development-workflow` の手順書）の外である。確定仕様の書き直しは別の Issue にする
- **同じファイルを触る別の変更**: 同じスプリントのほかの Issue は、`units_invoke.py`・`github_pulls.py`・`github.py`・`development-workflow/SKILL.md` を変えない

### 代表のリポジトリでの振る舞い

| 代表のリポジトリ | 設定の要点 | 直した後に起きること | この種類で扱えなくなること |
| --- | --- | --- | --- |
| Web サービス（ユニットに分けて実装する） | GitHub の PR でユニットをマージする | Draft のユニットの PR も、工程が Draft を外してマージまで進む | 無し |
| モバイルアプリ（PR を Draft で出す運用がある） | 人が Draft で PR を作ることがある | ユニットの PR は、レビューと CI の後に工程が Draft を外す。ユニット以外の PR は変わらない | 無し |
| 業務文書だけ（ユニットに分けないことが多い） | ユニットの PR を持たないことがある | ユニットの PR が無ければ通らないので、変わらない | 無し |

### このリポジトリだけの事情

- 無し（設定の値を足さず、ai-plugins の運用で決めた値に依らない）

## テスト設計

| 受け入れ条件・不変条件 | どの振る舞いで縛るか | どう壊したら落ちるべきか |
| --- | --- | --- |
| 1 | Draft のユニットの PR で `merge_unit` を呼ぶと、Draft を外す操作の後に `ndf ci merge` を打ち、マージした結果を返す | Draft を外す処理を消すと、外す操作が呼ばれず落ちる |
| 2 | Draft を外す操作は `merge_unit` の中でだけ呼ばれ、プランが成功しレビューした HEAD が今の HEAD と同じときに限る（`resume_of` が `merge` を返す条件） | Draft を外す操作をプランのステップか `merge_unit` より前に移すと、プランが止まった回にも呼ばれて落ちる |
| 3 | Draft でないユニットの PR では、Draft を外す操作を呼ばずに今と同じ引数で `ndf ci merge` を打つ | Draft でない PR にも外す操作を呼ぶと落ちる |
| 4 | Draft を外す操作が失敗すると、`ndf ci merge` を打たずに停止理由 `precondition` で止まり、説明に「Draft のまま」と PR の番号が入る | 失敗を無視して `ndf ci merge` を打つと落ちる |
| `Pull` の読み方 | REST の `draft` と GraphQL の `isDraft` から、Draft かどうかを読む | どちらかの読み方を消すと、その経路で Draft を読めず落ちる |

受け入れ条件 5（手順書の記述）は `.md` の文言なので、テストで縛らない（文言を照合するテストは書かない決まり）。設計 PR と実装 PR のレビューで、手順書に `pr-draft` が無く、記述がステップ `pr` の振る舞いと合うことを読んで確かめる。

## 設計の結果

| 課題 | 扱い | 統合先 | 触るファイル |
| --- | --- | --- | --- |
| #4594 | 実装する | — | `plugins/ndf/src/ndf/progress/units_invoke.py::merge_unit`、`plugins/ndf/src/ndf/adapters/github_pulls.py::Pull`、`plugins/ndf/src/ndf/adapters/github.py`、`plugins/ndf/skills/development-workflow/SKILL.md`、`plugins/ndf/tests/progress/test_units_invoke_draft.py`（新設）、`plugins/ndf/tests/adapters/test_github_mark_ready.py`（新設） |

## 外部の調査

| 種類 | 調べるか | 理由 |
| --- | --- | --- |
| 標準・仕様 | 調べる | Draft を外す手段と、Draft かどうかを読む値が GitHub の API にどう定められているかを確かめる |
| 主要な製品 | 調べない | マージの前に Draft を外すかは NDF の工程の決まりで、GitHub の API の外に比べる製品の機能が無い（検索はしていない） |
| ライブラリとサービス | 調べる | NDF がすでに使う GitHub の CLI（`gh`）と、adapter の GraphQL のどちらで外すかを決める |

### 標準・仕様

| # | 標準・仕様 | 何を定めているか | 設計への反映 | 出典 |
| --- | --- | --- | --- | --- |
| STD1 | GitHub GraphQL API の mutation `markPullRequestReadyForReview` と `PullRequest.isDraft` | PR を「レビューの準備ができた」（Draft でない）状態にする。`mergeStateStatus` の `DRAFT` は非推奨で、Draft かは `isDraft` で読む | Draft を外す操作にこの mutation を使い、Draft かは `isDraft` で読む | https://docs.github.com/en/graphql/reference/pulls （2026-12-07 取得） |
| STD2 | GitHub REST API の「Get a pull request」「Update a pull request」 | PR の応答は `draft`（真偽値）を持つ。PR の更新の引数は `title`・`body`・`state`・`base`・`maintainer_can_modify` で、Draft を変える引数を持たない | REST で読んだ PR は `draft` で Draft かを読む。外す操作は REST ではなく STD1 の mutation で行う | https://docs.github.com/en/rest/pulls/pulls （2026-12-07 取得） |

### ライブラリとサービス

| # | 候補 | バージョン | ライセンス | 最後のリリースの日付 | 終了のアナウンス | 要件を満たすか | 出典 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| LIB1 | GitHub CLI の `gh pr ready` | 手元に入っているバージョン（`gh pr ready --help` で確かめた） | MIT | 確かめていない | 確かめていない | 外すことはできる。ただし adapter の書き込みの制御（`write_gate`）と API の上限の扱いを通らず、子プロセスの終了コードから失敗の理由を読むことになる | `gh pr ready --help`（2026-12-07 実行） |

### 確かめられなかったこと

| 対象 | 試した手段 | 結果と理由 |
| --- | --- | --- |
| LIB1 の最後のリリースの日付・終了のアナウンス | 試していない | 採らない候補で、決定の材料にならないため取得しなかった |
| 既に Draft でない PR に mutation を送ったときの応答 | 試していない | 公開のリポジトリへ書き込みを送ることになるため、設計の時点では送らない。この設計は Draft のときだけ送るので、応答の形に依らない |

調べた量: 候補 3 件・取得の試み 5 回。
