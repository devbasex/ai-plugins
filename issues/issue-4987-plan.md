# 設計 PR のレビュー: 設計の検査の直しの後の再レビューが、直したバージョンを読んで「レビューした対象」を返す実装計画（#4987）

受け入れ条件のハッシュ値: #4987=c815216c5754

## 関連リンク

- 要求仕様: [issue-4987-requirements.md](./issue-4987-requirements.md)（課題 https://github.com/devbasex/ai-plugins/issues/4987 ）。受け入れ条件は `4987:<番号>` で指す。番号は要求仕様書の受け入れ条件の番号である
- 設計書: [issue-4987-design.md](./issue-4987-design.md)・詳細設計書: [issue-4987-design-detail.md](./issue-4987-design-detail.md)
- モード: `standard`（スプリントの課題が 5 件あり、工程「ドキュメントレビュー」のテンプレートと cross-review の結果を変えるため）

## 修正対象

詳細設計書の「モジュールマップ」と、構成要素ごとの関数の仕様から引き写す。

| ファイル | 変える中身 |
| --- | --- |
| `plugins/ndf/contracts/templates/design-pr-review.json` | 設計の検査の直しの後に、push の前の検査（`design-check-fixed`）→ push（`push-fixed`）→ 再レビュー（`review-fixed`）の順にする。`fix-push-fixed` を新設し、`fix-push` の次を `design-check-fixed` にする（設計書の決定 1） |
| `plugins/ndf/contracts/templates/parts/steps.json` | 共通のステップ `design-check` に `probe` を足し、head と比較元が同じなら検査を打たずに通す |
| `plugins/ndf/contracts/templates/params.json` | 差し込み `design_branch` を新設する |
| `plugins/ndf/contracts/worker/kinds.json` | 作業 `fix-push` の `optional_inputs` に `design_branch` を足し、説明（`summary`）に 2 つの git ref の取り込みの指示を足す |
| `plugins/ndf/skills/progress-tracking/SKILL.md`・`plugins/ndf/skills/progress-tracking/references/design-push-held-commits.md`（新設） | 作業 `fix-push` がスプリントブランチにだけあるコミットで失敗して止まった工程を、conductor が利用者に問うて続ける手順を参照文書に置き、SKILL.md の「conductor の操作」の表から指す（設計書の決定 3） |
| `plugins/ndf/src/ndf/progress/recover.py`・`plugins/ndf/src/ndf/progress/run_failed.py`・`plugins/ndf/contracts/schemas/io/progress.args.schema.json`・`plugins/ndf/contracts/schemas/io/progress.result.schema.json`・`plugins/ndf/contracts/schemas/result.schema.json`・`plugins/ndf/contracts/causes/held_commits.json`（新設） | `ndf progress recover` に、スプリントブランチにだけあるコミットでの停止（原因 `held_commits`）と選択肢 `include`・`keep_private`・`exclude`・`hold` を足す。停止の値を `outputs.held` で構造化したまま渡し、原因 `held_commits` を宣言する。回答・承認した値・操作の進みを記録し、退避用のコミットと 1 回の atomic push でスプリントブランチを戻す（設計書の「処理の流れ」の「止まった工程を続ける入口」と決定 3） |
| `plugins/ndf/src/ndf/progress/invoke.py` | #4912 が新設する `_fill_pr_branch` が、`pr_branch` が `branch` と違うときだけ `design_branch` にも値を入れる |
| `plugins/ndf/src/ndf/domains/records/design_check.py` | `checked_at` を新設し、検査した head と比較元を返す |
| `plugins/ndf/src/ndf/domains/records/cli.py` | `_design_check` が検査の結果に `outputs.checked` を載せる |
| `plugins/ndf/src/ndf/domains/crossreview/reviewed_pr.py` | `why_unreviewed` を新設し、`reviewed` が決まらない理由の文を返す（決定 2） |
| `plugins/ndf/src/ndf/domains/crossreview/drive.py` | `Outcome` に欄 `reviewed_reason` を足し、`_summary` が `--follow-base` の起動のときだけ埋める |
| `plugins/ndf/src/ndf/domains/crossreview/cli.py` | `main` が既定の outputs に `reviewed_reason` を置き、`cmd_run` が `_ALWAYS_OUTPUTS` に秘匿処理を通した値を置く |
| `plugins/ndf/src/ndf/progress/plan_runs.py` | `require_reviewed` が `approval_stale` の停止の詳細に `outputs.reviewed_reason` を写す |
| `plugins/ndf/tests/progress/test_sprint_templates.py`・`plugins/ndf/tests/domains/crossreview/test_crossreview_follow_base.py`・`plugins/ndf/tests/domains/records/test_design_check.py` | 設計書のテスト設計の各行のテスト。設計書の表の「`plugins/ndf/tests/domains/crossreview/` の `--follow-base` の結果のテスト」は `test_crossreview_follow_base.py` に置く。`test_design_check.py` は設計書の表に無いファイルで、足す理由は Task 3 にある |

見込みの行数は追加と削除の和である。工程が書く `issues/issue-*` は数えない（`git diff --shortstat <ベース>...HEAD -- . ':(exclude)issues/issue-*'`）。

## タスク分解

分け方と順番の理由: 種類は不具合なので、最初に、設計の検査の直しの後の再レビューが直したコミットを読まず `reviewed` を返さないことを再現するテストを置く。解き方は 2 つの決定に分かれ、互いに依存しない。決定 3 の `recover` の拡張（Task 4）は、Task 3 が作業 `fix-push` に足す失敗の原因 `held_commits` を読むので、Task 3 の後に置く。

| 決定 | 何に依存するか |
| --- | --- |
| 決定 2（返せなかった理由を停止の理由に載せる） | cross-review の結果と工程の結果を変えるだけで、テンプレートに依存しない |
| 決定 1（push の後に再レビューする順へ並べ替える） | #4912 の共通のステップ `push-design` と `_fill_pr_branch` の上に積む |

決定 2 を先に置くのは、並べ替えた後も再レビューが対象を返せない場合に、停止の理由で原因を読めるようにするためである。

### Task 1: 設計の検査の直しの後の再レビューがレビューした対象を返さない不具合の再現テスト

- **対象ファイル:** `plugins/ndf/tests/progress/test_sprint_templates.py`
- **変更内容:** 設計の検査が落ちて直した後、再レビューの結果の `outputs.reviewed.head` が直したコミットを指すことを縛るテストを書く（設計書のテスト設計の 1）
- **満たす受け入れ条件:** 4987:1
- **進め方:** 失敗するテストを書き、直す前のコードで落ちることを確かめてコミットする

### Task 2: 再レビューが返せなかった理由を、cross-review の結果と工程の停止の理由に載せる

- **対象ファイル:** `plugins/ndf/src/ndf/domains/crossreview/reviewed_pr.py`・`plugins/ndf/src/ndf/domains/crossreview/drive.py`・`plugins/ndf/src/ndf/domains/crossreview/cli.py`・`plugins/ndf/src/ndf/progress/plan_runs.py`・`plugins/ndf/tests/domains/crossreview/test_crossreview_follow_base.py`・`plugins/ndf/tests/progress/test_sprint_templates.py`
- **変更内容:** 詳細設計の「再レビューが返せなかった理由（`reviewed_reason`）」のとおりにする。`reviewed` が `null` になる 4 つの箇所のどれでも理由が欠けないようにし、理由の文は固定の文に PR の番号と SHA だけを差し込み、`run_log.redact` を通す。工程は前のステップの値で承認の対象を補わない
- **満たす受け入れ条件:** 4987:3
- **進め方:** 失敗するテスト（設計書のテスト設計の 3 と「決定 2 の秘匿処理」。最初の `review` の理由や後のステップの警告を載せない、秘密の形の値と認証情報の付いた URL が生で載らない）→ 通す最小の実装 → 整理

### Task 3: 設計の検査の直しの後、push してから再レビューする順に並べ替える

- **対象ファイル:** `plugins/ndf/contracts/templates/design-pr-review.json`・`plugins/ndf/contracts/templates/parts/steps.json`・`plugins/ndf/contracts/templates/params.json`・`plugins/ndf/contracts/worker/kinds.json`・`plugins/ndf/skills/progress-tracking/SKILL.md`・`plugins/ndf/skills/progress-tracking/references/design-push-held-commits.md`・`plugins/ndf/src/ndf/progress/invoke.py`・`plugins/ndf/src/ndf/domains/records/design_check.py`・`plugins/ndf/src/ndf/domains/records/cli.py`・`plugins/ndf/tests/progress/test_sprint_templates.py`・`plugins/ndf/tests/domains/records/test_design_check.py`
- **変更内容:** 詳細設計の「テンプレート `design-pr-review` のステップの並び」「設計の検査の使い回し（`design-check` の `probe`）」「作業 `fix-push` への設計 PR のブランチの受け渡し」のとおりにする。作業 `fix-push` の説明には、取り込まずに終えるとき、原因を `held_commits` にし、設計書の「停止の結果に載せる値」のうち worker が載せる値を `outputs.held` に載せる指示を足す（宣言とスキーマは Task 4）。`checked_at` の単体テストは、設計の検査の既存のテストのファイル `test_design_check.py` に足す（検査の対象を集める処理のテストが同じファイルにあるため）
- **満たす受け入れ条件:** 4987:1・4987:2・4987:4
- **進め方:** 失敗するテスト（設計書のテスト設計の 1・2・4、「2 つの git ref への push の拒否」「設計の検査の使い回し」「処理の流れの 9」「決定 1 の代償」）→ 通す最小の実装（Task 1 のテストも通る）→ 整理。受け入れ条件 4 は、既存の `design_pr_review` の 8 件のテストを変えずに通すことでも確かめる

### Task 4: スプリントブランチにだけあるコミットで止まった工程を、利用者の回答で続ける

- **対象ファイル:** `plugins/ndf/src/ndf/progress/recover.py`・`plugins/ndf/src/ndf/progress/run_failed.py`・`plugins/ndf/contracts/schemas/io/progress.args.schema.json`・`plugins/ndf/contracts/schemas/io/progress.result.schema.json`・`plugins/ndf/contracts/schemas/result.schema.json`・`plugins/ndf/contracts/causes/held_commits.json`・`plugins/ndf/skills/progress-tracking/references/design-push-held-commits.md`・`plugins/ndf/tests/progress/test_recover.py`
- **変更内容:** 設計書の「処理の流れ」の「止まった工程を続ける入口」から「スプリントブランチを戻す操作」までのとおりにする。原因 `held_commits` を宣言し、共通の結果のスキーマに `outputs.held` を足す。worker の結果からプランの結果・工程の失敗のイベント・`metrics.recovery` まで値を構造化したまま渡し、`recover` は記録した値だけで操作する。質問の本文は `held_questions` の 1 か所で組み、`include`・`exclude` は、組み直した質問のハッシュの記録（レーンでは回答の記録。経路は実行の状況から決める）を確かめてから記録する。`hold` の後に利用者が答えを変えたときは、`--reask` で選んだ操作の質問を出し直し、その回答だけを受け付ける。push の URL を一度だけ解き、利用者の設定を読まない隔離した bare リポジトリの一時的なリモート `ndf-held` に固定して、照会・取得・push をそこへ打つ。認証情報を含む URL は通信の前に断る。認証と通信の設定は決めたキーだけを通信する git の環境変数で渡し、設定ファイルへ書かない。HTTP のリダイレクトは拒む。再開では最初に工程の記録を読み、`include` の `recovery_applied` があれば宛先の解決も隔離したリポジトリの確かめもせずに、残った隔離したリポジトリを消して工程を打ち直す。`recovery_pushed` があれば操作の前の確かめを通らず、設計 PR の git ref が M を含むかだけを照会し、含めば手元の更新から続け、含まなければ手元を進めずに工程を打ち直して改めて問わせる。どちらの記録も無ければ、操作の前の確かめを初回も再開も同じ順に行う。`include` は一時的な作業場所でマージのコミットを作り、承認した「公開されるコミット」だけを足すことを確かめ、承認した 2 つの SHA を期待値にして 2 つの git ref へ送り、`exclude` は退避用のコミットを退避先へ送る。参照文書は、2 つの質問（区分 `ndf-ask:redline:P4` と `ndf-ask:redline:C4`）と回答ごとのコマンド、人のいない実行での続け方、断られたときの扱いを書く
- **満たす受け入れ条件:** 無し（決定 1 の並べ替えで生じる停止を、利用者の承認を経て続けるための作業）
- **進め方:** 失敗するテスト（設計書のテスト設計の「スプリントブランチにだけあるコミットでの停止」の 2 行。値の受け渡しは、実際の worker の結果の JSON をスキーマの検証からプランの結果・イベント・`metrics.recovery` まで通す）→ 通す最小の実装 → 整理。テストは一時ディレクトリの bare リポジトリをリモートにし、ネットワークに出ない

## レビューの単位

分け方の理由: 見込みの差分は合わせて約 920 行で、1,000 行を下回る。ただし 1 単位の目安の 400 行を超えるので、互いに依存しない 2 つの決定で分ける。Task 1 の再現テストは、それを通す並べ替え（Task 3）と同じ単位にする。Task 4 も同じ単位に入れる。Task 3 の worker が出す失敗の原因 `held_commits` と `outputs.held` を、Task 4 が宣言して受ける。分けると、Task 3 だけが入った間は、worker の結果がスキーマの検証で拒まれるか、止まった工程を続ける入口が無いまま止まるためである。そのため、この単位は 1 単位の目安の 400 行を超える。

順番は次のとおりである。

- 2 つの単位はどちらも `test_sprint_templates.py` を触るので、理由の単位を先に流す
- 2 つの単位とも #4912 の単位「設計 PR を別のブランチから出す」の後に流す。その単位も同じ `test_sprint_templates.py` を触り、並べ替えはその単位が足す `push-design` と `_fill_pr_branch` を使うためである
- #4431 の単位「cross-review の処理の記録」は、同じ `crossreview/cli.py` の `cmd_run` を変えるので、理由の単位の後に流れる

| 単位 | 含むタスク | 満たす受け入れ条件 | 見込みの差分の行数 | 実行順 | 先に要る単位 | マージの順 | 実際の行数 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 再レビューが返せなかった理由 | Task 2 | 4987:3 | 230 | 2 | 設計 PR を別のブランチから出す（#4912。同じ test_sprint_templates.py に、工程「ドキュメントレビュー」のテストを足す） | 7 |  |
| 直した head を再レビューする | Task 1・3・4 | 4987:1・4987:2・4987:4 | 690 | 3 | 設計 PR を別のブランチから出す（#4912。増やす push-fixed が #4912 の共通のステップ push-design を使い、design_branch を #4912 が新設する _fill_pr_branch で組む。同じテンプレートのファイルも触る）、再レビューが返せなかった理由（同じ test_sprint_templates.py にテストを足す。並べ替えた後に再レビューが対象を返せないときの停止の理由を、先に入れておく） | 10 |  |

## 並列と直列

| 実行順 | この実行順の単位 | 並列に流れる単位（依存が無く、触るファイルが重ならない） | 直列に残す依存と理由 |
| --- | --- | --- | --- |
| 2 | 再レビューが返せなかった理由 | 再レビューが返せなかった理由: 指摘を担当へ渡す（#4431）、処理の記録の形と秘匿（#4431）、承認ゲートの前で止める（#4431）、反映と承認の前の確認が設計 PR のブランチを読む（#4912）、確認の記録と詳細のファイル（#5392）、公開前の検査の部品（#5392）、欠けの前に直しを残す（#5392）、やり直しで直しを補う（#5392）、やり直しで宛先へ送る（#5392）、再レビューの解消と消す時点（#5392） | 設計 PR を別のブランチから出す（#4912） → 再レビューが返せなかった理由: 同じ test_sprint_templates.py に、工程「ドキュメントレビュー」のテストを足す |
| 3 | 直した head を再レビューする | 直した head を再レビューする: 指摘を担当へ渡す（#4431）、処理の記録の形と秘匿（#4431）、cross-review の処理の記録（#4431）、承認ゲートの前で止める（#4431）、反映と承認の前の確認が設計 PR のブランチを読む（#4912）、確認の記録と詳細のファイル（#5392）、公開前の検査の部品（#5392）、欠けの前に直しを残す（#5392）、やり直しで直しを補う（#5392）、やり直しで宛先へ送る（#5392）、再レビューの解消と消す時点（#5392） | 設計 PR を別のブランチから出す（#4912） → 直した head を再レビューする: 増やす push-fixed が #4912 の共通のステップ push-design を使い、design_branch を #4912 が新設する _fill_pr_branch で組む。同じテンプレートのファイルも触る<br>再レビューが返せなかった理由 → 直した head を再レビューする: 同じ test_sprint_templates.py にテストを足す。並べ替えた後に再レビューが対象を返せないときの停止の理由を、先に入れておく |

## リファクタリングの時機

| 時機 | 対象 | 理由 |
| --- | --- | --- |
| 実装の前（プレリファクタリング） | しない | 触るコードで大きいのは `crossreview/drive.py`（988 行）・`crossreview/cli.py`（949 行）・`invoke.py`（940 行）・`records/cli.py`（832 行）で、変える関数はどれも 1〜3 個。4 タスクのうち同じコードのファイルを触るタスクは無い。同じテストのファイル `test_sprint_templates.py` を触るのは Task 1〜3 の 3 タスク（Task 4 は `test_recover.py`。テストを足すだけ）。`recover.py`（677 行）は Task 4 だけが触る。覆うテストは、`test_sprint_templates.py` が 20 件、`crossreview.cli` を読み込むテストのファイルが 13 本（266 件）、`invoke` が 60 本（1221 件）ある |
| 実装の中 | 各タスクで行う | `tdd-cycle` のリファクタリングのステップ |
| スプリントの終わり（cross-refactoring） | `progress/invoke.py` の `_fill_pr_branch`（#4912 が新設し、この課題が `design_branch` を足す）と、`crossreview/cli.py` の `cmd_run` の `outputs` の組み立て（この課題の `reviewed_reason` と #4431 の `change_request`） | どちらも 2 つの課題の単位が同じ関数へ足す。差し込みと outputs の項目が、単位ごとに別の形で足されていないかを、単位をまたいで見る候補にする |

## リスクと対処

| リスク | 対処 |
| --- | --- |
| `crossreview/drive.py` は今 988 行で、`_summary` に分岐を足すと NDF のモジュールの 1,000 行の目安に近づく（`domains/release/land_*.py` の冒頭の注記が同じ目安で分けた前例） | Task 2 のリファクタリングのステップで行数を確かめ、目安を超えるときは `drive.py` の中の `Outcome` を組む処理を同じパッケージの別モジュールへ移す。移したファイルは Task 2 の「変更内容」に理由を添えて足す |

## 完了の定義

- [ ] 受け入れ条件 4987:1〜4 をすべて満たし、条件ごとに確かめ方と結果が対応している
- [ ] 単位ごとに `cross-review` が収束し、スプリントの完了判定がすべての受け入れ条件を照合して通る（詳しくは `quality-gates`）
