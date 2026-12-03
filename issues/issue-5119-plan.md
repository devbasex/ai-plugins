# #5119: まとめたリリースで、main に入っていないスプリントの PR も 1 回の承認で出す

受け入れ条件のハッシュ値: #5119=af8656b2a6c2

## 関連リンク

- 要求仕様: [issue-5119-requirements.md](./issue-5119-requirements.md)（課題 https://github.com/devbasex/ai-plugins/issues/5119 ）。受け入れ条件は `5119:<番号>` で指し、番号は要求仕様書の受け入れ条件の番号と同じである
- 設計書: [issue-5119-design.md](./issue-5119-design.md)。詳細設計書は [issue-5119-design-detail.md](./issue-5119-design-detail.md)。関数の仕様・異常系・単体テストの観点は詳細設計書にある
- モード: `standard`（CD の workflow の入力と計画の記録の形を変え、公開インタフェースに触れるため）

## 修正対象

詳細設計書の「地図」から引き写す。関数ごとの変える中身は、詳細設計書の構成要素ごとの「関数の仕様」にある。

| ファイル | 変える中身 |
| --- | --- |
| `.github/workflows/release-cd.yml` | 入力 `prs`・`dispatch` を足し、実行の名前を承認の対象の PR と起動に結び付ける |
| `.github/workflows/ndf-release-reusable.yml` | `prs` を受けて `release-steps assemble --prs` へ渡す |
| `plugins/ndf/skills/release/assets/workflows/ndf-release.yml` | 入力 `prs` を再利用可能なワークフローへ渡す |
| `plugins/ndf/contracts/schemas/result.schema.json` | `release-steps assemble` の結果の `outputs` に `bumped`・`bundled`・`moved` を足す |
| `plugins/ndf/src/ndf/domains/release/cli.py` | `--prs` を受けて組み立てへ渡し、まとめの PR ではリリース記録を書かない |
| `plugins/ndf/src/ndf/domains/release/land.py` | 対象の設定のまとめの PR を、版数を変えないことを確かめてからマージし、`--approval` 付きの経路でもリリース記録を書かない |
| `plugins/ndf/src/ndf/domains/release/route_decide.py` | 設定がまとめたリリースの対象かと、PR をまとめの PR として扱うかを 1 か所で判定する |
| `plugins/ndf/src/ndf/domains/release/tagging.py` | 2 つのコミットの間で版数が変わった単位を返す関数（`versions_changed`）を切り出し、公開とまとめの PR の確かめで共有する |
| `plugins/ndf/contracts/limits/github.pull-heads-per-query.json` | 新設。まとめた PR の HEAD を読む GraphQL の照会 1 回に並べる PR の数の上限 |
| `plugins/ndf/src/ndf/domains/release/assemble.py` | まとめたスプリントの PR を本番ブランチの先頭へ入れてから計画し、版上げの PR かまとめの PR を作る |
| `plugins/ndf/src/ndf/domains/release/units.py` | 入れる単位ごとに件名を持てるようにする |
| `plugins/ndf/src/ndf/domains/release/names_decide.py` | まとめの PR のブランチ名を組み、読み分ける |
| `plugins/ndf/src/ndf/domains/release/included_decide.py` | GitHub のマージコミットの件名とまとめの PR の題を 1 か所に持つ |
| `plugins/ndf/src/ndf/domains/release/gather.py` | first-parent で版上げの PR とまとめの PR のマージに当たったら、中の PR を数える |
| `plugins/ndf/src/ndf/progress/plan/run_acts.py` | 承認の質問を出している間も承認の後の手を出す |
| `plugins/ndf/src/ndf/progress/plan/run_decide.py` | `_release_act` の説明の文を振る舞いに合わせる |
| `plugins/ndf/src/ndf/progress/plan/release_assemble.py` | まとめる PR と HEAD を集めて組み立てを起動し、HEAD の照合・マージの打ち直し・リクエストごとの結果を決める |
| `plugins/ndf/src/ndf/progress/plan/release_ports.py` | 起動の入力に `prs`・`dispatch` を載せ、PR・マージキュー・workflow の定義・コミットの祖先の関係を読む |
| `plugins/ndf/src/ndf/progress/gate/release.py` | リクエストに HEAD を保存し、`returned` を受けたら新しい HEAD で出し直す |
| `plugins/ndf/skills/release/references/release-workflow.md` | 写し済みのテンプレートに `prs` を足す移行の手順 |
| `plugins/ndf/skills/development-workflow/references/parallel.md` | 「まとめたリリース」に、スプリントの PR を入れて組むことと、まとめの PR |

テストは、設計書の「設計の結果」に載る 9 つのテストのファイルに足す。`plugins/ndf/tests/progress/gate/test_gate_release.py` は設計書の表に無いが、`gate/release.py` の既存のテスト（32 件）がここにあるので、Task 4 のテストはここへ足す。

見込みの行数は追加と削除の和で、工程が書く文書（`issues/issue-5119-*`）は数えない（`git diff --shortstat <ベース>...HEAD -- . ':(exclude)issues/issue-*'`）。

## タスク分解

変更の種類は不具合なので、Task 1 の最初に再現のテスト（今は落ちる）を置く。Task 1〜3 は CD の側（共有の部品と入力のコントラクト）、Task 4 はレーンの側、Task 5〜7 はそれらを使う耐久ワークフローの側で、依存の向きに並べた。

### Task 1: 再現のテストと、未マージのスプリントの PR を入れて版上げの PR を組む

- **対象ファイル:** `plugins/ndf/src/ndf/domains/release/assemble.py`・`plugins/ndf/src/ndf/domains/release/units.py`・`plugins/ndf/src/ndf/domains/release/cli.py`・`plugins/ndf/src/ndf/domains/release/included_decide.py`・`plugins/ndf/contracts/schemas/result.schema.json`・`plugins/ndf/tests/domains/release/test_release_assemble.py`
- **変更内容:** main に入っていないスプリントの PR を `--prs <番号>@<SHA>` で渡すと今は `not_applicable` で終わることを、再現のテストで示す。続けて `PullPin`・`HeadsMoved`・`_pull_pins`・`_require_contains` を新設し、PR を照会して I2・I5 を確かめ、GitHub のマージコミットの件名（`PULL_MERGE_SUBJECT`）で本番ブランチの先頭へ順に入れてから計画する。HEAD が違えば `outputs.moved` を載せて `stopped`、組んだ HEAD が渡した HEAD を含まなければ PR を作らない（I1）
- **満たす受け入れ条件:** 5119:1・5119:2・5119:6
- **進め方:** 失敗するテスト → 通す最小実装 → 整理

### Task 2: 上げる変化が無いまとめで、まとめの PR を作る

- **対象ファイル:** `plugins/ndf/src/ndf/domains/release/names_decide.py`・`plugins/ndf/src/ndf/domains/release/included_decide.py`・`plugins/ndf/src/ndf/domains/release/gather.py`・`plugins/ndf/src/ndf/domains/release/assemble.py`・`plugins/ndf/src/ndf/domains/release/cli.py`・`plugins/ndf/src/ndf/domains/release/land.py`・`plugins/ndf/src/ndf/domains/release/route_decide.py`・`plugins/ndf/src/ndf/domains/release/tagging.py`・`plugins/ndf/tests/domains/release/test_release_names.py`・`plugins/ndf/tests/domains/release/test_release_materials.py`・`plugins/ndf/tests/domains/release/test_release_assemble.py`・`plugins/ndf/tests/domains/release/test_release_approval.py`・`plugins/ndf/tests/domains/release/test_release_files.py`
- **変更内容:** `bundle_branch`・`bundle_numbers`・`NameFormats.is_assembled_branch`・`BUNDLE_TITLE`・`is_assembled_merge`・`branch_unit_name` を新設する。上げる単位が無くて `--prs` があれば、版上げのコミットを足さずに `release/bundle-<番号>-<番号>` のまとめの PR を作る（I4）。`_included` は計画が空なら単位ごとに組まず、範囲に含む PR を承認資料へ載せる。含む PR の数え方はまとめの PR のマージも読む。`materials --pr` はまとめの PR に上げる単位の無い資料を返す。まとめの PR として扱うかは、ブランチ名だけでなく設定（`route_decide.is_bundle_pull`）で決める。`cmd_merge` と `Lander._record_release` はまとめの PR でリリース記録を書かない。`Lander.land` はまとめの PR をブランチ名の検査で拒まず、版数を変えていないこと（`_bundle_drift`）を確かめる。組み立ての `_build` も、版数を変えるまとめの PR を作らない。どちらも公開と同じ `tagging.versions_changed` で、保存先の全単位を git で読む（`pubspec` を含む）。マージの側は、本番ブランチの先頭とまとめの PR の HEAD をメモリの上でマージしたツリー（`adapters/git.merged_tree`。`crossreview` から移す）を作り、そのツリーの設定と登録（`VersionStore.units_at`）で、本番ブランチの先頭と比べる。取得は宣言のリモートから行い、取得した SHA を `pull.head_sha` と `_gate` の先頭に照らす。確かめを実際に入るコミットへ結び付けるため、`direct` のまとめの PR は早送りで入れるか拒み、`merge-queue` ではキューの検査（`ci_queue.queue_check`）がグループのコミットとその第 1 親で確かめる。承認の検証（`_blocker` の `_refusal`）は変えない
- **満たす受け入れ条件:** 5119:3・5119:4
- **進め方:** 失敗するテスト → 通す最小実装 → 整理

### Task 3: CD の workflow に入力 `prs`・`dispatch` を足す

- **対象ファイル:** `.github/workflows/release-cd.yml`・`.github/workflows/ndf-release-reusable.yml`・`plugins/ndf/skills/release/assets/workflows/ndf-release.yml`・`plugins/ndf/tests/domains/release/test_release_cd.py`・`plugins/ndf/skills/release/references/release-workflow.md`
- **変更内容:** 3 つの workflow に `prs` を足して `release-steps assemble --prs` へ渡す。`release-cd.yml` には `dispatch` も足し、`step` が `merge` のとき実行の名前を `ndf merge pr=<番号> approval= dispatch=<ID>` にする。`release-workflow.md` に、`prs` の入力の無い写しをテンプレートで置き換える手順を足す
- **満たす受け入れ条件:** 5119:8
- **進め方:** 失敗するテスト（workflow の入力と実行の名前の形）→ workflow を直す → 整理

### Task 4: レーンのリクエストに HEAD を保存し、`returned` で出し直す

- **対象ファイル:** `plugins/ndf/src/ndf/progress/gate/release.py`・`plugins/ndf/tests/progress/gate/test_gate_release.py`
- **変更内容:** `_request_fields` が提示した対象の HEAD を `heads` に足す。`_live_request`・`_reissue` を新設し、`take_reply` が `returned` を受けたら承認ゲートへ回答を書かずに、今の提示の HEAD で新しいリクエストを開く。発行（`_record_and_send`）と回答の読み（`_organizer_reply`）は、どちらも `_live_request` で今の試行のリクエストを探し、閉じた `returned` を読み直さない。設計書の「未確認のまま残ること」の「`returned` での出し直し」は、このタスクの最初に今のゲートを読んで確かめる
- **満たす受け入れ条件:** 5119:5
- **進め方:** 失敗するテスト → 通す最小実装 → 整理

### Task 5: 耐久ワークフローが PR と HEAD を渡して組み立てを起動する

- **対象ファイル:** `plugins/ndf/src/ndf/progress/plan/release_assemble.py`・`plugins/ndf/src/ndf/progress/plan/release_ports.py`・`plugins/ndf/tests/progress/test_plan_release_assemble.py`・`plugins/ndf/tests/progress/test_plan_release_ports.py`・`plugins/ndf/skills/development-workflow/references/parallel.md`
- **変更内容:** `Bundle`・`bundle_of`・`_pulls_of`・`_return_requests`・`_restart` を新設する。起動の前に PR を 1 回照会し、HEAD が `heads` と違うリクエストへ `returned` を書いて外し、main に入った PR を `prs` から外して起動する（I2・受け入れ条件 9）。`prs` を付けるときは本番ブランチの workflow が入力 `prs` を持つかを `workflow_inputs` で確かめ、範囲の種類が `trunk` でないか、`merge.commit` が `squash`・`rebase` で未マージの PR があれば、`prs` を送らずに `release_stuck` を開く。組み立ての実行が PR を作らずに終われば照会し直す。`_append_generation`・`_reassemble` を新設し、`returned` と次の世代の開始の記録を 1 か所で書く（`_restart` は `_write_started` を呼ばない）。`open_bump` はまとめの PR のブランチも見つける。進行中のまとめたリリース（`heads` の無いリクエストと、`prs` のキーを持たない未起動の世代）は設計書の「進行中のまとめたリリース」の表のとおりに扱う。`parallel.md` の「まとめたリリース」を書き足す
- **満たす受け入れ条件:** 5119:1・5119:9
- **進め方:** 失敗するテスト → 通す最小実装 → 整理

### Task 6: 質問の間とマージの前の HEAD の照合と、リクエストごとの結果の記録

- **対象ファイル:** `plugins/ndf/src/ndf/progress/plan/release_assemble.py`・`plugins/ndf/src/ndf/progress/plan/release_ports.py`・`plugins/ndf/src/ndf/progress/plan/run_acts.py`・`plugins/ndf/src/ndf/progress/plan/run_decide.py`・`plugins/ndf/tests/progress/test_plan_release_settle.py`・`plugins/ndf/tests/progress/test_plan_release_ports.py`・`plugins/ndf/tests/progress/test_plan_run_release.py`
- **変更内容:** `SETTLE_PHASES` に `ready` を足し、質問の間の観測で、まとめた PR だけを GraphQL の 1 回の照会（`pull_heads`。上限は `contracts/limits/github.pull-heads-per-query.json`）で読んで HEAD を照らす。`_withdraw` を新設し、HEAD が動けば質問を取り下げ、承認の対象の PR を閉じて `returned` を書く（I6）。`verdict_of`・`_recorded_results` を新設して `_recorded_result` を置き換え、反映のコミットから辿れるかでリクエストごとに `released` か `returned` を決める（I7）。`prs` に無い PR は、マージのコミットが承認した HEAD から辿れるときだけ組み立ての前にマージ済みと扱う。まとめの PR では、PR が入ったことで記録し、代表の単位のバージョンを書いて `release` を書かない。`reaches`・`bundle_version` を新設する。設計書の「未確認のまま残ること」の「`release_pr` の無い文脈での後の工程」は、このタスクの最初に確かめる
- **満たす受け入れ条件:** 5119:5・5119:6・5119:7・5119:10
- **進め方:** 失敗するテスト → 通す最小実装 → 整理

### Task 7: 承認の後のマージの打ち直しと、人へ戻すときの止まりの中身

- **対象ファイル:** `plugins/ndf/src/ndf/progress/plan/release_assemble.py`・`plugins/ndf/src/ndf/progress/plan/release_ports.py`・`plugins/ndf/tests/progress/test_plan_release_settle.py`・`plugins/ndf/tests/progress/test_plan_release_ports.py`
- **変更内容:** `merge_run_matches`・`dispatch_state`・`landing` を新設する。マージの起動の前に `release_dispatched` へ `dispatch`・`attempt` を書き、入力 `dispatch` を持つ workflow にだけ渡す。起動の識別子は起動ごとに新しく作り（`new_dispatch`）、排他の中で起動の記録が観測のときと同じときだけ記録して起動する。起動の状態と PR の照会から `landed`・`not_landed`・`unknown` を決め（`strict` の squash で閉じて入った PR は `landed`）、反映とは別に後処理が済んだか（実行の `conclusion`）を判定する。`landed` で後処理が残ったときと `not_landed` は `Policy.attempts` まで打ち直し、上限は実行が終わってから判定する。`not_landed` の候補の観測でだけ除外のイベント（`dequeued_after`）を読む。上限・`approval_stale`・除外のときだけ `release_stuck` を開き、中身に `prs`・`landed`・`dequeued`・打ち直した回数・結び付けた実行の `run_url` だけを載せる。`in_queue`・`dequeued_after`・`now`・`new_dispatch` を新設し、`cd_runs` が `display_title`・`html_url` を返すようにする（実行は `display_title` で照らす）。設計書の「未確認のまま残ること」の「本番へ入った PR での `merge` の打ち直し」と「マージキューの除外のイベント」は、このタスクの最初に確かめる
- **満たす受け入れ条件:** 5119:8
- **進め方:** 失敗するテスト → 通す最小実装 → 整理

## レビューの単位

（`ndf plan units render` が単位のファイルから表を作る。手で書かない）

| 単位 | 含むタスク | 満たす受け入れ条件 | 見込みの差分の行数 | 実行順 | 先に要る単位 | マージの順 | 実際の行数 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 組み立てにスプリントの PR を入れる | Task 1 | 5119:1・5119:2・5119:6 | 450 | 1 | 無し | 1 |  |
| まとめの PR | Task 2 | 5119:3・5119:4 | 500 | 2 | 組み立てにスプリントの PR を入れる（同じ assemble.py・cli.py を触り、まとめの PR は T1 が入れたスプリントの PR の上に作る） | 3 |  |
| CD の workflow の入力 | Task 3 | 5119:8 | 130 | 2 | 組み立てにスプリントの PR を入れる（workflow が渡す release-steps assemble --prs を T1 が作る） | 4 |  |
| レーンのリクエストの HEAD | Task 4 | 5119:5 | 220 | 1 | 無し | 2 |  |
| 耐久ワークフローの起動 | Task 5 | 5119:1・5119:9 | 520 | 3 | まとめの PR（open_bump がまとめの PR のブランチを names_decide の関数で読む）、レーンのリクエストの HEAD（起動の前の照合がリクエストの heads を読む） | 5 |  |
| 承認の後の照合と記録 | Task 6 | 5119:5・5119:6・5119:7・5119:10 | 440 | 4 | 耐久ワークフローの起動（同じ release_assemble.py・release_ports.py を触り、世代の開始の記録の prs と Bundle を読む） | 6 |  |
| マージの打ち直し | Task 7 | 5119:8 | 480 | 5 | 承認の後の照合と記録（同じ next_settle・_settle_seen を触り、打ち直しの前に I6 の照合を使う）、CD の workflow の入力（実行の結び付けが release-cd.yml の入力 dispatch と実行の名前を使う） | 7 |  |

## 並列と直列

（同じく `render` が作る）

| 実行順 | この実行順の単位 | 並列に流れる単位（依存が無く、触るファイルが重ならない） | 直列に残す依存と理由 |
| --- | --- | --- | --- |
| 1 | 組み立てにスプリントの PR を入れる、レーンのリクエストの HEAD | 組み立てにスプリントの PR を入れる: レーンのリクエストの HEAD<br>レーンのリクエストの HEAD: 組み立てにスプリントの PR を入れる、まとめの PR、CD の workflow の入力 | 無し |
| 2 | まとめの PR、CD の workflow の入力 | まとめの PR: CD の workflow の入力、レーンのリクエストの HEAD<br>CD の workflow の入力: まとめの PR、レーンのリクエストの HEAD、耐久ワークフローの起動、承認の後の照合と記録 | 組み立てにスプリントの PR を入れる → まとめの PR: 同じ assemble.py・cli.py を触り、まとめの PR は T1 が入れたスプリントの PR の上に作る<br>組み立てにスプリントの PR を入れる → CD の workflow の入力: workflow が渡す release-steps assemble --prs を T1 が作る |
| 3 | 耐久ワークフローの起動 | 耐久ワークフローの起動: CD の workflow の入力 | まとめの PR → 耐久ワークフローの起動: open_bump がまとめの PR のブランチを names_decide の関数で読む<br>レーンのリクエストの HEAD → 耐久ワークフローの起動: 起動の前の照合がリクエストの heads を読む |
| 4 | 承認の後の照合と記録 | 承認の後の照合と記録: CD の workflow の入力 | 耐久ワークフローの起動 → 承認の後の照合と記録: 同じ release_assemble.py・release_ports.py を触り、世代の開始の記録の prs と Bundle を読む |
| 5 | マージの打ち直し | マージの打ち直し: 無し | 承認の後の照合と記録 → マージの打ち直し: 同じ next_settle・_settle_seen を触り、打ち直しの前に I6 の照合を使う<br>CD の workflow の入力 → マージの打ち直し: 実行の結び付けが release-cd.yml の入力 dispatch と実行の名前を使う |

## リファクタリングの時機

| 時機 | 対象 | 理由 |
| --- | --- | --- |
| 実装の前（プレリファクタリング） | しない | 最も集中する `release_assemble.py`（901 行）を触るのは 7 タスク中 3 つで、テストが 77 件ある（`test_plan_release_assemble.py` 55 件・`test_plan_release_settle.py` 22 件）。`assemble.py`（1000 行）と `cli.py`（986 行）は 7 タスク中 2 つで、テストが 47 件ある。触る関数は詳細設計書で名前まで決まっている |
| 実装の中 | 各タスクで行う | `tdd-cycle` のリファクタリングのステップ |
| スプリントの終わり（cross-refactoring） | `release_assemble.py` の組み立ての手と承認の後の手の分け方、`release_ports.py` の照会の重なり | 3 つの単位が `release_assemble.py` に関数を足し、1,300 行を超える見込みである。PR の照会（`pull`・`pull_heads`・`reaches`）が組み立てと承認の後の両方に増える |

## リスクと対処

| リスク | 対処 |
| --- | --- |
| 課題 https://github.com/devbasex/ai-plugins/issues/4157 （承認の後の組み直しで範囲が壊れた版上げの PR を閉じて組み直す）も `release_assemble.py` を触る | 先にマージされた方の上へ、後の単位を載せ直してから流す |
| 設計書の「未確認のまま残ること」の 4 項目が、実装で前提と違うと分かる | 各タスクの最初に確かめる。違えば設計書の書いた代わりの形へ切り替え、代わりが無ければ止めて設計へ戻す |
| 古いテンプレートの CD の workflow は `prs` を受けない | Task 5 の起動の前の確かめで、起動せずに `release_stuck` を開いて移行の手順を示す |

## 切り戻し手順

コードは単位ごとに revert で戻せる。ただし、進行中のまとめたリリースは、戻す前の版でしか処理できないものがある。そのため、戻す前に進行中の世代を片付ける。データの移行は無い。

戻した版で処理できないものは次の 2 つである。

| 戻した版で処理できないもの | 理由 |
| --- | --- |
| 開いたまとめの PR（`release/bundle-*`）と、それへの承認の質問・回答 | 戻した版の `open_bump` は `release/bundle-*` を見つけない。`Lander.land` もブランチ名の検査で拒む |
| 開始の記録が `prs` を持つ世代（未マージのスプリントの PR を入れた版上げの PR） | 戻した版の結果の記録は、リクエストごとの反映の判定（I7）を持たない。入っていない PR にも `released` を書きうる |

切り戻しは次の順に進める。

1. 計画の記録で、結果の無いリクエストを持つ世代を探す。開始の記録が `prs` のキーを持つ世代か、承認の対象がまとめの PR の世代があれば、2 へ進む。無ければ 4 へ進む
2. その世代が終わるのを待つ。承認されて結果の記録まで進むか、却下されて片付けが終わるまで待つ。待てないときは 3 へ進む
3. その世代の承認の対象の PR を閉じてブランチを消す（`gh pr close <番号> --delete-branch`）。その後、利用者に元のリリースを取り下げたことを知らせ、`release_ready` への回答を却下として記録してよいか確かめてから記録する。却下の後片付けが終わると、レーンへ `rejected` が届く。レーンは戻した版でリクエストを出し直す
4. revert を入れる

記録済みの承認を戻した版でそのまま使えるのは、次の 2 つがそろう世代だけである。

- 承認の対象が版上げの PR（`release/v*`）である
- 開始の記録の `prs` が空である（未マージのスプリントの PR を入れていない）

この世代は、これまでの版が組む版上げの PR と同じ中身なので、戻した版でもマージと記録を続けられる。計画の記録に足した値（`heads`・`dispatch`・`attempt`）は、戻した版が読まずに無視する。`heads` 付きのリクエストが残っても、戻した版は main に入った変化だけで組むので、これまでの振る舞い（未マージの PR を含むまとめは止まる）に戻るだけである。

## 完了の定義

- [ ] 受け入れ条件 5119:1〜5119:10 をすべて満たし、条件ごとに設計書の「テスト設計」の行のテストが対応して通る
- [ ] 範囲のテスト（`cd plugins/ndf && uv run --frozen --project . --all-extras pytest tests/progress/test_plan_release_assemble.py tests/progress/test_plan_release_settle.py tests/progress/test_plan_release_ports.py tests/progress/test_plan_run_release.py tests/progress/gate/test_gate_release.py tests/domains/release -q -n 4`）が通る
- [ ] 受け入れ条件 5119:6 と、間接マージでスプリントの PR がマージ済みになることを、リリースの後の確認で確かめる（要求仕様書の「リリース後の確認の計画」）
