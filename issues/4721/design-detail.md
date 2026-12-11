# コードレビュー: main をマージしただけの変更でコードレビューを必要と判定しないようにする詳細設計（#4721）

元の設計書: [issue-4721-design.md](design.md)

この文書は元の設計書と並べて読む。次の語と番号は、元の設計書で説明している。

| 語・番号 | 説明のある場所 |
| --- | --- |
| 集めた時点 G（`gathered`）・M・取り込んだ main の最新 B・相手役 | 「今の姿」 |
| 決定 1〜3（決定 2 の契約・決定 3 の手順を含む） | 「決定の記録」 |
| 受け入れ条件・不変条件 I1・I2 | 「テスト設計」と「ドメインモデル」 |

## モジュールマップ

```text
plugins/ndf/src/ndf/
├── adapters/
│   └── git_merge.py                # MergedStart・merged_tree・left_out_end・merged_start を置く（git.py の行数の上限のため分けた）
├── domains/crossreview/
│   ├── changes.py                  # _merged_tree を消し、merged_since が git_merge.merged_start を呼ぶ。求め済みの E を end で渡す
│   ├── reviewing.py                # 起点と HEAD の組ごとに E（left_out）を求め、merged_diff が開閉と E を merged_since へ渡す
│   ├── drive.py                    # ラウンドの記録に E を書き、再利用と差分の起点の条件に今回の E を渡す
│   ├── scope_decide.py             # 記録の E と今回の E で、収束の再利用と差分の起点を決める
│   ├── round_scope.py              # 差分の起点で、前に差し引いた変更が戻らないかを Git で確かめる
│   ├── local_scope.py              # review-scope が、取得済みのマージ先の参照から E を求めて同じ条件で照らす
│   └── threads.py                  # PR のスレッドの照会で PR の状態（state）も読み、ReadPr に持たせる
└── progress/
    └── command.py                  # code_in_unreviewed_diff が git_merge.merged_start を呼ぶ
plugins/ndf/tests/
├── adapters/
│   └── test_git_merged_tree.py *   # 移した処理の契約
└── progress/
    └── test_command.py             # 判定の受け入れ条件
```

依存の向き（変更後）: `progress/command.py` と `domains/crossreview/changes.py`・`reviewing.py` が、どちらも `adapters/git_merge.py` を読む。`git_merge.py` はどちらも読まない。読んでよい向きは依存の向きの表（`plugins/ndf/src/ndf/checks/children.json`）が決める。この表は、パッケージをまとまり（表では「子」と呼び、AD1・P1a・M5 などの名前を付ける）に分け、まとまりごとに、読んでよいまとまりと順番の数を決めている。Git を扱う層（`adapters/git.py` を含む AD1）は順番 3、工程（`progress/command.py` を含む P1a）は順番 4、cross-review（`domains/crossreview/` の M5）は順番 7 である。`adapters/git_merge.py` も AD1 に入る。工程と cross-review はどちらも Git を扱う層を読めるが、工程は cross-review を読めない。変更の後も、下の層から上の層への読み込みは無く、循環も無い。

分け方の理由: 決定 2。比較の起点を決める処理は Git の操作（merge-base・祖先の確かめ・`merge-tree`）だけでできているので、両方が読める Git を扱う層に置く。`adapters/git.py` は行数の上限に近いので、`adapters/git_merge.py` に分けて置く。マージ先の先頭をどこから読むか（決定 3）は工程の判定だけが使うので、`command.py` に置く。

| パス | 種類 | 役割 1 文 | 依存する先 | クラスまたはモジュール | メソッドと最上位の関数 |
| --- | --- | --- | --- | --- | --- |
| `plugins/ndf/src/ndf/adapters/git_merge.py` | 新設 | 差し引く変更の終わり E を決め、集めた時点 G と E を自動マージして比較の起点として返す | `git_parse`（`FULL_SHA`） | モジュール `git_merge` | `MergedStart`（新設）、`merged_tree`（新設。`changes._merged_tree` を移す）、`left_out_end`（新設）、`merged_start`（新設） |
| `plugins/ndf/src/ndf/domains/crossreview/changes.py` | 変更 | 相手役へ渡す差分を、移した処理で求めた起点から作る | `adapters.git_merge` | モジュール `changes` | `merged_since`（変更。引数 `opened`・`end` を足す）、`_merged_tree`（削除） |
| `plugins/ndf/src/ndf/domains/crossreview/reviewing.py` | 変更 | 相手役へ渡す差分を求めるとき、読んだ PR が開いているかと E を渡す | `changes`、`threads`、`adapters.git_merge` | モジュール `reviewing` | `merged_diff`（変更）、`target_base`（新設）、`left_out`（新設）、`ReviewingRun`（欄 `read_pr` を足す。`drive._Run` は既に持つ） |
| `plugins/ndf/src/ndf/domains/crossreview/threads.py` | 変更 | PR のスレッドと head を読む照会で、PR の状態も読む | — | モジュール `threads` | `THREADS_QUERY`（`state` を足す）、`ReadPr`（欄 `opened: bool = False` を足す）、`GitHubPort.read_pr`（変更） |
| `plugins/ndf/src/ndf/progress/command.py` | 変更 | 集めた後のコードレビューが必要かを、移した処理で求めた起点から決める | `adapters.git`、`adapters.github`、`core.branch_strategy` | モジュール `command` | `code_in_unreviewed_diff`（変更）、`_remote_tip`（変更。`_remote_unreviewed_range` を置き換える）、`_merge_tip`（新設）、`_pr_target`（新設）、`_code_touched`（新設）、`range_names`（新設）、`_code_since`（新設）、`range_diff_kinds`（呼ぶ関数を `range_names` に分けるだけ） |
| `plugins/ndf/tests/adapters/test_git_merged_tree.py` | 新設 | 移した処理の 3 つの返り方を縛る | `adapters.git` | — | — |
| `plugins/ndf/tests/progress/test_command.py` | 変更 | 判定の受け入れ条件 3〜6 と決定 3 を縛る | `progress.command` | — | — |

`plugins/ndf/src/ndf/adapters/github.py` は変えない（設計書の「設計の結果」の触るファイルからも外した）。スプリントのブランチを head に持つ開いた PR とそのマージ先は、既にある `GitHub.open_pulls_of_head` が返す `Pull.base_ref` で読める。

設計の結果に無いファイルを 1 つ直す。`plugins/ndf/tests/domains/crossreview/test_crossreview_follow_base.py` は `changes._merged_tree` を呼んでいる。この呼ぶ先を `git_merge.merged_tree` に変える。

## 比較の起点を決める処理（Git を扱う層）

満たす決定: 決定 1、決定 2、受け入れ条件 1・2・4、不変条件 I1・I2

分け方の理由: 決定 2 の契約を 1 つの関数 `merged_start` にし、`merge-tree` の起動と出力の読み取りを `merged_tree` に分ける。`merged_tree` は今の `changes._merged_tree` を中身を変えずに移したものである。テスト（`test_crossreview_follow_base.py`）が誤りの文を直接確かめているため、関数を分けたまま残す。`merged_start` は、求め済みの差し引く変更の終わり（下の E）を省略できる引数で受ける。E を既に求めた呼び手が、merge-base も祖先の確かめも打ち直さないためである。この設計では、`reviewing.merged_diff` が、起点と HEAD の組ごとに求めた E（`reviewing.left_out`。HEAD ごとに求めた merge-base から決める）を `changes.merged_since` へ渡す。`merged_since` はそれを `merged_start` の `end` へそのまま渡す。ラウンドの記録に書く E と同じ値を使うので、`merged_start` は祖先の確かめを打ち直さない。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `MergedStart` | `plugins/ndf/src/ndf/adapters/git_merge.py` | 新設 | `NamedTuple(tree: Optional[str], conflicted: tuple[str, ...])` | 比較の起点の tree と、自動マージで衝突したファイルを持つ。`tree` が None なら起点は集めた時点のコミットそのものである |
| `merged_tree` | `plugins/ndf/src/ndf/adapters/git_merge.py` | 新設 | `merged_tree(g: Git, ours: str, theirs: str) -> tuple[str, tuple[str, ...]]` | `ours` と `theirs` をメモリの上でマージした tree の ID と、衝突したファイルを返す（`changes._merged_tree` を移したもの） |
| `left_out_end` | `plugins/ndf/src/ndf/adapters/git_merge.py` | 新設 | `left_out_end(g: Git, start: str, head: str, target: str, opened: bool) -> str` | 差分から差し引くマージ先の変更の終わりのコミットを決める（差し引かなければ空文字列）。差分の生成と、cross-review のラウンドの記録・再利用は、この 1 つの規則を使う（PR 5577 の r5-4） |
| `merged_start` | `plugins/ndf/src/ndf/adapters/git_merge.py` | 新設 | `merged_start(g: Git, start: str, head: str, tip: str, opened: bool = False, end: Optional[str] = None) -> MergedStart` | 決定 2 の契約どおりに比較の起点を決める。`opened` は、PR がまだ開いていると呼び手が確かめたときだけ真。`end` は求め済みの `left_out_end` の値（空文字列は差し引かない）。省けば、`head` と `tip` の merge-base（以下 `target`）を求め、`left_out_end` で決める |
| `merged_since` | `plugins/ndf/src/ndf/domains/crossreview/changes.py` | 変更 | `merged_since(g: git.Git, start: str, head: str, base: str, opened: bool = False, end: Optional[str] = None) -> MergedDiff`（求め済みの merge-base を受けた `target` を、`opened`・`end` に替える。引数は 6 つまで） | 起点を `git_merge.merged_start(g, start, head, base, opened, end)` で決め、`tree` が None なら `start..head` の差分を、あれば今と同じ手順で差分と行の帰属を返す |

- `merged_start`
  - 事前条件: `start` と `head` は完全な SHA で、`start` は `head` の祖先である。SHA でないと `target in (start, head)` の比較が名前と SHA の違いで外れる
  - 事後条件: `target` が `start` と同じか `start` の祖先なら、また `target` が `head` と同じで `opened` が偽なら、`MergedStart(None, ())`。それ以外なら `MergedStart(<start と target をマージした tree>, <衝突したファイル>)`。`target` が `head` と同じで `opened` が真のとき（fast-forward の直後）は、`start` が `target` の祖先なので、マージした tree は `head` の tree と同じになり、差分は空になる。このときは祖先の確かめも `merge-tree` も打たず、`<head>^{tree}` を返す（`merge-tree --write-tree` を持たない Git でも止まらない。PR 5577 の r1-6）
  - 副作用: Git の起動。`merge-base`・`merge-base --is-ancestor`・`merge-tree --write-tree` を、それぞれ 0 か 1 回打つ。作業場所と index は変えない

`opened` は、PR がマージ先へ入った後の読み直しと、fast-forward の直後とを分けるための印である（設計書の決定 2）。Git の履歴だけでは 2 つを見分けられないので、呼び手が PR の状態から渡す。

この設計では、cross-review が全差分から差し引くマージ先の変更の範囲をラウンドに記録し、収束の再利用と次の差分の起点をその範囲で照らす（PR 5577 の r1-2・r2-3・r2-5・r3-1）。これまでのラウンドの記録には、この範囲が無かった。`--base` を集めた時点に固定すると、PR をマージしても比較基点（`--base` と HEAD の merge-base）は変わらないが、差し引く範囲は変わる。そのため、これまでは差し引いた変更が差分に戻っても、前の収束を再利用していた。差し引く範囲は、比較基点からあるコミット（以下 E）までにマージ先で入った変更である。この設計では、`left_out_end` が HEAD とマージ先の先頭の merge-base（以下 T）と PR の開閉から、差し引く範囲の終点（E）を次の規則で決める。PR の開閉で E を変える分岐は、この設計で足すものである（PR 5577 の r7-5）。

- T が比較基点と同じか、その祖先なら、E は無しとする
- T が HEAD なら、PR が開いているときだけ E を HEAD とする。T が HEAD になるのは、fast-forward でマージした直後と、PR がマージ先へ入った後である
- それ以外では E を T とする。マージ先と分かれた履歴では、開閉によらず同じ範囲になる

この設計では、差分を作る `merged_start` も、この規則で求めた E を使う。そのため、ラウンドの記録と実際に読んだ差分は食い違わない（PR 5577 の r5-2・r5-4）。この設計で足す記録と照らし方は次のとおりである。

- ラウンドの記録に E（`scope_decide.LEFT_OUT`。E が無しなら空文字列）を書く。E は起点と HEAD の組ごとに 1 回だけ求め（`reviewing.left_out`）、記録・再利用の確かめ・ラウンドの差分で共有する。T も HEAD ごとに 1 回だけ求める。マージ先が比較元と同じなら、T は比較基点と同じ値なので Git を打ち直さない。同じ比較基点で今の T を E に記録したラウンドがあれば、T が比較基点の祖先でないことは確かめ済みなので、祖先の確かめも打たない（PR 5577 の r6-5）
- 収束の再利用（`_matches`）では、記録の E と今の E が同じときだけ再利用する。T の SHA が変わっても、どちらも E が無しなら再利用する。たとえば、マージ先を取り込まずに収束した PR を通常のマージコミットでマージした後に、同じ HEAD で読み直す場合である（PR 5577 の r4-3・r4-4）
- 実装 PR の次の差分の起点（`round_scope.read_origin`）では、HEAD が進むと E も変わるので、一致では照らさない。前のラウンドが差し引いた変更が、今回の全差分に戻らないかを照らす。今回の全差分が除く範囲の終わりは、今の E があれば E、無ければ比較基点である。前のラウンドの E がその祖先なら戻らないので、前のラウンドを起点にする。祖先でなければ、起点にせず全差分を読む。マージ先をリベースして T が前へ戻った場合も、これで全差分になる（PR 5577 の r4-1）。祖先の確かめは、前のラウンドの E がその終わりと違い、前の HEAD が今の HEAD の祖先かの確かめと同じ組でもないときだけ打つ（PR 5577 の r5-7）
- E の記録が無いラウンド（これを足す前のバージョンが書いた記録）は、収束を再利用せず、差分の起点にもしない。版を上げた後の最初の 1 回だけ、全差分を読み直す（PR 5577 の r4-2・r5-1・r7-1）。理由は次のとおりで、当時の差し引きが空だったことを記録から確かめられないからである
  - 前のバージョンは、PR のマージ先との merge-base まで差し引いたが、その merge-base を記録していない
  - 前のバージョンは、`--base` をコミットに固定したときも、比較元のブランチの名前（`mvv_branch`）に PR のマージ先のブランチを書いた。そのため、記録の比較元の名前と比較基点が今回と同じでも、当時の指定は分からない
  - 例: 前のバージョンで `--base` をコミット B に固定し、マージ先の M まで差し引いて収束した。その後、マージ先をリベースして HEAD との merge-base が B に戻り、そのブランチを `--base` に指定した。このとき記録と今回の比較基点はどちらも B で、比較元の名前も同じだが、M の変更は今回の全差分に戻り、相手役はまだ読んでいない
  - 採らなかった案は、今回のマージ先が比較元そのもので、比較元の名前が同じ記録を移す案である。上の例で、読んでいない変更を収束済みと返すため採らなかった。代わりに、差分が変わらず収束済みの PR でも、版を上げた後の最初の 1 回は相手役が全差分を読み直す
  - この読み直しは、ほかの掛け直しと違い、通常ラウンドが残っていれば通常ラウンドで回す（`rounds_decide.plan` の `reread`。PR 5577 の r8-4）。延長ラウンドを使い切った PR でも、利用者が上限の設定を変えずに読み直せるようにするためである。通常ラウンドも残っていなければ、ほかの掛け直しと同じく延長ラウンドを使う。対象は、E の記録が無いことだけが前回の結果を返せない理由の起動である（`scope_decide.rereads_earlier_version` が E を照らさずに確かめる）。読み直すかは、収束の再利用と同じく PR 全体の最後のラウンドで決める。別の区分で収束した PR を延長ラウンドを使い切った区分で起動しても、その区分の通常ラウンドで読み直す（PR 5577 の r9-1・r9-2）

この設計では、設計 PR と実装 PR で、前のラウンドを差分の起点にする条件が違う。実装 PR の `run` は、上の「戻らないか」で決める。設計 PR の `run` は、収束の再利用と同じ `_matches` で決めるので、E が変わると前のラウンドを起点にしない。HEAD がマージ先と分かれたままでも、マージ先の更新を取り込んで E が変われば、全差分を読む。

`review-scope` はこれまでも GitHub に問い合わせていなかったので、PR の開閉を確かめられない。この設計では、取得済みの PR のマージ先の参照（`refs/remotes/<リモート>/<マージ先>`。`--base` に渡したコミットではない）から E を求め、`run` と同じ条件で前のラウンドを起点にできるかを決める。照らすのは、起点に選んだラウンドの記録である。HEAD の SHA から記録を探し直すと、責了としたコミットを起点にしたときや、同じ HEAD の記録が複数あるときに、別のラウンドを選ぶからである（PR 5577 の r2-2・r3-2・r3-3・r4-5）。

差し引く範囲の条件は起点を外すだけなので、この設計の `review-scope` は、ほかの条件で前のラウンドからの範囲に決まったときだけマージ先を読む（PR 5577 の r5-6）。`--base` がマージ先のブランチそのものなら、E は無しと決まるので Git を起動しない。結果と注意は次の表のとおりである。

| 場合 | 返す範囲 | 結果に添える注意 |
| --- | --- | --- |
| HEAD がマージ先の参照の祖先でない | `run` と同じ条件で照らした範囲 | 無し |
| HEAD がマージ先の参照の祖先で、開いた場合と閉じた場合で結果が同じ | 同上 | 無し |
| HEAD がマージ先の参照の祖先で、開いた場合と閉じた場合で結果が違う | 開いている場合の範囲 | PR が閉じていれば、`run` は違う範囲を読む（`local_scope.OPEN_UNKNOWN`）。設計 PR でも実装 PR でも、両方の場合を照らして決める（PR 5577 の r5-5） |
| マージ先のブランチが分からないか参照を読めず、起点のラウンドに E の記録が無い（前のバージョンが書いた記録） | 全差分 | 無し。`run` もこの記録を起点に使わない（PR 5577 の r6-3） |
| マージ先のブランチが分からないか参照を読めず、設計 PR か、起点のラウンドが何かを差し引いていた | 前のラウンドからの範囲 | マージ先を確かめられないので、`run` は全差分を読みうる（`local_scope.TARGET_UNKNOWN`）。設計 PR は今回の E が変わるだけで全差分になるので、前のラウンドが何も差し引いていなくても添える（PR 5577 の r6-3） |
| マージ先のブランチが分からないか参照を読めず、実装 PR で、起点のラウンドが何も差し引いていない | 前のラウンドからの範囲 | 無し。前のラウンドが差し引いた変更が無いので、今回の E によらず差分に戻る変更は無い |

`review-scope` で増える Git の起動は、前のラウンドからの範囲に決まり、`--base` がコミットのときの、HEAD の解決 1 回と merge-base 1 回と、祖先の確かめ 0〜2 回（E を決める 1 回と、差し引いた変更が戻らないかの 1 回）である。採らなかった案は、Git を起動せず、前のラウンドが差し引いていれば常に注意を添える案である。分かれた履歴のほとんどのラウンドで注意が出て、`run` が実際に全差分を読む場合と見分けられなくなるため採らなかった。

- cross-review: `reviewing.merged_diff` が、読んだ PR（`run.read_pr`）の `opened` を渡す。`opened` は、スレッドと head を読む今の GraphQL の照会に足した `state` が `OPEN` のときに真である。要求の回数は増えない。読んだ PR が無い起動は偽を渡し、今と同じく `start..head` の差分になる
- 工程の判定: `code_in_unreviewed_diff` が、`_merge_tip` の返す「開いた PR があったか」を渡す

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `merged_tree` | tree の ID が出ない | Git が 2.38 より古い・解決できない参照 | `merge-tree` の出力の先頭が `FULL_SHA` に合わない | `GitError` を送る（文は今の `_merged_tree` のまま変えない。今の文も Git のバージョンを含む） | 呼び手が決める | 作業場所を変えないので後始末は無い。直せば再実行できる |
| `merged_start` | merge-base・祖先の確かめが失敗する | 手元に無いコミット・壊れた参照 | `Git.merge_base`・`Git.is_ancestor` | `GitError` をそのまま送る | 呼び手が決める | 同上 |
| `merged_since` | `merged_start` が `GitError` を送る | 上の 2 行 | `merged_start` | 今と同じく呼び手（cross-review）へ送る | cross-review の今の止まり方のまま | 同上 |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `merged_tree` | `changes._merged_tree` | `grep -rn '_merged_tree' plugins/ndf/src plugins/ndf/tests` | 使う。中身を変えずに移す。呼び手は `changes.merged_since` とテスト 1 本だけである |
| `merged_start` | `changes.merged_since` の前半（`target in (start, head) or g.is_ancestor(target, start)`）、`Git.merge_base`、`Git.is_ancestor` | `changes.py` の 626〜636 行を読んだ | 使う。前半をこの関数へ移し、`merged_since` はこの関数を呼ぶ |
| `MergedStart` | `changes.MergedDiff` | `changes.py` の `MergedDiff` を読んだ | 使えない。`MergedDiff` は差分の本文と行の帰属を持つ cross-review の型で、Git を扱う層には置けない |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `merged_start` | `start` の後に main を取り込んだ履歴で、tree と衝突の無い空の並びを返す。衝突させた履歴では衝突したファイルを返す | `target` が `start` と同じ・`start` の祖先・`head` と同じで `opened` が偽のそれぞれで `tree` が None（決定 2 の 2 行）。`target` が `head` と同じで `opened` が真なら、`head` の tree を返す（fast-forward の直後） | 手元に無いコミットの `tip` で `GitError` |
| `merged_tree` | 衝突が無ければ tree と空の並び | 衝突したファイルが複数・同じパスが重複して出る出力でも 1 回ずつ | 解決できない参照で `GitError`（今の `test_crossreview_follow_base.py` の確かめを呼ぶ先だけ変えて残す） |
| `merged_since` | — （#4850 の `test_issue_4850_17_a_commit_base_also_leaves_out_the_merged_target` などがそのまま通る） | fast-forward の直後で `opened` が真なら差分が空。偽なら今と同じ `start..head` の差分 | — |
| `reviewing.merged_diff` | 読んだ PR（`run.read_pr`）の `opened` が真なら、`merged_since` に `opened=True` を渡す | `run.read_pr` が None なら `opened=False`（今と同じ） | — |
| `GitHubPort.read_pr` | 応答の `state` が `OPEN` なら `opened` が真 | `MERGED`・`CLOSED`・欠けていれば偽 | — |

## 工程の判定（集めた後のコードレビューが必要か）

満たす決定: 決定 1、決定 3、受け入れ条件 3・4・5・6、不変条件 I1・I2

分け方の理由: 判定は 3 つの手順に分かれる。マージ先の先頭を決める（決定 3）、head ごとに比較の起点を決める（決定 2 の処理）、起点から head までにコードがあるかを見る（決定 1）である。1 つ目を `_merge_tip` に、GitHub を読む部分を `_pr_target` に分ける。テストが GitHub の読み込みを 1 つの関数の差し替えで済ませるためである（今の `open_unit_prs` と同じ形）。3 つ目を `_code_since` に分け、差分のパスを分ける部分を `range_names` として `range_diff_kinds` から切り出す。衝突したファイルだけを別の範囲から足すには、真偽でなくパスの集合が必要なためである。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `code_in_unreviewed_diff` | `plugins/ndf/src/ndf/progress/command.py` | 変更 | `code_in_unreviewed_diff(context: Mapping[str, Any], cwd: Path) -> bool`（変えない） | 手元の HEAD とリモートのスプリントブランチの先頭のそれぞれについて、比較の起点から先頭までにスプリントで足したコードがあるかを決める |
| `_remote_tip` | `plugins/ndf/src/ndf/progress/command.py` | 変更 | `_remote_tip(git: Git, context: Mapping[str, Any], gathered: str) -> Optional[str]` | リモートのスプリントブランチを取得し、その先頭の SHA を返す（リモートを持たない・detached HEAD なら None）。今の `_remote_unreviewed_range` の範囲の文字列の代わりに先頭を返す |
| `_merge_tip` | `plugins/ndf/src/ndf/progress/command.py` | 新設 | `_merge_tip(git: Git, context: Mapping[str, Any], cwd: Path) -> tuple[str, bool]` | 決定 3 の手順 2〜4 でマージ先の先頭のコミットを決め、開いた PR があったか（`_pr_target` が名前を返したか）と組で返す。手順 1（どのコミットもコードを変えていなければ読まない）は呼び手の `code_in_unreviewed_diff` が先に決め、当たればこの関数を呼ばない |
| `_pr_target` | `plugins/ndf/src/ndf/progress/command.py` | 新設 | `_pr_target(git: Git, remote: str, branch: str) -> Optional[str]` | `branch` を head に持つこのリポジトリの開いた PR のマージ先のブランチ名を返す（PR が無ければ None）。テストが差し替える |
| `_code_touched` | `plugins/ndf/src/ndf/progress/command.py` | 新設 | `_code_touched(git: Git, gathered: str, head: str, cwd: Path) -> bool` | `<gathered>..<head>` のどれかのコミットが、コードのファイルを変えたかを返す（決定 3 の手順 1） |
| `range_names` | `plugins/ndf/src/ndf/progress/command.py` | 新設 | `range_names(git: Git, rng: str, cwd: Path) -> tuple[set[str], set[str], set[str]]` | 範囲の差分のパスを、全体・文書・振る舞いを決める文書の 3 つの集合で返す（今の `range_diff_kinds` の前半） |
| `_code_since` | `plugins/ndf/src/ndf/progress/command.py` | 新設 | `_code_since(git: Git, gathered: str, head: str, start: MergedStart, cwd: Path) -> bool` | 決定 1 の 2 つの集合を合わせたファイルにコードがあるかを返す |

- `code_in_unreviewed_diff`
  - 事後条件: 文脈に `gathered` が無ければ真（今と同じ）。あれば、`heads`（手元の HEAD と、リモートを持ちブランチ名が決まるリポジトリではリモートの先頭も。リモートの先頭を取得できなければ、黙って手元だけで決めずに `FactUnknown` で止まる。下の異常系の表の `_remote_tip`）のそれぞれで、まず `_code_touched` で、`<gathered>..<head>` のどれかのコミットがコードのファイルを変えたかを見る（決定 3 の手順 1）。どの head でも変えていなければ偽を返し、`_merge_tip` を呼ばない。変えた head が 1 つでもあれば、`_merge_tip` を 1 回だけ呼んで、マージ先の先頭 `tip` と開いた PR があったか `opened` を得る。続けて、変えた head ごとに `merged_start(git, gathered, head, tip, opened=opened)` で起点を求め、`_code_since(git, gathered, head, 起点, cwd)` を呼ぶ。どれか 1 つでも真なら真を返す
  - 副作用: Git の起動（`_code_touched` の `log`・差分・後述の `_merge_tip`・`merged_start`）。GitHub の読み込みは `_merge_tip` の中で 0 か 1 回
- `_merge_tip`
  - 事後条件: 次の表のとおりにマージ先の先頭の SHA を返す

    | 場合 | マージ先 | 返す SHA |
    | --- | --- | --- |
    | 手順 2 で PR がある | PR のマージ先 | リモートの `refs/heads/<マージ先>` を取得した SHA（`git_remote.fetch_ref`。追跡参照も利用者の `remote.<名前>.fetch` の対応先も書き換えない。PR 5577 の r1-1） |
    | PR が無い | ブランチ戦略の設定のスプリントの PR のマージ先（`strategy(cwd).pr_target("sprint")`） | PR のときと同じく、リモートから取得した SHA |
    | リモートを持たないリポジトリ | 同上（設定のマージ先） | 手元のブランチ |

  - 副作用: Git の起動と GitHub の読み込み
    - Git: リモートを持つリポジトリはマージ先の取得（`git_remote.fetch_ref`）を 1 回、持たないリポジトリは `rev-parse` を 1 回。取得の Git の起動とリモートへの問い合わせは、Git のバージョンで次のとおり変わる

      | Git | 打つコマンド | Git の起動 | リモートへの問い合わせ |
      | --- | --- | --- | --- |
      | 2.41 以降 | `fetch --porcelain --refmap=` を 1 回（取得先の無い refspec。出力から SHA を読む） | 1 回 | 1 回 |
      | 2.41 未満 | `fetch --porcelain` が使い方の誤り（終了コード 129）で返った後、`ls-remote` で SHA を読み、その SHA を `fetch` する | 3 回 | 2 回 |

      2.41 未満では、これまでの `fetch` と `rev-parse` の 2 回に比べて、Git の起動とリモートへの問い合わせが各 1 回増える。それでも `fetch_ref` を使うのは、追跡参照を書き換えずに取得した SHA を読める手段が、ほかに無いためである。採らなかった案は次の 2 つである
      - これまでの `fetch_branch_or_raise` で追跡参照へ取得する（起動は 2 回で済むが、追跡参照と、利用者の `remote.<名前>.fetch` の対応先を書き換える。PR 5577 の r1-1）
      - 取得先の無い `fetch` の後に `FETCH_HEAD` のファイルを読む（同じ作業場所で並んで動く取得に上書きされる。#3317）

      工程の判定では、Git 2.41 未満のときに `fetch_ref` が `ls-remote` と SHA を指定した `fetch` を打つ。SHA を指定した取得を受けないリモートでは、判定は `FactUnknown` で止まり、Git の更新を案内する。cross-review の起動時の取得はこれと別の経路で、`fetch_tips` が PR のブランチとマージ先を、追跡参照を指定した 1 回の `fetch` で取得する。Git を 2.41 以降へ上げれば、工程の判定の取得も 1 回になる
    - GitHub: `_pr_target` を 0 か 1 回
- `_pr_target`
  - 事後条件: 同じリポジトリの開いた PR の候補を、一覧の最後まで読んでから、マージ先の集合を求める。フォークの PR は集合に入れない（`open_pulls_of_head` の `forks` を既定の偽のまま渡す。理由は設計書の決定 3 の手順 2）。集合が空なら None、1 つならその名前を返す。2 つ以上なら `FactUnknown` を送る
  - 副作用: GitHub の読み込み。アダプターの呼び出しと API の要求の回数は、次のとおり別々に上限を持つ
    - アダプターの呼び出し: `GitHub.open_pulls_of_head(branch, enough=sys.maxsize)` を 1 回。`open_pulls_of_head` は候補が `enough` 件そろうか一覧を読み終えるまでページを送るので、件数で止まらない `sys.maxsize` を渡すと一覧を最後まで読む（2 件で止めると、3 件目以降のマージ先を確かめられないため）
    - API の要求: GraphQL を 1 ページ（100 件）ごとに 1 回。同じ名前のブランチを head に持つ PR が 100 件以下なら 1 回で（フォークの PR は集合に入れないが、GitHub の一覧には含まれるのでページの数には数える）、多くても設定 `github.list-pages` の回数まで。超えたら `GitHubError` で、下の異常系の表の「PR を読めない」として止まる
  - PR の番号を直接読まない理由: この判定は、工程「コードレビュー」の起動の前に走る。工程が cross-review に渡す PR の番号は、起動の時点にブランチ名から `gh pr view` で求めるもの（`launch_scripts.REVIEW_WITH_PR`）で、判定の時点には記録が無い。番号が記録として渡る経路ができたら、この関数は番号で 1 件を読む形に替える
- `_code_touched`
  - 事後条件: `git log --format= --name-only --diff-merges=separate -z <gathered>..<head>` が出すパスを、`range_names` と同じ規則で分け、コードのファイルがあれば真を返す。マージのコミットはそれぞれの親との差分のパスを出すので、取り込んだ main のコミットが変えたファイルも、マージで衝突を解消したファイルも入る
  - 副作用: Git の起動を 1 回
- `_code_since`
  - 事後条件: `start.tree` が None なら `range_diff_kinds(git, f"{gathered}..{head}", cwd)["code_in_diff"]` と同じ。あれば、`range_names` で `<tree>..<head>`（以下 X）と `<gathered>..<head>`（以下 Y）のパスを求める。衝突したファイルが無ければ Y は求めない。`range_names` が返す 3 つの集合（全体・文書・振る舞いを決める文書）のそれぞれで、次の 2 つの和を作る。その 3 つの和を `diff_kinds` に渡し、返った `code_in_diff` を返す
    - X から衝突したファイルを除いたもの
    - Y のうち衝突したファイル

コミットがコードを変えたかを先に見るのは、決定 3 の手順 1（コードを変えたコミットが無いスプリントは GitHub を読まない）を、PR を読む前に決めるためである。`<gathered>..<head>` の差分では決めない。取り込んだ main のコードの変更を、スプリントで集めた時点の中身へ戻すと、差分からそのファイルが消えるが、相手役へ渡す差分（自動マージの tree から head まで）には残るためである。コミットが変えたファイルで決めれば、近道の結果は相手役へ渡す差分と常に一致する。自動マージの tree と head とで中身が違うファイルは、`<gathered>..<head>` のどれかのコミットが変えているためである。マージのコミットの有無（`log --merges`）でも決めない。集めた後にスプリントのコミットが無いまま main を取り込むと fast-forward になり、マージのコミットが無いまま main の変更が履歴に入る。この履歴でも、取り込んだ main のコミットがコードを変えていればマージ先を読み、`merged_start` が B（G の子孫）と G の自動マージ、つまり B の tree を起点にするので、その後に足した変更だけが残る。その後にコミットが無ければ B は head と同じで、PR が開いていれば同じく B の tree を起点にし、差分は空になる。`<tree>..<head>` の形の範囲は、tree の ID を起点にしても `git diff --name-only` が受けることを 2026-12-07 に Git 2.53.0 で確かめた。

`_pr_target` は開いた PR の候補をすべて読み、マージ先が 2 つ以上に分かれたら止める。新しい順の 2 件だけを読むと、2 件のマージ先が同じで 3 件目だけが違うときに、マージ先を誤って 1 つと決めてしまう。cross-review が読む PR は工程が渡す番号で決まり、工程の判定の側ではどちらの PR かを決められないためである。推測で 1 つを選ぶと、決定 3 が避けたい「判定と相手役へ渡す差分が別の B になる」状態になる。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `code_in_unreviewed_diff` | Git の誤り | 手元に無いコミット・`merge-tree` を使えない Git・壊れた参照 | `merged_start`・`range_names` などが送る `GitError` | `FactUnknown("つなぎ目の差分を求められない: <誤り>")` を送る（今の文と同じ） | 工程の条件が判定できないとして止まる（今と同じ） | 作業場所を変えない。直せば再実行できる |
| `_remote_tip` | 取得できない | ネットワーク・権限 | `Git.fetch_branch_or_raise` | `FactUnknown`（今の `_remote_unreviewed_range` と同じ文） | 同上 | 同上 |
| `_remote_tip` | 集めた時点がリモートの先頭の祖先でない | 履歴の書き換え | `Git.is_ancestor` | `FactUnknown`（今と同じ文） | 同上 | 同上 |
| `_merge_tip` | マージ先の名前が `-` で始まる | 設定の誤り | 文字列の確かめ | `FactUnknown`（今の `_sprint_range` と同じ文） | 同上 | 設定を直せば再実行できる |
| `_merge_tip` | マージ先を取得できない | ネットワーク・ブランチが無い | `git_remote.fetch_ref` | `FactUnknown("マージ先 <ブランチ> を取得できない: <誤り>")` | 同上 | 同上 |
| `_pr_target` | PR を読めない | 認証・通信・GitHub の応答の誤り | `GitHub.open_pulls_of_head` の例外 | `FactUnknown("スプリントの PR のマージ先を読めない: <誤り>")` | 同上 | 同上 |
| `_pr_target` | マージ先が 2 つ以上に分かれる | 同じ head の開いた PR が別のマージ先で 2 件以上ある | 返った PR の `base_ref` の集合 | `FactUnknown("スプリントのブランチを head に持つ開いた PR のマージ先が 1 つに決まらない: <ブランチ名の並び>")` | 同上 | PR を閉じれば再実行できる |

`_pr_target` が読めないときと、マージ先が決まらないときに止めるのは、決定 3 の「PR を読めない・取得できないときは `FactUnknown` で止まる」と同じ理由である。

### 分岐の条件と結果

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `code_in_unreviewed_diff` | どの head でも、`<gathered>..<head>` のどのコミットもコードのファイルを変えていない | 偽（`_merge_tip` を呼ばず、GitHub も設定も読まない。`merged_start` も呼ばない） |
| `code_in_unreviewed_diff` | どれかの head で、コードのファイルを変えたコミットがある | `_merge_tip` を 1 回呼び、変えた head を `merged_start(git, gathered, <head の SHA>, tip, opened=<開いた PR があったか>)` の結果で `_code_since` に渡す。main を取り込んでいなければ B が G の祖先になり、`merged_start` は `MergedStart(None, ())` を返すので、今と同じ G からの差分で決まる（受け入れ条件 5） |
| `_merge_tip` | リモートあり・ブランチ名あり・開いた PR のマージ先が 1 つ | その PR のマージ先をリモートから取得した先頭 |
| `_merge_tip` | リモートあり・開いた PR が無いか detached HEAD | 設定のマージ先をリモートから取得した先頭 |
| `_merge_tip` | リモートが無い | 設定のマージ先の手元のブランチの先頭（PR を読まない） |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `_merge_tip` | `command.base_ref`、`command._sprint_range`、`command._remote_unreviewed_range`、`reviewed_pr._merge_target` | `command.py` と `reviewed_pr.py` を読んだ | `base_ref` は手元のブランチを先に読むので使えない（決定 3 で採らなかった案）。設定のマージ先の読み方は `_sprint_range` と同じ `strategy(cwd).pr_target("sprint")` を使う。取得は `git_remote.fetch_ref` が返した SHA を使う（`_remote_unreviewed_range` の `fetch_branch_or_raise` は追跡参照を書き換えるので使わない。PR 5577 の r1-1）。リモートを持たないリポジトリだけ、手元のブランチを読む。`reviewed_pr._merge_target` は cross-review の層にあり、依存の向きの表の決まりで `command.py` から読み込めない |
| `_pr_target` | `GitHub.open_pulls_of_head`、`command.open_unit_prs` | `grep -n 'def open_pulls_of_head' plugins/ndf/src/ndf/adapters/github.py` | `open_pulls_of_head` を使う（`Pull.base_ref` がマージ先を持つ）。リポジトリの決め方は `open_unit_prs` と同じ `github.GitHub(git.remote_repo(remote), github.client())` |
| `range_names` | `command.range_diff_kinds`、`command._diff_names` | `command.py` を読んだ | `range_diff_kinds` の前半を切り出し、`range_diff_kinds` はこれを呼んで `diff_kinds` に渡す形にする |
| `_code_since` | `command.range_diff_kinds`、`command.diff_kinds`、`changes.merged_since` の衝突の扱い | 同上 | 起点が集めた時点のときは `range_diff_kinds` を使う。衝突したファイルの扱いは `merged_since` と同じ規則（自動マージとの差分から外し、集めた時点からの差分で扱う）を、パスの集合で書く |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `code_in_unreviewed_diff` | main をマージしただけで偽・その後にコードを変えると真・コードの衝突を解消すると真（元の設計書のテスト設計の表の 3・4 の行）。リモートの先頭だけにマージがある場合も偽。集めた後にスプリントのコミットが無いまま main を fast-forward で取り込み、その後に文書だけを変えた直線の履歴でも偽（マージのコミットが無い）。fast-forward で取り込んだ後に一切コミットしない履歴でも、開いた PR があれば偽。コードを変えた main を取り込み、スプリントでそのファイルを集めた時点の中身へ戻すと真 | G と B がバイナリのファイルで衝突し、自動マージの tree に Git が残した側をそのまま採って解消した場合も、そのファイルがコードのファイルなら数えて真を返す（受け入れ条件 4・不変条件 I2）。マージが無ければ今と同じ（5）。`gathered` が無ければ真（6）。どのコミットもコードを変えていなければ PR も設定も読まない（`_pr_target` の差し替えが呼ばれない）。fast-forward で取り込んだ後に一切コミットせず、開いた PR が無ければ（マージ後の読み直し）、今と同じく G からの差分で真 | 取得できない・PR を読めない・`merge-tree` を使えないときに `FactUnknown` |
| `_merge_tip` | PR のマージ先を読み、開いた PR があったことを返す（決定 3 の 2）。手元の main が古くても、リモートの先頭で B を求める（決定 3 の 4） | リモートを持たないリポジトリは手元のブランチ | PR を読めないときに `FactUnknown`（決定 3） |
| `_pr_target` | 開いた PR が 1 件ならそのマージ先 | 0 件なら None。同じマージ先の 2 件ならそのマージ先。マージ先の違うフォークの PR があっても、同じリポジトリの PR のマージ先。`open_pulls_of_head` に一覧を読み終えるまで止めない `enough` を渡す | マージ先の違う 2 件で `FactUnknown`。新しい 2 件のマージ先が同じで 3 件目だけが違う 3 件でも `FactUnknown` |
| `_code_touched` | main の変更をマージしたコミットの、第一親（スプリントの側）との差分にコードがあれば真 | 集めた時点までにコードがあっても、その後のコミットとマージの第一親との差分が文書だけなら偽（マージ先の側の親との差分は見ない。PR 5577 の r1-3） | — |
| `range_names` | 今の `range_diff_kinds` のテストがそのまま通る | — | — |
| `_code_since` | 衝突の無い自動マージで、main 側だけのファイルを数えない | 衝突したファイルが文書だけなら偽 | — |
