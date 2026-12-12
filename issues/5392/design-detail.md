# 承認の前の確認: 欠けで止まっても、読み手役の指摘で直した文書を残してやり直せるようにする詳細設計（#5392）

元の設計書は [issue-5392-design.md](design.md) である。新設する関数が 2 つ以上あり、`reading.pending_review`・`stages.reading_flags`・`gate._push_head` のシグネチャを変えるので、別ファイルにした。

この文書で中心になる語を、先に説明する。

- **読み手役**は、承認の前の確認で worker が起動し、設計の文書を読み手（エンジニア）の立場で読んで、通じない文を指摘する AI である
- **欠け**は、確認が worker の報告と記録を確かめたとき（`gate.verify_worker`）に見つかる不足である。読み手役の確かめの記録が足りないときや、直してよいファイルの外を変えたときに見つかる。欠けがあると、確認は `Incomplete` を上げて `incomplete` で止まる
- **範囲の外の変更**は、直してよいファイル（`plan.fixable`）の外のパスの変更である。worker の起動の前と後で比べて見つける（`gate._outside_fixable`）
- **再レビュー待ちの行**は、読み手役の記録のファイル（`reading-docs.jsonl`。作業場所の外の NDF の状態の保存先にある）に `reading.append_doc` で書く、種類 `review_pending` の 1 行である。直した文書のコミットを持ち、次の起動の `open_review_again` が読む。この文書で「行」とだけ書くときも、この行を指す

## モジュールマップ

```text
plugins/ndf/
├── contracts/
│   ├── schemas/internal/reading-docs.schema.json  … 再レビュー待ちの行に gate・pr
│   └── domains/ndf-files.json                      … 確認の記録・詳細のファイル・bundle の名前
└── src/ndf/
    ├── domains/
    │   ├── docrebuild/
    │   │   ├── gate.py                             … 流れ（欠けの後の保存・やり直しの手順）
    │   │   ├── held_fix.py*                        … 確認の記録・公開前の検査・コミット・bundle・取り込み
    │   │   └── commit_hooks.py*                    … プロジェクトのコミットのフックを、検査済みの tree の上で動かす
    │   ├── records/reading.py                      … 再レビュー待ちの行の選び方
    │   └── worktree/merged.py・cli.py              … 後片付けで届いた bundle と、作業場所の無い詳細のファイル・確認の記録を消す。承認を得た届いていない直しを --discard-held で消す
    └── progress/
        ├── stages.py                               … --reviewed に設計のレビューが読んだ head を渡す
        └── folding.py                              … reading_args が済んだステップの結果を渡す
```

依存の向き: `docrebuild/gate.py` → `docrebuild/held_fix.py` → `adapters/git`・`adapters/publish` の一方向である。`held_fix.py` は `gate.py` の型（`Run`・`Plan`）を import せず、git のインターフェース・リポジトリ名・値だけを引数にとる。この設計でも `worktree/merged.py` は `docrebuild` を import せず、新しく足すファイルの名前を表（`ndf-files`）から引くようにする。今の `_material_copies` も、書く側の `records.reading` を import せずに、表から名前を引いて承認資料のコピーを探している。`merged.py` は同じ形にして、子の表（`src/ndf/checks/children.json`。サブパッケージどうしの import の向きを決める表）の依存の向きを保つ。`progress/folding.py` → `progress/stages.py` は今のままである。

分け方の理由: 今の `gate.py` は 868 行あり、確認の流れ（PR の固定・読ませる・記録・提示）を持っている。この設計で足す処理の多くは、確認の流れと関係の無い git の操作である。たとえば一時のインデックスでのコミット、bundle の書き出しと取り込み、4 点の照合、一時の作業場所でのマージがある。これらを `held_fix.py` に分け、`gate.py` には決定 1 と決定 3 の手順の順序だけを置く。git の操作は一時のリポジトリで単体に確かめられ、手順の順序は偽の GitHub を使う既存のテストの形で確かめられる。

| パス | 種類 | 役割 1 文 | 依存する先 | クラスまたはモジュール | メソッドと最上位の関数 |
| --- | --- | --- | --- | --- | --- |
| `plugins/ndf/src/ndf/domains/docrebuild/held_fix.py` | 新設 | 欠けで止まる確認の直しを、作業場所の外に残し、取り込み直す | `adapters/git`・`contracts/worker_paths`・`domains/docrebuild/identifiers`・`progress/gate/records` | モジュール `held_fix`・`CheckRecord`・`Hold`・`Outside` | `write_check_record`・`read_check_record`・`records_for`・`public_check`・`commit_blobs`・`write_bundle`・`replace_bundle`・`fetch_bundle`・`BundleFetch`・`advance`・`fix_index`・`own_fix`・`merge_detached`・`write_outside`・`outside_ref`・`drop_files`（新設。`drop_files` は Task 7 で足す） |
| `plugins/ndf/src/ndf/domains/docrebuild/identifiers.py` | 新設 | 文書の行から識別子を抜き出し、既知の本文に無いものを見分ける | `adapters/publish`・`identity` | モジュール `identifiers` | `new_identifiers` |
| `plugins/ndf/src/ndf/domains/docrebuild/gate.py` | 変更 | 承認の前の確認の流れ | `held_fix`・`records/reading` | モジュール `gate` | `hold_fixes`・`_resume_fix`・`_send_row`・`_align_local`（新設）、`drive_gate`・`open_review_again`・`same_tree`・`_outside_fixable`・`push_fixed`・`_push_head`（変更） |
| `plugins/ndf/src/ndf/domains/records/reading.py` | 変更 | 読み手役の記録の読み書き | 無し | モジュール `reading` | `pending_review`（変更） |
| `plugins/ndf/contracts/schemas/internal/reading-docs.schema.json` | 変更 | 読み手役の記録の行の形 | 無し | スキーマ | `review_pending` の行に `gate`・`pr` を書く。必須にはしない。この 2 つを書く前の NDF が残した行を、更新した後も読めるようにするためである（変更） |
| `plugins/ndf/contracts/domains/ndf-files.json` | 変更 | NDF が書くファイルの表 | 無し | 表 | 確認の記録・詳細のファイル・bundle・インデックスのロックの所有の記録の行（新設） |
| `plugins/ndf/src/ndf/progress/stages.py` | 変更 | 工程の定義と読み手役の引数 | 無し | モジュール `stages` | `reading_flags`（変更） |
| `plugins/ndf/src/ndf/progress/folding.py` | 変更 | 工程の記録の畳み込み | `stages` | モジュール `folding` | `reading_args`（変更） |
| `plugins/ndf/src/ndf/domains/worktree/merged.py` | 変更 | マージの後の片付け | `facts`（表） | モジュール `merged` | `_held_bundles`・`_drop_delivered`・`_drop_stale_records`・`discard_held`（新設）、`after_merge`（変更） |
| `plugins/ndf/src/ndf/domains/worktree/cli.py` | 変更 | `ndf worktree merged` の引数 | `merged` | 無し | `--discard-held`（新設の引数） |
| `plugins/ndf/skills/merged/SKILL.md` | 変更 | 後片付けの結果を受けた conductor の手順 | 無し | 無し | 届いていない直しを捨ててよいかを問う手順 |

## 確認の記録と詳細のファイル

満たす決定: 決定 1（手順 1）・決定 2・決定 4

分け方の理由: 確認の記録・詳細のファイル・bundle の 3 種は、NDF の状態の保存先の下の同じ場所（`reading-held/`）に置く。どの名前も、確認の id（今の `drive.new_check_id` が確認を起動するたびに発行する値）で決まる。名前の組み立てと読み書きを `held_fix.py` に集め、後片付け（`merged.py`）は表の名前の形から同じファイルを探す。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `CheckRecord` | `held_fix.py` | 新設（型） | `dataclass(check: str, gate: str, pr: int, head: str, worktree: str, fixable: tuple[str, ...], candidates: tuple[str, ...], index: tuple[str, ...] = (), hold: Optional[Hold] = None, withdrawn: bool = False, originals: tuple[str, ...] = (), fixed: tuple[str, ...] = ())` | 決定 1 の手順 1 の記録。`worktree` は確認を起動した作業場所の絶対パスで、後片付けが作業場所の有無を見るのに使う。`index` は手順 1 の時点の候補のパスのインデックスの行（`git ls-files -s -- <候補>` の出力の行）。`withdrawn` は設計書の決定 3 の手順 3b の取り下げの印で、worker が途中で止まった回の記録にも付ける。`originals` は、worker の前の候補の状態（Git の変換を当てない中身の id と実行ビット）で、次の確認が変更の有無を見るのに使う。`fixed` は、変換で中身が変わる文書をコミットするときの、作業ファイルの状態とコミットしたインデックスの行で、同じ用途に使う。worker を起動する前に書く記録では、`candidates` は直しうる文書のすべてで、`withdrawn` は真である |
| `Hold` | `held_fix.py` | 新設（型） | `NamedTuple(kind: str, paths: tuple[str, ...])` | 公開前の検査で保留にした検査の種類（`masked`・`new_identifier`）と文書の相対パス |
| `HeldScope` | `held_fix.py` | 新設（型） | `NamedTuple(repo: str, gate: str, pr: int)` | ファイルを置くディレクトリを決める組。リポジトリ（`owner/name`）・ゲート・PR の番号 |
| `write_check_record` | `held_fix.py` | 新設 | `write_check_record(repo: str, rec: CheckRecord) -> None` | `record.json` を所有者だけが読める形で書く（書き直しは置き換え） |
| `read_check_record` | `held_fix.py` | 新設 | `read_check_record(scope: HeldScope, check: str) -> Optional[CheckRecord]` | 確認の id の記録を読む。無ければ None |
| `records_for` | `held_fix.py` | 新設 | `records_for(scope: HeldScope) -> list[CheckRecord]` | PR とゲートが同じ記録を、書いた順に返す。ほかの PR・ゲートのファイルは開かない。作業場所の違う記録も返す。作業場所を別のパスに作り直した後も、bundle から直しを取り込むためである |
| `broken_records` | `held_fix.py` | 新設 | `broken_records(scope: HeldScope) -> list[str]` | PR とゲートが同じ記録のうち、形が違って使わないものの確認の id を返す。呼び出し側が結果の `warnings` に載せる |
| `Outside` | `held_fix.py` | 新設（型） | `NamedTuple(check: str, gate: str, pr: int, worktree: str, paths: tuple[str, ...])` | 詳細のファイルの中身。書いた確認の id・ゲート・PR の番号・作業場所の絶対パスと、範囲の外の変更のパスを持つ |
| `outside_name` | `held_fix.py` | 新設 | `outside_name(scope: HeldScope, check: str) -> str` | 詳細のファイルの、NDF の状態の保存先からの相対名を返す |
| `write_outside` | `held_fix.py` | 新設 | `write_outside(repo: str, found: Outside) -> str` | `found` を `outside-paths.json` に所有者だけが読める形で書き、NDF の状態の保存先からの相対名を返す |
| `outside_ref` | `held_fix.py` | 新設 | `outside_ref(scope: HeldScope, worktree: str) -> Optional[Outside]` | 同じ PR・ゲート・作業場所の詳細のファイルのうち、最後に書いたものの中身を返す。無ければ None。作業場所も照合するのは、同じ PR を別の clone で確認した回の詳細を案内しないためである。確認の id は確認の記録からではなく詳細のファイルから読むので、確認の記録を書けずに止まった回でも参照を返せる |
| `drop_files` | `held_fix.py` | 新設 | `drop_files(scope: HeldScope, check: str, *, record: bool, outside: bool) -> None` | 確認の id が `check` の記録と詳細のファイルのうち、指定した種類を消す（無ければ何もしない）。確認の id のディレクトリが空になれば、それも消す。Task 7 で足す |
| `_outside_fixable` | `gate.py` | 変更 | 変えない | 範囲の外の変更があれば、パスを `write_outside` に書き、`gaps` には種類 `outside`・件数・確認の id・相対名の 1 件だけを載せる |
| `same_tree` | `gate.py` | 変更 | 変えない | 変更の有無は `uncommitted_paths`（「欠けで止まる前の直しの保存」）で調べる。変更が残って止まるとき、`outside_ref` が返すパスのうち今も変更が残っているものの件数と、確認の id・相対名を停止の理由に載せる |

3 種のファイルは、NDF の状態の保存先の下に、リポジトリ・ゲートと PR・確認の id の順に分けて置く。NDF の状態の保存先は、環境変数 `NDF_MVV_STATE_DIR` があればその場所、無ければ利用者の状態のディレクトリ（既定では `~/.local/state/ndf`）である。読み手役の記録（`reading-docs.jsonl`）と承認資料のコピー（`reading-materials/`）も、ここにある。

```text
<NDF の状態の保存先>/
└── reading-held/
    └── <owner>__<name>/
        └── <ゲート>-<PR の番号>/
            └── <確認の id>/
                ├── record.json         … 確認の記録
                ├── outside-paths.json  … 詳細のファイル
                └── fixes.bundle        … 直しのコミットの bundle
```

ゲートと PR で分けるのは、確認のたびに、ほかの PR に残った記録まで読まないためである。確認の id でも分かれるので、ある確認の処理が別の確認のファイルを置き換えることも、消すことも無い。すべての確認が 1 つのファイルを共有する案は採らなかった。複数の確認が同じファイルを書き換えるので、ロックが必要になるためである。

#### 置き場所を確認の `--state-dir` にしない理由

確認の `--state-dir` には、利用者もファイルを置ける。CLI を直接使う利用者は、worktree の中や共有のディレクトリも指定できる。そこに置くと、次の 3 つの問題が起きる。

| 問題 | `--state-dir` に置いた場合 | NDF の状態の保存先に置く場合（選んだ案） |
| --- | --- | --- |
| 利用者のファイルを置き換える・消す | 名前・中身・inode のどれで見分けても、確かめてから消すまでの間の差し替えを防げない | NDF だけが書く場所なので、利用者のファイルは無い。承認資料のコピーと同じ扱いである |
| 後片付けが見つけられない | 直接指定した場所は、どこかに記録しない限り分からない | 場所が 1 つに決まっているので、途中でやめた確認のファイルも見つかる |
| 範囲の外のパスがコミットされる | worktree の中を指定すると `git add -A` の対象になる。工程が渡す既定の `--state-dir` も worktree の中（`.ndf/var`）なので、worktree の中を一律に断ることもできない | 既定の場所は worktree の外なので、worktree の中を指す設定を一律に断れる（次の「保存先の確かめ」） |

#### 保存先の確かめ

3 種のファイルは、非公開のパスと、確認が見つけた結果を持つ。漏れることと、偽物を読むことを防ぐため、次の 2 つを確かめる。外れたら、書かず、読まずに `OSError` を上げる。例外の文には絶対パスを載せない。

| 確かめること | いつ | 確かめ方 | 防ぐこと |
| --- | --- | --- | --- |
| 保存先が Git の worktree の外にある | 書く前 | 実際に開いた書き込み先のディレクトリから根までの、どのディレクトリにも `.git` が無いことを見る。祖先はパスで探さず、開いた記述子から `..` でたどる（`worker_paths.found_above`）。確かめている間にディレクトリを移されても、実際の書き込み先の祖先を調べるためである。保存先から確認の id のディレクトリまで 1 つ開くごとに、その下へ何かを作る前に確かめる。保存先の下に別の worktree がある場合も断り、確かめた後にパスを解き直さない。git は起動しない。確認の対象と別のリポジトリの worktree でも断る | `NDF_MVV_STATE_DIR` で worktree の中を指定した利用者が、`git add -A` で範囲の外のパスを公開する |
| ほかの利用者が差し替えられない | 書く前と読む前 | MVV のスナップショットと同じ `worker_paths.check_unshared` を、開いたディレクトリに対して使う。読むときは、リンクと、ほかの利用者が書けるファイルも断る（`read_bytes` の `trusted`） | 共有の保存先に別の利用者が置いた偽の詳細を、確認の結果として案内する |

worktree の中かを確認の入口では見ない。書くものが無い回まで止めないためである。

#### 書き方と消し方

- 書くとき: 3 種とも、同じ名前のファイルがあれば置き換えてよい。`write_check_record` は保留のマーカーや取り下げの印を足すときに記録を置き換え、`replace_bundle` は分岐を解消するマージを作ったときに bundle を置き換える。どちらも、一時ファイルに書き終えてから置き換えるので、途中で止まっても前の中身が残る
- 消すとき: 確認の id の 3 種の名前だけを消す。`--state-dir` の中のファイルには触れない。どの時点で消すかは、設計書の決定 4 の表のとおりである
- 利用者が 3 種のファイルをほかの場所へコピーしても、NDF はそのコピーを読まず、消さない

確認の記録と詳細のファイルを消す処理（`drop_files`）は、消す時点を決める「再レビューの解消と消す時点」の実装（実装計画の Task 7）で、呼び出し側と一緒に足す。それまでは、どちらも消さない。`drop_files` は bundle を消さない。bundle を消すのは、マージ先に届いたと確かめた `_drop_delivered` と、利用者が捨ててよいと答えた `discard_held` だけである。

- `write_check_record`・`write_outside`
  - 副作用: 保存先へのファイルの書き込み（一時ファイルへ書いてから置き換える。置き先がシンボリックリンクでも、リンクの先へは書かない）

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `write_check_record`・`write_outside` | 書けない | 保存先の権限・空き容量・保存先が worktree の中にある・ほかの利用者が差し替えられる | `OSError` | 呼び手へ上げる。`_outside_fixable` は、残った変更の件数を添えた `Precondition` にする。ほかの呼び手では、`drive_gate` の今の捕捉が `precondition` にする | `precondition`。worker を起動する前の書き込みが失敗したときは、worker を起動しない。範囲の外の変更を保存できなかったときは、停止の理由に、変更が作業場所に残っていること・件数・保存できなかった原因・片付けてから打ち直すことを載せる。リリースのゲートでは、片付けずに打ち直すと確認が止まらずに進むことも載せる。パスは載せない | 扱いは、確認の記録がすでにあるかで分かれる。すぐ下の「確認の記録と詳細のファイルを書けなかったときのやり直し」のとおりにする |
| `read_check_record`・`records_for`・`outside_ref` | 安全に読めない | ほかの利用者が差し替えられる・リンクになっている | `worker_paths.EntryUnsafe` | 中身を使わず、`OSError` で呼び手へ上げる | `precondition` | 保存先の権限を直してから `retry` |
| `read_check_record`・`records_for` | 形が違う | 手で書き換えた・古い形 | JSON と欄の確かめ | その記録を無いものとして扱い、結果の `warnings` に確認の id を載せる | `warnings` | その記録は使わずに進む。形の違う記録から、再レビュー待ちの行を補うことはしない（形の正しい記録からは、`_resume_fix` が今までどおり補う） |

#### 確認の記録と詳細のファイルを書けなかったときのやり直し

この設計では、直してよい設計の文書があれば、worker を起動する前に確認の記録を書く（`reserve_record`）。書けなければ worker を起動せずに `precondition` で止める。worker の後に初めて書くと、書けなかったときに、検査していない直しが作業場所に残るのに、次の確認がその文書を `git status` の対象から外すための手掛かりが無いためである。

詳細のファイルを書くのは worker が終えた後である。書けずに止まったときには、worker の実行中の変更が作業場所に残っている。保存先の原因を除くだけでなく、残った変更も片付けてから `retry` を打つ。片付けずに打ったときの動作は、ゲートで違う。

残った変更には、公開前の検査を通っていない値が含まれうる。`git status`・`git diff`・`git add` は、変更のあるファイルの中身を clean フィルタへ渡すことがあり、Git LFS では中身が別のストアへ写る。そのため利用者には、変更のあるファイルの名前を、中身を読まない `git diff-files --name-only`（追跡しているファイル）と `git ls-files --others --exclude-standard`（追跡していないファイル）で調べるよう案内する。変更したファイルの名前が出てもフィルタが動かないことは、2026-12-12 に一時のリポジトリで確かめた。

| ゲート | 変更を片付けずに `retry` を打ったときの動作 |
| --- | --- |
| 設計（`--gate design`） | `same_tree` が「変更が残っている」で止まる。詳細のファイルを書けていなければ、その停止の理由に詳細の参照は載らない |
| リリース（`--gate release`） | `same_tree` は作業場所を検査しないので、確認は止まらずに進む。残った変更は、今回の確認より前からある変更として扱われ、欠けに数えない。再実行では見つからないので、書けずに止まったときの停止の理由で、このことを利用者に伝える |

| 書けなかったもの | 止まった後の状態 | やり直し方 |
| --- | --- | --- |
| worker を起動する前の確認の記録 | worker は起動していないので、作業場所は変わっていない | 原因を除いてから `retry` を打つ |
| 詳細のファイル | 変更が作業場所に残る。範囲の外の変更を、NDF は引き継がない。片付けずに `retry` を打ったときの動作は、上の表のとおりである | 原因を除く（保存先が worktree の中なら、`NDF_MVV_STATE_DIR` で外を指定する）。利用者が上の 2 つのコマンドで残った変更のファイルの名前を調べ、エディターなどで中身を読み、残すか捨てるかを決めて作業場所を片付ける。その後に `retry` を打つと、読み手役から確認をやり直す |
| すでにある確認の記録の書き直し（保留のマーカー・取り下げの印） | 前の中身の記録が残る | 原因を除いてから `retry` を打つ。残った記録から、決定 3 の手順で続ける |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `write_check_record`・`write_outside` | `contracts/worker_paths.py` の `open_or_create`・`check_unshared`・`write_file`・`read_bytes`、`records/mvv.py` の `_snapshot_dir`、`progress/gate/records.py` の `mvv_state_dir`、`records/reading.py` の `materials_path` | `grep -n "def _snapshot_dir" domains/records/mvv.py`・`grep -n "def mvv_state_dir" progress/gate/records.py`・`grep -n "def materials_path" domains/records/reading.py` | 保存先は `mvv_state_dir` で引く。保存先の確かめと読み書きは、`_snapshot_dir` と同じ `worker_paths` の部品を使う。ディレクトリ名の形は `materials_path` と同じにする |
| `records_for`・`outside_ref`・`drop_files` | 無し（確認の id ごとのファイルを PR で引く処理は無い） | `grep -rn "reading-hold" plugins/ndf`（実装の前は 0 件） | 新設する |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `write_check_record`・`read_check_record` | 書いた記録を読み戻せる | 保留のマーカーのある記録と無い記録 | 形の違うファイルは None と `warnings`。確認の `--state-dir` にある記録と詳細のコピーは、読まず、変えない。保存先か、その下の書き込み先が worktree の中にあるか、ほかの利用者が差し替えられる場所なら、書かない |
| `records_for`・`broken_records` | PR とゲートで絞れる | PR の番号かゲートの違う記録は、壊れていても返さない | 保存先かファイルをほかの利用者が書けるか、リンクなら、中身を使わずに止まる |
| `_outside_fixable` | `gaps` が 1 件で、件数・確認の id・相対名を持ち、パスを持たない | 範囲の外の変更が無ければ `gaps` も詳細のファイルも無い | 詳細のファイルを書けないと、変更が残っていることと件数を停止の理由に載せ、パスを載せない |
| `same_tree` | 範囲の外の変更で止まると、停止の理由に確認の id と相対名が載る。確認の記録が無くても載る | 詳細のファイルが無ければ今の文のまま | — |

## 欠けで止まる前の直しの保存

満たす決定: 決定 1、受け入れ条件 1・2・3

分け方の理由: 決定 1 の手順 1〜6 の順序は `gate.hold_fixes` だけが持ち、各手順の git の操作は `held_fix.py` の関数が 1 つずつ持つ。手順 3〜4 の順序（作業場所の外へ残してから作業場所を進める）が中断に強いことの要であり、順序を 1 か所で読めるようにするためである。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `hold_fixes` | `gate.py` | 新設 | `hold_fixes(run: Run, plan: Plan, exc: Incomplete) -> dict[str, Any]` | 決定 1 の手順 1〜6 を順に行い、`incomplete` の結果を返す |
| `drive_gate` | `gate.py` | 変更 | 変えない | `Incomplete` を捕まえたとき、`run.args.gate` が `design` で `plan` があれば `hold_fixes` の結果を返す。ほかは今のまま |
| `public_check` | `held_fix.py` | 新設 | `public_check(places: Places, scratch: Path, raw: Mapping[str, bytes], before: Mapping[str, Optional[bytes]], known: Sequence[str], guard: Callable[[Sequence[str]], list[str]]) -> tuple[dict[str, str], Optional[Hold]]` | `read_docs` がリンクをたどらずに読んだ候補の中身（`raw`）を 2 つの検査に通し、通常の `git add` と同じ変換で一時のオブジェクトストアに blob を作る。変換で中身が変わった候補は blob も検査する。通ったときだけ、同じ blob を共有のストアへ書いてパスごとの blob を返す。保留なら共有のストアへ書かずに保留を返す |
| `new_identifiers` | `identifiers.py` | 新設 | `new_identifiers(added: Sequence[str], known: Sequence[str]) -> list[str]` | 足した行の識別子（URL・ホスト名・IP アドレス・メールアドレス・絶対パス・`owner/name`）のうち、`known` の本文に無いものを返す。`known` からも同じ形で抜き出し、種類と値の全体で比べる |
| `commit_blobs` | `held_fix.py` | 新設 | `commit_blobs(places: Places, scratch: Path, rec: CheckRecord, blobs: Mapping[str, str], message: str, known: Sequence[str], guard: Callable[[Sequence[str]], list[str]]) -> str` | 一時のインデックスに `rec.head` の tree を読み、候補のパスだけを blob に差し替え、プロジェクトのコミットのフックを通してからコミットを作る。フックが書き換えたメッセージは、`public_check` と同じ 2 つの検査に通してから使う |
| `run_commit_hooks` | `commit_hooks.py` | 新設 | `run_commit_hooks(g: git.Git, git_dir: Path, hooks: Path, scratch: Path, tree: str, message: str) -> str` | `pre-commit` と `commit-msg` のフックを、`tree` を取り出した一時のディレクトリで動かし、`commit-msg` の後のメッセージを返す |
| `write_bundle` | `held_fix.py` | 新設 | `write_bundle(places: Places, scratch: Path, scope: HeldScope, check: str, commit: str, base_tip: str) -> None` | 作業場所のオブジェクトを共有する一時の bare リポジトリ（`scratch` の下）の HEAD を `commit` にし、`git bundle create` に `HEAD --not <base_tip>` を渡して bundle を書く |
| `advance` | `held_fix.py` | 新設 | `advance(places: Places, scratch: Path, commit: str, rec: CheckRecord, blobs: Mapping[str, str], repo: str) -> None` | インデックスのロック（`index_locked`）を取り、その下で、候補のパスのインデックスが記録の `index`（以下 `old_index`）と同じかの照合、`git update-ref HEAD <commit> <記録の head>`（以下 `<old_head>`）、候補のパスのインデックスの更新を順に行う |
| `index_locked` | `held_fix.py` | 新設（コンテキストマネージャ） | `index_locked(index: Path, scratch: Path, scope: HeldScope, check: str) -> ContextManager[Path]` | 作業場所のインデックスのロックファイル（`<git-dir>/index.lock`）を排他で作り、インデックスの写しのパスを渡す。正常に抜けたら写しをロックファイルへ書いてインデックスへ置き換え、例外で抜けたらロックファイルを消す |
| `push_fixed` | `gate.py` | 変更 | `push_fixed(run: Run, plan: Plan, rec: CheckRecord, blobs: Mapping[str, str]) -> str` | 公開前の検査を通った blob（`blobs`）を `commit_fixes` でコミットにし、再レビュー待ちの行に `gate`・`pr` を足して送る（成功の経路の行も、新しい `pending_review` で選ばれるようにする） |
| `commit_fixes` | `gate_hold.py` | 新設 | `commit_fixes(run: Run, seen: DocState, rec: CheckRecord, blobs: Mapping[str, str]) -> str` | 欠けの無い回のコミットを、`hold_fixes` と同じ `commit_blobs` と `advance` で作る。作業ファイルは読み直さない |
| `reserve_record` | `gate_hold.py` | 新設 | `reserve_record(run: Run, seen: DocState, rec: CheckRecord) -> None` | worker を起動する前に、直しうる文書のすべてを候補にした確認の記録を書く。書けなければ worker を起動しない |
| `keep_record` | `gate_hold.py` | 新設 | `keep_record(run: Run, seen: DocState, rec: CheckRecord, finished: bool) -> None` | worker が終えた後、公開前の検査より前に、確認の記録の候補を、直した文書だけにする。欠けの無い回にも行う。直した文書が無ければ記録を消す |
| `uncommitted_paths` | `gate_hold.py` | 新設 | `uncommitted_paths(run: Run, head: str) -> list[str]` | `same_tree` が使う、作業場所の変更の一覧。前の確認が直した文書は、Git に読ませずに記録の `originals` などと比べる |
| `find_places` | `held_fix.py` | 新設 | `find_places(g: git.Git) -> Places` | 作業場所の git と根、オブジェクトストア・インデックス・フックなどの場所を、Git の起動 1 回で引く |
| `read_docs` | `held_fix.py` | 新設 | `read_docs(root: Path, paths: Iterable[str], expected: Optional[tuple[int, int]] = None) -> DocsRead` | 作業場所の文書の、変換前の中身と実行ビットを、worker の前と後に 1 回ずつ読む |
| `staged_docs` | `held_fix.py` | 新設 | `staged_docs(g: git.Git, head: str, paths: Iterable[str]) -> frozenset[str]` | インデックスが PR の head と違う文書を、作業ファイルを開かずに返す |
| `_push_head` | `gate.py` | 変更 | `_push_head(run: Run, commit: str = "HEAD") -> None` | `commit` を、宛先のブランチすべてへ送る。宛先の一覧は、別の課題 #4912（設計 PR を `design/<スプリントブランチ名>` から出す変更）の実装で新設する `_push_refs` が返す（PR の head のブランチと、#4912 の決定 7 の条件に当たればスプリントブランチ）。#4912 のその単位は、この課題の単位「欠けの前に直しを残す」より先に必要である（[issue-5392-plan.md](plan.md) の「先に要る単位」） |

`hold_fixes` の手順は、決定 1 の 1〜6 と同じ順である。各手順でどの関数を呼ぶかと、そろう値は次のとおりである。

| 手順 | 呼ぶもの | 終わったときにそろう値 |
| --- | --- | --- |
| 1 | `write_check_record`（候補は、`plan.docs` のうち `plan.fixable` にもあり、確認の前と中身が違うもの。`complete_check` の `fixed_docs` と同じ条件。`index` には、PR の今の head の tree から組んだ候補のパスの行を、`git ls-files -s` の形で入れる。worker の起動前に、インデックスが head と同じことを `same_tree` が確かめている。worker の終了後に読むと、worker の実行中に利用者がステージした中身を基準にしてしまう） | 記録 |
| 2 | `public_check`（`known` は PR の今の head の文書と要求仕様書の本文。`guard` は `run.publish_all`。`scratch` は手順 3 と同じ、確認の `--state-dir` の下の一時ディレクトリ） | 保留なら記録に `Hold` を書き足して手順 3 以降を飛ばす。共有のオブジェクトストアには何も書かない |
| 3 | `commit_blobs`（`scratch` は確認の `--state-dir` の下の一時ディレクトリ。メッセージは `push_fixed` と同じ題に `NDF-Reading-Check: <確認の id>` の行） | コミット |
| 4 | `write_bundle`（`base_tip` は PR のマージ先のリモートの先頭。追跡参照が手元に無ければ取得する）→ `advance`（`old_index` は記録の `index`） | bundle と、進んだ HEAD |
| 5 | `reading.append_doc` で再レビュー待ちの行（`gate`・`pr` つき） | 行 |
| 6 | `_push_head(run, commit)`。届いても bundle は消さない（設計書の決定 4） | push の結果 |

bundle を一時の bare リポジトリで作るのは、`git bundle create` が git ref を 1 つ以上求め、SHA だけを渡すと断るためである。2026-12-07 に一時のリポジトリで確かめた。`git bundle create <ファイル> <SHA> --not <マージ先>` は `Refusing to create empty bundle.` で失敗した。一方、オブジェクトを `objects/info/alternates` で共有する一時の bare リポジトリの HEAD を SHA にして `HEAD --not <マージ先>` を渡すと、作成できた。作業場所の git ref は増えず、マージ先だけを持つ新しい clone で `git bundle verify` と `git fetch <ファイル> HEAD` が通った。作業場所の `refs/` の下に一時の git ref を作る方法も通るが、設計書の決定 3 が `.git` の下に NDF の保存先を増やす案を退けているので採らない。

候補が空なら手順 1 の記録だけを書き、コミットも行も作らない（設計書の「作業場所の変更ごとの扱い」の表の 3 行目と 4 行目）。記録だけを書くのは、範囲の外の変更の詳細の参照（決定 2）を `retry` の後に引くためである。

- `public_check`
  - 検査の前に、候補の中身を Git に読ませない。`git hash-object <候補>` も、候補を含む `git status` も clean フィルタを動かすことがあり、Git LFS では中身が別のストアへ写るためである。worker の報告との突き合わせと変更の検出は、`read_docs` が読んだ変換前の中身で行う。worker にも、`git hash-object --no-filters` でハッシュを求めさせる。検査の結果は 1 回の確認で 1 度だけ求め、突き合わせとコミットで使い回す
  - この設計では、欠けの無い回（成功の経路）も、直した文書を同じ検査に通してからコミットする。worker の報告のハッシュが文書と合うことは、文書に秘密が無いことを示さないためである。保留になれば欠けとして `hold_fixes` へ進み、直しを作業場所にだけ残して `incomplete` で止まる。読ませた記録に書く blob とコミットする blob には、どちらも検査を通った blob を使う
  - `read_docs` には、作業場所のパスをリンクを解かずに渡す。先に解くと、共有のディレクトリでほかの利用者が差し替えたリンクもたどってしまい、拒めないためである。worker の後に開いたディレクトリが worker の前と違えば（`st_dev` と `st_ino` で見る）、`precondition` で止める
  - やり直しの `same_tree` でも、前の確認が直した文書を `git status` に含めない。保留にした中身や、worker が途中で止まって検査していない中身が作業場所に残っていると、`git status` が clean フィルタを動かし、Git LFS のストアへ写すためである。代わりに `uncommitted_paths` が、確認の記録の `originals` と今の状態を比べる。同じ作業場所の記録の候補になった文書は、HEAD が進んだ後も `git status` に戻さない。保留した中身を作業ファイルに残したまま、利用者が同じ文書のステージ済みの版をコミットすることがあるためである。比べる元は HEAD の行で決める

    | HEAD の行 | 変更が無いとみなす条件 |
    | --- | --- |
    | 記録の `index` と同じ | 作業ファイルの状態が、記録の `originals` と同じ |
    | 記録の `fixed` の行と同じ（変換で中身が変わる文書を NDF がコミットした） | 作業ファイルの状態が、その `fixed` の状態と同じ |
    | どちらとも違う（変換の無い文書を NDF がコミットしたか、利用者がコミットした） | 作業ファイルの中身が、HEAD の blob か、`git cat-file --filters HEAD:<文書>` の出力と同じで、実行ビットも変わっていない。この Git のコマンドが読むのはコミット済みの中身だけである |

    どの条件にも当たらないか、中身を読めなければ、変更が残っているとみなして止める。利用者は、作業ファイルを HEAD の中身に戻せば先へ進める
  - worker が途中で止まった回の記録には、取り下げの印（`withdrawn`）を付ける。書きかけの直しを、次の確認が続きとしてコミットしないためである。やり直しの処理（`_resume_fix`）は、印のある記録を、行の補完にも公開前の検査からのやり直しにも使わない
  - 文書を `git status` の対象から外すので、中身の比較では見えない変化を別に調べる。実行ビットの変化は `read_docs` で、ステージされた変化は `git diff --staged` で見つける。worker が直してよいのは作業ファイルの中身だけなので、どちらの変化も、直してよい文書であっても範囲の外の変更に数える
  - 検査の前に共有のオブジェクトストアへ書かない。リンクされた作業場所（`git worktree`）は、オブジェクトストアを元のリポジトリと共有する。検査で保留にした中身を先に `git hash-object -w` で書くと、利用者が文書から値を消した後も、保留した認証情報などが作業場所の外の共有のストアに残り、そのストアを読める人が取得できるためである
  - この設計では、作業ファイルの中身と、通常の `git add` と同じ変換（clean フィルタ・`core.autocrlf`・属性 `text`・`eol`）を当てた後の blob の中身を検査する。変換の前も検査するのは、clean フィルタには Git LFS のように中身を別のストアへ写してポインタを返すものがあり、一時のオブジェクトストアではその写しを隔離できず、ポインタの検査では中身の値を見つけられないためである。変換の後も検査するのは、コミットするのが変換の後の中身だからである。フィルタが文書から消す値も変換の前の検査で保留になるが、フィルタの写し先は NDF から見えないので、安全な側に倒す。手順は次のとおりである
    1. 候補のファイルを、作業場所の根から 1 要素ずつリンクをたどらずに開き、通常のファイルだけを 1 回読む。リンクなら `precondition` で止める。候補か親のディレクトリが確認の途中でリンクに差し替わっても、作業場所の外のファイルを公開しないためである
    2. 読んだバイト列（改行は LF にそろえる）を 2 つの検査に通す。保留なら、フィルタを起動せず、どのストアにも書かずに保留を返す
    3. 変換で中身が変わりうる候補だけに、通常の `git add` と同じ変換を当てる。手順 1 のバイト列を標準入力で渡し、候補ごとに `git hash-object -w --stdin --path=<候補>` を実行する。候補は次のように分ける

       | 候補 | 扱い |
       | --- | --- |
       | CRLF がある。または、CRLF が無い候補が 1 件だけである | 変換する。1 件だけなら、属性を調べても Git の起動は減らないため、調べない |
       | CRLF が無い候補が 2 件以上ある | 先に `git check-attr --stdin -a` を 1 回実行して属性を読む。属性 `filter`・`ident`・`working-tree-encoding` のどれかの指定がある候補だけを変換する。ほかは、変換しても中身が変わらないので省く |

       属性を `-a` で読むのは、属性の名前を渡す読み方では、指定が無い場合と `filter=unspecified` と指定した場合の出力が同じになるためである。変換を候補ごとに実行し、1 回にまとめないのは、Git が受け取ったパスで属性を引くためである。候補のパスを `--stdin-paths` に渡すと、Git がファイルを開き直し、リンクをたどる。中身を一時ファイルへ写してまとめると、一時ファイルのパスに当たる属性が効き、通常の `git add` と違う中身になることがある。変換後の blob は、`scratch` の下の一時のオブジェクトストア（`objects/`）に作る。環境変数 `GIT_OBJECT_DIRECTORY` をそこへ向け、`GIT_ALTERNATE_OBJECT_DIRECTORIES` を共有のストアへ向ける
    4. 変換で id が変わった候補があれば、同じ環境で `git cat-file --batch` を 1 回だけ打ち、blob の中身を読む。改行のほかに変換で変わった候補だけ、blob の中身も 2 つの検査に通す。保留なら共有のストアには何も書かない
    5. 通ったら、コミットする中身を `scratch` の下のファイルへ書き、共有のストアへ `git hash-object -w --no-filters --stdin-paths` を 1 回だけ打って書く。`--no-filters` は、変換済みの中身に変換を重ねないためである。変換で中身が変わった候補は、返った id が手順 3 の id と同じことを確かめ、違えば送らずに `precondition` で止める
    6. 一時のオブジェクトストアと一時ファイルは、成否によらず消す
  - 作業ファイルを読むのは手順 1 の 1 回だけである。読んだ後に作業ファイルが変わっても、検査していない中身はコミットしない
  - 一時のストアを使うので、改行の変換を使うプロジェクト（`core.autocrlf=true` でチェックアウトした CRLF の文書など）や clean フィルタを使うプロジェクトでも、設定を変えずに同じ経路で送れる。clean フィルタのコマンドは、通常の `git add` と同じくプロジェクトの設定のとおりに動く
- 中断への備え
  - この設計では、欠けの無い回も、HEAD を進める前に確認の記録を書き、コミットに `NDF-Reading-Check` の行を入れる。HEAD を進めた後に止まっても、`_resume_fix` が欠けで止まる回と同じ条件で NDF の直しだと見分け、インデックスの更新と送信を続けられるようにするためである
  - 同じ内容の記録は書き直さない。書くのは、worker を起動する前と、直した文書が決まった後と、候補か保留のマーカーが変わったときだけである
  - bundle は欠けで止まる回だけが作る。欠けの無い回は CI まで続けて送るので、作業場所を作り直すまで直しが届かないままになることはまれで、毎回の Git の起動を増やさないことを優先する
- `commit_blobs`
  - プロジェクトの `pre-commit` と `commit-msg` のフックを通す（`run_commit_hooks`）。`git commit-tree` はフックを動かさないので、通さないと、これまで `git commit` の時に止まっていた文言やファイルが設計 PR へ届く。フックのファイルが無ければ何も起動しない
  - フックのファイルは直接起動する。`git hook run` は git 2.36 からで、Ubuntu 22.04 の git 2.34 などでは使えず、コマンドが無いことの失敗とフックの拒否を見分けられないためである。1 行目に `#!` の無いフックは、Git と同じくシェルで動かす
  - フックには、検査を通った tree を `scratch` の下へ取り出した一時のディレクトリを、作業ツリーとして見せる（`GIT_DIR`・`GIT_WORK_TREE`・`GIT_INDEX_FILE` を渡し、そこで起動する）。利用者の作業場所で動かすと、フックの中の `git status` などが、候補の外の検査していない変更を clean フィルタへ渡すためである。一時のディレクトリには `.git` のファイルも置き、環境変数を外して Git を起動するフックにも利用者の作業場所を見つけさせない
  - 一時のディレクトリには、作業場所で Git の管理から外したもの（`node_modules`・仮想環境など）へのリンクを置く。無いと、それらのコマンドを使うフックがいつも失敗し、直しをコミットできないためである。追跡していないが管理から外してもいないファイルは置かない
  - `commit-msg` のフックがメッセージを書き換えたら、コミットを作る前に 2 つを確かめる。1 つ目は、足された文に伏せる値と新しい識別子が無いことである（`public_check` と同じ検査。コミットの作者とコミッターのメールアドレスは、コミットの欄として公開されるので、`Signed-off-by` の行にあっても新しい識別子に数えない）。2 つ目は、`NDF-Reading-Check: <確認の id>` の行が元のまま 1 行だけ残っていることである。この行が無いと、中断した後の `retry` が NDF の直しだと見分けられない。どちらかに外れたら、コミットも push もせずに `precondition` で止める。停止の理由に、見つけた値は載せない
  - フックが拒んだら、コミットも push もせずに `precondition` で止める。フックがインデックスを書き換えたときも同じである。書き換えた後の中身は公開前の検査を通っていないためである。フックの出力は文書の中身を含みうるので、停止の理由には載せない
  - 副作用: `git read-tree`・`git update-index --index-info`・`git write-tree`・`git commit-tree` を打つ。候補のモードは、始めに読んだ tree の結果（記録の `index`）から取り、読み直さない。どれも `GIT_INDEX_FILE` を `scratch` の下の一時ファイルにして打つ。作業場所の HEAD・インデックス・作業ファイルを動かさない
- `advance`
  - 事後条件: 候補の外のインデックスと作業ファイルは呼ぶ前と同じである
  - インデックスの旧値も確かめるのは、HEAD の旧値つきの更新では、候補のパスのインデックスへの並行の更新を見分けられないためである。確認の途中で利用者が候補の文書を `git add` し、その後に作業ファイルをさらに直すと、HEAD は同じままである。このとき候補のパスのインデックスを新しい HEAD にそろえると、利用者がステージした版が消える
  - 照合と更新は、同じインデックスのロックの下で行う。照合してからロックを取らずに書き換えると、照合と書き換えの間に終わった `git add` を見落とし、ステージした版を上書きするためである。手順は次のとおりである
    1. `<git-dir>/index.lock` を排他（`O_CREAT|O_EXCL`）で作る。git の `add`・`update-index` も同じファイルを排他で作るので、ロックを持つ間は利用者のステージが入らない。作った直後に、所有の記録（下の「NDF が作ったロックの所有と失効」）を書く。ロックファイルがすでにあれば、下の判定で自分の失効したロックだけを回収し、ほかは何も変えずに `precondition` で止める
    2. インデックスを `scratch` の下の写しへコピーし、`GIT_INDEX_FILE=<写し>` で `git ls-files -s -- <候補>` を読み、`old_index` と照合する
    3. 照合が合えば `git update-ref HEAD <commit> <old_head>` を打ち、`GIT_INDEX_FILE=<写し>` で候補のパスの行だけを新しい HEAD の blob にそろえる（`git update-index --index-info`）
    4. 写しをロックファイルへ書き、ロックファイルをインデックスへ置き換える（`os.replace`。git がインデックスを書くときと同じ手順）
  - 候補のパスのインデックスが `old_index` と違えば、ロックファイルを消し、インデックスを上書きせずに `IndexMoved`（違ったパスを持つ）を上げる。照合は HEAD を進める前に行うので、このとき HEAD も動かさない。`advance` の手順 3 で HEAD を進めた後、`advance` の手順 4 の置き換えの前に処理が止まったときは、ロックファイルが残り、インデックスは古いままになる。次の `retry` は、残ったロックファイルが NDF の失効したロックだと判定できれば、利用者に操作を求めずに回収し、`fix_index` が同じ照合をして先へ進む（設計書のテスト設計の「決定 1（中断）」）

- NDF が作ったロックの所有と失効
  - ロックファイル（`index.lock`）の中身は git の形のインデックスなので、所有者を書き込めない。そのため、所有の記録を別のファイル（`reading-index-locks/<owner>__<name>/<確認の id>.json`。名前は `ndf-files` の表に置く）として、NDF の状態の保存先に書く。確認の `--state-dir` に置かないのは、利用者もファイルを置けるので、同じ名前のファイルが NDF の記録かを確かめられないためである。保存先には「保存先の確かめ」の表の 2 つを両方とも当てる。ホスト名は公開していない値のことがあり、worktree の中に書くと `git add -A` でステージされうるためである。中身は、ホスト名、プロセス ID、プロセスの開始時刻、ロックファイルの `st_dev` と `st_ino` である
  - 解放するときは、所有の記録を消した後に、ロックファイルを置き換えるか消す。記録を書くのはロックを取った実行だけである。そのため、ロックファイルがあるうちに消せば、同じ確認を並行してやり直した実行の記録を消すことは無い
  - ロックを取る処理は、作業場所のインデックスごとに 1 つずつ行う。別の作業場所の確認は、別のロックファイルを取り合わないので待たせない。失効したロックの照合から、削除、新しいロックと記録の作成までの間、`reading-index-locks/<owner>__<name>/<インデックスの絶対パスの SHA-256>.lock` を `flock` で排他に持つ。待つ上限に当たれば、何も変えずに `precondition` で止める。分けて行うと、同じ失効したロックを確かめた 2 つの実行のうち、遅いほうが、早いほうの取り直した有効なロックを消しうるためである
  - 次の 4 つがすべて当たるときだけ、自分の失効したロックとして回収する（所有の記録、ロックファイルの順に消す）
    1. 同じ確認の id の所有の記録が NDF の状態の保存先にあり、ほかの利用者が書き込めず、リンクでない
    2. ホスト名が同じである
    3. 記録のプロセスが動いていない（プロセス ID が無いか、同じプロセス ID でも開始時刻が違う）
    4. 今のロックファイルの `st_dev` と `st_ino` が記録と同じである（利用者が消した後に別の git が作ったロックではない）
  - どれかが外れれば、ほかの git の操作か、所有を確かめられないロックとして `precondition` で止める。ロックファイルを作ってから所有の記録を書くまでの間と、所有の記録を消してからロックファイルを放すまでの間に止まった回は、記録が無いのでここに入る。どちらの間もごく短く、まず起きない

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `public_check` | 伏せる値か新しい識別子がある | 直しの中身 | 2 つの検査 | 保留にして止める（決定 1 の手順 2） | `incomplete`。停止の理由に検査の種類と文書の相対パスだけ | 工程を進める AI（conductor）が、保留の種類（伏せる値か新しい識別子か）に応じて、設計書の決定 1 の手順で対処する |
| `public_check` | 共有のストアへ書いた id が一時のストアの id と違う | `public_check` の手順 3（一時のストアへの書き込み）と手順 5（共有のストアへの書き込み）の間に変換の設定が変わった | id の比較 | 送らずに止める。一時のストアは消す | `precondition` | `retry` で設計書の決定 1 の手順 2（公開前の検査）からやり直す |
| `public_check` | 公開範囲を照会できない | GitHub の失敗 | `run.publish_all` の `Precondition` | 保留と同じく送らずに止める | `precondition` | `retry` で手順 2 からやり直す |
| `commit_blobs` | フックが拒む・インデックスを書き換える・メッセージに公開できない値を足す・確認の id の行を変える | プロジェクトのコミットの検査に当たったか、フックが書き換えた | フックの終了コード・フックの後の tree の比較・フックの後のメッセージの検査 | 送らずに止める | `precondition`。停止の理由にフックの名前と、フックの出力の読み方 | 直しは作業場所に残る。利用者が文書を直すか自分でコミットしてから `retry` |
| `commit_blobs` | コミットを作れない | git の失敗 | `git.GitError` | 呼び手へ上げる（`precondition`） | `precondition` | 作業場所は動いていないので `retry` で手順 2 から |
| `write_bundle` | bundle を書けない | 保存先の権限・git の失敗 | 終了コード | 呼び手へ上げる（`precondition`）。一時の bare リポジトリは消す | `precondition` | HEAD を進める前なので作業場所は動いていない。`retry` で決定 1 の手順 2 から |
| `advance` | `update-ref` が断る | HEAD が手順 1 の後に動いた | git の終了コード | `precondition` で止める。bundle は残す | `precondition` | `retry` で決定 3 の手順 2 が見分ける |
| `advance`・`fix_index` | インデックスのロックファイルがすでにある | 利用者かほかの処理が git の操作の途中・所有を確かめられない | `index_locked` の排他の作成の失敗と、所有の記録の 4 つの判定 | 自分の失効したロックなら回収して続ける。ほかは何も変えずに `precondition` で止める。bundle は残す | `precondition`。停止の理由に、git の操作を終えてから `retry` する手順 | 操作を終えてから `retry` |
| `advance`・`fix_index` | 候補のパスのインデックスが記録と違う | 利用者が確認の途中か中断の後に候補の文書をステージした | `IndexMoved` | インデックスを上書きせずに `precondition` で止める。bundle は残す | `precondition`。停止の理由に、ステージした版を確かめるか退避してから `retry` する手順と、文書の相対パス | 利用者がステージした版を確かめるか退避してから `retry` |
| `_push_head` | 拒まれる | 宛先が先へ進んだ | git の終了コード | 行と bundle を残して `incomplete` で止める（決定 1 の手順 6） | `incomplete`。停止の理由にコミットの SHA | `retry` で決定 3 の手順 4 が取り込む |

### 分岐の条件と結果

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `drive_gate` | `Incomplete`、`--gate design`、`plan` がある | `hold_fixes` |
| `drive_gate` | `Incomplete`、`--gate release` か `plan` が無い（読ませる前に欠けた） | `hold_fixes` を呼ばずに欠けを返す。範囲の外の変更は、`_outside_fixable` が件数と詳細のファイルの参照にまとめてある |
| `hold_fixes` | 候補が空 | 記録だけ（範囲の外の変更があれば詳細のファイルも） |
| `hold_fixes` | 候補があり、保留 | 記録に `Hold`、コミットしない |
| `hold_fixes` | 候補があり、保留でない | 手順 3〜6 |

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| 確認と、同じ作業場所での利用者の操作 | 作業場所の HEAD とインデックス | `git update-ref` の旧値つきの更新（HEAD が手順 1 の後に動いていれば断る）。インデックスは候補のパスだけを触り、触る直前に候補のパスのインデックスが記録の `index` と同じかを確かめる（違えば触らない） | `advance` の手順 3 か手順 4 で HEAD を進める前に止まれば、作業場所は動いていない。HEAD を進めた後に止まれば、決定 3 の手順 2 が候補のパスのインデックスだけをそろえる |

### ログと記録の出力

| 関数 | 出すもの | レベルまたは書き先 | 出さないもの |
| --- | --- | --- | --- |
| `hold_fixes` | コミットの SHA・件数・確認の id・相対名 | 結果の `cause.detail`・`gaps` | 範囲の外のパス・保存先の絶対パス・差分の本文・伏せる値（決定 2） |
| `hold_fixes` | 手順ごとの到達（確認の id・手順の番号） | ログの info | パスと本文 |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `public_check` | `Run.publish_all`（`Publisher.guarded`） | `grep -n "def publish_all" domains/docrebuild/gate.py` | 伏せる値の検査に使う。`guard` として渡す |
| `new_identifiers` | `adapters/publish.py` の参照の抜き出し | `grep -n "def _private_refs\|_REPO_REF" adapters/publish.py` | 他のリポジトリへの参照の形は使えるが、URL・ホスト名・IP アドレス・メールアドレス・絶対パスの形は持たない。抜き出しの正規表現を `identifiers.py` に置く |
| `commit_blobs` | `adapters/git.Git` の `run`・`attempt` | `grep -n "def run\|def attempt" adapters/git.py` | 使う。環境変数 `GIT_INDEX_FILE` を渡すインターフェースの有無は実装で確かめ、無ければ `run` に環境を渡す引数を足す |
| `write_bundle`・`advance`・`commit_blobs` | `domains/release/units.py` の `commit-tree` と旧値つきの `update-ref --no-deref HEAD <新> <旧>` | `grep -rn '"update-ref"\|"commit-tree"' plugins/ndf/src/ndf --include=*.py` | 別の領域の非公開の処理なので import しないが、HEAD を旧値つきで進める形は同じにする。ただし、作業場所はブランチにいるので `--no-deref` は付けない（付けると HEAD がブランチから切り離される。2026-12-07 に一時のリポジトリで確かめた）。git の bundle を使う既存の処理は無い（下の「やり直しでの取り込み」の `fetch_bundle` の行の検索） |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `hold_fixes` | 候補を直したまま欠けで止まると、HEAD のコミットが直しと `NDF-Reading-Check` の行を持ち、偽の GitHub の PR の head がそれを指し、行があり、bundle が残り、CI を待たない | 候補が空なら HEAD も行も変わらない。承認資料だけの変更で Git に何も渡さない | push が拒まれると行と bundle が残る |
| `public_check` | 秘密の形の値で保留になり、PR が変わらず、その中身の blob がオブジェクトストアに無い（`git cat-file -e` が失敗する）。通ったときの blob の中身が検査したバイト列と同じ | PR の head にすでにある URL を使うだけなら保留にならない | 照会できないと送らない |
| `public_check`（変換） | `core.autocrlf=true` で CRLF の文書が、LF に変換した blob で検査され、同じ blob がコミットされる | clean フィルタを設定した候補で、フィルタの入力と出力を検査する。入力が保留ならフィルタを起動しない | 保留のとき、一時のオブジェクトストアが消え、共有のストアに blob が無い |
| `new_identifiers` | PR にも要求仕様書にも無いホスト名を返す | 同じ識別子が `known` にあれば返さない。`known` の値の接頭部と同じだけの値は返す。何を識別子とみなすかは、下の「識別子とみなす条件」のとおりに確かめる | — |
| `commit_blobs`・`advance` | 作ったコミットの親が元の HEAD で、候補だけが変わる | 候補の外のインデックスと作業ファイルが呼ぶ前と同じ | 手順 1 の後に HEAD が動くと `advance` が断る。手順 1 の後に候補の文書を `git add` すると、`advance` がインデックスを上書きせずに `IndexMoved` を上げ、ステージした版が残る |
| `fix_index` | 記録と同じインデックスなら HEAD にそろえて真 | すべてのパスのインデックスがすでに HEAD と同じなら、インデックスを書かずに偽 | 中断の後に候補の文書をステージしていれば、インデックスを上書きせずに `IndexMoved` |
| `index_locked` | 抜けた後にインデックスの候補の行だけが変わり、ロックファイルも所有の記録も残らない | ロックを持つ間に別の `git add` を打つと、その `git add` がロックで断られる。HEAD を進めた後に止めた回の残りのロックを、次の `retry` が回収して先へ進む | 例外で抜けるとロックファイルが消え、インデックスが変わらない。所有の記録の無いロック、動いているプロセスのロック、`st_ino` の違うロックは回収せずに止まる |
| 中断 | 手順 3 か、手順 4 で HEAD を進める前に止めると、作業場所が動いていない | HEAD を進めた後、インデックスをそろえる前に止めると、候補のインデックスだけが古い | — |

識別子とみなす条件は次のとおりである。見落とすと公開して取り消せないため、区別できない値は識別子として返し、保留にする。

- ドットでつないだ名前は、次の順に見て、最初に当たった条件で決める
  1. 国別ドメインの形（`shop.example.co.in`）なら、ホスト名として返す
  2. 末尾がファイルの拡張子（`gate.py`）なら返さない。後ろに数字が続いても（`gate.py:356`）、ポート番号ではなく行番号とみなす
  3. ポート番号が続く（`logger.info:8`）なら、ホスト名として返す
  4. 次のどれかに当たれば、コードの名前とみなして返さない
     - `()` が続く名前と、`identifiers.py` の表にある標準ライブラリなどの名前（`os.getcwd`）。表で持つのは、実行中の Python に問い合わせると、OS と Python のバージョンによって結果が変わるためである
     - モジュール名とクラス名をドットでつないだ名前（`git.Git`）。標準ライブラリのクラスのメソッドや属性は、`identifiers.py` の表にあるもの（`pathlib.Path.cwd`）だけを当てはめ、表に無い名前（`pathlib.Build.zone`）は条件 5 で返す。なお、クラス名の形でも、末尾が `identifiers.py` の `_NETWORK_SUFFIXES`（`net`・`prod` など）にあれば、大文字と小文字を区別せずに比べてホスト名とみなし、返す（`db.example.Net`）
  5. どれにも当たらない名前（`db.prod`・`Db01.test`）は、ホスト名かコードの名前か区別できないので返す
- URL と絶対パスは、値の全体を `known` の値と比べる。バッククォート・引用符・`<>` で囲まれた値とリンク先は、末尾の記号や括弧も値に含める（`` `https://docs.example.com/guide！` ``・`` `/srv/app/config（社内）` ``）。囲まれていない値は、末尾の句読点（`！` など）を値に含めない
- 囲まれた絶対パスは、階層の名前に空白があっても（`` `/Program Files/社内設定` ``）、2 階層以上なら返す。ただし、NDF の Skill を呼ぶコマンドだと確かめられたときは、コマンド全体ではなく、引数の絶対パスを 1 つずつ `known` の値と比べる
  - コマンドとみなすのは、次の 2 つをどちらも満たすときだけである。Skill の前置き（`/ndf:`）は `identity.load().prefix` から求める
    - `skills/` に同じ名前の Skill がある
    - 囲みの直後に、コマンドを使うことを表す動詞（「を打つ」「と入力する」「を実行する」「を起動する」「を呼ぶ」と、その活用形）が続く。`` `/ndf:pr /srv/app/config` を実行する `` が当たる。`` `/ndf:pr archive/config` を打ち合わせ資料に載せる `` のように、別の語の一部なら当たらない
  - `` `/ndf:pr archive/config` に置く `` のような文では、コロンと空白を含むディレクトリ名かもしれないので、全体を 1 つの絶対パスとして返す
- 囲まれていない URL か絶対パスに空白を置かずに日本語が続くときは、続きの日本語も値に含めて比べる。`https://docs.example.com/guideで手順を確認する。` は、`https://docs.example.com/guide` に続く文とも、日本語を含む 1 つの URL とも読めるためである
  - `https://docs.example.com/guide` だけが `known` にあっても、上の例は返して保留にする。この保留を初めから起こさないために、読み手役の指摘を直す worker への起動指示（`contracts/worker/document-rebuild-gate.md`）で、URL と絶対パスはバッククォートで囲むか、直後に半角スペースを置いてから文を続けるよう求める
  - それでも保留になったときは、conductor が利用者に公開の可否を問う前に、保留になった文書の差分を読む。PR にある URL か絶対パスに文が続いているだけだと確かめられたら、その値をバッククォートで囲み、`ndf progress retry` を打つ。確かめられないときと、再検査でも新しい識別子が残ったときは、設計書の決定 1 の手順で利用者に公開の可否を問う
  - `known` の側では、文や括弧の補足を除いた値も既知とする。`known` に `https://docs.example.com/guide（手順）にある。` とあれば、足した行の `https://docs.example.com/guide` は返さない。この値はすでに `known` の本文に書かれており、新しく公開する値ではないためである。除くのは、助詞「を」「に」「で」から始まり、「読む。」のような用言の終わりか「開いて、」のような接続の形で終わる文である。文の始まりになりうる助詞が 2 つ以上あれば、それぞれの手前までの値をどれも既知とする
- 添字の中のスライス式（`values[::2]`）は、IPv6 アドレスとみなさない

## やり直しでの取り込み

満たす決定: 決定 3、受け入れ条件 3

分け方の理由: `open_review_again` の手順 1〜6 の順序は `gate.py` に置き、判定に必要な git の操作は `held_fix.py` に置く。手順 2 と 3a（作業場所と積まれたコミットの確かめ）は、作業場所を動かす手順 4・5 より前に置く。この順序は設計書の決定 3 のとおりで、`open_review_again` の本文の並びで読めるようにする。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `pending_review` | `records/reading.py` | 変更 | `pending_review(rows: Iterable[Mapping[str, Any]], repo: str, branch: str, pr: int, gate: str) -> Optional[Mapping[str, Any]]` | リポジトリ・ブランチ・PR の番号・ゲートが同じ、解消していない再レビュー待ちの行を返す |
| `open_review_again` | `gate.py` | 変更 | 変えない | 決定 3 の手順 1〜6 を順に行う。`--gate design` のときだけ手順 2・3・3a・3b・4・5 を通る |
| `_resume_fix` | `gate.py` | 新設 | `_resume_fix(run: Run) -> Optional[Mapping[str, Any]]` | 手順 2 の例外の 2 つ（コミットの前・インデックスの前に止まった回）と手順 3 の行の補完を行い、使う行を返す。行があっても、行のコミットが手元に無ければ bundle から取り込んでから返す |
| `_send_row` | `gate.py` | 新設 | `_send_row(run: Run, row: Mapping[str, Any]) -> Mapping[str, Any]` | 手順 3b と 4 を、次の順に行う。(1) 宛先ごとのリモートの先頭を 1 回だけ取得する。(2) 記録の `head` が、取得した PR の head のブランチの先頭の祖先か同じかを確かめる。含まれなければ、何も送らずに記録へ `withdrawn` を書き、行を取り消して `precondition` で止める。(3) (1) の先頭で宛先の表を当て、送る宛先と送るコミットを決める。分岐していれば、ここでマージのコミットを作る。まだ送らない。(4) 送る宛先がスプリントブランチだけのときは、PR のブランチの先頭を照会する。(1) の SHA と違えば、送らずに、行と bundle を残して `precondition` で止める。行は取り消さず、`withdrawn` も書かない。次の `retry` が (1) から取り直す。(5) (3) で決めた宛先へ、(3) で決めたコミットを送る。push の期待値（`--force-with-lease=<git ref>:<取得した SHA>`）は (1) の SHA を使う。(1)〜(5) を通して、先頭を取り直さない。マージで行のコミットが変われば、書き換えた行を返す |
| `_align_local` | `gate.py` | 新設 | `_align_local(run: Run) -> None` | 手順 5。手元の HEAD が PR の今の head の祖先なら、`git merge --ff-only --no-overwrite-ignore` で fast-forward する。無視対象のファイルとぶつかれば、ファイルを残して `precondition` で止める |
| `own_fix` | `held_fix.py` | 新設 | `own_fix(g: git.Git, commit: str, rec: CheckRecord) -> bool` | 設計書の決定 3 の 4 点がすべて当たるかを返す。4 点は、(1) コミットメッセージの `NDF-Reading-Check: <確認の id>` の行の id が `rec` の確認の id と同じ、(2) `rec` のゲートが `design`、(3) コミットの親が `rec` の PR の head、(4) コミットが変えたパスがすべて `rec` の直してよいファイルの一覧の中にある、である |
| `fix_index` | `held_fix.py` | 新設 | `fix_index(g: git.Git, scratch: Path, paths: Sequence[str], old_index: Sequence[str]) -> bool` | `index_locked` の下で、候補のパスのインデックスを 1 つずつ HEAD と `old_index`（記録の `index`）に照合する。`old_index` と同じパスがあれば、そのパスのインデックスだけを HEAD にそろえて真を返す。すべてのパスのインデックスがすでに HEAD と同じなら、何も変えずに偽を返す。どちらとも違うパスがあれば、利用者がステージした版として何も変えずに `IndexMoved` を上げる（照合と更新の手順は `advance` と同じ） |
| `fetch_bundle` | `held_fix.py` | 新設 | `fetch_bundle(g: git.Git, path: Path, remote: str, base: str) -> BundleFetch` | bundle の先頭の部分（ヘッダ）から前提のコミットを読み、手元に無い前提をリモートから取得してから、`git bundle verify` と `git fetch <path> HEAD` で取り込む。結果を、取り込めた・一時的に確かめられない・失われたの 3 つに分けて返す |
| `BundleFetch` | `held_fix.py` | 新設（型） | `NamedTuple(state: Literal["fetched", "unavailable", "lost"], commit: Optional[str], detail: str)` | `fetch_bundle` の結果。`commit` は `fetched` のときの `FETCH_HEAD` |
| `replace_bundle` | `held_fix.py` | 新設 | `replace_bundle(g: git.Git, scratch: Path, path: Path, commit: str, base_tip: str) -> None` | `commit` の bundle を同じディレクトリの一時の名前（`<bundle の名前>.new`）へ書き、`git bundle verify` が通ってから元の名前へ置き換える（`os.replace`） |
| `merge_detached` | `held_fix.py` | 新設 | `merge_detached(g: git.Git, scratch: Path, commit: str, other: str) -> Optional[str]` | 一時の作業場所（`git worktree add --detach`）で `commit` に `other` をマージし、マージのコミットを返す。衝突なら None。どちらでも一時の作業場所を消す |

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `open_review_again` | 手順 2 の 2 つの例外に当たらない変更がある | 利用者の変更・範囲の外の変更 | `dirty_files` | 決定 2 の参照を載せて `precondition` | `precondition` | 片付けて `retry` |
| `open_review_again` | 手順 3a の積まれたコミット | 利用者のコミット | `git rev-list <行のコミット>..HEAD` と PR の head の比較 | 作業場所を動かさずに `precondition`（決定 3 の停止の手順の文を載せる） | `precondition` | 利用者が送るか外してから `retry` |
| `_send_row` | 行の元の PR の head が、PR の今の先頭の祖先でない | 利用者が PR の履歴を差し替えた | `git merge-base --is-ancestor <記録の head> <手順 3b で取得した先頭>` | 何も送らず、記録に `withdrawn` を書いて行を取り消す。bundle と記録は消さない | `precondition`（PR の履歴が差し替えられたので直しを送らなかったこと、次の `retry` は今の head を読み直すこと） | `retry` で行の無い確認として続ける。bundle は後片付けで扱う |
| `_align_local` | fast-forward が無視対象のファイルを上書きする | 作業場所の無視対象のファイルと同じパスを PR の head が追跡している | `git merge --ff-only --no-overwrite-ignore` の終了コード | ファイルを残し、作業場所を動かさずに止める | `precondition`（ぶつかったパス） | 利用者がファイルを移してから `retry` |
| `_send_row` | マージが衝突する | PR のブランチの側が進んだ | `merge_detached` が None | 一時の作業場所を消し、行と bundle を残して `precondition`（決定 3 の停止の手順の文を載せる） | `precondition` | 利用者が解いて送ってから `retry` |
| `_send_row` | 送れない | 取得した後に宛先が進んだか差し替えられた（期待値の不一致）・スプリントブランチだけへ送る前の照会で PR の先頭が変わっていた | git の終了コード・直前の照会 | 行と bundle を残して `precondition`。行は取り消さず、`withdrawn` も書かない | `precondition` | `retry` で手順 3b から取り直す |
| `fetch_bundle` | 一時的に確かめられない（`unavailable`） | マージ先の取得の失敗（通信・認証）・git の起動の失敗 | `git fetch` の終了コード | 行も bundle も消さず、補完もしない | `_resume_fix` が `transient` で止める。停止の理由に、打ち直せば続けられること | 原因が除かれた後に `retry` |
| `fetch_bundle` | 前提のコミットが手元にそろわない（`unavailable`） | 浅い clone・前提のコミットの取得の失敗 | ヘッダの前提と `git cat-file -e` | 行も bundle も消さない | `_resume_fix` が `transient` で止める | 履歴を取得できるようになってから `retry` |
| `fetch_bundle` | 失われた（`lost`） | bundle のファイルが無い・ヘッダを読めない・前提がすべて手元にそろった後も `git bundle verify` が通らない（bundle が壊れた） | ファイルの有無・ヘッダの形・`git bundle verify` の終了コード | 取り込まない | 下の分岐の表の扱い | — |
| `_resume_fix` | 行のコミットがリポジトリにも bundle にも無いと確かめられた | 作業場所を消した後に bundle も無い・壊れた・bundle の先頭が行のコミットを含まない | `git cat-file -e`・`fetch_bundle` の `lost`・`is_ancestor` | 今と同じく行を取り消し、SHA を `warnings` に載せる | `warnings` | — |
| `replace_bundle` | 一時の名前の bundle を書けない・検証できない | 保存先の権限・git の失敗 | 終了コード | 元の bundle を残したまま、行を書き換えずに `precondition` | `precondition` | `retry` でマージからやり直す |

### 分岐の条件と結果

`_send_row` は宛先ごとに、設計書の決定 3 の宛先の表を上の行から当てる。判定に使う値は、宛先のリモートの先頭（手順 3b で 1 回だけ取得した値）・行のコミット・PR の head（同じく手順 3b で取得した値）の 3 つである。どの行に当たるかは、`git merge-base --is-ancestor` の 2 回の問いで決まる。問いは、先頭が行のコミットを含むかと、先頭が行のコミットの祖先かである。

| 関数 | 条件の組み合わせ | 結果 |
| --- | --- | --- |
| `_resume_fix` | 行があり、行のコミットが手元にある（`git cat-file -e <コミット>^{commit}`） | 行を返す（補完しない） |
| `_resume_fix` | 行があり、行のコミットが手元に無く、`fetch_bundle` が `fetched` | 行のコミットが `FETCH_HEAD` か、その祖先なら行を返す。含まれなければ行を取り消して SHA を `warnings` に載せ、None |
| `_resume_fix` | 行があり、行のコミットが手元に無く、`fetch_bundle` が `unavailable` | 行も bundle も残し、`transient` で止める（打ち直せば続けられる） |
| `_resume_fix` | 行があり、行のコミットが手元に無く、`fetch_bundle` が `lost` | 行を取り消して SHA を `warnings` に載せ、None |
| `_resume_fix` | 行が無く、記録があり、HEAD が記録の head のままで、変更が候補のパスと、詳細のファイルに載る範囲の外のパスの中だけ | `hold_fixes` の手順 2 から（コミットの前に止まった回・保留の回） |
| `_resume_fix` | 行が無く、HEAD のコミットが `own_fix` に当たり、`fix_index` が真（決定 1 の手順 4 で HEAD を進めた後、インデックスをそろえる前に止まった回） | `fix_index` が候補のパスのインデックスを HEAD にそろえる。続けて、この表の「`fix_index` が偽」の場合と同じく、HEAD のコミットで再レビュー待ちの行を書き足す |
| `_resume_fix` | 行が無く、HEAD のコミットが `own_fix` に当たり、`fix_index` が `IndexMoved` を上げる（利用者が中断の後に候補の文書をステージした） | インデックスを上書きせずに `precondition` で止める（「欠けで止まる前の直しの保存」の異常系の表） |
| `_resume_fix` | 行が無く、HEAD のコミットが `own_fix` に当たり、`fix_index` が偽（候補のパスのインデックスがすでに HEAD と同じ。決定 1 の手順 4 を終えた後、手順 5 の行を書く前に止まった回） | HEAD のコミットで行を書き足す |
| `_resume_fix` | 行が無く、取り下げの印（`withdrawn`）の無い記録の bundle の先頭のコミットが `own_fix` に当たる | bundle のコミットで行を書き足す |
| `_resume_fix` | 行が無く、`fetch_bundle` が `unavailable` | bundle を残し、`transient` で止める |
| `_resume_fix` | どれにも当たらない | 同じ PR・ゲート・作業場所の確認の記録のうち、詳細のファイルも bundle も無いものを、`drop_files(record=True)` で消す（設計書の決定 4 の表の確認の記録の (2) の、詳細のファイルが無い回）。詳細のファイルがあれば記録を残す（詳細のファイルと同じ時点で消す）。bundle があれば、`own_fix` に当たらなくても記録を残す。後片付けは、bundle の直しがどの PR の確認のものかを記録で確かめるので、記録は `_drop_delivered` か、承認を得た `discard_held` が bundle と一緒に消す。どの場合も None を返し、今と同じく `same_tree` へ進む |

`fetch_bundle` は、前提の不足と bundle の破損を分ける。`git bundle verify` は、ファイルが正しくても前提のコミットが手元に無ければ失敗するためである。浅い clone では、マージ先の先頭を取得できても、bundle を作った時点の古いマージ先の先頭が手元にあるとは限らない。手順は次のとおりである。

1. bundle のファイルが無ければ `lost`
2. bundle のヘッダ（先頭の `# v2 git bundle` か `# v3 git bundle` の行から最初の空行まで）を読み、`-` で始まる行から前提のコミットの SHA を集める。ヘッダの形が違えば `lost`
3. 前提のうち手元に無いもの（`git cat-file -e` で確かめる）を、1 回の `git fetch --no-tags -- <リモート> <SHA の並び>` で取得する。浅い clone では、前提が浅い境界の外にあっても SHA を指定して取得できる。取得に失敗するか、取得した後も手元に無ければ `unavailable`
4. 前提がすべて手元にそろったら `git bundle verify` を打つ。失敗すれば、ファイルの破損として `lost`
5. `git fetch <path> HEAD` で取り込み、`FETCH_HEAD` を返す。ここでの失敗は `unavailable`

行があるときにもコミットの有無を確かめるのは、行を保存した後に push を拒まれた利用者が、作業場所を作り直して `retry` する場合があるためである。新しい clone には行のコミットが無い。行が無い場合だけ bundle を読むと、保存済みの bundle があっても直しのコミットを送れず、再開できない。

`_send_row` が分岐を解消するマージを作ったときは、bundle と行を次の順で保存する。この順にすると、どこで止まっても、行のコミットが bundle の先頭か、その祖先になる。

1. `replace_bundle` で、マージのコミットの bundle を一時の名前へ書き、検証してから元の名前へ置き換える。マージのコミットは行のコミットを親に持つので、新しい bundle は元の行のコミットも含む
2. マージのコミットを持つ行を `reading.append_doc` で書き足す。同じ確認の id の行が複数あるときは、`pending_review` は最後の行を使う
3. 宛先へ送る

| 止まった時点 | 行のコミット | bundle の先頭 | 再開のときに使うコミット |
| --- | --- | --- | --- |
| 1 の置き換えの前 | 元のコミット | 元のコミット | 元のコミット（マージは次の `retry` で作り直す） |
| 1 と 2 の間 | 元のコミット | マージのコミット | 元のコミット（bundle の先頭の祖先として取り込める） |
| 2 の後 | マージのコミット | マージのコミット | マージのコミット |

1 の置き換えの前に止まって一時の名前のファイルが残ったときは、次の `replace_bundle` が書き直す。行を先に書いて bundle を後にする順にすると、行がマージのコミットを指すのに bundle が元のコミットのままの状態が生まれる。作業場所を作り直すと、行のコミットをどこからも取り込めなくなる。

- 繰り返しの終わる条件: 宛先は多くて 2 つ（PR のブランチとスプリントブランチ）で、先頭は手順 3b で 1 回だけ取得する。取得した後に進んだか差し替えられていれば、期待値か直前の照会で止める（上の異常系の表）

### 並行と排他

| 同時に走りうる処理 | 共有する資源 | 排他の取り方 | 冪等性と中断からの再開 |
| --- | --- | --- | --- |
| `retry` の取り込みと、直す担当・利用者の push | リモートの 2 つの git ref | 手順 3b で 1 回だけ取得した先頭を期待値にして送り、拒まれたら止める（同じ起動の中で取り直さない） | 送った後に止まっても、次の `retry` が表の 1 行目（すべての宛先が含む）で送らずに進む |
| 一時の作業場所 | `.git/worktrees` | 確認の `--state-dir` の下の、確認の id ごとの名前にする | 消す前に止まったら、次の `merge_detached` が同じ名前の残りを `git worktree remove` してから作る |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `own_fix` | `git.Git.is_ancestor`・`commit_or_none` | `grep -n "def is_ancestor\|def commit_or_none" adapters/git.py` | 親とパスの確かめに使う |
| `fix_index` | `gate.dirty_files` | `grep -n "def dirty_files" domains/docrebuild/gate.py` | 中身の比べ方（SHA-256）は使わず、`git diff --quiet HEAD -- <パス>` で作業ファイルと HEAD を比べる（インデックスだけが違う状態を見分けるため） |
| `fetch_bundle` | 無し | `grep -rn '"bundle", "create"\|"bundle", "verify"\|git bundle' plugins/ndf/src/ndf --include=*.py`（0 件。`bundle` の語はリリースの別の意味でだけ使われている） | 新設する |
| `merge_detached` | `domains/release/workspace.py` の一時の作業場所（`worktree add --detach` と `_isolated_git`）・`domains/crossrefactor/workspace.py` | `grep -rn '"worktree", "add"' plugins/ndf/src/ndf --include=*.py` | 別の領域の非公開の関数なので import しない。呼び手の `GIT_DIR`・`GIT_INDEX_FILE` を外して一時の作業場所だけを読み書きする扱いは同じにする。共通の部品へ移せるかは実装で確かめる |
| `_resume_fix`・`_send_row`・`_align_local` | `open_review_again` の今の本文（`_contains`・`_push_head`） | `grep -n "def open_review_again\|def _contains" domains/docrebuild/gate.py` | `_contains` を宛先の判定に使う。手順を足すので関数を分ける |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `pending_review` | PR とゲートが同じ行を返す | 同じブランチの `release` の行と、PR の番号の違う行を返さない | — |
| `own_fix` | 4 点がそろえば真 | 1 点ずつ外した 4 通りで偽 | — |
| `fetch_bundle` | PR のブランチを消した偽のリモートでも、マージ先だけを取得して取り込める | 浅い clone で前提のコミットが手元に無いとき、前提を取得してから取り込める | マージ先か前提を取得できなければ `unavailable` で、行も bundle も残る。ファイルが無い・ヘッダを読めない・前提がそろった後に検証が通らなければ `lost` |
| `_resume_fix`（通信の失敗） | — | — | 作業場所を作り直した後、マージ先の取得に失敗する偽のリモートで `retry` すると、行と bundle が残って `transient` で止まり、取得できるようになった次の `retry` で送り直せる |
| `_resume_fix` | 行を書いた後に push が拒まれ、作業場所を作り直した clone で、bundle から行のコミットを取り込んで行を返す | 行のコミットが手元にあれば bundle を読まない | 行のコミットが bundle にも無ければ行を取り消す |
| `_send_row` のマージの保存 | マージの後、bundle の先頭と行のコミットがマージのコミットになる | 1 と 2 の間で止めて作業場所を作り直すと、元の行のコミットを bundle から取り込んで送り直せる | 一時の名前の bundle が書けなければ、元の bundle と行が残る |
| `merge_detached` | 衝突しなければマージのコミットを返し、利用者の作業場所のブランチが動かない | 前の一時の作業場所が残っていても作り直せる | 衝突なら None で、一時の作業場所が無い |
| `_send_row` | 設計書のテスト設計の「決定 3（宛先）」の 5 つの場合 | 片方の宛先だけが進んだときに、進んでいない宛先だけへ送る | 送る引数が HEAD でなく行のコミット。push の期待値が手順 3b で取得した SHA で、取得の後に PR のブランチを差し替えると送られない |
| `open_review_again` | 決定 3 の手順の順で進み、CI を待って `outputs.review_again` を返す | `--gate release` で設計の行を選ばない | 範囲の外の変更で、作業場所を動かさずに止まる |

## 再レビューの解消と消す時点

満たす決定: 決定 4

分け方の理由: `--reviewed` に渡す値を、行のコミットから設計のレビューが読んだ head に変える。そのため、読み手役の引数を組む `stages.reading_flags` に、済んだステップの結果を渡す。解消の判定は `open_review_again` の最初に置く。確認の記録と詳細のファイルを消す処理は `held_fix.drop_files` の 1 か所に置く。どの時点で何を消すかは、`gate.py` の呼び出し側で決める。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `reading_flags` | `progress/stages.py` | 変更 | `reading_flags(stage: StageDef, again: Sequence[Mapping[str, Any]], finished_at: Mapping[str, int], done: Mapping[str, Mapping[str, Any]]) -> list[str]` | 直したバージョンのレビューへ最後に戻した後に済んだ、設計のレビューのステップが読んだ head（`outputs.reviewed.head`）を、確認の起動の `--reviewed` に渡す。読めなければ `--reviewed` を渡さない。行のコミットで代わりにしない |
| `reading_args` | `progress/folding.py` | 変更 | 変えない | `reading_flags` に `prog.done` を渡す |
| `open_review_again` | `gate.py` | 変更 | 変えない | `--reviewed` の head が PR の今の head と同じで、行のコミットを含むときに `review_resolved` を書き、詳細のファイルも bundle も無ければ、行の確認の id の記録を消す。`--reviewed` が無ければ、レビューが読んだ head が分からないので解消せず、直したバージョンのレビューへ戻す結果を返し直す。詳細のファイルがあるときに記録を消す時点は、設計書の決定 4 の表のとおりである。行が無いまま詳細のファイルも無い回は、`_resume_fix` の「どれにも当たらない」の行が消す（上の「やり直しでの取り込み」の分岐の表） |
| `_held_bundles` | `worktree/merged.py` | 新設 | `_held_bundles(main_dir: Path, repo: str) -> dict[int, list[Path]]` | NDF の状態の保存先の `reading-held/<owner>__<name>/` から、表の名前の形で確認の id のディレクトリを探し、PR の番号（親のディレクトリの名前）ごとに返す。3 種のファイルのうち 1 つでもあれば返す。確認の記録が無く、詳細のファイルだけが残った確認も見つけるためである。`_drop_delivered` と `discard_held` は、このうち bundle のあるものだけを扱う |
| `_drop_delivered` | `worktree/merged.py` | 新設 | `_drop_delivered(main: Git, held: Mapping[int, list[Path]], pulls: Mapping[int, Optional[Pull]], rec: Record) -> None` | マージ済みの PR だけについて、今のマージ先をその場で取得し、取得した SHA が bundle のコミットを含めば消す。開いている・マージせずに閉じた PR、含まない、確かめられないときは消さず、片付けの結果（`rec`）の `items`（`kind` が `held_fix`・`result` が `kept`） に PR の番号と確認の id を載せる |
| `_drop_stale_records` | `worktree/merged.py` | 新設 | `_drop_stale_records(held: Mapping[int, list[Path]], rec: Record) -> None` | 作業場所を消した後に呼ぶ。確認の id ごとに、確認の記録か、記録が無ければ詳細のファイル自身の `worktree` を読む。その作業場所がもう無ければ、詳細のファイルを消し、bundle が無ければ記録も消す。bundle があれば、記録は `_drop_delivered` に任せる。詳細のファイルだけが残るのは、記録を書かない `--gate release` の回と、詳細のファイルを書いた後に記録を書けなかった回である |
| `discard_held` | `worktree/merged.py` | 新設 | `discard_held(main_dir: Path, repo: str, pr: int, check: str) -> Record` | 利用者が捨ててよいと答えた、届いていない直しを 1 件だけ消す。PR の番号と確認の id で `_held_bundles` から bundle と確認の記録を引き、記録の PR の番号と確認の id が引数と一致するものだけを消す。見つからない・一致しないときは何も消さずに理由を返す。消す前に `_drop_delivered` と同じ確かめをし直さない（届いていないものを、承認を得て捨てる操作のため） |
| `ndf worktree merged --discard-held` | `worktree/cli.py` | 変更 | 引数 `--discard-held <PR 番号>:<確認の id>` を足す（繰り返し可）。この引数を付けたときは PR 番号の位置引数を省け、付けたときは位置引数と同時に使わない | conductor が利用者の承認を得た後に打つ入口。`discard_held` を呼び、消したものと消さなかったものを結果の `items`（`kind` は `held_fix`）に載せる |
| `after_merge` | `worktree/merged.py` | 変更 | 変えない | 作業場所を消した後に `_drop_stale_records` を呼ぶ。`_material_copies` の隣で `_held_bundles` を呼び、承認資料のコピーの PR の番号と bundle の PR の番号をまとめて、既存の 1 回の `hub.pulls(numbers, spare=...)` の `spare` に渡す。その結果を `_drop_closed_copies` と `_drop_delivered` の両方に渡す |

`_drop_delivered` は、公開済みのコピーが残ると言える git ref だけを、bundle を消す根拠にする。根拠にするのは、マージ済みの PR の今のマージ先のブランチだけである。マージ先（`main` など）は履歴を書き換えない（設計書の決定 1 の手順 4 で bundle の前提に選んだ理由と同じ）。PR の head のブランチは、force push や削除で書き換えられる。確かめた後に設計 PR のブランチから直しが外れると、古い先頭を根拠に最後の復旧用のコピーを消すことになる。そのため、開いている PR とマージせずに閉じた PR の bundle は、head のブランチが含んでいても消さない。

手元のリモート追跡の git ref（`refs/remotes/...`）も使わない。片付けの時点では古いことがあるためである。確かめる手順は次のとおりである。

1. マージ済みの PR ごとに、`pulls` が返す今のマージ先のブランチを決める
2. すべてのマージ先を 1 回の `git fetch --no-tags -- <リモート> <参照名の並び>` で取得する。判定には、取得の結果（`FETCH_HEAD` の各行）の SHA を使う。取得の前に別の問い合わせで観測した SHA は使わない
3. bundle のコミットが、そのマージ先の取得した SHA の祖先か（`git merge-base --is-ancestor`）を確かめる

取得に失敗したときは、確かめられないとして消さない。取得を 1 回にまとめるのは、片付けの対象の PR が増えても Git の起動の回数を増やさないためである。

bundle の PR の番号を `spare` に足すのは、今の `after_merge` が、引数で明示した PR と承認資料のコピーのある PR だけを照会するためである。足さないと、明示されず承認資料のコピーも無い PR の bundle は、マージ済みでも状態を読めず、以後の片付けで回収されない。照会は今と同じ 1 回のままで、番号が増えるだけである。

届いていない直しを捨てる手順は次のとおりである。データの削除は共通原則の C4 で人の承認が必要なので、後片付けは自動では消さず、conductor が利用者の答えを受けてから、別の起動で対象を 1 件ずつ消す。

1. `ndf worktree merged` の結果の `items` のうち、`kind` が `held_fix`・`result` が `kept` のものを、conductor が読む。各項目は PR の番号と確認の id を持つ
2. conductor は、PR の番号・確認の id・届いていない理由を示し、その直しを捨ててよいかを、`development-workflow` の `references/asking.md` のレッドラインの手順（区分 `ndf-ask:redline:C4`）で利用者に問う
3. 捨ててよいと答えた項目だけ、`ndf worktree merged --discard-held <PR 番号>:<確認の id>` を打つ。答えが無いか、残すと答えた項目は打たない。残した項目は、次の後片付けで再び `kept` に載る

この手順は `merged` の Skill（`plugins/ndf/skills/merged/SKILL.md`）の、後片付けの結果の扱いに足す。

後片付けの場所は、マージの後の片付け（`ndf worktree merged`。[merged.py](../../plugins/ndf/src/ndf/domains/worktree/merged.py) の `after_merge`）にした。スプリントの作業場所を消す処理はここにある。承認資料のコピーを PR ごとに消す前例（`_material_copies`・`_drop_closed_copies`）も、同じ関数の中にある。設計書の「未確認のまま残ること」の「後片付けの工程の処理の場所」は、この場所に決めた。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `reading_flags` | 設計のレビューの結果に `outputs.reviewed.head` が無い | 古い結果 | `isinstance` の確かめ | `--reviewed` を渡さない。`open_review_again` は解消せず、直したバージョンのレビューへ戻す結果を返し直す | 無し | 再レビューが読んだ head を記録してから解消する |
| `_drop_delivered` | PR を読めない | GitHub の失敗 | `pulls` に無い | 消さずに残す | 片付けの結果（`rec`）の `items`（`kind` が `held_fix`・`result` が `kept`） | 次の片付けで再び確かめる |
| `_drop_delivered` | マージ先を取得できない | 通信の失敗 | `git fetch` の終了コード | 消さずに残す | 片付けの結果（`rec`）の `items`（`kind` が `held_fix`・`result` が `kept`） | 次の片付けで再び確かめる |
| `_drop_delivered` | PR がマージされていない | 開いている・マージせずに閉じた | `pulls` の状態 | 書き換えられる git ref しか根拠が無いので消さずに残す | 片付けの結果（`rec`）の `items`（`kind` が `held_fix`・`result` が `kept`） | マージの後の片付けで確かめる。閉じた PR は、下の「届いていない bundle」と同じく利用者に問う |
| `_drop_delivered` | 届いていない bundle | 直しがまだ PR に無い | `git merge-base --is-ancestor` | 消さずに残し、記録に PR の番号と確認の id を載せる（データの削除は人の承認が必要である。共通原則の C4） | 片付けの結果 | conductor が利用者に問い、利用者が捨ててよいと答えたときだけ、`ndf worktree merged --discard-held <PR 番号>:<確認の id>` で消す。問い方と入口は上の「届いていない直しを捨てる手順」 |

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| 確認の記録の名前 | 表の行 | `contracts/domains/ndf-files.json` | `reading-held/<owner>__<name>/<ゲート>-<PR の番号>/<確認の id>/record.json` |
| 詳細のファイルの名前 | 表の行 | `contracts/domains/ndf-files.json` | `reading-held/<owner>__<name>/<ゲート>-<PR の番号>/<確認の id>/outside-paths.json` |
| bundle の名前 | 表の行 | `contracts/domains/ndf-files.json` | `reading-held/<owner>__<name>/<ゲート>-<PR の番号>/<確認の id>/fixes.bundle` |
| ロックを取る処理の排他のファイルの名前 | 表の行 | `contracts/domains/ndf-files.json` | `reading-index-locks/<owner>__<name>/<インデックスの絶対パスの SHA-256>.lock` |
| ロックの所有の記録の名前 | 表の行 | `contracts/domains/ndf-files.json` | `reading-index-locks/<owner>__<name>/<確認の id>.json` |

名前を表に置くのは、書く側（`held_fix.py`）と探す側（`merged.py`）が別の層にあり、どちらも同じ名前の形を読むためである（同じ事実を 2 か所の定数に持たない）。

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `_held_bundles`・`_drop_delivered` | `merged._material_copies`・`_drop_closed_copies` | `grep -n "def _material_copies\|def _drop_closed_copies" domains/worktree/merged.py` | 表から名前を引いて探す形と、PR ごとに片付ける形を同じにする。届いたかを git で確かめる点が違うので別の関数にする |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `reading_flags` | 行のコミットにマージを重ねた head を設計のレビューが読んだとき、`--reviewed` がその head | 戻した記録が無ければ今と同じく空 | レビューの結果が古い形なら `--reviewed` を渡さず、PR の head が行のコミットと同じでも `review_resolved` が書かれない |
| `open_review_again` の解消 | `review_resolved` の後、bundle も詳細のファイルも無ければ確認の記録が消える。巻き戻しで `--state-dir` が変わっても、行の確認の id の記録を見つける | bundle か詳細のファイルが残っていれば、`review_resolved` の後も確認の記録が残る（push の後の bundle は PR のマージまで残る）。`open_review_again` が `outputs.review_again`（直したバージョンのレビューへ戻す結果）を返した時点では、まだ消えない | `--reviewed` が行のコミットを含まなければ解消しない |
| `drop_files` の時点 | すべての宛先が行のコミットを含んでも bundle は消えない（止まる時点の push と `retry` の両方）。`review_resolved` の後も bundle があれば確認の記録は残る | 決定 1 の手順 4 と 5 の間で止まった回は記録を消さずに補完へ進む。範囲の外の変更が無く、コミットの前に止まった後に利用者が直しを捨てた回は、次の確認の `_resume_fix` が「どれにも当たらない」に当たった時点で記録が消える | PR の番号の違う 3 種のファイルを消さない。作業場所の違う確認の記録と詳細のファイルも消さない。確認の `--state-dir` を利用者が直接指定しても、工程の保存先と同じパスを指定しても、その中のファイルは消さない |
| `_drop_delivered` | マージ済みで、取得した今のマージ先が含む bundle と記録を消す。`git fetch` は 1 回。明示した PR にも承認資料のコピーにも無い PR の bundle も、`spare` で照会されて消える | 開いている PR の head のブランチが bundle のコミットを含んでいても消さない | 届いていない bundle を消さず、結果に PR の番号と確認の id を載せる。手元のリモート追跡の git ref だけが bundle のコミットを含み、取得したマージ先が含まないときは消さない |
| `discard_held` | 指定した PR の番号と確認の id の bundle と確認の記録だけが消える | 同じ PR のほかの確認の id の bundle は残る | 指定と一致する記録が無ければ何も消さず、理由を返す |
| `_drop_stale_records` | 作業場所を消した後、bundle の無い確認の記録と詳細のファイルが消える（公開前の検査で保留した回を含む）。確認の記録が無く詳細のファイルだけがある確認（`--gate release` の回）も消える | 作業場所が残っている記録と詳細のファイルは消さない | bundle のある記録は消さない |
