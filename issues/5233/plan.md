# NDF のコード: ファイルの安全な読み取りを 1 か所にまとめ、名前を変えて隠したコピーを copy-dup が数えるようにする実装計画（#5233）

受け入れ条件のハッシュ値: #5233=038667583a1e

## 関連リンク

- 要求仕様: [requirements.md](./requirements.md)
  - 課題: https://github.com/devbasex/ai-plugins/issues/5233
  - 受け入れ条件は `5233:<番号>` で指す。取り消し線で変えた条件 7 は、変更後の条件 7 を指す
- 設計書: [design.md](./design.md)
- 詳細設計書: [design-detail.md](./design-detail.md)
- モード: `standard`（複数のモジュールにまたがり、新設する関数が 2 つ以上あるため。設計書の「影響と危険」）

## 修正対象

詳細設計書の「モジュールマップ」から写す。パスは `plugins/ndf/` からの相対で、関数ごとの仕様と失敗の返し方は詳細設計書の各節にある。

| ファイル | 変える中身 |
| --- | --- |
| `src/ndf/safe_read.py`（新設）・`tests/test_safe_read.py`（新設） | `open_regular`・`read_regular`・`_open_checked`（詳細設計書の「共有モジュール `ndf.safe_read`」） |
| `src/ndf/checks/children.json` | X0 の `packages` に `ndf.safe_read` を足す（設計書の「子の表の変更」）。`summary` に実装の PR の中で足せる変更の要点を足す |
| 17 ファイルの呼び出し元（`adapters/launch_candidates.py`・`core/places.py`・`core/route/lint_secret.py`・`progress/recover.py`・`domains/entry/legacy.py`・`domains/release/record_share.py`・`domains/records/` の 6 ファイル・`domains/relay/` の 5 ファイル） | 自分の `os.open` と種類の確認を `safe_read` の呼び出しに替える。失敗の返し方は詳細設計書の「17 ファイルの呼び出し元」の異常系の表のとおり今のまま |
| `src/ndf/checks/copy_dup.py`・`run.py`・`model.py`・`rules.json`・`ratchet.json`・`tests/checks/test_copy_dup.py` | 規則 `copy-dup-body`（`BODY_RULE`・`normalized_body`・`_Renamer`・`same_bodies`・`check_body`・`verified_kept`・`_outline`・`_shape`）、`RATCHETED` への登録、元の関数のファイルが変更されたときも指摘を残す `ratcheted`・`Finding.related`、`copy_dup.min_body_nodes`・`copy_dup.kept` とその確かめ（`load_rules`）、版によらない比較の文字列（`_key`）、基準の行 |
| `src/ndf/checks/child_deps.py`・`tests/checks/test_child_deps.py` | `_every_closure` で表のすべての子の `needs` の輪を見つける |
| `src/ndf/checks/README.md` | 「子の表の規則」に実装の PR の中で足せる変更と条件、「コピーで生まれた重複の規則」に直し方の決まり |
| `agents/worker.md`・`src/ndf/core/worker.py`・`contracts/data/review-criteria.json`・`contracts/schemas/ndf-settings/review.schema.json`・`docs/contracts/ndf-settings.md`・`.ndf/review.json`（リポジトリの根）・`src/ndf/adapters/git.py`・`src/ndf/domains/crossreview/{criteria_decide,settings,threads,reviewed_pr,drive,fixer}.py`・`tests/domains/crossreview/test_crossreview_criteria.py` | 修正担当に README の決まりを読ませる指示（`.ndf/review.json` の `copy_dup` で宣言したプロジェクトにだけ足し、取得の直前に取得元と通信を確かめる）と、worker にどのプロジェクトにも当てはまる指示 |
| `tests/domains/release/test_release_record_unversioned.py` | 共有の記録が UTF-8 として解けないときに `None` を返すことを縛る（Task 1） |

転記元の表に無いファイルは、Task 1 の退行テストのファイルだけである。理由は Task 1 に書いた。

見込みの行数は追加と削除の和である。工程が書く `issues/5233/` の文書は数えない。

```bash
git diff --shortstat <ベース>...HEAD -- . ':(exclude,glob)issues/[0-9]*/**'
```

## タスク分解

分け方と順番の理由: 種類は機能追加なので、最初に、寄せる呼び出し元の今の失敗の返し方を縛る退行テストを置く（Task 1）。後のタスクは、依存の向きの既定（共有の部品を作る → 使う側を切り替える → 検査と決まりを足す）の順に積む。共有モジュール（Task 2）ができる前は呼び出し元を寄せられないので、呼び出し元の 3 つのタスク（Task 3〜5）はその後に置く。呼び出し元はパッケージごとに 3 つに分けた。1 つにすると見込みが 500 行を超え、レビューで 17 ファイルの失敗の返し方を一度に読むことになるためである。規則 `copy-dup-body`（Task 6）は、読み取りのコピーを寄せた後に置く。最初の基準の値を、寄せた後に測った件数にするためである（設計書の「壊れうる箇所 3」）。決まりの文書と担当への指示（Task 8・9）は、`copy-dup-body` の名前と指摘を前提に書くので最後に置く。`child-deps` の輪の検出（Task 7）はほかのタスクに依存せず、触るファイルも重ならないので、最初の Task 1・2 と並べて進める。決まり（Task 8）の条件 2 が頼る検査なので、Task 8 より前に終える。どのタスクも、終えた時点で今あるテストがすべて通る。

### Task 1: 寄せる前の呼び出し元の失敗の返し方を縛る退行テスト

- **対象ファイル:**
  - `plugins/ndf/tests/domains/relay/test_account_dir.py`
  - `plugins/ndf/tests/domains/records/test_cli.py`
  - `plugins/ndf/tests/domains/relay/test_relay_key_helper.py`
  - `plugins/ndf/tests/adapters/test_launch_requests.py`
  - `plugins/ndf/tests/domains/entry/test_legacy.py`
  - `plugins/ndf/tests/domains/release/test_release_record_unversioned.py`
- **変更内容:** 詳細設計書の「17 ファイルの呼び出し元」の単体テストの観点のうち、今のコードで既に成り立つ振る舞いを先に縛る
  - `_read_fixed` は、固定のパスが記録した実体と違う別の通常のファイルに置き換わると `_Outside`。ディレクトリは使わない（今のコードでは `os.fdopen` が先に `IsADirectoryError` を送出するので、ディレクトリで `_Outside` になるのは Task 5 の意図した変更である）
  - `_existing_refusal` は、置き換え先がディレクトリだとリンクの場合と違う値
  - `file_sha` は、設定ファイルが無いと `view_sha({})` と同じ値。壊れた JSON・UTF-8 でない中身・桁の多すぎる整数で `None`
  - `_read_opened_regular` は、同じ記述子で中身を読んだ後にだけ状態が変わると `EAGAIN` の `OSError`。`os.fstat` の呼ばれた順番ではなく、記述子の読み取り位置が 0 より先へ進んだかで返す状態を変える（詳細設計書の単体テストの観点。寄せた後に `fstat` の呼び出しが増えても同じテストのまま通る）
  - `domains/entry/place.py` の追記は、読んだ時と追記の直前で状態が違えば追記しない（既存のテストが無いときだけ足す）
  - `record_share._read_regular` は、UTF-8 として解けない共有の記録で `None`（`read_regular` はバイト列を返すので、解く処理と `ValueError` の捕捉は呼び出し元に残る）

  どのファイルも転記元の表に無い。寄せた後に失敗の返し方が変わらないこと（受け入れ条件 6）を、今の振る舞いのうちに縛るために足す。FIFO のテストは今のコードでは落ちる（`O_NONBLOCK` を付けずに開く）ので、ここでは足さず、失敗するテストとして Task 5 で足す
- **満たす受け入れ条件:** 無し。完了の条件は、足した退行テストと既存のテストが今のコードで通ることである。受け入れ条件 6 は、すべての呼び出し元を寄せた後の Task 5 で確かめて記録する。`ndf loop acceptance check` は、同じ実行の中で条件のハッシュが合う既存の記録を使い回す。ここで条件 6 を記録すると、寄せる前のテストの結果が、寄せた後の確かめとして扱われるためである
- **進め方:** 今のコードで通るテストを書く（退行テストなので最初から通る）。状態は `os.fstat` の差し替えで変え、実時間の待ちと子のプロセスは使わない

### Task 2: 共有モジュール `ndf.safe_read` を X0 に置く

- **対象ファイル:**
  - `plugins/ndf/src/ndf/safe_read.py`
  - `plugins/ndf/tests/test_safe_read.py`
  - `plugins/ndf/src/ndf/checks/children.json`
- **変更内容:** 詳細設計書の「共有モジュール `ndf.safe_read`」のとおり、`open_regular`・`read_regular`・`_open_checked` を作る。`children.json` の X0 の `packages` に `ndf.safe_read` を足す（設計書の「子の表の変更」の 1 行。`closed` は真のまま）
- **満たす受け入れ条件:** 5233:3・5233:4・5233:5。5233:1 は、ここでは記録しない。条件 1 の確かめ（`ndf check` の child-deps が、`ndf.safe_read` を読む 17 ファイルに違反を出さない）は、呼び出し元を寄せ終えるまで 17 ファイルが共有モジュールを読んでいないので、この時点では確かめたことにならないためである。このタスクの完了の条件には、`children.json` の X0 の `packages` に `ndf.safe_read` を登録し、その時点の `ndf check` の child-deps が通ることを含める
- **進め方:** 失敗するテスト → 通す最小の実装 → 整理。失敗するテストは次のとおり
  - リンクで `ELOOP` と `None`
  - 書き込む側の端を先に開いた FIFO とディレクトリで `EINVAL` と `None`。記述子の数が変わらない
  - `os.open` に渡すフラグに `O_NOFOLLOW` と `O_NONBLOCK` がある
  - 通常のファイルで、中身と読む前の状態
  - `os.fstat` を、記述子の読み取り位置が 0 より先へ進んでいるときだけ違う状態を返すように差し替えても、返す状態は読む前のもの（読み取りの後にだけ `fstat` を呼ぶ実装で落ちる）
  - 実際の `children.json` を `child_deps.load_children` で読み、`packages` を持つすべての子について、その子自身が `child_deps.owner("ndf.safe_read", ...)` の子（所属先。自分のモジュールは読める）であるか、その子自身の `needs` の推移閉包（`child_deps.closure`）に所属先が入る。追補（記号の末尾に `+` の付いた子）の `needs` も含める `child_deps._reach` は使わない。`_reach` では、たとえば X1 の `needs` から X0 を外しても、X1+ → D1 → X0 が残るので通ってしまい、各子自身の閉包を求める受け入れ条件 1 を確かめられないためである。17 ファイルに現れない子も含めて、表の上で共有モジュールを読めることを確かめる（受け入れ条件 1 の「パッケージを持つすべての子の閉包に入る」）。`ndf check` の child-deps は実際にある import だけを調べるので、import の無い子はこのテストでしか確かめられない。`ndf.safe_read` を X0 に登録する前の表では、所属先が無いので落ちる。読み込んだ表をメモリ上で写し、X1 の `needs` から X0 を外した表に同じ判定を当てると、追補の経路が残っていても X1 で落ちることも確かめる

### Task 3: adapters・core・progress・entry・release の呼び出し元を寄せる

- **対象ファイル:**
  - `plugins/ndf/src/ndf/adapters/launch_candidates.py`（`_read_opened_regular`）
  - `plugins/ndf/src/ndf/core/places.py`（`read_checkout_id`）
  - `plugins/ndf/src/ndf/core/route/lint_secret.py`（`_read_secret`）
  - `plugins/ndf/src/ndf/progress/recover.py`（`_read_at`）
  - `plugins/ndf/src/ndf/domains/entry/legacy.py`（`_read_nofollow`）
  - `plugins/ndf/src/ndf/domains/release/record_share.py`（`_read_regular`）
  - `plugins/ndf/src/ndf/checks/ratchet.json`
- **変更内容:** 詳細設計書の「17 ファイルの呼び出し元」の関数の仕様のとおりに替える。`legacy`・`record_share` は `read_regular`、残りは `open_regular` を使う。`record_share` は UTF-8 として解く処理と `ValueError` の捕捉を自分の側に残す。`launch_candidates` は読む前後の状態の照合を残し、`follow_links=not strict` を渡す唯一の呼び出し元にする。`lint_secret` は読んだ後の `S_ISREG` の確認を外し、所有者とモードの確認だけを残す。寄せて `copy-dup` の件数が減ったら、`ndf check --write-spec` で `ratchet.json` の基準を下げる（転記元の表の `ratchet.json` の行）
- **満たす受け入れ条件:** 無し。完了の条件は、Task 1 の退行テストと、寄せた呼び出し元の既存のテストが通ることである。5233:1・5233:2・5233:6 は、呼び出し元の寄せが relay まで済んだ Task 5 で確かめて記録する。5233:12 は、既存の規則 `copy-dup` の集計を最後に変える Task 6 で記録する（理由は Task 1 と同じ。途中の記録が、最後の変更の後の確かめとして使い回されるため）
- **進め方:** 呼び出し元ごとに、Task 1 と既存のテストを通したまま替える（振る舞いを変えないので新しい失敗するテストは置かない）→ 整理

### Task 4: records の呼び出し元を寄せる

- **対象ファイル:**
  - `plugins/ndf/src/ndf/domains/records/cli.py`（`_existing_refusal`）
  - `plugins/ndf/src/ndf/domains/records/issues_ask.py`（`refusal_secret`）
  - `plugins/ndf/src/ndf/domains/records/issues_files.py`（`file_bytes`）
  - `plugins/ndf/src/ndf/domains/records/issues_migrate_park.py`（`approved_leaf`）
  - `plugins/ndf/src/ndf/domains/records/issues_quarantine.py`（`read_digest`）
  - `plugins/ndf/src/ndf/domains/records/issues_replace.py`（`_leaf_state`）
  - `plugins/ndf/src/ndf/checks/ratchet.json`
- **変更内容:** 6 ファイルとも `open_regular` を使う（読む途中の `OSError` を送出する、または理由の文を返すため）。`_existing_refusal` は `EINVAL` を「通常ファイルでない」の文へ分ける。`_leaf_state` の送出の型は `OSError` のまま。件数が減れば Task 3 と同じく基準を下げる
- **満たす受け入れ条件:** 無し。完了の条件は Task 3 と同じく、Task 1 の退行テストと既存のテストが通ることである（5233:1・5233:2・5233:6 は Task 5、5233:12 は Task 6 で記録する）
- **進め方:** Task 3 と同じ

### Task 5: relay の呼び出し元を寄せる

- **対象ファイル:**
  - `plugins/ndf/src/ndf/domains/relay/account_dir.py`（`_read_fixed`）
  - `plugins/ndf/src/ndf/domains/relay/account_files.py`（`_open_fixed`）
  - `plugins/ndf/src/ndf/domains/relay/account_relogin.py`（`login_org`）
  - `plugins/ndf/src/ndf/domains/relay/account_sync.py`（`_open_side`・`_plain`）
  - `plugins/ndf/src/ndf/domains/relay/key_helper.py`（`_read`・`file_sha`・`read_pin`）
  - `plugins/ndf/tests/domains/relay/test_relay_key_helper.py`
  - `plugins/ndf/tests/domains/relay/test_account_dir.py`
  - `plugins/ndf/src/ndf/checks/ratchet.json`
- **変更内容:** 5 ファイルとも `open_regular` を使う。`login_org` は、同じ記述子でリンク数が 1 であることを確かめてから読む（ハードリンクの認証の設定を読む前に拒否する今の順序を保つ。`read_regular` は読み終えてから状態を返すので使わない）。`_read_fixed` は `EINVAL` を `ELOOP` と同じく `_Outside` にする（意図した変更。これまで固定のパスにディレクトリがあると `IsADirectoryError` が呼び出し元へ抜けていた）。固定のパスにディレクトリを置くと `_Outside` になるテストを足す。`file_sha` は `os.path.realpath` で解決したパスを渡し、失敗の返し方は設計書の `file_sha` の表のまま。FIFO で `file_sha` が待たずに `None` を返すテストを足す。このテストは、`os.open` を同じプロセスの中で差し替え、FIFO のパスを開くときに渡されたフラグを記録する。`O_NONBLOCK` が無ければ、本物の `os.open` を呼ばずに `OSError` を送出して待たずに戻し、テストは記録したフラグに `O_NONBLOCK` が無いことで失敗する。`None` が返ることだけを確かめるテストは、移行前の実装でも通る。書き込む側の端を先に開いておくと、移行前の `file_sha` も開く時点で止まらず、FIFO への `pread` の `ESPIPE` を捕まえて `None` を返すためである。件数が減れば基準を下げる。秘密と認証の設定を読む経路なので、所有者・モード・リンク数・実体の一致の確認は呼び出し元に残す（設計書の「壊れうる箇所 5」）
- **満たす受け入れ条件:** 5233:1・5233:2・5233:6。17 ファイルの寄せがすべて済むのはこのタスクなので、3 つの条件の確かめの記録はここで初めて作る。5233:1 は、このタスクの検証の後に、次の 2 つがどちらも通ったことで記録する。(1) 17 ファイルが `ndf.safe_read` を読む状態で、`ndf check` の child-deps が違反を出さない（実際にある import の確かめ）。(2) Task 2 で足した、`packages` を持つすべての子が所属先自身か、その子自身の `needs` の閉包に所属先が入るテストが通る（import の無い子も含めた、表の上の確かめ）。5233:12（`copy-dup` の件数と基準の一致）は、ここでは記録しない。Task 6 が `copy_dup.kept` で `copy-dup` の数え方を変えるので、記録はその後に作る。このタスクの完了の条件には、その時点で `ndf check` のラチェットが通ること（寄せて減った `copy-dup` の件数へ基準を下げたこと）を含める
- **進め方:** FIFO の失敗するテスト（`os.open` に渡されたフラグに `O_NONBLOCK` が無いと待たずに落ちる。移行前の実装で落ちることを確かめる）→ 替える → 整理

### Task 6: 本体の一致でコピーを数える規則 `copy-dup-body` を足す

- **対象ファイル:**
  - `plugins/ndf/src/ndf/checks/copy_dup.py`（新しい規則と、既存の `copy-dup` の指摘に `related` を持たせる `_findings`）
  - `plugins/ndf/src/ndf/checks/run.py`（`RATCHETED`・`ratcheted`）
  - `plugins/ndf/src/ndf/checks/model.py`（`Finding`・`load_rules`）
  - `plugins/ndf/src/ndf/checks/rules.json`
  - `plugins/ndf/src/ndf/checks/ratchet.json`
  - `plugins/ndf/tests/checks/test_copy_dup.py`
- **変更内容:** 詳細設計書の「規則 `copy-dup-body`」のとおり。`min_body_nodes` は初期値 20 で数え直して決める。`ratchet.json` に `copy-dup-body` の最初の行を、寄せた後に測った件数で足す（新しい規則の最初の行で、基準を上げる経路ではない）
- **完了の条件に足すこと:** `copy-dup-body` を足す前と後の `ndf check` 全体の時間を、同じマシンで続けて 5 回ずつ測り、中央値の差を追加の時間として PR の本文に書く。追加の時間が 0.8 秒を超えたら、候補の絞り込み（`_outline`・`_shape`）と正規化（`normalized_body`・`verified_kept`）を分けて測り、超えた原因の側を直す（構文木の写しやスコープの処理が原因のこともある）。直した後に同じ条件で測り直し、0.8 秒以内に収まったことを完了の条件とする。収まらなければ完了にせず、詳細設計書の「`copy-dup-body` の費用と、正規化する関数の絞り込み」の比べた案の採否を設計に戻して決め直す
- **満たす受け入れ条件:** 5233:7・5233:8・5233:12。5233:12 は、`copy-dup` の数え方の最後の変更（`kept` の集計）を入れたこのタスクで初めて記録する
- **進め方:** 失敗するテスト → 実装 → 整理。失敗するテストは次のとおり
  - 名前・局所名・docstring・型注釈だけが違う組で同じ文字列
  - `a - b` と `b - a` で違う文字列
  - 同名の 3 本のうち 1 本の改名で 2 件
  - 既存の組へのコピーの追加で 1 件増える
  - 本体の違う同名の組と、その改名で 0 件
  - `ndf check` の入口を同じプロセスで呼び、基準を超えると失敗
  - 辞書順で先頭に来る新しいファイルへコピーを足すと、変更したファイルの関数を文に含む指摘が結果に残る。変更したファイルと関係しない既存の組の指摘は残らない
  - 基準を超える木で、辞書順で既存のファイルより後に来る新しいファイルへ同名の関数を足し、変更したファイルをその新しいファイルだけにすると、`同じ名前の関数 …` で始まる `copy-dup` の指摘が結果に残り、その文に新しいファイルがある（`_findings` が指摘を付けないファイルを `related` に持たせる）
  - 入口のテストは `--only` を渡さず、`run._repo_root`・`run._changed_paths`・`run.lint.scan` を差し替え、子のプロセスを起動しない。`--write-spec` で基準を下げるテストは `run._git_stdout` の `rev-parse HEAD` も、`--ratchet-base` を渡すテストは `run._ratchet_base` も差し替える（詳細設計書の `check_body` の単体テストの観点）
  - 件数が基準より少ないと失敗し、`--write-spec` で基準を下げた後に通る
  - `copy_dup.min_body_nodes` が無い・不正、`copy_dup.kept` の項目が不正・当たる関数が無い・項目の関数の本体が一致しない・同じパスと名前の組が 2 つ以上の項目にあると、入口が `config_broken` を返す。`kept` の同じ項目に載せた関数どうしの重複は、`copy-dup` と `copy-dup-body` の件数に入らない。項目の関数は比べる対象から外さず、まとめて 1 本と数え、（ファイル, 行）が最も前の関数を代表として、項目に載っていない関数との比較に残す（詳細設計書の「共通にせず残す関数」の数え方）。そのため、登録した組と同じ本体の関数を、別のファイルへ別の名前でコピーすると、`copy-dup-body` は 1 件と数える。新しいファイルが組より前でも後ろでも 1 件になることを、両方の並びで確かめる。本体のノードの数が `min_body_nodes` 未満の同名の関数の組も、`kept` に載せると `config_broken` にならず、`copy-dup` の件数に入らない。`a.py` と `b.py` の `load` を 1 項目に登録しても、同じ 2 ファイルに足した未登録の `save` の重複は `copy-dup` の件数に入る。項目の関数の一方の本体を変えると、`--only copy-dup` を渡した入口も `config_broken` を返す（`check_body` を当てない経路でも `verified_kept` が確かめる）。`verified_kept` の結果は規則の間で共有しないが、`copy-dup-body` の中では `verified_kept` の文字列を `same_bodies` に渡し、同じ関数を規則の中で 2 回正規化しない。`same_bodies` は、`_outline` の外形の組が 2 つ以上のファイルと 2 種類以上の関数名にまたがる関数にだけ `_shape` を当て、`_shape` の形の組が同じ条件を満たす関数だけを正規化する（差し替えて呼ばれた関数を数える。詳細設計書の「`copy-dup-body` の費用と、正規化する関数の絞り込み」）
  - 本体に内側の `class` を持ち、そのメソッドの引数の型注釈だけが違う 2 本は、`_shape` が同じノードの数と同じ形を返し、`normalized_body` も同じ文字列を返す。内側の `class` の docstring だけが違う 2 本は違う文字列
  - 内側の関数の引数の型注釈・返り値の注釈・docstring・デコレータだけが違う 2 本を、名前を変えて別のファイルに置くと、比べる範囲のノードの数が `min_body_nodes` 以上なら `same_bodies` まで残って 1 件になる（`_compared` が正規化で外す部分を数えない。生の `ast.walk` で形を作る実装では外形か形の段で分かれて落ちる。詳細設計書の「比べる範囲と検出の範囲」）
  - 同じファイルの最上位に同じ名前の関数を 2 つ置き（`typing.overload` の宣言と実装の形）、その（パス, 名前）を `kept` に載せると、`check_body` も `--only copy-dup` の入口も `config_broken` を返す
  - `a.py` と `b.py` に、本体の違う同名のラッパー `load` を置き、`body` を `differs` にした `kept` の項目に載せると、`copy-dup` の件数に入らず `config_broken` にもならない。ラッパーでない、本体の違う同名の公開関数の組も同じ。`differs` の項目で関数の名前がそろっていない、`body` が `same`・`differs` のどちらでもないと `config_broken`。`differs` の項目の一方の本体を、もう一方と同じ処理（名前と局所変数名だけが違う形を含む）に書き換えると、`--only copy-dup` の入口も `config_broken` を返す（後から同じ処理に戻った組の例外が切れる）
  - 受け入れ条件 8 の原文を、`ndf check` の入口を同じプロセスで呼んで確かめる。本体が違う同名の関数の組を置いた木で、改名の前は `copy-dup` の関数の指摘が 1 件で入口が通る。片方を改名した後は、基準を下げる前は失敗する。`--write-spec` で基準を下げた後は、`copy-dup` と `copy-dup-body` の両方が基準と一致して通る（このタスクで変える名前の集計の後に確かめる）
  - 正規化の区別（詳細設計書の `normalized_body` と `_key` の単体テストの観点）: スコープの違う引数の参照、`class` の本体で後から束縛する名前と条件の中でだけ束縛する名前、`import` の参照先と局所名、`type_params=[]` を足した写しで同じ文字列

### Task 7: `child-deps` が表のすべての子について `needs` の輪を見つける

- **対象ファイル:**
  - `plugins/ndf/src/ndf/checks/child_deps.py`
  - `plugins/ndf/tests/checks/test_child_deps.py`
- **変更内容:** 詳細設計書の「子の表と `child-deps`」のとおり、`_every_closure` を足し、`check` の頭で 1 回だけ呼ぶ。返した閉包の表を `import_findings` と `plan_findings` へ渡し、既存の検査が `closure` を呼び直さないようにする
- **満たす受け入れ条件:** 無し（5233:10 の決まりが頼る検査を用意する。5233:10 は Task 8 で満たす）
- **進め方:** 失敗するテスト（モジュールを持たず表の書き手でもない子どうしの `needs` に輪を足すと `CheckError`）→ 実装 → 整理

### Task 8: 実装の PR の中で足せる子の表の変更を決まりに書く

- **対象ファイル:**
  - `plugins/ndf/src/ndf/checks/README.md`（「子の表の規則」）
  - `plugins/ndf/src/ndf/checks/children.json`（`summary`）
- **変更内容:** 設計書の決定 6 の 4 つの条件を README の「子の表の規則」に書き、`summary` に要点を足す。子を足す・消す、`packages`・`tables`・`closed`・`order`・`lane` の変更は今までどおり設計書の「子の表の変更」を経ると書く
- **満たす受け入れ条件:** 5233:10・5233:11
- **進め方:** 文書の変更なのでテスト駆動にしない。`.md` の文言を照合するテストは書かない（リポジトリの方針）。子の表の既存のテスト（`test_child_deps.py`）が通ることと、レビューが読んで確かめる

### Task 9: copy-dup の直し方の決まりを置き、修正担当に読ませ、worker にどのプロジェクトにも当てはまる指示を置く

- **対象ファイル:**
  - `plugins/ndf/src/ndf/checks/README.md`（「コピーで生まれた重複の規則」）
  - `plugins/ndf/agents/worker.md`
  - `plugins/ndf/src/ndf/core/worker.py`（`copy_dup_rule`。プランから `ndf answer work` → `ndf worker run` で起動する worker の規則文へ、`agents/worker.md` の印の間の文を読んで足す）
  - `plugins/ndf/contracts/data/review-criteria.json`
  - `plugins/ndf/contracts/schemas/ndf-settings/review.schema.json`
  - `plugins/ndf/docs/contracts/ndf-settings.md`
  - `.ndf/review.json`
  - `plugins/ndf/src/ndf/adapters/git.py`（URL を持たない取得元 `RemoteSource`・`source_of_url`・`Git.remote_source`・`transport_verified`・`ensure_blob` を新設し、`Git.remote_repo` を `remote_source` の上に置く。`Git.fetch_commits` に `probe` を足す）
  - `plugins/ndf/src/ndf/domains/crossreview/criteria_decide.py`（`CopyDupDecl`・`copy_dup_of`・`fixer_copy_dup`）
  - `plugins/ndf/src/ndf/adapters/git_remote.py`（`fetch_ref` に `probe` を足す。`probe` では、Git の版によらず `ls-remote` と SHA を指定した取得の経路を使い、`FETCH_HEAD` を書かず、自動メンテナンス・コミットグラフの生成・サブモジュールの取得・bundle の取得を起こさず、転送に従わない取得にする）
  - `plugins/ndf/src/ndf/domains/crossreview/threads.py`（`Reader.current_base`）
  - `plugins/ndf/src/ndf/domains/crossreview/reviewed_pr.py`（`readme_source_ok`）
  - `plugins/ndf/src/ndf/domains/crossreview/drive.py`
  - `plugins/ndf/src/ndf/domains/crossreview/fixer.py`（`_commit_decl`・`_readme_commit`・`_fix_prompt`）
  - `plugins/ndf/tests/domains/crossreview/test_crossreview_criteria.py`
- **変更内容:** 設計書の決定 7 と詳細設計書の「直し方の決まりと、worker・修正担当への指示」のとおり。決まりの本文（共通にしない関数を `copy_dup.kept` に載せる手順と、ラッパーを `body` が `differs` の項目で載せる手順を含む）は README の 1 か所だけに置く。手順は関数の指摘（`同じ名前の関数 …` と `copy-dup-body`）だけに当て、文字列の指摘（`同じ文字列 …`）には当てないことも README に書く。`review-criteria.json` には修正担当に README を読ませる項目の文だけを置く。`worker.md` には README のパスも見出しも書かず、README を読む指示も置かない。置くのは、copy-dup の関数の指摘を中身が同じ関数の改名で通さず、共通の関数にまとめられなければ直さずに `gate` で返し、外から呼ばれている名前は変えずに `gate` で返し、文字列の指摘は今までどおり直す、という、どのプロジェクトにも当てはまる指示だけである（受け入れ条件 9 の変更後の文）。この指示の文は `worker.md` の 1 か所だけに、印の 2 行で囲んで置く。supervisor が起動する worker は `worker.md` を読み、プランから起動する worker には、`ndf worker run` の `system_prompt` が起動のたびに `worker.md` の印の間を読んで規則文へ足す。`core/worker.py` は文を持たない。worker へ README を届ける経路（前の版の計画の `records mvv current --readme`・MVV の欄の README の行・`project-mvv.md` などの変更）は、利用者の変更要求でこの計画から外し、https://github.com/devbasex/ai-plugins/issues/5600 で扱う。修正担当への項目は、`.ndf/review.json` の `copy_dup` を宣言したプロジェクトでは、差分によらず修正担当の起動ごとに足し、README を読むのは対象のパスの下を変えて関数の指摘を直すときだけと項目の文で決める。`read_settings` は変えず、メインディレクトリの `copy_dup` は読まない。確かめを始めるきっかけは、修正担当を最初に起動するときに、MVV のスナップショットのコミットの `.ndf/review.json` から `_commit_decl` で読み、修正担当を起動するラウンドごとに `Reader.current_base` で PR の今のマージ先を読む。スナップショットに `copy_dup` のキーがあるか、今のマージ先がスナップショットを読んだブランチ（`_Run.mvv_branch`）と違うときに確かめを始める。`_commit_decl` は、本文の有無によらず先に `ensure_blob` でファイルの種類を判定し、部分クローンで本文が手元に無ければ、そのファイルだけを取得して読む。宣言の型と検証は `criteria_decide` に置き、形の誤りは今の `criteria_decide.ReviewDeclInvalid` で返す（`ndf.contracts` に新しいモジュールは置かない）。確かめを始めるときは、前に確かめたマージ先と同じなら、前の結果を使い回す。違えば（最初のラウンドを含む）、`readme_source_ok` が、起動の引数（`--follow-base` を含む）によらず `Git.remote_source` で取得元を照会し（`check_base_source` は変えない）、`transport_verified` で通信を確かめる。リモートヘルパーの設定（`remote.<名前>.vcs`）があれば確かめられないとし、HTTPS では転送に従わない設定にできることを確かめ、SSH ではホスト鍵の検証が `stricthostkeychecking true` のときだけ有効とする。確かめたら、確かめたリモートから既存の `git_remote.fetch_ref`（`probe=True`）でマージ先を取得する。`probe` では Git の版によらず `ls-remote` の出力のコミットを SHA で取得し、そのコミットから宣言の値と README を読む。そのコミットが MVV のスナップショットのコミットと違っても採用する。この取得と README・宣言の本文の取得は、`FETCH_HEAD`・追跡参照・Git の設定を変えず、自動メンテナンス・コミットグラフの生成・サブモジュールの取得・bundle の取得（`-c fetch.bundleURI=`）も起こさない。PR のマージ先を読めないとき、マージ先の照会か取得が失敗したとき、宣言か README の本文の取得のコマンドが失敗したとき（`ensure_blob` の `unfetched`）は、次に修正担当を起動するラウンドでやり直す。同期の取得（`fetch_tips`）は変えない。修正担当を起動しない起動では、Git も GitHub の要求も増やさない。README の本文は `ensure_blob` で手元にそろえ、修正担当の `git show` には遅延取得を止める環境変数と `--no-replace-objects` を付ける。ai-plugins の `.ndf/review.json` に `copy_dup` の宣言（`code`・`readme`・`section` の 3 つ）を足す。この書き換えは共通原則 C7 に当たるので、実装の PR の承認資料に差分を載せ、リリース承認ゲートで人が見る（自動の承認では通さない。設計書の「人の承認」）
- **満たす受け入れ条件:** 5233:9
- **進め方:** 失敗するテスト → 実装 → 整理。失敗するテストは次のとおり
  - MVV のスナップショットのコミットの `.ndf/review.json` に `copy_dup` の宣言があれば、差分が宣言したパスの外のファイルだけでも、`_fix_prompt` の指示に項目が入る（README を読むのは宣言した範囲のファイルを変えるときだけという条件は、項目の文で決まる振る舞いで、文面は照合しない）。宣言が無ければ、差分に `plugins/ndf/src/ndf/` の下のファイルがあり作業ツリーに同じパスの README があっても入らない（同じ構成の別のリポジトリ）
  - メインディレクトリの `.ndf/review.json` の `copy_dup` を消しても、形を崩しても、別の値にしても、項目の有無と値は変わらず、レビューも止まらない（`_commit_decl` はメインディレクトリのファイルを開かない）
  - `fetch_ref` は、`probe=True` なら Git の版によらず `--porcelain` の取得を打たず、`ls-remote` と SHA を指定した取得を打ち、照会と取得のどの失敗も `GitError` で送出する（`FetchUnsupported` ではない）。SHA の取得の引数に `--no-write-fetch-head`・`--no-auto-maintenance`・`--no-write-commit-graph`・`--recurse-submodules=no`・`--refmap=`・`-c http.followRedirects=false`・`-c fetch.bundleURI=` がある
  - `copy_dup_of` は、形の誤りと、知らないキー（前の版の `branch` を含む）で `ReviewDeclInvalid` を送出する
  - 宣言をマージした後の最初の起動でも、部分クローンで宣言の本文が手元に無い起動でも、`_commit_decl` がスナップショットのコミットから宣言を返し、項目が入る。修正担当を起動しない起動では、`Reader.current_base` も `readme_source_ok` も呼ばない。スナップショットに宣言が無く、PR の今のマージ先がスナップショットを読んだブランチと同じなら、`readme_source_ok` を呼ばない。スナップショットに宣言が無くても、`--base` に PR のマージ先と違うブランチを渡した起動と、2 ラウンド目に宣言のあるブランチへマージ先を付け替えた起動では、今のマージ先の宣言で項目が入る
  - `readme_source_ok` が返したコミットが MVV のスナップショットのコミットと違っても（レビューの途中で別の PR がマージされた場合）、項目が入り、値はそのコミットの宣言から取る。2 ラウンド目に PR のマージ先が変わると、前の結果を使わず、新しいマージ先で `readme_source_ok` を呼び直す。スナップショットを A から読み、マージ先が B → A → B と変わると、A のラウンドで B の結果を捨て、最後の B で `readme_source_ok` を呼び直す
  - `readme_source_ok` は GitHub を呼ばず、`remote_source`・`transport_verified`・`fetch_ref` をこの順に呼ぶ。`fetch_ref` に `probe=True` が渡る。取得元がフォーク・通信の検証が偽（`remote.<名前>.vcs` がある場合と、`-c http.followRedirects=false` を付けても転送に従う設定の場合を含む）なら `fetch_ref` を呼ばずに `None`。`fetch_ref` の `GitError` は `None` になり、次のラウンドでやり直す。理由の文に URL が入らない
  - `_commit_decl` は、コミットの `.ndf/review.json` の宣言を返す。ファイルが無い・`copy_dup` が無いときは `None` と空の理由（宣言が無い。注意を残さない）、本文をそろえられない・シンボリックリンク・JSON として読めない・形が違うときは `None` と理由を返し、どれも例外を送出しない。シンボリックリンクは、本文が手元にあってもなくても同じ戻り値になる（本文を読む前にモードを判定する）
  - 宣言を読めないとき（シンボリックリンク・本文をそろえられない・JSON として読めない・形が違う）、PR のマージ先・取得元・通信を確かめられないとき、取得に失敗したとき、README の本文をそろえられないときは、項目を足さず、注意が 1 行残り、レビューは止まらない（受け入れ条件 9 の「確かめられなければ理由を残して続ける」）。宣言が無いとき（`.ndf/review.json` が無い・`copy_dup` のキーが無い）は、項目を足さず、注意も残さない
  - `_fix_prompt` の項目には、確かめたリモートから取得した PR の今のマージ先のコミットと、そのコミットから読んだ宣言の README のパス・見出し・対象のパスが入り、メインディレクトリの宣言を別の値にしておいてもその値は入らず、作業ツリーの README のパスも、`--base` に渡したコミットも入らない。項目の文面は照合しない
  - `_readme_commit` は、2 ラウンドで修正担当を起動し、PR のマージ先が変わらなければ、`_commit_decl`（きっかけ）・`readme_source_ok`・README の `ensure_blob` を 1 回だけ、`Reader.current_base` をラウンドごとに 1 回呼ぶ
  - `ensure_blob` は、パスの上のツリーと本文の有無を、`<commit>^{tree}` を引数にし、パスで絞った `rev-list --objects --missing=print` で確かめる。パスには `:(top,literal)` を付け、`ls-tree --full-tree` と同じ項目を、起動したディレクトリによらずパターンとして展開せずに指させる。`--filter=tree:<パスの要素の数>` を付け、対象がディレクトリでも配下を列挙させない。`present` の判定と取得する ID には、`ls-tree` が返す項目の ID と同じ行を使う（手元に無いオブジェクトを取得せずに `?<ID>` で出すので、`GIT_NO_LAZY_FETCH` を読まない Git 2.38〜2.44 でも遅延取得の子プロセスを起こさない。手元に無い blob の ID を直接渡すと、Git 2.38.0 と 2.43.0 は `bad object` で拒むため、blob の ID は渡さない）。ツリーがそろっているときだけ `ls-tree` で種類とモードを読む。取得は blob の ID だけを `--no-write-fetch-head`・`--no-auto-maintenance`・`--no-write-commit-graph`・`--recurse-submodules=no`・`--refmap=`・`-c http.followRedirects=false`・`-c fetch.bundleURI=` 付きで、`--filter` を付けずに打つ（`FETCH_HEAD`・追跡参照・Git の設定を変えない）。取得のコマンドが失敗すれば `unfetched`、取得しても無ければ `missing`。パスの上のツリーが手元に無い（`tree:0` の部分クローンで、同期の後に進んだマージ先を取得した）ときは `treeless` を返し、ツリーを取得せず、`ls-tree` も打たない（README を採用せず、注意を 1 行残す）。コミットにパスが無ければ `absent`、シンボリックリンク（モード `120000`）かディレクトリなら `irregular` で、取得しない。Git の実行を差し替えて引数で確かめる
  - `source_of_url` はユーザー情報付きの HTTPS を受け付け、返り値に URL もユーザー情報も残さない。`transport_verified` は、`.git` 付きの URL のキーに `false` を置いた設定、ユーザー名付きの URL の `sslVerify` か `followRedirects` のキーがある設定、`-c http.followRedirects=false` を付けた照会が `false` を返さない設定で偽を返し、別のホスト向けのキーだけが `false` なら真を返す。SSH では `ssh -G` に `-l git`・URL のホスト・`-o SendEnv=GIT_PROTOCOL` と、URL にポートがあるときだけ `-p` を渡し、`hostname` と `port` が GitHub の SSH の接続先でなければ偽。`stricthostkeychecking` が `ask`・`accept-new`・`false` なら偽。`hostkeyalias` の値が `hostname` と違えば偽
  - worker が関数の指摘を改名で通さず `gate` で返すこと、外から呼ばれている名前を変えないことは、`worker.md` の印の間の文で決まる振る舞いで、単体テストにできない（文言を照合するテストは書かない方針）。文はレビューで読んで確かめる。プランから起動する worker に届くことは、`system_prompt` の返す規則文に、一時のディレクトリに置いた `worker.md` の印の間の文が入ることと、`worker.md` が無いか印が 1 組でなければ `WorkerError`（`precondition`）になることで確かめる

## レビューの単位

分け方の理由: 見込みの合計は約 1,600 行で、上限の 1,000 行を超えるので、タスクの依存の向き（共有の部品 → 呼び出し元 → 検査 → 決まり）で 5 つに分け、依存の無い輪の検出を 1 つの単位として独立させた（合わせて 6 つ）。退行テスト（Task 1）は小さく、共有モジュールと同じく呼び出し元より前に要るので、最初の単位にまとめた。呼び出し元の 3 つのタスクは、合わせると 520 行になるので 2 つの単位に分けた。受け入れ条件 1・2・6 は、17 ファイルの寄せがすべて済む「呼び出し元（relay）」の単位でだけ確かめて記録する。「共有の読み取り」の単位では、共有モジュールを X0 に登録したことだけを確かめ、条件 1 は記録しない。受け入れ条件 12 は、`copy-dup` の数え方を最後に変える「本体の比較」の単位でだけ記録する。前の単位で記録すると、途中の状態のテストの結果が、最後の変更の後の確かめとして使い回されるためである（Task 1 の「満たす受け入れ条件」）。前の単位は、退行テストと既存のテストと、その時点のラチェットが通ることを完了の条件にする。relay を別の単位にしたのは、秘密と認証の設定を読む経路が最も多く集まり、レビューで読む量を分けるためである。秘密を読む経路は relay の外にもある（Task 3 の `lint_secret._read_secret` が HMAC のキー、Task 4 の `issues_ask.refusal_secret` が拒否のキーを読む）。そのため、リリース承認ゲートで人が見る C1 の差分（設計書の「人の承認」）は、relay の単位に限らず、該当する単位ごとに載せる（「完了の定義」）。呼び出し元の 2 つの単位と「本体の比較」は、どれも `ratchet.json` の基準の行を書き換えるので直列にした。「本体の比較」は 410 行で目安の 400 行を少し超えるが分けない。正規化と組の集計と規則の登録は、片方だけでは `ndf check` の件数として確かめられないためである。「子の表の輪の検出」（Task 7）は、ほかの単位に依存せず、触るファイル（`child_deps.py`・`test_child_deps.py`）もほかの単位と重ならないので、最初の実行順で「共有の読み取り」と並べて進める。呼び出し元の移行と本体の比較の完了を待たせない。「決まりと読む指示」は README を触る Task 8・9 を束ね、Task 8 の条件 2 が頼る輪の検出の単位の後に置く。

| 単位 | 含むタスク | 満たす受け入れ条件 | 見込みの差分の行数 | 実行順 | 先に要る単位 | マージの順 | 実際の行数 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 共有の読み取り | Task 1・2 | 5233:3・5233:4・5233:5 | 400 | 1 | 無し | 1 |  |
| 呼び出し元（adapters・core・progress・entry・release・records） | Task 3・4 | 無し | 310 | 2 | 共有の読み取り（呼び出し元が ndf.safe_read の open_regular・read_regular を呼び、退行テストを置いたテストのファイルを触る） | 3 |  |
| 呼び出し元（relay） | Task 5 | 5233:1・5233:2・5233:6 | 210 | 3 | 共有の読み取り（呼び出し元が ndf.safe_read を呼び、退行テストを置いた test_relay_key_helper.py に FIFO のテストを足す）、呼び出し元（adapters・core・progress・entry・release・records）（どちらも寄せて減った copy-dup の件数へ ratchet.json の基準を下げるので、同じ行を順に書き換える） | 4 |  |
| 本体の比較 | Task 6 | 5233:7・5233:8・5233:12 | 410 | 4 | 呼び出し元（relay）（copy-dup-body の最初の基準は、読み取りのコピーを寄せた後に測った件数にする（設計書の「壊れうる箇所 3」）。ratchet.json も同じファイルを触る） | 5 |  |
| 子の表の輪の検出 | Task 7 | 無し | 80 | 1 | 無し | 2 |  |
| 決まりと読む指示 | Task 8・9 | 5233:9・5233:10・5233:11 | 190 | 5 | 本体の比較（README の直し方の決まりと、修正担当への読む指示と worker への指示が、規則 copy-dup-body の名前と指摘を前提にする）、共有の読み取り（同じ children.json を触る（X0 の packages の後に summary を足す））、子の表の輪の検出（README に書く決まりの条件 2 が、表のすべての子の輪を見る検査を前提にする） | 6 |  |

## 並列と直列

| 実行順 | この実行順の単位 | 並列に流れる単位（依存が無く、触るファイルが重ならない） | 直列に残す依存と理由 |
| --- | --- | --- | --- |
| 1 | 共有の読み取り、子の表の輪の検出 | 共有の読み取り: 子の表の輪の検出<br>子の表の輪の検出: 共有の読み取り、呼び出し元（adapters・core・progress・entry・release・records）、呼び出し元（relay）、本体の比較 | 無し |
| 2 | 呼び出し元（adapters・core・progress・entry・release・records） | 呼び出し元（adapters・core・progress・entry・release・records）: 子の表の輪の検出 | 共有の読み取り → 呼び出し元（adapters・core・progress・entry・release・records）: 呼び出し元が ndf.safe_read の open_regular・read_regular を呼び、退行テストを置いたテストのファイルを触る |
| 3 | 呼び出し元（relay） | 呼び出し元（relay）: 子の表の輪の検出 | 共有の読み取り → 呼び出し元（relay）: 呼び出し元が ndf.safe_read を呼び、退行テストを置いた test_relay_key_helper.py に FIFO のテストを足す<br>呼び出し元（adapters・core・progress・entry・release・records） → 呼び出し元（relay）: どちらも寄せて減った copy-dup の件数へ ratchet.json の基準を下げるので、同じ行を順に書き換える |
| 4 | 本体の比較 | 本体の比較: 子の表の輪の検出 | 呼び出し元（relay） → 本体の比較: copy-dup-body の最初の基準は、読み取りのコピーを寄せた後に測った件数にする（設計書の「壊れうる箇所 3」）。ratchet.json も同じファイルを触る |
| 5 | 決まりと読む指示 | 決まりと読む指示: 無し | 本体の比較 → 決まりと読む指示: README の直し方の決まりと、修正担当への読む指示と worker への指示が、規則 copy-dup-body の名前と指摘を前提にする<br>共有の読み取り → 決まりと読む指示: 同じ children.json を触る（X0 の packages の後に summary を足す）<br>子の表の輪の検出 → 決まりと読む指示: README に書く決まりの条件 2 が、表のすべての子の輪を見る検査を前提にする |

## リファクタリングの時機

| 時機 | 対象 | 理由 |
| --- | --- | --- |
| 実装の前（プレリファクタリング） | しない | 既存のファイルへの変更は、どれも 1〜3 個の関数の中で開く処理を差し替えるか、関数と設定を足すだけである。触る既存のファイルで大きいものは `domains/relay/account_files.py` 993 行・`domains/crossreview/drive.py` 988 行・`domains/records/issues_ask.py` 911 行だが、触るのは関数 1 つずつである。同じ既存のファイルを触るタスクは 9 つのうち `ratchet.json` の 4 つ（基準の行だけ）と `README.md`・`children.json` の 2 つずつ。関係するテストは `test_copy_dup.py` 8 個・`test_child_deps.py` 12 個・`test_crossreview_criteria.py` 28 個・`test_relay_key_helper.py` 10 個・`test_account_dir.py` 47 個・`test_cli.py`（records）32 個 |
| 実装の中 | 各タスクで行う | `tdd-cycle` のリファクタリングのステップ |
| スプリントの終わり（cross-refactoring） | `lint_secret._read_secret` と `issues_ask.refusal_secret`（どちらも決めたバイト数だけ秘密の値を読み、所有者とモードを確かめる）、`relay` の `account_dir._read_fixed`・`account_files._open_fixed`・`account_sync._open_side`（開いた後に記録した実体との一致を確かめる同じ形） | 寄せた後も、開いた後の確認が同じ形で 2〜3 か所に残る。単位をまたぐもの（`lint_secret` と `issues_ask`）があり、局所の整理では見えない |

## リスクと対処

| リスク | 対処 |
| --- | --- |
| `domains/relay/*`・`domains/records/*`・`children.json` を触る別の変更と衝突する（設計書の「壊れうる箇所 4」） | 呼び出し元は該当の関数だけを替え、`children.json` は 1 行の追加に留める。先にマージされた側に合わせて取り込む |
| FIFO で止まっていた 6 ファイルが、寄せた後は止まらず「読めない」になる（設計書の「壊れうる箇所 2」） | 止まる挙動に頼るテストが無いことを、各単位で既存のテストを通して確かめる |
| `copy-dup-body` の最初の件数と `min_body_nodes` が、設計の試算（34 組・閾値 20）と違う | Task 6 で寄せた後に数え直し、測った値を基準と閾値にする |

## 完了の定義

- [ ] 受け入れ条件（5233:1〜5233:12）をすべて満たし、条件ごとに確かめ方と結果が対応している
- [ ] `uv run --frozen --project . --all-extras pytest plugins/ndf/tests -q -n 4`、`ndf check`、`bash scripts/check-lint.sh` が通る
- [ ] 手動確認（マージ前）: 自分で読み取りの処理を持つのが `safe_read.py` と `contracts/worker_paths.py` だけである（受け入れ条件 2）。`S_ISREG` の有無では候補を絞らない。`core/places.py` の `read_checkout_id` と `progress/recover.py` の `_read_at` のように、もともと `S_ISREG` を使わずに読む箇所があるためである。手順は次のとおり。(1) `git grep -n O_NOFOLLOW -- 'plugins/ndf/src/ndf/*.py'` で、残っているすべての箇所を出す。(2) 各箇所を、設計書の「`O_NOFOLLOW` を使う 31 ファイルの分類」と、その下の「変えない箇所」に突き合わせる。(3) 寄せた 17 ファイルに残る箇所が、書き込み・ディレクトリ・同期など「変えない箇所」に挙げたものだけであることを確かめる。(4) 表に無いファイルが出たら、読み取りかを読んで確かめ、読み取りなら受け入れ条件 2 を満たさないとして記録しない。README と `worker.md`・`review-criteria.json` に受け入れ条件 9〜11 の決まりと指示がある。`worker.md` には README のパス・見出しと README を読む指示が無く、どのプロジェクトにも当てはまる指示だけがある
- [ ] リリース承認ゲートの承認資料に、秘密と認証の設定を読む経路の差分と、呼び出し元に残した検査（所有者・モード・リンク数・実体の一致）と、それを守る既存のテストが通ったことを載せる（設計書の「人の承認」の C1）。載せるのは、該当する実装の PR ごとである。「呼び出し元（adapters・core・progress・entry・release・records）」の PR は `lint_secret._read_secret`（HMAC のキー）と `issues_ask.refusal_secret`（拒否のキー）、「呼び出し元（relay）」の PR は `account_dir`・`account_files`・`account_relogin`・`account_sync`・`key_helper`（アカウントと認証の設定）を載せる
- [ ] 同じ承認資料に、Task 9 で足すリモートの URL を読む経路（`Git.remote_source`・`source_of_url`・`transport_verified`、修正担当を起動するときの確かめ（`readme_source_ok`・`Reader.current_base`）、修正担当への項目）の差分を載せる。あわせて、ユーザー情報付きの URL を渡しても、URL とユーザー情報が結果・注意・偽の理由の文・実行の状態（`_Run`・状態ファイル）に残らないことを確かめるテストが通った結果を載せる（設計書の「人の承認」の C1 の「取得元の URL の扱い」）。承認する人が、利用者のリモートの認証情報が記録に残らないことを確かめられるようにするためである
- [ ] 同じ承認資料に、README の変更の権限が AI への指示の変更の権限になること（共通原則 C2「認証・認可を変える」）を確かめる材料を載せる（設計書の「人の承認」の C2）。載せるのは次の 3 つである。(1) 誰が指示を変えられるか（修正担当の手順と、どの README のどの節を読ませるかの宣言の値は、PR のベースリポジトリのマージ先へ変更を入れられる人。宣言の値と、確かめを始めるきっかけは、取得元を確かめたマージ先のコミットの `.ndf/review.json` から読み、メインディレクトリの宣言は使わないので、作業ブランチの作成者は値を変えられず、手順の配布もレビューも止められない。worker は README を読まないので、worker の手順を変えられる人は増えない）。(2) どの取得元を採用するか（取得元と URL の形と通信の検証の条件、それを取得の直前に確かめ、確かめたリモートへ `ls-remote` で照会したコミットを、同じリモートから SHA で取得し、そのコミットだけを採用すること、修正担当を起動する時点の PR のマージ先を読み直し、付け替えの前のマージ先で決めた手順を使わないこと、HTTPS の転送に従わないこと、README と宣言を読むための取得が `FETCH_HEAD`・追跡参照・Git の設定を変えず、自動メンテナンスを起動しないこと、`http://`・`git://`、リモートヘルパーで取得する設定（`remote.<名前>.vcs` か `<transport>::<address>` の URL）、検証を確かめられないときは採用しないこと）。(3) 修正担当と worker がどの指示を受け取るか（`review-criteria.json` の読む指示、`readme_source_ok` と `_commit_decl`、`agents/worker.md` の指示の差分と、`core/worker.py` がその文を読んで規則文へ足す変更）。設定の追加だけを見ても、マージ先のブランチを更新できる人に AI への指示を変える権限が加わることは読み取れないためである
- [ ] 同じ承認資料に、`.ndf/review.json` の `copy_dup` の宣言の差分を載せる（設計書の「人の承認」の C7）
