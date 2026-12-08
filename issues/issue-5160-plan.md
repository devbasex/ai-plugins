# 耐久ワークフローの保存先の用意: NDF の保存先と見分けられないディレクトリを退避せずに止める実装計画（#5160）

受け入れ条件のハッシュ値: #5160=e72599ac751e

## 関連リンク

- 要求仕様: [issue-5160-requirements.md](./issue-5160-requirements.md) 。課題は https://github.com/devbasex/ai-plugins/issues/5160 である。受け入れ条件は `5160:<番号>` で指す。番号は要求仕様書の受け入れ条件の番号である
- 設計書: [issue-5160-design.md](./issue-5160-design.md) 。詳細設計書: [issue-5160-design-detail.md](./issue-5160-design-detail.md)
- モード: `standard`。スプリントの課題が 4 件あり、保存先の用意が投げる例外 `StoreNotNdf` を新設し、NDF の書くファイルの表に行を足すため

## 修正対象

詳細設計書の「モジュールマップ」と、構成要素ごとの関数の仕様からコピーする。

| ファイル | 変える中身 |
| --- | --- |
| `plugins/ndf/contracts/domains/ndf-files.json` | 列 `legacy`・`match` と、`location` が `ndf-state` の行（チェックアウトの保存先の直下に NDF が置く名前。10 系の名前は `legacy` のフラグを付ける）を足す |
| `plugins/ndf/src/ndf/identity.py` | `ORIGIN_FILE`・`write_origin`・`read_origin` を新設し、`holds_data` が書き途中の一時ファイルの名前でもリンクならデータとみなすようにする |
| `plugins/ndf/src/ndf/core/durable_locks.py` | `StoreNotNdf`・`owner_text_ok`・`lock_place_ok`・`_held_file_ok` を新設する。`open_lock_file` をリンクをたどらない開き方にし、`write_owner` は排他を取った記述子を確かめてから書く |
| `plugins/ndf/src/ndf/core/legacy_store.py` | `moved_to` を新設し、`_migrate_target` が移した先に来歴の記録を書き、`_difference` が比べから来歴の記録を外す |
| `plugins/ndf/src/ndf/core/places.py` | `_mark_state`・`_only_loop_records` を新設し、`prepare` が `ndf-state` の行のフォルダを用意した後に来歴の記録を書く |
| `plugins/ndf/src/ndf/core/durable.py` | `Seen`・`_ndf_names`・`_format_is_ndf`・`_judge_store`・`_seen_store`・`_open_seen` を新設し、`prepare_store`・`_hold_if_current`・`_align_store`・`_retire_store`・`_write_format`・`_record_dbos` を、最初の確かめと書く直前の確かめを通す形に変える |
| `plugins/ndf/tests/core/test_durable_store.py` | 設計書のテスト設計の行ごとのテストを足し、古い保存先を `dbos/` だけで作る箇所を来歴の記録を足す形に合わせる |
| `plugins/ndf/tests/core/test_legacy_store.py` | 移し替えの来歴の記録と、途中で止まった形からのやり直しのテストを足す |

見込みの行数は追加と削除の和である。工程が書く `issues/issue-*` は数えない（`git diff --shortstat <ベース>...HEAD -- . ':(exclude)issues/issue-*'`）。

## タスク分解

分け方と順番の理由: 種類は機能追加なので、最初に、変えた後も残る今の振る舞い（条件 5〜8）を縛る退行テストを置く。次に、保存先の見分けが読む 2 つの材料、来歴の記録とロックのファイルの確かめを作る。詳細設計の依存の向きに合わせ、読まれる側から作る。依存の向きは `places.py` → `legacy_store.py` → `durable_locks.py` → `identity.py` で、`durable.py` はそのすべてを読む。来歴の記録は、保存先の見分けを入れる前に、移し替えと保存先の表の位置の用意が書き始めておく必要がある。見分けを先に入れると、来歴の記録を持たない 10 系の保存先が退避されずに止まるためである。最後に、保存先の用意に最初の確かめを入れ、続いて書く直前の確かめと退避の後の確かめを入れる。最初の確かめだけで条件 1〜4 を満たせるので、2 つに分けて、それぞれ単独で確かめられるようにする。

### Task 1: 変えた後も残る今の保存先の用意の振る舞いを縛る

- **対象ファイル:** `plugins/ndf/tests/core/test_durable_store.py`
- **変更内容:** 次の 3 つを縛るテストを足す（設計書のテスト設計の 6・7・8 の行）。今のテストで既に縛っている振る舞いは足さない
  - 形の番号が今より古い保存先は退避される
  - 無いか空のディレクトリには `format.json` が書かれる
  - 形の番号が今と同じ保存先は何も変えずに使われる
- **満たす受け入れ条件:** 5160:6・5160:7・5160:8
- **進め方:** 今のコードで通るテストを書いてコミットする（今の振る舞いを縛る退行テスト）

### Task 2: 来歴の記録を置き、移し替えが書く

- **対象ファイル:** `plugins/ndf/src/ndf/identity.py`・`plugins/ndf/src/ndf/core/legacy_store.py`・`plugins/ndf/tests/core/test_legacy_store.py`
- **変更内容:** 詳細設計の「来歴の記録」と「前のバージョンの記録の移し替え」の関数の仕様のとおり。対象は次の関数である
  - `identity.py` の `ORIGIN_FILE`・`write_origin`・`read_origin`・`is_origin_work`・`sweep_origin_work`・`holds_data`
  - `legacy_store.py` の `moved_to`・`_migrate_target`・`_difference`
- **満たす受け入れ条件:** 無し（条件 5 の材料を作る。条件 5 は Task 6 で満たす）
- **進め方:** 失敗するテスト → 通す最小の実装 → 整理。失敗するテストは次のとおりである
  - `write_origin` が既にあれば書かずに偽を返す
  - `write_origin` が名前の無い一時ファイルで書き、`os.link` が例外を投げても `ndf-origin.json` もほかの名前も残らない
  - `O_TMPFILE` を使えない形でも、作業ディレクトリで書き終えてから記録を公開し、権限が `0o600` で、作業ディレクトリが残らない。公開の前に止めた形から呼び直しても記録を置け、移し替えのやり直しも止まらない
  - 短い書き込みでも残りを書き、完成した記録だけを置く
  - 移し先に移し元と同じデータと、今回の移し元を指す `ndf-origin.json` があり、ほかの名前が無い形（名前を付けた後に止まった）から移し替えをやり直すと、移行が終わる
  - 移し元に `ndf-origin.json` があれば、`migrate` が何もコピーせず移し元を消さずに止まり、そのファイルを移して打ち直すと移行が終わる
  - `read_origin` がリンクと決まった形でない記録を返さない
  - `holds_data` が一時ファイルの名前のリンクをデータとみなし、表の正規表現に完全一致しない `.ndf-origin-work-` で始まる名前もデータとみなす
  - `is_origin_work` が表の正規表現の完全一致とディレクトリの種類で判定する
  - `sweep_origin_work` が、`owner` で帰属を確かめられ、排他を取れ、中身が `owner` と `record` だけの作業ディレクトリだけを消す
  - `migrate` が移した先に来歴の記録を書く
  - 記録を書いた後に止めた形から `migrate` をやり直せる
  - `moved_to` がマーカーの移し先を返す

  `identity.py` の単体のテストは、移し替えのテストと同じ `test_legacy_store.py` に置く。モジュールマップのテストのファイルは 2 つだけのためである

### Task 3: 保存先の表の位置の用意が来歴の記録を書く

- **対象ファイル:** `plugins/ndf/src/ndf/core/places.py`・`plugins/ndf/src/ndf/core/durable.py::_format_is_ndf`・`plugins/ndf/src/ndf/core/durable.py::_hold_if_current`・`plugins/ndf/src/ndf/core/durable.py::_align_store`・`plugins/ndf/tests/core/test_durable_store.py`
- **変更内容:** 詳細設計の「保存先の表の位置の用意」の関数の仕様と分岐の条件のとおり。`_mark_state`・`_only_loop_records` を新設し、`prepare` から呼ぶ。`placed` を書くかは、フォルダを自分で作ったかでなく、開いたフォルダの中身だけで決める（今の `_make` は変えない）。あわせて、`durable.py` に `_format_is_ndf` を足し、今の `_hold_if_current` と `_align_store` で使う。`format.json` があり NDF の形でなければ（形の番号が今のものでも `dbos` のキーが無いなど）、`_record_dbos` での書き直しも書き込みも退避もせずに `StoreNotNdf` で止まる。さらに、今の `_align_store` に `placed` の分岐を足す。形の番号が 0 で、`format.json` が無く、来歴の記録が `placed` で、`dbos/` が無ければ、退避せずに `_write_format` で書く。今の `_read_format` は読めない `format.json` にも 0 を返すので、`format.json` が無いことを条件に入れる。`StoreNotNdf` は Task 4 で足すので、このタスクは Task 4 の後に進める（詳細設計の「保存先の用意の流れ」の `_align_store`）。この分岐が無いと、`places.prepare` が来歴の記録を書いた新しい保存先を、今の `_read_format` が古い保存先（0）と読んで退避する
- **満たす受け入れ条件:** 無し（条件 5 と決定 1 の材料を作る）
- **進め方:** 失敗するテスト → 通す最小の実装 → 整理。失敗するテストは次のとおりである
  - 新しく作ったフォルダと、`loops/<名前>/record.jsonl` だけを持つフォルダには `placed` の記録が書かれる
  - `backup/` だけ、`dbos/` だけのフォルダには書かれない
  - 旧位置のマーカーが移し先を指すときは引き継ぎの記録が書かれ、別の場所を指すときは書かれない

  - `placed` の記録と `loops/<名前>/record.jsonl` だけを持つ保存先で `durable.session` を呼ぶと、退避されず、`loops/` が元の場所に残ったまま `format.json` が書かれる
  - `ndf-state` を空のディレクトリへのシンボリックリンクにすると、リンク先に来歴の記録が作られない
  - `placed` の記録と読めない `format.json` を持つ保存先で `StoreNotNdf` で止まり、`format.json` と `loops/` が元のパスに残る
  - 形の番号が今のもので `dbos` のキーの無い `format.json` を持つ保存先で、共有で使う経路も `StoreNotNdf` で止まり、`format.json` が書き換えられない
  - `ndf-state` と同じパスに通常のファイルがあると、`places.prepare` が今と同じく `PlaceError` で止まる
  - フォルダを作った後、開く前に `backup/` だけを持つ別のディレクトリへ差し替えると、来歴の記録を書かない（`loops/<名前>/record.jsonl` だけを持つディレクトリなら `placed` を書く）

  この時点の保存先の用意は、`_align_store` の `placed` の分岐のほかは記録を読まない

### Task 4: ロックのファイルを NDF のものと確かめてから開いて書く

- **対象ファイル:** `plugins/ndf/src/ndf/core/durable_locks.py`・`plugins/ndf/tests/core/test_durable_store.py`
- **変更内容:** 詳細設計の「ロックのファイル」の関数の仕様のとおり。`StoreNotNdf`・`owner_text_ok`・`lock_place_ok`・`_held_file_ok` を新設し、`open_lock_file` と `write_owner` を変える
- **満たす受け入れ条件:** 5160:4
- **進め方:** 失敗するテスト → 通す最小の実装 → 整理。失敗するテストは次のとおりである
  - `StoreNotNdf` の `kind`・`reason`・`paths`・`retired_to`
  - `open_lock_file` がリンクをたどらず中身を消さない
  - 排他を取った後に利用者の内容を持つファイルかハードリンクへ差し替えると、`write_owner` が書かずに `StoreNotNdf` を投げる

### Task 5: 保存先の用意の最初に、NDF の保存先と見分けられるかを確かめる

- **対象ファイル:** `plugins/ndf/contracts/domains/ndf-files.json`・`plugins/ndf/src/ndf/core/durable.py`・`plugins/ndf/tests/core/test_durable_store.py`
- **変更内容:** 表に `ndf-state` の行と列 `legacy`・`match` を足す（設計書の決定 2）。`Seen`・`Judged`・`_ndf_names`・`_judge_store`・`_seen_store` を新設する（`_format_is_ndf` は Task 3 で足したものを使う）。`prepare_store` の繰り返しの各回の最初に `_seen_store` を呼ぶ（決定 1・決定 3 の最初の確かめ）
- **満たす受け入れ条件:** 5160:1・5160:2・5160:3・5160:4
- **進め方:** 失敗するテスト → 通す最小の実装 → 整理。失敗するテストは、設計書のテスト設計の次の行である
  - 1・I1、2・I2、2・I2・決定 3、3、4
  - 決定 1（`backup/` だけ・`dbos/` だけ・リンクのマーカー）
  - 決定 1・決定 3（一時ファイルの名前のリンク）
  - 5（`dbos-backup-p4-20261108`）
  - 1・I1・決定 1（`dbos` のキーの無い `format.json`）
  - 決定 2（照合の規則）

  今のテストで古い保存先を `dbos/` だけで作る箇所は、来歴の記録を足す形に直す

### Task 6: 書く直前と退避の後にも確かめ、10 系の保存先を引き継ぐ

- **対象ファイル:** `plugins/ndf/src/ndf/core/durable.py`・`plugins/ndf/tests/core/test_durable_store.py`
- **変更内容:** `_open_seen` を新設する。書く直前の `format.json` の確かめを `_open_seen` の `_judge_store` へ集め、Task 3 で `_align_store` と `_hold_if_current` に置いた `_format_is_ndf` の直接の呼び出しを外す（詳細設計の「`_align_store` の分岐」の後の段落）。`_open_seen` は `_judge_store` の判定の結果（`Judged`）も返し、呼び出し元はそれを使って `format.json` を読み直さない。`_hold_if_current`・`_align_store`・`_retire_store`・`_write_format`・`_record_dbos` を変える。変え方は、詳細設計の「保存先の用意の流れ」の関数の仕様と「並行と排他」のとおりである（決定 3・決定 4）
- **満たす受け入れ条件:** 5160:2・5160:5・5160:7
- **進め方:** 失敗するテスト → 通す最小の実装 → 整理。失敗するテストは、設計書のテスト設計の次の行である
  - 決定 3 の各行
    - 無い `root` の作成・作る直前の同じ名前の利用者のディレクトリ・リンクの `root`・確かめの後の差し替え
    - 旧いロックの取得の後の `.git`・排他の下の `_read_format` の後の `README.md`・共有のロックの下の今の形の確かめ
  - 決定 4: 退避の後の停止の `retired_to`
  - 今の形の保存先を開く `prepare_store` の全体で、`format.json` を開いて解析するのが 2 回である（詳細設計の「`_align_store` の分岐」の後の段落）
  - 作業ディレクトリが残った保存先を開くと、`sweep_origin_work` が回収する
  - 決定 3・I2
  - 5・I3 の各行: 通常の移行の経路・マーカーからの引き継ぎ・途中で止まった移し替えのやり直し・`dbos/` と来歴の記録を持つ保存先の退避
  - 決定 1・I3: ループの記録の後のプランの保存先の用意

## レビューの単位

分け方の理由: 見込みの差分は 1,150 行で上限の 1,000 行を超えるので、依存の向きで 2 つに分ける。

- 前の単位: 保存先の見分けが読む材料（来歴の記録・ロックのファイルの確かめ）と、それを書く移し替えと保存先の表の位置の用意
- 後の単位: その材料を読んで保存先を見分け、止まる保存先の用意

前の単位だけをマージした時点では、保存先の用意は今と同じに動き、来歴の記録が増えるだけである。新しく作った保存先に `placed` の記録が付いても、前の単位に入れる `_align_store` の `placed` の分岐が退避せずに使う。そのため、単独でテストが通り動く。後の単位を前に置くと、来歴の記録を持たない 10 系の保存先が止まる。

前の単位は 610 行、後の単位は 540 行で、どちらも目安の 400 行を超える。前の単位をさらに分けると、来歴の記録を書く側（Task 2・3）とロックのファイルの確かめ（Task 4）が別の Pull Request になる。どちらも後の単位が読む材料で、レビューでは保存先の見分けの前提として一緒に読む必要があるため分けない。後の単位の最初の確かめ（Task 5）と書く直前の確かめ（Task 6）は、同じ判定の関数（`_judge_store`）を 2 つの時点で使う組である。Task 5 だけを先にマージすると、確かめた後に中身が変わったディレクトリへ書いてしまう穴（決定 3）が開いたままになる。そのため分けない。

| 単位 | 含むタスク | 満たす受け入れ条件 | 見込みの差分の行数 | 実行順 | 先に要る単位 | マージの順 | 実際の行数 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 来歴の記録とロックのファイル | Task 1・2・4・3 | 5160:4・5160:6・5160:7・5160:8 | 610 | 1 | 無し | 3 |  |
| 保存先の見分けと用意 | Task 5・6 | 5160:1・5160:2・5160:3・5160:4・5160:5・5160:7 | 540 | 2 | 来歴の記録とロックのファイル（保存先の見分けが来歴の記録（identity.read_origin）と StoreNotNdf・ロックのファイルの確かめ（durable_locks）を使う。来歴の記録を書く移し替えと保存先の表の位置の用意が先に無いと、10 系の保存先が止まる。同じ test_durable_store.py も触る） | 6 |  |

## 並列と直列

| 実行順 | この実行順の単位 | 並列に流れる単位（依存が無く、触るファイルが重ならない） | 直列に残す依存と理由 |
| --- | --- | --- | --- |
| 1 | 来歴の記録とロックのファイル | 来歴の記録とロックのファイル: 切り替えの閾値を 80% にする（#2588）、uv.lock ごとの環境で起動する（#4006）、走っているプロセスのロック（#4006）、使われなくなった環境の片付け（#4006）、取り直しの順序をテストが決める（#5241） | 無し |
| 2 | 保存先の見分けと用意 | 保存先の見分けと用意: 切り替えの閾値を 80% にする（#2588）、uv.lock ごとの環境で起動する（#4006）、走っているプロセスのロック（#4006）、使われなくなった環境の片付け（#4006）、取り直しの順序をテストが決める（#5241） | 来歴の記録とロックのファイル → 保存先の見分けと用意: 保存先の見分けが来歴の記録（identity.read_origin）と StoreNotNdf・ロックのファイルの確かめ（durable_locks）を使う。来歴の記録を書く移し替えと保存先の表の位置の用意が先に無いと、10 系の保存先が止まる。同じ test_durable_store.py も触る |

## リファクタリングの時機

| 時機 | 対象 | 理由 |
| --- | --- | --- |
| 実装の前（準備のリファクタリング） | しない | 触るファイルの最大は `durable.py` の 903 行で、触るタスクは 6 つのうち 2 つ（Task 5・6）。覆うテストは `test_durable_store.py` の 15 件と `test_legacy_store.py` の 23 件。`durable.py` の変更は、確かめの関数を新設して今の 3 つの経路の最初で呼ぶ形で、今の関数の分け方の上に載る。`test_durable_store.py`（254 行）は 5 つのタスクが触るが、テストを足すだけである |
| 実装の中 | 各タスクで行う | `tdd-cycle` のリファクタリングのステップ |
| スプリントの終わり（cross-refactoring） | 既存のパスを開かずに一時ファイルを作って置き換える処理と、リンクをたどらずに開いて通常のファイルかを確かめる処理 | #5160 の `identity.write_origin`・`durable._write_format`・`durable_locks.open_lock_file` と、#4006 の `cli_venv.write_marker`・`cli_venv.open_record` が同じ形の処理を持つ。ただし `cli_venv.py` は標準ライブラリだけを読む決まり（#4006 の設計の決定 2）があるので、まとめる先は `cli_venv.py` の側に限られる |

## 完了の定義

- [ ] 受け入れ条件（5160:1〜5160:8）をすべて満たし、条件ごとに確かめ方と結果が対応している
- [ ] 設計書のテスト設計の行ごとのテストが通る
- [ ] `plugins/ndf/tests/core` のテストがすべて通る
