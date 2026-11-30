# 要求仕様: 保存先を決まりどおりに移し、追跡しないものを作る側で無視させる

元の Issue: https://github.com/devbasex/ai-plugins/issues/4244

## 何が起きたか

2026-11-27 までに、AI の worker が工程の作業ファイルを直接書けずに止まることが 2 回起きた。NDF は進み具合の記録と工程の作業ファイルを `.git/ndf/` の下に置いていて、Claude Code が `.git` の下への書き込みを保護の対象として拒んだためである（worker の結果ファイルの https://github.com/devbasex/ai-plugins/issues/4562 と、承認資料の https://github.com/devbasex/ai-plugins/issues/4590 ）。権限の設定を変えても外れず、コマンド経由で書く回避（ https://github.com/devbasex/ai-plugins/pull/4591 ）を入れた。利用者は 2026-11-27 に、`.git/ndf/` を廃止し、すべてを `.ndf/` の下の追跡しないディレクトリへ移すと決めた。

これとは別に、2026-11-14 には、cross-refactoring の作業ファイル 2 件が修正のコミットに入り、レビューで見つけて外した（上位の課題 https://github.com/devbasex/ai-plugins/issues/3500 の「何が起きたか」の場面 1。以下、事例 1）。作業ファイルは無視の対象だったが、一度コミットに入ると以後も入り続ける状態だった。

この課題は、上位の課題が決めた保存先の決まりのうち、「実物を決まりどおりの場所へ移すこと」と「追跡しないものを作る側で無視させること」を受け持つ子の課題である。起票の時点（2026-11-23）の本文は、ロックと cross-review・cross-refactoring の作業場所を `.git/ndf/` の下へ移すとしていた。2026-11-27 の決定で、移す先はメインディレクトリの `.ndf/` の下になった。

## 種類

機能追加
（保存先を移し、無視の仕方の約束を足すため。今のコマンドのコントラクトと手順書に、この約束は無い。事例 1 は不具合で、従の部分として受け入れ条件 11〜13 で扱う）

## 今の姿

これまでの保存先と無視の仕方は、上位の課題（ https://github.com/devbasex/ai-plugins/issues/3500 ）の「今の姿」にある。この課題が移すものは、これまで次の場所にあった（2026-11-29、main 8d79fbe96 で確かめた）。

| 中身 | これまでの保存先 |
| --- | --- |
| ステートマシンの DB・耐久の記録（中断した工程を再開するための実行の記録）・工程の作業ファイル・開発ループの記録（スプリントの開発の繰り返しの記録） | `.git/ndf/state/`（`plugins/ndf/src/ndf/core/durable.py:409` が git の共通ディレクトリを求めて書く） |
| ロック | `.git/ndf-main.lock`・`.git/ndf-branch-strategy.lock`・`.git/ndf/acceptance-<番号>.lock`（`/work/ai-plugins/.git` の `ls` で確かめた） |
| worktree レジストリ（worktree の割り当ての台帳）と、退避した worktree | `.git/ndf/worktree-registry.json`・`.git/ndf/worktree-trash/` |
| cross-review と cross-refactoring の作業場所 | メインディレクトリの `.worktrees/.ndf/` |
| conductor と supervisor の作業メモ（承認資料・PR 本文の下書きなど） | 慣習でメインディレクトリの `.ndf/tmp/<レーン>/`。手順書に決まりが無く、worktree ごとのテストの出力（`.ndf/tmp/junit.xml`）と同じフォルダを使っていた |

これまで、`ndf worktree create` は、根の `.gitignore` に `.worktrees/` の登録が無いと作らずに止まった（`plugins/ndf/src/ndf/domains/worktree/create.py:68`）。cross-refactoring の作業ファイル（`.cross_refactoring/`）と worktree のテスト環境の証跡（`.ndf-evidence/`）は、NDF が git の共通ディレクトリの `info/exclude` に登録して無視させていた（`domains/crossrefactor/workspace.py:150`・`domains/worktree/testenv.py:316`）。

これまで、設定ファイルの `.ndf/worktree.json` は、ファイル全体をメインディレクトリから読んでいた。linked worktree のブランチで値を変えても、マージしてメインディレクトリを最新にするまで効かなかった。一方で、工程が書くファイルの一覧（`plugins/ndf/contracts/domains/ndf-files.json`）は、このファイルの保存先を今の worktree としていて、コードと食い違っていた。`.ndf/release.json` は、コマンドを打った作業場所から読んでいて、一覧と合っていた（2026-11-30 に、`plugins/ndf/src/ndf/domains/worktree/ndf_settings.py` の `load` と `plugins/ndf/src/ndf/domains/release/assemble.py` の `decl_mod.load(root)` で確かめた。この要求の前の版は、`release.json` もメインディレクトリから読んでいたと書いていた）。

## 何を足すか・変えるか

| | これまで | この変更の後 |
| --- | --- | --- |
| ステートマシンの DB・耐久の記録・工程の作業ファイル・開発ループの記録・ロック・worktree レジストリ | `.git/ndf/` の下と `.git/` の直下 | メインディレクトリの `.ndf/` の下の追跡しないディレクトリ。NDF は `.git/` の下に何も作らない |
| 工程の作業ファイルの書き方 | AI は直接書けず、コマンド経由で書いた | 保存先が `.git/` の外になり、AI が直接書ける |
| cross-review と cross-refactoring の作業場所 | メインディレクトリの `.worktrees/.ndf/`。保存先の表に行が無かった | メインディレクトリの `.ndf/` の下の追跡しないディレクトリ。保存先の表に行がある |
| conductor と supervisor の作業メモ | テストの出力と同じ `.ndf/tmp/` を慣習で使っていた | メインディレクトリに 1 つの、作業メモだけの保存先を持つ。テストの出力は worktree ごとの `.ndf/tmp/` に残す |
| `.ndf/worktree.json` を読む位置の宣言 | コードはファイル全体をメインディレクトリから読み、一覧は今の worktree のファイルとしていた | 読む位置は変えない。一覧の列 `main_keys`（メインディレクトリから読むキーの宣言）に全キーを書き、コードは読む位置を宣言から得る |
| `ndf worktree create` | 根の `.gitignore` に登録が無いと止まった | 登録が無くても作る。NDF は根の `.gitignore` を書かない |
| `.cross_refactoring/` と `.ndf-evidence/` の無視 | `info/exclude` に登録した。追跡済みのファイルには効かなかった | 作るときに中へ `*` だけの `.gitignore` を置く。`info/exclude` には書かない |
| cross-refactoring の作業ファイル（事例 1） | 一度入ると追跡され続けた | cross-refactoring の 1 つの工程を受け持って起動される AI の CLI（codex・kiro・claude。以下「担当」）の起動の前に作り直し、追跡されていれば追跡から外す |

## 今の利用者への影響と互換

- この変更の後、前のバージョンが `.git/ndf/` の下に書いた記録は、メインディレクトリの `.ndf/` の下へ移る。動いているスプリントは移した後も続きから進む（受け入れ条件 4）
- この変更の後、NDF の記録は作業ディレクトリの中の無視されたフォルダにあるので、利用者が `git clean -fdx` を打つと消える。これまでは `.git/` の下にあり、消えなかった
- ロックの保存先が変わるため、新しいバージョンへの入れ替えは、そのリポジトリで動いている NDF のセッションをすべて止めてから行う（前提 3）
- この変更では、`.ndf/worktree.json` と `.ndf/release.json` を読む位置は変わらない。linked worktree のブランチで `.ndf/worktree.json` を変えても、これまでどおり、マージしてメインディレクトリを最新にするまで効かない
- この変更では、利用者が根の `.gitignore` と `info/exclude` に書いた既存の行は消さない

## なぜ困るか

- `.git/` の下に作業ファイルがあると、AI がファイルを直接書けず、コマンド経由で書く回避の手順を持ち続けることになる。回避を知らない工程は止まる
- 無視を利用者の根の `.gitignore` の登録に頼ると、登録の無いリポジトリで NDF の記録や作業ファイルが Pull Request の差分に入る。登録を求めて止まると、利用者はリポジトリに NDF のための行を足さなければ使い始められない
- 事例 1 では作業ファイルが Pull Request に入り、修正のラウンドを 1 回使った
- 作業メモとテストの出力が同じフォルダにあると、そのフォルダを worktree ごとにするかメインディレクトリに 1 つにするかを決められない

## 目的

この変更の目的は、次の 3 つができるようにすることです。

- NDF が `.git/` の下に何も置かず、記録と作業ファイルがメインディレクトリの `.ndf/` の下の 1 か所にあり、AI と人が直接読み書きできる
- 追跡しないフォルダとファイルが、利用者の根の `.gitignore` と `info/exclude` の登録に頼らずに無視され、登録の欠けで NDF が止まらない
- cross-refactoring の作業ファイルが、追跡されたまま次のコミットへ持ち越されない

## 対象範囲

含む:
- `.git/ndf/` の下と `.git/` の直下に NDF が置いているもの（ステートマシンの DB・耐久の記録・工程の作業ファイル・開発ループの記録・ロック・worktree レジストリ・退避した worktree）を、メインディレクトリの `.ndf/` の下の追跡しないディレクトリへ移すこと。前のバージョンの記録の移し替えを含む
- cross-review と cross-refactoring の作業場所を、メインディレクトリの `.ndf/` の下へ移すこと
- conductor と supervisor の作業メモの保存先を、テストの出力と分けて決めること
- `.ndf/worktree.json` をメインディレクトリから読むことを、工程が書くファイルの一覧の列 `main_keys` に宣言し、コードが読む位置を宣言から得るようにすること
- `ndf worktree create` が根の `.gitignore` の登録を求めるのをやめること
- NDF が `info/exclude` へ書くのをやめること（`.cross_refactoring/` と `.ndf-evidence/`）
- 事例 1: 担当の起動の前に、担当が動くディレクトリの `.cross_refactoring/` を作り直すこと（前の作業ファイルを消し、追跡されていれば追跡からも外す）
- 手順書（`worktree`・`cross-refactoring` の Skill と、作業メモの保存先を述べる手順書）と用語集（「チェックアウトの保存先」「worktree レジストリ」）と README を、新しい保存先に合わせること

含まない:
- 保存先の表と、保存先の名前からパスを求める方法（ https://github.com/devbasex/ai-plugins/issues/4243 で扱う。この課題はその方法を使う）
- 引継ぎ文書をステートマシンの DB の記録へ移すこと（ https://github.com/devbasex/ai-plugins/issues/4245 で扱う）
- 前のバージョンの残り（10 系の記録・移した後に残る `.worktrees/.ndf/` と `.git/ndf/` の実物）を片付けること（ https://github.com/devbasex/ai-plugins/issues/4246 で扱う）
- 外部サービスへ示す開発ループの記録と計画の進みのファイルのパスのコントラクト（ https://github.com/devbasex/ai-plugins/issues/4237 で扱う）
- 担当が `git add -f` で入れた作業ファイルを、その起動のコミットから除くこと（コミットの作り直しはしない）
- 根の `.gitignore` を NDF が書くこと、利用者が書いた既存の行を消すこと
- `.ndf/worktree.json` の依存の用意（`deps`）とテスト環境（`testenv`）を、ブランチの worktree に書いた値から読むこと（ https://github.com/devbasex/ai-plugins/issues/4932 で扱う）。レビューされていないブランチが書いたコマンドが利用者のマシンで動くようになる変更で、人の承認が要る。保存先と無視の仕方（この課題の主題）の外にある

## 前提

- 前提 1: 保存先の名前からパスを求める方法（ https://github.com/devbasex/ai-plugins/issues/4243 ）が先に入っている。同じ Pull Request で一緒に入れてもよい
- 前提 2: 前の起動の進捗のファイルは、次の起動の前に消してよい（結果ファイルは担当の起動が終わった直後に回収先の一時ディレクトリへ移してあり、進捗のファイルは担当が動いている間に、進捗が止まっていないかを監視するためだけに使う）
- 前提 3: 新しいバージョンへの入れ替えは、そのリポジトリで動いている NDF のセッションをすべて止めてから行う。ロックの保存先が変わるため、前のバージョンと新しいバージョンが同時に動くと、同じ操作を別々のロックで取る。この手順は CHANGELOG の移行の手順に書く
- 前提 4: 移し替えを自動で行うか手で行うか、コマンド経由で書く回避を残すか、`.ndf/` の下のディレクトリの名前は、上位の課題の「未決」のとおり設計で決まる

## 受け入れ条件

- [ ] 1. `.git/ndf/` の無い新しいリポジトリで、スプリントを始めて工程を 1 つ進め、worktree を 1 つ作り、cross-refactoring の作業場所を用意した後、`.git/` の下に NDF が作ったファイルとディレクトリが無い（`.git/ndf` と `.git/ndf-*.lock` が存在しない）（上位の課題の受け入れ条件 8 に当たる）
- [ ] 2. 受け入れ条件 1 の操作で NDF が書いた記録（ステートマシンの DB・耐久の記録・工程の作業ファイル・ロック・worktree レジストリ）は、メインディレクトリの `.ndf/` の下にある。同じ操作を linked worktree から打っても、同じメインディレクトリのパスに書かれる。メインディレクトリと linked worktree の `git status` に、これらのファイルが出ない
- [ ] 3. 工程の作業ファイル（worker の結果ファイル・承認資料）の保存先のパスに、`.git` のディレクトリが含まれない
- [ ] 4. 前のバージョンが `.git/ndf/state/` に書いた、動いている途中のスプリントの記録があるリポジトリで、新しいバージョンへ入れ替えた後、そのスプリントの状態が入れ替えの前と同じに読め、次の工程へ進められる（上位の課題の受け入れ条件 9 に当たる。記録のキーは絶対パスから作られるので、保存先が変わっても、移し替えの前の記録を続きから引けるようにする）
- [ ] 5. 移し替えは、移した先で読めることを確かめてから元を消す。移し替えが途中で止まったとき、`.git/ndf/` の元の記録は残っていて、やり直すと受け入れ条件 4 の状態になる
- [ ] 6. ロックを移した後、同じロックを 2 つのプロセスが同時に取ろうとすると、後のプロセスは取れない
      未確認: これまでの排他の振る舞いは確かめていない。これまでのテスト（`plugins/ndf/tests/domains/worktree/test_worktree_git.py:271`）はロックのファイルのパスだけを確かめていて、排他を確かめるテストは見つからなかった（2026-11-29、main 8d79fbe96 で `git grep -n -E 'mainlock|main_lock' -- plugins/ndf/tests`）
- [ ] 7. cross-review と cross-refactoring の作業場所は、メインディレクトリの `.ndf/` の下に作られ、保存先の表（`plugins/ndf/contracts/domains/locations.json`）に行がある。環境変数 `NDF_WORKTREE_BASE` に値があるときは、これまでと同じくその値の位置に作られる
- [ ] 8. conductor と supervisor の作業メモの保存先が保存先の表に 1 行あり、linked worktree から求めてもメインディレクトリの下のパスになる。テストの出力の保存先（`.ndf/tmp`）は、linked worktree から求めるとその worktree の下のパスになる
- [ ] 9. `.ndf/worktree.json` は、どの worktree で NDF のコマンドを打っても、メインディレクトリの値が使われる。linked worktree でどのキー（`deps`・`guard`・`remote` など）を変えても、その worktree で打ったコマンドはメインディレクトリの値を使う。工程が書くファイルの一覧（`ndf-files.json`）の`.ndf/worktree.json` を表す行（行の名前は `worktree`。git の worktree のことではない）の列 `main_keys` に、`.ndf/worktree.json` の全キーが挙がっている。`.ndf/release.json` は、これまでどおりコマンドを打った作業場所の値が使われる
- [ ] 10. 根の `.gitignore` に `.worktrees/` が無いリポジトリで、`ndf worktree create` が worktree を作って終了コード 0 で終わる。終わった後、根の `.gitignore` は変わっていない（上位の課題の受け入れ条件 3 に当たる）
- [ ] 11. 事例 1（追跡されていないとき）: `.cross_refactoring/` に前の起動の作業ファイルが追跡されずに残っている作業場所で、担当を起動する直前に、`.cross_refactoring/` には `*` だけの `.gitignore` だけがあり、`git ls-files .cross_refactoring` が空である（上位の課題の受け入れ条件 5 に当たる）
- [ ] 12. 事例 1（追跡されているとき）: `.cross_refactoring/` のファイルが追跡されている作業場所で、担当を起動する直前に、`git ls-files .cross_refactoring` が空で、`.cross_refactoring/` には `*` だけの `.gitignore` だけがある。担当の次のコミットの後も `git ls-files .cross_refactoring` が空である（上位の課題の受け入れ条件 5 に当たる）
- [ ] 13. 事例 1 の片付けの前後で、`.cross_refactoring/` の外のファイル・コミットしていない変更・ステージ済みの変更は変わらない（上位の課題の受け入れ条件 6 に当たる）
- [ ] 14. NDF は `info/exclude` に行を足さない。`info/exclude` に登録が無いリポジトリでも、`.cross_refactoring/` と `.ndf-evidence/` の中のファイルは `git add -A` で入らない
- [ ] 15. NDF のコード・hook・手順書は、`git clean` に無視されたファイルも消す指定（`-x`・`-X`）を付けて打たない。README に、`.ndf/` の下の追跡しないディレクトリが `git clean -fdx` で消えることが書かれている（上位の課題の受け入れ条件 10 に当たる）
      前提の確認: `git grep -n -E 'git clean|"clean"' -- plugins/ndf ':!*tests*'` → `-fd` の 2 件だけ（2026-11-29、main 8d79fbe96）
- [ ] 16. 手順書・用語集・README に、`.git/ndf` を今の保存先として示す記述が無い（`git grep -n -F '.git/ndf' -- plugins/ndf docs/glossary README.md ':!*tests*'` に残るのは、前のバージョンの保存先の説明と移行の手順だけである）
      前提の確認: 同じコマンドは今 6 ファイルに当たる（`docs/glossary/` の 3 つ、`plugins/ndf/skills/worktree/` の 3 つ。2026-11-29、main 8d79fbe96）
- [ ] 17. 実装の worktree のコードで作った作業場所の中で、相手役の codex・kiro・claude をそれぞれ 1 回起動し、どれも作業場所の中にファイルを書ける

## 非機能の条件

| 大項目 | 条件 |
| --- | --- |
| 移行性 | 移す対象は、`.git/ndf/` の下と `.git/` の直下にこの変更より前のバージョン（今のバージョン）が書いた記録（ステートマシンの DB・耐久の記録・開発ループの記録・worktree レジストリ・工程の作業ファイル・退避した worktree）。10 系の残り（`estimate/`・`sprint-limpl/`・`step-history.jsonl`・`test-run/`・`state.v10-*`）と、動いていない cross-review・cross-refactoring の作業場所は移さない。移し替えは、移した先で読めることを確かめてから元を消す。前のバージョンと新しいバージョンは同時に動かさない（前提 3） |

## 影響

| 対象 | 影響 |
| --- | --- |
| 公開インタフェース | 変わる（互換あり）。`ndf worktree create` は `.worktrees/` の登録が無くても止まらない。状態の保存先が `.git/ndf/` の下からメインディレクトリの `.ndf/` の下へ変わり、前のバージョンの記録は移して読む。保存先を差し替える環境変数（`NDF_PROGRESS_DB`・`NDF_WORKTREE_BASE`）の意味は変わらない。設定のファイル（`.ndf/worktree.json`・`.ndf/release.json`）を読む位置は変わらない |
| データ | 状態ファイルの形は変わらない。保存先が変わり、前のバージョンの記録を移す（受け入れ条件 4・5） |
| 既存の振る舞い | この変更の後は、担当の起動の前に、前の起動の進捗のファイルを消すようになる。作業ファイルが追跡されていたときは、次のコミットに削除が入るようになる。NDF の記録は `git clean -fdx` で消えるようになる。conductor と supervisor の作業メモの保存先が変わる |

## 検証手段

| 項目 | 手段 |
| --- | --- |
| テスト | `uv run --frozen --project . --all-extras pytest plugins/ndf/tests -q -n 4`（CI のジョブでも同じ範囲を打つ） |
| 静的解析・型検査 | `PATH=/work/ai-plugins/.venv/bin:$PATH ndf check`（CI の検査と同じ） |
| 手動確認（マージ前） | 受け入れ条件 17: conductor が、実装の worktree のコードで cross-refactoring の作業場所を作り、codex・kiro・claude の相手役を 1 回ずつ起動して、作業場所の中にファイルが書けることを確かめる。書けない相手役があれば、設計へ戻す |
| 手動確認 | conductor が、ai-plugins のメインディレクトリを新しいバージョンに入れ替えた後、(a) 入れ替えの前から動いていたスプリントが続きから進むこと、(b) 工程を 1 つ進めても `.git/` の下に NDF のファイルが増えないこと、(c) AI の worker が工程の作業ファイルを Write の Tool で書けることを確かめる |

## リリース後の確認の計画

| 条件 | 経路を動かすバージョン | 確かめる時点 |
| --- | --- | --- |
| 1. `.git/` の下に NDF が作ったファイルとディレクトリが無い（実物のリポジトリでは、入れ替えの後に増えないこと） | 配ったバージョン | このリリースの後 |
| 3. 工程の作業ファイルの保存先が `.git` の外で、worker が Write の Tool で書ける | 配ったバージョン | このリリースの後 |
| 4. 動いている途中のスプリントの記録が、入れ替えの後も同じに読め、次の工程へ進められる | 配ったバージョン | このリリースの後 |

## 起票者の推定

| # | 条件 | 推した出所 | この要求での扱い |
| --- | --- | --- | --- |
| S1 | ロックを `.git/ndf/locks/` へ、cross-review・cross-refactoring の作業場所を `.git/ndf/work/` へ移す | 2026-11-23 に承認された設計（ https://github.com/devbasex/ai-plugins/pull/4197 ）の、保存先ごとの決まりの表 | 採らない。2026-11-27 の利用者の決定（`.git/ndf/` の廃止）で、移す先はメインディレクトリの `.ndf/` の下になった（受け入れ条件 1・2・7） |
| S2 | 最初のタスクとして、相手役が `.git/ndf/work/` の worktree に書けるかを確かめる。書けなければ作業場所を今の場所に残す | 同じ設計の「未確認のまま残ること」の 1 | 移す先が変わったので、確かめる対象を新しい作業場所にして受け入れ条件 17 に採る。「今の場所に残す」は採らず、書けなければ設計へ戻す |
| S3 | 作業メモの保存先の名前を `.ndf/notes/` にする | 同じ設計の、保存先ごとの決まりの表 | 名前は条件にせず、設計で決める（受け入れ条件 8） |
| S4 | メインディレクトリから読むキーは、`.ndf/worktree.json` の `guard`・`remote` と、`.ndf/release.json` のすべてのキーである | 同じ設計の、保存先ごとの決まりの表 | 一部を採る。`worktree.json` は、今のコードがファイル全体をメインディレクトリから読むので、全キーをメインディレクトリから読むキーとして宣言する（受け入れ条件 9）。`guard`・`remote` のほかのキーを今の worktree から読むようにする変更は、人の承認が要る権限の変更なので、この要求に含めず https://github.com/devbasex/ai-plugins/issues/4932 で扱う。`release.json` は、今のコードが作業場所から読んでいたので（2026-11-30 に確かめた）、読む位置を変えず、宣言も足さない |
| S5 | 作業ファイルが追跡されていたら、NDF が削除だけのコミットを 1 つ足す | 同じ設計の決定 3 | 手段は条件にせず、設計で決める。受け入れ条件 12 は追跡から外れていることだけを見る |
| S6 | 動いている途中のスプリントの記録を、入れ替えの後も続きから進められるようにする | 利用者の文には無い。上位の課題の本文に AI が足した記録の「設計で扱うこと」 | 受け入れ条件 4 |
| S7 | 移し替えは、移した先で読めることを確かめてから元を消す | 2026-11-29 に要求を書くときに、移し替えが途中で止まったときの扱いが無いことから足した | 受け入れ条件 5 |
| S8 | worktree のテスト環境の証跡（`.ndf-evidence/`）も、`info/exclude` への登録をやめる | 2026-11-29 に要求を書くときに見つけた（`plugins/ndf/src/ndf/domains/worktree/testenv.py:316`）。起票の時点の本文は `.cross_refactoring/` だけを挙げていた | 受け入れ条件 14 |
| S9 | 新しいバージョンへの入れ替えは、動いている NDF のセッションをすべて止めてから行う | 同じ設計の「影響と危険」 | 前提 3 |

## リクエスト（原文）

<details>
<summary>起票の時点の本文（2026-11-23）</summary>

> ## 目的
>
> 置き場を #3500 の決まり（中身の持ち主で 4 種）どおりに移し、追跡しないものを作る側で無視させる。
>
> ## 対象範囲
>
> - 作業メモを `.ndf/notes/` へ、錠を `.git/ndf/locks/` へ、cross 系の作業場所を `.git/ndf/work/` へ移す
> - `worktree.json`・`release.json` の `main_keys`（キー単位でメインディレクトリから読む設定の宣言）
> - 事例 1: `.cross_refactoring/` を担当の起動の前に作り直し、`info/exclude` に書くのをやめる（追跡されていたら削除だけのコミットを 1 つ足す）
> - `ndf worktree create` が根の `.gitignore` の登録を求めるのをやめる
> - 手順書（`worktree`・`cross-refactoring`・作業メモの置き場）を合わせる
> - **最初のタスク**: 相手役（codex・kiro・claude）が `.git/ndf/work/` の worktree に書けるかを確かめる（設計の「未確認のまま残ること」1）。書けなければ cross 系の作業場所は今の `.worktrees/.ndf/` に残す
>
> ## 前提
>
> 子の課題 1
>
> ## 由来
>
> #3500（NDF が作るファイル群の置き場と、一時的なディレクトリ・ファイルの ignore の仕方を決める）の設計（PR #4197、2026-11-23 に設計承認・マージ）の「子の課題の分け方と順番」の 2 番目。設計: https://github.com/devbasex/ai-plugins/blob/main/issues/issue-3500-design.md
>
> ## 受け入れ条件
>
> 設計の「テスト設計」の次の行を写す（どの振る舞いで縛るか・どう壊したら落ちるべきかは設計の表のとおり）。
>
> - [ ] 受け入れ条件 3（`ndf worktree create` が止まらない）
> - [ ] 受け入れ条件 5・6（事例 1。未追跡・追跡済みの両方）

</details>

（書き手: 起票者（AI。2026-11-23 に設計の承認の後で、設計の「子の課題の分け方と順番」から起票した）、日付: 2026-11-23。書き手が利用者でない文は、利用者の指示の原文として扱わない）

> そもそもなんで .git/ の下にファイル置くことになったんでしょうね(4562など)
> .ndf/ の.gitignoreされるディレクトリに移した方が良くない？

（書き手: 利用者、日付: 2026-11-27）

> `.git/ndf/` は廃止です。`.ndf/` の .gitignore するディレクトリにすべてを移動します

（書き手: 利用者、日付: 2026-11-27。2 つとも上位の課題 https://github.com/devbasex/ai-plugins/issues/3500 の本文から引いた。2026-11-23 の利用者の決定の原文も同じ本文の「リクエスト（原文）」にある）
