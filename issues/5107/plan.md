# リリースのコマンド: GitHub が認証を断ったとき、GitHub の誤りとして止まり、確かめる token が分かるようにする実装計画（#5107）

受け入れ条件のハッシュ値: #5107=33018e4bff25

## 関連リンク

- 要求仕様: [issue-5107-requirements.md](requirements.md) 。課題は https://github.com/devbasex/ai-plugins/issues/5107 である。受け入れ条件は `5107:<番号>` で指す。番号は要求仕様書の受け入れ条件の番号である
- 設計書: [issue-5107-design.md](design.md) 。詳細設計書: [issue-5107-design-detail.md](design-detail.md)
- モード: `standard`（`release-steps approval-check` の結果という公開インタフェースに触れ、スプリントの課題が 4 件あるため）

## 修正対象

詳細設計書の「モジュールマップ」と「包み直す所」の表から引き写す。

| ファイル | 変える中身 |
| --- | --- |
| `plugins/ndf/src/ndf/adapters/github_limits.py` | 誤りが、応答を含まない文と操作の名前を持つ。`GitHubError.local` を新設する |
| `plugins/ndf/src/ndf/adapters/github_report.py`（新設） | `rest_operation`・`graphql_operation`・`github_reason`・`token_hint` で、結果に載せる理由の文と token の案内を作る。`github_limits` だけを使う |
| `plugins/ndf/src/ndf/adapters/github.py` | `_translating`・`graphql`・マージの結果を作る所で、操作の名前を誤りに持たせる。`github_reason`・`token_hint`・`TOKEN_ENV` を同じ名前で取り込む |
| `plugins/ndf/src/ndf/adapters/github_queue.py` | `leave_unverified`・`update_ref` の失敗の文を、応答の本文なしで作る |
| `plugins/ndf/src/ndf/adapters/github_actions.py`・`github_rules.py`・`merge_queue.py`、`plugins/ndf/src/ndf/core/release_config.py` | NDF が作る誤りを `GitHubError.local` で作る |
| `plugins/ndf/src/ndf/domains/release/github_stops.py`（新設） | `summary_of`・`stopped_of` で、GitHub の誤りの止まりの種類と理由の文を決める |
| `plugins/ndf/src/ndf/domains/release/cli.py` | `_stopped_of` が `GitHubError` の止まりを `github_stops` に任せる |
| `plugins/ndf/src/ndf/domains/release/` の `land.py`・`land_outcome.py`・`record.py`・`record_unversioned.py`・`assemble.py`・`notes.py`・`tagging.py`・`trail.py`・`dispatch.py`・`assembled_pulls.py` | `GitHubError` を包み直す所と書き手の案内を、`github_reason`・`token_hint`（`tagging.py` は `github_stops.summary_of`）の共通の文にする。場所ごとの中身は詳細設計書の「包み直す所」の表のとおり |
| `.github/workflows/release-cd.yml`・`.github/workflows/ndf-release-reusable.yml` | token の出所を `NDF_TOKEN_SOURCE` で宣言する |
| `plugins/ndf/tests/domains/release/test_release_steps_cli.py`・`test_release_approval.py` | 止まりの種類と文を確かめる |

表に無いファイルを 1 つ足す: `plugins/ndf/tests/adapters/test_github_report.py`（新設）。新設の `github_report.py` の単体テストを、既存の `tests/adapters/test_github*.py` と同じ置き方で持つためである。

見込みの行数は追加と削除の和である。工程が書く `issues/issue-*` は数えない（`git diff --shortstat <ベース>...HEAD -- . ':(exclude)issues/issue-*'`）。

## タスク分解

分け方と順番の理由: 種類は不具合なので、最初に `approval-check` が 401 を `unknown` で返す再現のテストを置く。依存の向きは「文を作る部品（`github_report`）→ 止まりを決める所（`github_stops`・`cli.py`）→ 包み直す所」なので、その順に積む。ワークフローの宣言は止まりの文が読む値なので、止まりを直した後に置く。包み直す所は 10 ファイルに散るが、どれも同じ部品を呼ぶだけで、止まりの種類を変えないため最後にまとめる。

### Task 1: `approval-check` が 401 を不明の止まりで返す不具合の再現テスト

- **対象ファイル:** `plugins/ndf/tests/domains/release/test_release_steps_cli.py`
- **変更内容:** PR を読む GitHub の偽物が 401 を返すと、`release-steps approval-check` の `cause.kind` が `github` になることを縛るテストを足す
- **満たす受け入れ条件:** 5107:1
- **進め方:** 失敗するテストを書き、直す前のコードで落ちることを確かめてコミットする

### Task 2: GitHub の誤りから、応答の本文を含まない理由の文と token の案内を作る

- **対象ファイル:**
  - `plugins/ndf/src/ndf/adapters/github_limits.py`・`github_report.py`・`github.py`・`github_queue.py`
  - `plugins/ndf/src/ndf/adapters/github_actions.py`・`github_rules.py`・`merge_queue.py`
  - `plugins/ndf/src/ndf/core/release_config.py`
  - `plugins/ndf/tests/adapters/test_github_report.py`
- **変更内容:** 修正対象の表の adapters の行と `release_config.py` の行のとおり（設計書の決定 2・3）
- **満たす受け入れ条件:** 5107:3
- **進め方:** 失敗するテスト（設計書のテスト設計の 3、3 の宣言の取り違え、3 の権限の不足でない誤り、決定 3 の GraphQL と区別できる印の行）→ 通す最小の実装 → 整理

### Task 3: `release-steps` の止まりの種類を GitHub の誤りの中身で決める

- **対象ファイル:**
  - `plugins/ndf/src/ndf/domains/release/github_stops.py`・`plugins/ndf/src/ndf/domains/release/cli.py`
  - `plugins/ndf/tests/domains/release/test_release_steps_cli.py`
- **変更内容:** `github_stops` を新設し、`_stopped_of` が `GitHubError` の止まりを任せる。範囲は `release-steps` のすべてのサブコマンドである（設計書の決定 1）
- **満たす受け入れ条件:** 5107:1・5107:2・5107:4・5107:5・5107:6
- **進め方:** 失敗するテスト（設計書のテスト設計の 1・2・4・5・6 と決定 1 の範囲の行）→ 通す最小の実装（Task 1 のテストも通る）→ 整理

### Task 4: ワークフローで token の出所を宣言する

- **対象ファイル:** `.github/workflows/release-cd.yml`・`.github/workflows/ndf-release-reusable.yml`
- **変更内容:** `GH_TOKEN` と同じ `env` に、`${{ }}` で囲まない文字列で `NDF_TOKEN_SOURCE` を書く。どのステップに何を書くかは設計書の決定 2 のとおり
- **満たす受け入れ条件:** 5107:2
- **進め方:** ワークフローの定義なのでテスト駆動にしない。案内の文がこの宣言を読むことは Task 3 のテスト（`NDF_TOKEN_SOURCE` を入れて打つ場合）で確かめる

### Task 5: GitHub の誤りを包み直す所と書き手の案内を共通の文にする

- **対象ファイル:**
  - `plugins/ndf/src/ndf/domains/release/` の `land.py`・`land_outcome.py`・`record.py`・`record_unversioned.py`
  - 同じディレクトリの `assemble.py`・`notes.py`・`tagging.py`・`trail.py`・`dispatch.py`・`assembled_pulls.py`
  - `plugins/ndf/tests/domains/release/test_release_approval.py`・`test_release_steps_cli.py`
- **変更内容:** 詳細設計書の「包み直す所」の表のとおり。失敗の扱い（送出する型・止まりの種類・後始末）は変えず、文だけを変える
- **満たす受け入れ条件:** 5107:3
- **進め方:** 失敗するテスト（設計書のテスト設計の決定 3 のマージの後処理と記録、包み直す経路、決定 2 の記録のステップと既存の案内の行）→ 通す最小の実装 → 整理

## レビューの単位

（`ndf plan units render` が単位のファイルから表を作る。手で書かない）

分け方の理由: 課題全体の見込みは 950 行で上限に近く、1 つの単位では読み切りにくい。依存の向きで、止まりの種類と文の部品を作る単位（受け入れ条件 1〜6 の中心）と、その部品を使う側へ切り替える包み直す所の単位に分ける。どちらの単位も単独でテストが通る。包み直す所の単位は #5125 の単位と同じ `test_release_approval.py` を触るので、#5125 の後に置く。

| 単位 | 含むタスク | 満たす受け入れ条件 | 見込みの差分の行数 | 実行順 | 先に要る単位 | マージの順 | 実際の行数 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| GitHub の誤りの止まりと理由の文 | Task 1・2・3・4 | 5107:1・5107:2・5107:3・5107:4・5107:5・5107:6 | 620 | 1 | 無し | 4 |  |
| 包み直す所の文 | Task 5 | 5107:3 | 330 | 2 | GitHub の誤りの止まりと理由の文（包み直す所が github_reason・token_hint を、tagging.py が github_stops.summary_of を使う）、承認資料の 3 行を読めない理由（#5125。同じ test_release_approval.py を触る） | 9 |  |

## 並列と直列

（同じく `render` が作る）

| 実行順 | この実行順の単位 | 並列に流れる単位（依存が無く、触るファイルが重ならない） | 直列に残す依存と理由 |
| --- | --- | --- | --- |
| 1 | GitHub の誤りの止まりと理由の文 | GitHub の誤りの止まりと理由の文: 差し込みの処理を fill.py へ移す（#4804）、既定値の中の差し込みを埋める（#4804）、記録の書き込みを分ける（#5066）、担当の起動の Tool の組と実行中の印（#5066）、確認の worktree の所有と回収（#5066）、追いつかせる条件（#5066）、読み手役を立てた時点のハッシュ（#5066）、担当の作業ディレクトリで確かめて送る（#5066）、手順書と確定仕様（#5066）、承認資料の 3 行を読めない理由（#5125） | 無し |
| 2 | 包み直す所の文 | 包み直す所の文: 差し込みの処理を fill.py へ移す（#4804）、既定値の中の差し込みを埋める（#4804）、記録の書き込みを分ける（#5066）、担当の起動の Tool の組と実行中の印（#5066）、確認の worktree の所有と回収（#5066）、追いつかせる条件（#5066）、読み手役を立てた時点のハッシュ（#5066）、担当の作業ディレクトリで確かめて送る（#5066）、手順書と確定仕様（#5066） | GitHub の誤りの止まりと理由の文 → 包み直す所の文: 包み直す所が github_reason・token_hint を、tagging.py が github_stops.summary_of を使う<br>承認資料の 3 行を読めない理由（#5125） → 包み直す所の文: 同じ test_release_approval.py を触る |

## リファクタリングの時機

| 時機 | 対象 | 理由 |
| --- | --- | --- |
| 実装の前（プレリファクタリング） | しない | `github.py`（989 行）と `release/cli.py`（988 行）は上限の 1,000 行に近いが、詳細設計で足す処理を新設のモジュール（`github_report.py`・`github_stops.py`）に置くと決めてあり、既存の行を移さずに積める。5 タスクのうち同じコードのファイルを触るタスクは無い（`test_release_steps_cli.py` を Task 1・3・5 の 3 つ、60% が触る）。覆うテストは `test_release_steps_cli.py`（10 件）・`test_release_approval.py`（56 件）と `tests/adapters/test_github*.py` にある |
| 実装の中 | 各タスクで行う | `tdd-cycle` のリファクタリングのステップ |
| スプリントの終わり（cross-refactoring） | `release` の各モジュールで `GitHubError` を受けて文へ変える `except` 節 | 包み直す所の単位が 10 ファイルの同じ形の処理を `github_reason` に替える。共通の部品へまとめられる形が残っていないかを見る候補にする |

## リスクと対処

| リスク | 対処 |
| --- | --- |
| `github.py` と `github_queue.py` は `ndf ci merge` も使うので、そのコマンドの失敗の文からも応答の本文が無くなる（詳細設計書の「包み直す所」） | Task 2 で `ndf ci merge` の既存のテストも通ることを確かめる。失敗の文を期待値にしたテストが落ちれば、期待値を本文なしの文に直す |

## 完了の定義

- [ ] 受け入れ条件 5107:1〜6 をすべて満たし、条件ごとに確かめ方と結果が対応している
- [ ] `standard` の確かめの段階（範囲のテスト・lint・単位の PR の `cross-review` の収束）を通す
