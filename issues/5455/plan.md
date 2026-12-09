# tdd-cycle: 利用先が CI のテストを DB・キャッシュ付きで立て、実測の秒数で分けられるようにする実装計画（#5455）

受け入れ条件のハッシュ値: #5455=5645552a7adf

## 関連リンク

- 要求仕様: [requirements.md](./requirements.md)（受け入れ条件 1〜22）
- 設計書: [design.md](./design.md)、詳細設計書: [design-detail.md](./design-detail.md)
- モード: `standard`（新規作成で、配る Skill に参照文書・テンプレート・スクリプトを足し、公開の規則 `external-dependencies.md` の条件を直すため）

## 修正対象

詳細設計書の「モジュールマップ」から引き写す。関数ごとの仕様は詳細設計書の「関数の仕様」「ジョブの仕様」にある。

| ファイル | 変える中身 |
| --- | --- |
| `plugins/ndf/skills/tdd-cycle/assets/ci/shard.py` | 新設。サブコマンド `assign`・`seconds`・`check` と、読む関数・計算する関数（`read_collected`・`read_seconds`・`assign_files`・`read_junit`・`case_file`・`file_of_classname`・`seconds_by_file`・`count_by_file`）、`InputError`・`main`・`build_parser` |
| `plugins/ndf/skills/tdd-cycle/assets/workflows/ndf-ci-test-services.yml` | 新設。サービスコンテナの形のテンプレート（ジョブ `plan`・`test`・`ci-test`） |
| `plugins/ndf/skills/tdd-cycle/assets/workflows/ndf-ci-test-compose.yml` | 新設。`docker compose` の形のテンプレート（同じ 3 ジョブ） |
| `plugins/ndf/skills/tdd-cycle/references/ci-testing.md` | 新設。エントリポイント（形の選び方・接続先の確かめとの対応・必須のチェックと設定・時間の目標と見直し） |
| `plugins/ndf/skills/tdd-cycle/references/ci-sharding.md` | 新設。シャード分けの型（実測秒の表・割り当ての規則・件数の突き合わせ・取りこぼしの例） |
| `plugins/ndf/skills/tdd-cycle/references/ci-migrated-db.md` | 新設。移行済みイメージの作り方・タグの決め方・イメージが無いときの振る舞い・落とし穴 |
| `plugins/ndf/skills/tdd-cycle/references/external-dependencies.md` | 「CI のサービス」の行と条件 (b) を、ワークフローが起動する compose のサービスへ広げる（4 か所） |
| `plugins/ndf/skills/tdd-cycle/SKILL.md` | CI のテストを作る・直すときに `ci-testing.md` を読む条件、関連の一覧の 3 本のリンク、`description` のキーワード「CI のテスト」 |
| `plugins/ndf/tests/skills/test_ci_shard.py` | 新設。`shard.py` の入力と出力の対 |
| `plugins/ndf/tests/skills/test_ci_test_workflows.py` | 新設。テンプレートの構造を YAML として読んで確かめる |

モジュールマップに無いファイルとして、Task 4 が実機の確認の間だけ確認用のワークフローとサンプルのテストを置き、単位の PR のマージの前に消す（設計書の決定 13）。最終の差分には残らない。

## タスク分解

分け方と順番の理由:

- 新規作成なので、最初のタスクで「割り当てて、走らせた件数を突き合わせる」場面を `shard.py` の上で通しで動かす。取りこぼしを止める仕組み（受け入れ条件 6〜10）が変更の中心である。テンプレートも文書も、この 2 つのサブコマンドの入出力を前提に書く
- 続けて実測秒の表を作る `seconds` を足す。テンプレートは `assign` と `check` だけを呼ぶので、`seconds` を待たずに `assign`・`check` の後に作れる
- 文書は、載せるコマンドと出力を実行して得る決まり（AGENTS.md の DO）がある。そのため、実行できる部品とテンプレートがそろってから書く
- 移行済みイメージの文書は `shard.py` とテンプレートに依らないので、ほかと並べて書ける
- エントリポイントの文書は 2 本の主題別の文書とテンプレートを指すので、最後に書く

### Task 1: 割り当てて件数を突き合わせる場面を通しで動かす

- **対象ファイル:** `plugins/ndf/skills/tdd-cycle/assets/ci/shard.py`、`plugins/ndf/tests/skills/test_ci_shard.py`
- **変更内容:**
  - `InputError`・`main`・`build_parser`・`read_collected`・`read_seconds`・`assign_files`・`read_junit`・`case_file`・`file_of_classname`・`count_by_file`・`cmd_assign`・`cmd_check` を作る。サブコマンドは `assign` と `check`
  - 最初のテストは、収集した一覧を 3 つのシャードへ割り当て、各シャードの持ち分だけを走らせた JUnit XML で `check` が `diff=0` を返す場面にする
  - JUnit XML のサンプルは、小さなテストを実際に pytest で走らせた出力から取る。そのとき skip・xfail・パラメータ違いが 1 件ずつ `testcase` になり、収集の件数と一致するかを確かめる（設計書の「未確認のまま残ること」）。ずれるものがあれば Task 5 の数え方の注記へ渡す
- **満たす受け入れ条件:** 6・7・8・9・10
- **進め方:** 失敗するテスト（通しの場面）→ 通す最小の実装 → 詳細設計書の「単体テストの観点」の行を 1 つずつ足す → 整理

### Task 2: JUnit XML から実測秒の表を作る

- **対象ファイル:** `plugins/ndf/skills/tdd-cycle/assets/ci/shard.py`、`plugins/ndf/tests/skills/test_ci_shard.py`
- **変更内容:** `seconds_by_file`・`cmd_seconds` を足し、サブコマンド `seconds` を `build_parser` に足す。読めない XML が 1 つでもある・`testcase` が 0 件のときは表を書き換えずに 1、`--out` へ書けないときは 2。一時ファイルへ書いてから `os.replace` で置き換える
- **満たす受け入れ条件:** 5
- **進め方:** 失敗するテスト → 通す最小の実装 → 整理

### Task 3: 2 つの形のワークフローのテンプレートを作る

- **対象ファイル:** `plugins/ndf/skills/tdd-cycle/assets/workflows/ndf-ci-test-services.yml`、`plugins/ndf/skills/tdd-cycle/assets/workflows/ndf-ci-test-compose.yml`、`plugins/ndf/tests/skills/test_ci_test_workflows.py`
- **変更内容:** 詳細設計書の「ジョブの仕様」どおりに `plan`・`test`・`ci-test` の 3 ジョブを 2 本に書く。シャードの数は `env.SHARD_TOTAL` の 1 か所、`ci-test` は `if: always()` で `success` 以外を失敗にする。`docker compose up -d --wait` の挙動は、書く前に手元の `docker compose` で打って確かめる（設計書の「未確認のまま残ること」）。最後に `git diff main -- plugins/ndf/skills/release/assets/workflows/` が空であることを確かめる
- **満たす受け入れ条件:** 1・2・11・12・13・22
- **進め方:** 構造のテスト（詳細設計書の「単体テストの観点（テンプレート）」）を先に書いて落とす → テンプレートを書いて通す → 整理

### Task 4: テンプレートを実際の GitHub Actions で走らせて確かめる

- **対象ファイル:** 確認の間だけ置くファイル（`.github/workflows/verify-ci-test-services.yml`・`.github/workflows/verify-ci-test-compose.yml`・`.github/ci-test-shard.py`・サンプルのテストと compose の定義。サンプルの置き場は実装で決める）
- **変更内容:** 2 つのテンプレートと `shard.py` をコピーし、収集と実行の対象をサンプルのテストだけに絞って、単位の PR の CI として走らせる。次の 3 つを実行の URL つきで単位の PR に載せる。確認が済んだら、置いたファイルを単位の PR のマージの前にすべて消す（設計書の決定 13）
  - (a) テストのファイルを 1 つ足しても緑で、件数の突き合わせが通る
  - (b) 持ち分を取りこぼさせると、突き合わせで落ちる
  - (c) `SHARD_TOTAL` を変えても、必須のチェックの名前が `ci-test` のまま
- **満たす受け入れ条件:** 1・2・9・12
- **進め方:** テスト駆動にしない。実機での確認そのものが目的で、結果は実行の URL で残すため

### Task 5: シャード分けの型の文書を書く

- **対象ファイル:** `plugins/ndf/skills/tdd-cycle/references/ci-sharding.md`
- **変更内容:** 詳細設計書の「参照文書 3 本と SKILL.md」の節の並びで書く。`assign`・`seconds`・`check` の実行例と出力、受け入れ条件 9 の (a)(b) の例は、Task 1・2 の `shard.py` を実際に打って得た出力を載せる。件数の数え方の注記に Task 1 で確かめた結果を書く。変更の種類で CI を省く利用先がスキップを許す足し方を 1 例載せる（決定 5）
- **満たす受け入れ条件:** 5・8・9・10・13
- **進め方:** 文書なのでテスト駆動にしない（`.md` の文言テストは書かない）。載せるコマンドは書く前に実行する

### Task 6: 移行済みイメージの文書を書く

- **対象ファイル:** `plugins/ndf/skills/tdd-cycle/references/ci-migrated-db.md`
- **変更内容:** 決定 10 の次の項目を書く。作らない形・作り込みの流れ・タグの決め方（手順の版・DB の版・移行ファイルの内容）・イメージが無いときとフォークからの PR の扱い・事前に作る例のワークフロー `ndf-ci-test-warm-db.yml`（文書の中の例）・落とし穴。PostgreSQL で作り込むコマンドは、書く前に手元で実行して確かめる（設計書の「未確認のまま残ること」）。作り物の値だけを使い、`python3 scripts/check-repo-secrets.py` を通す
- **満たす受け入れ条件:** 15・16・17
- **進め方:** 文書なのでテスト駆動にしない。載せるコマンドは書く前に実行する

### Task 7: エントリポイントの文書と、Skill の本文・接続先の条件を直す

- **対象ファイル:** `plugins/ndf/skills/tdd-cycle/references/ci-testing.md`、`plugins/ndf/skills/tdd-cycle/SKILL.md`、`plugins/ndf/skills/tdd-cycle/references/external-dependencies.md`
- **変更内容:**
  - `ci-testing.md` に次を書く。形の選び方の軸の表（決定 8）。形ごとに `external-dependencies.md` のどの行に当たるか。`ci.required_checks`・`test.ci.only`・`test.ci.check`・`test.ci.junit_artifacts` の関係の表と設定の JSON の例（決定 12）。目標のファイル `.github/ci-test-target.json` と測るコマンド・見直しの 6 つの手順（決定 11）
  - `external-dependencies.md` は詳細設計書の 4 か所を直す（決定 9）。`docs/specifications/` に同じ条件のコピーがあれば、同じ言い方にそろえる
  - `SKILL.md` に読む条件・リンク・キーワードを足し、`python3 scripts/check-skill-frontmatter.py` を通す
- **満たす受け入れ条件:** 3・4・11・14・18・19・20・21
- **進め方:** 文書なのでテスト駆動にしない。測るコマンドは書く前に実行する

## レビューの単位

| 単位 | 含むタスク | 満たす受け入れ条件 | 見込みの差分の行数 | 実行順 | 先に要る単位 | マージの順 | 実際の行数 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 割り当てと突き合わせ | Task 1 | 5455:6・5455:7・5455:8・5455:9・5455:10 | 420 | 1 | 無し | 1 |  |
| 実測秒の表 | Task 2 | 5455:5 | 260 | 2 | 割り当てと突き合わせ（同じ shard.py に、先の単位が作る read_junit・case_file と引数の定義を使って seconds を足す） | 3 |  |
| テンプレート | Task 3・4 | 5455:1・5455:2・5455:9・5455:11・5455:12・5455:13・5455:22 | 480 | 2 | 割り当てと突き合わせ（テンプレートが shard.py の assign と check を呼び、実機の確認でその出力を使う） | 4 |  |
| シャード分けの文書 | Task 5 | 5455:5・5455:8・5455:9・5455:10・5455:13 | 300 | 3 | 実測秒の表（文書に載せる seconds の出力を、実際に打って得る）、テンプレート（文書がテンプレートのジョブと成果物の名前を指し、スキップを許す足し方をテンプレートに重ねて示す） | 5 |  |
| 移行済みイメージの文書 | Task 6 | 5455:15・5455:16・5455:17 | 260 | 1 | 無し | 2 |  |
| エントリポイント | Task 7 | 5455:3・5455:4・5455:11・5455:14・5455:18・5455:19・5455:20・5455:21 | 320 | 4 | シャード分けの文書（エントリポイントが ci-sharding.md へリンクする）、移行済みイメージの文書（エントリポイントが ci-migrated-db.md へリンクし、見直しの手順 4 で移行済みイメージへ渡す） | 6 |  |

分け方の理由: 見込みの差分は全体で約 2,040 行で、上限の 1,000 行を超えるため、依存の向きで分けた。

- `shard.py` の割り当てと突き合わせ（Task 1）を最初の単位にし、同じファイルに足す実測秒の表（Task 2）をその後ろに置く
- テンプレート（Task 3）と、その実機の確認（Task 4）は、テンプレートが呼ぶ `assign`・`check` だけを待てばよい。そのため Task 2 と並べて流せる。Task 4 はテンプレートを書いた PR の CI で走らせるので、Task 3 と同じ単位にする
- 文書は主題ごとに 3 つの単位に分け、実行して得る出力に要る部品の後ろに置く。移行済みイメージの文書は部品に依らないので、最初から並べて流せる
- 行数は追加と削除の和である。Task 4 が置いて消すファイルは最終の差分に残らないので 0 と数える
- 「割り当てと突き合わせ」（420 行）と「テンプレート」（480 行）は目安の 400 行を少し超えるが、分けない
  - 前者は割り当てと突き合わせを通しで動かす最初の場面で、片方だけでは単独で確かめられない
  - 後者は 2 本のテンプレートの同じ部分をテストが比べる。1 本ずつに分けると、比べる相手が無い単位ができる

## 並列と直列

| 実行順 | この実行順の単位 | 並列に流れる単位（依存が無く、触るファイルが重ならない） | 直列に残す依存と理由 |
| --- | --- | --- | --- |
| 1 | 割り当てと突き合わせ、移行済みイメージの文書 | 割り当てと突き合わせ: 移行済みイメージの文書<br>移行済みイメージの文書: 割り当てと突き合わせ、実測秒の表、テンプレート、シャード分けの文書 | 無し |
| 2 | 実測秒の表、テンプレート | 実測秒の表: テンプレート、移行済みイメージの文書<br>テンプレート: 実測秒の表、移行済みイメージの文書 | 割り当てと突き合わせ → 実測秒の表: 同じ shard.py に、先の単位が作る read_junit・case_file と引数の定義を使って seconds を足す<br>割り当てと突き合わせ → テンプレート: テンプレートが shard.py の assign と check を呼び、実機の確認でその出力を使う |
| 3 | シャード分けの文書 | シャード分けの文書: 移行済みイメージの文書 | 実測秒の表 → シャード分けの文書: 文書に載せる seconds の出力を、実際に打って得る<br>テンプレート → シャード分けの文書: 文書がテンプレートのジョブと成果物の名前を指し、スキップを許す足し方をテンプレートに重ねて示す |
| 4 | エントリポイント | エントリポイント: 無し | シャード分けの文書 → エントリポイント: エントリポイントが ci-sharding.md へリンクする<br>移行済みイメージの文書 → エントリポイント: エントリポイントが ci-migrated-db.md へリンクし、見直しの手順 4 で移行済みイメージへ渡す |

## リファクタリングの時機

| 時機 | 対象 | 理由 |
| --- | --- | --- |
| 実装の前（準備のリファクタリング） | しない | 既存のファイルで触るのは `SKILL.md`（178 行）と `external-dependencies.md`（164 行）の 2 つで、どちらも Task 7 の 1 つだけが触る（7 タスクのうち 1 つ）。そのほかはすべて新設のファイルである。2 つとも文書で、覆うテストは 0 件（文言のテストは書かない決まり） |
| 実装の中 | 各タスクで行う | `tdd-cycle` のリファクタリングのステップ |
| スプリントの終わり（cross-refactoring） | `shard.py` の JUnit XML を読む関数（`read_junit`・`case_file`・`file_of_classname`）を、`check` と `seconds` が同じ形で使っているか | 2 つの単位（割り当てと突き合わせ・実測秒の表）が同じファイルに順に関数を足すため、後の単位で読みの処理が重なりうる。2 本のテンプレートの同じ部分と、`scripts/pytest_shard.py` との規則の重なりは、設計書（「構成要素」の下の段落・決定 2）で残すと決めたので候補にしない |

## リスクと対処

| リスク | 対処 |
| --- | --- |
| pytest が JUnit XML に書く `testcase` の数が、skip・xfail・パラメータ違いで収集の件数とずれる | Task 1 で小さなサンプルを実際に走らせて確かめ、ずれるものは Task 5 の数え方の注記に書く |
| 確認用のワークフローがこのリポジトリのテスト全体を収集して、PR の CI が大きく延びる | Task 4 の確認用のワークフローは、収集と実行の対象をサンプルのテストのディレクトリだけに絞る |
| 確認用のファイルを消し忘れ、このリポジトリの CI に余計なジョブが残る | Task 4 の完了の条件に「置いたファイルを消すコミットがある」を入れ、単位の PR のマージの前に `git diff <スプリントブランチ>... --name-only` に `verify-ci-test-` が無いことを確かめる |
| `docker compose up --wait` と PostgreSQL の作り込みのコマンドが、設計の時点で確かめていない挙動をする | Task 3・Task 6 で書く前に手元で打ち、確かめられなかったものは載せずに該当の節へ書く |

## 完了の定義

- [ ] 受け入れ条件 1〜22 をすべて満たし、条件ごとに確かめ方と結果が対応している
- [ ] `test_ci_shard.py`・`test_ci_test_workflows.py` が通り、NDF の既存のテストが CI で変更の前と同じく通る
- [ ] `python3 scripts/check-skill-frontmatter.py`・`python3 scripts/check-repo-secrets.py`・`ndf records glossary meanings` が通り、2 本のテンプレートが YAML として読める
- [ ] 2 つのテンプレートが実際の GitHub Actions で緑になり、(a)(b)(c) が実行の URL つきで PR に載っている。確認用のファイルが最終の差分に残っていない
- [ ] `git diff main -- plugins/ndf/skills/release/assets/workflows/` が空である
