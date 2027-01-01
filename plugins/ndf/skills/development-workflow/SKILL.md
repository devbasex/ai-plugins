---
name: development-workflow
description: "Take issues from code to merge and release with ndf run / ndf supervisor, in any repository phase and branch strategy. Use when starting or continuing development work（Issue を進めて・開発を始める・工程の振り分け）."
---

# 開発ワークフローの振り分け

**開発は、リポジトリのフェーズ（`.ndf/project.json` の `phase`）とブランチ戦略によらず、`ndf run` か `ndf supervisor` で進める。**
この Skill の仕事は、Issue の番号を決めてコマンドを打ち、承認の質問を利用者へ渡し、結果を報告することである。モード・工程・承認の要否はスクリプトが Issue と設定から決めるので、会話では判定しない。

```bash
ndf run 5741 5742 --concurrency 5   # 決まった Issue を、作業場所 → コード → 検査 → PR → CI とマージ → 片付け まで進める
ndf supervisor --detach                  # 開いている Issue から選んで、キューを流し続ける
ndf run --fix fix/button-gap --body-file story.md   # 起票せずに即時修正する（下の「即時修正」）
```

- リクエストが Issue になっていなければ、**先に下の「即時修正」の条件を見る。** 満たせば起票せずに `ndf run --fix` で進め、満たさなければ要点だけの短い Issue を起票してから打つ
- 長く動くので `ndf run` は Bash の `run_in_background` で打ち、完了の通知を待つ。結果には、Issue ごとのマージした PR か、止まった工程と理由が載る。止まったら理由を利用者に伝え、直せるものは直して同じコマンドを打つと続きから進む
- **使用量はトークンの量で報告する。** 結果の `used`（例: `1.8M トークン（ほかにキャッシュの読み取り 42M）`）か `tokens` を写し、`usd` は API の単価で換算した額なので、サブスクリプション（Max などの月額のコントラクト）のアカウントではドルで報告しない。ドルは、従量の接続（API キー・Bedrock）で払った `usd_metered` があるときだけ添える
- **承認で止まったら（結果の `waiting`）、`approval` の材料と PR の URL を見せて `AskUserQuestion` で聞く（人のいない実行では聞かず、[asking.md](references/asking.md) の「人のいない実行」のとおりに終える）。** 利用者が回答した後にだけ `ndf run <番号> --approve`（却下は `--reject <理由>`）を打つ。`on_github` があれば、GitHub での人のマージかレビューの承認を待ち、済んだら同じコマンドを打つ。`ndf supervisor` の承認は `ndf supervisor --ask "#<番号> を承認する" --source person` で渡す
- バージョンを出すのは `ndf run --release <patch|minor|major>` で、Issue の番号と一緒に渡せばマージの後に出す。版上げの PR の承認は `ndf run --release <幅> --approve` で渡す
- `ndf supervisor` を打った会話が計画の窓口になる。中継の下（環境変数 `NDF_RELAY_REWAKE` が `1`）の窓口の会話では、会話が止まるたびに Stop の hook が `ndf supervisor --wait` を張り、急ぐ事象か、約 30 分ためた急がない事象で `【ndf-queue】` で始まる起床の文に結果を載せて会話を起床させる。**`--wait` を自分では張らず、起床のたびに要約を利用者へ短く報告する**
- **人の回答が届いたら、ほかの作業より先に、だれ（次に対応する役）が・いつ受け取り・何をするかを会話で利用者へ報告する。** 知らせは `--wait` の `human_answered`・`operation_answered`、`ndf ask wait` の結果、hook の案内のどれかで 1 件につき 1 回届き、質問・対象・回答の全文・回答した人・時刻・次に対応する役を持つ。すぐに始まらないなら、何を待っているかを書く。反映できなかった回答は、その理由も伝える。回答が複数なら 1 件ずつ書く。会話で直に聞いた回答（`AskUserQuestion`）も同じに報告する
- 中継の外では、`ndf supervisor --detach` の後に結果の `next`（`ndf supervisor --wait`）を Bash の `run_in_background`（`timeout` は 2400000）で打つ。急ぐ事象が出るか、急がない事象を約 30 分ためると戻るので、**戻るたびに要約を利用者へ短く報告し、結果の `next` を同じ形で実行する**。知らせるものが無い間は戻らないので、`timeout` で止められたら、報告せずに同じコマンドをもう一度実行する。`next` が無ければスーパーバイザーが居ないので、利用者へ伝えて回し直す
- **オーガナイザーの目録は [organizer-commands.json](organizer-commands.json) が持つ。** 何のときに・何を打つか・打たない場面の表で、セッションの始めに hook が `【ndf-organizer】` で始まる文で会話へ入れる。承認ゲート・レフェリーの対処の頼み・人の作業（`human:`）・NDF の新しいバージョンが `ndf supervisor` の結果に出ると、hook が使うコマンドを同じ頭で 1 行ずつ添えるので、その行のコマンドを使う。プロジェクトとフロントに固有の手段は設定 `organizer.commands` で足す
- **管理先が Redmine のリポジトリでは、Redmine のチケットは `#R番号`（例: `#R12`）と書き、`#番号` だけで書かない。** `#番号` は GitHub の Pull Request の番号にだけ使う。利用者への報告・要望の文・コミット・Pull Request の本文のどれも同じである
- **人の文をもとに Issue を起票するか本文へ追記したら、本文に `人の指示（<時刻>）: <もとの文>` の 1 行を書く**（時刻は `date -Iminutes` の値）。`ndf supervisor` がこの行と `--ask` の `--source person` を人の指示と読み、同じテーマの残りをまとめて前へ上げる。自分の判断で起票・追記したときは書かない
- **設計書か画面モックを先に作るかは、起票のときに `design` の [design-first.md](../design/references/design-first.md) で決め、本文に書く。** 書かなければ `ndf run` が着手のときに同じ文書で判定する。先に作る Issue は、`ndf run` が設計だけの PR を出し、設計の承認を得てから実装する
- **流れている Issue への決定は、コメントでなく Issue の本文に先に書く。** `ndf run` はコメントを読まず、本文だけを PR を出す直前とマージの直前に読み直し、人が書いた所が変わっていれば実装の工程へ戻る（承認の済んだ実行は戻さず知らせる）。着手を待たせるときは、本文の `## 着手の条件` に `human:` か `decide:` の行を足したうえで、`ndf run --stop <番号>` で実行も止める（足した行だけでは、PR とマージの前まで工程が進む）
- スクリプトが求める承認のほかに人へ聞くのは、検証用の環境の外に残る取り返しのつかない操作の直前だけである

## 即時修正

例: 画面のボタンが 1 行ずれ、原因が CSS の余白の 1 行と分かり、直すと揃うことも確かめた。起票して順番を待つより、直して出すほうが速い。

**次の 4 つをすべて満たす不具合は、起票せずに即時修正する。** 行数では決めない。条件の SSOT はここで、`out-of-scope` もここを指す。

1. 原因が特定できている。再現するテストを先に書く（書けなければ再現の手順を PR の本文に書く）
2. 既存のコントラクト（引数と出力の形・設定・hook の入出力）を壊さない。後方互換の追加はよい
3. 既存の方針の範囲に収まる。方針・既定値・閾値そのものを変えるなら Issue にする
4. revert 1 回で戻せる

会話の役割の決まり（調査と起票だけ、など）より先にこの条件を見る。利用者が起票を明示に求めたときだけ、満たしていても起票する。

進め方:

1. 直しのブランチを切って直し、テストとともにコミットする（検査は `ndf run` が流す）
2. 経緯を PR の本文のファイルに書く。見出し「何が起きたか」「原因」「確かめたこと」は必ず置き、テストを差分に含められなければ「再現手順」も置く。足りなければ `ndf run` が PR を出さずに止まる
3. `ndf run --fix <ブランチ> --body-file <ファイル>` を Bash の `run_in_background` で打つ。PR を出し、検査・CI・マージ・片付けまで進める。記録の番号は PR の番号なので、続き・承認の回答（`--approve`）・`--status`・`--stop` には PR の番号を渡す
4. 承認が必要なリポジトリでは、Issue と同じく本番へのマージの前に承認で止まる（上の「承認で止まったら」のとおりに聞く）
5. 途中で条件を外れると分かったら、`ndf run <PR の番号> --to-issue <理由>` で Issue へ切り替える。経緯を本文に写して起票し、直しのコミットを Issue の作業ブランチへ引き継いで PR を閉じる。続きは `ndf run <Issue の番号>`

即時修正の PR は本文の先頭のマーカーで探せる（`"ndf run --fix" in:body`）。マージの順番は `ndf supervisor` が流す Issue の作業と同じ列に並ぶので、変えたファイルが重なれば先の PR のマージを待つ。

## `ndf run` が扱わない作業

| 作業 | 進め方 |
| --- | --- |
| 運用の Issue（ラベル `ndf: operation`。ストアへの登録・外部のサービスの設定など）。順番が来ると計画が `handed` で渡す | [operation-issue.md](references/operation-issue.md)。人の手順を減らしてまとめ、検証リクエストで頼む |
| 受け入れテスト（リリースの後に残る、人にしかできない確認）を始めるよう頼まれた | [acceptance-test.md](references/acceptance-test.md)。AI でできる手順を先に全部進め、人の番を検証リクエストで渡す |
| コードも文書も変えず、外部の系の状態だけを変える（権限や保護の規則の設定・データの投入など） | `release` の [operation-run.md](../release/references/operation-run.md)。実行の前に承認を得る |
| リポジトリの外にいる人へ渡すビジネス文書（提案資料・稟議書など） | `document-drafting` の [document-types.md](../document-drafting/references/document-types.md) でタイプを決めて書く |
| GitHub Issues でない課題管理ツール（Redmine など） | `backlog-refinement` の [issue-trackers.md](../backlog-refinement/references/issue-trackers.md) |

## 参照

- [references/operation-issue.md](references/operation-issue.md) — 運用の Issue を受け取ってから閉じるまで
- [references/acceptance-test.md](references/acceptance-test.md) — 受け入れテスト（リリースの後に残る `human:` の行）を頼まれたときの進め方と、`human:` の行の書き方
- [references/asking.md](references/asking.md) — 人へ聞くことと AI が決めることの分け方、人のいない実行
- [references/approval-request.md](references/approval-request.md) — 承認を求めるときに見せるもの
- [references/waiting.md](references/waiting.md) — バックグラウンドの待ち方
- [references/handoff.md](references/handoff.md)・[references/context-window.md](references/context-window.md) — 会話を切って引き継ぐとき
- [references/session-transfer.md](references/session-transfer.md) — 動いている計画の Issue を、別のセッション・別の PC へ渡すとき
- [references/relay.md](references/relay.md) — 会話とアカウントの切り替えを任せるラッパー（中継）
- [references/dependency-notice.md](references/dependency-notice.md) — サブリポジトリの更新をメインへ知らせるワークフローの置き方とトークン
- [references/project-analysis.md](references/project-analysis.md) — `.ndf/project.json` の解析と書き出し
- [references/project-mvv.md](references/project-mvv.md) — プロジェクト MVV の読み方
