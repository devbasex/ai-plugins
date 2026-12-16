# 待ち方

**待つ間に状態を問い合わせる呼び出しを繰り返さない。** 待ち方の規約はこの文書だけが持ち、
他の文書はコピーせずにここを指す。

## 待ちの費用

**呼び出しは 1 回ごとに、その時点の会話の文脈の全体を読み直す。** `sleep 60 && tail -5 x.log`
を 30 回繰り返すと、30 回とも文脈の全体を読む。バックグラウンドで待って通知を 1 回受けるなら、待つ時間が
長くても呼び出しは増えない。

#827 の実測では、待つ間の繰り返しの問い合わせ（ポーリング）が全体の費用の 16%（2026-09-20
以降）、NDF のリポジトリの 30 日間では 19% を占めた。

| 待ち方 | 待つ間の呼び出し | 費用 |
| --- | --- | --- |
| フォアグラウンドの `sleep` を挟んで状態を問い合わせ直す | 待つ時間 ÷ 間隔 | 回数 × その時点の文脈 |
| 出力ファイルを読み直す | 読み直した回数 | 同上 |
| `run_in_background` で起動し、完了通知を待つ | 0（通知が 1 回） | 待つ時間に依らない |
| `Monitor` で出来事を 1 つずつ受ける | 出来事の数 | 出来事の数 × 文脈 |

**待ちの後の最初の呼び出しは、キャッシュが切れていれば文脈の全体を書き直す。** バックグラウンドで待っても
呼び出しは増えないが、待ちがキャッシュの寿命（サブエージェントは既定で 5 分）を超えると、戻った
呼び出しが文脈の全体を書き込みの単価（入力の 1.25 倍）で払う。

## 許す待ち方

| ランタイム | 待ち方 |
| --- | --- |
| Claude Code | **条件の until ループを Bash の `run_in_background: true` で起動し、完了通知を 1 回受ける。** 出来事を 1 つずつ受けるなら `Monitor`。サブエージェントは完了通知を待つ |
| Codex / Kiro / agy | 1 回のフォアグラウンドの until ループ。600 秒を超えるなら待つコマンドをバックグラウンドで起動し、終わりを別の呼び出しで確かめる |

**1 回で足りる待ちは `Monitor` ではなく `run_in_background` にする。** `Monitor` は出来事の
たびに通知が届き、その都度文脈を読む。終わりだけを知りたい待ちでは通知が 1 回で済む
`run_in_background` のほうが安い。

## 禁じる待ち方

- **`sleep` を挟んだ呼び出しの繰り返し。** `sleep 30 && tail x.log` を何度も打つ形と、フォアグラウンドの
  `while` / `until` のループの本体で `sleep` する形
- **出力ファイルの繰り返しの読み直し。** 変わっていないファイルの同じ範囲を続けて読む形
- **サブエージェントの `tasks/*.output` を読むこと。** 会話の記録の全体で、読むと文脈を埋める。
  完了通知を待つ
- **プロセス名で待つこと（`pgrep -f` / `pkill -f`）。** 待つ側のコマンド行にも同じ文字列が入るので、
  自分に一致して終わらない。Claude Code はバックグラウンドの Bash を `bash -c … eval '…'` で包み、単引用符を
  `'"'"'` に置き換えるため、元のコマンドの文字列での一致もあてにならない。終わりはファイルで待つ

## 待つ相手ごとの手

| 待つ相手 | 手（Claude Code） |
| --- | --- |
| サブエージェント | 完了通知を待つ。途中の出力を読まない |
| バックグラウンドで動かす CLI（`codex exec` など） | CLI そのものを `run_in_background: true` で起動し、完了通知を待つ |
| 既に起動したプロセス・書き終わりを待つファイル | 終わりを待つ until ループ（例: `until [ -s out.md ]; do sleep 5; done`）を `run_in_background: true` で起動する |
| Pull Request のチェック | 今の状態は `gh pr view <番号> --json statusCheckRollup,reviewDecision,mergeable` を 1 回打って読む。待つときは下の `ndf ci watch` を `run_in_background: true` で起動する。PR の表示とチェックの照会を別々に続けて打たない |
| 新しいコメントを 1 件ずつ | `Monitor` |
| `ndf run`・`ndf supervisor` | `ndf run <番号>` か `ndf supervisor --wait` を `run_in_background: true` で 1 回起動し、完了通知で結果の JSON を読む |
| Pull Request の CI とマージ | `ndf ci watch --pr <PR 番号> --required <必須のチェック> --budget <秒>` を `run_in_background: true` で 1 回起動し、通れば `ndf ci merge --branch <head のブランチ>` でマージする。マージの承認を得た後に限る。起動の前に `gh pr view <PR 番号> --json statusCheckRollup,reviewDecision,mergeable` で、直すもの（失敗したチェック・未解決のスレッド）と衝突が無いかを 1 回で確かめる。チェックの照会と `gh pr merge` を手でつながない |

## バックグラウンドの作業を止める

**バックグラウンドの作業を止めるのは `TaskStop <task id>`。** task id は起動したときの応答と完了通知にある。
`pkill -f` / `pgrep -f` で止めたり、止まったかを確かめたりしない（上の「禁じる待ち方」と同じ理由で
一致しない。確かめる側の `grep -v pgrep` は、`pgrep` を含む待ちのコマンド行ごと結果から除く）。
止まったかは完了通知（`failed` / `killed`）で確かめる。

作業が残っていると、Stop hook（`relay-marker`）は次のセグメントのマーカー（`next.json`）を
書かず、残っている件数を知らせて応答を続けさせる（変更要求）。作業を止めずに終わりを待ってから `ndf-next` を出し直す。
監視（`ndf supervisor --wait`・`ndf ci watch` だけを実行するもの）は、残っていても切り替わる（[relay-background.md](relay-background.md) の「作業と監視を見分ける」）。

## hook

**Claude Code では、禁じる待ち方を hook が止める**（guard `sleep`・`process-wait`。PreToolUse の
`Bash` で動く）。止めたときは理由の欄に代わりの待ち方が出る。guard を外すのは環境変数 `NDF_HOOK_OFF`
（guard の名前をカンマでつなぐ・`all`）だけで、上限の秒は `contracts/limits/` から読む。

| 判定 | 止める条件 | 止め方 | 上限を変える |
| --- | --- | --- | --- |
| sleep | フォアグラウンド Bash で、コマンドの位置（先頭の代入語 `X=1` と、`timeout 590` / `nohup` / `env` などのラッパーのコマンドとその引数の後ろを含む）の `sleep` が `while` / `until` のループの本体にある（秒数によらず止める）か、ループの外か `for` の中で秒数が上限を超える（秒数が変数なら超えると読む）。コメント・引用・ヒアドキュメントの本文は見ず、コマンドの位置にある `bash -c` / `sh -c` / `zsh -c` / `dash -c` / `eval` の中身は入れ子 5 つまで見る（`echo bash -c ...` のような引数の中の語は見ない） | `NDF_HOOK_OFF=sleep` | `contracts/limits/hook.sleep.json`（既定 30 秒） |
| process-wait | Bash（フォアグラウンドでも `run_in_background: true` でも）で、`-f` を付けた `pgrep` / `pkill`（`--full`・`-af` のように束ねたフラグを含む）が `while` / `until` のループの条件か本体にある。`sleep` と同じく `bash -c` 系・`eval` の中身とラッパーのコマンドの後ろも見る。終わりは完了マーカーのファイルか `Monitor` で待つよう案内する | `NDF_HOOK_OFF=process-wait` | 無し |
| 連続 Read | 同じ `file_path`・`offset`・`limit` の Read が、ファイルの大きさ・更新時刻・inode が変わらないまま上限の回数に達する | `NDF_READ_REPEAT_GUARD=0` | `NDF_READ_REPEAT_LIMIT`（既定 3） |

- **sleep が止めないもの:** `run_in_background: true` の Bash、`Monitor` の中の `sleep`、ループの本体の
  外の上限以下の `sleep`、`for` のループの中の上限以下の `sleep`、末尾の `&` でバックグラウンドになる `sleep`（`sleep 30 >/tmp/x &` のようにリダイレクトを挟んでもよい。`sleep 30 && echo x &` のようなリストや、`(sleep 30) &`・`{ sleep 30; } &`・`while ...; do sleep 1; done &` のように sleep を囲む複合コマンドの全体がバックグラウンドになる形も含む。`bash -c 'sleep 30' &`・`eval 'sleep 30' &` のように `bash -c` / `eval` の外側がバックグラウンドになる形も含む。`2>&1` / `&>` の `&` はバックグラウンドと読まない）
- **process-wait が止めないもの:** ループの外の単発の `pgrep -f` / `pkill -f`、`-f` を付けない `pgrep` / `pkill`
  （`until ! pgrep -x dockerd; do sleep 1; done &` のようにループの中でも）、`pgrep -- -f` のように `--` の後ろの語と、
  `pgrep -d f x` のようにオプションの値になった語
- **判定が失敗したときは止めない**（入力が読めない・`jq` や `python3` が無い・記録を書けない）
- 文脈の量が運用上限以上の会話の Tool の呼び出しは、guard `context-limit` が引継ぎに要るものを除いて止める
  （[context-window.md](context-window.md) の「運用上限で hook が止める」）。サブエージェント（入力に `agent_id` がある呼び出し）は
  判定しない。

**hook を置くのは Claude Code だけである。**

| ランタイム | 待ち方（#829） | 会話を切る（#830） | 理由 |
| --- | --- | --- | --- |
| Claude Code | hook ＋ この規約 | hook ＋ 再開コマンド | 代わりの待ち方（`Monitor` / `run_in_background` の通知）と会話の記録の場所を持つ |
| Codex | この規約だけ | 再開コマンドだけ | バックグラウンドの起動と完了通知が無く、1 回のフォアグラウンドのループが待ち方になる |
| Kiro | この規約だけ | 再開コマンドだけ | 実行前の hook は拒否しか返せず、既存の設計も実行前の hook を置いていない |
| agy | この規約だけ | 再開コマンドだけ | 実行前の hook は案内を記録へ積む形で、拒否の仕組みを使っていない |
