---
covers:
  - "plugins/ndf/src/ndf/domains/run/cross/**"
  - "plugins/ndf/src/ndf/core/converge/**"
  - "plugins/ndf/contracts/workflow/cross/**"
  - "plugins/ndf/skills/cross-review/**"
  - "plugins/ndf/skills/cross-refactoring/**"
  - "plugins/ndf/skills/pr-review/**"
  - ".ndf/review.json"
---

# 複数の AI によるレビューとリファクタリング

人が会話の中の Skill（`/ndf:cross-review`・`/ndf:cross-refactoring`）から呼ぶツールである。cross-review は PR を複数の AI に読ませ、Claude Code が指摘を直し、指摘が無くなるまで繰り返す。cross-refactoring は複数の AI に構造の改善を提案させ、Claude Code が選んで入れて PR を出す。`ndf run` からは起動しない。要求は [要求定義書](../requirements.md) の「14.」にある。

## 今の姿

| 部品 | 場所 | 役割 |
| --- | --- | --- |
| `ndf cross-review run` | `domains/run/cross/review.py` | ラウンドを回す。相手役が差分を読む → 指摘をまとめる → Claude Code が直すか見送る → 手元の検査 → コミットして PR の head へ push |
| `ndf refactor run` | `domains/run/cross/refactor.py` | マージ先の HEAD から作業場所を作り、相手役の提案から Claude Code が選んで適用し、検査を通して新しいブランチで PR を出す |
| 相手役 | `domains/run/cross/seats.py` | 席を選び、並べて読むだけで起動し、決まった形の一覧を受け取る。返さない席は外して続ける |
| 作業場所と外の操作 | `domains/run/cross/work.py` | worktree の作成と片付け・手元の検査と直し・コミット・push・`gh` |
| 指示と回答の形 | `contracts/workflow/cross/` | レビュー・直し・提案・実装の指示と、Claude Code の回答のスキーマ |
| 提案と実装のテンプレート | `skills/cross-refactoring/prompts/` | `propose.md`・`implement.md`。`ndf run` のリファクタリングの Issue も読む |
| 席の選び方と起動 | `core/converge/participants.py` | ランタイムの表と `.ndf/runtimes.json` の `allowed` から席を決め、読むだけの起動を組む |
| 同じ指摘の見分け | `core/converge/oscillation.py` | 指摘の本文の先頭を比べる形にそろえる |
| 単発のレビューと直し | `pr-review` の Skill（直しは `--fix` と `references/review-comments.md`） | PR の差分を 1 回読んで approve か変更要求を出す。付いたコメントを直して返信し、スレッドを閉じる |

AI の起動（`ai.call_ai`）・手元の検査（`check_suites.run_suites`）・指標（`codemetrics`・`refactoring.table`）は `ndf run` のものを使う。Claude Code 以外の相手役は、外部の CLI の起動（[AI の起動](ai-launch.md)）で起こす。CI を待ってマージするのは `ndf ci` である。

## 主な流れ

### cross-review の 1 ラウンド

1. PR の head から作った作業場所で、マージ先から分かれた所からの差分をファイルに書く
2. 相手役を並べて読むだけで起動する。場所と本文の先頭が同じ指摘は 1 件にまとめる
3. Claude Code が指摘ごとに直すか、根拠を添えて見送る。2 回目からの相手役は前の回の扱いを読み、見送りの理由が誤っているときだけ出し直す
4. 直した所に関係し、同じ中身でまだ通っていない手元の検査だけを通す（選び方は [自動開発](run.md#工程)）。落ちれば決まった回数（`cross-review.check-fix-attempts`）まで直させる
5. コミットして PR の head へ push する（強制しない）。ほかで進んでいれば 1 回だけマージして push し直す

指摘が無くなるか、Claude Code が何も変えなければ `ok` で終わる。ラウンドの上限（`cross-review.max-rounds`。既定 3 回）に当たれば `fix_limit` で止まる。どの終わり方でも、PR へ記録のコメントを 1 件書く。見送った指摘とその理由もここに残り、MVV に反するとされた指摘を見送った理由を振り返りで読む材料になる。

### cross-refactoring

マージ先の HEAD から作業場所を作り、指標を測る → 相手役が提案する（`path`・`symbol`・`smell` が同じものを 1 件にまとめ、挙げた相手役の多い順に並べる）→ Claude Code が選んで適用し、項目ごとにコミットする → 手元の検査を cross-review と同じ選び方で通す → 指標を測り直し、新しいブランチで PR を出す。提案が無い・適用したものが無ければ PR を出さずに終わる。

### 作業場所と記録の置き場

作業場所は、保存先 `cross-work`（`.ndf/var/work/`）の下の `<作業の名前>`（cross-review は `review-pr-<PR の番号>`、cross-refactoring は `refactor`）に、切り離した HEAD の worktree として作り、終われば消す。差分と相手役の出力は記録のフォルダ `<作業の名前>-logs` に置き、止まった後の調べに使えるよう終わっても残す。記録のフォルダは、次の同じ作業が作り直す。cross-review の記録は PR ごとに増えるので、PR が閉じた後に[片付けのスクリプト](worktree.md#片付けのスクリプトndf-worktree-sweep)が消す。cross-refactoring の記録は 1 つだけで増えないので、消さない。

## 異常系

| 起きたこと | 扱い |
| --- | --- |
| 名指しの相手役がランタイムの表に無い・Claude Code が `allowed` に無い | 起動の前に `invalid`・`precondition` で止まる |
| NDF の設定のファイルを読めない | `invalid` で止まる。直しの指示に載せる検査の分け方を設定から決めるためである |
| 相手役が学習に使わない設定と確かめられない | 起動せずに Claude Code の席へ替える |
| 相手役のサンドボックスを使えない環境である | 席を替えずに `precondition` で止まる（[外部の CLI のサンドボックス](ai-launch.md#外部の-cli-のサンドボックス)） |
| 相手役の一部が結果を返さない（止まった・時間切れ・形が違う） | 外して残りで続け、`warnings` に残す。全員が返さなければ `precondition` で止まる |
| 手元の検査が直らない | push せずに `test_failed` で止まる |
| PR の head がほかで進み、合わせると衝突する | `precondition` で止まる。もう一度実行すると新しい HEAD から始める |

## 決めたことと理由

- **止まりに備える仕組みを持たず、小さく保つ。** 11 系の実装は、止まりと再開の例外処理・予算・最終ゲート・犯人探し・停滞と振動の判定が積み重なり、本体だけで約 20,000 行あった。それでも v11 の cross-refactoring は 114 回のうち完了 30 回で、main との衝突 44 回・最終ゲートの CI の失敗 38 回で止まった。止まりの原因が作りそのものにあったので、備えを足すより、止まりにくい作りにする方が最終形がきれいになる
- **状態を持たない。** 再開の仕組みは止まりの多さが生んだ。毎回リモートの HEAD から作業場所を作り直し、止まったらもう一度実行する
- **main との衝突を作りで減らす。** cross-refactoring はマージ先の HEAD から始めて 1 回で PR を出し、長く持つブランチを作らない
- **CI の失敗を作りで減らす。** push の前に、`ndf run` と同じ選び方で手元の検査を通す。直した所に関わらない検査は流さないので、直しに関係の無い失敗では止まらない
- **相手役の停止で止まらない。** 結果を返さない席は外して続ける。待ちの上限は席ごと（`monitor.phase.review`）にある
- **同じ指摘を回さない。** 2 回目からは前の扱いを相手役に渡し、Claude Code が何も変えなければ終える。ラウンドの上限を 3 回と小さくするのも、同じ指摘の往復に費用を使わないためである
- **既存の部品を使う。** AI の起動・アカウントの選び直し・手元の検査・指標・CI の待ちとマージは `ndf run` と `ndf ci` のものを使い、作り直さない
- **言語を問わない。** 指標は `codemetrics`、検査は `.ndf/project.json` の検査のコマンドから取るので、Python 以外のリポジトリにも同じ流れで使える
- **相手役を設定で絞る。** AI はいったん Claude Code だけを使う（`.ndf/runtimes.json`）。消せば、ほかの AI を相手役に戻せる
