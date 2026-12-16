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
```

- リクエストが Issue になっていなければ、要点だけの短い Issue を起票してから打つ
- 長く動くので `ndf run` は Bash の `run_in_background` で打ち、完了の通知を待つ。結果には、Issue ごとのマージした PR か、止まった工程と理由が載る。止まったら理由を利用者に伝え、直せるものは直して同じコマンドを打つと続きから進む
- **使用量はトークンの量で報告する。** 結果の `used`（例: `1.8M トークン（ほかにキャッシュの読み取り 42M）`）か `tokens` を写し、`usd` は API の単価で換算した額なので、サブスクリプション（Max などの月額のコントラクト）のアカウントではドルで報告しない。ドルは、従量の接続（API キー・Bedrock）で払った `usd_metered` があるときだけ添える
- **承認で止まったら（結果の `waiting`）、`approval` の材料と PR の URL を見せて `AskUserQuestion` で聞く（人のいない実行では聞かず、[asking.md](references/asking.md) の「人のいない実行」のとおりに終える）。** 利用者が回答した後にだけ `ndf run <番号> --approve`（却下は `--reject <理由>`）を打つ。`on_github` があれば、GitHub での人のマージかレビューの承認を待ち、済んだら同じコマンドを打つ。`ndf supervisor` の承認は `ndf supervisor --ask "#<番号> を承認する"` で渡す
- バージョンを出すのは `ndf run --release <patch|minor|major>` で、Issue の番号と一緒に渡せばマージの後に出す。版上げの PR の承認は `ndf run --release <幅> --approve` で渡す
- `ndf supervisor` を打った会話が計画の窓口になる。中継の下（環境変数 `NDF_RELAY_REWAKE` が `1`）の窓口の会話では、会話が止まるたびに Stop の hook が `ndf supervisor --wait` を張り、事象か約 30 分で `【ndf-queue】` で始まる起床の文に結果を載せて会話を起床させる。**`--wait` を自分では張らず、起床のたびに要約を利用者へ短く報告する**
- 中継の外では、`ndf supervisor --detach` の後に結果の `next`（`ndf supervisor --wait`）を Bash の `run_in_background`（`timeout` は 2400000）で打つ。知らせる事象が出るか約 30 分で戻るので、**戻るたびに要約を利用者へ短く報告し、結果の `next` を同じ形で実行する**。`next` が無ければスーパーバイザーが居ないので、利用者へ伝えて回し直す
- スクリプトが求める承認のほかに人へ聞くのは、検証用の環境の外に残る取り返しのつかない操作の直前だけである

## `ndf run` が扱わない作業

| 作業 | 進め方 |
| --- | --- |
| コードも文書も変えず、外部の系の状態だけを変える（権限や保護の規則の設定・データの投入など） | `release` の [operation-run.md](../release/references/operation-run.md)。実行の前に承認を得る |
| リポジトリの外にいる人へ渡すビジネス文書（提案資料・稟議書など） | `document-drafting` の [document-types.md](../document-drafting/references/document-types.md) でタイプを決めて書く |
| GitHub Issues でない課題管理ツール（Redmine など） | `backlog-refinement` の [issue-trackers.md](../backlog-refinement/references/issue-trackers.md) |

## 参照

- [references/asking.md](references/asking.md) — 人へ聞くことと AI が決めることの分け方、人のいない実行
- [references/approval-request.md](references/approval-request.md) — 承認を求めるときに見せるもの
- [references/waiting.md](references/waiting.md) — バックグラウンドの待ち方
- [references/handoff.md](references/handoff.md)・[references/context-window.md](references/context-window.md) — 会話を切って引き継ぐとき
- [references/relay.md](references/relay.md) — 会話とアカウントの切り替えを任せるラッパー（中継）
- [references/project-analysis.md](references/project-analysis.md) — `.ndf/project.json` の解析と書き出し
- [references/project-mvv.md](references/project-mvv.md) — プロジェクト MVV の読み方
