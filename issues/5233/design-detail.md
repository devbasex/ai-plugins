# NDF のコード: ファイルの安全な読み取りを 1 か所にまとめ、名前を変えて隠したコピーを copy-dup が数えるようにする詳細設計（#5233）

元の設計書: [design.md](./design.md)。この詳細設計では、設計書の構成要素を、ファイルと関数の粒度へ下ろす。新設する関数が 2 つ以上ある（`open_regular`・`read_regular` ほか）ので、設計書とは別のファイルにした。

## モジュールマップ

`*` は新設するファイルである。パスは `plugins/ndf/` からの相対で書く。NDF のコードは「子」と呼ぶまとまりに分かれている。子の一覧は子の表（`checks/children.json`）に 1 子 1 行で書かれ、各行には、その子が持つパッケージ（`packages`）と、依存してよい子（`needs`）が載っている。X0 は今もある子で、パッケージを持つほかのすべての子から import してよい。この設計では、X0 に `ndf.safe_read` を足す（設計書の決定 1）。

```text
.ndf/review.json                            # ai-plugins の宣言。copy_dup を足す
plugins/ndf/
├── agents/worker.md
├── contracts/data/review-criteria.json
├── contracts/schemas/ndf-settings/review.schema.json
├── docs/contracts/ndf-settings.md
├── src/ndf/
│   ├── safe_read.py *                      # X0。標準ライブラリだけを読む
│   ├── adapters/{git,launch_candidates}.py
│   ├── core/places.py
│   ├── core/worker.py                      # ndf worker run の規則文（WORK_RULES）
│   ├── core/route/lint_secret.py
│   ├── domains/entry/legacy.py
│   ├── domains/records/{cli,issues_ask,issues_files,issues_migrate_park,issues_quarantine,issues_replace}.py
│   ├── domains/relay/{account_dir,account_files,account_relogin,account_sync,key_helper}.py
│   ├── domains/release/record_share.py
│   ├── core/converge/worktree.py
│   ├── domains/crossreview/{criteria_decide,drive,fixer,reviewed_pr,threads}.py
│   ├── progress/recover.py
│   └── checks/{copy_dup,child_deps,run}.py・{rules,ratchet,children}.json・README.md
└── tests/
    ├── test_safe_read.py *
    ├── checks/{test_copy_dup,test_child_deps}.py
    └── domains/crossreview/test_crossreview_criteria.py
```

依存の向き: この設計で寄せた後の向きは、17 ファイルの呼び出し元（`adapters`・`core`・`domains`・`progress`）から `ndf.safe_read` への一方向になる。`ndf.safe_read` は `os`・`stat`・`errno` だけを import し、NDF のモジュールを import しないので、循環依存はできない。検査（`ndf.checks`）の側の変更は `copy_dup` → `model` の今の向きのままで、`run` が `copy_dup` の新しい規則を登録する。cross-review の側は `drive` → `criteria_decide` → `review-criteria.json` と、`fixer` → `criteria_decide`、`settings` → `criteria_decide`、`reviewed_pr` → `worktree` の今の向きに、`fixer` → `reviewed_pr` が加わる。どちらも上の層から下の層か同じ子の中への向きで、輪はできない（cross-review の側は README を開かない）。宣言の型と例外は `criteria_decide` に置き、`ndf.contracts` には置かないので、`ndf.contracts` が cross-review を読む向きも生じない。

分け方の理由: 置き場は決定 1、関数を 2 つに分けることは決定 2 による。`copy-dup-body` は、`copy-dup` と同じファイル `checks/copy_dup.py` に置く。`copy-dup` と同じく最上位の関数を集め、同じ `Finding` の形で返すためである。規則ごとにファイルを分けると、最上位の関数の集め方が 2 か所に分かれる。修正担当は、cross-review がレビューの指摘を直させるために起動する AI である。修正担当への指示には、条件に合うときだけ足す項目がある。今ある項目 `requirements_copy` は、PR の差分に要求仕様書があるときだけ要求仕様書の扱いを指示に足す項目で、足すかどうかを `drive` が差分から決めている。この設計で足す README を読む項目は、差分ではなく、プロジェクトが `.ndf/review.json` の `copy_dup` で読み取り先を宣言したかで `fixer` が決める（決定 7。差分で決めない理由は「修正担当への項目を足す条件」）。

| パス | 種類 | 役割 1 文 | 依存する先 | クラスまたはモジュール | メソッドと最上位の関数 |
| --- | --- | --- | --- | --- | --- |
| `src/ndf/safe_read.py` | 新設 | リンクをたどらず・FIFO で待たず、通常のファイルだけを読み取りで開く | `os`・`stat`・`errno` | モジュール `ndf.safe_read` | `open_regular`・`read_regular`・`_open_checked`（新設） |
| `src/ndf/adapters/launch_candidates.py` | 変更 | 承認の候補と反映先を、開いた記述子で確かめて読む | `ndf.safe_read` | モジュール | `_read_opened_regular`（変更） |
| `src/ndf/core/places.py` | 変更 | チェックアウトの識別を読む | `ndf.safe_read` | モジュール | `read_checkout_id`（変更） |
| `src/ndf/core/route/lint_secret.py` | 変更 | HMAC のキーを読む | `ndf.safe_read` | モジュール | `_read_secret`（変更） |
| `src/ndf/domains/entry/legacy.py` | 変更 | 旧い入口のファイルを読む | `ndf.safe_read` | モジュール | `_read_nofollow`（変更） |
| `src/ndf/domains/records/cli.py` | 変更 | 置き換え先の既存のファイルを確かめる | `ndf.safe_read` | モジュール | `_existing_refusal`（変更） |
| `src/ndf/domains/records/issues_ask.py` | 変更 | 拒否のキーの秘密の値を読む | `ndf.safe_read` | モジュール | `refusal_secret`（変更） |
| `src/ndf/domains/records/issues_files.py` | 変更 | 作業場所の中のファイルを読む | `ndf.safe_read` | モジュール | `file_bytes`（変更） |
| `src/ndf/domains/records/issues_migrate_park.py` | 変更 | 承認した版のファイルかを確かめる | `ndf.safe_read` | モジュール | `approved_leaf`（変更） |
| `src/ndf/domains/records/issues_quarantine.py` | 変更 | 退避したファイルのハッシュを取る | `ndf.safe_read` | モジュール | `read_digest`（変更） |
| `src/ndf/domains/records/issues_replace.py` | 変更 | 置き換える前のファイルの状態と中身を読む | `ndf.safe_read` | モジュール | `_leaf_state`（変更） |
| `src/ndf/domains/relay/account_dir.py` | 変更 | 固定したアカウントの設定を読む | `ndf.safe_read` | モジュール | `_read_fixed`（変更） |
| `src/ndf/domains/relay/account_files.py` | 変更 | 固定したファイルを記述子で開く | `ndf.safe_read` | モジュール | `_open_fixed`（変更） |
| `src/ndf/domains/relay/account_relogin.py` | 変更 | ログインした設定から組織の ID を読む | `ndf.safe_read` | モジュール | `login_org`（変更） |
| `src/ndf/domains/relay/account_sync.py` | 変更 | 同期する設定ファイルを開く | `ndf.safe_read` | モジュール | `_open_side`・`_plain`（変更） |
| `src/ndf/domains/relay/key_helper.py` | 変更 | 鍵の記録・設定のハッシュ・固定のファイルを読む | `ndf.safe_read` | モジュール | `_read`・`file_sha`・`read_pin`（変更） |
| `src/ndf/domains/release/record_share.py` | 変更 | 共有した記録を読む | `ndf.safe_read` | モジュール | `_read_regular`（変更） |
| `src/ndf/progress/recover.py` | 変更 | レビューの設定 `review.json` を読む | `ndf.safe_read` | モジュール | `_read_at`（変更） |
| `src/ndf/checks/copy_dup.py` | 変更 | 名前の一致に加え、本体の一致でコピーを数える。残すと決めた関数を両方の規則で数えない | `ast`・`ndf.checks.model` | モジュール | `BODY_RULE`・`normalized_body`・`same_bodies`・`check_body`・`verified_kept`・`_Renamer`・`_key`（新設）・`check`・`_findings`（変更） |
| `src/ndf/checks/run.py` | 変更 | 新しい規則をラチェットの規則として登録する。指摘のファイルが変更したファイルに無くても、元の関数のファイル（`related`）が変更したファイルにあれば、その指摘を残す | `ndf.checks.copy_dup` | モジュール | `RATCHETED`・`ratcheted`（変更） |
| `src/ndf/checks/model.py` | 変更 | 指摘に元の関数のファイルを持たせ、新しい設定値を確かめる | 無し | モジュール | `Finding`・`load_rules`（変更） |
| `src/ndf/checks/rules.json` | 変更 | 比べる本体の最小のノードの数と、共通にせず残す関数の一覧を持つ | 無し | 設定 | `copy_dup.min_body_nodes`・`copy_dup.kept`（新設） |
| `src/ndf/checks/ratchet.json` | 変更 | `copy-dup-body` の基準の最初の行と、下げた `copy-dup` の基準を持つ | 無し | 設定 | `rules.copy-dup-body`（新設）・`rules.copy-dup`（変更） |
| `src/ndf/checks/child_deps.py` | 変更 | 表のすべての子について `needs` の輪を見つけ、その閉包を既存の検査でも使う | `ndf.checks.model` | モジュール | `check`・`import_findings`・`_reach`・`plan_findings`・`_table_findings`（変更）・`_every_closure`（新設） |
| `src/ndf/checks/children.json` | 変更 | X0 に `ndf.safe_read` を足し、`summary` に実装の PR で足せる変更を書く | 無し | 設定 | X0 の `packages`・`summary`（変更） |
| `src/ndf/checks/README.md` | 変更 | copy-dup の指摘の直し方と、子の表の変更の条件の正本 | 無し | 文書 | 「コピーで生まれた重複の規則」・「子の表の規則」（変更） |
| `contracts/data/review-criteria.json` | 変更 | 修正担当に README を読ませる項目の文を持つ | 無し | 設定 | `document.copy_dup`（新設） |
| `contracts/schemas/ndf-settings/review.schema.json`・`docs/contracts/ndf-settings.md` | 変更 | `.ndf/review.json` の新しいキー `copy_dup` の形と意味を決める | 無し | 設定・文書 | `copy_dup`（新設） |
| `.ndf/review.json`（リポジトリの根） | 変更 | ai-plugins が、修正担当に読ませる README とその節の見出しと、修正担当が変えるとその節を読む対象のパス（`code`）を宣言する（共通原則 C7 に当たる設定の変更） | 無し | 設定 | `copy_dup`（新設） |
| `src/ndf/adapters/git_remote.py` | 変更 | 照合のための取得（`probe`）を選べるようにする。`probe` では `--porcelain` を使わず、`ls-remote` と SHA を指定した取得で、`FETCH_HEAD` を書かず、自動メンテナンス・コミットグラフの生成・サブモジュールの取得・bundle の取得を起こさず、転送に従わない | `git` | モジュール | `fetch_ref`（変更） |
| `src/ndf/domains/crossreview/criteria_decide.py` | 変更 | 宣言の型と検証、修正担当への項目の文を返す。形の誤りは今の `ReviewDeclInvalid` で返す | `review-criteria.json` | モジュール | `CopyDupDecl`・`copy_dup_of`・`fixer_copy_dup`（新設） |
| `src/ndf/domains/crossreview/threads.py` | 変更 | 修正担当を起動するときに、PR の今のマージ先を GitHub から読む | 無し | モジュール | `Reader.current_base`（新設） |
| `src/ndf/domains/crossreview/reviewed_pr.py` | 変更 | 修正担当を起動するときに、取得元と通信を確かめ、確かめたリモートから PR の今のマージ先を取得し、取得したコミットを返す | `git`・`git_remote` | モジュール | `readme_source_ok`（新設） |
| `src/ndf/adapters/git.py` | 変更 | URL を読んだ場で取得元（URL を持たない `RemoteSource`）を作り、通信の相手の検証が有効か（リモートヘルパーの設定が無いかを含む）を確かめる。部分クローンで、指定した 1 つのファイルの本文だけを手元にそろえる | 無し | モジュール | `RemoteSource`・`source_of_url`・`Git.remote_source`・`transport_verified`・`ensure_blob`（新設）・`Git.remote_repo`・`Git.fetch_reported`・`Git.fetch_commits`（変更） |
| `src/ndf/domains/crossreview/drive.py` | 変更 | README の確かめに使う値と、PR を読む `Reader` を起動の中で残す（README は開かず、確かめもしない） | `threads` | モジュール | `_Run.readme_checked`・`_Run.readme_declared`・`_Run.readme_branch`・`_Run.readme_commit`・`_Run.readme_decl`・`_Run.pr_reader`（新設）・`_drive_rounds`（変更） |
| `src/ndf/domains/crossreview/fixer.py` | 変更 | 修正担当を起動するときに、MVV のスナップショットのコミットの宣言を読み、宣言があれば PR の今のマージ先と取得元を確かめ、指示へ項目を足す | `criteria_decide`・`reviewed_pr` | モジュール | `_commit_decl`・`_readme_commit`（新設）・`_fix_prompt`（変更）。`FixRun` に `_Run` の確かめの値（`readme_checked`・`readme_declared`・`readme_branch`・`readme_commit`・`readme_decl`・`pr_reader`）を読み書きする項目を足す |
| `agents/worker.md` | 変更 | supervisor が起動する worker に、どのプロジェクトにも当てはまる指示だけを渡す（copy-dup の関数の指摘を、中身が同じ関数の改名で通さず、共通にできなければ `gate` で返す。外から呼ばれている名前は変えない）。README は読ませない。この指示の正本で、段落を印の 2 行で囲む | 無し | 文書 | 「守る規則」（変更） |
| `src/ndf/core/worker.py` | 変更 | プランから起動する worker（`ndf answer work` → `ndf worker run`）に、上の行の印の間の文を、起動のたびに `agents/worker.md` から読んで規則文として渡す。文そのものは持たない | 無し | モジュール | `COPY_DUP_BEGIN`・`COPY_DUP_END`・`copy_dup_rule`（新設）・`system_prompt`（変更） |
| `tests/test_safe_read.py` | 新設 | `safe_read` の 2 つの関数を縛る | `ndf.safe_read` | テスト | — |
| `tests/checks/test_copy_dup.py`・`tests/checks/test_child_deps.py`・`tests/domains/crossreview/test_crossreview_criteria.py`・`tests/domains/release/test_release_record_unversioned.py` | 変更 | 新しい規則・輪の検出・指示の条件・共有の記録の壊れた UTF-8 を縛る | 各モジュール | テスト | — |

`contracts/worker_paths.py` は変えない（決定 5）。

## 共有モジュール `ndf.safe_read`

満たす決定: 決定 1・2、受け入れ条件 1・3・4・5

分け方の理由: 外へ出す関数は決定 2 のとおり `open_regular` と `read_regular` の 2 つにする。安全に開く処理は内部の関数 `_open_checked` だけが持ち、開いた記述子と、開いた直後に取った状態の組を返す。2 つの外の関数はどちらもこれを呼ぶ。`read_regular` が返す状態は、読み取りの前に取った状態でなければならない（設計書の「状態を取る時点」）。`read_regular` を「`open_regular` で開いてから、もう一度 `fstat` を取る」形で作ると、種類の確認と返す状態が別々の `fstat` から来る。2 回の `fstat` の間に別の手がファイルを書き換えると、通常のファイルと確かめた時点の状態と、返す状態が別の版のものになる。なお、2 回目の `fstat` を読む前に取る限り、テスト設計の「5（状態の時点）」はこの形でも通る（読み取り位置が 0 の間の `fstat` は、差し替えた関数が本当の状態を返すため）。「5（状態の時点）」が縛るのは状態を読む前に取ることだけで、`fstat` を 1 回にすることは縛らない。`_open_checked` の 1 回の `fstat` を、種類の確認と返す状態の両方に使えば、どちらの関数も同じ 1 回の `fstat` に頼れる。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `open_regular` | `src/ndf/safe_read.py` | 新設 | `open_regular(path: str \| os.PathLike[str], *, dir_fd: int \| None = None, follow_links: bool = False) -> int` | 通常のファイルを読み取りで開き、記述子を返す。開けなければ `OSError` を送出する |
| `read_regular` | `src/ndf/safe_read.py` | 新設 | `read_regular(path: str \| os.PathLike[str], *, dir_fd: int \| None = None) -> tuple[bytes, os.stat_result] \| None` | 通常のファイルの中身と、読む前の状態を返す。読めなければ `None` を返す |
| `_open_checked` | `src/ndf/safe_read.py` | 新設 | `_open_checked(path: str \| os.PathLike[str], dir_fd: int \| None, follow_links: bool) -> tuple[int, os.stat_result]` | `O_RDONLY \| O_NONBLOCK \| O_CLOEXEC` に、`follow_links` が偽なら `O_NOFOLLOW` を足して開く。記述子を `fstat` して、通常のファイルでなければ閉じてから `EINVAL` を送出する |

詳細設計で決めたシグネチャの理由は次のとおりである。

- `dir_fd`・`follow_links` はキーワード専用にした。どちらも省くことが多く、位置で渡すと `open_regular(name, fd)` の `fd` がどちらの引数か読み手に分からないためである
- `read_regular` には `follow_links` を置かない。`follow_links` を真にしてよいのは、反映先を読む `launch_candidates` の 1 か所だけである（設計書の「リンクをたどる例外」）。その呼び出し元は、読む前後の状態の照合を自分の側に残すため `open_regular` を使う。`read_regular` に置くと、使う呼び出し元の無い引数が残り、反映先以外でリンクをたどる経路が開く
- `read_regular` の返り値は、新しい型を作らず `tuple[bytes, os.stat_result]` にした。返す要素が 2 つだけで、呼び出し元はすぐに分解して自分の型（`legacy._Read` など）へ詰め替えるためである
- `path` に `str | os.PathLike[str]` を受ける。呼び出し元は、`Path` を渡すもの（`record_share` など）と、`dir_fd` の中の名前を `str` で渡すもの（`recover` など）がある

- `open_regular`
  - 事前条件: `dir_fd` を渡すときは、呼び出し元が開いたディレクトリの記述子で、`path` はその中の名前である
  - 事後条件: 返した記述子は、通常のファイルを指し、読み取りだけで開いている。持ち主は呼び出し元で、呼び出し元が閉じる。送出したときは、開いた記述子はすべて閉じている
  - 副作用: ファイルを開く（記述子を 1 つ作る）
- `read_regular`
  - 事後条件: 返したときも `None` のときも、開いた記述子はすべて閉じている
  - 副作用: ファイルを開いて読み、閉じる

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_open_checked`・`open_regular` | 無い | パスにファイルが無い | `os.open` | `FileNotFoundError` を呼び出し元へ返す | 無し（呼び出し元が決める） | 記述子は作られない。再実行できる |
| `_open_checked`・`open_regular` | 最後の要素がリンク | `O_NOFOLLOW` | `os.open` | `errno` が `ELOOP` の `OSError` を呼び出し元へ返す | 無し（呼び出し元が決める） | 記述子は作られない |
| `_open_checked`・`open_regular` | 通常のファイルでない | FIFO・ディレクトリ・デバイス | 開いた記述子の `fstat` の後の `S_ISREG` | 記述子を閉じてから、`errno` が `EINVAL` の `OSError` を呼び出し元へ返す | 無し（呼び出し元が決める） | 記述子は閉じてある |
| `_open_checked`・`open_regular` | 開けない・状態を取れない | 権限・`fstat` の失敗など | `os.open`・`os.fstat` | `fstat` の失敗では記述子を閉じてから、その `OSError` を呼び出し元へ返す | 無し（呼び出し元が決める） | 記述子は閉じてある |
| `read_regular` | 上の 4 つのどれか | 同上 | `_open_checked` | `None` を返す | 無し | 記述子は閉じてある |
| `read_regular` | 読む途中の失敗 | I/O の失敗 | 読み取り | 記述子を閉じて `None` を返す | 無し | 記述子は閉じてある |

`EINVAL` の `OSError` には、`strerror` に「通常のファイルでない」、`filename` に渡されたパスを入れる。呼び出し元の既存の文（`launch_candidates` の「普通のファイルでない」など）と同じく、ログに出たときに原因が分かるためである。

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `_FLAGS` | 定数 | `src/ndf/safe_read.py` | `os.O_RDONLY \| os.O_NONBLOCK \| os.O_CLOEXEC`。`follow_links` が偽のときに `os.O_NOFOLLOW` を足す |

`O_NONBLOCK` は、通常のファイルの読み取りには効かない（設計書の STD1）。そのため、開いた後に外さない。

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `open_regular`・`_open_checked` | `contracts/worker_paths.py` の `_open_file` | `git grep -n O_NONBLOCK -- plugins/ndf/src/ndf/contracts` | 使えない。種類名つきの `EntryUnsafe` を返し、所有者・ACL の検査と一体である（決定 5） |
| `open_regular`・`read_regular` | `pathlib.Path.read_bytes`・`open()` | 標準ライブラリの仕様（設計書の LIB2） | 使えない。`O_NOFOLLOW`・`O_NONBLOCK` を指定できない |
| `read_regular` | `domains/entry/legacy.py` の `_read_nofollow`、`domains/release/record_share.py` の `_read_regular` | `git grep -n "def _read" -- plugins/ndf/src/ndf` | 使えない。どちらもこの変更で寄せる側のコピーで、上の層（`domains`）にあるので X0 から読めない |

### 単体テストの観点

テストはどれも、実時間の待ちと子のプロセスを使わない（テスト設計の 3〜5）。

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `open_regular` | 通常のファイルで、読める記述子を返す。`dir_fd` を渡すと、その中の名前で開く | 空のファイルを開ける | リンクで `ELOOP`。FIFO（書き込む側の端を同じプロセスで先に開いておく）とディレクトリで `EINVAL`。どちらも、開いている記述子の数は呼ぶ前と同じ。無いと `FileNotFoundError`。`os.open` を差し替えて、渡すフラグに `O_NOFOLLOW` と `O_NONBLOCK` があることを確かめる。`follow_links=True` ではリンク先の通常のファイルを開き、FIFO は `EINVAL` |
| `read_regular` | 中身と状態を返す。返す状態が読み取りの前のものであることは、呼ばれた回数でなく記述子の読み取り位置で確かめる。`os.fstat` を差し替え、渡された記述子の読み取り位置（`os.lseek(fd, 0, os.SEEK_CUR)`）が 0 なら本当の状態を、0 より先へ進んでいれば更新時刻を変えた状態を返す。返す状態の更新時刻が本当の状態と同じであることを確かめる。中身が空でないファイルで試す。こうすると、読み取りの後にだけ `fstat` を 1 回呼ぶ実装も、読み取りの後に取り直す実装も落ちる | 空のファイルで `(b"", 状態)` | リンク・FIFO・ディレクトリ・無いファイルで `None`。読み取りを差し替えて `OSError` を出させると `None` で、記述子が閉じている |

## 17 ファイルの呼び出し元

満たす決定: 決定 2、受け入れ条件 2・6

分け方の理由: 設計書の「呼び出し元ごとの割り当て」の規則に照らして割り当てた。`read_regular` を使うのは、今の関数が、無い・リンク・通常でない・開けない・読む途中の失敗を、すべて同じ「読めない」にまとめている呼び出し元だけである。次のどれかに当たる呼び出し元は `open_regular` を使う。失敗の種類を 1 つでも区別する。例外を送出する。理由の文を返す。設計書で割り当てが決まっていなかった 6 ファイルは、次の理由で決めた。あわせて、決定 2 の表にある `account_sync` の `_plain` の扱いも書く。

- `legacy`・`record_share` は、読む途中の失敗も含めてすべて同じ値（`None`）にまとめているので、`read_regular` を使う
- `account_relogin` の `login_org` は、すべての失敗を空の文字列にまとめるが、`open_regular` を使う。これまで `login_org` は、ハードリンク（リンク数が 1 でないファイル）を、中身を読む前に拒否している。`read_regular` は中身を読み終えてから状態を返すので、呼び出し元がリンク数を確かめる時点では、拒否するはずの認証の設定がすでにプロセスに読み込まれている。`open_regular` で開き、同じ記述子でリンク数が 1 であることを確かめてから読む
- `issues_files`・`issues_migrate_park`・`issues_quarantine` は、開けないときは `None` を返すが、読む途中の `OSError` はそのまま送出している。`read_regular` にすると、この送出が `None` に変わるので、`open_regular` を使う
- `account_sync` の `_plain` は、すべての失敗を `None` にまとめるが、`open_regular` を使う。中身の解き方を、同じファイルの `_load`（記述子を受けて JSON を解く）と共有したままにするためである。`_open_side` は記述子を保持するので、設計書の決定 2 のとおり `open_regular` を使う

### 関数の仕様

どの関数も、シグネチャは変えない。変えるのは、開く処理と種類の確認を `safe_read` の呼び出しに替えることだけである。失敗の返し方は今と同じに保つ。関数ごとの返し方は、下の「異常系の処理」の表にある。

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `_read_opened_regular` | `src/ndf/adapters/launch_candidates.py` | 変更 | 変えない | 親を今のまま開き、`open_regular(path.name, dir_fd=folder, follow_links=not strict)` で開く。読む前後の状態の照合は残す |
| `read_checkout_id` | `src/ndf/core/places.py` | 変更 | 変えない | `open_regular` で開き、64 バイトだけ読む |
| `_read_secret` | `src/ndf/core/route/lint_secret.py` | 変更 | 変えない | `open_regular` で開き、決めたバイト数だけ読み、所有者とモードを確かめる |
| `_read_nofollow` | `src/ndf/domains/entry/legacy.py` | 変更 | 変えない | `read_regular(path, dir_fd=dir_fd)` の結果を `_Read` へ詰め替える |
| `_existing_refusal` | `src/ndf/domains/records/cli.py` | 変更 | 変えない | `open_regular(dest.name, dir_fd=dfd)` で開き、失敗の種類ごとに今の理由の文を返す |
| `refusal_secret` | `src/ndf/domains/records/issues_ask.py` | 変更 | 変えない | `open_regular` で開き、決めたバイト数だけ読む |
| `file_bytes` | `src/ndf/domains/records/issues_files.py` | 変更 | 変えない | 親を今のまま開き、`open_regular(parts[-1], dir_fd=parent)` で開いて読む |
| `approved_leaf` | `src/ndf/domains/records/issues_migrate_park.py` | 変更 | 変えない | `open_regular(name, dir_fd=wd.fd)` で開き、中身のハッシュを照合する |
| `read_digest` | `src/ndf/domains/records/issues_quarantine.py` | 変更 | 変えない | `open_regular(name, dir_fd=wd.fd)` で開き、ハッシュと状態を返す |
| `_leaf_state` | `src/ndf/domains/records/issues_replace.py` | 変更 | 変えない | `open_regular(name, dir_fd=parent)` で開き、状態と中身を返す |
| `_read_fixed` | `src/ndf/domains/relay/account_dir.py` | 変更 | 変えない | `open_regular` で開き、実体の一致を確かめて JSON を読む |
| `_open_fixed` | `src/ndf/domains/relay/account_files.py` | 変更 | 変えない | `open_regular(name, dir_fd=d)` で開き、リンク数と実体の一致を確かめる |
| `login_org` | `src/ndf/domains/relay/account_relogin.py` | 変更 | 変えない | `open_regular` で開き、同じ記述子でリンク数が 1 であることを確かめてから読み、組織の ID を取り出す。リンク数が 1 でなければ読まずに空の文字列を返す |
| `_open_side`・`_plain` | `src/ndf/domains/relay/account_sync.py` | 変更 | 変えない | `open_regular` で開く。`_open_side` は実体を確かめて権限を絞り、`_plain` は `_load` に渡す |
| `_read`・`file_sha`・`read_pin` | `src/ndf/domains/relay/key_helper.py` | 変更 | 変えない | `open_regular` で開く。`file_sha` は今のまま `os.path.realpath` で解決したパスを渡す |
| `_read_regular` | `src/ndf/domains/release/record_share.py` | 変更 | 変えない | `read_regular` で読み、UTF-8 として解く。`read_regular` はバイト列を返し、解く処理を持たない。そのため、解けないときの `ValueError`（`UnicodeDecodeError`）を捕まえて `None` を返す処理は、この関数に残す |
| `_read_at` | `src/ndf/progress/recover.py` | 変更 | 変えない | `open_regular(REVIEW_NAME, dir_fd=dir_fd)` で開いて読む |

### 異常系の処理

「通常でない」の列は、`safe_read` が `EINVAL` で知らせる場合である。これまでは、FIFO を渡すと、開く時点で書き込む側を待って戻らない呼び出し元が 6 ファイルあった（`lint_secret`・`key_helper`・`account_dir`・`places`・`issues_ask`・`recover`）。この変更の後は、どの呼び出し元も待たずに下の扱いになる（設計書の「壊れうる箇所 2」）。下の `_read_fixed` の意図した変更を除き、どれも利用者に見える出力と終了コードは変えない。後始末は記述子を閉じることだけである。

| 関数 | 無い | リンク・開けない | 通常でない（`EINVAL`） | 読む途中の失敗 |
| --- | --- | --- | --- | --- |
| `_read_opened_regular` | `FileNotFoundError` を送出 | `OSError` を送出 | `OSError`（`EINVAL`）を送出（今と同じ `errno`） | `OSError` を送出。前後の状態が違えば `EAGAIN` |
| `read_checkout_id` | `lexists` で先に `None` | `PlaceError` | `PlaceError` | `PlaceError` |
| `_read_secret` | `None` | `None` | `None` | 送出（今のまま） |
| `_read_nofollow` | `None` | `None` | `None` | `None` |
| `_existing_refusal` | `None`（置き換えてよい） | 「シンボリックリンクか開けないファイル」の文 | 「通常ファイルでない」の文（`errno` で分ける） | 中身が解けないものとして「前の検査結果でない」の文 |
| `refusal_secret` | 作ってから読む | `AskError` | `AskError` | `AskError` |
| `file_bytes`・`approved_leaf`・`read_digest` | `None` | `None` | `None` | 送出（今のまま） |
| `_leaf_state` | `None` | 送出 | `OSError`（`EINVAL`）を送出 | 送出 |
| `_read_fixed` | 記録した実体があれば `_Outside`、無ければ `None` | リンクは `_Outside`、ほかは `...` | `_Outside` | `...` |
| `_open_fixed` | `None` | 権限の失敗は `denied`、ほかは `None` | `None` | 読まない |
| `login_org` | 空の文字列 | 空の文字列 | 空の文字列 | 空の文字列 |
| `_open_side` | 記録した実体が無ければ `None`、あれば `_Lost` | `_Lost` | `_Lost` | 読まない |
| `_plain` | `None` | `None` | `None` | `None`（`_load`） |
| `_read` | `FileNotFoundError` | `ValueError` | `ValueError` | `ValueError` |
| `file_sha` | `view_sha({})` | `None` | `None` | `None`（設計書の `file_sha` の表） |
| `read_pin` | `None` | `None` | `None` | `None` |
| `_read_regular`（`record_share`） | `None` | `None` | `None` | `None`。UTF-8 として解けない中身も `None`（解く処理と `ValueError` の捕捉は呼び出し元に残す） |
| `_read_at` | `None` | リンクは `Blocked`（`linked`）、ほかは送出 | 送出 | 送出 |

表の `...` は、`_read_fixed` が「壊れた設定」を表すために返す `Ellipsis` である。

設計書の決定に無い扱いを、ここで 3 つ決めた。

- `_read_fixed` は、`EINVAL` を `ELOOP` と同じく `_Outside` にする。これは意図した振る舞いの変更である。これまで、確かめた固定のパスにディレクトリが置かれると、記述子を `os.fdopen(fd, "rb")` に渡した時点で `IsADirectoryError` が送出され、実体の照合に届かずに呼び出し元まで抜けていた。この変更では、`open_regular` が開く時点で `EINVAL` を送出するので、`errno` で分けて `_Outside` にする。分けないと「壊れた設定」の `...` になる。固定のパスに別の通常のファイルが置かれた場合は、これまでどおり実体の照合で `_Outside` になる
- `_existing_refusal` は、`EINVAL` を「通常ファイルでないので書かない」の文にする。これまで、この文は開いた後の種類の確認で返していた。`errno` で分けないと「シンボリックリンクか開けないファイル」の文に変わる
- `_leaf_state` は、通常でないときに送出する `OSError` の文が「通常のファイルでない」に変わる（これまでは `{name} が通常のファイルでない`）。呼び出し元の `_checked_leaf` は `OSError` をすべて捕まえて `False` にし、文を使わない（`domains/records/issues_replace.py`）。送出の型が同じなので、呼び出し元の振る舞いは変わらない

`_read_secret` は、これまで読んだ後に `S_ISREG` を確かめていた。`open_regular` が開く時点で確かめるので、この確認を外し、所有者とモードの確認だけを残す。

### 単体テストの観点

受け入れ条件 6 のとおり、17 ファイルの既存のテストを変えずに通す。足すのは、上の「設計書の決定に無い扱い」の 3 か所（今の返し方を保つ `_existing_refusal`・`_leaf_state` と、意図して振る舞いを変える `_read_fixed`）と、設計書のテスト設計が挙げる箇所だけである。

| 関数 | 正常 | 異常 |
| --- | --- | --- |
| `_read_opened_regular` | 既存のテストが通る | 同じ記述子で中身を読んだ後にだけ状態が変わると、`EAGAIN` の `OSError`（テスト設計の「6（前後の照合）」）。`os.fstat` は呼ばれた順番で返す値を変えず、渡された記述子の読み取り位置（`os.lseek(fd, 0, os.SEEK_CUR)`）が 0 より先へ進んでいるときだけ、更新時刻を変えた状態を返すように差し替える。寄せた後は `_open_checked` の `fstat` が増えるが、読む前の呼び出しはどれも本当の状態を受け取るので、前後の照合を残した実装では通り、照合を外すと落ちる。中身が空でないファイルで試す |
| `_read_fixed` | 既存のテストが通る | 固定のパスを、記録した実体と違う別の通常のファイルに置き換えると `_Outside`（寄せる前から成り立つ）。固定のパスにディレクトリを置くと `_Outside`（寄せた後だけ成り立つ。上の「設計書の決定に無い扱い」の意図した変更） |
| `_existing_refusal` | 既存のテストが通る | 置き換え先にディレクトリを置くと「通常ファイルでない」の文（文の照合はせず、リンクの場合と違う値になることを確かめる） |
| `_leaf_state` | 既存のテストが通る | 置き換える前のパスに通常のファイルでないもの（ディレクトリなど）を置くと `OSError` を送出し、呼び出し元の `_checked_leaf` が `False` を返す（上の「設計書の決定に無い扱い」） |
| `_read_regular`（`record_share`） | 既存のテストが通る | UTF-8 として解けないバイト列（`b"\xff\xfe"` など）を書いた共有の記録で、例外を送出せず `None`。解く処理の `ValueError` の捕捉を外すと落ちる |
| `file_sha` | 既存の `test_i9_a_symlinked_user_settings_passes_the_helper_and_the_gate` が通る | 無いと `view_sha({})` と同じ値。壊れた JSON・UTF-8 でない中身・桁の多すぎる整数・FIFO で `None`（テスト設計の「6（`file_sha`）」）。FIFO は、`os.open` を差し替えて FIFO のパスに渡されたフラグを記録し、`O_NONBLOCK` が無ければ本物を呼ばずに `OSError` で戻して、記録したフラグに `O_NONBLOCK` があることも確かめる（`None` だけでは、`ESPIPE` を捕まえる移行前の実装も通るため） |
| `domains/entry/place.py` の追記（変えない。`_read_nofollow` が返す読む前の状態を照合に使う。設計書の「状態を取る時点」） | 既存のテストが通る | 読んだ時と追記の直前で状態が違えば追記しない。既存のテストが無ければ足す |

## `contracts/worker_paths.py`

満たす決定: 決定 5、受け入れ条件 2

分け方の理由: 寄せない（決定 5）。所有者・ACL の検査と、種類名つきの `EntryUnsafe` を返す読み取りが一体なので、この変更では関数もテストも変えない。受け入れ条件 2 の確かめ（自分で読み取りの処理を持つのが `safe_read` と `worker_paths` だけであること）で、例外としてこのファイルが残ることをレビューが見る。

## 規則 `copy-dup-body`

満たす決定: 決定 3・4、受け入れ条件 7・8・12

分け方の理由: 処理を、1 つの関数の正規化（`normalized_body`）、ファイルをまたいだ組の集計（`same_bodies`）、検査の入口（`check_body`）の 3 つに分ける。正規化だけを 1 つの関数にすれば、テスト設計の「7（区別）」のような 2 つの関数の比べ方を、ファイルを作らずに確かめられる。名前の置き換えは、スコープを積んで走査する必要があるので、`ast.NodeTransformer` を継いだクラス `_Renamer` に閉じる（設計書の STD3）。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `BODY_RULE` | `src/ndf/checks/copy_dup.py` | 新設 | `BODY_RULE = "copy-dup-body"` | 規則の名前（定数） |
| `normalized_body` | `src/ndf/checks/copy_dup.py` | 新設 | `normalized_body(node: ast.FunctionDef \| ast.AsyncFunctionDef) -> str` | 決定 4 の正規化をした関数の構文木の文字列を返す。閾値は見ない（閾値の判定は `_shape`） |
| `_shape` | `src/ndf/checks/copy_dup.py` | 新設 | `_shape(node: ast.FunctionDef \| ast.AsyncFunctionDef) -> tuple[int, tuple[Any, ...]]` | 絞り込みの段 2。下の「比べる範囲」の走査（`_compared`）で本体を 1 回たどり、本体のノードの数と、正規化の前に候補を絞るための形（`async` かどうか・引数の種類ごとの数・本体のノードの型名の並び）を返す。名前を置き換えても形は変わらないので、正規化した文字列が同じ 2 本は必ず同じ形になる。段 1 を通った関数にだけ当てる |
| `_outline` | `src/ndf/checks/copy_dup.py` | 新設 | `_outline(node: ast.FunctionDef \| ast.AsyncFunctionDef) -> tuple[Any, ...]` | 絞り込みの段 1。`async` かどうか・引数の種類ごとの数・docstring を外した本体の直下の文の型名の並びを返す。本体の中へは降りない。直下の文の型名は、正規化で外す部分（内側の関数の注釈・docstring・デコレータ）を含まないので、比べる範囲と同じ値になる。正規化した文字列が同じ 2 本は、必ず同じ外形になる |
| `_compared` | `src/ndf/checks/copy_dup.py` | 新設 | `_compared(node: ast.FunctionDef \| ast.AsyncFunctionDef) -> Iterator[str]` | 下の「比べる範囲」のノードを先頭から深さ優先でたどり、ノードの型名を 1 つずつ返す。`_shape` のノードの数と形、`min_body_nodes` の判定は、どれもこの走査から作る |
| `_Renamer` | `src/ndf/checks/copy_dup.py` | 新設 | `class _Renamer(ast.NodeTransformer)` | 引数と局所名を、どの束縛を指すかで決まる記号へ置き換える |
| `_key` | `src/ndf/checks/copy_dup.py` | 新設 | `_key(node: ast.AST) -> str` | 置き換えた後の構文木を、Python の版によらない文字列にする（`ast.dump` は使わない） |
| `same_bodies` | `src/ndf/checks/copy_dup.py` | 新設 | `same_bodies(trees: Mapping[str, ast.Module], conf: Mapping[str, Any], kept: Mapping[tuple[str, str], tuple[int, str]]) -> list[Finding]` | 最上位の関数を、「`copy-dup-body` の費用と、正規化する関数の絞り込み」の 3 段で絞る。`_outline` の外形と `_shape` の形のそれぞれで、組が 2 つ以上のファイルと 2 種類以上の関数名にまたがるときだけ次の段へ進め、本体のノードの数が閾値以上の関数だけを正規化する。正規化した本体で組にし、2 つ以上のファイルにあり名前が 2 種類以上ある組の、元以外の関数ごとに 1 件の指摘を返す。`kept`（`verified_kept` の返り値）にある関数は、その正規化した文字列を使い、正規化し直さない |
| `check_body` | `src/ndf/checks/copy_dup.py` | 新設 | `check_body(scope: Scope, rules: dict[str, Any]) -> list[Finding]` | 製品のコードの構文木を集め、`verified_kept` で `kept` を確かめてから、その返り値を渡して `same_bodies` を当てる（`run.RATCHETED` に登録する入口） |
| `verified_kept` | `src/ndf/checks/copy_dup.py` | 新設 | `verified_kept(trees: Mapping[str, ast.Module], conf: Mapping[str, Any]) -> dict[tuple[str, str], tuple[int, str]]` | `copy_dup.kept` の各項目の関数が、そのファイルの最上位にちょうど 1 つずつあることを確かめる。`body` が `same` の項目は本体が一致することも確かめ、（パス, 名前）→（項目の番号, 正規化した文字列）の表を返す。`body` が `differs` の項目は、項目の関数どうしの正規化した文字列が互いにすべて違うことを確かめ、表の文字列を空にする（`copy-dup-body` の例外には使わない）。当たらなければ `CheckError`。`check`（`copy-dup`）と `check_body`（`copy-dup-body`）の両方が、例外を当てる前にそれぞれ呼ぶ。結果は規則の間で共有しないが、`copy-dup-body` の中では `same_bodies` に渡し、同じ関数を規則の中で 2 回正規化しない（理由は下の「`copy-dup-body` の費用と、正規化する関数の絞り込み」） |
| `check` | `src/ndf/checks/copy_dup.py` | 変更 | 変えない | 名前ごとにファイルを数える前に `verified_kept` を呼び、返った表で同じ項目のファイルをまとめる（下の「`copy-dup` の数え方」） |
| `RATCHETED` | `src/ndf/checks/run.py` | 変更 | `dict[str, Rule]` | `BODY_RULE: copy_dup.check_body` を足す |

- `normalized_body`
  - 事前条件: `node` はモジュールの最上位の関数である（入れ子の関数は対象外）
  - 事後条件: 同じソースには、`requires-python` の範囲（3.11 以上）のどの版でも同じ文字列を返す
- `_outline`
  - 事後条件: 外形は `requires-python` の範囲のどの版でも同じ。正規化した文字列が同じ 2 本の関数は、同じ外形を返す
- `_shape`
  - 事後条件: 本体のノードの数（閾値の判定）と形は、`requires-python` の範囲のどの版でも同じ。正規化した文字列が同じ 2 本の関数は、同じ形を返す（形で外した関数どうしが、正規化すれば同じだったことは無い）。形は候補を絞るためだけに使い、組は正規化した文字列で作るので、形が偶然同じでも件数は変わらない
- `_key`
  - 手順: ノードの型名と、`_fields` の順に各フィールドの名前と値を書く。値が `None` か空の list のフィールドは書かない。位置の属性（`_attributes` の `lineno` など）は書かない
  - 理由: `ast.dump` の出力は版で変わる。3.12 から関数とクラスに `type_params` のフィールドが入り、3.13 から `ast.dump` が `None` と空の list の値を既定で省く（[Python 3.11 の ast](https://docs.python.org/3.11/library/ast.html)・[Python 3.13 の ast.dump](https://docs.python.org/3.13/library/ast.html#ast.dump)）。空のフィールドを自分で省けば、3.11 に無いフィールドも、3.13 の省き方の違いも、同じ文字列になる。空でない `type_params` は 3.12 以降の構文にだけ現れ、3.11 では構文を解けないファイルとして今の検査が数えない
- `same_bodies`
  - 事後条件: 組の中の関数を（ファイル, 行）の昇順に 1 回だけ並べ、先頭を元とする。指摘は、元以外の関数のファイルと行に付け、件数は組の関数の数から 1 を引いた数にする。文には、元の関数（ファイル・行・関数名）と、直し方の正本（`checks/README.md` の「コピーで生まれた重複の規則」）を書く。指摘の `related` には、元の関数のファイルだけを入れる

指摘に元の関数を持たせるのは、通常の CI の出力から直す関数を見失わないためである。これまでの `run.ratcheted` は、基準を超えた規則の指摘のうち、変更したファイルにある指摘だけを残していた。辞書順で先頭のファイルへコピーを足すと、新しい関数が元になり、指摘は変更していない既存の関数のファイルに付く。そのため、指摘のファイルだけで選ぶと、基準を超えたという要約しか残らない。この設計では、`ratcheted` が、指摘のファイルか `related`（元のファイル）が変更したファイルにあれば、その指摘を残す。件数の数え方は変えない。

`related` と文は、元の関数だけで足りる。変更したファイルにある関数は、元か元以外のどちらかである。元以外なら、その関数自身の指摘が残る。元なら、元を指す指摘がすべて残り、その文に新しい関数の位置と名前が出る。どちらの場合も、直す関数が出力に出る。

既存の `copy-dup` の指摘にも同じ問題がある。`copy_dup._findings` は、同じ名前を持つファイルを辞書順に並べ、先頭のファイルに 1 件だけ指摘を付ける。辞書順で後に来る新しいファイルへ同名の関数を足すと、指摘は変更していない先頭のファイルに付き、`ratcheted` が外す。出力には基準を超えたという要約だけが残り、修正担当は、直す指摘が関数（`同じ名前の関数 …`）か文字列（`同じ文字列 …`）かを見分けられず、README を読む条件を決められない。そこで、`_findings` が、先頭以外のファイル（文に並べるファイルのうち指摘を付けないもの）を `related` に入れる。`_findings` は関数と文字列の両方の指摘を作る 1 か所なので、両方に同じく入れる。`ratcheted` の残す条件は `copy-dup-body` と同じで、件数の数え方と指摘の文は変えない。指摘が残れば、その文の頭で関数か文字列かが分かる。

出力の量は、組の関数の数 n に比例する（指摘が n − 1 件で、1 件ごとに自分の位置と元の位置の 2 つ）。費用が増える仕組みなので、代わりの案と比べた（Value 2「費用が増える仕組みを足すときは、その理由と代わりの案が示される」）。

| 案 | 出力に出る関数の位置の数（組の関数が n 個） | 直す関数が CI の出力に残るか | 採否 |
| --- | --- | --- | --- |
| 各指摘に元と自分だけを出す（この設計） | 2(n − 1) | 残る（上の理由） | 採る |
| 各指摘に組の全関数を出す | n(n − 1) | 残る | 採らない。直す関数を示す効果は上の案と同じで、出力が組の大きさの 2 乗で増え、CI のログを読む AI の token が増える |
| 組の全関数を組ごとに 1 回だけ要約に出し、各指摘には元と自分を出す | 3n − 2 | 残る | 採らない。要約の行は、`ratcheted` が変更ファイルで選ぶ指摘の外に出す仕組みが要る。上の案で、直す関数は既に出力に出る |
| 指摘の位置だけを出し、元を出さない | n − 1 | 辞書順で先頭のファイルへ足したときに残らない | 採らない |

| 関数 | 保存先 | 種類 | 変える中身 |
| --- | --- | --- | --- |
| `Finding` | `src/ndf/checks/model.py` | 変更 | 既定値が空の欄 `related: tuple[str, ...] = ()` を足す。`copy-dup-body` は元のファイル 1 つだけを入れる。`copy-dup` は、指摘を付けたファイル以外の、同じ名前を持つファイルを入れる（上の `_findings`）。ほかの規則は渡さないので、今の指摘は変わらない。`as_item` の出力は変えない |
| `_findings` | `src/ndf/checks/copy_dup.py` | 変更 | 指摘に、文に並べたファイルのうち指摘を付けない残りのファイルを `related` として持たせる。件数と文は変えない |
| `ratcheted` | `src/ndf/checks/run.py` | 変更 | 残す条件に「`related` のどれかが変更したファイルにある」を足す |

`same_bodies` は、`copy-dup` の `allow_names` を当てない。`allow_names` は、`check`・`main` のような入口の名前が偶然同じになることを許す設定で、名前の違う同じ本体を許す理由にはならないためである。

#### 共通にせず残す関数（`copy_dup.kept`）

設計書の「処理の流れ」で「共通にせず今の関数を残す」を選んだ関数の組は、`rules.json` の `copy_dup.kept` に、組と理由を 1 項目として載せる。載せた組は、組の中の関数どうしの重複としては数えない。載せないと、残すと決めた新しいコピーが基準を超え、通常の CI が落ち続けるためである。

許すのは、理由を確かめた組の中の重複だけである。関数を 1 本ずつ比べる対象から外す形にはしない。外す形では、例外にした関数を後から別のファイルへ別名でコピーしたとき、比べる相手が見えず、新しい重複を数えないためである。そのため、比べた後で、組の中で項目に載った関数をまとめて 1 本として数える。

| 項目 | 内容 |
| --- | --- |
| 形 | `[{"functions": [{"path": "<plugins/ndf/src/ndf/ からの相対のパス>", "name": "<最上位の関数の名前>"}, ...], "body": "same" または "differs", "reason": "<共通にしない理由>"}]`。`functions` は 2 本以上。`body` は省略でき、既定は `same`（設計書の「処理の流れ」の表）。`differs` の項目は、すべての関数が同じ名前である。既定は空の list |
| 関数の指し方 | （パス, 名前）は、そのファイルの最上位にある関数をちょうど 1 つ指す。Python では、同じファイルの最上位に同じ名前の関数を複数置ける（`typing.overload` の宣言と実装を並べる場合や、条件で定義し分ける場合）。そのときは、どの定義の本体を確かめ、どの定義の正規化した文字列を `same_bodies` に渡すかが決まらないので、`verified_kept` が `CheckError` で登録を拒む。項目に登録できるのは、同じ名前の最上位の関数を 1 つだけ持つファイルの関数である。そうした関数を残すときは、片方の名前を変えるか、ファイルを分けてから登録する |
| `copy-dup-body` の数え方 | `body` が `same` の項目だけを当てる。`differs` の項目は当てない（本体が違うので、項目の関数どうしは同じ組にならない）。すべての関数を比べて組を作った後、組の中で同じ項目に載った関数をまとめて 1 本と数え、件数を「まとめた後の本数 − 1」にする。まとめた関数は、（ファイル, 行）が最も前の 1 本で代表させる。代表には、ほかの関数と同じ決まりで指摘を出す（組の元なら出さず、元でなければ 1 件出す）。代表以外のまとめた関数には、指摘を出さない。項目に載っていない関数が同じ組にあれば、その関数の指摘は今までどおり出る |
| `copy-dup` の数え方 | `body` が `same` と `differs` のどちらの項目も当てる。例外は、登録した関数（パスと名前の組）だけに当てる。ファイルの単位では当てない。名前ごとにファイルを数えるときに、まず、`kept` に登録した関数のうち、集計中の名前と一致するものだけを取り出す。次に、取り出した関数のうち同じ項目に属するもののファイルを、まとめて 1 つと数える。まとめた後に 2 つ以上のファイルが残れば数える。本体のノードの数によらず当てる。たとえば、`a.py` と `b.py` の `load` を 1 項目に登録していても、同じ 2 ファイルに後から足した `save` の重複は、`save` が登録されていないので今までどおり数える |
| 確かめ | `load_rules` が、各項目の形（`functions` が 2 本以上の list で、`path`・`name`・`reason` がどれも空でない文字列）を確かめる。違えば `CheckError`（`config_broken`）。同じパスと名前の組を 2 つ以上の項目に登録することはできず、`load_rules` が `config_broken` で止める。項目が重なるのを許すと、A・B を 1 項目、B・C を別の項目に載せたときに、項目を連結する実装が、同じ組として承認していない A と C までまとめてしまうためである。この決まりは `copy-dup` と `copy-dup-body` の両方に当たり、数え方では、関数が属する項目は常に 1 つである。項目の関数が見つからない、項目の（パス, 名前）に当たる最上位の関数が 2 つ以上ある、または `body` が `same` の項目の関数の本体が一致しない（本体が変わった）ときも、`verified_kept` が `CheckError` で止める。`body` が `differs` の項目は、関数がそれぞれ 1 つだけあることに加えて、項目の関数どうしの `normalized_body` の文字列が互いにすべて違うことを確かめる。同じ文字列の組が 1 つでもあれば `CheckError` で止める。`differs` は `copy-dup-body` の例外を当てないので、後から片方を同じ処理に書き換えても `copy-dup-body` は指摘を出すが、`copy-dup` の例外は残り続ける。本体が同じになった組を `differs` のまま認めると、「本体が違うので名前の一致を見逃してよい」という登録の前提が崩れたまま、名前の重複を黙って数えなくなるためである。`body` の値が `same`・`differs` のどちらでもないとき、`differs` の項目の関数の名前がそろっていないときは、`load_rules` が `CheckError` で止める。`verified_kept` は `copy-dup` と `copy-dup-body` の両方が、例外を当てる前に呼ぶ。結果は規則の間で共有しないので、通常の検査で両方の規則を当てると、項目の関数の確かめの正規化は規則ごとに 1 回ずつ、合わせて 2 回になる。既存の `run.py` は `--only copy-dup` のとき `check_body` を当てないので、確かめを `check_body` だけに置くと、`ndf check --only copy-dup` で無効になった例外が当たり、通常の CI で初めて `config_broken` になるためである。関数を消すか、改名するか、本体を変えた後に項目が残ると、理由を確かめていない関数を黙って数えなくなるためである。本体の一致は、組を作る集計とは別に、項目の関数どうしの `normalized_body` の文字列を直接比べて確かめる。そのため、本体のノードの数が `min_body_nodes` 未満で `copy-dup-body` の集計の対象にならない関数も、項目に載せて確かめられる。同名の短い関数の組は既存の `copy-dup` が指摘し、直し方の決まりはその組にも `kept` への登録を求めるので、閾値で登録を拒むと、手順どおりに登録しても CI を通せないためである |
| 誰が確かめるか | 項目を足した PR のレビューが、理由と、呼び出し契約と副作用の違いを読んで確かめる。`differs` の項目は、本体が同じになったことは検査が止めるが、本体が違うままの変化は見張らない。そのため、各関数の名前が外から呼ばれる名前であること（ラッパーかどうかによらない。本体の違う同名の公開関数も含む）と、その名前を残す理由も、レビューが読んで確かめる。件数のラチェットは項目の数を縛らない |

既存の組と新しい組で扱いを変えない。基準の内に既にある組も、残すと決めたら同じく載せてよい（載せると件数が減るので、`ndf check --write-spec` で基準を下げる）。

#### `copy-dup-body` の費用と、正規化する関数の絞り込み

この設計では、`copy-dup-body` を通常の `ndf check` で毎回当てる。ただし、すべての関数の本体を深く走査して正規化するのではなく、安い判定から順に 3 段で候補を絞り、最後に残った関数だけを正規化する。全関数を正規化すると今の `ndf check` の時間を超える追加になるおそれがあり、全関数の本体を深く走査するだけでも、比べる組に入り得ない関数の分の走査が毎回増えるためである。絞り込みで見つかる重複は、全関数を正規化したときと同じである（下の「検出の範囲」）。

| 段 | 関数 | 対象 | 調べること | 次の段へ進む関数 |
| --- | --- | --- | --- | --- |
| 1 | `_outline` | すべての最上位の関数 | `async` かどうか・引数の種類ごとの数・docstring を外した本体の直下の文の型の並び。本体の中へは降りない | 同じ外形の関数の組が、2 つ以上のファイルと 2 種類以上の関数名にまたがるときの、その組の関数 |
| 2 | `_shape` | 段 1 を通った関数 | 下の「比べる範囲と検出の範囲」の範囲を `_compared` で 1 回たどり、本体のノードの数（閾値の判定）と、ノードの型名の並びを作る。生の `ast.walk` は使わない（内側の関数の注釈が数に入り、正規化で同じになる 2 本が別の形に分かれるため） | 本体のノードの数が閾値以上で、同じ形の関数の組が、2 つ以上のファイルと 2 種類以上の関数名にまたがるときの、その組の関数 |
| 3 | `normalized_body` | 段 2 を通った関数 | 決定 4 の正規化をした文字列 | 文字列で組を作り、指摘を出す（`same_bodies`） |

`kept` に載せた関数は、この段とは別に `verified_kept` が正規化して確かめる（下の「`kept` の確かめの正規化」）。段 1 と段 2 で組の条件（2 つ以上のファイルと 2 種類以上の関数名）を見るのは、`same_bodies` が指摘を出す組の条件と同じで、この条件を満たさない外形や形の組からは、正規化しても指摘の出る組ができないためである。

##### 測ったもの

2026-12-10 に、このブランチの `plugins/ndf/src/ndf/` で測った（741 ファイル、最上位の関数 12,016 本、Python 3.14.4、8 コア）。本体のノードの数は、前の版の設計の定義（docstring を外した後の本体の文を `ast.walk` で数える。最上位の関数の引数・デコレータ・型注釈は数えない）で数えた。下の「比べる範囲と検出の範囲」の定義との差は、内側の関数の注釈・docstring・デコレータの分だけである。時間はマシンの負荷で揺れるので、同じ処理の量を表すノードの数も載せる。

| 測ったもの | 値 | 測り方 |
| --- | --- | --- |
| 今の `ndf check` 全体（規則をすべて当てる） | 中央値 1,244 ミリ秒（コミット 2782344226、5 回で 1,158〜1,261）。負荷の高い時（load average 7.7）には中央値 1,592 ミリ秒（コミット 3e65d70b94、5 回で 1,474〜1,753） | 実際のコマンド |
| 本体のノードの数 | 中央値 59、最大 696。閾値 20 以上は 10,353 本 | この設計の定義どおり |
| 段 1 を省き、全関数に段 2 の走査を当てる | 12,016 本、1,009,321 ノード。575 ミリ秒（負荷の低い時、3 回の中央値）、1,065〜1,115 ミリ秒（負荷の高い時、5 回の中央値） | 段 2 の定義どおりの走査 |
| 段 1 の後に段 2 の走査を当てる（この設計） | 段 2 へ進むのは 9,222 本、524,286 ノード（約 48% 減）。段 1 と段 2 を合わせて 631〜838 ミリ秒（負荷の高い時、5 回の中央値） | 段 1 と段 2 の定義どおりの走査 |
| 比べる組（段 2 の後に残る形の組） | 段 1 の有無によらず同じ 65 組、150 本 | 段 1 を当てた場合と当てない場合の組を突き合わせた |
| 正規化の試作で 10,353 本すべて | 1,081 ミリ秒（1 本あたり 0.109 ミリ秒） | 試作（下の注意）。3 回の中央値 |
| 写し（`copy.deepcopy`）と `ast.dump` で組んだ別の試作で全 12,016 本 | 13,732 ミリ秒（1 本あたり 1.14 ミリ秒。うち写しが 8,000 ミリ秒） | 5 回の中央値 |

正規化の値は、実装と同じ処理で測ったものではなく、未確認の試算である。正規化の関数はまだ無いので、束縛を集める走査と、名前を記号に置き換えながら `_key` と同じ規則（型名とフィールドを書き、`None` と空の list を省く）で文字列を組む走査の 2 回を、試作して測った。試作は、構文木を写さず、内側のスコープを積まずに 1 つの表で名前を置き換える。実装（`_Renamer` で写した木を置き換え、`_key` で文字列にする）は、写しとスコープの処理の分だけ遅くなる。そのため、正規化の 1 本あたりは、0.109 ミリ秒から 1.14 ミリ秒の間のどこかと見積もる。どちらの端も実装の値ではない。

##### 比べた案

| 案 | 通常の `ndf check` に増える処理（上の値から） | 検出の範囲 | 採否 |
| --- | --- | --- | --- |
| 段 1 の外形で絞り、段 2 の形で絞ってから、残った 150 本だけを正規化する（この設計） | 全関数の段 1 と、9,222 本・524,286 ノードの段 2。正規化は 150 本で、試作の 1 本あたりから約 16〜171 ミリ秒 | 全関数を正規化する案と同じ | 採る |
| 段 1 を省き、全関数に段 2 を当ててから正規化する（前の版の設計） | 12,016 本・1,009,321 ノードの段 2 と、150 本の正規化 | 同じ | 採らない。比べる組は同じで、段 2 の走査が約 48 万 5 千ノード多い |
| 閾値以上の全関数を毎回正規化する | 段 2 の全関数の走査に、10,353 本の正規化（試作の 1 本あたりから 1.1〜11.8 秒）を足した分 | 同じ | 採らない。見つかる重複は同じで、時間だけが増える |
| CI だけで当て、手元の `ndf check` では当てない | 手元は 0。CI はこの設計と同じ | CI では同じ。手元で直しを確かめる worker と修正担当には、CI を待つまで出ない | 採らない。指摘を受けた側が手元の `ndf check` で直しを確かめられず、CI の往復が増える（Value 5「速く届く」） |
| 変更したファイルの関数だけを正規化する | 変更の量による | 既存の関数を正規化しないと、新しいコピーの元を見つけられない。件数のラチェットは全体の件数を数えるので、全体を数えない案では基準と比べられない | 採らない |
| 正規化した文字列を、ファイルの内容ごとにディスクへ置いて使い回す | 2 回目以降は、変わったファイルの分だけ | 同じ | 採らない。正本の外に写した値を足すことになる（Value 8）。絞り込みの後に残る処理の大半は段 1 と段 2 の走査で、文字列を置いても減らない |

##### 比べる範囲と検出の範囲

閾値の判定・外形・形・正規化は、どれも同じ「比べる範囲」から作る。比べる範囲は、関数の本体から、正規化で外す部分を除いたものである。

| 部分 | 比べる範囲に入るか |
| --- | --- |
| 最上位の関数自身の名前・デコレータ・引数と返り値の型注釈・`type_comment` | 入らない（本体の外にあり、本体の走査には元から入らない） |
| 最上位の関数の本体の先頭の docstring | 入らない |
| 本体の中の内側の関数（`def`・`async def`）のデコレータ・引数の型注釈・返り値の型注釈・`type_comment`。内側の `class` の本体にあるメソッドも内側の関数なので、メソッドのデコレータ・型注釈・`type_comment` も同じ扱いにする | 入らない。どれも内側の関数のノードの子なので、本体を `ast.walk` でそのまま走査すると入ってしまう。走査の中で、内側の関数のノードに着いたら、これらの子へは降りない |
| 内側の関数（内側の `class` のメソッドを含む）の本体の先頭の docstring | 入らない。外した後の本体が空なら、正規化と同じく `Pass` が 1 つあるものとして数える |
| 内側の関数の名前・引数の並び・既定値・本体 | 入る（名前は正規化で記号になるが、ノードとしては残る） |
| `lambda`・内包表記と、内側の `class` 自身の情報（`class` の名前・デコレータ・基底クラス・キーワード引数・`class` の本体の docstring・メソッド以外の本体の文） | 入る。正規化でも外さない。`class` の本体の docstring はクラスの `__doc__` として外から読める値なので残す。メソッドの部分は上の 2 行の内側の関数の扱いに従い、メソッドの名前・引数の並び・既定値・本体は入る |
| 本体の中の変数の注釈（`x: int = 1` の `int`） | 入る。正規化でも外さない（決定 4 で外すのは関数の引数と返り値の型注釈だけ） |

これまでの版の設計は、閾値と形を「docstring を外した本体を `ast.walk` で数える」と定めていた。この定め方では、内側の関数の引数に `: int` を書いたコピーと書かないコピーで、ノードの数と形が変わる（2026-12-10 に手元の Python で、`def f():` の本体に `def g(a: int): return a` を置いた関数は 8 ノード、`def g(a): return a` を置いた関数は 6 ノードになった）。正規化はこの注釈を外すので同じ文字列になるはずの 2 本が、形の段で別の組に分かれ、正規化まで残らない。そこで、`_compared` が上の表の範囲だけをたどり、閾値・外形・形をそこから作る。

正規化は、比べる範囲の名前を記号に置き換えるだけで、比べる範囲のノードの型と並びを変えない。外形（段 1）と形（段 2）も、比べる範囲と、名前を含まない値（`async` かどうか・引数の種類ごとの数・ノードの型名）だけから作る。そのため、正規化した文字列が同じ 2 本の関数は、外形も形も同じになり、閾値の判定も同じになる。外形か形の違う関数どうしを正規化しないことで、取りこぼす組は無い。外形と形は候補を絞るだけで、組は正規化した文字列で作るので、外形や形が偶然同じでも件数は変わらない。docstring だけの本体（正規化では `pass` を置く）は、本体のノードの数が閾値に届かないので、段 2 で外れる。

上の「測ったもの」の値は、前の版の定め方（内側の関数の注釈・docstring・デコレータも数える）で測った。比べる範囲から外す部分は内側の関数の一部だけなので、本体のノードの数は測った値以下になる。閾値の初期値と最初の基準の値は、実装でこの範囲で数え直して決める（Task 6）。

##### `kept` の確かめの正規化

`kept` に載せた関数は、`verified_kept` が本体の一致を確かめるために正規化する。`copy-dup-body` の中では、`verified_kept` が返した文字列を `same_bodies` に渡し、同じ関数を規則の中で 2 回正規化しない。受け渡しは 1 回の規則の呼び出しの中の引数で、正本の外に値を置かない。

`copy-dup`（名前の一致の規則）も `verified_kept` を呼ぶが、その結果は `copy-dup-body` と共有しない。共有するには `Scope.shared` に検査の間だけ値を置くことになり、正本の外に写した値を足すことになる（Value 8）。増えるのは項目の関数の数だけの正規化で、10 本なら試作の 1 本あたり 0.109 ミリ秒で約 1 ミリ秒、写しまで含めた試作の 1 本あたり 1.14 ミリ秒で約 11 ミリ秒である。`kept` は既定が空で、載せるのは共通にしないと決めた組だけなので、項目の関数は多くない見込みである。

| 案 | 項目の関数が 10 本のときに増える時間 | 正本の外の値 | 採否 |
| --- | --- | --- | --- |
| `copy-dup-body` の中で `same_bodies` に渡し、規則の間では共有しない（この設計） | `copy-dup` の確かめの 1 回分。約 1〜11 ミリ秒 | 無し | 採る |
| 規則の中でも渡さず、`same_bodies` が正規化し直す | 上に加え、`copy-dup-body` の中の 1 回分。約 2〜23 ミリ秒 | 無し | 採らない。引数を 1 つ渡すだけで省ける正規化を、規則の中で繰り返す（Value 5） |
| 確かめた表と文字列を `Scope.shared` に置き、`copy-dup` とも共有する | 0 | 項目の関数の文字列を、1 回の検査の間だけ持つ | 採らない。減るのは上の約 1〜11 ミリ秒で、正本の外に値を置くほどの差ではない |

実装では、`copy-dup-body` を足す前と後の `ndf check` 全体の時間を、同じマシンで続けて 5 回ずつ測り、中央値の差を追加の時間とする。追加の上限は 0.8 秒とする。上の見積もりから決めた。負荷の低い時、全関数に段 2 を当てる走査は 575 ミリ秒で、段 1 で深く走査するノードは約 48% 減るので、段 1 と段 2 は 0.3〜0.4 秒程度になる見込みである。これに正規化の約 0.02〜0.17 秒を足しても 0.8 秒に収まる。負荷の高い時には段 1 と段 2 だけで 0.63〜0.84 秒かかったので、測るときはマシンの負荷が低い時に、前と後を続けて測る。0.8 秒を超えたら、候補の絞り込み（段 1 と段 2）と、正規化（段 3。`verified_kept` を含む）を分けて測り、超えた原因の側を直す。原因は `_outline`・`_shape` の走査とは限らず、試作が省いた構文木の写しやスコープの処理のこともある。直した後に同じ条件で測り直し、上限に収まったときだけ完了とする。収まらないまま完了にはしない。直しても収まらないときは、比べた案（CI だけで当てる案など）の採否を設計に戻して決め直す。

### 分岐の条件と結果

正規化では、関数の構文木を写してから、次の表のとおりに変え、`_key` で文字列にする。比べる範囲に、引数の数と並び・既定値・`async` かどうかが残る（決定 4 で除くものに入らないため）。

| 対象 | 正規化の後 |
| --- | --- |
| 関数の名前 | 空の文字列にする |
| デコレータ・返り値の型注釈・引数の型注釈・`type_comment` | 外す。最上位の関数だけでなく、本体の中の内側の関数（`def`・`async def`）のものも外す（範囲は上の「比べる範囲と検出の範囲」） |
| 本体の先頭の docstring | 外す。外した後の本体が空なら `pass` を置く。内側の関数の本体の先頭の docstring も同じ |
| 引数（位置専用・通常・`*args`・キーワード専用・`**kwargs` の順） | 束縛を持つスコープと、宣言上の位置で決まる記号にする |
| 本体で最初に束縛した局所名 | 束縛を持つスコープと、束縛した順で決まる記号にする。引数とは別の並びにする |
| 内側の `def`・`lambda`・内包表記 | 内側のスコープとして、上の 2 行を入れ子に当てる。外側の名前を参照すれば外側の記号を使う。どの部分を内側で解決するかは、下の「部分ごとのスコープ」の表に従う |
| `class` の本体 | `class` の本体で束縛する名前（クラスの属性名。メソッドの名前を含む）は置き換えずに残す。`class` の本体で評価する参照は、下の「`class` の本体の名前」の節にある「参照する名前」の表で解決する。その中の関数から名前を解決するときは、Python の規則のとおり `class` の本体を飛ばす |
| `import` の束縛 | 下の「`import` の束縛」の規則で、参照先のモジュールを残し、関数のスコープの局所名だけを記号にする。`class` の本体で束縛する名前は残す |
| `nonlocal` を宣言した名前 | 宣言（`ast.Nonlocal` の `names`）と、その名前の参照・代入に、外側の束縛と同じ記号を使う。内側のスコープの局所名としては数えない |
| `global` を宣言した名前、どのスコープでも束縛しない名前 | 置き換えない。`global`・`nonlocal` の宣言はほかの行より先に当てる（下の「`class` の本体の名前」の宣言の表） |

記号は `@<スコープの番号>.a<位置>`（引数）と `@<スコープの番号>.v<順番>`（局所名）の形にする。スコープの番号は、比べる関数自身を 0 とし、構文木を先頭から深さ優先でたどって内側のスコープに入った順に振る。位置だけで記号を作ると、内側の関数が外側の第 1 引数を読む組と、内側の第 1 引数を読む組が同じ記号になり、クロージャから読む値の違う関数が同じ本体になるためである。`@` は Python の識別子に使えないので、置き換えないモジュールの名前・組み込みの名前と同じ文字列にならない。

`nonlocal` は同じ束縛を指す名前なので、外側の局所名を宣言・参照と一緒に改名したコピーは同じ本体になる。`global` はモジュールの名前を指し、改名すると別の名前を指すので残す。

内側のスコープを持つ構文は、構文木の子の一部を外側で評価する（Python の言語リファレンスの「実行モデル」）。子を一律に内側で解決すると、外側の変数を参照する既定値が内側の同名の引数に結び付き、参照する変数の違う関数が同じ本体になる。部分ごとに、次のスコープで名前を解決する。

| 構文 | 外側のスコープで解決する部分 | 内側のスコープで解決する部分 |
| --- | --- | --- |
| 内側の `def`・`async def` | デコレータ、引数の既定値（`args.defaults`・`args.kw_defaults`）、引数と返り値の型注釈。関数の名前は外側の束縛 | 引数、本体 |
| `lambda` | 引数の既定値 | 引数、本体 |
| 内包表記・ジェネレータ式 | 最初の `for` の反復対象（`generators[0].iter`） | 最初の `for` の対象と条件、2 つ目以降の `for` のすべて、要素（辞書の内包表記はキーと値） |
| `class` | デコレータ、基底クラス、キーワード引数。クラスの名前は外側の束縛 | 本体 |

`class` の本体の中にある内包表記・ジェネレータ式・`lambda`・`def` は、2 つの表を合わせて扱う。最初の反復対象（と `def`・`lambda` の既定値・デコレータ）は、上の表のとおり `class` の本体で評価するので、下の「`class` の本体の名前」の節にある「参照する名前」の表で解決する。それ以外の部分（要素・条件・2 つ目以降の `for`・`lambda` と `def` の本体）は内側のスコープで、名前を外へたどるときは `class` の本体を飛ばし、その外の関数かモジュールの名前に解決する（Python の言語リファレンスの「名前解決」 https://docs.python.org/3.11/reference/executionmodel.html#resolution-of-names ）。要素の名前をクラスの同名の属性に結び付けると、別のモジュールの変数を参照する関数どうしが同じ本体になる。

#### `class` の本体の名前

`class` の本体で束縛する名前は、関数の局所名と違い、クラスの属性名になる。返したクラスやインスタンスを使う側は、この名前で属性を読む。そのため、属性名は置き換えずに比べる範囲へ残す。置き換えると、公開する属性の名前が違うクラスを返す関数どうしが同じ本体になる。

`class` の本体で評価する参照も、本体のどこかで束縛する名前なら置き換えない。Python は、`class` の本体のどこかで束縛する名前を、本体ではクラスの属性かモジュールの名前として探し、外側の関数の局所名を見ない。どちらを読むかは、参照の時点で値が入っているかで決まる。たとえば `ys = [i for i in range(x)]` の後で初めて `x = 1` を実行するクラスや、値を伴わない注釈だけの `x: int` の後で `x` を読むクラスでは、`range(x)` はモジュールの `x` を読む。どちらの場合も、名前の文字そのものが参照先を決めるので、文字のまま残せば、読む先の違うコピーは違う本体になる。参照の時点で値が入っているかを構文木から判定する必要は無い。

`global` と `nonlocal` の宣言は、「分岐の条件と結果」の最初の表、下の「参照する名前」の表、次の「`import` の束縛」の表のどれよりも先に当てる。関数の本体でも `class` の本体でも、宣言した名前は、そのスコープの中の宣言・代入（`import` の局所名を含む）・参照のすべてを、宣言の指す 1 つの束縛に解決する。宣言した名前は、そのスコープの局所名にもクラスの属性名にもならないためである。

| 宣言 | 宣言・代入・参照の解決 |
| --- | --- |
| `global x` | どれも置き換えない（モジュールの名前 `x`）。外側の関数に同じ名前の局所名があっても、その記号にしない |
| `nonlocal x` | どれも、宣言を持つスコープの外側で `x` を束縛する関数のスコープの記号にする。`class` の本体での `x = 1` も、クラスの属性でなくその関数の局所名への代入として扱う。外側をたどるときは、下の「外側のスコープへたどる」と同じく `class` の本体を飛ばす |

宣言の無い名前は、`class` の本体で次のように解決する。

| 参照する名前 | 解決 |
| --- | --- |
| `class` の本体のどこでも束縛しない | 外側のスコープへたどる（外側の関数の局所名なら、その記号。モジュールの名前なら置き換えない） |
| `class` の本体のどこかで束縛する（代入・注釈・`def`・`class`・`import`・`for` などの形、条件の中、参照の前か後かによらない） | 置き換えない。クラスの属性名かモジュールの名前で、どちらも名前の文字で参照先が決まる |

「外側のスコープへたどる」ときは、外側にある `class` の本体をすべて飛ばし、関数のスコープ（比べる関数自身と、内側の `def`・`lambda`・内包表記）とモジュールだけを見る。入れ子の `class` の本体から外側の `class` の本体の属性は見えないためである（Python の言語リファレンスの「名前解決」 https://docs.python.org/3.11/reference/executionmodel.html#resolution-of-names ）。たとえば、関数 `f` の局所名 `x` があり、`class C:` の本体で `x = 1` と書き、その中の `class D:` の本体で `y = x` と書くと、`y = x` の `x` は `C` の属性でなく `f` の局所名 `x` を読む。`C` の属性に結び付けると、`f` の局所名 `x` だけを改名したコピーが違う本体になり、見逃す。

外側へたどる途中の関数のスコープでは、名前 `x` を次の順で見る。内側の `def`・`lambda`・内包表記から外へたどるときも同じである。

| 途中の関数のスコープでの `x` | 解決 |
| --- | --- |
| `global x` を宣言している | そこで打ち切り、モジュールの名前 `x` にする（置き換えない）。さらに外側の関数に局所名 `x` があっても、その記号にしない |
| `nonlocal x` を宣言している | そのスコープは `x` を束縛しないので、さらに外側へたどる（行き着く束縛は、その `nonlocal` が指す束縛と同じ） |
| 宣言なしで `x` を束縛している | そのスコープの記号にする |
| どれでもない | さらに外側へたどる。関数のスコープが尽きたら、モジュールの名前にする |

途中の関数の `global` で打ち切るのは、Python が、`global` を宣言した関数の内側にあるスコープの自由な名前を、モジュールの名前として解決するためである（`global` を宣言した名前は、その関数の局所の束縛にならず、内側からも見えない）。たとえば、関数 `f` が局所名 `x` を持ち、その中の関数 `g` が `global x` を宣言し、`g` の中の `class C:` の本体で `y = x` を書くと、`y = x` はモジュールの `x` を読む。`f` の局所名に結び付けると、`f` の局所名 `x` だけを改名したコピーが違う本体になり、見逃す。

内側の `class` の基底クラス・デコレータ・キーワード引数は、上の「部分ごとのスコープ」の表のとおり、内側の本体ではなく、それを囲む `class` の本体で評価する。そのため、`class C:` の本体の中の `class D(x):` の `x` は、`D` の本体ではなく `C` の本体の参照として、上の表で解決する（`C` の本体で `x` を束縛していれば置き換えない）。外側の `class` の本体を飛ばすのは、`D` の本体の参照だけである。

#### `import` の束縛

`import` は、参照先のモジュール（または `from` で取り出す名前）と、束縛する名前が分かれている。下の表で記号にするのは、関数のスコープ（比べる関数自身と、内側の `def`・`lambda`・内包表記）で束縛する局所名だけである。`class` の本体の `import` が束縛する名前はクラスの属性名なので、上の「`class` の本体の名前」のとおり、宣言側の `alias`（`name` と `asname`）を書いたとおりに残し、本体での参照も残す。たとえば `class C: import json as codec` と `class C: import json as parser` は、`C.codec` と `C.parser` という別の名前でモジュールを公開するので、違う本体として数える。`global`・`nonlocal` を宣言した名前を `import` で束縛するときは、上の宣言の表に従う。

関数のスコープの `import` は、参照先と局所名を分けて扱う。参照先は置き換えずに残し、局所名だけを記号にする。参照先まで記号にすると、`import m` と `import n` のように読むモジュールの違う関数が同じ本体になる。局所名を残すと、`import m as x` と `import m as y` のように局所名だけを変えたコピーを見逃す。

束縛する対象が同じ書き方は、別名の有無によらず同じ形に正規化する。区別するのは、ドットを含む別名なしの `import` だけである。

次の表は、関数のスコープの `import` に当てる。

| 書き方 | 束縛する対象（残す） | 束縛する局所名（記号にする） | 正規化の後の `alias` |
| --- | --- | --- | --- |
| `import m`・`import m as x` | モジュール `m` | `m`・`x` | `name` は `m`、`asname` を記号にする（2 つは同じ形になる） |
| `import a.b as x` | モジュール `a.b` | `x` | `name` は `a.b`、`asname` を記号にする |
| `from m import f`・`from m import f as x` | `m` の `f` | `f`・`x` | `name` は `f`、`asname` を記号にする（2 つは同じ形になる） |
| `import a.b`（ドットを含み、別名なし） | モジュール `a`（あわせて `a.b` を読み込む） | `a` | `name` は `a.b`、`asname` は `None` のまま残し、本体の `a` の参照をこの束縛の記号にする |

最後の行だけを区別するのは、`import a.b` が `a` を、`import a.b as x` が `a.b` を束縛し、束縛する対象が違うためである。同じ形にすると、`a.b.c()` と `x.c()` のように読む先の違う本体が同じになる。

局所名として数える束縛は、次のとおりである。

- 代入の左辺（`Store`・`Del` の `Name`）
- `for` と `with ... as` の対象、`except ... as` の名前
- `import` の局所名（上の表）
- 内側の `def` と `class` の名前
- `match` の捕まえる名前

内包表記の中の代入式（`:=`）の左辺は、内包表記を囲む関数のスコープの束縛として数える（PEP 572）。

- 繰り返しの終わる条件: 構文木を 1 回ずつ走査するだけで、繰り返しは木の大きさで終わる
- 計算量の注意: すべての最上位の関数に `_outline`（本体の直下の文だけを見る）を当て、本体を深く走査する `_shape` は段 1 を通った関数にだけ当てる。正規化（束縛を集める・置き換えるの 2 回の走査）は、段 2 を通った関数にだけ当てる。形と文字列で組にするのはどちらも辞書なので、組の数によらず線形である。測った時間は「`copy-dup-body` の費用と、正規化する関数の絞り込み」

`symtable` の結果は使わない。内包表記を外側の関数へ畳むかどうかが、Python の版で違うためである（3.13 では内包表記の名前が外側の局所名として出た。2026-12-10 に手元の 3.13.18 で確かめた）。`requires-python` の 3.11 以上のどの版で動かすかで、件数が変わる（Value 3「同じ手順は毎回同じ結果になる」）。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `check_body` | 構文を解けないファイル | 壊れた `.py` | `run.unparsable`（今の検査） | このファイルを数えない。違反は今の規則が出す | 今の `ndf check` の出力のまま | 無し |
| `load_rules` | 設定が無い・値が不正 | `rules.json` の `copy_dup.min_body_nodes` が無い、または 1 以上の整数でない（真偽値も不正とする）。`copy_dup.kept` が list でない、項目の `path`・`name`・`reason` のどれかが空でない文字列でない、同じパスと名前の組が 2 つ以上の項目にある、`body` が `same`・`differs` のどちらでもない、または `differs` の項目の関数の名前がそろっていない | `model.load_rules` で、今の最上位のキーの確かめの後 | `CheckError` を送出して止める。`KeyError` に任せない。`run.main` は `KeyError` を捕まえず、traceback が利用者に出るためである | `ndf check` が `config_broken` の結果 JSON を出す（今の `load_rules` の失敗と同じ） | `rules.json` を直して再実行する |
| `verified_kept` | 残す関数の項目に当たる関数が無いか 2 つ以上ある、`same` の項目の関数の本体が一致しない、または `differs` の項目に本体が一致する組がある | `copy_dup.kept` の（パス, 名前）の最上位の関数を消したか改名した、同じファイルの最上位に同じ名前の関数を足した（`typing.overload` など）、`same` の項目の関数の一方の本体を変えた、または `differs` の項目の関数の一方を、もう一方と同じ処理に書き換えた（どちらも `min_body_nodes` 未満の関数も同じく比べる） | `check`（`copy-dup`）と `check_body`（`copy-dup-body`）が構文木を集めた後に呼ぶ。`--only` でどちらか一方だけを選んでも確かめる | `CheckError` を送出して止める | `ndf check` が `config_broken` と、当たらない項目を出す | 項目を消すか直して再実行する |
| `run` のラチェット | 件数が 1 件以上で基準の行が無い | `ratchet.json` に `copy-dup-body` の行を足していない | 今のラチェットの処理 | 止める（`config_broken`。`checks/README.md` の今の決まり） | `ndf check` が `config_broken` を返す | 実装の PR で行を足して再実行する |

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `copy_dup.min_body_nodes` | 設定値 | `src/ndf/checks/rules.json` | 20（決定 4 の初期値。実装で数え直して決める） |
| `copy_dup.kept` | 設定値 | `src/ndf/checks/rules.json` | 空の list（上の「共通にせず残す関数」） |
| `rules.copy-dup-body` | 設定値 | `src/ndf/checks/ratchet.json` | 実装で測った件数（決定 3） |
| `rules.copy-dup` の `max` | 設定値 | `src/ndf/checks/ratchet.json` | 寄せて減った分だけ `ndf check --write-spec` で下げる |

本体のノードの数は、「比べる範囲と検出の範囲」の範囲を `_compared` でたどって数える。最上位の関数の引数・デコレータ・型注釈と、内側の関数の注釈・docstring・デコレータは数えない。比べる対象を、正規化で比べる本体の大きさで決めるのが決定 4 の閾値の意図だからである。`_compared` は `ast.walk` と同じく `None` と空の list のフィールドから何も返さないので、3.12 で増えた `type_params` の空の list は数に入らず、閾値の判定は版によらない。

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `normalized_body`・`_Renamer` | `ast.NodeTransformer` | 標準ライブラリの仕様（設計書の LIB3・STD3） | 使う |
| `_key` | `ast.dump` | 3.11 と 3.13 の `ast` の文書を読んだ | 使わない。3.12 の `type_params` と、3.13 の空のフィールドの省き方で、同じソースの出力が版ごとに変わる（上の `_key` の理由） |
| `_Renamer` | `symtable` | 手元の 3.13.18 で内包表記を含む関数の表を取った | 使わない。結果が Python の版で変わる（上の「分岐の条件と結果」） |
| `normalized_body` | `src/ndf/checks/` の既存の正規化 | `git grep -n "NodeTransformer\|ast.dump\|symtable" -- plugins/ndf/src` | 使えない。`smells.py` が 2 つの式を `ast.dump` で比べるだけで、名前の置き換えは無い |
| `same_bodies` | `copy_dup._places`・`_findings` | `src/ndf/checks/copy_dup.py` を読んだ | 使えない。名前か文字列ごとにファイルの数を数える形で、組の本数から 1 を引いた件数と、関数ごとの指摘を出せない |
| `check_body` | `copy_dup.check` | 同上 | 構文木の集め方（`scope.code()`）だけを同じにする |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `normalized_body` | 名前・局所変数名・docstring・型注釈・デコレータだけが違う 2 つの関数で同じ文字列。引数の名前を付け替えただけの組（`a - b` と `x - y`）で同じ | 閾値は見ないので、本体のノードの数が 1 つの関数にも文字列を返す | 引数を逆の順で使う組（`a - b` と `b - a`）・呼ぶ先の違う組・`async` の違う組で違う文字列。内包表記の中の `:=` と、内側の関数から外側の名前を参照する組が、名前を付け替えても同じ。外側の局所名を、内側の `nonlocal` 宣言と参照と一緒に改名した組が同じ。外側と内側で同じ名前を使う既定値（`def g(a=a)` の既定値は外側の `a`）と、名前を付け替えた組（`def g(y=x)`）が同じ。外側と内側で同じ名前を使う内包表記（`[x for x in x]` の反復対象は外側の `x`）と、名前を付け替えた組（`[z for z in y]`）が同じ。`class` の本体の内包表記で、反復対象と要素に同じ名前 `x` が現れる組（クラスの属性 `x` と関数の引数 `x` があり、`[x for _ in range(x)]` の反復対象はクラスの属性、要素は関数の引数）と、関数の引数だけを `a` に付け替えた組（`[a for _ in range(x)]`）が同じ。同じ形で要素がモジュールの変数を参照する組（クラスの属性 `y` があり、要素がモジュールの変数 `y` の組と、クラスの属性 `z` があり、要素がモジュールの変数 `z` の組）は違う文字列。`class` の本体で、`ys = [i for i in range(x)]` の後に初めて `x = 1` を書く組と、同じ形で `x` を `z` に付け替えた組は違う文字列（反復対象はモジュールの名前なので置き換えない）。反復対象の前に `x = 1` を直下で書く組と、`x` を `z` に付け替えた組も違う文字列（クラスの属性名を残す）。反復対象の前に値を伴わない `x: int` だけを書く組と、付け替えた組は違う文字列。反復対象の前に `if c: x = 1` と条件の中でだけ書く組と、付け替えた組は違う文字列。公開する属性名だけが違うクラス（`class C: size = 1` と `class C: length = 1`）を返す組は違う文字列。メソッドの引数と局所名だけを付け替えた組は同じ文字列。内側の関数が外側の第 1 引数を読む組（`def f(a): def g(b): return a`）と、内側の第 1 引数を読む組（`def f(a): def g(b): return b`）は違う文字列。`import m as x` と `import m as y`（どちらも局所名を本体で使う）は同じ文字列。`import m` を書いて `m.f()` を呼ぶ組と、`import m as x` を書いて `x.f()` を呼ぶ組も同じ文字列。`import m` と `import n` は違う文字列。`import a.b` を書いて `a.b.c()` を呼ぶ組どうしは同じ文字列で、`import a.b as x` を書いて `x.c()` を呼ぶ組とは違う文字列。`from m import f as g` と `from m import f as h` は同じ文字列で、`from m import f` を書いて `f()` を呼ぶ組とも同じ文字列。`class` の本体の `import json as codec` と `import json as parser` を持つクラスを返す組は違う文字列。外側の関数の局所名 `x` があり、`class` の本体で `global x` を宣言して `x` を読む組と、外側の局所名だけを `z` に改名した組は同じ文字列で、`global` の名前を `y` に変えた組とは違う文字列。外側の関数の局所名 `x` を、`class` の本体の `nonlocal x` と `x = 1` と一緒に `z` に改名した組は同じ文字列（`x` はクラスの属性にならない）。外側の関数の局所名 `x` を持ち、`class C:` の本体で `x = 1`、その中の `class D:` の本体で `y = x` を書く組と、外側の関数の局所名だけを `z` に改名し `y = z` とした組は同じ文字列（`C` の属性 `x` は残る）。`class C:` の本体で `x = 1` を書き、その中の `class D(x):` を書く組と、`C` の属性と基底クラスを `z` に改名した組は違う文字列（基底クラスは `C` の本体の属性 `x` を読む）。関数 `f` の局所名 `x`、その中の関数 `g` の `global x`、`g` の中の `class C:` の本体の `y = x` を持つ組と、`f` の局所名 `x` だけを `z` に改名した組は同じ文字列で、`g` の `global` と `y = x` の名前を `w` に変えた組とは違う文字列（`y = x` はモジュールの `x` を読む）。`class` の代わりに `g` の中の関数 `h` が `return x` を書く組も同じ結果になる |
| `_outline` | この表の `normalized_body` の行で「同じ文字列」になる組は、どれも同じ外形を返す（外形で絞って取りこぼさない）。docstring の有無だけが違う 2 本は同じ外形 | 本体の直下の文の数が同じでも、型が違う組（`return` と `if`）は違う外形 | `async` の違う組・キーワード専用の引数の数が違う組は違う外形 |
| `_shape` | この表の `normalized_body` の行で「同じ文字列」になる組は、どれも同じ形を返す（形で絞って取りこぼさない）。名前だけが違う 2 本は同じ形。内側の関数の引数の型注釈・返り値の型注釈・docstring・デコレータだけが違う 2 本は、同じノードの数と同じ形。本体に内側の `class` を持ち、そのメソッドの引数の型注釈だけが違う 2 本も、同じノードの数と同じ形で、`normalized_body` も同じ文字列を返す | 本体のノードの数が閾値ちょうどの関数は数えた数が閾値と等しく、docstring だけを足しても数は変わらない | 本体のノードの型が 1 つ違う組（`a - b` と `a + b`、`a - b` と `a - b.c`）は違う形。内側の `class` の docstring だけが違う 2 本は、`normalized_body` が違う文字列を返す（クラス自身の情報は比べる範囲に入る） |
| `_key` | 同じソースの関数を正規化した木と、その木の各関数とクラスに `type_params=[]` を足した写し（3.12 以降の形を同じプロセスで作る）で、同じ文字列。`kind=None` の `Constant` と、そのフィールドを持たない写しで同じ文字列 | 空でない list のフィールドは省かない | — |
| `same_bodies` | 同じ本体で名前の違う 2 つの関数を別のファイルに置くと 1 件。本体の中に内側の関数を持ち、内側の関数の引数の `: int`・返り値の注釈・docstring・デコレータだけが違う 2 本を、名前を変えて別のファイルに置くと、比べる範囲のノードの数が `min_body_nodes` 以上なら 1 件（外形と形の段で外れず、正規化まで残る。生の `ast.walk` で形を作る実装では 0 件になり落ちる）。外形の組が 1 つのファイルだけか 1 種類の関数名だけの関数には `_shape` を呼ばず、形の組が同じ条件の関数には `normalized_body` を呼ばない（差し替えて呼ばれた関数を数える）。外形の段を省いて全関数に `_shape` を当てた場合と、同じ指摘を返す。`kept` に渡した関数には `normalized_body` を呼ばず、渡した文字列で組を作る | 同名の 3 本のうち 1 本を改名すると 2 件。名前の分かれた既存の組へ別の名前のコピーを足すと 1 件増える | 本体の違う同名の組は 0 件。同じファイルの中だけの組は 0 件。同じ本体で名前も同じ組は 0 件（`copy-dup` が数える）。2 本の組を両方 `copy_dup.kept` の 1 項目に載せると 0 件。その組の片方と同じ本体を、別のファイルへ別の名前でコピーすると 1 件である。指摘の付く先は、新旧のファイルの並びで決まる（「共通にせず残す関数」の数え方の表）。新しいファイルが（ファイル, 行）の順で載せた組より後ろなら、指摘は新しい関数に付き、文と `related` は載せた組の代表を指す。新しいファイルが前なら、新しい関数が組の元になり、指摘は載せた組の代表に付き、文と `related` は新しい関数を指す。テストは両方の並びのファイル名を明示して置く。組の 2 本のうち 1 本だけを載せた項目（`functions` が 1 本）は、`load_rules` が `CheckError`。組の 1 本と、本体の違う組の外の関数を 1 項目に載せると、`check_body` が `CheckError`（「共通にせず残す関数」の「確かめ」）。同じファイルの最上位に同じ名前の関数を 2 つ置き（`typing.overload` の宣言と実装の形）、その（パス, 名前）を項目に載せると、`check_body` も `--only copy-dup` の入口も `CheckError`。`body` が `differs` の項目は `same_bodies` の数え方に当てない |
| `copy_dup.check`（`copy-dup`） | 既存のテストが通る。`ndf check` の入口を同じプロセスで呼び、基準を超える木で、辞書順で既存のファイルより後に来る新しいファイルへ同名の関数を足し、変更したファイルをその新しいファイルだけにすると、結果に基準超過の要約に加えて、`同じ名前の関数 …` で始まる指摘が 1 件残り、その文に新しいファイルがある（`related` の条件。`--only` は渡さない）。`a.py` と `b.py` に、本体の違う同名のラッパー `load`（それぞれ違う引数で共通の関数を呼ぶ）を置き、`body` を `differs` にした項目に載せると、`copy-dup` は 0 件で `config_broken` にもならない | — | `differs` の項目で、関数の名前がそろっていないと `load_rules` が `CheckError`。`differs` の項目の関数の一方を消すと `CheckError`。`differs` の項目の 2 本のうち一方の本体を、もう一方と同じ処理（名前と局所変数名だけが違う形を含む）に書き換えると、`ndf check --only copy-dup` の入口を同じプロセスで呼んだ結果が `config_broken` になり、当たらない項目として `differs` の項目が出る。本体の違う同名の公開関数（ラッパーでない）の組も、`differs` の項目に載せると `copy-dup` は 0 件。同名の関数を持つ 2 つのファイルを 1 項目に載せると 0 件。同じ名前の関数を 3 つ目のファイルへ足すと 1 件。項目の関数の一方の本体を変えると、`ndf check --only copy-dup` の入口を同じプロセスで呼んだ結果が `config_broken` になる（`check_body` を当てない経路でも、本体の変わった組を例外にしない） |
| `check_body` | `ndf check` の入口を同じプロセスで呼び、基準の行を持つ `ratchet.json` の下でコピーを足すと、`copy-dup-body` が基準を超えて失敗する（テスト設計の 7）。本体が違う同名の関数の組を置いた木で、改名の前は `copy-dup` の関数の指摘が 1 件で入口が通り、片方を改名した後は基準を下げる前に失敗し、`--write-spec` で基準を下げた後は `copy-dup` と `copy-dup-body` の両方が基準と一致して通る（テスト設計の 8。受け入れ条件 8 の「改名した差分が既存の `copy-dup` で落ちない」を、`kept` の集計を入れた後の名前の集計で確かめる） | 辞書順で既存のファイルより前に来る新しいファイルへコピーを足し、変更したファイルをその新しいファイルだけにすると、結果に基準超過の要約に加えて、そのコピーの組の `copy-dup-body` の指摘が 1 件残り、その文に新しいファイルの関数がある。同じ木に、変更したファイルと関係しない既存の組（どちらの関数も変更していないファイルにある）も置き、その組の指摘は残らない | 件数が基準より少ないと、基準を下げてコミットするよう求めて失敗する（今の `ratchet._verdict`）。`ndf check --write-spec` で基準を下げた後は、件数が基準と一致して通る（テスト設計の 12）。`rules.json` から `copy_dup.min_body_nodes` を外すか 0・真偽値・文字列にすると、入口が traceback でなく `config_broken` の結果 JSON を返す。`copy_dup.kept` の項目の `reason` が空・項目に当たる関数が無いと、同じく `config_broken` |

`check_body` の入口のテストは、`run.main` を同じプロセスで呼び、子のプロセスを 1 回も起動しない。変更したファイルによる絞り込みを確かめるので、`--only` は渡さない。`--only copy-dup-body` を渡すと、`run._parts` が `ratcheted` に `listed=True` を渡し、`ratcheted` は `_changed_paths` を呼ばずにすべての指摘を残す。そのため、`related` の条件を実装し忘れても、テストが通ってしまう。

`--only` を渡さないと、ほかの規則も当たる。`run.main` とほかの規則が起動する子のプロセスは次のとおりで、テストはそれぞれを差し替える。

| 起動する箇所 | 起動するもの | 差し替える先 | 差し替えた値 |
| --- | --- | --- | --- |
| `run.main` の検査の前 | `git rev-parse --show-toplevel` | `run._repo_root` | テスト用のリポジトリの根 |
| `ratcheted` が基準超過の指摘を変更ファイルで選ぶとき | `git diff`・`git ls-files` | `run._changed_paths` | テストで決めた変更ファイルの集合 |
| `smell_findings`（ほかの規則） | ruff | `run.lint.scan` | 指摘の無い結果（既存の `tests/checks/test_limits_readers.py` と同じ形） |

テストが確かめるのは、結果のうち `copy-dup-body` の指摘だけである。ほかの規則の指摘は確かめない。

オプションを渡すテストは、オプションごとに次の箇所も差し替える。差し替え先は、Git を起動する関数の呼び出しの経路で決まる。

| オプション | Git を起動する箇所 | 差し替える先 |
| --- | --- | --- |
| `--ratchet-base` | `ratcheted` → `_ratchet_base` の `git cat-file` | `run._ratchet_base` |
| `--write-spec`（件数が基準より少なく、基準を下げるとき） | `ratcheted` が直接呼ぶ `_git_stdout` の `git rev-parse HEAD` | `run._git_stdout`（`rev-parse HEAD` の呼び出しに、決めたコミットの値を返す） |

`--write-spec` だけを渡すテストで `run._ratchet_base` を差し替えても、基準を下げる経路の `rev-parse HEAD` は止まらない。`--ratchet-base` を渡さないとき、`_ratchet_base` は Git を起動しない。

## 子の表と `child-deps`

満たす決定: 決定 1・6、受け入れ条件 1・10・11

分け方の理由: 子の表の変更は設計書の「子の表の変更」の 1 行だけで、X0 の `packages` に `ndf.safe_read` を足す。決定 6 の条件 2 のために、`child-deps` が表のすべての子について輪を見つけるようにする。輪の判定は、今の `closure` が閉包をたどる途中で見つける処理をそのまま使い、新しい関数 `_every_closure` が表のすべての子について `closure` を 1 回ずつ呼び、子ごとの閉包の表を返す。輪を見つける処理を 2 か所に書かないためである。これまで、`import_findings`（`_reach` を通して）と `_table_findings` は、それぞれ必要な子の閉包を `closure` で計算している。この設計では、`check` が `_every_closure` の表を 1 回だけ作り、`import_findings` と `plan_findings`（`_table_findings`）へ渡す。全行の輪の検査と既存の検査が同じ走査の結果を使い、同じ閉包を 2 回計算しない。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `_every_closure` | `src/ndf/checks/child_deps.py` | 新設 | `_every_closure(children: Children) -> dict[str, frozenset[str]]` | 表のすべての子について `closure` を 1 回ずつ呼び、子の記号 → 閉包の表を返す。輪があれば `CheckError` を送出する |
| `check` | `src/ndf/checks/child_deps.py` | 変更 | 変えない | 指摘を集める前に `_every_closure` を 1 回呼び、その表を `import_findings` と `plan_findings` へ渡す |
| `import_findings`・`_reach` | `src/ndf/checks/child_deps.py` | 変更 | 引数に閉包の表 `closures: Mapping[str, frozenset[str]]` を足す | `closure` を呼ばず、表から閉包を引く |
| `plan_findings`・`_table_findings` | `src/ndf/checks/child_deps.py` | 変更 | 引数に閉包の表 `closures: Mapping[str, frozenset[str]]` を足す | `closure` を呼ばず、表から閉包を引く |

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_every_closure` | `needs` に輪がある | 子の表の書き間違い | `closure` | `CheckError` を送出し、検査を止める | `ndf check` が `config_broken` と、輪をたどった子の並びを出す | 表を直して再実行する |

### 単体テストの観点

| 関数 | 正常 | 異常 |
| --- | --- | --- |
| `check` | 今の表で、`ndf.safe_read` を読む 17 ファイルと X0 の行に違反が出ない（受け入れ条件 1 のうち、実際にある import の確かめ。import の無い子も含めて、`packages` を持つすべての子の `needs` の閉包に `ndf.safe_read` の所属先が入ることは、`test_safe_read.py` で `child_deps.load_children`・`closure`・`owner` を実際の表に当てて確かめる。所属先の子自身は自分で読めるものとして通し、ほかの子は追補の `needs` を含めない各子自身の `closure` で確かめる。追補を含める `_reach` では、子自身の `needs` から X0 を外しても追補の経路で通ってしまう） | どのモジュールも持たず、子の表の `tables`（データの表ごとに、その表へ書く子を並べた欄）にも載らない子を 2 つ置き、互いを `needs` に挙げて循環させると、`CheckError` で止まる（テスト設計の「10（輪）」）。`ndf.safe_read` を X0 の `packages` に足さないと、オーナーの無いモジュールとして指摘が出る |

## 直し方の決まりと、worker・修正担当への指示

満たす決定: 決定 6・7、受け入れ条件 9・10・11

分け方の理由: 決まりの本文は `checks/README.md` にだけ書く（決定 7）。`children.json` の `summary` には、実装の PR の中で行ってよい子の表の変更（決定 6 の条件を満たす `needs` の追加）の要点だけを足す。worker（1 つの作業を受けて実行するエージェント）と修正担当は別のエージェントで、指示の置き方が違う。worker には定義の文だけを置き、README は読ませない。修正担当には、宣言したプロジェクトでだけ、README を読む項目を指示に足す。

#### worker への指示

worker には、どのプロジェクトにも当てはまる指示だけを渡す（文は設計書の決定 7 の 1）。指示の文の正本は `agents/worker.md` の 1 か所だけに置き、もう 1 つの起動の経路は、起動のたびにその文を読んで規則文へ足す。worker を起動する経路が 2 つあり、それぞれが別の文を読むためである。

| 起動の経路 | worker が読む規則 | この指示の置き場所 |
| --- | --- | --- |
| supervisor が `ndf:worker` のエージェントを起動する | エージェントの定義 | `agents/worker.md` の「守る規則」。指示の段落を `<!-- ndf-copy-dup-worker-begin -->` と `<!-- ndf-copy-dup-worker-end -->` の 2 行で囲む（正本） |
| プランから `ndf answer work` で起動する（`progress/gate/entry.py` の `work_prompt` が `contracts/worker/prompt.md` から起動指示を組み、`ndf worker run` が `core/worker.py` の `system_prompt` で規則文を渡す） | `system_prompt` が組む規則文。エージェントの定義そのものは読まない | 文を持たない。`system_prompt` が、新しい関数 `copy_dup_rule` で、プラグインの根（呼び出し元が渡す `skills_dir` の親）の `agents/worker.md` から 2 行の印の間を読み、`WORK_RULES` の後ろに足す |

この指示の文を 2 か所に手で書かないのは、片方だけが更新されると、同じ copy-dup の指摘に対して、起動の経路によって直し方と `gate` の判断が分かれるためである（Value 11「同じ規則・定数・処理は 1 か所にまとまり、ほかはそこを参照する」）。読み方は、手順の Skill の本文を規則文へ載せる今の `skills_section`（`PAUSE_SKILLS`）と同じく、プラグインの中のファイルを起動のたびに読む形に倣う。囲む印で範囲を決めるのは、文書の基準の「現状と改善の案の書き分け」を印の 2 行で切り出す `contracts/writing.py` の `DISTINCTION_BEGIN`・`DISTINCTION_END` に倣うためで、見出しの文を変えても範囲が変わらない。`agents/worker.md` が読めないか、印が 1 組でなければ、`copy_dup_rule` は `WorkerError`（`precondition`）を送出し、worker を起動しない。Skill の本文を読めないときと同じ扱いで、指示の欠けた worker を起動しないためである。増える処理は、`ndf worker run` の起動ごとのファイルの読み取り 1 回で、Git や GitHub の要求は増えない。

前景で待つことなど、`WORK_RULES` と `agents/worker.md` に今も別々に書かれているほかの規則は、この設計では動かさない。この設計で足す指示だけを 1 か所に置く。既存の規則の二重の記載をまとめる作り直しは、この設計の範囲の外である。`contracts/worker/prompt.md` は作業ごとの入力を渡す雛形で、規則を置く場所ではないので変えない。

worker.md には README のパス・見出し・対象のパスを書かず、worker に README を読ませる経路も置かない。前の版の設計にあった、`records mvv current --readme` で README のコミットを決め、起動指示の MVV の欄に README の行を載せ、worker.md から読ませる経路は、設計の承認での利用者の変更要求（案 A）により、この設計から外した。前提から決め直す必要のある 3 点（プランから起動する worker の起動指示に MVV の欄が無い・スプリントブランチ宛ての実装で読むブランチが違う・宣言のファイルが Git で追跡されている）は、worker への経路について、別の Issue（ https://github.com/devbasex/ai-plugins/issues/5600 ）で扱う。3 点目のうち修正担当の側は、この設計で、取得元を確かめたコミットから宣言を読むことで解く（下の「確かめたコミットの宣言」）。そのため、この設計は、この経路のための変更（`records/cli.py` の `records mvv current` に `--readme` を足すことと、`project-mvv.md`・`docs/contracts/commands.md`・`conductor-entrypoints.md`・`agent-layers.md` の変更）を行わない。`records/cli.py` の `_existing_refusal` を `ndf.safe_read` へ寄せる変更（Task 4）は、この経路と別なので行う。

worker の指示は、関数の指摘だけに当てる。指摘の種類は、指摘の文の書き出しで見分ける（設計書の「処理の流れ」）。

| 指摘 | 書き出し | worker の扱い |
| --- | --- | --- |
| `copy-dup` の関数の指摘 | `同じ名前の関数 '<名前>' が …` | 中身が同じ関数を改名で通さない。共通の関数にまとめられれば直す。まとめられなければ直さず、`gate` で返す。中身の違う同名の関数は名前で分けてよい。ただし、その名前が外から呼ばれている（公開している関数・エントリーポイント・設定や文書から名前で参照される）ときは名前を変えず、`gate` で返す。外から呼ぶ側を壊さないためである |
| `copy-dup-body` の指摘 | `copy-dup-body` の規則名 | 同上（どれも中身が同じ関数の組） |
| `copy-dup` の文字列の指摘 | `同じ文字列 '<文字列>' が …` | 今までどおり直す |

worker は `copy_dup.kept` を自分で足さない。残すかどうかは呼び出し契約と副作用の判断で、README の決まりを読まない worker には判断の材料が無いためである。supervisor から起動した worker が `gate` で返した指摘は、呼び出し元が判断し、その変更の PR では、修正担当が README の決まりで直す。プランから起動した worker が `gate` で返した後の扱いは、設計書の決定 7 の 1 で決めている。この設計では新しい経路を足さず、今のプランの `gate` の扱いのとおり、呼び出し元が報告に書かれた指摘を読んで判断する。まだ PR が無く、今の `retry` は呼び出し元の判断を次の worker へ渡す手段を持たないので、判断を worker へ渡す経路は、worker に README を届ける経路と合わせて別の Issue（ https://github.com/devbasex/ai-plugins/issues/5600 ）で設計する。

#### 修正担当への項目を足す条件

項目を足すのは、修正担当を起動するときに、次の 3 つがそろったときである（下の「宣言を読む場所と、採用しない条件」「確かめたコミットの宣言」「README を手順として採用する条件」）。

- 確かめを始めるきっかけがある。MVV のスナップショットのコミット（`_Run.snapshot.commit`）の `.ndf/review.json` に `copy_dup` のキーがあるか、PR の今のマージ先が、スナップショットを読んだブランチ（`_Run.mvv_branch`）と違うときである
- 取得元と通信を確かめたリモートから、PR の今のマージ先を取得できた
- 取得したコミットの `.ndf/review.json` に有効な宣言がある

PR の差分が対象のパス（`code`）の下を含むかは条件にしない。修正担当は、元の差分に無い対象のパスの下のファイルを、直しの中で初めて変えることがあるためである。たとえば、元の PR が対象の外の `docs/tools/x.py` だけを変え、その関数と同じ名前の関数が対象の中の `plugins/ndf/src/ndf/y.py` にあると、修正担当は、共通の関数を対象の中に置くことがある。

README を読むかどうかは、項目の文で決める。修正担当は、copy-dup の関数の指摘か `copy-dup-body` の指摘を直すために、対象のパスの下のファイルを 1 つでも変えるときに、変える前に README の節を読む。対象のパスの下かどうかは、変えるファイルのリポジトリの根からの相対のパスが `code` で始まるかで決める（`code` は `/` で終わる。下の「関数の仕様」の `CopyDupDecl`）。指摘の位置、元の差分、指摘を知った経路（レビューの指摘・CI の失敗・自分で打った `ndf check`）は問わない。`copy-dup` は複数のファイルを 1 つの指摘にまとめ、辞書順で先頭のファイルを指摘の位置にするので、位置が対象の外でも、直しで対象の中を変えることがあるためである。文字列の指摘と、対象のパスの下を変えない直しでは読まない。

費用が増える箇所なので、次の案と比べた（Value 2「費用が増える仕組みを足すときは、その理由と代わりの案が示される」）。

| 案 | 増える処理 | 対象の外の差分から対象の中を変える直しに README が届くか | 採否 |
| --- | --- | --- | --- |
| 宣言したプロジェクトでは修正担当の起動ごとに項目を足し、読むかどうかは項目の文で決める（この設計） | 修正担当への指示に項目の文が 1 つ（`requirements_copy` の項目と同じく数文）。Git と GitHub の呼び出しは、修正担当を起動するラウンドでだけ、項目を組む前に増える。修正担当を起動しないラウンドと起動では増えない。回数は下の「README を手順として採用する条件」の表にある。README の読み取りは、対象の中を変えて関数の指摘を直す起動だけ | 届く | 採る |
| 差分が対象のパスの下を含むときだけ項目を足す（前の版の設計） | 差分が対象の外だけの PR では 0 | 届かない | 採らない |
| 修正担当の直しが対象の中を変えたと分かってから、README を読む項目を足して修正担当をもう一度起動する | 該当する直しごとに、修正担当の起動が 1 回増える | 届くが、決まりを読まずに直した後になる | 採らない |

#### 宣言を読む場所と、採用しない条件

宣言は、作業ブランチの作成者が書き換えられないコミットからだけ読み、2 つの役目でコミットを分ける。メインディレクトリの `.ndf/review.json` の `copy_dup` は、どちらの役目にも使わない。

1. **確かめを始めるかの判定（きっかけ）**: 修正担当を最初に起動するときに、MVV のスナップショットのコミット（`_Run.snapshot.commit`）の `.ndf/review.json` を読む。このコミットは、起動の始めの同期でリモートのマージ先から取得したもので、作業ブランチの作成者は書き換えられない。あわせて、修正担当を起動するラウンドごとに、PR の今のマージ先の名前を GitHub から読む（下の F2）。次のどちらかに当たれば、取得元と通信を確かめる（下の「README を手順として採用する条件」）
   - スナップショットのコミットに `copy_dup` のキーがある
   - PR の今のマージ先が、スナップショットを読んだブランチ（`_Run.mvv_branch`）と違う。`--base` に PR のマージ先と違うブランチを渡した起動と、レビューの途中で PR のマージ先が付け替えられた起動が当たる。このときのスナップショットは PR の今のマージ先の内容ではないので、スナップショットに宣言が無くても、今のマージ先に宣言が無いとは言えない

   どちらにも当たらなければ、宣言の無いプロジェクトとして、確かめも注意もしない。この場合に増えるのは、きっかけを読む Git（ファイルが無ければ 1 回、あれば 3 回）と、修正担当を起動するラウンドごとの GitHub の要求 1 回で、Git の通信はしない。確かめた結果、今のマージ先のコミットに宣言が無いときも、項目も注意も足さない
2. **修正担当に渡す値**: `code`・`readme`・`section` は、取得元と通信を確かめたリモートから取得した、PR の今のマージ先の先頭のコミットの `.ndf/review.json` から読む。このコミットがスナップショットのコミットと同じなら、きっかけで読んだ内容をそのまま使う

メインディレクトリの宣言を使わないのは、作業ブランチの作成者が値を決められるためである。`.ndf/review.json` は Git で追跡されているので、メインディレクトリのファイルは、そこにチェックアウトしたブランチの内容になる。PR の作成者の作業ブランチをメインディレクトリにチェックアウトしていると、その作成者は次のことができてしまう。

- 値を使うと、`readme` や `section` を変えて、マージ先にある別の文書の別の節を手順として読ませられる
- きっかけに使うと、`copy_dup` を消して、マージ先で承認された手順の配布を止められる
- 形を検証すると、形を崩して、取得元を確かめる前にレビューを止められる

きっかけを修正担当の起動時にスナップショットのコミットから読むので、宣言をマージ先へマージした後の最初の起動でも、その起動の始めの同期で取得したマージ先から宣言を読める。部分クローンで `.ndf/review.json` の本文が手元に無いときは、そのファイルの本文だけを取得してから読む（下の「確かめたコミットの宣言」）。値は確かめた取得のコミットから読むので、レビューの途中で別の PR がマージされても、宣言と README が変わっていなければ結果は変わらない。そのため、同じ PR と同じ宣言・README なら、初回の起動でも起動し直しても、項目の有無は変わらない（Value 3「同じ操作を打ち直しても、結果は 1 回打ったときと変わらない」）。

`read_settings` は `copy_dup` を読まず、今のまま変えない。`ReviewSettings` にも宣言を持たせない。今の `read_settings` は知らないキーを拒まないので、メインディレクトリの `copy_dup` を消しても、形を崩しても、値を不正にしても、レビューの結果は変わらない。重点・上限・会話の保存の読み方も今のまま変えない。これらは修正担当に手順を渡す値ではなく、この設計の範囲の外である。

宣言の型（`CopyDupDecl`）と検証（`copy_dup_of`）は、`fixer_sessions_of` と同じく `domains/crossreview/criteria_decide.py` に置く。宣言を使うのは cross-review だけなので、`ndf.contracts` に置く必要が無い。形の誤りは、`criteria_decide.ReviewDeclInvalid` を今のまま使い、例外の型を動かさない。`ndf.contracts` から cross-review の例外を読む向きの依存は生じない。

きっかけをどこから、いつ読むかは、次の案と比べて決めた（Value 2・Value 3）。

| 案 | 作業ブランチの作成者にできること | 増える処理 | 採否 |
| --- | --- | --- | --- |
| 修正担当を最初に起動するときに、MVV のスナップショットのコミットの宣言を読み、修正担当を起動するラウンドごとに PR の今のマージ先がスナップショットのブランチと同じかを確かめる（この設計） | 無い | 修正担当を起動する起動ごとに Git 3 回（ファイルが無ければ 1 回）と、修正担当を起動するラウンドごとに GitHub の要求 1 回。修正担当を起動しない起動では 0 | 採る |
| スナップショットのコミットの宣言だけで決め、宣言が無ければ GitHub の要求も打たない（前の版の設計） | 無い | 修正担当を起動する起動ごとに Git 3 回（ファイルが無ければ 1 回）。宣言の無いプロジェクトでは GitHub の要求は 0 | 採らない。`--base` に PR のマージ先と違うブランチを渡した起動と、レビューの途中で宣言済みのブランチへマージ先を付け替えた起動では、今のマージ先に宣言があっても手順が届かない |
| マージ先を取得する直前に、手元の追跡参照のコミットの宣言を読む（前の版の設計） | 無い | 宣言の有無によらず、すべての起動で Git 1 回 | 採らない。宣言をマージした後の初回の起動では、取得の前の追跡参照がまだ宣言を含まず、項目が入らない。部分クローンでは宣言の本文が手元にそろわず、起動し直しても項目が入らない |
| メインディレクトリの宣言を読む（前々版の設計） | 宣言を消して手順の配布を止める。形を崩してレビューを止める | 0 | 採らない |
| 実行者の設定（リポジトリの外）で有効にする | 無い | 0 | 採らない。宣言はリポジトリの決まりで、同じリポジトリの実行者の間で同じであるべきものを、実行者ごとの設定に分けることになる。有効にしていない実行者の修正担当には手順が届かない |
| きっかけを持たず、修正担当を起動するたびに取得元と通信を確かめる | 無い | GitHub の要求はこの設計と同じ。宣言の無いプロジェクトでも、修正担当を起動する起動ごとに、HTTPS で Git 8 回以上（`git remote get-url` 1・`git config` 4・`ls-remote` と取得 2・宣言の読み取り 1 以上）と通信 | 採らない。宣言の無いプロジェクトに、通信と Git の起動が増える |

#### 確かめたコミットの宣言

`_commit_decl` は、指定したコミットの `.ndf/review.json` から宣言を読む。きっかけ（スナップショットのコミット）と、値（確かめた取得のコミット）の両方で、同じ関数を使う。本文が手元にあるかどうかで、ファイルの種類の判定と戻り値が変わらないよう、どちらの場合も次の順に読む。

1. `ensure_blob(g, remote, commit, ".ndf/review.json")` で、ツリーの項目の種類と、本文が手元にあるかを確かめる（Git 2 回。部分クローンで本文が手元に無ければ、本文だけを取得して確かめ直す Git 2 回を足す）。項目が無ければ `absent`、シンボリックリンクなど通常のファイルでなければ `irregular`、パスの上のツリーが手元に無ければ（ツリーを省く部分クローン）`treeless`、本文の取得のコマンドが失敗すれば `unfetched`、取得しても本文が無ければ `missing` で終える
2. `present` のときだけ、`g.pinned().blobs(f"{commit}:.ndf/review.json")` で本文を 1 回読む（Git 1 回。遅延取得なし・置換参照なし）
3. JSON として解析し、`copy_dup_of` で宣言を取り出す

`Git.blobs` はシンボリックリンクも blob として返すので、本文を読む前に必ず 1 のモードの判定を通す。そのため、`.ndf/review.json` がシンボリックリンクなら、本文が手元にあってもなくても `irregular` になる。

きっかけを読むとき、本文を取得するリモートは、起動の始めの同期で使ったリモート（`_Run.remote`）で、この時点では取得元と通信をまだ確かめていない。それでも、読む blob の ID は、手元にあるコミットのツリーから決まる。Git のオブジェクトは中身のハッシュ値で名前が決まるので、どこから取得しても、その ID の中身は同じである。きっかけで読んだ値は、確かめを始めるかの判定にだけ使う。修正担当に渡す値は、確かめた取得のコミットから読む。

結果は次の 3 つに分かれる。

| 結果 | 当たる場合 | 扱い |
| --- | --- | --- |
| 宣言が無い | ファイルが無い（`absent`）、`copy_dup` のキーが無い | 項目を足さず、注意も残さない。宣言の無いプロジェクトと同じに動く。きっかけで宣言が無く、PR の今のマージ先がスナップショットを読んだブランチと同じなら、`readme_source_ok` は呼ばない |
| 宣言を読めない | 通常のファイルでない（`irregular`）、ツリーが手元に無い（`treeless`）、取得しても本文が無い（`missing`）、JSON として読めない、JSON の object でない、形が違う（`ReviewDeclInvalid`） | 項目を足さず、注意を 1 行残す。レビューは止めない。マージ先の宣言は実行者がその場で直せず、項目が無くても修正担当は動けるためである |
| 宣言を今は読めない | 本文の取得のコマンドが失敗した（`unfetched`）。通信の一時的な失敗のことがある | 項目を足さず、注意を 1 行残す。結果を残さず、次に修正担当を起動するラウンドで読み直す。レビューは止めない。利用者が起動し直す必要は無い |
| 宣言がある | 有効な `copy_dup` を読めた | きっかけなら `readme_source_ok` へ進む。値なら README の本文をそろえる |

確かめた取得のコミットで宣言を読めたら、その `readme` について `ensure_blob` で README の本文を手元にそろえる。F1〜F5 を通過し、宣言を読めて、README の本文を手元にそろえられた場合にだけ、`_Run.readme_decl` に宣言を、`_Run.readme_commit` にコミットを記録する。宣言か README の本文の取得のコマンドが失敗した（`unfetched`）ときは、F5 の失敗と同じく結果を残さず、次に修正担当を起動するラウンドでやり直す。

ai-plugins では、宣言を足す実装の PR がマージ先へマージされるまで、マージ先のコミットに宣言が無いので、項目は足されない。宣言が効くのはマージの後で、マージの後の最初の起動から効く。

| 案 | 修正担当に渡す値を決められる人 | 増える処理 | 採否 |
| --- | --- | --- | --- |
| 確かめた取得のコミットの `.ndf/review.json` から読む（この設計） | PR のベースリポジトリのマージ先へ変更を入れられる人 | 取得のコミットがスナップショットのコミットと同じなら 0（きっかけで読んだ内容を使う）。違えば Git 3 回（部分クローンで本文が手元に無ければ 5 回） | 採る |
| メインディレクトリの宣言の値をそのまま使う（前々版の設計） | メインディレクトリにチェックアウトしたブランチの作成者 | 0 | 採らない。作業ブランチの作成者が読ませる節を変えられる |
| 宣言を利用者の設定（リポジトリの外）に置き、設定の Skill で承認する | 実行者 | 0 | 採らない。宣言はリポジトリの決まりで、同じリポジトリの実行者の間で同じであるべきものを、実行者ごとの設定に分けることになる |


### 読ませる README の版と、読む時点

修正担当が手順として読むのは、取得元と通信を確かめたリモートから取得した、PR の今のマージ先の先頭のコミットの README だけにする。作業ツリーの README も、差分の比較元のコミット（`RunConfig.base_commit`）の README も、PR の作成者が書き換えられることがあるためである。

- 作業ツリーの README は、レビューしている PR の作成者が書き換えられる。従わせると、PR の作成者が、実行者の承認を経ずに修正担当の手順を差し替えられる
- 差分の比較元は、承認を経てマージされた内容とは限らない。`reviewed_pr.synced_base` は、`--base` にコミットを渡されると、そのコミットを比較元にする。複数の小さな PR を 1 本の作業ブランチへマージしてから、そのブランチ全体の PR をレビューする運用では、`--base` に、小さな PR をまとめた時点のコミットを渡す。そのコミットはレビューする PR のブランチの途中にあり、PR の作成者が書き換えられる
- MVV のスナップショットのコミットは、起動の始めの同期で、確かめていない通信で取得したものかもしれない。また、`--base` に PR のマージ先と違うブランチを渡すと、そのブランチの先頭になる。そのため、README の読み元には使わない

起動の引数によらず、README を読むコミットは同じ決め方になる。

| 起動の引数 | README を読むコミット | 差分の比較元（`base_commit`） |
| --- | --- | --- |
| `--base` がブランチ | 修正担当を起動するときに、確かめたリモートから取得した、PR の今のマージ先の先頭 | 渡したブランチの先頭 |
| `--base` がコミット | 同上 | 渡されたコミット |
| `--follow-base` | 同上 | PR のマージ先の先頭 |

このコミットは、修正担当を最初に起動するときに決め、PR のマージ先が変わらない限り、同じ起動の後のラウンドでも変えない。マージ先が付け替えられたときだけ、新しいマージ先で決め直す（下の「README を手順として採用する条件」）。起動の途中で別のセッションがマージ先を取得し直しても、読む手順は変わらない。PR が README を変えていれば、その変更はレビューの対象の差分として扱い、手順としては使わない。

MVV のスナップショットのコミットと、README を読むコミットは、レビューの途中でマージ先が進むと別のコミットになる。どちらも、PR のベースリポジトリのマージ先へ変更を入れられる人が決めた内容なので、信頼の境界は同じである。この設計では、版をそろえるために README を渡さないことはしない。そろえると、レビューと無関係なマージがあっただけで手順が届かなくなるためである。

#### README を手順として採用する条件

MVV の確かめを通ったことだけでは、README を手順として渡す根拠にならない。`mvv.of_base` が確かめるのは MVV の本文と承認の記録で、同じコミットの README が承認されたことは確かめないためである。また、今の `reviewed_pr.synced_base` が取得元のリモートと PR のベースリポジトリの一致を確かめるのは、`--follow-base` の起動だけである。通常の `--base` では、渡したブランチの先頭を使う。コミットを渡したときも、作業場所のリモートから、マージ先と同じ名前のブランチを取得する。これまでの `Git.remote_repo` と `fetch_repo` は、ホスト名が `github.com` なら `http://` や `git://` の URL からもリポジトリの名前を取り出していた。そのため、README を手順として採用するかの判定には、名前だけでなく URL の形と通信の検証も見る（下の「取得元と通信の確かめ方」）。

そこで、README を手順として渡すのは、読むコミットが「PR のベースリポジトリにある、PR のマージ先のブランチの先頭」を、相手を確かめた通信で取得したものだと確かめられたときだけにする。このブランチを更新できるのは、ベースリポジトリへの書き込み権限を持つ人と、リポジトリのマージの規則（ブランチ保護やマージキュー）を通った変更だけである。手順の README を変える権限は、このブランチを更新する権限と同じとみなす。それより狭く絞るかどうかはリポジトリのブランチ保護の設定で決まることで、NDF は独自の権限の確かめを足さない。この権限の付与は共通原則 C2（認証・認可を変える）に当たるので、設計承認ゲートとリリース承認ゲートの承認資料に載せ、人が見る（設計書の「影響と危険」の「人の承認（共通原則 C2）」）。

確かめは、修正担当を起動するラウンドで、項目を組む直前に行う。F1・F2 は、修正担当を起動するラウンドごとに確かめる。F3〜F5 は、F2 の後にきっかけがあるとき（上の「宣言を読む場所と、採用しない条件」の 1）だけ、この順で確かめる。F1・F2 は `fixer._readme_commit` が、F3〜F5 は `reviewed_pr.readme_source_ok` が行う。前の確かめが偽なら、そこで終え、後ろの確かめの Git と GitHub の要求を打たない。

1. **F1**: PR を読む `Reader`（`_Run.pr_reader`）か、PR のベースリポジトリ（`_Run.target_repo`）が無ければ偽（何も呼ばない）
2. **F2**: PR の今のマージ先の名前を、`Reader.current_base()` で GitHub から 1 回読む（REST の要求 1 回。`GET /repos/<リポジトリ>/pulls/<番号>` の `base.ref`）。読めなければ偽。レビューを始める前に読んだ値は使わない。レビューの途中でマージ先が付け替えられることがあるためである
3. **F3**: 同期に使ったリモート（`_Run.remote`）の取得元を `g.remote_source(remote)` で 1 回読む（Git 1 回）。照会に失敗するか、取得元のリポジトリ（`RemoteSource.repo`）が PR のベースリポジトリと違えば偽。起動の引数（`--follow-base` を含む）によらず打つ。`--follow-base` の起動の始めに打つ `check_base_source` の照会は使い回さない。`check_base_source` は、取得元の名前を `Reader.fetched()` の `<所有者>/<リポジトリ>` と比べるだけで、URL の形も通信の種類も返さないためである
4. **F4**: URL の形が安全でない（`RemoteSource.secure` が偽）か、通信の検証（`transport_verified`）を確かめられなければ偽（HTTPS で Git 4 回、SSH で Git 2 回と `ssh -G` 1 回。下の「取得元と通信の確かめ方」）
5. **F5**: `git_remote.fetch_ref(g, remote, f"refs/heads/{<F2 のマージ先>}", probe=True)` で、確かめたリモートからマージ先のコミットを取得する。`probe=True` の `fetch_ref` は、Git の版によらず、確かめたリモートへの `ls-remote` の出力からマージ先のコミットを読み、そのコミットを同じリモートから SHA を指定して取得する（Git 2 回）。`--porcelain` の取得は使わない。`FETCH_HEAD` を書かない取得（下の `--no-write-fetch-head`）では、Git 2.53.0 の `--porcelain` は何も出力せず、取得したコミットを読めないためである（下の「F5 と本文の取得の確かめ」）。照会の出力も、確かめたリモートへの通信で得たコミットである。照会か取得が失敗すれば偽にする（下の「異常系の処理」）

F5 で取得したコミットから、上の「確かめたコミットの宣言」のとおり値を読み、README の本文をそろえる。取得したコミットとスナップショットのコミットが違っても、それだけでは偽にしない。

F5 の取得は、利用者の作業場所の状態を変えず、指定したリモートのほかへ接続しない。`probe=True` の SHA を指定した取得には、次の 7 つを付ける。`ls-remote` には、転送に従わない `-c http.followRedirects=false` だけを付ける。`ls-remote` は、`FETCH_HEAD` を書かず、自動メンテナンスも、サブモジュールと bundle の取得もしないためである。

- `--no-write-fetch-head`: `FETCH_HEAD` を書かない。レビューの途中で、利用者が同じ作業場所で手で取得した結果を上書きしないためである。取得するコミットは、先に `ls-remote` で読んでいるので、`FETCH_HEAD` から読む必要は無い
- `--no-auto-maintenance`: 取得の後に Git の自動メンテナンス（`git maintenance run --auto`）を起動しない。照合のための 1 回の取得で、利用者のリポジトリの整理を始めないためである（[Git の `--no-auto-maintenance`](https://git-scm.com/docs/git-fetch#Documentation/git-fetch.txt---no-auto-maintenance)）
- `--no-write-commit-graph`: 取得の後にコミットグラフを書かない。利用者が `fetch.writeCommitGraph=true` を設定していると、Git は取得の後に、自動メンテナンスとは別の処理としてコミットグラフを書く（[Git 2.38.0 の実装](https://github.com/git/git/blob/v2.38.0/builtin/fetch.c#L2172-L2185)）。そのため `--no-auto-maintenance` だけでは止まらず、取得のたびに、到達できるコミットを対象とするグラフの生成が最大 1 回増える
- `-c http.followRedirects=false`: HTTPS で転送（リダイレクト）に従わない。下の「取得元と通信の確かめ方」
- `--refmap=` と、取得先を持たない refspec（SHA だけ）: 追跡参照を変えない。参照の更新が無いので、更新の拒否も起きない
- `--recurse-submodules=no`: サブモジュールを再帰して取得しない。指定が無いと、利用者の設定 `fetch.recurseSubmodules`（未設定なら既定の `on-demand`）が効き、README を確かめるための取得でも、対象のサブモジュールごとに別の取得が走り、サブモジュールの追跡参照も更新されうる（[Git の fetch の仕様](https://git-scm.com/docs/git-fetch#Documentation/git-fetch.txt---recurse-submodulesyeson-demandno)）
- `-c fetch.bundleURI=`: 設定済みの bundle を取得しない。`git fetch` は、`fetch.bundleURI` が設定されていると、指定したリモートと refspec の処理より先に、その URI から bundle を取得する（[Git 2.53.0 の実装](https://github.com/git/git/blob/v2.53.0/builtin/fetch.c#L2540-L2542)）。指定が無いと、README の確かめだけでも、確かめたリモートとは別の取得元へ接続し、bundle の参照を更新しうる。空の値で打ち消す方法は、Git 自身が子のプロセスの取得で同じ bundle を何度も取得しないために使っているもので（[同じ実装](https://github.com/git/git/blob/v2.53.0/builtin/fetch.c#L2149-L2152)）、2.41 以降は空の URI からは何も取得しない（[Git 2.41.0 の bundle の取得](https://github.com/git/git/blob/v2.41.0/bundle-uri.c#L797-L803)）。2.40 は空の URI を手元のファイルのパスとして写そうとして失敗し、警告を出すだけで、別の取得元へは接続しない（[Git 2.40.0 の実装](https://github.com/git/git/blob/v2.40.0/bundle-uri.c#L338-L351)）。2.39 以前の Git は `fetch.bundleURI` を読まない。設定を確かめて取得を見送る案は採らない。見送ると、bundle を設定した利用者には手順が届かず、確かめのための Git の起動も 1 回増える

`--no-write-fetch-head` と `--no-auto-maintenance` は Git 2.29 からある。`--recurse-submodules=no` と `--no-write-commit-graph` はそれより前からある。cross-review は Git 2.38 以降を求めている（`git merge-tree --write-tree`）ので、新しい要件にはならない。

##### F5 と本文の取得の確かめ

F5 の照会と取得、`ensure_blob` の確かめと本文の取得は、設計で決めた引数の形のまま、対応する下限の Git 2.38.0（ソースから作った）と、手元の Git 2.53.0 で実行して確かめた。`ensure_blob` の (1) の今の形（`<コミット>^{tree}` とパスで絞った `rev-list`）は、3 回目に 2.43.0 を加えて確かめた（下の「ツリーが欠けたときは採用しない」）。1 回目と 2 回目は、前の版の (1)・(2)（`ls-tree` と、`--filter=tree:1` の `rev-list`）で打った記録で、本文の取得と F5 の結果は今の設計と同じ形である。どの確かめも、手元に無いことを `GIT_NO_LAZY_FETCH=1 GIT_ALLOW_PROTOCOL=`（通信を許さない）で確かめてから取得し、取得の後に読めることを確かめた。取得の前後で比べたのは、`.git/config` の中身、`for-each-ref` の結果、`FETCH_HEAD` の中身、`.git/objects/info/` のコミットグラフのファイルの有無である。

**本文が欠ける部分クローン（`--filter=blob:none`）での `ensure_blob`**（2026-12-11 の 1 回目）

1. 取得元のリポジトリを作る。`.ndf/review.json`、根の `README.md`、根の `link.md`（`README.md` へのシンボリックリンク）、50 個のファイルを持つ `sub/deep/` を置く。`uploadpack.allowFilter` と `uploadpack.allowAnySHA1InWant` を有効にする
2. `file://` の URL から `--filter=blob:none --no-checkout` で部分クローンを作る。`fetch.recurseSubmodules=true` を設定する
3. `README.md` と `.ndf/review.json` のそれぞれについて、前の版の `ensure_blob` の (1)〜(3) と同じコマンドを打つ

| 確かめたこと | 結果 |
| --- | --- |
| (1) `ls-tree` の種類とモード | `README.md` は `100644 blob`、`link.md` は `120000 blob` |
| (2) `rev-list --objects --missing=print --filter=tree:1 <ツリー>` | 根のツリーを渡すと 5 行（根のツリー・`.ndf`・`sub` と、手元に無い `README.md`・`link.md` の `?<ID>`）で、`sub/deep/` の 50 個は列挙しない。フィルターなしでは 57 行。`.ndf` のツリーを渡すと 2 行。`GIT_TRACE` に子のプロセスの起動は無い。2.38.0 は `GIT_NO_LAZY_FETCH` を読まないが、遅延取得も起きない |
| (3) 本文の取得 | 終了コード 0。取得の後、`.git/config` は変わらず、`FETCH_HEAD` は無く、`for-each-ref` の結果も変わらない。もう一度 (2) を打つと、その blob の `?` の行は消える |

**同期の後にマージ先が進んだときの F5 と、コミットグラフ**（2026-12-11 の 2 回目）

1. 上と同じ取得元に、`a/b/c/R.md` を足す。`--filter=blob:none --no-checkout` で部分クローンを作り、通常の `git fetch origin` を 1 回打って `FETCH_HEAD` を作っておく。`fetch.writeCommitGraph=true` を設定し、コミットグラフのファイルを消す
2. クローンの後に、取得元のマージ先へ新しいコミットを足す
3. `ls-remote` でそのコミットを読み、手元に無いことを確かめる。7 つの指定を付けた SHA の取得を打つ
4. 比べるため、取得元へもう 1 つコミットを足し、`--no-write-commit-graph` だけを外した取得を打つ。続けて、7 つの指定を付けた本文の取得を打つ

| 確かめたこと | 結果 |
| --- | --- |
| F5 の SHA を指定した取得 | 取得の前は、`ls-remote` で読んだコミットが手元に無かった。取得は終了コード 0 で、取得の後はコミットとそのツリーを読めた。`.git/config`・参照・前からあった `FETCH_HEAD` の中身は変わらず、コミットグラフのファイルも作られなかった |
| `--no-write-commit-graph` を外した取得（比べるための形） | コミットグラフのファイルが作られた。`fetch.writeCommitGraph=true` が、`--no-auto-maintenance` を付けても効くことを示す |
| 7 つの指定を付けた本文の取得 | 手元に無かった blob を取得でき、`.git/config`・参照・`FETCH_HEAD` は変わらず、コミットグラフのファイルも作られなかった |
| `--porcelain` の取得（採らなかった形） | 2.53.0 では、`--no-write-fetch-head` を付けると、新しいコミットを取得しても標準出力が空だった。付けなければ `FETCH_HEAD` の行が出る。2.38.0 は `--porcelain` を知らず、終了コード 129 で断る |

**ツリーが欠ける部分クローン（`--filter=tree:0`）**（2026-12-11 の 2 回目）

1. 同じ取得元から `--filter=tree:0 --no-checkout` で部分クローンを作る。`remote.origin.partialclonefilter` は `tree:0` になる
2. クローンの後に、取得元のマージ先で `a/b/c/R.md` を変えるコミットを足し、F5 の照会と取得を打つ

| 確かめたこと | 結果 |
| --- | --- |
| F5 の取得の後のツリー | コミットは取得できたが、根のツリーは手元に無かった。登録されたフィルターが `tree:0` で、コミットだけが届くためである。通信を許さない `ls-tree --full-tree <コミット> -- a/b/c/R.md` は失敗し、`rev-parse <コミット>^{tree}` も失敗した。Git 2.38.0 では、この `ls-tree` が、接続できずに失敗する遅延取得の `git fetch` の子プロセスを 1 回起こした。2.53.0 では起こさなかった。この結果から、今の設計は欠けたツリーを読むコマンドを打たず、`treeless` で採用を見送る（下の「ツリーが欠けたときは採用しない」） |

2.38.0 は `fetch.bundleURI` を読まないので、`-c fetch.bundleURI=` は効果が無く、害も無い。bundle の取得を止めることは、Git 自身の実装（上の `-c fetch.bundleURI=` の項目のリンク）で確かめた。取得元は `file://` で、GitHub の HTTPS と SSH では打っていない。GitHub が SHA を指定した取得と、blob とツリーの ID だけの取得を受けることは、既存の `fetch_ref` の代わりの経路と、部分クローンの遅延取得が使っている前提と同じである。

取得元や通信の設定を確かめても、それだけでは、手元にあるコミットを取得した通信の証跡にはならない。起動の始めの同期は、確かめていない通信で取得したかもしれないためである。そのため、確かめた直後に、確かめたリモートへ `ls-remote` で照会し、その出力のコミットを同じリモートから取得する（F5）。読むのは照会の出力で、取得の後に追跡参照を読み直した値ではない。追跡参照は、同じ Git ディレクトリを使う別のセッションの取得で動くことがあるためである。確かめから取得までの間に、別の手がリモートの URL や Git の設定を書き換える場合は残る。書き換えられるのは、作業場所の Git の設定を書ける実行者だけで、NDF の脅威の想定（うっかりの誤りと、権限の無い人）の外である。

| 確かめること | 使う値 | 確かめ方 |
| --- | --- | --- |
| 読むブランチが PR の今のマージ先 | F2 で GitHub から読んだ `base.ref` | F5 でそのブランチを取得する |
| 取得元のリモートが PR のベースリポジトリと同じ | F3 で読んだ `RemoteSource`（URL は持たず、リポジトリの名前・URL の形の判定・通信の種類だけを持つ） | `RemoteSource.repo` を `Reader.repo()` と比べる |
| 取得元の通信が相手を認証し、改変を防ぎ、別のリポジトリへ転送されない | F3 で読んだ `RemoteSource` と、Git の設定 | URL の形（`source_of_url`）と、Git の設定でその通信の相手の検証が有効で、転送に従わないこと（`transport_verified`）。詳しくは下の「取得元と通信の確かめ方」 |
| 読むコミットが、確かめた取得の結果である | F5 の `fetch_ref` が返したコミット | そのコミットから宣言と README を読む |

確かめる場所は `fixer._fix_prompt` が README を読む項目を組む直前にする。次の 3 つの場合は項目を組まないので、`_commit_decl` も `readme_source_ok` も呼ばず、Git も GitHub の要求も増えない。

- 同じ PR の前回のレビュー結果をそのまま返して終わる起動（`Start.REUSE`）
- ラウンドの上限を延ばすための予備の回数（予備延長枠）が足りず、担当を起動せずに終わる起動
- 修正担当を起動しないラウンド

同じ起動の 2 回目以降に修正担当を起動するラウンドでは、F2 だけを打ち直す（REST の要求 1 回）。PR のマージ先が、最初に確かめたときと同じ名前なら、最初の結果（`_Run.readme_commit`・`_Run.readme_decl`。採用しなかった結果を含む）を使い回す。名前が変わっていれば、前のマージ先で決めた結果は使わず、新しいマージ先で F3〜F5 と値の読み取りをやり直す。付け替えの後の修正担当への手順を、前のマージ先だけを更新できる人が決められないようにするためである。スナップショットに宣言が無く、PR のマージ先がスナップショットを読んだブランチと同じラウンドでは、F2 の後に F3 以降を打たない。マージ先が別のブランチへ付け替えられたラウンドでは、スナップショットに宣言が無くても、新しいマージ先で F3〜F5 と値の読み取りを行う。次のどれかが起きたときは、通信の一時的な失敗のことがあるので結果を残さず、次に修正担当を起動するラウンドでやり直す。利用者が起動し直す必要は無い。

- F2 の要求の失敗（F2 からやり直す）
- F5 の照会か取得の失敗（F2 からやり直す）
- きっかけの宣言の本文の取得のコマンドの失敗（`ensure_blob` の `unfetched`。きっかけの読み取りからやり直す）
- 確かめたコミットの宣言か README の本文の取得のコマンドの失敗（`unfetched`。F2 からやり直す）

`_drive_rounds` は、`carry.reader` が返した `Reader` を `_Run.pr_reader` に入れる。PR のベースリポジトリは、今の `_Run.target_repo`（`Reader.repo()`）を使う。リモートは、今の `_Run.remote` を使う。

マージ先を `Reader.base()` から読まないのは、2 つの理由による。`Reader.base()` はスレッドの一覧と同じ応答から読んだ値を残しておくので、レビューの途中の付け替えを反映しない。また、まだ一覧を読んでいなければ一覧を読み、一覧の途中のページで例外が起きると、後で一覧を先頭から読み直すことがある。`Reader.current_base()` は PR を 1 回だけ読み、値を残さない。

F1〜F5 のどれかが偽のとき、確かめの途中で例外が起きたときは、README を手順として渡さない（`_Run.readme_commit` を `None` にし、項目を足さない）。レビューは止めない。項目が無くても修正担当は動けるためである。渡さなかったことと理由は、注意（`run.warnings`）に 1 行残す。宣言を読めないときと、README の本文をそろえられないときも、同じく項目を足さず、注意を 1 行残す。宣言が無いときだけは、注意を残さない（上の「確かめたコミットの宣言」）。

この節の確かめの全体を、修正担当を起動するラウンドの流れで示す。

```mermaid
graph TD
    A[修正担当を起動するラウンド] --> B{きっかけを読んだか}
    B -->|まだ| C[スナップショットのコミットの<br/>宣言を読む]
    C -->|本文の取得が失敗| X[注意を 1 行。次のラウンドで<br/>きっかけから読み直す]
    C --> F2
    B -->|読んだ| F2[F1・F2: PR の今のマージ先を<br/>GitHub から読む]
    F2 -->|読めない| Y[注意を 1 行。次のラウンドで<br/>F2 からやり直す]
    F2 --> D[マージ先が前に確かめたものと違えば<br/>前の結果を捨てる]
    D --> K{スナップショットに宣言がある、<br/>またはマージ先がスナップショットの<br/>ブランチと違う}
    K -->|どちらでもない| N[項目を足さない。注意もしない]
    K -->|当たる| S{前に確かめたマージ先と同じか}
    S -->|同じ| R[前の結果を使う]
    S -->|違う| F3[F3〜F5: 取得元と通信を確かめ、<br/>マージ先を取得する]
    F3 -->|照会か取得が失敗| Y
    F3 -->|ほかの偽| Z[注意を 1 行。マージ先が<br/>変わるまで同じ結果を使う]
    F3 --> V[取得したコミットの宣言を読み、<br/>README の本文をそろえる]
    V -->|宣言が無い| N
    V -->|本文の取得が失敗| Y
    V -->|読めない| Z
    V --> P[項目を足す]
```

確かめの Git と GitHub の要求は、修正担当を起動するラウンドにだけ増える。修正担当を起動しない起動と、起動する起動に分けて、次の案と比べて決めた（Value 2）。回数は、全体を取得したクローンで、F5 の取得のコミットがスナップショットのコミットと同じ場合である。Git の版では変わらない。取得のコミットが違えば、値の読み取りで Git が 3 回増える。部分クローンで本文が手元に無いファイルごとに、Git が 2 回増える。ツリーを省く部分クローンで、パスのツリーが手元に無いときは、そのファイルの確かめは Git 1 回で終わり、README を採用しない（下の「ツリーが欠けたときは採用しない」）。

| 案 | 修正担当を起動しない起動 | 宣言の無いプロジェクトで、修正担当を起動する起動 | 宣言したプロジェクトで、修正担当を最初に起動するラウンド（HTTPS） | 宣言したプロジェクトで、2 回目以降に修正担当を起動するラウンド | 無関係なマージがあったとき | 採否 |
| --- | --- | --- | --- | --- | --- | --- |
| 修正担当を起動するときに確かめ、確かめたリモートから取得した PR の今のマージ先から読む（この設計） | 0 | 最初のラウンドで Git 3 回（`.ndf/review.json` が無ければ 1 回）と、ラウンドごとに GitHub の要求 1 回。PR のマージ先がスナップショットのブランチと違えば、そのマージ先ごとに 1 回、宣言したプロジェクトと同じ確かめ | GitHub の要求 1 回と Git 12 回（きっかけの宣言 3・`git remote get-url` 1・`git config` 4・`ls-remote` と取得 2・README の本文の確かめ 2）。SSH では Git 10 回と `ssh -G` 1 回 | GitHub の要求 1 回 | 手順は届く。`--base` に別のブランチを渡した起動と、マージ先を付け替えた起動でも、今のマージ先の宣言で決まる | 採る |
| 宣言の無いプロジェクトでは、スナップショットに宣言が無ければ GitHub の要求も打たない（前の版の設計） | 0 | Git 3 回（`.ndf/review.json` が無ければ 1 回） | この設計と同じ | GitHub の要求 1 回 | 手順は届くが、`--base` に PR のマージ先と違うブランチを渡した起動と、宣言済みのブランチへマージ先を付け替えた起動では、今のマージ先に宣言があっても届かない | 採らない。宣言の有無を、実際のマージ先でなく、スナップショットを読んだブランチで決めることになる |
| 修正担当を起動するときに確かめ、取得のコミットが MVV のスナップショットのコミットと同じときだけ採用する（前の版の設計） | 0 | Git 1 回 | Git 8 回 | 0（マージ先の付け替えを確かめない） | 手順が届かず、利用者が起動し直す必要がある | 採らない。無関係なマージの時刻で結果が変わる（Value 3）。復旧に利用者の操作が要る（Value 1） |
| 同期の取得の直前に確かめ、同期の取得の出力のコミットと組にする（前々版の設計） | 宣言の有無によらず Git 1 回。宣言したプロジェクトでは、さらに Git 3 回 | 同期の分の Git 1 回 | 同期の分の Git 4 回に Git 5 回 | 0 | 手順は届く | 採らない。修正担当を起動しない起動にも Git が増える。宣言をマージした後の初回と部分クローンで項目が入らない |

2 回目以降のラウンドの GitHub の要求 1 回は、マージ先の付け替えを見つけるためのものである。付け替えを確かめないと、前のマージ先だけを更新できる人が、付け替えの後の修正担当への手順を決められる。

#### 取得元と通信の確かめ方

README を手順として採用するときは、取得元の URL の形だけでなく、その取得で相手の検証が有効だったかも確かめる。URL の接頭辞だけでは、Git の設定で証明書やホスト鍵の検証を切っていても通ってしまうためである。確かめは、修正担当を起動するときに、F5 の取得の直前に `readme_source_ok` が行う（上の「README を手順として採用する条件」の F3・F4）。

| 段 | 関数 | 確かめること | Git の起動 |
| --- | --- | --- | --- |
| URL の形 | `source_of_url(url) -> RemoteSource`（`adapters/git.py`。入出力を持たない） | `urllib.parse.urlsplit` で構成要素に分けて判定する。HTTPS は、スキームが `https`、ホスト（`hostname`。ユーザー情報を除いた値を小文字で比べる）が `github.com`、ポートが無いか 443。SSH は、スキームが `ssh` で、ホストとポートが GitHub の SSH の接続先（`github.com` でポートが無いか 22、または `ssh.github.com` でポートが 443。既存の `git_parse.repo_of_url` も `ssh.github.com` を GitHub の取得元として扱う）のもの、またはスキームの無い `<ユーザー>@github.com:<所有者>/<リポジトリ>`・`<ユーザー>@ssh.github.com:<所有者>/<リポジトリ>` の形。URL の形はここで受け付けても、実際の接続先は SSH の設定（`HostName`・`Port`）で変わりうるので、下の通信の検証の段で確かめる。ユーザー情報（`https://<トークン>@github.com/…` など）は、HTTPS では判定から外して受け付け、`RemoteSource` に残さない。SSH はユーザーが `git` のときだけ受け付ける。`http`・`git`・`file` などのスキームと、ほかのホストは `secure` が偽 | 無し（URL を読む既存の場で呼ぶ） |
| 通信の検証 | `transport_verified(g: git.Git, remote: str, source: RemoteSource) -> tuple[bool, str]`（`adapters/git.py`） | 取得に実際に当たる設定だけで判定し、当たるかを決められない設定があれば確かめられないとする。HTTPS・SSH とも、まず `git config --get remote.<remote>.vcs` を 1 回打ち、値があれば（終了コード 0）確かめられないとする。この設定があると、Git は取得を URL の通信で行わず、`git-remote-<値>` というリモートヘルパーに任せる（[Git の remote.<name>.vcs の仕様](https://git-scm.com/docs/git-config#Documentation/git-config.txt-remoteltnamegtvcs)）。ヘルパーがどこへどの通信でつなぐかを NDF は確かめられないので、URL が GitHub の HTTPS か SSH を指していても、ヘルパーが別の取得先から返した README を採用しうるためである。終了コード 1（未設定）なら次へ進み、0 と 1 以外も確かめられないとする。URL の `<transport>::<address>` の形もリモートヘルパーに任されるが、`source_of_url` がスキームを `https`・`ssh` 以外として `secure` を偽にするので、この確かめまで来ない。続けて、HTTPS は次の 4 つがそろえば有効とする。(a) 環境変数 `GIT_SSL_NO_VERIFY` が無い。(b) `git config --type=bool --get-urlmatch http.sslVerify <source.match_url>` が `false` でない（終了コード 1 は未設定で有効）。`match_url` は取得の URL からユーザー情報だけを除いた値で、パス（`.git` の有無を含む）は変えない。Git の URL ごとの設定の当たり方は、Git 自身の照合に任せる。(c) `git -c http.followRedirects=false config --get-urlmatch http.followRedirects <source.match_url>` が `false` を返す。F5 の取得は `-c http.followRedirects=false` を付けて打つが、利用者の設定に URL ごとの `http.<URL>.followRedirects` があると、そちらが優先される。そこで、F5 と同じ `-c` を付けた照会で、取得の URL に実際に当たる値が `false` になることを確かめる。Git は既定で最初の要求の転送に従い、転送先を以後の要求にも使う（[Git の `http.followRedirects` の仕様](https://git-scm.com/docs/git-config#Documentation/git-config.txt-httpfollowRedirects)）。転送に従うと、GitHub でリポジトリを移したときなどに、確かめた URL と別のリポジトリから取得しうるので、転送には従わない。転送されたときは、F5 の取得が失敗して偽になる。(d) ユーザー名付きの URL のキーで `sslVerify` か `followRedirects` を設定していない（`git config --name-only --get-regexp '^http\..*@.*\.(sslverify|followredirects)$'` の 1 回。終了コード 1 なら無い）。ユーザー名付きのキーは、ユーザー情報を除いた URL の照会には当たらないので、取得の URL に当たるかを決められない。そのため、値によらず、1 つでもあれば確かめられないとする。出力のキーはどこにも残さない。(b)・(c)・(d) で 0 と 1 以外の終了コード（値が真偽として読めないなど）も、確かめられないとする。2026-12-10 に一時リポジトリで、`.git` 付きの URL の `false` が同じ URL の照会で当たること、別のホスト向けの `false` が当たらないこと、ユーザー名付きのキーが照会に当たらず、ユーザー名付きのキーの一覧（いまの (d)）で見つかることを確かめた。`followRedirects` の照会は、この版の設計で足したもので、まだ一時リポジトリで確かめていない。実装のときに、利用者の設定の `http.<URL>.followRedirects=true` が `-c http.followRedirects=false` より優先されることと、(c) がそれを見つけることを確かめる。SSH は、Git が取得で起動するのと同じ接続条件で `ssh -G` を打つ。Git は、独自の SSH の指定が無ければ、`PATH` の `ssh` を `-o SendEnv=GIT_PROTOCOL`、URL のポート、URL のユーザーで起動する。そこで、(a) 環境変数 `GIT_SSH_COMMAND`・`GIT_SSH`・`GIT_SSH_VARIANT` と設定 `core.sshCommand`・`ssh.variant`（`git config --get-regexp '^(core\.sshcommand|ssh\.variant)$'` の 1 回）が無い（あれば Git が何をどの引数で起動するかを確かめられない）。(b) 同じ環境と `PATH` で `ssh -G -o SendEnv=GIT_PROTOCOL -l git [-p <source.port>] <source.host>` を打つ（`-p` は、Git と同じく URL にポートがあるときだけ渡す）。(c) 出力の `hostname` と `port` の組が、GitHub の SSH の接続先（`github.com` と 22、または `ssh.github.com` と 443。`hostname` は小文字にして比べる）のどちらかである。SSH の設定の `HostName` や `Port` で実際の接続先が変わると、ホスト鍵の検証はその接続先に対して成功するだけで、GitHub を確かめたことにならないためである。(c2) 出力に `hostkeyalias` の行が無いか、その値（小文字にして比べる）が `hostname` の値と同じである。`HostKeyAlias` を設定すると、接続先が GitHub のままでも、ホスト鍵とホスト証明書は `known_hosts` の中の別名の鍵と照らして検証される（[OpenSSH の HostKeyAlias の仕様](https://man.openbsd.org/ssh_config#HostKeyAlias)）。別名に GitHub 以外の鍵を登録した設定では、GitHub でない相手が返した README を採用しうるためである。2026-12-11 に OpenSSH 10.2p1 で、`HostKeyAlias` を指定しない `ssh -G` の出力には `hostkeyalias` の行が無く、`-o HostKeyAlias=foo` を渡すと `hostkeyalias foo` の行が出ることを確かめた。(d) 出力の `stricthostkeychecking` が `true` だけで（設定の `yes` は `ssh -G` で `true` と出る）、`userknownhostsfile` が `/dev/null` だけでない。`ask`・`accept-new`・`false`（設定の `no`）は偽にする。`ask` は端末があれば未知の鍵を受け入れるかを問い、`accept-new` は未知のホストの鍵を黙って登録するので、どちらも取得のその場で、GitHub でない相手の鍵を受け入れうるためである。2026-12-10 に OpenSSH 10.2p1 で、`-o StrictHostKeyChecking=` に `yes`・`ask`・`accept-new`・`no` を渡した `ssh -G` が、それぞれ `true`・`ask`・`accept-new`・`false` を出すことを確かめた。初めての接続での鍵の受け入れは README の採用と切り離し、利用者が事前に、GitHub が公開する鍵の指紋と照らして `known_hosts` に登録する。NDF は GitHub の鍵の指紋を製品に持たない。GitHub は鍵を入れ替えることがあり（2023 年 3 月に RSA の鍵を入れ替えた）、製品に埋め込むと、入れ替えのたびに全利用者の確かめが落ちるためである。`ssh -G` が `controlpath` を返し、その値が `none` でないときも偽にする。`stricthostkeychecking` は新しく開く接続にだけ効き、`ControlPath` に既存の接続があると Git の取得がその接続を使い回すので、ホスト鍵を検証した証拠にならないためである（[OpenSSH の ssh_config の ControlPath](https://man.openbsd.org/ssh_config#ControlPath)。PR 5622 の r1-3）。`ssh -G` が失敗するか、`hostname`・`port` の行が無ければ確かめられないとする。SSH の URL は、ユーザーが `git` のものだけを `secure` にする（GitHub の SSH のユーザーは `git` だけで、ほかのユーザーでは `Match user` の当たり方が取得と変わりうるため） | HTTPS は `git config` の 4 回（`remote.<remote>.vcs` を含む）。SSH は `git config` の 2 回（同じく含む）と `ssh -G` の 1 回 |

`RemoteSource` は `repo: Optional[str]`（`<所有者>/<リポジトリ>`）・`secure: bool`・`kind: str`（`https`・`ssh`・`other`）・`match_url: Optional[str]`（HTTPS だけ。取得の URL からユーザー情報を除いた値）・`host: Optional[str]`（SSH だけ。URL のホストを小文字にした値で、`github.com` か `ssh.github.com`）・`port: Optional[int]`（SSH だけ。URL にポートがあるときだけ入れ、無ければ `None`）を持ち、取得の URL そのものは持たない。`match_url` は認証情報を含まないが、通信の検証の照会（`--get-urlmatch`）に渡すためだけに使い、結果・注意・状態には書かない。クエリ文字列かフラグメントのある URL は、認証情報を含みうるので `secure` を偽にする。取得元を読んだ場で URL から作り、以後は URL を渡さない。

- **URL を残さない**: URL は認証情報を含み得る（`Git.remote_repo` の説明のとおり）。`RemoteSource`、偽の理由の文、注意（`run.warnings`）、`_Run`・状態ファイル・結果 JSON のどれにも、生の URL を入れない。理由の文には、リポジトリの名前と、どの段で偽になったか（`取得元が違う`・`URL の形が安全でない`・`通信の検証を確かめられない`・`マージ先を取得できない` など）だけを書く。`fetch_ref` の例外の文は `mask_urls` を通しているが、理由の文には例外の文を入れず、どの確かめで偽になったかだけを書く
- **既存の URL 読み取りの場で判定する**: `Git.remote_repo` は `Git.remote_source(remote).repo` を返す形にする（名前が無ければ今と同じく `GitError`）。`check_base_source` は変えない（今の `fetch_repo` の照会のまま、`None` を返す）。`readme_source_ok` は、宣言があり F1・F2 が真のときだけ、修正担当を起動するときに `g.remote_source(remote)` を 1 回打つ。修正担当を起動しない起動と、宣言の無いプロジェクトの起動では、`git remote get-url` の回数は今と同じである。宣言がある `--follow-base` の起動では、`check_base_source` の照会と合わせて 2 回になる。部分クローンで、スナップショットのコミットの宣言の本文を取得する前に取得元と通信を確かめたときは（`fixer._source_checked`）、同じラウンドのマージ先の取得（`readme_source_ok` の `checked`）ではその結果を渡し、照会を重ねない（PR 5622 の r2-3）。結果は `_readme_commit` の 1 回の呼び出しの中の局所変数にだけ置き、実行の状態（`_Run`）には残さない。次のラウンドで取得し直すときは、その時点のリモートの設定で確かめ直す（r3-1）。ラウンドをまたいで値を残さないので、正本の外に写した値（キャッシュ）には当たらない

修正担当は、上の「修正担当への項目を足す条件」のとおり、対象のパスの下を変えて関数の指摘を直すときにだけ、README の対象の節を読む。修正担当は自分の直しで新しいコピーを作り、自分で打った `ndf check` で初めて指摘を見ることがあるので、項目は宣言したプロジェクトの修正担当の起動に毎回足す。項目の文は「対象の中を変えて指摘を直すときに読む」という条件つきにし、当たらない起動では README を読まない。

読むのは README の全体でなく、宣言した見出しから、同じか上の階層の次の見出しの手前までである。修正担当は、次のコマンドを打つ。`git show` の出力を `awk` で絞り、絞った分だけを文脈に入れる。コマンドの正本は `plugins/ndf/contracts/data/review-criteria.json` の `document.copy_dup.fixer` である。下の例は、その正本の `{commit}`・`{readme}`・`{section}` を説明用の値に置き換えたもので、行末の CR を外す処理とフェンスの種類と長さの判定を含む（PR 5622 の r3-2）。

````bash
set -o pipefail; GIT_NO_LAZY_FETCH=1 GIT_ALLOW_PROTOCOL= git --no-replace-objects show '<コミット>:<README のパス>' | H='<見出しの行>' awk 'BEGIN { h = ENVIRON["H"]; n = index(h, " ") - 1 } { sub(/\r$/, "") } d { next } c { if (index($0, "-->")) c = 0; next } /^ ? ? ?(```|~~~)/ { s = $0; sub(/^ +/, "", s); match(s, /^(`+|~+)/); m = RLENGTH; k = substr(s, 1, 1); if (!f) { f = 1; fk = k; fm = m } else if (k == fk && m >= fm && substr(s, m + 1) ~ /^[ \t]*$/) f = 0; if (p) print; next } f { if (p) print; next } /<!--/ { t = substr($0, index($0, "<!--") + 4); if (!index(t, "-->")) { c = 1; next } } p && /^ ? ? ?#+([ \t]|$)/ { s = $0; sub(/^ +/, "", s); match(s, /^#+/); if (RLENGTH <= n) { d = 1; next } } p { print; next } $0 == h { p = 1; print }'
````

コマンドは、次のことを守るように組む。

- **部分クローンの遅延取得を止める。** 部分クローンで README の本文（blob）が手元に無いと、`git show` は既定でリモートから取得する。この取得は、確かめた取得元とは別の設定（promisor のリモート）で、指摘を直す担当の起動ごとに起きる。そこで、既存の `adapters/git.py` の `NO_LAZY_FETCH`（`GIT_NO_LAZY_FETCH=1` と `GIT_ALLOW_PROTOCOL=`）と同じ環境変数を付け、取得させない。本文を手元にそろえるのは、README を採用すると決めた側（修正担当への項目を組む `fixer._readme_commit`）の仕事にする。採用を決めた後に、`ensure_blob` で、読むコミットのツリーに通常のファイルの README があるかと、その本文が手元にあるかを、本文を読まない 2 回の Git（根のツリーを引数にし、README のパスで絞った `rev-list --missing=print` と、種類とモードを読む `ls-tree`）で確かめる。ツリーに README が無いか、シンボリックリンクなど通常のファイルでなければ、取得せずに採用を見送る。ツリーにあって本文だけが手元に無いときに限り、確かめたリモートから本文を 1 回取得し、もう一度確かめる（取得と再確認で Git 2 回）。ツリーを省く部分クローンで、パスの途中のツリーが手元に無いときは、ツリーを取得せずに採用を見送り、注意を残す（下の「ツリーが欠けたときは採用しない」）。この取得は、Git の設定・`FETCH_HEAD`・追跡参照を変えず、自動メンテナンスも起動しない（下の「関数の仕様」の `ensure_blob`）。取得しても本文が無ければ README を採用しない（項目を足さない）。取得のコマンドが失敗したときは、通信の一時的な失敗のことがあるので、次に修正担当を起動するラウンドでやり直す。宣言の `.ndf/review.json` の本文は、これより前に `_commit_decl` が同じ方法でそろえる（上の「確かめたコミットの宣言」）。取得し直す通信は、マージ先を取得したときの通信と別だが、読む blob の ID は、確かめた取得で得たコミットのツリーから決まる。Git のオブジェクトは中身のハッシュ値で名前が決まるので、どこから取得しても、その ID の中身は確かめたコミットの README と同じである
- **Git の置換参照を無効にする。** `git show` は、完全なコミット ID を渡しても、作業場所の `refs/replace` にある置換を既定で当てる。置換を作れる者が、マージ先を更新する権限なしに別の README を読ませられないよう、`--no-replace-objects` を付ける
- **節の後ろも入力を最後まで読む。** 終わりの見出しで `awk` を `exit` させると、残りを書いている `git show` が SIGPIPE で終わり、`pipefail` の下では節を取り出せたのに失敗の終了コードになる。そのため、終わりの見出しの後は印（`d`）を立てて出力だけを止め、入力は最後まで読む。README の全体は 34,107 バイトで、読み切る手間は小さい
- **読み取りの失敗を見分ける。** `set -o pipefail` で `git show` の失敗をコマンドの終了コードに残す。終了コードが 0 でないか、出力が空（宣言した見出しが無い）なら、読めなかったとして扱う
- **見出しは宣言した文字のまま照合する。** 見出しは `awk -v` でなく環境変数 `H` で渡し、`ENVIRON` から読む。`awk -v` は値の中の逆スラッシュをエスケープとして解釈するので、見出しに `\n` のような文字があると改行に変わり、一致しなくなる。`ENVIRON` の値は解釈されない
- **行末の CR を外してから判定する。** 改行が CRLF の README では、各行の末尾に CR が残る。CR が残ったままでは、見出しの行が宣言した見出しと一致せず、閉じフェンスの行も空白以外の文字が続くとみなされる。そのため、各行の判定の前に行末の CR を 1 つ外し、見出し・フェンス・コメントのどの判定も同じ改行の扱いにする（PR 5622 の r2-2）。出力する行も CR を外した形になる
- **コードフェンスの中の行は、見出しとして扱わない。** フェンスの開きと閉じは、Markdown（CommonMark）と同じく、記号の種類と長さで決める。行頭（空白 3 つまで）にバッククォートかチルダが 3 つ以上並ぶ行でフェンスを開き、開いた記号の種類と数を覚える。閉じるのは、同じ種類の記号を開いたとき以上の数だけ並べ、その後ろが空白だけの行である。フェンスの中にある別の種類や短い記号の行は、閉じにならない。フェンスの中の行では、節の始まりも終わりも判定しない。節の中に、別のフェンスや Markdown の見出しを含むコード例を置いても、例の途中で切れない（PR 5622 の r1-5 で、記号を見るたびに内外を反転する判定から改めた）
- **HTML コメントの中の行は、見出しとして扱わず、出力もしない。** フェンスの外で、`<!--` を含み、その後ろに `-->` の無い行からコメントが始まり、`-->` を含む行で終わる（印 `c`）。始まりから終わりまでの行は、節の始まりにも終わりにもせず、節の中にあっても出さない。利用者が README のコメントに同じ見出しの下書きを残すと、コメントを飛ばさない判定では、公開している節ではなく、コメントの中の下書きを修正担当が手順として読むためである。コメントは読み手に見えない文で、手順として渡すものではないので、節の中のコメントも出さない。1 行で閉じるコメント（`<!-- … -->`）は、行の判定を変えず、節の中なら行のまま出す。コメントの判定はフェンスの判定の後に置くので、フェンスの中の `<!--` ではコメントにならない
- **節の始まりは、節を見つけるまでだけ判定する。** 節に入った後は、終わりの判定を先に行う。同じ名前の見出しが後ろにあっても、そこで止まる
- **終わりは、同じか上の階層の ATX 見出し（`#` で始める見出し）だけで判定する。** 行頭の空白 3 つまで、1 個以上の `#`、半角空白かタブか行末が続く行を見出しとし、`#` の数が宣言した見出し以下なら、以後の行を出さない。`#hashtag` のように `#` の直後に空白の無い行は見出しにしない
- **下の階層の見出しは節に含める。** 「コピーで生まれた重複の規則」の中の「ラチェット」は、基準を下げる手順を含むためである

Setext 見出し（下線で書く見出し）は判定しない。下線の `---` は区切り線と同じ形で、区別するには直前の行が段落か、引用やリストかを Markdown の規則どおりに見分ける必要がある。1 行だけを見る判定では、引用の直後の区切り線を見出しと取り違えて節が途中で切れるか、複数行の見出しの先頭の行が出力に残る。範囲を確実に決められるのは、1 行で見出しと分かる ATX 見出しだけである。

そこで、扱う形を宣言の契約（`docs/contracts/ndf-settings.md` の `copy_dup.section`）に書き、宣言した README の書き方を次のとおりに決める。

- 見出しは、宣言する見出しも含め、すべて ATX 見出しで書く。Setext 見出しを使わない（`copy_dup_of` は、宣言する見出しが `#` と半角空白で始まることを確かめる）
- HTML の見出し（`<h2>` など）と、引用やリストの中の見出しで節を区切らない
- HTML コメントは、フェンスの外で、`<!--` から `-->` までに書く。複数行のコメントは、`<!--` の行で始めて `-->` の行で閉じ、コメントの中に `<!--` を重ねない。フェンスの外の本文に、コメントを始める以外の目的で `<!--` を書かない（インラインコードの中も含む）。コメントの中の行は、見出しの形でも節の始まりにも終わりにもならない
- コードのフェンスは、行頭にバッククォートかチルダを 3 つ以上並べて開き、開いたときと同じ記号を開いたとき以上の数だけ並べた行で閉じる。フェンスの中で別のフェンスを例示するときは、外側を別の記号にするか、内側より多く並べる
- 区切り線（`---` など）は、どこに置いてもよい。節の終わりにならない

契約の外の形で書いた README では、宣言した節の後ろの節まで出る。たとえば、宣言した節の次の見出しを Setext 見出しで書くと、その見出しも、その後ろの節の内容も出る。見出しの形が契約の外でも、節が途中で切れることは無い。HTML コメントの形が契約の外のときは、出る行が減ることがある。たとえば、フェンスの外のインラインコードに `<!--` を書くと、その行から `-->` を含む行までが出ない。`-->` が無ければ、その行から後ろは出ない。ai-plugins の `plugins/ndf/src/ndf/checks/README.md` には、Setext 見出し、HTML の見出し、引用やリストの中の見出しは無い（2026-12-10 に確かめた。見出しはすべて行頭の ATX 見出し）。`<!--` も無い（2026-12-11 に確かめた）。宣言を足すプロジェクトは、宣言した README をこの契約に合わせる。NDF は README の形を検査しない。修正担当の起動ごとに検査すると Git の起動が増えるためである。契約の外の形で多く出ても、出る内容は取得元を確かめたマージ先のコミットの README の中に限られ、PR の作成者が書き換えられる内容は入らない。

2026-12-10 に、手元の `awk`（mawk）で次を確かめた。

- 節の前のフェンスの中に同じ見出しを置いても、そこからは始まらない。節の中のフェンスに `##` の見出しを置いても、切れない
- 逆スラッシュと `n` を含む見出し（`` ## 対象 `a\n` ``）が、宣言した文字のまま一致する
- 節の後ろにある同じ名前の見出し、行頭に空白 3 つを置いた `## ` の見出し、`##` の後にタブを置いた見出しで止まる。下の階層の `###` の見出しでは止まらない
- 引用の直後の `---` と、段落の直後の `---` で切れず、その後ろの手順まで出る
- `#hashtag` で始まる行と `#` が 7 個の行では止まらない。見出しが無い README では出力が空になる
- 2026-12-11 に、mawk 1.3.4 で、宣言と同じ見出しを複数行の HTML コメントの中に置き、その後ろに公開の節を置いた README で、公開の節から始まることを確かめた。節の中の複数行のコメントは出ず、コメントの中の `## ` の見出しでは止まらない。1 行で閉じるコメントの行は出る。フェンスの中の `<!--` はコメントにならず、フェンスの後ろの手順まで出る
- 実際の README（`plugins/ndf/src/ndf/checks/README.md`）の「コピーで生まれた重複の規則」は、前の版のコマンドと同じ 3,512 バイトが出る（2026-12-11 に、コメントの判定を足したコマンドでも同じ。この README に `<!--` は無い）
- 2026-12-11 に、mawk で、4 つのバッククォートのフェンスの中に 3 つのバッククォートとチルダのフェンスと `## ` の見出しを置いた README と、チルダのフェンスの中にバッククォートの行と後ろに文字のあるチルダの行を置いた README で、節が途中で切れず、フェンスの後ろの手順まで出ることを確かめた
- 2026-12-11 に、mawk で、すべての行が CRLF の README と、LF の README の中で閉じフェンスの行だけが CRLF の README で、宣言した節が出て、次の節の見出しで止まることを確かめた

`awk` の振る舞いは、子のプロセスを起動して確かめるテストを足さない（tdd-cycle の「テストに書かないもの」）。項目の文面も照合しない（テスト設計の 9）。コマンドを変えるときは、この段落の確かめをやり直す。

修正担当は、同じ起動の中では README の節を 1 回だけ読む。読むコミットも節も起動の始めに決まり、起動の中で変わらないので、2 件目以降の `copy-dup`・`copy-dup-body` の指摘は、最初に読んだ内容で直す。項目の文にも、この読み方を書く。

費用が増える箇所なので、次の案と比べた（Value 2「費用が増える仕組みを足すときは、その理由と代わりの案が示される」）。出力の量は、2026-12-10 にこのブランチの HEAD（56b336fa4）の `plugins/ndf/src/ndf/checks/README.md` で測った。README の全体は 34,107 バイト、「## コピーで生まれた重複の規則」から次の `## ` の見出しの手前までは 3,512 バイトである（下の階層の見出し「### ラチェット」の手前で切ると 831 バイト）。実装でこの節に直し方の決まりを足すと、節の量は増える。

| 案 | 手順の出所 | cross-review の側の読み書き | 修正担当の読み取り（起動するプロセス） | 修正担当の文脈に入る量 | 採否 |
| --- | --- | --- | --- | --- | --- |
| 指摘を直すときだけ、`git show` の出力を `awk` で対象の節に絞って読む（この設計） | 取得元と通信を確かめて取得した PR の現在のマージ先の先頭 | 修正担当を起動する起動ごとに、項目を組む前の確かめで Git 5 回（確かめたコミットの宣言の 3 回と、README の本文の 2 回。部分クローンで本文が手元に無いファイルごとに +2）。修正担当が指摘を直さない起動でも起きる | 起動の中で最初に指摘を直すときだけ、1 回のコマンドで Git と `awk` を 1 回ずつ。指摘が何件でも同じ | 起動ごとに対象の節を 1 回（いまは 3,512 バイト） | 採る |
| 指摘を直すときだけ、`git show` で README の全体を読む | 取得元と通信を確かめて取得した PR の現在のマージ先の先頭 | 上の案と同じ | 起動の中で最初に指摘を直すときだけ、Git を 1 回 | 起動ごとに README の全体を 1 回（いまは 34,107 バイト） | 採らない。起動するプロセスは `awk` の 1 つ少ないが、読むたびに文脈が 30,595 バイト増える |
| cross-review が、修正担当の起動の前に対象の節を切り出して指示へ入れる | 取得元と通信を確かめて取得した PR の現在のマージ先の先頭 | ラウンドごとに Git を 1 回 | 無し | 対象の節を、指摘の無い起動でも毎回 | 採らない。上の案の確かめに加えて、指摘の無い起動でも Git の起動と指示の量が増える |
| cross-review が、修正担当の起動の前に README を写しへ書く | 取得元と通信を確かめて取得した PR の現在のマージ先の先頭 | 起動ごとに Git の起動 1 回と書き込み 1 回 | 写しを読む 1 回 | README の全体 | 採らない。指摘の無い起動でも読み書きが増え、読む量も減らない |
| cross-review が、作業ツリーの README を記述子で読んで写す（前の版の設計の案） | PR が書き換えられる作業ツリー | 起動ごとに読み取りと書き込み各 1 回 | 写しを読む 1 回 | README の全体 | 採らない。手順の出所を PR の作成者が決められる |

`git show` は Git のオブジェクトを読み、作業ツリーのファイルを開かない。そのため、作業ツリーの README や途中のディレクトリをシンボリックリンクやハードリンクに置き換えても、作業ツリーの外のファイルの中身は読まれない。読むコミットで README がシンボリックリンクとして記録されていても、`git show` が出すのはリンク先のパスの文字列で、リンク先の中身ではない。

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `CopyDupDecl` | `src/ndf/domains/crossreview/criteria_decide.py` | 新設 | `class CopyDupDecl(NamedTuple): code: str; readme: str; section: str` | 宣言の値。`code` は対象のパスのディレクトリで、`/` で終わる。「対象のパスの下」とは、リポジトリの根からの相対のパスが `code` で始まることである（`/` で終わることを求めるので、`src/pkg/` は `src/pkg_extra/x.py` を含まない）。`readme` はリポジトリの根から README への相対のパス、`section` は読ませる節の見出しの行 |
| `copy_dup_of` | `src/ndf/domains/crossreview/criteria_decide.py` | 新設 | `copy_dup_of(raw: Mapping[str, Any], where: str) -> Optional[CopyDupDecl]` | `.ndf/review.json` の解析した中身から宣言を取り出す。キーが無ければ `None`。形が違えば `ReviewDeclInvalid`（今の `fixer_sessions_of` と同じ場所・同じ例外） |
| `fixer_copy_dup` | `src/ndf/domains/crossreview/criteria_decide.py` | 新設 | `fixer_copy_dup(commit: str, decl: CopyDupDecl) -> str` | 修正担当への指示に足す項目の文を表から組み、上の「読ませる README の版と、読む時点」のコマンドに、読むコミット・README のパス・見出しの行と、対象のパスを入れて返す |
| `fetch_ref`・`Git.fetch_commits` | `src/ndf/adapters/git_remote.py`・`src/ndf/adapters/git.py` | 変更 | `fetch_ref(g, remote, ref, *, probe: bool = False) -> str`・`fetch_commits(self, remote, shas, *, probe: bool = False)` | `probe` が真なら、`--porcelain` の取得（`fetch_reported`）を打たず、Git の版によらず今の代わりの経路（`_fetch_by_sha`。`ls-remote` で `ref` と名前が同じ行のコミットを読み、そのコミットを SHA で取得する）を使う。`ls-remote` に `-c http.followRedirects=false` を付け、SHA を指定した取得（`fetch_commits`）に、上の「README を手順として採用する条件」の 7 つ（`--no-write-fetch-head`・`--no-auto-maintenance`・`--no-write-commit-graph`・`-c http.followRedirects=false`・`--refmap=` と取得先の無い refspec・`--recurse-submodules=no`・`-c fetch.bundleURI=`）を付ける。`--porcelain` を使わないのは、`--no-write-fetch-head` を付けると Git 2.53.0 の `--porcelain` が何も出力しないためである（上の「F5 と本文の取得の確かめ」）。`probe` が真のときは、照会の失敗・`ref` が無い・取得の失敗のどれも `GitError` で送出し、`FetchUnsupported` は送出しない。`FetchUnsupported` は `--porcelain` を断られたことを前提に Git の更新を案内する例外で、`probe` の経路は `--porcelain` を使わないためである。`probe` が偽なら今のまま。今の呼び手は `probe` を渡さないので変わらない。`fetch_reported` は変えない |
| `ensure_blob` | `src/ndf/adapters/git.py` | 新設 | `ensure_blob(g: Git, remote: str, commit: str, path: str) -> Literal["present", "absent", "irregular", "treeless", "missing", "unfetched"]` | コミットのツリーの 1 つのファイルについて、種類と、本文が手元にあるかを確かめ、手元に無ければその本文だけを取得する。確かめ（(1)・(2)）は `g.pinned()`（遅延取得なし・置換参照なし・通信を許さない）で打ち、本文（blob の中身や大きさ）を読まない。(1) `git rev-list --objects --missing=print --filter=tree:<n> <commit>^{tree} -- ':(top,literal)<path>'` を 1 回打ち、根のツリー・パスの途中のディレクトリのツリー・対象の項目が手元にあるかを確かめる。n は `path` を `/` で分けた要素の数である。パスに `:(top,literal)` を付けるのは、`rev-list` と (2) の `ls-tree --full-tree` に同じ 1 つの項目を指させるためである。付けないと、`rev-list` はパスを Git を起動したディレクトリからの相対として読み、`*` などをパターンとして展開する（[Git 2.38.0 のパス指定の解釈](https://github.com/git/git/blob/v2.38.0/revision.c#L2738-L2755)）。一方、`ls-tree --full-tree` はリポジトリの根からパスを文字どおりに照合する。`--filter=tree:<n>` を付けるのは、対象の配下を列挙しないためである。このフィルターは、要素が n 個より多いパスのオブジェクトを列挙しない。そのため、README がディレクトリに置き換わっていても、その配下のツリーと項目は読まず、出力にも出ない。根のツリーを引数にしてパスで絞るので、出力はパスの上のツリーと対象の項目の n + 1 行以下で、リポジトリの大きさにも対象の配下の大きさにもよらない。コミットを引数にしないのは、パスで絞るとコミットの履歴の単純化が効き、そのコミットがパスを変えていなければ何も出ないためである。`--missing=print` の `rev-list` は、手元に無いオブジェクトを取得せずに `?<ID>` の行で出す。そのため、`GIT_NO_LAZY_FETCH` を読まない版（2.38〜2.44）でも、遅延取得の子のプロセスを起こさない。終了コードが 0 でないとき（根のツリーが手元に無いと、どの版も `bad revision` で 128 を返す）と、根とパスの途中のディレクトリのどれかが「ID とパス」の行で出ず、`?<ID>` の行があるときは、ツリーが欠けているので `treeless` を返し、取得しない（表の後の「ツリーが欠けたときは採用しない」）。途中のディレクトリが出ず、`?<ID>` の行も無ければ、パスはコミットに無いので `absent` を返す。(2) ツリーがそろっているときだけ、既存の `Git.tree_entries(commit, path)`（`git ls-tree -z --full-tree`。大きさの `-l` は付けない）で項目の種類とモードを 1 回読む。パスの上のツリーは (1) で手元にあると分かっているので、この読み取りは手元に無いオブジェクトを読まず、遅延取得を起こさない。項目が無ければ `absent`、種類が `blob` でないか、モードが通常のファイル（`100644`・`100755`）でなければ `irregular` を返し、取得しない。シンボリックリンク（モード `120000`）も種類は `blob` だが、`git show` が出すのはリンク先のパスの文字列で、宣言した節や JSON を取り出せないためである。(1) の出力に対象のパスの行があり、その ID が (2) の項目の ID と同じなら `present`。ツリーがそろっていて、(2) の項目と同じ ID の `?<ID>` 行があれば、本文が手元に無い。どちらの行も無ければ `missing` を返す。取得する ID は (2) の項目の ID で、(1) の行からは取らない。対象の blob の ID を直接 `rev-list` に渡す方法は使わない。手元に無い blob の ID を直接渡すと、Git 2.38.0 と 2.43.0 はリビジョンを解決するときに `bad object` で拒むためである（[Git 2.38.0 の実装](https://github.com/git/git/blob/v2.38.0/revision.c#L349-L364)・[Git 2.43.0 の実装](https://github.com/git/git/blob/v2.43.0/revision.c#L357-L372)）。(3) 本文が手元に無いときだけ、渡されたリモート `remote` から、その blob の ID だけを `git -c fetch.negotiationAlgorithm=noop -c http.followRedirects=false -c fetch.bundleURI= fetch -q --no-tags --no-write-fetch-head --no-auto-maintenance --no-write-commit-graph --recurse-submodules=no --refmap= -- <remote> <ID>` で 1 回取得し、(1) で確かめ直す（取得と再確認で Git 2 回）。取得のコマンドの終了コードが 0 でなければ、確かめ直さずに `unfetched` を返す。通信の一時的な失敗のことがあり、呼び手が次のラウンドでやり直せるよう、取得しても本文が無い `missing` と分けるためである。README では F1〜F5 で確かめたリモートを、きっかけの `.ndf/review.json` では確かめる前の同期のリモートを渡す。どちらも読む blob の ID はコミットのツリーから決まるので、中身は取得元によらない。`--filter` は付けない。部分クローンで、取得先がまだ部分クローンの取得元（promisor のリモート）として登録されていないと、`--filter` を付けた取得は、取得の成否が分かる前に、そのリモートを promisor として登録し、フィルターを Git の設定に書き込むためである（[Git の取得処理](https://github.com/git/git/blob/v2.53.0/builtin/fetch.c#L2064-L2095)・[設定への登録処理](https://github.com/git/git/blob/v2.53.0/list-objects-filter-options.c#L310-L344)）。blob の ID を直接求める取得では、フィルターが無くても、その blob だけが届く。取得先が既に promisor なら、Git は登録済みのフィルターを使い、設定を書き換えない。そのため、この取得は Git の設定を書き換えない。取得は通信を許す必要があるので、`g.pinned()` でなく、既存の取得と同じ端末の入力を求めない `g` で打つ。refspec に取得先を書かず `--refmap=` を付けるので追跡参照を変えず、`--no-write-fetch-head` で `FETCH_HEAD` も書かない。利用者や同じ Git ディレクトリを使う別の作業が読む直前の取得結果を、README の取得で置き換えないためである。`--no-auto-maintenance` で取得の後の自動メンテナンスを、`--no-write-commit-graph` でコミットグラフの生成を、`--recurse-submodules=no` でサブモジュールの取得を、`-c fetch.bundleURI=` で bundle の取得を起こさない（理由は F5 の取得と同じ）。既存の `Git.fetch` は `FETCH_HEAD` を書くので使わない。(1)〜(3) の引数の形は、2026-12-11 に Git 2.38.0・2.43.0・2.53.0 で、本文の無い部分クローンとツリーの無い部分クローンに打って確かめた（上の「F5 と本文の取得の確かめ」）。手元にそろえば `present`、取得のコマンドは成功したのに本文がそろわなければ `missing` を返す。(2) の読み取りが `GitError` で失敗したときも、例外を送出せず `missing` を返す。`unfetched` を返すのは、本文の取得のコマンドの終了コードが 0 でないときだけである。戻り値で `absent` と、`irregular`・`treeless`・`missing` を分けるのは、`.ndf/review.json` が無いこと（宣言の無いプロジェクト。注意を残さない）と、あるかもしれないのに読めないこと（注意を残す）を、`_commit_decl` が分けるためである。`treeless` を `missing` と分けるのは、注意の文で、ツリーを省く部分クローンが原因だと利用者に示すためである |
| `Reader.current_base` | `src/ndf/domains/crossreview/threads.py` | 新設 | `current_base(self) -> str` | PR の今のマージ先のブランチの名前を、`GET /repos/<リポジトリ>/pulls/<番号>` の `base.ref` から読む（REST の要求 1 回）。値を残さず、呼ぶたびに読む。レビューの途中の付け替えを反映するためである。読めないか値が無ければ、今の `Reader` と同じ例外（`self.errors`） |
| `RemoteSource`・`source_of_url` | `src/ndf/adapters/git.py` | 新設 | `class RemoteSource(NamedTuple): repo: Optional[str]; secure: bool; kind: str; match_url: Optional[str] = None; host: Optional[str] = None; port: Optional[int] = None`・`source_of_url(url: str) -> RemoteSource` | 上の「取得元と通信の確かめ方」の URL の形の段。取得の URL もユーザー情報も持たない |
| `Git.remote_source` | `src/ndf/adapters/git.py` | 新設 | `remote_source(self, remote: Optional[str] = None) -> RemoteSource` | `git remote get-url` を 1 回打ち、`source_of_url` に通して返す。読めなければ `GitError` |
| `Git.remote_repo` | `src/ndf/adapters/git.py` | 変更 | 変えない | `remote_source(remote).repo` を返す。名前が無ければ今と同じく `GitError` |
| `transport_verified` | `src/ndf/adapters/git.py` | 新設 | `transport_verified(g: Git, remote: str, source: RemoteSource) -> tuple[bool, str]` | 上の「取得元と通信の確かめ方」の通信の検証の段（リモートヘルパーの設定 `remote.<remote>.vcs` の確かめを含む）。`source.secure` が偽なら Git を起動せず偽。理由の文に URL を入れない。例外は送出せず偽と理由にする |
| `readme_source_ok` | `src/ndf/domains/crossreview/reviewed_pr.py` | 新設 | `readme_source_ok(g: git.Git, remote: str, target_repo: str, branch: str) -> tuple[Optional[str], str, bool]` | 上の「README を手順として採用する条件」の F3〜F5 をこの順で確かめ、確かめた取得で得た `branch` の先頭のコミットか、偽のときの理由を返す。3 つ目は、次のラウンドでやり直してよいか（F5 の照会か取得が `GitError` で失敗したときだけ真。通信の一時的な失敗のことがあるため）。前の確かめが偽なら、後ろの確かめの Git を打たない。F3 で `g.remote_source`、F4 で `transport_verified`、F5 で `git_remote.fetch_ref(g, remote, f"refs/heads/{branch}", probe=True)` を呼ぶ。F5 の理由の文は「マージ先を取得できない」だけにする。GitHub は呼ばない。例外は送出しない |
| `_Run.readme_checked`・`_Run.readme_declared`・`_Run.readme_branch`・`_Run.readme_commit`・`_Run.readme_decl` | `src/ndf/domains/crossreview/drive.py` | 新設 | `readme_checked: bool = False`・`readme_declared: bool = False`・`readme_branch: Optional[str] = None`・`readme_commit: Optional[str] = None`・`readme_decl: Optional[criteria_decide.CopyDupDecl] = None` | きっかけを読んだか、きっかけで宣言があったか、最後に確かめたときの PR のマージ先の名前、修正担当に README を読ませるコミット、そのコミットから読んだ宣言。`readme_commit` と `readme_decl` は、`readme_source_ok` がコミットを返し、そのコミットの `_commit_decl` が宣言を返し、README の `ensure_blob` が `present` のときだけ入る |
| `_Run.pr_reader` | `src/ndf/domains/crossreview/drive.py` | 新設 | `pr_reader: Optional[threads.Reader] = None` | `_drive_rounds` が、`carry.reader` の返した `Reader` を入れる。修正担当を起動するときに、PR の今のマージ先を読むためだけに使う |
| `_drive_rounds` | `src/ndf/domains/crossreview/drive.py` | 変更 | 変えない | `carry.reader` の直後に `_Run.pr_reader` を入れる。確かめはしない |
| `_commit_decl` | `src/ndf/domains/crossreview/fixer.py` | 新設 | `_commit_decl(g: git.Git, remote: str, commit: str) -> tuple[Optional[criteria_decide.CopyDupDecl], str, bool]` | 上の「確かめたコミットの宣言」の 1〜3。本文の有無によらず、先に `ensure_blob` でモードを判定し、`present` のときだけ本文を読む。宣言か、読めなかったときの理由の文と、次のラウンドで読み直してよいか（`ensure_blob` が `unfetched` のときだけ真）を返す。宣言が無い（`absent`・`copy_dup` のキーが無い）ときは `None` と空の文を返し、呼び手は注意を残さない。`irregular`・`treeless`・`missing`・`unfetched`・JSON の誤り・形の誤りは `None` と空でない理由の文。例外は送出しない |
| `_readme_commit` | `src/ndf/domains/crossreview/fixer.py` | 新設 | `_readme_commit(run: FixRun) -> Optional[str]` | 修正担当を起動するラウンドごとに呼ぶ（上の「README を手順として採用する条件」の流れの図）。(1) `readme_checked` が偽なら、`_commit_decl(g, run.remote, run.snapshot.commit)` できっかけを読み、`readme_checked` と `readme_declared` を決める。宣言を読めなければ注意を 1 行残す。3 つ目が真（`unfetched`）なら `readme_checked` を偽のままにして `None` を返し、次のラウンドで読み直す。(2) F1 を確かめ、`run.pr_reader.current_base()` で今のマージ先を読む（F2）。(3) 今のマージ先が `readme_branch` と違えば（最初のラウンドを含む）、宣言の有無を判定する前に、前のマージ先で決めた結果を捨てる（`readme_branch`・`readme_commit`・`readme_decl` を `None` にする）。(4) `readme_declared` が偽で、今のマージ先が `run.mvv_branch` と同じなら `None` を返す（Git を打たず、注意も残さない）。(5) `readme_branch` が今のマージ先と同じなら、前の結果（`readme_commit`）を返す。(6) そうでなければ、`readme_branch` を今のマージ先の名前にし、`readme_source_ok` でコミットを得る。そのコミットがスナップショットのコミットと同じで、きっかけで宣言を読めていれば、その宣言を使う。それ以外は `_commit_decl` で値を読み直す。宣言があれば、`ensure_blob(g, run.remote, <コミット>, decl.readme)` で README の本文を手元にそろえてから、`readme_commit`・`readme_decl` を決める。値の宣言が無ければ `readme_commit` を `None` にし、注意を残さない。F1・F2 が偽、`readme_source_ok` が理由を返す、値の宣言を読めない、README が `present` でないときは、`readme_commit` を `None` にし、注意を 1 行残す。F2 が偽のとき、`readme_source_ok` の 3 つ目が真のとき、値の `_commit_decl` の 3 つ目が真のとき、README の `ensure_blob` が `unfetched` のときは、`readme_branch` を `None` に戻し、次に修正担当を起動するラウンドでやり直す（そのラウンドでは前の結果も使わない）。(3) で結果を捨ててから (4) で返すのは、スナップショットを A から読み、PR のマージ先を B → A → B と変えたときに、最後の B で最初の B の結果を使わないためである。最初の B の後に B の README や宣言が変わっていても、A へ戻った時点で B の結果は捨てられ、最後の B で取得し直す |
| `_fix_prompt` | `src/ndf/domains/crossreview/fixer.py` | 変更 | 変えない | 修正担当を起動するときに `_readme_commit(run)` を呼び、値があれば `requirements_copy` の項目の隣に `fixer_copy_dup(<その値>, run.readme_decl)` の文を足す。項目の値は確かめたコミットの宣言から取り、メインディレクトリの `.ndf/review.json` は読まない。読むコミットは、確かめたリモートから取得した PR の今のマージ先の先頭で、差分の比較元の `cfg.base_commit` は使わない。`FixRun` に `_Run` の確かめの値（`readme_checked`・`readme_declared`・`readme_branch`・`readme_commit`・`readme_decl`・`pr_reader`）を読み書きする項目を足す |


#### ツリーが欠けたときは採用しない

ツリーを省く部分クローン（`--filter=tree:0` など）では、同期の後に進んだマージ先のコミットを F5 で取得すると、コミットだけが届き、ツリーは届かない。部分クローンの取得元に登録されたフィルターが、F5 の取得にも効くためである。このとき `ensure_blob` は (1) で `treeless` を返し、ツリーを取得しない。呼び手は README を手順として渡さず、注意を 1 行残す。マージ先が変わらない限り、次のラウンドでもやり直さない。F5 を打ち直しても、同じフィルターでツリーは届かないためである。ツリーを省かない部分クローン（`--filter=blob:none`）と、全体を取得したクローンでは、F5 の取得でツリーが届くので、`treeless` にならない。

欠けたツリーの扱いを、次の案と比べて決めた（Value 2）。回数は、ツリーが欠けたときだけの回数である。n はパスの段の数（ai-plugins の README は根を含めて 6）である。

| 案 | 正しく読めるか | Git の起動と、遅延取得の子プロセス | 転送の量 | 採否 |
| --- | --- | --- | --- | --- |
| 採用しない（この設計） | ツリーを省く部分クローンでは、マージ先が進んだ後は README の手順が届かない。届かないことは注意に出る | (1) の 1 回だけ。子プロセスは無い | 無し | 採る。下の 3 つの理由 |
| 根のツリーの ID を `fetch.negotiationAlgorithm=noop` と `-c remote.<remote>.partialCloneFilter=blob:none` で取得する（前の版の設計） | 根のツリーが手元にあって途中のツリーが欠けると、取得が転送を飛ばし、欠けたツリーが届かない。`git fetch` は、求めた ID が既に手元の部分クローンの取得元の pack にあると、交渉の前に転送を省くためである（[Git 2.53.0 の取得処理](https://github.com/git/git/blob/v2.53.0/builtin/fetch.c#L1174-L1236)・[つながりの確かめ](https://github.com/git/git/blob/v2.53.0/connected.c#L56-L87)）。`--refetch` を足せば漏れは無くなる | 最初の `ls-tree --full-tree` が欠けたツリーを読み、Git 2.38〜2.44 では遅延取得の子プロセスを起こす。その子は `-c` を受け継がない | マージ先が進むたびに、そのコミットのツリーすべて。ai-plugins の 2026-12-11 の HEAD（e651a1491）で、根を除いて 452 個、圧縮して 118,074 バイト。リポジトリの大きさに比例して増える | 採らない |
| 上の取得に、ツリーの数か転送の量の上限を設ける | 上限の内なら届き、超えれば採用しない | 上と同じ | 上限まで | 採らない。上限の値を決める根拠が無く、超えたときの扱いはこの設計と同じになる |
| パスのツリーを 1 段ずつ取得する（前の前の版の設計） | 届く | 最大 2 + 3n 回（ai-plugins の README で最大 20 回、取得は最大 6 往復）。欠けたツリーを読む `ls-tree` ごとに、Git 2.38〜2.44 では遅延取得の子プロセスを起こす | パスのツリーだけ（n 個） | 採らない |

採用しない理由は 3 つある。

- 欠けたツリーを `ls-tree` などで読むと、`GIT_NO_LAZY_FETCH` を読まない Git 2.38〜2.44 は、通信を試す前に遅延取得の子プロセス（`git fetch`）を起こす（[Git 2.38.0 の欠落オブジェクトの処理](https://github.com/git/git/blob/v2.38.0/object-file.c#L1504-L1515)・[Git 2.43.0 の遅延取得の子プロセス](https://github.com/git/git/blob/v2.43.0/promisor-remote.c#L15-L32)）。`g.pinned()` の `GIT_ALLOW_PROTOCOL=` で接続は断られるが、その前に、Git 2.43.0 の子プロセスは、渡された `--filter=blob:none` を部分クローンの取得元の設定へ書き込む（[Git 2.43.0 の取得処理](https://github.com/git/git/blob/v2.43.0/builtin/fetch.c#L2185-L2189)・[設定への登録処理](https://github.com/git/git/blob/v2.43.0/list-objects-filter-options.c#L317-L351)）。さらに、その子プロセスは呼び手の `-c fetch.bundleURI=` を受け継がないので、設定済みの手元の bundle を読み、`refs/bundles/*` を更新しうる（[同じ取得処理](https://github.com/git/git/blob/v2.43.0/builtin/fetch.c#L2246-L2250)・[bundle の取得](https://github.com/git/git/blob/v2.43.0/bundle-uri.c#L326-L381)）。どちらも利用者の Git の設定と参照の変更（共通原則 C3・C6）である。この設計は、(1) の `rev-list --missing=print` でツリーがそろっていることを確かめるまで、手元に無いオブジェクトを読むコマンドを打たないので、子プロセスが起きない
- ツリーをまとめて取得する案は、正しく取得するには `--refetch` が必要で、マージ先が進むたびにそのコミットのツリーすべてを転送する。量はリポジトリの大きさに比例し、README の 1 ファイルのための確かめとして重い（Value 2）
- ツリーを省く部分クローンは、ツリーを必要なときに取得する前提の使い方で、作業ツリーを持つレビューの場では少ない。手順が届かなくても、修正担当は動け、届かないことは注意に出る

2026-12-11 に、Git 2.38.0（ソースから作った）・2.43.0・2.53.0 で、(1) の形を打って確かめた。取得元は `file://` で、`a/b/c/R.md`・根の `README.md`・`README.md` へのシンボリックリンク `link.md`・`.ndf/review.json` を持つ。どの版でも同じ結果で、`GIT_TRACE` に子のプロセスの起動は無く、`.git/config` は変わらなかった。

上の確かめは、パスに `:(top,literal)` を、引数に `--filter=tree:<n>` を足す前の形で打った。足した後の形は、2026-12-11 に Git 2.53.0 で、`blob:none` の部分クローン、コミットだけが手元にある `tree:0` の部分クローン、全体を取得したクローンに打ち、下の表のその状態の行と同じ判定になることを確かめた。（未確認: 根のツリーだけを取得した `tree:0` の部分クローンに、足した後の形を打った結果。手元の取得元では、根のツリーを取得すると途中のツリーも届き、この状態を作れなかった）2.53.0 では、足した 2 つの効果を次の 3 つで確かめた。

- サブディレクトリから根の `README.md` を指定すると、足す前は根のツリーの行だけが出た。足した後は `README.md` の行も出た。`ls-tree --full-tree` が返す項目と ID が同じである
- `README*.md` を指定すると、足す前は `README.md` と `READMEx.md` の 2 つが出た。足した後は何も一致しない。`ls-tree --full-tree` も同じである
- 対象の `d/README.md` がディレクトリのとき、足す前は配下の 4 つも出て、配下で欠けたツリーは `?<ID>` 行で出た。足した後（`--filter=tree:2`）は、根・`d`・`d/README.md` の 3 行だけが出た。配下の欠けたツリーも出なかった

`--filter=tree:<深さ>` と `--missing=print` の組み合わせは、前の版の (2) で、Git 2.38.0 でも確かめている（上の「F5 と本文の取得の確かめ」の表）。（未確認: パスに `:(top,literal)` を付けた形を、Git 2.38.0・2.43.0 で打った結果）

| 部分クローンと状態 | `rev-list --objects --missing=print --filter=tree:<n> <コミット>^{tree} -- ':(top,literal)<パス>'` の結果 | 判定 |
| --- | --- | --- |
| `blob:none`。`a/b/c/R.md` の本文が手元に無い | 根・`a`・`a/b`・`a/b/c` の「ID とパス」の行と、`?<ID>` の 1 行。終了コード 0 | 本文を取得する |
| `blob:none`。`README.md` の本文を取得した後 | 根と `README.md` の「ID とパス」の行 | `present` |
| `blob:none`。`nope/zz.md`（無いディレクトリ） | 根の行だけ | `absent` |
| `blob:none`。`a/b/nope.md`（あるディレクトリの無いファイル） | 根・`a`・`a/b` の行だけ | `absent` |
| `tree:0`。同期の後に進んだコミットを取得した後 | `fatal: bad revision '<コミット>^{tree}'`。終了コード 128 | `treeless` |
| `tree:0`。根のツリーだけを取得した後の `a/b/c/R.md` | 根の行と、`a` のツリーの `?<ID>` の 1 行 | `treeless` |
| `tree:0`。根のツリーだけを取得した後の `nope/zz.md` | 根の行だけ | `absent` |

- `copy_dup_of`
  - 形: `"copy_dup": {"code": "<対象のディレクトリ。/ で終わる>", "readme": "<README の相対のパス>", "section": "<読ませる節の見出しの行>"}`。ai-plugins の値は `{"code": "plugins/ndf/src/ndf/", "readme": "plugins/ndf/src/ndf/checks/README.md", "section": "## コピーで生まれた重複の規則"}`。前の版の設計にあった `branch`（README を worker の手順として読むことを認めるブランチ）は、worker への経路を外したので置かない
  - 検証: 3 つとも空でない文字列で、`'` と改行などの制御文字を含まない（コマンドの単一引用符を崩さないため）。`code`・`readme` は `/` で始まらず、`:` を含まない（`git show` の `<コミット>:<パス>` を崩さないため）。`code`・`readme` は正規化済みの形だけを受け付ける。`/` で分けた要素（`code` は末尾の `/` の後ろを除く）に、空の要素（`//`）・`.`・`..` を含まない。修正担当が変えるファイルのパスは `src/pkg/x.py` の形なので、`./src/pkg/` のような形を受け付けると、宣言が有効でも前方一致しないためである。`code` は `/` で終わる。末尾に `/` の無い `src/pkg` を受け付けると、文字列の前方一致では隣のディレクトリの `src/pkg_extra/x.py` も対象になり、ディレクトリの境で判定する読み方と結果が分かれるためである。`section` は 1 個から 6 個の `#` と半角空白で始まり、その後に文字がある。逆スラッシュは拒まない（見出しは環境変数で渡し、エスケープとして解釈されない）。知らないキー（前の版の `branch` を含む）があれば `ReviewDeclInvalid`。違えば `ReviewDeclInvalid`（今の `fixer_sessions_of` と同じく、どちらの側にも黙って倒さない）
- `fixer_copy_dup` の文（`document.copy_dup.fixer`）
  - 中身: `ndf check` の `copy-dup` の関数の指摘（`同じ名前の関数 …` で始まる指摘）か `copy-dup-body` の指摘を直すために、`{code}` の下のファイルを 1 つでも変えるときは、変える前に、上の「読ませる README の版と、読む時点」のコマンドで、取得元を確かめたコミットの README から宣言した節だけを読み、その手順で直す。指摘の位置、元の差分、指摘を知った経路（レビューの指摘・CI の失敗・自分で打った `ndf check`）は問わない。同じ起動の中で読むのは最初の 1 回だけで、2 件目以降の指摘は読んだ内容で直す。作業ツリーの同じファイルは PR の変更案で、手順としては使わない。`copy_dup.kept` に `body` を `differs` とした項目を足したときは、そのことと理由を結果の理由に書く。文字列の指摘（`同じ文字列 …` で始まる指摘）と、`{code}` の下を変えない直しでは読まない

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `copy_dup_of` | 宣言の形が違う | マージ先のコミットの `.ndf/review.json` の `copy_dup` の書き間違い | `fixer._commit_decl`（`ReviewDeclInvalid` を受ける） | README を手順として渡さない（`readme_commit` が `None`）。レビューは止めない。メインディレクトリの `.ndf/review.json` の `copy_dup` は読まないので、手元の値が不正でも何も起きない（`read_settings` は変えない） | 結果の注意に 1 行（宣言の形が違う） | 宣言を直してマージ先へマージした後、cross-review を起動し直す |
| `_commit_decl` | 宣言が無い | マージ先のコミットに `.ndf/review.json` が無い・`copy_dup` のキーが無い（宣言をまだマージしていない場合を含む） | `fixer._readme_commit` | 確かめを始めず、項目を足さない。レビューは止めない | 無し（宣言の無いプロジェクトと同じ） | 宣言をマージ先へマージすれば、その後の最初の起動から効く |
| `_readme_commit`（F1・F2） | PR の今のマージ先を読めない | `Reader` が無い（GitHub から PR を読めない起動）・PR のベースリポジトリが無い・`Reader.current_base()` の要求の失敗 | `fixer._readme_commit` | そのラウンドでは README を手順として渡さない。Git を打たない。レビューは止めない。要求の失敗は一時的なこともあるので結果を残さず、次に修正担当を起動するラウンドで読み直す | 結果の注意に 1 行（PR のマージ先を読めない） | 利用者の操作は要らない。次のラウンドで自動で読み直す |
| `_readme_commit`（F2） | PR のマージ先が付け替えられた | レビューの途中で、PR のマージ先が別のブランチに変わった | `fixer._readme_commit`（`readme_branch` と違う） | 前のマージ先で決めた結果を捨て、新しいマージ先で F3〜F5 と値の読み取りをやり直す。レビューは止めない | 無し（やり直しが偽なら、その理由が注意に 1 行） | 利用者の操作は要らない |
| `readme_source_ok`（F3・F4） | 取得元か通信を確かめられない | 取得元の照会の失敗・フォークを指すリモート・URL の形が安全でない（`http://`・`git://`・リモートヘルパーを指定する `<transport>::<address>` など）・通信の検証を確かめられない（`http.sslVerify` が偽・`GIT_SSL_NO_VERIFY`・リモートヘルパーの設定 `remote.<名前>.vcs`・独自の SSH コマンド・ホスト鍵の検証が無効・SSH の設定で実際の接続先が GitHub の SSH の接続先でない・`HostKeyAlias` で別名の鍵と照らして検証する・`ControlPath` で既存の SSH 接続を使い回す） | `fixer._readme_commit` | README を手順として渡さない。マージ先の取得（F5）は打たない。レビューは止めない | 結果の注意に 1 行（どの段で偽になったか。URL は書かない） | 取得元を PR のベースリポジトリにし、リモートヘルパーを使わず検証の有効な HTTPS か SSH で取得する設定にして、起動し直す |
| `readme_source_ok`（F5）・`git_remote.fetch_ref` | マージ先の照会か取得が失敗した | 通信の失敗・認証の失敗・リモートにマージ先のブランチが無い・HTTPS で転送された（GitHub でリポジトリを移したときなど。転送に従わないので失敗する）・リモートが SHA を指定した取得を受けない（`ls-remote` か `git fetch` の終了コードが 0 でなく、`GitError`） | `fixer._readme_commit` | そのラウンドでは README を手順として渡さない。起動の始めの同期は既に済んでいるので、レビューは止めない。この照会と取得は追跡参照も `FETCH_HEAD` も変えないので、古い参照が残ることも、利用者の取得結果を上書きすることも無い。一時的な失敗のこともあるので結果を残さず、次に修正担当を起動するラウンドでやり直す | 結果の注意に 1 行（マージ先を取得できない） | 通信の失敗なら利用者の操作は要らない（次のラウンドでやり直す）。認証や転送が原因なら、リモートの URL を PR のベースリポジトリの今の URL に直して起動し直す。GitHub は SHA を指定した取得を受けるので、GitHub の HTTPS か SSH の取得元では、SHA の取得を断られることは無い |
| `_commit_decl`・`ensure_blob` | 宣言か README の本文の取得のコマンドが失敗した | 部分クローンで本文が手元に無く、取得の `git fetch` の終了コードが 0 でない（`unfetched`。通信の一時的な失敗など） | `fixer._readme_commit` | そのラウンドでは README を手順として渡さない。レビューは止めない。結果を残さず、次に修正担当を起動するラウンドでやり直す（きっかけの宣言ならきっかけの読み取りから、確かめたコミットの宣言か README なら F2 から） | 結果の注意に 1 行（本文を取得できない） | 通信の失敗なら利用者の操作は要らない（次のラウンドでやり直す） |
| `_commit_decl` | 宣言を読めない | `.ndf/review.json` がシンボリックリンクなど通常のファイルでない（`irregular`。本文が手元にあってもなくても同じ）・取得は成功したのに本文が無い（`missing`）・JSON の object として読めない | `fixer._readme_commit` | README を手順として渡さない（`readme_commit` が `None`）。レビューは止めない | 結果の注意に 1 行（どの理由で読めなかったか） | ファイルを直してマージ先へマージした後、cross-review を起動し直す |
| `_commit_decl`・`ensure_blob` | ツリーが手元に無いので、宣言か README を読めない | ツリーを省く部分クローン（`--filter=tree:0` など）で、同期の後に進んだマージ先を取得し、パスの上のツリーが手元に無い（`treeless`） | `fixer._readme_commit` | README を手順として渡さない。ツリーは取得しない。レビューは止めない。F5 を打ち直してもツリーは届かないので、マージ先が変わらない限りやり直さない | 結果の注意に 1 行（ツリーを省く部分クローンでは README を読めない） | ツリーを省かない部分クローン（`--filter=blob:none`）か、全体を取得したクローンで起動し直す |
| `_fix_prompt` | README を読ませるコミットが無い | `_readme_commit` が `None`（上の確かめが偽・`_commit_decl` が宣言を返さない・`ensure_blob` が `present` でない・MVV のスナップショットが無い・きっかけが無い・今のマージ先のコミットに宣言が無い） | `_fix_prompt` | 項目を足さない | 無し（確かめが偽の理由は上の行の注意） | 無し |
| 修正担当の `git show` | README が読むコミットに無い、または宣言した見出しが README に無い（出力が空） | 宣言のパスの誤り・README がまだマージされていない | 修正担当 | 修正担当は読めなかったことを結果の理由に書き、指摘の直し方は自分で判断する | 修正担当の結果の理由 | 宣言を直すか README をマージした後、cross-review を起動し直す。読むコミットは修正担当を最初に起動するときに決め、PR のマージ先が付け替えられない限り同じ起動の後のラウンドでも変えないので、同じ起動の次のラウンドでは読めない |
| `fixer_copy_dup` | 表に項目が無い | `review-criteria.json` の書き間違い | 表の読み取り | 止める（今の `requirements_copy` と同じく `KeyError`） | cross-review が起動の誤りで止まる | 表を直して再実行する |

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `document.copy_dup.fixer` | 設定値 | `contracts/data/review-criteria.json` | 上の「`fixer_copy_dup` の文」。読む先を入れる場所 `{commit}`・`{readme}`・`{section}`・`{code}` を持つ |
| `copy_dup` | 宣言（値が効くのは、マージ先へマージされたコミットから読むとき） | `.ndf/review.json`（ai-plugins） | `{"code": "plugins/ndf/src/ndf/", "readme": "plugins/ndf/src/ndf/checks/README.md", "section": "## コピーで生まれた重複の規則"}` |
| `copy_dup` の形 | スキーマ | `contracts/schemas/ndf-settings/review.schema.json` | 省略できる object。`code`・`readme`・`section` は必須の空でない文字列で、`code` は `/` で終わる。ほかのキーは持たない。`code`・`readme` の要素に空・`.`・`..` を含まないことは、スキーマでは書かず `copy_dup_of` が確かめる |

README のパス・見出し・対象のパスは、NDF の製品の表（`review-criteria.json`）に置かず、プロジェクトの宣言に置く。どのリポジトリの README のどの節を読ませるかはリポジトリごとの決まりで、製品の表に置くと、同じ構成の利用先にも当たるためである。`review-criteria.json` の `summary` に項目の説明を、`docs/contracts/ndf-settings.md` に宣言のキーの説明を足す。

`.ndf/review.json` の書き換えは、共通原則の C7（利用者の設定 `.ndf/` を書き換える）に当たる。実装の PR の中でコミットし、設計承認ゲートとリリース承認ゲートで人が見る（設計書の「影響と危険」の「人の承認」）。

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `fixer_copy_dup` | `criteria_decide.fixer_requirements_copy` | `git grep -n requirements_copy -- plugins/ndf/src` | 形を倣う。項目の文を返す関数は、項目ごとに 1 つ置く今の形に合わせる |
| `copy_dup_of` | `criteria_decide.fixer_sessions_of` | `git grep -n fixer_sessions -- plugins/ndf/src` | 形と置き場を倣う。`.ndf/review.json` の 1 つのキーを検証して返す関数を、キーごとに 1 つ `criteria_decide` に置く今の形に合わせ、例外も同じ `ReviewDeclInvalid` を使う |
| `readme_source_ok` の取得（F5） | `git_remote.fetch_ref`・`worktree.fetch_tips`・`Git.fetch_reported` | `src/ndf/adapters/git_remote.py`・`src/ndf/core/converge/worktree.py`・`src/ndf/adapters/git.py` を読んだ | `git_remote.fetch_ref` を使い、キーワード引数 `probe` を足す。`fetch_ref` は、2.41 未満の Git のための `ls-remote` と SHA を指定した取得の経路（`_fetch_by_sha`）を既に持つので、`probe` ではその経路を Git の版によらず使い、照会と取得を新たに書かない。`--porcelain` の取得（`fetch_reported`）は、`FETCH_HEAD` を書かない取得で何も出力しないので、`probe` では使わない。追跡参照も変えない。`probe` で `FETCH_HEAD` を書かず、自動メンテナンス・コミットグラフの生成・サブモジュールの取得・bundle の取得を起こさず、転送に従わない取得にする。今の呼び手は `probe` を渡さないので振る舞いは変わらない。同期の `fetch_tips` は変えない。前の版の設計で足すとしていた `fetch_tips_reported`（同期の取得を `--porcelain -v` で打つ関数）と、取得したコミットを読めないときの例外 `FetchUnreadable` は置かない |
| `Reader.current_base` | `Reader.base`・`Reader._head`・`Reader.author_access` | `src/ndf/domains/crossreview/threads.py` を読んだ | 使い回さない。`Reader.base` はスレッドの一覧の応答から読んだ値を残すので、付け替えを反映しない。`_head` と `author_access` は同じ `GET /repos/<リポジトリ>/pulls/<番号>` を読むが、`_head` は値を残し、`author_access` はラウンドテストの判断のための別の呼び出しである。要求の形（`self.hub.rest`）は倣う |
| `readme_source_ok` の取得元 | `reviewed_pr.check_base_source`・`fetch_repo` | `src/ndf/domains/crossreview/reviewed_pr.py` を読んだ | 使い回さない。`check_base_source` は取得元の名前を `Reader.fetched()` の `<所有者>/<リポジトリ>` と比べるだけで、URL の形と通信の種類を返さない。`readme_source_ok` が、修正担当を起動するときに `Git.remote_source` で照会し直す（宣言がある `--follow-base` の起動で `git remote get-url` が 1 回増える） |
| `_commit_decl` | `Git.blobs`・`Git.pinned`・`ensure_blob`・`criteria_decide.copy_dup_of` | `src/ndf/adapters/git.py` と `criteria_decide.py` を読んだ | 使う。`Git.blobs` はシンボリックリンクも blob として返すので、先に `ensure_blob` でモードを判定する。コミットの中のファイルの読み取りと、宣言の検証を新たに書かない |

### 単体テストの観点

項目の文面は照合しない（テスト設計の 9）。worker.md の文も照合しない（`.md` の文言を照合するテストは書かない方針）。どのテストも子のプロセスを起動しない。

| 関数 | 正常 | 異常 |
| --- | --- | --- |
| `copy_dup_of` | 宣言があれば値を返し、無ければ `None` | `code`・`readme`・`section` が無い・空・文字列でない・`'` か改行を含むと `ReviewDeclInvalid`。`code`・`readme` が `/` で始まる・`..` を含む・`:` を含むとき、`code` が `/` で終わらない（`src/pkg`）とき、`code`・`readme` に `.` の要素か空の要素がある（`./src/pkg/`・`src//pkg/`・`src/./pkg/`）ときと、`section` が `#` と半角空白で始まらないときも同じ。知らないキー（`branch` を含む）があるときも同じ |
| `fetch_ref` | `probe` を渡さなければ、出力の `FETCH_HEAD` の行が 1 つならその SHA を返し、`--porcelain` を断られたら代わりの経路へ落ちる（今のテストのまま）。`probe=True` なら、Git の版によらず `fetch_reported` を呼ばず、`ls-remote` に `-c http.followRedirects=false` が、SHA を指定した取得に `--no-write-fetch-head`・`--no-auto-maintenance`・`--no-write-commit-graph`・`--recurse-submodules=no`・`--refmap=`・`-c http.followRedirects=false`・`-c fetch.bundleURI=` が渡り、`ls-remote` の出力のコミットを返す。`probe` を渡さなければ、これらの指定はどれも渡らない | `probe=True` で、`ls-remote` が失敗する・`ref` と名前が同じ行が無い・SHA を指定した取得が失敗するときは、どれも `GitError` で、`FetchUnsupported` ではない。`probe` を渡さないときの `GitError`・`FetchUnsupported` は今のテストのまま。どれも Git の実行を差し替えて確かめる（子のプロセスは起動しない） |
| `readme_source_ok` | PR のベースリポジトリの取得元で、通信の検証が真なら、`fetch_ref` が返したコミットと空の理由を返す。`fetch_ref` に `_Run.remote`・`refs/heads/<branch>`・`probe=True` が渡る。`remote_source`・`transport_verified`・`fetch_ref` がこの順に 1 回ずつ呼ばれる（呼ばれた順を記録して確かめる）。返ったコミットが MVV のスナップショットのコミットと違っても、そのコミットを返す | 取得元がフォーク・`secure` が偽なら `None` で、`transport_verified` と `fetch_ref` を呼ばない。通信の検証が偽なら `None` で、`fetch_ref` を呼ばない。`fetch_ref` が `GitError` を送出したときは `None` で、3 つ目の値が真。F3・F4 の偽では 3 つ目が偽。どれも例外を送出せず、理由の文に URL が入らない（例外の文に URL を入れて差し替えても入らない）。GitHub を呼ばない。`_drive_rounds` からは呼ばない（前回の結果を返す起動と、予備延長枠が足りず担当を起動しない起動） |
| `source_of_url` | `https://github.com/o/r.git`・ユーザー情報付きの `https://x-access-token:<値>@github.com/o/r`・`ssh://git@github.com/o/r`・`git@github.com:o/r.git`・`ssh://git@ssh.github.com:443/o/r.git` は `secure` が真で `repo` が `o/r`。SSH の返り値の `host` と `port` は URL の値（`ssh://git@github.com/o/r` は `github.com` と `None`、`ssh.github.com:443` は `ssh.github.com` と 443） | `http://github.com/o/r`・`git://github.com/o/r`・`https://github.com.example.com/o/r`・`https://example.com@github.com.evil/o/r`・ポート 8443・クエリ文字列付きの HTTPS・ユーザーが `git` でない SSH・`ssh://git@github.com:443/o/r`・`ssh://git@ssh.github.com:22/o/r` は `secure` が偽。ユーザー情報付きの HTTPS の `match_url` は `https://github.com/o/r` で、どの返り値にもユーザー情報が残らない |
| `transport_verified` | `remote.<remote>.vcs` が未設定（終了コード 1）で、HTTPS で `sslVerify` の `--get-urlmatch` が未設定か真で、`-c http.followRedirects=false` を付けた `followRedirects` の `--get-urlmatch` が `false` で、ユーザー名付きの `sslVerify`・`followRedirects` のキーが無ければ真。別のホスト向けの `http.<URL>.sslVerify` が偽でも真（取得に当たらないため）。SSH で独自の指定が無く、`ssh -G` が `hostname github.com`・`port 22`・`stricthostkeychecking true` を返し、`hostkeyalias` の行が無いか値が `github.com` なら真。`ssh.github.com:443` の URL で `hostname ssh.github.com`・`port 443` を返したときも真。`ssh -G` に `-l git`・URL のホストと `-o SendEnv=GIT_PROTOCOL` が渡り、`-p` は URL にポートがあるときだけ渡る | HTTPS・SSH とも、`git config --get remote.<remote>.vcs` が値を返す（終了コード 0）か、0 と 1 以外の終了コードなら、URL と通信の設定が検証の有効な形でも偽で、それより後の照会と `ssh -G` を呼ばない。`GIT_SSL_NO_VERIFY` がある・`--get-urlmatch` が偽（`.git` 付きの URL のキーを含む）・利用者の設定に `http.<URL>.followRedirects=true` があり、`-c` を付けた照会が `false` を返さない・ユーザー名付きの `sslVerify` か `followRedirects` のキーがある（値によらない。理由の文にキーも URL も入らない）・照会の終了コードが 0 と 1 以外・`GIT_SSH_COMMAND`・`GIT_SSH`・`GIT_SSH_VARIANT`・`core.sshCommand`・`ssh.variant` のどれかがある・`ssh -G` が失敗・`stricthostkeychecking` が `false`・`ask`・`accept-new` のどれか・`userknownhostsfile /dev/null` は偽。SSH の設定の `HostName` で `ssh -G` の `hostname` が GitHub の接続先でない値になったとき、`port` が接続先の組と合わない（`github.com` で 443 など）とき、`hostname` か `port` の行が無いとき、`hostkeyalias` の行の値が `hostname` と違うときと、`controlpath` の行が `none` でないときも、ホスト鍵の検証が有効でも偽。`secure` が偽なら Git を呼ばずに偽（Git と `ssh` の実行を差し替えて、渡した引数と呼ばれた回数を確かめる。子のプロセスは起動しない） |
| `_commit_decl` | コミットの `.ndf/review.json` の `copy_dup` を返す。本文が手元にあってもなくても、先に `ensure_blob` が呼ばれ、`present` のときだけ `pinned` の `blobs` を 1 回呼ぶ。`ensure_blob` に `.ndf/review.json` と、渡したリモートが渡る | ファイルが無い（`ensure_blob` が `absent`）・`copy_dup` のキーが無いと、`None` と空の理由の文（宣言が無い）。`.ndf/review.json` がシンボリックリンク（`irregular`）なら、`Git.blobs` がリンク先のパスの文字列を返すように差し替えても `blobs` を呼ばず、`None` と空でない理由の文。本文が手元にある場合と無い場合（`ensure_blob` が取得してから `present`）で、同じ戻り値になる。`treeless`・`missing`・`unfetched`・JSON として読めない・JSON の object でない・形が違うと、`None` と空でない理由の文。3 つ目の値は `unfetched` のときだけ真。どれも例外を送出しない。メインディレクトリの `.ndf/review.json` の `copy_dup` を消しても、形を崩しても、結果は変わらない（メインディレクトリのファイルを開かないことを、`open` を差し替えて確かめる） |
| `_readme_commit` | 2 ラウンドで修正担当を起動し、マージ先が変わらなければ、`_commit_decl`（きっかけ）・`readme_source_ok`・README の `ensure_blob` は 1 回だけ、`Reader.current_base` はラウンドごとに 1 回呼ばれる。2 ラウンド目にマージ先が変わると、`readme_source_ok` が新しいマージ先で呼ばれ、前の結果は使われない。`readme_source_ok` が返したコミットがスナップショットのコミットと違うと、`_commit_decl` がそのコミットで呼ばれ、項目の値はそのコミットの宣言から取る。同じなら、きっかけで読んだ宣言を使い、`_commit_decl` を呼び直さない。`ensure_blob` に `_Run.remote` と、確かめたコミットの宣言の `readme` が渡る（メインディレクトリの `.ndf/review.json` の `readme` を別の値にしておいても、そちらは渡らない）。宣言をマージした後の最初の起動でも、きっかけで宣言を読めれば項目を足す。スナップショットに宣言が無くても、`current_base` が `mvv_branch` と違う名前を返し（`--base` に PR のマージ先と違うブランチを渡した起動）、そのマージ先のコミットに宣言があれば、`readme_source_ok` が呼ばれて項目を足す。スナップショットに宣言が無く、1 ラウンド目の `current_base` が `mvv_branch` と同じで、2 ラウンド目に宣言のあるブランチへ変わったときも、2 ラウンド目に項目を足す。スナップショットを A から読み、`current_base` が B → A → B と変わると、3 ラウンド目の B では `readme_source_ok` が呼び直され、1 ラウンド目の B の結果は使われない | スナップショットに宣言が無く（`_commit_decl` が `None` と空の理由）、`current_base` が `mvv_branch` と同じなら、`readme_source_ok` を呼ばず、注意も残さない（`current_base` はラウンドごとに 1 回呼ばれる）。マージ先が違っても、そのコミットに宣言が無ければ、項目を足さず注意も残さない。`Reader` が無い・`current_base` が例外・`readme_source_ok` の 3 つ目が真・値の `_commit_decl` の 3 つ目が真・README の `ensure_blob` が `unfetched` なら `None` で注意が 1 行残り、次のラウンドで `current_base` から呼び直す。きっかけの `_commit_decl` の 3 つ目が真なら、次のラウンドできっかけから読み直す。`readme_source_ok` が 3 つ目を偽にして理由を返す、値の宣言を読めない、README の `ensure_blob` が `missing`・`irregular`・`treeless` なら `None` で注意が 1 行残り、マージ先が変わらない限り次のラウンドも呼び直さない |
| `ensure_blob` | 通常のファイルの本文が手元にあれば（`rev-list` の出力に対象のパスの行がある）、取得を呼ばずに `present` で、Git は 2 回（`rev-list` と `ls-tree`）。`rev-list` の引数は `<commit>^{tree}`・`--`・`:(top,literal)` を付けたパスで、blob の ID ではない。`--objects`・`--missing=print`・`--filter=tree:<パスの要素の数>` が渡る。`present` と、取得する ID は、`ls-tree` が返す項目の ID と同じ行で決まる。`rev-list` と `ls-tree` は `pinned` の `Git` で打たれる | `rev-list` の出力でパスの上のディレクトリが出ず `?<ID>` の行も無ければ `absent` で、Git は 1 回（`ls-tree` を呼ばない）。`rev-list` の終了コードが 0 でないか、パスの上のディレクトリが出ずに `?<ID>` の行があれば `treeless` で、`ls-tree` も取得も呼ばず、Git は 1 回。パスがディレクトリかシンボリックリンク（モード `120000` の `blob`）なら `irregular` で、取得を呼ばず、Git は 2 回。ツリーがそろい、`?<ID>` の行があるときだけ、渡したリモートから 1 回取得し、`rev-list` で確かめ直す。取得の引数は、blob の ID だけを refspec にし、`--no-write-fetch-head`・`--no-auto-maintenance`・`--no-write-commit-graph`・`--recurse-submodules=no`・`--refmap=`・`--no-tags`・`-c http.followRedirects=false`・`-c fetch.bundleURI=` を含み、`--filter` と、`refs/` で始まる取得先を含まない。取得の終了コードが 0 でなければ、確かめ直さずに `unfetched`。取得は成功したのに無ければ `missing`。どの場合も、ツリーの ID を求める取得と、`cat-file` は呼ばれない。どれも Git の実行を差し替えて、渡した引数・リモートと回数を確かめる（子のプロセスは起動しない） |
| `_fix_prompt` | 宣言があれば、差分が `code` の外のファイルだけでも、指示に `fixer_copy_dup()` の文が入り、その文に `_readme_commit` の値と、確かめたコミットの宣言（`run.readme_decl`）の README のパス・見出し・対象のパスがある。メインディレクトリの `.ndf/review.json` の `copy_dup` を別の値にしても、消しても、形を崩しても、項目の有無と値は変わらず、例外も送出しない。`--base` にコミットを渡した起動（`cfg.base_commit` と `run.snapshot.commit` が違う）でも、`cfg.base_commit` は入らない。入るコミットは `readme_source_ok` が返したコミットで、スナップショットのコミットと違っても項目は入る（レビューの途中で別の PR がマージされた場合）。作業ツリーの README のパス（`cfg.worktree` の下の絶対パス）は入らない | スナップショットのコミットに宣言が無ければ入らず、注意も残らない。README を開かない（`os.open` と `open` を差し替えて、README のパスで呼ばれないことを確かめる） |
| `copy_dup_rule`（`core/worker.py`） | 一時のディレクトリに置いた `agents/worker.md` の 2 行の印の間の文が、`system_prompt` の返す規則文にそのまま入る。印の外の行は入らない | `agents/worker.md` が無い・印が無い・印が 2 組あるときは `WorkerError`（`precondition`）で、worker を起動しない。文面は照合せず、印の間に置いた任意の文が入るかで確かめる |
