# 開発ワークフローの用語集

`development-workflow` と、そこから呼ぶ Skill・スクリプトで使う語を集める。**定義は各語の SSOT が持ち、
この文書は 1 行の要約と SSOT への案内だけを持つ。** 食い違ったときは SSOT を正とする。

**1 語には 1 つの意味だけを持たせる。** 語を足すときは、下の「語を足すときの規則」に従う。

## 進行の単位

| 語 | 意味 | 英語や識別子 | SSOT |
| --- | --- | --- | --- |
| 工程 | `ndf run` が 1 件の Issue を通す手順の 1 つ。要求・設計・実装・レビュー・リリースなど | `contracts/workflow/run/<モード>.json` の行 | [../SKILL.md](../SKILL.md) |
| セッション | ラッパーが起動する claude の 1 回の起動（1 つの会話）。番号を付けて「セッション 4」と呼ぶ。ndf-next のブロックで次のセッションへ切り替わる | セッションの境の行 `── ndf-relay: セグメント 2 ──`、`log.jsonl` の `section` | [relay.md](relay.md) |
| context window | 1 回の会話が保持する文脈の全体と、その量 | 判断開始の値（既定 300,000）・運用上限（既定 350,000。`NDF_CONTEXT_LIMIT`） | [context-window.md](context-window.md) の「用語」と「運用上限で hook が止める」 |
| カットポイント | context window を切ってよい時点 | — | [context-window.md](context-window.md) の「切ってよい点」 |

## 役割

| 語 | 意味 | 英語や識別子 | SSOT |
| --- | --- | --- | --- |
| ラッパー | 利用者の `claude` を包んで常駐し、ndf-next のブロックを拾って `/exit`・プラグインの更新・次のセッションの起動を行う（Claude Code だけ） | `ndf relay run`、`/ndf:install-wrapper`、`NDF_RELAY_DIR` | [relay.md](relay.md) |
| 実装担当 | `cross-refactoring` で、リファクタリング計画・テスト追加・実装・修正・最終ゲート修正を通して担う 1 ランタイム | `--implementer` | [cross-refactoring](../../cross-refactoring/SKILL.md) の「この Skill で使う語」 |

## 進め方と判定

| 語 | 意味 | 英語や識別子 | SSOT |
| --- | --- | --- | --- |
| 区分 | `backlog-refinement` が課題ごとに決める 8 つ（そのまま・追記が要る・書き直しが要る・閉じてよい・やらない・重複・ルートコーズ・要判断） | `plan.json` の `verdict` | [backlog-refinement](../../backlog-refinement/SKILL.md) の「用語」 |

## 承認ゲートと承認

| 語 | 意味 | 英語や識別子 | SSOT |
| --- | --- | --- | --- |
| 承認ゲート | 人手の承認を求める点。取り消せない操作の前の 2 つだけで、増やさない | 結果 JSON の `status: gate`、終了コード 10〜19 | [approval-request.md](approval-request.md) |
| 承認資料 | 承認を求めるときに示すもの。対象を開くためのものと、承認の判断に使うものの 2 層を持つ | 結果 JSON の `presentation_path`、`issues/approval-<plugin>-v<正式版>.md`（承認資料のコピー） | [approval-request.md](approval-request.md) |

## リリース

| 語 | 意味 | 英語や識別子 | SSOT |
| --- | --- | --- | --- |
| 開発版 | ベースブランチに載るチャネルと、そこへ出す接尾辞付きのバージョン。マージされた変更がそのまま載る。手動反映の本番系の形では、`production: false` の行（検証の環境）へ届くことも開発版に当たる | `<バージョン>-dev.<n>` | [release](../../release/SKILL.md) の「リリース種別」 |
| 本番 | 利用者が現に使っているチャネル・環境・外部サービス（本番系）。プラグインのリリースでは本番のブランチ | ブランチ戦略の設定の `branches.production`、`--channel prod` | [release の Skill](../../release/SKILL.md) |
| 正式版 | 本番チャネルへ出す、接尾辞の無いバージョン。出したらリリースタグを打つ | タグ `<plugin>--v<バージョン>` | [release](../../release/SKILL.md) の「リリース種別」 |
| 開発版のデプロイ | 開発版と分かる版数での公開か、検証環境への反映。提示して進めてよい | — | [release](../../release/SKILL.md) の「リリース種別」 |
| リリース完了の確認 | 公開が済んだことを、リリース先の状態から読み取れる値 | `release` の結果 JSON の `items[]` | [completion-check.md](../../release/references/completion-check.md) の「用語」 |
| スタックしたチェック | 実行が終わったのに pending のまま残った CI のチェック。1 度だけ再実行し、再び残れば止まる | `ndf ci watch`、`items` の `rerun` / `stuck` | [merged](../../merged/SKILL.md) の `merge-when-green` |
| コピー | 元のファイルをそのまま別の場所へ置いたもの。承認資料の `issues/approval-*.md`。以前の NDF が置いたラッパーの起動の部品の複製は、片付けが消す | `issues/approval-*.md` | [relay.md](relay.md) の「始め方」 |
| 抜粋 | 呼ぶ側が要る部分だけを Skill の本文から取り出したもの | `EXCERPTS.md` | [EXCERPTS.md](../../EXCERPTS.md) |
| リリースコマンド | リポジトリが `.ndf/release.json`（リリースの設定）に書き、`release` がリリース種別に合わせて走らせる 1 つのコマンド | `steps[]`、出力の `コマンド: <name> → <終了コード>` | [release-steps.md](../../release/references/release-steps.md) |

## 検査とテスト

| 語 | 意味 | 英語や識別子 | SSOT |
| --- | --- | --- | --- |
| チェック | 機械が合否を返すもの。CI のジョブと、`ndf` のサブコマンド（`ndf check` など） | CI の checks、結果 JSON の `status` | [merged](../../merged/SKILL.md) の `merge-when-green`、[commands.md](../../../docs/contracts/commands.md) |
| 収束ループ | 新しい指摘が出なくなるまで回すレビューと修正。リファクタリング・コードレビュー・ドキュメントレビューが持つ | — | [cross-review](../../cross-review/SKILL.md)、[cross-refactoring](../../cross-refactoring/SKILL.md) |
| 手順 | 1 つの Skill の中で順に通す作業の単位。`cross-refactoring` の提案・リファクタリング計画・テスト追加・実装・検証/修正、`document-rebuild` の決める（文書形式・文書の目的・言語）・測る・組み直す・整える・測り直す | — | [cross-refactoring](../../cross-refactoring/SKILL.md)、[document-rebuild](../../document-rebuild/SKILL.md) |
| リファクタリング計画 | `cross-refactoring` が採る改善項目を決め、見送った提案と理由を残す出力 | — | [cross-refactoring](../../cross-refactoring/SKILL.md) の「この Skill で使う語」 |
| バッファ | `cross-refactoring` の見積りで、想定最大時間から経過を引いた後に残しておく時間 | 「想定最大時間 − 経過 − バッファ」 | [cross-refactoring](../../cross-refactoring/SKILL.md) の「この Skill で使う語」 |
| 完了判定 | コマンドの証跡で完了を判定する工程。スクラムの完了の定義に当たる | `/ndf:quality-gates` | [quality-gates](../../quality-gates/SKILL.md) |
| ラウンドテスト | `cross-refactoring` の `round-only` で、項目ごとにそのまま走らせるコマンド（`{paths}` を含まない `--round-test`、または `scope_command` の無い suite の `command`。suite ごとに別のシェルで 1 本ずつ走らせる） | `--round-test`、`round_test` | [cross-refactoring](../../cross-refactoring/SKILL.md) の「引数」 |
| 範囲テストのテンプレート | `{paths}` を引用の外の 1 字句として含むテストのコマンド（設定の `scope_command` か、`{paths}` を含む引数）。`{paths}` をシェルの引用で守った対象の並びへ置き換え、シェルで走らせる | `scope_command` | [project-analysis.md](project-analysis.md) の P2 |
| suite の種別 | テストの設定の suite がテスト（`test`）か静的解析（`lint`。整形の検査を含む）か。書かなければテスト。テストの suite の範囲は対象のテスト、静的解析の suite の範囲は変更したファイルのうち `paths` に当たるもの | `.ndf/project.json` の `test.suites[].kind`、引数 `--test-kind` | [project-analysis.md](project-analysis.md) の P2 |
| 起動の失敗 | テストのコマンドのプロセスを起動できない、またはシェルが終了コード 126 / 127 を返したこと。テストが落ちたこととは別に扱い、その時点で止まる | `launch_failed`、`launch_failure` | [cross-refactoring](../../cross-refactoring/SKILL.md) の「この Skill で使う語」 |
| JUnit の保存先 | テストのコマンドが JUnit XML を書くファイルの、作業ディレクトリからの相対パス（設定の `suites[].junit`）。NDF はコマンドへ引数を足さず、このファイルから落ちたテストの ID を読む | `junit` | [project-analysis.md](project-analysis.md) の P2 |
| 危険フラグ | `cross-refactoring` で、範囲テストでは覆えない変更（D1〜D5）。立てば全体テストを 1 度走らせる | D1〜D5 | [cross-refactoring](../../cross-refactoring/SKILL.md) の「この Skill で使う語」 |
| グレード | `cross-refactoring` が候補ごとに付ける適用の価値（high / medium / low）。改善項目の順位の最初のキー | `tier` | [cross-refactoring](../../cross-refactoring/SKILL.md) の「この Skill で使う語」 |
| コメントのスナップショット | `cross-review` が取る既存コメントの一覧。2 ラウンド目以降は取り直す | — | [cross-review](../../cross-review/SKILL.md) |
| 指摘ファイル | レビューする者（`cross-review` の担当・`pr-review` の LLM か外部 AI）が書く、指摘の全件と総評のファイル。投稿は書いた者でなく、読む側のスクリプトが行う | `<席>-review-pr<番号>-round<R>-payload.json`、`pr-review` の `findings.json` | [cross-review](../../cross-review/SKILL.md)、[pr-review](../../pr-review/SKILL.md) |
| 用語チェック | プロジェクトの用語集の形と、文書の追加した行の廃止した語・未登録の語を見るチェック。LLM を使わない | `ndf records glossary render --check` | [glossary-format.md](../../requirements-design/references/glossary-format.md) |
| モデルレビュー | 設計 Pull Request のレビューの 1 ラウンド目。ドメインモデルのセクションと用語集の差分だけを見る。承認されても抜けない | 状態ファイルの `rounds[].stage: "model"` | `ndf.domains.crossreview.scope_decide` |
| 詳細レビュー | 設計 Pull Request のレビューの 2 ラウンド目以降。確定したモデルを前提に残りのセクションを見る | 状態ファイルの `rounds[].stage: "detail"` | `ndf.domains.crossreview.scope_decide` |

## 記録と状態

| 語 | 意味 | 英語や識別子 | SSOT |
| --- | --- | --- | --- |
| 引継ぎの履歴 | 引継ぎ文書の本体から終わった項目を移す文書。本体と同じ場所に置く | `<名>-history.md`、`ndf records handoff check --trim` | [handoff.md](handoff.md) の「作る・更新する」 |
| ndf-next | 次のセッションの最初の入力を置く、情報文字列が `ndf-next` のコードブロック。最後の応答に 1 つだけ置く | フェンスの情報文字列 `ndf-next` | [context-window.md](context-window.md) の「新しい会話で戻す」 |
| シグナルファイル | ラッパーが動きを決めるために読むファイル。Stop hook が最後の応答の ndf-next のブロックをコピーした `next.json`、ラッパーに次のセッションを起動させない `stop`、バックグラウンドの作業の記録など | `next.json`、`stop`、`busy-<起動の ID>.json`、hook の guard `relay-marker`・`relay-busy` | [relay.md](relay.md) の「承認ゲートを越えない守り」 |
| バックグラウンドの作業 | Claude Code が会話の外で動かし、終わると会話へ知らせるもの。止めると成果を失う作業と、待つだけで止めてよい監視に分かれる | Stop の入力の `background_tasks` | [relay-background.md](relay-background.md) の「作業と監視を見分ける」 |
| バックグラウンドの作業の記録 | ラッパーが起動した claude（子）ごとに、残っている作業と監視の件数を書くファイル。子の会話の hook が書き、ラッパーが読む | `busy-<起動の ID>.json` | [relay-background.md](relay-background.md) の「起動ごとの記録」 |
| アナウンス | ndf-next のブロックの直前にそのまま置く 1 文。1 行目がラッパーの内か外かを示す | `ndf relay notice`（1 行目 `relay` / `outside`、2 行目がアナウンス） | [context-window.md](context-window.md) の「新しい会話で戻す」 |
| アイドル | シグナルファイル・会話の記録・利用者の入力が動かない秒数。この秒数がたつまでラッパーは `/exit` を入力しない | `NDF_RELAY_QUIET`（既定 5） | [relay.md](relay.md) の「上限」 |
| パススルー | ラッパーを挟まず、本物の claude をそのまま起動すること | `NDF_RELAY=0`、`claude -p` | [relay.md](relay.md) の「ラッパーを挟まない起動」 |
| 結果 JSON | 手順のスクリプトが返す 1 行の JSON。`status` で読む | `status` は ok / gate / stopped | [result.py](../../../src/ndf/contracts/result.py) |

## 作業場所と経路

| 語 | 意味 | 英語や識別子 | SSOT |
| --- | --- | --- | --- |
| worktree | 開発の変更を行う git worktree。課題ごとに 1 つ切る | `.worktrees/<ブランチ名>`、`/ndf:worktree` | [worktree](../../worktree/SKILL.md) |
| メインディレクトリ | リポジトリを clone したディレクトリ。`issues/` `docs/` と各ランタイムの設定は、ここで編集してよい | `git rev-parse --git-common-dir` の親 | [worktree](../../worktree/SKILL.md) の用語の表 |
| リリースブランチ | 本番チャネルへ入れる変更を集め、バージョンを上げるブランチ | `release/v<バージョン>` | [release-steps.md](../../release/references/release-steps.md) |
| 安定版と実験版 | NDF の変更の 2 つの経路。既定で働くもの（安定版）は工程どおりに、呼んだときだけ働くもの（実験版）はその場で実装して使ってから入れる | stable / experimental、ジャーナル `docs/ndf-experiments.md` | NDF のリポジトリの `AGENTS.md` の「安定版と実験版」 |
| 範囲外の課題 | この変更の受け入れ条件にも直す対象にも入らない課題。見つけたその場で issue にする | `/ndf:out-of-scope` | [out-of-scope](../../out-of-scope/SKILL.md) |
| 棚卸し | 既存の課題の本文・マイルストーン・ラベルを現状に合わせ、着手の順位を決め直すこと。スクラムのバックログリファインメントに当たる | `/ndf:backlog-refinement`、`ndf issues` | [backlog-refinement](../../backlog-refinement/SKILL.md) の「用語」 |
| 実装計画 | どの順で、どのタスクに分けて作るかと、その理由を書く文書 | 文書の一式の `plan.md` | [文書の役割の表](../../requirements-design/references/document-roles.md) |
| 確定仕様化 | 終えた Issue の下書きから決まったことを文書の一式へ写し、下書きを消す工程 | `ndf run` の工程「文書」、`ndf records spec finalize` | [ndf run の工程「文書」の指示](../../../contracts/workflow/run/docs.md) |
| 用語集の設定 | プロジェクトの用語集の保存先・形式・チェックの対象を持つファイル | `.ndf/glossary.json` | [glossary-format.md](../../requirements-design/references/glossary-format.md) |
| 要求仕様書 | Issue の報告をもとに今の姿と根本原因を調べ、要求と受け入れ条件を書く要求の正のファイル。Issue と 1 対 1 で、Issue の本文へは写さない | `issues/<番号>/requirements.md` | [requirements-design](../../requirements-design/SKILL.md) の手順 7 |
| まとめ用の Issue | 同じ要求仕様書で扱う Issue が複数あるときに起票し、本文の 1 行目 `まとめ: #<番号> …` で元の Issue を結ぶ Issue。要求仕様書はこの Issue にだけ作る | `まとめ:` の行 | [requirements-design](../../requirements-design/SKILL.md) の手順 7a |
| 振り返り | 進め方で変えることを記録し、起票の取りこぼしを拾う工程 | `/ndf:backlog-refinement`（振り返りの参照） | [backlog-refinement の retrospective.md](../../backlog-refinement/references/retrospective.md) |

## 語を足すときの規則

- **用語集の読み手であるエンジニアがふだん使う語を使う。** 選び方の SSOT は [文書の書き方・直し方の基準](../../../contracts/data/writing-criteria.md) の
  「2. 言葉を選ぶ」である。業界に定着したカタカナ語・英語（リファクタリング・ベースブランチ・worktree・パイプライン・エビデンスなど）があれば、それを採る
- **直訳の和語を、語にも意味の文にも使わない。** ステップ・鎖・束・まとまり・器・持ち場・入れ物などである
- **複合語は「の」でつながず、業界で使う形にする。** 実行条件・進捗記録のように書く
- **足す前にこの用語集と突き合わせる。** 同じ字が別の意味で載っていれば、別の語を選ぶ。業界の語が NDF の別の語と
  ぶつかるときは、複合語で分ける
- **裸の語は 1 つの意味だけに使う。** 意味を足したくなったら複合語にする（モード判定・MVV 判定・進捗記録など）。複合語は別の語として表に載せる
- **一般語はそのまま使ってよい。** 段階・手段・区切り文字のように、用語として定めていない語は対象にしない
- **足した語はこの表に 1 行を加える。** SSOT の文書は、その語の定義を持つ 1 か所に決める
- **この規則は NDF の語彙とこのリポジトリの用語集（`docs/glossary/glossary.json`）に当てる。** ほかのプロジェクトの
  用語集の語は、そのプロジェクトの領域で決める
