# リリースの手順とサブコマンド

**リリースの書く操作（リリースブランチの組み立て・マージ・リリース記録・タグと GitHub Release）は、利用者のリポジトリの
workflow が `ndf release-steps` で打つ。** 会話のセッションが打つのは、承認資料を組む・見せる・回答を書く 3 つと、
リリースの後の確かめだけである。workflow の置き方と、会話のセッションとの分け方は [release-workflow.md](release-workflow.md) にある。

この文書は 4 つを持つ。リポジトリに固有のリリースの手順（`.ndf/release.json`）の書き方・サブコマンドの読み方・
リリース記録・退避先の回収である。

## 例: 正式版 2.4.0 を出すリポジトリ

正式版を出すたびに、リリースの Pull Request へ計測の記録を載せたいリポジトリがあるとする。

```json
{
  "version": 1,
  "steps": [
    {
      "name": "計測の記録",
      "stage": "production",
      "command": ["python3", "tools/snapshot.py", "--released", "{version}"],
      "writes": ["docs/metrics/"],
      "guide": "docs/metrics/README.md",
      "timeout_seconds": 600
    }
  ]
}
```

workflow の `assemble`（`ndf release-steps assemble --channel production`）が、版数と CHANGELOG を書いた後に
`python3 tools/snapshot.py --released 2.4.0` をリポジトリの根で実行し、書いたファイルを `release/v2.4.0` のコミットへ入れて
リリースの Pull Request を作る。**会話のセッションでは手順を走らせない。**

`assemble` は `guide` を読まない。リリースの Pull Request ができたら、エージェントが `docs/metrics/README.md` を読み、
判断の要る部分だけを `release/v2.4.0` へ書き足してコミットする。書き足すと HEAD が動くため、承認資料の提示（`present`）の前に行う。

## 段階の値

| `stage` | 走る時点 |
| --- | --- |
| `production` | 本番の組み立て（`assemble --channel production`） |
| `dev` | 開発版の組み立て（`assemble --channel dev`） |
| `verify` | リリース後のテスト。`ndf release-steps` は流さない。リリース後テストで、記録の前に手で打つ |

## 設定の項目

形は [../schemas/release.schema.json](../schemas/release.schema.json) が定める。

| 項目 | 必須 | 何を決めるか |
| --- | --- | --- |
| `version` | 必須 | 設定の形のバージョン。`1` だけを読む |
| `steps` | 任意 | コマンドの並び。書いた順に実行し、最初に落ちたコマンドで止める。無ければ手順なし |
| `steps[].name` | 必須 | 出力と完了報告に出す名前 |
| `steps[].stage` | 必須 | `production` / `dev` / `verify` |
| `steps[].command` | 必須 | 引数の配列。シェルを通さない。`{version}` を配るバージョンで置き換える（置き換えるのはこの 1 つだけ） |
| `steps[].writes` | 任意 | コマンドが書くパスの前置き（根からの相対）。`[]` は何も書かないコマンド |
| `steps[].guide` | 任意 | エージェントが判断する部分の手引き |
| `steps[].timeout_seconds` | 任意 | コマンド 1 つの時間の上限。既定 600、1 以上 |
| `undistributed` | 任意 | リリース対象に関わらないファイルの形。既定（テストのファイルの表）へ足す |
| `bump_undistributed` | 任意 | リリース対象に関わらない変化だけの単位もバージョンを上げるか（既定は偽） |
| `changelog` | 任意 | CHANGELOG のファイル（既定は根の `CHANGELOG.md`） |

**`writes` の外を変えたら送らない。** `assemble` はコミットの前に、変わったファイルがバージョンの保存先・CHANGELOG・
`writes` の中かを確かめ、外が変わっていればリリースブランチを送らずに止まる。コマンドの成否は終了コードだけで決まる。

## 結果の読み方

どのサブコマンドも結果 JSON（[result.schema.json](../../../contracts/schemas/result.schema.json)）を標準出力の最後の 1 行に出す。
`status` と終了コードの区分、`cause.kind`（停止理由）の意味は [終了コードと停止理由](../../../docs/contracts/exit-codes.md) にある。
止まったら `summary` と `next` を読む。

| 止まり方 | 起きること | どうするか |
| --- | --- | --- |
| `check_failed`（1） | 設定の手順のコマンドが 0 以外で終わった・時間切れ | `summary` の手順の名前と標準エラーの末尾を読んで直す。直すまでリリースの Pull Request を作らない |
| `precondition`（3） | 設定が読めない（壊れた JSON・未対応の `version`・必須の項目が無い・値が不正）・`writes` の外を変えた | `summary` の項目を直す |
| `refused`（1） | 本番ブランチ宛ての別のリリースの PR が開いている・回答の時点で HEAD が動いた・タグが別のコミットを指す | `summary` を報告して止まる |

**止まったものを通ったと報告しない。** 走らなかったコマンドを、通ったと書かない。

## サブコマンド

| 場 | サブコマンド | すること |
| --- | --- | --- |
| 会話のセッション | `materials` | ブランチを作らずに承認資料を組む（含む PR・上げるバージョン・指示書の変更・届き方） |
| 会話のセッション | `present` | 承認資料を、提示した HEAD の SHA を添えてリリースの PR へコメントする。資料の対象のコミットが今の HEAD でなければ提示しない |
| 会話のセッション | `answer` | 回答を証跡のコメントに書き、PR を読み直して今の HEAD への判定として届いたかを確かめる |
| 会話のセッション | `records` | PR のリリース記録とリリース後テストの記録を読む |
| 会話のセッション | `verification-record` | リリース後テストの記録をリリース記録と同じ PR へ書く（`release-verification`） |
| workflow | `assemble` | リリースブランチを組み立て（版上げ・CHANGELOG・設定の手順）、リリースの PR を作る |
| workflow | `approval-check` | 証跡を読んで判定し、PR の HEAD へ commit status `ndf/release-approval` を付ける |
| 会話のセッション | `approval-state` | `merge` と同じ承認の条件で判定する（`approval.via: review` では GitHub のレビューの承認を読む）。何も書かない |
| 会話のセッション | `pull-checks` | 版上げの PR に含まれる各 PR の最新の CI の結果を取得し、対象の PR と検査の結果を承認資料に貼れる形で出力する |
| workflow | `merge` | 証跡と必須のチェックの後に、ブランチ戦略の設定の `merge` の主体と方式で入れる。要ればベースブランチへ戻す PR も |
| workflow | `record` | 本番ブランチへのマージの後に、含めた PR の各々へリリース記録を書く |
| workflow | `publish` | 本番ブランチへ入ったコミットのバージョンで、タグと GitHub Release のうち足りないものを作る |

```bash
ndf release-steps materials --base <ベースブランチ> --production <本番ブランチ> --channel production --out <承認資料>   # 版上げの PR では使わない（「承認資料の対象のコミットを合わせる」）
ndf document-rebuild gate --gate release --pr <リリースの PR> --material <承認資料> --state-dir <保存先> --out <結果のファイル>   # 以後は outputs.material の資料を使う
ndf release-steps present --pr <リリースの PR> --material <承認資料>   # routes が提示した HEAD と資料の SHA-256 を固定する
ndf release-steps answer --pr <リリースの PR> --answer approved --presented <提示した HEAD> --material-sha256 <資料の SHA-256> --by user   # 承認を得てから
ndf release-steps records --pr <リリース記録の PR>
```

**`answer` は承認を得てから打つ。** `--by` は回答した担い手で、利用者が `user`、MVV 判定で通したときが `mvv` である。
利用者の回答は `present` の routes が固定した `--material-sha256` を渡す。最新の提示の資料と違えば書かれない（資料を差し替えて提示し直したら、新しい資料に回答を取り直す）。`mvv` の回答には渡さない
（`pace: fast` と `pace: auto` だけ。条件は [pace.md](../../development-workflow/references/pace.md)）。管理者の迂回でマージする設定では、
`user` の証跡だけを数える。却下は `--answer rejected` で書く。

**承認を得たリリースを再開するときは、`present` の前に今の判定を読む。** `ndf release-steps approval-state --pr <リリースの PR>` は、`merge` と
同じ承認の条件で判定し、何も書かない（管理者の迂回でマージする場合は、MVV 判定の承認を数えない）。
`outputs.state` が `approved` なら、`gate` と `present` を打たず、承認を取り直さずに続きへ進む。旧いバージョンで得た承認（提示に行 `提示した資料:` が無い）は、
同じ資料を渡しても `present` が新しい形式で提示し直し、その時点で承認が数えられなくなる。
承認者に見せる内容を差し替える必要があるときと、`approved` でないときだけ、承認資料を用意し、`gate` で確かめた資料を `present` で提示して、回答を取り直す。

**承認の後に HEAD が動けば、マージされない。** `merge` は証跡を読み直し、今の HEAD が承認されていることを確かめてから入れる。
承認の後にリリースブランチへコミットを足したら、下の手順で承認資料を作り直し、`gate`・`present` で見せ直して、承認を取り直す。

workflow を置かないリポジトリ（ほかの CI・手元）では、workflow の 4 つを同じ並びで手で打つ（[release-workflow.md](release-workflow.md) の
「ほかの CI から呼ぶ」）。

### 承認資料の対象のコミットを合わせる

**承認資料の行 `提示したコミット:` は、承認するリリースの PR の今の HEAD にする。** 違うと `gate` と `present` が止まる。
承認資料の用意の仕方は、リリースの PR の種類で違う。

| リリースの PR | 承認資料の用意の仕方 |
| --- | --- |
| `assemble` が作った版上げの PR | `materials` は使わない（この PR の HEAD ではないコミットが書かれる）。下の 4 手順で用意する |
| 承認の対象が本番の PR（`approval.target: production_pr`） | `materials` に `--pr <番号>` を足して打つ |
| ベースブランチから本番ブランチへの、版上げをしない PR | ベースブランチの HEAD を取り出した作業ディレクトリで `materials` を打つ |

版上げの PR の 4 手順は次のとおりである。手順 3 は 2 つのコミットの間の差分から分かる項目を、手順 4 は含む PR と検査の結果を確かめる。

1. `gh pr view <番号> --json body --jq .body > <承認資料>` で、`assemble` が PR の本文に書いた承認資料を写す
2. `gh pr view <番号> --json headRefOid --jq .headRefOid` で今の HEAD を読み、行 `提示したコミット:` の SHA をその値に書き換える。
   書き換える前の SHA は、次の手順で使う
3. 2 つのコミットの間の差分を確かめ、承認資料の版数、届き方、利用者向けの変化、指示書と設定の変化を、今の HEAD の内容に合わせて
   書き直す。確かめられない項目があれば、承認を求めずに止めて、その項目を報告する
   - `git fetch <リモート> <書き換える前の SHA> <今の HEAD>` で 2 つのコミットを 1 回で取得する。GitHub の比較 API は、変わったファイルを
     300 件までしか返さないので使わない
   - `git diff --name-only --no-renames <書き換える前の SHA> <今の HEAD>` で、変わったファイルをすべて特定する
   - `git diff <書き換える前の SHA> <今の HEAD> -- <パス>...` で、承認資料の上の項目に関係するファイルだけ差分の中身を読む
   - 2 つの SHA は `...` でつながずに並べて渡す。`...` は共通の祖先との比較になり、コミットを amend して取り消した変更が現れない
4. `ndf release-steps pull-checks --pr <版上げの PR>` を打ち、出力の「含む PR」と「検査の結果」で承認資料の同じセクションを置き換える。
   差分に変更が無くても行う（チェックの結果は、コミットを変えずに変わる）。止まった場合は、承認を求めずに理由を報告する
   - 含む PR は、`assemble` が版上げのコミットに書いた一覧である。リリース記録も同じ一覧の PR に書くので、番号を手で足したり消したりしない
   - `assemble` の後に版上げの PR へ別の PR をマージしていると、このコマンドは止まる。次の順に直す
     1. 版上げのブランチから退避するのは、組み立ての対象のブランチに入れる変更（機能の修正など）だけである。ファイル名や、自動で
        生成したか手で書いたかではなく、変更の目的で選ぶ。このバージョンのために作った次の内容は退避せず、組み立て直した版上げの
        ブランチで作り直す
        - `assemble` が作った版上げのコミット（版数、CHANGELOG のセクション、設定の手順が書き出すファイル）
        - その後に組み直した CHANGELOG の本文
        - 設定の手順の `guide` に従って書き足した内容（冒頭の例では、計測の記録への追記）
     2. 版上げの PR を閉じて、そのブランチを消す。ブランチの削除は戻せないので、削除の方法（`git push --delete`・GitHub の画面・`-D` など）にかかわらず、実行する前に人の承認を得る
     3. 退避した変更だけを、組み立ての対象のブランチ（リリース方式により、本番ブランチ、ベースブランチ、スプリントブランチのどれか）へ、
        そのブランチ宛ての PR でマージする。レビューとマージは、プロジェクトが定める手順に従う。対象が本番ブランチでも、直接コミットや
        直接の push はしない
     4. その PR がマージされたことを確かめてから、`assemble` で組み立て直す

### CHANGELOG の本文

**`assemble` が CHANGELOG のバージョンのセクションに書くのは、見出しと含む PR の題名だけである。** 利用者向けの本文は、
リリースの PR のブランチで LLM が組み直してコミットする（承認資料の提示の前に）。

- 各 PR の本文の `## 利用者向けの変化` の箇条を、1 行目の末尾に `（#番号）` を付けて並べる。字下げした子の箇条は親の項目の下に
  1 ステップの入れ子（`  - `）で残す。セクションが無い・「無し」の PR は題名のまま残す
- PR の本文の `## 移行の手順` の箇条は、バージョンのセクションの `### 移行の手順` の下へ `（#番号）` つきで並べる（0 件なら見出しを作らない）
- 後の PR が `## 置き換える箇条` で指した前の PR の箇条は載せない（下の「置き換える箇条」）
- plugin の README は書き換えない

### 置き換える箇条

同じバージョンの後の PR が前の PR の振る舞いを変えたときは、後の PR の本文に次のセクションを書き、前の PR の「利用者向けの変化」の
箇条を CHANGELOG.md のバージョンのセクションから外す（上の「CHANGELOG の本文」で組み直すとき）。マージ済みの前の PR の本文は直さない。

```markdown
## 置き換える箇条

- #1825: cross-refactoring の init は、対象の Pull Request が Draft でない場合に処理を止める
```

- 1 行に 1 つ、`- #<前の PR の番号>: <前の PR の「利用者向けの変化」の箇条の 1 行目>`。CHANGELOG の案から写してよい
- 比べるときは両側の末尾の `（#N…）` / `(#N…)` を外し、空白の続きを 1 つにする。文が一致した箇条だけを外す
- 指す PR は同じバージョンに含む PR に限る。前の PR の `## 未検証・残る危険` と `## 移行の手順` は外さない

## デプロイの後にリリース記録を置く

**どのリリースの形でも、リリースを実施した後に、実施後の値で `段階: 本番` のリリース記録を置く。**
読む側は Pull Request の本文とコメントのうち最後のリリース記録を読むため、デプロイの後の記録が無いと
本番まで出たスプリントの課題が閉じられない。

| 形 | 置き方 |
| --- | --- |
| workflow でリリースするもの | 本番ブランチへのマージの後に、workflow が `ndf release-steps record --pr <リリースの PR> --production <本番ブランチ> [--production-sha <本番へ入れたコミット>]` を打ち、含めた PR の各々へ書く。同じバージョンの記録が既にある PR には書かない |
| それ以外 | SKILL.md の「出力物」と同じ 3 行の `## リリース記録` を、デプロイした値で記録の Pull Request へコメントで足す |

**バージョン番号を持たないリポジトリでは、記録の `バージョン:` に出したものを指す値（例: `main abc1234`）を書く。**
デプロイの工程の `product_version` と同じ値にする。後の工程（リリース後テスト・課題を閉じる処理）は値の形を問わない。

書いた記録は `ndf release-steps records --pr <PR>` で読む。`record` は書く token の書き手が読み手に信用されるか（write 以上の権限）を
先に確かめ、信用されなければ 1 件も書かずに `precondition`（3）で止まる。`github.token` で書いた記録は読まれない。

**CD の結果は、CD の workflow の実行の結果で読む。** どの workflow のどの実行を読むかは、次の「CD の照会の規則」で決める。

### CD の照会の規則

リリースの工程（SKILL.md の「済んだことを確かめる」）と `ndf progress finish`（下の「手で終えるデプロイの工程」）は、どちらもこの規則で
CD を照会する。入力は、本番の届け先と、本番ブランチに入ったコミットの 2 つである。入力の出所は、それぞれの節に書いてある。

1. **設定は本番ブランチの `.ndf/project.json` から読む。** 作業ブランチの設定は読まない。本番と作業ブランチで CD の定義が違うと、
   本番で動いていない workflow を照会してしまうためである。`ndf progress finish` も本番ブランチの設定を読む
2. **照会する workflow を届け先ごとに決める。** 設定の `branch_strategy.release.deliveries` があれば、まず本番チャネルに当たる行
   （`channel` が `production` か、省略・`null`）に絞り、その中で届け先と同じ `target` の行の `result.workflow` を使う。
   `channel` が `base` の行は、同じ `target` でも検証側の CD なので照会しない。絞った中に同じ `target` の行が無ければ、設定の誤りとして止まる。
   行に `result.workflow` が無ければ、その届け先の GitHub Actions の workflow は照会しない。`deliveries` が無ければ、届け先を問わず
   `release.cd.workflow` を使う
   - この規則は GitHub Actions の workflow を読む場合の規則で、`ndf progress finish` と共通である。`ndf progress finish` は
     コマンドを実行せず、`result.workflow` の無い届け先の CD は確かめない
   - リリースの工程では、`result.workflow` の無い届け先を次のように扱う。行の `result.command` があれば、下の
     「コマンドで照会する」に従って照会し、終了コードを [cd-setup.md](cd-setup.md) のとおり読む（0 は成功・75 は待つ・1 は失敗・
     それ以外は未確定）。自動で届く行（`kind: auto`）に `result` が無ければ、照会できないので、その届け先を未確定とする
     （cd-setup.md の「`result` が無いと結果は常に未確定」と同じ）
3. **同じ workflow は 1 回だけ照会する。** 複数の届け先が同じ workflow を指すなら、本番ブランチとコミットも同じなので、1 回の照会の結果を
   その届け先すべてに使う
4. **実行を 1 件選ぶ。** 本番ブランチに入ったコミットに対する実行のうち、`event` が `push` のものの最新（`created_at` が最も新しいもの）を選ぶ。
   `push` の実行が無い場合だけ、`workflow_dispatch` の最新を選ぶ。ほかのイベントの実行は数えない。別のイベントの実行が成功していても、
   `push` の実行の結果を優先する

実行は、workflow の実行一覧の API をファイル名で直接読み、イベントを指定して 1 件ずつ取る。workflow の ID を引く要求を
挟まないので、1 回の照会は 1 回の API 要求で済む。まず `push` の最新を取る。

```bash
gh api "repos/{owner}/{repo}/actions/workflows/<workflow のファイル名>/runs?branch=<本番ブランチ>&head_sha=<本番ブランチに入ったコミット>&event=push&per_page=1" \
  --jq '.workflow_runs[] | {id, event, created_at, status, conclusion, html_url}'
```

照会が成功して結果が空だった場合に限り、同じ要求の `event=push` を `event=workflow_dispatch` に替えて手動実行の最新を取る。
照会が失敗したときは `push` の実行が無いとは扱わず、照会し直す。イベントを指定するのは、イベントを問わない一覧ではコメントなどで
起きた実行が件数の上限を埋め、`push` の実行が一覧から押し出されるためである（同じ本番コミットで、`push` より新しい
`issue_comment` の実行が 50 件あった例がある）。判定に使わない実行を AI に渡さないためでもある。

#### コマンドで照会する

**照会のコマンドは、確かめた本番のコミットのファイルで実行し、作業ブランチのファイルを実行しない。** コマンドの文字列は本番ブランチの
設定から読むが、相対パスで呼ぶスクリプトは実行した場所の作業ツリーから解決される。作業ブランチで実行すると、本番で承認されていない
スクリプトを、リリースを進める人の権限で実行してしまう。

1. 本番ブランチに入ったコミットを、作業ツリーとは別のディレクトリへ取り出す
   （`git worktree add --detach <一時ディレクトリ> <本番ブランチに入ったコミット>`）
2. そのディレクトリをカレントディレクトリにして、`{revision}` を本番ブランチに入ったコミットの 40 桁の SHA に置き換えたコマンドを実行する
3. 終わったら `git worktree remove <一時ディレクトリ>` で消す

#### 結果の値と、届け先が複数あるときのまとめ方

届け先ごとに次の表の値を決める。

| 値 | 意味 | 続き |
| --- | --- | --- |
| 成功 | 実行が `completed` で `conclusion` が `success`、またはコマンドの終了コードが 0 | リリース後テストへ進む |
| 失敗 | 実行が `success` 以外で終わった、またはコマンドの終了コードが 1 | `段階: 反映失敗（<理由>）` を書いて止まる。デプロイの工程は完了にならず、スプリントは閉じられない |
| 未確定 | 実行が見つからない・待ちの上限に当たった・コマンドの終了コードが 0・1・75 以外・自動で届く行に `result` が無い・本番ブランチに入ったコミットを確かめられない | 未確定と書いてリリース後テストへ進む。リリース後テストが本番の状態を直接確かめ、その記録が無ければスプリントは閉じられない |
| 無し | 本番チャネルへ自動で届く行が無い | 記録に CD の行を足さない |

届け先が複数あるときは、届け先ごとの値を次のようにまとめる。成功した届け先の結果を、照会していない届け先や未確定の届け先に
流用しない。

| 届け先ごとの値 | まとめた値 | 記録とその後 |
| --- | --- | --- |
| 1 つでも失敗がある | 失敗 | 失敗した届け先を `段階: 反映失敗（<理由>）` の理由に書いて止まる |
| 失敗が無く、未確定が 1 つでもある（成功と未確定が混ざる場合を含む） | 未確定 | `CD の結果:` に届け先ごとの値を書き、未確定の届け先の名前を残す。リリース後テストは、未確定の届け先のそれぞれで本番の状態を直接確かめる。1 つでも確かめられなければスプリントは閉じられない |
| すべて成功 | 成功 | リリース後テストへ進む |

待ちの上限と照会の間隔は [completion-check.md](completion-check.md) に従う。読む側は最後の記録を使うため、CD を直して
記録を書き直すと、成功の記録で閉じられる。

## 手で終えるデプロイの工程

**デプロイの工程を `ndf progress finish` で終えるときは、PR のリリース記録と CD の実行の結果が要る。** 出力の `product_version`・
`delivery` は申告なので、それだけでは終えられない。合わないか読めなければ何も書かず、足りないものを返す。承認の扱いは
`progress-tracking` の「承認ゲートを持つ工程を手で終える」にある。回答待ちの後の `next` も、終了を書く直前に同じ記録を確かめ直す。

| 点 | 決まり |
| --- | --- |
| 記録を読む PR | `--record-pr <番号>`。省けば文脈の `release_pr`、無ければ `pr` |
| 数える記録 | 信用する書き手（write 以上の権限）の、workflow の記録か手の `## リリース記録`。文脈の `pr` を含み、バージョンが出力の `product_version` と同じもの。リリース単位ごとの最新を見る |
| 受ける段階 | workflow の記録と、`段階: 本番` の手の記録。`反映失敗`・`検証` は断る。バージョンの読めない `反映失敗` が選んだ記録より後にあっても断る |
| 開き直した工程 | 直近の開き直しより後に書いたコメントの記録だけを数える。PR の本文は数えないので、記録はコメントで置き直す |

CD の実行は、上の「[CD の照会の規則](#cd-の照会の規則)」で読む。`finish` が規則へ渡す入力は、本番の届け先が出力の `delivery.target`、
本番ブランチに入ったコミットがリリースの PR のマージコミットである。規則で届け先の行が無いときは、止まる代わりに `finish` を断る。

| CD の実行 | `finish` の扱い |
| --- | --- |
| 成功 | 受ける |
| 成功以外で完了 | 断る |
| 実行が無い・完了していない・マージコミットが分からない | 手の記録の `CD の結果:` が `未確定` なら受け、`cd_result: unknown` を残して警告する。ほかは断る（完了を待つか、未確定の記録を置く） |

**リリースしないで終えるときは `--no-release` を付ける。** 読む PR の最新のリリース記録が、`段階: デプロイなし（<理由>）` で
`スプリント:` に文脈の `pr` を含むことが条件である。出力に `product_version`・`delivery` を書かない（`mvv_gate` も求めない）。
承認ゲートは省かず、承認資料に「リリースせずにこの工程を終える」と理由が出る。終了を書くと、`product_version` を入力に持つ未着手の
工程（リリース後テスト）を無効にし、デプロイの工程を開き直すと有効に戻す。

## 退避先の回収

**本番へ出したら、そのバージョンに入ったブランチの退避先を回収の候補として挙げ、人の承認を得てから消す。**
`merged` が worktree を外すときに退避したファイル（`<共通の git ディレクトリ>/ndf/worktree-trash/`）は、
戻す必要が出るのが本番の前だけだからである。ただし退避先は Git にも本番のコミットにも無い利用者のファイル
（手で直した `.env`・未追跡のメモ）を含み、消すと戻せない。**本番の承認はこの削除の承認を兼ねない**
（共通原則の C3・C4）。候補（退避先のパスと `du -sh <退避先>` の容量）を人へ示し、`AskUserQuestion`（`metadata.source` は `ndf-ask:redline:C4`）で承認を得たときだけ、承認した退避先の名前を
`--yes --only <名前>...` で渡して消す。名前の外の退避先（候補を挙げた後に増えたもの）は消さない。
承認が無ければ退避先は残す。本番へ出たコミット（タグ・本番チャネルのブランチ）を渡して打つ。開発版のデプロイでは打たない。

```bash
ndf worktree trash --ref <本番に出たコミット>        # 候補を挙げるだけ（消さない）。next に候補の名前を並べた消す 1 行が載る
ndf worktree trash --ref <本番に出たコミット> --yes --only <承認した退避先>...  # 承認した名前だけを消す
```

候補の件数（`metrics.candidates`）・消した退避先の件数（`metrics.removed`）を完了報告に書く。
退避先とジャーナルの形は `merged` の SKILL.md にある。

## 設定したリリースの形で組むサブコマンド

`ndf release-steps` の `materials`・`assemble`・`publish` は、設定 `.ndf/project.json` の `branch_strategy.release`
（リリースの形・バージョンの保存先・名前の書式）とリリース方式で動く。プラグインの登録の無いリポジトリでも組む。
workflow からの起動は [release-workflow.md](release-workflow.md) にある。

例: Flutter のリポジトリ（`release_branch`・ベースブランチ `dev`・本番ブランチ `prod`・保存先 `pubspec`・タグ `v{version}`）で、スプリント `sprint/a` と `sprint/b` を集めて
承認資料を組む。

```bash
ndf release-steps materials --base dev --production prod --channel production --units sprint/a sprint/b --out materials.md
```

承認資料には届き方の行と、`r: 1.2.2 → 1.2.3（範囲の起点 <SHA>）` の形のバージョンの行が出る。

| 引数 | 渡すとき |
| --- | --- |
| `--units <ブランチ>...` | リリース方式が `release_branch`（`materials`・`assemble`）。本番ブランチの HEAD へ順に `--no-ff` でマージした先頭を範囲の終点にする |
| `--pr <番号>` | 承認の対象が `production_pr`（`materials`）。その PR を範囲にする。`assemble` はバージョンアップの PR を作らない |
| `--plugin <単位>` | バージョンの単位が複数あるとき（保存先 `plugin`）、リリースブランチの名前に使う単位 |

範囲の起点はリリース方式で決まる。`merge_base_branch` は本番ブランチの HEAD、`trunk` の `release_pr` と `release_branch` は
バージョンの単位ごとの前のリリースの起点（タグ・今のバージョンが保存先に入ったコミット・本番ブランチの最初のコミットの順）である。

| 設定のキー（`branch_strategy.release`） | 既定 | 例 |
| --- | --- | --- |
| `tag` | 無し（必須。`null` はタグを作らない） | `v{version}`・`{plugin}--v{version}` |
| `branch` | `release/v{version}` | `rel-{version}` |
| `changelog_heading` | `## [{plugin} {version}] - {date}` | `## [{version}] - {date}`（Keep a Changelog） |

リリース対象外のファイルの既定は、テストのファイルの表（`contracts/domains/test-files.json`）のすべての行である。
`.ndf/release.json` の `undistributed` に書いた形は、この既定へ足される。

停止理由（結果 JSON の `cause.kind`）:

| 種類 | 起きること |
| --- | --- |
| `precondition` | 扱わないリリースの形（リリースの形の表 `contracts/domains/release-forms.json` で `supported` が偽）・保存先の種類が無い・保存先のバージョンが読めない・`--units` か `--pr` が無い・スプリントの衝突・リリースブランチが既にある |
| `not_applicable` | バージョンを上げる変化が無い・リリース方式がバージョンアップの PR を作らない（`assemble`）・`tag` が `null`（`publish`） |
| `refused` | 本番ブランチ宛ての別のリリースの PR が開いている・同じ名前のタグが別のコミットを指している（`publish`） |
