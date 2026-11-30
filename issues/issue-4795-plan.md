# #4795: リリース承認ゲートの質問を設定から組み、承認を 1 回記録すればマージまで進める

## 関連リンク

- 要求仕様: [issue-4795-requirements.md](./issue-4795-requirements.md)（正は https://github.com/devbasex/ai-plugins/issues/4795 の本文）。受け入れ条件は番号で指す
- 設計書: [issue-4795-design.md](./issue-4795-design.md)、詳細設計書: [issue-4795-design-detail.md](./issue-4795-design-detail.md)
- モード: `standard`。課題 1 つの不具合で、公開インタフェース（質問の文・`release-steps answer` の結果・マージまでの手順）が変わるため、実装計画は省けない（要求仕様の「影響」の表）

## 修正対象

詳細設計書の「地図」の表がそのまま修正対象である。ここには書き写さず、各タスクの「対象ファイル」に、その表の行から引き写す。地図に無いファイルは、テスト（設計書の「設計の結果」の触るファイル）と手順書（詳細設計書の「手順書」）だけで、どちらも設計書の「設計の結果」に挙がっている。

| まとまり | 地図の行 |
| --- | --- |
| 質問と承認資料 | `release-forms.json`・`release-forms-legacy.json`・`forms_decide.py`・`reading.py`・`materials_decide.py`・`assemble.py`・`docrebuild/gate.py`・`docrebuild/cli.py`・`core/release_config.py` |
| 提示と回答の記録 | `core/release_approval.py`・`core/merge_approval.py`・`trail.py`・`approval_decide.py`・`route_decide.py`・`release/cli.py`・`result.schema.json` |
| `ndf ci merge` の照合とキュー | `ci_cli.py`・`ci_queue.py`・`core/merge_method.py`・`adapters/github.py`・`github_merge.py`・`github_rules.py`・`adapters/ci.py`・`ndf-release-queue-check.yml` |
| CD の判定と workflow の起動 | `land.py`・`dispatch.py`・`dispatch_decide.py`・`release.dispatch-retry.json`・`project.schema.json`・`/.ndf/project.json`・`ndf-release.yml`・`/.github/workflows/ndf-release-reusable.yml` |
| 設計 PR の回答の控え | `progress/run.py`・`progress/command.py`・`progress/gate/answering.py` |
| 手順書 | `release` の `SKILL.md`・`release-steps.md`・`release-workflow.md`、`development-workflow` の `production-merge.md`・`approval-request.md` |

## タスク分解

各タスクの試験の観点は、設計書の「テスト設計」の表と、詳細設計書の構成要素ごとの「単体テストの観点」にある。ここでは表の行を名前で指す。

### Task 1: 不具合の再現のテストと、設計 PR が止まった原因の確かめ

- **対象ファイル:** `tests/domains/release/test_release_forms.py`・`tests/domains/records/test_reading_docs.py`・`tests/domains/release/test_trail.py`・`tests/adapters/test_ci_cli_target.py`
- **変更内容:** 起票の設定（`tag: null`・`github_release: false`・`cd: null`・自動の届け先 2 行）で、次の 3 つを再現する試験を書き、今のコードで落ちることを確かめる。(1) 質問の文と「承認する」の説明に「タグ」「GitHub Release」が出る（条件 1）。(2) `release-steps answer --by user` の後に `ndf ci merge` が承認待ち（終了コード 10）を返す（条件 5・8、未確認の「起票者の事象 2」）。(3) 設計 PR で `ndf plan next --answer approved --by human` → `ndf ci merge` が通るかを確かめる（決定 4、未確認の「設計 PR のマージが止まった原因」）。(1) は Task 2 で通す。(2)・(3) は直すタスクまで `pytest.mark.xfail(strict=True)` を付けておき、直したタスクで印を外す（印を外し忘れると strict が落とす）。(3) が通った、または設計が想定しない原因で落ちた場合は、その結果を Task 13 の前提として記録する
- **満たす受け入れ条件:** 1（再現のみ）
- **進め方:** 再現のテストを書き、今は落ちることを確かめる。直す実装は書かない

### Task 2: 質問の文を設定の承認の事実から組む

- **対象ファイル:** `contracts/domains/release-forms.json`・`src/ndf/domains/release/forms_decide.py`・`src/ndf/core/release_config.py`（新設）・`src/ndf/domains/records/reading.py`・`src/ndf/domains/docrebuild/gate.py`・`src/ndf/domains/docrebuild/cli.py`・`tests/domains/release/test_release_forms.py`・`tests/domains/records/test_reading_docs.py`
- **変更内容:** 表の列 `reach` を消して `pickup` を足し、`mobile`・`procedure`・`document` の `approve` を消す。`forms_decide` に `ApprovalFacts`・`facts_of`・`operation` を足し、`reading.gate_questions`・`check` と `docrebuild/gate.plan_reads`・`docrebuild/cli._act` の 2 つの呼び出し元を同時に同じ関数へ通す（設計書の「壊れうる箇所」）。`release_config.read_pair` がマージ先と PR の HEAD の設定を 1 回の照会で読み、質問の {操作} は PR の HEAD の設定から組む
- **満たす受け入れ条件:** 1・2・3・4
- **進め方:** テスト設計の「条件 1・2」「条件 1（`github_release` だけが真）」「条件 3」「条件 1・2（マージ先）」「条件 3 の外の組み合わせ」「手動の届け先」「条件 4」の行の試験を先に書く → 通す最小実装 → 整理

### Task 3: 承認資料の届き方と「マージ先:」「設定の版:」の行

- **対象ファイル:** `src/ndf/domains/release/forms_decide.py`（`reach_line`）・`src/ndf/domains/release/materials_decide.py`・`src/ndf/domains/release/assemble.py`・`src/ndf/core/release_approval.py`（新設。この時点では `MaterialFixed`・`material_fixed` だけ）・`src/ndf/domains/docrebuild/gate.py`（`material_mismatch`）・`tests/domains/release/test_release_materials.py`
- **変更内容:** 資料の届き方の行を質問と同じ承認の事実から組む切り替え（`reach_line(f: ApprovalFacts)` と `materials_decide.Facts.approval`）は、列 `reach` を消す Task 2 の単位で同時に済ませた。消した時点で、資料からタグと GitHub Release の作成が消えないようにするためである。
  - 届き方と届け先の行を組む設定の取得元も、同じ単位で、メインディレクトリの設定から切り替えた。メインディレクトリの設定で組むと、配布先を変える PR では、資料に変更前の配布先が、質問に変更後の配布先が載るためである。どのコミットの設定を読むかは、経路ごとに次の表のとおりである

    | 経路 | 読む設定 | 読み方 |
    | --- | --- | --- |
    | Task 2 の `assemble.collect`（承認資料の材料を集める） | 集計範囲の終点のコミットの設定 | どのリリース方式でも、そのコミットの `.ndf/` を git の 1 回の起動で読む。作業場所の未コミットの変更は使わない。旧い設定のキーとスキーマも、そのコミットの設定で検査する。終点の参照は 1 度だけコミットの SHA へ解決し、設定・集計・資料の HEAD に同じ SHA を使う。参照を読み直すと、その間に別の作業場所の取得で参照が進み、設定と資料の HEAD が別のコミットを指しうるためである |
    | Task 2 の `assemble.assemble`（版上げ PR を作る） | 版上げ手順をコミットした後の、PR の HEAD のコミットの設定 | 版上げのコミットが `.ndf/` の設定を変えたときだけ、そのコミットの設定を読み直して検査する。設定のファイルの改名も、移動元の消失として数える。変えなければ、集計範囲の終点で読んだ設定をそのまま使う。こうすると、版上げ手順の `writes` が配布先を変えても、PR 本文の配布先が、その PR の HEAD から組む承認質問と一致する。検査は push の前に済ませる。組み立ては、集計範囲の終点を取り出した今回専用の一時の作業場所（git worktree）で行い、打った作業場所のブランチもファイルも変えない。リリースブランチは、版上げ手順とコミットの hook が今のブランチ名を読めるよう、手順を流す前にその作業場所で作る。手元に同名のブランチが残っていれば、手順を流す前に止まる。成功でも失敗でも、一時の作業場所を無視するファイルごと消し、今回作ったリリースブランチを消す。リリース方式・ブランチとタグの命名・バージョンの保存先を決める設定は、メインディレクトリの HEAD のコミットから読み、利用者が編集中の未コミットの変更を読まない。同じコミットから打てば、同じ版上げ PR になるようにするためである（`materials` も同じ）。リモートへの取得・照会・送信は、一時の作業場所でなく打った作業場所から行う。相対パスのリモートの URL は打った場所を基準に解決されるので、一時の作業場所からは同じリモートを指せないためである。片付けの範囲と費用は表の下の箇条に書く |
    | Task 3 の `assemble.collect`（既にある PR の資料を作り直す。リリース方式を問わない） | 届き方は PR の HEAD の設定、「設定の版:」はマージ先の設定 | `materials` に `--pr` で PR 番号を渡し、その PR の今の HEAD とマージ先の設定を `branch_file` の 1 回の照会で読む。届き方は応答の HEAD 側の本文から、設定の版は同じ応答のマージ先側の oid から組む（設計書の「設定の取得元」）。`production_pr` の本番の PR の資料も、`trunk`・`release_branch`・`merge_base_branch` の版上げ PR の HEAD が更新された後の作り直しも、この行で組む。変更一覧・含む PR・版数計画も、照会で確かめた PR の HEAD までを集計する（リリース方式ごとの起点は表の下の箇条）。PR 番号を渡さないと、下の行の PR を作る前の集計になり、版上げ PR の今の HEAD を読まない |
    | Task 3 の `assemble.collect`（PR を作る前の集計。`--pr` を渡さない `release_branch`・`trunk`・`merge_base_branch`） | 届き方は集計範囲の終点のコミットの設定、「設定の版:」はマージ先の設定 | 届き方は、Task 2 の行のとおり、手元で固定したコミットの設定を読む。PR がまだ無く、`release_branch` では一時の作業場所で合成したコミットが GitHub に無いので、照会では HEAD の設定を読めないためである。マージ先の設定とその先端の SHA は、照会で 1 回読む（詳細設計の `read_base`）。2 つのリリースの設定が違うときは、手元で固定した HEAD がその SHA を含むかを、GitHub の比較 API でなく Git（`merge-base --is-ancestor`）で確かめる。比較 API は GitHub にある HEAD しか比べられないためである。比較 API を使うのは、公開済みの HEAD（上の行の既にある PR と、push の後の `assemble`）だけである |
    | Task 3 の `assemble.assemble` | 届き方は版上げのコミットの設定、「設定の版:」はマージ先の設定 | 版上げのコミットの設定は、Task 2 の行のとおり push の前に手元で検査する。2 つのリリースの設定が違うときにマージ先の先端を含むかも、push の前に、版上げのコミットの固定した SHA について確かめる。確かめ方は PR を作る前の集計の行と同じで、マージ先の設定と先端の SHA を照会で読み（`read_base`）、手元の Git（`merge-base --is-ancestor`）で比べる。`read_pair` は PR 番号が要り、PR を作る前には呼べないためである。含まなければ、push も PR の作成もせずに止まる。push と PR の作成の後に、PR 本文の届き方と設定の版を `branch_file` の 1 回の照会（`read_pair`）で読む。この照会に失敗したとき、応答の HEAD が push した SHA と違うとき、その間にマージ先が進んで先端を含まなくなったときは、PR の本文を書かずに止まり、結果に PR 番号を返す。再開は `assemble` の打ち直しでなく、その PR 番号を渡した `materials --pr`（上の「既にある PR の資料を作り直す」の行）で資料を作り直し、その資料で提示する。`assemble` を打ち直すと、リモートにリリースブランチが既にあるとして止まるためである。先端を含まなくなった場合は、先に PR をマージ先に追いつかせる |

  - 既にある PR の資料を作り直すとき（`--pr` を渡した `materials`）は、設定だけでなく、変更一覧・含む PR・版数計画も、照会で確かめた PR の HEAD（`ConfigPair.pull.head_sha`）までを集計する。PR を作る前の集計の範囲（`trunk` は本番ブランチの先端、`release_branch` は `--units` のスプリントを合成した結果）を使い回すと、資料の HEAD と配布先は更新後の PR なのに、変更一覧は更新前の範囲のまま承認を求めることになるためである。起点と `--units` の要否は、リリース方式ごとに次のとおりにする

    | リリース方式 | 集計の終点 | 集計の起点 | `--units` |
    | --- | --- | --- | --- |
    | `production_pr` | 照会で確かめた本番の PR の HEAD | 本番ブランチと HEAD の分岐点（今と同じ） | 要らない |
    | `trunk` | 照会で確かめた版上げ PR の HEAD | 単位ごとの前のリリースの起点（PR を作る前の集計と同じ） | 要らない |
    | `release_branch` | 照会で確かめた版上げ PR の HEAD。スプリントは HEAD に合成済みなので、一時の作業場所で合成し直さない | 単位ごとの前のリリースの起点（PR を作る前の集計と同じ） | 要らない。渡しても集計に使わない |
    | `merge_base_branch` | 照会で確かめた版上げ PR の HEAD | 本番ブランチと HEAD の分岐点 | 要らない |

    - 集計に使う PR の HEAD のコミットは、照会の後に手元へ取得する。照会で返った SHA をそのまま手元の Git に渡すと、別の環境で PR の HEAD が更新された後は手元にそのコミットが無く、メインディレクトリから資料を作り直せないためである。取得と照合は次のとおりにする
      - リモート（`Target.remote`）から `refs/pull/<番号>/head` を 1 回取得する。`production_pr` の本番の PR を取得する今の `_span` と同じ取得である
      - 取得した SHA が、照会で固定した `ConfigPair.pull.head_sha` と同じときだけ、そのコミットで集計する
      - 違うときは、資料を作らずに止まる（`TrailError`。`release-steps` の `refused`）。照会と取得の間に PR の HEAD が進んだか、リモートが `--repo` と別のリポジトリを指しているためで、理由にはそのどちらかであることと打ち直しを書く。打ち直すと、進んだ後の HEAD で照会と取得がそろう
      - 取得に失敗したとき（ネットワークの失敗・PR が無い）は `GitError` で止まり、打ち直せる
    - 版上げ PR の HEAD は版上げのコミットを含み、保存先のバージョンは既に次の版である。そこで、版数計画の前の版はマージ先の先端の保存先から読む。次の版の読み方は、保存先の種類で分ける。HEAD の保存先から計画し直さないのは、上げ済みの版をもう 1 度上げた計画が資料に載るためである
      - 版数をファイルに書く保存先（`version_store.kind` が `plugin`・`json`・`pubspec`）では、次の版を HEAD の保存先から読む
      - 版数をファイルに書かない `version_store.kind: tag` では、HEAD の保存先（`TagStore`）から読まない。版上げ PR の承認の時点では次の版のタグがまだ公開されておらず、`TagStore` は前の版を返すためである。代わりに、既存のリリース記録（`record.py` の `released`）と同じく、PR の head のブランチ名をリリースブランチの書式（`NameFormats.branch_version`）で読んで次の版を戻す。単位が 2 つ以上のときは、ブランチ名に載らない単位の次の版を、版上げのコミットの単位ごとの行（`record_decide.approved_units`）から読む。head のブランチ名が書式に合わないときは、資料を作らずに止まる
  - `assemble.assemble` の片付けは、今回の組み立て専用の一時の作業場所の中に閉じる。これまでの形は、打った作業場所でリリースブランチを組み、失敗すると `git clean` で未追跡のファイルを消していた。この形では、組み立ての間に利用者が作った未追跡のファイルまで消え、`.gitignore` に当たる手順の生成物やキャッシュは消えずに次の実行に残る。一時の作業場所なら、無視するファイルを含めて丸ごと消せ、利用者の作業場所には触れない。費用は、版上げ 1 回につき次の表のとおりである。どのリリース方式でも子の Git が 1 回増え、所要時間は約 0.6〜0.8 秒増える。直接の起動は、`trunk`・`merge_base_branch` では 1 回増え、`release_branch` では 2 回増える（今回の参照の値と使用中の作業場所を確かめて消す 2 回。表の下の箇条）。`release_branch` では、`post-checkout` のフックを設定した利用先で、フックの起動も 1 回増える。表の列の意味は次のとおりである
    - 直接の起動: NDF が打つ Git の数
    - 子の起動: Git が中で起動する Git の数。`worktree add` は、取り出しのために子の `git reset --hard` を 1 回起動する（[Git の worktree の取り出しの実装](https://github.com/git/git/blob/v2.53.0/builtin/worktree.c#L373-L382)。Git 2.53.0 の `GIT_TRACE` でも 1 回だけと確かめた）
    - フック: `post-checkout` のフックを設定した利用先で起動する回数。フックは HEAD を切り替える操作と `worktree add` の取り出しの後に動く（[post-checkout の仕様](https://git-scm.com/docs/githooks#_post_checkout)）
    - 所要時間: このリポジトリ（3,288 ファイル）での 7 回の測定の中央値。フックの中身の時間は利用先ごとに違うので含めない

    | リリース方式 | 形 | 成功したときの直接の起動 | 子の起動 | フック | 所要時間（形で違う操作だけ） |
    | --- | --- | --- | --- | --- | --- |
    | `trunk`・`merge_base_branch` | これまで（打った作業場所で組み、失敗したら戻す） | 5 回（打つ前の確かめの `status`・`symbolic-ref`・`rev-parse`、終点への `switch --detach`、`switch --create`） | 0 回 | 2 回（`switch --detach`・`switch --create`） | `switch --detach` が 0.16 秒 |
    | `trunk`・`merge_base_branch` | この計画（一時の作業場所で組む） | 6 回（`worktree add`・`switch --create`・ブランチの値を読む `rev-parse`・`worktree remove`・使用中を見る `worktree list`・値を比べて消す `update-ref`） | 1 回（`reset --hard`） | 2 回（`worktree add`・`switch --create`） | `worktree add` が 0.65 秒、`worktree remove` が 0.12 秒。差し引き約 0.6 秒増える |
    | `release_branch` | これまで | 6 回（打つ前の確かめの 3 回、スプリントを集める `units.build` の切り替え 2 回、`switch --create`） | 0 回 | 3 回（`units.build` の切り替え 2 回・`switch --create`） | 形で違う操作は無い（`units.build` は両方の形にある） |
    | `release_branch` | この計画 | 8 回（`worktree add`、`units.build` の切り替え 2 回、`switch --create`・`rev-parse`・`worktree remove`・`worktree list`・`update-ref`） | 1 回（`reset --hard`） | 4 回（`worktree add`・`units.build` の切り替え 2 回・`switch --create`） | `worktree add` と `worktree remove` の分の約 0.8 秒増える |

    - 失敗したときに足す起動も違う。これまでの形は 3 回（戻す `switch`・`clean`・ブランチを消す `update-ref`）で、戻す `switch` でフックも 1 回動いた。この計画では、`switch --create` が失敗してブランチを作ったか分からないときだけ 1 回（`symbolic-ref`）足し、フックは動かない
    - 片付けは今回のものだけに限る（PR 4854 の t4731591592・t4731591300・t4731591599）。一時の作業場所は `worktree remove` でそのパスだけを外し、外せなければディレクトリも登録もリリースブランチも残して、パスと理由を標準エラーに出す。パスを選べない `worktree prune` は、利用者のほかの作業場所の登録まで消しうるので打たない。リリースブランチは、外す前に読んだ今回の値と比べて消し（`update-ref -d <参照> <値>`）、外した後に値が動いたか、別の作業場所が取り出していれば残す。値と使用中の確かめで、ブランチを作った回は直接の起動が 2 回増える。代わりの案の `git branch -D` は使用中の作業場所を見て止まるが、値を比べられず、外した後に動いた参照を消す
    - 範囲の終点が `.gitmodules` を持つときだけ、初期化済みのサブモジュールを取り出す `submodule update` の直接の起動が 1 回と、その子の起動（サブモジュールの取得と切り替え）が足される（下の箇条）。`.gitmodules` が無ければ、ファイルの有無を見るだけで Git は起動しない
    - workflow は毎回新しく取り出した作業場所で打つので、増える時間は組み立てのジョブの時間の上限（80 分）に比べて小さい
    - 代わりの案は 2 つある。(a) 打った作業場所で組み、実行の前後の未追跡と無視するファイルの一覧を比べて、増えたものだけを消す。一覧を取る `status --ignored` が 2 回増え、利用者が同じ間に作ったファイルとは見分けられない。(b) 打った作業場所で組み、未追跡のファイルを消さない。打ち直すと手順の生成物が残り、`writes` の外のファイルとして止まる。どちらも「NDF が作ったものだけを片付ける」を満たさないので、一時の作業場所を選ぶ
    - 一時の作業場所には、打った作業場所の無視するファイル（仮想環境など）が無い。手順がそれに頼るときは、手順の中で用意する。workflow はもともと新しく取り出した作業場所で打つので、変わらない
    - `worktree add` はサブモジュールを展開しないので、そのままでは、初期化済みのサブモジュールに版上げのツールを置く利用先で、ツールが一時の作業場所に現れず版上げが止まる。そこで、範囲の終点が `.gitmodules` を持つときだけ、一時の作業場所で `git submodule update --recursive` を打つ。`--init` を付けないので、取り出すのは打った作業場所で初期化済みのサブモジュール（共有の設定に URL があるもの）だけで、コミットは範囲の終点が固定したものになる。初期化していないサブモジュールを使う手順は、これまでの形でも使えなかったので変わらない。取り出しに失敗すれば、手順を流す前に止まる
  - このタスクでは「マージ先:」「設定の版:」と、PR 自身が配布の設定を変えるときの変更前と変更後の行を書く。設定の読み方は、上の表の Task 3 の 3 行のとおり、集計の経路ごとに変える。`assemble.assemble` の push の前の検査は、照会に置き換えない。版上げのコミットを GitHub で読めるのは push の後なので、照会で検査すると、版上げ手順が持ち込んだ旧い設定のキーや不正な設定を見つける前に、リリースブランチを利用者のリモートへ送ってしまう。`gate` は、読み手役に読ませる前に、資料の 3 行を照らし合わせる
- **満たす受け入れ条件:** 1・2・3
- **進め方:** テスト設計の「I2（設定の取得元）」「版上げ PR の資料（`assemble`）」「PR 自身が配布の設定を変える」の行の試験を先に書く → 通す最小実装 → 整理

### Task 4: マージする主体を決め、`release-steps answer` がマージの承認の写しを書く

- **対象ファイル:** `src/ndf/domains/release/route_decide.py`・`src/ndf/core/release_approval.py`（`Trail`・`Presentation`・`render_trail`・`parse`・`answer_chain`）・`src/ndf/core/merge_approval.py`（`MergeRow`・`render_merge_row`・`_parse_merge_row`・`merge_judgment`・`rows_of`・`write_answer_row`）・`src/ndf/ci_cli.py`（`_answer` を共通の書き込みへ移し、`_write_answer` を消す）・`src/ndf/domains/release/trail.py`（`answer`・`Answered`）・`src/ndf/domains/release/cli.py`（`cmd_answer`・`cmd_present` の `outputs`）・`contracts/schemas/result.schema.json`・`tests/domains/release/test_trail.py`・`tests/adapters/test_ci_cli_target.py`
- **変更内容:** `merger_of` で主体（`ndf_ci_merge`・workflow・人）を決め、主体が `ndf ci merge` で本番へ反映される承認だけ、正本から写しを作る（I4）。`answer` は `outputs.merge_approval`（`written`・`already`・`not_required`・`failed`）を返す。写しの失敗は写しを補うコマンドを `next` に返す。Task 1 の (2) の xfail の印を外す
- **満たす受け入れ条件:** 5・8・9
- **進め方:** テスト設計の「条件 5・8」「条件 5（MVV 判定）」「マージする主体」「写しの失敗からの再開」「I3（書く前に止まる）」「I3（写しだけ失敗）」「I4」「条件 9、I5」の行の試験を先に書く → 通す最小実装 → 整理

### Task 5: 提示に固定した値で回答を照らす

- **対象ファイル:** `src/ndf/core/release_approval.py`（`Fixed`・`fixed_mismatch`・`first_per_key`・`render_request`・`parse_request`）・`src/ndf/core/merge_approval.py`（`JudgmentStale`）・`src/ndf/domains/release/trail.py`（`Presented`・`present`・`Shown`・`judged`・`resume`）・`src/ndf/domains/release/cli.py`（`cmd_present`・`present_routes`・`_answer_args`・`_ERRORS`）・`src/ndf/domains/release/approval_decide.py`（`presentations` の行の読み足し）・`tests/domains/release/test_trail.py`
- **変更内容:** 提示のコメントに HEAD・資料の SHA-256・マージ先・設定の版・主体を固定し、`answer` の `--presentation`・`--after`・`--resume`・`--judged-base`・`--judged-config` と、`present` の `--reask` を足す。回答の時点の値で証跡を書かない（I2）。有効な最新の回答は投稿の順でなく回答の連なりの規則で決める（I1・I3）
- **満たす受け入れ条件:** 7・8
- **進め方:** テスト設計の「`present` の結果」「提示を省く条件（書き手）」「MVV 判定の値の固定」「条件 7（却下の後のマージ）」「条件 7、I1」「I1」の各行（提示し直し・従来の経路の承認の後の却下・却下の写しを後から補う・マージ先を変えた後の却下・設定の変更・書き手）、「I2」の各行（CD の判定・設定の取得元を除く）、「I3」の各行（書く前に止まる・写しだけ失敗を除く）、「結果の契約」「リポジトリの固定」「写しを補うコマンドを返す条件」「回答済みからの再開」の行の試験を先に書く → 通す最小実装 → 整理

### Task 6: 更新の前に提示・回答したリリースを引き継ぐ

- **対象ファイル:** `contracts/domains/release-forms-legacy.json`（新設）・`src/ndf/domains/release/forms_decide.py`（`legacy_reach_matches`）・`src/ndf/core/release_approval.py`（`legacy_presentation_of`）・`src/ndf/domains/release/trail.py`（`present` の古い形の分岐）・`tests/domains/release/test_trail.py`
- **変更内容:** NDF 11.0.52 が出した資料の届き方の節から操作と届け先を取り出し、今の設定と同じでマージ先が変わっていなければ、新しい形の照合をせずに写しを補うコマンドを返す。違えば新しい形の資料で提示し直す
- **満たす受け入れ条件:** 7・8
- **進め方:** テスト設計の「I2（古い形の提示）」「I1（古い形の却下）」「古い形の承認の書き手」の行の試験を先に書く → 通す最小実装 → 整理

### Task 7: `ndf ci merge` が提示と設定の版を照らし、マージの進め方を確かめる

- **対象ファイル:** `src/ndf/ci_cli.py`（`_parser`・`_merge`・`_approved_by`・`_Rejudge`・`_bound_check`・`_method_check`）・`src/ndf/core/merge_method.py`（新設。`method_refusal`・`fast_forward`）・`src/ndf/adapters/github_rules.py`（`MethodFacts`・`method_facts_of`）・`src/ndf/adapters/github.py`（`method_rules`・`compare_contains`）・`tests/adapters/test_ci_cli_target.py`
- **変更内容:** `--presentation`・`--approval`・`--approved-config`・`--method`・`--required` を受け、初めの判定と `_Rejudge` の両方で設定の版の変化と承認が要らない判定への変化を `approval_stale` にする。`merge.method` と GitHub の規則の食い違いを、マージの要求を送る前に `refused` で止める
- **満たす受け入れ条件:** 5・7
- **進め方:** テスト設計の「条件 5（マージの方式）」「条件 5（マージの進め方と GitHub の食い違い）」「条件 5（必須のチェック）」「承認を却下へ変えた後の古いコマンド」「承認が要らない判定への変化」「マージの方式の確かめの読み取り」「`strict` の最新化の合成」の行の試験を先に書く → 通す最小実装 → 整理

### Task 8: ルールセットの `workflows` の規則を検証用のリポジトリで確かめる

- **対象ファイル:** 無し（結果は実装の PR の本文に書く）
- **変更内容:** 設計書の「未確認のまま残ること」の「ルールセットの `workflows` の規則」と「必須のチェックを別に求める必要」の 2 行を、検証用のリポジトリで確かめる。`merge_group` だけで起動する定義で、(1) 規則の workflow を失敗させるとキューがマージしない、(2) 通常の PR が検査を待たずにキューへ入り、成功してマージされる、の 2 つを 1 回ずつ通し、実行の URL を残す。両方が通れば、Task 9 で設計書の (a)〜(d) の 4 か所をそろえて変える。どちらかが通らなければ設計のまま両方を残す
- **満たす受け入れ条件:** 5（Task 9 の前提）
- **進め方:** テスト駆動を適用しない。GitHub の実機の振る舞いを確かめる作業で、手元の試験では確かめられないため

### Task 9: キューへの追加・待ち・再投入と、キューの検査

- **対象ファイル:** `src/ndf/ci_queue.py`（新設。`enqueue_bound`・`await_bound_queue`・`requeue_check`・`queue_check`）・`src/ndf/adapters/github_merge.py`（`IN_MERGE_QUEUE_QUERY`・`ENQUEUE_MUTATION`・`DEQUEUE_MUTATION`・`MergeExpect`・`verify`・`Dequeued`）・`src/ndf/adapters/github.py`（`dequeue`・`merge`・`_enqueue`）・`src/ndf/adapters/ci.py`（`poll`・`Watch`）・`src/ndf/core/merge_method.py`（`queue_checkable`）・`src/ndf/core/merge_approval.py`（`QueueRecords`・`queue_records_of`・`entry_binding`・`dequeue_recorded`）・`src/ndf/ci_cli.py`（`_dequeue_queued`）・`src/ndf/domains/release/trail.py`（`rejected_hold`）・`contracts/limits/release.dispatch-retry.json`（新設。この時点では `requeue`）・`skills/release/assets/workflows/ndf-release-queue-check.yml`（新設）・`tests/adapters/test_ci_cli_target.py`・`tests/domains/release/test_trail.py`・`tests/skills/test_release_workflows.py`（新設）
- **変更内容:** `merge-queue` ではキューへの追加だけを送り、マージか設定の変更か通算の期限まで待つ。却下の `answer` は PR をキューから外し、外せなければ却下への `answer --resume` を返す。キューの検査は設定の版と承認を照らす。Task 8 の結果に合わせて、`queue_checkable` の条件 2 とテンプレートの `pull_request` の起動を残すか外す
- **満たす受け入れ条件:** 5・7
- **進め方:** テスト設計の「キューへ追加した後の設定の変更」「キューに入った後の却下」の行の試験と、詳細設計書の `ci_queue`・GitHub の読み書きの「単体テストの観点」を先に書く → 通す最小実装 → 整理

### Task 10: CD の判定で提示の固定した値を照らし、判定で読んだ設定でマージする

- **対象ファイル:** `src/ndf/domains/release/approval_decide.py`（`judge`・`Now`・`merge_done_candidates`・`merge_done`）・`src/ndf/domains/release/land.py`（`approval_state`・`ruleset_mismatch`・`Lander` の各メソッド・`_record_release`・`_finish`）・`src/ndf/domains/release/cli.py`（`cmd_approval_check`・`cmd_merge`・`cmd_materials`）・`contracts/schemas/ndf-settings/project.schema.json`（`merge_on`）・`/.ndf/project.json`（`release.cd.merge_on: approval_comment`）・`/.github/workflows/ndf-release-reusable.yml`・`skills/release/assets/workflows/ndf-release.yml`（`approval` の入力・`run-name`）・`tests/skills/test_release_workflows.py`
- **変更内容:** CD の判定が提示の固定した値と判定の時点の設定を照らす。`Lander` は起動時の `Strategy` でなく、判定で読んだマージ先の設定から本番のブランチ・承認の方式・マージの方式を決める。戻す PR はベースブランチのキューを見て経路と方式を選ぶ。ai-plugins の `.ndf/project.json` の変更はこの PR でコミットし、リリース承認で見る
- **満たす受け入れ条件:** 5・7・9
- **進め方:** テスト設計の「主体の値（CD）」「CD の対象とマージの設定」「MVV 判定の正本（CD）」「I2（CD の判定）」「戻す PR のマージ」「古い形の MVV 判定」の行の試験を先に書く → 通す最小実装 → 整理

### Task 11: `release-steps dispatch-merge` で workflow を起動して待つ

- **対象ファイル:** `src/ndf/domains/release/dispatch_decide.py`（新設）・`src/ndf/domains/release/dispatch.py`（新設）・`src/ndf/domains/release/cli.py`（`cmd_dispatch_merge`・`merge_next`）・`src/ndf/domains/release/approval_decide.py`（`dispatch_slots`）・`src/ndf/adapters/github.py`（`dispatch_workflow`・`workflow_runs`・`workflow_run`・`run_artifacts`・`run_jobs`・`check_annotations`・`actions_status`）・`contracts/limits/release.dispatch-retry.json`（`retry`・`reopen`・`listed_seconds`・`binding_seconds` を足す）・`skills/release/assets/workflows/ndf-release.yml`（`dispatch` の入力・`actions: read`）・`/.github/workflows/ndf-release-reusable.yml`（承認ごとの同時実行制御・完了の成果物）・`tests/domains/release/test_dispatch.py`（新設）・`tests/skills/test_release_workflows.py`
- **変更内容:** `merge_on: dispatch` の設定で、承認の `answer` が `dispatch-merge` を `next` に返し、同じ承認での打ち直しは起動済みの実行を返して要求を送らない。待ちは `adapters/ci.poll` を使い回す
- **Task 10 から移したもの:** (1) `approval_decide.merge_done` の (d)（完了の記録を書いた実行を `workflow_run`・`run_artifacts` で確かめる）と、`Lander.land` が最初に完了の記録を見て終える処理。どちらもこのタスクで作るアダプターが要る。(2) `ndf ci merge --production-gate stale`（工程の `release-merge`）が CD の扱う PR で `approval_stale` を返し `routes.retry` へつなぐ部分（`ci_cli.py`）。古い承認を流し直しへつなぐ流れで、`dispatch-merge` の `approval_stale` と隣り合うため。Task 10 の対象に挙がった `cmd_materials` は、設計が変える箇所を決めておらず受け入れ条件にも関わらないので変えない
- **満たす受け入れ条件:** 5
- **進め方:** テスト設計の「条件 5（workflow の起動）」の行と、詳細設計書の `dispatch-merge` の「単体テストの観点」を先に書く → 通す最小実装 → 整理

### Task 12: 取り消した主体の注記を検証用のリポジトリで確かめる

- **対象ファイル:** 無し（結果は実装の PR の本文に書く）
- **変更内容:** 設計書の「未確認のまま残ること」の「取り消した主体の見分け」を確かめる。手で取り消した実行と `timeout-minutes` を超えた実行の注記を 1 回ずつ読み、Task 11 の `cancel_cause_of` の想定と同じ形かを確かめて、実行の URL を残す。違えば Task 11 の試験の入力を実物の形に直す
- **満たす受け入れ条件:** 5（Task 11 の前提の確かめ）
- **進め方:** テスト駆動を適用しない。GitHub が付ける注記の実物を読む作業で、手元の試験では確かめられないため
- **扱い（2026-11-29 に決めた）:** 行わない。確かめるには検証用のリポジトリで実行を手で取り消し、`timeout-minutes` を超えさせる外部の操作が要る。確かめて違ったときの直し先は Task 11 の試験の入力だけで、本体の振る舞いを誤らせない。設計書の「未確認のまま残ること」の「取り消した主体の見分け」の行は残す。受け入れ条件 5 は Task 14 の単位で記録する

### Task 13: 設計 PR の承認を控えから取り込み、1 回の回答でマージまで進める

- **対象ファイル:** `src/ndf/progress/run.py`（`stale_routes`・`_failed_report`・`carry_path`）・`src/ndf/progress/command.py`（`_retry_carry`）・`src/ndf/progress/gate/answering.py`（`answer`・`_post_trail`・`github_post`・`carried_answer`）・`tests/adapters/test_ci_cli_target.py`
- **変更内容:** `approval_stale` の結果に控えの場所と `--carry` を返し、`retry --carry` で控えを工程の状態へ取り込み、流し直したゲートで控えの 6 つの値を照らして回答を記録する。Task 1 の (3) の xfail の印を外す。Task 1 で設計の想定と違う原因が見つかっていれば、このタスクに入らず `判断が要る` で戻す
- **実装の前に決めたこと（2026-11-29、単位の作業者の確かめを受けて conductor が決めた）:** 設計書の決定 4 が前提にした振る舞いが、今のコードで 2 点成り立たなかった。次のとおり決めたので、このタスクは `判断が要る` で戻さずに、下の 2 点を含めて実装する
  - **`approval_stale` の後の流し直しで承認ゲートが質問し直さない件:** `approval_stale` で失敗した工程を `retry` で始め直すときは、承認ゲートのステップと、その前の読み手役のステップの記録を未了に戻す（`src/ndf/progress/folding.py` の `_started`。同じ 2 つを未了に戻す前例は `answering._reopen_unbound`）。設計 PR を作るステップは流し直さない。工程の最初のステップから流し直す案は、設計 PR の作成とレビューをやり直す費用が大きいので採らない。`_failed_report` の要約（「next で承認ゲートから質問し直す」）は、この直しで実際の振る舞いと合う
  - **承認資料の全文の SHA-256 が流し直すたびに変わる件:** 承認資料から `- 質問の id:` の行を外す（`src/ndf/progress/gate/asking.py`。id は結果 JSON の `metrics.gate.id` が持つ）。同じ対象・同じ内容の資料は同じ SHA-256 になる。取り違えは提示の識別子（`presentation`）が防いでいるので弱まらない。照合の時だけ行を除く案は、照合の規則が 2 つになるので採らない。控えをやめる案は、決定 4 の「問い直さない」を崩すので採らない
  - **控えに写す質問の文と資料の出所:** `approval_stale` で止まった結果に、今の対象で組んだ質問の文と承認資料（パスと SHA-256）を載せる。会話のセッションはそれを利用者に見せ、控えへ写す
  - 対象ファイルに `src/ndf/progress/folding.py` と `src/ndf/progress/gate/asking.py` を足す。設計書（`issues/issue-4795-design.md` の決定 4）と詳細設計の「設計 PR の回答の控え」の節も、この単位で上の 3 点に合わせて直す
- **満たす受け入れ条件:** 6
- **進め方:** テスト設計の「条件 6」「条件 6（待つステップが無い）」「決定 4（設計 PR の入口）」の行の試験を先に書く → 通す最小実装 → 整理

### Task 14: 手順書を設定の値で場合分けする

- **対象ファイル:** `skills/release/SKILL.md`・`skills/release/references/release-steps.md`・`skills/release/references/release-workflow.md`・`skills/development-workflow/references/production-merge.md`・`skills/development-workflow/references/approval-request.md`
- **変更内容:** タグ・GitHub Release の作成を無条件の手順として書いた箇所を、`release.tag`・`release.github_release` が決める場合の説明に直す。承認からマージまでの手順を、マージする主体（`ndf_ci_merge`・workflow・人）で場合分けして `production-merge.md` に書く。`answer --by user` に `--presentation` が要るようになるため、`present` の `routes` を使わずに `answer` を組む呼び出し元（オーガナイザーのまとめたリリース・`waiting.md` の手順）を検索し、`routes` から組むように直す（設計書の「壊れうる箇所」）。検索で見つかった地図の外のファイルは、このタスクの変更内容に足して理由を書く
- **地図の外で直したファイル:** `references/parallel.md`・`references/waiting.md`（`answer` を `routes` を使わずに組んでいた呼び出し元）、`references/conductor-entrypoints.md`（マージする主体を workflow に固定していた）、`development-workflow` の `SKILL.md`（`production-merge.md` の改めた見出しを指していた）、`release` の `references/form-package-plugin.md`（タグと GitHub Release を無条件の手順として書いていた。条件 10）
- **この単位へ足した実装（2026-11-30、手順書の作業者の確かめを受けて conductor が決めた）:** 手順書は 5778b6ac5 で直した。その確かめで、設計が決めた 2 点が実装に無いと分かったので、この単位で直す。どちらも承認済みの設計書の範囲で、設計は変えない
  - **`present`・`answer` が返す `ndf ci merge` の引数:** `plugins/ndf/src/ndf/domains/release/cli.py` の `merge_command` に、設計書の「承認からマージまでの手順」の手順 3 が決めた `--approved-config`・`--presentation`・`--approval`・`--method`・`--required`・`--budget` を足す。`--method` はマージ先の設定の `merge.commit`、`--required` は `ci.required_checks`（空なら `--budget` も渡さない）、`--budget` は `contracts/templates/params.json` の `ci_budget` の既定から組む。今のままでは、手順どおりに打つと承認していない方式でマージし、必須のチェックを待たず、承認の後の設定の変化を照らさないためである。`merge.method` が `direct` の設定と、規則がある `strict` の設定で `ndf ci merge` が `refused` で止まるのは設計の決定どおりで、変えない。返った `next` の引数を確かめる試験を先に書く（引数を手で組む今の試験では落ちない）
  - **`outputs.dequeue_cause`:** 却下で PR をキューから外せなかった失敗の種類（`transient`・`permission`・`other`）を、設計書のとおり結果の `outputs` に載せる。試験を先に書く。手順書の「打ち直さず理由を利用者へ伝える」は、種類ごとの分け方（設計書の表）に合わせて直す
  - この 2 点はテスト駆動で進める。手順書の文言は下のとおりテストを書かない
- **満たす受け入れ条件:** 5・10
- **進め方:** テスト駆動を適用しない。`.md` の文言を照合するテストは書かない決まりで（テスト設計の「条件 10」）、レビューする人が差分を読んで確かめる

## レビューの単位

| 単位 | 含むタスク | 満たす受け入れ条件 | 見込みの差分の行数 | 実際の行数 |
| --- | --- | --- | --- | --- |
| 質問の文 | Task 1・2 | 4795:1〜4 | 約 700 | （実装の後に書き足す） |
| 承認資料の届き方 | Task 3 | 4795:1〜3 | 約 600 | +832 −128 |
| マージの承認の写し | Task 4 | 4795:5・8・9 | 約 900 | +1060 −194 |
| 提示の固定と照合 | Task 5 | 4795:7・8 | 約 900 | +920 −185 |
| 古い形の提示の引き継ぎ | Task 6 | 4795:7・8 | 約 400 | +543 −11 |
| `ndf ci merge` の照合と進め方 | Task 7 | 4795:5・7 | 約 800 | +820 −63 |
| キューの待ちと却下の外し | Task 8・9 | 4795:5・7 | 約 900 | +2089 −124（Task 8 は未実施） |
| CD の判定とマージ | Task 10 | 4795:5・7・9 | 約 900 | +858 −70（`merge_done` の実行の確かめと開始時の完了の記録の確かめは Task 11 へ） |
| workflow の起動と待ち | Task 11・12 | 4795:5 | 約 950 | +1935 −36（Task 12 は未実施。Task 10 から移した `ndf ci merge --production-gate stale` の CD の扱いを含む） |
| 設計 PR の回答の控え | Task 13 | 4795:6 | 約 400 | （実装の後に書き足す） |
| 手順書 | Task 14 | 4795:5・10 | 約 300 | +514 −116（`ndf ci merge` の引数と `outputs.dequeue_cause` の実装を含む） |

見込みの合計が 1,000 行を大きく超えるため、タスクの依存の向き（質問 → 資料 → 回答の記録 → `ndf ci merge` → CD → 設計 PR → 手順書）で 11 の単位に分けた。表の順に流せば、どの単位も前の単位の上で単独にテストが通る。行数は `git diff --shortstat <ベース>...HEAD -- . ':(exclude)uv.lock' ':(exclude)issues/issue-*'` で数える。

## リファクタリングの時機

| 時機 | 対象 | 理由 |
| --- | --- | --- |
| 実装の前（プレリファクタリング） | しない | 触るファイルで最も大きいのは `progress/command.py` 1,000 行・`adapters/github.py` 994 行・`progress/run.py` 988 行で、#436 の 3,706 行の 1 ファイルのような集中は無い。同じファイルを触るタスクが最も多いのは `adapters/github.py`・`trail.py`・`release/cli.py` の各 3〜4 / 14（約 2〜3 割）。テストは `adapters.github` を 56 ファイル・886 件、`progress.command` を 24 ファイル・481 件、`core.merge_approval` を 8 ファイル・114 件、`records.reading` を 6 ファイル・115 件が覆う。新しい責務は新設のモジュール（`core/release_approval.py`・`core/release_config.py`・`core/merge_method.py`・`ci_queue.py`・`dispatch.py`・`dispatch_decide.py`）へ置く設計で、既存の大きいファイルへは積まない |
| 実装の中 | 各タスクで行う | `tdd-cycle` のリファクタリングのステップ |
| スプリントの終わり（cross-refactoring） | `adapters/github.py`（Task 7・9・11 が GitHub の読み書きを足す）、`release/cli.py` と `trail.py`（Task 4・5・6・9・10・11 が引数と結果の組み立てを足す）、`ci_queue.py` と `dispatch.py` の待ちのループ（どちらも `adapters/ci.poll` を使う同じ形の処理）、`pull_view` と `release_config.read_pair` を 1 回の GraphQL にまとめられるか（設計書の「決定 2」の費用の比較の代わりの案 (a)） | 複数の単位が同じファイルに同じ形の処理を足すため、単位をまたぐ重複が出やすい。`read_pair` の呼び出し元は Task 2・3・5・7・10 にまたがり、全部がそろってから応答の形を 1 つに決めるため |

## リスクと対処

| リスク | 対処 |
| --- | --- |
| Task 1 の (3) で、設計 PR が止まった原因が設計の想定（決定 4）と違う | Task 13 に入らず `判断が要る` で戻し、設計の工程と設計承認ゲートへ戻す |
| Task 8 のルールセットの規則が、個人のアカウントのリポジトリで使えない | 設計のとおり、照らせない構成として `ndf ci merge` が `refused` で止まる形のまま実装し、結果を PR の本文に書く |
| `release-steps answer` を呼ぶ既存の経路が `--presentation` を渡さず止まる | Task 14 で呼び出し元を検索して `routes` から組むように直し、見つかった箇所を PR の本文に書く |
| 列 `reach` を消すと、列を行ごとに必須と見る既存のテストが落ちる | Task 2 でそのテストを新しい列の構成に合わせて直す（設計書の「壊れうる箇所」） |
| 会話の AI が利用者の承認を記録して本番へのマージを起動できる経路を足す（設計書の「人へ残す判断」の C2） | 設計承認で判断を受けた範囲だけを実装し、リリース承認ゲートで差分を見てもらう。受け入れない利用先は `approval.via: review` か `merge.actor: human` を使う |

## 切り戻し手順

- 単位ごとの PR を revert すれば戻せる。データの移行は無い。`release-forms.json` の列の変更と `.ndf/project.json` の `merge_on` は、同じ PR の revert で一緒に戻る
- 新しい形の提示に回答済みのリリースは、戻した後の版では写しの行を読まないので、提示し直して回答を取り直す

## 完了の定義

- [ ] 受け入れ条件 1〜10 をすべて満たし、条件ごとに設計書の「テスト設計」の行の試験か、レビューの確かめ（条件 10）が対応している
- [ ] Task 1 の再現のテストがすべて通り、`xfail` の印が残っていない
- [ ] Task 8・12 の検証用のリポジトリの実行の URL を実装の PR の本文に書いた
- [ ] `standard` の検証の段階（範囲テスト・全体テスト・`claude plugin validate .`。詳細は `quality-gates`）を通した
- [ ] 「レビューの単位」の実際の行数を書き足した
