# #4879 の詳細設計（続き）: 直す担当 `ci-fix`・`fix` の入力と手順、前のバージョンの状態の移行、退避の参照の分け方

この文書は [issue-4879-design-detail.md](design-detail.md) の続きで、行数の上限のために分けた。語の意味・地図・依存の向きは、そちらの文書にある。`s/` は `plugins/ndf/src/ndf/`、`c/` は `plugins/ndf/contracts/` を表す。

`ci-fix` と `fix` は、NDF の既存の worker の種類である。worker は、プランのステップが作業を 1 つ渡して起動する AI の担当で、`ndf worker run` が起動する。`ci-fix` は CI で落ちたチェックを、`fix` は手元のテストの落ちを直して、作業場所でコミットする。どちらも、設計・実装・マージのプランがこれまでも使っている。

## 直す担当（`worker_fix.py`・`worker.py`・`kinds.json`）

満たす決定: 決定 19・21、受け入れ条件 31・32

これまで、2 つの種類が受け取る入力はブランチの名前（`branch`）と任意の `unit_file` だけだった。`ci-fix` の手順（`core/worker.py` の `KIND_RULES`）は、この変更で変えた定義を期待値に直書きしたテストを探して直すことだけを書いていた。`fix` には手順が無かった。そのため、PR の変更によらない落ち（開始時の PR の先頭で落ちていたテスト、ベースブランチから入った落ち）を渡されても、どこから落ちたかを調べる起点と手順を持たなかった。この節は、新しい種類を作らずに、その入力と手順を足す。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `fix_rules` | `s/core/worker_fix.py` | 新設 | `(kind: str, state_dir: Path) -> tuple[str, ...]` | `ci-fix`・`fix` の手順の文。`ci-fix` は今の期待値の直書きの手順に、下の「前からの落ちの手順」を続ける。`fix` は前からの落ちの手順だけ。ほかの種類は空 |
| `state_reads` | 同上 | 新設 | `(kind: str, state_dir: Path) -> list[Path]` | `kinds.json` の `reads` が挙げる保存先のファイルのうち、在って読めるもの。`refactor.json` は、`status` が `stopped` で停止の種類（`cause.kind`）が `pr_ci_failed`・`pr_local_failed` のときだけ返す |
| `weakened` | 同上 | 新設 | `(cwd: Path, before: str) -> Weakening` | `before..HEAD` の差分から、消したテストのファイルと、skip の印を足したテストのファイルを返す。名前の変更と移動は消したとみなさない（下の「`weakened` の判定」）。テストのファイルの形と印は `c/worker/test-weakening.json` から読む |
| `origin_missing` | 同上 | 新設 | `(report: Any) -> bool` | 済んだ（`status: ok`）結果に、形の合う `metrics.failure_origin` が無ければ真 |
| `system_prompt` | `s/core/worker.py` | 変更 | シグネチャは変えない | 規則文に `fix_rules` を足し、`state_reads` が返すファイルを「## 読む結果のファイル」の見出しで絶対パスの並びにして足す。`KIND_RULES` の `ci-fix` の行は `worker_fix` へ移す |
| `run`（`ndf worker run`） | 同上 | 変更 | 引数は変えない | `ci-fix`・`fix` では、起動の前に作業場所の HEAD を読む。済んだ結果を返す前に `weakened` を確かめ、当たれば `gate` に変える |
| `_missing_record` | 同上 | 変更 | シグネチャは変えない | `ci-fix` は今の `expectation_search` に加えて `origin_missing`、`fix` は `origin_missing` で再起動を決める（`RECORD_KINDS` に `fix` を足す） |

`Weakening` は、消したテストのファイルの並び `deleted` と、skip の印を足したファイルと印の組の並び `skipped` を持つ。どちらも空なら当たらない。

#### `weakened` の判定

`weakened` は、テストの名前の変更や、`exit(` を含む行の追加のような普通の直しを、弱めた直しと取り違えないように判定する。

- 消したファイル: `git diff -M --name-status --diff-filter=D <before>..HEAD` が返すファイルのうち、`test_paths` の形に合うものだけを数える。`-M` で名前の変更と移動を検出するので、それらは `R` になり、消したファイルに数えない
- 足した skip の印: `git diff -M -U0 <before>..HEAD` で足した行（`+` の行）を、`test_paths` の形に合うファイルについてだけ読む。`skip_markers` は正規表現で、足した行ごとに `re.search` で照合する。文字列の部分一致では判定しない。名前を変えただけのファイルは、`-M` により足した行が出ないので当たらない

`failure_origin` の形は `{preexisting: bool, checks: [str], introduced_by: [str], fixed_by: [str]}` である。`checks` は直した落ちの名前、`introduced_by` は落ちを持ち込んだコミット、`fixed_by` は足したコミットである。`preexisting` が偽（この PR の変更による落ち）なら `introduced_by` は空でよい。

### 前からの落ちの手順（`fix_rules` の文）

1. 保存先の結果のファイル（`ci.json`・`test.json`・`refactor.json`）から、落ちたチェックか suite と、`refactor.json` があれば `metrics.handoff` の開始時の先頭・マージの記録・自分のコミットの組を読む
2. 落ちたテストのファイルだけ（suite は落ちた suite のコマンドだけ）を、読み取り用の作業場所（`git worktree add --detach`）を開始時の先頭とマージした側のコミットへ切り替えて打つ。`handoff` が無ければ、PR のマージ先との分岐点で打つ。手元で打てない（suite が無い・打つ道具が無い）ときは、それらのコミットのチェックの結果を `gh` で読む。全体テストは打たない
3. どこかで落ちていれば前からの落ちとする。落ちたテストのファイルだけで `git bisect run` を回すか、テストのファイルと確かめるコードの `git log` を読み、落ちを持ち込んだコミットを特定する
4. 原因を直すコミットを、作業場所に足す。期待値を変えてよいのは、原因のコミットが意図して変えた仕様に合わせて、同じ強さの別の値へ書き直すときだけである
5. してはいけないこと: `handoff.own` に無いコミットを `git revert`・`git reset` で打ち消す。期待値を緩める（完全一致を部分一致にする・比べる値を減らす・許す幅を広げる）。テストを消す。skip・xfail で外す
6. 直せない（認証・外部のサービスの障害・人の判断が要る仕様の食い違い）なら、直さずに `status: gate` で、理由と持ち込んだコミットを返す
7. 結果ファイルの `metrics.failure_origin` に、調べた結果を書く

### 異常系の処理

| 関数 | 異常 | 原因 | 検出 | 処理 | 停止の種類 | 回復 |
| --- | --- | --- | --- | --- | --- | --- |
| `state_reads` | 結果のファイルが読めない・JSON でない | 前のステップの失敗・書きかけ | `OSError`・`JSONDecodeError` | そのファイルを並びから外す（起動は止めない） | — | 担当は PR の CI と作業場所から調べる |
| `run` | 起動の前の HEAD を読めない | 作業場所が Git のリポジトリでない | `git rev-parse` の失敗 | 起動しない | `precondition` | 作業場所を直して打ち直す |
| `weakened` | 差分を読めない | 担当が履歴を書き換えて `before` が消えた | `git diff` の失敗 | 済んだ結果を `gate` に変え、理由を `gaps` に載せる | — | 人が差分を確かめる |
| `weakened` | 設定のファイルが読めない | `test-weakening.json` の欠け・形の誤り | `ContractError` | 起動しない | `precondition` | NDF を入れ直す |
| `run` | 弱めた直し | テストを消した・skip の印を足した | `weakened` が当たる | 済んだ結果を `gate` に変え、`gaps` に `{kind: "weakened_test", name: <ファイル>, reason}` を足す | — | 人か conductor が直しを確かめる |

### 内部のデータと定数

| 名前 | 置き場 | 値 |
| --- | --- | --- |
| `reads` | `c/worker/kinds.json` の `ci-fix`・`fix` | `ci-fix` は `["ci.json", "refactor.json"]`、`fix` は `["test.json", "refactor.json"]`。保存先からの相対の名前。`summary` に、保存先の結果のファイルを読むことと、前からの落ちも直すことを足す |
| `test_paths` | `c/worker/test-weakening.json` | テストのファイルの形。`test_*.py`・`*_test.py`・`tests/` の下・`*_test.go`・`*.test.*`・`*.spec.*`・`*Test.java`・`*Test.kt`・`*Tests.swift`・`*_test.dart` |
| `skip_markers` | 同上 | 足した行に当たれば skip とみなす正規表現。呼び出しの名前の直前が英数字・`_`・`.` でないこと（行頭を含む）を求め、`sys.exit(`・`process.exit(`・`latest.skip(`・`result.Skip(` のように名前の一部が同じ行には当たらないようにする。`\bpytest\.mark\.(skip\|skipif\|xfail)\b`・`\bpytest\.skip\(`・`\bunittest\.(skip\|skipIf\|skipUnless)\b`・`(?<![\w.])(it\|describe\|test)\.skip\(`・`(?<![\w.])xit\(`・`(?<![\w.])t\.Skip\(`・`@Disabled\b`・`@Ignore\b`・`\bXCTSkip` |
| `FIX_KINDS` | `s/core/worker_fix.py` | `("ci-fix", "fix")` |
| `ORIGIN_RECORD` | 同上 | `"failure_origin"` |

テストのファイルの形と skip の印は、言語ごとの一般的な形だけを持ち、このリポジトリに固有の名前を持たない（要求仕様書の非機能の条件「システム環境」）。`tests/` の下は、テストのコードの置き場の慣習（Rust の結合テストなど）を拾うために残す。そのため、`tests/` の下のフィクスチャのデータや補助のファイルを消しても当たる。この取り違えと、機能を消したのに合わせてテストを消す直し・特定のプラットフォームだけで `pytest.skip(` を足す直しも `gate` になることは、決定 21 の代償に書いた。

### 単体テストの観点

テストは `plugins/ndf/tests/worker/test_worker_fix.py`（新設）・`test_rules.py`・`test_delegate.py` に置く。

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `fix_rules`・`system_prompt` | `ci-fix` の規則文に期待値の直書きの手順と前からの落ちの手順があり、`fix` には前からの落ちの手順だけがある。`impl` などほかの種類には無い | 保存先のパスに空白があっても 1 つのパスとして載る | — |
| `state_reads` | 在る `ci.json` と、停止 `pr_ci_failed` の `refactor.json` が並ぶ | 状態が `ok` か、停止の種類が別の `refactor.json` は並ばない。ファイルが無ければ空 | 壊れた JSON は外れ、起動は止まらない |
| `weakened` | 実際の Git のリポジトリで、テストのファイルを消すと `deleted`、`@pytest.mark.skip` を足すと `skipped` に載る | 期待値の値を書き換えただけ・テストでないファイルを消しただけなら当たらない。印を消した行は当たらない。テストのファイルの名前を変えただけ・別のディレクトリへ移しただけなら当たらない。`sys.exit(1)`・`process.exit(1)`・`latest.skip(`・`result.Skip(` を含む行を足しても当たらない | `before` が履歴に無ければ当たったとみなす |
| `run` | `ci-fix` が弱めた直しで `ok` を書くと、結果は `gate` で `gaps` にファイルがある | 弱めていなければ `ok` のまま | HEAD を読めなければ起動しない |
| `_missing_record`・`origin_missing` | `failure_origin` の無い `ok` の結果で 1 回再起動し、書けば終わる | `gate`・`stopped` の結果は再起動しない。`preexisting` が偽なら `introduced_by` が空でよい | 形の違う `failure_origin` は無いとみなす |

## 前のバージョンの状態の移行（`resume_decide.migrate_state`）

満たす決定: 決定 1、受け入れ条件 3・5。バージョンを上げた後も、同じ引数の打ち直しで止まった所から続けられるようにする。

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `legacy_identity` | `resume_decide.py` | 新設 | `(args: Sequence[str], *, branch: str, base: str, scope_given: bool) -> dict[str, Any]` | 前のバージョンの引数の並び `args` から、`rerun_identity` と同じ形の辞書を作る |
| `migrate_state` | `resume_decide.py` | 新設 | `(state: Mapping, *, base: str, scope_given: bool, head: Optional[str]) -> dict[str, Any]` | 前のバージョンの状態を今の形へ移す。今の形の状態は変えない。移し方は下の表のとおり |

`migrate_state` は、`_open` が状態を読んだ直後、引数を比べる前に呼ぶ。前のバージョンの状態は、引数を並び `args` で持ち、`start_head`・`running`・`segments` を持たない。移さずに比べると、同じ引数でも全部のキーが違うと判定され、バージョンを上げた後に続けられなくなるためである。状態か完了の記録に `args` があれば前のバージョンのものとし、次のように移して `args` を消す。

| 移した後のキー | 値 |
| --- | --- |
| `identity`（状態と `done`） | `legacy_identity` の値。今回 `--scope` を省いていれば `scope` を空にする。前のバージョンでは、起動の側が差分から作った範囲も `args` に入り、利用者の指定と区別できないためである |
| `start_head` | 手元の経路の `onto`。無ければ最初に始めた項目の `start`。それも無ければ作業場所の HEAD |
| `running` | 始めて終えていない項目があれば、`{phase: "migrated", start: その項目の start}`。`phase` は、静的解析の途中（`lint-check`）でないことだけを表す。無ければ書かない |
| `segments` | 作らない。前のバージョンはこの実行が作ったコミットを記録しておらず、人のコミットを自分のものと取り違えるおそれがあるためである。前のバージョンで適用した項目は、原因の項目を探して戻す対象に入らない |

単体テストの観点は次のとおりである。

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `legacy_identity`・`migrate_state` | 前のバージョンの記録と同じ引数は違い 0 件 | `--scope` を省いた打ち直し・手元の経路・項目の途中・項目を始める前。今の形の状態は変わらない | 違う引数はキー名が返る |

## 退避の参照の分け方（`target.save_unsent`）

`save_unsent` は、参照を `own/` と `other/` のどちらに置くかを次の順で決める。

1. 状態の `segments` の各組の `start..end` にあるコミットを集め、`segment_commits` とする
2. `segment_own_commits(segment_commits, merges, human)` を呼ぶ。`merges` は状態の `merges`、`human` は状態の `human_commits` である。人のコミットはこの中で除かれるので、戻り値には何も足さない
3. 戻り値を `ref_name` の `own` に渡す

打ち切られた担当のコミットと未コミットの変更は、記録の組に無いので `other/` に入り、期限では消えない。時刻で担当のものと推定しないのは、担当の停止の直後に人が作ったコミットと区別できず、人のコミットを期限で消すおそれがあるためである（MVV の Value 6「自動で片付けるのは NDF が自分で作ったものだけ」）。代償として、打ち切りのたびに参照が残ることがある。`release` が名前と理由を知らせ、消すかどうかは利用者が決める
