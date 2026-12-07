# cross-review: GitHub が PR の head を反映する途中で止めず、読み直して追いつくのを待つの実装計画（#4754）

受け入れ条件のハッシュ値: #4754=44f59b20d611

## 関連リンク

- 要求仕様: [issue-4754-requirements.md](./issue-4754-requirements.md)（Issue の本文は報告で、受け入れ条件を持たない）
- 設計書: [issue-4754-design.md](./issue-4754-design.md)、詳細設計書: [issue-4754-design-detail.md](./issue-4754-design-detail.md)
- モード: standard（スプリントの 5 件の課題をまとめて設計承認ゲートを通す。conductor の判定）

## 修正対象

詳細設計書の「モジュールマップ」から転記する。

| ファイル | 変える中身 |
| --- | --- |
| `plugins/ndf/contracts/limits/cross-review.pr-head-catch-up.json` | 新設。読み直しの回数（`attempts`: 6）・間隔（`interval`: 10 秒）・最初の読み込みからの実経過の上限（`budget`: 120 秒）・読み手 |
| `plugins/ndf/src/ndf/domains/crossreview/threads.py` | スレッドの一覧に期限と古い head での打ち切り（`Window`・`Expired`・`HeadMoved`）と、1 回の読み込み全体を絶対期限で打ち切る `bounded` を足し、`patient` が期限を超えて待たない |
| `plugins/ndf/src/ndf/adapters/github.py` | `GitHub.repository` に時間の上限の秒（`timeout`）を渡せるようにし、期限の内でだけ再送する口 `GitHub.within` を足す |
| `plugins/ndf/src/ndf/adapters/github_limits.py` | `RetryWithin` に、5xx の再送も残り時間で止める `every` を足す。送る直前に期限を確かめるクライアント `deadline_client`（既存の `_ThenCall` を使う）と、期限切れの例外 `Expired` を足す |
| `plugins/ndf/src/ndf/domains/crossreview/carry.py` | `read_prior` を消し、`read_threads` と `read_comments` に分ける |
| `plugins/ndf/src/ndf/domains/crossreview/reviewed_pr.py` | `must_check`・`behind`・`catch_up` を足し、`why_unread` の確認が必要かの条件を `must_check` に分ける |
| `plugins/ndf/src/ndf/domains/crossreview/drive.py` | `drive`・`_drive_rounds` の起動の始めを、対象のリポジトリの確かめ → 読み直し → 一致の判定 → PR コメントの順にする |
| `plugins/ndf/tests/domains/crossreview/test_crossreview_pr_head_catch_up.py` | 新設。設計書のテスト設計の 7 行 |
| `plugins/ndf/tests/domains/crossreview/test_crossreview_finish.py` | 差し替える先を `carry.read_prior` から `read_threads`・`read_comments` に変える（詳細設計書の「設計の結果に無いファイル」） |

## タスク分解

分け方と順番の理由: 不具合なので、再現のテストを先に置く。古い head を 1 回返す PR で今のコードが止まることを、直す前に落ちるテストで確かめる。読み直しの部品（読み込みの分割と繰り返し）は、起動の順序を組む前にそろっている必要がある。そのため、読み込みの分割 → 読み直しと順序の順にする。読み込みの分割は振る舞いを変えないので、今のテストが通ることで確かめられる。

### Task 1: 祖先の古い head で止まる再現のテストを書く

- **対象ファイル:** `plugins/ndf/tests/domains/crossreview/test_crossreview_pr_head_catch_up.py`
- **変更内容:** 設計書のテスト設計の 7 行を書く。GitHub の応答と待ちの関数を差し替え、読み込みと待ちの回数を数える。受け入れ条件 1〜3 の行は今のコードで落ち、4・5 の行と働く範囲の 2 行（退行しない）は今のコードで通る
- **満たす受け入れ条件:** #4754:4・#4754:5（退行しないことを縛る）
- **進め方:** 1〜3 の行が今のコードで落ちることを確かめ、結果を実装の PR に残す

### Task 2: 引き継ぎの材料の読み込みを、スレッドと head・PR コメントの 2 回に分ける

- **対象ファイル:** `plugins/ndf/src/ndf/domains/crossreview/carry.py`、`plugins/ndf/tests/domains/crossreview/test_crossreview_finish.py`
- **変更内容:** 詳細設計書の「引き継ぎの材料の読み込み（carry）」のとおり。`read_prior` の呼び手 `drive._drive_rounds` は、この時点では 2 つの関数を続けて呼ぶ形に置き換え、順序は変えない。`test_crossreview_finish.py` の差し替える先を変える
- **満たす受け入れ条件:** 無し（T3 が使う部品を作る。振る舞いは変えない）
- **進め方:** 今のテストが通ることを確かめながら分ける。T1 で通っていた行が通り続けることも確かめる

### Task 3: 祖先の head を上限まで読み直し、起動の始めの順序を組み替える

- **対象ファイル:** `plugins/ndf/contracts/limits/cross-review.pr-head-catch-up.json`、`plugins/ndf/src/ndf/domains/crossreview/reviewed_pr.py`、`plugins/ndf/src/ndf/domains/crossreview/drive.py`、`plugins/ndf/src/ndf/domains/crossreview/threads.py`、`plugins/ndf/src/ndf/adapters/github.py`、`plugins/ndf/src/ndf/adapters/github_limits.py`
- **変更内容:** 詳細設計書の「スレッドの一覧の期限と打ち切り（threads）」と「読み直しの判定と繰り返し（reviewed_pr）」のとおり。読み直しの回数・間隔・実経過の上限は方針のファイルから読み、コードへコピーしない。`drive`・`_drive_rounds` の起動の始めを、対象のリポジトリの確かめ → 読み直し → 一致の判定 → PR コメントの順にする
- **満たす受け入れ条件:** #4754:1・#4754:2・#4754:3・#4754:4・#4754:5
- **進め方:** T1 のテストを通す最小の実装 → `uv run pytest tests/domains/crossreview -q` → 整理

## レビューの単位

分け方の理由: 1 つの課題を 1 つの単位にした。見込みの差分は 540 行で、目安の 400 行を超えるが上限の 1,000 行には収まる。半分はテストのファイルの新設である。テストと実装を別の単位に分けると、単位が単独で読めなくなる。

| 単位 | 含むタスク | 満たす受け入れ条件 | 見込みの差分の行数 | 実行順 | 先に要る単位 | マージの順 | 実際の行数 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| PR の head の反映を待つ | Task 1・2・3 | 4754:1・4754:2・4754:3・4754:4・4754:5 | 540 | 1 | 無し | 2 |  |

## 並列と直列

| 実行順 | この実行順の単位 | 並列に流れる単位（依存が無く、触るファイルが重ならない） | 直列に残す依存と理由 |
| --- | --- | --- | --- |
| 1 | PR の head の反映を待つ | PR の head の反映を待つ: 退行テストと判定の部品（#5108）、ラウンドテストの設定を 1 回の Git で読む（#5108）、変更要求の回数を渡す（#5108）、引き継いだ補助のファイルを外す（#5121） | PR の head の反映を待つ → main のマージだけの差分を判定から外す（#4721）: どちらも `plugins/ndf/src/ndf/domains/crossreview/threads.py` を変える。#4721 は PR の状態を読む照会の項目を足すだけなので、この単位を先に入れる |

## リファクタリングの時機

| 時機 | 対象 | 理由 |
| --- | --- | --- |
| 実装の前（プレリファクタリング） | しない | 触る実装のファイルは `drive.py`（988 行）・`carry.py`（191 行）・`reviewed_pr.py`（180 行）。3 つのタスクのうち `drive.py` を触るのは 2 つで、そのうち T2 は呼び出しを置き換えるだけである。`drive.py` を読むテストは 20 本、`reviewed_pr.py` は 6 本ある。読み込みの分割（T2）を振る舞いを変えないタスクとして先に置くので、別の準備は要らない |
| 実装の中 | 各タスクで行う | `tdd-cycle` のリファクタリングのステップ |
| スプリントの終わり（cross-refactoring） | `drive.py` の `_drive_rounds` の起動の始めと、前回の結果を返す判定 | 同じ関数を #5108 の単位「上限で止まった結果を返す」も変える。2 つの単位を合わせた後の、起動の始めの判定の並びを見る |

## リスクと対処

| リスク | 対処 |
| --- | --- |
| #5108 の単位「上限で止まった結果を返す」が同じ `drive._drive_rounds` を変える | この単位を先にマージし、#5108 の単位はこの単位の後に流す（単位のファイルの `after`）。#5108 の詳細設計書は、この単位の後の `_drive_rounds` の形を前提にしている |

## 完了の定義

- [ ] 受け入れ条件（#4754:1〜5）をすべて満たし、条件ごとに確かめ方と結果が対応している
- [ ] T1 の 1〜3 の行が直す前に落ちたことと、直した後に通ったことを、コマンドと出力の末尾で実装の PR に残す
- [ ] テストに実時間の待ちを置かない（待ちの関数を差し替えて回数を数える）
- [ ] `uv run pytest tests/domains/crossreview -q` が通る
