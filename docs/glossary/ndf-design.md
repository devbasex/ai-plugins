# 用語集: NDF の設計（`ndf-design`）

この文書は `docs/glossary/glossary.json` から作る。手で直さない。索引は `docs/glossary.md` にある。

設計 Pull Request・設計文書・設計の結果・決定の記録・外部の調査・代表のリポジトリの語

| 語 | 識別子 | 意味 | 廃止した語 | 廃止した識別子 | SSOT |
| --- | --- | --- | --- | --- | --- |
| モデルレビュー | — | 設計 PR のレビューの 1 ラウンド目。ドメインモデルのセクションだけを見る | モデルの段 | — | `plugins/ndf/skills/development-workflow/references/glossary.md` |
| 詳細レビュー | — | 設計 PR のレビューの 2 ラウンド目以降。確定したモデルを前提に残りを見る | 詳細の段 | — | `plugins/ndf/skills/development-workflow/references/glossary.md` |
| 要求仕様書 | — | Issue の報告をもとに現状と根本原因を調べ、解決の要求と受け入れ条件を書く、要求の正のファイル（`issues/<番号>/requirements.md`）。Issue と 1 対 1 で、Issue の本文へは写さない | — | — | `plugins/ndf/skills/requirements-design/SKILL.md` |
| まとめ用の Issue | — | 同じ要求仕様書で扱う Issue が複数あるときに、それらをまとめるために起票する Issue。本文の 1 行目の `まとめ: #<番号> …` が元の Issue の一覧を持ち、要求仕様書はこの Issue にだけ作る | — | — | `docs/ndf/detail/queue.md` |
| 人へ残す判断 | — | 設計文書のうち、レッドラインに当たるため設計者（AI）が決めずに承認ゲートで人が決める判断。判断ごとに当たるレッドラインの番号となぜ当たるかを書く。番号を挙げられない判断は人へ残さず、設計者が決める | — | — | `plugins/ndf/skills/design/references/design-writing.md` |
| 系統（決定番号の） | — | 決定番号が一意に決まる設計文書の集まり。#1142 では `decisions`・`dbos`・`smells`・`data`・`scripted-flow`・`fixes`・`next` の 7 つ。重なる番号は `決定 73（fixes）` のように系統を添えて書く | — | — | `plugins/playwright-kit/skills/playwright-planning/docs/03-test-techniques.md` |
| 設計 Pull Request | — | 要求仕様と設計文書だけを載せ、実装を含まない Pull Request。変更ファイルに issues/ の要求・設計・決定の記録を含む | — | — | `plugins/ndf/skills/development-workflow/references/asking.md` |
| 設計文書 | — | design が作る成果物。issues/ 配下に置く Markdown | — | — | `docs/ndf/detail/skills-development.md` |
| 移行ステップ | `migration_step` | 設計の決める移行の順序の 1 つ分。1 本の PR で閉じる。プランの「ステップ」とは別 | — | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-rebuild.md` |
| 統合した Issue | — | 受け入れ内容を別の Issue の実装へ含めると決めた Issue。設計の結果の表か `new sprint --absorb` で決める。実装のプランは `実行の条件` で飛ばして実行しない。`--absorb` で決めたときは自分の設計のプランを持たない | 統合した課題 | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-supervise-queue-resume-and-gate-evidence.md` |
| 設計の結果 | — | 設計文書の「設計の結果」のセクションの表。Issue ごとに扱い（実装する / マージする / 閉じる）・統合先・触るファイルを書き、実装のステージの前に機械が読む | — | — | `plugins/ndf/skills/design/references/deliverables.md` |
| 決定の見出し | — | 設計文書の囲みの外にある、決定 1 件を表す見出しの行。`## 決定の記録` で始まる H2 のセクションの `### ` の行か、H1 に「決定の記録」を含み `## 決定の記録` のセクションを持たない文書の `## 決定 <数字>…` / `### 決定 <数字>…` の行。pr-body-decisions.sh が設計 PR の本文の「決めたこと」へ写す | — | — | `plugins/ndf/skills/design/references/design-writing.md` |
| 決定を分けたファイル | — | 設計文書から決定の記録のセクションだけを別に置いたファイル。名前は `design-decisions.md` | — | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-workflow-unit-and-gates.md` |
| 決定を読めない文書 | — | 設計 PR で変更した .md のうち、`## 決定の記録` で始まる H2 を持つか決定を分けたファイルであるのに、決定の見出しが 0 件のもの。文書自身が決定を分けたファイル（`issues/<番号>/design-decisions.md`。旧い形では名前が `-design-decisions.md` で終わるもの）でないときに限り、決定を分けたファイルの名前だけを示すセクションは除く。pr-body-decisions.sh の check / sync が 1 で止まる | — | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-workflow-unit-and-gates.md` |
| 適用範囲 | — | 設計した変更が働く範囲。このリポジトリだけで働くのか利用先のリポジトリでも働くのか、プロジェクトごとに違うものを設定か引数のどちらで受けるのか。設計文書のセクションと承認資料の行に書く | — | — | `plugins/ndf/skills/development-workflow/references/approval-request.md` |
| 目指す姿 | — | 設計に沿った実装を終えた後に成り立つ姿（設計 PR のマージだけで成り立つ姿ではない）。設計文書の「目指す姿の根拠」の直前のセクションに 3〜5 行で書き、要求のコピーへのリンクを添える。承認資料にもそのまま載せる（#3680） | — | — | `docs/ndf/plan.md` |
| 目指す姿の根拠 | — | 変更後の形が適切だと言える根拠。外部の一次情報・実測・利用者の指示の原文のどれか。設計文書のセクションと承認資料の行に書き、無ければ「無し（理由）」。MVV の根拠の項目とは別のもの | — | — | `plugins/ndf/skills/development-workflow/references/approval-request.md` |
| 設計に名前の出るテスト | — | 設計文書の「決定の記録」「テスト設計」「構成要素」に、バッククォートで囲んで書かれたテストファイルのパス・<パス>::<名前>・「テスト設計」の test で始まる識別子 | — | — | `plugins/ndf/skills/quality-gates/references/design-match.md` |
| 設計の決定 | — | 設計文書の「決定の記録」の 1 件（### 決定 N）。judge のステップが返す「決定」とは別の語 | — | — | `plugins/ndf/skills/development-workflow/references/project-mvv.md` |
| 外部の調査 | — | 設計の判断の前に、業界の事実上の標準・仕様、主要な製品の解き方、使える既存のライブラリとマネージドサービスを一次情報で調べ、設計文書に残す手順（#2519）。棚卸しのシーズの調査とは別のもの | — | — | `plugins/ndf/skills/design/references/external-survey.md` |
| 自前で作る決定 | — | 既存のライブラリ・サービス・標準の実装を使わず、プロジェクトの中で作ると決めた決定の記録。決定の作り方の行に「自前で作る」を含むもので見分ける（#2519） | — | — | `plugins/ndf/skills/design/references/decisions.md` |
| 確かめられなかったこと | — | 外部の調査で、公開の資料が無い・取得できなかった・上限で止めた対象と、試した手段（URL か検索の語）と理由を並べた設計文書の欄（#2519） | — | — | `plugins/ndf/skills/design/references/external-survey.md` |
| 作り方 | — | 設計文書の決定の記録の中の 1 行。その決定が機能をどう得るか（自前で作る / ライブラリやサービスを使う / 標準に倣う、またはその組み合わせ）を書く（#2519） | — | — | `plugins/ndf/skills/design/references/decisions.md` |
| 比べた候補 | — | 設計文書の決定の記録の中の 1 行。外部の調査の表で比べた行の番号（STD<数> / PRD<数> / LIB<数>）を並べる（#2519） | — | — | `plugins/ndf/skills/design/references/decisions.md` |
| 承認済みのコミット | — | 設計の承認を問うた時点の設計 Pull Request の先頭のコミット。承認した設計のマージはこの HEAD のときだけ行う | 承認した head、承認した先端 | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-workflow-unit-and-gates.md` |
| マージの結果 | — | 承認した設計 Pull Request をマージ先へマージする 1 回の試みの結果。マージした・マージ済み・HEAD が動いた・マーカーが無い・検査が緑でない・衝突・マージ先が本番・失敗のどれか | — | — | `docs/ndf/detail/external-services.md` |
| 扱い | — | 設計の結果の列。Issue ごとに `実装する` / `マージする` / `閉じる` のどれかを書く | — | — | `docs/ndf/detail/queue.md` |
| 統合先 | — | 設計の結果の列。扱いが `マージする` の Issue を、どの Issue の実装へ含めるかを Issue の番号で書く | — | — | `plugins/ndf/skills/worktree/references/ndf-settings.md` |
| 触るファイル | — | 設計の結果の列。扱いが `実装する` の Issue が変えるファイルの一覧。実装のプランの触る範囲になる | — | — | `docs/ndf/detail/run.md` |
| 食い違い | — | 同じ Issue について、2 本の設計文書が違う設計の結果（扱い・統合先・触るファイルのどれか）を書いていること。設計の結果のステージは食い違いを見つけると止まり、人へ戻す | — | — | `docs/ndf/detail/settings.md` |
| 分割した文書 | — | 1 つの Issue の設計を複数ファイルに分けたときの、先頭以外の設計文書（`design-<名前>.md`） | — | — | `plugins/ndf/skills/design/references/deliverables.md` |
| セルの形の誤り | — | 設計の結果の「実装する」の行の触るファイルのセルが、定めた書式から外れていること。設計の結果のステージが止まる | — | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-design-results-docs-and-cell-format.md` |
| 詳細設計 | — | 設計の後に置く工程と、その成果物。ファイル配置・クラスと関数の構造・関数ごとの責務と異常系の処理を、実装の前に決める | — | — | `plugins/ndf/skills/design/references/detailed-design.md` |
| 異常系の処理 | — | 関数ごとに起こりうる失敗と、その検出の場所・扱い・利用者に見える出力・後始末。詳細設計が決める | — | — | `plugins/ndf/skills/design/references/detailed-design.md` |
| 汎用性の後退 | — | NDF の変更の後に、代表のリポジトリの種類のどれかを NDF で扱えなくなること。その種類に必要な選択肢（運用・リリースの形・テストのツール・CI など）を、代わりの形なしに無くすことで起きる。値の改名・作り直し・既定の変更・代わりの形のある値の削除は当たらない | — | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-design-representative-repos.md` |
| サポートする選択肢 | — | 設定で選べる値（supported options）。リリース方式の値・delivery の種類・リリースの形など。汎用性の後退は、ある種類に必要なサポートする選択肢を代わりの形なしに無くすことで起きる | — | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-design-representative-repos.md` |
| 代表のリポジトリの種類 | — | NDF が扱えることを保つリポジトリの種類。代表のリポジトリの設定の kinds に名前で書く（ai-plugins では Web サービス・モバイルアプリ・業務文書だけ） | — | — | `plugins/ndf/skills/development-workflow/references/project-analysis.md` |
| 代表のリポジトリ | — | 代表のリポジトリの種類ごとに、設計の振る舞いを確かめるために選ぶ、このリポジトリの作るものを使う側のリポジトリ（実物か、設定を仮に置いたもの） | — | — | `plugins/ndf/skills/design/references/design-writing.md` |
| 横断の関心事 | — | どの機能の設計でも落としやすい、複数の構成要素にまたがる決めごと（国際化の基盤・アクセシビリティ・冪等と排他・失敗の応答の形・時刻帯と通貨・テストデータ）。設計書の同じ名前のセクションで 1 行ずつ確かめ、当たらない行は「当たらない」と理由を書く | — | — | `plugins/ndf/skills/design/references/design-writing.md` |
| 層（詳細設計） | `layers` | 詳細設計の表で、ファイルと関数を役割で分ける区分。既定は API・アプリケーション・ドメイン・インフラで、.ndf/design.json の layers で名前を差し替える | — | — | `plugins/ndf/skills/design/references/detailed-design.md` |
| 代表のリポジトリの設定 | — | .ndf/design.json の representative_repos。代表のリポジトリの種類の一覧・表を求めるパス・扱えなくなる種類があるときに名指すレッドラインの番号を持つ。置いたリポジトリで、触るファイルがそのパスに当たる設計だけに設計の検査が振る舞いの表を求める | — | — | `plugins/ndf/skills/design/references/design-writing.md` |
| このリポジトリだけの事情 | — | 設計を書くリポジトリの運用で決めた値。作るものの既定や振る舞いへ入れず、そのリポジトリの .ndf/ の設定に置く。ai-plugins では「ai-plugins だけの事情」と書く | — | — | `plugins/ndf/skills/design/references/design-writing.md` |
| ai-plugins だけの事情 | — | ai-plugins の運用で決めた値（ブランチの運用・リリースの形・マーケットプレイスの名前など）。NDF の既定や振る舞いへ入れず、ai-plugins の .ndf/ の設定に置く | — | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-design-representative-repos.md` |
| 製品の約束 | — | NDF が利用者の多様なリポジトリへ約束する価値。ai-plugins の MVV の Value 1〜14 と Vision が持つ | — | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-design-representative-repos.md` |
| 設計の検査 | — | 設計文書を書いた後に走らせる、言語モデルを呼ばない決まった検査（ndf records design check。設計・詳細設計・文書レビューのプランのステップ design-check） | — | — | `docs/ndf/detail/backlog.md` |
| 変更の種類 | — | 要求仕様と設計書のテンプレートを選ぶ軸。新規作成・機能追加・不具合の 3 つで、文書の中心に何を置くかを決める。モードとも Issue の種類とも別の軸 | — | — | `plugins/ndf/skills/requirements-design/references/document-roles.md` |
| 今の姿 | — | 変更の前に、その機能が何のためにあり今どう動いているかを、初めて見る読み手向けに短く書いたもの。要求仕様と設計書の最初に置き、SSOT へのリンクを添える。新規作成では今はどうしているかを書く | — | — | `docs/ndf/detail/playwright-kit.md` |
| 文書の役割の表 | — | 要求仕様・設計書・詳細設計書・実装計画・開発計画ごとの読み手・読み手が下す判断・読み方・セクションの順序と、変更の種類ごとに中心に置くセクションを並べた表。各テンプレートはこの表の順序でセクションを並べる | — | — | `plugins/ndf/skills/requirements-design/SKILL.md` |
| リファクタリングの時機 | — | リファクタリングを置く 3 つの時機。実装の前（準備のリファクタリング）・実装の中（TDD のリファクタリングのステップ）・スプリントの終わり（ユニットをまたぐ cross-refactoring）。実装計画の欄の名前 | — | — | `plugins/ndf/skills/requirements-design/references/document-roles.md` |
| 文書を省く条件 | — | standard の変更で、文書 × 変更の種類ごとに文書を省いてよい条件。Issue の数・公開インタフェースに触れるか・触るファイルの数・新設する関数とシグネチャを変える関数の数で決まる | — | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-development-document-roles.md` |
| 触るシンボル | `touch_symbol` | 設計の結果の触るファイルのセルに `<パス>::<名前>` で書く、ファイルの中の関数・クラス・メソッドの名前。同じファイルでも触るシンボルが交わらない実装のプランは同時に流れる | — | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-touch-symbols-and-unit-conflict.md` |
| 画面モック | — | 画面を変える設計の成果物。画面と状態ごとの静的な HTML と、それを画面の幅ごとに撮った PNG。Issue のディレクトリの mock/ に置き、設計書の「画面モック」のセクションが画像を指す | — | — | `plugins/ndf/skills/design/references/screen-mock.md` |
| 画面モックの検査 | `screen_mock` | 画面モックの不足を設計承認ゲートの前に調べて止める検査（ndf records design mock）。.ndf/design.json の screen_mock を置いたリポジトリでだけ働く | — | — | `plugins/ndf/skills/design/references/screen-mock.md` |
| アーキテクチャ設計書 | — | プロジェクト全体の形を、目標から ADR までの 14 のセクションと読む順で残す文書。Issue ごとの設計文書の前に、触る領域に当たるセクションを読む | — | — | `plugins/ndf/skills/design/references/architecture-document.md` |
| ADR | — | アーキテクチャ設計書の形と違う形を選んだ決定か、未決の質問を決めた決定の記録。状況・決定・採らなかった案を末尾に追記し、設計 Pull Request に載せる。Issue の中だけの決定は設計の決定 | — | — | `plugins/ndf/skills/design/references/architecture-document.md` |
| 未決の質問 | — | アーキテクチャ設計書のセクションの 1 つ。全体の形のうちまだ決めていないことと、決める時期。決めたら ADR に残す | — | — | `plugins/ndf/skills/design/references/architecture-document.md` |
| IaC への申し送り | — | IaC が別のリポジトリにあるときに、アプリの設計書から IaC の側へ、足してほしい資源・値と条件・アプリが受け取る値・必要な時期を渡す表。行ごとに IaC のリポジトリの Issue か PR を結ぶ | — | — | `plugins/ndf/skills/design/references/infrastructure.md` |
| 脅威の洗い出し | — | 設計書の「セキュリティ」のセクションの表。守る資産とエントリポイントの組ごとに、STRIDE の 6 区分のうち当たる脅威と対策を書く。cross-review の脅威の範囲とは別 | — | — | `plugins/ndf/skills/design/references/security.md` |
| 操作の記録 | — | 誰が（委任を受けたエージェントを含む）・いつ・どの経路で・何を・どの対象に行ったかを残す、追記だけの記録。個人情報と秘密情報の値は書かない。調べるためのログとは分ける | — | — | `plugins/ndf/skills/design/references/security.md` |
| 障害対応の手順書 | — | 監視の通知を受けた人が最初に開く、確かめ方と対応を書いた文書（runbook）。既定の保存先は docs/runbooks/ | — | — | `plugins/ndf/skills/design/references/operations.md` |
| 本番を使い始める条件 | — | 新しい構成要素や機能を本番で使い始める前に満たすことと、その確かめ方を並べた、設計書の「運用」のセクションの表 | — | — | `plugins/ndf/skills/design/references/operations.md` |
