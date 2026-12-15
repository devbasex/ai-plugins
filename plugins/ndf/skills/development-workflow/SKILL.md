---
name: development-workflow
description: "Take issues from code to merge and release with ndf run / ndf queue, in any repository phase and branch strategy. Use when starting or continuing development work（Issue を進めて・開発を始める・工程の振り分け）."
---

# 開発ワークフローの振り分け

**開発は、リポジトリのフェーズ（`.ndf/project.json` の `phase`）とブランチ戦略によらず、`ndf run` か `ndf queue` で進める。**
この Skill の仕事は、Issue の番号を決めてコマンドを打ち、承認の質問を利用者へ渡し、結果を報告することである。モード・工程・承認の要否はスクリプトが設定から決めるので、会話では判定しない。

```bash
ndf run 5741 5742 --concurrency 5   # 決まった Issue を、作業場所 → コード → 検査 → PR → CI とマージ → 片付け まで進める
ndf queue --detach                  # 開いている Issue から選んで、待ち行列を流し続ける
```

- リクエストが Issue になっていなければ、要点だけの短い Issue を起票してから打つ
- 長く動くので `ndf run` は Bash の `run_in_background` で打ち、完了の通知を待つ。結果には、Issue ごとのマージした PR か、止まった工程と理由が載る。止まったら理由を利用者に伝え、直せるものは直して同じコマンドを打つと続きから進む
- **承認で止まったら（結果の `waiting`）、`approval` の材料と PR の URL を見せて `AskUserQuestion` で聞く（人のいない実行では聞かず、[asking.md](references/asking.md) の「人のいない実行」のとおりに終える）。** 利用者が回答した後にだけ `ndf run <番号> --approve`（却下は `--reject <理由>`）を打つ。`on_github` があれば、GitHub での人のマージかレビューの承認を待ち、済んだら同じコマンドを打つ。`ndf queue` の承認は `ndf queue --ask "#<番号> を承認する"` で渡す
- バージョンを出すのは `ndf run --release <patch|minor|major>` で、Issue の番号と一緒に渡せばマージの後に出す。版上げの PR の承認は `ndf run --release <幅> --approve` で渡す
- `ndf queue` を打った会話が計画の窓口になる。中継の下（環境変数 `NDF_RELAY_REWAKE` が `1`）の窓口の会話では、会話が止まるたびに Stop の hook が `ndf queue --wait` を張り、事象か約 30 分で `【ndf-queue】` で始まる起床の文に結果を載せて会話を起床させる。**`--wait` を自分では張らず、起床のたびに要約を利用者へ短く報告する**
- 中継の外では、`ndf queue --detach` の後に結果の `next`（`ndf queue --wait`）を Bash の `run_in_background`（`timeout` は 2400000）で打つ。知らせる事象が出るか約 30 分で戻るので、**戻るたびに要約を利用者へ短く報告し、結果の `next` を同じ形で実行する**。`next` が無ければ計画を回すプロセスが居ないので、利用者へ伝えて回し直す
- スクリプトが求める承認のほかに人へ聞くのは、検証用の環境の外に残る取り返しのつかない操作の直前だけである

**ここで読み終える。** 以降は 11 系の流れで、新しい作業には使わない。11 系で始めたスプリント・並列開発計画（`ndf progress`・`ndf lanes` の記録があるもの）を終えるときと、ほかの Skill がセクションを名指ししたときだけ読む。語の意味は [references/glossary.md](references/glossary.md) にある。

## 判定する単位

**工程はスプリント単位で 1 回ずつ通す。** スプリントは、1 つのバージョンとして出す課題と Pull Request のセットである。
複数の設計と実装を含む。**モードはスプリントで 1 つである。** スプリントが閉じる課題すべての通過記録へ同じ値を書く。
数える対象が 1 つになる。

| 進め方 | モードを判定する単位 | ブランチ |
| --- | --- | --- |
| `normal`・`auto` | スプリントのベースブランチ宛て Pull Request | 作業の全体のブランチ（スプリントブランチ。作り方と名前は [課題管理ツールごとの事情の「10 作業の全体のブランチ」](references/issue-trackers.md#10-作業の全体のブランチ)）をベースブランチから切り、レビューの単位ごとの worktree はそこから切る。単位の PR はスプリントブランチへ集め、ベースブランチへの Pull Request はスプリントで 1 本にする |
| `fast` | 実装の Pull Request 1 本 | スプリントブランチを作らず、実装の Pull Request がベースブランチへ直接入る（「進め方」のセクション。ブランチの名前は同じ参照） |

- **モードの違う課題を 1 つのスプリントへ混ぜない。** 混ざるなら高い方のモードで進めるか、スプリントを分ける
- **スプリントの大きさは、同時に回せる本数（フェーズは 3 本まで）とリリースの間隔（1 バージョンを 1〜2 日）で切る。**
  並列の形と必須ルールは [references/parallel-work.md](references/parallel-work.md) にある

**工程の順序は、要求と受け入れ条件 → モード判定 → 作業場所の用意 になる。** スプリントに何が入るかが
決まらないと、判定できないためである。`light` にも要求と受け入れ条件が掛かる。その費用は受け入れる。
判定の入力が無いまま判定する状態のほうが高くつく。

要求と受け入れ条件は、設計のプラン（`new sprint --design`）が持つ。今の実行の記録でその工程が完了しているときだけ飛ばす
（要求仕様書のファイルがあることは飛ばす理由にしない。中止した前の試行のファイルと見分けられないため）。`--design` を渡さないときだけ supervisor で回す。判定の後のフェーズはプランで流す（`agent-layers.md` の表）。

**モード判定は工程表の行を持たない。** 記録する工程の値を増やさないためである。

## 判定の手順

### 0. worktree の設定を確かめる

```bash
# 起動したら手順 1 より先に実行する。ndf が無ければ止まる（references/scripts-lookup.md）
command -v ndf >/dev/null 2>&1 || { echo "ndf が PATH に無い" >&2; exit 3; }
ndf worktree check
rc=$?
echo "exit=$rc"
if [ $rc -eq 0 ]; then
  ndf project check
  echo "decl=$?"
fi
```

`ndf worktree check` は設定が無くても 0 で終わり、有無を結果の `metrics.present` に出す。

| 終了コードと結果 | 次に行うこと | 判定結果の出力の `設定:` の行 |
| --- | --- | --- |
| 0 で `metrics.present` が `true` | `decl=` を [references/project-analysis.md](references/project-analysis.md) に従って扱い、手順 1 へ進む | `設定: あり。解析: <結果>` |
| 0 で `metrics.present` が `false` | `worktree` の「0. 設定ファイルを用意する」を通し、`check` の `metrics.present` が `true` になってから、`decl=` を同じく扱って手順 1 へ進む | `設定: 作成した（起点 <名前> / 本番 <名前>。未設定なら既定ブランチ）` |
| 3 | **先へ進まない。** `init --force` を実行せず、`check` の出力を示して利用者に直してもらう | 出さない（判定まで進まない） |
| 1 | 止めずに手順 1 へ進む | `設定: 判定できない（<理由>）` |

**拒否しない。** 起動の時点には止める引き金が無い（hook は次のコマンドでしか働かない）。
4 ランタイムで同じに働かせるには、本文に置くしかない。

### 1. 変更対象を確認する

```bash
git status --short
git diff --stat            # 変更済みなら
```

リクエスト文だけで判定しない。**実際に触るファイルと、触る理由**で決める。

### 2. 上から順に条件を判定する

最初に該当したモードを採る。複数に当てはまる場合は**上のモードが勝つ**。

| 順 | モード | 該当条件（いずれか 1 つで該当） |
| --- | --- | --- |
| 1 | `operation` | **プロダクションコードも文書も変えず、外部の系の状態だけを変える**（権限や保護の規則の設定、反映先の構成の変更、データの投入・修正、外部サービスへの操作など） |
| 2 | **`documentation`** | **読み手へ渡すビジネス文書を作る・改訂する**（提案資料・稟議書・定例報告・指標の定義・運用マニュアル・説明資料など）。リポジトリの説明文書はこれに当たらない |
| 3 | `standard` | 公開インタフェース（API・イベント・コマンド）の追加・変更・削除 / 既存データの移行を伴うスキーマ変更（列の削除・改名・型変更など） / 認証・認可の変更 / 複数モジュールにまたがる変更 / 重要なドメインルールの追加・変更 / 本番の振る舞いの追加・変更、バグ修正 / 本番の振る舞いを変えない構造変更で、対象にテストが十分にある |
| 4 | `legacy-refactor` | 本番の振る舞いを変えずプロダクションコードの構造を変える変更で、対象にテストがない・少ない |
| 5 | `light` | **本番の振る舞いもプロダクションコードの構造も変えない局所変更**（文言・書式・コメント・ドキュメント・静的な設定値、テストの追加、ログ出力の追加など） |

| 判定の決まり | 内容 |
| --- | --- |
| 括弧内は例示 | `light` と `operation` の括弧内は**例示で、ここに挙げたものに限らない**。`light` の基準は「本番の振る舞いもプロダクションコードの構造も変えない」ことで、例示に無い変更もこの条件を満たせば `light` として扱う |
| **`operation` を 1 番に置く** | 権限の設定の変更は「誰が何をできるか」を変えるため、条件だけを見れば `standard` に当たる。しかし変えるのは外部の系の状態で、プロダクションコードは変えないため、**テスト駆動は当たらない**。**設計は触る領域に当たるときだけ通る**（条件は `design` の「触る領域を決める」の表）。重大さは工程を増やさず、**実行前の承認**で受ける（「人手の承認を求める承認ゲート」） |
| 機能名を根拠にしない | **判定の根拠に、特定のホスティングやサービスの機能名を使わない。** 使うと、その機能を持たない対象では判定が成り立たない。機能名を出すのは例としてだけである |
| 見るのは変更の目的物 | 工程が生む記録は判定に含めない。「プロダクションコードも文書も変えず」は、変更しようとしている対象を指す。実行の記録・確定仕様・振り返りは工程の産物であり、これらを書いても `operation` の条件を外れない |
| 移行が不要なスキーマの追加 | インデックスの追加、既定値付き NULL 許容列の追加は `standard` として扱う |
| **`documentation` のタイプ** | 決まったら、続けて 6 つのタイプのうち 1 つを選ぶ（条件と境界事例は [references/document-types.md](references/document-types.md)）。**`README.md` と `docs/` の変更はこのモードに当たらない。** 判定を分けるのは読み手で、リポジトリの外にいる人へ渡すものだけが当たる |

判定に迷う場合と境界事例は [references/workflow-modes.md](references/workflow-modes.md) を参照する。

### 3. 判定結果を出力する

呼び出し側（エージェント・他の Skill・利用者）が**判定結果だけを受け取れる形式**で返す。

```text
mode: standard
pace: fast
根拠: 注文確定の振る舞いを変更する。公開 API とスキーマは変えない
設定: あり。解析: 不要（新しい）
必須工程: worktree → requirements-design → implementation-plan → tdd-cycle
  → refactoring → cross-review → quality-gates → pr
  → plan-to-spec（仕様が変わった場合） → merged → release
  → release-verification（マージ前に実施できなかった受け入れ条件がある場合）
  → retrospective
次のコマンド: ndf progress new m6 --mode standard --issues 1052 1053
```

- 工程の並びは「モードごとに起動する Skill」の表から読む。この例は出力の形だけを示す
- `pace:` の行は `fast` か `auto` を指定したときだけ出す（既定の `normal` では出さない）
- **判定基準の本文を出力へ貼らない。** 呼び出し側が基準をコピーすると、この Skill が唯一の置く場所である前提が崩れる

**`次のコマンド:` の行は、判定の後に conductor が最初に打つコマンドである。** 次の文書からコピーする。
**判定結果を出しても工程は終わらない。** 出したら続けてそのコマンドを打つ（人のいない実行でも同じ。「自走で工程を通す」）。

| 進め方 | コピー元 |
| --- | --- |
| `normal` | [references/waiting.md](references/waiting.md) の「スプリントを流すコマンド」の 1 つ目。設計 Pull Request を出さないモードは `--design` を省く |
| `fast`・`auto` | [references/pace.md](references/pace.md) の「スプリントを始める」の、その進め方の 1 つ目 |
| テンプレートが無い | `無し（supervisor で回す: <フェーズ>）` |

## モードごとに起動する Skill

| 工程 | `light` | `operation` | `legacy-refactor` | `standard` | `documentation` |
| --- | --- | --- | --- | --- | --- |
| 要求と受け入れ条件 | `requirements-design` | `requirements-design` | — | `requirements-design` | `requirements-design` |
| 作業場所の用意 | `worktree`（メインディレクトリで編集してよいパスだけなら不要） | `worktree`（メインディレクトリで編集してよいパスだけなら不要） | `worktree` | `worktree` | `worktree` |
| 設計 | `design`（該当時） | `design`（該当時） | `design` | `design` | `design` |
| 詳細設計 | — | — | `design` | `design` | — |
| 計画 | — | — | `implementation-plan` | `implementation-plan` | — |
| 素材の収集と出典の確定 | — | — | — | — | `document-sources` |
| ドキュメント再構成 | — | — | `document-rebuild` | `document-rebuild` | `document-rebuild` |
| ドキュメントレビュー | — | — | `cross-review` → 承認とマージ（順は「工程ごとの決まり」の「ドキュメントレビュー」） | `cross-review` → 承認とマージ（順は「工程ごとの決まり」の「ドキュメントレビュー」） | `pr` → `cross-review` → `merged` |
| 計画 | — | `implementation-plan` | — | — | `implementation-plan`（執筆を分担する場合） |
| 実装 | 直接編集 | 実行 → [operation-run.md](references/operation-run.md) | `refactoring` | `tdd-cycle` | `document-drafting` |
| `リファクタリング` | — | — | `cross-refactoring` | `cross-refactoring` | — |
| `コードレビュー` | `cross-review` | `cross-review` | `pr-review` | `cross-review` | `cross-review` |
| 完了判定 | `quality-gates` | `quality-gates` | `quality-gates` | `quality-gates` | `quality-gates` |
| Pull Request | `pr` | `pr` | `pr` | `pr` | `pr` |
| 確定仕様化 | — | `plan-to-spec`（実行で決まった設定が以後の判断の前提になる場合） | — | `plan-to-spec` | `plan-to-spec`（確定版を残す場合） |
| デプロイ | `release` | `release` | `release` | `release` | `release` |
| クリーンアップ | `merged` | `merged` | `merged` | `merged` | `merged` |
| 体裁レビュー | — | — | — | — | `layout-review` |
| リリース後テスト | — | `release-verification`（実行した経路とは別の経路で確かめられる場合） | `release-verification` | `release-verification` | `release-verification`（提出の後に確かめる経路がある場合） |
| 振り返り | — | `retrospective`（実行の手順そのものを変えた場合） | `retrospective` | `retrospective` | `retrospective` |
| 棚卸し | `backlog-refinement` | `backlog-refinement` | `backlog-refinement` | `backlog-refinement` | `backlog-refinement` |

**表の行名は進捗記録の `stage` の値で、スクリプトが同じ字で読む。** 範囲外の課題の起票（`out-of-scope`）は
この表に載らず、モードで要否を決めない（「範囲外の課題を見つけたとき」）。工程の全体像の図とモードごとの経路は
[references/workflow-modes.md](references/workflow-modes.md) の「標準フロー」にある。

**表の工程はスプリントの中で 1 回ずつ動き、中は並列にする。** 工程ごとの単位は
[references/parallel-work.md](references/parallel-work.md) の「工程が動く単位」にある。

| 工程 | 動く単位 | リファクタリングの時機 |
| --- | --- | --- |
| 設計 | 設計 Pull Request を主題ごとに同時に開いて並列で回す（1 本の設計文書は 1,000 行以下）。設計承認ゲートでまとめて 1 回承認する | — |
| 作業場所の用意（実装のフェーズ） | レビューの単位ごとに 1 つの worktree をスプリントブランチから切る | — |
| 計画 | 課題。実装計画がレビューの単位（単位のファイル）とリファクタリングの時機を決める（欄の形は `implementation-plan`）。`standard`・`legacy-refactor` は設計のフェーズ（詳細設計の直後）で動き、設計 Pull Request に載せる | 実装の前の対象を決める |
| 実装 | レビューの単位。先に要る単位をすべてマージした単位から始め、依存の無い単位は並列に流す。単位ごとに単位の PR をスプリントブランチへ出し、その PR で `cross-review` を収束まで回してからマージする | 実装の前（準備のタスク。後の単位の依存に理由つきで書く）・実装の中（TDD の整理のステップ） |
| リファクタリング | スプリント。すべての単位を集めた後に `cross-refactoring` を予算付き（採る項目を選ぶ時間の上限。既定 60 分）で 1 回 | スプリントの終わり |
| コードレビュー | スプリント。集めた時点（工程「実装」の出力 `gathered`）から後のコミット（つなぎ目）だけ。そこにコードのファイルが無ければ飛ぶ | — |
| 完了判定 | スプリント（すべての課題の受け入れ条件を照らす） | — |
| Pull Request | 単位（スプリントブランチ宛て）とスプリント（ベースブランチ宛て） | — |

### 工程ごとの決まり

| 工程 | 決まり |
| --- | --- |
| 要求と受け入れ条件 | **文書の要否は [document-roles.md の「省いてよい文書と条件」](../requirements-design/references/document-roles.md#省いてよい文書と条件) が決める。** 省いても工程の行は残す（扱いは下の「文書を省いたときの工程」）。設計書を省くかは、この工程の終わりで 4 つの値を数えて決める |
| 作業場所の用意 | **モードを判定した後に行う。** 要求と受け入れ条件は `issues/` に書くため、メインディレクトリのままで済む。開発の変更は `.worktrees/<ブランチ名>` の worktree の中で行う。後から移すと、メインディレクトリに差分が残ったまま並行作業が始まる。`light` でも、プロダクションコードの文言やテストを触るなら worktree を使う。`issues/` `docs/` と各ランタイムの設定だけで収まる変更は、メインディレクトリのままでよい |
| 設計 | **文書の要否は [document-roles.md の「省いてよい文書と条件」](../requirements-design/references/document-roles.md#省いてよい文書と条件) が決める。** 省いても工程の行は残す（扱いは下の「文書を省いたときの工程」）。設計書を省いたときも設計 Pull Request と設計承認ゲートは残し、この工程が実装計画を書いて載せる |
| 詳細設計 | **文書の要否は [document-roles.md の「省いてよい文書と条件」](../requirements-design/references/document-roles.md#省いてよい文書と条件) が決める。** 省いても工程の行は残す（扱いは下の「文書を省いたときの工程」）。**設計の直後に置き、`standard`・`legacy-refactor` だけが通る。** モジュールマップ（ファイルの保存先）・クラスと関数の構造・関数ごとの責務と異常系の処理を、実装の前に決める（`design` の手順「詳細設計を書く」）。**`legacy-refactor` は常に `issues/<番号の並び>/design-detail.md`（番号の並びは設計書と同じ）を別ファイルで書く。** **`standard` だけは書く先を 2 つの数で選ぶ。** 新設する関数が 2 つ以上か、シグネチャを変える関数があれば別ファイルで書き、それ以外は設計書の「どこを変えるか」のセクションへ畳む（条件は [document-roles.md の「詳細設計を別ファイルにする条件」](../requirements-design/references/document-roles.md#詳細設計を別ファイルにする条件)）。設計のプランは、詳細設計のステップの前に設計文書だけを 1 つの AI にレビューさせ、指摘を直してから詳細設計へ進む。**承認ゲートを増やさない。** 詳細設計は設計 Pull Request に載り、設計承認ゲートで設計とまとめて 1 回見る。畳んだときの工程の完了とレビュー対象・理由は [references/stage-notes.md](references/stage-notes.md) にある |
| ドキュメント再構成 | 書き上げた設計文書を章立てから組み直す。`document-rebuild` が決める・測る・組み直す・整える・測り直すの手順を持ち、整える手順で `document-style` のセルフチェックとキーワードの確かめを通す（`document-style` はこの工程で掛かり、工程表に別の行を持たない）。**レビューの前に置く。** 後に置くと、レビュー担当が構成の指摘と内容の指摘を同時に出し、どちらの指摘なのかが混ざる |
| ドキュメントレビュー | 設計 Pull Request は、実装より先にマージする。`standard`・`legacy-refactor` の設計 Pull Request には、設計文書、実装計画、単位のファイルを載せる。**マージには人間の承認が必要**（止まり方は「自走で工程を通す」）。**`standard`・`legacy-refactor` は、この Pull Request を `cross-review` → 単位のファイルの確かめ → CI → 画面モックの掲載と確かめ（`standard` だけ）→ MVV 判定 → 承認の前の確認 → 設計承認ゲート → 承認した HEAD のマージ → 承認した文書のスプリントブランチへの反映 の順に通す。** 設計承認ゲートはここに 1 つだけある。画面モックの掲載と確かめは、工程のプランを使わないときも承認を求める前に `ndf records design mock --pr <番号> --issue <番号>` を打って通す（画面を変える設計の PNG を PR の本文へ載せ、検査を有効にしたリポジトリでは不足で止まる。[screen-mock.md](../design/references/screen-mock.md)）。ほかのモードは `pr` → `cross-review` → `merged` を順に呼ぶ。head のブランチ名は `design/` で始め、マージした後は実装用の worktree を作り直す |
| 計画 | **文書の要否は [document-roles.md の「省いてよい文書と条件」](../requirements-design/references/document-roles.md#省いてよい文書と条件) が決める。** 省いても工程の行は残す（扱いは下の「文書を省いたときの工程」）。`standard`・`legacy-refactor` は詳細設計の直後に置き、実装計画と単位のファイルを書いて `ndf plan units render` を通し、設計 Pull Request に載せる。`operation`・`documentation` は実装のフェーズで書く。単位がスプリントの中の実装の単位と実装のプランになり、「リファクタリングの時機」の行が工程「実装」と「リファクタリング」へ渡る（`implementation-plan` の「欄の行が渡る先」） |
| 実装 | **レビューの単位ごとに実装のプランを 1 本流し、単位の PR に `cross-review` を収束まで掛けてからスプリントブランチへマージする。** 工程「コードレビュー」の行を足さずに単位のレビューを置くためで、5 つのモードすべてで当たる。マージはレビューした HEAD でだけ行う。すべての単位をマージしたら、集めた時点を出力 `gathered` に書いて終える。流し方（工程を自動で進める経路と `ndf progress units run`）と、古いスプリントの扱いは [references/agent-layers.md](references/agent-layers.md) の「実装のフェーズの単位」 |
| 実装（`operation`） | **実行そのものを指す。** 行は増やさない。呼ぶのは `tdd-cycle` でも `refactoring` でもなく、[references/operation-run.md](references/operation-run.md) が定める手順である。実行の範囲・記録・失敗したときの止め方はそちらが持つ。**「本番系へ届く操作」の承認ゲート（リリース承認ゲート）に当たる** |
| リファクタリング | **差分にコードのファイルがあり、テストを確かめる手段があれば必ず通す。** 手段は、必須のチェック（`ci.required_checks`。最終ゲートは CI を待ち、確かめるのはそのチェックが通ったことまで）か、CI テストの設定（`test.ci.only`）が無いか `false` のリポジトリの手元のテスト（`command` を持つテストの suite。最終ゲートで変更が残ればテスト全体を打ち、合格した SHA だけを送る。保護するファイルは `test.protected_files`、累計の上限は `test.local_total_minutes`）。どちらも無ければ理由 `tests_verifiable` を記録して飛ばす。止めたいリポジトリは `.ndf/project.json` に `{"workflow": {"stages": {"リファクタリング": {"enabled": false, "reason": "<理由>"}}}}` と書く（`reason` は必須。新しく作るスプリントから効く）。 `standard` と `legacy-refactor` のリファクタリングは `cross-refactoring` を通す。**すべての単位を集めた後に、スプリントで 1 回だけ通す**（リファクタリングの時機のスプリントの終わり）。実装計画の「リファクタリングの時機」のスプリントの終わりの候補は、プランを組むコードが `--candidates` で提案へ渡し、採るかは `cross-refactoring` が予算の中で決める（[references/stage-notes.md](references/stage-notes.md)）。**差分が文書のファイルだけなら飛ばし**、コードと文書が混ざった差分では範囲から文書のファイルを外す（条件は「差分の中身で選ぶ工程」） |
| コードレビュー | **5 つのモードとも通す。** Pull Request を出す以上、その差分は誰かがレビューする。`light` も、**変えないことの確認**が要る。**単位の差分は工程「実装」の単位のレビューが見たので、この工程はつなぎ目（集めた時点 `gathered` から後のコミット）だけをレビューする。** つなぎ目にコードのファイルが無ければ工程を飛ぶ。`gathered` が無いスプリントでは、今のとおりスプリントの差分全体を見る。**明示的に呼ぶ**（自然文で「レビューして」とリクエストすると、Claude Code では組み込みの `code-review` が起動して判定の投稿経路が変わる） |
| 完了判定 | **全体テストは差分にコードのファイルがあれば走らせる。** 文書のファイルだけなら飛ばし、テストが読む文書があれば対応するテストだけを走らせる。**振る舞いを決める文書を変えたら、コードレビューの後に振る舞いの確認を通す。** 静的解析と文書の検査はどの差分でも通す（条件は「差分の中身で選ぶ工程」）。**設計書を省いた変更で、差分を数え直して省く条件から外れたら、工程を失敗で返す**（判定は `quality-gates` の [design-match.md の「設計書を省いた変更」](../quality-gates/references/design-match.md#設計書を省いた変更)）。conductor は新しいステートマシンで工程「設計」から流し直す（下の「文書を省いたときの工程」） |
| デプロイ | `release` は 5 つのモードすべてで通す。**環境へ届ける手順は CD が持ち、この工程が受け持つのは CD を起動するマージ・リリース承認ゲート・CD の結果の確かめである。** CD が無ければ CD の案内を出して手で行うステージへ進み、CD を置かない理由を記録したリポジトリには案内を出さない（`release`）。**マージはマージで、リリースに数えない。** **自動で進めてよいのは開発版のデプロイまでで、本番へのリリースは承認を得るまで進めない** |

### 文書を省いたときの工程

`standard` で文書を省く条件（[document-roles.md の「省いてよい文書と条件」](../requirements-design/references/document-roles.md#省いてよい文書と条件)）を
満たして文書を省いても、**工程表の行・モードごとの要否・承認ゲートは変えない。** 文書を作る工程の中身だけを次のとおり扱う。
省いた条件の値は `document-roles.md` の決めた 1 か所（設計書か実装計画の頭の `省いた文書:` の行）にだけ書き、設計・詳細設計・計画の工程の出力はその行を指して写さない。

| 省いた文書 | 工程の扱い |
| --- | --- |
| 設計書 | 工程「設計」で実装計画（`issues/<番号>/plan.md`。頭に `省いた文書: 設計書（<値>）` の行）を書き、要求仕様書とともに設計 Pull Request に載せる。ドキュメント再構成・ドキュメントレビュー・設計承認ゲートは、その 2 つを対象に今のとおり通す。工程「詳細設計」は、出力の `summary` に「設計 PR の実装計画に含めた」と書いて終える。工程「計画」は、`standard`・`legacy-refactor` では本文を変えずに単位のファイルと 2 つの表だけを足し、ほかのモードでは `summary` に「設計 PR の実装計画に含めた」と書いて終える |
| 詳細設計書 | 工程「詳細設計」は、出力の `summary` に「設計書の『どこを変えるか』に畳んだ」と書いて終える |
| 実装計画 | 工程「計画」は、出力の `summary` に「省いた」と書き、省いた課題の番号を `plan_omitted` に返して終える。レビューの単位は課題 1 つ |
| スプリント実行計画 | 工程の行を持たない（`issue-plan-strategy` の `sprint-plan.md` の「書かない」と同じ） |

**設計書を省くかは、要求と受け入れ条件の工程の終わりで決める。** その工程の supervisor は、要求仕様を書き終えたら、
Issue の報告と要求仕様書から触るファイルと関数を読み、4 つの値を数えて工程の出力に載せる。出力は「設計書を省ける（<満たした条件の値>）」か
「設計書を省けない（<外れた条件と値>）」の 1 行で、工程「設計」は省けるときだけ設計書の代わりに実装計画を書く。
設計書を省くスプリントも、設計 Pull Request と設計承認ゲートを残すので `--design <課題>` で起動する。
課題が 2 つ以上のスプリントは条件を満たさないので、数えずに設計書を書く。

**完了判定で設計書を省く条件から外れたら、新しいステートマシンで工程「設計」から流し直す。** 同じステートマシンの終えた工程は開き直せないためである。

1. 工程「完了判定」が失敗で返す（判定の手順は `quality-gates` の
   [design-match.md の「設計書を省いた変更」](../quality-gates/references/design-match.md#設計書を省いた変更)）
2. conductor は今のステートマシンを中止する（`ndf progress cancel <ID> --reason "設計書を省く条件から外れた: <外れた値>"`）
3. conductor は同じ課題で新しいステートマシンを作る。名前は元と違うスプリント名にする（ステートマシンの ID は名前から決まり、中止したものと同じ名前では重複として断られる）。
   `--carry` は、無効にした工程の出力（作業場所の用意の `worktree`・`branch`）を中止したステートマシンの文脈から写す。
   中止していない・同じ課題でない・写すキーが無いときは、作らずに断る

   ```bash
   ndf progress new <元と違うスプリント名> --mode standard --issues <課題> \
     --disable 要求と受け入れ条件=<既にある> --disable 作業場所の用意=<既にある> --carry <中止したステートマシンの ID>
   ```

4. 新しいステートマシンは工程「設計」から設計書を書き、設計承認ゲートを通る。工程「実装」は、残した差分の上で実装計画の
   `省いた文書: 設計書` の行と「修正対象」を設計書へのリンクに直すだけで終え、完了判定から先を今のとおり流す

設計書を省けるのは課題 1 つのスプリントだけなので、中止するステートマシンにほかの課題は無い。中止したステートマシンは記録に残り、
課題の工程の記録は 2 つのステートマシンに分かれる。

### 差分の中身で選ぶ工程

差分を文書のファイルとコードのファイルに分け、`cross-refactoring` と全体テストをコードのファイルにだけ掛ける。
分け方はプロジェクトの設定（`.ndf/project.json` の `docs`）で変えられ、無ければ NDF の既定で動く。
差分の一覧か設定が読めなければ、文書だけと判定せず今の工程を通す。

| 差分の形 | `cross-refactoring` | 全体テスト | 振る舞いの確認 |
| --- | --- | --- | --- |
| 文書のファイルだけ | 飛ばす | 飛ばす。テストが読む文書があれば対応するテストだけ | 振る舞いを決める文書があれば通す |
| コードと文書が混ざる | 通す（範囲はコードのファイルとテストの置く場所だけ） | 通す | 振る舞いを決める文書があれば通す |
| コードのファイルだけ | 通す | 通す | 通らない |

| 語 | 既定 |
| --- | --- |
| 文書のファイル | Markdown（`**/*.md`）と、用語集の設定（`.ndf/glossary.json`）の `source`・`document` |
| 振る舞いを決める文書 | 文書のファイルのうち `skills/` の下の Markdown と `agents/` の直下の Markdown（Skill の本文・手順書・エージェント定義） |
| テストが読む文書 | 設定の `docs.tested` で、それを読むテストと組にした文書（既定は無し） |

コードレビュー・完了判定・文書の検査はどの差分でも通す。振る舞いの確認は、対象ごとに `claude -p` で 1 回起動して
変わった指示どおりに動くかを確かめ、Pull Request のコメントに head のコミットと結果を記録する（`gh pr comment <番号> --body-file <結果>`）。
確かめた後に文書を変えたら確かめ直す。

工程ごとの理由・条件・例外は [references/stage-notes.md](references/stage-notes.md) にある。
**起動のたびに読むのは判定の基準と工程表で、そちらは条件に当たったときだけ読む。**

### テストを CI に寄せる（CI テストの設定）

CI でテストが走るリポジトリでは、手元でテストを走らせず、合否を PR の CI の結果で決める。

1. **定義する。** 手順 0 の解析（設定の書き出し）は、テストの suite（`kind` が `test`）の `ci_jobs` のワークフローのファイルがリポジトリにあれば、`.ndf/project.json` に `test.ci.only: true` を書く。条件を満たさなくなれば解析が書いた値を消す。人が書いた値（`false` を含む）は書き換えない
2. **手元でテストを走らせない。** 設定があれば、実装と検査のプランは範囲テスト・全体テスト（`test-limited`・`test-all`）を持たない。静的解析は、実装のプランが単位の PR の 3 つの push（`push`・`push-reviewed`・`push-fixed`）の前に、設定の `kind: lint` の suite を `ndf route lint` で手元で走らせる。落ちると `lint-fix` の worker が直してから同じ push へ進み、同じ原因の続きが上限を超えるか、suite が時間の上限を 2 回超えると止めて人へ戻す。suite 1 本の上限は `test.lint_suite_seconds`（既定 120 秒）で上げられる。静的解析のコマンドを起動指示や `ndf route test` へ自分で渡さない
3. **CI の結果を待たずに監視して直す。** プランは `pr` の後・`doc-lint` の後・マージが落ちた後に `ndf ci watch` で CI のテストのチェックを読む。落ちていれば `ci-fix` が直して push し、同じ原因の続きが上限（`contracts/limits/supervise.step-rerun.json`）に当たれば止めて人へ戻す。マージはテストのチェックがすべて現れて通ったときだけ行う
4. **PR を早く出す。** 設定のあるリポジトリの実装のプランは、実装の直後に Draft の PR を出す（`pr-draft`）。以後の push のたびに CI が走る

CI の結果の監視が読んだ結論と改修の回数は、プランの状態ディレクトリの `work/ci-watch.jsonl` に追記で残る。

### `standard` モードで作るもの

設計工程は `design` が担う。`standard` では次を作る。

| 工程 | 何を作るか |
| --- | --- |
| 用語と不変条件 | `requirements-design` の仕様へ書く |
| 設計文書 | `design` が独立したファイルで作る。触る領域に該当するセクションをすべて埋める |
| 設計判断の記録 | 設計文書の「決定の記録」のセクションへ書く |
| ドキュメント再構成 | `document-rebuild` が章立てを文書の目的に合った読み手の問う順へ組み直し、`document-style` の規則で整え、前後の値を並べる |
| ドキュメントレビュー | 設計と実装計画を載せた Pull Request を `cross-review` へ通し、設計承認ゲートの承認の後にマージしてから実装へ進む |
| コントラクト・結合テスト | `tdd-cycle` の階層の使い分けに従う |

**判定基準の側は変えない。** モードの定義は確定しており、このセクションは振り分け先を示す。

## 進め方（`pace`）

**`pace` はモードとは別の軸で、どこで検証し、承認をだれが担うかを決める。** 既定は `normal` で、上の工程表のとおりに動く。

| | `normal` | `auto` | `fast` |
| --- | --- | --- | --- |
| 何のための進め方か | ウォーターフォール。各工程を検証し、人の承認を取って進める | `normal` と同じ工程で、承認だけを MVV で半自動にする | スタートアップ的。実践投入の中で検証しながら MVV で自動に進める |
| 検証の場所 | 各工程で、デプロイの前（設計レビュー・テスト・リファクタリング・コードレビュー・完了判定） | 同じ | 実践投入の中（開発版のデプロイと利用）。検査はデプロイの後にトリガーでまとめて |
| 承認 | 人が 2 回（設計・リリース） | MVV 判定が「従う」なら自動、ほかは人 | MVV 判定で自動（ほかは人） |
| 判定とデプロイの単位 | スプリント（1 つのバージョンとして出す課題のまとまり） | スプリント | 課題ごとの Pull Request（ベースブランチへ直接入り、開発版も課題ごと） |
| 確定仕様化・振り返り・棚卸し | 各工程の順に | 同じ | スプリントの終わりにまとめて |
| 向く場面 | 影響が大きい・戻しにくい変更、複数の課題を 1 バージョンにまとめる | `normal` と同じ場面で、人の待ち時間を減らしたい | 小さく出して実践で確かめられる変更、開発版の利用者が近い |

**MVV 判定の材料は `ndf records mvv gate --gate <design か release>` が出す。** 「従う」でレッドラインに当たらないときだけ承認ゲートを通し、ほかは人の承認へ戻す。

**`auto` と `fast` は、使ってよい条件を機械で確かめる**（`ndf progress new --pace` は値を保存するだけで、条件を確かめない。確かめは P2 #3295 が `ndf` のサブコマンドに足す。新しいプラグインだけではまだ打てない）。 条件は
開発版のチャネル・インストール確認・モード・MVV の承認で、1 つでも欠ければ断る。
そのときは `normal` で進める。進め方ごとのフロー・`fast` の工程の区分・条件・設定・トリガー・記録の読み方は
[references/pace.md](references/pace.md) にある。

## 並列開発（`--parallel`）

**引数に `--parallel <計画名>` があれば、判定の手順へ進まず [references/parallel.md](references/parallel.md) の手順で進める。**
このセッションはオーガナイザーになり、並列開発計画（単独のスプリント実行計画ならレーン 1 つの計画）のレーンを起動・監視し、リリースを 1 本にまとめる。
並列開発計画の作り方は [issue-plan-strategy の parallel-plan.md](../issue-plan-strategy/references/parallel-plan.md) に、スプリント実行計画の作り方は
[sprint-plan.md](../issue-plan-strategy/references/sprint-plan.md) にある。

## 開発ループ（`--loop`）

**引数に `--loop [<ループ名>]` があれば、判定の手順へ進まず [references/loop.md](references/loop.md) の手順で進める。**
開発ループは、スプリントを 1 つ終えるたびに棚卸しの順位から次のスプリントを機械で選び、`pace: auto` でループの 1 回を続ける。
止まるのは、レッドラインに当たったときと止まる条件（着手できる課題が無い・MVV の外の課題しか残らない・
止める指示）に当たったときだけである。`--loop` が無い起動は今の 1 スプリントの進め方のままで、ループの記録を作らない。
`--` から後ろ（`-- 終わり: ...`）は `/goal` の終わりの条件で、引数として読まない。

## 人手の承認を求める承認ゲート

**承認ゲートは 2 つで、増やさない。** どちらも取り消せない操作である。増やすほど「承認したこと」の意味が薄れる。
通過の回数が増えるほど、内容を読まずに通す動きが入る。`fast` と `auto` でも数は変えず、MVV の承認を
2 つの承認ゲートの事前の許可として扱う（条件は `AGENTS.md` と [references/pace.md](references/pace.md)）。

| 承認ゲート | いつ | 文書での意味 | 要否の決まり方 |
| --- | --- | --- | --- |
| 設計 Pull Request のマージ | ドキュメントレビューの工程 | **企画承認** | **マージ先のチャネルによらず要る** |
| 本番系へ届く操作 | リリースの工程、`operation` の実装の工程、および自動反映の本番チャネルへの Pull Request のマージ | **制作物承認** | **届く先が本番系かどうかで決まる** |

- **承認ゲートの外で工程の側が実行前確認を足さない。** 取り消せる操作は止めずに行い、消した対象と戻し方を報告する
  （例外の基準は `AUTHORING.md` の「実行前確認の要否を決める 3 つの質問」）
- **カットポイントの再起動も承認ゲートに数えない。** `ndf-next` のブロックの前に承認・確認（`AskUserQuestion` を含む）を
  挟まない。**`/goal` の文面が「承認を求める」と書いていても、指すのはこの 2 つの承認ゲートだけである**
- **`documentation` でも承認ゲートは 2 つのままである。** 企画承認は構成案と体裁設計を載せた設計 Pull Request のマージ、
  制作物承認は本番の提出先への操作にそのまま当たる。**新しい承認ゲートを作らない**

**2 つは要否の決まり方が違う。** 並べて書くと片方に掛かる規則が両方に掛かって読めるため、セクションを分ける。

### 設計 Pull Request のマージ

**承認するのは、この設計で実装へ進んでよいかである。** マージ先がベースブランチであっても要る。
マージした時点で設計は実装の前提になり、後から直すと設計文書とコードの両方を書き直すことになる。
この費用はマージ先のチャネルで変わらない。

| モード | 扱い |
| --- | --- |
| `standard`・`legacy-refactor`・`documentation` | 対象 |
| `light`・`operation` | **設計工程を条件付きで通る場合でも対象外である。** どちらも独立した設計文書を作らず、設計 Pull Request を出さない。承認ゲートが掛かるのは設計 Pull Request のマージで、設計を書くこと自体には掛からない |

**止める場所をドキュメントレビューに限るのは、そこが後から直す費用の変わり目だからである。**
**マージ先が自動反映の本番チャネル（下のセクション）なら、承認資料に本番への反映を載せ、1 回の承認で両方を通す**
（[production-merge.md](references/production-merge.md)）。

### 本番系へ届く操作

**要否は、届く先が本番系かどうかで決まる。** 本番系とは、利用者が現に使っているリリースのチャネル・環境・外部サービスを指す。
**リリースはその一例であり、`operation` の実行も同じ性質を持つ。** どちらも反映した瞬間に効き、取り消しても
「その状態を見た人」は戻らない。**性質が同じものを別の承認ゲートとして数えない。**

| 何が届くか | 何で判定するか | 規則を持つもの |
| --- | --- | --- |
| リリース（マージと公開） | マージ先が本番チャネルか。**チャネルは本番系の一種である** | `release`。開発版のデプロイは提示して進めてよく、本番へのリリースは承認を得るまで進めない |
| `operation` の実行 | 操作する先が本番系か。検証用の系への操作は承認を求めない | [references/operation-run.md](references/operation-run.md)。承認を求めるのは実行の前で、単位ごとの取り消しの手段を添える。**取り消せない単位を含むときは、そのことを先に示す** |
| **文書の提出** | 提出先の `production` が真か | [references/document-destinations.md](references/document-destinations.md) |

`release` の規則には、実装 Pull Request をマージする時点で読む `merged` と `pr` から辿れるようにしてある。

**検証環境や開発版のチャネルへ入れるマージは取り消せるため、承認を求めない。**
**工程の Pull Request のマージ（実装・設計を問わない）は、本番へ届き得るときにリリース承認ゲートに当たる。** 本番へ届き得るのは次の 2 つの条件のいずれか一つに該当するときで、どちらにも該当しなければ止めない。
本番チャネル（`branches.production`）宛てで、本番に適用される自動反映の行（`release.deliveries` のうち `kind` が `manual` でなく、`channel` が `production`・省略・`null` の行）がある。
本番チャネル宛てで `release.deliveries` が無く、`release.cd` が `null`（未設定）かオブジェクトである。いずれか一つに該当し、現在の PR に有効な承認がない場合、Pull Request・ドキュメントレビュー・確定仕様化の工程はマージせずに先へ進む。
デプロイの工程が承認を得てからマージする。単発のプラン（`fix`・`close`）は、同じ条件で承認待ちで止まる。
**工程の PR に当たらない Pull Request には承認を求めない。** `ndf ci merge` は、head のブランチ名を今と過去のマージ先の設定に照らし、工程の PR に当たらないと判定した PR を承認なしでマージする。工程の外で作った PR でも、head が工程の付ける名前に合えば承認を求める。
設定か履歴を読めず承認の要否を判定できないときの扱い（止めない場合と、hook が止める例外）は、下の参照先の「判定できないとき」にある。
判定の表・止める場所・承認の後の続け方は [references/production-merge.md](references/production-merge.md) にある。

**マージからリリースまでの工程は、ブランチ戦略の設定（`approval.via`・`merge.actor`・`release.cd`）で決まる。** リリース承認を取る
場所とマージする主体の分け方と、承認からマージまでの手順は
[references/production-merge.md](references/production-merge.md) の「承認する場所とマージする主体」「承認からマージまでの手順」にある。

**どのブランチが本番チャネルかは、ブランチ戦略の設定（`.ndf/project.json` の `branch_strategy`）の
`branches.production` が決める。** 設定が無い・壊れているときは既定ブランチへ倒さずに止まる。

**ベースブランチ（`branches.base`）は流用しない。** そちらはスプリントの PR のマージ先で、`follow_branch: true` のときは
メインディレクトリの追従先にもなる。ベースブランチは本番チャネルと別のブランチにできる。
流用すると、開発版のチャネルへのマージが本番の扱いになる。

### 提示するもの

**止まる手段と、そのとき提示するものは [references/approval-request.md](references/approval-request.md) が定める。**
承認資料は 2 層に分かれ、対象を開くためのもの（URL・ブランチ・変更量）だけでは足りない。
**承認するのは中身である。Pull Request の形は問わない。**

**並行して走った Pull Request は、承認ゲートでまとめて 1 回の承認へ載せる。** 1 本ずつ求めない。

## 自走で工程を通す

**工程を続けて通す。** ただし**上の 2 つの承認ゲートの前では 1 度止まり、`AskUserQuestion` で人間の承認を待つ**。
質問の `metadata.source` には、設計 Pull Request のマージなら `ndf-gate:1`、本番系へ届く操作なら `ndf-gate:2` を付ける。
承認ゲートの外の質問は区分（[asking.md](references/asking.md)）に当たるときだけ出し、当たらなければ AI が決めて記録する。区分の無い質問は hook が止める。
承認を得るまでマージせず、次の工程へも進まない。`fast` と `auto` では、MVV 判定が「従う」を返した承認ゲートだけ止まらない。

| 承認ゲート | 止まり方 |
| --- | --- |
| 設計 Pull Request のマージ（`standard`） | 承認を得るまで実装の工程へ進まない |
| 本番系へ届く操作 | 承認を得るまで進めない。**開発版のデプロイまでは自動で進めてよい**。`operation` の実行も同じで、本番系へ届く単位は承認を得るまで実行しない |

**人のいない実行（環境変数 `NDF_FACTORY_RUN` がある Factory の実行ジョブ）では `AskUserQuestion` を使わない。** 区分の無い質問は決めて記録して続け、
承認ゲート・区分のある質問・終わり・続けられないときは、最後の応答の末尾にセグメントの報告を置いてセグメントを終える（[asking.md](references/asking.md) の「人のいない実行」）。
**判定結果を出したところはセグメントの終わりに当たらない。** `次のコマンド:` を打って続け、打たずに終えようとすると Stop の hook が変更を要求する。

**工程は 3 層（conductor / supervisor / worker）へ出し、既定はプラン（`ndf plan`）である。** フェーズごとにプランをキューで流し、テンプレートが無いときだけ supervisor を起動する（[references/waiting.md](references/waiting.md)・[references/agent-layers.md](references/agent-layers.md)）。承認ゲートで止まれるのは conductor だけで、進捗記録は `ndf progress` が持つ（supervisor は打たない。この Skill も `progress-tracking` も起動しない）。

### 会話をまたいで続ける

**工程は 1 つの context window で通し切らなくてよい。** 判定したモードと通った工程は会話の外へ残るため、文脈を捨てても現在地から続けられる。**長い文脈のまま進めると、記録は残っているのに後の工程の判断だけが悪くなる。**
カットポイント・委譲してよい対象・残量の見方は [references/context-window.md](references/context-window.md) にある。

**conductor は、止められたときに次の工程を始める再開コマンドを出す。**

| 項目 | 内容 |
| --- | --- |
| 止められたとき | `context-window.md` の 4 つのカットポイントと、コンテキスト量の hook（guard `context-limit`）が運用上限（既定 600,000）で止めたとき。判断開始の値（既定 450,000）の知らせを受けたら次のカットポイントで切る |
| 出すもの | 再開コマンド `/ndf:development-workflow #<課題>`（今のセッションを `/goal` で始めていたときだけ先頭に `/goal `）。情報文字列が `ndf-next` のコードブロック 1 つで出す |
| 3 層で出す時点 | conductor がフェーズレポート（`## フェーズレポート`）かキューの done を受け取った時点（supervisor とプランは出さない）。`結果: 承認ゲート` なら、承認ゲートの承認とマージの後 |
| 出す前に行うこと | 書き始める前に `ndf relay context record --event 引継ぎ開始 --work "<課題番号の並び>"` を打ち（hook は打たない。運用上限で止められた後も打てる）、引継ぎ文書（メインディレクトリの `.ndf/handoff/<名>.md`）を作るか更新する。対象の最後の工程（棚卸し。マイルストーンは閉じた後）の後に conductor が消す。規則は [references/handoff.md](references/handoff.md) |

**棚卸しの報告を受けて工程を記録し終えたら、conductor は作業メモのフォルダも消す。** 消す前の確認とコマンドは [references/notes-dir.md](references/notes-dir.md) にある。

出す時点・アナウンス・新しい会話が状態を戻す手順は、`context-window.md` の「新しい会話で戻す」にある。再開した作業場所に旧い形の Issue の文書があれば、`restart` の[旧い形の文書の移行](../restart/SKILL.md#旧い形の文書の移行)のとおり `ndf records issues migrate` で移す。工程を止めるのは、今回の工程が読む文書を移せないか、その移行が承認を待つときだけである。ほかの Issue の文書の承認待ちは、`next` が返した工程を進めながら並行して聞く。承認が必要なものは `propose` で一覧を保存して聞き、利用者の回答を受けてから `answer --sha256 --via` で記録する（回答が無いまま打たない）。

**カットポイントの再起動はラッパーが自動で行う（Claude Code だけ）。** conductor は `ndf-next` のブロックの前に `ndf relay notice || echo outside` を 1 回打ち、結果の `summary` をブロックの直前へコピーする（運用上限で止められた後は打たない）。始め方・止め方は [references/relay.md](references/relay.md)、アカウントの切り替えは [references/relay-accounts.md](references/relay-accounts.md)、バックグラウンドの待ち方は [references/relay-background.md](references/relay-background.md) にある。

**人がその場にいて指示を変えたいときは、conductor へ伝える。** 次のフェーズから反映する。

## 即時修正

**次の 4 つをすべて満たす不具合は、どの `pace` でも起票せず、その場のプランで直す。** 1 つでも欠ければ
`out-of-scope` で起票する。行数では決めない（コントラクトを変える小さな変更を止められない）。

1. 原因が特定できている。再現するテストを先に書く（書けないときは再現の手順を Pull Request の本文に書く）
2. 既存のコントラクトを壊さない（エントリポイントの引数と出力の形・結果 JSON・プラン JSON・状態ファイル・hook の入出力・
   用語集の形）。任意の項目やサブコマンドを足す後方互換の追加はよい
3. 既存の方針の範囲に収まる。方針・既定値・閾値そのものを変えるなら、課題か実験版へ回す
4. revert 1 回で戻せる

マージ済みの変更の不具合なら、[references/pace.md](references/pace.md) の「流出不具合の記録」に従う。

## 範囲外の課題を見つけたとき

この変更の受け入れ条件にも、直す対象にも含まれない課題は、**見つけたその場で `out-of-scope` が
課題管理ツールにチケットを起票する**（コマンドは [課題管理ツールごとの事情の「4 探す・起票する」](references/issue-trackers.md#4-探す起票する)）。呼び出し元・3 択の判断・振り返りでの拾い方は `out-of-scope` の SKILL.md にある。

## 途中でモードが変わったとき

判定はやり直してよい。ただし**上げる方向のみ**を既定とする。状況ごとの対応と、下げたいときの扱いは
[references/workflow-modes.md](references/workflow-modes.md) の「途中でモードが変わったとき」にある。

## 進捗記録

判定したモードと、いま何番目の工程にいるかは、スプリントのステートマシン（`ndf progress`）が会話の外に持つ。
セッションが変わっても `ndf progress show <ステートマシンの ID>` で引き継げる。**GitHub Projects のボードへ書く処理は 11 系に無い**
（[references/projects-tracking.md](references/projects-tracking.md)）。

## 工程の飛ばしとマージを機械で見る

| 仕組み | 何をするか |
| --- | --- |
| スプリントのステートマシン（`ndf progress`） | 通過した工程を積む。記録の無い工程は案内するだけで拒否しない |

判定の 2 つ・通過記録の読み方・`fast` の工程の扱いは
[references/stage-completeness.md](references/stage-completeness.md) にある。

## 参照

- [references/workflow-modes.md](references/workflow-modes.md) — 判定の境界事例、モード別の詳細、標準フロー（工程の全体像の図）
- [references/projects-tracking.md](references/projects-tracking.md) — 進捗記録の保存先（ボードへ書く処理が 11 系に無いこと）
- [references/stage-completeness.md](references/stage-completeness.md) — 通過記録と報告、本番へ届くマージの縛り
- [references/parallel-work.md](references/parallel-work.md) — 並行開発の 4 つの形、工程が動く単位、任せるうえでの必須ルール
- [references/pace.md](references/pace.md) — 進め方（`pace`）のフロー・`fast` と `auto` の条件・設定・プランのステージ・検査のトリガー・MVV 判定
- [references/pace-records.md](references/pace-records.md) — 自動で通した承認ゲートと検査の記録の読み方・閾値の見直し
- [references/approval-request.md](references/approval-request.md) — 承認を求めるときに提示するもの
- [references/operation-run.md](references/operation-run.md) — `operation` の実行の範囲・記録・失敗したときの扱い
- [references/context-window.md](references/context-window.md) — context window のカットポイント、委譲する対象としない対象、残量の見方。引継ぎ文書の保存先・セクションの形・作る／読む／更新する／消す規則は [references/handoff.md](references/handoff.md)
- [references/agent-layers.md](references/agent-layers.md) — 3 層（conductor / supervisor / worker）の責務、フェーズ、報告の形
